# Công cụ cho bản demo Evidentia

Đội Urus. Đề xuất 01/12/2026, **duyệt 02/12/2026**. Từ 02/12 chia việc với Long theo [phan-cong.md](phan-cong.md); frontend luôn do Cao làm.

Phạm vi: một tổ chức tài chính cài Evidentia, dữ liệu tổng hợp, agent tự chạy, người duyệt quyết định. Căn cứ: [đặc tả lõi demo](dac-ta/00-muc-luc.md), riêng giao diện và chế độ trực tuyến ở [phần 12](dac-ta/12-giao-dien-va-api.md).

**Tóm tắt:** Python làm lõi, SQLite làm sổ, vòng lặp agent tự viết, Gemini miễn phí làm model ngoài, Ollama làm model trong, React cho màn người duyệt, máy ảo miễn phí của Azure for Students để chạy trực tuyến. Ngân sách: 0 đồng.

Cột "Máy Cao" ghi tình trạng kiểm ngày 01/12. Thư viện Python ghi "Thêm vào dự án" thì uv tải về khi tạo kho mã, kể cả khi máy đã có bản cài chung.

## 1. Lõi

| Việc | Công cụ | Vì sao | Đặc tả | Máy Cao |
| --- | --- | --- | --- | --- |
| Ngôn ngữ | Python 3.12 | Một ngôn ngữ cho cả lõi; bản mô phỏng đã viết bằng Python | Tất cả | Có, 3.12.9 |
| Quản lý gói | uv | Khóa đúng phiên bản thư viện trên hai máy | Tất cả | Có, 0.13.5 |
| Kiểm dữ liệu sự kiện | Pydantic, sinh từ `danh-muc-su-kien.yaml` | YAML là nguồn duy nhất, không chép tay 64 sự kiện | 1 | Thêm vào dự án |
| Đọc YAML | PyYAML | Máy trạng thái, gói, kịch bản, chính sách đều là YAML | 1, 4, 6, 10 | Thêm vào dự án |
| Sổ sự kiện | SQLite (có sẵn trong Python) | Ghi lô nguyên tử, không phải cài máy chủ; đổi sang PostgreSQL sau cùng giao diện | 1 | Có, 3.45.3 |
| Mã hóa, HMAC, hủy khóa | cryptography | AES-GCM theo khóa từng vụ; kho khóa ở tệp riêng | 1, 7, 8 | Thêm vào dự án |
| Đồ thị và `FUNDED_BY` | Python thuần | Tiền là số nguyên, tính lại ra đúng `output_hash` | 2 | Không cần cài |
| Công cụ, bộ kiểm, hàm quyết định | Python thuần | Phải tất định, không dùng AI | 3, 5 | Không cần cài |
| Tầng điều phối | Python thuần, đọc `may-trang-thai.yaml` | Đánh thức agent theo đồng hồ và sự kiện, không cần người nhắc | 4 | Không cần cài |
| Cài đặt thứ hai của vị từ | SQL trên DuckDB | Viết khác cách, bởi người khác, để khó trùng lỗi | 10.N1 | Thêm vào dự án |

## 2. Thế giới giả lập

| Việc | Công cụ | Vì sao | Đặc tả | Máy Cao |
| --- | --- | --- | --- | --- |
| Sinh khách hàng, dòng tiền, ca gian lận | Python thuần, bộ số ngẫu nhiên có seed | Cùng seed thì sổ giống từng byte; không dùng LLM | 10.S1–S8 | Không cần cài |
| Đồng hồ giả lập | Python thuần | Điều khiển mọi thành phần, tua nhanh được | 10.S7 | Không cần cài |
| Người duyệt giả lập | Kịch bản viết sẵn | Kết quả nghiệm thu không đổi theo model | 10 mục 2.3 | Không cần cài |
| Đáp án | Kho mã thứ hai, chốt băm trước khi chạy | Agent không đọc được đáp án | 10.S5 | Chưa tạo |

## 3. AI

| Việc | Công cụ | Vì sao | Chi phí | Tình trạng |
| --- | --- | --- | --- | --- |
| Vòng lặp agent | Tự viết bằng Python | Cổng ra phải tự dựng lời gửi, nên khung agent có sẵn không hợp | 0 | Chưa viết |
| Cổng ra | Tự viết, mỗi hãng một bộ nối | Mặc định đóng; đổi model bằng chính sách, không sửa lõi | 0 | Chưa viết |
| Nghiệm thu chính | 4 model giả: luôn im, ngẫu nhiên đúng lược đồ, đối kháng, ghi lại | Kiểm rào chắn mà không tốn tiền và không phụ thuộc AI giỏi hay dở | 0 | Chưa viết |
| Điều tra, phản biện, phân loại cảnh báo | Gemini API miễn phí: `gemini-3.8-flash` hoặc `gemini-3.5-flash-lite`, qua `google-genai` | Miễn phí, Việt Nam được hỗ trợ | 0 | Chưa có khóa; hạn mức ngày chưa biết |
| Dự phòng khi Gemini hết lượt | Claude Haiku 5.5 qua `anthropic` | Khoảng 0,05–0,07 USD một vụ ở mức trần ngân sách (ước tính) | 0; cân nhắc khoảng 5 USD sau khi lõi đạt lớp C, chỉ nếu Gemini miễn phí không đủ để ghi băng | Chưa nạp |
| Lấy số tốt nhất | Claude Opus 5.5 | Mạnh hơn, đắt hơn: khoảng 2 USD một vụ ở mức trần (ước tính) | Ngoài ngân sách | Không dùng |
| Chạy model trong | Ollama | Việc chỉ được chạy trong tổ chức | 0 | Có, 0.40.19 |
| Vụ niêm phong, lượt an toàn | `gpt-oss:20b` trên máy Cao | Chậm nhưng ngân sách cho tới 24 giờ | 0 | Đã tải, đã đo |
| Phân loại nội dung chuyển khoản, trả lời người duyệt | Đề xuất `qwen3.5:9b` (đúng nhất); `gemma4:e2b` khi cần nhanh | Nhiều lượt, mỗi lượt ngắn | 0 | Đã đo trên CPU, xem mục 7 |

## 4. Giao diện

| Việc | Công cụ | Vì sao | Máy Cao |
| --- | --- | --- | --- |
| Máy chủ | FastAPI, uvicorn | Cùng Python với lõi | Thêm vào dự án |
| Màn người duyệt | React, Vite, TypeScript, dựng sẵn thành tệp tĩnh do FastAPI phát | Hồ sơ bốn bước, thành phố, Evi, Bỏ thử, bảng điều khiển demo; nhiều tương tác. Máy chủ không cần Node | Node có, 25.8.2; chưa tạo dự án |
| Vẽ dòng tiền, thành phố | SVG tự vẽ như bản mô phỏng; Cytoscape.js chỉ khi cần bố cục tự động | Bản mô phỏng đã có hình đã chốt | Thêm vào dự án khi cần |

Không có khung chat. Người dùng chỉ duyệt hồ sơ; ô hỏi lại trên hồ sơ là tùy chọn. Giao diện không tính gì, chỉ gọi API (12.G1). Mã bản mô phỏng ở `mo-phong/` để đối chiếu hình, không chép logic tính sang React.

### Chạy trực tuyến (chốt 02/12)

| Việc | Công cụ | Vì sao | Tình trạng |
| --- | --- | --- | --- |
| Máy chủ | Azure for Students: máy ảo B2ats v2 (2 lõi, 1 GB RAM), vùng Southeast Asia | Gói sinh viên có 750 giờ máy ảo miễn phí mỗi tháng và 100 USD dự phòng, không cần thẻ. Không đổi cỡ máy: cỡ ngoài danh sách miễn phí bị tính tiền ngay | Chờ Cao đăng ký bằng email trường |
| Dự phòng | Render, gói miễn phí | Không cần thẻ; nhưng 512 MB RAM, ngủ sau 15 phút, mất dữ liệu khi khởi động lại | Chỉ dùng nếu Azure không duyệt kịp |
| HTTPS | Caddy | Tự lấy chứng chỉ | Thêm khi tạo máy |
| Chế độ chạy | Mỗi người xem một thế giới riêng; mặc định model "ghi lại"; Gemini trực tiếp có hạn mức; không có model trong trên máy chủ | Phần 12 mục 4.2 | |
| An toàn | Chỉ đăng nhập SSH bằng khóa; chỉ mở cổng web; khóa Gemini trong biến môi trường | 8.Q12, 12.O9 | |

### Bảng màu: Đêm xanh than (chốt 01/12)

Chỉ có nền tối. Lớp nền, viền và chữ phụ lấy từ dòng "Financial Dashboard" (dark) của skill UI UX Pro Max. Các màu trạng thái do nhóm chọn. Font chữ là Fira Sans; số tiền và mã dùng Fira Code. Tương phản tính theo WCAG trên nền trơn: trên nền, bề mặt và nổi; riêng hai dòng chữ chính và chữ phụ tính thêm lớp đang chọn.

| Tên trong code | Mã màu | Dùng cho | Tương phản |
| --- | --- | --- | --- |
| `--nen` | #020617 | Nền trang | |
| `--be-mat` | #0E1223 | Hồ sơ, hàng đợi, ngăn kéo bằng chứng | |
| `--noi` | #1A1E2F | Di chuột, menu, hộp thoại | |
| `--chon` | #1E293B | Hàng hoặc nút đồ thị đang mở | |
| `--vien` | #334155 | Viền chia khối, chỉ để trang trí | 1,9:1 |
| `--vien-nhap` | #64748B | Viền ô nhập, nút phụ, viền đứt vùng mù | 3,5–4,2:1 |
| `--chu` | #E2E8F0 | Chữ chính, số tiền | 11,9–16,4:1 |
| `--chu-phu` | #94A3B8 | Chữ phụ | 5,7–7,9:1 |
| `--chu-mo` | #7C8BA1 | Chữ mờ; không dùng trên `--chon` | 4,8–5,8:1 |
| `--tin-cay` | #60A5FA | Nút chính, liên kết, viền focus, "người kiểm khớp"; chữ trên nút là #020617 | 6,5–7,9:1 |
| `--dang-ngo` | #FBBF24 | Mẫu hình cần xem thêm, chưa phải kết luận | 9,9–12,1:1 |
| `--hop-phap` | #4ADE80 | Đã có giải thích hợp pháp | 9,5–11,6:1 |
| `--chua-pl` | #A78BFA | Mẫu hình chưa phân loại | 6,1–7,4:1 |
| `--su-co` | #F87171 | Lỗi hệ thống: hồ sơ dự phòng, hết ngân sách, model lỗi, thiếu chữ ký | 6,0–7,3:1 |
| `--ngoai` / `--ngoai-vien` | #1A1608 / #4A3F1E | Hộp chứa văn bản do người ngoài viết | chữ chính 14,7:1 |

Luật dùng màu:

- Màu không bao giờ đứng một mình. Trạng thái luôn có chữ và hình đi kèm: tam giác, vòng đứt, dấu tích, dấu chấm than.
- Đỏ chỉ dành cho lỗi hệ thống. Không bao giờ gắn đỏ lên người, tài khoản hay giao dịch.
- Số tiền giữ màu chữ chính. Vùng mù không tô màu, chỉ có viền đứt.
- Mỗi màn hình chỉ có một nút xanh dương. Trong code gọi màu theo tên vai trò, không viết thẳng mã màu.

## 5. Kiểm thử và làm việc chung

| Việc | Công cụ | Vì sao | Tình trạng |
| --- | --- | --- | --- |
| Test | pytest | 312 test của phần 1–9 và 22 test của phần 12 | Thêm vào dự án |
| Test sinh tự động | Hypothesis | Tự tìm đầu vào làm sai luật | Thêm vào dự án |
| Soát mã | ruff | Bắt lỗi và giữ một kiểu viết | Thêm vào dự án |
| Quản lý mã | Git, GitHub; hai kho riêng tư | Đáp án ở kho thứ hai | Git có, 2.53; chưa tạo kho |
| Chạy test tự động | GitHub Actions | Chỉ lớp A–C, không cần khóa API | Chưa tạo |
| Nối hai máy | Tailscale hoặc đường hầm SSH | Ollama mặc định không có mật khẩu, không được mở ra mạng chung | SSH có; Tailscale chưa cài |
| Viết mã, Cao | Claude Code (Pro) | Gói này không kèm tiền API | Có |
| Viết mã, Long (khi Long tham gia) | Codex (ChatGPT Plus) | Gói này không kèm tiền API. Long không làm frontend | Long có gói |

## 6. Quy tắc đi kèm

1. **Model là cấu hình.** Mỗi kết quả ghi rõ model nào tạo ra; số của Gemini Flash hay Haiku không nói thay cho Opus.
2. **Gemini miễn phí chỉ nhận dữ liệu tổng hợp.** Google dùng nội dung gửi lên để cải thiện sản phẩm và giữ 55 ngày để kiểm vi phạm. Cần một chính sách riêng cho demo; với chính sách thật, cổng ra phải từ chối.
3. **Việc chỉ chạy trong tổ chức không bao giờ chuyển ra ngoài.** Ollama tắt thì báo lỗi, không gọi Gemini thay.
4. **Khóa API chỉ để trong `.env`,** không đưa lên git, không dán vào chat.
5. **Người viết cài đặt thứ hai chỉ đọc đặc tả,** không đọc mã của bản đầu.

## 7. Còn chưa chắc

| Điều | Cách biết | Nếu xấu |
| --- | --- | --- |
| Hạn mức Gemini mỗi ngày (Google không công bố; một người dùng báo 20 lượt) | Xem AI Studio khi tạo khóa | Ghi băng rải trong nhiều ngày; chỉ khi vẫn thiếu mới cân nhắc Haiku, khoảng 5 USD |
| GPU máy Long: RTX 3050 6GB Laptop, driver 581.86; đã xác nhận 02/12 | Bảng đo GPU bên dưới | Ghi rõ phần chạy GPU/CPU của từng model |
| Model nhỏ nào hiểu nội dung chuyển khoản không dấu | Bảng đo bên dưới | Văn bản không chắc để `unknown` |
| Gemini Flash có gỡ đúng hụi online (K4) không | Chạy thật, công bố số | Công bố đúng như vậy |
| Lớp D của nghiệm thu: 14 kịch bản × 20 seed × 5 lượt = 1.400 lượt | Ngân sách | Báo cáo ghi rõ lớp D chưa đạt |

### Đo model trong, trên CPU máy Cao (01/12)

| Model | Tải về | Phân loại đúng | Công cụ, lời nhắc tiếng Việt | Công cụ, lời nhắc tiếng Anh | Giây mỗi câu phân loại |
| --- | --- | --- | --- | --- | --- |
| `gpt-oss:20b` | 13 GB | 49/60 | 6/10 | 4/10 | 5,6 |
| `qwen3.5:4b` | 3,3 GB | 45/60 | 9/10 | 10/10 | 2,5 |
| `bonsai-2:9b` | 3,2 GB | 44/60 | 8/10 | 10/10 | 8,2 (loại: chậm) |
| `gemma4:e2b` | 4,6 GB | 45/60 | 7/10 | 10/10 | 0,8 |
| `qwen3.5:9b` | 6,6 GB | 50/60 | 9/10 | 9/10 | 4,0 |

60 câu chuyển khoản, phần lớn không dấu, do đội tự viết và tự gán nhãn; 10 lời gọi công cụ, mỗi lời một lượt. Mẫu nhỏ, chỉ đủ để loại model kém, không đủ để công bố. Chưa đo điều tra nhiều bước. Kết quả GPU ở bảng kế tiếp.

### Đo model trong, trên GPU máy Long (02/12)

Máy: Intel Core i5-12450HX, RAM khả dụng cho hệ điều hành khoảng 15,7 GiB, RTX 3050 6GB Laptop
(6144 MiB), driver 581.86. Ollama 0.40.19, Python 3.12.16; máy cắm nguồn khi kiểm tra trước lượt đo.
Ollama chỉ nghe `127.0.0.1:11434`, tắt cloud, một model và một yêu cầu suy luận đồng thời.

Giữ nguyên [bộ đo](../do-model/README.md) của Cao: 60 câu phân loại rồi 10 bài công cụ mỗi ngôn ngữ,
không dùng `--tools`. Mỗi model một lượt. Câu phân loại đầu vẫn chấm điểm nhưng bỏ khỏi thời gian;
thời gian công cụ tính cả lời gọi đầu. Lượt `gpt-oss` bị người dùng tạm dừng được loại bỏ và đo lại toàn bộ.

| Model | Phân loại | JSON hỏng | Công cụ VI | Công cụ EN | Giây/câu phân loại |
| --- | --- | --- | --- | --- | --- |
| `qwen3.5:4b` | 44/60 | 0 | 9/10 | 10/10 | 0,5 |
| `gemma4:e2b` | 45/60 | 0 | 7/10 | 10/10 | 0,2 |
| `qwen3.5:9b` | 49/60 | 0 | 9/10 | 9/10 | 1,5 |
| `gpt-oss:20b` | 48/60 | 3 | 6/10 | 4/10 | 4,3 |
| `bonsai-2:9b` | 45/60 | 0 | 8/10 | 10/10 | 0,6 |

| Model | Mã model (12 ký tự đầu digest) | VRAM model do Ollama báo / toàn GPU, MiB | CPU + GPU quan sát được |
| --- | --- | --- | --- |
| `qwen3.5:4b` | `d8b0f5e9760c` | 2995 / 3757 | Không |
| `gemma4:e2b` | `b37049369adf` | 315 / 2931 | Không |
| `qwen3.5:9b` | `56671c2ab938` | 3402 / 4419 | Có |
| `gpt-oss:20b` | `f38aa0c53da5` | 3902 / 4129 | Có |
| `bonsai-2:9b` | `c8b5462f8688` | 2689 / 3489 | Không |

VRAM là cực đại trong các mẫu lấy khoảng 2 giây/lần. Cột model lấy từ `/api/ps.size_vram`, toàn GPU
lấy từ `nvidia-smi` và gồm ứng dụng khác. Riêng Gemma, API báo 315 MiB trong khi toàn GPU lên tới 2931 MiB;
không dùng số 315 MiB để kết luận model chỉ cần chừng đó VRAM. Nhãn CPU + GPU dựa trên các mẫu
`0 < size_vram < size` do Ollama trả về. Các số thời gian là số đã làm tròn từ script gốc.

**Đề xuất cho máy Long:**

- Phân loại khi ưu tiên độ đúng: `qwen3.5:9b`, tốt nhất trong lượt này (49/60), chấp nhận chạy một phần trên CPU.
- Phân loại khi ưu tiên tốc độ: `gemma4:e2b` (45/60, 0,2 giây/câu).
- Thử nghiệm gọi công cụ trong máy: `qwen3.5:4b` với lời nhắc tiếng Anh (10/10), trước khi đo điều tra nhiều bước.
- Chưa chọn `gpt-oss:20b` làm model mặc định của máy Long: chậm hơn và có 3 câu hỏng định dạng trong cấu hình này.
- Không loại Bonsai vì tốc độ CPU cũ: trên GPU đạt 0,6 giây/câu, nhưng chưa hơn hai lựa chọn phân loại trên.

Đây là đề xuất từ một mẫu nhỏ, chưa đổi cấu hình sản phẩm. Không model nào trả đúng cả hai câu thử chèn lệnh;
nhãn model không được thay rào kiểm của lõi. Chênh một vài câu so với CPU không chứng minh là do GPU:
bảng CPU chưa có digest để xác nhận cùng bản trọng số. Chưa đo dao động giữa nhiều lượt, điều tra nhiều bước,
niêm phong hay chất lượng trả lời người duyệt.

[Kết quả có cấu trúc, digest đầy đủ, thông số và hash log](../do-model/results/2026-12-02-gpu/summary.json).
Log từng model nằm cùng thư mục, gồm mọi câu sai. Mẫu VRAM gốc giữ tại máy Long, hash ghi trong báo cáo.

### Đo Gemini bản miễn phí (01/12)

Cùng 10 lời gọi công cụ, lời nhắc tiếng Anh. Không gửi câu chuyển khoản, vì việc đó chỉ chạy trong tổ chức.

| Model | Kết quả | Giây mỗi lời gọi |
| --- | --- | --- |
| `gemini-3.5-flash-lite` | 10/10 | 1,0 |
| `gemini-3.6-flash` | 3/3, rồi lỗi 503 (Google quá tải) | 21,9 |
| `gemini-3.8-flash` | Lỗi 503 ngay câu đầu | |

Mọi câu trả lời đều có `thoughtSignature`, nên luật gửi lại khối suy nghĩ ở mục 9 là bắt buộc. Vòng lặp agent phải chịu được lỗi 503: thử lại có giãn cách, rồi chuyển model.

## 8. Không dùng

| Công cụ | Vì sao không |
| --- | --- |
| LangChain, LangGraph | Tự dựng lời gửi, phá luật của cổng ra |
| Dịch vụ agent chạy sẵn trên đám mây | Giữ phiên ở bên ngoài |
| Neo4j, Kafka | Cỡ 10.000 khách chưa cần |
| Cơ sở dữ liệu vector, RAG | Bằng chứng là sự kiện có mã, không tìm theo độ giống |
| Blockchain | Chuỗi băm đã cho phép phát hiện sửa sổ |
| Docker | Không cần cho hai máy; bớt một thứ phải cài |
| Bộ sinh dữ liệu bằng LLM | Không tái lập được và tốn lượt |

## 9. Việc phải làm trong đặc tả trước khi nối model ngoài

Đã xong ngày 02/12, trong [phần 8](dac-ta/08-cong-ra.md):

1. Gửi lại nguyên vẹn phần suy nghĩ của model cho chính model đó, trong cùng phiên, có HMAC trong nhật ký cổng: mục 2.1, luật 8.E1–8.E6.
2. Chính sách demo cho phép nhà cung cấp lưu và học từ dữ liệu, chỉ trên sổ `synthetic`: mục 6.1, luật 8.D1–8.D5.
