# HƯỚNG DẪN QUẢN TRỊ VÀ VẬN HÀNH HỆ THỐNG (100% OFFLINE)

**Đơn vị áp dụng:** Tổ Kỹ thuật – Trung tâm Dữ liệu quốc gia về dân cư (C06)  
**Tài liệu liên quan:** [Quy chuẩn kiến trúc](../GEMINI.md) | [Cấu hình môi trường mẫu](../.env.example)

---

## 1. Yêu cầu Hạ tầng & Tài nguyên Tối thiểu

- **Phần cứng mục tiêu:** CPU Intel Core i5 (hoặc tương đương), RAM tối thiểu **16 GB** (không yêu cầu GPU rời), ổ cứng trống tối thiểu **10 GB** (hoặc **15 GB** nếu kèm bộ wheelhouse và tệp mô hình `.gguf`).
- **Phần mềm trên máy chủ triển khai nội bộ (Air-gapped):**
  - `Docker Engine` và `Docker Compose` (`docker compose version`), hoặc `Python 3.11+` khi chạy trực tiếp ngoài container.
  - PowerShell 5.1 trở lên (trên Windows) hoặc shell chuẩn tương đương cho bước kiểm tra checksum và khởi chạy.
- **Ngân sách bộ nhớ khuyến nghị của ngăn xếp Container (`docker-compose.yml`):**
  - `ailog_postgres` (`postgres:16-alpine`): `mem_limit: 512m`
  - `ailog_redis` (`redis:7-alpine`): `mem_limit: 200m` (`--maxmemory 128mb`)
  - `ailog_backend` (`ailog-incident-backend:1.0.0`): `mem_limit: 1536m` (có thể nâng lên `3072m`–`4096m` nếu nạp mô hình GGUF `3B Q4_K_M`)

---

## 2. Quy trình Đóng gói và Triển khai trên Mạng Nội bộ (Không Internet)

### Bước A – Chuẩn bị gói triển khai tại máy trạm có kết nối mạng (Staging)
Từ thư mục gốc dự án, chạy script đóng gói để gom mã nguồn, trọng số ML trong `models/`, kho tri thức `knowledge_base/`, toàn bộ gói wheel Python và Docker images `.tar`:

```powershell
# Đóng gói cơ bản (gồm mã nguồn, mô hình ML, kho SOP/Guides, manifest SHA-256)
powershell -ExecutionPolicy Bypass -File scripts\build_offline_bundle.ps1

# Đóng gói đầy đủ cho máy chủ hoàn toàn không có Internet (kèm Python wheels & Docker images .tar)
powershell -ExecutionPolicy Bypass -File scripts\build_offline_bundle.ps1 -IncludeWheels -IncludeDockerImages

# Nếu muốn đóng gói thêm runtime LLM GGUF (llama-cpp-python)
powershell -ExecutionPolicy Bypass -File scripts\build_offline_bundle.ps1 -IncludeWheels -IncludeLlm -IncludeDockerImages
```

Kết quả được tạo tại `dist\ailog_offline_bundle\` kèm tệp `manifest.json` ghi nhận mã băm SHA-256 cho toàn bộ tệp trong gói. Nếu sử dụng Local LLM thực tế, sao chép thêm tệp trọng số `.gguf` nội bộ (ví dụ `qwen2.5-1.5b-instruct-q4_k_m.gguf`) vào thư mục `models\` của gói trước khi chuyển giao (cập nhật lại manifest nếu cần).

### Bước B – Triển khai trên máy chủ đích (Air-gapped)
Sau khi chuyển gói triển khai sang máy chủ nội bộ qua phương tiện lưu trữ được phê duyệt:

```powershell
cd <thu_muc_goi_trien_khai>
powershell -ExecutionPolicy Bypass -File scripts\deploy_offline.ps1
```

Script `deploy_offline.ps1` tự động thực hiện lần lượt:
1. Kiểm tra tính toàn vẹn SHA-256 toàn bộ tệp theo `manifest.json`.
2. Nạp các Docker image từ `docker_images\*.tar` bằng `docker load -i`.
3. Khởi tạo `.env` từ `.env.example` nếu chưa tồn tại.
4. Khởi động cụm dịch vụ `docker compose up -d` (container `backend` tự chạy `alembic -c backend/alembic.ini upgrade head` trước khi mở cổng `8000`).
5. Kiểm tra tự động 3 endpoint: `/api/v1/health`, `/api/v1/system/storage-health` và `/api/v1/advisor/status`.

Truy cập giao diện giám sát nội bộ tại: `http://localhost:8000`.

---

## 3. Cấu hình Biến Môi trường (`.env`) & Chế độ Local GGUF

Các tham số trọng yếu cần kiểm tra trong `.env` trước khi vận hành chính thức:

| Biến môi trường | Giá trị mặc định | Ý nghĩa vận hành |
| :--- | :--- | :--- |
| `OFFLINE_MODE` | `true` | Tắt Swagger CDN ngoài và các cơ chế phụ thuộc Internet |
| `POSTGRES_PASSWORD` | `ailog_local_dev_pwd` | **Bắt buộc thay đổi** bằng mật khẩu mạnh nội bộ khi triển khai thật |
| `LLM_ENABLED` | `true` | Bật/tắt thử nạp động cơ GGUF; nếu `false` hệ thống dùng `structured_fallback` |
| `LLM_MODEL_FILE` | `models/qwen2.5-1.5b-instruct-q4_k_m.gguf` | Đường dẫn tệp trọng số `.gguf` đặt trong `models/` |
| `LLM_N_THREADS` | `4` | Số luồng CPU cấp cho suy luận GGUF (nên đặt <= số nhân vật lý CPU) |
| `LLM_N_CTX` | `2048` | Kích thước cửa sổ ngữ cảnh tối đa cho prompt + phản hồi |
| `LLM_TIMEOUT_SECONDS` | `30.0` | Thời gian chờ tối đa; quá ngưỡng sẽ tự hạ cấp về `structured_fallback` |

**Xác minh chế độ Trợ lý AI:** Gọi `GET /api/v1/advisor/status`:
- `active_mode = "local_gguf"`, `reason = "ok"`: đã cài `llama-cpp-python` và tìm thấy tệp `.gguf`.
- `active_mode = "structured_fallback"`: vẫn hoạt động bình thường dựa trên RAG + trích xuất SOP; trường `reason` cho biết rõ nguyên nhân (`model_file_missing`, `llama_cpp_not_installed` hoặc `llm_disabled`).

---

## 4. Quản trị Kho Tri thức, Đồ thị Dịch vụ và Tái huấn luyện ML

### 4.1. Bổ sung hoặc cập nhật quy trình SOP / Hướng dẫn (`knowledge_base/`)
- Thêm tệp quy trình mới dạng `knowledge_base/runbooks/SOP-006_<ten_ngan>.md` (hoặc tài liệu tham chiếu vào `knowledge_base/guides/`).
- Giữ nguyên chuẩn metadata đầu tệp để cả `RunbookCatalog` lẫn `KnowledgeRetriever` nhận diện chính xác:
  ```markdown
  # [SOP-006] Quy trình Xử lý Sự cố: ...
  - **Mã quy trình (`runbook_id`):** `SOP-006`
  - **Nhóm lỗi kỹ thuật (`error_category`):** `NETWORK_ERROR`
  - **Dịch vụ lỗi gốc thường gặp (`root_cause_service`):** `sync-worker`
  ```
- Sau khi sửa nội dung trong `knowledge_base/`, khởi động lại container/tiến trình backend để nạp lại bộ nhớ đệm `@lru_cache` của `RunbookCatalog` và `KnowledgeRetriever`.

### 4.2. Cập nhật Đồ thị Phụ thuộc Dịch vụ (`config/service_topology.yaml`)
- Bổ sung dịch vụ mới vào mục `services` và quan hệ `caller -> callee` vào mục `dependencies`.
- Khởi động lại backend và kiểm tra lại sơ đồ tại `GET /api/v1/topology`.

### 4.3. Tái huấn luyện và Kiểm định Mô hình ML Cục bộ
Khi có thêm dữ liệu hoặc chỉnh sửa ngưỡng bất thường, chạy lại quy trình huấn luyện và kiểm chuẩn 100% offline:

```powershell
# Huấn luyện lại Isolation Forest & LightGBM và ghi đè file .joblib trong models/
.\.venv\Scripts\python.exe backend\scripts\train_ml_models.py

# Đánh giá định lượng toàn chuỗi Giai đoạn 3 (ML + RCA + RAG + Advisor)
.\.venv\Scripts\python.exe backend\scripts\evaluate_phase3.py

# Kiểm tra hồi quy toàn bộ bộ kiểm thử tự động
.\.venv\Scripts\python.exe -m pytest -v
```

---

## 5. Sao lưu Dữ liệu và Xử lý Sự cố Vận hành Thường gặp

### 5.1. Sao lưu và khôi phục PostgreSQL định kỳ
```powershell
# Sao lưu toàn bộ CSDL ra tệp SQL nội bộ
docker exec ailog_postgres pg_dump -U ailog_admin -d ailog_incident_db > backup_ailog.sql

# Khôi phục khi cần thiết
Get-Content backup_ailog.sql | docker exec -i ailog_postgres psql -U ailog_admin -d ailog_incident_db
```

### 5.2. Bảng xử lý nhanh một số tình huống thường gặp

| Hiện tượng | Nguyên nhân phổ biến | Cách kiểm tra & xử lý |
| :--- | :--- | :--- |
| API trả HTTP `503` khi ghi/đọc log | PostgreSQL hoặc Redis chưa sẵn sàng | Kiểm tra `docker compose ps` và gọi `GET /api/v1/system/storage-health` |
| Trạng thái AI Advisor luôn ở `structured_fallback` | Thiếu tệp `.gguf` hoặc chưa cài `llama-cpp-python` | Kiểm tra trường `reason` tại `GET /api/v1/advisor/status` và đường dẫn `LLM_MODEL_FILE` |
| Yêu cầu `POST /advise` giữ trạng thái `PENDING` lâu | Suy luận `.gguf` quá chậm trên CPU yếu | Giảm `LLM_MAX_TOKENS` (ví dụ `320`), chỉnh `LLM_N_THREADS`, hoặc giảm `LLM_TIMEOUT_SECONDS` |
| Cần đặt lại kho mẫu `Drain3` sau giai đoạn thử nghiệm | Dữ liệu thử nghiệm cũ tích lũy trong `data/drain3_state.bin` | Dừng backend, xóa/lưu dự phòng tệp snapshot `drain3_state.bin` rồi khởi động lại |
