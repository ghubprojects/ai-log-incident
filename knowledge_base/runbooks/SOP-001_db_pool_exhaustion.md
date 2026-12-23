# [SOP-001] Quy trình Xử lý Sự cố: Cạn kiệt Vùng Kết nối Cơ sở Dữ liệu Trung tâm (`core-database`)

- **Mã quy trình (`runbook_id`):** `SOP-001`
- **Nhóm lỗi kỹ thuật (`error_category`):** `DB_POOL_EXHAUSTION`
- **Dịch vụ lỗi gốc thường gặp (`root_cause_service`):** `core-database`

---

## 1. Triệu chứng Nhận diện trên Nhật ký Hệ thống
- **`core-database` (Dịch vụ gây lỗi gốc):** `FATAL: remaining connection slots are reserved` hoặc thời gian chờ khóa (`wait_lock_ms`) tăng đột biến trên `3000ms`.
- **`query-service` / `sync-worker` (Dịch vụ bị ảnh hưởng trực tiếp):** `PoolTimeoutException: failed acquiring DB connection` hoặc `connection pool exhausted`.
- **`api-gateway` (Ảnh hưởng dây chuyền tầng biên):** Tăng đột biến mã lỗi `HTTP 504 Gateway Timeout` khi gọi tới `query-service`.

## 2. Nguyên nhân Thường gặp
1. Xuất hiện giao dịch giữ khóa bảng quá lâu (Long-running transaction / Lock contention) làm các phiên truy vấn sau bị dồn ứ.
2. Tiến trình đồng bộ theo lô (`sync-worker`) mở quá nhiều kết nối đồng thời nhưng không giải phóng kịp.
3. Truy vấn thiếu chỉ mục (Index) trên bảng dữ liệu lớn trong khung giờ cao điểm.

## 3. Các bước Kiểm tra và Khắc phục Chuẩn (SOP)
1. **Bước 1 – Kiểm tra các phiên đang chiếm giữ kết nối và khóa trên PostgreSQL:**
   ```sql
   SELECT pid, usename, application_name, state, wait_event_type,
          now() - query_start AS runtime, left(query, 120) AS query_sample
   FROM pg_stat_activity
   WHERE state != 'idle'
   ORDER BY runtime DESC;
   ```
2. **Bước 2 – Thu hồi phiên treo bất thường (nếu vượt ngưỡng timeout quy định):**
   ```sql
   SELECT pg_terminate_backend(<pid_treo>);
   ```
3. **Bước 3 – Giảm tải tiến trình nền (`sync-worker`):**
   - Giới hạn kích thước vùng kết nối (Connection Pool) của `sync-worker` thấp hơn `query-service` để ưu tiên luồng truy vấn nghiệp vụ trực tuyến.
