{ lib, pkgs, ... }:

{
  # The licensed Foundry VTT archive is deliberately not distributed to CI.
  # Keep the service enabled and provide an inert package so the host's
  # remaining system closure can still be built and checked.
  services.foundryvtt.package = lib.mkForce (
    pkgs.writeShellScriptBin "foundryvtt" ''
      echo "Foundry VTT is unavailable in CI; use the licensed host package." >&2
      exit 1
    ''
  );
}
