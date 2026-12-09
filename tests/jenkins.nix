{ config, lib, pkgs, ... }:

let
  jenkins = config.systemd.services.jenkins;
  runtimeDirectory = "/run/user/${toString config.ids.uids.jenkins}";
in
{
  assertions = [
    {
      assertion = config.services.jenkins.enable;
      message = "Jenkins native service must be enabled";
    }

    {
      assertion = config.services.jenkins.home == "/var/lib/jenkins";
      message = "Jenkins home must be /var/lib/jenkins";
    }

    {
      assertion = config.services.jenkins.listenAddress == "127.0.0.1";
      message = "Jenkins must listen only on localhost";
    }

    {
      assertion = config.services.jenkins.port == 8082;
      message = "Jenkins must listen on port 8082";
    }

    {
      assertion = config.services.jenkins.plugins == null;
      message = "Jenkins plugins must be left unmanaged during the migration";
    }

    {
      assertion =
        builtins.elem pkgs.git config.services.jenkins.packages
        && builtins.elem pkgs.curl config.services.jenkins.packages
        && builtins.elem pkgs.gnutar config.services.jenkins.packages
        && builtins.elem pkgs.gzip config.services.jenkins.packages
        && builtins.elem pkgs.coreutils config.services.jenkins.packages
        && builtins.elem pkgs.bashInteractive config.services.jenkins.packages
        && builtins.elem config.virtualisation.podman.package config.services.jenkins.packages
        && builtins.elem pkgs.fuse-overlayfs config.services.jenkins.packages
        && builtins.elem pkgs.slirp4netns config.services.jenkins.packages
        && !(builtins.elem pkgs.nodejs_22 config.services.jenkins.packages)
        && !(builtins.elem pkgs.python3 config.services.jenkins.packages);
      message = "Jenkins must have the shell and container build toolchain without application runtimes or pipeline-only Python";
    }

    {
      assertion = jenkins.serviceConfig.User == "jenkins";
      message = "Native Jenkins service must run as the jenkins user";
    }

    {
      assertion = jenkins.serviceConfig.Group == "jenkins";
      message = "Native Jenkins service must run with the jenkins group";
    }

    {
      assertion =
        config.users.users.jenkins.subUidRanges
        == [ { startUid = 100000; count = 65536; } ]
        && config.users.users.jenkins.subGidRanges
        == [ { startGid = 100000; count = 65536; } ]
        && config.users.users.jenkins.linger;
      message = "Jenkins must have subordinate UID/GID ranges and lingering enabled for rootless Podman";
    }

    {
      assertion =
        jenkins.environment.XDG_RUNTIME_DIR == runtimeDirectory
        && jenkins.serviceConfig.ProtectHome == "tmpfs"
        && builtins.elem runtimeDirectory jenkins.serviceConfig.BindPaths;
      message = "Jenkins must have its rootless runtime directory explicitly exposed through the protected service namespace";
    }

    {
      assertion = jenkins.serviceConfig.ProtectProc == "default";
      message = "Jenkins must allow newuidmap to inspect its target process through procfs";
    }

    {
      assertion =
        jenkins.serviceConfig.CapabilityBoundingSet
        == [ "CAP_SETUID" "CAP_SETGID" "CAP_SETPCAP" ];
      message = "Jenkins must bound capability-wrapper execution to the UID/GID mapping and ambient-capability setup capabilities";
    }

    {
      assertion =
        !config.security.wrappers.newuidmap.setuid
        && config.security.wrappers.newuidmap.capabilities == "cap_setuid+ep";
      message = "newuidmap must use a file-capability wrapper rather than setuid root";
    }

    {
      assertion =
        !config.security.wrappers.newgidmap.setuid
        && config.security.wrappers.newgidmap.capabilities == "cap_setgid+ep";
      message = "newgidmap must use a file-capability wrapper rather than setuid root";
    }

    {
      assertion =
        jenkins.serviceConfig.PrivateUsers == false
        && jenkins.serviceConfig.RestrictNamespaces == false
        && jenkins.serviceConfig.NoNewPrivileges == false
        && jenkins.serviceConfig.ProtectControlGroups == false
        && jenkins.serviceConfig.Delegate == true;
      message = "Jenkins must allow isolated rootless Podman user namespaces and delegated cgroups";
    }

    {
      assertion = config.users.users.jenkins.uid != null;
      message = "The native Jenkins system user must exist";
    }

    {
      assertion = config.users.groups.jenkins.gid != null;
      message = "The native Jenkins group must exist";
    }
  ];
}
