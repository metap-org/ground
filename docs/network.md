# Mạng: vùng, luồng và tường lửa

Sản phẩm viết ba loại tệp trong một thư mục của mình, công cụ sinh ra luật nftables và inventory Ansible. [`example/`](../example) là một thư mục đủ.

```bash
python3 tools/gen_nft.py --dir example check small                                  # có vi phạm điều cấm không
python3 tools/gen_nft.py --dir example gen small -o example/generated/small         # ruleset.nft (router), hosts/<máy>.nft
python3 tools/gen_inventory.py --dir example inventory small -o example/generated/small/inventory
python3 tools/gen_nft.py --dir example probes small                                 # "F02 reach cp-1 10.20.20.11 5432": để thử mạng thật
```

Lần cài đầu, khi chưa có proxy và mirror, thêm `--bootstrap` để các vùng ra được Internet. Cài xong thì sinh lại không có nó.

## `zones.yaml`

| Khoá | Nghĩa |
|---|---|
| `zones.<tên>.cidr` | Dải địa chỉ của vùng |
| `zones.<tên>.outside` | `true`: vùng của khách, không được mở đường ra khi `--bootstrap` |
| `uplink.cidr` | Mạng của router ra Internet. Card mạng ở đó phải tên là `uplink` |

## `profiles/<tên>.yaml`

Danh sách máy: `name`, `zones`, `host` (số cuối của địa chỉ trong từng vùng), `roles`. Thêm `disks` thì role `disks` tạo và gắn, thêm `vars` thì thành host_vars.
Máy có vai trò `firewall` là router. Máy có vai trò `bastion` được SSH vào router. Mỗi vai trò thành một nhóm `role_<vai trò>` trong inventory.

`vips`: địa chỉ ảo của một vai trò, ví dụ `{ role: postgres, zone: data, host: 10 }`. Luồng nào tới vai trò đó cũng được tới địa chỉ này, và inventory có `ground_vip_postgres`.

## `flows.yaml`

Không viết ở đây thì bị chặn.

| Khoá | Nghĩa |
|---|---|
| `flows[].src`, `dst` | `zone:app`, `zones:[a,b]`, `role:postgres`, `all-vms`, `all-vms-except:[a]` (trừ vùng), `uplink` |
| `flows[].enforce` | `host`: hai máy cùng vùng, không qua router, nên chỉ tường lửa của từng máy chặn được |
| `flows[].proto` | `tcp`, `udp`, hoặc `vrrp`: các máy cùng giữ một địa chỉ ảo nói với nhau, `ports: []` |
| `flows[].profiles` | Chỉ có ở các profile này |
| `flows[].covers` | Các dòng của tài liệu mà luật này thay cho; mặc định là `id` |
| `flows[].lab_only` | Không thử bằng `probes` |
| `host_interfaces` | Giao diện được vào hết theo vai trò, ví dụ mạng pod |
| `egress_locked`, `egress_open` | Vai trò chỉ được khởi tạo kết nối theo ma trận, và ngoại lệ |
| `forbidden`, `intra_forbidden` | Điều cấm. `check` dừng khi một luồng vi phạm, `except` cho ngoại lệ |
| `matrix_doc` | `{file, pattern}`: tài liệu cũng có ma trận thì `check` so hai chiều. `pattern` là biểu thức chính quy lấy mã của mỗi dòng |

Tường lửa của máy chỉ thay bảng `inet host` của nó, nên không xoá luật của kube-proxy hay CNI. Router thì thay toàn bộ.
