# Hệ thống Ứng dụng AI Phân tích Nhật ký và Hỗ trợ Xử lý Sự cố

Đề tài nghiên cứu và phát triển trong 06 tháng tại **Tổ Kỹ thuật – Trung tâm Dữ liệu quốc gia về dân cư (C06)**.  
Thiết kế tối ưu cho môi trường **mạng nội bộ 100% Offline (Air-gapped)** và **vận hành gọn nhẹ thuần CPU** (không yêu cầu máy chủ GPU, không phụ thuộc cụm ELK/Kafka nặng tài nguyên).

---

## Kiến trúc Tổng thể

```text
[Hệ thống Đa dịch vụ / Bộ giả lập Nhật ký (simulator/)]
                     │
                     ▼ (HTTP Batch / File Tail)
        ┌────────────────────────────┐
        │   1. Backend Log Pipeline  │  -> Che mờ PII/Secret + Chuẩn hóa + Drain3 Log Parsing
        └────────────┬───────────────┘
                     │
        ┌────────────▼───────────────┐
        │   PostgreSQL   +   Redis   │  -> Lưu trữ tập trung & Đệm luồng thời gian thực
        └────────────┬───────────────┘
                     │
        ┌────────────▼───────────────┐
        │  2. ML & Event Correlation │  -> Phát hiện bất thường + Phân loại lỗi + Tương quan sự kiện
        └────────────┬───────────────┘
                     │
        ┌────────────▼───────────────┐
        │ 3. Root-Cause Localization │  -> Đồ thị phụ thuộc (NetworkX) -> Dịch vụ gốc & Phạm vi ảnh hưởng
        └────────────┬───────────────┘
                     │
        ┌────────────▼───────────────┐
        │ 4. Web Dashboard & Alert   │  -> Cảnh báo, Sơ đồ khoanh vùng & Đối sánh SOP / Local LLM (GĐ 3)
        └────────────────────────────┘
```

---

## Cấu trúc Thư mục Dự án

```text
ai-log-incident/
├── GEMINI.md                     # Quy chuẩn kiến trúc & ràng buộc dự án
├── docker-compose.yml            # Hạ tầng PostgreSQL 16 & Redis 7 bản Alpine giới hạn RAM
├── .env.example                  # Mẫu cấu hình biến môi trường nội bộ
├── config/
│   └── service_topology.yaml     # Sơ đồ phụ thuộc dịch vụ chuẩn (Single Source of Truth)
├── backend/                      # Phân hệ máy chủ xử lý trung tâm & Lõi AI/ML (FastAPI)
│   ├── alembic.ini               # Cấu hình Alembic quản lý lược đồ cơ sở dữ liệu
│   ├── requirements.txt          # Thư viện vận hành chính thức (Runtime)
│   ├── requirements-dev.txt      # Thư viện kiểm thử & kiểm tra chất lượng mã (Dev/Test)
│   ├── migrations/               # Các bản migration schema PostgreSQL (0001, 0002)
│   ├── scripts/                  # Công cụ huấn luyện & đánh giá mô hình ML nội bộ
│   ├── app/
│   │   ├── core/                 # Cấu hình trung tâm & chuẩn hóa đường dẫn nội bộ
│   │   ├── db/                   # SQLAlchemy ORM 5 bảng & Repository
│   │   ├── cache/                # Bộ đếm cửa sổ trượt thời gian thực trên Redis
│   │   ├── schemas/              # Lược đồ dữ liệu Pydantic theo Ubiquitous Language
│   │   ├── services/             # Tầng điều phối nghiệp vụ (API <-> Engine)
│   │   ├── ingestion/            # Thu thập, che mờ PII/Secret, bóc tách mẫu log (Drain3)
│   │   ├── ml_engine/            # Phát hiện bất thường, phân loại lỗi, tương quan sự kiện
│   │   ├── rca_engine/           # Đồ thị NetworkX đa tín hiệu & đối sánh quy trình SOP
│   │   ├── llm_advisor/          # [Giai đoạn 3] Local LLM (GGUF) & tra cứu quy trình SOP
│   │   └── api/                  # REST API phục vụ thu thập, phân tích sự cố & sơ đồ
│   └── tests/                    # Bộ kiểm thử đơn vị và tích hợp (49 tests)
├── simulator/                    # Bộ giả lập hệ thống đa dịch vụ & bơm kịch bản lỗi dây chuyền
│   ├── scenarios.yaml            # Danh mục 4 kịch bản sự cố lan truyền chuẩn hóa
│   └── generate_logs.py          # Công cụ sinh nhật ký & đẩy trực tiếp qua --push-api (stdlib)
├── frontend/                     # Giao diện giám sát 3 Tab & Sơ đồ SVG (100% nhúng tĩnh)
├── knowledge_base/
│   └── runbooks/                 # Kho quy trình xử lý sự cố chuẩn (SOP-001 .. SOP-004)
├── models/                       # Thư mục lưu trữ trọng số mô hình ML/ONNX/GGUF cục bộ
└── docs/                         # Kế hoạch 6 tháng, Từ điển thuật ngữ & Dự thảo Chương 1–4
```

---

## Hướng dẫn Khởi chạy Nhanh (Môi trường Phát triển)

> **Khuyến nghị môi trường:** Sử dụng **Python 3.11 hoặc 3.12** để tương thích tốt nhất với các gói wheel cài đặt ngoại tuyến (`onnxruntime`, `lightgbm`, `drain3`).

### 1. Tạo môi trường ảo Python và cài đặt thư viện
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements-dev.txt
```

### 2. Chạy bộ kiểm thử đơn vị (Unit Tests)
```powershell
pytest backend\tests
```

### 3. Chạy thử Bộ giả lập sinh nhật ký sự cố dây chuyền
Hỗ trợ 5 kịch bản: `normal`, `db_pool_exhaustion`, `auth_keystore_error`, `redis_oom_eviction`, `query_upstream_timeout` (hoặc `all` để chạy tổng hợp):
```powershell
# In nhật ký giả lập ra màn hình (không cần bật server)
python simulator\generate_logs.py --scenario redis_oom_eviction --count 20

# Bơm hàng loạt 200 bản ghi (5 kịch bản x 40) trực tiếp vào API thu thập tập trung
python simulator\generate_logs.py --scenario all --count 40 --push-api http://localhost:8000/api/v1/logs/ingest
```

### 4. Khởi động dịch vụ Backend API & Giao diện Giám sát
```powershell
uvicorn app.main:app --app-dir backend --reload --port 8000
```
Mở trình duyệt truy cập: `http://localhost:8000` (Lược đồ OpenAPI nội bộ tại: `http://localhost:8000/api/openapi.json`).

### 5. Khởi chạy PostgreSQL & Redis bằng Docker (khi lưu trữ đầy đủ)
```powershell
Copy-Item .env.example .env
docker compose up -d
alembic -c backend\alembic.ini upgrade head
```

### 6. Huấn luyện & Đánh giá Mô hình ML Nội bộ (100% Offline)
```powershell
python backend\scripts\train_ml_models.py
```
Lệnh trên tạo 2 tệp trọng số cục bộ trong `models/` (`anomaly_iforest.joblib` và `error_classifier_lgbm.joblib`) và in báo cáo chỉ số thực nghiệm (`F1`, `Macro F1`, `Top-1 RCA Accuracy`, `Throughput EPS`).
