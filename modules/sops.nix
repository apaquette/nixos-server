{ config, lib, ... }:

let
  ageKeyFile = config.server.secrets.ageKeyFile;
  ageKeyDirectory = builtins.dirOf ageKeyFile;
in
{
  sops.defaultSopsFile = config.server.secrets.sopsFile;

  sops.age.keyFile = ageKeyFile;

  # Make the same host identity available to the interactive SOPS CLI.
  # Access is limited to the dedicated group and the homelab administrator.
  users.groups.sops-editors = { };
  users.users.apaquette.extraGroups = [ "sops-editors" ];

  environment.sessionVariables.SOPS_AGE_KEY_FILE = ageKeyFile;

  # sops-nix needs the key only as root. After it has installed secrets,
  # grant the designated editor group read-only access to the identity.
  system.activationScripts.sopsAgeKeyPermissions =
    lib.stringAfter [ "setupSecrets" ] ''
      chgrp sops-editors ${lib.escapeShellArg ageKeyDirectory}
      chmod 0750 ${lib.escapeShellArg ageKeyDirectory}
      chgrp sops-editors ${lib.escapeShellArg ageKeyFile}
      chmod 0440 ${lib.escapeShellArg ageKeyFile}
    '';

  sops.secrets."namecheap-ddns-password" = {
    key = "namecheap/ddns_password";
    owner = "root";
    group = "ddclient-secrets";
    mode = "0440";
  };

  sops.secrets."jenkins-agent-secret" = {
    key = "jenkins/agent_secret";
    owner = "root";
    group = "root";
    mode = "0400";
  };

  # Rootful Podman uses this credential when the deployment controller pulls
  # private images. It is separate from Jenkins' rootless push credential.
  sops.secrets."ghcr-auth-json" = {
    key = "ghcr/auth_json";
    path = "/run/secrets/ghcr-auth.json";
    owner = "root";
    group = "root";
    mode = "0400";
  };

  sops.secrets."nextcloud-postgres-password" = {
    key = "nextcloud/postgres_password";
  };

  sops.secrets."immich-db-password" = {
    key = "immich/db_password";
  };

  sops.templates."beszel-agent.env" = {
    content = ''
    TOKEN=${config.sops.placeholder."beszel-agent-token"}
    '';
    owner = "root";
    group = "root";
    mode = "0400";
  };

  sops.secrets."smartd-ntfy-token" = {
    key = "smartd/ntfy_token";
  };

  sops.secrets."homepage-jellyfin-api-key" = {
    key = "homepage/jellyfin_api_key";
  };

  sops.secrets."homepage-sonarr-api-key" = {
    key = "homepage/sonarr_api_key";
  };

  sops.secrets."homepage-radarr-api-key" = {
    key = "homepage/radarr_api_key";
  };

  sops.secrets."homepage-qbittorrent-api-key" = {
    key = "homepage/qbittorrent_api_key";
  };

  sops.secrets."homepage-nextcloud-token" = {
    key = "homepage/nextcloud_token";
  };

  sops.secrets."homepage-immich-api-key" = {
    key = "homepage/immich_api_key";
  };

  sops.secrets."beszel-agent-token" = {
    key = "beszel/agent_token";
  };
sops.secrets."nextcloud-instanceid" = {
  key = "nextcloud/instanceid";
};

sops.secrets."nextcloud-passwordsalt" = {
  key = "nextcloud/passwordsalt";
};

sops.secrets."nextcloud-secret" = {
  key = "nextcloud/secret";
};
sops.secrets."restic-repository-password" = {
  key = "restic/repository_password";
  owner = "root";
  group = "root";
  mode = "0400";
};


  sops.secrets."restic-r2-access-key-id" = {
    key = "restic/r2_access_key_id";
    owner = "root";
    group = "root";
    mode = "0400";
  };

  sops.secrets."restic-r2-secret-access-key" = {
    key = "restic/r2_secret_access_key";
    owner = "root";
    group = "root";
    mode = "0400";
  };

  sops.secrets."restic-r2-repository-password" = {
    key = "restic/r2_repository_password";
    owner = "root";
    group = "root";
    mode = "0400";
  };

  sops.templates."restic-r2.env" = {
    content = ''
      AWS_ACCESS_KEY_ID=${config.sops.placeholder."restic-r2-access-key-id"}
      AWS_SECRET_ACCESS_KEY=${config.sops.placeholder."restic-r2-secret-access-key"}
    '';

    owner = "root";
    group = "root";
    mode = "0400";
  };


  environment.etc."smartd-ntfy-token".source =
    config.sops.secrets."smartd-ntfy-token".path;

  sops.templates."nextcloud.env" = {
    content = ''
      POSTGRES_PASSWORD=${config.sops.placeholder."nextcloud-postgres-password"}
    '';

    owner = "root";
    group = "root";
    mode = "0400";
  };

  sops.templates."immich.env" = {
    content = ''
      DB_PASSWORD=${config.sops.placeholder."immich-db-password"}
    '';

    owner = "root";
    group = "root";
    mode = "0400";
  };

  sops.templates."beszel.env" = {
    content = ''
      BESZEL_AGENT_TOKEN=${config.sops.placeholder."beszel-agent-token"}
    '';

    owner = "root";
    group = "root";
    mode = "0400";
  };

  sops.templates."homepage.env" = {
    content = ''
      HOMEPAGE_VAR_JELLYFIN_API_KEY=${config.sops.placeholder."homepage-jellyfin-api-key"}
      HOMEPAGE_VAR_SONARR_API_KEY=${config.sops.placeholder."homepage-sonarr-api-key"}
      HOMEPAGE_VAR_RADARR_API_KEY=${config.sops.placeholder."homepage-radarr-api-key"}
      HOMEPAGE_VAR_QBITTORRENT_API_KEY=${config.sops.placeholder."homepage-qbittorrent-api-key"}
      HOMEPAGE_VAR_NEXTCLOUD_TOKEN=${config.sops.placeholder."homepage-nextcloud-token"}
      HOMEPAGE_VAR_IMMICH_API_KEY=${config.sops.placeholder."homepage-immich-api-key"}
    '';

    owner = "root";
    group = "root";
    mode = "0400";
  };
sops.templates."nextcloud-secret.json" = {
  content = builtins.toJSON {
    instanceid = config.sops.placeholder."nextcloud-instanceid";
    passwordsalt = config.sops.placeholder."nextcloud-passwordsalt";
    secret = config.sops.placeholder."nextcloud-secret";
  };
};
}
