{ config, lib, helpers, ... }:

let
  storage = import ../modules/lib/storage.nix { inherit config; };
  applicationDataRoot =
    storage.mountPointForRole "applicationData" "Foundry VTT tests";
  expectedDataDir = "${applicationDataRoot}/FoundryVTT";
  foundryService = config.systemd.services.foundryvtt;
in
with helpers;

[
  (assertEqual
    "Foundry VTT service enabled"
    true
    config.services.foundryvtt.enable)

  (assertEqual
    "Foundry VTT package major version"
    "14"
    (lib.versions.major (lib.getVersion config.services.foundryvtt.package)))

  (assertEqual
    "Foundry VTT hostname follows the service contract"
    config.server.services.foundryvtt.hostname
    config.services.foundryvtt.hostName)

  (assertEqual
    "Foundry VTT port"
    30000
    config.services.foundryvtt.port)

  (assertEqual
    "Foundry VTT data directory uses the application-data volume"
    expectedDataDir
    config.services.foundryvtt.dataDir)

  (assertEqual
    "Foundry VTT static asset minification enabled"
    true
    config.services.foundryvtt.minifyStaticFiles)

  (assertEqual
    "Foundry VTT reverse-proxy port"
    443
    config.services.foundryvtt.proxyPort)

  (assertEqual
    "Foundry VTT reverse-proxy TLS enabled"
    true
    config.services.foundryvtt.proxySSL)

  (assertEqual
    "Foundry VTT UPnP disabled"
    false
    config.services.foundryvtt.upnp)

  (assertEqual
    "Foundry VTT service upstream is loopback-only"
    "127.0.0.1:30000"
    config.server.services.foundryvtt.httpUpstream)

  (assertEqual
    "Foundry VTT systemd service user"
    "foundryvtt"
    foundryService.serviceConfig.User)

  (assertEqual
    "Foundry VTT systemd service group"
    "foundryvtt"
    foundryService.serviceConfig.Group)

  (assertEqual
    "Foundry VTT system user exists"
    true
    config.users.users.foundryvtt.isSystemUser)

  (assertEqual
    "Foundry VTT system group exists"
    true
    (builtins.hasAttr "foundryvtt" config.users.groups))

  (assertContains
    "Foundry VTT service requires the persistent data mount"
    applicationDataRoot
    foundryService.unitConfig.RequiresMountsFor)

  (assertContains
    "Foundry VTT service can write to its custom data directory"
    config.services.foundryvtt.dataDir
    foundryService.serviceConfig.ReadWritePaths)

  (assertContains
    "Foundry VTT starts with the multi-user target"
    "multi-user.target"
    foundryService.wantedBy)
]
