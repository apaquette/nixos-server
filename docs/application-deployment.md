# Application Deployment Platform

## Objective

The homelab provides a reusable application deployment platform for Linux-based web applications. NixOS provisions the platform once; Jenkins builds and deploys applications without requiring application-specific NixOS configuration or a host rebuild for every application.

There is one deployment backend: immutable OCI images managed by Podman and systemd Quadlet. Caddy is the host-level ingress and TLS endpoint for every application.

Static and server-side applications differ only in the process packaged into the image:

| Application | Production container | HTTP behaviour |
|---|---|---|
| React/Vite, Vue, Angular, Blazor WebAssembly | Lightweight Caddy image with the built assets | Caddy serves files and applies SPA route fallback |
| ASP.NET Core, FastAPI, Django, Express, Spring Boot, Go | Application and runtime dependencies | Application listens on its configured HTTP port |

This avoids a separate static publishing mechanism. Build artefacts, deployment manifests, image digests, service lifecycle, health checks, and rollback all use the same workflow.

## Architecture

```text
                         Jenkins (LAN only)
                                  |
                             checkout
                                  |
                          rootless Podman
                           build OCI image
                                  |
                           OCI registry
                                  |
                       digest-pinned image ref
                                  |
                       deployment manifest
                                  |
                   deploy-container-service
                                  |
                         rootful Podman
                           pull exact image
                                  |
                         Quadlet .container
                                  |
                       systemd app.service
                                  |
                      127.0.0.1:<host-port>
                                  |
                         host-level Caddy
                         TLS + reverse_proxy
                                  |
                              Internet
```

NixOS owns the generic deployment directories, permissions, Caddy import, Podman installation, Quadlet generator, Jenkins build tooling, and restricted deployment helper. Application-specific Quadlet and Caddy files are generated at deployment time outside the Nix store.

Jenkins remains LAN-only. It builds images with rootless Podman under its own unprivileged system account, pushes them to a registry, stages a deployment manifest, and invokes the restricted helper. It does not receive access to the rootful Podman socket or direct write access to application releases, Quadlet files, Caddy configuration, secrets, or runtime data.

The sudo-allowed `deploy-container-service` command is only a launcher. It asks the system service manager to run the fixed Python deployment controller in a short-lived transient system service, waits for its result, and forwards its output to Jenkins. This is an intentional privilege boundary: sudo cannot restore capabilities removed from the Jenkins service's capability bounding set, so rootful Podman must not run inside the Jenkins process tree. The transient service is started by PID 1 with the normal privileges of a system service; the controller still validates the operation, application ID, release digest, and staged manifest. The launcher does not accept an arbitrary executable or shell command.

Host Caddy is the only public ingress. It terminates TLS and proxies to an application's unique loopback-only host port. Applications do not need to implement TLS or be exposed directly to the LAN.

## Application image contract

Each application is delivered as one Linux OCI image. The initial platform contract supports one HTTP listener per application. The container may listen on any internal port; the deployment manifest maps that port to a unique host port in the reserved range `20000-29999`.

An image should:
- contain the application and all production runtime dependencies;
- expose one HTTP endpoint;
- listen on the configured container port on all container interfaces (for example, `0.0.0.0`), not only the container's loopback interface;
- handle termination signals and shut down cleanly;
- write persistent data only to `/data` when persistence is enabled;
- provide a health endpoint when practical.

### Static frontend images

A static frontend uses a multi-stage Dockerfile. The build stage installs the project's dependencies and generates the production assets. The final stage copies only those assets into a small HTTP server image.

The React Project Manager example uses Node.js only in the image's build stage. The stage installs the lockfile-pinned dependencies, runs linting, and produces the production bundle. Caddy is used in the final stage to serve `/srv` on port `8080`, enable compression, and fall back to `index.html` for client-side routes. The outer host Caddy then reverse-proxies to that container in exactly the same way it proxies an API service.

Example files:

- [React multi-stage Dockerfile](../examples/Dockerfile.react-project-management)
- [Caddy SPA configuration](../examples/Caddyfile.react-spa)
- [Container build context exclusions](../examples/dockerignore.react-project-management)
- [Generic Jenkins pipeline](../examples/Jenkinsfile.container-service)

Copy these example files into the React application repository as `Dockerfile`, `Caddyfile`, `.dockerignore`, and `Jenkinsfile`, respectively. Update `APP_ID`, `IMAGE_REPOSITORY`, `HOST_PORT`, and any health-check settings in the Jenkinsfile before enabling deployment. Set `SMOKE_TEST_PATH` to a client-side route (for example, `/__deployment_route_check`) to verify the SPA fallback in addition to the root health check.

The final runtime image contains Caddy and the generated site only. Node.js is used during the image build and is not part of the production image.

### Server-side application images

Server-side applications use their own runtime as the image entrypoint. A .NET example would publish an ASP.NET Core application into a runtime image; a Python example would package the application and its pinned dependencies; a Node.js server would use a production-only dependency stage.

Jenkins does not need to know which language or framework an image uses. It builds the image from the repository's Dockerfile, pushes it, and deploys the immutable digest.

A generic pipeline example is provided in [Jenkinsfile.container-service](../examples/Jenkinsfile.container-service).

## Deployment manifest

The deployment helper accepts a strict five-field JSON contract. Unknown fields are rejected; the manifest cannot supply a hostname, raw Quadlet settings, Caddy directives, arbitrary bind mounts, or unsupported runtime features. The helper derives the hostname from the application ID and configured namespace.

Example:

```json
{
  "image": "ghcr.io/apaquette/example-api@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "container_port": 8080,
  "host_port": 20001,
  "health_path": "/health",
  "persistent_data": false
}
```

The image must be registry-qualified and pinned by SHA-256 digest. A mutable tag such as `latest` is rejected. The hostname is derived by the deployment helper from the application ID and the NixOS-configured application domain; Jenkins does not supply a hostname in the manifest.

The host port must be within `20000-29999`, and it must not already be assigned to another managed Quadlet service. Memory and CPU limits are fixed platform defaults of `512M` and `100%`.

The release ID is the SHA-256 hash of the exact deployment manifest staged by Jenkins. Since the manifest includes the image digest and deployment settings, rebuilding the same Git commit into a different image produces a distinct release.

## Runtime layout

```text
/var/lib/container-apps/<app-id>/
├── releases/
│   ├── <manifest-sha256>.json
│   └── ...
├── current -> releases/<manifest-sha256>.json
├── data/                  # optional persistent /data mount
└── .deploy.lock

/var/lib/container-service-deploy/incoming/
└── <app-id>-<manifest-sha256>.json

/etc/containers/systemd/
└── application-<app-id>.container

/var/lib/caddy/sites-enabled/
└── <app-id>.caddy
```

The versioned manifest and `current` link provide the deployment history. Each release ID is the SHA-256 hash of its submitted manifest. The OCI image itself is stored in Podman's image store and referenced by digest. Five recent manifest releases are retained.

## Runtime isolation and lifecycle

The host runs rootful Podman through NixOS `virtualisation.podman` and the Quadlet systemd generator. Each `.container` file is converted into a systemd service.

Generated services:
- use `UserNS=auto` so container UIDs map to subordinate host UIDs rather than host root;
- allocate those ranges from a dedicated non-login `containers` system account. Its separate subordinate UID/GID pool is reserved for rootful Podman and does not overlap Jenkins' rootless build ranges;
- drop all Linux capabilities and enable `NoNewPrivileges`;
- bind the published port only to `127.0.0.1`;
- use systemd restart handling and configurable `MemoryMax` and `CPUQuota` limits;
- can mount an optional persistent host directory at `/data`;

The host port is not opened to the LAN or Internet. Caddy is the only intended ingress. The container itself is not directly reachable from external clients.

Caddy terminates TLS and reverse-proxies to the loopback port. When a health path is configured, Caddy performs active upstream health checks. The same routing model applies to static sites and server-side applications.

Useful operations:

```sh
systemctl status application-<app-id>.service
journalctl -u application-<app-id>.service
podman images
sudo -n deploy-container-service current <app-id>
sudo -n deploy-container-service rollback <app-id> <release-id>
sudo -n deploy-container-service undeploy <app-id>
```

A deployment pulls the exact image digest before changing the active service. The helper validates and stores the manifest, writes the Quadlet unit and Caddy snippet, reloads systemd, restarts the application service, and reloads Caddy. If activation or the Caddy reload fails, it attempts to restore the previous manifest, image, Quadlet definition, service, and route. If that recovery also fails, the helper reports both errors and retains the release manifest needed to identify the current state. Rollback uses the same activation and recovery path after pulling the selected release's pinned image. The deployment retention policy keeps the current and immediately previous active releases as well as the newest history, so Jenkins can roll back if its external smoke test fails. When a first deployment fails its smoke test, Jenkins calls `undeploy` to remove the service and Caddy route while preserving the release history, persistent data, and separately provisioned secrets.

## Persistent data and secrets

Persistent application data is opt-in. When enabled, the host creates `/var/lib/container-apps/<app-id>/data` and mounts it at `/data` in the container using Podman's `:U` ownership handling. The container image should use `/data` for information that must survive image replacement. This data is not automatically backed up by the deployment helper; add it to the appropriate backup and restore policy before relying on it.

Application secret injection is not supported in the initial deployment contract. Do not bake credentials into images, build arguments, manifests, or logs. Applications that require runtime secrets should wait for a separately designed secret integration rather than relying on ad-hoc environment files.

## Registry access

The Jenkins build agent and production deployment controller use separate registry credentials:

- Jenkins uses the credential ID `ghcr-publish` with rootless Podman to push images.
- The rootful deployment controller uses a SOPS-managed Podman authentication file to pull private images.

The production authentication file is provisioned by `modules/sops.nix` at `/run/secrets/ghcr-auth.json`. It is owned by root with mode `0400`. The deployment helper passes it explicitly to every `podman pull`, including pulls performed during rollback. Jenkins does not receive or stage this credential.

### Editing SOPS secrets on the homelab

The interactive SOPS CLI uses the same host age identity as sops-nix. The NixOS configuration exports `SOPS_AGE_KEY_FILE` for login sessions and grants read-only access to `/var/lib/sops-nix/key.txt` through the dedicated `sops-editors` group. The key remains owned by root; the directory is `root:sops-editors` with mode `0750`, and the key is `root:sops-editors` with mode `0440`.

Only the `apaquette` administrator account belongs to `sops-editors`. This intentionally allows that account to decrypt every secret in the host's SOPS file, so do not add service accounts or other users to this group.

Before this change has been deployed, use the existing root-owned host identity explicitly for the one-time bootstrap edit:

```sh
sudo --preserve-env=EDITOR,VISUAL,SOPS_EDITOR env \
  SOPS_AGE_KEY_FILE=/var/lib/sops-nix/key.txt \
  sops secrets/homelab.yaml

sudo chown apaquette:apaquette secrets/homelab.yaml
```

This runs the editor as root and restores ownership of the encrypted file to the repository user afterwards. Alternatively, edit the file on a trusted workstation that already has one of the configured recipient identities.

After deploying the configuration, start a new SSH login so the updated group membership and `SOPS_AGE_KEY_FILE` environment variable take effect. From the repository root, edit the encrypted secrets file directly:

```sh
sops secrets/homelab.yaml
```

No `sudo` or per-session environment-variable setup is required. The same command can be used whenever adding or rotating a host secret.

### Provision the GHCR pull credential

Create a GitHub personal access token (classic) with the `read:packages` scope. The token must be authorized to read the packages owned by `apaquette`. Use `apaquette` as the registry username.

On a trusted workstation with Podman installed, create a temporary authentication file. Podman prompts for the token without putting it in shell history. If you create the file on a different machine, transfer it to the homelab over an authenticated, encrypted channel and remove the temporary copy from the workstation after provisioning:

```sh
auth_file=$(mktemp)
podman login ghcr.io --authfile "$auth_file" --username apaquette
cat "$auth_file"
```

Keep the displayed JSON private. Edit the encrypted host secrets file:

```sh
sops secrets/homelab.yaml
```

Add the following key, replacing the example JSON with the complete contents of the temporary authentication file. Preserve the YAML block indentation:

```yaml
ghcr:
  auth_json: |
    {
      "auths": {
        "ghcr.io": {
          "auth": "BASE64_USERNAME_COLON_TOKEN"
        }
      }
    }
```

Do not add the temporary JSON file or the token in plaintext to Git. SOPS encrypts the complete JSON value as part of `secrets/homelab.yaml`. After saving the encrypted file, remove the temporary file:

```sh
rm -f "$auth_file"
```

The `ghcr/auth_json` SOPS key is read by `modules/sops.nix`; the decrypted file is available only to root at `/run/secrets/ghcr-auth.json`. Add this encrypted SOPS change to the normal infrastructure change/release process. Do not activate the new NixOS configuration until the key exists and can be decrypted.

After activation, verify the file metadata without displaying its contents:

```sh
sudo stat -c '%U %G %a %n' /run/secrets/ghcr-auth.json
```

Expected output is `root root 400 /run/secrets/ghcr-auth.json`. Test access to a private image using a known digest:

```sh
sudo podman pull \\
  --authfile /run/secrets/ghcr-auth.json \\
  ghcr.io/apaquette/example-api@sha256:<64-character-image-digest>
```

Once this succeeds, Jenkins deployments and rollbacks use the same authentication file automatically. If the file is missing, the deployment helper stops before invoking Podman and reports that the SOPS key must be provisioned.

## Jenkins controller and build-agent isolation

Jenkins runs as two separate systemd services and operating-system accounts on the homelab.

The controller runs as `jenkins`. It owns the Jenkins home directory and handles the web UI, job scheduling, plugins, credentials, and build metadata. It does not receive the rootless Podman toolchain, subordinate UID/GID mappings, deployment staging-group membership, or permission to invoke the deployment helper. Its systemd service retains the NixOS module's default filesystem, namespace, capability, and process isolation.

The dedicated `jenkins-agent` account runs the static `homelab-podman` inbound agent. It owns `/var/lib/jenkins-agent`, rootless Podman storage, and its own subordinate UID/GID range. The range is separate from the rootful `containers` account's allocation pool. The agent connects to the controller at `http://127.0.0.1:8082/` using WebSocket; the matching `agent.jar` is downloaded from the controller when the service starts, and no additional inbound TCP port is exposed.

The agent secret is created when the permanent node is registered in Jenkins. Its value is stored under `jenkins/agent_secret` in the encrypted host SOPS file and supplied to systemd using `LoadCredential`. It is not embedded in Nix configuration, placed in the Nix store, or passed directly as a command-line secret. See [CI and required checks](ci.md#dedicated-jenkins-build-agent) for the node setup and secret-provisioning procedure.

Only `jenkins-agent` belongs to the `jenkins-deploy` group and can write staged manifests to `/var/lib/container-service-deploy/incoming`. It alone can invoke the fixed `deploy-container-service` launcher through a named passwordless sudo rule. The launcher still starts the privileged controller in a transient root systemd service; the agent never receives the rootful Podman socket or direct write access to Quadlet definitions, Caddy configuration, release metadata, application data, or secrets.

Rootless Podman still requires a less restrictive systemd sandbox on the build agent: user namespaces, subordinate-ID mapping, delegated cgroups, `AF_NETLINK`, and controlled access to `/dev/net/tun`. Its filesystem remains restricted to its workspace, runtime directory, and manifest inbox. Build scripts run as `jenkins-agent`, not as the Jenkins controller account.

This is account and filesystem separation on one machine, not a separate kernel boundary. A compromised build can still exercise the agent's deployment authority over every application in the namespace. Treat the agent and every job permitted to use it as trusted production infrastructure. Only reviewed, trusted repositories and branches should receive the `homelab-podman` label; never run arbitrary pull-request code with deployment credentials.

## DNS

The existing explicit service A + Dynamic DNS records remain unchanged.

Add these records in Namecheap Advanced DNS:

| Type | Host | Value |
|---|---|---|
| A + Dynamic DNS | `apps-origin` | Current homelab public IPv4 |
| CNAME | `*.apps` | `apps-origin.alexpaquette.dev` |

The `apps-origin` A record is updated by ddclient. The wildcard CNAME remains a one-time manual record. Validate that Namecheap accepts `*.apps` and that public DNS resolves as expected before relying on it. dnsmasq maps the application namespace to the homelab LAN address for local clients.

## Validation and activation

CI evaluates the flake, runs declarative configuration assertions, runs the application deployment helper unit tests, builds both NixOS system closures, and runs the homelab VM integration test. CI does not activate the homelab or prove production Podman runtime behaviour.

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

This is a general application deployment platform, not an unrestricted PaaS. The initial contract supports one Linux OCI image, one HTTP listener, one Caddy hostname, one optional `/data` volume, a health-check path, and fixed systemd resource limits per application (`512M` memory and `100%` CPU quota).

The following are not implemented:
- multi-container Compose or Kubernetes workloads;
- arbitrary TCP/UDP ingress or multiple container ports;
- automatic database creation, migration orchestration, or database credentials;
- automatic backup policy generation for persistent data;
- application runtime secret injection;
- GPU/device passthrough;
- scheduled image updates or registry polling;
- dynamic port allocation;
- blue/green or zero-downtime multi-replica deployment.

These capabilities can be introduced as separate, tested platform features when an actual application requires them. Avoid adding generic knobs without a concrete use case.

## Operational constraints

- Do not grant Jenkins unrestricted sudo, rootful Podman socket access, or direct write access to runtime configuration.
- Do not deploy unreviewed pull-request content to production.
- Serialize deployments in Jenkins and with the helper's per-application lock.
- Use immutable image digests and SHA-256 deployment-manifest release IDs.
- Keep app IDs lowercase and DNS-safe.
- Reserve a unique host port between `20000` and `29999` for each application.
- Keep private registry credentials outside Jenkins staging and deployment manifests.
- Keep production NixOS activation operator-controlled.
