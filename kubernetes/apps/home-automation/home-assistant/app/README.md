# Home Assistant

A Kubernetes deployment of Home Assistant with automatic git-sync for
configuration management.

## Overview

This deployment runs Home Assistant Core with automatic configuration
synchronization from a GitHub repository using GitHub App authentication. The
configuration files are stored on NFS for persistence, and a sidecar container
automatically pulls changes from the git repository every 60 seconds.

## Features

- **Automatic Git Sync**: Configuration syncs from GitHub every 60 seconds
- **GitHub App Authentication**: Secure, auditable authentication using GitHub App
- **Configurable Branch**: Easy branch switching for testing configurations
- **NFS Persistence**: Configuration stored on NFS for multi-pod access
- **OIDC Integration**: Authentik integration for single sign-on
- **Custom Components**: Automatic installation of custom components (OIDC auth)
- **Secure Secrets**: Uses 1Password via External Secrets for credentials

## Architecture

```text
┌─────────────────────────────────────────────────────────────┐
│  Home Assistant Pod                                          │
│                                                              │
│  ┌──────────────┐    ┌──────────────┐    ┌──────────────┐  │
│  │   app        │    │  git-pull    │    │  ts-config   │  │
│  │  (HA Core)   │◄───│  (sidecar)   │    │  monitor     │  │
│  └──────┬───────┘    └──────┬───────┘    └──────────────┘  │
│         │                   │                               │
│         │                   │                               │
└─────────┼───────────────────┼───────────────────────────────┘
          │                   │
          ▼                   ▼
    ┌─────────────┐     ┌─────────────┐
    │  NFS        │     │  GitHub     │
    │  /config    │     │  Repository │
    └─────────────┘     └─────────────┘
          │                   │
          ▼                   │
    ┌─────────────┐           │
    │  External   │◄──────────┘
    │  Secret     │
    │ (1Password) │
    └─────────────┘
```

## Configuration

### 1Password Setup

The deployment expects these 1Password items:

#### `authentik-secrets`

- **HOMEASSISTANT_CLIENT_SECRET**: Authentik OIDC client secret

#### `CowDogMoo Github App`

- **ACTIONS_RUNNER_APP_ID**: GitHub App ID
- **ACTIONS_RUNNER_INSTALLATION_ID**: GitHub App installation ID

#### `cowdogmoo-renovate-bot-private-key`

- **private_key**: GitHub App private key (PEM format)

#### `ghcr-pull`

- **username**: GitHub user that owns the token
- **token**: GitHub token with only the `read:packages` scope, used to pull the
  private `ghcr.io/cowdogmoo/throwingshade` image (shared with dinner-planner)

### Git Sync Configuration

Configured in `helmrelease.yaml`:

- `GIT_SYNC_BRANCH`: Branch to sync (default: `main`)
- Repository: `https://github.com/CowDogMoo/homeassistant`
- Sync interval: 60 seconds

### throwingshade (`ts`)

The `install-ts` init container copies `ts` from the private
`ghcr.io/cowdogmoo/throwingshade` image into `/config/ts`, which the
`ts-config-monitor` and `ts-monitor` sidecars, the Home Assistant
shell_commands, and the weekly `troy-backup` CronJob run. The image tag is the
full throwingshade commit SHA; to update `ts`, build and push a new commit's
image (see the throwingshade template in warpgate-templates) and change the
`install-ts` tag.

At pod start the init container does nothing when `/config/ts` already matches
the image. Otherwise it stages the binary in `/config`, checks that it runs
`--version`, copies the previous binary to `/config/ts.bak`, and renames the
new one into place. Any failure inside that copy script (temp file, copy,
`--version`, backup, or rename) logs an error, leaves the existing
`/config/ts` untouched, and exits 1, so the whole pod stays in Init until the
cause (usually NFS being read-only or full) is fixed. Starting anyway would run
the older binary, which may not support coordinated mode and would talk to the
hub directly beside the owner. It runs as `65534:65534`, the owner of
`/config`.

#### Coordinated mode

The pod runs throwingshade in coordinated mode (see `docs/coordinated.md` in
the throwingshade repository). `ts monitor` in the `ts-monitor` sidecar is the
single owner of the hub; every other `ts` call submits to it over a Unix
socket instead of talking to the hub:

- `TS_COORDINATED=true` is set in the `app`, `ts-monitor`, and
  `ts-config-monitor` containers. The `troy-backup` CronJob execs `ts backup`
  in the `app` container, so it inherits the setting. A manual `ts` run from
  `kubectl exec` into those containers goes through the owner too.
- The `ts-run` `emptyDir` is mounted at `/run/ts` in those three containers
  and holds the owner's control socket (mode `0660`, which is why
  `ts-monitor` runs with group `65534`).
- The owner keeps its operation journal in `/var/lib/ts` on the `ts-state`
  `emptyDir`, mounted only in `ts-monitor`. It survives a `ts-monitor`
  container restart but not pod replacement (a rollout, any HelmRelease
  change, eviction, or node drain). A replacement pod starts with an empty
  journal, so an operation cut off by the replacement is not reported as
  `unknown` afterwards. The journal never replays movement either way.
- The controller runs one replica with the `Recreate` strategy so only one
  owner exists at a time.
- `ts-config-monitor` runs `ts health` every 60 seconds and only logs
  failures. It no longer deletes or regenerates `config.yaml`, which the owner
  maintains.
- `setup-ts` creates `config.yaml` once, when it is missing, with
  `TS_COORDINATED=false`, because no owner exists during init.

Coordinated mode only covers `ts`. The TRO.Y web UI, an older `ts` binary on
another machine, or another integration still reach the hub directly.

To roll back, turn coordinated mode off for every caller in one commit, never
for one container alone (a direct-mode client beside a running owner sends its
own hub requests again):

1. Remove `TS_COORDINATED` from the `app`, `ts-monitor`, and
   `ts-config-monitor` containers.
2. Restore the previous `ts-config-monitor` loop from git history.
3. Optionally set the `install-ts` tag back to the previous throwingshade
   commit. The copy script then installs that build (backing up the current
   one to `/config/ts.bak`) and still blocks startup if the copy fails.

Reverting the commit that enabled coordinated mode does all three. The
`ts-run` and `ts-state` volumes, the single replica, and `Recreate` are
harmless in direct mode. Because the env change alters the pod template,
`Recreate` stops the old pod, owner included, before the direct-mode pod
starts, and the journal is discarded with it.

A failed image pull is different: the pod stays in Init until the pull
succeeds. That happens on a registry outage when a new tag is first pulled,
when the `ghcr-pull` token has expired or been revoked, when the
`home-assistant-ghcr` ExternalSecret has not synced, or when the tag has no
arm64 image. Before bumping the tag, make sure the token is valid and the
image is pushed for arm64.

### NFS Storage

The `/config` directory is mounted from NFS:

- Server: the NAS (`NAS_ADDRESS` in the 1Password item `cluster-network-addresses`)
- Path: `/volume1/k8s/home-assistant`

## Deployment

### Prerequisites

1. 1Password Connect installed in cluster
2. `onepassword-connect` ClusterSecretStore configured
3. External Secrets Operator running
4. GitHub App with access to the homeassistant repository
5. NFS server accessible from the cluster

### Installation

1. Ensure all 1Password items exist with correct fields

2. Deploy via Flux (automatic):

   ```bash
   flux reconcile ks cluster-apps --with-source -n flux-system
   ```

3. Or manually apply:

   ```bash
   kubectl apply -f kubernetes/apps/home-automation/home-assistant/app/
   ```

## Operations

### View Pod Status

```bash
kubectl get pods -n home-automation -l app.kubernetes.io/name=home-assistant
```

### View Logs

```bash
# Home Assistant logs
kubectl logs -n home-automation -l app.kubernetes.io/name=home-assistant -c app

# Git sync logs
kubectl logs -n home-automation -l app.kubernetes.io/name=home-assistant -c git-pull -f

# Config monitor logs
kubectl logs -n home-automation -l app.kubernetes.io/name=home-assistant -c ts-config-monitor
```

### Testing Development Branches

To test configuration changes from a development branch:

1. Edit `helmrelease.yaml` and change the branch:

   ```yaml
   env:
     - name: GIT_SYNC_BRANCH
       value: "dev-branch"  # Change from "main"
   ```

2. Apply the change:

   ```bash
   kubectl apply -f kubernetes/apps/home-automation/home-assistant/app/helmrelease.yaml
   ```

3. The pod will restart and sync from the new branch

4. To return to main, change back to `value: "main"` and reapply

### Manual Configuration Access

```bash
# Exec into the pod
kubectl exec -it -n home-automation <pod-name> -c app -- sh

# View configuration
cd /config
ls -la

# Check git status
git status

# View current branch
git branch --show-current
```

**Note**: Manual git operations will be overridden by the git-pull sidecar
within 60 seconds. Use the `GIT_SYNC_BRANCH` environment variable to control
which branch is synced.

### Verify Git Sync is Working

```bash
# Check git-pull logs for sync messages
kubectl logs -n home-automation -l app.kubernetes.io/name=home-assistant -c git-pull --tail=20

# Expected output:
# Configured to sync branch: main
# Fetching latest changes from repository
# Successfully pulled latest changes from main
```

### Troubleshooting

#### Git sync not pulling changes

1. Check the git-pull container logs:

   ```bash
   kubectl logs -n home-automation <pod-name> -c git-pull
   ```

2. Verify GitHub App permissions:
   - App must have **Contents: Read** permission
   - App must be installed on the `CowDogMoo/homeassistant` repository

3. Verify External Secret is syncing:

   ```bash
   kubectl get externalsecrets -n home-automation
   kubectl describe externalsecret home-assistant-secrets -n home-automation
   ```

#### Pod failing to start

1. Check init container logs:

   ```bash
   kubectl logs -n home-automation <pod-name> -c install-oidc-component
   kubectl logs -n home-automation <pod-name> -c install-ts
   kubectl logs -n home-automation <pod-name> -c setup-ts
   kubectl logs -n home-automation <pod-name> -c setup-oidc
   ```

2. Verify NFS mount is accessible:

   ```bash
   kubectl describe pod <pod-name> -n home-automation | grep -A 5 "Volumes:"
   ```

#### Configuration changes not applying

1. Verify files are being pulled:

   ```bash
   kubectl exec -n home-automation <pod-name> -c app -- ls -la /config
   ```

2. Check Home Assistant logs for configuration errors:

   ```bash
   kubectl logs -n home-automation <pod-name> -c app | grep -i error
   ```

3. Restart Home Assistant to reload configuration:

   ```bash
   kubectl delete pod -n home-automation <pod-name>
   ```

### Adjusting Sync Frequency

Edit the sleep duration in `helmrelease.yaml`:

```yaml
# Every 60 seconds (default)
sleep 60

# Every 5 minutes
sleep 300

# Every 30 seconds
sleep 30
```

### GitHub App Token Refresh

The git-pull sidecar generates a fresh GitHub App token for each sync cycle.
Tokens are valid for 1 hour but are regenerated every 60 seconds, ensuring
continuous access without manual intervention.

## Configuration Repository

Your Home Assistant configuration lives at:

- **Repository**: https://github.com/CowDogMoo/homeassistant
- **Branch**: Configured via `GIT_SYNC_BRANCH` (default: `main`)

### Idiomatic Workflow

1. **Make changes** to configuration files in your git repository
2. **Commit and push** to GitHub
3. **Wait 60 seconds** for automatic sync to Kubernetes
4. **Verify changes** in Home Assistant

For testing:

1. **Create a branch** for your changes
2. **Update `GIT_SYNC_BRANCH`** to your test branch
3. **Test thoroughly** in Kubernetes
4. **Merge to main** when ready
5. **Switch back** to `GIT_SYNC_BRANCH: main`

## Resources

- [Home Assistant Documentation](https://www.home-assistant.io/docs/)
- [Home Assistant Docker Image](https://github.com/home-assistant/docker)
- [GitHub Apps Documentation](https://docs.github.com/en/apps)
- [External Secrets Operator](https://external-secrets.io/)
- [1Password Connect](https://developer.1password.com/docs/connect/)
- [bjw-s app-template Helm Chart](https://github.com/bjw-s-labs/helm-charts/tree/main/charts/other/app-template)
