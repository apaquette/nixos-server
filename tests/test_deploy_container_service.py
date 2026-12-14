from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deploy_container_service import (
    DeploymentError,
    PODMAN,
    PODMAN_AUTH_FILE,
    caddy_service_config,
    current,
    deploy,
    _prune_releases,
    quadlet_config,
    rollback,
    undeploy,
    service_unit_name,
    validate_manifest,
    _pull_image,
    main,
)


class ContainerServiceHelperTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.app_root = self.root / "apps"
        self.incoming = self.root / "incoming"
        self.quadlets = self.root / "quadlets"
        self.sites = self.root / "sites"
        self.incoming.mkdir()
        self.app_root.mkdir()
        self.quadlets.mkdir()
        self.sites.mkdir()
        self.owner_uid = os.getuid()
        self.group_gid = os.getgid()
        self.caddy_gid = os.getgid()
        self.commands: list[list[str]] = []
        self.pulled: list[str] = []

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_pull_image_uses_sops_managed_auth_file(self) -> None:
        image = f"ghcr.io/apaquette/demo@sha256:{'a' * 64}"
        with patch("deploy_container_service.Path.is_file", return_value=True):
            with patch("deploy_container_service._run_command") as run_command:
                _pull_image(image)

        run_command.assert_called_once_with(
            [PODMAN, "pull", "--authfile", PODMAN_AUTH_FILE, image]
        )

    def test_pull_image_fails_clearly_when_auth_file_is_missing(self) -> None:
        image = f"ghcr.io/apaquette/demo@sha256:{'a' * 64}"
        with patch("deploy_container_service.Path.is_file", return_value=False):
            with patch("deploy_container_service._run_command") as run_command:
                with self.assertRaisesRegex(DeploymentError, "GHCR authentication file is missing"):
                    _pull_image(image)

        run_command.assert_not_called()

    def test_current_command_succeeds_without_an_active_release(self) -> None:
        with patch("deploy_container_service.os.geteuid", return_value=0), patch(
            "deploy_container_service.current", return_value=None
        ):
            self.assertEqual(main(["current", "demo"]), 0)

    @staticmethod
    def digest(letter: str) -> str:
        return letter * 64

    def manifest(self, *, host_port: int = 20001, letter: str = "a", **overrides: object) -> dict:
        value = {
            "image": f"ghcr.io/apaquette/demo@sha256:{self.digest(letter)}",
            "container_port": 8080,
            "host_port": host_port,
            "health_path": "/health",
            "persistent_data": False,
        }
        value.update(overrides)
        return value

    def stage(self, manifest: dict, app_id: str = "demo") -> tuple[str, Path]:
        content = json.dumps(manifest, sort_keys=True, indent=2) + "\n"
        release = hashlib.sha256(content.encode("utf-8")).hexdigest()
        path = self.incoming / f"{app_id}-{release}.json"
        path.write_text(content, encoding="utf-8")
        return release, path

    def deploy_kwargs(self) -> dict:
        return {
            "app_root": self.app_root,
            "incoming_root": self.incoming,
            "quadlet_root": self.quadlets,
            "sites_root": self.sites,
            "owner_uid": self.owner_uid,
            "group_gid": self.group_gid,
            "caddy_gid": self.caddy_gid,
            "pull_image": lambda image: self.pulled.append(image),
            "run_command": lambda command: self.commands.append(command),
        }

    def test_service_unit_uses_a_reserved_platform_prefix(self) -> None:
        self.assertEqual(service_unit_name("demo"), "application-demo")
        self.assertEqual(service_unit_name("jenkins"), "application-jenkins")

    def test_manifest_accepts_digest_pinned_http_service(self) -> None:
        value = validate_manifest("demo", self.manifest())
        self.assertEqual(value["hostname"], "demo.apps.alexpaquette.dev")
        self.assertEqual(value["container_port"], 8080)
        self.assertEqual(value["host_port"], 20001)

    def test_manifest_rejects_mutable_image_tag(self) -> None:
        value = self.manifest()
        value["image"] = "ghcr.io/apaquette/demo:latest"
        with self.assertRaisesRegex(DeploymentError, "sha256 digest"):
            validate_manifest("demo", value)

    def test_manifest_derives_hostname_from_app_id_and_namespace(self) -> None:
        value = validate_manifest("demo", self.manifest(), namespace="apps.example.net")
        self.assertEqual(value["hostname"], "demo.apps.example.net")

    def test_manifest_rejects_hostname_override(self) -> None:
        with self.assertRaisesRegex(DeploymentError, "Unsupported manifest fields"):
            validate_manifest("demo", self.manifest(hostname="example.com"))

    def test_generated_config_accepts_only_the_derived_hostname(self) -> None:
        manifest = validate_manifest("demo", self.manifest())
        self.assertIn("demo.apps.alexpaquette.dev {", caddy_service_config("demo", manifest))
        self.assertIn("ContainerName=application-demo", quadlet_config("demo", manifest))

        manifest["hostname"] = "attacker.example.net"
        with self.assertRaisesRegex(DeploymentError, "Derived hostname"):
            caddy_service_config("demo", manifest)

    def test_manifest_rejects_caddy_injection_in_health_path(self) -> None:
        for health_path in ("/health\nrespond 200", "/../etc/passwd", "health", "/{host}"):
            with self.subTest(health_path=health_path):
                value = self.manifest(health_path=health_path)
                with self.assertRaises(DeploymentError):
                    validate_manifest("demo", value)

    def test_manifest_rejects_unsupported_fields(self) -> None:
        with self.assertRaisesRegex(DeploymentError, "Unsupported manifest fields"):
            validate_manifest("demo", self.manifest(arbitrary_mount="/"))

    def test_manifest_rejects_invalid_ports_and_persistence_settings(self) -> None:
        for overrides in (
            {"container_port": True},
            {"container_port": 0},
            {"host_port": 8080},
            {"host_port": 30000},
            {"persistent_data": 1},
        ):
            with self.subTest(overrides=overrides), self.assertRaises(DeploymentError):
                validate_manifest("demo", self.manifest(**overrides))

    def test_quadlet_binds_only_to_loopback_and_sets_resource_limits(self) -> None:
        config = quadlet_config("demo", self.manifest(persistent_data=True))
        self.assertIn("Image=ghcr.io/apaquette/demo@sha256:" + self.digest("a"), config)
        self.assertIn("PublishPort=127.0.0.1:20001:8080", config)
        self.assertIn("ContainerName=application-demo", config)
        self.assertIn("UserNS=auto", config)
        self.assertIn("Pull=never", config)
        self.assertIn("NoNewPrivileges=true", config)
        self.assertIn("DropCapability=ALL", config)
        self.assertIn("/var/lib/container-apps/demo/data:/data:U", config)
        self.assertIn("MemoryMax=512M", config)
        self.assertIn("CPUQuota=100%", config)
        self.assertIn("Restart=always", config)

    def test_caddy_config_uses_proxy_and_active_health_check(self) -> None:
        config = caddy_service_config("demo", self.manifest())
        self.assertIn("demo.apps.alexpaquette.dev {", config)
        self.assertIn("reverse_proxy 127.0.0.1:20001", config)
        self.assertIn("health_uri /health", config)
        self.assertIn("health_interval 15s", config)

    def test_caddy_config_omits_health_checks_when_not_configured(self) -> None:
        config = caddy_service_config("demo", self.manifest(health_path=None))
        self.assertIn("reverse_proxy 127.0.0.1:20001", config)
        self.assertNotIn("health_uri", config)

    def test_deploy_pulls_image_writes_quadlet_and_registers_caddy_route(self) -> None:
        manifest = self.manifest()
        release, staged = self.stage(manifest)
        deploy("demo", release, **self.deploy_kwargs())

        self.assertEqual(current("demo", app_root=self.app_root), release)
        self.assertEqual(
            (self.app_root / "demo" / "current").readlink().as_posix(),
            f"releases/{release}.json",
        )
        release_path = self.app_root / "demo" / "releases" / f"{release}.json"
        stored_bytes = release_path.read_bytes()
        self.assertEqual(hashlib.sha256(stored_bytes).hexdigest(), release)
        self.assertEqual(json.loads(stored_bytes), manifest)
        self.assertTrue((self.quadlets / "application-demo.container").is_file())
        self.assertTrue((self.sites / "demo.caddy").is_file())
        self.assertIn("PublishPort=127.0.0.1:20001:8080", (self.quadlets / "application-demo.container").read_text())
        self.assertIn("reverse_proxy 127.0.0.1:20001", (self.sites / "demo.caddy").read_text())
        self.assertFalse(staged.exists())
        self.assertEqual(self.pulled, [manifest["image"]])
        self.assertEqual(
            [command[1:] for command in self.commands],
            [["daemon-reload"], ["restart", "application-demo.service"], ["reload", "caddy"]],
        )

    def test_persistent_data_directory_is_prepared_for_podman_user_namespace(self) -> None:
        manifest = self.manifest(persistent_data=True)
        release, _ = self.stage(manifest)
        deploy("demo", release, **self.deploy_kwargs())

        data_directory = self.app_root / "demo" / "data"
        self.assertTrue(data_directory.is_dir())
        self.assertEqual(data_directory.stat().st_uid, self.owner_uid)
        self.assertEqual(data_directory.stat().st_gid, self.group_gid)
        self.assertEqual(data_directory.stat().st_mode & 0o777, 0o750)

    def test_image_pull_failure_does_not_record_a_release(self) -> None:
        manifest = self.manifest()
        release, _ = self.stage(manifest)
        options = self.deploy_kwargs()

        def fail_pull(image: str) -> None:
            raise DeploymentError("registry unavailable")

        options["pull_image"] = fail_pull
        with self.assertRaisesRegex(DeploymentError, "registry unavailable"):
            deploy("demo", release, **options)

        self.assertFalse((self.app_root / "demo" / "releases" / f"{release}.json").exists())
        self.assertIsNone(current("demo", app_root=self.app_root))

    def test_manifest_symlinks_are_rejected(self) -> None:
        manifest = self.manifest()
        raw = json.dumps(manifest, sort_keys=True, indent=2) + "\n"
        release = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        target = self.root / "outside.json"
        target.write_text(raw, encoding="utf-8")
        (self.incoming / f"demo-{release}.json").symlink_to(target)
        with self.assertRaises((DeploymentError, OSError)):
            deploy("demo", release, **self.deploy_kwargs())

    def test_duplicate_host_port_is_rejected(self) -> None:
        (self.quadlets / "application-other.container").write_text(
            "[Container]\nPublishPort=127.0.0.1:20001:8080\n",
            encoding="utf-8",
        )
        release, _ = self.stage(self.manifest())
        with self.assertRaisesRegex(DeploymentError, "already assigned"):
            deploy("demo", release, **self.deploy_kwargs())

    def test_update_and_rollback_restore_previous_image_and_route(self) -> None:
        first_manifest = self.manifest(host_port=20001, letter="a")
        second_manifest = self.manifest(host_port=20002, letter="b")
        first, _ = self.stage(first_manifest)
        deploy("demo", first, **self.deploy_kwargs())
        second, _ = self.stage(second_manifest)
        deploy("demo", second, **self.deploy_kwargs())

        rollback(
            "demo",
            first,
            app_root=self.app_root,
            quadlet_root=self.quadlets,
            sites_root=self.sites,
            owner_uid=self.owner_uid,
            group_gid=self.group_gid,
            caddy_gid=self.caddy_gid,
            pull_image=lambda image: self.pulled.append(image),
            run_command=lambda command: self.commands.append(command),
        )

        self.assertEqual(current("demo", app_root=self.app_root), first)
        quadlet = (self.quadlets / "application-demo.container").read_text(encoding="utf-8")
        site = (self.sites / "demo.caddy").read_text(encoding="utf-8")
        self.assertIn(self.digest("a"), quadlet)
        self.assertIn("127.0.0.1:20001:8080", quadlet)
        self.assertIn("127.0.0.1:20001", site)
        self.assertEqual(
            self.pulled,
            [first_manifest["image"], second_manifest["image"], first_manifest["image"]],
        )

    def test_rollback_rejects_modified_active_quadlet(self) -> None:
        first, _ = self.stage(self.manifest(host_port=20001, letter="a"))
        deploy("demo", first, **self.deploy_kwargs())
        second, _ = self.stage(self.manifest(host_port=20002, letter="b"))
        deploy("demo", second, **self.deploy_kwargs())

        quadlet = self.quadlets / "application-demo.container"
        quadlet.write_text(quadlet.read_text(encoding="utf-8") + "# manual change\n", encoding="utf-8")
        pulls_before_rollback = len(self.pulled)

        with self.assertRaisesRegex(DeploymentError, "Existing Quadlet differs"):
            rollback(
                "demo",
                first,
                app_root=self.app_root,
                quadlet_root=self.quadlets,
                sites_root=self.sites,
                owner_uid=self.owner_uid,
                group_gid=self.group_gid,
                caddy_gid=self.caddy_gid,
                pull_image=lambda image: self.pulled.append(image),
                run_command=lambda command: self.commands.append(command),
            )

        self.assertEqual(current("demo", app_root=self.app_root), second)
        self.assertEqual(len(self.pulled), pulls_before_rollback)

    def test_undeploy_removes_service_route_but_preserves_data_and_history(self) -> None:
        manifest = self.manifest(persistent_data=True)
        release, _ = self.stage(manifest)
        deploy("demo", release, **self.deploy_kwargs())

        data_file = self.app_root / "demo" / "data" / "state.db"
        data_file.write_text("persistent application state", encoding="utf-8")
        undeploy(
            "demo",
            app_root=self.app_root,
            quadlet_root=self.quadlets,
            sites_root=self.sites,
            owner_uid=self.owner_uid,
            group_gid=self.group_gid,
            caddy_gid=self.caddy_gid,
            run_command=lambda command: self.commands.append(command),
        )

        self.assertIsNone(current("demo", app_root=self.app_root))
        self.assertFalse((self.quadlets / "application-demo.container").exists())
        self.assertFalse((self.sites / "demo.caddy").exists())
        self.assertTrue(data_file.is_file())
        self.assertTrue((self.app_root / "demo" / "releases" / f"{release}.json").is_file())
        self.assertEqual(
            [command[1:] for command in self.commands[-3:]],
            [
                ["stop", "application-demo.service"],
                ["daemon-reload"],
                ["reload", "caddy"],
            ],
        )

    def test_failed_first_activation_removes_new_service_and_route(self) -> None:
        release, _ = self.stage(self.manifest())
        failed = False

        def fail_first_restart(command: list[str]) -> None:
            nonlocal failed
            self.commands.append(command)
            if command[1:3] == ["restart", "application-demo.service"] and not failed:
                failed = True
                raise DeploymentError("simulated service failure")

        options = self.deploy_kwargs()
        options["run_command"] = fail_first_restart
        with self.assertRaisesRegex(DeploymentError, "simulated service failure"):
            deploy("demo", release, **options)

        self.assertIsNone(current("demo", app_root=self.app_root))
        self.assertFalse((self.quadlets / "application-demo.container").exists())
        self.assertFalse((self.sites / "demo.caddy").exists())
        self.assertFalse((self.app_root / "demo" / "releases" / f"{release}.json").exists())

    def test_failed_update_restores_previous_working_release(self) -> None:
        first, _ = self.stage(self.manifest(host_port=20001, letter="a"))
        deploy("demo", first, **self.deploy_kwargs())
        second, _ = self.stage(self.manifest(host_port=20002, letter="b"))
        failed_new_restart = False

        def fail_new_restart(command: list[str]) -> None:
            nonlocal failed_new_restart
            self.commands.append(command)
            if command[1:3] == ["restart", "application-demo.service"] and not failed_new_restart:
                failed_new_restart = True
                raise DeploymentError("new image failed to start")

        options = self.deploy_kwargs()
        options["run_command"] = fail_new_restart
        with self.assertRaisesRegex(DeploymentError, "new image failed to start"):
            deploy("demo", second, **options)

        self.assertEqual(current("demo", app_root=self.app_root), first)
        self.assertIn(self.digest("a"), (self.quadlets / "application-demo.container").read_text())
        self.assertIn("127.0.0.1:20001", (self.sites / "demo.caddy").read_text())
        self.assertFalse((self.app_root / "demo" / "releases" / f"{second}.json").exists())

    def test_failed_recovery_keeps_manifest_for_the_current_release(self) -> None:
        first, _ = self.stage(self.manifest(host_port=20001, letter="a"))
        deploy("demo", first, **self.deploy_kwargs())
        second, _ = self.stage(self.manifest(host_port=20002, letter="b"))
        restart_attempts = 0

        def fail_activation_and_recovery(command: list[str]) -> None:
            nonlocal restart_attempts
            self.commands.append(command)
            if command[1:] == ["restart", "application-demo.service"]:
                restart_attempts += 1
                if restart_attempts <= 2:
                    raise DeploymentError("simulated restart failure")

        options = self.deploy_kwargs()
        options["run_command"] = fail_activation_and_recovery
        with self.assertRaisesRegex(DeploymentError, "restoring the previous application also failed"):
            deploy("demo", second, **options)

        # Recovery switched the current pointer back before its service restart failed.
        # Keep the failed release manifest for diagnosis.
        self.assertEqual(current("demo", app_root=self.app_root), first)
        self.assertTrue((self.app_root / "demo" / "releases" / f"{second}.json").is_file())

    def test_failed_caddy_reload_restores_previous_working_release(self) -> None:
        first, _ = self.stage(self.manifest(host_port=20001, letter="a"))
        deploy("demo", first, **self.deploy_kwargs())
        second, _ = self.stage(self.manifest(host_port=20002, letter="b"))
        failed_reload = False

        def fail_caddy_reload_once(command: list[str]) -> None:
            nonlocal failed_reload
            self.commands.append(command)
            if command[1:] == ["reload", "caddy"] and not failed_reload:
                failed_reload = True
                raise DeploymentError("simulated Caddy reload failure")

        options = self.deploy_kwargs()
        options["run_command"] = fail_caddy_reload_once
        with self.assertRaisesRegex(DeploymentError, "simulated Caddy reload failure"):
            deploy("demo", second, **options)

        self.assertEqual(current("demo", app_root=self.app_root), first)
        self.assertIn(self.digest("a"), (self.quadlets / "application-demo.container").read_text())
        self.assertIn("127.0.0.1:20001", (self.sites / "demo.caddy").read_text())
        self.assertFalse((self.app_root / "demo" / "releases" / f"{second}.json").exists())
        self.assertEqual(
            [command[1:] for command in self.commands[-3:]],
            [
                ["daemon-reload"],
                ["restart", "application-demo.service"],
                ["reload", "caddy"],
            ],
        )

    def test_failed_undeploy_restores_the_active_application(self) -> None:
        manifest = self.manifest(persistent_data=True)
        release, _ = self.stage(manifest)
        deploy("demo", release, **self.deploy_kwargs())
        failed_reload = False

        def fail_caddy_reload_once(command: list[str]) -> None:
            nonlocal failed_reload
            self.commands.append(command)
            if command[1:] == ["reload", "caddy"] and not failed_reload:
                failed_reload = True
                raise DeploymentError("simulated Caddy reload failure")

        with self.assertRaisesRegex(DeploymentError, "previous deployment was restored"):
            undeploy(
                "demo",
                app_root=self.app_root,
                quadlet_root=self.quadlets,
                sites_root=self.sites,
                owner_uid=self.owner_uid,
                group_gid=self.group_gid,
                caddy_gid=self.caddy_gid,
                pull_image=lambda image: self.pulled.append(image),
                run_command=fail_caddy_reload_once,
            )

        self.assertEqual(current("demo", app_root=self.app_root), release)
        self.assertEqual(self.pulled, [manifest["image"], manifest["image"]])
        self.assertTrue((self.quadlets / "application-demo.container").is_file())
        self.assertTrue((self.sites / "demo.caddy").is_file())
        self.assertTrue((self.app_root / "demo" / "data").is_dir())
        self.assertIn(
            ["/run/current-system/sw/bin/systemctl", "restart", "application-demo.service"],
            self.commands,
        )

    def test_retention_keeps_previous_active_release_for_post_deploy_rollback(self) -> None:
        releases = self.app_root / "demo" / "releases"
        releases.mkdir(parents=True)
        previous = "a" * 64
        current_release = "f" * 64
        for index in range(6):
            release = f"{index + 1:x}" * 64
            path = releases / f"{release}.json"
            path.write_text("{}", encoding="utf-8")
            os.utime(path, (index + 1, index + 1))
        for release in (previous, current_release):
            path = releases / f"{release}.json"
            path.write_text("{}", encoding="utf-8")
            os.utime(path, (0, 0))

        _prune_releases(releases, current_release, previous)

        retained = {path.stem for path in releases.glob("*.json")}
        self.assertIn(current_release, retained)
        self.assertIn(previous, retained)
        self.assertEqual(len(retained), 5)

    def test_release_identifier_must_match_the_staged_manifest_hash(self) -> None:
        release, _ = self.stage(self.manifest())
        deploy("demo", release, **self.deploy_kwargs())

        replacement = self.manifest(host_port=20002)
        staged = self.incoming / f"demo-{release}.json"
        staged.write_text(
            json.dumps(replacement, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(DeploymentError, "SHA-256 does not match"):
            deploy("demo", release, **self.deploy_kwargs())

    def test_managed_application_directory_symlink_is_rejected(self) -> None:
        release, _ = self.stage(self.manifest())
        (self.app_root / "demo").symlink_to(self.root)
        with self.assertRaisesRegex(DeploymentError, "symbolic link"):
            deploy("demo", release, **self.deploy_kwargs())


if __name__ == "__main__":
    unittest.main()
