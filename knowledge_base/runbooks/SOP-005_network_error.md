# [SOP-005] Quy trình Xử lý Sự cố: Gián đoạn Kết nối Mạng Nội bộ giữa các Dịch vụ

- **Mã quy trình (`runbook_id`):** `SOP-005`
- **Nhóm lỗi kỹ thuật (`error_category`):** `NETWORK_ERROR`
- **Dịch vụ lỗi gốc thường gặp (`root_cause_service`):** `sync-worker`

---

## 1. Triệu chứng Nhận diện trên Nhật ký Hệ thống
- **`sync-worker` / `query-service` (Dịch vụ phát sinh lỗi kết nối):** Ghi nhận `ConnectionRefusedError`, `connection refused`, `connection reset`, `broken pipe` hoặc `socket timeout` khi kết nối tới `core-database` (`5432`) hoặc dịch vụ đích nội bộ.
- **Lỗi phân giải tên hoặc định tuyến mạng:** Xuất hiện thông điệp `dns lookup failed`, `network unreachable` hoặc `no route to host` trong nhật ký mức `ERROR`/`CRITICAL`.
- **`api-gateway` (Ảnh hưởng dây chuyền tầng biên):** Tăng tỷ lệ phản hồi lỗi kết nối upstream hoặc timeout do tầng ứng dụng không mở được kênh TCP nội bộ.

## 2. Nguyên nhân Thường gặp
1. Dịch vụ đích hoặc cổng lắng nghe nội bộ bị dừng đột ngột, khởi động lại ngoài lịch hoặc quá tải hàng đợi TCP (`listen backlog`).
2. Gián đoạn phân giải DNS nội bộ, thay đổi chính sách tường lửa (Firewall/NetworkPolicy) hoặc lỗi định tuyến giữa các phân vùng mạng (VLAN/Subnet).
3. Cạn kiệt cổng nguồn tạm thời (ephemeral ports) hoặc trạng thái `TIME_WAIT` tăng cao do không tái sử dụng kết nối (`connection keep-alive`).

## 3. Các bước Kiểm tra và Khắc phục Chuẩn (SOP)
1. **Bước 1 – Kiểm tra trạng thái dịch vụ đích, cổng lắng nghe và khả năng thông mạch nội bộ:**
   - Xác minh dịch vụ đích (`core-database`, `redis-cache`, `auth-service`, `query-service`) đang hoạt động ổn định và lắng nghe đúng cổng cấu hình.
   - Kiểm tra kết nối TCP và độ phân giải DNS nội bộ từ container/máy chủ chạy `sync-worker` hoặc `query-service`.
2. **Bước 2 – Rà soát chính sách tường lửa, bảng định tuyến và trạng thái socket:**
   - Kiểm tra lưu lượng bị chặn hoặc rớt gói trên firewall/VLAN nội bộ; rà soát số lượng socket ở trạng thái `TIME_WAIT` / `SYN_SENT`.
3. **Bước 3 – Khởi động lại có kiểm soát dịch vụ gặp lỗi DNS cache hoặc kẹt pool kết nối:**
   - Tái lập kênh kết nối và kích hoạt cơ chế thử lại có độ trễ tăng dần (Exponential Backoff) trước khi mở lại luồng đồng bộ theo lô.
