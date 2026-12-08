{ config, lib, pkgs, ... }:

let
  namespace = config.server.applications.domain;
  helperSource = builtins.replaceStrings
    [ "SITE_NAMESPACE = \"apps.alexpaquette.dev\"" ]
    [ "SITE_NAMESPACE = ${builtins.toJSON namespace}" ]
    (builtins.readFile ../scripts/deploy_container_service.py);

  deployContainerService = pkgs.writeScriptBin "deploy-container-service" ''
    #!${pkgs.python3}/bin/python3
    ${helperSource}
  '';
in
{
  server.applications = {
    enable = true;
    domain = lib.mkDefault "apps.${config.server.network.publicDomain}";
    originHostname = lib.mkDefault "apps-origin";
  };

  assertions = [
    {
      assertion = namespace != null;
      message = "Application hosting requires server.applications.domain.";
    }
  ];

  # Rootful Podman is the production runtime. Quadlet generates systemd
  # services from root-managed files in /etc/containers/systemd.
  virtualisation.podman.enable = true;

  # Jenkins can write only deployment manifests to its staging directory.
  users.users.jenkins.extraGroups = [ "jenkins-deploy" ];

  # Rootful Podman --userns=auto allocates unique UID/GID ranges from the
  # dedicated "containers" subordinate-ID account. Jenkins has a separate
  # rootless range and must not share this allocation pool.
  users.groups.containers = { };
  users.users.containers = {
    isSystemUser = true;
    group = "containers";
    home = "/var/empty";
    createHome = false;
    subUidRanges = [
      {
        startUid = 200000;
        count = 1048576;
      }
    ];
    subGidRanges = [
      {
        startGid = 200000;
        count = 1048576;
      }
    ];
  };

  systemd.tmpfiles.rules = [
    "d /var/lib/container-apps 0755 root root - -"
    "d /var/lib/caddy/sites-enabled 0750 root caddy - -"
    "f /var/lib/caddy/sites-enabled/_empty.caddy 0640 root caddy - -"
    "d /var/lib/container-service-deploy 0750 root jenkins-deploy - -"
    "d /var/lib/container-service-deploy/incoming 2770 jenkins jenkins-deploy - -"
    "d /etc/containers/systemd 0755 root root - -"
  ];

  services.caddy.extraConfig = lib.mkAfter ''
    import /var/lib/caddy/sites-enabled/*.caddy
  '';

  environment.systemPackages = [ deployContainerService ];

  # Jenkins may stage a JSON deployment manifest, but cannot alter Quadlet
  # units, Caddy configuration, release metadata, or runtime data directly.
  security.sudo.extraRules = [
    {
      users = [ "jenkins" ];
      commands = [
        {
          command = "/run/current-system/sw/bin/deploy-container-service";
          options = [ "NOPASSWD" ];
        }
      ];
    }
  ];
}
