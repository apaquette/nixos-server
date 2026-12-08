# Static Application Hosting

## Overview

The homelab provides generic static hosting for applications deployed by Jenkins. NixOS provisions this capability once; new applications do not require application-specific NixOS configuration.

The first application is the React Project Manager at:

`https://project-manager.apps.alexpaquette.dev`

## Architecture

- NixOS provisions `/srv/www/apps`, Jenkins staging, the Caddy site-import directory, permissions, and a restricted `publish-static-site` helper.
- Jenkins checks out a repository-owned Jenkinsfile, runs its Node.js build, archives the static output, and invokes the helper.
- The helper validates application IDs, commit identifiers, and archive contents; publishes immutable releases; atomically updates `current`; registers a fixed Caddy site configuration on first deployment; and retains the five most recent releases.
- Caddy serves the files directly. Node.js is used for builds only; it is not a production web server.
- Jenkins remains LAN-only. Its sudo permission is limited to the named deployment helper.

## Runtime directories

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
├── _empty.caddy
└── <app-id>.caddy
```

Published release directories and Caddy snippets are owned by root and readable by the Caddy group. Jenkins can write only to its staging directory; it cannot write application releases or Caddy configuration directly.

## DNS

The existing explicit service A + Dynamic DNS records remain unchanged.

Add the following records in Namecheap Advanced DNS:

| Type | Host | Value |
|---|---|---|
| A + Dynamic DNS | `apps-origin` | Current homelab public IPv4 |
| CNAME | `*.apps` | `apps-origin.alexpaquette.dev` |

The `apps-origin` A record is updated by the existing ddclient service. The wildcard CNAME is a one-time manual record and is not managed by ddclient. Validate in Namecheap that the host `*.apps` is accepted and resolves as expected before relying on it.

The NixOS dnsmasq configuration maps `apps.alexpaquette.dev` and its subdomains to the homelab LAN address, allowing clients on the LAN to reach the service without hairpin NAT.

Validate DNS before activating a public application:

```sh
dig +short A apps-origin.alexpaquette.dev
dig +short CNAME project-manager.apps.alexpaquette.dev
dig +short A project-manager.apps.alexpaquette.dev
```

## Jenkins job setup

The first application's pipeline is provided in [examples/Jenkinsfile.react-project-management](../examples/Jenkinsfile.react-project-management). Copy it to the root of the `apaquette/react-project-management` repository as `Jenkinsfile` when the application-repository PR is available. It runs `npm ci`, lint, build, packages `dist/`, deploys through the restricted helper, smoke-tests HTTPS, and rolls back to the previously active release if a later deployment or smoke test fails.

Configure a Pipeline job on the existing LAN-only Jenkins instance:

1. Confirm the Jenkins Pipeline plugin is installed and enabled.
2. Create a Pipeline job for the application repository.
3. Select **Pipeline script from SCM**.
4. Use Git and the public repository URL.
5. Set the production branch to `*/main` and script path to `Jenkinsfile`.
6. Enable SCM polling. A public webhook is not required and Jenkins should remain LAN-only.

The NixOS Jenkins module puts Git and Node.js 22 on the Jenkins service PATH. Node.js is used for the build only.

## Deploy and rollback interface

The helper exposes two operations:

```sh
sudo -n publish-static-site deploy <app-id> <commit-sha>
sudo -n publish-static-site rollback <app-id> <commit-sha>
```

A deploy archive must be present at:

`/var/lib/static-site-deploy/incoming/<app-id>-<commit-sha>.tar.gz`

The archive must contain a root-level `index.html` and only regular files/directories. Symlinks, hard links, device entries, absolute paths, parent traversal, excessive file counts, and oversized archives are rejected.

The helper creates a host under `<app-id>.apps.alexpaquette.dev` using a fixed Caddy template. It does not accept arbitrary Caddy directives or a caller-supplied hostname. On first deployment it registers the snippet and reloads Caddy; subsequent build updates only switch the stable `current` symlink. If the first Caddy reload fails, the helper removes the new site snippet and restores the previous `current` target.

Five recent releases are retained. Rollback selects one of the retained commit directories and atomically changes `current`; it does not rebuild the application or reload Caddy.

## Validation

Before production activation:

```sh
nix flake check --print-build-logs
nix build --no-link --print-build-logs .#nixosConfigurations.homelab.config.system.build.toplevel
```

After applying the NixOS capability, verify:

- `systemctl is-active caddy`
- `systemctl is-active jenkins`
- `/srv/www/apps` is root-owned and not writable by Jenkins.
- Jenkins can create archives in the incoming directory.
- Caddy can read the placeholder and application site snippets.
- Existing Caddy routes, LAN-only restrictions, and explicit public DNS records remain unchanged.

Validate the new application URL after the first Jenkins deployment and confirm that a page refresh returns the application rather than a 404.

## Operational constraints

- Do not grant Jenkins unrestricted sudo or direct write access to Caddy configuration.
- Do not deploy unreviewed pull-request content to production.
- Serialize deployments in Jenkins and with the helper's per-application lock.
- Keep site identifiers to lowercase DNS-safe labels.
- Do not add app-specific DNS entries or NixOS virtual hosts.
- Production NixOS activation remains operator-controlled using the repository's deployment runbook.
