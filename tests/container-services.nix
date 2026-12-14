{ config, lib, pkgs, helpers, ... }:

let
  deploymentPipeline = builtins.readFile ../examples/Jenkinsfile.container-service;
  deploymentLauncher = builtins.readFile ../scripts/deploy_container_service_launcher.py;
in
with helpers;

[
  (assertEqual "Application deployment namespace is enabled" true config.server.applications.enable)
  (assertEqual "Application hostname namespace" "apps.alexpaquette.dev" config.server.applications.domain)
  (assertEqual "Application Dynamic DNS origin" "apps-origin" config.server.applications.originHostname)

  (assertEqual "Podman runtime is enabled" true config.virtualisation.podman.enable)

  (assertEqual
    "GHCR pull auth file is provisioned as a root-only SOPS secret"
    {
      key = "ghcr/auth_json";
      path = "/run/secrets/ghcr-auth.json";
      owner = "root";
      group = "root";
      mode = "0400";
    }
    (lib.getAttrs
      [ "key" "path" "owner" "group" "mode" ]
      config.sops.secrets."ghcr-auth-json"))

  (assertEqual
    "Jenkins staging group exists without a separate user"
    true
    (builtins.hasAttr "jenkins-deploy" config.users.groups
      && !(builtins.hasAttr "jenkins-deploy" config.users.users)))

  (assertContains
    "Only the build agent can stage application deployment manifests"
    "jenkins-deploy"
    config.users.users.jenkins-agent.extraGroups)

  (assertEqual
    "Controller cannot stage application deployment manifests"
    false
    (builtins.elem "jenkins-deploy" config.users.users.jenkins.extraGroups))

  (assertEqual
    "Caddy imports container application routes"
    true
    (lib.hasInfix
      "import /var/lib/caddy/sites-enabled/*.caddy"
      config.services.caddy.extraConfig))

  (assertContains
    "Caddy application route directory is provisioned"
    "d /var/lib/caddy/sites-enabled 0750 root caddy - -"
    config.systemd.tmpfiles.rules)

  (assertContains
    "Container application root is provisioned"
    "d /var/lib/container-apps 0755 root root - -"
    config.systemd.tmpfiles.rules)

  (assertContains
    "Container deployment staging area is owned by the build agent"
    "d /var/lib/container-service-deploy/incoming 2770 jenkins-agent jenkins-deploy - -"
    config.systemd.tmpfiles.rules)

  (assertContains
    "Rootful Quadlet directory is provisioned"
    "d /etc/containers/systemd 0755 root root - -"
    config.systemd.tmpfiles.rules)

  (assertEqual
    "Rootful Podman auto namespace has its dedicated allocation account"
    true
    (config.users.users.containers.isSystemUser
      && config.users.users.containers.group == "containers"
      && config.users.users.containers.home == "/var/empty"
      && !config.users.users.containers.createHome))

  (assertEqual
    "Rootful Podman auto namespace uses its own subordinate UID pool"
    [ { startUid = 200000; count = 1048576; } ]
    config.users.users.containers.subUidRanges)

  (assertEqual
    "Rootful Podman auto namespace uses its own subordinate GID pool"
    [ { startGid = 200000; count = 1048576; } ]
    config.users.users.containers.subGidRanges)

  (assertEqual
    "Rootless build agent and rootful Podman UID pools do not overlap"
    true
    ((builtins.head config.users.users.jenkins-agent.subUidRanges).startUid
      + (builtins.head config.users.users.jenkins-agent.subUidRanges).count
      <= (builtins.head config.users.users.containers.subUidRanges).startUid
      || (builtins.head config.users.users.jenkins-agent.subUidRanges).startUid
        >= (builtins.head config.users.users.containers.subUidRanges).startUid
          + (builtins.head config.users.users.containers.subUidRanges).count))

  (assertEqual
    "Rootless build agent and rootful Podman GID pools do not overlap"
    true
    ((builtins.head config.users.users.jenkins-agent.subGidRanges).startGid
      + (builtins.head config.users.users.jenkins-agent.subGidRanges).count
      <= (builtins.head config.users.users.containers.subGidRanges).startGid
      || (builtins.head config.users.users.jenkins-agent.subGidRanges).startGid
        >= (builtins.head config.users.users.containers.subGidRanges).startGid
          + (builtins.head config.users.users.containers.subGidRanges).count))

  (assertEqual
    "Container deployment helper is installed in the system profile"
    true
    (builtins.any
      (package: lib.getName package == "deploy-container-service")
      config.environment.systemPackages))

  (assertEqual
    "Application hostnames are not embedded in the NixOS virtual-host map"
    false
    (builtins.hasAttr
      "example.apps.alexpaquette.dev"
      config.services.caddy.virtualHosts))

  (assertEqual
    "Jenkins deployment pipeline selects the isolated build agent"
    true
    (lib.hasInfix "agent { label 'homelab-podman' }" deploymentPipeline
      && !(lib.hasInfix "agent any" deploymentPipeline)))

  (assertEqual
    "Jenkins deployment pipeline resolves sudo through the NixOS wrapper path"
    true
    (lib.hasInfix "SUDO = '/run/wrappers/bin/sudo'" deploymentPipeline
      && !(lib.hasInfix "sudo -n" deploymentPipeline)))

  (assertEqual
    "Jenkins deployment launcher delegates execution to the system manager"
    true
    (lib.hasInfix "\"--system\"" deploymentLauncher
      && lib.hasInfix "\"--wait\"" deploymentLauncher
      && lib.hasInfix "\"--pipe\"" deploymentLauncher
      && lib.hasInfix "\"--collect\"" deploymentLauncher))

  (assertEqual
    "Only the build agent receives the named container deployment helper"
    true
    (builtins.any
      (rule:
        builtins.elem "jenkins-agent" (rule.users or [ ])
        && !(builtins.elem "jenkins" (rule.users or [ ]))
        && builtins.any
          (command:
            lib.hasInfix
              "/run/current-system/sw/bin/deploy-container-service"
              command.command
            && builtins.elem "NOPASSWD" command.options)
          (rule.commands or [ ]))
      config.security.sudo.extraRules))

  (helpers.assertPathExists
    "container service deployment helper source"
    ../scripts/deploy_container_service.py)

  (helpers.assertPathExists
    "container service deployment launcher source"
    ../scripts/deploy_container_service_launcher.py)

  (helpers.assertPathExists
    "React static container example"
    ../examples/Dockerfile.react-project-management)

  (helpers.assertPathExists
    "React static Caddy configuration"
    ../examples/Caddyfile.react-spa)
]
