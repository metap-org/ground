# Cụm PostgreSQL ba máy

Một máy chết thì máy khác lên thay, không cần ai làm gì. Một máy đứng riêng vẫn là mặc định; khai ba địa chỉ thì `svc_postgres` dựng cụm.

```mermaid
flowchart LR
  App["Ứng dụng"] -->|"địa chỉ ảo :5432"| P
  subgraph m1["Máy 1"]
    P["PostgreSQL, máy chính"]
    E1["etcd, Patroni, vip-manager"]
  end
  subgraph m2["Máy 2"]
    R1["PostgreSQL, bản sao"]
    E2["etcd, Patroni, vip-manager"]
  end
  subgraph m3["Máy 3"]
    R2["PostgreSQL, bản sao"]
    E3["etcd, Patroni, vip-manager"]
  end
  P -->|WAL| R1
  P -->|WAL| R2
  P -->|"sao lưu, WAL"| S3[("S3 ở nơi khác")]
```

| Phần | Làm gì |
|---|---|
| etcd | Ba máy bầu ai là máy chính. Cần hai trong ba máy |
| Patroni | Chạy PostgreSQL, đưa bản sao lên thay, cho máy cũ quay lại làm bản sao |
| vip-manager | Giữ địa chỉ ảo ở máy chính |
| pgBackRest | [Sao lưu](backup.md). Bản sao trong cụm không cứu được khi ai đó xoá nhầm |

## Cài

```bash
bin/ground postgres --host 10.0.1.5,10.0.1.6,10.0.1.7 --user me -e pg_vip=10.0.1.10 \
    -e 'app_allow_from=["10.0.2.0/24"]' -e 'app_ssh_from=["10.0.9.5/32"]'
```

Trong một sản phẩm thì đặt `pg_cluster_ips` và `pg_vip`, như [`example`](../example/ansible/group_vars/role_postgres.yml) với profile `large`.

- **Ba máy phải ở ba máy chủ vật lý khác nhau.** Ba máy ảo trên một máy chủ thì cùng chết.
- **Địa chỉ ảo** cùng dải mạng với ba máy và chưa ai dùng. Mạng của nhà cung cấp cloud thường không cho địa chỉ tự nhảy: để `pg_vip` rỗng, và ứng dụng khai cả ba:
  `host=10.0.1.5,10.0.1.6,10.0.1.7 target_session_attrs=read-write`. Thư viện dựa trên libpq và pgx hiểu dòng này.
- **TLS:** ứng dụng kiểm được máy chủ bằng `sslmode=verify-full sslrootcert=ca.crt`; CA nằm ở `~/.ground/secrets/pg-main/pki/ca.crt`. Đừng đưa `ca.key` cho ai.
- Ứng dụng phải tự nối lại khi kết nối đứt. Một lệnh ghi bị đứt giữa chừng có thể đã xong hoặc chưa.

Máy đang có PostgreSQL đứng riêng thì role dừng và không đụng dữ liệu. Để chuyển: dựng cụm trên ba máy mới, `pg_dump` sang, đổi địa chỉ của ứng dụng.

## Nhiều tài khoản, nhiều database

Mặc định chỉ có tài khoản `app` vào database `app`. Sản phẩm tự tạo database, như podzone với mỗi workspace một cái, thì khai thêm. Một máy hay ba máy đều dùng được:

```yaml
pg_logins:
  - { name: podzone_app, databases: all }                                             # đọc, ghi dòng
  - { name: podzone_owner, databases: all, flags: CREATEDB, member_of: [podzone_app] } # tạo database và bảng
```

Mật khẩu tự sinh, ở `~/.ground/secrets/pg-main/postgres_login_<tên>`. `databases: all` chỉ là được vào cửa; đọc được gì trong đó vẫn do quyền của PostgreSQL.

## Đã thử

Ngày 30/12/2026, ba container Ubuntu 24.04 có systemd trên một máy tính, `pg_failover_ttl` là 20 giây. Một chương trình ghi liên tục qua địa chỉ ảo và nhớ từng dòng đã `COMMIT`:

| Chuyện xảy ra | Không ghi được | Dòng đã `COMMIT` bị mất |
|---|---|---|
| `patronictl switchover` khi bảo trì | 1,5 giây | 0 |
| Máy chính tắt đột ngột | 19 giây | 0 |
| Máy chính bị tách khỏi mạng | 17 và 25 giây | 0 |
| Tiến trình PostgreSQL bị giết | 4 giây | 0 |
| Patroni ở máy chính bị treo | 10 giây | 0 |
| etcd ở cả ba máy dừng 35 giây | không đứt | 0 |

Sau đó ba máy có dữ liệu giống nhau từng dòng. Thay một máy bằng máy trắng cùng địa chỉ: chạy lại role, 1 phút 45 giây là đủ ba máy.

Mặc định `pg_failover_ttl` là 30, nên thời gian đứt dài hơn vài giây so với bảng. Từ 20 trở lên; mạng chập chờn thì nên để cao hơn.

Mất hai máy cùng lúc: máy còn lại ngừng nhận ghi, bật lại một máy thì chạy tiếp sau vài giây, không mất dòng nào.

**Chưa thử:** `--harden` cho cụm và watchdog (cần kernel của máy thật), địa chỉ ảo qua switch thật, dữ liệu lớn.

## Khi có chuyện

`patronictl` cần `-c /etc/patroni/config.yml`, chạy bằng root ở máy nào cũng được.

| Muốn | Làm |
|---|---|
| Xem cụm | `patronictl list`. Đúng là một `Leader` và hai `Quorum Standby`, `streaming` |
| Bảo trì máy chính | `patronictl switchover`, rồi tắt máy đó |
| Thay máy đã mất | Máy trắng, **cùng địa chỉ**, chạy lại role với cả ba máy. Role tự bỏ tên cũ khỏi etcd |
| Bản sao không theo kịp | `journalctl -u patroni` ở đó. Không tự khỏi thì chạy `ground-pg-rejoin --yes` ở máy đó |
| Đổi cấu hình | Đổi biến, chạy lại. Tham số cần khởi động lại thì role báo, và `patronictl restart pg-main --pending` lúc vắng |
| Mất hai máy | Máy còn lại không nhận ghi nữa, vì không biết hai máy kia chết hay chỉ mất mạng. Đưa lại một máy, hoặc [phục hồi](backup.md#phục-hồi) |

`pg_synchronous_mode: quorum` là lý do không mất dòng nào: `COMMIT` chỉ xong khi thêm một máy đã ghi. Khi hai bản sao cùng mất, Patroni cho máy chính ghi một mình trong lúc còn giữ được quyền.

[`watch`](https://github.com/metap-org/watch) có cảnh báo cho cụm này: đặt `pg_monitor_from` là các node của Kubernetes để mở cổng 8008 và 2381 cho chúng.
