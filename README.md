# NixOS Server Infrastructure

Declarative infrastructure for a self-hosted server, built around NixOS, systemd, Caddy, PostgreSQL, sops-nix, and Restic.

The project treats the server as infrastructure-as-code: system configuration, service definitions, networking, secrets integration, monitoring, and backup policy are maintained in Git and reproduced through NixOS configuration.

## Technical Highlights

This project focuses on infrastructure engineering rather than simply hosting applications.

* **Declarative infrastructure** — The complete host configuration is defined in NixOS modules and managed through a flake, making system state reproducible, reviewable, and version-controlled.
* **Service orchestration with systemd** — Application lifecycle, ordering, dependencies, scheduled jobs, persistent mounts, and failure handling are expressed through native systemd units rather than ad-hoc shell orchestration.
* **Database-aware backups** — Stateful applications such as Nextcloud and Immich use PostgreSQL custom-format dumps captured alongside their persistent application data, providing a consistent recovery boundary.
* **Automated backup lifecycle** — Restic backups are scheduled and ordered declaratively, with service quiescing, cleanup, retention, pruning, repository integrity checks, and failure notifications handled automatically.
* **Off-site backup replication** — The local Restic repository is copied to a separate Cloudflare R2 repository, with scheduled weekday replication and a Sunday integrity-check success trigger.
* **Automated restore validation** — A weekly restore test retrieves a representative `ntfy` snapshot from R2, validates a restored database file, cleans up temporary data, and uses the existing failure-notification path. This smoke test complements, but does not replace, full application recovery testing.
* **Encrypted secret management** — sops-nix keeps credentials and API tokens encrypted in Git while exposing them to services only through controlled runtime secret files and generated environment configuration.
* **Layered monitoring** — Beszel, Uptime Kuma, custom storage-health checks, and failure notifications provide complementary views of host health, service availability, filesystem capacity, and operational failures.
* **Internal and external service isolation** — Caddy provides reverse-proxy and TLS termination, with separate public and LAN-only service exposure and dnsmasq providing local service discovery.
* **Infrastructure testing** — Declarative assertions and NixOS VM tests verify service configuration, dependencies, storage, networking, secrets, monitoring, and backup invariants before production activation.
* **OCI application deployment** — Jenkins builds and publishes digest-pinned OCI images with rootless Podman; rootful Podman and systemd Quadlet manage every user application, including static frontends, behind host-level Caddy ingress.
* **Jenkins controller/agent separation** — The controller retains its default systemd sandbox while a dedicated, least-privilege build agent runs rootless Podman and holds the narrowly scoped application-deployment permission.
* **Explicit state boundaries** — Declarative configuration is kept separate from mutable application state, allowing services to be rebuilt or reconfigured without treating persistent data as disposable.


## Highlights

* **NixOS 26.05** for declarative system and service management
* **Nix flakes** for reproducible configuration and pinned dependencies
* **systemd** for service lifecycle, scheduling, dependencies, and failure handling
* **Caddy** for TLS termination, public reverse proxying, internal TLS, and health-checked application routes
* **Podman and OCI images** for static and server-side applications, with systemd Quadlet lifecycle and resource limits
* **dnsmasq** for LAN DNS and DHCP
* **PostgreSQL 17** for stateful applications
* **sops-nix** for encrypted secrets and runtime secret deployment
* **Restic** for local application backups, retention/pruning, integrity checks, Cloudflare R2 replication, and restore testing
* **Declarative monitoring** for storage, services, and system health
* **Automated configuration tests** plus NixOS VM validation

## Architecture

```text
                         Internet
                            │
                            ▼
                         Caddy
                    ┌───────┴────────┐
                    │                │
               Public TLS       Internal TLS
                    │                │
                    ▼                ▼
              Public services    LAN services
                    │                │
                    └───────┬────────┘
                            │
                       NixOS host
                            │
          ┌─────────────────┼──────────────────┐
          │                 │                  │
      Native services    PostgreSQL       systemd timers
          │                 │                  │
          └─────────────────┼──────────────────┘
                            │
                       Persistent data
                            │
              ┌─────────────┴─────────────┐
              │                           │
         RAID storage                Backup storage
              │                           │
              │                    Restic repository
              │                           │
              └───────────────────────────┘
```

Core infrastructure services remain managed as native NixOS services where practical. All user applications are delivered as OCI images and managed by Podman Quadlet behind host-level Caddy. Static frontend images contain a lightweight Caddy file server; server-side images contain their application runtime. Persistent application state remains separate from the declarative configuration so that infrastructure rebuilds and image updates do not implicitly replace application data.

## Services

| Service     | Role                                   | Management |
| ----------- | -------------------------------------- | ---------- |
| Caddy       | Reverse proxy and TLS termination      | NixOS      |
| dnsmasq     | LAN DNS and DHCP                       | NixOS      |
| PostgreSQL  | Database backend                       | NixOS      |
| Nextcloud   | File synchronization and collaboration | NixOS      |
| Immich      | Photo and video management             | NixOS      |
| Jellyfin    | Media server                           | NixOS      |
| Sonarr      | TV library management                  | NixOS      |
| Radarr      | Movie library management               | NixOS      |
| Prowlarr    | Indexer management                     | NixOS      |
| qBittorrent | Download client                        | NixOS      |
| Seerr       | Media request management               | NixOS      |
| Minecraft   | Game server                            | NixOS      |
| Jenkins     | Controller and isolated OCI build agent | NixOS      |
| Beszel      | Host monitoring                        | NixOS      |
| ntfy        | Notification service                   | NixOS      |
| Uptime Kuma | Service availability monitoring        | NixOS      |
| Homepage    | Service dashboard                      | NixOS      |
| Cockpit     | Host administration                    | NixOS      |

## Configuration structure

```text
.
├── flake.nix
├── flake.lock
├── hosts/
│   └── homelab/
│       ├── default.nix
│       ├── hardware-configuration.nix
│       ├── network.nix
│       ├── storage.nix
│       ├── services.nix
│       ├── notifications.nix
│       ├── secrets.nix
│       ├── backup.nix
│       └── users.nix
├── modules/
│   ├── backups.nix
│   ├── networking.nix
│   ├── storage.nix
│   ├── sops.nix
│   ├── monitoring.nix
│   ├── caddy.nix
│   ├── dnsmasq.nix
│   └── service modules...
├── scripts/
│   └── operational health and notification scripts
├── secrets/
│   └── homelab.yaml
├── tests/
│   └── declarative and VM-level validation
└── docs/
    ├── architecture.md
    ├── backup-and-restore.md
    ├── nextcloud-app-management.md
    ├── disaster-recovery.md
    └── roadmap.md
```

The configuration is organized around composable NixOS modules rather than a single monolithic host definition.

## Secrets

Secrets are stored in an encrypted SOPS file and rendered into the system at activation/runtime as required by individual services.

The repository contains encrypted secret material, not plaintext credentials.

Applications consume secrets through declarative NixOS configuration rather than checked-in `.env` files.

## Backup design

Application backups use declarative systemd services and Restic, with a local repository and an independent off-site copy in Cloudflare R2.

The backup system provides:

- Application-specific backup scopes and PostgreSQL dumps for database-backed applications.
- Sequential backups with service lifecycle handling where required.
- Local snapshot retention and repository maintenance.
- Off-site snapshot replication to Cloudflare R2 with an independently enforced retention policy.
- Weekly R2 repository integrity checking followed by an automated representative restore test.
- Quarterly full-data verification of the R2 repository using `restic check --read-data`.
- Failure notifications through ntfy.

### Off-site schedule

| Schedule | Operation |
|---|---|
| Monday–Saturday, 08:00 | Replicate snapshots to R2 and apply remote retention |
| Sunday, after the 06:00 local integrity check succeeds | Replicate snapshots to R2 |
| Tuesday, 09:00 | Check R2 repository structure, restore the latest `ntfy` snapshot, and validate `auth.db` |
| January, April, July, and October 1, at 12:00 | Read and verify all R2 repository data |

The local and off-site repositories use the same declared retention policy: 14 daily, 8 weekly, and 6 monthly snapshots grouped by `host,tags`.

### Recovery readiness

The repository includes a disaster-recovery runbook covering replacement-host preparation, SOPS secrets recovery, access to the R2 repository, application restoration, and service validation.

The automated restore test verifies a representative file from R2; it does not prove that every application can be recovered end-to-end. Full replacement-host recovery has not been rehearsed. Backup-freshness alerting is also outside the current implementation.

Detailed procedures are documented in [`docs/backup-and-restore.md`](docs/backup-and-restore.md) and [`docs/disaster-recovery.md`](docs/disaster-recovery.md).

## Validation

Configuration changes are validated before activation:

```bash
nix flake check --print-build-logs
sudo nixos-rebuild build --flake ~/Projects/homelab#homelab
```

GitHub Actions separately evaluates the flake, builds the declarative and multi-host checks, builds both the homelab and synthetic NixOS system closures, and executes the NixOS VM integration test. The VM test uses a disposable tmpfs volume and does not touch production storage.

The tests cover important invariants such as:

* enabled services and service dependencies
* network and service exposure configuration
* storage declarations and mount dependencies
* DNS configuration and host isolation
* generated notification script settings
* monitoring services and timers
* backup configuration and removal of obsolete service definitions

See [CI and required checks](docs/ci.md) for the workflow and branch-protection setup.

See the [production deployment runbook](docs/deployment.md) for the complete build, dry-activation, temporary test, switch, runtime validation, and rollback procedure.

## Design principles

### Declarative infrastructure

Configuration belongs in Git wherever practical. The desired server state should be represented by Nix rather than by undocumented manual changes.

### Explicit dependencies

Systemd dependencies, persistent storage requirements, service ordering, backup ordering, and secret relationships are declared rather than inferred from startup timing.

### Recoverability

Backups are treated as an operational feature rather than an afterthought. Database dumps and application state are captured together where consistency requires it, and restore paths are tested against real Restic snapshots.

### Minimal privilege

Services use dedicated users where supported by their NixOS modules, while secrets and administrative operations remain restricted to the system components that require them.

### Test before activation

Configuration changes are validated with the Nix test suite and a build before being activated on the host.

## Roadmap

The v1.0.0 milestone established the declarative NixOS infrastructure and native service architecture. **v1.1.0 completed the reliability milestone**, adding off-site backups, independent remote retention, automated repository verification, representative restore testing, and documented disaster recovery. **v1.2.0 completes the Namecheap Dynamic DNS integration**, keeping the homelab's public IPv4 records synchronized with its residential WAN address.

| Version | Focus | Status |
|---|---|---|
| **v1.0.0** | NixOS migration, native services, sops-nix, local Restic backups | Complete |
| **v1.1.0** | Off-site backups, retention, restore testing, disaster recovery | Complete |
| **v1.2.0** | Namecheap Dynamic DNS for public IPv4 records | Complete |
| **v1.3.0** | Host-agnostic architecture, multi-host testing, CI, deployment validation | Complete |
| **v1.4.0** | Backup freshness, SMART monitoring, recovery alerting | Planned |
| **v2.0.0** | Second host, WireGuard, selective infrastructure redundancy | Future |

v1.1.0 provides an independent off-site backup repository, enforced remote retention, weekly structural verification and representative restore testing, quarterly full-data verification, and a documented disaster-recovery procedure.

The completed **v1.2.0** release adds Namecheap Dynamic DNS for the homelab's public IPv4 records. The v1.3.0 architecture, synthetic multi-host configuration, VM integration test, CI pipeline, and required branch checks are implemented. The remaining v1.3.0 acceptance work is to deploy the promoted `main` commit to the homelab, verify runtime health, and publish the versioned release.

The v1.1.0 recovery procedure has not been rehearsed on a replacement host. The automated restore test validates representative `ntfy` data rather than proving complete recovery of every application. Backup-freshness alerting remains planned work.

See [`docs/roadmap.md`](docs/roadmap.md) for the detailed milestones and engineering objectives.

## Documentation

* [Architecture](docs/architecture.md)
* [Dynamic DNS](docs/dynamic-dns.md)
* [Backup and Restore](docs/backup-and-restore.md)
* [Disaster Recovery](docs/disaster-recovery.md)
* [Roadmap](docs/roadmap.md)
* [CI and required checks](docs/ci.md)
* [Production deployment](docs/deployment.md)
* [Application deployment platform](docs/application-deployment.md)

## License

This project is licensed under the [MIT License](LICENSE).
