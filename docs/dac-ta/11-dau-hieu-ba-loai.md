# Phần 11. Dấu hiệu của ba loại: Cờ bạc, Trốn thuế, Tín dụng đen

Dấu hiệu và ngưỡng khởi điểm cho ba loại chưa có gói. Đã duyệt 01/12/2026 ở mức nội dung.

**Phạm vi.** Ba gói này nằm ngoài lõi demo (xem [mục lục](00-muc-luc.md)); mô phỏng chỉ dựng hồ sơ mẫu của chúng ([bốn hồ sơ mẫu](../ho-so-mau.md)). Phần này chưa có tệp gói, công thức đo chi tiết, test, hay chạy thử như gói Ponzi ở phần 6. Mọi ngưỡng là tham số của gói, tổ chức chỉnh được, không viết cứng trong mã.

Cột "Hồ sơ mẫu" ghi giá trị đo trong hồ sơ mẫu tương ứng và kết quả.

## 1. Cờ bạc (#0143)

Câu hỏi chính: đây là nhà cái, hay một dịch vụ nạp tiền hợp pháp? Hình riêng của hồ sơ: lưới giờ và ngày.

| Dấu hiệu | Mức đáng ngờ | Hồ sơ mẫu |
| --- | --- | --- |
| Nhiều người nạp khoản nhỏ | Từ 50 người | 140 người: Có |
| Nạp nhiều về đêm (22 giờ đến 6 giờ) | Từ 40% số lần nạp | 68%: Có |
| Trả lại cho chính người nạp | Từ 50% tiền nạp | 80%: Có |
| Nạp ngay trước trận đấu | Từ 50% số lần nạp (trong 90 phút trước trận; ngẫu nhiên khoảng 31%) | 71%: Có |
| Người nạp cũng là người nhận | Từ 50% số người nạp | 69%: Có |
| Số tiền tròn | Từ 60% số lần nạp | 92%: Có |
| Thu qua nhiều tài khoản | Từ 3 tài khoản | 2: Không |
| Cửa hàng không kinh doanh thật | Cần tiền nhập hàng ở tổ chức khác | Chưa đủ dữ liệu |

Khả năng hợp pháp phải xét: ví nạp trò chơi, cửa hàng bán thẻ, đại lý thu hộ.

Hành động: báo cáo giao dịch đáng ngờ, tạm hạn chế. Số tiền chính: phần người chơi đã mất (tính trên người lỗ, không bù trừ với người lời).

## 2. Trốn thuế (#0144)

Câu hỏi chính: đây có phải doanh thu bán hàng không đi qua tài khoản kinh doanh? Hình riêng: hai cột mỗi tuần, tài khoản cá nhân và tài khoản kinh doanh.

| Dấu hiệu | Mức đáng ngờ | Hồ sơ mẫu |
| --- | --- | --- |
| Nhiều khách trả vào tài khoản cá nhân | Từ 100 khách | 2.150 khách: Có |
| Cao hơn tài khoản kinh doanh | Từ 3 lần | 9 lần: Có |
| Khách cũ chuyển sang tài khoản cá nhân | Từ 30% khách cũ | 46%: Có |
| Một bên tăng, một bên giảm | Chưa đặt ngưỡng số | Cá nhân tăng 40%, kinh doanh giảm 34%: Có |
| Rút về chủ trong ngày | Từ 70% tiền bán hàng | 92%: Có |
| Khách trả theo giờ mở cửa | Từ 70% số lần trả | 88%: Có |
| Chia cho nhiều người đứng tên | Chưa đặt ngưỡng số | Một người đứng tên: Không |
| Thấp hơn mức đã khai thuế | Cần tờ khai, tổ chức không có | Chưa đủ dữ liệu |

Trước khi đo phải bỏ tiền từ người thân, tiền hoàn và tiền tự chuyển.

Khả năng hợp pháp phải xét: bán hộ hoặc gom đơn, tiền vay hoặc bán tài sản, đã khai thuế đầy đủ.

Hành động: chỉ báo cáo giao dịch đáng ngờ. Không cảnh báo, không hạn chế, vì không có người bị hại trực tiếp. Số tiền gọi là "dòng tiền bất thường" (phần 9 mục 1.3).

## 3. Tín dụng đen (#0145)

Câu hỏi chính: đây có phải cho vay không, và lãi thực tế là bao nhiêu? Hình riêng: từng khoản vay với số đã nhận và số đã trả.

| Dấu hiệu | Mức đáng ngờ | Hồ sơ mẫu |
| --- | --- | --- |
| Cho nhiều người vay | Từ 20 người | 100 người: Có |
| Khoản vay nhỏ (dưới 10 triệu) | Từ 80% số khoản | 100%: Có |
| Trả lại hằng ngày | Từ 60% người vay | 100%: Có |
| Lãi vượt mức tham chiếu | Trên 100% một năm, cộng đơn giản | Hơn 1.200%: Có |
| Người vay chưa quen nhóm | Từ 60% người vay | 88%: Có |
| Vay mới trả khoản cũ | Chưa đặt ngưỡng số | Không có trường hợp nào: Không |
| Đổi tài khoản thu liên tục | Chưa đặt ngưỡng số | Một tài khoản: Không |
| Trừ phí trước | Chỉ thấy số tiền thực nhận | Chưa đủ dữ liệu |

Mức tham chiếu 100% một năm là giả định cấu hình được, không phải giới hạn của thiết kế.

Khả năng hợp pháp phải xét: công ty tài chính được cấp phép, bán hàng trả góp, cho người quen vay.

Hành động: báo cáo giao dịch đáng ngờ, cảnh báo người sắp nhận tiền vay, tạm hạn chế. Cảnh báo theo điều kiện ở phần 9 mục 2.4.

## 4. Còn phải làm

1. Đặt ngưỡng số cho bốn dấu hiệu ghi "chưa đặt ngưỡng số".
2. Chọn dấu hiệu lõi của từng loại (như I1 và I2 của gói Ponzi) và trọng số.
3. Viết công thức đo chính xác, tệp gói và test cho từng loại.
