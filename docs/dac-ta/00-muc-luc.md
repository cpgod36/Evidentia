# Đặc tả lõi demo Evidentia: mục lục

Bản 1, hoàn tất 01/12/2026. Căn cứ: [`thiet-ke.md`](../thiet-ke.md). Chỗ nào đặc tả và thiết kế nói khác nhau thì thiết kế thắng, trừ những mục được ghi rõ là "quyết định của đặc tả".

## Lõi demo gồm gì

Lõi demo là phần nhỏ nhất của kiến trúc mà chạy trọn được một vòng: dữ liệu vào sổ, AI phát hiện, AI điều tra, AI bị phản biện và kiểm, hồ sơ tới tay người, người quyết.

| Trong lõi demo | Ngoài lõi demo |
| --- | --- |
| Sổ sự kiện, phong bì, `as_of`, ngăn điều tra và khóa | Mở lại vụ đã đóng khi dữ liệu nền bị sửa (`data_revision`) |
| Đồ thị và `FUNDED_BY` | Đính chính liên tổ chức sau T+168 giờ, hủy khóa bản phát hành |
| Công cụ, claim có kiểu, bộ kiểm | Điều tra liên tổ chức (chỉ giữ lược đồ sự kiện) |
| Vòng đời vụ, ngân sách, phản biện | Phép đo Δ của luận điểm kiến trúc; ablation `as_of` |
| Hàm quyết định, override, hàm g | Vòng học: đề xuất mẫu và luật mới (chỉ giữ lược đồ sự kiện) |
| Gói Ponzi, kể cả Ponzi giả dạng hụi; hụi thật và hụi online; một kiểu không có trong gói nào | Gói cờ bạc, trốn thuế, tín dụng đen |
| Niêm phong, trần tỷ lệ dân số, rào chắn chống lạm dụng | Cảnh báo người dùng trước khi chuyển tiền (chỉ giữ lược đồ sự kiện) |
| Cổng ra và phép chiếu cho model | |

Khi `EvidenceRevalidated` xảy ra trên vụ **đang mở**, nó thuộc lõi demo. Chỉ việc mở lại vụ **đã đóng** nằm ngoài.

## Các phần

| Phần | Nội dung | Trạng thái |
| --- | --- | --- |
| 1 | [Sự kiện, phong bì và sổ](01-su-kien-va-phong-bi.md), kèm [danh mục máy đọc được](danh-muc-su-kien.yaml) | Đã duyệt 30/11 |
| 2 | [Đồ thị, phép chiếu, gộp danh tính và `FUNDED_BY`](02-do-thi-va-funded-by.md) | Đã duyệt 30/11 |
| 3 | [Công cụ, claim, vị từ, bộ kiểm, chống chèn lệnh](03-cong-cu-claim-bo-kiem.md) | Đã duyệt 30/11 |
| 4 | [Vòng đời vụ, ngân sách, lỗi và nối phiên](04-vong-doi-vu.md), kèm [bảng chuyển trạng thái](may-trang-thai.yaml) | Đã duyệt 30/11 |
| 5 | [Hàm quyết định: override, phép thử bắt buộc, phán quyết phản biện, hàm g, thứ tự giả thuyết](05-ham-quyet-dinh.md) | Đã duyệt 30/11 |
| 6 | [Tầng phát hiện, định dạng gói, gói Ponzi, các ca hụi, kiểu chưa có trong gói](06-phat-hien-va-goi.md), kèm [tệp gói](goi-ponzi.yaml) | Đã duyệt 30/11 |
| 7 | [Niêm phong, trần dân số, cớ yếu, rút người, ai cần người thứ hai](07-niem-phong-tran-nguoi.md) | Đã duyệt 30/11 |
| 8 | [Cổng ra, phép chiếu cho model, nhật ký cổng](08-cong-ra.md) | Đã duyệt 01/12; thêm 8.E, 8.D ngày 02/12 |
| 9 | [Hồ sơ, hành động, duyệt, đóng vụ](09-ho-so-hanh-dong-dong-vu.md) | Đã duyệt 01/12 |
| 10 | [Kịch bản giả lập với kết quả kỳ vọng và bộ nghiệm thu](10-kich-ban-va-nghiem-thu.md), kèm [tệp kịch bản](kich-ban.yaml) | Đã duyệt 01/12 |
| 11 | [Dấu hiệu của Cờ bạc, Trốn thuế, Tín dụng đen](11-dau-hieu-ba-loai.md), ngoài lõi demo; kèm [bốn hồ sơ mẫu](../ho-so-mau.md) | Dấu hiệu đã duyệt 01/12, chưa có tệp gói |
| 12 | [Giao diện người duyệt, bảng điều khiển demo, chế độ trực tuyến, API](12-giao-dien-va-api.md) | Viết 02/12, chờ duyệt |

## Quy ước

- **Phải**, **không được**: bắt buộc, có test. **Nên**: khuyến nghị, không có test.
- Luật đánh số theo phần: `1.W3` là luật ghi số 3 của phần 1. Test đánh số `1.T3`. Quyết định của đặc tả đánh số `1.Q3`.
- Số nào là tham số thì viết kèm tên trong bộ chính sách, dạng `policy.ten_tham_so`. Số khởi điểm không được viết cứng trong mã.
- Đặc tả không chọn công nghệ lưu trữ hay ngôn ngữ lược đồ. Ký hiệu kiểu dữ liệu là trung lập, dịch được sang JSON Schema, Avro hay Protobuf.
