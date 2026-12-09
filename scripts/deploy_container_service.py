#!/usr/bin/env python3
"""Deploy immutable OCI application images through Podman Quadlet and Caddy."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import grp
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Callable, Iterator

APP_ROOT = Path("/var/lib/container-apps")
INCOMING_ROOT = Path("/var/lib/container-service-deploy/incoming")
QUADLET_ROOT = Path("/etc/containers/systemd")
SITES_ROOT = Path("/var/lib/caddy/sites-enabled")
SITE_NAMESPACE = os.environ.get("SITE_NAMESPACE", "apps.alexpaquette.dev")
MAX_MANIFEST_BYTES = 64 * 1024
APP_ID_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,46}[a-z0-9])?$")
RELEASE_PATTERN = re.compile(r"^[0-9a-f]{64}$")
IMAGE_PATTERN = re.compile(
    r"^[a-z0-9.-]+(?::[1-9][0-9]{0,4})?/"
    r"[a-z0-9]+(?:[._-][a-z0-9]+)*(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)*"
    r"@sha256:[0-9a-f]{64}$"
)
HEALTH_PATH_PATTERN = re.compile(r"^/(?:[A-Za-z0-9._~/-]+)?$")
MEMORY_MAX = "512M"
CPU_QUOTA = "100%"
HOST_PORT_MIN = 20000
HOST_PORT_MAX = 29999
SYSTEMCTL = "/run/current-system/sw/bin/systemctl"
PODMAN = "/run/current-system/sw/bin/podman"


class DeploymentError(RuntimeError):
    """Raised when an application deployment cannot be completed safely."""


class DeploymentRecoveryError(DeploymentError):
    """Raised when an operation fails and its previous state cannot be restored."""


def validate_app_id(app_id: str) -> str:
    if not APP_ID_PATTERN.fullmatch(app_id) or app_id in {"current", "releases"}:
        raise DeploymentError("Invalid application identifier.")
    return app_id


def service_unit_name(app_id: str) -> str:
    """Return a collision-resistant systemd unit name for a deployed app."""
    return f"application-{validate_app_id(app_id)}"


def validate_release(release: str) -> str:
    if not RELEASE_PATTERN.fullmatch(release):
        raise DeploymentError("Release identifier must contain 64 lowercase hexadecimal characters.")
    return release


def validate_manifest(
    app_id: str,
    raw: object,
    *,
    namespace: str = SITE_NAMESPACE,
    allow_derived_hostname: bool = False,
) -> dict:
    validate_app_id(app_id)
    if not isinstance(raw, dict):
        raise DeploymentError("Deployment manifest must be a JSON object.")

    allowed = {"image", "container_port", "host_port", "health_path", "persistent_data"}
    if allow_derived_hostname:
        allowed.add("hostname")
    unknown = set(raw) - allowed
    if unknown:
        raise DeploymentError(f"Unsupported manifest fields: {', '.join(sorted(unknown))}")

    labels = namespace.split(".") if isinstance(namespace, str) else []
    label_pattern = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
    if len(labels) < 2 or not all(label_pattern.fullmatch(label) for label in labels):
        raise DeploymentError("Application namespace must be a valid DNS domain.")
    hostname = f"{app_id}.{namespace}"
    if allow_derived_hostname and raw.get("hostname", hostname) != hostname:
        raise DeploymentError("Derived hostname does not match the application's configured namespace.")

    image = raw.get("image")
    if not isinstance(image, str) or not IMAGE_PATTERN.fullmatch(image):
        raise DeploymentError("Image must be a registry-qualified OCI reference pinned by sha256 digest.")

    container_port = raw.get("container_port")
    if type(container_port) is not int or not 1 <= container_port <= 65535:
        raise DeploymentError("Container port must be an integer between 1 and 65535.")

    host_port = raw.get("host_port")
    if type(host_port) is not int or not HOST_PORT_MIN <= host_port <= HOST_PORT_MAX:
        raise DeploymentError(f"Host port must be an integer between {HOST_PORT_MIN} and {HOST_PORT_MAX}.")

    health_path = raw.get("health_path")
    if health_path is not None:
        if (
            not isinstance(health_path, str)
            or not HEALTH_PATH_PATTERN.fullmatch(health_path)
            or any(part in {".", ".."} for part in health_path.split("/"))
        ):
            raise DeploymentError("Health path must be a simple absolute URL path.")

    persistent_data = raw.get("persistent_data", False)
    if type(persistent_data) is not bool:
        raise DeploymentError("persistent_data must be a boolean value.")

    return {
        "hostname": hostname,
        "image": image,
        "container_port": container_port,
        "host_port": host_port,
        "health_path": health_path,
        "persistent_data": persistent_data,
    }


def quadlet_config(app_id: str, manifest: dict) -> str:
    validate_app_id(app_id)
    data = validate_manifest(app_id, manifest, allow_derived_hostname=True)
    lines = [
        "[Unit]",
        f"Description=Managed application service {app_id}",
        "Wants=network-online.target",
        "After=network-online.target",
        "",
        "[Container]",
        f"Image={data['image']}",
        f"ContainerName={service_unit_name(app_id)}",
        "UserNS=auto",
        f"PublishPort=127.0.0.1:{data['host_port']}:{data['container_port']}",
        "Pull=never",
        "NoNewPrivileges=true",
        "DropCapability=ALL",
    ]
    if data["persistent_data"]:
        lines.append(f"Volume={APP_ROOT / app_id / 'data'}:/data:U")
    lines.extend(
        [
            "",
            "[Service]",
            "Restart=always",
            "RestartSec=5s",
            "TimeoutStartSec=900",
            f"MemoryMax={MEMORY_MAX}",
            f"CPUQuota={CPU_QUOTA}",
            "TasksMax=256",
            "",
            "[Install]",
            "WantedBy=multi-user.target",
            "",
        ]
    )
    return "\n".join(lines)


def caddy_service_config(app_id: str, manifest: dict) -> str:
    validate_app_id(app_id)
    data = validate_manifest(app_id, manifest, allow_derived_hostname=True)
    lines = [
        f"{data['hostname']} {{",
        f"    reverse_proxy 127.0.0.1:{data['host_port']} {{",
    ]
    if data["health_path"] is not None:
        lines.extend(
            [
                f"        health_uri {data['health_path']}",
                "        health_interval 15s",
                "        health_timeout 3s",
            ]
        )
    lines.extend(["    }", "}", ""])
    return "\n".join(lines)


def _read_json_file(
    path: Path,
    *,
    expected_sha256: str | None = None,
    max_bytes: int = MAX_MANIFEST_BYTES,
) -> tuple[object, bytes]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise DeploymentError("Manifest must be a regular file.")
        if info.st_size > max_bytes:
            raise DeploymentError("Manifest exceeds the size limit.")
        content = handle.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise DeploymentError("Manifest exceeds the size limit.")
    if expected_sha256 is not None and hashlib.sha256(content).hexdigest() != expected_sha256:
        raise DeploymentError("Manifest SHA-256 does not match the release identifier.")
    try:
        return json.loads(content), content
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise DeploymentError("Manifest is not valid UTF-8 JSON.") from error


def _ensure_directory(path: Path, owner_uid: int, group_gid: int, mode: int) -> None:
    if path.is_symlink():
        raise DeploymentError(f"Managed directory must not be a symbolic link: {path}")
    path.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise DeploymentError(f"Managed path is not a directory: {path}")
    os.chown(path, owner_uid, group_gid)
    os.chmod(path, mode)


def _atomic_write(
    path: Path,
    content: str,
    *,
    owner_uid: int,
    group_gid: int,
    mode: int,
) -> None:
    if path.is_symlink():
        raise DeploymentError(f"Managed file must not be a symbolic link: {path}")
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(temporary, flags, mode)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chown(temporary, owner_uid, group_gid)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def _application_lock(
    app_directory: Path,
    *,
    owner_uid: int,
    group_gid: int,
) -> Iterator[None]:
    descriptor = os.open(
        app_directory / ".deploy.lock",
        os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    with os.fdopen(descriptor, "r+") as lock:
        os.fchown(lock.fileno(), owner_uid, group_gid)
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield


def _current_release(app_directory: Path) -> str | None:
    current = app_directory / "current"
    if not current.exists() and not current.is_symlink():
        return None
    if not current.is_symlink():
        raise DeploymentError("The current application release must be a symbolic link.")
    target = current.readlink().as_posix()
    match = re.fullmatch(r"releases/([0-9a-f]{64})\.json", target)
    if match is None:
        raise DeploymentError("Current release link must target a managed release manifest.")
    release_path = app_directory / target
    if release_path.is_symlink() or not release_path.is_file():
        raise DeploymentError("Current release manifest is missing or invalid.")
    return match.group(1)


def _set_current(app_directory: Path, release: str) -> None:
    validate_release(release)
    target = app_directory / "releases" / f"{release}.json"
    if target.is_symlink() or not target.is_file():
        raise DeploymentError(f"Release manifest does not exist: {release}")
    temporary = app_directory / f".current-{uuid.uuid4().hex}"
    os.symlink(f"releases/{release}.json", temporary)
    os.replace(temporary, app_directory / "current")


def _load_release(app_directory: Path, app_id: str, release: str) -> dict:
    validate_release(release)
    path = app_directory / "releases" / f"{release}.json"
    if path.is_symlink() or not path.is_file():
        raise DeploymentError(f"Release does not exist: {release}")
    raw_manifest, _ = _read_json_file(path, expected_sha256=release)
    return validate_manifest(app_id, raw_manifest)


def _check_host_port(app_id: str, host_port: int, quadlet_root: Path) -> None:
    if not quadlet_root.exists():
        return
    for path in quadlet_root.glob("*.container"):
        if path.name == f"{service_unit_name(app_id)}.container":
            continue
        if path.is_symlink() or not path.is_file():
            raise DeploymentError(f"Unexpected Quadlet entry: {path.name}")
        for line in path.read_text(encoding="utf-8").splitlines():
            match = re.fullmatch(r"PublishPort=127\.0\.0\.1:([0-9]+):[0-9]+", line)
            if match and int(match.group(1)) == host_port:
                raise DeploymentError(f"Host port {host_port} is already assigned to {path.stem}.")


def _run_command(command: list[str]) -> None:
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    if result.returncode:
        detail = (result.stderr or result.stdout or "command failed").strip()
        raise DeploymentError(f"{Path(command[0]).name} failed: {detail}")


def _pull_image(image: str) -> None:
    _run_command([PODMAN, "pull", image])


def _activate(
    app_id: str,
    manifest: dict,
    *,
    quadlet_root: Path,
    sites_root: Path,
    app_directory: Path,
    owner_uid: int = 0,
    group_gid: int = 0,
    caddy_gid: int | None = None,
    run_command: Callable[[list[str]], None] = _run_command,
) -> None:
    if caddy_gid is None:
        caddy_gid = grp.getgrnam("caddy").gr_gid
    if manifest["persistent_data"]:
        data_directory = app_directory / "data"
        _ensure_directory(data_directory, owner_uid, group_gid, 0o750)
    _atomic_write(
        quadlet_root / f"{service_unit_name(app_id)}.container",
        quadlet_config(app_id, manifest),
        owner_uid=owner_uid,
        group_gid=group_gid,
        mode=0o644,
    )
    _atomic_write(
        sites_root / f"{app_id}.caddy",
        caddy_service_config(app_id, manifest),
        owner_uid=owner_uid,
        group_gid=caddy_gid,
        mode=0o640,
    )
    run_command([SYSTEMCTL, "daemon-reload"])
    run_command([SYSTEMCTL, "restart", f"{service_unit_name(app_id)}.service"])
    run_command([SYSTEMCTL, "reload", "caddy"])


def _restore_previous(
    app_id: str,
    app_directory: Path,
    previous: str | None,
    *,
    quadlet_root: Path,
    sites_root: Path,
    owner_uid: int,
    group_gid: int,
    caddy_gid: int,
    pull_image: Callable[[str], None],
    run_command: Callable[[list[str]], None],
) -> None:
    quadlet_file = quadlet_root / f"{service_unit_name(app_id)}.container"
    site_file = sites_root / f"{app_id}.caddy"
    if previous is None:
        try:
            run_command([SYSTEMCTL, "stop", f"{service_unit_name(app_id)}.service"])
        except DeploymentError:
            pass
        (app_directory / "current").unlink(missing_ok=True)
        quadlet_file.unlink(missing_ok=True)
        site_file.unlink(missing_ok=True)
        run_command([SYSTEMCTL, "daemon-reload"])
        run_command([SYSTEMCTL, "reload", "caddy"])
        return

    manifest = _load_release(app_directory, app_id, previous)
    pull_image(manifest["image"])
    _set_current(app_directory, previous)
    _activate(
        app_id,
        manifest,
        quadlet_root=quadlet_root,
        sites_root=sites_root,
        app_directory=app_directory,
        owner_uid=owner_uid,
        group_gid=group_gid,
        caddy_gid=caddy_gid,
        run_command=run_command,
    )


def _activate_release(
    app_id: str,
    release: str,
    manifest: dict,
    previous: str | None,
    *,
    app_directory: Path,
    quadlet_root: Path,
    sites_root: Path,
    owner_uid: int,
    group_gid: int,
    caddy_gid: int,
    pull_image: Callable[[str], None],
    run_command: Callable[[list[str]], None],
) -> None:
    try:
        _set_current(app_directory, release)
        _activate(
            app_id,
            manifest,
            quadlet_root=quadlet_root,
            sites_root=sites_root,
            app_directory=app_directory,
            owner_uid=owner_uid,
            group_gid=group_gid,
            caddy_gid=caddy_gid,
            run_command=run_command,
        )
    except Exception as error:
        try:
            _restore_previous(
                app_id,
                app_directory,
                previous,
                quadlet_root=quadlet_root,
                sites_root=sites_root,
                owner_uid=owner_uid,
                group_gid=group_gid,
                caddy_gid=caddy_gid,
                pull_image=pull_image,
                run_command=run_command,
            )
        except Exception as recovery_error:
            raise DeploymentRecoveryError(
                f"{error}; restoring the previous application also failed: {recovery_error}"
            ) from error
        raise DeploymentError(str(error)) from error


def _prune_releases(
    directory: Path,
    current: str,
    previous: str | None = None,
    keep: int = 5,
) -> None:
    releases = [
        path
        for path in directory.glob("*.json")
        if not path.is_symlink() and path.is_file() and RELEASE_PATTERN.fullmatch(path.stem)
    ]
    releases.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    retained = {f"{current}.json"}
    if previous is not None:
        retained.add(f"{validate_release(previous)}.json")
    for path in releases:
        if len(retained) >= keep:
            break
        retained.add(path.name)
    for path in releases:
        if path.name not in retained:
            path.unlink()


def deploy(
    app_id: str,
    release: str,
    *,
    app_root: Path = APP_ROOT,
    incoming_root: Path = INCOMING_ROOT,
    quadlet_root: Path = QUADLET_ROOT,
    sites_root: Path = SITES_ROOT,
    owner_uid: int = 0,
    group_gid: int = 0,
    caddy_gid: int | None = None,
    namespace: str = SITE_NAMESPACE,
    pull_image: Callable[[str], None] = _pull_image,
    run_command: Callable[[list[str]], None] = _run_command,
) -> None:
    validate_app_id(app_id)
    validate_release(release)
    if caddy_gid is None:
        caddy_gid = grp.getgrnam("caddy").gr_gid

    manifest_path = incoming_root / f"{app_id}-{release}.json"
    raw_manifest, manifest_content = _read_json_file(
        manifest_path,
        expected_sha256=release,
    )
    manifest = validate_manifest(app_id, raw_manifest, namespace=namespace)
    app_directory = app_root / app_id
    releases_directory = app_directory / "releases"
    quadlet_file = quadlet_root / f"{service_unit_name(app_id)}.container"
    site_file = sites_root / f"{app_id}.caddy"

    # System directories are provisioned by NixOS tmpfiles. Only create
    # application-specific state here.
    _ensure_directory(app_directory, owner_uid, group_gid, 0o750)
    _ensure_directory(releases_directory, owner_uid, group_gid, 0o750)

    with _application_lock(app_directory, owner_uid=owner_uid, group_gid=group_gid):
        previous = _current_release(app_directory)

        if previous is None and (quadlet_file.exists() or site_file.exists()):
            raise DeploymentError("An unmanaged Quadlet or Caddy site already uses this application identifier.")
        if previous is not None:
            old_manifest = _load_release(app_directory, app_id, previous)
            if quadlet_file.is_symlink() or not quadlet_file.is_file():
                raise DeploymentError("Managed Quadlet file is missing or invalid.")
            if site_file.is_symlink() or not site_file.is_file():
                raise DeploymentError("Managed Caddy site file is missing or invalid.")
            if quadlet_file.read_text(encoding="utf-8") != quadlet_config(app_id, old_manifest):
                raise DeploymentError("Existing Quadlet differs from the managed application definition.")
            if site_file.read_text(encoding="utf-8") != caddy_service_config(app_id, old_manifest):
                raise DeploymentError("Existing Caddy site differs from the managed application definition.")

        _check_host_port(app_id, manifest["host_port"], quadlet_root)
        release_file = releases_directory / f"{release}.json"
        # Keep the exact manifest bytes so the release ID remains the
        # SHA-256 of the immutable record used for deployment and rollback.
        serialized = manifest_content.decode("utf-8")
        release_file_created = not release_file.exists()
        if not release_file_created:
            if release_file.is_symlink() or release_file.read_text(encoding="utf-8") != serialized:
                raise DeploymentError("Release identifier already exists with different deployment metadata.")

        # Pull before recording the release. A registry failure must not
        # leave an inactive manifest in the release history.
        pull_image(manifest["image"])
        if release_file_created:
            _atomic_write(
                release_file,
                serialized,
                owner_uid=owner_uid,
                group_gid=group_gid,
                mode=0o640,
            )

        try:
            _activate_release(
                app_id,
                release,
                manifest,
                previous,
                app_directory=app_directory,
                quadlet_root=quadlet_root,
                sites_root=sites_root,
                owner_uid=owner_uid,
                group_gid=group_gid,
                caddy_gid=caddy_gid,
                pull_image=pull_image,
                run_command=run_command,
            )
        except DeploymentError as error:
            if release_file_created and not isinstance(error, DeploymentRecoveryError):
                release_file.unlink(missing_ok=True)
            raise

        manifest_path.unlink(missing_ok=True)
        _prune_releases(releases_directory, release, previous)


def rollback(
    app_id: str,
    release: str,
    *,
    app_root: Path = APP_ROOT,
    quadlet_root: Path = QUADLET_ROOT,
    sites_root: Path = SITES_ROOT,
    owner_uid: int = 0,
    group_gid: int = 0,
    caddy_gid: int | None = None,
    pull_image: Callable[[str], None] = _pull_image,
    run_command: Callable[[list[str]], None] = _run_command,
) -> None:
    validate_app_id(app_id)
    validate_release(release)
    if caddy_gid is None:
        caddy_gid = grp.getgrnam("caddy").gr_gid

    app_directory = app_root / app_id
    if app_directory.is_symlink() or not app_directory.is_dir():
        raise DeploymentError(f"Application is not registered: {app_id}")
    lock_fd = os.open(
        app_directory / ".deploy.lock",
        os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    try:
        with os.fdopen(lock_fd, "r+") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            previous = _current_release(app_directory)
            if previous is None:
                raise DeploymentError(f"Application has no active release: {app_id}")
            target_manifest = _load_release(app_directory, app_id, release)
            pull_image(target_manifest["image"])
            _activate_release(
                app_id,
                release,
                target_manifest,
                previous,
                app_directory=app_directory,
                quadlet_root=quadlet_root,
                sites_root=sites_root,
                owner_uid=owner_uid,
                group_gid=group_gid,
                caddy_gid=caddy_gid,
                pull_image=pull_image,
                run_command=run_command,
            )
    finally:
        try:
            os.close(lock_fd)
        except OSError:
            pass    with _application_lock(app_directory, owner_uid=owner_uid, group_gid=group_gid):
        previous = _current_release(app_directory)
        if previous is None:
            raise DeploymentError(f"Application has no active release: {app_id}")
        target_manifest = _load_release(app_directory, app_id, release)
        pull_image(target_manifest["image"])
        _activate_release(
            app_id,
            release,
            target_manifest,
            previous,
            app_directory=app_directory,
            quadlet_root=quadlet_root,
            sites_root=sites_root,
            owner_uid=owner_uid,
            group_gid=group_gid,
            caddy_gid=caddy_gid,
            pull_image=pull_image,
            run_command=run_command,
        )


def undeploy(
    app_id: str,
    *,
    app_root: Path = APP_ROOT,
    quadlet_root: Path = QUADLET_ROOT,
    sites_root: Path = SITES_ROOT,
    owner_uid: int = 0,
    group_gid: int = 0,
    caddy_gid: int | None = None,
    run_command: Callable[[list[str]], None] = _run_command,
) -> None:
    """Stop and unregister an application while preserving its data and history."""
    validate_app_id(app_id)
    if caddy_gid is None:
        caddy_gid = grp.getgrnam("caddy").gr_gid

    app_directory = app_root / app_id
    if app_directory.is_symlink():
        raise DeploymentError("Application directory must not be a symbolic link.")
    if not app_directory.is_dir():
        return

    with _application_lock(app_directory, owner_uid=owner_uid, group_gid=group_gid):
        active_release = _current_release(app_directory)
        if active_release is None:
            return

        active_manifest = _load_release(app_directory, app_id, active_release)
        quadlet_file = quadlet_root / f"{service_unit_name(app_id)}.container"
        site_file = sites_root / f"{app_id}.caddy"
        if quadlet_file.is_symlink() or not quadlet_file.is_file():
            raise DeploymentError("Managed Quadlet file is missing or invalid.")
        if site_file.is_symlink() or not site_file.is_file():
            raise DeploymentError("Managed Caddy site file is missing or invalid.")
        if quadlet_file.read_text(encoding="utf-8") != quadlet_config(app_id, active_manifest):
            raise DeploymentError("Existing Quadlet differs from the managed application definition.")
        if site_file.read_text(encoding="utf-8") != caddy_service_config(app_id, active_manifest):
            raise DeploymentError("Existing Caddy site differs from the managed application definition.")

        try:
            _restore_previous(
                app_id,
                app_directory,
                None,
                quadlet_root=quadlet_root,
                sites_root=sites_root,
                owner_uid=owner_uid,
                group_gid=group_gid,
                caddy_gid=caddy_gid,
                pull_image=_pull_image,
                run_command=run_command,
            )
        except Exception as error:
            try:
                _restore_previous(
                    app_id,
                    app_directory,
                    active_release,
                    quadlet_root=quadlet_root,
                    sites_root=sites_root,
                    owner_uid=owner_uid,
                    group_gid=group_gid,
                    caddy_gid=caddy_gid,
                    pull_image=_pull_image,
                    run_command=run_command,
                )
            except Exception as recovery_error:
                raise DeploymentRecoveryError(
                    f"{error}; restoring the application also failed: {recovery_error}"
                ) from error
            raise DeploymentError(f"{error}; the previous deployment was restored.") from error


def current(app_id: str, *, app_root: Path = APP_ROOT) -> str | None:
    validate_app_id(app_id)
    app_directory = app_root / app_id
    if app_directory.is_symlink() or not app_directory.is_dir():
        return None
    return _current_release(app_directory)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deploy or roll back a managed container application.")
    parser.add_argument("operation", choices=("deploy", "rollback", "current", "undeploy"))
    parser.add_argument("app_id")
    parser.add_argument("release", nargs="?")
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        print("Invoke this command through its restricted sudo rule.", file=sys.stderr)
        return 1
    try:
        if args.operation in {"current", "undeploy"}:
            if args.release is not None:
                parser.error(f"The {args.operation} operation does not accept a release identifier.")
            if args.operation == "undeploy":
                undeploy(args.app_id)
                print(f"Undeployed: {args.app_id}")
                return 0
            active = current(args.app_id)
            if active:
                print(active)
            return 0
        if args.release is None:
            parser.error("Deploy and rollback operations require a release identifier.")
        if args.operation == "deploy":
            deploy(args.app_id, args.release)
        else:
            rollback(args.app_id, args.release)
    except (DeploymentError, OSError, subprocess.SubprocessError) as error:
        print(f"Container application deployment failed: {error}", file=sys.stderr)
        return 1
    print(f"{args.operation.capitalize()} completed: {args.app_id} ({args.release})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
