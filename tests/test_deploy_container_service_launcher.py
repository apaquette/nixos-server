from __future__ import annotations

import unittest

from deploy_container_service_launcher import build_command


class DeploymentLauncherTests(unittest.TestCase):
    def test_runs_controller_in_a_separate_systemd_service(self) -> None:
        command = build_command(
            ["deploy", "demo", "a" * 64],
            systemd_run="/nix/store/systemd/bin/systemd-run",
            python="/nix/store/python/bin/python",
            helper="/nix/store/helper/deploy_container_service.py",
            namespace="apps.example.net",
            unit="container-service-deploy-1234",
        )

        self.assertEqual(command[:7], [
            "/nix/store/systemd/bin/systemd-run",
            "--system",
            "--quiet",
            "--wait",
            "--pipe",
            "--collect",
            "--unit=container-service-deploy-1234",
        ])
        self.assertIn("--property=Type=exec", command)
        self.assertIn("--property=User=root", command)
        self.assertIn("--property=NoNewPrivileges=no", command)
        self.assertIn("--property=TimeoutStartSec=20min", command)
        self.assertIn("--setenv=HOME=/root", command)
        self.assertIn("--setenv=PATH=/run/current-system/sw/bin", command)
        self.assertIn("--setenv=SITE_NAMESPACE=apps.example.net", command)
        separator = command.index("--")
        self.assertEqual(
            command[separator + 1:],
            [
                "/nix/store/python/bin/python",
                "/nix/store/helper/deploy_container_service.py",
                "deploy",
                "demo",
                "a" * 64,
            ],
        )

    def test_forwards_arguments_without_shell_interpretation(self) -> None:
        unusual_argument = "$(touch /tmp/should-not-run)"
        command = build_command(
            ["current", unusual_argument],
            systemd_run="/systemd-run",
            python="/python",
            helper="/helper.py",
            namespace="apps.example.net",
            unit="container-service-deploy-1234",
        )

        separator = command.index("--")
        self.assertEqual(command[separator + 1:], [
            "/python", "/helper.py", "current", unusual_argument
        ])


if __name__ == "__main__":
    unittest.main()
