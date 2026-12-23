# [SOP-002] Quy trình Xử lý Sự cố: Lỗi Kho Chứng thư số và Khóa Xác thực (`auth-service`)

- **Mã quy trình (`runbook_id`):** `SOP-002`
- **Nhóm lỗi kỹ thuật (`error_category`):** `AUTH_FAILURE`
- **Dịch vụ lỗi gốc thường gặp (`root_cause_service`):** `auth-service`

---

## 1. Triệu chứng Nhận diện trên Nhật ký Hệ thống
- **`auth-service` (Dịch vụ gây lỗi gốc):** `SignatureVerificationError: certificate keystore expired or unreadable`.
- **`api-gateway` (Dịch vụ bị ảnh hưởng dây chuyền):** Tăng đột biến cảnh báo `HTTP 502 Bad Gateway upstream=auth-service verify_failed`.

## 2. Nguyên nhân Thường gặp
1. Chứng thư số nội bộ hoặc tệp kho khóa (Keystore) hết hạn hiệu lực nhưng chưa được xoay vòng (Key rotation).
2. Sai quyền đọc tệp khóa bí mật của tài khoản dịch vụ sau khi cập nhật cấu hình bảo mật máy chủ.

## 3. Các bước Kiểm tra và Khắc phục Chuẩn (SOP)
1. **Bước 1 – Kiểm tra thời hạn hiệu lực và quyền truy cập tệp chứng thư số trên máy chủ `auth-service`:**
   - Đối chiếu ngày hết hạn chứng thư (`notAfter`) và quyền đọc của user vận hành dịch vụ.
2. **Bước 2 – Nạp lại kho chứng thư dự phòng hợp lệ:**
   - Cập nhật tệp chứng thư mới theo quy trình quản lý khóa nội bộ và kích hoạt nạp nóng (Hot-reload) cấu hình `auth-service`.
3. **Bước 3 – Xác nhận thông suốt từ tầng cổng giao tiếp (`api-gateway`):**
   - Theo dõi tỷ lệ lỗi `HTTP 502` giảm về `0%` trong cửa sổ giám sát 5 phút tiếp theo.
