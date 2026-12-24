# [GUIDE-002] Tham chiếu Kiến trúc Phụ thuộc Dịch vụ và Chỉ số Giám sát

- **Mã tài liệu (`guide_id`):** `GUIDE-002`

---

## 1. Danh mục 6 Dịch vụ và Đồ thị Phụ thuộc Hệ thống
- **Tầng biên (`edge`):** `api-gateway` (cổng tiếp nhận và điều phối yêu cầu tích hợp API), gọi đồng bộ (`sync_http`) tới `auth-service` và `query-service`.
- **Tầng ứng dụng (`application`):**
  - `auth-service` (xác thực chữ ký số và phiên truy cập), phụ thuộc `redis-cache` (`cache_tcp`).
  - `query-service` (xử lý truy vấn nghiệp vụ cốt lõi), phụ thuộc `redis-cache` (`cache_tcp`) và `core-database` (`db_pool`).
- **Tầng nền (`background`):** `sync-worker` (tiến trình đồng bộ dữ liệu theo lô), phụ thuộc `core-database` (`db_pool`).
- **Tầng hạ tầng (`infrastructure`):** `redis-cache` (bộ nhớ đệm phiên xác thực và tra cứu nhanh) và `core-database` (cơ sở dữ liệu quan hệ trung tâm).

## 2. Chỉ số Giám sát Trọng yếu và Ngưỡng Cảnh báo
- **`active_conn` & `wait_lock_ms`:** Theo dõi mức sử dụng connection pool và thời gian chờ khóa trên `core-database`; cảnh báo khi `wait_lock_ms > 3000ms` hoặc vùng kết nối tiệm cận 100%.
- **`evicted_keys` & `maxmemory`:** Theo dõi áp lực bộ nhớ và đẩy khóa trên `redis-cache`; cảnh báo khi `evicted_keys` tăng đột biến hoặc xuất hiện `OOM command not allowed`.
- **`cpu_pct` & `p95_latency_ms`:** Theo dõi mức bão hòa CPU (`cpu_pct > 90%`) và độ trễ phân vị 95 (`p95_latency_ms > 1000ms`) trên `query-service`, `auth-service` và `api-gateway`.
