{ config, lib, pkgs, ... }:

let
  controller = config.systemd.services.jenkins;
  agent = config.systemd.services.jenkins-agent;
  agentUid = config.users.users.jenkins-agent.uid;
  agentGid = config.users.groups.jenkins-agent.gid;
  agentRuntimeDirectory = "/run/user/${toString agentUid}";
  agentStateDirectory = "/var/lib/jenkins-agent";
  incomingDirectory = "/var/lib/container-service-deploy/incoming";
  agentSecretPath = config.sops.secrets."jenkins-agent-secret".path;
  homeTmpfs = "/home:rw,nodev,nosuid,noexec,uid=${toString agentUid},gid=${toString agentGid},mode=0700";
  rootTmpfs = "/root:ro,nodev,nosuid,noexec,mode=0700";
  runtimeTmpfs = "/run/user:ro,nodev,nosuid,noexec,mode=0755";
in
{
  assertions = [
    {
      assertion = config.services.jenkins.enable
        && config.services.jenkins.home == "/var/lib/jenkins"
        && config.services.jenkins.listenAddress == "127.0.0.1"
        && config.services.jenkins.port == 8082
        && config.services.jenkins.plugins == null;
      message = "Jenkins controller must remain enabled, localhost-only, and operator-managed";
    }

    {
      assertion = controller.serviceConfig.User == "jenkins"
        && controller.serviceConfig.Group == "jenkins"
        && config.users.users.jenkins.subUidRanges == [ ]
        && config.users.users.jenkins.subGidRanges == [ ]
        && !(builtins.elem "jenkins-deploy" config.users.users.jenkins.extraGroups);
      message = "The Jenkins controller must not own build UID ranges or deployment permissions";
    }

    {
      assertion = config.services.jenkins.packages == [ pkgs.git ]
        && controller.serviceConfig.PrivateUsers
        && controller.serviceConfig.NoNewPrivileges
        && controller.serviceConfig.RestrictNamespaces
        && controller.serviceConfig.ProtectControlGroups == "strict"
        && controller.serviceConfig.ProtectSystem == "strict"
        && controller.serviceConfig.RestrictAddressFamilies
          == [ "AF_UNIX" "AF_INET" "AF_INET6" ]
        && controller.serviceConfig.CapabilityBoundingSet == "";
      message = "The Jenkins controller must retain its default systemd isolation, have only Git for SCM retrieval, and have no application build toolchain or extra capabilities";
    }

    {
      assertion = config.users.users.jenkins-agent.isSystemUser
        && config.users.users.jenkins-agent.uid == 398
        && config.users.groups.jenkins-agent.gid == 398
        && config.users.users.jenkins-agent.group == "jenkins-agent"
        && config.users.users.jenkins-agent.home == agentStateDirectory
        && !config.users.users.jenkins-agent.createHome
        && config.users.users.jenkins-agent.linger;
      message = "The dedicated Jenkins build agent must use its own persistent system account and runtime directory";
    }

    {
      assertion = config.users.users.jenkins-agent.subUidRanges
        == [ { startUid = 1300000; count = 65536; } ]
        && config.users.users.jenkins-agent.subGidRanges
          == [ { startGid = 1300000; count = 65536; } ];
      message = "The build agent must have its own subordinate UID/GID ranges";
    }

    {
      assertion = config.users.users.jenkins-agent.subUidRanges
          == [ { startUid = 1300000; count = 65536; } ]
        && config.users.users.containers.subUidRanges
          == [ { startUid = 200000; count = 1048576; } ]
        && (builtins.head config.users.users.jenkins-agent.subUidRanges).startUid
          >= (builtins.head config.users.users.containers.subUidRanges).startUid
            + (builtins.head config.users.users.containers.subUidRanges).count;
      message = "Rootless build-agent and rootful container UID ranges must not overlap";
    }

    {
      assertion = config.users.users.jenkins-agent.subGidRanges
          == [ { startGid = 1300000; count = 65536; } ]
        && config.users.users.containers.subGidRanges
          == [ { startGid = 200000; count = 1048576; } ]
        && (builtins.head config.users.users.jenkins-agent.subGidRanges).startGid
          >= (builtins.head config.users.users.containers.subGidRanges).startGid
            + (builtins.head config.users.users.containers.subGidRanges).count;
      message = "Rootless build-agent and rootful container GID ranges must not overlap";
    }

    {
      assertion = builtins.elem "jenkins-deploy" config.users.users.jenkins-agent.extraGroups
        && !(builtins.elem "jenkins-deploy" config.users.users.jenkins.extraGroups);
      message = "Only the dedicated build agent may join the deployment staging group";
    }

    {
      assertion = agent.serviceConfig.User == "jenkins-agent"
        && agent.serviceConfig.Group == "jenkins-agent"
        && agent.serviceConfig.StateDirectory == "jenkins-agent"
        && agent.serviceConfig.StateDirectoryMode == "0700"
        && agent.serviceConfig.WorkingDirectory == agentStateDirectory;
      message = "The build agent must run under its dedicated account with a private persistent workspace";
    }

    {
      assertion = agent.environment.HOME == agentStateDirectory
        && agent.environment.XDG_RUNTIME_DIR == agentRuntimeDirectory
        && builtins.elem agentRuntimeDirectory agent.serviceConfig.BindPaths
        && builtins.elem agentRuntimeDirectory agent.serviceConfig.ReadWritePaths
        && builtins.elem incomingDirectory agent.serviceConfig.ReadWritePaths
        && builtins.elem homeTmpfs agent.serviceConfig.TemporaryFileSystem
        && builtins.elem rootTmpfs agent.serviceConfig.TemporaryFileSystem
        && builtins.elem runtimeTmpfs agent.serviceConfig.TemporaryFileSystem;
      message = "The build agent must expose only its private home, rootless runtime, and manifest staging paths";
    }

    {
      assertion = agent.serviceConfig.ProtectSystem == "strict"
        && agent.serviceConfig.PrivateDevices
        && builtins.elem "/dev/net/tun" agent.serviceConfig.BindPaths
        && builtins.elem "/dev/net/tun rw" agent.serviceConfig.DeviceAllow
        && agent.serviceConfig.RestrictAddressFamilies
          == [ "AF_UNIX" "AF_INET" "AF_INET6" "AF_NETLINK" ]
        && agent.serviceConfig.ProtectProc == "default";
      message = "The build agent must retain filesystem/device isolation while permitting rootless Podman networking";
    }

    {
      assertion = agent.serviceConfig.RestrictSUIDSGID == false
        && agent.serviceConfig.PrivateUsers == false
        && agent.serviceConfig.RestrictNamespaces == false
        && agent.serviceConfig.NoNewPrivileges == false
        && agent.serviceConfig.ProtectControlGroups == false
        && agent.serviceConfig.Delegate == true
        && agent.serviceConfig.CapabilityBoundingSet
          == [ "CAP_SETUID" "CAP_SETGID" "CAP_SETPCAP" ];
      message = "Only the build agent may receive the narrowly scoped privileges required for rootless Podman";
    }

    {
      assertion = builtins.elem pkgs.git agent.path
        && builtins.elem pkgs.curl agent.path
        && builtins.elem pkgs.gnutar agent.path
        && builtins.elem pkgs.gzip agent.path
        && builtins.elem pkgs.coreutils agent.path
        && builtins.elem pkgs.bashInteractive agent.path
        && builtins.elem config.virtualisation.podman.package agent.path
        && builtins.elem pkgs.fuse-overlayfs agent.path
        && builtins.elem pkgs.slirp4netns agent.path;
      message = "The agent must receive the complete rootless OCI build toolchain";
    }

    {
      assertion = builtins.elem "jenkins.service" agent.requires
        && builtins.elem "user-runtime-dir@398.service" agent.requires
        && !(builtins.elem "sops-nix.service" agent.requires)
        && !(builtins.elem "sops-install-secrets.service" agent.requires)
        && !(builtins.elem "sops-nix.service" agent.after)
        && !(builtins.elem "sops-install-secrets.service" agent.after)
        && agent.unitConfig.ConditionFileNotEmpty == agentSecretPath
        && agent.serviceConfig.LoadCredential == [
          "agent-secret:${agentSecretPath}"
        ];
      message = "The inbound agent must depend on Jenkins and its runtime directory, and gate startup on the SOPS-provisioned secret without requiring a nonexistent SOPS service";
    }

    {
      assertion = lib.hasInfix "http://127.0.0.1:8082/jnlpJars/agent.jar" agent.preStart
        && lib.hasInfix "-name homelab-podman" agent.script
        && lib.hasInfix "-webSocket" agent.script
        && lib.hasInfix "-secret \"@$CREDENTIALS_DIRECTORY/agent-secret\"" agent.script;
      message = "The agent must download the controller-matched remoting jar and connect over WebSocket using a systemd credential";
    }

    {
      assertion = !config.security.wrappers.newuidmap.setuid
        && config.security.wrappers.newuidmap.capabilities == "cap_setuid+ep"
        && !config.security.wrappers.newgidmap.setuid
        && config.security.wrappers.newgidmap.capabilities == "cap_setgid+ep";
      message = "Rootless UID/GID mapping helpers must use narrowly scoped file capabilities rather than setuid root";
    }
  ];
}
