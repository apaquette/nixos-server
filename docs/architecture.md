# NixOS Server Architecture

## Overview

The server is implemented as a declarative NixOS system. Hardware, networking, services, persistent storage, secrets integration, monitoring, and backup policy are represented through Nix modules and systemd units.

The architecture separates three concerns:

1. **Declarative system state** — NixOS configuration stored in Git
2. **Mutable application state** — databases, application configuration, indexes, and user data
3. **Operational automation** — systemd timers, monitoring, notifications, and backups

This separation allows the operating environment to remain reproducible without treating application data as disposable configuration.

## System layers

```text
┌─────────────────────────────────────────────────────┐
│                    Git repository                   │
│                                                     │
│  flake.nix  modules/  hosts/  tests/  secrets/     │
└───────────────────────┬─────────────────────────────┘
                        │
                        ▼
┌─────────────────────────────────────────────────────┐
│                       NixOS                         │
│                                                     │
│  system configuration                               │
│  users / groups                                     │
│  networking                                         │
│  storage mounts                                     │
│  packages                                            │
│  systemd units                                      │
└───────────────────────┬─────────────────────────────┘
                        │
          ┌─────────────┼──────────────┐
          ▼             ▼              ▼
      Services      PostgreSQL      Operations
                                    monitoring
                                    backups
                                    notifications
```

## Host configuration boundary

The reusable modules consume typed host values declared by `modules/server-options.nix`. The host composition root supplies the concrete environment through `hosts/<hostname>/network.nix` and `hosts/<hostname>/storage.nix`.

The current interfaces are:

- `server.network.*` for interface identity, static LAN address, gateway, DNS servers, DHCP range, reservations, trusted source CIDRs, and public DNS zone.
- `server.services.*` for host-selected service hostnames and public, LAN-only, or loopback exposure policies. Service modules contribute their backend endpoint and direct TCP/UDP requirements.
- `server.storage.volumes` for host-defined local filesystem resources. Each volume is declared once with its device, mount point, filesystem type, and mount options.
- `server.storage.roles` for optional semantic references such as `applicationData` and `localBackup`.
- `server.storage.raidDevice` for an optional host-specific RAID device monitored by storage health checks.
- `server.secrets.*` for the encrypted SOPS file and age identity path.
- `server.notifications.ntfy.*` for the notification base URL and topic names used by generated scripts.
- `server.backups.remoteRepository` for the host-specific remote Restic repository URI.

The storage module generates NixOS filesystem mount definitions from the host's volume inventory. Service modules resolve the logical role they require to a volume mount point, then retain ownership of application-specific subdirectories. Hosts can omit unused volumes and roles. Hardware-specific RAID assembly remains in the host's storage definition.

The homelab declares its primary and backup disks once, then assigns `applicationData` and `localBackup` to those resources. The existing physical devices and mount points remain unchanged.

## Optional module composition

Hosts are composition roots. Each host selects its services and operational capabilities by importing the corresponding modules from its host configuration. A service module that is not imported should not configure that service or leave behind related integrations.

Cross-cutting modules such as Caddy, dnsmasq, backups, monitoring, and storage health checks must be independently selectable where practical. They must not assume that every application is installed. When such an integration is selected, it should consume a declared service interface or capability rather than directly coupling itself to a particular application's implementation.

Storage resources and logical roles are independent. A host may provide an `applicationData` role without a `localBackup` role, or omit host-provided data storage if its selected services do not need it. A backup volume and role are required only when the host selects modules that use local backup storage. RAID support is also optional.

The configuration now uses generic volumes and optional logical storage roles, and service exposure is enforced by the shared Caddy, DNS, DDNS, and firewall selectors. LAN Caddy routes include trusted-source restrictions, direct LAN TCP/UDP ingress is limited by nftables source rules, and loopback services are excluded from external ingress. The synthetic second-host configuration remains the next architectural validation step. The backup module still aggregates several application-specific backup jobs; splitting those into service-owned backup integrations is a separate follow-up rather than a prerequisite for the current host interfaces.

The module design follows SOLID at the configuration boundary:

* **Single responsibility:** service modules own application configuration; capability modules own cross-cutting infrastructure.
* **Open/closed composition:** hosts add or omit modules instead of editing a central list of all services.
* **Interface segregation:** consumers receive focused options for the capabilities they use.
* **Dependency inversion:** integrations depend on typed service/capability contracts rather than concrete application-module details.

The synthetic second-host tests must verify that omitted services and capabilities produce no orphaned units, proxy routes, DNS records, backup jobs, or unused storage requirements.

## Networking

The host provides the primary LAN infrastructure used by the server.

### dnsmasq

dnsmasq provides:

* DHCP
* LAN DNS
* local service records
* service discovery through the configured domain

dnsmasq derives local DNS records from active service contracts in `server.services.*`. HTTP services are published when Caddy ingress is enabled; direct TCP/UDP services can publish independently. Loopback services are excluded, so DNS publication follows enabled service capabilities rather than a second manually maintained hostname list.

Internal service names resolve to the host on the local network, while Caddy handles the corresponding HTTP/TLS routing.

### Application deployment platform

Every user application, including static frontends, is delivered as an OCI image. NixOS provisions Podman, the Quadlet systemd generator, generic application storage, the runtime Caddy import directory, and a restricted deployment helper once. Jenkins builds images with rootless Podman, pushes them to a registry, and deploys immutable image digests through that helper.

Rootful Podman runs each application as a systemd-managed Quadlet service. The helper writes a deployment-specific `.container` definition and a Caddy reverse-proxy snippet outside the Nix store. Each application listens on a unique host port bound only to loopback; host Caddy provides TLS termination and reverse-proxies requests to that port.

Static frontend images use a multi-stage build. A build stage produces the static assets, and the final image contains a lightweight Caddy server configured for static file serving and client-side route fallback. Server-side images contain their own runtime and application process. From the host platform's perspective, both are ordinary HTTP containers with the same image-pull, lifecycle, health-check, and rollback contract.

Jenkins separates the controller (`jenkins`) from the static rootless Podman build agent (`jenkins-agent`). The controller retains the NixOS service's default systemd isolation and has Git only for controller-side SCM operations, such as retrieving Pipeline definitions. It has no application build toolchain, subordinate UID/GID mappings, manifest staging permissions, or deployment-helper access. The agent connects to the controller over WebSocket on its existing localhost HTTP endpoint, has its own workspace and subordinate UID/GID range, and owns Git for application checkout plus the OCI build toolchain. Rootful Podman allocates separate `UserNS=auto` mappings from a dedicated non-login `containers` account; its allocation pool does not overlap the agent's build range.

Only the agent can stage deployment manifests and invoke the named deployment helper. The helper remains the privileged boundary: it launches the fixed controller in a transient root systemd service, while the agent has no rootful Podman socket access or direct write access to Quadlet files, Caddy configuration, release metadata, application data, or secrets. The agent's systemd sandbox is relaxed only where rootless user namespaces, delegated cgroups, `AF_NETLINK`, and controlled `/dev/net/tun` access require it.

The application namespace is `apps.alexpaquette.dev`. A Namecheap `apps-origin` A + Dynamic DNS record supplies the changing public IPv4 address. The nested `*.apps` CNAME remains a manual prerequisite until Namecheap support is validated. dnsmasq maps the application namespace to the homelab LAN address for local access.

The initial contract supports one Linux OCI image, one HTTP listener, one Caddy hostname, one reserved loopback port, one optional `/data` volume, and one optional environment file per application. It does not currently implement multi-container stacks, arbitrary TCP/UDP ingress, database provisioning, automatic persistent-data backups, or secret rotation. See [Application Deployment Platform](application-deployment.md) for the full contract and operational limitations.
### Caddy

Caddy is the single reverse-proxy entry point for HTTP services.

The target design distinguishes three client access policies:

* **public** — accessible from outside the trusted LAN through an explicitly configured public ingress.
* **lan** — accessible only from configured trusted local networks. Caddy must enforce source restrictions, or another ingress mechanism must provide equivalent controls.
* **loopback** — accessible only to processes on the same host, with no LAN or public ingress.

These policies are independent of the backend listener. For example, Jellyfin can listen on loopback while Caddy provides public access; Homepage can listen on loopback while Caddy exposes it only to LAN clients. Direct TCP/UDP services such as Minecraft declare their own ingress protocol and port rather than using Caddy.

The homelab's intended assignments are Jellyfin (`public` through Caddy), Minecraft (`public` through direct TCP ingress), Beszel (`lan` through Caddy), and Homepage (`lan` through Caddy). The homelab declares these policies in its host service inventory. Other imported services are also classified there; service modules provide endpoints, while the host selects hostnames and exposure policy.

Caddy consumes HTTP(S) service contracts and applies the declared access policy. The firewall consumes the ingress requirements and opens only the necessary ports and sources. Direct service ingress is handled by the relevant service/network integration.

DNS is separate from exposure policy. Public DNS records and local DNS overrides do not authorize access. A public service may also have a local DNS override resolving to the server's LAN address. Conversely, a private DNS record does not make a route private.

LAN-only Caddy routes combine `tls internal` with an explicit remote-source matcher that returns HTTP 403 to clients outside configured trusted networks. LAN-only direct TCP/UDP ingress is restricted by nftables source rules. Loopback services receive no external ingress. Actual public reachability still depends on router/NAT forwarding outside this repository.

## Application services

Core infrastructure and established homelab services are managed as native NixOS services. User applications can additionally be deployed through the static-site and container-service backends described above.

Representative service groups include:

| Group            | Services                                     |
| ---------------- | -------------------------------------------- |
| Infrastructure   | Caddy, dnsmasq, PostgreSQL                   |
| File and media   | Nextcloud, Immich, Jellyfin                  |
| Media automation | Sonarr, Radarr, Prowlarr, qBittorrent, Seerr |
| Development      | Jenkins                                      |
| Application workloads | Static frontend and server-side OCI images managed by Podman/Quadlet | Jenkins deployment platform |
| Monitoring       | Beszel, Uptime Kuma, ntfy, Cockpit, Homepage |
| Game hosting     | Minecraft                                    |

Each service is configured through its own NixOS module where practical.

This keeps service-specific concerns isolated while allowing the host configuration to express dependencies between services.

## Persistent storage

The homelab currently uses separate physical storage resources for operating-system state, primary application/media data, and local backups. The reusable architecture should describe storage resources generically and assign optional logical roles to them.

```text
System NVMe
├── EFI system partition
├── NixOS root
└── swap

Primary storage
└── RAID-backed filesystem
    ├── application data
    ├── Nextcloud user data
    ├── Immich library
    └── media library

Backup storage
├── Restic repository
├── application recovery artifacts
└── other retained data
```

The large RAID-backed volume is treated as application/data storage rather than as an operating-system filesystem.

The dedicated backup disk is mounted independently from the primary data volume and hosts the production Restic repository. Keeping these resources physically separate provides a different failure domain for local backups.

The host declares each volume once:

```nix
server.storage.volumes = {
  primary = {
    device = "/dev/disk/by-uuid/<primary-volume-uuid>";
    mountPoint = "/mnt/myraid";
    fsType = "ext4";
    options = [ "nofail" ];
  };

  backup = {
    device = "/dev/disk/by-uuid/<backup-volume-uuid>";
    mountPoint = "/mnt/backup";
    fsType = "ext4";
    options = [ "nofail" ];
  };
};

server.storage.roles = {
  applicationData = "primary";
  localBackup = "backup";
};
```

The storage module converts these resources into filesystem mounts. Service modules resolve logical roles rather than embedding physical volume names or mount paths. For example, Immich, Jellyfin, Nextcloud, and the media automation module consume the `applicationData` role; the Restic module consumes `localBackup`.

A host without local backups can omit both the backup volume and the `localBackup` assignment, provided it also omits modules that require local backup storage. The role resolver reports a clear evaluation error when an imported consumer requires a role that is not assigned or references an unknown volume.

Roles are references, not additional storage resources. Multiple roles may refer to the same volume when intentional, but this does not provide physical failure isolation. For the homelab, `applicationData` and `localBackup` continue to refer to separate physical resources.

The volume interface currently models local filesystem mounts. RAID assembly remains host-specific; network and object-storage backends should be introduced only when a concrete host requires them. The storage module also checks that declared mount points are unique and that logical roles reference declared volumes.

## Databases

PostgreSQL provides database storage for stateful applications.

The database layer is kept separate from application binaries and is managed by NixOS.

Database-backed backups use explicit PostgreSQL dumps rather than relying only on filesystem copies. Where application consistency requires it, the backup job temporarily places the relevant service into a consistent state before creating the dump and filesystem snapshot.

## Secrets and host environment configuration

Secrets are managed with sops-nix. The host supplies the encrypted file and age identity through `server.secrets.sopsFile` and `server.secrets.ageKeyFile`; these values live in the host's `secrets.nix`. The reusable SOPS module consumes them while retaining the logical secret names and key mappings required by the selected services.

The flow is:

```text
Host secret source + age identity
              │
              ▼
            NixOS
              │
              ├── runtime secret files
              ├── generated environment files
              └── generated service configuration
```

Secret values remain encrypted in Git and are materialized only on the host. The SOPS file path and decryption-key path are host configuration, not reusable module defaults.

The ntfy base URL and notification topic names are declared separately through `server.notifications.ntfy.*` and substituted into notification scripts during the build. The ntfy authentication token remains an SOPS-managed secret. The remote Restic repository URI is supplied through `server.backups.remoteRepository`; its access keys and repository password remain encrypted secrets.

Examples include:

* database credentials
* application API tokens
* monitoring credentials
* notification credentials
* service-specific authentication material

## Service lifecycle

systemd is used as the operational control plane.

Service definitions declare:

* startup ordering
* service dependencies
* persistent state requirements
* restart behavior
* scheduled execution
* failure handlers

This is particularly important for backup jobs. Application backups are represented as independent oneshot services and timers rather than as a single imperative backup script.

## Monitoring

Monitoring is split between application availability, host metrics, and local health checks.

### Beszel

Beszel provides host monitoring and collects system-level metrics.

### Uptime Kuma

Uptime Kuma monitors service availability from the application perspective.

### Local health checks

Custom systemd jobs monitor:

* filesystem capacity
* inode usage
* RAID/storage health
* backup failures

Failure paths send notifications through ntfy.

## Backup architecture

Restic provides both a local recovery path and an off-site copy. Application snapshots are written to the local repository on the dedicated backup disk:

```text
${server.storage.volumes.<localBackup-role>.mountPoint}/Restic/${networking.hostName}
```

The `localBackup` role resolves to the volume assigned by the host. For the homelab this resolves to `/mnt/backup/Restic/homelab`.

The local repository is replicated to a separate Restic repository in Cloudflare R2:

```text
s3:https://<account-id>.r2.cloudflarestorage.com/homelab-restic/homelab
```

The account identifier and repository path are configuration, not credentials. R2 access keys and the remote repository password are managed through sops-nix; secret values must not be written into documentation or Git.

The operational flow is:

```text
Application backup timers (02:30–05:00)
                 │
                 ▼
       Local Restic repository
                 │
                 ▼
       Maintenance / pruning
       daily at 05:30
                 │
                 ▼
       Local integrity check
       Sundays at 06:00
                 │
                 ├── successful scheduled check triggers R2 copy
                 │
                 └── failed check sends failure notification

R2 replication timer: Monday–Saturday at 08:00
R2 restore test: Tuesday at 09:00
```

Application backup jobs are represented as individual oneshot services and timers. The jobs run in a declared order, prepare application state where necessary, capture database dumps where configured, and write application-tagged snapshots. Maintenance prunes the local repository. The weekly integrity check runs after maintenance; its successful completion triggers off-site replication. A separate timer handles Monday–Saturday replication.

The off-site copy service uses the local repository as its source and the R2 repository as its destination. Snapshot IDs in the two repositories may differ after copying; identify snapshots in the repository from which you intend to restore.

The automated restore test runs weekly on Tuesday at 09:00. It restores the latest remote snapshot tagged `ntfy` into an isolated temporary directory, checks that the restored `auth.db` exists and is non-empty, and cleans up the temporary directory. Failures are routed through the existing ntfy notification service.

The test demonstrates that a representative file can be retrieved from R2. It does not prove that every application can be fully recovered, nor does it replace a complete disaster-recovery rehearsal.

Current boundaries to keep visible:

* The weekly scheduled repository check is against the local repository. The R2 repository has been checked manually, but a recurring R2-side integrity-check job is not currently part of the described configuration.
* The configuration shown does not define a separate off-site `forget`/`prune` policy. Local retention settings must not be assumed to delete old snapshots from the R2 repository. Decide and test remote retention separately before enabling automated deletion there.
* Access to encrypted configuration and R2 data depends on recovering the SOPS age private key and the credentials/password needed to open the remote repository independently of the original host.

See [`backup-and-restore.md`](backup-and-restore.md) for backup scopes and operational details, and [`disaster-recovery.md`](disaster-recovery.md) for full-host recovery.

## Configuration validation

The repository uses Nix-based tests to assert important properties of the final system configuration.

Validation covers:

* module configuration
* service definitions
* dependency relationships
* networking
* storage
* secrets
* monitoring
* backup jobs
* NixOS VM behavior

The intended workflow is:

```text
edit configuration
      │
      ▼
nix flake check
      │
      ▼
nixos-rebuild build
      │
      ▼
activate configuration
      │
      ▼
verify runtime state
```

This makes configuration changes reviewable and repeatable instead of depending on undocumented manual setup.

## Design trade-offs

### Declarative configuration vs mutable application data

The Nix configuration defines how services are installed and operated, while application data remains outside the Nix store.

This allows application state to persist independently from configuration generations.

### Local and off-site backup repositories

The local Restic repository is on separate physical backup storage rather than the primary RAID volume, providing a fast recovery path when the host and backup disk remain available. A replicated Restic repository in Cloudflare R2 provides an off-host recovery path if the local host or its disks are lost.

The remote repository introduces additional recovery dependencies: the SOPS age private key, R2 access credentials, and the R2 repository password must be obtainable without the original host. Off-site retention and recurring remote integrity verification also need explicit policies; they should not be inferred from local repository maintenance.

### Native service management

Managing services directly through NixOS increases declarative coverage and reduces dependency on ad-hoc orchestration.

It also means that service-specific state paths, permissions, and lifecycle behavior must be understood explicitly and encoded into the configuration.
