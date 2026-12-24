# CHƯƠNG 3. PHÂN TÍCH VÀ THIẾT KẾ HỆ THỐNG

**Đơn vị thực hiện:** Tổ Kỹ thuật – Trung tâm Dữ liệu quốc gia về dân cư (C06)  
**Tài liệu tham chiếu:** [Từ điển thuật ngữ thống nhất](./tu_dien_thuat_ngu.md) | [Sơ đồ phụ thuộc dịch vụ](../config/service_topology.yaml)

---

## 3.1. Phân tích Yêu cầu Hệ thống

### 3.1.1. Yêu cầu Chức năng theo Bốn Trụ cột Kỹ thuật
1. **Phân hệ Thu thập & Tiền xử lý Nhật ký (`backend/app/ingestion/`):**
   - Tiếp nhận nhật ký theo lô qua HTTP REST (`POST /api/v1/logs/ingest`), hỗ trợ đồng thời dữ liệu văn bản tự do và định dạng JSON.
   - Bắt buộc che mờ thông tin định danh cá nhân (12 chữ số), JWT/Opaque Bearer Token, mật khẩu và khóa bí mật ngay trên RAM trước khi chuẩn hóa hoặc ghi xuống bộ nhớ dài hạn.
   - Chuẩn hóa dấu thời gian về múi giờ Việt Nam (`UTC+7`), thống nhất mức độ nhật ký (`DEBUG`, `INFO`, `WARN`, `ERROR`, `CRITICAL`), trích xuất `trace_id` và thuộc tính cấu trúc `attributes`, sau đó bóc tách mẫu bất biến bằng thuật toán `Drain3`.
2. **Phân hệ Lưu trữ Tập trung & Lõi Học máy (`db/`, `cache/`, `ml_engine/`):**
   - Lưu trữ bền vững nhật ký đã làm sạch và kho mẫu trên `PostgreSQL`; duy trì bộ đếm cửa sổ trượt 1 phút trên `Redis` phục vụ thống kê tốc độ cao.
   - Trích xuất 7 đặc trưng cửa sổ cho từng dịch vụ (`WindowFeatureExtractor`), phát hiện bất thường bằng mô hình lai (`HybridAnomalyDetector`), phân loại nhóm lỗi vào 5 `ErrorCategory` (`ErrorClassifier`), và liên kết các bất thường đa dịch vụ trong cùng khung thời gian (`TemporalEventCorrelator`).
3. **Phân hệ Khoanh vùng Lỗi gốc (`rca_engine/`):**
   - Xây dựng đồ thị phụ thuộc dịch vụ từ nguồn cấu hình duy nhất `config/service_topology.yaml`.
   - Phối hợp đa tín hiệu (vị trí đồ thị phụ thuộc + thời điểm lỗi sớm nhất + điểm `anomaly_score`) để xác định `root_cause_service`, `impacted_services`, `blast_radius`, sinh `suspected_cause` tiếng Việt và tự động đối sánh quy trình `SOP` tương ứng.
   - Quản lý vòng đời hồ sơ ca sự cố (`INC-YYYYMMDD-NNN`) với cơ chế chống trùng lặp ca đang mở và chuyển trạng thái `OPEN` → `INVESTIGATING` → `RESOLVED`.
4. **Giao diện Giám sát & Cảnh báo Tập trung (`frontend/`):**
   - Hiển thị các chỉ số tổng quan (KPI), trạng thái kết nối hạ tầng, sơ đồ đồ thị khoanh vùng dịch vụ lỗi trực quan, bảng cảnh báo sự cố, chi tiết điểm bất thường, nội dung quy trình `SOP` và luồng nhật ký có bộ lọc đa điều kiện.

### 3.1.2. Yêu cầu Phi chức năng & Ràng buộc Vận hành
- **Vận hành 100% Offline (Air-gapped):** Không gọi CDN bên ngoài (`jsdelivr`, `cdnjs`, `unpkg`, Google Fonts); toàn bộ mã CSS/JS đặt tĩnh trong `frontend/static/`; tắt Swagger UI mặc định trỏ ra CDN khi `offline_mode=True`; mô hình AI nạp hoàn toàn từ `models/`.
- **An toàn Bảo mật:** Bảo đảm `0%` dữ liệu nhạy cảm thô lọt vào CSDL hoặc mẫu Drain3; chống tấn công XSS trên giao diện bằng cơ chế dựng DOM an toàn (`.textContent`, `createElement`/`createElementNS`).
- **Tối ưu Phần cứng CPU-only (RAM 16GB):** Tổng giới hạn bộ nhớ các container (`PostgreSQL` + `Redis`) dưới `750MB`, suy luận ML độ trễ mili-giây trên CPU, hỗ trợ tự hạ cấp an toàn (`graceful degradation`) khi `Redis` tạm ngắt kết nối mà không làm mất bản ghi đã lưu ở `PostgreSQL`.

---

## 3.2. Thiết kế Kiến trúc Phân tầng Backend

Hệ thống áp dụng kiến trúc phân tầng rõ ràng nhằm cô lập nghiệp vụ lõi khỏi giao thức HTTP và hạ tầng lưu trữ:

```mermaid
flowchart TD
    UI["Giao diện Web 100% Offline (frontend/)"] -->|"HTTP/JSON"| API["Tầng API (api/routes.py, api/logs.py, api/incidents.py)"]
    SIM["Bộ giả lập Đa dịch vụ (simulator/)"] -->|"POST /api/v1/logs/ingest"| API
    API --> SCH["Tầng Schemas (Pydantic v2)"]
    API --> SVC["Tầng Điều phối (services/log_service.py, incident_service.py)"]
    SVC --> ING["Trụ cột 1: ingestion/ (Sanitizer -> Normalizer -> Drain3)"]
    SVC --> ML["Trụ cột 2: ml_engine/ (Feature -> Detector -> Classifier -> Correlator)"]
    SVC --> RCA["Trụ cột 3: rca_engine/ (NetworkX Topology + MultiSignal + RunbookCatalog)"]
    SVC --> DB["Tầng CSDL: db/ (PostgreSQL 16 + Alembic)"]
    SVC --> CACHE["Tầng Đệm: cache/ (Redis 7 SlidingWindowStore)"]
```

---

## 3.3. Thiết kế Cơ sở dữ liệu và Bộ đệm Thời gian thực

### 3.3.1. Lược đồ Cơ sở dữ liệu Quan hệ (`PostgreSQL 16`)
Cơ sở dữ liệu gồm 5 bảng cốt lõi được quản lý phiên bản qua `Alembic` (`0001_initial_schema` và `0002_add_anomaly_events`):

```mermaid
erDiagram
    services {
        varchar name PK
        varchar tier
        text description
        timestamptz created_at
        timestamptz updated_at
    }
    log_templates {
        varchar template_id PK
        varchar service
        text template_pattern
        text sample_message
        int occurrence_count
        timestamptz first_seen_at
        timestamptz last_seen_at
    }
    log_records {
        bigint id PK
        timestamptz timestamp
        varchar service
        varchar level
        varchar trace_id
        text sanitized_message
        int masked_count
        varchar template_id FK
        jsonb attributes
        timestamptz ingested_at
    }
    incidents {
        varchar incident_id PK
        varchar title
        varchar status
        varchar severity
        varchar error_category
        varchar root_cause_service
        jsonb impacted_services
        jsonb blast_radius
        text suspected_cause
        varchar runbook_id
        float anomaly_score
        timestamptz window_start
        timestamptz window_end
        timestamptz created_at
        timestamptz updated_at
    }
    anomaly_events {
        bigint id PK
        varchar service
        timestamptz window_start
        timestamptz window_end
        float anomaly_score
        boolean is_anomaly
        varchar detector_mode
        jsonb reasons
        jsonb features
        varchar incident_id FK
        timestamptz detected_at
    }
    log_templates ||--o{ log_records : "template_id"
    incidents ||--o{ anomaly_events : "incident_id"
```

- **Chiến lược đánh chỉ mục:** Bảng `log_records` kết hợp các chỉ mục B-Tree ghép (`(service, timestamp)`, `(level, timestamp)`, `(template_id, timestamp)`) phục vụ truy vấn lọc đa điều kiện cùng chỉ mục **BRIN (`ix_log_records_timestamp_brin`)** trên PostgreSQL để nén kích thước chỉ mục chuỗi thời gian.

### 3.3.2. Thiết kế Cấu trúc Khóa Bộ đệm `Redis` (`SlidingWindowStore`)
- Dữ liệu đếm gom theo xô 1 phút UTC (`YYYYMMDDHHMM`) với `TTL = 7200` giây:
  - `ailog:win:svc:{service}:{bucket}` (*Hash*): lưu `total`, `lvl:{LEVEL}`, `tpl:{template_id}`.
  - `ailog:win:services:{bucket}` (*Set*): lưu tập tên các dịch vụ phát sinh log trong phút đó.

---

## 3.4. Thiết kế Giao diện Lập trình REST API và Luồng Phân tích Sự cố

Hệ thống cung cấp 15 endpoint chuẩn RESTful dưới tiền tố `/api/v1`:

| Nhóm | Phương thức & Đường dẫn | Chức năng chính |
| :--- | :--- | :--- |
| **Hệ thống** | `GET /api/v1/health` | Trạng thái chế độ Offline và danh mục dịch vụ |
| **Hệ thống** | `GET /api/v1/system/storage-health` | Kiểm tra kết nối thực tế tới PostgreSQL và Redis |
| **Hệ thống** | `GET /api/v1/topology` | Trả về danh sách nút và cạnh từ `service_topology.yaml` |
| **Kiểm thử nhanh** | `POST /api/v1/logs/sanitize-preview` | Kiểm thử che mờ PII/Secret trên RAM |
| **Kiểm thử nhanh** | `POST /api/v1/logs/parse-preview` | Kiểm thử chuỗi `Sanitize -> Normalize -> Drain3` |
| **Kiểm thử nhanh** | `GET /api/v1/logs/templates` | Xem các cụm mẫu Drain3 đang giữ trên RAM |
| **Kiểm thử nhanh** | `POST /api/v1/rca/localize-preview` | Kiểm thử nhanh xếp hạng gốc trên đồ thị |
| **Thu thập & Tra cứu** | `POST /api/v1/logs/ingest` | Thu thập lô nhật ký (`1..1000` dòng) vào DB & Redis |
| **Thu thập & Tra cứu** | `GET /api/v1/logs` | Truy vấn nhật ký đã ẩn PII theo dịch vụ, mức độ, `trace_id` |
| **Thu thập & Tra cứu** | `GET /api/v1/templates` | Thống kê kho mẫu chuẩn hóa lưu trong PostgreSQL |
| **Thu thập & Tra cứu** | `GET /api/v1/metrics/window` | Lấy chỉ số tần suất & `error_rate` từ cửa sổ trượt Redis |
| **Phân tích & Sự cố** | `POST /api/v1/analysis/run` | Kích hoạt toàn chuỗi ML + Correlation + Multi-Signal RCA |
| **Phân tích & Sự cố** | `GET /api/v1/incidents` | Liệt kê ca sự cố lọc theo trạng thái, mức độ, dịch vụ gốc |
| **Phân tích & Sự cố** | `GET /api/v1/incidents/{incident_id}` | Chi tiết ca sự cố kèm `anomaly_events` và nội dung `SOP` |
| **Phân tích & Sự cố** | `PATCH /api/v1/incidents/{incident_id}/status` | Chuyển trạng thái `OPEN` / `INVESTIGATING` / `RESOLVED` |

Luồng tương tác khi người vận hành hoặc tác vụ nền kích hoạt phân tích sự cố:

```mermaid
sequenceDiagram
    participant UI as "Dashboard / Tác vụ phân tích"
    participant API as "POST /api/v1/analysis/run"
    participant DB as "LogRepository (PostgreSQL)"
    participant ML as "ML Engine (Detector + Correlator + Classifier)"
    participant RCA as "MultiSignalLocalizer + RunbookCatalog"
    participant INC as "IncidentRepository & AnomalyRepository"

    UI->>API: Yêu cầu phân tích cửa sổ gần nhất
    API->>DB: Truy vấn bản ghi nhật ký trong lookback_minutes
    DB-->>API: Danh sách LogRecord đã ẩn PII
    API->>ML: Trích xuất đặc trưng -> Phát hiện bất thường -> Gom cụm tương quan
    ML-->>API: Danh sách CorrelatedCluster + ErrorCategory
    API->>RCA: Chấm điểm đa tín hiệu & đối sánh SOP-001..004
    RCA-->>API: RootCauseAnalysis (root_cause_service, impacted, blast_radius, runbook_id)
    API->>INC: Tạo mới hoặc gộp ca sự cố trùng + lưu AnomalyEvent
    INC-->>UI: Trả về AnalysisRunResponse (INC-YYYYMMDD-NNN)
```

---

## 3.5. Thiết kế Giao diện Giám sát và Sơ đồ Khoanh vùng SVG Offline

Giao diện (`frontend/index.html`, `frontend/static/css/dashboard.css`, `frontend/static/js/dashboard.js`) được thiết kế theo mô hình trung tâm điều hành 3 Tab độc lập:
1. **Tab 1 – Giám sát Sự cố & Khoanh vùng RCA:** Hiển thị 4 thẻ KPI tổng quan, thanh kích hoạt mô phỏng 4 kịch bản hoặc chạy phân tích, sơ đồ SVG 3 tầng (*Edge → Application/Background → Infrastructure*) tự động tô màu trạng thái dịch vụ và mũi tên hướng lan truyền, bảng danh sách ca sự cố và ngăn chi tiết hiển thị thanh điểm bất thường cùng toàn văn quy trình `SOP`.
2. **Tab 2 – Luồng Nhật ký & Mẫu Drain3:** Cho phép lọc thời gian thực theo dịch vụ (hỗ trợ bấm trực tiếp từ nút trên sơ đồ SVG), mức độ và `trace_id`, kèm bảng thống kê tần suất mẫu.
3. **Tab 3 – Công cụ Kiểm thử Kỹ thuật:** Duy trì 3 khối kiểm thử độc lập cho `LogSanitizer`, `RCA Engine` và `Drain3`.
