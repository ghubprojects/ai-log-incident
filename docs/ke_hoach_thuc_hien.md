# KẾ HOẠCH THỰC HIỆN ĐỀ TÀI (06 THÁNG)

- **Tên đề tài:** Ứng dụng trí tuệ nhân tạo (AI) trong phân tích nhật ký hệ thống và hỗ trợ xử lý sự cố.
- **Đơn vị công tác:** Tổ Kỹ thuật – Trung tâm Dữ liệu quốc gia về dân cư (C06).

---

## I. MỤC TIÊU VÀ NỘI DUNG TRỌNG TÂM
- Xây dựng phân hệ máy chủ thực hiện thu thập, chuẩn hóa, lưu trữ và xử lý tập trung dữ liệu nhật ký hệ thống (log) từ các dịch vụ công nghệ thông tin.
- Xây dựng các mô hình học máy (Machine Learning) phục vụ phát hiện bất thường, phân loại lỗi và phân tích mối tương quan giữa các sự kiện kỹ thuật.
- Thiết lập cơ chế tự động khoanh vùng dịch vụ có khả năng gây lỗi gốc, xác định phạm vi các dịch vụ liên quan bị ảnh hưởng và nhận diện nguyên nhân nghi ngờ.
- Xây dựng giao diện giám sát, cảnh báo và hiển thị kết quả phân tích sự cố; trên cơ sở hoàn thiện lõi phân tích bằng học máy, tiếp tục nghiên cứu tích hợp mô hình ngôn ngữ lớn (LLM) vận hành nội bộ nhằm giải thích nhật ký lỗi, tổng hợp nguyên nhân và đề xuất hướng xử lý theo tài liệu kỹ thuật.

---

## II. TIẾN ĐỘ THỰC HIỆN CHI TIẾT

### 1. Giai đoạn 1 (Tháng thứ 01 – Tháng thứ 02): Khảo sát hiện trạng, thiết kế kiến trúc và xây dựng phân hệ xử lý nhật ký hệ thống
- [ ] Khảo sát đặc thù dữ liệu nhật ký của các hệ thống, các kịch bản sự cố lan truyền và thiết kế kiến trúc tổng thể, mô hình cơ sở dữ liệu.
- [ ] Xây dựng phân hệ xử lý trung tâm đáp ứng yêu cầu thu thập, lọc ẩn thông tin nhạy cảm, chuẩn hóa cấu trúc và lưu trữ tập trung dữ liệu nhật ký.
- [ ] Thiết lập môi trường thử nghiệm giả lập đa dịch vụ phục vụ kiểm thử kỹ thuật và hoàn thiện dự thảo phần tổng quan, cơ sở phương pháp của báo cáo (Chương 1, Chương 2).

### 2. Giai đoạn 2 (Tháng thứ 03 – Tháng thứ 04): Xây dựng lõi phân tích học máy, cơ chế khoanh vùng sự cố và giao diện giám sát
- [ ] Nghiên cứu, cài đặt các thuật toán học máy phát hiện bất thường, phân loại nhóm lỗi và phân tích mối tương quan giữa các sự kiện theo trình tự thời gian.
- [ ] Xây dựng cơ chế khoanh vùng dịch vụ có khả năng phát sinh lỗi gốc, xác định các dịch vụ liên quan và suy luận nguyên nhân gây sự cố.
- [ ] Phát triển giao diện theo dõi trực quan, cảnh báo sớm, hiển thị kết quả phân tích sự cố và hoàn thiện dự thảo phần phân tích, thiết kế, xây dựng hệ thống của báo cáo (Chương 3, Chương 4).

### 3. Giai đoạn 3 (Tháng thứ 05 – Tháng thứ 06): Nghiên cứu tích hợp mô hình ngôn ngữ nội bộ, tổ chức thực nghiệm và hoàn thiện hồ sơ đánh giá
- [ ] Nghiên cứu tích hợp mô hình ngôn ngữ lớn vận hành độc lập trong mạng nội bộ kết hợp tài liệu kỹ thuật để giải thích nhật ký lỗi và đề xuất quy trình khắc phục.
- [ ] Tổ chức thực nghiệm trên các kịch bản sự cố giả lập, đánh giá độ chính xác, tối ưu hiệu năng xử lý và đóng gói phần mềm vận hành độc lập (không phụ thuộc kết nối Internet).
- [ ] Hoàn thiện báo cáo tổng kết đề tài (Chương 5, Chương 6), tài liệu hướng dẫn quản trị vận hành và bộ tài liệu, chương trình trình diễn thực nghiệm báo cáo trước Hội đồng đánh giá.
