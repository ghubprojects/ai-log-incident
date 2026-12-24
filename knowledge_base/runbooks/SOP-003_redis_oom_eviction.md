# [SOP-003] Quy trình Xử lý Sự cố: Cạn kiệt Bộ nhớ Đệm Redis (`redis-cache`)

- **Mã quy trình (`runbook_id`):** `SOP-003`
- **Nhóm lỗi kỹ thuật (`error_category`):** `RESOURCE_SATURATION`
- **Dịch vụ lỗi gốc thường gặp (`root_cause_service`):** `redis-cache`

---

## 1. Triệu chứng Nhận diện trên Nhật ký Hệ thống
- **`redis-cache` (Dịch vụ gây lỗi gốc):** `OOM command not allowed when used memory > maxmemory` kèm chỉ số `evicted_keys` tăng đột biến.
- **`auth-service` (Ảnh hưởng trực tiếp):** `RedisTimeoutError: session cache read failed after 1500ms`.
- **`query-service` (Ảnh hưởng trực tiếp):** `CacheFallbackWarning: redis-cache unavailable, falling back to core-database`.
- **`api-gateway` (Ảnh hưởng dây chuyền tầng biên):** Tăng cảnh báo `SlowUpstreamWarning: elevated response latency upstream=query-service`.

## 2. Nguyên nhân Thường gặp
1. Lưu trữ khóa phiên truy cập hoặc dữ liệu tra cứu không đặt thời gian hết hạn (TTL) khiến bộ nhớ chạm ngưỡng `maxmemory`.
2. Đột biến lưu lượng truy vấn đồng thời (Cache Stampede) làm sinh nhiều khóa tạm cùng lúc.
3. Cấu hình giới hạn bộ nhớ `maxmemory` của container Redis thấp hơn nhu cầu thực tế trong giờ cao điểm.

## 3. Các bước Kiểm tra và Khắc phục Chuẩn (SOP)
1. **Bước 1 – Kiểm tra mức tiêu thụ bộ nhớ và tỷ lệ loại bỏ khóa trên Redis nội bộ:**
   ```bash
   redis-cli INFO memory
   redis-cli INFO stats | grep evicted_keys
   ```
2. **Bước 2 – Rà soát các nhóm khóa chiếm dung lượng lớn không có TTL:**
   ```bash
   redis-cli --bigkeys
   ```
3. **Bước 3 – Giải phóng bộ nhớ và điều chỉnh chính sách loại bỏ khóa:**
   - Bảo đảm bật chính sách `allkeys-lru` hoặc `volatile-lru`, bổ sung TTL cho các khóa phiên hết hạn và nâng ngưỡng `maxmemory` trong cấu hình vận hành nếu phần cứng cho phép.
