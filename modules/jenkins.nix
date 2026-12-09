{ config, lib, pkgs, ... }:

{
  services.jenkins = {
    enable = true;

    home = "/var/lib/jenkins";

    listenAddress = "127.0.0.1";
    port = 8082;

    plugins = null;
    packages = [
      pkgs.git
      pkgs.curl
      pkgs.gnutar
      pkgs.gzip
      pkgs.coreutils
      pkgs.bashInteractive
      config.virtualisation.podman.package
      pkgs.fuse-overlayfs
      pkgs.slirp4netns
    ];
  };

  # Jenkins builds OCI images as its own unprivileged account. It never receives
  # access to the rootful Podman socket or the privileged runtime helper beyond
  # the dedicated deploy command.
  users.users.jenkins = {
    subUidRanges = [
      {
        startUid = 100000;
        count = 65536;
      }
    ];
    subGidRanges = [
      {
        startGid = 100000;
        count = 65536;
      }
    ];
    linger = true;
  };

  systemd.services.jenkins = {
    environment = {
      XDG_RUNTIME_DIR = "/run/user/${toString config.ids.uids.jenkins}";
    };

    serviceConfig = {
      # Rootless Podman needs user namespaces and setuid mapping helpers.
      # Delegation permits the build container's cgroup subtree to be managed.
      PrivateUsers = lib.mkForce false;
      RestrictNamespaces = lib.mkForce false;
      NoNewPrivileges = lib.mkForce false;
      ProtectControlGroups = lib.mkForce false;
      Delegate = true;

      # Preserve home isolation while exposing only Jenkins's own runtime path.
      ProtectHome = lib.mkForce "tmpfs";
      BindPaths = [ "/run/user/${toString config.ids.uids.jenkins}" ];
      ReadWritePaths = [ "/run/user/${toString config.ids.uids.jenkins}" ];

      # newuidmap/newgidmap must inspect the target process in /proc. The
      # inherited "invisible" setting hides it from their capability-limited
      # helper processes.
      ProtectProc = lib.mkForce "default";

      # NixOS's shadow 4.19.4 package does not enable libcap support, so
      # setuid newuidmap/newgidmap cannot reduce their capability sets before
      # opening the proc mapping files. CAP_DAC_OVERRIDE is therefore needed
      # alongside the mapping capability to pass the uid_map/gid_map DAC check.
      CapabilityBoundingSet = lib.mkForce [
        "CAP_SETUID"
        "CAP_SETGID"
        "CAP_DAC_OVERRIDE"
      ];
    };
  };

  server.services.jenkins.httpUpstream = lib.mkDefault
    "${config.services.jenkins.listenAddress}:${toString config.services.jenkins.port}";
}
