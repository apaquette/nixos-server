{ config, pkgs, lib, helpers, ... }:

with helpers;

[
  (assertEqual
    "Static-site Caddy import"
    true
    (lib.hasInfix
      "import /var/lib/caddy/sites-enabled/*.caddy"
      config.services.caddy.extraConfig))

  (assertContains
    "Static-site application root is provisioned"
    "d /srv/www/apps 0755 root root - -"
    config.systemd.tmpfiles.rules)

  (assertContains
    "Deployment-managed Caddy directory is provisioned"
    "d /var/lib/caddy/sites-enabled 0750 root caddy - -"
    config.systemd.tmpfiles.rules)

  (assertContains
    "Jenkins can access the deployment staging group"
    "jenkins-deploy"
    config.users.users.jenkins.extraGroups)

  (assertContains
    "Jenkins has Git available"
    pkgs.git
    config.services.jenkins.packages)

  (assertContains
    "Jenkins has Node.js available"
    pkgs.nodejs_22
    config.services.jenkins.packages)

  (assertEqual
    "Project hostnames are not embedded in the NixOS virtual-host map"
    false
    (builtins.hasAttr
      "project-manager.apps.alexpaquette.dev"
      config.services.caddy.virtualHosts))
]
