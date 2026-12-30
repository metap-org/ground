# RKE2 ba server

Ba server giữ etcd cùng nhau, nên một máy chết thì Kubernetes vẫn chạy. Một địa chỉ ảo đứng trước API, để `kubectl` và node mới không phụ thuộc vào server nào.

```mermaid
flowchart LR
  A["kubectl, node mới, agent"] -->|"địa chỉ ảo :6443, :9345"| S1
  subgraph S1["Server 1"]
    E1["API, etcd"]
  end
  subgraph S2["Server 2"]
    E2["API, etcd"]
  end
  subgraph S3["Server 3"]
    E3["API, etcd"]
  end
  E1 <--> E2 <--> E3
  E1 & E2 & E3 -->|"mỗi 6 giờ"| B[("S3 ở nơi khác")]
```

## Cài

```bash
bin/ground rke2-node --host 10.0.1.11,10.0.1.12,10.0.1.13 --user me \
    -e rke2_version=... -e rke2_sha256=... -e rke2_vip=10.0.1.10 \
    -e 'app_allow_from=["10.0.1.0/24"]' -e 'app_ssh_from=["10.0.9.5/32"]'
# Thêm node chỉ chạy ứng dụng, từ cùng máy điều khiển:
bin/ground rke2-node --host 10.0.1.21 --user me -e rke2_version=... -e rke2_sha256=... \
    -e rke2_role=agent -e rke2_api_endpoint=https://10.0.1.10:9345 -e ...
```

Trong một sản phẩm thì khai `vips` với vai trò `k8s-cp`, như [`example`](../example/profiles/large.yaml).

- **Token** tự sinh, ở `~/.ground/secrets/k8s-main/rke2_token` trên máy chạy lệnh. **Giữ một bản ở nơi khác:** không có nó thì không đọc được bản sao etcd nào.
- **`kubectl` từ máy khác:** lấy `/etc/rancher/rke2/rke2.yaml` ở một server, đổi `127.0.0.1` thành địa chỉ ảo. Tệp này là quyền quản trị cả cụm.
- **Người dùng không đi vào đây.** Địa chỉ của trang web là việc của load balancer hoặc MetalLB, xem tài liệu của sản phẩm.
- **Một node im 20 giây thì Kubernetes thôi gửi người dùng tới đó** (`rke2_node_gone_after`), mặc định của Kubernetes là khoảng 40. Chỉ đặt cao hơn khi mạng giữa các máy hay chập chờn.
- Mạng của cloud thường không cho địa chỉ tự nhảy. Để `rke2_vip` rỗng, và đặt load balancer của họ trước ba server ở cổng 6443 và 9345, rồi khai nó ở `rke2_api_endpoint`.
- Cụm đang chạy mà thêm `rke2_vip`: khai rồi chạy lại, role khởi động lại từng server một.

## Chép etcd ra S3

etcd giữ mọi thứ Kubernetes biết, kể cả secret. Bản trên đĩa của từng server có sẵn, nhưng mất theo máy.

```yaml
rke2_etcd_s3_required: true          # production: quên khai thì role dừng
rke2_etcd_s3_bucket: backups
rke2_etcd_s3_endpoint: s3.example.com   # HTTPS; CA riêng thì rke2_etcd_s3_ca
rke2_etcd_s3_key: ...
rke2_etcd_s3_secret: ...
```

Mặc định 6 giờ một bản, giữ 28 bản. Dev và staging để bucket rỗng. Bản sao **không có dữ liệu trong volume**: kho dữ liệu có [sao lưu riêng](backup.md). [`watch`](https://github.com/metap-org/watch) báo `EtcdCopyOld` khi bản mới nhất quá cũ; đặt `rke2_expose_metrics: true` để nó đọc được số đo.

Chép ngay: `rke2 etcd-snapshot save`. Xem: `kubectl get etcdsnapshotfiles`.

## Khi có chuyện

| Chuyện | Làm |
|---|---|
| Một server mất hẳn | Máy trắng, **cùng tên và địa chỉ**, chạy lại lệnh cài với cả ba máy. Role bỏ tên cũ khỏi cụm rồi cho máy mới vào, kể cả khi đó là server đầu tiên |
| Một agent mất hẳn | `kubectl delete node <tên>`, rồi cài lại. Không xoá thì cụm từ chối máy mới cùng tên |
| Mất hai server | API không trả lời, pod đang chạy vẫn chạy. Bật lại một máy, hoặc phục hồi như dưới |
| Đổi cấu hình | Đổi biến, chạy lại. Role làm từng server, đợi máy đó sẵn sàng rồi mới sang máy sau |
| Nâng version | [Chưa tự động](upgrade.md) |

**Phục hồi từ S3**, khi mất quá nửa số server. Cần cùng `~/.ground/secrets`, và máy trắng cùng tên, cùng địa chỉ:

```bash
bin/ground rke2-node --host 10.0.1.11 ...           # chỉ một server, cùng các biến như lúc cài
# Trên server đó:
rke2 etcd-snapshot list                             # tên các bản trong S3
systemctl stop rke2-server
rke2 server --cluster-reset --cluster-reset-restore-path=<tên bản>
systemctl start rke2-server                         # hơn một phút
# Rồi cho hai server kia vào:
bin/ground rke2-node --host 10.0.1.11,10.0.1.12,10.0.1.13 ...
```

Còn một server sống thì bỏ dòng đầu, làm trên server đó. Hai server kia mà vẫn còn dữ liệu cũ thì `systemctl stop rke2-server` và `rm -rf /var/lib/rancher/rke2/server/db` ở từng máy trước khi chạy dòng cuối.

## Đã thử

Ngày 30/12/2026, RKE2 1.35, ba container Ubuntu 24.04 có systemd trên một máy tính. Một chương trình tạo ConfigMap liên tục qua địa chỉ ảo và nhớ từng cái đã được trả lời là xong:

| Chuyện xảy ra | API không trả lời | Mất |
|---|---|---|
| Server giữ địa chỉ tắt đột ngột | 10,8 giây | 0 |
| Server đó bị rút dây mạng | 3,2 giây | 0 |
| Đổi cấu hình, khởi động lại lần lượt cả ba | 0,2 giây | 0 |
| Cả ba tắt rồi bật lại | 37 giây kể từ lúc bật | |
| Thay **server đầu tiên** bằng máy trắng | không đo | 0 |
| Mất cả ba máy, dựng lại từ S3 | | mọi thứ có trong bản sao, kể cả secret |

Thay một server mất khoảng một phút, thêm gần một phút đợi Kubernetes nhận ra máy cũ đã chết.

Một agent vào qua địa chỉ ảo cũng được. **Chưa thử:** máy, mạng và switch thật, `--harden` cho cụm, `rke2_pod_encryption`, phục hồi khi còn một server sống.
