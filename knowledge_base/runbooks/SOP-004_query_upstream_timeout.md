# [SOP-004] Quy trình Xử lý Sự cố: Nghẽn Nhóm Luồng Xử lý tại `query-service`

- **Mã quy trình (`runbook_id`):** `SOP-004`
- **Nhóm lỗi kỹ thuật (`error_category`):** `UPSTREAM_TIMEOUT`
- **Dịch vụ lỗi gốc thường gặp (`root_cause_service`):** `query-service`

---

## 1. Triệu chứng Nhận diện trên Nhật ký Hệ thống
- **`query-service` (Dịch vụ gây lỗi gốc):** `WorkerPoolStarvedError: query execution exceeded deadline 4500ms` kèm `cpu_pct` vượt ngưỡng `90%`.
- **`api-gateway` (Dịch vụ bị ảnh hưởng dây chuyền):** Tăng đột biến mã lỗi `HTTP 504 Gateway Timeout upstream=query-service`.
- Lưu ý phân biệt với `SOP-001`: trong sự cố này, `core-database` không ghi nhận lỗi đầy vùng kết nối (`remaining connection slots`).

## 2. Nguyên nhân Thường gặp
1. Yêu cầu truy vấn phức tạp hoặc xử lý tuần tự tệp dữ liệu lớn chiếm dụng toàn bộ luồng thực thi (Worker Threads) của `query-service`.
2. Tắc nghẽn vòng lặp sự kiện (Event Loop Blocking) hoặc rò rỉ tài nguyên tính toán trong hàm xử lý nghiệp vụ.
3. Thiếu giới hạn tốc độ (Rate Limiting) hoặc thời gian chờ (Timeout) hợp lý ở tầng điều phối.

## 3. Các bước Kiểm tra và Khắc phục Chuẩn (SOP)
1. **Bước 1 – Kiểm tra mức sử dụng CPU và trạng thái luồng của dịch vụ `query-service`:**
   - Theo dõi tiến trình tiêu tốn CPU cao bất thường và thu thập bản chụp ngăn xếp luồng (Thread Dump / Stack Trace) nội bộ.
2. **Bước 2 – Áp dụng giới hạn đồng thời và cô lập yêu cầu chậm:**
   - Kích hoạt ngắt mạch (Circuit Breaker) hoặc hạ ngưỡng timeout nội bộ để giải phóng luồng xử lý bị treo.
3. **Bước 3 – Khởi động lại có kiểm soát (Rolling Restart) nếu tiến trình bị kẹt tài nguyên:**
   - Lưu lại bản ghi nhật ký lỗi và mẫu sự cố phục vụ phân tích nguyên nhân gốc sau khắc phục.
