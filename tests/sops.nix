{ config, lib, helpers, ... }:

with helpers;

[
  (assertEqual
    "SOPS default file"
    config.server.secrets.sopsFile
    config.sops.defaultSopsFile)

  (assertEqual
    "SOPS age key file"
    config.server.secrets.ageKeyFile
    config.sops.age.keyFile)

  (assertEqual
    "Interactive SOPS CLI uses the host age identity"
    config.server.secrets.ageKeyFile
    config.environment.sessionVariables.SOPS_AGE_KEY_FILE)

  (assertEqual
    "SOPS editor group exists"
    true
    (builtins.hasAttr "sops-editors" config.users.groups))

  (assertEqual
    "Homelab administrator belongs to the SOPS editor group"
    true
    (builtins.elem "sops-editors" config.users.users.apaquette.extraGroups))

  (assertEqual
    "SOPS age key permissions are applied after secret installation"
    [ "setupSecrets" ]
    config.system.activationScripts.sopsAgeKeyPermissions.deps)

  (assertEqual
    "SOPS age key directory is traversable by the editor group"
    true
    (lib.hasInfix "chmod 0750" config.system.activationScripts.sopsAgeKeyPermissions.text))

  (assertEqual
    "SOPS age key is read-only for the editor group"
    true
    (lib.hasInfix "chmod 0440" config.system.activationScripts.sopsAgeKeyPermissions.text))

  (assertEqual
    "Host SOPS file is the configured decryption source"
    "homelab.yaml"
    (builtins.baseNameOf (toString config.sops.defaultSopsFile)))

  (assertEqual
    "Nextcloud SOPS key"
    "nextcloud/postgres_password"
    config.sops.secrets."nextcloud-postgres-password".key)

  (assertEqual
    "Immich SOPS key"
    "immich/db_password"
    config.sops.secrets."immich-db-password".key)

  (assertEqual
    "SMART notification SOPS key"
    "smartd/ntfy_token"
    config.sops.secrets."smartd-ntfy-token".key)

  (assertEqual
    "Jenkins inbound agent SOPS key"
    "jenkins/agent_secret"
    config.sops.secrets."jenkins-agent-secret".key)

  (assertEqual
    "Jenkins inbound agent secret permissions"
    { owner = "root"; group = "root"; mode = "0400"; }
    {
      owner = config.sops.secrets."jenkins-agent-secret".owner;
      group = config.sops.secrets."jenkins-agent-secret".group;
      mode = config.sops.secrets."jenkins-agent-secret".mode;
    })

  (helpers.assertEqual
    "Restic repository password SOPS key"
    "restic/repository_password"
    config.sops.secrets."restic-repository-password".key)
]
