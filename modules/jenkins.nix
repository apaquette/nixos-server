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

  # Use narrowly scoped file capabilities for rootless user namespace
  # mapping instead of running the mapping helpers as setuid root.
  security.wrappers.newuidmap = {
    setuid = lib.mkForce false;
    capabilities = lib.mkForce "cap_setuid+ep";
  };

  security.wrappers.newgidmap = {
    setuid = lib.mkForce false;
    capabilities = lib.mkForce "cap_setgid+ep";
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

      # The NixOS file-capability wrappers use CAP_SETPCAP to raise only
      # CAP_SETUID or CAP_SETGID into the wrapped mapping helper's ambient set.
      # CAP_SETPCAP itself is not propagated to the helper.
      CapabilityBoundingSet = lib.mkForce [
        "CAP_SETUID"
        "CAP_SETGID"
        "CAP_SETPCAP"
      ];
    };
  };

  server.services.jenkins.httpUpstream = lib.mkDefault
    "${config.services.jenkins.listenAddress}:${toString config.services.jenkins.port}";
}
