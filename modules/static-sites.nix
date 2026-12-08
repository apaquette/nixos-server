{ config, lib, pkgs, ... }:

let
  publishStaticSite = pkgs.writeScriptBin "publish-static-site" ''
    #!\${pkgs.python3}/bin/python3
    \${builtins.readFile ../scripts/publish_static_site.py}
  '';
in
{
  server.staticSites = {
    enable = true;
    domain = lib.mkDefault "apps.\${config.server.network.publicDomain}";
    originHostname = lib.mkDefault "apps-origin";
  };

  # Jenkins writes only to its staging area. The privileged helper validates
  # archives and publishes root-owned, Caddy-readable releases.
  users.users.jenkins.extraGroups = [ "jenkins-deploy" ];

  systemd.tmpfiles.rules = [
    "d /srv/www 0755 root root - -"
    "d /srv/www/apps 0755 root root - -"
    "d /var/lib/static-site-deploy 0750 root jenkins-deploy - -"
    "d /var/lib/static-site-deploy/incoming 2770 jenkins jenkins-deploy - -"
    "d /var/lib/caddy/sites-enabled 0750 root caddy - -"
    "f /var/lib/caddy/sites-enabled/_empty.caddy 0640 root caddy - -"
  ];

  services.caddy.extraConfig = lib.mkAfter ''
    import /var/lib/caddy/sites-enabled/*.caddy
  '';

  environment.systemPackages = [ publishStaticSite ];

  security.sudo.extraRules = [
    {
      users = [ "jenkins" ];
      commands = [
        {
          command = "\${publishStaticSite}/bin/publish-static-site";
          options = [ "NOPASSWD" ];
        }
      ];
    }
  ];
}
