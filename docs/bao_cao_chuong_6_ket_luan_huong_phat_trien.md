# CHƯƠNG 6. KẾT LUẬN VÀ HƯỚNG PHÁT TRIỂN

**Đơn vị thực hiện:** Tổ Kỹ thuật – Trung tâm Dữ liệu quốc gia về dân cư (C06)  
**Tài liệu tham chiếu:** [Kế hoạch thực hiện 06 tháng](./ke_hoach_thuc_hien.md) | [Quy chuẩn kiến trúc](../GEMINI.md)

---

## 6.1. Tổng kết Kết quả Đạt được so với Mục tiêu Đề tài

Sau 06 tháng triển khai qua 03 giai đoạn theo đúng [Kế hoạch thực hiện đề tài](./ke_hoach_thuc_hien.md), đề tài *"Ứng dụng trí tuệ nhân tạo (AI) trong phân tích nhật ký hệ thống và hỗ trợ xử lý sự cố"* đã hoàn thiện đầy đủ cả 4 trụ cột kỹ thuật cốt lõi cùng phân hệ mở rộng LLM/RAG nội bộ:

1. **Phân hệ Thu thập, Làm sạch PII và Lưu trữ Tập trung (`backend/app/ingestion/`, `db/`, `cache/`):**
   - Hoàn thiện bộ lọc `LogSanitizer` tự động che mờ số định danh cá nhân 12 chữ số, JWT/Bearer token, Opaque Token, header `Authorization: Basic` và mật khẩu trong chuỗi kết nối URI trước khi lưu trữ hoặc đưa vào thuật toán AI.
   - Tích hợp `Drain3` tách mẫu nhật ký tự động theo luồng an toàn, lưu tập trung vào PostgreSQL (6 bảng quan hệ qua 3 phiên bản migration Alembic) kết hợp bộ đếm cửa sổ trượt theo phút trên Redis.
2. **Lõi Học máy và Tương quan Sự kiện (`backend/app/ml_engine/`):**
   - Cài đặt thuật toán phát hiện bất thường lai `HybridAnomalyDetector` (ngưỡng thống kê thích nghi + `Isolation Forest`), bộ phân loại 5 nhóm lỗi kỹ thuật `ErrorClassifier` (`LightGBM` + `TF-IDF` + tập luật fallback kèm xử lý đầu vào `UNKNOWN`), và bộ gom cụm tương quan `TemporalEventCorrelator` theo cửa sổ thời gian và `trace_id`.
3. **Cơ chế Khoanh vùng Lỗi gốc Đa tín hiệu và Quản lý Sự cố (`backend/app/rca_engine/`):**
   - Xây dựng đồ thị phụ thuộc dịch vụ `ServiceDependencyGraph` (`NetworkX`) từ nguồn chuẩn `config/service_topology.yaml`, kết hợp tín hiệu cấu trúc đồ thị, trình tự thời gian phát sinh lỗi và mức độ bất thường để xếp hạng dịch vụ nghi ngờ gây lỗi gốc, xác định phạm vi ảnh hưởng dây chuyền (`impacted_services`, `blast_radius`) và đối sánh 5 quy trình xử lý chuẩn (`SOP-001`..`SOP-005`).
4. **Phân hệ Trợ lý AI Nội bộ RAG + Local LLM (`backend/app/llm_advisor/`) & Giao diện Giám sát Offline (`frontend/`):**
   - Xây dựng bộ truy hồi lai nhẹ `KnowledgeRetriever` (`BM25 + TF-IDF + Metadata Boost`) trên `knowledge_base/` (5 SOP và 2 tài liệu hướng dẫn) và `PromptBuilder` kiểm soát PII/ngân sách ngữ cảnh.
   - Cài đặt `LocalAdvisorEngine` chạy bất đồng bộ trên từng hồ sơ sự cố đã gom gọn qua hàng đợi nền `BackgroundTasks`, hỗ trợ nạp tệp `.gguf` thuần CPU qua `llama-cpp-python` đồng thời tự động chuyển sang `structured_fallback` khi chưa có tệp trọng số hoặc quá timeout.
   - Phát triển giao diện Web 100% Offline (không dùng CDN ngoài, không `innerHTML`) trực quan hóa sơ đồ khoanh vùng SVG, bảng sự cố, luồng log, mẫu `Drain3` và bảng tư vấn AI kèm thẻ trích dẫn nguồn SOP.
5. **Đóng gói Ngoại tuyến & Hồ sơ Tài liệu Đầy đủ:**
   - Hoàn thiện `Dockerfile`, cấu hình `docker-compose.yml` giới hạn RAM rõ ràng, bộ script đóng gói/triển khai Air-gapped có kiểm tra SHA-256 (`scripts/build_offline_bundle.ps1`, `scripts/deploy_offline.ps1`), bộ 74 kiểm thử tự động và toàn bộ báo cáo Chương 1–6 cùng tài liệu vận hành, kịch bản trình diễn.

---

## 6.2. Giá trị Ứng dụng Thực tiễn tại Tổ Kỹ thuật – C06

- **Rút ngắn thời gian phát hiện và khoanh vùng sự cố (MTTD/MTTR):** Thay vì rà soát thủ công hàng nghìn dòng log rời rạc khi xảy ra lỗi dây chuyền tầng biên (`HTTP 502/504`), cán bộ kỹ thuật nhận được ngay dịch vụ lỗi gốc nghi ngờ trên sơ đồ SVG, phạm vi ảnh hưởng và quy trình SOP kèm các bước kiểm tra cụ thể.
- **Đáp ứng nghiêm ngặt kỷ luật An toàn Thông tin & Hạ tầng hiện có:** Hệ thống vận hành 100% trong mạng nội bộ không Internet, dữ liệu nhạy cảm được che mờ ngay tại cửa ngõ thu thập, đồng thời chạy mượt trên máy trạm CPU phổ thông (RAM 16 GB) mà không phải đầu tư cụm phần cứng GPU hay ELK/Kafka đắt đỏ.
- **Khả năng mở rộng và bảo trì chủ động:** Tri thức vận hành (`knowledge_base/`) và sơ đồ kiến trúc (`service_topology.yaml`) được chuẩn hóa bằng Markdown/YAML, giúp Tổ Kỹ thuật dễ dàng bổ sung SOP mới mà không cần sửa mã nguồn lõi.

---

## 6.3. Hạn chế Còn tồn tại

1. **Dữ liệu kiểm chứng chủ yếu từ bộ giả lập chuẩn hóa:** Chưa có điều kiện đánh giá trực tiếp trên tập nhật ký vận hành thực tế dài ngày tại môi trường sản xuất C06 để kiểm nghiệm các dạng log dị biệt ngoài 5 nhóm lỗi mô phỏng.
2. **Sơ đồ phụ thuộc dịch vụ khai báo thủ công:** `config/service_topology.yaml` đòi hỏi cập nhật định kỳ bằng tay khi có dịch vụ mới hoặc thay đổi luồng gọi giữa các phân hệ.
3. **Năng lực suy luận LLM thuần CPU có giới hạn kích thước:** Trên CPU phổ thông không GPU, chỉ phù hợp với các mô hình lượng tử hóa nhỏ (`1.5B–3B Q4_K_M`) và độ dài ngữ cảnh giới hạn (`2048` tokens), chưa tối ưu cho phân tích chuỗi log dài nhiều trang nếu không qua bước tóm tắt của lõi ML/RCA.
4. **Kiến trúc triển khai đơn nút (`Docker Compose`):** Phù hợp với quy mô giám sát tập trung vừa và nhỏ hoặc thí điểm cấp Tổ/Phòng; chưa tích hợp cơ chế phân mảnh hoặc cân bằng tải nhiều node.

---

## 6.4. Kiến nghị và Hướng Phát triển Tiếp theo

1. **Triển khai thí điểm thu thập log thực tế theo chế độ chỉ đọc (Read-only Pilot):** Kết nối bộ thu thập log nhẹ (`Fluent Bit` hoặc `rsyslog forwarder`) đẩy mẫu log thực đã tách biệt về máy chủ nội bộ trong 2–4 tuần để tinh chỉnh bộ lọc PII đặc thù và hiệu chuẩn lại ngưỡng `HybridAnomalyDetector` / tái huấn luyện `ErrorClassifier`.
2. **Tự động cập nhật đồ thị phụ thuộc từ `trace_id`:** Bổ sung tác vụ phân tích chuỗi lời gọi `caller -> callee` từ trường `trace_id` và metadata giao tiếp thực tế để đề xuất tự động bổ sung cạnh mới vào `service_topology.yaml`.
3. **Vòng phản hồi gán nhãn của kỹ sư vận hành (Human-in-the-Loop):** Cho phép cán bộ trực vận hành xác nhận hoặc chỉnh sửa `root_cause_service` và `error_category` ngay khi đóng ca sự cố (`RESOLVED`), tạo kho dữ liệu gán nhãn thực tế để tái huấn luyện định kỳ mô hình ML nội bộ.
4. **Mở rộng kho tri thức và đánh giá mô hình tiếng Việt chuyên biệt:** Tích hợp thêm biên bản xử lý sự cố lịch sử (Post-mortem) đã ẩn thông tin mật vào `knowledge_base/`, đồng thời thử nghiệm các mô hình nhúng tiếng Việt nhẹ định dạng `ONNX Runtime (CPU INT8)` nhằm tăng độ chính xác truy hồi ngữ nghĩa khi kho SOP mở rộng lên hàng trăm tài liệu.
