# Cụm RabbitMQ, Valkey, ClickHouse

Khai ba địa chỉ thì role dựng cụm tự chuyển, khai một thì dựng một máy như trước. PostgreSQL ở [trang riêng](ha-postgres.md), chọn số máy ở [mô hình triển khai](models.md).

| | Máy 1 | Máy 2 | Máy 3 | Ai quyết định | Ghi xong nghĩa là |
|---|---|---|---|---|---|
| RabbitMQ | mọi hàng đợi | mọi hàng đợi | mọi hàng đợi | Quá nửa số máy, từng hàng đợi | Hai máy đã ghi, nếu ứng dụng đợi xác nhận |
| Valkey | máy chính | bản sao | bản sao | Ba Sentinel | **Máy chính đã nhận.** Bản sao nhận sau đó vài mili giây |
| ClickHouse | dữ liệu | dữ liệu | chỉ bỏ phiếu | Ba Keeper | Một máy đã ghi, bản kia chép ngay sau |

Ứng dụng nối vào địa chỉ ảo. keepalived đặt nó ở một máy đang làm việc được, với Valkey là ở máy chính.

## Cài

```bash
bin/ground rabbitmq   --host 10.0.1.21,10.0.1.22,10.0.1.23 --user me -e rabbit_vip=10.0.1.20     -e 'app_allow_from=["10.0.2.0/24"]' -e 'app_ssh_from=["10.0.9.5/32"]'
bin/ground valkey     --host 10.0.1.31,10.0.1.32,10.0.1.33 --user me -e valkey_vip=10.0.1.30     -e valkey_version=... -e valkey_sha256=... -e ...
bin/ground clickhouse --host 10.0.1.41,10.0.1.42,10.0.1.43 --user me -e clickhouse_vip=10.0.1.40 -e ...
```

- **Ba máy ở ba máy chủ vật lý khác nhau**, cùng một mạng có độ trễ thấp.
- **Địa chỉ ảo** cùng dải với ba máy, chưa ai dùng, và số cuối không trùng cụm keepalived khác trong mạng đó. Mạng của cloud thường không cho địa chỉ tự nhảy: để rỗng, và ứng dụng khai cả ba địa chỉ (Valkey thì hỏi Sentinel ở cổng 26379).
- **Hai ứng dụng chung một máy** thì khai trong một sản phẩm như [`example`](../example/profiles/large.yaml), dùng `hostfw`. Chạy `bin/ground` hai lần lên cùng máy cũng được: mỗi ứng dụng có một tệp luật ở `/etc/nftables.d`. Gỡ ứng dụng thì xoá tệp của nó rồi `systemctl reload nftables`.
- **Giữa ba máy không có TLS.** Mật khẩu có, nhưng dữ liệu đi trong mạng ở dạng đọc được. Để cụm trong một vùng mạng riêng.
- **Đang chạy một máy:** RabbitMQ và ClickHouse một máy không tự thành cụm được. Dựng cụm mới, chuyển dữ liệu, đổi địa chỉ của ứng dụng.

## Ứng dụng phải làm gì

- **Tự nối lại** khi kết nối đứt, và gửi lại việc chưa được trả lời. Việc đó có thể đã xong rồi, nên phải chịu được làm hai lần.
- **RabbitMQ:** đợi xác nhận của broker (publisher confirms) rồi mới coi là đã gửi. Hàng đợi khai không nói loại thì là `quorum`. Khai rõ `classic` thì chỉ có ở một máy và mất theo máy đó.
- **ClickHouse:** bảng phải là `ReplicatedMergeTree`, `ReplicatedSummingMergeTree`..., không cần ghi đường dẫn. `MergeTree` thường bị từ chối, vì nó chỉ có ở một máy mà không ai biết. Cơ sở dữ liệu trong `clickhouse_databases` được tạo sẵn; tạo bảng ở một máy là có ở cả hai.
- **Valkey:** đừng để thứ gì không được phép mất chỉ ở đây. Máy chính chết thì những gì vừa ghi vào có thể mất.

## Đã thử

Ngày 30/12/2026, container Ubuntu 24.04 có systemd trên một máy tính, RabbitMQ 4.4, Valkey 9.0, ClickHouse 26.8. Một chương trình ghi liên tục qua địa chỉ ảo và nhớ từng dòng đã được báo là xong, rồi đếm lại:

| Chuyện xảy ra | RabbitMQ | Valkey | ClickHouse |
|---|---|---|---|
| Máy đang giữ địa chỉ tắt đột ngột | 3,2 giây | 9,6 giây | 3,6 giây |
| Máy đó bị rút dây mạng | 15 giây | 10,5 giây | 4,3 giây |
| Đổi cấu hình, khởi động lại lần lượt | 4,1 giây | 2,3 giây | 5,8 giây |
| Hai máy tắt cùng lúc | không ghi được | không ghi được | đọc được, không ghi được |
| Bật lại cả hai | ghi được sau 4 giây | sau 33 giây | sau 11 giây |
| Dòng đã báo xong mà mất | 0 | 0 | 0 |
| Thay một máy bằng máy trắng | được | 45 giây | 1 phút 19 giây |

Số giây là khoảng dài nhất không ghi được. Chạy role lần hai không đổi gì.

- **Số 0 của Valkey là của các lần thử này, không phải lời hứa:** bản sao chép sau.
- **ClickHouse** có một lần một dòng chưa kịp sang máy kia; nó hiện lại khi máy cũ chạy lại. Máy cũ mất hẳn thì dòng đó mất.
- **RabbitMQ:** máy im lặng thì các máy kia đợi `net_ticktime` rồi mới bỏ nó. Role đặt 15 giây; mặc định của RabbitMQ là 60.

**Chưa thử:** máy và switch thật, dữ liệu lớn, ba ứng dụng cùng tải nặng.

## Khi có chuyện

| Muốn | RabbitMQ | Valkey | ClickHouse |
|---|---|---|---|
| Xem cụm | `rabbitmqctl cluster_status` | `ground-valkey-status` | `select * from system.replicas format Vertical` |
| Bảo trì một máy | `rabbitmq-queues check_if_node_is_quorum_critical` rồi dừng | Máy chính: xem dưới bảng. Bản sao: dừng luôn | Dừng luôn, một máy một lần |
| Thay máy đã mất | Máy trắng, **cùng địa chỉ**, chạy lại role với cả ba máy | như trên | như trên |
| Đổi cấu hình, nâng version nhỏ | Đổi biến, chạy lại: role làm từng máy, đợi máy trước vào lại rồi mới sang máy sau | như trên | như trên |
| Mất hai máy | Không ghi được tới khi một máy quay lại | Không ghi được (`valkey_min_replicas`) | Đọc được, không ghi được |

Cho máy chính của Valkey nhường chỗ: `valkey-cli -p 26379 -a <mật khẩu valkey_sentinel> sentinel failover cache-main coordinated`. **Đừng bỏ chữ `coordinated`:** không có nó thì máy cũ còn nhận ghi thêm vài giây rồi vứt đi. Lúc thử đã mất 552 dòng như vậy.

Sao lưu: [ClickHouse có, RabbitMQ và Valkey không](backup.md). [`watch`](https://github.com/metap-org/watch) có số đo và cảnh báo: đặt `rabbit_monitor_from`, `valkey_monitor_from`, `clickhouse_monitor_from` là các node của Kubernetes.
