"""Tests for hack/rack-gen.py. Run: python3 -I hack/rack_gen_test.py"""

import importlib.util
import json
import sys
import unittest
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True  # rack-gen.py is a script; leave no __pycache__
_spec = importlib.util.spec_from_file_location("rack_gen", HERE / "rack-gen.py")
rack_gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rack_gen)

SAMPLE = """
rack:
  name: test-rack
  height_u: 10
devices:
  - name: Core Switch
    kind: switch
    mac: private
    ports: 8
    in_rack: true
    u: 9
    height_u: 1
  - name: Shelf A
    kind: shelf
    in_rack: true
    u: 5
    height_u: 2
  - name: "Bridge #1"   # quoted because of the hash
    kind: bridge
    mac: private
    in_rack: true
    shelf: Shelf A
  - name: Host
    kind: other
    mac: private
    in_rack: true
  - name: VM
    kind: node
    mac: private
    in_rack: false
  - name: Laptop
    kind: client
    model: Notebook
    role: Desk machine
    mac: private
    in_rack: false
    always_on: false
    watts: 65
    power: { source: Desk strip, outlet: "2" }
    notes: Lives on the desk
  - name: Edge Switch
    kind: switch
    ports: 5
    in_rack: false
cables:
  - a: { device: Core Switch, port: 1 }
    b: { device: "Bridge #1" }
    label: B-1
    color:
  - a: { device: Core Switch, port: 2 }
    b: { device: Host }
  - a: { device: Core Switch, port: 2 }
    b: { device: VM }
    through: Host
  - a: { device: Core Switch, port: 3 }
    b: { device: Laptop }
  - a: { device: Core Switch, port: 8 }
    b: { device: Edge Switch, port: 1 }
    unifi_label: Edge uplink
"""


def fake_mac(n):
    """An obviously fake, locally administered MAC address (never a real device's)."""
    return ":".join(["02", "00", "00", "00", "00", f"{n:02x}"])


# Fake private details for SAMPLE. Addresses come from the documentation
# ranges (RFC 5737) and fake_mac(), never from the real network.
PRIVATE = f"""
networks:
  - name: Lab
    vlan: untagged
    cidr: 192.0.2.0/24
    gateway: 192.0.2.1
  - name: "Pipe | net"
    vlan: 7
    cidr: 198.51.100.0/24
  - name: Spare
    vlan: 9
    enabled: false
devices:
  Core Switch: {{ mac: "{fake_mac(1).upper()}", ip: 192.0.2.2 }}
  "Bridge #1": {{ mac: "{fake_mac(2)}" }}
  Host: {{ mac: "{fake_mac(3)}", ip: 192.0.2.3 }}
  VM: {{ mac: "{fake_mac(4)}" }}
  Laptop: {{ mac: "{fake_mac(5)}", ip: 192.0.2.5 }}
notes:
  - 'A private note with "quotes" and {{{{ braces }}}}'
discrepancies:
  - A private discrepancy
"""


def model(text=SAMPLE):
    return rack_gen.load_model(text)


def private(text=PRIVATE, rack=SAMPLE):
    return rack_gen.load_private(text, model(rack))


def drawn(text=SAMPLE):
    """The names of the elements on the rack elevation."""
    panel = rack_gen.build_elevation(model(text), 1, {"h": 1, "w": 1, "x": 0, "y": 0})
    return [element["name"] for element in panel["options"]["root"]["elements"]]


def table(markdown):
    """A generated markdown table as {item: {column: cell}}."""
    lines = [
        [cell.strip() for cell in line.strip("|").split("|")]
        for line in markdown.splitlines()
        if line.startswith("|")
    ]
    rows = [dict(zip(lines[0], line)) for line in lines[2:]]
    return {row["Item"]: row for row in rows}


def filled(markdown, text=SAMPLE, details=PRIVATE):
    """Generated markdown with the private details filled in."""
    return rack_gen.render_private(model(text), private(details, text), markdown)


def inventory(text=SAMPLE):
    """The Rack inventory table."""
    return table(filled(rack_gen.inventory_markdown(model(text)), text))


def outside(text=SAMPLE):
    """The Not in the rack table."""
    return table(filled(rack_gen.outside_markdown(model(text)), text))


def rendered(text=SAMPLE, details=PRIVATE):
    """The dashboard as the cluster renders it."""
    return rack_gen.render_dashboard(model(text), private(details, text))


class ModelTest(unittest.TestCase):
    def test_mac_private_marks_a_device_matched_by_mac(self):
        self.assertTrue(model()["devices"]["Core Switch"]["mac"])
        self.assertFalse(model()["devices"]["Edge Switch"]["mac"])

    def test_addresses_and_networks_are_refused_in_rack_yaml(self):
        for old, new, message in (
            ("    mac: private\n    ports: 8", f'    mac: "{fake_mac(9)}"\n    ports: 8', "line .* MAC or IP address"),
            ("    mac: private\n    ports: 8", f"    mac: {fake_mac(9).replace(':', '-')}\n    ports: 8", "MAC or IP"),
            ("  height_u: 10\n", "  height_u: 10\n  notes:\n    - gateway is 192.0.2.1\n", "line 6 holds a MAC or IP"),
            ("  height_u: 10\n", "  height_u: 10\n  notes:\n    - it sits at 192.0.2.1.\n", "line 6 holds a MAC or IP"),
            ("    mac: private\n    ports: 8", "    mac: yes\n    ports: 8", "mac must be private or blank"),
            ("    kind: other\n", "    kind: other\n    ip: somewhere\n", "'Host': ip: it is private"),
            ("    kind: other\n", "    kind: other\n    serial: ABC\n", "'Host': serial: it is private"),
            ("devices:\n", "networks:\n  - name: Lab\ndevices:\n", "networks: it is private"),
        ):
            with self.subTest(new=new):
                self.assert_rejected(old, new, message)

    def test_version_numbers_are_not_mistaken_for_addresses(self):
        text = SAMPLE.replace("  height_u: 10\n", '  height_u: 10\n  notes:\n    - "firmware v2.17, 120 V 15 A"\n')
        self.assertEqual(model(text)["rack"]["notes"], ["firmware v2.17, 120 V 15 A"])

    def test_every_yaml_spelling_of_false_is_read_as_false(self):
        for word in ("False", "no", "off"):
            text = SAMPLE.replace("always_on: false", f"always_on: {word}")
            rows = {r["cable"]: r for r in rack_gen.port_expectations(model(text))}
            self.assertEqual(rows["Core Switch 3 > Laptop"]["check"], "mac-when-on", word)

    def test_broken_yaml_is_reported_with_a_line_number(self):
        with self.assertRaisesRegex(rack_gen.RackError, "line 1"):
            model("rack: { name: test-rack\n")

    def test_expectations_cover_both_ends_and_pick_the_check(self):
        rows = {r["cable"]: r for r in rack_gen.port_expectations(model())}
        self.assertEqual(rows["Core Switch 1 > Bridge #1"]["check"], "mac")
        self.assertEqual(rows["Core Switch 1 > Bridge #1"]["cable_label"], "B-1")
        self.assertEqual(rows["Core Switch 2 > VM"]["through"], "Host")
        self.assertEqual(rows["Core Switch 2 > VM"]["patch_panel"], "shared")
        self.assertEqual(rows["Core Switch 3 > Laptop"]["check"], "mac-when-on")
        self.assertEqual(rows["Core Switch 8 > Edge Switch"]["check"], "link")
        self.assertEqual(rows["Edge Switch 1 > Core Switch"]["device"], "Core Switch port 8")
        self.assertTrue(all("mac" not in row for row in rows.values()))
        self.assertEqual(rows["Core Switch 8 > Edge Switch"]["unifi_label"], "Edge uplink")
        self.assertEqual(rows["Edge Switch 1 > Core Switch"]["unifi_label"], "")

    def test_through_cable_to_a_device_without_a_mac_is_still_listed(self):
        text = SAMPLE.replace("    kind: node\n    mac: private\n", "    kind: node\n")
        rows = {r["cable"]: r for r in rack_gen.port_expectations(model(text))}
        self.assertEqual(rows["Core Switch 2 > VM"]["check"], "none")

    def test_quoted_free_text_is_kept_as_typed(self):
        text = SAMPLE.replace("    label: B-1\n", '    label: "012"\n    patch_panel: "1:12"\n')
        rows = {r["cable"]: r for r in rack_gen.port_expectations(model(text))}
        self.assertEqual(rows["Core Switch 1 > Bridge #1"]["cable_label"], "012")
        self.assertEqual(rows["Core Switch 1 > Bridge #1"]["patch_panel"], "1:12")

    def assert_rejected(self, old, new, message):
        self.assertIn(old, SAMPLE)
        with self.assertRaisesRegex(rack_gen.RackError, message):
            model(SAMPLE.replace(old, new))

    def test_unquoted_free_text_that_yaml_retypes_is_rejected(self):
        self.assert_rejected(
            "    label: B-1\n", "    patch_panel: 1:12\n", "patch_panel was read by YAML as 72.*double quotes"
        )
        for old, new in (
            ("    label: B-1\n", "    label: 012\n"),
            ("    color:\n", "    color: on\n"),
            ("    kind: other\n", "    kind: other\n    model: yes\n"),
            ("    kind: other\n", "    kind: other\n    power: { outlet: 4 }\n"),
            ("  height_u: 10\n", "  height_u: 10\n  notes:\n    - 2:07\n"),
            ("devices:\n", "discrepancies:\n  - 12\ndevices:\n"),
        ):
            with self.subTest(new=new):
                self.assert_rejected(old, new, "double quotes")

    def test_mistakes_are_rejected(self):
        self.assert_rejected("b: { device: Host }", "b: { device: Nobody }", "not a listed device")
        self.assert_rejected("port: 8 }", "port: 9 }", "has 8 ports")
        self.assert_rejected("u: 5", "u: 9", "overlap")
        self.assert_rejected("u: 9", "u: 11", "above the 10U rack")
        self.assert_rejected("    through: Host\n", "", "two cables")
        self.assert_rejected("kind: bridge", "kind: toaster", "kind must be one of")
        self.assert_rejected("always_on: false", "always_on: sometimes", "always_on must be true, false or blank")
        self.assert_rejected("in_rack: true\n    u: 9", "in_rack: 0\n    u: 9", "in_rack must be true, false or blank")
        self.assert_rejected("    kind: other\n", "    kind: other\n    mount: Rear\n", "mount must be rear or blank")
        self.assert_rejected("    kind: other\n", "    kind: other\n    watts: lots\n", "watts must be a number")
        self.assert_rejected("  height_u: 10\n", "  height_u: 10\n  notes: one line\n", "rack.notes must be a list")
        self.assert_rejected("devices:\n", "discrepancies: one line\ndevices:\n", "discrepancies must be a list")
        self.assert_rejected(
            "    kind: other\n", "    kind: other\n    mount: rear\n    order: 3\n    height_u: 1\n",
            "mount already says where it is; remove order, height_u",
        )
        self.assert_rejected(
            "    shelf: Shelf A\n", "    shelf: Shelf A\n    height_u: 1\n",
            "shelf already says where it is; remove height_u",
        )
        self.assert_rejected(
            "    shelf: Shelf A\n", "    shelf: Shelf A\n    mount: rear\n",
            "shelf already says where it is; remove mount",
        )

    def test_device_names_that_give_no_key_or_the_same_key_are_rejected(self):
        self.assert_rejected(
            "  - name: Edge Switch\n", "  - name: bridge-1\n    kind: other\n  - name: Edge Switch\n",
            "'bridge-1' and 'Bridge #1' have the same key 'bridge-1'",
        )
        self.assert_rejected(
            "  - name: Edge Switch\n", '  - name: "#!"\n    kind: other\n  - name: Edge Switch\n',
            "needs at least one letter or digit",
        )

    def test_device_marked_outside_the_rack_cannot_keep_a_rack_position(self):
        self.assert_rejected(
            "in_rack: true\n    shelf: Shelf A", "in_rack: false\n    shelf: Shelf A",
            "'Bridge #1': in_rack is false.*remove shelf",
        )
        for position in ("shelf: Shelf A", "mount: rear", "order: 3", "u: 3", "height_u: 1"):
            with self.subTest(position=position):
                self.assert_rejected(
                    "    always_on: false\n", f"    always_on: false\n    {position}\n",
                    f"'Laptop': in_rack is false.*remove {position.split(':')[0]}",
                )

    def test_misspelt_keys_are_rejected(self):
        for old, new in (
            ("    height_u: 2\n", "    heigth_u: 2\n"),
            ("    label: B-1\n", "    lable: B-1\n"),  # codespell:ignore lable
            ("    label: B-1\n", "    notes: shown on no panel\n"),
            ("  height_u: 10\n", "  heigth_u: 10\n"),
            ("device: Core Switch, port: 1 }", "device: Core Switch, prot: 1 }"),
            ("    kind: other\n", "    kind: other\n    power: { sorce: UPS }\n"),  # codespell:ignore sorce
            ("cables:\n", "cabels:\n"),
        ):
            with self.subTest(new=new):
                self.assert_rejected(old, new, "unknown key")


class PrivateTest(unittest.TestCase):
    def assert_private_rejected(self, old, new, message):
        self.assertIn(old, PRIVATE)
        with self.assertRaisesRegex(rack_gen.RackError, message):
            private(PRIVATE.replace(old, new))

    def test_sample_private_details_are_accepted(self):
        self.assertEqual(sorted(private()["devices"]), ["Bridge #1", "Core Switch", "Host", "Laptop", "VM"])

    def test_private_mistakes_are_rejected(self):
        self.assert_private_rejected("  Host:", "  Nobody:", "'Nobody' is not a device in rack.yaml")
        self.assert_private_rejected(f'"{fake_mac(3)}"', f'"{fake_mac(2)}"', "same mac is on 'Bridge #1'")
        self.assert_private_rejected(f'"{fake_mac(3)}"', '"not-a-mac"', "mac is not six hex pairs")
        self.assert_private_rejected(f'mac: "{fake_mac(4)}"', "ip: 192.0.2.4", "'VM': rack.yaml says mac: private")
        self.assert_private_rejected("    enabled: false", "    enabled: maybe", "enabled must be true, false or blank")
        self.assert_private_rejected("    vlan: 9", "    vlan: 0", "vlan must be a whole number")
        self.assert_private_rejected("  - name: Spare", "  - nmae: Spare", "unknown key")  # codespell:ignore nmae
        self.assert_private_rejected("discrepancies:", "secrets:", "unknown key")
        self.assert_private_rejected("  - name: Spare", "  - name: on", "double quotes")
        self.assert_private_rejected("  - name: Spare\n    vlan: 9\n    enabled: false", "  - Spare", "bad network entry")
        self.assert_private_rejected(f'mac: "{fake_mac(5)}", ', "", "'Laptop': rack.yaml says mac: private")

    def test_a_mac_for_a_device_not_marked_private_is_rejected(self):
        with self.assertRaisesRegex(rack_gen.RackError, "'Edge Switch': has a mac here"):
            private(PRIVATE.replace("  Laptop:", f'  Edge Switch: {{ mac: "{fake_mac(6)}" }}\n  Laptop:'))

    def test_template_has_an_action_for_every_placeholder_and_no_private_text(self):
        """Every placeholder becomes a template action, Grafana legends are escaped, and nothing private is left."""
        text = rack_gen.dashboard_text(model())
        template = rack_gen.to_template(model(), text)
        self.assertNotIn("\u27e6", template)
        self.assertTrue(template.startswith('{{ $p := .details | fromYaml }}'))
        self.assertIn('{{"{{"}}device}}', template, "Grafana legends must be escaped from Go templates")
        self.assertNotIn(fake_mac(1), template)
        slots = rack_gen._SLOT_RE.findall(text)
        self.assertEqual(template.count('dig "devices"'), sum(s.startswith("device:") for s in slots))
        self.assertNotIn("\u27e6", rack_gen.render_private(model(), private(), text))


class LayoutTest(unittest.TestCase):
    def test_device_without_a_position_is_unplaced_not_an_error(self):
        mode, slots, _, unplaced, children = rack_gen.elevation_layout(model())
        self.assertEqual(mode, "scale")
        self.assertEqual([d["name"] for d in slots], ["Core Switch", "Shelf A"])
        self.assertEqual([d["name"] for d in unplaced], ["Host"])
        self.assertEqual([d["name"] for d in children["Shelf A"]], ["Bridge #1"])

    def test_missing_u_falls_back_to_order(self):
        text = SAMPLE.replace("    u: 9\n", "    order: 1\n").replace("    u: 5\n", "    order: 2\n")
        mode, slots, _, _, _ = rack_gen.elevation_layout(model(text))
        self.assertEqual(mode, "order")
        self.assertEqual([d["name"] for d in slots], ["Core Switch", "Shelf A"])

    def test_every_rack_device_is_drawn_once(self):
        panel = rack_gen.build_elevation(model(), 1, {"h": 1, "w": 1, "x": 0, "y": 0})
        names = [e["name"] for e in panel["options"]["root"]["elements"]]
        for device in ("Core Switch", "Shelf A", "Bridge #1", "Host"):
            self.assertEqual(names.count(f"device {device}"), 1)
        self.assertNotIn("device VM", names)
        for element in panel["options"]["root"]["elements"]:
            for edge in element["placement"].values():
                self.assertTrue(-0.01 <= edge <= 100.01, element)

    def test_isp_is_drawn_once_it_is_confirmed_in_the_rack(self):
        for in_rack, expected in (("true", ["Host", "Fibre"]), ("", ["Host"])):
            text = SAMPLE.replace("cables:\n", f"  - name: Fibre\n    kind: isp\n    in_rack: {in_rack}\ncables:\n")
            _, _, _, unplaced, _ = rack_gen.elevation_layout(model(text))
            self.assertEqual([d["name"] for d in unplaced], expected, in_rack)

    def test_device_marked_outside_the_rack_is_not_on_its_shelf(self):
        text = SAMPLE.replace("in_rack: true\n    shelf: Shelf A\n", "in_rack: false\n")
        self.assertNotIn("device Bridge #1", drawn(text))
        self.assertNotIn("Bridge #1", inventory(text))
        self.assertIn("Bridge #1", outside(text))

    def test_device_on_a_shelf_with_no_position_is_still_shown(self):
        text = SAMPLE.replace("    u: 5\n", "")
        self.assertEqual(drawn(text).count("device Bridge #1"), 1)
        self.assertEqual(inventory(text)["Bridge #1"]["Position"], "on Shelf A")

    def test_every_listed_device_is_in_exactly_one_inventory_table(self):
        text = SAMPLE.replace("cables:\n", "  - name: Fibre\n    kind: isp\n    in_rack:\n    notes: Fibre ONT\ncables:\n")
        inside, others = inventory(text), outside(text)
        self.assertEqual(sorted([*inside, *others]), sorted(model(text)["devices"]))
        self.assertEqual(sorted(others), ["Edge Switch", "Fibre", "Laptop", "VM"])
        self.assertEqual(inside["Host"]["IP"], "192.0.2.3")
        self.assertEqual((inside["Core Switch"]["Kind"], inside["Core Switch"]["MAC"]), ("switch", fake_mac(1)))
        self.assertEqual((inside["Shelf A"]["Kind"], inside["Shelf A"]["MAC"]), ("shelf", ""))
        self.assertEqual(
            others["Laptop"],
            {
                "Item": "Laptop", "Model": "Notebook", "Role": "Desk machine", "Kind": "client",
                "MAC": fake_mac(5), "IP": "192.0.2.5", "Rated": "65 W", "Power source": "Desk strip",
                "Outlet": "2", "In rack": "no", "Notes": "Lives on the desk",
            },
        )
        self.assertEqual((others["Fibre"]["In rack"], others["Fibre"]["Notes"]), ("**?**", "Fibre ONT"))

    def test_inventory_position_never_holds_a_rack_unit(self):
        row = inventory()["Core Switch"]
        self.assertEqual((row["Position"], row["U"]), ("", "U9"))
        text = SAMPLE.replace("    u: 9\n", "    order: 1\n").replace("    u: 5\n", "    order: 2\n")
        self.assertEqual(inventory(text)["Core Switch"]["Position"], "#1")

    def test_faceplate_has_one_cell_per_port(self):
        for ports in (5, 6, 8, 11, 52):
            _, _, cells = rack_gen.faceplate_cells(ports)
            self.assertEqual(sorted(cells), list(range(1, ports + 1)))
            self.assertEqual(len(set(cells.values())), ports)


class OutputTest(unittest.TestCase):
    def test_outputs_are_deterministic_and_well_formed(self):
        first, second = rack_gen.generate(SAMPLE), rack_gen.generate(SAMPLE)
        self.assertEqual(first, second)
        external = yaml.safe_load(first[rack_gen.DASH_OUT])
        self.assertEqual(external["kind"], "ExternalSecret")
        self.assertEqual(external["metadata"]["annotations"], {"kustomize.toolkit.fluxcd.io/substitute": "disabled"})
        self.assertEqual(external["spec"]["secretStoreRef"], {"kind": "ClusterSecretStore", "name": "onepassword-connect"})
        self.assertEqual(
            external["spec"]["data"],
            [{"secretKey": "details", "remoteRef": {"key": rack_gen.PRIVATE_ITEM, "property": rack_gen.PRIVATE_FIELD}}],
        )
        template = external["spec"]["target"]["template"]
        self.assertEqual(template["engineVersion"], "v2")
        self.assertEqual(template["metadata"]["labels"], {"grafana_dashboard": "1"})
        self.assertEqual(template["metadata"]["annotations"], {"grafana_folder": "Network"})
        self.assertEqual(list(template["data"]), [rack_gen.DASHBOARD_KEY])
        dashboard = rendered()
        self.assertEqual(dashboard["uid"], "server-rack")
        ids = [p["id"] for p in dashboard["panels"]]
        self.assertEqual(len(ids), len(set(ids)))
        content = {p["title"]: p["options"]["content"] for p in dashboard["panels"] if p["type"] == "text"}
        self.assertEqual(sorted(table(content["Rack inventory"])), sorted(inventory()))
        self.assertEqual(sorted(table(content["Not in the rack"])), sorted(outside()))
        for title in ("Cables", "Room switches"):
            panel = next(p for p in dashboard["panels"] if p["title"] == title)
            organize = next(t["options"] for t in panel["transformations"] if t["id"] == "organize")
            self.assertEqual(organize["renameByName"]["kind"], "Kind", title)
            self.assertNotIn("kind", organize["excludeByName"], title)
        rule = yaml.safe_load(first[rack_gen.RULE_OUT])
        self.assertEqual(rule["kind"], "PrometheusRule")
        groups = {group["name"]: group["rules"] for group in rule["spec"]["groups"]}
        self.assertEqual(
            sorted(r["labels"]["cable"] for r in groups["rack.expected"] if r["record"] == "rack_port_info"),
            sorted(r["cable"] for r in rack_gen.port_expectations(model())),
        )
        self.assertEqual([r for rules in groups.values() for r in rules if "alert" in r], [])

    def test_no_table_shows_a_bare_value_column(self):
        """Grafana names a table query's value field Value, or Value #<refId> when the panel has several queries."""
        tables = [p for p in rendered()["panels"] if p["type"] == "table"]
        self.assertIn("Not in rack.yaml", [p["title"] for p in tables])
        for panel in tables:
            refs = [target["refId"] for target in panel["targets"]]
            values = ["Value"] if len(refs) == 1 else [f"Value #{ref}" for ref in refs]
            organize = next(t["options"] for t in panel["transformations"] if t["id"] == "organize")
            named = {name for name, hide in organize["excludeByName"].items() if hide} | set(organize["renameByName"])
            self.assertEqual([value for value in values if value not in named], [], panel["title"])

    def test_long_unbroken_names_shrink_to_fit_a_shelf_cell(self):
        self.assertEqual(rack_gen._cell_size("k8s1"), 10)
        self.assertEqual(rack_gen._cell_size("Living Room and Kitchen Amp"), 10)
        self.assertLess(rack_gen._cell_size("grinnich_nas"), 10)
        self.assertGreaterEqual(rack_gen._cell_size("a_very_long_unbroken_device_name"), 7)

    def test_poe_watts_tile_keeps_zero_watt_switches(self):
        """A switch delivering 0 W still needs a used value beside its budget."""
        stat = rack_gen.build_poe_stat(1, {"h": 1, "w": 1, "x": 0, "y": 0})
        used = next(t for t in stat["targets"] if t["refId"] == "A")["expr"]
        self.assertNotIn("> 0", used.split(" and on ")[0])
        self.assertIn("unpoller_device_max_power_total", used)

    def test_mac_join_lives_in_the_dashboard_not_the_rules(self):
        rule = rack_gen.generate(SAMPLE)[rack_gen.RULE_OUT]
        self.assertNotIn("mac:", rule.split("rack.live")[0])
        dashboard = rendered()
        (variable,) = dashboard["templating"]["list"]
        self.assertEqual((variable["type"], variable["name"], variable["hide"]), ("constant", "rack_macs", 2))
        self.assertIn(f'"device_key", "bridge-1", "", ""), "mac", "{fake_mac(2)}"', variable["query"])
        self.assertNotIn('"Edge Switch"', variable["query"], "UniFi gear is checked by link, not MAC")
        for title in ("Rack elevation", "Moved or missing", "Not in rack.yaml", "Cables"):
            panel = next(p for p in dashboard["panels"] if p["title"] == title)
            self.assertTrue(any("${rack_macs}" in t["expr"] for t in panel["targets"]), title)

    def test_quotes_in_a_device_name_never_reach_the_mac_join(self):
        """Grafana escapes quotes and backslashes in a variable, so the join key must hold neither."""
        name = "Amy's \\Host"
        text, details = SAMPLE.replace("Host", name), PRIVATE.replace("Host", name)
        rules = [
            r for g in yaml.safe_load(rack_gen.generate(text)[rack_gen.RULE_OUT])["spec"]["groups"] for r in g["rules"]
        ]
        keys = {
            (r["record"], r["labels"]["device"]): r["labels"]["device_key"]
            for r in rules if r.get("labels", {}).get("device") == name
        }
        self.assertEqual(sorted(keys), [("rack_device_info", name), ("rack_port_info", name)])
        self.assertEqual(set(keys.values()), {"amy-s-host"})
        (variable,) = rendered(text, details)["templating"]["list"]
        self.assertIn(f'"device_key", "amy-s-host", "", ""), "mac", "{fake_mac(3)}"', variable["query"])
        self.assertNotIn("'", variable["query"])
        self.assertNotIn("\\", variable["query"])

    def test_notes_show_public_and_private_facts(self):
        notes = next(p for p in rendered()["panels"] if p["title"].startswith("Notes"))["options"]["content"]
        self.assertIn('- A private note with "quotes" and {{ braces }}', notes)
        self.assertIn("- A private discrepancy", notes)
        networks = notes.split("#### Networks")[1].split("####")[0]
        self.assertIn("| Lab | untagged | 192.0.2.0/24 | 192.0.2.1 |", networks)
        self.assertIn("| Pipe \\| net | 7 | 198.51.100.0/24 | **?** |", networks)
        self.assertIn("| Spare (disabled) | 9 | **?** | **?** |", networks)

    def test_missing_private_details_leave_blanks_not_errors(self):
        dashboard = rack_gen.render_dashboard(model(), {})
        inside = table(next(p for p in dashboard["panels"] if p["title"] == "Rack inventory")["options"]["content"])
        self.assertEqual((inside["Host"]["MAC"], inside["Host"]["IP"]), ("", ""))

    def test_committed_files_match_rack_yaml(self):
        outputs = rack_gen.generate(rack_gen.FACTS.read_text(encoding="utf-8"))
        for path, body in outputs.items():
            self.assertEqual(path.read_text(encoding="utf-8"), body, f"{path.name} is stale")


if __name__ == "__main__":
    sys.exit(unittest.main())
