# Nâng version

Phần mềm lấy từ nguồn chính thức của hãng: kho apt có khoá ký đã ghim fingerprint, hoặc tệp đã ghim sha256. Gói bị `hold` nên `apt upgrade` và bản vá tự động không đổi nó. Nâng là đổi một biến rồi chạy lại.

| Thành phần | Biến | Nâng nhỏ | Nâng lớn | Quay lại |
|---|---|---|---|---|
| PostgreSQL | `pg_version`, `pg_pkg_version` | Đặt `pg_pkg_version`, chạy lại | Role từ chối. Làm tay: cài bản mới bên cạnh, `pg_upgradecluster`, kiểm, xoá cụm cũ | Nhỏ: đặt version cũ. Lớn: giữ cụm cũ tới khi chắc chắn |
| PostgreSQL trong cụm | `pg_pkg_version`, `pg_patroni_pkg_version` | Đặt biến, chạy lại: gói mới được cài mà **chưa** khởi động lại gì. Rồi từng máy phụ: `systemctl restart patroni`, đợi `patronictl list` thấy `streaming`. Cuối cùng `patronictl switchover` và làm máy chính cũ | Dựng cụm mới, `pg_dump`, đổi địa chỉ | Đặt version cũ, làm lại như trên |
| etcd | `etcd_version`, `etcd_sha256_by_arch` | Đổi biến, chạy lại: role làm từng máy một | Từng dòng một (3.6 → 3.7), đọc hướng dẫn của etcd | Trong cùng dòng: đặt version cũ |
| RabbitMQ và Erlang | `rabbitmq_pkg_version`, `erlang_pkg_version` | Đặt cả hai theo [bảng tương thích](https://www.rabbitmq.com/docs/which-erlang); version của Erlang có `1:` ở đầu | Theo hướng dẫn của RabbitMQ, có thể phải bật feature flag trước | Đặt version cũ |
| ClickHouse | `clickhouse_channel`, `clickhouse_pkg_version` | Một version cho cả ba gói. Cụm: role làm từng máy | Theo hướng dẫn của ClickHouse | Đặt version cũ |
| Valkey | `valkey_version`, `valkey_sha256` | Đổi hai biến; bản mới ở thư mục riêng, đổi symlink `current`. Cụm: role làm từng máy, máy chính nhường chỗ trước | Như nâng nhỏ | Trỏ `current` về thư mục cũ, khởi động lại |
| RKE2 | `rke2_version`, `rke2_sha256` | **Chưa tự động**: role chỉ giải nén lần đầu. Theo hướng dẫn của RKE2, từng node một | Như nâng nhỏ | Theo hướng dẫn của RKE2 |

Trước khi nâng: chụp máy hoặc sao lưu, đọc ghi chú phát hành.

## Khi máy không ra được Internet

`svc_registry` dựng một mirror: aptly cho kho apt của hãng, kho tệp cho Valkey và RKE2, apt-cacher-ng cho Ubuntu. Máy khác đặt `mirror_base: http://<mirror>` và `apt_proxy: http://<mirror>:3142`.

- Mirror chỉ lấy các gói cần, ký lại bằng khoá của nó. Fingerprint của khoá được ghi ở máy điều khiển (`ground_generated_dir`, mặc định `~/.ground`) và máy khác chỉ tin khoá đó.
- Mỗi tuần mirror tự lấy bản mới thành một snapshot, nhưng **không** đưa ra. Người vận hành đưa ra bằng tay:

```bash
ground-mirror-sync                              # lấy bản mới
ground-mirror-list                              # xem snapshot và bản đang dùng
ground-mirror-promote pgdg latest               # các máy thấy bản mới; tên snapshot cũ thì là quay lại
ground-mirror-artifact valkey <tệp> <url> <sha256>
```

ClickHouse chỉ được mirror một dòng version, đặt ở `mirror_clickhouse_series`.

Máy không được kéo từ đâu cả thì nhận bản vá do máy điều khiển đẩy vào: `ansible-playbook push.yml -e push_hosts=<nhóm>`. Chỉ gói mới hơn và không bị `hold`, có kiểm sha256.
