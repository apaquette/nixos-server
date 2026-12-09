# Continuous Integration

GitHub Actions validates pull requests and pushes targeting `main` or `dev`.

The workflow is defined in `.github/workflows/ci.yml` and separates evaluation, declarative tests, system builds, and VM integration so failures are attributable to a specific validation stage.

## Required CI jobs

| Job | Validation |
|---|---|
| **Flake evaluation** | Evaluates the flake outputs and both NixOS configurations without building derivations |
| **Declarative configuration tests** | Builds the host configuration, multi-host regression checks, and the unified OCI application deployment helper Python unit tests |
| **Build homelab system** | Builds the production homelab system closure |
| **Build synthetic system** | Builds the non-production synthetic system closure |
| **Homelab VM integration test** | Boots the NixOS test VM and exercises health-check services, systemd timers, generated notification scripts, and a disposable storage mount |

The VM test uses a tmpfs-backed volume. It does not require production disks, RAID devices, secrets, or access to the real homelab.

## Local validation

Run the complete check suite from the repository root:

```bash
nix flake check --print-build-logs
```

The equivalent individual CI stages are:

```bash
nix flake check --no-build --print-build-logs

nix build --no-link --print-build-logs \
  .#checks.x86_64-linux.configuration \
  .#checks.x86_64-linux.multi-host \
  .#checks.x86_64-linux.container-service-helper

nix build --no-link --print-build-logs \
  .#nixosConfigurations.homelab.config.system.build.toplevel

nix build --no-link --print-build-logs \
  .#nixosConfigurations.synthetic.config.system.build.toplevel

nix build --no-link --print-build-logs \
  .#checks.x86_64-linux.homelab-vm
```

The VM test requires a Linux builder with KVM support. GitHub Actions runs it on `ubuntu-latest`.

## Required checks and branch ruleset

The repository's active `quality-gate` ruleset applies to:

- `dev`
- `main` (the repository's default branch)

It requires all five CI checks to pass before a pull request can merge:

- `Flake evaluation`
- `Declarative configuration tests`
- `Build homelab system`
- `Build synthetic system`
- `Homelab VM integration test`

The ruleset also requires pull requests and prevents branch deletion and non-fast-forward updates. Both long-lived branches therefore use the same CI quality gate.

To inspect or maintain the ruleset, open **Settings → Rules → Rulesets → quality-gate**. When changing a workflow job's display name, update the required-check entry in the ruleset as part of the same change; otherwise GitHub may wait for a status name that the workflow no longer emits.

A successful Actions workflow is not itself a deployment. CI evaluates and builds the configurations and runs the VM test, but it does not activate the homelab. Production deployment remains a deliberate operator action documented in [Production deployment](deployment.md).

## Dedicated Jenkins build agent

The Jenkins controller and build executor run as separate operating-system accounts on the homelab:

- `jenkins` runs the controller, web UI, scheduling, plugins, and credentials. It has Git for controller-side SCM operations, including retrieving Pipeline definitions, but no rootless Podman toolchain, subordinate UID/GID range, deployment staging-group membership, or permission to invoke the deployment helper.
- `jenkins-agent` runs the static `homelab-podman` inbound agent. It owns application checkout, the build workspace, rootless Podman storage, subordinate UID/GID range, deployment manifest staging, and the narrowly scoped deployment-helper permission.

Both services run on the same host. This separates the controller's filesystem and account privileges from build scripts, but it is not a separate-machine or kernel-level security boundary. The agent remains trusted because it can deploy or undeploy any application in the configured namespace. Do not run unreviewed pull-request code or other untrusted jobs on this agent.

### Register the permanent agent

Create the node in the existing Jenkins UI before deploying the NixOS agent service:

1. Open **Manage Jenkins → Nodes → New Node**.
2. Name it `homelab-podman` and select **Permanent Agent**.
3. Set the remote root directory to `/var/lib/jenkins-agent`.
4. Set the number of executors to `1`.
5. Set the label to `homelab-podman`.
6. Select **Only build jobs with label expressions matching this node**.
7. Select the inbound launch method (**Launch agents by connecting them to the controller**). The NixOS service connects using WebSocket over the existing localhost HTTP endpoint; no inbound TCP agent port needs to be exposed.
8. Save the node and copy its generated agent secret.

Add the secret to the encrypted host file at `secrets/homelab.yaml` using SOPS. The YAML key is:

```yaml
jenkins:
  agent_secret: <generated-agent-secret>
```

Merge this key into the existing encrypted document; do not replace its other entries or commit plaintext credentials. The NixOS configuration exposes the secret only as a root-owned runtime secret. systemd loads it into the agent service's private credential directory, and the Java process reads it from that file rather than receiving it as a command-line value.

The agent service automatically downloads the matching `agent.jar` from the local Jenkins controller on startup. It waits for Jenkins, SOPS, the agent user's runtime directory, and a non-empty secret before starting.

### Validate and disable built-in executors

After applying the NixOS configuration and confirming that `jenkins-agent.service` is active:

1. Confirm the `homelab-podman` node is online in **Manage Jenkins → Nodes**.
2. Run a trusted application pipeline and verify checkout, rootless Podman build, registry push, deployment-helper invocation, smoke test, and rollback handling.
3. Update each application Jenkinsfile to use `agent { label 'homelab-podman' }` rather than relying on whichever node is available. The repository's generic example already uses this label.
4. Only after agent-backed builds pass, open **Manage Jenkins → Nodes → Built-In Node → Configure** and set the built-in node's number of executors to `0`.

Do not set the built-in node to zero before the agent is online and tested. Otherwise, jobs will have no eligible executor.

### Agent operational checks

```sh
systemctl status jenkins
systemctl status jenkins-agent
journalctl -u jenkins-agent
id jenkins-agent
podman info --storage
```

The `jenkins-agent` account has a separate subordinate UID/GID range from rootful Podman's `containers` account. It is the only Jenkins identity in the `jenkins-deploy` group and the only identity allowed to invoke `deploy-container-service`. The controller retains its default systemd sandbox and does not receive Podman or deployment permissions.
