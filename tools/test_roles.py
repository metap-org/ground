"""Kiểm các role mà không cần máy thật: giá trị phải khớp nhau, script phải chạy đúng."""
import json, re, subprocess, tempfile, unittest, xml.dom.minidom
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
        self.assertEqual(sorted(t["limits"]), ["patroni", "postgresql@", "rabbitmq-server", "valkey-server"])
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

    def postgres(self, d, **ev):
        play("render_postgres", outdir=d, app_allow_from=["10.1.0.0/24"], app_ssh_from=["10.9.0.1/32"], pg_allowed_cidrs=["10.1.0.0/24"],
             pg_backup_bucket="b", pg_backup_endpoint="s3.lan:8443", pg_backup_key="k", pg_backup_secret="s", pg_settings={"work_mem": "16MB"},
             pg_logins=[{"name": "shop_app", "databases": "all"}, {"name": "shop_report"}], **ev)
        for f in ("ground-pg-backup", "ground-pg-restore", "ground-pg-rejoin", "ground-pg-backup-try"):
            self.assertEqual(subprocess.run(["bash", "-n", f"{d}/{f}"]).returncode, 0, f)
        compile(Path(d, "ground-pg-backup-check").read_text(), "check", "exec")
        return lambda n: Path(d, n).read_text()

    def test_postgres_of_three_machines(self):
        ips = ["10.0.0.1", "10.0.0.2", "10.0.0.3"]
        fw = [{"proto": "tcp", "ports": [5432]}, {"proto": "tcp", "ports": [2379], "from": ips}, {"proto": "tcp", "ports": [2381], "from": []}]
        for ttl in (20, 30, 60):
            with tempfile.TemporaryDirectory() as d:
                read = self.postgres(d, pg_cluster_ips=ips, pg_vip="10.0.0.10", pg_failover_ttl=ttl, app_fw_ports=fw)
                conf, dcs = yaml.safe_load(read("patroni.yml")), yaml.safe_load(read("patroni-dcs.yml"))
                self.assertEqual(conf["bootstrap"]["dcs"], dcs)
                # Patroni đòi điều này, nếu không máy chính tự xuống trước khi thử lại xong.
                self.assertLessEqual(dcs["loop_wait"] + 2 * dcs["retry_timeout"], dcs["ttl"])
                hba = dcs["postgresql"]["pg_hba"]
                # Thiếu dòng này thì máy chính cũ quay lại mà không chép theo được.
                self.assertIn("host replication ground_replication 127.0.0.1/32 scram-sha-256", hba)
                self.assertFalse([h for h in hba if h.startswith("host ") and not h.split()[3] in ("127.0.0.1/32", "::1/128")])
                self.assertIn("hostssl all shop_app 10.1.0.0/24 scram-sha-256", hba)
                self.assertIn("hostssl app shop_report 10.1.0.0/24 scram-sha-256", hba)
                self.assertEqual(dcs["synchronous_mode"], "quorum")
                self.assertEqual(dcs["postgresql"]["parameters"]["work_mem"], "16MB")
                self.assertEqual(dcs["postgresql"]["parameters"]["archive_mode"], "on")
                self.assertEqual(yaml.safe_load(read("vip-manager.yml"))["trigger-key"], "/service/pg-main/leader")
                nft = read("rules.nft")
                self.assertIn("ip saddr { 10.0.0.1, 10.0.0.2, 10.0.0.3 } tcp dport { 2379 }", nft)
                self.assertNotIn("2381", nft)
                self.assertIn("repo1-path=/pg-main\n", read("pgbackrest.conf"))
                self.assertIn("repo1-storage-port=8443\n", read("pgbackrest.conf"))

    def test_postgres_of_one_machine(self):
        with tempfile.TemporaryDirectory() as d:
            read = self.postgres(d, app_fw_ports=[])
            self.assertIn("repo1-path=/localhost\n", read("pgbackrest.conf"))
            self.assertIn("archive_mode = 'on'\n", read("ground.conf"))
            self.assertNotIn("start patroni", read("ground-pg-restore"))

    def others(self, d, ips=(), me="10.0.0.1", **ev):
        c = list(ips)
        play("render_clusters", outdir=d, app_listen_ip=me, app_allow_from=["10.1.0.0/24"], app_ssh_from=["10.9.0.1/32"],
             rabbit_cluster_ips=c, valkey_cluster_ips=c, clickhouse_cluster_ips=c, **ev)
        for f in (("ground-valkey-prepare", "ground-valkey-status") if c else ()) + ("ground-ch-backup", "ground-ch-backup-try", "ground-ch-restore"):
            self.assertEqual(subprocess.run(["bash", "-n", f"{d}/{f}"]).returncode, 0, f)
        compile(Path(d, "ground-ch-backup-check").read_text(), "check", "exec")
        for f in ("ground.xml", "users.xml"):
            xml.dom.minidom.parse(f"{d}/{f}")
        return lambda n: Path(d, n).read_text()

    def test_other_clusters_of_three_machines(self):
        ips = ["10.0.0.1", "10.0.0.2", "10.0.0.3"]
        fw = [{"proto": "vrrp", "ports": [], "from": ips}, {"proto": "tcp", "ports": [5672]}]
        with tempfile.TemporaryDirectory() as d:
            read = self.others(d, ips, me="10.0.0.2", rabbit_vip="10.0.0.20", valkey_vip="10.0.0.21", clickhouse_vip="10.0.0.22", app_fw_ports=fw,
                               clickhouse_backup_bucket="b", clickhouse_backup_endpoint="s3.lan", clickhouse_backup_key="k", clickhouse_backup_secret="s", clickhouse_backup_try="Sun 05:00")
            self.assertIn("ip saddr { 10.0.0.1, 10.0.0.2, 10.0.0.3 } ip protocol vrrp accept", read("rules.nft"))
            # Không nghe trên địa chỉ ảo thì chuyển máy xong ứng dụng vẫn không nối được.
            self.assertIn("listeners.tcp.2 = 10.0.0.20:5672\n", read("rabbitmq.conf"))
            self.assertIn("bind 127.0.0.1 10.0.0.2 10.0.0.21\n", read("valkey.conf"))
            self.assertIn("<listen_host>10.0.0.22</listen_host>", read("ground.xml"))
            self.assertIn("default_queue_type = quorum\n", read("rabbitmq.conf"))
            self.assertIn("NODENAME=rabbit@10.0.0.2\n", read("rabbitmq-env.conf"))
            self.assertIn("min-replicas-to-write 1\n", read("valkey.conf"))
            self.assertNotRegex(read("valkey.conf"), r"(?m)^replicaof")
            self.assertIn("/run.conf --supervised", read("valkey-server.service"))
            self.assertIn("allow_only_replicated_engine>1<", read("users.xml"))
            jobs = {j["name"]: j for j in json.loads(read("jobs.json"))}
            # Máy thứ hai sao lưu sau hai giờ, và chỉ máy đầu thử phục hồi.
            self.assertEqual((jobs["ground-ch-backup"]["at"], jobs["ground-ch-backup-try"]["wanted"]), ("*-*-* 04:30", False))

    def test_others_of_one_machine(self):
        with tempfile.TemporaryDirectory() as d:
            read = self.others(d, app_fw_ports=[])
            self.assertIn("NODENAME=rabbit@localhost\n", read("rabbitmq-env.conf"))
            self.assertIn("/etc/valkey/valkey.conf --supervised", read("valkey-server.service"))
            self.assertFalse(set(re.findall(r"cluster|quorum|replica|named_collections|zookeeper", "".join(read(f) for f in ("rabbitmq.conf", "valkey.conf", "ground.xml", "users.xml")))))
            self.assertFalse([j for j in json.loads(read("jobs.json")) if j["wanted"]])

    def test_rke2_servers(self):
        ips = ["10.0.0.1", "10.0.0.2", "10.0.0.3"]
        with tempfile.TemporaryDirectory() as d:
            play("render_rke2", outdir=d, app_listen_ip="10.0.0.2", rke2_role="server", rke2_server_ips=ips, rke2_vip="10.0.0.10", rke2_join="https://10.0.0.10:9345",
                 rke2_expose_metrics=True, rke2_etcd_s3_bucket="b", rke2_etcd_s3_endpoint="s3.lan:8443", rke2_etcd_s3_key="k", rke2_etcd_s3_secret="s")
            c = yaml.safe_load(Path(d, "config.yaml").read_text())
            self.assertEqual(c["tls-san"], ips + ["10.0.0.10"])
            self.assertEqual((c["server"], Path(d, "endpoint").read_text()), ("https://10.0.0.10:9345",) * 2)
            self.assertEqual((c["etcd-s3"], c["etcd-s3-folder"]), (True, "etcd/k8s-main"))
            self.assertIn("bind-address=0.0.0.0", c["kube-controller-manager-arg"])
            self.assertIn("node-monitor-grace-period=20s", c["kube-controller-manager-arg"])
            self.assertIn("node-status-update-frequency=4s", c["kubelet-arg"])

    def test_rke2_of_one_server(self):
        with tempfile.TemporaryDirectory() as d:
            play("render_rke2", outdir=d, app_listen_ip="10.0.0.1", rke2_role="server", rke2_join="", rke2_node_gone_after=0)
            c = yaml.safe_load(Path(d, "config.yaml").read_text())
            self.assertEqual(c["tls-san"], ["10.0.0.1"])
            self.assertFalse([a for a in c["kubelet-arg"] + c["kube-controller-manager-arg"] if a.startswith("node-")])
            self.assertFalse({k for k in c if k.startswith("etcd-s3") or k in ("server", "etcd-expose-metrics", "kube-scheduler-arg")})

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
