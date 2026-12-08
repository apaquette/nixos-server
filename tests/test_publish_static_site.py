from __future__ import annotations

import io
import os
import tarfile
import tempfile
import unittest
from pathlib import Path

from publish_static_site import (
    DeploymentError,
    _extract_archive,
    caddy_site_config,
    deploy,
    rollback,
    validate_app_id,
    validate_commit,
)


class StaticSiteHelperTests(unittest.TestCase):
    def make_archive(self, path: Path, members: dict[str, bytes]) -> None:
        with tarfile.open(path, "w:gz") as archive:
            for name, content in members.items():
                info = tarfile.TarInfo(name)
                info.size = len(content)
                archive.addfile(info, io.BytesIO(content))

    def test_valid_identifier_and_commit(self) -> None:
        self.assertEqual(validate_app_id("project-manager"), "project-manager")
        self.assertEqual(validate_commit("a" * 40), "a" * 40)

    def test_invalid_application_identifiers_are_rejected(self) -> None:
        for value in ("", "../escape", "Project", "two.parts", "-leading", "trailing-", "releases"):
            with self.subTest(value=value), self.assertRaises(DeploymentError):
                validate_app_id(value)

    def test_invalid_commit_identifiers_are_rejected(self) -> None:
        for value in ("../bad", "ABCDEF1", "z" * 40, "a" * 6, "a" * 41):
            with self.subTest(value=value), self.assertRaises(DeploymentError):
                validate_commit(value)

    def test_caddy_config_uses_fixed_namespace_and_current_link(self) -> None:
        config = caddy_site_config("project-manager", Path("/srv/www/apps"))
        self.assertIn("project-manager.apps.alexpaquette.dev {", config)
        self.assertIn("root * /srv/www/apps/project-manager/current", config)
        self.assertIn("try_files {path} {path}/ /index.html", config)

    def test_archive_extracts_regular_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "site.tar.gz"
            destination = root / "release"
            destination.mkdir()
            self.make_archive(archive, {"index.html": b"site", "assets/app.js": b"ok"})
            _extract_archive(archive, destination)
            self.assertEqual((destination / "index.html").read_bytes(), b"site")
            self.assertEqual((destination / "assets/app.js").read_bytes(), b"ok")

    def test_archive_path_traversal_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "site.tar.gz"
            destination = root / "release"
            destination.mkdir()
            self.make_archive(archive, {"../escape.txt": b"no"})
            with self.assertRaisesRegex(DeploymentError, "unsafe path"):
                _extract_archive(archive, destination)
            self.assertFalse((root / "escape.txt").exists())

    def test_archive_symbolic_links_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "site.tar.gz"
            destination = root / "release"
            destination.mkdir()
            with tarfile.open(archive, "w:gz") as output:
                info = tarfile.TarInfo("index.html")
                info.type = tarfile.SYMTYPE
                info.linkname = "/etc/passwd"
                output.addfile(info)
            with self.assertRaisesRegex(DeploymentError, "regular files"):
                _extract_archive(archive, destination)

    def test_archive_requires_root_index_html(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "site.tar.gz"
            destination = root / "release"
            destination.mkdir()
            self.make_archive(archive, {"assets/app.js": b"no html"})
            with self.assertRaisesRegex(DeploymentError, "index.html"):
                _extract_archive(archive, destination)

    def test_deploy_registers_site_and_activates_release(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app_root, incoming, sites = root / "apps", root / "incoming", root / "sites"
            incoming.mkdir()
            commit = "a" * 40
            archive = incoming / f"project-manager-{commit}.tar.gz"
            self.make_archive(archive, {"index.html": b"first"})
            reloads: list[str] = []
            deploy(
                "project-manager", commit,
                app_root=app_root, incoming_root=incoming, sites_root=sites,
                owner_uid=os.getuid(), content_gid=os.getgid(),
                reload_caddy=lambda: reloads.append("reload"),
            )
            current = app_root / "project-manager" / "current"
            self.assertEqual(os.readlink(current), f"releases/{commit}")
            self.assertEqual((current / "index.html").read_bytes(), b"first")
            self.assertTrue((sites / "project-manager.caddy").is_file())
            self.assertEqual(reloads, ["reload"])
            self.assertFalse(archive.exists())

    def test_update_does_not_reload_caddy_and_rollback_switches_release(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app_root, incoming, sites = root / "apps", root / "incoming", root / "sites"
            incoming.mkdir()
            first, second = "a" * 40, "b" * 40
            self.make_archive(incoming / f"demo-{first}.tar.gz", {"index.html": b"first"})
            self.make_archive(incoming / f"demo-{second}.tar.gz", {"index.html": b"second"})
            reloads: list[str] = []
            kwargs = {
                "app_root": app_root, "incoming_root": incoming, "sites_root": sites,
                "owner_uid": os.getuid(), "content_gid": os.getgid(),
                "reload_caddy": lambda: reloads.append("reload"),
            }
            deploy("demo", first, **kwargs)
            deploy("demo", second, **kwargs)
            self.assertEqual(reloads, ["reload"])
            rollback("demo", first, app_root=app_root, content_gid=os.getgid())
            current = app_root / "demo" / "current"
            self.assertEqual(os.readlink(current), f"releases/{first}")
            self.assertEqual((current / "index.html").read_bytes(), b"first")

    def test_failed_initial_reload_removes_new_site_and_current_link(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app_root, incoming, sites = root / "apps", root / "incoming", root / "sites"
            incoming.mkdir()
            commit = "a" * 40
            self.make_archive(incoming / f"demo-{commit}.tar.gz", {"index.html": b"no"})
            calls = 0

            def failing_reload() -> None:
                nonlocal calls
                calls += 1
                raise DeploymentError("simulated reload failure")

            with self.assertRaisesRegex(DeploymentError, "reload failure"):
                deploy(
                    "demo", commit, app_root=app_root, incoming_root=incoming, sites_root=sites,
                    owner_uid=os.getuid(), content_gid=os.getgid(), reload_caddy=failing_reload,
                )
            self.assertFalse((app_root / "demo" / "current").is_symlink())
            self.assertFalse((sites / "demo.caddy").exists())
            self.assertEqual(calls, 2)



    def test_retention_keeps_five_releases_including_current(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app_root, incoming, sites = root / "apps", root / "incoming", root / "sites"
            incoming.mkdir()
            arguments = {
                "app_root": app_root, "incoming_root": incoming, "sites_root": sites,
                "owner_uid": os.getuid(), "content_gid": os.getgid(),
                "reload_caddy": lambda: None,
            }
            commits = [f"{value:x}" * 40 for value in range(1, 7)]
            for commit in commits:
                self.make_archive(
                    incoming / f"demo-{commit}.tar.gz",
                    {"index.html": commit.encode("ascii")},
                )
                deploy("demo", commit, **arguments)

            releases = list((app_root / "demo" / "releases").iterdir())
            self.assertEqual(len(releases), 5)
            self.assertEqual(
                os.readlink(app_root / "demo" / "current"),
                f"releases/{commits[-1]}",
            )


    def test_archive_rejects_excessive_directory_entries(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "site.tar.gz"
            destination = root / "release"
            destination.mkdir()
            with tarfile.open(archive, "w:gz") as output:
                for index in range(20_001):
                    info = tarfile.TarInfo(f"directory-{index}")
                    info.type = tarfile.DIRTYPE
                    output.addfile(info)
            with self.assertRaisesRegex(DeploymentError, "too many entries"):
                _extract_archive(archive, destination)

    def test_failed_update_preserves_the_active_release(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app_root, incoming, sites = root / "apps", root / "incoming", root / "sites"
            incoming.mkdir()
            first, second = "a" * 40, "b" * 40
            self.make_archive(incoming / f"demo-{first}.tar.gz", {"index.html": b"first"})
            deploy(
                "demo", first,
                app_root=app_root, incoming_root=incoming, sites_root=sites,
                owner_uid=os.getuid(), content_gid=os.getgid(),
                reload_caddy=lambda: None,
            )

            bad_archive = incoming / f"demo-{second}.tar.gz"
            self.make_archive(bad_archive, {"../outside.txt": b"unsafe"})
            with self.assertRaises(DeploymentError):
                deploy(
                    "demo", second,
                    app_root=app_root, incoming_root=incoming, sites_root=sites,
                    owner_uid=os.getuid(), content_gid=os.getgid(),
                    reload_caddy=lambda: None,
                )

            current = app_root / "demo" / "current"
            self.assertEqual(os.readlink(current), f"releases/{first}")
            self.assertEqual((current / "index.html").read_bytes(), b"first")

    def test_current_symlink_rejects_targets_outside_release_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app_root, incoming, sites = root / "apps", root / "incoming", root / "sites"
            app_directory = app_root / "demo"
            (app_directory / "releases").mkdir(parents=True)
            incoming.mkdir()
            sites.mkdir()
            commit = "a" * 40
            self.make_archive(incoming / f"demo-{commit}.tar.gz", {"index.html": b"content"})
            (app_directory / "current").symlink_to("/etc")

            with self.assertRaisesRegex(DeploymentError, "managed release"):
                deploy(
                    "demo", commit,
                    app_root=app_root,
                    incoming_root=incoming,
                    sites_root=sites,
                    owner_uid=os.getuid(),
                    content_gid=os.getgid(),
                    reload_caddy=lambda: None,
                )

            self.assertEqual(os.readlink(app_directory / "current"), "/etc")
            self.assertFalse((sites / "demo.caddy").exists())

if __name__ == "__main__":
    unittest.main()
