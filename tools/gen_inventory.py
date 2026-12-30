#!/usr/bin/env python3
"""Sinh inventory Ansible từ danh sách máy của sản phẩm (cùng thư mục với gen_nft.py).

  gen_inventory.py --dir <thư mục> inventory <profile> -o <dir>    # inventory.ini và host_vars/
  gen_inventory.py --dir <thư mục> vm <profile> <vai trò>          # tên máy đầu tiên mang vai trò đó
"""
import argparse, sys
from pathlib import Path
import yaml
sys.path.insert(0, str(Path(__file__).resolve().parent))
import gen_nft as g

# Địa chỉ của máy dùng chung, cho group_vars của sản phẩm. Rỗng nếu profile không có vai trò đó.
SHARED = (("ground_infra_ip", "infra"), ("ground_egress_ip", "egress-1"), ("ground_bastion_ip", "bastion"), ("ground_obs_ip", "obs"), ("ground_registry_ip", "registry"))


def first(prof, role):
    return next((v for v in prof["vms"] if role in v["roles"]), None)


def inventory(profile, out):
    zones, prof, _ = g.load(profile)
    ips = g.vm_ips(zones, prof)
    ip = lambda v: ips[v["name"]][v["zones"][0]] if v else ""
    groups = {}
    for v in prof["vms"]:
        for r in v["roles"]:
            groups.setdefault(r, []).append(v["name"])
    L = ["# Sinh tự động bởi gen_inventory.py. KHÔNG sửa tay.", "[all]"]
    for v in prof["vms"]:
        L.append(f'{v["name"]} ansible_host={ip(v)} ground_zone={v["zones"][0]} ground_ip={ip(v)} ground_roles="{",".join(v["roles"])}"')
    L.append("")
    for r, hosts in sorted(groups.items()):
        L += [f"[role_{r.replace('-', '_')}]", *hosts, ""]
    L += ["[all:vars]", f"ground_profile={prof['profile']}"]
    L += [f"{var}={ip(first(prof, role))}" for var, role in SHARED]
    L += [f"ground_vip_{role.replace('-', '_')}={ip}" for role, _, ip in g.vips(zones, prof).values()]
    out = Path(out)
    hv = out / "host_vars"; hv.mkdir(parents=True, exist_ok=True)
    (out / "inventory.ini").write_text("\n".join(L) + "\n")
    for v in prof["vms"]:
        hvars = dict(v.get("vars") or {})
        if v.get("disks"):
            hvars["ground_disks"] = v["disks"]
        if hvars:
            (hv / f"{v['name']}.yml").write_text(yaml.safe_dump(hvars, sort_keys=False, allow_unicode=True))
    print(f"ghi {out}/inventory.ini")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=g.FOLDER, type=Path, help="thư mục có zones.yaml, flows.yaml, profiles/")
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("inventory"); i.add_argument("profile"); i.add_argument("-o", required=True)
    m = sub.add_parser("vm"); m.add_argument("profile"); m.add_argument("role")
    a = ap.parse_args()
    g.FOLDER = a.dir
    if a.cmd == "inventory":
        inventory(a.profile, a.o)
    else:
        print((first(g.load(a.profile)[1], a.role) or {}).get("name", ""))


if __name__ == "__main__":
    main()
