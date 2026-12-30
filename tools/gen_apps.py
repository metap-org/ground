#!/usr/bin/env python3
"""Sinh playbook cài từng ứng dụng đứng riêng (ansible/apps/*.yml). Sửa danh sách ở đây rồi chạy lại, đừng sửa tay.

  gen_apps.py            ghi các tệp
  gen_apps.py --check    dừng nếu tệp đang có khác tệp sẽ sinh
"""
import json, sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "ansible" / "apps"

# Nhiều máy trong một lần chạy là một cụm.
CLUSTER = "{{ ansible_play_hosts_all | map('extract', hostvars, 'app_listen_ip') | list if ansible_play_hosts_all | length > 1 else [] }}"

SIMPLE = {
    "postgres": ("svc_postgres", [("tcp", [5432]), ("tcp", [5432, 8008, 2379, 2380], "{{ pg_cluster_ips }}"), ("tcp", [8008, 2381], "{{ pg_monitor_from | default([]) }}")],
                 {"pg_allowed_cidrs": "{{ app_allow_from }}", "pg_cluster_ips": CLUSTER}, "PostgreSQL từ repo PGDG chính thức (pg_version, mặc định 17), scram, TLS, chỉ nhận từ app_allow_from. Ba máy (--host a,b,c) là một cụm tự chuyển."),
    "rabbitmq": ("svc_rabbitmq", [("tcp", [5672]), ("tcp", [4369, 25672], "{{ rabbit_cluster_ips }}"), ("vrrp", [], "{{ rabbit_cluster_ips }}"), ("tcp", [15692], "{{ rabbit_monitor_from | default([]) }}")],
                 {"rabbit_cluster_ips": CLUSTER}, "RabbitMQ và Erlang từ repo Team RabbitMQ (khoá ký ghim fingerprint), không guest. Ba máy (--host a,b,c) là một cụm."),
    "valkey": ("svc_valkey", [("tcp", [6379]), ("tcp", [6379, 26379], "{{ valkey_cluster_ips }}"), ("vrrp", [], "{{ valkey_cluster_ips }}"), ("tcp", [9121], "{{ valkey_monitor_from | default([]) }}")],
               {"valkey_cluster_ips": CLUSTER}, "Valkey (binary chính thức, ghim sha256) có ACL, tài khoản khai ở valkey_users. Cần valkey_version, valkey_sha256. Ba máy (--host a,b,c) là một cụm tự chuyển."),
    "clickhouse": ("svc_clickhouse", [("tcp", [9000]), ("tcp", [9000, 9009, 9181, 9234], "{{ clickhouse_cluster_ips }}"), ("vrrp", [], "{{ clickhouse_cluster_ips }}"), ("tcp", [9363, 9364], "{{ clickhouse_monitor_from | default([]) }}")],
                   {"clickhouse_allowed_cidrs": "{{ app_allow_from }}", "clickhouse_cluster_ips": CLUSTER}, "ClickHouse từ repo apt chính thức (khoá ký ghim fingerprint). Nâng version bằng clickhouse_pkg_version. Ba máy (--host a,b,c) là một cụm: hai bản dữ liệu, ba Keeper."),
    "registry": ("svc_registry", [("tcp", [80, 3142])], {}, "Mirror nội bộ: aptly (snapshot, ký lại), kho artifact, apt-cacher-ng cho Ubuntu."),
    "egress": ("svc_perimeter", [("tcp", [3128])], {"egress_allowed_src": "{{ app_allow_from }}"}, "squid ra Internet có allowlist, chặn dải riêng và metadata."),
    "rke2-node": ("profile_rke2_node", [("tcp", [6443, 9345, 10250, 9099, 2379, 2380]), ("udp", [8472, 51820]), ("vrrp", [], "{{ rke2_server_ips if rke2_server_ips | length > 1 else [] }}")],
                  {"tuning_groups": ["role_k8s_app"], "app_fw_interfaces": ["cni0", "flannel.1"], "rke2_role": "server", "rke2_servers": "{{ ansible_play_hosts_all }}",
                   "rke2_server_ips": "{{ ansible_play_hosts_all | map('extract', hostvars, 'app_listen_ip') | list }}"},
                  "Node RKE2. Cần rke2_version, rke2_sha256. Ba máy (--host a,b,c) là ba server của một cụm. Agent: -e rke2_role=agent -e rke2_api_endpoint=https://<rke2_vip hoặc một server>:9345."),
}

PRE = """  pre_tasks:
    - name: Chuẩn nền hardening (khi --harden)
      ansible.builtin.import_role:
        name: baseline
      when: app_harden | bool
    # Trước ứng dụng: máy đã có tường lửa thì các máy của một cụm mới phải thấy được nhau ngay.
    - name: Firewall riêng của ứng dụng (khi có app_allow_from)
      ansible.builtin.include_role:
        name: app_firewall
"""


def y(v):
    return json.dumps(v, ensure_ascii=False)


def main():
    check, wrong = "--check" in sys.argv[1:], []
    OUT.mkdir(parents=True, exist_ok=True)
    for name, (role, ports, extra, doc) in SIMPLE.items():
        v = {**extra, "app_fw_name": name}
        v["app_fw_ports"] = [{"proto": p[0], "ports": p[1], **({"from": p[2]} if len(p) > 2 else {})} for p in ports]
        # kubelet ở profile CIS từ chối chạy nếu sysctl chưa đúng, nên node RKE2 cần os_tuning trước.
        roles = "".join(f"    - {x}\n" for x in (["os_tuning", role] if name == "rke2-node" else [role]))
        vars_yaml = "\n".join(f"    {k}: {y(x)}" for k, x in v.items())
        text = (
            f"---\n# {doc}\n# Chạy: bin/ground {name} --host <ip|local> [-e biến=giá-trị ...] [--harden]\n"
            f"- name: Cài {name}\n  hosts: all\n  become: true\n  vars:\n{vars_yaml}\n{PRE}  roles:\n{roles}")
        f = OUT / f"{name}.yml"
        if not check:
            f.write_text(text, encoding="utf-8")
        elif not f.exists() or f.read_text(encoding="utf-8") != text:
            wrong.append(f.name)
    if wrong:
        sys.exit(f"khác tools/gen_apps.py: {wrong}. Chạy make apps rồi commit.")
    print(f"đã kiểm {len(SIMPLE)} playbook" if check else f"đã sinh {len(SIMPLE)} playbook ở {OUT}")


if __name__ == "__main__":
    main()
