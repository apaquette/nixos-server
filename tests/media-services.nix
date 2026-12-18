{ config, helpers, ... }:

with helpers;

[
  # Sonarr
  (assertEqual
    "Sonarr service enabled"
    true
    config.services.sonarr.enable)

  (assertEqual
    "Sonarr user"
    "sonarr"
    config.services.sonarr.user)

  (assertEqual
    "Sonarr group"
    "sonarr"
    config.services.sonarr.group)

  (assertEqual
    "Sonarr state directory"
    "/var/lib/sonarr"
    config.services.sonarr.dataDir)

  (assertEqual
    "Sonarr media user access"
    true
    (builtins.elem
      "apaquette"
      config.users.users.sonarr.extraGroups))

  # Radarr
  (assertEqual
    "Radarr service enabled"
    true
    config.services.radarr.enable)

  (assertEqual
    "Radarr user"
    "radarr"
    config.services.radarr.user)

  (assertEqual
    "Radarr group"
    "radarr"
    config.services.radarr.group)

  (assertEqual
    "Radarr state directory"
    "/var/lib/radarr"
    config.services.radarr.dataDir)

  (assertEqual
    "Radarr media user access"
    true
    (builtins.elem
      "apaquette"
      config.users.users.radarr.extraGroups))

  # Prowlarr
  (assertEqual
    "Prowlarr service enabled"
    true
    config.services.prowlarr.enable)

  (assertEqual
    "Prowlarr state directory"
    "/var/lib/prowlarr"
    config.services.prowlarr.dataDir)
# qBittorrent
(assertEqual
  "qBittorrent service enabled"
  true
  config.services.qbittorrent.enable)

(assertEqual
  "qBittorrent user"
  "qbittorrent"
  config.services.qbittorrent.user)

(assertEqual
  "qBittorrent group"
  "qbittorrent"
  config.services.qbittorrent.group)

(assertEqual
  "qBittorrent profile directory"
  "/var/lib/qBittorrent"
  config.services.qbittorrent.profileDir)

(assertEqual
  "qBittorrent WebUI port"
  8080
  config.services.qbittorrent.webuiPort)
(assertEqual
  "qBittorrent confirm legal notice"
  ["--confirm-legal-notice"]
  config.services.qbittorrent.extraArgs)

]
