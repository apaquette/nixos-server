{ config, pkgs, lib, unstable, ... }:
let
  storage = import ./lib/storage.nix { inherit config; };
  applicationDataRoot = storage.mountPointForRole "applicationData" "Nextcloud";

  nextcloud35 = unstable.nextcloud35.overrideAttrs (old: {
    version = "35.0.1";

    src = pkgs.fetchurl {
      url =
        "https://github.com/nextcloud-releases/server/releases/download/v35.0.1/nextcloud-35.0.1.tar.bz2";
      hash = "sha256-ftMF6IAZLYBLqDF5oZ3SIldnlgjWMWGmEc4/ipGNKqY=";
    };
  });
in
{
  services.nextcloud = {
    enable = true;

    package = nextcloud35;

    hostName = config.server.services.cloud.hostname;

    home = "/var/lib/nextcloud";
    datadir = "/var/lib/nextcloud";
    secretFile = config.sops.templates."nextcloud-secret.json".path;

    database.createLocally = false;

    config = {
      dbtype = "pgsql";
      dbname = "nextcloud";
      dbuser = "oc_admin";
      dbhost = "127.0.0.1:5432";
      dbpassFile = config.sops.secrets."nextcloud-postgres-password".path;

      adminuser = null;
      adminpassFile = null;
    };

    https = true;

    settings = {
      datadirectory = "${applicationDataRoot}/Nextcloud";

      trusted_domains = [
        config.server.services.cloud.hostname
      ];

      trusted_proxies = [
        config.server.network.lanAddress
      ];

      overwriteprotocol = "https";
      "overwrite.cli.url" = "https://${config.server.services.cloud.hostname}";
    };

    configureRedis = true;

    # Keep third-party app code in Nextcloud's persistent, writable App Store
    # path. Do not add the same app IDs to extraApps: exposing an app through
    # both nix-apps and store-apps can load duplicate PHP Composer autoloaders.
    extraApps = { };
    appstoreEnable = true;
  };

  users.users.nextcloud.extraGroups = [
    "www-data"
  ];

  systemd.tmpfiles.rules = [
    "f /var/lib/nextcloud/config/config.php 0640 nextcloud nextcloud - -"
  ];

  services.nginx.virtualHosts.${config.services.nextcloud.hostName} = {
    listen = lib.mkForce [
      {
        addr = "127.0.0.1";
        port = 8081;
      }
    ];
  };

  server.services.cloud.httpUpstream = lib.mkDefault "127.0.0.1:8081";

  services.postgresql = {
    enable = true;
    package = pkgs.postgresql_17;

    ensureDatabases = [
      "nextcloud"
    ];

    ensureUsers = [
      {
        name = "oc_admin";
      }
    ];
  };

  systemd.services.nextcloud-data-ownership = {
    description = "Normalize Nextcloud data directory ownership";

    unitConfig.RequiresMountsFor = [
      config.services.nextcloud.settings.datadirectory
    ];

    before = [
      "nextcloud-setup.service"
      "phpfpm-nextcloud.service"
    ];

    requiredBy = [
      "nextcloud-setup.service"
      "phpfpm-nextcloud.service"
    ];

    serviceConfig = {
      Type = "oneshot";
      ExecStart =
        "${pkgs.coreutils}/bin/chown -R nextcloud:nextcloud ${applicationDataRoot}/Nextcloud";
      RemainAfterExit = true;
    };
  };
}
