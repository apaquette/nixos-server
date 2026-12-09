"""Run the deployment controller in a system-managed root service.

The Jenkins process has a deliberately restricted capability bounding set for
rootless image builds. sudo cannot restore capabilities removed from that
bounding set, so this launcher asks the system manager to execute the fixed
controller in a separate transient service with normal system-service
privileges. Only the controller's validated operation arguments are forwarded.
"""

from __future__ import annotations

import os
import subprocess
import sys


def build_command(
    arguments: list[str],
    *,
    systemd_run: str,
    python: str,
    helper: str,
    namespace: str,
    unit: str,
) -> list[str]:
    """Build an argv-only transient-service request; no shell is involved."""
    return [
        systemd_run,
        "--system",
        "--quiet",
        "--wait",
        "--pipe",
        "--collect",
        f"--unit={unit}",
        "--property=Type=exec",
        "--property=User=root",
        "--property=NoNewPrivileges=no",
        "--property=TimeoutStartSec=20min",
        "--setenv=HOME=/root",
        "--setenv=PATH=/run/current-system/sw/bin",
        f"--setenv=SITE_NAMESPACE={namespace}",
        "--",
        python,
        helper,
        *arguments,
    ]


def main(arguments: list[str] | None = None) -> int:
    if os.geteuid() != 0:
        print("Invoke this command through its restricted sudo rule.", file=sys.stderr)
        return 1

    required = {
        "CONTAINER_SERVICE_SYSTEMD_RUN": "systemd-run executable",
        "CONTAINER_SERVICE_PYTHON": "Python executable",
        "CONTAINER_SERVICE_HELPER": "deployment controller",
        "CONTAINER_SERVICE_NAMESPACE": "application DNS namespace",
    }
    missing = [description for name, description in required.items() if not os.environ.get(name)]
    if missing:
        print(
            "Deployment launcher is missing configuration: " + ", ".join(missing),
            file=sys.stderr,
        )
        return 1

    command = build_command(
        list(sys.argv[1:] if arguments is None else arguments),
        systemd_run=os.environ["CONTAINER_SERVICE_SYSTEMD_RUN"],
        python=os.environ["CONTAINER_SERVICE_PYTHON"],
        helper=os.environ["CONTAINER_SERVICE_HELPER"],
        namespace=os.environ["CONTAINER_SERVICE_NAMESPACE"],
        unit=f"container-service-deploy-{os.getpid()}",
    )
    try:
        return subprocess.run(command, check=False).returncode
    except OSError as error:
        print(f"Could not start the system deployment service: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
