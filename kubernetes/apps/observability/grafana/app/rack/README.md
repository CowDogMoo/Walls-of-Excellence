# Server rack dashboard

The **Server Rack** dashboard (Grafana, folder _Network_) shows what is in the
rack, what is plugged into every switch port, and where the cabling no longer
matches what is written down.

The hand-entered facts live in two places:

- [`rack.yaml`](rack.yaml), in this public repository: the rack, devices and
  cables, without any addresses.
- The private rack details, in 1Password: the networks (names, VLANs, ranges,
  gateways) and every device's IP and MAC address. See
  [Private details](#private-details).

The other two YAML files in this directory are generated from `rack.yaml` and
must not be edited:

- `rack-dashboard.yaml`: generated. An ExternalSecret whose template is the
  dashboard. In the cluster, External Secrets fills the private details into
  it and writes the Secret `server-rack-dashboard`, labelled for Grafana's
  dashboard sidecar.
- `rack-prometheusrule.yaml`: generated. The expected cables as Prometheus
  series, by device name and device key. It holds no MAC addresses.

## Changing something

1. Edit `rack.yaml`.
2. Regenerate: `python3 -I hack/rack-gen.py`
3. Commit all three files. Flux deploys them with the `grafana` app.

A new device with a MAC address gets `mac: private` in `rack.yaml` and an
entry in the private details (step order does not matter, but the dashboard
shows the device as missing until both are in place).

The generator needs PyYAML (`python3 -m pip install pyyaml`).

A pre-commit hook (`rack-gen`) fails the commit if the generated files are
stale. It installs its own PyYAML, so it does not depend on yours. The
generator also rejects mistakes it can see: a cable to a device that is not
listed, a port number the switch does not have, two devices in the same rack
unit, a MAC address on two devices, a misspelt key, a value of the wrong
kind.

Put free-text values in double quotes when they could be read as something
else. YAML turns an unquoted `1:12`, `012`, `4`, `on` or `yes` into a number
or true/false, so write `patch_panel: "1:12"`, `label: "012"` and
`outlet: "4"`. The generator stops with an error naming the field when one is
left unquoted.

The generator has its own tests: `python3 -I hack/rack_gen_test.py`.

Do not put passwords, keys or other secrets in `rack.yaml`. This repository is
public. The generator refuses anything in `rack.yaml` shaped like a MAC or IP
address, and refuses `networks`, `ip` and `serial` keys.

## Private details

The private rack details are one YAML document in the `RACK_PRIVATE_DETAILS`
field of the 1Password item `server-rack-private-details`, in the `automation`
vault that the `onepassword-connect` ClusterSecretStore reads:

```yaml
networks:
  - name: Lab              # shown as "Lab (disabled)" with enabled: false
    vlan: 7                # or untagged
    cidr: 192.0.2.0/24
    gateway: 192.0.2.1
    enabled: true
devices:                   # keyed by the device name in rack.yaml
  Core Switch: { mac: "<MAC address>", ip: 192.0.2.2 }
notes:                     # extra rack notes that name networks or addresses
  - ...
discrepancies:             # extra discrepancies that name networks or addresses
  - ...
```

Every device marked `mac: private` in `rack.yaml` needs a `mac` here, and only
those devices may have one. The generator checks this:

1. Pull the current value into a private file:

   ```sh
   op item get server-rack-private-details --vault automation \
     --fields label=RACK_PRIVATE_DETAILS --format json \
     | jq -r '.value' > /tmp/rack-private.yaml
   ```

2. Edit it, then check it against `rack.yaml`. Add `--render out.json` to also
   write the dashboard exactly as the cluster will render it:

   ```sh
   python3 -I hack/rack-gen.py --private /tmp/rack-private.yaml
   ```

3. Push it back and delete the local copy:

   ```sh
   op item edit server-rack-private-details --vault automation \
     "RACK_PRIVATE_DETAILS[text]=$(cat /tmp/rack-private.yaml)"
   rm -f /tmp/rack-private.yaml
   ```

4. External Secrets refreshes the dashboard Secret within the hour. To do it
   now:

   ```sh
   kubectl -n observability annotate externalsecret server-rack-dashboard \
     force-sync=$(date +%s) --overwrite
   ```

If the field is not valid YAML, the ExternalSecret reports a template error
and the last good dashboard stays in place. Check it with
`kubectl -n observability get externalsecret server-rack-dashboard`.

### How the MAC checks work without MACs in the repository

The recording rules (`rack_port_info`, `rack_device_info`) name devices but
carry no MAC addresses. Each also has a `device_key` label: the device name in
lowercase letters, digits and `-` (so `Amanda's Office Amp` becomes
`amanda-s-office-amp`). The dashboard has a hidden constant variable,
`rack_macs`, that the ExternalSecret fills with one `{device_key, mac}` series
per device. The _Rack elevation_, _Moved or missing_, _Not in rack.yaml_,
_Cables_ and _Room switches_ queries join that on by `device_key` and then match
UniFi's clients by MAC, as before. The join uses the key rather than the name
because Grafana escapes quotes when it fills in the variable, so a name with an
apostrophe would never match. Two devices whose names give the same key are
rejected.

### Repository history

Before the private details moved to 1Password, `rack.yaml` and the generated
files listed the networks with their VLANs, ranges and gateways, and devices'
IP and MAC addresses. Those earlier commits are still in the repository's
history; it was not rewritten.

## What to fill in at the rack

`rack.yaml` and the private details are pre-filled from UniFi, the cluster and
the two home network documents. A blank value is a fact nobody has recorded
yet. On the dashboard these show as **?** in _Rack inventory_ and as orange
`not set` in _Cables_.

Devices (`devices:`):

- **`u`**: the lowest rack unit each item occupies, counting U1 at the bottom.
  None are recorded. Until every positioned item has both `u` and `height_u`,
  the rack is drawn in top-to-bottom order and not to scale. Once they all do,
  it is drawn to scale with empty units shown.
- **`height_u`**: missing for the front power strip, the six shelves, the
  TRO.Y and llm-server.
- **`power.source` and `power.outlet`**: which strip or UPS feeds each device
  and which outlet. Only the PoE-powered nodes are filled in. k8s7 draws no
  PoE, so record what powers it.
- **`in_rack`**: blank for Hue Bridge #2 and #3, the Lutron shade buttons and
  the two ISP hand-offs. Set `true` or `false`. A device marked `false` cannot
  keep a place in the rack, so when you mark a Hue bridge `false`, delete its
  `shelf` line too. The generator stops until you do.
- **Patch panel 2**: its model is assumed to match patch panel 1.
- **White box** on shelf 2: say what it is.
- **Basement office switch**: the unmanaged switch assumed to sit behind
  US XG 6 PoE port 4. Record its model and location, or correct the cabling.
- **Google Fiber and CenturyLink**: what the two WAN ports plug into.
- **serpent**: which Mac hosts it.
- Anything in the rack that is not listed yet. A device with no position goes
  in the drawing's _Unplaced_ area; it never breaks the build.

Cables (`cables:`):

- **`patch_panel`**: the panel and port each run passes through.
- **`label`** and **`color`**: if the cables are labelled or colour-coded.

## What the dashboard shows

- **Rack elevation**: positions from `rack.yaml`; green or red from UniFi and
  K3s node state.
- **Switch faceplates**: live link speed per port, with a white outline where
  the port delivers PoE.
- **PoE budget and ports**: live PoE watts against each switch's budget.
- **Moved or missing**: cables where the expected device is elsewhere or
  absent, or the link is down.
- **Not in rack.yaml**: wired devices seen on a port that `rack.yaml` does not
  list.
- **Cables**: the expected device and cable facts per port, next to the device
  seen there now.
- **Room switches**: the same, for the small switches fed from the rack.
- **Rack inventory**: every rack item with model, role, size, kind, MAC and IP
  from the private details, rated watts, power feed and notes.
- **Not in the rack**: every listed device outside the rack, and the ISP
  hand-offs until one is confirmed in it, with model, role, kind, MAC and IP
  from the private details, rated watts, power feed and notes.
- **Notes**: rack notes, networks, and where the documents and the network
  disagree, with the private details' notes and networks added.

Link state, speed, PoE draw and the device on each port refresh from unpoller.
Positions, power, patch panel and cable details change only when `rack.yaml`
does; networks and addresses only when the private details do.

## Known mismatches left as they are

Two port labels in UniFi are swapped on the 48-port switch: port 26 is
labelled `k8s6` but carries k8s5, and port 43 is labelled `k8s5` but carries
k8s6. `rack.yaml` records what is really connected, with the UniFi label in
`unifi_label`, so the dashboard shows both. The labels have not been changed
in UniFi.

The other differences between the documents and the live network are listed
under `discrepancies:` in `rack.yaml` and shown on the dashboard.

## Not covered yet

- UPS load, runtime and battery: the UPS has a network card but nothing
  collects from it.
- NAS health: there is no exporter for it, only an NFS port probe.
- unpoller does not export a port's configured VLAN, so the VLAN column is
  the VLAN of the device seen on the port.
