# Application Deployment Platform

## Objective

The homelab provides a reusable, technology-agnostic application deployment platform. NixOS provisions the platform once; Jenkins deploys applications without adding application-specific NixOS options or rebuilding the host for each application.

The platform has two deployment backends:

| Backend | Artifact | Runtime |
|---|---|---|
| Static site | Build artifact containing a root-level `index.html` | Caddy `file_server` |
| Container service | OCI image pinned by SHA-256 digest | Rootful Podman, systemd Quadlet, and Caddy reverse proxy |

Static sites do not need a production application server. Server-side applications run in OCI containers, so their runtime dependencies are packaged with the image rather than installed in the homelab's global environment.

## Architecture

```text
                         Jenkins (LAN only)
                                  |
                +-----------------+------------------+
                |                                    |
        Static build artifact                  OCI image build
                |                                    |
        publish-static-site                    rootless Podman
                |                                    |
                v                                    v
        /srv/www/apps/...                      OCI registry
                |                                    |
                v                                    v
          Caddy file_server                 deploy-container-service
                                                     |
                                            rootful Podman pull
                                                     |
                                             Quadlet .container
                                                     |
                                             systemd app.service
                                                     |
                                        127.0.0.1:<reserved-port>
                                                     |
                                                     v
                                              Caddy reverse_proxy
```

NixOS owns the generic directories, permissions, Caddy import, Podman installation, Quadlet generator, Jenkins build tooling, and narrowly scoped deployment helpers. Application-specific site and service definitions are generated at deployment time outside the Nix store.

Jenkins remains LAN-only. It builds OCI images with rootless Podman under its own system account, pushes them to a registry, stages a deployment manifest, and invokes the relevant restricted helper. It does not receive access to the rootful Podman socket or direct write access to application releases, Quadlet files, or Caddy configuration.

## Static-site backend

The static-site backend is intended for Vite/React, Vue, Angular, static Blazor WebAssembly, documentation sites, and other frameworks that produce files suitable for an ordinary HTTP file server.

### Runtime layout

```text
/srv/www/apps/<app-id>/
├── releases/
│   ├── <commit-sha>/
│   └── ...
├── current -> releases/<commit-sha>
└── .deploy.lock

/var/lib/static-site-deploy/incoming/
└── <app-id>-<commit-sha>.tar.gz

/var/lib/caddy/sites-enabled/
└── <app-id>.caddy
```

The helper accepts an archive with a root-level `index.html`, validates archive paths and entry types, publishes an immutable root-owned release, atomically switches `current`, and registers a fixed Caddy `file_server` site on first deployment. Five recent releases are retained.

```sh
sudo -n publish-static-site deploy <app-id> <commit-sha>
sudo -n publish-static-site rollback <app-id> <commit-sha>
```

The helper does not accept arbitrary Caddy directives or caller-supplied hostnames. It derives the hostname from the application ID and configured `apps` namespace.

The original React example is in [Jenkinsfile.react-project-management](../examples/Jenkinsfile.react-project-management).

## Container-service backend

The container backend is for applications that need a server process: ASP.NET Core, FastAPI, Django, Express, Spring Boot, Go HTTP servers, and other applications that can be built into a Linux OCI image.

The first implementation supports one HTTP container per application. The container can listen on any port internally; Caddy reaches it through a reserved host port bound only to `127.0.0.1`.

### Runtime layout

```text
/var/lib/container-apps/<app-id>/
├── releases/
│   ├── <commit-sha>.json
│   └── ...
├── current -> releases/<commit-sha>.json
├── data/                  # optional persistent /data mount
├── secrets.env            # optional root-managed environment file
└── .deploy.lock

/var/lib/container-service-deploy/incoming/
└── <app-id>-<commit-sha>.json

/etc/containers/systemd/
└── <app-id>.container

/var/lib/caddy/sites-enabled/
└── <app-id>.caddy
```

The deployment manifest is a strict JSON contract. Unknown fields are rejected; it cannot supply raw Quadlet settings, Caddy directives, arbitrary bind mounts, or a hostname outside the configured namespace.

Example:

```json
{
  "hostname": "example-api.apps.alexpaquette.dev",
  "image": "ghcr.io/apaquette/example-api@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "container_port": 8080,
  "host_port": 20001,
  "health_path": "/health",
  "persistent_data": false,
  "secrets_file": false,
  "memory_max": "512M",
  "cpu_quota": 100
}
```

The image must be registry-qualified and digest-pinned. A mutable tag such as `latest` is rejected. The commit SHA identifies the deployment manifest version; the image digest identifies the exact OCI artifact.

### Runtime isolation and lifecycle

The host runs rootful Podman through NixOS `virtualisation.podman` and the Quadlet systemd generator. Each `.container` file is converted to a systemd service.

Generated services:
- use `UserNS=auto` so container UID 0 maps to a subordinate host UID range rather than host root;
- drop all Linux capabilities and enable `NoNewPrivileges`;
- bind the published port only to `127.0.0.1`;
- use systemd restart handling and configurable `MemoryMax` and `CPUQuota` limits;
- can mount an optional persistent host directory at `/data`;
- can read an optional root-managed environment file.

The current implementation reserves host ports in the range `20000-29999`. Port conflicts with other managed Quadlet files are rejected before activation. The host does not open these ports to the LAN or Internet; Caddy is the only intended ingress.

Caddy terminates TLS and reverse-proxies to the loopback port. When a health path is configured, Caddy uses active upstream health checks. The container itself is not directly reachable from an external client.

Useful operations:

```sh
systemctl status <app-id>.service
journalctl -u <app-id>.service
sudo -n deploy-container-service current <app-id>
sudo -n deploy-container-service rollback <app-id> <commit-sha>
```

A deployment pulls the exact image digest before replacing the active service. The helper stores the validated manifest, writes the Quadlet unit and Caddy snippet, reloads systemd, restarts the application service, and reloads Caddy. If activation fails, it attempts to restore the previous manifest, Quadlet definition, service, and route. Five release manifests are retained.

### Persistent data and secrets

Persistent application data is opt-in. When enabled, the host creates `/var/lib/container-apps/<app-id>/data` and mounts it at `/data` in the container using Podman's `:U` ownership handling. The container image should be built to use `/data` for data that must survive image replacement.

Secrets are not stored in the OCI image or deployment manifest. When `secrets_file` is enabled, the service consumes:

`/var/lib/container-apps/<app-id>/secrets.env`

That file must be a root-owned regular file with permissions `0600` or stricter. Provision and update it separately through the host's secret-management process; Jenkins cannot write to it. Do not put secrets in a repository, image build arguments, the deployment manifest, or application logs.

Persistent data and secret files are separate from versioned image releases. They are not automatically backed up by this deployment helper. Add them to the appropriate application backup and restore policy before relying on them.

### Registry access

The Jenkins build agent authenticates to the registry using the Jenkins credential ID `ghcr-publish`. The example pipeline builds and pushes to GitHub Container Registry and records the returned image digest.

The production helper pulls the image as root using the host's rootful Podman credential store. Public images can be pulled without additional host credentials. For a private registry, provision a read-only pull credential for the rootful Podman runtime separately; the Jenkins push credential is not automatically available to rootful Podman.

### Jenkins build isolation

The Jenkins account has its own subordinate UID/GID range and uses rootless Podman to build images. It does not share the rootful runtime image store.

The Jenkins systemd service requires user namespaces, subordinate-ID mapping helpers, and delegated cgroup access for rootless image builds. This requires relaxing `PrivateUsers`, `RestrictNamespaces`, `NoNewPrivileges`, and `ProtectControlGroups` for the Jenkins service. Jenkins remains an unprivileged account and has no access to the rootful Podman socket. Its only privileged operation is the application deployment helper.

This increases the impact of a compromised Jenkins pipeline. Only configure trusted application repositories and reviewed production branches in this Jenkins instance. Do not run arbitrary pull-request code with production deployment credentials.

## Jenkins examples

- Static React/Vite application: [Jenkinsfile.react-project-management](../examples/Jenkinsfile.react-project-management)
- OCI application service: [Jenkinsfile.container-service](../examples/Jenkinsfile.container-service)

The container example expects the application repository to provide a `Containerfile` or `Dockerfile` and an HTTP endpoint on the configured container port. Configure the Jenkins `ghcr-publish` username/password credential before running it. Change the application ID, hostname, registry repository, container/host ports, health path, persistence flag, secrets flag, and resource limits to match the application.

## DNS

The existing explicit service A + Dynamic DNS records remain unchanged.

Add these records in Namecheap Advanced DNS:

| Type | Host | Value |
|---|---|---|
| A + Dynamic DNS | `apps-origin` | Current homelab public IPv4 |
| CNAME | `*.apps` | `apps-origin.alexpaquette.dev` |

The `apps-origin` A record is updated by ddclient. The wildcard CNAME remains a one-time manual record. Validate that Namecheap accepts `*.apps` and that public DNS resolves as expected before relying on it. dnsmasq maps the application namespace to the homelab LAN address for local clients.

## Validation and activation

The CI pipeline validates Nix evaluation, declarative configuration assertions, both deployment-helper unit-test suites, system closure builds, and the homelab VM test. CI does not activate the homelab or prove production Podman runtime behavior.

Before the first production activation:

```sh
nix flake check --print-build-logs
nix build --no-link --print-build-logs .#nixosConfigurations.homelab.config.system.build.toplevel
```

After the operator-controlled NixOS activation, verify:

- `systemctl is-active caddy`
- `systemctl is-active jenkins`
- `podman info`
- Jenkins can build and push an image rootlessly.
- The rootful Podman runtime can pull the digest-pinned image.
- The Quadlet-generated service is active and listens only on its reserved loopback port.
- Caddy serves the HTTPS hostname and reports the upstream healthy.
- Existing service routes, LAN-only restrictions, public DNS records, and backup services are unchanged.

Do not activate the configuration automatically from CI. Use the repository's production deployment runbook and review the generated system closure before switching the host.

## Initial scope and limitations

This is a generic application platform, not an unrestricted PaaS. The container backend currently supports one Linux OCI image, one HTTP listener, one Caddy hostname, one optional `/data` volume, one optional environment file, and fixed systemd resource limits per service.

The following are not implemented:
- multi-container Compose or Kubernetes workloads;
- arbitrary TCP/UDP ingress or multiple container ports;
- automatic database creation, migration orchestration, or database credentials;
- automatic backup policy generation for persistent data;
- automatic provisioning or rotation of `secrets.env`;
- GPU/device passthrough;
- scheduled image updates or registry polling;
- dynamic port allocation;
- blue/green or zero-downtime multi-replica deployment.

These capabilities can be introduced as separate, tested platform features when an actual application requires them. Avoid adding generic knobs without a concrete use case.

## Operational constraints

- Do not grant Jenkins unrestricted sudo, rootful Podman socket access, or direct write access to runtime configuration.
- Do not deploy unreviewed pull-request content to production.
- Serialize deployments in Jenkins and with the helper's per-application lock.
- Use immutable image digests and full Git commit SHAs.
- Keep app IDs lowercase and DNS-safe; each app ID can be registered with only one backend.
- Reserve a unique host port between `20000` and `29999` for each container service.
- Keep private registry credentials outside Jenkins staging and deployment manifests.
- Keep production NixOS activation operator-controlled.
