{ config, lib, pkgs, ... }:

let
  agentUid = toString config.users.users.jenkins-agent.uid;
  agentGid = toString config.users.groups.jenkins-agent.gid;
  agentStateDirectory = "/var/lib/jenkins-agent";
  agentRuntimeDirectory = "/run/user/${agentUid}";
  agentSecretPath = config.sops.secrets."jenkins-agent-secret".path;
  agentJarPath = "${agentStateDirectory}/agent.jar";
  deploymentIncomingDirectory = "/var/lib/container-service-deploy/incoming";
in
{
  services.jenkins = {
    enable = true;

    home = "/var/lib/jenkins";

    listenAddress = "127.0.0.1";
    port = 8082;

    # Jenkins needs Git on the controller to retrieve Pipeline definitions from SCM.
    # Application checkout and all build tools remain on the dedicated agent.
    packages = [ pkgs.git ];

    # Keep plugin lifecycle under the existing operator-managed workflow.
    plugins = null;
  };

  # The controller handles scheduling, the web UI, credentials, and build
  # metadata only. Build scripts execute under this separate account.
  users.groups.jenkins-agent.gid = 398;
  users.users.jenkins-agent = {
    isSystemUser = true;
    uid = 398;
    group = "jenkins-agent";
    home = agentStateDirectory;
    # systemd StateDirectory provisions the home/workspace directory.
    createHome = false;
    linger = true;

    # The agent's range is separate from the rootful containers account's
    # 200000-1248575 allocation pool.
    subUidRanges = [
      {
        startUid = 1300000;
        count = 65536;
      }
    ];
    subGidRanges = [
      {
        startGid = 1300000;
        count = 65536;
      }
    ];
  };

  # Rootless Podman needs narrowly scoped mapping capabilities. These wrappers
  # are used by the build agent, not by the Jenkins controller.
  security.wrappers.newuidmap = {
    setuid = lib.mkForce false;
    capabilities = lib.mkForce "cap_setuid+ep";
  };

  security.wrappers.newgidmap = {
    setuid = lib.mkForce false;
    capabilities = lib.mkForce "cap_setgid+ep";
  };

  systemd.services.jenkins-agent = {
    description = "Jenkins rootless Podman build agent";

    wantedBy = [ "multi-user.target" ];
    requires = [
      "jenkins.service"
      "user-runtime-dir@${agentUid}.service"
    ];
    after = [
      "network-online.target"
      "jenkins.service"
      "user-runtime-dir@${agentUid}.service"
    ];

    # NixOS activation provisions SOPS secrets before regular services start;
    # sops-nix does not provide a systemd service on this host. Gate startup on
    # the resulting secret file rather than depending on a nonexistent unit.
    unitConfig.ConditionFileNotEmpty = agentSecretPath;

    path = [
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

    environment = {
      HOME = agentStateDirectory;
      XDG_RUNTIME_DIR = agentRuntimeDirectory;
    };

    # Keep the remoting jar in the agent's persistent state directory and
    # refresh it from the local controller at each service start.
    preStart = ''
      ${pkgs.curl}/bin/curl \
        --fail \
        --silent \
        --show-error \
        --location \
        --retry 10 \
        --retry-delay 1 \
        --retry-all-errors \
        http://127.0.0.1:8082/jnlpJars/agent.jar \
        --output ${agentJarPath}.tmp

      ${pkgs.coreutils}/bin/chmod 0644 ${agentJarPath}.tmp
      ${pkgs.coreutils}/bin/mv -f ${agentJarPath}.tmp ${agentJarPath}
    '';

    # Use WebSocket over the controller's existing localhost HTTP endpoint.
    # LoadCredential copies the SOPS-managed secret into a private service
    # credential directory instead of exposing it in argv or the Nix store.
    script = ''
      exec ${config.services.jenkins.javaPackage}/bin/java \
        -jar ${agentJarPath} \
        -url http://127.0.0.1:8082/ \
        -secret "@$CREDENTIALS_DIRECTORY/agent-secret" \
        -name homelab-podman \
        -webSocket \
        -workDir ${agentStateDirectory}
    '';

    serviceConfig = {
      User = "jenkins-agent";
      Group = "jenkins-agent";
      StateDirectory = "jenkins-agent";
      StateDirectoryMode = "0700";
      WorkingDirectory = agentStateDirectory;
      LoadCredential = [
        "agent-secret:${agentSecretPath}"
      ];

      Restart = "always";
      RestartSec = "5s";
      # Rootless Podman requires user namespaces, delegated cgroups, mapping
      # helpers, AF_NETLINK, and narrowly scoped access to /dev/net/tun.
      PrivateUsers = lib.mkForce false;
      RestrictNamespaces = lib.mkForce false;
      NoNewPrivileges = lib.mkForce false;
      ProtectControlGroups = lib.mkForce false;
      Delegate = true;

      ProtectHome = lib.mkForce false;
      TemporaryFileSystem = [
        "/home:rw,nodev,nosuid,noexec,uid=${agentUid},gid=${agentGid},mode=0700"
        "/root:ro,nodev,nosuid,noexec,mode=0700"
        "/run/user:ro,nodev,nosuid,noexec,mode=0755"
      ];

      BindPaths = [
        agentRuntimeDirectory
        "/dev/net/tun"
      ];

      ProtectSystem = "strict";
      PrivateDevices = true;
      PrivateTmp = true;
      MountAPIVFS = true;
      ReadWritePaths = [
        agentStateDirectory
        agentRuntimeDirectory
        deploymentIncomingDirectory
      ];

      DeviceAllow = [
        "/dev/net/tun rw"
      ];
      RestrictAddressFamilies = lib.mkForce [
        "AF_UNIX"
        "AF_INET"
        "AF_INET6"
        "AF_NETLINK"
      ];
      ProtectProc = lib.mkForce "default";

      AmbientCapabilities = "";
      CapabilityBoundingSet = lib.mkForce [
        "CAP_SETUID"
        "CAP_SETGID"
        "CAP_SETPCAP"
      ];

      LockPersonality = true;
      ProtectClock = true;
      ProtectHostname = true;
      ProtectKernelLogs = true;
      ProtectKernelModules = true;
      ProtectKernelTunables = true;
      RemoveIPC = true;
      RestrictRealtime = true;
      # Rootless Podman image extraction uses filesystem syscalls that this
      # seccomp restriction can block (including openat2).
      RestrictSUIDSGID = lib.mkForce false;
      SystemCallArchitectures = "native";
    };
  };

  server.services.jenkins.httpUpstream = lib.mkDefault
    "${config.services.jenkins.listenAddress}:${toString config.services.jenkins.port}";
}
