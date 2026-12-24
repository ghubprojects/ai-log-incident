# KỊCH BẢN TRÌNH DIỄN VÀ BÁO CÁO NGHIỆM THU TRƯỚC HỘI ĐỒNG

**Đề tài:** Ứng dụng AI trong phân tích log và hỗ trợ xử lý sự cố hệ thống  
**Đơn vị thực hiện:** Tổ Kỹ thuật – Trung tâm Dữ liệu quốc gia về dân cư (C06)  
**Thời lượng trình diễn dự kiến:** 12 – 15 phút

---

## 1. Danh mục Kiểm tra Trước Buổi Trình diễn (5 phút trước giờ G)

1. Khởi động hạ tầng nội bộ (`docker compose up -d` hoặc khởi chạy PostgreSQL/Redis + `uvicorn app.main:app --app-dir backend --port 8000`) và đảm bảo **không cần kết nối Internet** trên máy trình diễn.
2. Mở trình duyệt truy cập `http://localhost:8000` và xác nhận 4 nhãn trạng thái góc trên bên phải đều sáng rõ:
   - `API: 100% Offline (6 dịch vụ)`
   - `PostgreSQL: Sẵn sàng`
   - `Redis: Sẵn sàng`
   - `AI Advisor: Local GGUF (...)` hoặc `AI Advisor: RAG Fallback (7 tài liệu)`
3. Mở sẵn thêm 1 cửa sổ terminal ở thư mục gốc dự án để chạy nhanh lệnh `pytest` / `evaluate_phase3.py` nếu Hội đồng yêu cầu xem kiểm chứng trực tiếp.

---

## 2. Kịch bản Trình diễn Trực tiếp (04 Phân đoạn – ~12 phút)

### Phân đoạn 1 (2 phút): Kỷ luật Bảo mật PII & Chuẩn hóa Nhật ký `Drain3`
- **Thao tác:** Chuyển sang Tab 3 (**Công cụ Kiểm thử Kỹ thuật**).
- **Kịch bản:**
  1. Trong ô **Thử nghiệm Che mờ Thông tin Nhạy cảm**, giữ nguyên hoặc nhập chuỗi chứa đồng thời số định danh 12 chữ số (`001200012345`), header `Authorization: Basic dXNlcjpwYXNz` và mật khẩu trong URI kết nối PostgreSQL (`postgresql://ailog_admin:Secret99@localhost:5432/db`) → bấm **Chạy Che mờ PII**.
  2. Chỉ ra kết quả trả về: toàn bộ thông tin nhạy cảm đã được thay thế bằng thẻ chuẩn (`<MASKED_ID_12>`, `<MASKED_BASIC_AUTH>`, `<MASKED_SECRET>`) trước khi ghi xuống CSDL hay đưa sang AI.
  3. Bấm **Phân tích Cấu trúc & Mẫu Log** và bấm lần 2 với chuỗi khác tham số động (`id` khác, `latency_ms` khác) → cho thấy `template_id` giữ nguyên và `template_occurrence_count` tăng lên `2` (thuật toán `Drain3` chạy cô lập trên RAM cho API preview).

### Phân đoạn 2 (4 phút): Mô phỏng Sự cố Dây chuyền & Khoanh vùng Lỗi gốc (`ML + RCA`)
- **Thao tác:** Quay lại Tab 1 (**Giám sát Sự cố & Khoanh vùng RCA**).
- **Kịch bản:**
  1. Chọn **`Kịch bản 1: Cạn kiệt Connection Pool (core-database)`** → bấm nút **`Bơm Lô Sự cố & Phân tích ngay`**.
  2. Giải thích trên giao diện:
     - **Sơ đồ SVG Phụ thuộc Dịch vụ:** nút `core-database` tự động tô đỏ (dịch vụ gây lỗi gốc), các dịch vụ `query-service`, `sync-worker`, `api-gateway` tô cam (ảnh hưởng dây chuyền), phân biệt rõ gốc lỗi hạ tầng với triệu chứng `HTTP 504` ở tầng biên.
     - **Bảng Điểm Bất thường & Quy trình Chuẩn:** hiển thị điểm bất thường từng dịch vụ và tự động ánh xạ quy trình **`SOP-001`** kèm câu lệnh kiểm tra `pg_stat_activity`.

### Phân đoạn 3 (3 phút): Trợ lý AI Nội bộ Tư vấn Khắc phục (`RAG + LLM Bất đồng bộ`)
- **Thao tác:** Cuộn xuống khu vực **Trợ lý AI Tư vấn Khắc phục (LLM + RAG Nội bộ)** ngay trong khung chi tiết sự cố vừa chọn.
- **Kịch bản:**
  1. Bấm nút **`Đề xuất hướng xử lý AI`** (nêu rõ API trả về `202 Accepted`, xử lý bất đồng bộ trên nền từ hồ sơ sự cố đã gom gọn, không chặn luồng ingest log thô).
  2. Khi kết quả hiển thị: chỉ ra 3 phần cấu trúc rõ ràng bằng tiếng Việt (**Tóm tắt sự cố**, **Phân tích nguyên nhân gốc & lan truyền**, **Các bước kiểm tra & khắc phục ưu tiên**) và các **thẻ trích dẫn nguồn `[SOP-001#sec-3]`** bên dưới để khẳng định AI chỉ bám sát kho tri thức nội bộ đã kiểm duyệt.
  3. Nhấn mạnh cơ chế **tự hạ cấp an toàn (`structured_fallback`)**: hệ thống luôn có lời khuyên có cấu trúc ngay cả khi chưa nạp file `.gguf` hoặc khi suy luận LLM vượt ngưỡng timeout.

### Phân đoạn 4 (3 phút): Quản lý Vòng đời Sự cố, Kịch bản thứ 5 & Luồng Log Tập trung
- **Thao tác:**
  1. Bấm **`Đang xử lý`** (`INVESTIGATING`) → **`Đã khắc phục`** (`RESOLVED`) trên ca sự cố vừa tạo, giải thích việc lưu vết và chống trùng lặp ca đang mở.
  2. Thử nhanh **`Kịch bản 5: Gián đoạn Kết nối Mạng (sync-worker)`** → bấm **`Bơm Lô Sự cố & Phân tích ngay`** để minh họa đủ 5 nhóm lỗi (`NETWORK_ERROR` → `SOP-005`).
  3. Chuyển sang Tab 2 (**Luồng Nhật ký & Mẫu Drain3**): chỉ ra toàn bộ nhật ký lưu trong PostgreSQL đều đã che mờ PII, kèm bảng mẫu chuẩn hóa `Drain3` và các KPI tổng quan.

---

## 3. Dự kiến Câu hỏi Phản biện và Điểm Trả lời Trọng tâm

1. **Hệ thống có thực sự chạy được khi ngắt hoàn toàn Internet (Air-gapped) không?**
   - *Trả lời:* Có. Toàn bộ JS/CSS/SVG của giao diện đặt tĩnh trong `frontend/static/`, không có một liên kết CDN ngoài nào (`test_api.py` kiểm tra tự động hằng ngày). Trọng số ML (`models/*.joblib`), kho SOP (`knowledge_base/`) và gói cài đặt đóng gói theo `scripts/build_offline_bundle.ps1` đều nằm 100% cục bộ.
2. **Tại sao không dùng thẳng LLM để đọc toàn bộ log thô mà phải qua ML cổ điển trước?**
   - *Trả lời:* Log hệ thống phát sinh hàng nghìn dòng mỗi phút; chạy LLM trực tiếp trên từng dòng log vừa quá tải CPU/RAM 16 GB, vừa dễ bỏ sót tương quan thời gian giữa nhiều dịch vụ. Lõi ML (`Drain3` + `Isolation Forest` + `LightGBM` + `NetworkX RCA`) lọc và gom hàng nghìn dòng thành 1 hồ sơ sự cố duy nhất trong vài chục mili-giây, sau đó LLM/RAG mới chạy bất đồng bộ trên hồ sơ gọn nhẹ đó.
3. **Làm sao kiểm soát hiện tượng LLM bịa đặt thông tin kỹ thuật ("hallucination") khi tư vấn xử lý sự cố?**
   - *Trả lời:* Hệ thống kết hợp 3 lớp kiểm soát: (1) đầu vào prompt chỉ chứa dữ liệu đã khoanh vùng từ ML/RCA và log đã làm sạch, (2) bộ truy hồi `KnowledgeRetriever` ép LLM chỉ trả lời theo các đoạn trích từ `knowledge_base/` kèm thẻ `[SOP-xxx#sec-y]`, và (3) nếu timeout hoặc gặp lỗi runtime sẽ tự động chuyển về `structured_fallback` trích xuất nguyên văn từ SOP chuẩn.
4. **Cấu hình máy phổ thông Core i5, RAM 16 GB không GPU có đáp ứng nổi cả PostgreSQL, Redis, ML và AI không?**
   - *Trả lời:* Có. Toàn bộ stack hạ tầng + backend được giới hạn tối đa ~2,2 GB RAM (`postgres: 512m`, `redis: 200m`, `backend: 1536m`), trọng số ML chỉ ~2,23 MB, và động cơ tư vấn hỗ trợ mô hình `.gguf` lượng tử hóa `Q4_K_M` cỡ nhỏ (`1.5B–3B`) hoặc fallback thuần RAG chỉ tốn vài MB RAM.
5. **Khi đưa vào hệ thống thật tại C06 thì tích hợp log bằng cách nào?**
   - *Trả lời:* Các máy chủ dịch vụ chỉ cần gửi bản sao nhật ký theo chế độ chỉ đọc thông qua log forwarder nhẹ (như `Fluent Bit`/`Vector`) đẩy theo lô vào `POST /api/v1/logs/ingest`; bước che mờ PII (`LogSanitizer`) sẽ chạy ngay ở đầu đường ống trước khi ghi xuống cơ sở dữ liệu.
