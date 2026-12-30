# Mô hình triển khai

Bốn cỡ, chọn theo câu hỏi: **một máy chết thì chịu ngừng được bao lâu?** Đừng dựng cỡ lớn hơn mức cần, vì cụm nhiều máy cũng nhiều thứ phải trông hơn.

| | Dev | Staging | Production nhỏ | Production HA |
|---|---|---|---|---|
| Máy | Máy của lập trình viên | 1 | 1 cho ứng dụng, 1 cho kho dữ liệu | Từ 3, xem dưới |
| Kubernetes | Không, Docker Compose | Một node | Một node | [3 server](ha-rke2.md) |
| Kho dữ liệu | Một bản | Một bản | Một bản | [PostgreSQL](ha-postgres.md), [RabbitMQ, Valkey, ClickHouse](ha-data.md) tự chuyển |
| Một máy chết | Dừng | Dừng | **Dừng tới khi dựng lại từ bản sao lưu**, mất tối đa 5 phút dữ liệu PostgreSQL, và một ngày của ClickHouse | Đứt vài giây tới khoảng nửa phút rồi tự chạy tiếp |
| [Sao lưu ra S3 ở nơi khác](backup.md) | Không | Tuỳ, mặc định tắt | **Bắt buộc** | **Bắt buộc**: cụm không cứu được khi ai đó xoá nhầm |
| [Giám sát](https://github.com/metap-org/watch) | Không | `cluster/`, cảnh báo vào [mockhub](https://github.com/tuannm99/mockhub) | `cluster/`, và `outside/` ở một nơi khác | `three-nodes/`, và `outside/` ở một nơi khác |
| Mail, SMS | mockhub | mockhub | thật | thật |

Bắt đầu một sản phẩm thật bằng **production nhỏ có sao lưu**. Lên HA khi ngừng vài giờ tốn hơn tiền thêm máy và công trông nó.

## Production HA

```mermaid
flowchart TB
  U["Người dùng"] --> LB["Địa chỉ ảo hoặc load balancer"]
  LB --> K1 & K2 & K3
  subgraph H1["Máy chủ vật lý 1"]
    K1["RKE2 server<br/>ứng dụng, giám sát"]
    D1["PostgreSQL, máy chính<br/>RabbitMQ, Valkey, ClickHouse"]
  end
  subgraph H2["Máy chủ vật lý 2"]
    K2["RKE2 server<br/>ứng dụng, giám sát"]
    D2["PostgreSQL, bản sao<br/>RabbitMQ, Valkey, ClickHouse"]
  end
  subgraph H3["Máy chủ vật lý 3"]
    K3["RKE2 server<br/>ứng dụng, giám sát"]
    D3["PostgreSQL, bản sao<br/>RabbitMQ, Valkey, Keeper"]
  end
  K1 & K2 & K3 --> V["Địa chỉ ảo của từng kho"]
  V --> D1
  D1 <--> D2 <--> D3
  D1 -->|"sao lưu"| S3[("S3 ở nơi khác")]
  O["outside: nhìn từ ngoài vào"] --> LB
```

**Luôn là ba nơi, không phải hai.** Mọi cụm ở đây cần quá nửa số máy đồng ý. Hai máy thì mất một là không máy nào dám quyết, nên hai máy không hơn gì một máy.

| Cách chia | Số máy | Khi nào |
|---|---|---|
| **Gọn:** kho dữ liệu chạy trong Kubernetes bằng operator | 3 | Ít người vận hành, và đã quen Kubernetes. Podzone đi đường này, với CloudNativePG và Strimzi |
| **Tách:** RKE2 trên 3 máy, kho dữ liệu trên máy riêng do `ground` dựng | 3 máy chủ chạy máy ảo, hoặc 6 máy trở lên | Dữ liệu lớn, cần đĩa riêng, hoặc nhiều sản phẩm dùng chung kho. [`example/profiles/large.yaml`](../example/profiles/large.yaml) là danh sách máy của cách này |

Chạy máy ảo thì ba máy của cùng một cụm phải nằm ở ba máy chủ vật lý khác nhau.

### Cỡ máy để bắt đầu

**Đây là điểm bắt đầu, không phải số đã đo.** Xem giám sát vài tuần rồi chỉnh.

| Máy | CPU | RAM | Đĩa |
|---|---|---|---|
| RKE2, cách gọn (có cả kho) | 8 | 32 GB | 200 GB NVMe |
| RKE2, cách tách | 4 | 16 GB | 100 GB SSD |
| PostgreSQL | 4 | 16 GB | NVMe, 3 lần dữ liệu, WAL ở đĩa riêng |
| RabbitMQ và Valkey chung máy | 2 | 8 GB | 50 GB SSD |
| ClickHouse | 4 | 16 GB | 2 lần dữ liệu |
| ClickHouse, máy chỉ bỏ phiếu | 2 | 4 GB | 20 GB SSD |

Mỗi máy phải còn chỗ cho phần việc của một máy chết. Đã gặp: ba node 4 CPU mà đã giữ chỗ 90% thì một node chết là pod không có chỗ chạy.

## Cái gì chết thì sao

Số đã đo, trên container ở một máy tính. Mạng và đĩa thật sẽ khác.

| Chết | Người dùng thấy | Tự khỏi |
|---|---|---|
| Máy chính PostgreSQL | Không ghi được 19 giây | Có |
| Máy giữ RabbitMQ | Gửi tin đứng 3 giây; rút dây mạng thì 15 giây | Có |
| Máy chính Valkey | Đứng 10 giây, có thể mất những gì vừa ghi | Có |
| Máy giữ ClickHouse | Không ghi được 4 giây | Có |
| Một node Kubernetes | Cách gọn, máy chính PostgreSQL ở node đó: 81 giây không đặt hàng được. Kubernetes cần 50 giây trong đó để nhận ra node đã chết | Có |
| Cách tách: máy giữ **cả** PostgreSQL chính và Valkey chính | 20 giây không đặt hàng được, cửa hàng vẫn mở | Có |
| Cách tách: một node Kubernetes | Không gì đáng kể: đơn cách nhau 2 giây như thường | Có |
| Cách tách: máy chính PostgreSQL **và** một node cùng lúc | 23 đến 26 giây không đặt hàng được | Có |
| Server giữ địa chỉ của API Kubernetes | Người dùng: không gì. `kubectl` đứng 11 giây | Có |
| Hai trong ba máy của một cụm | Cụm đó ngừng nhận ghi | Khi một máy quay lại |
| Cả nơi đặt máy | Dừng hết | Không: dựng máy mới, [phục hồi](backup.md) từ S3 |

Ba dòng "cách tách" đo ngày 30/12/2026 với podzone: ba node k3s, ba máy dữ liệu do `ground` dựng, giám sát và sao lưu ghi vào một S3 ngoài. Khách đặt hàng và trả tiền suốt lúc máy bị tắt. **Không đơn đã trả tiền nào bị mất.** Lần đầu, ca chết cùng lúc là 34 đến 48 giây và cửa hàng cũng khựng tới 11 giây; đã sửa:

- **Kubernetes nhận ra node chết sau 20 giây thay vì 40** (`rke2_node_gone_after`). Trong lúc chưa biết, nó vẫn gửi người dùng, và cả câu hỏi DNS, vào chỗ chết.
- **Các bản của một chương trình phải nằm trên các node khác nhau.** Việc này là của sản phẩm: `topologySpreadConstraints` theo cả node lẫn zone bị bỏ qua hoàn toàn khi node không có nhãn zone, như máy tự dựng. podzone đã đổi sang `podAntiAffinity`.
- **Node quay lại thì pod không tự chia lại.** `kubectl rollout restart` các chương trình có nhiều bản.

Mất cả nơi đặt máy thì cần đúng ba thứ ở nơi khác: S3 có bản sao lưu, `~/.ground/secrets` (có khoá mã hoá), và git. **Thử phục hồi một lần trước khi có khách thật.**

## Thứ tự dựng

1. Máy, mạng, DNS. Điền `zones.yaml`, `flows.yaml`, `profiles/` như [`example`](network.md).
2. `site.yml`: chuẩn nền, tường lửa, kho dữ liệu, RKE2.
3. Bật sao lưu, phục hồi thử.
4. `watch`, và thử cho một cảnh báo kêu.
5. Sản phẩm.
6. Tắt từng máy một khi chưa có khách, xem có đúng như bảng trên không.

## Còn thiếu

- Mô hình HA **chưa chạy trọn trên máy thật** lần nào. Cả hai cách đã chạy trọn với podzone, nhưng trong container trên một máy tính, với k3s thay cho RKE2. Phần `rke2_node_gone_after` cũng mới thử ở k3s.
- Chưa có mô hình hai trung tâm dữ liệu.
