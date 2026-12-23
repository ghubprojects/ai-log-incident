# GEMINI.md — Quy chuẩn Kiến trúc & Ràng buộc Dự án

## 1. Thông tin Đề tài
- **Tên đề tài:** Ứng dụng AI trong phân tích log và hỗ trợ xử lý sự cố hệ thống.
- **Đơn vị:** Tổ Kỹ thuật – Trung tâm Dữ liệu quốc gia về dân cư (C06).
- **Thời gian thực hiện:** 06 tháng (chia 3 giai đoạn, mỗi giai đoạn 02 tháng).

## 2. Bốn Trụ cột Kỹ thuật Cốt lõi (Ưu tiên hoàn thiện trước)
1. **Backend Log Pipeline (`backend/app/ingestion/`):**
   - Thu thập, lọc ẩn thông tin nhạy cảm (`LogSanitizer`), chuẩn hóa cấu trúc, trích xuất mẫu log chuẩn (`Drain3`) và lưu trữ tập trung từ nhiều dịch vụ.
2. **Lõi ML & Tương quan Sự kiện (`backend/app/ml_engine/`):**
   - Phát hiện bất thường (`Isolation Forest`, ngưỡng thống kê thích nghi theo chu kỳ tải), phân loại nhóm lỗi (`LightGBM` / tập luật kết hợp đặc trưng mẫu log) và phân tích mối tương quan sự kiện giữa các dịch vụ theo cửa sổ thời gian (`Temporal Event Correlation`).
3. **Khoanh vùng Lỗi gốc – Root Cause Localization (`backend/app/rca_engine/`):**
   - Kết hợp đồ thị phụ thuộc dịch vụ (`Service Dependency Graph` với `NetworkX`) và trình tự lan truyền bất thường để khoanh vùng **dịch vụ có khả năng gây lỗi gốc (Root-Cause Service)**, xác định **các dịch vụ liên quan bị ảnh hưởng dây chuyền (Blast Radius)** và suy luận **nguyên nhân nghi ngờ**.
4. **Giao diện Giám sát & Cảnh báo (`frontend/`):**
   - Hiển thị trực quan luồng nhật ký, cảnh báo sự cố, sơ đồ khoanh vùng dịch vụ lỗi và kết quả phân tích sự cố.

## 3. Phân hệ Mở rộng ở Giai đoạn 3 (`backend/app/llm_advisor/`)
- **Không bắt buộc trong luồng xử lý thời gian thực ban đầu.** Chỉ tích hợp sau khi lõi ML và khoanh vùng sự cố đã chạy ổn định.
- Khi tích hợp LLM chạy nội bộ (`GGUF` lượng tử hóa kết hợp tra cứu tài liệu kỹ thuật RAG trong `knowledge_base/`), **chỉ kích hoạt bất đồng bộ trên hồ sơ sự cố đã được lõi ML gom gọn**, tuyệt đối không chạy LLM trực tiếp trên từng dòng log thô.

## 4. Ràng buộc Phần cứng & Tối ưu Tài nguyên (BẮT BUỘC)
- Cấu hình máy phát triển: **Intel Core i5 dòng tiết kiệm điện, RAM 16GB, không phụ thuộc GPU rời**.
- **Cấm** tự ý đưa vào dự án các hạ tầng nặng ngốn RAM như cụm ELK (Elasticsearch/Logstash/Kibana) hoặc Kafka cluster.
- Sử dụng stack gọn nhẹ chạy thuần CPU: `Python 3.11+ (FastAPI)`, `PostgreSQL (Alpine)`, `Redis (Alpine)`, `Drain3`, `scikit-learn`, `LightGBM`, `NetworkX`, `ONNX Runtime (CPU INT8)`.
- Mọi service trong `docker-compose.yml` phải khai báo giới hạn bộ nhớ hợp lý.

## 5. Kỷ luật An toàn Bảo mật & Vận hành 100% Offline (Air-gapped)
- Hệ thống phải đảm bảo vận hành **100% Offline** trong mạng nội bộ không có Internet:
  - **Frontend:** Tuyệt đối **cấm dùng link CDN online** (Google Fonts, `jsdelivr`, `cdnjs`, `unpkg`...). Mọi tài nguyên JS/CSS/Font/Icon phải đặt tĩnh trong `frontend/static/`.
  - **AI/ML Models:** Mọi trọng số mô hình phải lưu cục bộ trong `models/` và nạp với chế độ `local_files_only=True`, cấm gọi API đám mây bên ngoài.
  - **Bảo mật Nhật ký (PII & Secret Masking):** Mọi bản ghi log đi vào hệ thống phải qua bước che mờ số định danh cá nhân (12 chữ số), JWT/Bearer token, mật khẩu, khóa bí mật trước khi lưu trữ hoặc phân tích.

## 6. Quy ước Mã nguồn & Tài liệu
- Mã nguồn Python tuân thủ PEP8, sử dụng `type hints` và `pydantic` models rõ ràng, tách biệt tầng API – Service – Engine.
- Tài liệu thiết kế, báo cáo trong `docs/` và giao diện hiển thị sử dụng **tiếng Việt chuẩn mực, rõ ràng**.
