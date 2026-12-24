# CHƯƠNG 5. THỰC NGHIỆM VÀ ĐÁNH GIÁ HỆ THỐNG

**Đơn vị thực hiện:** Tổ Kỹ thuật – Trung tâm Dữ liệu quốc gia về dân cư (C06)  
**Tài liệu tham chiếu:** [Quy chuẩn kiến trúc](../GEMINI.md) | [Từ điển thuật ngữ thống nhất](./tu_dien_thuat_ngu.md)

---

## 5.1. Thiết kế Môi trường và Kịch bản Thực nghiệm

### 5.1.1. Môi trường Phần cứng và Ngăn xếp Thực nghiệm
Toàn bộ các bài thực nghiệm được thực hiện trong chế độ **100% Offline (Air-gapped)** trên máy phát triển thuần CPU (kiến trúc Intel Core i5 tiết kiệm điện, RAM 16 GB, không sử dụng GPU rời) với các giới hạn tài nguyên khai báo tường minh trong `docker-compose.yml`:

- **Cơ sở dữ liệu tập trung:** `postgres:16-alpine` (`mem_limit: 512m`), quản lý lược đồ 6 bảng qua `SQLAlchemy 2.x` và `Alembic` (`0001_initial_schema` → `0003_add_incident_advices`).
- **Bộ đệm luồng thời gian thực:** `redis:7-alpine` (`mem_limit: 200m`, `--maxmemory 128mb --maxmemory-policy allkeys-lru`).
- **Dịch vụ xử lý trung tâm & AI/ML:** `python:3.11-slim` (`mem_limit: 1536m`), chạy `FastAPI`, `Drain3`, `scikit-learn` (`IsolationForest`), `LightGBM`, `NetworkX` và phân hệ `llm_advisor` (`BM25 + TF-IDF RAG` và động cơ `.gguf` / `structured_fallback`).

### 5.1.2. Bộ Kịch bản Thực nghiệm và Phương pháp Đánh giá
Bộ giả lập `simulator/generate_logs.py` và `simulator/scenarios.yaml` tạo dữ liệu đa dịch vụ có kiểm soát theo `seed` tách biệt hoàn toàn giữa tập huấn luyện (`train_ml_models.py`) và tập kiểm thử độc lập (`evaluate_phase3.py`), gồm **6 kịch bản chính**:

1. `normal`: Lưu lượng vận hành bình thường trên cả 6 dịch vụ (`api-gateway`, `auth-service`, `query-service`, `sync-worker`, `redis-cache`, `core-database`).
2. `db_pool_exhaustion`: Cạn kiệt vùng kết nối trên `core-database`, lan truyền qua `query-service`, `sync-worker` và `api-gateway` (`SOP-001`).
3. `auth_keystore_error`: Lỗi kho chứng thư số tại `auth-service`, lan truyền `HTTP 502` tới `api-gateway` (`SOP-002`).
4. `redis_oom_eviction`: Tràn bộ nhớ đệm `redis-cache`, gây gián đoạn trên `auth-service`, `query-service` và tăng trễ `api-gateway` (`SOP-003`).
5. `query_upstream_timeout`: Nghẽn nhóm luồng xử lý tại `query-service`, gây `HTTP 504` trên `api-gateway` (`SOP-004`).
6. `network_partition_error`: Gián đoạn kết nối TCP/DNS trên `sync-worker` (`ConnectionRefusedError`, `BrokenPipeError`) (`SOP-005`).

Ngoài 6 kịch bản chuẩn, bộ thực nghiệm bổ sung các ca kiểm tra biên: kịch bản khuyết nhật ký dịch vụ trung gian (`query-service` không phát log khi `core-database` lỗi), cửa sổ lỗi đơn lẻ 1% (`error_rate = 0.01`) để kiểm soát dương tính giả, chuỗi ngoài phân phối (`OOD`) cho `ErrorClassifier`, và mẫu chứa đồng thời 4 dạng thông tin nhạy cảm (CCCD 12 chữ số, Bearer JWT, `Authorization: Basic`, mật khẩu trong chuỗi kết nối URI).

---

## 5.2. Kết quả Đánh giá Định lượng Toàn chuỗi

### 5.2.1. Phân hệ Thu thập, Che mờ PII và Chuẩn hóa Mẫu Log (`Drain3`)
- **Công cụ huấn luyện (`backend/scripts/train_ml_models.py`):** Trên lô 200 bản ghi tổng hợp (5 kịch bản ban đầu × 40 dòng), tốc độ xử lý đạt **8.899,69 EPS**.
- **Bộ benchmark Giai đoạn 3 (`backend/scripts/evaluate_phase3.py`):** Trên lô 240 bản ghi tổng hợp (6 kịch bản × 40 dòng), tốc độ xử lý đạt **2.778,46 EPS** trong phiên có theo dõi cấp phát bộ nhớ `tracemalloc`.
- **An toàn bảo mật (`LogSanitizer`):** Số lượng rò rỉ thông tin nhạy cảm `pii_leak_count = 0` trên toàn bộ lô giả lập cũng như trên mẫu kiểm tra tổng hợp CCCD 12 chữ số (`<MASKED_ID_12>`), Bearer JWT (`<MASKED_JWT>`), `Authorization: Basic` (`<MASKED_BASIC_AUTH>`) và mật khẩu trong chuỗi URI PostgreSQL/Redis (`<MASKED_SECRET>`). Toàn bộ 240 bản ghi được `Drain3` gom gọn ổn định thành **19 mẫu chuẩn hóa** (`20` mẫu sau khi nạp thêm 1 mẫu kiểm thử PII).

### 5.2.2. Lõi Học máy, Khoanh vùng Lỗi gốc và Tư vấn AI (RAG + Advisor)
Bảng tổng hợp kết quả đo trực tiếp từ `backend/scripts/evaluate_phase3.py` (`eval_seeds = 6`) và `backend/scripts/train_ml_models.py`:

| Phân hệ / Giai đoạn | Chỉ số Đánh giá | Kết quả Đo Thực tế | Ghi chú Thực nghiệm |
| :--- | :--- | :---: | :--- |
| **Phát hiện Bất thường (`HybridAnomalyDetector`)** | `Precision` / `Recall` / `F1-score` (`evaluate_phase3.py`) | **1,0000 / 1,0000 / 1,0000** | 65 cửa sổ đánh giá (35 cửa sổ bình thường) |
| **Phát hiện Bất thường (`HybridAnomalyDetector`)** | `FPR` & `P95 Latency` (`evaluate_phase3.py`) | **0,00% / 92,899 ms** | Lỗi đơn lẻ 1% (`error_rate=0.01`) cho `is_anomaly=False` (`score=0.3978`) |
| **Phát hiện Bất thường (`train_ml_models.py`)** | `F1-score` / `FPR` / `P95 Latency` | **1,0000 / 0,00% / 23,27 ms** | 103 cửa sổ kiểm thử (71 cửa sổ bình thường) |
| **Phân loại Lỗi (`LightGBM` + TF-IDF + Luật)** | `Accuracy` / `Macro F1` (`evaluate_phase3.py`) | **1,0000 / 1,0000** | 30 ca kiểm thử qua đủ 5 nhóm lỗi |
| **Phân loại Lỗi (`LightGBM` + TF-IDF + Luật)** | `P95 Latency` (`evaluate_phase3.py`) | **17,714 ms** | Văn bản lạ OOD trả về `UNKNOWN` (`confidence=0.0`) |
| **Khoanh vùng Lỗi gốc (`Multi-Signal RCA`)** | `Top-1 RCA Accuracy` (`evaluate_phase3.py`) | **100% (30/30)** | Khớp đúng dịch vụ gốc qua cả 5 kịch bản sự cố |
| **Khoanh vùng Lỗi gốc (`train_ml_models.py`)** | `Top-1 RCA Accuracy` & ca thiếu trung gian | **100% (33/33)** | Đạt cả ca `query-service` im lặng khi `core-database` lỗi |
| **Đối sánh Quy trình (`RunbookCatalog`)** | `Runbook Top-1 Hit Rate` | **100%** | Ánh xạ đủ `SOP-001`..`SOP-005`; `UNKNOWN` trả `None` |
| **Truy hồi Tri thức (`KnowledgeRetriever`)** | `RAG Top-1 SOP Hit Rate` | **100%** | Truy vấn thuần triệu chứng **không truyền gợi ý `runbook_id`** |
| **Trợ lý AI (`LocalAdvisorEngine`)** | `RAG Citation Hit Rate` (`structured_fallback`) | **100%** | 7 tài liệu (`SOP-001`..`SOP-005`, `GUIDE-001/002`), 20 phân đoạn |
| **Trợ lý AI (`LocalAdvisorEngine`)** | `advisor_pii_leak_count` & `P95 Latency` | **0 / 27,718 ms** | Che mờ PII hai lớp trước và sau bước sinh tư vấn |

*Lưu ý về chế độ LLM:* Bộ benchmark `evaluate_phase3.py` chạy ở chế độ `structured_fallback` để bảo đảm tính tất định và tốc độ cao khi chưa gắn tệp `.gguf` thực tế. Chế độ `local_gguf` (nạp tệp `.gguf` qua `llama-cpp-python`, xử lý tách luồng bất đồng bộ kèm giới hạn timeout) đã được kiểm chứng đầy đủ bằng mô hình giả lập `LocalLLMBackend` trong bộ kiểm thử đơn vị và tích hợp API (`test_llm_advisor.py`, `test_advisor_api.py`).

---

## 5.3. Đánh giá Hiệu năng, Tài nguyên và An toàn Vận hành Offline

1. **Dấu chân bộ nhớ gọn nhẹ trên CPU:**
   - Tổng bộ nhớ đỉnh theo dõi bởi `tracemalloc` trong phiên thực nghiệm toàn chuỗi `evaluate_phase3.py` là **3,85 MB**.
   - Hai tệp trọng số ML cục bộ trong `models/` có tổng dung lượng **~2,23 MB** (`anomaly_iforest.joblib`: `2.136,44 KB`; `error_classifier_lgbm.joblib`: `146,22 KB`), nạp trực tiếp từ ổ đĩa nội bộ (`100% Offline`).
   - Ngân sách RAM tối đa của toàn bộ cụm container trong `docker-compose.yml` là **2.248 MB** (`postgres`: `512m`, `redis`: `200m`, `backend`: `1536m`), để dư hơn 13 GB trên máy trạm 16 GB RAM cho hệ điều hành hoặc tùy chọn nạp mô hình GGUF lượng tử hóa `Q4_K_M` (~1,1–2,0 GB).
2. **Kiểm chứng chất lượng phần mềm và đóng gói ngoại tuyến:**
   - **Kiểm thử tự động (`pytest -v`):** Toàn bộ **74/74 trường hợp kiểm thử** trên 17 tệp test đều đạt (`0` lỗi), bao gồm kiểm thử roundtrip Alembic 6 bảng (`services`, `log_templates`, `log_records`, `incidents`, `anomaly_events`, `incident_advices`), API bất đồng bộ (`202 Accepted` → `COMPLETED` + cache `200 OK`), đồng thời SQLite/PostgreSQL và kiểm thử rò rỉ PII.
   - **Phân tích mã tĩnh (`ruff check backend simulator`):** Đạt **0 lỗi** (`All checks passed!`).
   - **Kiểm tra tuân thủ 100% Offline & đóng gói:** Không tồn tại `http://`, `https://`, `innerHTML` hay đường dẫn tuyệt đối cục bộ trong `frontend/` và `backend/app/`; cấu hình `docker compose config` hợp lệ; script `scripts/build_offline_bundle.ps1` đã kiểm chứng đóng gói thành công **100 tệp** kèm `manifest.json` kiểm tra toàn vẹn SHA-256.

---

## 5.4. Nhận xét và Giới hạn Thực nghiệm

- Dữ liệu đánh giá hiện tại xuất phát từ bộ giả lập đa dịch vụ chuẩn hóa theo đặc trưng nghiệp vụ C06. Khi kết nối vào hệ thống thực tế, độ nhiễu log và phân bố độ trễ thực có thể khác biệt, cần thu thập nhật ký thực đã làm sạch trong 1–2 tuần để hiệu chỉnh lại ngưỡng `DetectorConfig` và tái huấn luyện `train_ml_models.py`.
- Đồ thị phụ thuộc dịch vụ `config/service_topology.yaml` hiện ở dạng khai báo tĩnh; cần quy trình cập nhật đồng bộ mỗi khi kiến trúc dịch vụ thay đổi.
- Triển khai thực tế qua Docker Compose trên cụm máy chủ nội bộ cần chạy nghiệm thu trực tiếp `scripts/deploy_offline.ps1` ngoài môi trường host có Docker daemon đang hoạt động và đo thêm tốc độ sinh token thực tế nếu kích hoạt tệp `.gguf` trên CPU mục tiêu.
