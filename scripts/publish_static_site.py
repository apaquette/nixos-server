#!/usr/bin/env python3
"""Safely publish static-site archives and register fixed Caddy site configs."""

from __future__ import annotations

import argparse
import fcntl
import grp
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import uuid
from pathlib import Path, PurePosixPath
from typing import Callable

APP_ROOT = Path("/srv/www/apps")
INCOMING_ROOT = Path("/var/lib/static-site-deploy/incoming")
SITES_ROOT = Path("/var/lib/caddy/sites-enabled")
SITE_NAMESPACE = "apps.alexpaquette.dev"
MAX_ARCHIVE_BYTES = 128 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 256 * 1024 * 1024
MAX_FILES = 10_000
MAX_ARCHIVE_ENTRIES = 20_000
APP_ID_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,46}[a-z0-9])?$")
COMMIT_PATTERN = re.compile(r"^[0-9a-f]{7,40}$")


class DeploymentError(RuntimeError):
    """Raised when a static-site deployment cannot be completed safely."""


def validate_app_id(app_id: str) -> str:
    if not APP_ID_PATTERN.fullmatch(app_id) or app_id in {"current", "releases"}:
        raise DeploymentError("Invalid application identifier.")
    return app_id


def validate_commit(commit: str) -> str:
    if not COMMIT_PATTERN.fullmatch(commit):
        raise DeploymentError("Commit identifier must contain 7-40 lowercase hexadecimal characters.")
    return commit


def caddy_site_config(app_id: str, app_root: Path = APP_ROOT) -> str:
    validate_app_id(app_id)
    return (
        f"{app_id}.{SITE_NAMESPACE} {{\n"
        f"    root * {app_root / app_id / 'current'}\n"
        "    encode zstd gzip\n"
        "    try_files {path} {path}/ /index.html\n"
        "    file_server\n"
        "}\n"
    )


def _safe_member_path(name: str) -> PurePosixPath | None:
    if "\\" in name:
        raise DeploymentError("Archive contains a non-portable path.")
    path = PurePosixPath(name)
    if path.is_absolute():
        raise DeploymentError("Archive contains an absolute path.")
    parts = tuple(part for part in path.parts if part not in ("", "."))
    if not parts:
        return None
    if any(part == ".." or ":" in part for part in parts):
        raise DeploymentError("Archive contains an unsafe path.")
    return PurePosixPath(*parts)


def _extract_archive(archive_path: Path, destination: Path) -> None:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(archive_path, flags)
    with os.fdopen(descriptor, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise DeploymentError("Deployment archive must be a regular file.")
        if info.st_size > MAX_ARCHIVE_BYTES:
            raise DeploymentError("Deployment archive exceeds the compressed size limit.")

        seen: set[PurePosixPath] = set()
        total_size = 0
        file_count = 0
        with tarfile.open(fileobj=handle, mode="r:gz") as archive:
            entry_count = 0
            for member in archive:
                entry_count += 1
                if entry_count > MAX_ARCHIVE_ENTRIES:
                    raise DeploymentError("Archive contains too many entries.")
                relative = _safe_member_path(member.name)
                if relative is None:
                    if member.isdir():
                        continue
                    raise DeploymentError("Archive contains an invalid root entry.")
                if relative in seen:
                    raise DeploymentError("Archive contains duplicate paths.")
                seen.add(relative)

                target = destination.joinpath(*relative.parts)
                if member.isdir():
                    target.mkdir(mode=0o750, parents=True, exist_ok=True)
                    continue
                if not member.isfile():
                    raise DeploymentError("Archive may contain only regular files and directories.")

                file_count += 1
                total_size += member.size
                if file_count > MAX_FILES:
                    raise DeploymentError("Archive contains too many files.")
                if member.size < 0 or total_size > MAX_UNCOMPRESSED_BYTES:
                    raise DeploymentError("Archive exceeds the uncompressed size limit.")

                target.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
                source = archive.extractfile(member)
                if source is None:
                    raise DeploymentError("Could not read an archive member.")
                output_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
                output_fd = os.open(target, output_flags, 0o640)
                written = 0
                try:
                    with os.fdopen(output_fd, "wb") as output:
                        while chunk := source.read(1024 * 1024):
                            written += len(chunk)
                            if written > member.size:
                                raise DeploymentError("Archive member exceeded its declared size.")
                            output.write(chunk)
                finally:
                    source.close()
                if written != member.size:
                    raise DeploymentError("Archive member was truncated.")

    if not (destination / "index.html").is_file():
        raise DeploymentError("Static-site archive must contain an index.html at its root.")


def _set_tree_permissions(path: Path, owner_uid: int, content_gid: int) -> None:
    for root, directories, files in os.walk(path, followlinks=False):
        root_path = Path(root)
        os.chown(root_path, owner_uid, content_gid)
        os.chmod(root_path, 0o750)
        for name in directories:
            child = root_path / name
            if child.is_symlink():
                raise DeploymentError("Published content cannot contain symbolic links.")
            os.chown(child, owner_uid, content_gid)
            os.chmod(child, 0o750)
        for name in files:
            child = root_path / name
            if child.is_symlink() or not child.is_file():
                raise DeploymentError("Published content must contain regular files only.")
            os.chown(child, owner_uid, content_gid)
            os.chmod(child, 0o640)


def _ensure_directory(path: Path, owner_uid: int, group_gid: int, mode: int) -> None:
    if path.is_symlink():
        raise DeploymentError(f"Managed directory must not be a symbolic link: {path}")
    path.mkdir(parents=True, exist_ok=True)
    os.chown(path, owner_uid, group_gid)
    os.chmod(path, mode)


def _current_target(current: Path) -> str | None:
    if not current.exists() and not current.is_symlink():
        return None
    if not current.is_symlink():
        raise DeploymentError("The current deployment path must be a symbolic link.")
    target = os.readlink(current)
    target_path = PurePosixPath(target)
    if (
        target_path.is_absolute()
        or len(target_path.parts) != 2
        or target_path.parts[0] != "releases"
        or not COMMIT_PATTERN.fullmatch(target_path.parts[1])
    ):
        raise DeploymentError("The current deployment link must target a managed release.")
    return target


def _set_current(app_directory: Path, commit: str) -> str | None:
    release = app_directory / "releases" / commit
    if release.is_symlink() or not release.is_dir() or not (release / "index.html").is_file():
        raise DeploymentError(f"Release does not exist or is invalid: {commit}")
    current = app_directory / "current"
    previous = _current_target(current)
    temporary = app_directory / f".current-{uuid.uuid4().hex}"
    os.symlink(f"releases/{commit}", temporary)
    os.replace(temporary, current)
    return previous


def _restore_current(app_directory: Path, previous: str | None) -> None:
    current = app_directory / "current"
    if previous is None:
        current.unlink(missing_ok=True)
        return
    temporary = app_directory / f".current-restore-{uuid.uuid4().hex}"
    os.symlink(previous, temporary)
    os.replace(temporary, current)


def _reload_caddy() -> None:
    result = subprocess.run(
        ["/run/current-system/sw/bin/systemctl", "reload", "caddy"],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        detail = (result.stderr or result.stdout or "systemctl reload failed").strip()
        raise DeploymentError(f"Caddy reload failed: {detail}")


def _write_site_config(path: Path, content: str, owner_uid: int, content_gid: int) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(temporary, flags, 0o640)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chown(temporary, owner_uid, content_gid)
        os.chmod(temporary, 0o640)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _prune_releases(directory: Path, current_commit: str, keep: int = 5) -> None:
    releases = [
        path for path in directory.iterdir()
        if path.is_dir() and not path.is_symlink() and COMMIT_PATTERN.fullmatch(path.name)
    ]
    releases.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    retained = {current_commit}
    for release in releases:
        if len(retained) >= keep:
            break
        retained.add(release.name)
    for release in releases:
        if release.name not in retained:
            shutil.rmtree(release)


def deploy(
    app_id: str,
    commit: str,
    *,
    app_root: Path = APP_ROOT,
    incoming_root: Path = INCOMING_ROOT,
    sites_root: Path = SITES_ROOT,
    owner_uid: int = 0,
    content_gid: int | None = None,
    reload_caddy: Callable[[], None] = _reload_caddy,
) -> None:
    validate_app_id(app_id)
    validate_commit(commit)
    if content_gid is None:
        content_gid = grp.getgrnam("caddy").gr_gid

    app_directory = app_root / app_id
    releases_directory = app_directory / "releases"
    archive = incoming_root / f"{app_id}-{commit}.tar.gz"
    site_file = sites_root / f"{app_id}.caddy"
    expected_config = caddy_site_config(app_id, app_root)

    _ensure_directory(app_root, owner_uid, content_gid, 0o755)
    _ensure_directory(app_directory, owner_uid, content_gid, 0o750)
    _ensure_directory(releases_directory, owner_uid, content_gid, 0o750)
    _ensure_directory(sites_root, owner_uid, content_gid, 0o750)

    lock_path = app_directory / ".deploy.lock"
    lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        os.chown(lock_path, owner_uid, content_gid)
        with os.fdopen(lock_fd, "r+") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            release = releases_directory / commit
            if not release.exists():
                staging = releases_directory / f".incoming-{commit}-{uuid.uuid4().hex}"
                staging.mkdir(mode=0o750)
                try:
                    _extract_archive(archive, staging)
                    _set_tree_permissions(staging, owner_uid, content_gid)
                    os.replace(staging, release)
                except Exception:
                    shutil.rmtree(staging, ignore_errors=True)
                    raise
            elif release.is_symlink() or not (release / "index.html").is_file():
                raise DeploymentError("Existing release directory is invalid.")

            existing_config = site_file.exists()
            if existing_config:
                if site_file.is_symlink() or not site_file.is_file():
                    raise DeploymentError("Existing Caddy site configuration is not a regular file.")
                if site_file.read_text(encoding="utf-8") != expected_config:
                    raise DeploymentError("A different Caddy configuration already uses this application identifier.")

            previous = _set_current(app_directory, commit)
            if not existing_config:
                try:
                    _write_site_config(site_file, expected_config, owner_uid, content_gid)
                    reload_caddy()
                except Exception as error:
                    site_file.unlink(missing_ok=True)
                    _restore_current(app_directory, previous)
                    try:
                        reload_caddy()
                    except Exception as rollback_error:
                        raise DeploymentError(
                            f"{error}; restoring the previous Caddy configuration also failed: {rollback_error}"
                        ) from error
                    raise DeploymentError(str(error)) from error

            archive.unlink(missing_ok=True)
            _prune_releases(releases_directory, commit)
    finally:
        try:
            os.close(lock_fd)
        except OSError:
            pass


def rollback(
    app_id: str,
    commit: str,
    *,
    app_root: Path = APP_ROOT,
    content_gid: int | None = None,
) -> None:
    validate_app_id(app_id)
    validate_commit(commit)
    if content_gid is None:
        content_gid = grp.getgrnam("caddy").gr_gid

    app_directory = app_root / app_id
    if app_directory.is_symlink() or not app_directory.is_dir():
        raise DeploymentError(f"Application is not registered: {app_id}")
    lock_fd = os.open(app_directory / ".deploy.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        with os.fdopen(lock_fd, "r+") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            _set_current(app_directory, commit)
    finally:
        try:
            os.close(lock_fd)
        except OSError:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Publish or roll back a static application.")
    parser.add_argument("operation", choices=("deploy", "rollback"))
    parser.add_argument("app_id")
    parser.add_argument("commit")
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        print("Invoke this command through its restricted sudo rule.", file=sys.stderr)
        return 1
    try:
        if args.operation == "deploy":
            deploy(args.app_id, args.commit)
        else:
            rollback(args.app_id, args.commit)
    except (DeploymentError, OSError, tarfile.TarError) as error:
        print(f"Static-site deployment failed: {error}", file=sys.stderr)
        return 1
    print(f"{args.operation.capitalize()} completed: {args.app_id} ({args.commit})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
