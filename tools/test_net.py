"""Kiểm bộ sinh luật và inventory trên example/."""
import shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
import yaml
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import gen_inventory, gen_nft as g


class NetTests(unittest.TestCase):
    def setUp(self):
        g.FOLDER = ROOT / "example"
        self.zones, self.prof, self.flows = g.load("small")

    def checked(self, flows, profile="small"):
        """Lỗi của check() khi ma trận là `flows`."""
        with tempfile.TemporaryDirectory() as d:
            shutil.copytree(ROOT / "example/profiles", Path(d) / "profiles")
            shutil.copy(ROOT / "example/zones.yaml", d)
            (Path(d) / "flows.yaml").write_text(yaml.safe_dump(flows))
            (Path(d) / "matrix.md").write_text("| F01 | khách |\n| F99 | chưa có luật |\n")
            g.FOLDER = Path(d)
            return g.check(profile)

    def test_example_is_valid(self):
        for p in ("small", "large"):
            self.assertEqual(g.check(p), [])

    def test_forbidden_flow_is_found(self):
        self.flows["flows"].append({"id": "BAD", "src": "zone:net", "dst": "role:postgres", "proto": "tcp", "ports": [5432]})
        self.assertTrue(any("BAD vi phạm X01" in e for e in self.checked(self.flows)))
        self.flows["forbidden"][0]["except"] = ["BAD"]
        self.assertEqual(self.checked(self.flows), [])

    def test_forbidden_port_in_one_zone_is_found(self):
        self.flows["flows"].append({"id": "BAD", "src": "role:k8s-app", "dst": "role:k8s-cp", "proto": "tcp", "ports": [2379], "enforce": "host"})
        self.assertTrue(any("BAD mở cổng [2379] bị XI1 cấm" in e for e in self.checked(self.flows)))

    def test_same_id_twice_is_found(self):
        self.flows["flows"].append(dict(self.flows["flows"][0]))
        self.assertIn("id luật trùng: F01", self.checked(self.flows))

    def test_matrix_in_a_document_is_compared(self):
        self.flows["matrix_doc"] = {"file": "matrix.md", "pattern": r"^\| (F\d\d) \|"}
        errs = self.checked(self.flows)
        self.assertIn("F99 có trong tài liệu nhưng không có luật", errs)
        self.assertIn("F02 có luật nhưng không có trong tài liệu", errs)
        self.assertFalse([e for e in errs if e.startswith("F01")])

    def test_router_drops_by_default_and_skips_flows_in_one_zone(self):
        text, _ = g.render(self.zones, self.prof, self.flows, False)
        self.assertEqual(text.count("policy drop"), 2)
        self.assertNotIn("K01", text)
        self.assertNotIn("BOOTSTRAP", text)

    def test_virtual_address_is_a_destination_only(self):
        zones, prof, flows = g.load("large")
        vip = g.vips(zones, prof)["vip-postgres"][2]
        text, _ = g.render(zones, prof, flows, False)
        lines = [l for l in text.splitlines() if vip in l]
        self.assertEqual(len(lines), 1)
        self.assertIn("dport { 5432 }", lines[0])
        self.assertIn(vip, lines[0].split("ip daddr")[1])
        host = g.render_host(zones, prof, flows, "db-1")
        self.assertIn("5432, 8008, 2379, 2380", host)
        with tempfile.TemporaryDirectory() as d:
            gen_inventory.inventory("large", d)
            self.assertIn(f"ground_vip_postgres={vip}", (Path(d) / "inventory.ini").read_text())

    def test_machines_that_share_an_address_may_talk_about_it(self):
        text = g.render_host(*g.load("large"), "ch-1")
        self.assertEqual(len([l for l in text.splitlines() if "ip protocol vrrp accept" in l]), 2)  # vào và ra
        self.assertNotIn("dport {  }", text)

    def test_virtual_address_of_a_machine_is_found(self):
        with tempfile.TemporaryDirectory() as d:
            shutil.copytree(ROOT / "example", Path(d) / "e")
            f = Path(d) / "e/profiles/large.yaml"
            f.write_text(f.read_text().replace("zone: data, host: 10 }", "zone: data, host: 11 }"))
            g.FOLDER = Path(d) / "e"
            self.assertTrue(any("vip-postgres trùng" in e for e in g.check("large")))

    def test_bootstrap_lets_every_zone_out_but_the_outside(self):
        text, _ = g.render(self.zones, self.prof, self.flows, True)
        line = next(l for l in text.splitlines() if "BOOTSTRAP" in l)
        self.assertIn("10.20.20.0/24", line)
        self.assertNotIn("10.20.0.0/24", line)

    def test_locked_host_only_opens_what_the_matrix_says(self):
        db = g.render_host(self.zones, self.prof, self.flows, "db-1")
        self.assertIn("output priority 0; policy drop", db)
        self.assertIn("output priority 0; policy accept", g.render_host(self.zones, self.prof, self.flows, "db-1", True))
        self.assertIn("output priority 0; policy accept", g.render_host(self.zones, self.prof, self.flows, "wk-1"))
        self.flows["egress_open"] = ["valkey"]
        self.assertIn("output priority 0; policy accept", g.render_host(self.zones, self.prof, self.flows, "db-1"))

    def test_host_rules_do_not_flush_the_rules_of_others(self):
        self.assertNotIn("flush", g.render_host(self.zones, self.prof, self.flows, "wk-1"))

    def test_flow_of_a_profile(self):
        self.assertNotIn("K04", g.render_host(self.zones, self.prof, self.flows, "cp-1"))
        self.assertIn("K04", g.render_host(*g.load("large"), "cp-1"))

    def test_probes(self):
        pr = {(p["id"], p["expect"]) for p in g.probes("small")}
        self.assertTrue({("F02", "reach"), ("K01", "reach"), ("X01", "blocked"), ("XI1", "blocked")} <= pr)

    def test_unknown_end_stops(self):
        for spec in ("role:nobody", "nonsense"):
            with self.assertRaises(SystemExit):
                g.resolve(spec, self.zones, self.prof, g.vm_ips(self.zones, self.prof))

    def test_inventory(self):
        with tempfile.TemporaryDirectory() as d:
            gen_inventory.inventory("small", d)
            ini = (Path(d) / "inventory.ini").read_text()
            self.assertIn("db-1 ansible_host=10.20.20.11 ground_zone=data ground_ip=10.20.20.11", ini)
            self.assertIn("[role_k8s_cp]\ncp-1\n", ini)
            self.assertIn("ground_registry_ip=10.20.30.11", ini)
            self.assertIn("ground_infra_ip=\n", ini)
            self.assertEqual([x["name"] for x in yaml.safe_load((Path(d) / "host_vars/db-1.yml").read_text())["ground_disks"]], ["data", "wal"])

    @unittest.skipUnless(shutil.which("nft"), "không có nft")
    def test_nft_takes_every_file(self):
        with tempfile.TemporaryDirectory() as d:
            for p in ("small", "large"):
                z, prof, flows = g.load(p)
                for boot in (True, False):
                    texts = [g.render(z, prof, flows, boot)[0]] + [g.render_host(z, prof, flows, v["name"], boot) for v in prof["vms"] if "firewall" not in v["roles"]]
                    for i, t in enumerate(texts):
                        f = Path(d) / f"{i}.nft"; f.write_text(t)
                        r = subprocess.run(["nft", "-c", "-f", str(f)], capture_output=True, text=True)
                        self.assertEqual(r.returncode, 0, r.stderr + t)


if __name__ == "__main__":
    unittest.main()
