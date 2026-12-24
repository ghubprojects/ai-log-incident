# TỪ ĐIỂN THUẬT NGỮ THỐNG NHẤT (UBIQUITOUS LANGUAGE)

Tài liệu này quy định bộ thuật ngữ chung áp dụng xuyên suốt **Báo cáo khoa học 6 chương**, **Giao diện giám sát** và **Mã nguồn / Cơ sở dữ liệu / API** của đề tài *"Ứng dụng trí tuệ nhân tạo (AI) trong phân tích nhật ký hệ thống và hỗ trợ xử lý sự cố"*.

---

## 1. Bảng Ánh xạ Khái niệm Cốt lõi (Tiếng Việt ↔ Mã nguồn)

| Thuật ngữ Tiếng Việt (Báo cáo & Giao diện) | Định danh chuẩn trong Code / API / DB | Giải thích & Quy tắc bắt buộc |
| :--- | :--- | :--- |
| **Bản ghi nhật ký** | `LogRecord` | Một dòng nhật ký thu thập từ dịch vụ; nội dung gốc chưa lọc gọi là `raw_message`. |
| **Che mờ dữ liệu nhạy cảm** | `LogSanitizer.sanitize()` | Quá trình lọc ẩn số CCCD 12 chữ số, JWT/Bearer token, mật khẩu và khóa bí mật. |
| **Nội dung nhật ký đã làm sạch** | `sanitized_message`, `masked_count` | Chuỗi nhật ký sau khi che mờ và tổng số thực thể nhạy cảm đã ẩn (không dùng `cleaned_message` hay `masked_sensitive_items`). |
| **Mẫu nhật ký chuẩn hóa** | `LogTemplate` (`template_id`, `template_pattern`) | Khung mẫu nhật ký bất biến sau khi trích xuất tham số động bằng thuật toán `Drain3`. |
| **Sự kiện bất thường** | `AnomalyEvent` (`anomaly_score`) | Dấu hiệu lệch chuẩn về tần suất, độ trễ hoặc tổ hợp mẫu nhật ký phát hiện bởi `Isolation Forest` / ngưỡng động. |
| **Nhóm lỗi kỹ thuật** | `ErrorCategory` (`error_category`) | Phân nhóm bản chất lỗi: `DB_POOL_EXHAUSTION`, `UPSTREAM_TIMEOUT`, `AUTH_FAILURE`, `RESOURCE_SATURATION`, `NETWORK_ERROR`. |
| **Đồ thị phụ thuộc dịch vụ** | `ServiceDependencyGraph` (`ServiceNode`, `ServiceEdge`) | Đồ thị có hướng (`NetworkX DiGraph`) biểu diễn quan hệ `caller -> callee` từ `config/service_topology.yaml`. |
| **Dịch vụ gây lỗi gốc** | `root_cause_service`, `root_cause_candidates` | Dịch vụ hạ nguồn nằm ở gốc chuỗi lan truyền sự cố (không dùng `faulty_service` hay `suspected_root_cause_service`). |
| **Dịch vụ bị ảnh hưởng dây chuyền** | `impacted_services` | Các dịch vụ thượng nguồn **đã thực sự phát sinh lỗi** do ảnh hưởng từ `root_cause_service` trong cùng cửa sổ sự cố. |
| **Phạm vi ảnh hưởng tiềm tàng** | `blast_radius` | Toàn bộ các dịch vụ thượng nguồn phụ thuộc trực tiếp hoặc bắc cầu vào `root_cause_service` trên đồ thị kiến trúc. |
| **Nguyên nhân nghi ngờ** | `suspected_cause` | Kết luận tóm tắt về nguyên nhân kỹ thuật gây sự cố (dùng `suspected_cause`, không dùng `suspected_reason`). |
| **Ca sự cố** | `Incident` (`incident_id`) | Hồ sơ một vụ sự cố thực tế đã gom nhóm tương quan; mã định dạng `INC-YYYYMMDD-NNN` (ví dụ: `INC-20261223-001`). |
| **Quy trình xử lý sự cố chuẩn** | `Runbook` (`runbook_id`) | Tài liệu hướng dẫn khắc phục chuẩn trong `knowledge_base/runbooks/`; mã định dạng `SOP-NNN` (ví dụ: `SOP-001`), tách biệt hoàn toàn với mã ca sự cố `INC-*`. |
| **Kết quả tư vấn AI sự cố** | `IncidentAdvice` (`incident_advices`) | Bản ghi phân tích và đề xuất khắc phục sinh bất đồng bộ cho một ca sự cố, lưu tóm tắt, giải thích, bước xử lý và trích dẫn `[SOP-NNN#sec-k]`. |
| **Bộ truy hồi tri thức RAG** | `KnowledgeRetriever` (`KnowledgeChunk`) | Thành phần tìm kiếm lai nội bộ (`BM25 + TF-IDF + Metadata Boost`) trên `knowledge_base/` hoàn toàn không phụ thuộc Internet. |
| **Động cơ tư vấn nội bộ** | `LocalAdvisorEngine` (`advisor_mode`) | Điều phối RAG và mô hình ngôn ngữ cục bộ `.gguf` (`local_gguf`), tự động hạ cấp sang chế độ có cấu trúc (`structured_fallback`) khi thiếu tệp mô hình hoặc quá ngưỡng chờ. |

---

## 2. Quy ước Phân tầng Kiến trúc Backend (`backend/app/`)

1. **`api/` (Tầng Giao tiếp):** Chỉ tiếp nhận HTTP/WebSocket request, kiểm tra hợp lệ đầu vào qua `schemas/` và gọi xuống `services/`. Không chứa thuật toán hay cấu hình cứng.
2. **`schemas/` (Tầng Lược đồ Dữ liệu):** Định nghĩa `pydantic.BaseModel` cho Request/Response theo đúng tên trường tại Bảng 1.
3. **`services/` (Tầng Điều phối Nghiệp vụ):** Kết nối luồng dữ liệu giữa cấu hình, cơ sở dữ liệu và các Engine chuyên biệt.
4. **`ingestion/` – `ml_engine/` – `rca_engine/` – `llm_advisor/` (Tầng Lõi Xử lý & AI):** Các mô-đun thuật toán độc lập, dễ kiểm thử đơn vị (`unit test`) mà không phụ thuộc vào tầng HTTP.
