"""Kiểm các role mà không cần máy thật: giá trị phải khớp nhau, script phải chạy đúng."""
import json, re, subprocess, tempfile, unittest
from pathlib import Path
import yaml
ANS = Path(__file__).resolve().parent.parent / "ansible"
ROLES = ANS / "roles"


def play(name, **ev):
    r = subprocess.run(["ansible-playbook", "-c", "local", "-i", "localhost,", f"tests/{name}.yml", "-e", json.dumps(ev)], cwd=ANS, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def defaults(role):
    return yaml.safe_load((ROLES / role / "defaults/main.yml").read_text(encoding="utf-8"))


class RoleTests(unittest.TestCase):
    def tuning(self, groups, **ev):
        with tempfile.TemporaryDirectory() as d:
            play("tuning_merge", tuning_groups=groups, out_file=f"{d}/m.json", **ev)
            return json.loads(Path(d, "m.json").read_text())

    def test_tuning_of_a_machine_with_many_roles(self):
        t = self.tuning(["role_postgres", "role_valkey", "role_rabbitmq", "role_app"])
        self.assertEqual({k: int(t["sysctl"][k]) for k in ("vm.nr_hugepages", "vm.overcommit_memory", "net.ipv4.tcp_keepalive_time")},
                         {"vm.nr_hugepages": 300, "vm.overcommit_memory": 1, "net.ipv4.tcp_keepalive_time": 60})
        self.assertEqual(t["thp"], "never")
        self.assertEqual(sorted(t["limits"]), ["postgresql@", "rabbitmq-server", "valkey-server"])
        self.assertEqual(self.tuning(["role_k8s_cp"])["modules"], ["overlay", "br_netfilter", "nf_conntrack"])

    def test_a_product_adds_and_changes_tuning(self):
        extra = {"role_postgres": {"sysctl": {"vm.nr_hugepages": 1200}}, "role_proxy": {"sysctl": {"net.core.somaxconn": 65535}, "modules": ["tcp_bbr"]}}
        t = self.tuning(["role_postgres", "role_proxy"], tuning_by_role_extra=extra, tuning_precedence=["role_proxy", "role_postgres"])
        self.assertEqual(int(t["sysctl"]["vm.nr_hugepages"]), 1200)
        self.assertEqual(int(t["sysctl"]["vm.swappiness"]), 1)
        self.assertEqual(int(t["sysctl"]["net.core.somaxconn"]), 65535)
        self.assertEqual(t["modules"], ["tcp_bbr"])

    def test_tuning_is_loaded_after_the_baseline(self):
        name = lambda f: re.search(r"/etc/sysctl.d/([\w.-]+)", (ROLES / f).read_text(encoding="utf-8"))[1]
        self.assertGreater(name("os_tuning/tasks/main.yml"), name("baseline/tasks/kernel.yml"))

    def test_mirror_and_clients_agree(self):
        mirror = defaults("svc_registry")
        self.assertEqual(str(mirror["mirror_pg_version"]), str(defaults("svc_postgres")["pg_version"]))
        used = set()
        for role in ("svc_postgres", "svc_rabbitmq", "svc_clickhouse"):
            used |= set(re.findall(r"vendor_repo_name: (\S+)", (ROLES / role / "tasks/main.yml").read_text(encoding="utf-8")))
        self.assertEqual({m["name"] for m in mirror["mirror_repos"]}, used)

    def test_push_prepare_picks_only_newer_unheld_packages(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d); push, out, bin_ = base / "push", base / "out", base / "bin"
            for x in (push, out, bin_):
                x.mkdir()
            play("render_registry", outdir=str(out), mirror_push_dir=str(push))
            for f in out.glob("*.sh"):
                self.assertEqual(subprocess.run(["bash", "-n", str(f)]).returncode, 0, f.name)
            (bin_ / "apt-get").write_text('#!/bin/bash\nif [ "$1" = update ]; then exit 0; fi\nshift; [ "$1" = -qq ] && shift\nfor a in "$@"; do touch "${a%%=*}_${a#*=}.deb"; done\n')
            (bin_ / "apt-cache").write_text('#!/bin/bash\nshift\nfor p in "$@"; do case "$p" in openssl) v=3.0.2;; curl) v=8.0;; held) v=9.9;; gone) v="(none)";; *) continue;; esac\necho "$p:"; echo "  Candidate: $v"; done\n')
            for f in bin_.iterdir():
                f.chmod(0o755)
            run = lambda host: subprocess.run(["bash", str(out / "ground-mirror-push-prepare.sh"), host], capture_output=True, text=True, env={"PATH": f"{bin_}:/usr/bin:/bin"})
            (push / "a.installed").write_text("openssl:amd64 3.0.1\ncurl 8.0\nheld:amd64 1.0\ngone 1.0\nunknown 1.0\n")
            (push / "a.held").write_text("held\n")
            r = run("a"); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            names = subprocess.run(["tar", "-tf", str(push / "a.tar")], capture_output=True, text=True).stdout.split()
            self.assertEqual(sorted(names), ["./", "./MANIFEST", "./openssl_3.0.2.deb"])
            self.assertTrue((push / "a.tar.sha256").exists())
            (push / "b.installed").write_text("curl 8.0\n")
            self.assertEqual(run("b").returncode, 0)
            self.assertFalse((push / "b.tar").exists())
            self.assertNotEqual(run("../x").returncode, 0)


if __name__ == "__main__":
    unittest.main()
