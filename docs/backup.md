# Sao lưu

| Kho | Sao lưu | Mất hết máy thì mất |
|---|---|---|
| [PostgreSQL](#postgresql) | Liên tục và mỗi đêm, vào S3 | Tối đa 5 phút |
| [ClickHouse](#clickhouse) | Mỗi đêm, vào S3 | Tối đa một ngày |
| RabbitMQ | **Không.** Tin nhắn đi qua trong vài giây, bản chụp nào cũng đã cũ. Hàng đợi do ứng dụng tự khai lại | Những tin chưa ai đọc. Ứng dụng dùng outbox của metap thì gửi lại được từ PostgreSQL |
| Kubernetes (etcd) | [Mỗi 6 giờ, vào S3](ha-rke2.md#chép-etcd-ra-s3) | Tối đa 6 giờ thay đổi của Kubernetes, không phải của ứng dụng |
| Valkey | **Không.** Có ghi xuống đĩa và hai bản sao, nhưng chỉ dành cho thứ tính lại được | Hết |

Dev và staging không khai bucket thì không có sao lưu, không số đo, không cảnh báo.

## PostgreSQL

`svc_postgres` sao lưu bằng pgBackRest vào một S3, cho một máy hay cả cụm. Đường đi:

1. **WAL** gửi đi liên tục, chậm nhất sau 5 phút. Mất hết máy thì mất nhiều nhất chừng đó.
2. **Mỗi đêm** một bản: chủ nhật là bản đủ, ngày khác là phần thay đổi. Trong cụm chỉ máy chính làm.
3. **Mỗi 15 phút** mỗi máy hỏi S3 bản mới nhất là lúc nào, và WAL có tới không. Hỏi S3 chứ không tin lệnh sao lưu, nên bản bị xoá cũng thấy.
4. **Mỗi tuần**, nếu bật, một máy phục hồi bản mới nhất vào thư mục tạm, đọc hết mọi bảng rồi xoá. Bản sao lưu chưa phục hồi thử thì chưa chắc dùng được.

### Bật, và tắt ở dev, staging

```yaml
pg_backup_required: true             # production: quên khai thì role dừng
pg_backup_bucket: backups
pg_backup_endpoint: s3.example.com   # HTTPS; cổng khác thì s3.lan:8443, CA riêng thì pg_backup_ca
pg_backup_key: ...
pg_backup_secret: ...                # hai dòng này để trong kho bí mật, đừng đưa vào git
pg_backup_try: "Sun 04:00"           # thử phục hồi; cần đĩa trống bằng cả cơ sở dữ liệu
```

**Dev và staging:** để `pg_backup_bucket` rỗng, đó là mặc định. Không sao lưu, không số đo, nên cũng không có cảnh báo. Đang bật mà bỏ đi rồi chạy lại thì các việc theo giờ dừng và số đo cũ bị xoá; các bản trong S3 còn nguyên.

- **Lệnh cài dừng với lỗi khi không đọc được bucket**, sau khi PostgreSQL đã chạy. Bucket phải có sẵn: role không tạo.
- **S3 phải ở nơi khác**, không trên ba máy này. Tốt nhất bucket có khoá chống xoá (object lock) hoặc giữ phiên bản, vì khoá S3 nằm trên máy.
- **Bản sao lưu được mã hoá.** Khoá ở `~/.ground/secrets/<máy hoặc cụm>/postgres_backup` trên máy chạy lệnh. Mất khoá là mất mọi bản: giữ một bản ở nơi khác.
- `pg_backup_keep_full` (2) là số bản đủ giữ lại, tức quay về được khoảng hai tuần.
- **S3 chết lâu** thì PostgreSQL vẫn chạy nhưng WAL nằm lại trên đĩa. Đĩa đầy là PostgreSQL dừng, nên đừng bỏ qua `BackupLogFails`.

### Giám sát

node-exporter đọc `/var/lib/prometheus/node-exporter`, mặc định của gói Ubuntu; đổi bằng `pg_backup_measures`. [`watch`](https://github.com/metap-org/watch) có cảnh báo:

| Cảnh báo | Khi |
|---|---|
| `BackupOld` | Bản tốt mới nhất cũ hơn 26 giờ, hoặc chưa có bản nào |
| `BackupLogFails` | WAL không tới được S3 |
| `BackupNotSeen` | Không đọc được S3, hoặc việc kiểm không chạy nữa |
| `BackupNotTried` | Đã bật thử phục hồi mà 9 ngày chưa lần nào được |

Xem bằng tay: `runuser -u postgres -- pgbackrest --stanza=pg-main info`. Sao lưu ngay: `systemctl start ground-pg-backup`.

### Phục hồi

**Ghi đè dữ liệu đang có.** Thời điểm là lúc ngay trước chuyện hỏng, có múi giờ; `latest` là mới nhất có thể.

Một máy:

```bash
ground-pg-restore '2026-12-30 14:05:00+07' --yes
```

Cụm: dừng cả ba, phục hồi ở một máy, rồi cho hai máy kia chép lại.

```bash
systemctl stop patroni                                       # ở cả ba máy
ground-pg-restore '2026-12-30 14:05:00+07' --yes             # ở một máy; từ chối nếu Patroni còn chạy ở đâu đó
patronictl -c /etc/patroni/config.yml list                   # đợi máy này là Leader
ground-pg-rejoin --yes                                       # ở từng máy kia: bỏ dữ liệu của nó, chép lại từ máy chính
```

Rồi `systemctl start ground-pg-backup` để có một bản mới. Mất hết máy: cài lại bằng role với **cùng `~/.ground/secrets`** và cùng cấu hình sao lưu, rồi làm như trên với `latest`. Cụm trắng mới không ghi đè được kho cũ, nên `BackupLogFails` kêu cho tới khi phục hồi xong.

**Đã thử** ngày 30/12/2026, cơ sở dữ liệu 30 MB, SeaweedFS làm S3: xoá nhầm một bảng rồi quay về trước lúc xoá, một máy và cụm, đủ mọi dòng, 3 giây. Mất cả ba máy rồi dựng lại trên máy trắng: đủ mọi dòng của WAL đã gửi. S3 chết thì ghi vẫn chạy. **Chưa thử:** dữ liệu lớn, S3 của AWS.

## ClickHouse

Lệnh `BACKUP` của ClickHouse ghi thẳng vào S3, cho một máy hay cả cụm. Chủ nhật là bản đủ, ngày khác là phần thay đổi so với bản đủ. Trong cụm cả hai máy giữ dữ liệu đều có việc này, cách nhau hai giờ; máy sau thấy đã có bản mới thì thôi, nên một máy chết vẫn có sao lưu.

```yaml
clickhouse_backup_required: true
clickhouse_backup_bucket: backups
clickhouse_backup_endpoint: s3.example.com   # HTTPS; CA riêng thì clickhouse_backup_ca
clickhouse_backup_key: ...                   # đọc, ghi, liệt kê, và xoá riêng tệp .lock
clickhouse_backup_secret: ...
clickhouse_backup_try: "Sun 05:00"           # phục hồi thử; cần đĩa trống bằng cả dữ liệu
```

- **Role không xoá bản cũ,** nên đừng cho khoá S3 trên máy quyền xoá: kẻ chiếm được máy sẽ không xoá được sao lưu. ClickHouse chỉ cần xoá tệp `.lock` của chính bản đang làm, nếu không thì nó báo lỗi. Trên AWS là `s3:DeleteObject` chỉ cho `arn:aws:s3:::<bucket>/clickhouse/*/.lock`. Khoá ghi đè được tệp cũ, nên bật cả giữ phiên bản (versioning). Đặt luật vòng đời cho thư mục `clickhouse/` của bucket, ví dụ xoá sau 30 ngày. **Đừng dưới 15 ngày:** bản hằng đêm cần bản đủ của tuần đó.
- **Không mã hoá** bởi ClickHouse, khác với PostgreSQL. Bật mã hoá của bucket.
- Người dùng và cấu hình không nằm trong bản sao lưu: role dựng lại chúng.

Cảnh báo là `BackupOld`, `BackupNotSeen`, `BackupNotTried` như trên. Sao lưu ngay: `ground-ch-backup --now`.

### Phục hồi

Không ghi đè bao giờ: nơi đến phải chưa có bảng nào.

```bash
ground-ch-restore list                                # các bản đang có
ground-ch-restore latest app app_cu                   # vào chỗ khác, để so và chép lại phần cần
ground-ch-restore latest app                          # mất hết: chạy lại role trên máy trắng, rồi lệnh này ở một máy
```

**Đã thử** ngày 30/12/2026, SeaweedFS làm S3: bỏ cả ba máy, dựng máy trắng, phục hồi từ một bản phần thay đổi, hai máy có dữ liệu giống hệt trước đó. S3 chết thì ClickHouse vẫn chạy. S3 chặn mọi lệnh xoá trừ `.lock` thì vẫn sao lưu được. **Chưa thử:** dữ liệu lớn, S3 của AWS.
