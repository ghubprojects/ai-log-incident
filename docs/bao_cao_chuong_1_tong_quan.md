# CHƯƠNG 1. TỔNG QUAN BÀI TOÁN PHÂN TÍCH NHẬT KÝ HỆ THỐNG VÀ HỖ TRỢ XỬ LÝ SỰ CỐ

**Đơn vị thực hiện:** Tổ Kỹ thuật – Trung tâm Dữ liệu quốc gia về dân cư (C06)  
**Tên đề tài:** Ứng dụng trí tuệ nhân tạo (AI) trong phân tích nhật ký hệ thống và hỗ trợ xử lý sự cố.

---

## 1.1. Đặt vấn đề và Bối cảnh Vận hành

Trong quá trình vận hành các hệ thống thông tin quy mô lớn phục vụ nghiệp vụ cốt lõi tại Trung tâm Dữ liệu quốc gia về dân cư (C06), hạ tầng phần mềm được tổ chức theo kiến trúc phân tán gồm nhiều thành phần liên kết chặt chẽ với nhau: cổng tiếp nhận và điều phối yêu cầu tích hợp (`api-gateway`), dịch vụ xác thực chữ ký số và phiên truy cập (`auth-service`), dịch vụ xử lý truy vấn nghiệp vụ (`query-service`), tiến trình đồng bộ dữ liệu theo lô (`sync-worker`), bộ nhớ đệm tốc độ cao (`redis-cache`) và cơ sở dữ liệu quan hệ trung tâm (`core-database`).

Mỗi dịch vụ hàng ngày phát sinh khối lượng lớn bản ghi nhật ký (*LogRecord*) phản ánh trạng thái vận hành, độ trễ xử lý, ngoại lệ kỹ thuật và truy vết giao dịch (`trace_id`). Khi xảy ra sự cố ở một thành phần hạ tầng (chẳng hạn cạn kiệt vùng kết nối tại `core-database` hoặc tràn bộ nhớ tại `redis-cache`), lỗi thường **lan truyền dây chuyền** ngược lên các dịch vụ thượng nguồn chỉ trong vài giây, khiến nhiều thành phần đồng loạt ghi nhận cảnh báo và lỗi hết thời gian chờ (`HTTP 504`, `PoolTimeoutException`, `HTTP 502`).

Thực tiễn trực vận hành cho thấy công tác giám sát và xử lý sự cố theo phương thức thủ công (đọc rời rạc từng tệp log trên từng máy chủ, lọc từ khóa bằng `grep` và đối chiếu kinh nghiệm cá nhân) bộc lộ các hạn chế lớn:

1. **Quá tải thông tin khi có sự cố lan truyền:** Một lỗi gốc ở tầng cơ sở dữ liệu có thể kéo theo hàng nghìn dòng lỗi thứ cấp ở các tầng ứng dụng và cổng biên, làm kỹ thuật viên mất nhiều thời gian phân tách đâu là **dịch vụ gây lỗi gốc (`root_cause_service`)** và đâu là **dịch vụ bị ảnh hưởng dây chuyền (`impacted_services`)**.
2. **Thời gian khôi phục (MTTR) kéo dài:** Việc tìm kiếm thủ công nguyên nhân nghi ngờ và rà soát lại quy trình xử lý sự cố chuẩn (*Runbook / SOP*) khi hệ thống đang chịu tải cao dễ dẫn đến chậm trễ hoặc thao tác thiếu nhất quán giữa các ca trực.
3. **Nguy cơ lộ lọt thông tin nhạy cảm trong quá trình phân tích:** Bản ghi nhật ký ứng dụng có thể vô tình ghi kèm mã số định danh cá nhân 12 chữ số, mã phiên xác thực (JWT/Bearer token), mật khẩu hoặc khóa bí mật API. Việc đưa thẳng dữ liệu nhật ký thô vào công cụ phân tích hoặc mô hình AI tiềm ẩn rủi ro mất an toàn thông tin.

Xuất phát từ nhu cầu thực tế đó, đề tài hướng tới xây dựng một hệ thống gọn nhẹ, ứng dụng các kỹ thuật khai phá nhật ký, học máy (*Machine Learning*), đồ thị phụ thuộc dịch vụ và mô hình ngôn ngữ lớn nội bộ nhằm tự động hóa quy trình thu thập an toàn, phát hiện bất thường sớm, khoanh vùng dịch vụ lỗi gốc và hỗ trợ kỹ thuật viên ra quyết định khắc phục nhanh chóng.

---

## 1.2. Thực trạng, Thách thức Kỹ thuật và Ràng buộc Đặc thù

Khác với các giải pháp thương mại triển khai trên hạ tầng đám mây công cộng, bài toán tại Tổ Kỹ thuật (C06) đặt ra bốn ràng buộc kỹ thuật bắt buộc phải tuân thủ ngay từ khâu thiết kế kiến trúc:

1. **Vận hành 100% Offline (Air-gapped):**
   - Toàn bộ hệ thống hoạt động khép kín trong mạng nội bộ không có kết nối Internet.
   - Giao diện giám sát web tuyệt đối không sử dụng tài nguyên từ CDN bên ngoài; mọi mã nguồn giao diện, phông chữ, thư viện biểu đồ phải được nhúng tĩnh nội bộ.
   - Mọi trọng số mô hình AI/ML lưu trữ cục bộ trong thư mục `models/` và nạp ở chế độ nội bộ, tuyệt đối không gọi API đám mây bên ngoài.
2. **Kỷ luật An toàn Bảo mật Dữ liệu (PII & Secret Masking):**
   - Mọi bản ghi nhật ký thô (`raw_message`) đi vào đường ống xử lý đều phải qua bộ lọc che mờ (`LogSanitizer`) trên bộ nhớ RAM **trước khi** chuẩn hóa, trích xuất mẫu, lưu trữ xuống cơ sở dữ liệu hoặc đưa vào mô hình phân tích.
   - Các đối tượng bắt buộc che mờ gồm: số định danh cá nhân 12 chữ số (`<MASKED_ID_12>`), JWT/Bearer token (`<MASKED_JWT>`, `<MASKED_TOKEN>`), mật khẩu và khóa bí mật (`<MASKED_SECRET>`), kể cả trong chuỗi nhật ký cấu trúc JSON lẫn khóa-giá trị thông thường, đồng thời không làm hỏng định dạng mã truy vết (`UUID`, `trace_id`).
3. **Giới hạn Phần cứng và Tối ưu Tài nguyên (CPU-only, RAM 16GB):**
   - Môi trường phát triển và thử nghiệm chuẩn đặt trên cấu hình phổ thông: bộ xử lý Intel Core i5 dòng tiết kiệm điện, RAM 16GB, không phụ thuộc GPU rời.
   - Loại bỏ hoàn toàn các hạ tầng cồng kềnh tiêu tốn nhiều bộ nhớ như cụm ELK (Elasticsearch/Logstash/Kibana) hay cụm Kafka; thay thế bằng kiến trúc gọn nhẹ thuần CPU gồm: `FastAPI`, `PostgreSQL 16 (Alpine)`, `Redis 7 (Alpine)`, `Drain3`, `scikit-learn`, `LightGBM`, `NetworkX` và `ONNX Runtime (CPU INT8)`.
4. **Hiệu quả Khoanh vùng Lỗi trên Đa dịch vụ:**
   - Hệ thống cần phân tách được triệu chứng lan truyền theo thời gian và cấu trúc kết nối kiến trúc để tránh kết luận nhầm dịch vụ tầng biên (`api-gateway`) là nơi phát sinh lỗi gốc.

---

## 1.3. Tổng quan Tình hình Nghiên cứu trong và ngoài nước

Hướng tiếp cận **AIOps (Artificial Intelligence for IT Operations)** trong phân tích nhật ký tập trung vào bốn bài toán chính: (i) Bóc tách mẫu nhật ký tự động (*Log Parsing*), (ii) Phát hiện bất thường (*Anomaly Detection*), (iii) Khoanh vùng nguyên nhân gốc (*Root-Cause Localization*), và (iv) Hỗ trợ giải thích & gợi ý khắc phục (*Incident Remediation Advisory*). Bảng dưới đây tổng hợp đánh giá các nhóm giải pháp tiêu biểu:

| Nhóm giải pháp | Cách tiếp cận tiêu biểu | Ưu điểm | Hạn chế đối với bài toán C06 |
| :--- | :--- | :--- | :--- |
| **1. Giám sát & Tra cứu truyền thống** | `grep`, `ELK Stack`, `Graylog`, luật regex tĩnh | Tìm kiếm toàn văn nhanh, hệ sinh thái phổ biến | ELK ngốn 6–12GB RAM nền; chỉ hỗ trợ tìm kiếm thụ động, không tự suy luận dịch vụ lỗi gốc khi có bão cảnh báo |
| **2. Học sâu trực tiếp trên văn bản log** | `DeepLog` (LSTM), `LogBERT`, `LogRobust` | Nắm bắt ngữ cảnh chuỗi tuần tự phức tạp | Chi phí huấn luyện/suy luận lớn, phụ thuộc GPU hoặc độ trễ cao trên CPU, khó giải thích trực quan cho cán bộ trực vận hành |
| **3. Gửi log thô trực tiếp tới LLM** | Đẩy từng dòng hoặc từng khối log vào LLM lớn | Khả năng tóm tắt ngôn ngữ tự nhiên tốt | Tốc độ chậm (không đáp ứng thời gian thực), tiêu tốn RAM/VRAM khổng lồ, tiềm ẩn ảo giác (*hallucination*) và rủi ro rò rỉ dữ liệu |
| **4. Kiến trúc AIOps gọn nhẹ (Đề tài lựa chọn)** | `Drain3` + `Isolation Forest` + `LightGBM` + `NetworkX RCA` + **Local LLM (GGUF + RAG SOP) chạy bất đồng bộ** | Chạy thuần CPU, tổng RAM nền thấp, suy luận mili-giây, minh bạch nguyên nhân theo đồ thị phụ thuộc, an toàn 100% Offline | Đòi hỏi thiết kế chuẩn hóa từ điển thuật ngữ, bộ quy trình SOP và kịch bản thực nghiệm đa dịch vụ sát thực tế |

Qua phân tích so sánh, đề tài lựa chọn hướng tiếp cận kết hợp **bộ ba lõi thuật toán gọn nhẹ** (`Drain3` + `ML cổ điển` + `Đồ thị phụ thuộc NetworkX`) làm xương sống xử lý thời gian thực, và chỉ kích hoạt **Local LLM lượng tử hóa kết hợp tra cứu tài liệu kỹ thuật (`RAG`) bất đồng bộ trên hồ sơ sự cố đã được lõi ML gom gọn** ở Giai đoạn 3.

---

## 1.4. Mục tiêu, Phạm vi Nghiên cứu và Lộ trình Thực hiện

### Mục tiêu cụ thể
1. Xây dựng phân hệ máy chủ xử lý nhật ký tập trung (`backend/app/ingestion/`, `db/`, `cache/`): thu thập theo lô, che mờ PII/Secret, chuẩn hóa cấu trúc, trích xuất mẫu bằng `Drain3`, lưu trữ tập trung trên `PostgreSQL` và đệm thống kê cửa sổ trượt trên `Redis`.
2. Xây dựng lõi học máy và tương quan sự kiện (`backend/app/ml_engine/`): phát hiện bất thường theo cửa sổ thời gian, phân loại nhóm lỗi kỹ thuật và liên kết chuỗi sự kiện bất thường giữa các dịch vụ.
3. Xây dựng cơ chế khoanh vùng lỗi gốc (`backend/app/rca_engine/`): kết hợp đồ thị phụ thuộc dịch vụ `NetworkX` và trình tự bất thường để xếp hạng `root_cause_service`, xác định `impacted_services` và `blast_radius`.
4. Xây dựng giao diện giám sát & cảnh báo 100% Offline (`frontend/`) và nghiên cứu tích hợp Local LLM nội bộ tra cứu kho quy trình chuẩn `knowledge_base/runbooks/` (`SOP-001`..`SOP-004`).

### Lộ trình thực hiện 06 tháng (chia 03 giai đoạn)
- **Giai đoạn 1 (Tháng 01 – Tháng 02):** Khảo sát đặc thù dữ liệu nhật ký, thống nhất từ điển thuật ngữ, xây dựng đường ống xử lý nhật ký (`LogSanitizer`, `LogNormalizer`, `Drain3`), thiết kế cơ sở dữ liệu (`PostgreSQL` + `Alembic`), bộ đệm `Redis`, bộ giả lập sự cố đa dịch vụ (`simulator/`) và dự thảo Chương 1–2.
- **Giai đoạn 2 (Tháng 03 – Tháng 04):** Nghiên cứu, cài đặt mô hình phát hiện bất thường (`Isolation Forest`), phân loại lỗi (`LightGBM`), tương quan sự kiện, nâng cấp thuật toán RCA đa tín hiệu và hoàn thiện giao diện trực quan hóa sơ đồ khoanh vùng (Chương 3–4).
- **Giai đoạn 3 (Tháng 05 – Tháng 06):** Nghiên cứu tích hợp Local LLM (`GGUF` + `RAG SOP`), tổ chức thực nghiệm đánh giá định lượng trên bộ kịch bản chuẩn, tối ưu hiệu năng CPU và đóng gói phần mềm vận hành độc lập 100% Offline (Chương 5–6).
