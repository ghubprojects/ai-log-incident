# CHƯƠNG 2. CƠ SỞ LÝ THUYẾT VÀ PHƯƠNG PHÁP TIẾP CẬN

**Đơn vị thực hiện:** Tổ Kỹ thuật – Trung tâm Dữ liệu quốc gia về dân cư (C06)  
**Tài liệu tham chiếu thuật ngữ:** [Từ điển thuật ngữ thống nhất](./tu_dien_thuat_ngu.md)

---

## 2.1. Kiến trúc Tổng thể Hệ thống

Hệ thống được thiết kế theo kiến trúc phân lớp tách biệt rõ giữa tầng giao tiếp (`api/`), tầng lược đồ dữ liệu (`schemas/`), tầng điều phối nghiệp vụ (`services/`), tầng lưu trữ (`db/`, `cache/`) và các phân hệ lõi chuyên biệt. Luồng xử lý dữ liệu đi qua 4 trụ cột kỹ thuật cốt lõi và 1 phân hệ mở rộng bất đồng bộ:

```mermaid
flowchart TD
    S["Bộ giả lập / Hệ thống đa dịch vụ"] -->|"POST /api/v1/logs/ingest"| P1["1. LogSanitizer (Ẩn PII/Secret)"]
    P1 --> P2["LogNormalizer (Chuẩn hóa UTC+7 & Thuộc tính)"]
    P2 --> P3["Drain3 LogTemplateMiner (Bóc tách mẫu)"]
    P3 --> DB["PostgreSQL 16 (LogRecord & LogTemplate)"]
    P3 --> RD["Redis 7 (SlidingWindowStore 1 phút)"]
    RD --> ML["2. Lõi ML & Event Correlation (GĐ 2)"]
    ML --> RCA["3. RCA Engine (Đồ thị NetworkX)"]
    RCA --> UI["4. Web Dashboard 100% Offline (frontend/)"]
    RCA -.->|"Bất đồng bộ trên hồ sơ sự cố"| LLM["Local LLM GGUF + RAG SOP (GĐ 3)"]
```

Toàn bộ định danh thực thể và trường dữ liệu được chuẩn hóa một-một giữa tiếng Việt nghiệp vụ và mã nguồn theo quy ước của đề tài (`LogRecord`, `LogTemplate`, `AnomalyEvent`, `ErrorCategory`, `ServiceDependencyGraph`, `root_cause_service`, `impacted_services`, `blast_radius`, `Incident`, `Runbook`).

---

## 2.2. Phương pháp Che mờ Dữ liệu Nhạy cảm và Chuẩn hóa Cấu trúc

### 2.2.1. Che mờ thông tin nhạy cảm (`LogSanitizer`)
Nhằm bảo đảm dữ liệu thô (`raw_message`) không bao giờ đi qua tầng lưu trữ hay phân tích khi chưa làm sạch, bộ lọc `LogSanitizer` áp dụng chuỗi quy tắc biểu thức chính quy có thứ tự ưu tiên chặt chẽ:

1. **Bearer JWT (3 phần `header.payload.signature`):** thay thế phần giá trị bằng `<MASKED_JWT>`.
2. **Opaque Bearer Token (chuỗi xác thực không phải JWT):** thay thế bằng `<MASKED_TOKEN>` để tránh bỏ lọt token OAuth2/API.
3. **JWT đứng độc lập không kèm tiền tố `Bearer`:** nhận diện mẫu `eyJ...` và ẩn thành `<MASKED_JWT>`.
4. **Khóa bí mật/mật khẩu dạng `key=value` hoặc JSON (`"password": "..."`):** thay thế giá trị thành `<MASKED_SECRET>` đồng thời bảo toàn dấu ngoặc đóng (`)`, `}`, `]`) và cấu trúc JSON hợp lệ.
5. **Số định danh cá nhân / CCCD 12 chữ số:** ẩn thành `<MASKED_ID_12>` với điều kiện biên âm (*negative lookbehind/lookahead*) loại trừ nhánh 12 ký tự hex cuối của mã truy vết chuẩn `UUID v4`, tránh làm hỏng dữ liệu định danh kỹ thuật.

### 2.2.2. Chuẩn hóa cấu trúc (`LogNormalizer`)
Từ thông điệp đã làm sạch (`sanitized_message`), `LogNormalizer` thực hiện:
- **Quy đổi dấu thời gian:** đưa mọi định dạng ISO-8601 (bao gồm UTC `Z` hoặc naive datetime) về múi giờ chuẩn Việt Nam `UTC+7` (`VN_TZ`).
- **Chuẩn hóa mức độ nhật ký:** ánh xạ các biến thể (`WARNING` → `WARN`, `ERR` → `ERROR`, `FATAL` → `CRITICAL`) về tập 5 mức chuẩn `{DEBUG, INFO, WARN, ERROR, CRITICAL}`.
- **Trích xuất thuộc tính có cấu trúc (`attributes`):** bóc tách các cặp `key=value` và mã trạng thái `HTTP <code >` kèm ép kiểu an toàn (`int`, `float`, `bool`, `str`), giữ nguyên kiểu chuỗi cho token đã che mờ `<MASKED_...>` và các mã có chữ số `0` đứng đầu.

---

## 2.3. Cơ sở Thuật toán Trích xuất Mẫu Nhật ký `Drain3`

Nhật ký hệ thống là dữ liệu bán cấu trúc, trong đó mỗi dòng thường gồm phần khung bất biến (*template*) và các tham số biến thiên theo từng yêu cầu (`latency_ms`, `trace_id`, địa chỉ IP, mã lô xử lý). Việc dùng trực tiếp chuỗi văn bản làm đầu vào cho học máy sẽ gây bùng nổ chiều đặc trưng.

Đề tài sử dụng thuật toán **Drain (Fixed-Depth Parse Tree)** thông qua thư viện `Drain3` với cấu hình độ sâu cây `depth = 4`, ngưỡng tương đồng $\theta = 0.5$ (`drain_sim_th = 0.5`), độ rẽ nhánh tối đa `max_children = 100` và tối đa `1024` cụm. Khi một thông điệp đã tách từ gồm $n$ token đi vào cây:

1. **Tiền xử lý ẩn tham số động (`MaskingInstruction`):** Chuyển các định danh biến thiên (`UUID`, `tr-\d+`, `UNIT_*`/`BATCH_*`, địa chỉ IP, đơn vị thời gian `ms/us/s`, tỷ lệ `a/b`, số đo thuộc tính) thành ký hiệu đại diện (`<TRACE_ID>`, `<ENTITY_ID>`, `<DURATION>`, `<RATIO>`, `<NUM>`), đồng thời giữ lại nguyên vẹn các tín hiệu lỗi cốt lõi như `status=200`, `HTTP 504`, `HTTP 502`, `FATAL:`, `PoolTimeoutException:`, `SignatureVerificationError:`.
2. **Duyệt cây độ sâu cố định:** Tầng 1 phân nhánh theo độ dài câu ($n$), tầng 2 và tầng 3 phân nhánh theo các token đầu (bỏ qua ký tự đại diện) để thu hẹp nhanh tập cụm ứng viên về $O(1)$.
3. **Tính độ tương đồng chuỗi token:** So sánh chuỗi đã tiền xử lý $S$ với mẫu cụm ứng viên $T$ có cùng độ dài $n$:

$$\text{simSeq}(S, T) = \frac{\sum_{i=1}^{n} \mathbb{I}(S_i = T_i)}{n}$$

Nếu $\text{simSeq}(S, T) \ge \theta$, thông điệp được gán vào cụm `Txxxx` và các vị trí khác nhau được tổng quát hóa thành `<*>`; ngược lại hệ thống tạo cụm mới và lưu snapshot cây trạng thái ra tệp cục bộ (`data/drain3_state.bin`).

> **Kết quả kiểm chứng bước đầu (Giai đoạn 1):** Khi đưa `200` bản ghi tổng hợp từ cả `5` kịch bản của bộ giả lập (`normal`, `db_pool_exhaustion`, `auth_keystore_error`, `redis_oom_eviction`, `query_upstream_timeout`) qua `LogIngestionPipeline`, hệ thống gom gọn ổn định thành đúng **17 mẫu chuẩn hóa (`T0001`–`T0017`)** với `0` trường hợp rò rỉ CCCD hay khóa bí mật.

---

## 2.4. Lưu trữ Tập trung, Bộ đệm Cửa sổ Trượt và Mô hình Học máy (Giai đoạn 2)

### 2.4.1. Lưu trữ tối ưu chuỗi thời gian và bộ đếm cửa sổ trượt
- **PostgreSQL 16 (Alpine):** Quản lý 4 bảng cốt lõi (`services`, `log_templates`, `log_records`, `incidents`) qua `SQLAlchemy` và `Alembic`. Bảng `log_records` sử dụng khóa chính `BIGSERIAL`, cột thuộc tính `JSONB`, các chỉ mục B-Tree ghép theo `(service, timestamp)`, `(level, timestamp)`, `(template_id, timestamp)` kết hợp chỉ mục **BRIN (*Block Range Index*)** trên cột `timestamp` nhằm giảm mạnh dung lượng chỉ mục khi dữ liệu nhật ký tăng trưởng tuyến tính theo thời gian.
- **Redis 7 (Alpine) – `SlidingWindowStore`:** Duy trì các xô đếm theo từng phút UTC với thời gian sống `TTL = 7200` giây (`HINCRBY` + `SADD` + `EXPIRE` trong một pipeline), cho phép truy vấn tức thời tổng số log, phân bố mức độ, phân bố mã mẫu và tỷ lệ lỗi:

$$\text{error\_rate}(s, W) = \frac{\sum_{b \in W} \left( C_{\text{ERROR}}(s, b) + C_{\text{CRITICAL}}(s, b) \right)}{\max\left(1,\; \sum_{b \in W} C_{\text{total}}(s, b)\right)}$$

### 2.4.2. Định hướng lõi Học máy & Tương quan Sự kiện (Giai đoạn 2)
Từ vector đặc trưng trượt trích xuất trên mỗi cửa sổ $W$ của từng dịch vụ (tốc độ log/phút, `error_rate`, số lượng mẫu mới, entropy phân bố mẫu, độ trễ trung vị/P95 từ `attributes`), lõi ML thực hiện 3 tác vụ:
1. **Phát hiện bất thường (`Isolation Forest` + ngưỡng thống kê thích nghi):** Cô lập các cửa sổ vận hành lệch chuẩn dựa trên chiều dài đường dẫn trung bình trong rừng cây phân chia ngẫu nhiên, chạy thuần CPU trong vài mili-giây.
2. **Phân loại nhóm lỗi (`LightGBM` kết hợp tập luật đặc trưng mẫu):** Phân loại vào các `ErrorCategory` chuẩn (`DB_POOL_EXHAUSTION`, `UPSTREAM_TIMEOUT`, `AUTH_FAILURE`, `RESOURCE_SATURATION`, `NETWORK_ERROR`).
3. **Tương quan sự kiện theo cửa sổ thời gian (`Temporal Event Correlation`):** Gom nhóm các dịch vụ cùng phát sinh `AnomalyEvent` trong một khung thời gian liền kề thành một hồ sơ `Incident` ứng viên để chuyển sang tầng RCA.

---

## 2.5. Đồ thị Phụ thuộc Dịch vụ và Thuật toán Khoanh vùng Lỗi gốc (`RCA Engine`)

Hệ thống mô hình hóa kiến trúc vi dịch vụ dưới dạng đồ thị có hướng $G = (V, E)$ bằng thư viện `NetworkX`, đọc từ nguồn cấu hình duy nhất [service_topology.yaml](../config/service_topology.yaml). Trong đó, mỗi đỉnh $v \in V$ là một dịch vụ và mỗi cạnh có hướng $(u, v) \in E$ biểu thị quan hệ `caller` ($u$) gọi tới `callee` ($v$). Khi dịch vụ hạ nguồn $v$ gặp sự cố, lỗi sẽ lan truyền ngược theo hướng $v \leadsto u$.

Cho tập các dịch vụ đang ghi nhận bất thường đã được chuẩn hóa trong đồ thị $A \subseteq V$. Với mỗi ứng viên $s \in A$:
- Tập các dịch vụ hạ nguồn (bao gồm **phụ thuộc bắc cầu đa tầng**, *transitive descendants*) cũng đang bất thường:

$$D_A(s) = \text{descendants}_G(s) \cap A$$

- Tập các dịch vụ thượng nguồn (*ancestors*) bị ảnh hưởng tiềm tàng (**Phạm vi ảnh hưởng – `blast_radius`**) và tập thượng nguồn đã thực sự phát sinh lỗi (**`impacted_services`**):

$$\text{blast\_radius}(s) = \text{ancestors}_G(s), \qquad \text{impacted\_services}(s) = \text{ancestors}_G(s) \cap A$$

Thuật toán `ServiceDependencyGraph.rank_root_cause_candidates()` xếp hạng ứng viên theo bộ khóa ưu tiên tăng dần:

$$\text{Key}(s) = \big(\; |D_A(s)|,\; -|\text{impacted\_services}(s)|,\; -|\text{blast\_radius}(s)|,\; \text{name}(s) \;\big)$$

Cách tiếp cận bắc cầu đa tầng này giải quyết triệt để trường hợp dịch vụ trung gian (như `query-service`) chưa kịp đẩy log lỗi hoặc bị mất log trong sự cố: dịch vụ hạ nguồn nằm ở đáy chuỗi lan truyền (`core-database`, $|D_A| = 0$) vẫn được ưu tiên xếp hạng gốc sự cố cao hơn dịch vụ tầng biên (`api-gateway`).

---

## 2.6. Kiến trúc Tích hợp Mô hình Ngôn ngữ Lớn Nội bộ (Giai đoạn 3)

Để bảo đảm ràng buộc phần cứng RAM 16GB không GPU rời và tránh rủi ro ảo giác trên dữ liệu thô, hệ thống áp dụng nguyên tắc **không đưa dòng log thô trực tiếp vào LLM**. Phân hệ `llm_advisor/` ở Giai đoạn 3 chỉ được kích hoạt **bất đồng bộ** sau khi lõi ML và RCA đã gom gọn thành một hồ sơ `Incident` có cấu trúc:

```mermaid
flowchart LR
    INC["Hồ sơ Incident đã gom gọn"] --> RET["Tra cứu SOP/Runbook (Metadata + BM25 / Embedding INT8)"]
    RET --> PROMPT["Ngữ cảnh nén + Quy trình chuẩn (SOP-001..004)"]
    PROMPT --> GGUF["Local LLM lượng tử hóa (GGUF Q4_K_M trên CPU)"]
    GGUF --> OUT["Giải thích nguyên nhân & Đề xuất bước khắc phục"]
```

---

## 2.7. Bộ Tiêu chí Đánh giá Thực nghiệm

Hiệu quả toàn hệ thống ở Giai đoạn 2 và Giai đoạn 3 được đánh giá dựa trên 5 nhóm chỉ số định lượng:

1. **An toàn Bảo mật & Chất lượng Khai phá (Trụ cột 1):**
   - Tỷ lệ che mờ PII/Secret (`Masking Recall`) trên bộ dữ liệu kiểm thử chứa CCCD 12 số, JWT, Opaque Bearer, mật khẩu JSON: mục tiêu `100%`.
   - Độ chính xác bóc tách mẫu `Drain3` (*Grouping Accuracy*) và tính nhất quán qua các kịch bản sự cố.
2. **Độ chính xác Phát hiện Bất thường & Phân loại Lỗi (Trụ cột 2):**
   - Các chỉ số $\text{Precision}$, $\text{Recall}$ và $\text{F1-score}$ trên tập kịch bản sự cố có nhãn chuẩn trong `simulator/scenarios.yaml`.
3. **Độ chính xác Khoanh vùng Lỗi gốc (Trụ cột 3):**
   - Chỉ số **Top-1 RCA Accuracy** (tỷ lệ xếp đúng `root_cause_service` ở vị trí số 1) và **Top-3 RCA Accuracy**, kể cả trong kịch bản thiếu log ở dịch vụ trung gian.
4. **Hiệu năng & Tiêu thụ Tài nguyên (Ràng buộc phần cứng):**
   - Thông lượng thu thập và xử lý (`Throughput EPS` – *Events Per Second*), độ trễ API phân vị thứ 95 (`P95 Latency`), và tổng mức tiêu thụ RAM của toàn bộ ngăn xếp dịch vụ dưới ngưỡng giới hạn 16GB của máy phát triển.
5. **Chất lượng Tư vấn Sự cố (Giai đoạn 3):**
   - Độ chính xác truy xuất đúng mã quy trình (`Runbook Top-1 Hit Rate`) và thời gian sinh tóm tắt sự cố bằng Local LLM nội bộ.
