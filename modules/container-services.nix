{ config, lib, pkgs, ... }:

let
  namespace = config.server.applications.domain;

  deployContainerService = pkgs.writeScriptBin "deploy-container-service" ''
    #!${pkgs.runtimeShell}
    export CONTAINER_SERVICE_SYSTEMD_RUN=${lib.escapeShellArg "${pkgs.systemd}/bin/systemd-run"}
    export CONTAINER_SERVICE_PYTHON=${lib.escapeShellArg "${pkgs.python3}/bin/python"}
    export CONTAINER_SERVICE_HELPER=${lib.escapeShellArg "${../scripts/deploy_container_service.py}"}
    export CONTAINER_SERVICE_NAMESPACE=${lib.escapeShellArg namespace}
    exec ${pkgs.python3}/bin/python ${../scripts/deploy_container_service_launcher.py} "$@"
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

  # Only the isolated build agent can stage manifests and invoke the helper.
  # The Jenkins controller is deliberately excluded from this deployment group.
  users.groups.jenkins-deploy = { };
  users.users.jenkins-agent.extraGroups = [ "jenkins-deploy" ];

  # Rootful Podman --userns=auto allocates unique UID/GID ranges from the
  # dedicated "containers" system account. Its pool does not overlap either
  # the former controller range or the new agent's separate rootless range.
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
    "d /var/lib/container-service-deploy/incoming 2770 jenkins-agent jenkins-deploy - -"
    "d /etc/containers/systemd 0755 root root - -"
  ];

  services.caddy.extraConfig = lib.mkAfter ''
    import /var/lib/caddy/sites-enabled/*.caddy
  '';

  environment.systemPackages = [ deployContainerService ];

  # The agent may stage a JSON manifest, but cannot alter Quadlet units, Caddy
  # configuration, release metadata, or runtime data directly. Its only
  # privileged request launches the fixed controller in a transient root
  # service; the agent itself never receives the rootful Podman socket.
  security.sudo.extraRules = [
    {
      users = [ "jenkins-agent" ];
      commands = [
        {
          command = "/run/current-system/sw/bin/deploy-container-service";
          options = [ "NOPASSWD" ];
        }
      ];
    }
  ];
}
