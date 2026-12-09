"""Launch the privileged deployment controller outside Jenkins' capability sandbox."""

from __future__ import annotations


def build_command(
    arguments: list[str],
    *,
    systemd_run: str,
    python: str,
    helper: str,
    namespace: str,
    unit: str,
) -> list[str]:
    # Legacy behaviour: execute the controller in the restricted caller context.
    return [python, helper, *arguments]
