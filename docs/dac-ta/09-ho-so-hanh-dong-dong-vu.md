# Phần 9. Hồ sơ, hành động, duyệt, đóng vụ

Hồ sơ là thứ AI giao cho người. Nó phải đủ để người quyết mà không mở hệ thống khác, và mỗi con số trong đó phải bấm ra được dữ kiện gốc. Từ hồ sơ trở đi, mọi việc có hậu quả đều do người ký.

- **Bản hồ sơ**: một lần `DossierSubmitted`, có `version`. Bản mới thay bản cũ; bản cũ vẫn xem được.
- **Người được giao**: người có trong `assignees` của vụ, do tầng điều phối rút (phần 7).
- **Rào báo cáo**: các hành động bị giữ lại khi vụ đang soạn báo cáo giao dịch đáng ngờ, để không lộ việc điều tra.

## 1. Dựng hồ sơ

### 1.1 Luật chung

| Luật | Nội dung |
| --- | --- |
| **9.H1** | Hồ sơ là **phép chiếu** của sổ tại `dossier_offset`. Cùng offset, cùng phiên bản khuôn thì ra cùng nội dung từng byte. Không lưu bản dựng làm nguồn sự thật |
| **9.H2** | Mọi số, ngày, tên lấy từ một trường có `ref`. Ô không có `ref` thì không dựng được, kể cả trong khuôn của gói |
| **9.H3** | Hồ sơ của agent, hồ sơ dự phòng và hồ sơ C1+ dùng chung một khuôn, cùng thứ tự mục. Chế độ chấm mù giấu `produced_by`, kết luận, điểm, override, nhận định |
| **9.H4** | Mẫu chữ và văn xuôi không chứa từ trong `policy.forbidden_terms` ("phạm tội", "tội phạm", "lừa đảo", "thủ phạm"…). Mẫu chữ: build thất bại. Văn xuôi agent: câu bị gắn rào, không trả hồ sơ |
| **9.H5** | Đối tác hiện bằng tên giả người xem (7.Q3). Giải tên là thao tác riêng, ghi `RecordAccessed` |
| **9.H6** | Mở hồ sơ ghi `RecordAccessed` **trước** khi trả dữ liệu. Ghi không được thì không trả |
| **9.H7** | Chữ do người ngoài viết hiện trong khung riêng có nhãn "do chủ tài khoản viết", dạng chữ thuần, không tự thành liên kết, cắt ở 200 ký tự |

### 1.2 Chín mục

| Mục | Nội dung | Nguồn |
| --- | --- | --- |
| 1. Trang đầu | Đoạn 5W1H từ mẫu chữ; 3 chỉ báo quyết định; 3 bằng chứng bác bỏ; tiền bị đe dọa; tiền vào 7 ngày; danh sách giao dịch cho người viết báo cáo | Mục 1.3 |
| 2. Khách hàng và lịch sử | KYC, thẩm định, tuổi tài khoản; số đếm vụ cũ | `customer_history` |
| 3. Giả thuyết | Mọi mẫu đã thử, ít nhất một giải thích hợp pháp, "chưa xếp được mẫu"; bảng **mọi** chỉ báo; `c1_verdict` cạnh `agent_verdict`; từng override kèm claim, phán quyết, `n_tried`; override không hiệu lực để riêng | `DossierSubmitted`, phần 5 |
| 4. Cụm | Sơ đồ, lý do gộp, độ tin cậy từng thành viên, `cluster_sensitivity` | Phần 2 |
| 5. Dòng tiền | Sơ đồ, dòng thời gian, vào và ra theo kỳ, đối tác lớn nhất | Công cụ |
| 6. Phần riêng | Theo `dossier_sections` của gói của `agent_verdict`; nếu `c1_verdict` là mẫu khác thì **cả hai** | Gói |
| 7. Ủng hộ, bác bỏ, còn thiếu, chưa giải quyết | Phản bác ở dạng có kiểu, không chép văn xuôi của agent phản biện | Phần 5 |
| 8. Hành động nháp | Mục 2 | |
| 9. Nhật ký | Mọi `AgentStepRecorded`, phát lại được | Sổ |

Mục rỗng vẫn hiện, kèm lý do rỗng (không áp dụng; không đủ dữ liệu; hết ngân sách). Giấu mục rỗng là giấu chỗ AI chưa nhìn.

### 1.3 Trang đầu

| Ô | Cách tính |
| --- | --- |
| Cụm, tổ chức, mức tin cậy | Cụm ở bậc lõi; `confidence` để trống nếu không mẫu nào đủ điều kiện (5.Q10) |
| 3 chỉ báo quyết định | Agent chọn trong `decisive_refs` có `state = met`. Chọn mục khác: bộ kiểm thay bằng 3 chỉ báo đạt có `w_j` lớn nhất |
| 3 bằng chứng bác bỏ | Agent phản biện chọn; không có phản biện thì luật cố định (phần 5 mục 7) |
| `amount_at_risk` | `E_victim` của mẫu đứng đầu. Mẫu không có `E_victim` (chưa xếp được mẫu, trốn thuế): hiện `E_other` và đổi nhãn thành "dòng tiền bất thường", **không** gọi là tiền bị đe dọa |
| `inflow_7d` | Tiền vào cụm (lõi và mở rộng) từ ngoài cụm, 7 ngày tới `data_as_of`, trừ quay vòng |
| `suspicious_transfer_refs` | Mục 1.4 |

`c1_verdict` và `agent_verdict` **khác nhau** thì trang đầu hiện cả hai cùng cỡ chữ, kèm số override làm nên chỗ khác.

### 1.4 Danh sách giao dịch cho người viết báo cáo

1. Lấy các lá của mục `decisive_refs` có `stance = supports` và trạng thái đạt, chưa bị giải thích. Giao dịch dùng để gỡ nghi không vào.
2. Mỗi claim góp theo lượt: giao dịch lớn nhất chưa lấy của claim 1, rồi claim 2…, tới `policy.suspicious_max` (200). Xếp gộp theo số tiền thì một claim có khoản lớn chiếm hết chỗ của các claim khác.
3. Luôn hiện tổng số và tổng tiền **đầy đủ**, kèm số dòng bị cắt.
4. Đối tác là người nạp tiền (bên có thể bị hại) hiện vai "người nạp", bằng tên giả và mã giao dịch. Bản nháp báo cáo chỉ giải tên **thành viên cụm**; đối tác đi bằng mã giao dịch mà bộ phận pháp lý tra được. Nếu giải tên cả 200 dòng thì một báo cáo dùng hết trần dân số của tháng.

### 1.5 Hỏi lại trên hồ sơ

Câu hỏi là `human`, có rào, chỉ tới model trong (phần 8). Câu trả lời là `answer_claims`, qua 3.V1–3.V7. Mọi người được giao của vụ thấy cùng câu hỏi và câu trả lời, trừ khi đang ở chế độ độc lập (mục 3.3): lúc đó chỉ thấy câu của mình.

## 2. Hành động

### 2.1 Các loại

| `action_kind` | Đích | Số người | Hết hạn | Thứ ra khỏi ngăn |
| --- | --- | --- | --- | --- |
| `suspicious_activity_report` | Cụm | 1 (bác: theo mục 2.5) | | Không có. Người nộp theo kênh pháp lý, rồi ghi `ReportFiled` |
| `user_warning` | Từng thành viên đủ ngưỡng | 2 | 30 ngày | `{token, level, expires_at}` |
| `account_restriction` | Từng tài khoản đủ ngưỡng | ≥ 2 | `policy.restriction_max` (7 ngày) | `{account_ref, restriction_code, until, release_id}` tới hệ thống nghiệp vụ |
| `contact_customer`, `reverification` | Chủ thể trong cụm | 1 | | `{party_ref, template_id, release_id}` |
| `trace_request`, `trace_response` | | Ngoài lõi demo: ghi được, cổng từ chối gửi | | |

Bản phát hành không có mã vụ, mã hồ sơ, mã hành động, lý do, tên mẫu. Chữ gửi cho khách lấy từ mẫu chung, không nhắc tới điều tra.

### 2.2 Ai tạo bản nháp

| Luật | Nội dung |
| --- | --- |
| **9.A1** | Agent nháp qua `draft_action`; ghi trong cùng lô với hồ sơ |
| **9.A2** | Lõi **luôn** nháp `suspicious_activity_report` khi `c1_verdict` **hoặc** `agent_verdict` là mẫu nghi ngờ hay "chưa xếp được mẫu", nếu agent không nháp (`produced_by = rule_fallback`). Thiếu luật này, agent hạ mẫu rồi không nháp gì, và luật "bác báo cáo cần hai người" (7.Q2) không có gì để bác |
| **9.A3** | Lõi nháp `user_warning` khi đủ điều kiện mục 2.4 **và** hồ sơ do agent làm, có phản biện (`challenge_status = run`), `c1_verdict` và `agent_verdict` là **cùng một** mẫu (10.Q4). Trường hợp khác người tự đề xuất theo 9.A4 |
| **9.A4** | Người được giao tự đề xuất được mọi loại; `justification` vẫn là `claim_id` có trong hồ sơ. Người đề xuất không ký duyệt chính hành động đó |
| **9.A5** | Đích phải đủ 3.V13 (ngưỡng thành viên cho hành động). Không đủ: bỏ đích đó, hiện lý do |
| **9.A6** | Trong một vụ, với mỗi cặp (loại, đích) có tối đa một hành động đang chờ, đã duyệt chưa thi hành, hoặc đang hiệu lực. Bản hồ sơ mới không nháp lại cái đã có. SAR đã `ReportFiled` thì không nháp lại; hồ sơ mới mang `report_followup` trong `flags` để người quyết có bổ sung hay không |

### 2.3 Vòng đời một hành động

```
nháp → chờ → đã duyệt → đang thi hành → hiệu lực → hết hạn | thu hồi
         └→ bị bác          └→ lỗi → (thử lại) → bị bác hoặc đề xuất mới
         └→ bị thay thế (hồ sơ bản mới, chưa đủ phiếu)
```

| Luật | Nội dung |
| --- | --- |
| **9.A7** | Phiếu thuận và phiếu bác đếm riêng, theo người khác nhau. Đủ `approvals_required` phiếu thuận: duyệt. Đủ số phiếu bác (mục 2.5): bác. Một thuận một bác mà chưa bên nào đủ: rút người thứ ba, không có người thứ tư |
| **9.A8** | Ký duyệt hay bác chỉ nhận khi người ký là người được giao, đã có `RecordAccessed` trên **bản hồ sơ chứa hành động**, và chưa ký hành động đó. Người trên vụ không đủ để quyết thì tầng điều phối rút thêm người (U6, phần 4), kể cả khi vụ đã có kết luận |
| **9.A9** | Phiếu cho bản cũ chưa đủ số thì hết hiệu lực khi có bản mới. Hành động đã đủ phiếu thì giữ, và phải qua 9.A10 |
| **9.A10** | Ngay trước khi thi hành, lõi tính lại mọi claim của `justification`. Đúng: thi hành. **Sai**: không thi hành, về chờ, cần duyệt lại. **Không đánh giá được**: nếu `cause_ref` là giao dịch do chính thành viên cụm khởi tạo thì vẫn thi hành kèm cờ; nguyên nhân khác thì như "sai" |
| **9.A11** | Thi hành là lặp được an toàn: `release_id` là khóa chống trùng ở hệ thống nhận. Lỗi thì thử lại tối đa `policy.exec_retry` (5) lần; hết thì `ActionExecuted{failed}`, và hành động cần người bác hoặc đề xuất mới |
| **9.A12** | SAR không có `ActionExecuted`. `ReportFiled` chỉ ghi được khi SAR đủ phiếu thuận, và **là** việc thi hành của nó |
| **9.A13** | Gia hạn là hành động mới: chạy lại claim, ký lại đủ. Vụ đã đóng thì cần cớ mới |

Vì sao 9.A10 tách hai trường hợp: nếu cứ "không đánh giá được" là dừng, kẻ gian chỉ cần chuyển tiền qua tiền mặt để làm mất độ phủ sau khi bị duyệt.

### 2.4 Điều kiện của `user_warning`

Kiểm lúc nháp, lúc duyệt, lúc thi hành. Tất cả phải đúng, tính trên **bảng tất định** (không tính lật tăng):

1. ≥ 2 chỉ báo đạt từ các công cụ khác nhau;
2. `cluster_robust` đạt;
3. không ca trông giống nào khớp; ca `not_evaluable` chỉ chặn khi mọi dấu hiệu tách **khác** của nó đều đạt;
4. ≥ 20 người không liên kết bị thiệt, theo cận dưới của gói;
5. riêng Ponzi: cả hai lõi đạt, `funded_by_share` ≥ 60% trên **mọi** phương pháp;
6. có bằng chứng dòng tiền độc lập với khiếu nại;
7. tổng thiệt hại theo cận dưới của gói ≥ `policy.warn_loss_min` (200 triệu) (10.Q3).

Lật tăng của agent không đủ để cảnh báo công chúng. Lật giảm đang đứng thì lõi không nháp cảnh báo; người vẫn đề xuất được nếu bảy điều trên đúng, và `ActionRequested` phải có `reason_codes`.

### 2.5 Bác và thu hồi cần mấy người

| Việc | Số người |
| --- | --- |
| Bác SAR khi `c1_verdict` hoặc `agent_verdict` là mẫu nghi ngờ hay chưa xếp được mẫu | 2 (7.Q2, mở rộng cho "chưa xếp được mẫu") |
| Bác `user_warning` đang đủ điều kiện mục 2.4 | 2 |
| Bác hành động khác | 1 |
| Thu hồi khi claim của `justification` nay sai, hoặc đích đã ra khỏi cụm | 1 |
| Thu hồi `account_restriction`, `user_warning` khi claim vẫn đúng | 2 |

Bác hay gỡ một lá chắn cũng là quyết định gỡ nghi, nên không rẻ hơn kết luận "không đáng ngờ". Khi claim đã sai thì một người là đủ, để khách hàng oan được gỡ nhanh. Việc thu hồi do lõi đề xuất phải được người xử lý trong `policy.revoke_sla` (24 giờ); quá hạn thì báo động và rút người khác.

### 2.6 Rào báo cáo

Bật khi có `ActionRequested{suspicious_activity_report}` chưa được nộp hay bác. Lúc bật:

| Bị giữ | Không bị giữ |
| --- | --- |
| `contact_customer`, `reverification`, `user_warning` | `account_restriction` (hai người, giao diện nhắc "khách sẽ nhận ra") |

| Luật | Nội dung |
| --- | --- |
| **9.R1** | Đồng hồ 48 giờ tính từ SAR **đầu tiên của vụ**, không đặt lại khi hồ sơ có bản mới hay khi SAR bị bác rồi đề xuất lại |
| **9.R2** | Hết 48 giờ: leo thang. Lõi nháp cả `user_warning` (nếu đủ điều kiện) và `account_restriction`, hai người rút ngẫu nhiên xét **cùng lúc** cả hai, ghi `escalation`. Rào không tự mở |
| **9.R3** | Leo thang mà cả hai bị bác: xét lại sau 48 giờ nữa |
| **9.R4** | Rào hết khi `ReportFiled`, hoặc SAR bị bác đủ phiếu |
| **9.R5** | Giữ và leo thang không để dấu ở bên ngoài: API kiểm tra tài khoản nhận, mẫu thư và thời gian trả lời giống hệt khi không có vụ |

Tính từ SAR mới nhất thì rào kéo dài tùy ý: hồ sơ đổi bản 3 lần cách nhau 24 giờ là phải chờ 120 giờ; bác rồi đề xuất lại mỗi 47 giờ, mười lần, là 518 giờ. Tính từ SAR đầu tiên thì cả hai là 48.

## 3. Duyệt

### 3.1 Trình tự của một người

```
RecordAccessed{review} → (hỏi, giải tên, xem dữ kiện) → DossierReviewed → DispositionRecorded
                                                      └→ ActionApproved | ActionRejected
```

| Luật | Nội dung |
| --- | --- |
| **9.D1** | `DispositionRecorded` chỉ nhận khi cùng người đó đã có `DossierReviewed` trên **bản mới nhất**. `DossierReviewed` chỉ nhận khi đã có `RecordAccessed{review}` trên bản đó |
| **9.D2** | `review_seconds` do giao diện đo (thời gian trang mở và có thao tác), không do người khai |
| **9.D3** | Kết luận, phiếu SAR và phiếu các hành động khác của cùng một người gửi được trong một lô. Lô tự mâu thuẫn bị từ chối: `not_suspicious` kèm duyệt SAR; `suspicious_report` kèm bác SAR duy nhất |
| **9.D4** | Kết luận khác `agent_verdict` **hoặc** khác `c1_verdict` thì phải có `reason_codes`, lấy từ `DossierReviewed` của **cùng người** trên bản mới nhất (9.D1). `DispositionRecorded` không có trường này; tầng ghi kiểm chéo. "Khác" nghĩa là: `not_suspicious` hay `monitor` khi một trong hai kết luận là mẫu nghi ngờ hoặc chưa xếp được mẫu; `suspicious_report` khi một trong hai là hợp pháp |
| **9.D5** | Không có nút "duyệt tất cả", không có lựa chọn sẵn. Thứ tự ba kết luận trên giao diện xáo theo người |

### 3.2 Ai ký gì

Bảng ở phần 7 mục 6. Tầng ghi tính lại `approvals_required` tại thời điểm **ký**, theo bản hồ sơ mới nhất.

### 3.3 Người thứ hai, người thứ ba

- Người thứ hai đọc ở **chế độ độc lập**: không thấy kết luận, lý do, phiếu, câu hỏi của người thứ nhất cho tới khi ghi xong. Áp cho kết luận và cho mọi hành động cần hai người.
- Việc có người thứ hai được rút không tiết lộ người thứ nhất kết luận gì: lý do rút (bảng phần 7) tính từ hồ sơ. Riêng bất đồng cần người thứ ba; người thứ ba biết là có bất đồng, biết hai kết luận đang tranh, không biết ai chọn gì.

## 4. Đóng vụ

### 4.1 Điều kiện (phần 4 mục 2.3 đã sửa theo)

Tầng điều phối ghi `CaseClosed` khi đủ:

1. kết luận đủ chữ ký, còn hiệu lực;
2. **mọi** hành động của vụ ở một trong các trạng thái: hiệu lực, hết hạn, thu hồi, bị bác, bị thay thế, đã nộp (SAR). Không còn cái nào chờ, đã duyệt chưa thi hành, hay lỗi;
3. `suspicious_report`: có ít nhất một `ReportFiled`. `not_suspicious`: không hành động nào của vụ đang hiệu lực (chờ hết hạn hoặc thu hồi).

Vào `monitoring` (U3) cũng phải đủ điều kiện 2. `ActionRevoked` ghi được ở **mọi** trạng thái từ khi có hành động hiệu lực, không chỉ `closed`.

### 4.2 Kiểm bằng máy

Duyệt vét cạn đoạn cuối của vụ (kết luận × SAR × cảnh báo × theo dõi × một lần dữ liệu đổi):

| Luật | Cấu hình | Kẹt, không đóng được | Theo dõi hết hạn mà không đóng được |
| --- | --- | --- | --- |
| Theo câu chữ các phần đã duyệt | 247 | **83** | **26** |
| Đủ luật phần này | 206 | 0 | 0 |
| Bỏ: hành động lỗi bác được | 206 | 27 | 0 |
| Bỏ: thu hồi khi vụ đang mở | 162 | 9 | 0 |
| Bỏ: theo dõi phải quyết hết hành động | 248 | 0 | 22 |
| Bỏ: `ReportFiled` là thi hành của SAR | 194 | 72 | 0 |

Mô hình nhỏ: một SAR, một cảnh báo, gộp phiếu của từng người. Nó chứng minh luật cũ kẹt, và luật mới không kẹt **trong phạm vi đó**.

### 4.3 Sau khi đóng

| Kết luận | `sealed` | Giữ bao lâu | Hành động còn hiệu lực |
| --- | --- | --- | --- |
| `not_suspicious` | true | `retention_sealed_case` (1 năm) | Không có |
| `suspicious_report` | false | `retention_case` (5 năm) | Tới `expires_at`, không gia hạn |
| `monitor` hết hạn | false | `retention_case` | Như trên |
| `scored_unread` | true | `retention_sealed_case` | Không có |

- Vụ niêm phong chỉ còn là một số đếm trong `customer_history`. Mở lại hồ sơ đã đóng chỉ vai kiểm toán, ghi `RecordAccessed{audit}`.
- Dữ liệu đổi sau khi đóng: lõi ghi `EvidenceRevalidated`. Còn hành động hiệu lực mà claim sai thì đề xuất thu hồi (mục 2.5). Không mở lại vụ (ngoài lõi demo).
- Chủ thể không được báo là từng bị điều tra. Kết luận `not_suspicious` không để lại cờ nào trên khách hàng, và không cộng hay trừ điểm phát hiện trong tương lai ngoài vòng học có cổng.

## 5. Tham số

| Tham số | Khởi điểm | Nguồn |
| --- | --- | --- |
| Hạn `user_warning` | 30 ngày | Thiết kế |
| Leo thang rào báo cáo | 48 giờ | Thiết kế |
| Số người bị thiệt tối thiểu; `funded_by_share` | 20; 60% | Thiết kế |
| `restriction_max` | 7 ngày | Đặc tả, giả định pháp lý |
| `warn_loss_min` | 200 triệu | Đặc tả |
| `revoke_sla` | 24 giờ | Đặc tả |
| `exec_retry` | 5 | Đặc tả |
| `suspicious_max` | 200 | Đặc tả |
| `forbidden_terms` | Danh sách | Thiết kế có "phạm tội", còn lại đặc tả |

## 6. Quyết định của đặc tả (đã duyệt 01/12)

| Mã | Quyết định | Vì sao |
| --- | --- | --- |
| **9.Q1** | Khóa của `ActionRejected` thành `[action_id, rejected_by]`, của `ActionRevoked` thành `[action_id, revoked_by]` | Danh mục đang cho mỗi hành động một sự kiện bác, nên "bác cần hai người" (7.Q2) **không ghi được**. Đã sửa danh mục |
| **9.Q2** | Đếm phiếu thuận và bác riêng; người thứ ba khi chia phiếu | Một phiếu bác đang giết được hành động: với hai thuận một bác, 2/3 thứ tự phiếu làm hành động chết |
| **9.Q3** | Lõi luôn nháp SAR khi C1+ hoặc agent thấy nghi | Không có bản nháp thì 7.Q2 không có gì để bác |
| **9.Q4** | `ReportFiled` là việc thi hành của SAR | Phần 4 đòi `ActionExecuted`, nên vụ có báo cáo không đóng được |
| **9.Q5** | `ActionRevoked` ghi được khi vụ đang mở | Phần 4 chỉ cho ở `closed`; kết luận "không đáng ngờ" trên cụm đang có cảnh báo bị kẹt |
| **9.Q6** | Vào `monitoring` phải quyết hết hành động | Không thì hết hạn theo dõi mà SAR còn treo, vụ không đóng được |
| **9.Q7** | Hành động thi hành lỗi phải được bác hoặc đề xuất lại mới đóng được vụ | Cảnh báo đã duyệt mà không tới nơi, vụ lại đóng êm |
| **9.Q8** | Đồng hồ 48 giờ tính từ SAR đầu tiên của vụ | Tính từ SAR mới nhất kéo dài tùy ý (518 giờ) |
| **9.Q9** | `reverification` cũng bị rào báo cáo | Thiết kế chỉ nêu liên hệ khách và cảnh báo; đòi xác minh lại cũng lộ như vậy |
| **9.Q10** | Cảnh báo công chúng tính trên bảng tất định | Lật tăng của LLM không cần phản biện đồng ý, nên không được làm sập một dự án thật |
| **9.Q11** | Bác `user_warning` đủ điều kiện, và gỡ lá chắn khi claim còn đúng, cần hai người; claim sai thì một người | Gỡ lá chắn là quyết định gỡ nghi; gỡ oan thì phải nhanh |
| **9.Q12** | "Không đánh giá được" do giao dịch của chính cụm thì vẫn thi hành | Nếu không, kẻ gian rút tiền mặt để làm mất độ phủ |
| **9.Q13** | Bản nháp báo cáo chỉ giải tên thành viên cụm | 200 dòng giải tên là hết trần dân số của tháng |
| **9.Q14** | Phải có `RecordAccessed` và `DossierReviewed` trên bản mới nhất mới ký được | Chống ký không đọc; ép bằng sổ chứ không bằng giao diện |
| **9.Q15** | "Chưa xếp được mẫu" cũng cần hai người để bác SAR | Đây là lối của kiểu mới, đúng thứ hệ thống phải bắt |
| **9.Q16** | `amount_at_risk` đổi nhãn khi mẫu không có người bị hại | Gọi doanh thu của một shop là "tiền bị đe dọa" là kết tội bằng nhãn |

**Giới hạn đã biết:** `review_seconds` chứng minh trang đã mở, không chứng minh người đã đọc. Hai người thông đồng vẫn bác được SAR; rào là lượt rút ngẫu nhiên và số đo ở phần 7. Hạn chế tài khoản thì khách luôn nhận ra. Không bổ sung được báo cáo đã nộp trong lõi demo, chỉ có cờ.

## 7. Test phải đạt

| Mã | Tình huống | Kết quả phải có |
| --- | --- | --- |
| 9.T1 | Dựng hồ sơ hai lần ở cùng offset | Giống từng byte |
| 9.T2 | Khuôn gói có một ô số không `ref` | Build thất bại |
| 9.T3 | Hồ sơ agent và dự phòng của cùng cụm, chế độ chấm mù | Cùng mục, cùng thứ tự, không trường nào lộ nguồn |
| 9.T4 | Văn xuôi agent có "phạm tội" | Câu bị gắn rào |
| 9.T5 | Tên hiển thị chứa đường dẫn và thẻ HTML | Hiện chữ thuần |
| 9.T6 | Nhà cung cấp thật là bằng chứng gỡ nghi | Không vào danh sách giao dịch báo cáo |
| 9.T7 | Một claim có 300 khoản lớn, claim khác có 10 khoản nhỏ | Cả 10 khoản nhỏ có mặt |
| 9.T8 | Xuất bản nháp báo cáo có 150 người nạp | Trần dân số không đổi; không tên người nạp |
| 9.T9 | Agent hạ Ponzi thành hụi và không nháp gì | Lõi nháp SAR; bác cần hai người |
| 9.T10 | Hai người bác cùng một SAR | Hai sự kiện ghi được; hành động bị bác |
| 9.T11 | Một thuận, một bác trên `user_warning` | Rút người thứ ba; người đó quyết |
| 9.T12 | Người đề xuất tự ký | Từ chối |
| 9.T13 | Ký khi chưa có `RecordAccessed` trên bản mới nhất | Từ chối |
| 9.T14 | Một phiếu thuận ở bản 1; có bản 2 | Phiếu hết hiệu lực |
| 9.T15 | Đã đủ phiếu ở bản 1; có bản 2, claim còn đúng | Thi hành một lần; bản 2 không nháp lại |
| 9.T16 | Claim sai trước khi thi hành | Không thi hành; về chờ |
| 9.T17 | Sau khi duyệt, chủ cụm rút tiền mặt làm mất độ phủ | Vẫn thi hành, có cờ |
| 9.T18 | Đính chính từ tổ chức làm claim không đánh giá được | Không thi hành |
| 9.T19 | Hệ thống nhận lỗi ở lần 1, chạy ở lần 2 | Một tác dụng |
| 9.T20 | Lỗi 5 lần | `failed`; vụ không đóng được cho tới khi bác hoặc đề xuất mới |
| 9.T21 | Ponzi 19 người bị thiệt | Không nháp cảnh báo |
| 9.T22 | `funded_by_share` đạt ở hai trên ba phương pháp | Không cảnh báo |
| 9.T23 | Chỉ báo lõi chỉ đạt nhờ lật tăng | Không cảnh báo |
| 9.T24 | Ponzi rút tiền mặt: ca hụi `not_evaluable`, một dấu hiệu tách khác của nó trượt | Cảnh báo không bị chặn |
| 9.T25 | Startup gọi vốn thật | Không cảnh báo |
| 9.T26 | Gửi `reverification` khi SAR đang chờ | Từ chối |
| 9.T27 | Hồ sơ đổi bản 3 lần trong 48 giờ | Leo thang đúng giờ 48 |
| 9.T28 | Bác SAR rồi đề xuất lại ở giờ 47 | Leo thang ở giờ 48 |
| 9.T29 | Leo thang | Hai nháp cùng lúc; duyệt mà không có `escalation` bị từ chối |
| 9.T30 | Gọi API kiểm tra tài khoản nhận trước, trong và sau khi bị giữ | Kết quả và thời gian trả lời không phân biệt được |
| 9.T31 | Bản phát hành của mọi loại hành động | Đúng trường; không mã vụ, lý do, tên mẫu |
| 9.T32 | `not_suspicious` kèm duyệt SAR trong một lô | Từ chối |
| 9.T33 | Người thứ hai mở API phiếu của người thứ nhất | Từ chối |
| 9.T34 | Kết luận khác C1+ mà không có `reason_codes` | Từ chối |
| 9.T35 | `not_suspicious` khi cảnh báo đang hiệu lực | Không đóng; thu hồi được; rồi đóng |
| 9.T36 | `monitor` khi SAR còn chờ | Từ chối |
| 9.T37 | Đóng vụ có SAR đã nộp, không có `ActionExecuted` | Đóng được |
| 9.T38 | Dữ liệu đổi sau `ReportFiled`, hồ sơ bản mới | Không nháp SAR mới; có `report_followup` |
| 9.T39 | Thu hồi cảnh báo, claim còn đúng, một người | Chưa có hiệu lực |
| 9.T40 | Thu hồi cảnh báo, đích đã ra khỏi cụm, một người | Có hiệu lực; API về "thấp" ngay |
| 9.T41 | Chạy lại phép kiểm mục 4.2 | 0 kẹt |
| 9.T42 | Vụ đóng `not_suspicious`, quá hạn giữ | Không đọc lại được; số đếm còn |
| 9.T43 | Hụi online, hồ sơ dự phòng, kỳ 6, 8, 10 | Không nháp cảnh báo |
| 9.T44 | Đủ bảy điều kiện, `challenge_status = not_run` | Không tự nháp; người đề xuất được |
