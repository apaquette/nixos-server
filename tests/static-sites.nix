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
    "Static-site parent directory is provisioned"
    "d /srv/www 0755 root root - -"
    config.systemd.tmpfiles.rules)

  (assertContains
    "Static-site application root is provisioned"
    "d /srv/www/apps 0755 root root - -"
    config.systemd.tmpfiles.rules)

  (assertContains
    "Deployment staging directory is provisioned"
    "d /var/lib/static-site-deploy/incoming 2770 jenkins jenkins-deploy - -"
    config.systemd.tmpfiles.rules)

  (assertContains
    "Deployment-managed Caddy directory is provisioned"
    "d /var/lib/caddy/sites-enabled 0750 root caddy - -"
    config.systemd.tmpfiles.rules)

  (assertContains
    "Caddy import has a valid empty placeholder"
    "f /var/lib/caddy/sites-enabled/_empty.caddy 0640 root caddy - -"
    config.systemd.tmpfiles.rules)

  (assertContains
    "Jenkins can access the deployment staging group"
    "jenkins-deploy"
    config.users.users.jenkins.extraGroups)

  (assertContains "Jenkins has Git available" pkgs.git config.services.jenkins.packages)
  (assertContains "Jenkins has Node.js available" pkgs.nodejs_22 config.services.jenkins.packages)
  (assertContains "Jenkins has curl available" pkgs.curl config.services.jenkins.packages)
  (assertContains "Jenkins has GNU tar available" pkgs.gnutar config.services.jenkins.packages)
  (assertContains "Jenkins has gzip available" pkgs.gzip config.services.jenkins.packages)
  (assertContains "Jenkins has coreutils available" pkgs.coreutils config.services.jenkins.packages)

  (assertEqual "Static application namespace" "apps.alexpaquette.dev" config.server.staticSites.domain)
  (assertEqual "Static application Dynamic DNS origin" "apps-origin" config.server.staticSites.originHostname)

  (assertEqual
    "Project hostnames are not embedded in the NixOS virtual-host map"
    false
    (builtins.hasAttr "project-manager.apps.alexpaquette.dev" config.services.caddy.virtualHosts))

  (assertEqual
    "Jenkins receives only the named static-site deployment helper"
    true
    (builtins.any
      (rule:
        builtins.elem "jenkins" (rule.users or [ ])
        && builtins.any
          (command:
            lib.hasInfix "/run/current-system/sw/bin/publish-static-site" command.command
            && builtins.elem "NOPASSWD" command.options)
          (rule.commands or [ ]))
      config.security.sudo.extraRules))

  (helpers.assertPathExists "static-site deployment helper source" ../scripts/publish_static_site.py)
]
