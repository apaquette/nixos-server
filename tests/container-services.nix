{ config, lib, pkgs, helpers, ... }:

with helpers;

[
  (assertEqual "Application deployment namespace is enabled" true config.server.applications.enable)
  (assertEqual "Application hostname namespace" "apps.alexpaquette.dev" config.server.applications.domain)
  (assertEqual "Application Dynamic DNS origin" "apps-origin" config.server.applications.originHostname)

  (assertEqual "Podman runtime is enabled" true config.virtualisation.podman.enable)

  (assertContains
    "Jenkins can stage application deployment manifests"
    "jenkins-deploy"
    config.users.users.jenkins.extraGroups)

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
    "Container deployment staging area is provisioned"
    "d /var/lib/container-service-deploy/incoming 2770 jenkins jenkins-deploy - -"
    config.systemd.tmpfiles.rules)

  (assertContains
    "Rootful Quadlet directory is provisioned"
    "d /etc/containers/systemd 0755 root root - -"
    config.systemd.tmpfiles.rules)

  (assertEqual
    "Rootful containers use a non-host UID mapping range"
    [ { startUid = 200000; count = 65536; } ]
    config.users.users.root.subUidRanges)

  (assertEqual
    "Rootful containers use a non-host GID mapping range"
    [ { startGid = 200000; count = 65536; } ]
    config.users.users.root.subGidRanges)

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
    "Jenkins receives only the named container deployment helper"
    true
    (builtins.any
      (rule:
        builtins.elem "jenkins" (rule.users or [ ])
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
    "React static container example"
    ../examples/Containerfile.react-project-management)

  (helpers.assertPathExists
    "React static Caddy configuration"
    ../examples/Caddyfile.react-spa)
]
