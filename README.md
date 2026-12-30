# ground

Dựng máy chủ trước khi có phần mềm của mình trên đó: khoá hệ điều hành, chia đĩa, tường lửa, và cài PostgreSQL, RabbitMQ, ClickHouse, Valkey, RKE2 từ nguồn chính thức. Cho Ubuntu 24.04. Dùng chung cho các sản phẩm chạy trên [metap](https://github.com/metap-org/metap); sản phẩm chỉ giữ danh sách máy, vùng mạng và luồng được phép của mình.

| Thư mục | Có gì |
|---|---|
| [`ansible/roles`](ansible/roles) | Các role, xem bảng dưới |
| [`bin/ground`](bin/ground) | Cài một thứ lên một máy, không cần viết inventory |
| [`tools`](docs/network.md) | Sinh luật tường lửa và inventory từ ma trận luồng |
| [`example`](example) | Một sản phẩm mẫu: vùng, luồng, máy và playbook của nó |

[`watch`](https://github.com/metap-org/watch) giám sát các máy đó, `ground` không cài phần giám sát.

**Chưa biết cần mấy máy:** [mô hình triển khai](docs/models.md), từ dev tới production HA.

## Cài một thứ

```bash
pip install ansible
bin/ground list
bin/ground postgres --host 10.0.1.5 --user me --harden \
    -e 'app_allow_from=["10.0.2.0/24"]' -e 'app_ssh_from=["10.0.9.5/32"]'
# Ba máy là một cụm tự chuyển, ứng dụng nối vào địa chỉ ảo:
bin/ground postgres --host 10.0.1.5,10.0.1.6,10.0.1.7 --user me -e pg_vip=10.0.1.10 \
    -e 'app_allow_from=["10.0.2.0/24"]' -e 'app_ssh_from=["10.0.9.5/32"]'
```

- `app_allow_from` là ai được tới dịch vụ. Có nó thì tường lửa được bật và chặn hết phần còn lại, nên phải khai cả `app_ssh_from`.
- `--harden` áp chuẩn nền trước. Chuẩn nền cấm SSH bằng root và bằng mật khẩu; tài khoản đang dùng để cài được giữ lại. Đang dùng root thì lệnh dừng.
- `--check` chỉ xem sẽ đổi gì.
- Mật khẩu tự sinh, lưu ở `~/.ground/secrets/<máy hoặc cụm>/` trên máy chạy lệnh, lần sau dùng lại. Cụm còn có CA riêng ở đó. **Giữ một bản của thư mục này ở nơi khác:** khoá mã hoá bản sao lưu cũng nằm trong đó.
- Valkey và RKE2 phải ghim version và sha256: `valkey_version`, `valkey_sha256`, `rke2_version`, `rke2_sha256`.

## Dùng trong một sản phẩm

Ghim một commit, không dùng nhánh:

```bash
git clone https://github.com/metap-org/ground .ground && git -C .ground checkout <commit>
```

Rồi viết như [`example`](example): `zones.yaml`, `flows.yaml`, `profiles/`, và `site.yml` nói vai trò nào dùng role nào, với `roles_path = .ground/ansible/roles`. [Mạng](docs/network.md) nói cách viết. [Nâng version](docs/upgrade.md) nói cách nâng, quay lại, và khi máy không ra được Internet.

Trong tên biến, `ground_*` là của inventory. Mọi biến khác có mặc định và giải thích ở `defaults/main.yml` của role.

## Role

| Role | Làm gì |
|---|---|
| `baseline` | Chuẩn nền: SSH, sudo có ghi log, `/tmp` không chạy được chương trình, sysctl, auditd, AIDE, chrony, vá bảo mật tự động |
| `hostfw`, `app_firewall` | Tường lửa của máy: theo ma trận luồng, hoặc cho một dịch vụ đứng riêng |
| `disks` | Tạo và gắn đĩa phụ (xfs) |
| `os_tuning` | sysctl, giới hạn tệp mở, hugepage theo vai trò. Sản phẩm thêm vai trò bằng `tuning_by_role_extra` |
| `hardened_unit` | Giới hạn một dịch vụ systemd: quyền, bộ nhớ, thư mục được ghi |
| `vendor_repo` | Thêm kho apt của hãng, khoá ký phải khớp fingerprint đã ghim |
| `svc_postgres` | PostgreSQL một máy, hoặc [cụm ba máy tự chuyển](docs/ha-postgres.md). [Sao lưu](docs/backup.md) vào S3 và số đo của nó |
| `svc_rabbitmq`, `svc_valkey`, `svc_clickhouse` | Một máy, hoặc [cụm ba máy tự chuyển](docs/ha-data.md). ClickHouse cũng [sao lưu](docs/backup.md#clickhouse) |
| `svc_vip` | Địa chỉ ảo của một cụm, bằng keepalived |
| `svc_etcd`, `cluster_pki` | etcd cho cụm, và chứng chỉ của các máy trong cụm |
| `svc_perimeter` | squid: đường ra Internet có danh sách tên miền |
| `svc_registry`, `pkg_push` | Mirror gói trong mạng kín, và đẩy bản vá vào máy không kéo được |
| `profile_rke2_node` | RKE2 theo chuẩn CIS: agent, một server, hoặc [ba server](docs/ha-rke2.md) với địa chỉ ảo và etcd chép ra S3 |
| `profile_data`, `profile_secret`, `profile_bastion`, `profile_ops` | Phần thêm cho máy dữ liệu, máy giữ khoá, máy vào (WireGuard, ghi phiên), máy chạy CI |
| `aide_refresh` | Chạy cuối: ghi nhận thay đổi vừa làm là hợp lệ |

## Đã thử tới đâu

Cài thật qua SSH vào container Ubuntu 24.04 có systemd, mỗi app một máy, tháng 12/2026:

| Đã chạy | Đã xem |
|---|---|
| PostgreSQL 17, RabbitMQ 4.4, ClickHouse 26.8, Valkey 9.0 | Đăng nhập từ máy khác bằng tài khoản ứng dụng. Tài khoản mặc định, không mật khẩu hoặc (PostgreSQL) không TLS bị từ chối. Chạy lần hai không đổi gì |
| Cụm PostgreSQL ba máy, sao lưu và phục hồi | Tắt máy chính, tách mạng, treo, thay máy: xem [kết quả đo](docs/ha-postgres.md#đã-thử) |
| Cụm RabbitMQ, Valkey, ClickHouse ba máy | Tắt máy, rút dây mạng, thay máy, đổi cấu hình lúc đang ghi: xem [kết quả đo](docs/ha-data.md#đã-thử) |
| RKE2 ba server | Tắt máy, rút dây, thay máy, dựng lại cả cụm từ S3: xem [kết quả đo](docs/ha-rke2.md#đã-thử) |
| Sao lưu ClickHouse | Dựng lại cả cụm trên máy trắng từ S3 |
| Egress | Tên miền được phép đi qua, tên miền khác và dải IP nội bộ bị chặn |
| Registry | Mirror đủ bốn kho, máy khác cài PostgreSQL và Valkey từ đó |
| `push.yml` | Máy không có nguồn apt nào nhận bản vá từ registry |

Bộ role nền chạy trên một máy ảo Ubuntu 24.04 (QEMU, kernel thật): `--harden`, một đĩa phụ, `os_tuning`, hồ sơ dữ liệu, bastion, vận hành và bí mật, tường lửa. Sau khi cài và khởi động lại: SSH vẫn vào được bằng khoá, không nhận mật khẩu và root; đĩa, `/tmp`, auditd, WireGuard và tường lửa tự lên. AIDE mới cài gói, chưa chạy lần kiểm nào.

**Chưa thử:** kết nối qua bastion từ máy ngoài, chia một đĩa thành nhiều phần, cụm nhiều máy của `example/`. Các phần này mới qua kiểm tra cú pháp, template và `nft -c`.

## Sửa repo này

`make check` chạy mọi kiểm tra (cần Python có `pyyaml ansible ansible-lint`, và nft với quyền root). Sửa `tools/gen_apps.py` thì chạy `make apps`.

## Giấy phép

[Apache-2.0](LICENSE)
