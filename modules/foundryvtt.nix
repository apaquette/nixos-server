{ config, lib, pkgs, foundryvtt, ... }:

let
  storage = import ./lib/storage.nix { inherit config; };
  applicationDataRoot =
    storage.mountPointForRole "applicationData" "Foundry VTT";

  dataDir = "${applicationDataRoot}/FoundryVTT";
in
{
  imports = [
    foundryvtt.nixosModules.foundryvtt
  ];

  services.foundryvtt = {
    enable = true;

    package =
      foundryvtt.packages.${pkgs.stdenv.hostPlatform.system}.foundryvtt_14;

    hostName = config.server.services.foundryvtt.hostname;
    dataDir = dataDir;

    port = 30000;

    minifyStaticFiles = true;

    proxyPort = 443;
    proxySSL = true;

    upnp = false;
  };

  server.services.foundryvtt.httpUpstream =
    lib.mkDefault
      "127.0.0.1:${toString config.services.foundryvtt.port}";

  systemd.services.foundryvtt.unitConfig.RequiresMountsFor = [
    applicationDataRoot
  ];
}
