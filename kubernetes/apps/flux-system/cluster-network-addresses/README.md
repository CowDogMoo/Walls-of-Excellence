# Cluster network addresses

Home network addresses are not kept in this repository. They live in the
1Password item `cluster-network-addresses` (vault `automation`), one field per
role, and reach the manifests in two ways:

- Flux manifests use `${ROLE}` placeholders. `externalsecret.yaml` syncs the
  item into the `cluster-network-addresses` Secret in `flux-system`, and every
  Flux Kustomization that needs an address lists that Secret under
  `postBuild.substituteFrom` and depends on this Kustomization.
- `infrastructure/prod/proxmox` templates reference the same item with
  `op://automation/cluster-network-addresses/<ROLE>`, filled by `op inject`.

READMEs name the role (`the NAS`, `NAS_ADDRESS`) instead of the address.

## Fields

| Field | Role |
| --- | --- |
| `NAS_ADDRESS` | Synology NAS: NFS server and DSM API |
| `GATEWAY_ADDRESS` | UniFi gateway |
| `BOSS_SUBNET` | Subnet the cluster nodes and LoadBalancer IPs live on |
| `KUBE_API_VIP_ADDRESS` | Kubernetes API virtual IP |
| `CONTROL_PLANE_{1,2,3}_ADDRESS` | Control-plane nodes |
| `TRAEFIK_LB_ADDRESS` | Traefik LoadBalancer IP |
| `VECTOR_SYSLOG_LB_ADDRESS` | `vector-syslog` LoadBalancer IP |
| `ALLOY_SYSLOG_LB_ADDRESS` | `alloy-syslog` LoadBalancer IP |
| `FRIGATE_LB_ADDRESS` | Frigate stream LoadBalancer IP |
| `HASHCAT_HOST_ADDRESS` | Host behind the hashcat Service |
| `ZIGBEE_COORDINATOR_ADDRESS` | Network Zigbee coordinator |
| `SIGNAL_BRIDGE_ADDRESS` | Signal bridge for alerts |
| `TROY_ADDRESS` | Troy, backed up by `troy-backup` |
| `SONOS_AMP_{1,2}_ADDRESS` | Sonos seeds for `sonos-events` |
| `MAIN_CLIENT_IP_PATTERN` | Loki regex for Main network clients (see below) |
| `K8S8_ADDRESS` | k8s8 VM (Proxmox only, not synced to the cluster) |
| `<NODE>_ADDRESS` | Other Proxmox VMs, stored by `task proxmox:create` |

`MAIN_CLIENT_IP_PATTERN` is pasted into a JSON string in the AdGuard iPhone DNS
dashboard, so it must contain no backslashes or double quotes.

## Adding an address

1. Add the field to the 1Password item.
2. For the cluster, add a matching `data` entry to `externalsecret.yaml`.
3. Use `${ROLE}` in the manifest. If its Flux Kustomization has no
   `postBuild.substituteFrom` yet, add it with a `dependsOn` on
   `cluster-network-addresses`, like the existing apps.

Substitution covers every resource in that Kustomization, so any other `$` in
it must be written as `$$`, or the resource must carry the annotation
`kustomize.toolkit.fluxcd.io/substitute: disabled`.

## Failure modes

- A field missing from the item fails the ExternalSecret, so this
  Kustomization stops being Ready and dependent apps wait.
- A missing Secret fails every dependent Kustomization's build.
- A `${ROLE}` with no value fails the build too: kustomize-controller runs
  with `StrictPostBuildSubstitutions` (see `flux-instance`), so a typo never
  becomes an empty address.

After a change, `flux get kustomizations -A` should show every Kustomization
Ready, and none of the rendered objects should contain a literal `${`.
