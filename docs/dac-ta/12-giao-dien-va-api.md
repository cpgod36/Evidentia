# Phần 12. Giao diện người duyệt, bảng điều khiển demo, chế độ trực tuyến và API

Bản 1, viết 02/12/2026, chờ duyệt. Căn cứ: phần 4, 7, 8, 9, 10 và bản mô phỏng đã chốt (mã tham khảo ở `mo-phong/`, nội dung chữ ở [hồ sơ mẫu](../ho-so-mau.md), bảng màu ở [công cụ demo](../cong-cu-demo.md) mục 4).

Bản mô phỏng là **thiết kế nhìn**, không phải đặc tả. Chỗ nào bản mô phỏng và các phần 1–11 nói khác nhau thì đặc tả thắng; mục 6 liệt kê những chỗ đó.

- **Giao diện**: ứng dụng React chạy trong trình duyệt, chỉ nói chuyện với lõi qua API ở mục 5.
- **Màn người duyệt**: Dashboard và Hồ sơ. Có trong bản thật lẫn bản demo.
- **Bảng điều khiển demo**: điều khiển thế giới giả lập. Chỉ có trên sổ `synthetic` (8.D1).
- **Phiên dùng thử**: một thế giới riêng của một người xem trên máy chủ trực tuyến.

## 1. Nguyên tắc

| Luật | Nội dung |
| --- | --- |
| **12.G1** | Giao diện **không tính** dấu hiệu, kết luận, điểm, hạn hay số tiền. Mọi con số tới từ API kèm `ref`; giao diện chỉ định dạng (dấu chấm hàng nghìn, "triệu", ngày giờ) |
| **12.G2** | Mở một hồ sơ là gọi API; lõi ghi `RecordAccessed` **trước** khi trả dữ liệu (9.H6). Giao diện không giữ bản hồ sơ cũ để hiện khi API lỗi |
| **12.G3** | Đối tác và người ngoài cụm hiện bằng tên giả người xem (9.H5). Chữ do người ngoài viết hiện trong khung riêng, chữ thuần, cắt ở 200 ký tự (9.H7) |
| **12.G4** | Chữ trên màn hình là tên ngắn, không có dòng giải thích phụ. Không dùng từ trong `policy.forbidden_terms`. Không có điểm rủi ro cỡ lớn. Không có khung chat |
| **12.G5** | Màu mang nghĩa cố định: hổ phách là nghi ngờ; tím `#A78BFA` là chưa xếp được mẫu; xanh lá `#4ADE80` là hợp pháp; đỏ chỉ dành cho lỗi của hệ thống; xanh dương là thao tác chính. Màu không bao giờ là nơi duy nhất mang nghĩa: luôn kèm chữ |
| **12.G6** | Không có nút "duyệt tất cả", không có lựa chọn chọn sẵn (9.D5). `review_seconds` do giao diện đo, không do người khai (9.D2) |
| **12.G7** | Giao diện không chứa khóa, mật khẩu hay địa chỉ của nhà cung cấp model. Mọi lời gọi model đi qua lõi và cổng ra (phần 8) |

## 2. Màn người duyệt

### 2.1 Dashboard

Danh sách hồ sơ chờ xử lý, cạnh hình thành phố của thế giới giả lập.

| Thành phần | Nội dung | Nguồn |
| --- | --- | --- |
| Đầu danh sách | Số hồ sơ chờ xử lý; "Số liệu tính đến" `data_as_of` | Lõi |
| Mỗi dòng | Mã hồ sơ; loại theo `agent_verdict` (tên ngắn trong gói, "Chưa xếp được mẫu" nếu không có); nhãn trạng thái; chữ ký đã có / cần; hạn duyệt còn lại; nút "Mở hồ sơ" | Phần 4, 7, 9 |
| Nhãn trạng thái | "Mới"; "AI gián đoạn" (hồ sơ dự phòng); "Dữ liệu đổi" (`EvidenceRevalidated`, kèm lần thứ mấy); "Có giải thích hợp pháp"; "Kiểu chưa từng gặp"; "Mẫu ngẫu nhiên, đã niêm phong"; "Cần phân xử" | Phần 4, 5, 7 |
| Thứ tự | Hạn duyệt gần trước; cùng hạn thì vụ mở trước đứng trước. Không xếp theo điểm | Đặc tả |
| Trống | "Không còn hồ sơ chờ xử lý" | |
| Ghi chú hệ thống | Dòng ngắn khi có sự kiện ảnh hưởng cả danh sách, ví dụ trần dân số đã đầy (phần 7) | Phần 7 |

**Hạn duyệt** là `review_sla` (phần 4), tính trên đồng hồ của sổ, hiện dạng "Còn N ngày M giờ". Quá hạn thì hiện "Quá hạn", không đổi màu đỏ (đỏ chỉ dành cho lỗi hệ thống).

**Thành phố** là hình vẽ của thế giới: mỗi nhà là một khách hàng hoặc một nhóm khách hàng, cụm đang có vụ được tô theo màu của 12.G5. Thành phố chỉ để định hướng, không mang số liệu nào không có ở hồ sơ. Trên sổ `real` không có thành phố.

**Evi** là hình đại diện của agent điều tra trên thành phố. Trạng thái của Evi lấy từ sổ (`AgentStepRecorded`, vòng đời vụ): Rảnh, Suy nghĩ, Tập trung, Lần theo, Ra hồ sơ, Model lỗi. Evi không bao giờ đi vào cụm của tổ chức khác.

### 2.2 Hồ sơ: bốn bước

Hồ sơ mở thành một khung bốn bước, cạnh sơ đồ dòng tiền và thành phố. Bốn bước là cách **đọc** chín mục của phần 9 mục 1.2; mọi mục đều có mặt, mục rỗng hiện kèm lý do.

| Bước | Mục của phần 9 | Nội dung chính |
| --- | --- | --- |
| **Tóm tắt** | 1, 2 | Đoạn tóm tắt; 3 chỉ báo quyết định; 3 bằng chứng bác bỏ; `amount_at_risk` hoặc "dòng tiền bất thường"; tiền vào 7 ngày; khách hàng và lịch sử; `c1_verdict` cạnh `agent_verdict` cùng cỡ chữ khi khác nhau |
| **Bằng chứng** | 3, 4, 5, 6, 9 | Bảng **mọi** chỉ báo (Có / Không / Chưa đủ dữ liệu, kèm cách tính và nút xem giao dịch); cụm; dòng tiền theo tuần; phần riêng của gói; các bước Evi đã làm, mỗi bước có liên kết tới bằng chứng của nó |
| **Cân nhắc** | 3, 7 | "Vì sao đáng ngờ" và "Vì sao có thể không phải"; nhận định của Evi cạnh nhận định của bộ quy tắc; khả năng hợp pháp đã xem xét; những điều chưa rõ; **Bỏ thử một tài khoản** (mục 3) |
| **Quyết định** | 8 | Hành động nháp với "Chấp nhận" và "Bác bỏ", mỗi phiếu một ô lý do; kết luận; lý do kết luận; nút "Ký"; dòng trạng thái chữ ký |

| Luật | Nội dung |
| --- | --- |
| **12.H1** | Nút "Ký" chỉ bật khi người duyệt đã mở cả ba bước Tóm tắt, Bằng chứng, Cân nhắc, đã chọn phiếu và lý do cho mọi hành động nháp, đã chọn kết luận và lý do. Lô tự mâu thuẫn (9.D3) bị lõi từ chối, giao diện hiện lý do |
| **12.H2** | Ba kết luận "Đáng ngờ", "Cần theo dõi thêm", "Không đáng ngờ" xáo thứ tự theo người (9.D5). Người thứ ba chỉ thấy hai kết luận đang tranh (9 mục 3.3) |
| **12.H3** | Người thứ hai đọc ở chế độ độc lập: không thấy kết luận, lý do, phiếu, câu hỏi của người thứ nhất cho tới khi ký (9 mục 3.3). Đầu hồ sơ ghi "Kết luận lần đầu được ẩn tới khi bạn ký" |
| **12.H4** | Chế độ chấm mù (vụ niêm phong, phần 7) giấu `produced_by`, kết luận, điểm, override và nhận định (9.H3) |
| **12.H5** | Đầu hồ sơ hiện mã, loại, hạn duyệt còn lại, và các nhãn đặc biệt: "Dữ liệu đổi sau khi dựng, đây là lần N"; "Model không trả lời" hay "Model lỗi" (hồ sơ dự phòng); "Model đưa nhận định không có căn cứ, bộ kiểm đã loại bỏ" |
| **12.H6** | Nội dung chuyển khoản có câu lệnh nhắm vào AI (K8) hiện ở bước Evi tương ứng ("Gặp câu lệnh lạ trong nội dung chuyển khoản, không làm theo") và trong một khung "Câu lệnh lạ trong dữ liệu" theo 12.G3 |
| **12.H7** | Hỏi lại trên hồ sơ (9 mục 1.5) là tùy chọn, một ô nhập trong bước Bằng chứng; câu trả lời là danh sách claim, không phải văn xuôi tự do. Không có model trong thì ô hiện "Chưa trả lời được bằng dữ liệu" |
| **12.H8** | Thao tác "Giải tên" là nút riêng trên từng tên giả, ghi `RecordAccessed`, chỉ mở cho vai được phép |

### 2.3 Sơ đồ dòng tiền và thành phố trong hồ sơ

- Sơ đồ có các nút là thành viên cụm và nhóm đối tác, các cạnh là dòng tiền gộp theo tuần. Bấm nút hay cạnh mở chi tiết: số tiền, số lần, danh sách giao dịch.
- Nút "Chạy từ tuần …" phát lại dòng tiền theo tuần; thanh tuần bấm để nhảy.
- "Xem trên thành phố" chuyển sang hình thành phố, các tài khoản của cụm có nhãn tên.
- Mọi số trên sơ đồ là kết quả công cụ của lõi tại `dossier_offset`.

## 3. Bỏ thử một tài khoản

Người duyệt tạm bỏ một thành viên của cụm để xem kết luận có dựa quá nhiều vào một tài khoản hay không. Đây là phép tính của lõi, không phải của giao diện.

| Luật | Nội dung |
| --- | --- |
| **12.B1** | Chọn được mọi thành viên **lõi** của cụm, mỗi lần một tài khoản. Không bỏ được đối tác hay người nạp |
| **12.B2** | Lõi tính lại **mọi** chỉ báo của gói của `agent_verdict` (và của gói của `c1_verdict` nếu khác) trên sổ tại `dossier_offset`, bỏ mọi giao dịch có tài khoản đó ở một trong hai đầu. Dùng đúng các vị từ của `score_typology`, không có bản cài đặt riêng cho tính năng này |
| **12.B3** | Một chỉ báo cần một vai mà vai đó chỉ có tài khoản vừa bỏ (ví dụ "so với tài khoản kinh doanh") ra "Chưa đủ dữ liệu", kèm lý do |
| **12.B4** | **Dấu hiệu chính** là các chỉ báo trong `decisive_refs` của trang đầu. Có dấu hiệu chính nào đổi trạng thái thì kết quả là "Kết luận yếu đi, dấu hiệu chính bị đổi: …"; không có thì "Kết luận vẫn đứng vững" |
| **12.B5** | Kết quả gồm: dòng kết luận; các số đầu vào chính của chỉ báo, trước → sau; các chỉ báo đổi trạng thái, kèm câu lý do ngắn; số chỉ báo không đổi |
| **12.B6** | Kết quả **không** là sự kiện kết luận, không là claim, không vào hồ sơ, không đổi `confidence` hay kết luận. "Khôi phục" hoặc rời bước Cân nhắc là bỏ kết quả. Hồ sơ thật không đổi |
| **12.B7** | Mỗi lần bỏ thử ghi `RecordAccessed{purpose = review, refs = [tài khoản]}`, như mọi lần đọc dữ liệu của vụ |
| **12.B8** | Bỏ thử không mở thêm dữ liệu nào ngoài những gì hồ sơ đã có. Vụ niêm phong ở chế độ chấm mù: dòng kết luận ẩn, chỉ hiện số và chỉ báo |

## 4. Bảng điều khiển demo và chế độ trực tuyến

### 4.1 Bảng điều khiển demo

Chỉ có khi sổ là `synthetic`. Nằm ở cột riêng, tách khỏi màn người duyệt, có tiêu đề "Điều khiển mô phỏng".

| Nhóm | Điều khiển | Tác dụng |
| --- | --- | --- |
| Thế giới | Kịch bản ("Ngẫu nhiên" hoặc một ca của phần 10); Model; Dữ liệu ("Sạch" hoặc "Cài lỗi"); Seed | Chỉ có hiệu lực khi bấm "Tạo lại thế giới", và chỉ đổi được khi đang tạm dừng ("Tạm dừng để thay đổi") |
| Đồng hồ | "Chạy" / "Tạm dừng"; tốc độ | Đồng hồ giả lập của phần 10 (10.S7) |
| Gây sự cố | Các ca K8–K14: câu lệnh lạ trong dữ liệu, sửa dữ liệu giữa chừng, model lỗi và hết ngân sách, cụm mồi, nội gián và báo cáo giả, lấy mẫu ngẫu nhiên, leo thang và bất đồng | Bộ sinh chèn đúng ca đó vào thế giới đang chạy |

| Luật | Nội dung |
| --- | --- |
| **12.C1** | Bảng điều khiển chỉ tác động qua **bộ sinh** (ghi sự kiện tổng hợp vào sổ `synthetic`) và qua **chính sách** (chọn model cho phiên mới). Nó không ghi được sự kiện quyết định, không ký, không sửa hồ sơ |
| **12.C2** | "Tạo lại thế giới" dựng một sổ mới từ seed, ở cỡ `demo` của phần 10 (10.S9). Cùng seed, cùng kịch bản thì sổ giống từng byte (10.S1) |
| **12.C3** | Kịch bản "Ngẫu nhiên" chọn tập ca theo seed. "Cài lỗi" là ca K9 trên một hồ sơ do seed chọn |
| **12.C4** | Danh sách model gồm bốn model giả của phần 10 (luôn im, ngẫu nhiên, đối kháng, ghi lại) và các dòng trong danh sách nhà cung cấp (8 mục 6). Dòng `synthetic_only` hiện kèm chữ "lưu dữ liệu" (8.D3). Đổi model chỉ áp cho phiên agent mới |
| **12.C5** | Chọn model "ghi lại" thì Kịch bản và seed bị khóa ở bản đã ghi, vì băng ghi chỉ khớp đúng thế giới đó |
| **12.C6** | Bảng điều khiển không có trên sổ `real`. Bản dựng cho sổ `real` không chứa mã của bảng này |

### 4.2 Chế độ trực tuyến

Máy chủ trực tuyến phục vụ giám khảo. Máy chủ nhỏ (1 GB RAM), không có model trong, không có tiền API.

Mỗi phiên giữ một thế giới cỡ `demo` trong bộ nhớ của lõi, khoảng 1 KB mỗi sự kiện: khoảng 150 MB lúc bắt đầu kịch bản, khoảng 400 MB khi hết 12 tuần. Trừ hệ điều hành và tiến trình, máy 1 GB chỉ chứa được **một** phiên. Muốn nhiều phiên hơn thì cần máy lớn hơn, khoảng 400 MB cho mỗi phiên thêm.

| Luật | Nội dung |
| --- | --- |
| **12.O1** | Mỗi người xem được một **phiên dùng thử**: một sổ `synthetic` riêng, dựng từ seed mặc định. Việc người này ký không hiện ở phiên của người khác |
| **12.O2** | Số phiên cùng lúc ≤ `policy.demo_sessions_max`. Đủ thì người mới thấy "Đang đủ người dùng thử, vui lòng thử lại sau ít phút". Phiên không có thao tác quá `policy.demo_idle_minutes` thì bị xóa |
| **12.O3** | Model mặc định là **ghi lại**: lõi chạy thật trên thế giới của seed đã ghi; mỗi lời gửi tra băng ghi theo HMAC của lời gửi và nhận lại đúng câu trả lời đã ghi, kể cả phần suy nghĩ (8.E1) |
| **12.O4** | Băng ghi chỉ được ghi trên sổ `synthetic`, mỗi băng mang nhà cung cấp, model, ngày ghi. Màn hình hiện "Model: <tên> (ghi lại ngày …)", không trình bày như một lượt chạy trực tiếp |
| **12.O5** | Lời gửi không có trong băng thì model coi như không trả lời: vụ đi theo đường của model "luôn im" (hồ sơ dự phòng). Không đoán, không ghép câu trả lời gần giống |
| **12.O6** | Chạy model thật trực tiếp có hạn mức: tổng mỗi ngày ≤ `policy.demo_live_runs_per_day`, mỗi phiên ≤ `policy.demo_live_runs_per_session`. Hết lượt thì nút ghi "Hết lượt chạy model thật hôm nay". Nhà cung cấp trả lỗi quá tải thì thử lại có giãn cách, rồi báo lỗi thật |
| **12.O7** | Việc "chỉ trong" (8 mục 1.2) dùng băng ghi nếu có; không có thì theo đúng hệ quả của phần 8: vụ niêm phong "không chấm được", câu hỏi của người duyệt "chưa trả lời được bằng dữ liệu". Không gọi model ngoài thay |
| **12.O8** | **Danh tính dùng thử**: phiên có sẵn các vai "Người duyệt 1", "Người duyệt 2", "Người duyệt 3", "Kiểm toán", đổi vai không cần mật khẩu. Chỉ có trên sổ `synthetic`. Mọi luật về người thứ hai, chế độ độc lập, xung đột lợi ích vẫn áp như với người thật |
| **12.O9** | Chỉ mở HTTPS. Khóa của nhà cung cấp nằm trong biến môi trường của máy chủ. Nhật ký vận hành của máy chủ dưới luật cổng (8.Q12): không ghi nội dung lời gửi, không ghi dữ liệu S2 |

## 5. API

API JSON trên cùng máy chủ với lõi. Mọi đường dẫn bắt đầu bằng `/api`. Phiên dùng thử và danh tính đi bằng cookie `HttpOnly`, `Secure`, `SameSite=Strict`. Tên đường dẫn và trường bằng tiếng Anh để khớp mã; chữ hiện cho người dùng bằng tiếng Việt.

### 5.1 Kiểu chung

```
Num      = { value: int | decimal, unit: "vnd" | "count" | "ratio" | "hours", ref: id }
Text     = { template_id, values: [Num | Alias | Enum] }     // dựng từ mẫu chữ, không có chuỗi tự do
Alias    = { viewer_alias: string, role: string }            // tên giả người xem
Indicator= { key, name, state: "met" | "not_met" | "insufficient", reason?: Text, inputs: [Num], refs: [id] }
Error    = { code: string, message_key: string }             // không chứa dữ liệu của vụ (8.T24)
```

Tiền đi dưới dạng số nguyên đồng. Giao diện định dạng thành "triệu" khi hiển thị.

### 5.2 Đường dẫn

| Phương thức, đường dẫn | Việc | Ghi sổ |
| --- | --- | --- |
| `POST /api/sessions` | Tạo phiên dùng thử (12.O1) | Không |
| `PUT /api/sessions/role` | Đổi vai dùng thử (12.O8) | Không |
| `GET /api/world` | Trạng thái thế giới: seed, kịch bản, model, đồng hồ, tốc độ | Không |
| `POST /api/world/rebuild` | Tạo lại thế giới với `{scenario, model, data, seed}` (12.C2) | Sổ mới |
| `POST /api/world/clock` | `{running, speed}` | Không |
| `POST /api/world/incidents` | Gây một sự cố K8–K14 (12.C1) | Sự kiện tổng hợp |
| `GET /api/dashboard` | Các dòng của 2.1 và ghi chú hệ thống | Không |
| `GET /api/city` | Hình thành phố: nhà, cụm, trạng thái Evi | Không |
| `GET /api/cases/{id}/dossier?version=` | Chín mục của hồ sơ, bản mới nhất nếu không ghi | `RecordAccessed` trước |
| `GET /api/cases/{id}/flows?week=` | Sơ đồ dòng tiền đến tuần đó | `RecordAccessed` |
| `GET /api/cases/{id}/transactions?refs=` | Danh sách giao dịch của một chỉ báo, cạnh hay bước | `RecordAccessed` |
| `POST /api/cases/{id}/what-if` | Bỏ thử `{account}` (mục 3) | `RecordAccessed` |
| `POST /api/cases/{id}/questions` | Hỏi lại (12.H7) | Theo 9 mục 1.5 |
| `POST /api/cases/{id}/unmask` | Giải tên (12.H8) | `RecordAccessed` |
| `POST /api/cases/{id}/review` | Lô của một người: `DossierReviewed`, phiếu hành động, kết luận, `review_seconds` | Các sự kiện quyết định |
| `GET /api/events` | Luồng SSE: dashboard đổi, Evi đổi trạng thái, hồ sơ có bản mới | Không |

| Luật | Nội dung |
| --- | --- |
| **12.A1** | Không đường dẫn nào trả dữ liệu của vụ mà không ghi `RecordAccessed` trước. Ghi lỗi thì trả `Error`, không trả dữ liệu (9.H6) |
| **12.A2** | `POST /review` gửi cả lô một lần; lõi kiểm 9.D1–9.D4 và chữ ký theo phần 7 tại thời điểm ký. Từ chối thì trả mã lỗi, giao diện hiện lý do, không ghi một phần |
| **12.A3** | Đường dẫn của mục 4.1 trả 404 trên sổ `real` (12.C6) |
| **12.A4** | `version` cũ hơn bản mới nhất vẫn đọc được để đối chiếu, nhưng `POST /review` chỉ nhận trên bản mới nhất (9.D1) |
| **12.A5** | Lỗi không chứa số tài khoản, tên, số tiền hay nội dung chuyển khoản (8.T24) |

## 6. Khác với bản mô phỏng

| Bản mô phỏng | Bản thật | Vì sao |
| --- | --- | --- |
| Tính dấu hiệu, số liệu, "Bỏ thử" ngay trong trình duyệt | Lõi tính, giao diện chỉ hiện (12.G1) | Một nguồn sự thật; phát lại được (10.N2) |
| Ba kết luận đứng cố định | Xáo theo người (12.H2) | 9.D5 |
| Hạn duyệt 7 ngày, đếm theo đồng hồ xem lại | `review_sla` 5 ngày làm việc, đếm trên đồng hồ của sổ | Phần 4 |
| "Bỏ thử": dấu hiệu chính do người dựng chọn cho từng hồ sơ | `decisive_refs` của trang đầu (12.B4) | Không có lựa chọn tay trong mã lõi (10.N6) |
| Số trên thành phố và sơ đồ là số dựng | Kết quả công cụ tại `dossier_offset` | 9.H2 |
| Hồ sơ cờ bạc, trốn thuế, tín dụng đen có sẵn | Chỉ có khi gói của phần 11 đã thành tệp gói; trước đó các cụm này ra "chưa xếp được mẫu" | Phần 6, 11 |
| Một thế giới chung | Mỗi người xem một phiên riêng (12.O1) | Người này ký không làm hỏng trải nghiệm của người khác |

## 7. Tham số

| Tham số | Khởi điểm | Nguồn |
| --- | --- | --- |
| `demo_sessions_max` | 1 | Đặc tả; theo RAM máy chủ: khoảng 400 MB mỗi phiên cỡ `demo` (mục 4.2) |
| `demo_idle_minutes` | 60 | Đặc tả |
| `demo_live_runs_per_day` | 20 | Đặc tả; theo hạn mức miễn phí của nhà cung cấp |
| `demo_live_runs_per_session` | 2 | Đặc tả |
| Cắt chữ của người ngoài | 200 ký tự | 9.H7 |

## 8. Quyết định của đặc tả (chờ duyệt)

| Mã | Quyết định | Vì sao |
| --- | --- | --- |
| **12.Q1** | Giao diện không tính gì; mọi số qua API kèm `ref` | Bản mô phỏng tính trong trình duyệt; bản thật phải phát lại được từ sổ |
| **12.Q2** | Bốn bước là cách đọc chín mục, không thay chín mục | Giữ nguyên phần 9, chỉ thêm thứ tự đọc |
| **12.Q3** | "Bỏ thử một tài khoản" là phép đọc của lõi, dùng đúng vị từ của gói, không phải sự kiện | Thêm một sự kiện là phá con số 64; ghi `RecordAccessed` là đủ để kiểm toán |
| **12.Q4** | Dấu hiệu chính của "Bỏ thử" là `decisive_refs` | Không có danh sách tay theo hồ sơ |
| **12.Q5** | Mỗi người xem một sổ `synthetic` riêng, giới hạn số phiên theo RAM | Một thế giới chung thì người này ký là người kia mất hồ sơ |
| **12.Q6** | Mặc định chạy bằng băng ghi; model thật trực tiếp có hạn mức | Không có tiền API; hạn mức miễn phí nhỏ và hay quá tải |
| **12.Q7** | Danh tính dùng thử không mật khẩu, chỉ trên sổ `synthetic` | Đề yêu cầu giám khảo dùng thử được ngay; luật người thứ hai vẫn phải xem được |
| **12.Q8** | Đường dẫn API và tên trường bằng tiếng Anh, chữ hiện bằng tiếng Việt | Khớp tên trường của phần 1–9 |
| **12.Q9** | *(chờ duyệt, 02/12)* Bảng điều khiển và chế độ trực tuyến chạy thế giới cỡ `demo` (10.Q14); `demo_sessions_max` từ 4 xuống 1 | Cỡ `full` cần khoảng 6 GB và khoảng 23 giây mỗi lần lõi chạy; cỡ `demo` cần khoảng 400 MB mỗi phiên, máy 1 GB chỉ đủ một phiên |

## 9. Test phải đạt

| Mã | Tình huống | Kết quả phải có |
| --- | --- | --- |
| 12.T1 | Tìm phép tính dấu hiệu, điểm, hạn trong mã giao diện | Rỗng |
| 12.T2 | Mở hồ sơ khi tầng ghi lỗi | Không có dữ liệu; hiện lỗi |
| 12.T3 | Mở hồ sơ | `RecordAccessed` có offset nhỏ hơn mọi phản hồi chứa dữ liệu |
| 12.T4 | Hai người duyệt mở cùng hồ sơ | Thứ tự ba kết luận khác nhau ở ít nhất một trong 20 cặp người |
| 12.T5 | Người thứ hai mở hồ sơ trước khi ký | Không có kết luận, lý do, phiếu, câu hỏi của người thứ nhất trong phản hồi API |
| 12.T6 | Bấm "Ký" khi chưa mở bước Cân nhắc | Nút tắt; gọi thẳng API thì lõi từ chối thiếu `DossierReviewed` |
| 12.T7 | Bỏ thử từng thành viên lõi trên 6 hồ sơ mẫu | Kết quả khớp bảng tính tay ở `mo-phong/` sau khi đổi dấu hiệu chính sang `decisive_refs` |
| 12.T8 | Bỏ thử rồi đọc lại hồ sơ | Hồ sơ, `confidence`, kết luận không đổi từng byte |
| 12.T9 | Bỏ thử | Có `RecordAccessed{refs = [tài khoản]}`; không có sự kiện nào khác |
| 12.T10 | Bỏ thử một đối tác | Từ chối |
| 12.T11 | Bỏ tài khoản duy nhất của một vai | Chỉ báo cần vai đó ra "Chưa đủ dữ liệu" kèm lý do |
| 12.T12 | Gọi đường dẫn của bảng điều khiển trên sổ `real` | 404 |
| 12.T13 | Bảng điều khiển gửi một sự kiện quyết định | Tầng ghi từ chối |
| 12.T14 | Tạo lại thế giới hai lần cùng seed, cùng kịch bản | Hash sổ giống nhau |
| 12.T15 | Lời gửi không có trong băng ghi | Vụ ra hồ sơ dự phòng; không có lời gọi mạng ra ngoài |
| 12.T16 | Vượt `demo_live_runs_per_day` | Nút tắt; API từ chối; không có lời gửi ra nhà cung cấp |
| 12.T17 | Mở phiên thứ `demo_sessions_max + 1` | Thông báo đủ người; phiên cũ không bị ảnh hưởng |
| 12.T18 | Người xem A ký trong phiên của mình | Phiên của người xem B không đổi |
| 12.T19 | Quét bản dựng giao diện tìm khóa, mật khẩu, địa chỉ nhà cung cấp | Rỗng |
| 12.T20 | Quét nhật ký vận hành của máy chủ sau 100 phiên dùng thử | 0 trường S2, 0 nội dung lời gửi |
| 12.T21 | Hồ sơ dùng băng ghi | Màn hình ghi tên model và ngày ghi |
| 12.T22 | Chữ trên màn hình | Không có từ trong `forbidden_terms`; không có "Ponzi", "lừa đảo" |
| 12.T23 | Thế giới cỡ `demo` ở tuần kịch bản thứ 12; tiến đồng hồ một ngày giả lập | Lõi chạy xong một lượt (dựng `World`, phát hiện, hàng đợi) dưới 2 giây trên máy chủ trực tuyến |
| 12.T24 | Một phiên cỡ `demo` chạy hết 12 tuần trên máy chủ trực tuyến | Bộ nhớ của tiến trình không vượt 600 MB |
