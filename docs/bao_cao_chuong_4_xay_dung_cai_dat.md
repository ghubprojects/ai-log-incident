# CHƯƠNG 4. XÂY DỰNG VÀ CÀI ĐẶT HỆ THỐNG

**Đơn vị thực hiện:** Tổ Kỹ thuật – Trung tâm Dữ liệu quốc gia về dân cư (C06)  
**Tài liệu tham chiếu:** [Quy chuẩn kiến trúc](../GEMINI.md) | [Từ điển thuật ngữ thống nhất](./tu_dien_thuat_ngu.md)

---

## 4.1. Môi trường Cài đặt và Tổ chức Mã nguồn

Hệ thống được cài đặt và kiểm thử hoàn toàn trong chế độ **100% Offline** trên nền tảng CPU phổ thông (không sử dụng GPU rời, không dùng cụm ELK hoặc Kafka):

- **Hạ tầng dữ liệu nội bộ (`docker-compose.yml`):**
  - `postgres:16-alpine` (giới hạn `mem_limit: 512m`), lưu trữ tập trung 5 bảng quan hệ qua `SQLAlchemy 2.x` và `Alembic`.
  - `redis:7-alpine` (giới hạn `mem_limit: 200m`, `--maxmemory 128mb --maxmemory-policy allkeys-lru`), lưu bộ đếm cửa sổ trượt.
- **Thư viện lõi Python:** `FastAPI`, `Uvicorn`, `Pydantic v2`, `Drain3`, `numpy`, `pandas`, `scikit-learn`, `LightGBM`, `NetworkX`, `joblib`.
- **Tổ chức mã nguồn thực tế:**
  - `backend/app/core/`: Cấu hình trung tâm (`config.py`) tự động chuẩn hóa đường dẫn theo `PROJECT_ROOT` và mã hóa thông tin xác thực CSDL.
  - `backend/app/ingestion/`: `sanitizer.py`, `normalizer.py`, `template_miner.py`, `pipeline.py`.
  - `backend/app/db/` & `backend/migrations/`: `base.py`, `models.py`, `session.py`, `repository.py`, `incident_repository.py`, cùng 2 bản migration `0001_initial_schema.py` và `0002_add_anomaly_events.py`.
  - `backend/app/cache/`: `window_store.py`.
  - `backend/app/ml_engine/`: `feature_extractor.py`, `anomaly_detector.py`, `error_classifier.py`, `event_correlator.py`.
  - `backend/app/rca_engine/`: `topology.py`, `localizer.py`.
  - `backend/app/services/` & `backend/app/api/`: `diagnostic_service.py`, `log_service.py`, `incident_service.py`, `routes.py`, `logs.py`, `incidents.py`.
  - `backend/scripts/`: `train_ml_models.py` huấn luyện và đánh giá định lượng mô hình ML nội bộ.
  - `simulator/`: `generate_logs.py` và `scenarios.yaml` phục vụ mô phỏng 5 kịch bản.
  - `frontend/`: `index.html`, `static/css/dashboard.css`, `static/js/dashboard.js`.

---

## 4.2. Cài đặt Phân hệ Thu thập, Che mờ PII và Bộ Giả lập (Trụ cột 1)

1. **`LogSanitizer` (`backend/app/ingestion/sanitizer.py`):** Cài đặt 6 luật biểu thức chính quy theo thứ tự ưu tiên nhằm che mờ Bearer JWT (`<MASKED_JWT>`), Opaque Bearer Token (`<MASKED_TOKEN>`), JWT độc lập, khóa bí mật/mật khẩu trong cả chuỗi JSON lẫn `key=value` (`<MASKED_SECRET>` mà vẫn giữ nguyên dấu đóng ngoặc và cấu trúc JSON hợp lệ), và số CCCD 12 chữ số (`<MASKED_ID_12>` có điều kiện loại trừ nhánh 12 ký tự hex cuối của mã `UUID v4`).
2. **`LogNormalizer` (`backend/app/ingestion/normalizer.py`):** Quy đổi toàn bộ `timestamp` về `VN_TZ (UTC+7)`, chuẩn hóa 5 mức log chuẩn, ưu tiên lấy `trace_id` tường minh hoặc từ nội dung đã ẩn PII, bóc tách `attributes` (`int`, `float`, `bool`, `str`, `http_status`).
3. **`LogTemplateMiner` (`backend/app/ingestion/template_miner.py`):** Bọc `Drain3 TemplateMiner` trong `threading.Lock()`, cài đặt 8 `MaskingInstruction` bảo toàn nguyên vẹn dấu hiệu lỗi nghiệp vụ (`status=200`, `HTTP 504`, `HTTP 502`, `FATAL:`, `PoolTimeoutException:`, `SignatureVerificationError:`), tự động tạo thư mục cha khi lưu snapshot ra `data/drain3_state.bin`.
4. **Bộ giả lập đa dịch vụ (`simulator/generate_logs.py`):** Viết 100% bằng thư viện chuẩn Python (`urllib.request`, `json`, `argparse`), sinh được 5 kịch bản (`normal`, `db_pool_exhaustion`, `auth_keystore_error`, `redis_oom_eviction`, `query_upstream_timeout`) và hỗ trợ `--push-api` đẩy theo lô trực tiếp vào `POST /api/v1/logs/ingest`.

---

## 4.3. Cài đặt Lõi Học máy và Tương quan Sự kiện (Trụ cột 2)

1. **`WindowFeatureExtractor` (`backend/app/ml_engine/feature_extractor.py`):** Gom bản ghi theo từng xô thời gian cho mỗi dịch vụ, tính vector 7 đặc trưng (`total_count`, `error_count`, `warn_count`, `error_rate`, `unique_templates`, `template_entropy`, `p95_latency_ms`) cùng `first_error_at` và tập `trace_ids`.
2. **`HybridAnomalyDetector` (`backend/app/ml_engine/anomaly_detector.py`):** Kết hợp lớp thống kê thích nghi (`error_rate_threshold=0.2`, `warn_rate_threshold=0.4`, `latency_p95_threshold_ms=1000.0`, `zscore_threshold=3.0`) với `Pipeline(StandardScaler, IsolationForest(n_estimators=150, contamination=0.01))`. Điểm quyết định được chuẩn hóa mượt về `[0.0, 1.0]` qua hàm sigmoid và đối chiếu ngưỡng `0.55`.
3. **`ErrorClassifier` (`backend/app/ml_engine/error_classifier.py`):** Kết hợp tập luật từ khóa trọng số `_CATEGORY_RULES` (chạy tức thì khi chưa có file trọng số) với `TfidfVectorizer(ngram_range=(1, 2), max_features=256) + LGBMClassifier(n_estimators=60)` để phân loại 5 `ErrorCategory` (`DB_POOL_EXHAUSTION`, `UPSTREAM_TIMEOUT`, `AUTH_FAILURE`, `RESOURCE_SATURATION`, `NETWORK_ERROR`).
4. **`TemporalEventCorrelator` (`backend/app/ml_engine/event_correlator.py`):** Liên kết các `AnomalyEvent` gần nhau trong `correlation_window_seconds=120` hoặc có chung `trace_id` thành từng `CorrelatedCluster`, lưu giữ thứ tự `service_first_seen` và `shared_trace_ids`.

---

## 4.4. Cài đặt Cơ chế Khoanh vùng Lỗi gốc và Quản lý Sự cố (Trụ cột 3)

1. **`MultiSignalRootCauseLocalizer` (`backend/app/rca_engine/localizer.py`):** Chấm điểm ứng viên dịch vụ theo tổng hợp có trọng số:

$$\text{Score}(s) = 0.55 \cdot S_{\text{topology}}(s) + 0.25 \cdot S_{\text{temporal}}(s) + 0.20 \cdot S_{\text{anomaly}}(s)$$

   Trong đó $S_{\text{topology}}$ tính từ số lượng hậu duệ bắc cầu đang lỗi trên đồ thị `NetworkX`, tỷ lệ dịch vụ thượng nguồn được giải thích và độ sâu hạ tầng; $S_{\text{temporal}}$ ưu tiên dịch vụ phát sinh lỗi sớm nhất trong cụm; $S_{\text{anomaly}}$ phản ánh cường độ bất thường cực đại.
2. **`RunbookCatalog` & `IncidentRepository` (`backend/app/db/incident_repository.py`):** Tự động nạp 4 quy trình `SOP-001`..`SOP-004` từ `knowledge_base/runbooks/`, sinh mã `INC-YYYYMMDD-NNN` theo ngày `UTC+7`, gộp ca sự cố trùng nếu cùng `(root_cause_service, error_category)` còn đang `OPEN`/`INVESTIGATING` trong cửa sổ 15 phút và chống nhân bản `anomaly_events` khi chạy phân tích lặp lại.

---

## 4.5. Cài đặt Giao diện Giám sát và Kết quả Kiểm thử Thực nghiệm

### 4.5.1. Giao diện Giám sát 100% Offline
Giao diện Web tại `frontend/` chạy hoàn toàn không có liên kết Internet, sử dụng SVG dựng động theo phân tầng từ `GET /api/v1/topology` để khoanh vùng trực quan dịch vụ lỗi gốc (màu đỏ), dịch vụ ảnh hưởng dây chuyền (màu cam) và phạm vi nguy cơ lan truyền (vàng nét đứt), đồng thời hiển thị đầy đủ các bước kiểm tra của quy trình `SOP`.

### 4.5.2. Kết quả Kiểm thử Tự động (`pytest` & `ruff`)
- Toàn bộ bộ kiểm thử tự động gồm **12 tệp kiểm thử với 49 trường hợp kiểm thử (`49 passed`)** bao phủ: che mờ PII/JSON/JWT/UUID, chuẩn hóa dữ liệu, gom cụm `Drain3` & lưu snapshot, migration Alembic 5 bảng, `LogRepository` & `SlidingWindowStore`, bộ giả lập 5 kịch bản, `HybridAnomalyDetector`, `LightGBM ErrorClassifier`, `TemporalEventCorrelator`, `MultiSignalRootCauseLocalizer`, kiểm thử tích hợp API đầu-cuối, kiểm tra phục vụ tài nguyên tĩnh Offline và đánh giá định lượng mô hình.
- Kiểm tra chất lượng mã tĩnh bằng `ruff check backend simulator`: đạt `0` lỗi (`All checks passed!`).
- Kiểm tra tuân thủ Offline trên `frontend/` và `backend/app/`: `0` liên kết URL ngoài.

### 4.5.3. Kết quả Đánh giá Định lượng Mô hình trên Tập Độc lập
Số liệu đo trực tiếp trên máy phát triển khi chạy công cụ huấn luyện & đánh giá ngoại tuyến `backend/scripts/train_ml_models.py` (tập huấn luyện và tập kiểm thử tách biệt hoàn toàn theo `seed`):

| Thành phần Đánh giá | Chỉ số Đo lường | Kết quả Thực tế | Ghi chú Thực nghiệm |
| :--- | :--- | :---: | :--- |
| **Thu thập & Bóc tách (`Drain3`)** | Thông lượng xử lý (`Throughput`) | **11.559,22 EPS** | Đo trên lô 200 bản ghi tổng hợp 5 kịch bản |
| **Thu thập & Bóc tách (`Drain3`)** | Tỷ lệ rò rỉ PII / Secret | **0%** | Gom gọn ổn định thành 17 mẫu chuẩn hóa |
| **Phát hiện Bất thường (`Isolation Forest` + Lai)** | `Precision` / `Recall` / `F1-score` | **1,0000 / 0,9697 / 0,9846** | Đánh giá trên 139 cửa sổ (106 bình thường, 33 lỗi gốc) |
| **Phát hiện Bất thường (`Isolation Forest` + Lai)** | Tỷ lệ dương tính giả (`FPR`) & `P95 Latency` | **0,00% / 23,609 ms** | Dung lượng file trọng số `anomaly_iforest.joblib`: `2.353,87 KB` |
| **Phân loại Nhóm lỗi (`LightGBM` + TF-IDF)** | `Accuracy` / `Macro F1` | **1,0000 / 1,0000** | Đánh giá trên 40 trường hợp chưa thấy (5 nhóm lỗi) |
| **Phân loại Nhóm lỗi (`LightGBM` + TF-IDF)** | Độ trễ phân vị 95 (`P95 Latency`) | **6,354 ms** | Dung lượng file trọng số `error_classifier_lgbm.joblib`: `146,19 KB` |
| **Khoanh vùng Lỗi gốc (`Multi-Signal RCA`)** | `Top-1 RCA Accuracy` | **100% (33/33)** | Bao gồm ca thiếu log dịch vụ trung gian `query-service` |
| **Đối sánh Quy trình (`RunbookCatalog`)** | `Runbook Top-1 Hit Rate` | **100% (33/33)** | Ánh xạ chính xác `SOP-001`..`SOP-004` |

Các kết quả trên xác nhận hệ thống đạt đầy đủ tiêu chí nghiệm thu Giai đoạn 2 về độ chính xác khoanh vùng, tốc độ xử lý thuần CPU và sự gọn nhẹ tài nguyên (~2,5 MB tổng dung lượng hai tệp trọng số ML), sẵn sàng làm đầu vào tin cậy cho phân hệ `llm_advisor/` ở Giai đoạn 3.
