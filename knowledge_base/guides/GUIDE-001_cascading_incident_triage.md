# [GUIDE-001] Hướng dẫn Khoanh vùng và Xử lý Sự cố Lan truyền Đa Dịch vụ

- **Mã tài liệu (`guide_id`):** `GUIDE-001`

---

## 1. Nguyên tắc Phân biệt Dịch vụ Lỗi gốc và Triệu chứng Dây chuyền
1. **Ưu tiên kiểm tra tầng hạ tầng trước tầng biên:** Trong kiến trúc nhiều lớp, khi `core-database` hoặc `redis-cache` gặp sự cố (`DB_POOL_EXHAUSTION`, `RESOURCE_SATURATION`), các dịch vụ gọi trực tiếp (`query-service`, `sync-worker`, `auth-service`) và cổng biên (`api-gateway`) sẽ đồng loạt phát sinh lỗi `HTTP 502` / `HTTP 504`. Cần xử lý từ gốc hạ tầng thay vì chỉ khởi động lại `api-gateway`.
2. **Đối chiếu trình tự thời gian phát sinh bất thường (`first_error_at`):** Dịch vụ bùng phát lỗi sớm nhất theo dấu vết `trace_id` và cửa sổ thời gian tương quan thường là nguồn phát sinh sự cố lan truyền (Blast Radius).

## 2. Trình tự Ưu tiên Ứng phó theo Mức độ Sự cố
1. **Mức `CRITICAL`:** Cô lập ngay luồng gây nghẽn (giảm tải tiến trình nền `sync-worker`, ngắt truy vấn treo), kiểm tra kết nối lõi dữ liệu và đối chiếu quy trình `SOP-001` đến `SOP-005` tương ứng.
2. **Mức `HIGH` / `MEDIUM`:** Theo dõi tỷ lệ lỗi theo cửa sổ trượt 5 phút, thu thập mẫu nhật ký chuẩn hóa (`template_id`) và chuẩn bị phương án khởi động lại luân phiên có kiểm soát.

## 3. Kỷ luật An toàn Bảo mật Dữ liệu Nhật ký
- Toàn bộ nội dung nhật ký trước khi lưu trữ tập trung, phân tích ML hoặc đưa vào ngữ cảnh LLM đều phải được che mờ tự động: số định danh cá nhân 12 chữ số (`<MASKED_ID_12>`), JWT/Bearer token (`<MASKED_JWT>`, `<MASKED_TOKEN>`), `Authorization: Basic` (`<MASKED_BASIC_AUTH>`) và mật khẩu/khóa bí mật (`<MASKED_SECRET>`).
- Tuyệt đối không đưa dữ liệu thô chưa làm sạch hoặc thông tin xác thực thực tế vào prompt tư vấn hay tài liệu báo cáo.
