#!/usr/bin/env python3
"""Sinh luật nftables từ ma trận luồng: một tệp cho router giữa các vùng, một tệp cho mỗi máy.

  gen_nft.py --dir <thư mục> gen    <profile> [--bootstrap] -o <dir>   # ruleset.nft, hosts/<máy>.nft, inventory.json
  gen_nft.py --dir <thư mục> check  <profile>                          # không luồng nào vi phạm điều cấm; khớp tài liệu nếu có matrix_doc
  gen_nft.py --dir <thư mục> probes <profile>                          # cặp máy và cổng để thử mạng thật

Thư mục là của sản phẩm, có zones.yaml, flows.yaml và profiles/<profile>.yaml; xem docs/network.md và example/.
Quy ước: default-deny; chỉ luật có trong ma trận mới được sinh. Luồng cùng vùng (enforce: host) không đi qua router,
nên chỉ có trong tệp của từng máy.
"""
import argparse, ipaddress, json, os, re, sys
from pathlib import Path
import yaml

FOLDER = Path(os.environ.get("GROUND_NET", "."))   # thư mục của sản phẩm; --dir đặt lại


def load(profile):
    zones = yaml.safe_load((FOLDER / "zones.yaml").read_text())
    prof = yaml.safe_load((FOLDER / "profiles" / f"{profile}.yaml").read_text())
    flows = yaml.safe_load((FOLDER / "flows.yaml").read_text())
    # Luồng có `profiles: [...]` chỉ áp dụng cho các profile đó.
    flows["flows"] = [f for f in flows["flows"] if not f.get("profiles") or prof["profile"] in f["profiles"]]
    flows["flows"] = flows["flows"] or []
    return zones, prof, flows


def vm_ips(zones, prof):
    """{vm: {zone: ip}}"""
    out = {}
    for vm in prof["vms"]:
        out[vm["name"]] = {}
        for z in vm["zones"]:
            net = ipaddress.ip_network(zones["zones"][z]["cidr"])
            out[vm["name"]][z] = str(net.network_address + vm["host"])
    return out


UPLINK = "uplink"


def resolve(spec, zones, prof, ips):
    """Trả về tập (host_label, zone_or_uplink, ip). host_label là tên VM hoặc 'uplink'."""
    if spec == UPLINK:
        return {(UPLINK, UPLINK, zones["uplink"]["cidr"])}
    kind, _, arg = spec.partition(":")
    res = set()
    vms = [v for v in prof["vms"] if "firewall" not in v["roles"]]
    if spec == "all-vms":
        pick = lambda v, z: True
    elif kind == "all-vms-except":
        ex = set(yaml.safe_load(arg))
        pick = lambda v, z: z not in ex
    elif kind == "zone":
        pick = lambda v, z: z == arg
    elif kind == "zones":
        zs = set(yaml.safe_load(arg))
        pick = lambda v, z: z in zs
    elif kind == "role":
        pick = lambda v, z: arg in v["roles"]
    else:
        sys.exit(f"đầu mối không hiểu: {spec}")
    for v in vms:
        for z in v["zones"]:
            if pick(v, z):
                res.add((v["name"], z, ips[v["name"]][z]))
    if not res:
        sys.exit(f"đầu mối rỗng trong profile này: {spec}")
    return res


def vips(zones, prof):
    """Địa chỉ ảo: {tên: (vai trò, vùng, ip)}. Không là máy, chỉ là đích."""
    out = {}
    for v in prof.get("vips") or []:
        net = ipaddress.ip_network(zones["zones"][v["zone"]]["cidr"])
        out[f"vip-{v['role']}"] = (v["role"], v["zone"], str(net.network_address + v["host"]))
    return out


def resolve_dst(spec, zones, prof, ips):
    """Như resolve, thêm địa chỉ ảo của vai trò đó."""
    return resolve(spec, zones, prof, ips) | {(n, z, ip) for n, (role, z, ip) in vips(zones, prof).items() if spec == f"role:{role}"}


def match(f):
    """Phần giao thức và cổng của một luật. vrrp là các máy giữ một địa chỉ ảo nói với nhau: không có cổng."""
    if f["proto"] == "vrrp":
        return "ip protocol vrrp"
    return f'{f["proto"]} dport {{ {", ".join(str(p) for p in f["ports"])} }}'


def fw_flows(flows):
    return [f for f in flows["flows"] if f.get("enforce", "fw") == "fw"]


def build_rules(zones, prof, flows, bootstrap=False):
    ips = vm_ips(zones, prof)
    rules = []
    for f in fw_flows(flows):
        src = resolve(f["src"], zones, prof, ips)
        dst = resolve_dst(f["dst"], zones, prof, ips)
        # Bỏ cặp cùng vùng (không qua router).
        s_ips = sorted({s[2] for s in src if any(d[1] != s[1] for d in dst)})
        d_ips = sorted({d[2] for d in dst if any(s[1] != d[1] for s in src)})
        if not s_ips or not d_ips:
            continue
        rules.append((f, s_ips, d_ips))
    return rules, ips


def render(zones, prof, flows, bootstrap):
    rules, ips = build_rules(zones, prof, flows, bootstrap)
    L = []
    L.append("#!/usr/sbin/nft -f")
    L.append(f"# Sinh tự động từ flows.yaml, profile {prof['profile']}. KHÔNG sửa tay.")
    L.append("flush ruleset")
    L.append("table inet ground {")
    L.append("  chain input {")
    L.append("    type filter hook input priority 0; policy drop;")
    L.append('    ct state established,related accept comment "stateful"')
    L.append('    iifname "lo" accept')
    bast = [ips[v["name"]][z] for v in prof["vms"] if "bastion" in v["roles"] for z in v["zones"]]
    if bast:
        L.append(f'    ip saddr {{ {", ".join(bast)} }} tcp dport 22 accept comment "ssh từ bastion"')
    L.append("  }")
    L.append("  chain forward {")
    L.append("    type filter hook forward priority 0; policy drop;")
    L.append('    ct state established,related accept comment "stateful"')
    L.append('    ct state invalid drop')
    for f, s, d in rules:
        up = f["dst"] == UPLINK
        daddr = "" if up else f"ip daddr {{ {', '.join(d)} }} "
        oif = 'oifname "uplink" ' if up else ""
        cov = f.get("covers", [f["id"]])
        tag = f["id"] if cov == [f["id"]] else f'{f["id"]} ({",".join(cov) or "ngoài ma trận"})'
        L.append(f'    ip saddr {{ {", ".join(s)} }} {daddr}{oif}{match(f)} accept comment "{tag}"')
    if bootstrap:
        z = ", ".join(zones["zones"][k]["cidr"] for k in zones["zones"] if not zones["zones"][k].get("outside"))
        L.append(f'    ip saddr {{ {z} }} oifname "uplink" tcp dport {{ 53, 80, 443 }} accept comment "BOOTSTRAP chỉ dùng lúc cài"')
        L.append(f'    ip saddr {{ {z} }} oifname "uplink" udp dport {{ 53, 123 }} accept comment "BOOTSTRAP chỉ dùng lúc cài"')
    L.append('    limit rate 5/second burst 10 packets log prefix "ground-drop-fwd: " level info')
    L.append('    counter drop comment "default-deny"')
    L.append("  }")
    L.append("}")
    L.append("table ip groundnat {")
    L.append("  chain post {")
    L.append("    type nat hook postrouting priority 100; policy accept;")
    L.append('    oifname "uplink" masquerade')
    L.append("  }")
    L.append("}")
    return "\n".join(L) + "\n", ips


def render_host(zones, prof, flows, vm_name, bootstrap=False):
    """Firewall máy chủ cho một VM: input default-deny theo ma trận (cả luồng cùng vùng), output chỉ khoá với vai trò có trong egress_locked."""
    ips = vm_ips(zones, prof)
    vm = next(v for v in prof["vms"] if v["name"] == vm_name)
    mine = {ips[vm_name][z] for z in vm["zones"]}
    L = ["#!/usr/sbin/nft -f", f"# Sinh tự động từ flows.yaml cho {vm_name} (profile {prof['profile']}). KHÔNG sửa tay.",
         "# Chỉ thay bảng của mình: luật của kube-proxy, CNI vẫn còn.", "table inet host", "delete table inet host", "table inet host {", "  chain input {",
         "    type filter hook input priority 0; policy drop;",
         '    ct state established,related accept comment "stateful"',
         '    ct state invalid drop',
         '    iifname "lo" accept',
         '    icmp type echo-request limit rate 5/second accept comment "ping"']
    for role in vm["roles"]:
        ifs = (flows.get("host_interfaces") or {}).get(role)
        if ifs:
            L.append(f'    iifname {{ {", ".join(chr(34) + i + chr(34) for i in ifs)} }} accept comment "pod network ({role})"')
    for f in flows["flows"]:
        if f.get("lab_only") and f["dst"] == UPLINK:
            continue
        dst = resolve(f["dst"], zones, prof, ips) if f["dst"] != UPLINK else set()
        if not any(d[0] == vm_name for d in dst):
            continue
        src = resolve(f["src"], zones, prof, ips)
        s_ips = sorted({x[2] for x in src if x[0] != vm_name})
        if not s_ips:
            continue
        L.append(f'    ip saddr {{ {", ".join(s_ips)} }} {match(f)} accept comment "{f["id"]}"')
    L.append('    limit rate 5/second burst 10 packets log prefix "ground-drop-in: " level info')
    L.append('    counter drop comment "default-deny"')
    L.append("  }")
    roles = set(vm["roles"])
    locked = bool(roles & set(flows.get("egress_locked") or [])) and not roles & set(flows.get("egress_open") or []) and not bootstrap
    L.append("  chain output {")
    if locked:
        L.append("    type filter hook output priority 0; policy drop;")
        L.append('    ct state established,related accept comment "stateful"')
        L.append('    oifname "lo" accept')
        for f in flows["flows"]:
            if f["dst"] == UPLINK:
                continue
            src = resolve(f["src"], zones, prof, ips)
            if not any(x[0] == vm_name for x in src):
                continue
            dst = resolve_dst(f["dst"], zones, prof, ips)
            d_ips = sorted({d[2] for d in dst if d[0] != vm_name})
            if d_ips:
                L.append(f'    ip daddr {{ {", ".join(d_ips)} }} {match(f)} accept comment "{f["id"]}"')
        L.append('    counter drop comment "egress-locked"')
    else:
        L.append("    type filter hook output priority 0; policy accept;")
    L.append("  }")
    L.append("}")
    return "\n".join(L) + "\n"


def probes(profile):
    """Danh sách thăm dò mạng sinh từ ma trận: cho phép (mỗi luồng fw, tcp) và bị cấm (mỗi X). 
    reach: đến được (kết nối được hoặc bị từ chối RST); blocked: hết thời gian (fw drop)."""
    zones, prof, flows = load(profile)
    ips = vm_ips(zones, prof)
    out = []
    for f in flows["flows"]:
        if f["proto"] != "tcp" or f["dst"] == UPLINK or f.get("lab_only"):
            continue
        host_enforced = f.get("enforce", "fw") == "host"
        src = sorted(resolve(f["src"], zones, prof, ips)); dst = sorted(resolve(f["dst"], zones, prof, ips))
        # Luồng fw: cặp khác vùng. Luồng host (cùng vùng): cặp khác máy.
        pair = next(((s_, d) for s_ in src for d in dst if (s_[0] != d[0] if host_enforced else s_[1] != d[1])), None)
        if pair:
            out.append({"id": f["id"], "expect": "reach", "from": pair[0][0], "to": pair[1][2], "port": f["ports"][0]})
    for x in flows.get("intra_forbidden") or []:
        src = sorted(resolve(x["src"], zones, prof, ips)); dst = sorted(resolve(x["dst"], zones, prof, ips))
        pair = next(((s_, d) for s_ in src for d in dst if s_[0] != d[0]), None)
        if pair:
            for port in x["ports"]:
                out.append({"id": x["id"], "expect": "blocked", "from": pair[0][0], "to": pair[1][2], "port": port})
    for x in flows.get("forbidden") or []:
        if x["dst"] == UPLINK:
            continue
        src = sorted(resolve(x["src"], zones, prof, ips)); dst = sorted(resolve(x["dst"], zones, prof, ips))
        pair = next(((s, d) for s in src for d in dst if s[1] != d[1]), None)
        if pair:
            for port in (22, 443):
                out.append({"id": x["id"], "expect": "blocked", "from": pair[0][0], "to": pair[1][2], "port": port})
    return out


def check(profile):
    zones, prof, flows = load(profile)
    ips = vm_ips(zones, prof)
    errs = []
    # 1. Không luồng cho phép nào trùng cấm tuyệt đối (so theo cặp máy; luồng cùng vùng không qua router bỏ qua).
    for f in fw_flows(flows):
        s, d = resolve(f["src"], zones, prof, ips), resolve(f["dst"], zones, prof, ips)
        for x in flows.get("forbidden") or []:
            if f["id"] in x.get("except", []):
                continue
            fs = resolve(x["src"], zones, prof, ips)
            fd = resolve(x["dst"], zones, prof, ips)
            hit = {(a[0], b[0]) for a in s for b in d if a[1] != b[1]} & {(a[0], b[0]) for a in fs for b in fd}
            if hit:
                errs.append(f'{f["id"]} vi phạm {x["id"]}: {sorted(hit)[:3]}')
    # 1b. Cấm cùng vùng: không luồng cho phép nào (host hoặc fw) mở cổng bị cấm giữa cùng cặp máy.
    for x in flows.get("intra_forbidden") or []:
        xs, xd = resolve(x["src"], zones, prof, ips), resolve(x["dst"], zones, prof, ips)
        xp = {(a[0], b[0]) for a in xs for b in xd if a[0] != b[0]}
        for f in flows["flows"]:
            if f["dst"] == UPLINK or f["proto"] != "tcp":
                continue
            fp = {(a[0], b[0]) for a in resolve(f["src"], zones, prof, ips) for b in resolve(f["dst"], zones, prof, ips)}
            bad = set(f["ports"]) & set(x["ports"])
            if fp & xp and bad:
                errs.append(f'{f["id"]} mở cổng {sorted(bad)} bị {x["id"]} cấm')
    # 1c. Địa chỉ ảo không trùng máy nào, và vai trò của nó có máy ở vùng đó.
    used = {ip for zs in ips.values() for ip in zs.values()}
    for n, (role, z, ip) in vips(zones, prof).items():
        if ip in used:
            errs.append(f"{n} trùng địa chỉ của một máy: {ip}")
        if not any(role in v["roles"] and z in v["zones"] for v in prof["vms"]):
            errs.append(f"{n}: không máy nào có vai trò {role} ở vùng {z}")
    # 2. Khớp hai chiều với tài liệu, nếu sản phẩm viết ma trận ở đó: mọi dòng có luật, mọi luật có dòng.
    doc = flows.get("matrix_doc")
    if doc:
        doc_ids = set(re.findall(doc["pattern"], (FOLDER / doc["file"]).read_text(encoding="utf-8"), re.M))
        covered = {c for f in flows["flows"] for c in f.get("covers", [f["id"]])}
        errs += [f"{i} có trong tài liệu nhưng không có luật" for i in sorted(doc_ids - covered)]
        errs += [f"{i} có luật nhưng không có trong tài liệu" for i in sorted(covered - doc_ids)]
    ids = [f["id"] for f in flows["flows"]]
    for i in {x for x in ids if ids.count(x) > 1}:
        errs.append(f"id luật trùng: {i}")
    return errs


def main():
    global FOLDER
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=FOLDER, type=Path, help="thư mục có zones.yaml, flows.yaml, profiles/")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gen"); g.add_argument("profile"); g.add_argument("--bootstrap", action="store_true"); g.add_argument("-o", required=True)
    c = sub.add_parser("check"); c.add_argument("profile")
    pr = sub.add_parser("probes"); pr.add_argument("profile")
    a = ap.parse_args()
    FOLDER = a.dir
    if a.cmd == "probes":
        for p_ in probes(a.profile):
            print(f'{p_["id"]} {p_["expect"]} {p_["from"]} {p_["to"]} {p_["port"]}')
        return
    if a.cmd == "check":
        errs = check(a.profile)
        for e in errs:
            print("LỖI:", e)
        print("ma trận đạt" if not errs else f"ma trận hỏng ({len(errs)})")
        sys.exit(1 if errs else 0)
    zones, prof, flows = load(a.profile)
    text, ips = render(zones, prof, flows, a.bootstrap)
    out = Path(a.o); out.mkdir(parents=True, exist_ok=True)
    (out / "ruleset.nft").write_text(text)
    hd = out / "hosts"; hd.mkdir(exist_ok=True)
    for v in prof["vms"]:
        if "firewall" not in v["roles"]:
            (hd / f"{v['name']}.nft").write_text(render_host(zones, prof, flows, v["name"], a.bootstrap))
    (out / "inventory.json").write_text(json.dumps({"profile": prof["profile"], "ips": ips}, indent=2))
    print(f"ghi {out}/ruleset.nft ({len(text.splitlines())} dòng)")


if __name__ == "__main__":
    main()
