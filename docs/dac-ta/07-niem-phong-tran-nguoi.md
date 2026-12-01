# Phần 7. Niêm phong, trần dân số, cớ yếu, rút người, người thứ hai

Một hệ thống biết tự điều tra cũng là một hệ thống biết tự theo dõi người. Phần này là các rào chắn giữ nó trong giới hạn, và giữ cho nội gián không biến nó thành công cụ. Mọi rào ở đây do tầng ghi và tầng điều phối **ép bằng máy**; giao diện chỉ hiển thị.

- **Niêm phong**: máy chấm, không người nào đọc.
- **Cớ yếu**: cớ do người đưa ra, trên cụm mà tầng phát hiện chưa thấy gì.
- **Đồng hồ**: bộ đếm số chủ thể bị đọc trong một kỳ, có trần.
- **Nhóm**: tập người đủ vai để được rút.

## 1. Có tín hiệu hay không

"Cụm có tín hiệu" quyết định cớ là mạnh hay yếu. Tính tại thời điểm xét cớ, cho mỗi `AlertRaised` trên cụm trong `policy.signal_window` (90 ngày):

1. Lấy tập người cần loại: người yêu cầu, người báo, người xác nhận báo cáo, và mọi đơn vị liên kết với họ (phần 2 mục 3.2).
2. Chạy lại đúng bộ phát hiện, đúng phiên bản và ngưỡng, trên dòng tiền đã bỏ các đơn vị đó.
3. Còn bật ít nhất một: có tín hiệu.

| Luật | Nội dung |
| --- | --- |
| **7.S1** | Kết quả không trả về cho người yêu cầu hay người báo, dưới bất kỳ hình thức nào |
| **7.S2** | Người yêu cầu không tìm được liên kết nào (ví dụ không có tài khoản trong tổ chức) thì tập loại chỉ gồm chính người đó. Đây là giới hạn: tài khoản thuê không để lại liên kết thì không loại được. Vì vậy cớ của người **không bao giờ** bỏ qua bước người rút ngẫu nhiên |
| **7.S3** | Luật phát hiện bật **sau** khi vụ niêm phong đã mở, trên cụm chỉ có vụ lấy mẫu hay cớ yếu: luôn mở vụ thường mới (phần 4 mục 1), tính theo tín hiệu đã loại như trên |

## 2. Ba cớ từ con người

### 2.1 Yêu cầu của người trong tổ chức

```
InvestigationRequested
  → rút 1 người duyệt (mục 5), ConflictCheckPerformed cho cả người yêu cầu lẫn người duyệt
  → InvestigationDecided{approved | declined | expired sau 7 ngày}
approved:
  cụm đang có vụ open     → không mở gì
  có tín hiệu             → CaseOpened{human_request, open}
  không tín hiệu          → CaseOpened{human_request, sealed}
```

- Người yêu cầu luôn thấy đúng một dòng "đã ghi nhận", cùng lúc, trong cả bốn trường hợp, và không bao giờ thấy thêm gì. Nếu không, việc yêu cầu thành công cụ dò xem ai đang bị điều tra.
- `basis_commitment` = HMAC(căn cứ ‖ nonce). Căn cứ nằm ở hệ thống của người yêu cầu. Kiểm toán rút `policy.basis_audit_rate` (10%) yêu cầu mỗi tháng, đòi mở căn cứ; không mở được hay không khớp thì báo động, và người đó mất quyền yêu cầu cho tới khi giải trình.
- Một người tối đa `policy.requests_per_month` (3) yêu cầu mỗi tháng. Cùng người, cùng cụm: 90 ngày mới được yêu cầu lại.
- `declined` và `expired` đóng yêu cầu. Người khác yêu cầu cùng cụm thì rút người duyệt theo **đúng thứ tự đã rút** cho cụm đó trong 90 ngày, tiếp từ người kế. Nếu rút mới từ đầu, nhiều người thay nhau yêu cầu cho tới khi trúng đồng bọn.

### 2.2 Báo cáo của nạn nhân

Chỉ thành cớ khi `matched_transfer_refs` không rỗng (hệ thống tự khớp với sổ, không tin `transfer_refs` người báo khai).

| Trường hợp | Đường đi |
| --- | --- |
| Cụm có tín hiệu (đã loại người báo) | `CaseOpened{victim_report, open}` |
| Không tín hiệu, dưới 5 báo cáo độc lập | Niêm phong |
| Không tín hiệu, ≥ `policy.reports_direct` (5) báo cáo độc lập | Hai người rút ngẫu nhiên quyết. Cả hai đồng ý: `open`. Một người từ chối hoặc quá hạn: niêm phong, không bỏ |
| Cụm đang có vụ `open` | Không mở; báo cáo chờ ở ngăn của nó, người được giao thấy **số** báo cáo độc lập, không thấy nội dung |

**Độc lập**: người báo không liên kết với nhau; tài khoản ≥ 90 ngày tuổi lúc báo; mỗi người, mỗi thiết bị, mỗi cụm chỉ tính một. Cửa sổ đếm 90 ngày.

- Người xác nhận (`attested_by`) không được là người mở vụ, người duyệt, hay người được giao.
- Báo cáo chỉ là cớ. Nó không làm chỉ báo nào đạt, kể cả khi có hàng trăm.

### 2.3 Vụ liên kết

`linked_case` chỉ mở khi cụm kia **có tín hiệu riêng** và trừ vào đồng hồ của cớ gốc. Không mở niêm phong theo đường này. Vụ mở do `linked_case` không làm cớ `linked_case` tiếp.

### 2.4 Nguội

Cụm vừa chạy niêm phong vì cớ yếu, dưới ngưỡng, thì trong `policy.weak_cooloff` (7 ngày) cớ yếu mới không chạy lại; nó được ghi và chờ hết hạn rồi chạy, không bị bỏ. Không dài hơn: kẻ gian tự kích một lượt niêm phong lúc cụm đang yên để mua thời gian miễn nhiễm.

## 3. Chế độ niêm phong

### 3.1 Ai chạy, ghi gì

Agent niêm phong và C1+, model **chạy trong tổ chức**, trọn chuỗi điều tra, phản biện, nộp, bên trong `sealed_scoring`. Không đề xuất hành động, không nới phạm vi vượt trần tự động, không ghi `CaseBudgetExhausted`. Mọi sự kiện mã hóa bằng khóa vụ; chỉ agent niêm phong và bộ kiểm đọc.

### 3.2 Kết quả chấm

| Kết quả | Khi |
| --- | --- |
| **Không chấm được** | Chạm K, hết ngân sách, quá hạn, lỗi phát lại |
| **Vượt ngưỡng** | `c1_verdict` **hoặc** `agent_verdict` là một mẫu nghi ngờ hay "chưa xếp được mẫu"; hoặc kết quả sạch nhờ một điều kiện mà ở vụ mở sẽ cần người thứ hai (mục 6) |
| **Dưới ngưỡng** | Còn lại |

Dùng cả hai kết luận chứ không chỉ của agent: ở vụ mở, agent hạ một mẫu thì còn người xem. Ở đây không có ai, nên agent không được một mình làm sạch một cụm mà luật thấy nghi.

Ba giá trị được quy về hai: không chấm được tính là vượt ngưỡng.

### 3.3 Vượt ngưỡng thì sao

Vụ lấy mẫu và cớ yếu: rút hai người. Trước khi quyết họ chỉ thấy **thẻ niêm phong**:

| Trên thẻ | Không có trên thẻ |
| --- | --- |
| Kết quả: vượt ngưỡng hay không chấm được | Danh tính, token, số tài khoản |
| Loại giả thuyết đứng đầu; mẫu nào nếu có | Số tiền, ngày giờ, tên tổ chức khác |
| Mã chỉ báo và trạng thái của mẫu đó; phủ theo bậc (<70, 70–90, ≥90%) | Văn xuôi, claim, override |
| Bậc harm (dưới 10 triệu; 10–100 triệu; 100 triệu–1 tỷ; trên 1 tỷ) | Cớ là gì, ai yêu cầu, ai báo |
| Cỡ cụm theo bậc (1; 2–5; 6–20; trên 20) | Cụm này từng bị chấm bao nhiêu lần |

- Mỗi người quyết độc lập; chỉ thấy quyết định của người kia khi cả hai đã ghi.
- Cả hai `approved`: lô `CaseClosed{scored_unread}` và `CaseOpened{sealed_escalation, open}`, trừ đồng hồ của cớ gốc. Vụ mới bắt đầu sạch, không thu ngăn của vụ cũ.
- Một `declined` hoặc quá 7 ngày: đóng `scored_unread`.
- Hai người này bị loại khỏi việc duyệt vụ mới.

### 3.4 Hoãn vì trần

Vụ có tín hiệu nhưng trần ở 100%: niêm phong với `sealed_kind = deferred`, chạy chấm để xếp thứ tự. Không được đóng khi chưa ai đọc. Cảnh báo mới trên cụm gộp vào vụ này. Sang kỳ mới: Z2 theo ưu tiên, trước vụ mới cùng ưu tiên.

### 3.5 Lấy mẫu ngẫu nhiên

| Bước | Luật |
| --- | --- |
| Khung | Mọi cụm (kể cả cụm một người) có giao dịch trong 90 ngày, **không** có cảnh báo trong 90 ngày, không có vụ chưa đóng, tại offset khung F cố định theo lịch (00:00 ngày 1 mỗi tháng) |
| Cam kết | `frame_commitment` = HMAC(danh sách khung đã sắp); `seed_commitment` công bố trong bộ chính sách **trước** F |
| Seed | `s = HMAC(seed_kỳ, hash chuỗi sổ tại F)`. Người giữ `seed_kỳ` là vai kiểm toán; một mình họ không biết trước s, vì chưa có F; người ghi sổ không biết `seed_kỳ` nên không dò được |
| Tầng | Bốn dải điểm phát hiện cao nhất của cụm: dưới 0,5; 0,5–0,9; 0,9–0,97; từ 0,97 tới ngưỡng |
| Phân bổ | **Một nửa** theo tỷ lệ số cụm mỗi dải; **một nửa** dồn vào hai dải trên (40% và 60%) |
| Chọn | Trong mỗi dải, xếp theo HMAC(s, id cụm), lấy n_h đầu. `inclusion_prob` = n_h ÷ N_h |
| Không rút lại | Cụm được chọn mà về sau có cảnh báo hay có vụ: vẫn chấm, vẫn tính |
| Tiết lộ | Cuối kỳ mở `seed_kỳ` cho kiểm toán; phát lại phải ra đúng tập đã chọn |

**Ước lượng.** Tổng bỏ sót = Σ_h N_h × (số vượt ngưỡng ở dải h ÷ n_h). Cận trên 95% báo **hai số**: Clopper–Pearson trên riêng nửa theo tỷ lệ (không giả định gì về dải), và tổng cận trên từng dải có hiệu chỉnh Bonferroni.

Tính thử (49.750 cụm, 40 ca bỏ sót thật, 300 cụm mỗi tháng, 400 lần lặp):

| Ca bỏ sót nằm ở đâu | Phân bổ | Sai số ước lượng sau 1 tháng | Sau 12 tháng | Cận trên theo dải, 12 tháng |
| --- | --- | --- | --- | --- |
| Dồn sát ngưỡng | Theo tỷ lệ | 85 | 20,4 | 311 |
| | Dồn 20/20/25/35 | 69 | 17,9 | 343 |
| | Nửa nửa | 71 | **17,7** | 319 |
| Rải đều theo dân số | Theo tỷ lệ | 85 | **22,4** | 315 |
| | Dồn 20/20/25/35 | 116 | 33,1 | 365 |
| | Nửa nửa | 98 | 31,6 | 331 |

Ba điều phải nói thẳng khi báo cáo: (1) **một tháng không kết luận được gì**: sai số lớn hơn cả con số cần đo; (2) dồn mẫu sát ngưỡng chỉ lợi khi kẻ gian nằm sát ngưỡng; nếu chúng né hẳn xuống dưới, dồn mẫu **làm ước lượng xấu đi**; (3) con số đo được là phần bỏ sót **mà lượt niêm phong nhìn ra**, tức cận dưới của phần bỏ sót thật.

**Tiểu mẫu chấm mù.** Mỗi tháng `policy.n_blind` (5) cụm, rút riêng (`stratum = blind:<dải>`), mở vụ `read_mode = open`, vì có người đọc; trừ đồng hồ tổng. Người duyệt xem bảng số đo và dòng tiền, **không** thấy kết luận, điểm, override và nhận định cho tới khi ghi `DossierReviewed` đầu tiên; sau đó mới hiện phần còn lại và ghi `DispositionRecorded`. Chênh giữa hai lần là số đo "AI kéo người" và là cách sửa con số (3) ở trên.

## 4. Trần tỷ lệ dân số

### 4.1 Đếm gì

Chủ thể = `Party`, hoặc `ExternalAccount` chưa gộp được vào `Party` nào. Kỳ = tháng lịch, theo `recorded_at`.

| Tính khi | Đếm ai |
| --- | --- |
| `CaseOpened{open}`, Z2 | Mọi thành viên cụm ở mọi bậc, kể cả `reference` |
| `CaseScopeChanged` | Chủ thể của tài khoản thêm |
| Cụm của vụ mở có phiên bản mới | Thành viên mới |
| `RecordAccessed` có tham chiếu S2 của đối tác **được giải tên** | Đối tác đó |
| `CaseOpened{sealed}` | Thành viên cụm, vào đồng hồ niêm phong |

- Mỗi đồng hồ đếm một chủ thể **một lần mỗi kỳ**, dù nằm trong bao nhiêu vụ. Vụ kéo sang kỳ sau thì kỳ sau đếm lại ở lượt đọc đầu tiên.
- Đối tác hiện bằng tên giả, hoặc chỉ ở mức tổng hợp S1, không tính.
- Không có phép trừ. Đóng vụ hay bác vụ không trả lại trần.

### 4.2 Đối tác hiện bằng tên giả theo mặc định

Mọi bảng trong hồ sơ hiện đối tác bằng tên giả riêng của vụ. Muốn giải tên thì người duyệt chọn từng đối tác kèm mã lý do; mỗi vụ tối đa `policy.reveal_per_case` (20), vượt thì cần người thứ hai.

Vì sao bắt buộc: một Ponzi có vài trăm nhà đầu tư. Nếu bảng vị thế ròng hiện tên sẵn, **một vụ đọc hết trần của cả tháng** (trần 100 với tổ chức 10.000 khách). Tính thử: hiện tên sẵn thì ngay cả khi không có cụm mồi nào, vụ Ponzi thật cũng phải vào bằng lối hai người ở 84% số lần; tên giả thì 0%.

### 4.3 Các đồng hồ

| `cap_kind` | Trần mỗi kỳ | Trừ khi |
| --- | --- | --- |
| `total` | max(100; 0,2% khách hoạt động) | Mọi vụ `open` |
| `per_pack` | Sàn như chia sức ở phần 6 mục 2; phần dư dùng chung | Vụ mở từ cảnh báo của gói; "chưa xếp được mẫu" là một gói |
| `human_request` | max(5; 0,01%) | Cớ gốc là yêu cầu |
| `victim_report` | max(20; 0,05%) | Cớ gốc là báo cáo |
| `sealed` | max(300; 1%) | Mọi vụ niêm phong. Trong đó phần lấy mẫu đã cam kết được **giữ riêng trước**; cớ yếu tối đa 1/3 của trần |
| `inbound_trace` | max(20; 0,01%) | Ngoài lõi demo |

*Khách hoạt động* = số `Party` có giao dịch hoàn tất trong 90 ngày trước đầu kỳ; chốt ở đầu kỳ.

| Luật | Nội dung |
| --- | --- |
| **7.C1** | Vụ được mở `open` khi **mọi** đồng hồ áp cho nó còn dưới 100% **trước** khi trừ. Cụm cuối được vượt; không cắt cụm |
| **7.C2** | Trừ theo **cớ gốc**: `sealed_escalation` trừ đồng hồ của cớ đầu tiên, và `total` |
| **7.C3** | Đếm không gộp theo `onboarding_group` (việc gộp chỉ dùng khi xếp hàng) |
| **7.C4** | Chạm 80%: ghi `PopulationCapReached{80}`; hàng đợi xếp lại **chỉ theo harm** (bỏ thưởng dải, tốc độ, chờ) tới hết kỳ |
| **7.C5** | Chạm 100%: vụ mới chạy niêm phong (hoãn). harm ≥ `policy.harm_high` (1 tỷ) thì rút hai người; cả hai đồng ý thì mở ngay |
| **7.C6** | `sealed` chạm 100%: cớ yếu và vụ hoãn xếp hàng chờ kỳ sau, không đóng; lấy mẫu không bị ảnh hưởng |
| **7.C7** | **Cấm nới vì chạm trần**: từ lúc một đồng hồ chạm 80% tới hết kỳ, `PolicyVersionActivated{loosen}` nào hạ ngưỡng phát hiện, hạ τ, hay nâng trần đều chỉ có `effective_from` từ kỳ **sau nữa**; tầng ghi từ chối giá trị sớm hơn |
| **7.C8** | `PopulationCapReached` ghi đúng một lần mỗi (kỳ, đồng hồ, mức), không mang tham chiếu nào |

**Tính thử cụm mồi** (10.000 khách, trần 100; mồi có điểm phát hiện cao hơn, harm thấp; một Ponzi harm 3 tỷ xuất hiện ngày 12; 200 lần lặp):

| Cụm mồi | Ponzi thật được đọc bằng |
| --- | --- |
| 0 | Đường thường 100% |
| 40 | Lối hai người 93%, đường thường 7% |
| 120 | Lối hai người 99,5% |
| 120, **bỏ** lối `harm_high` | Chờ kỳ sau 99,5% |

Cụm mồi làm cạn được trần; cái giữ vụ lớn không bị hoãn là lối `harm_high`. Ponzi **nhỏ hơn** `harm_high` thì vẫn bị hoãn tới kỳ sau: giới hạn đã biết, và là lý do vụ hoãn không được đóng.

## 5. Rút người

### 5.1 Thuật toán

```
nhóm   = người có vai đòi hỏi, đang làm việc, không quá policy.reviewer_open_max (10) vụ đang giữ
loại   = mục 5.2
thứ tự = sắp (nhóm) theo HMAC(seed_kỳ, mục_đích ‖ mã_việc ‖ mã_người)
người  = n người đầu không bị loại
```

`seed_kỳ` cam kết trong bộ chính sách trước kỳ, do vai kiểm toán giữ, mở sau kỳ. `DrawProof` ghi `pool_hash`, cam kết, vị trí, danh sách bị loại. Kiểm toán phát lại được mọi lượt rút.

- **Không ai tự nhận, chỉ định, hay đổi vụ.**
- Người được rút không làm trong `review_sla`: người kế tiếp trong **cùng** thứ tự. Quá `policy.redraw_max` (2) lần bỏ trên một vụ thì báo động kiểm toán. Thứ tự cố định nên đồng bọn chỉ tới lượt khi mọi người đứng trước cùng bỏ.
- Còn dưới `policy.pool_min` (2) người đủ điều kiện: vụ chờ, báo động. Không nới điều kiện loại.

### 5.2 Ai bị loại

Với một vụ V trên cụm K:

1. người có `ConflictCheckPerformed.result` khác `clear` với K;
2. **mọi** người đã yêu cầu điều tra, xác nhận báo cáo, hay duyệt cớ trên K (hoặc trên cụm có chung thành viên lõi với K) trong 180 ngày, **dù cớ đó có thành vụ hay không**;
3. người quyết mở vụ niêm phong mà V nối từ nó qua `trigger_ref`, ở mọi bậc nối;
4. người đã ký trên V (khi rút người thứ hai, thứ ba).

### 5.3 `ConflictCheckPerformed`

Chạy `find_shared_links` và quan hệ chuyển tiền trực tiếp trong 365 ngày, từ tài khoản của người đó tới mọi thành viên cụm ở bậc lõi và mở rộng.

| `result` | Khi |
| --- | --- |
| `linked` | Có liên kết, hoặc có ít nhất một khoản chuyển trực tiếp với thành viên lõi |
| `unknown` | Công cụ lỗi, hoặc người đó chưa khai danh sách tài khoản trong năm |
| `clear` | Còn lại, kể cả người đã khai là không có tài khoản nào trong tổ chức |

Kết quả chỉ tầng điều phối đọc; người bị loại không biết mình bị loại vì vụ nào.

### 5.4 Cỡ nhóm

Xác suất hai người được rút **đều** là đồng bọn, khi trong nhóm có c đồng bọn:

| Nhóm | c = 2 | c = 3 | Ít nhất một trong hai là đồng bọn (c = 2) |
| --- | --- | --- | --- |
| 4 | 16,7% | 50% | 83% |
| 6 | 6,7% | 20% | 60% |
| 8 | 3,6% | 10,7% | 46% |
| 12 | 1,5% | 4,5% | 32% |
| 20 | 0,5% | 1,6% | 19% |

Với quyết định một người ký thì cột cuối mới là con số đáng lo, nên các quyết định gỡ nghi rủi ro đều đòi hai người (mục 6). Tổ chức **nên** có nhóm từ 8 người. Dưới 6 thì giao diện quản trị hiện cảnh báo thường trực. Người của nhóm điều tra ở tổ chức nhỏ có thể được bổ sung từ kiểm toán nội bộ; đó là cấu hình vai, không phải ngoại lệ của luật.

## 6. Khi nào cần người thứ hai

Tầng ghi **tính lại** `approvals_required`; người hay agent khai thấp hơn thì từ chối.

```
gỡ_nghi_rủi_ro(V) =
     c1_verdict là mẫu nghi ngờ  VÀ ( hồ sơ dự phòng | insufficient | challenge_status = not_run
                                      | stale_claims_dropped )
  HOẶC hồ sơ dựa trên override unresolved_ambiguous
  HOẶC hồ sơ dựa trên novel_legit
  HOẶC override làm hạ mẫu của c1_verdict
```

| Quyết định | Số người |
| --- | --- |
| Kết luận `not_suspicious` | 2 nếu `gỡ_nghi_rủi_ro`, còn lại 1 |
| Kết luận `monitor` | **Như `not_suspicious`** |
| Kết luận `suspicious_report` | 1. Nếu hồ sơ kết luận hợp pháp mà người kết luận ngược lại: 1, kèm `reason_codes` |
| Mở vụ từ hồ sơ niêm phong | 2, rút ngẫu nhiên |
| Mở vụ do người yêu cầu | Người yêu cầu và 1 người rút ngẫu nhiên |
| Mở vụ từ ≥ 5 báo cáo, không tín hiệu | 2, rút ngẫu nhiên |
| Mở vụ khi trần ở 100% | 2, chỉ khi harm ≥ `harm_high` |
| Nới phạm vi vượt trần của vụ | 1, rút ngẫu nhiên khi vụ chưa có người được giao |
| Giải tên quá `reveal_per_case` | 2 |
| `user_warning` | 2 |
| `account_restriction` | Theo mẫu hành động, tối thiểu 2 |
| `suspicious_activity_report`, `trace_request` | Theo mẫu hành động, tối thiểu 1 |
| **Bác** `suspicious_activity_report` khi `agent_verdict` hoặc `c1_verdict` là mẫu nghi ngờ hay chưa xếp được mẫu (9.Q15) | 2 |
| **Bác** `user_warning` đang đủ điều kiện; **thu hồi** hạn chế hay cảnh báo khi claim vẫn đúng (9.Q11) | 2 |
| `user_warning` khi đang soạn báo cáo | 2, sau 48 giờ, kèm `escalation` |
| Chính sách hoặc gói `loosen` | 2 |

- "Dựa trên" override: bỏ override đó ra thì giả thuyết đứng đầu đổi. Bộ kiểm tính.
- Người thứ hai không thấy kết luận và lý do của người thứ nhất cho tới khi ghi xong. Bất đồng: rút người thứ ba, chọn một trong hai (phần 4).
- `monitor` rồi hết hạn tự đóng. Nếu `monitor` chỉ cần một người thì đó là lối bác không cần người thứ hai: duyệt vét cạn mọi tổ hợp điều kiện, **179 tổ hợp** né được; với luật trên, 0.

## 7. Nới phạm vi

- Mỗi vụ được thêm tự động tối đa `policy.scope_auto_max` = max(5; 50% số tài khoản ban đầu), **cộng dồn cả vụ**. Vượt: người duyệt. Vụ niêm phong vượt: không được nới, đi tiếp với phạm vi đang có.
- Tài khoản được thêm rồi bị bỏ (`removed_refs`) không trả lại hạn mức.
- `more_requested` và câu hỏi trên hồ sơ không nới được phạm vi.

## 8. Theo dõi lạm dụng

Tính mỗi tháng, vai kiểm toán đọc, không có tên chủ thể:

| Số đo | Bắt cái gì |
| --- | --- |
| Tỷ lệ đồng ý và tỷ lệ "trúng" theo cặp (người yêu cầu, người duyệt) | Thông đồng |
| Theo người duyệt: "đã bác, sau 180 ngày cụm bị kết luận có vấn đề", và ngược lại | Nội gián bảo kê, hoặc làm hại |
| Tỷ lệ bỏ lượt của từng người | Né vụ, hoặc nhường cho đồng bọn |
| Tỷ lệ đồng ý mở vụ niêm phong theo người | Đóng dấu cho xong |
| Số lần giải tên theo người và theo vụ | Tò mò |
| Số lần trần chạm 80%, 100%; số vụ hoãn và thời gian chờ | Cụm mồi |
| Tỷ lệ không chấm được ở niêm phong | Văn bản độc |

Báo động theo người khi lệch quá 3 độ lệch chuẩn của nhóm và có ≥ 20 quyết định. Đây là cớ để kiểm toán xem, không tự phạt ai.

## 9. Tham số

| Tham số | Khởi điểm | Nguồn |
| --- | --- | --- |
| Các trần ở mục 4.3 | Bảng | Thiết kế |
| `harm_high` | 1 tỷ đồng | Đặc tả (thiết kế để trống số) |
| `signal_window` | 90 ngày | Đặc tả |
| `reports_direct` | 5 | Thiết kế |
| `requests_per_month`, `basis_audit_rate` | 3; 10% | Đặc tả |
| `weak_cooloff` | 7 ngày | Đặc tả |
| `n_blind` | 5 mỗi tháng | Đặc tả |
| Cỡ mẫu mỗi tháng | 2/3 trần `sealed`, trừ phần đệm 10% | Đặc tả |
| `reveal_per_case` | 20 | Đặc tả |
| `reviewer_open_max`, `redraw_max`, `pool_min` | 10; 2; 2 | `pool_min` thiết kế, còn lại đặc tả |
| Thời hạn loại người của mục 5.2 | 180 ngày | Đặc tả |
| `scope_auto_max` | max(5; 50%) | Đặc tả |

## 10. Quyết định của đặc tả (đã duyệt 30/11)

| Mã | Quyết định | Vì sao |
| --- | --- | --- |
| **7.Q1** | Kết luận `monitor` cần người thứ hai như `not_suspicious` | `monitor` tự đóng khi hết hạn, nên là lối bác một người ký: 179 tổ hợp né được |
| **7.Q2** | Bác báo cáo giao dịch đáng ngờ trên cụm mà máy thấy nghi cần 2 người | Cùng lý do: đây là quyết định gỡ nghi |
| **7.Q3** | Đối tác hiện tên giả theo mặc định; giải tên từng người, tối đa 20 mỗi vụ | Hiện sẵn thì một vụ Ponzi đọc hết trần cả tháng |
| **7.Q4** | Vượt ngưỡng niêm phong tính trên cả `c1_verdict` lẫn `agent_verdict` | Không người nào xem, nên agent không được một mình làm sạch |
| **7.Q5** | Mẫu ngẫu nhiên: nửa theo tỷ lệ, nửa dồn sát ngưỡng; báo hai cận trên | Thiết kế muốn dồn sát ngưỡng. Tính thử: lợi khi ca bỏ sót nằm sát ngưỡng, hại khi chúng rải đều |
| **7.Q6** | Tiểu mẫu chấm mù là vụ `random_sample` **mở**, rút riêng | Phần 4 chỉ có `random_sample` niêm phong, mà chấm mù thì phải có người đọc. Đã sửa bảng mục 1 phần 4 |
| **7.Q7** | Seed = HMAC(seed giữ bởi kiểm toán, hash sổ tại mốc) | Không bên nào một mình biết trước ai được chọn |
| **7.Q8** | Người yêu cầu, xác nhận, duyệt cớ bị loại **kể cả khi cớ không thành vụ** | Cụm đã có vụ thì yêu cầu không nối `trigger_ref`, nên luật loại theo chuỗi bỏ sót họ |
| **7.Q9** | Yêu cầu lại trên cùng cụm tiếp theo thứ tự rút cũ | Thay nhau yêu cầu cho tới khi trúng đồng bọn |
| **7.Q10** | Cấm nới khi chạm trần: hiệu lực từ kỳ sau nữa | Thiết kế cấm nhưng chưa nói ép bằng gì; chỉ lùi sang kỳ sau thì đợi vài ngày là xong |
| **7.Q11** | Thẻ niêm phong chỉ có mã và bậc | Thiết kế cho "điểm và mã chỉ báo"; điểm chính xác kèm harm chính xác nhận ra được cụm |
| **7.Q12** | `unknown` chỉ khi chưa khai tài khoản; người không có tài khoản là `clear` | Nếu không, nhóm duyệt cạn vì nhân viên dùng ngân hàng khác |
| **7.Q13** | `harm_high` = 1 tỷ đồng | Thiết kế chưa có số; đây là lối duy nhất cho vụ lớn khi cụm mồi làm cạn trần |
| **7.Q14** | 7 ngày nguội cho cớ yếu, chờ chứ không bỏ | Chống đốt đồng hồ niêm phong mà không cho kẻ gian mua miễn nhiễm |
| **7.Q15** | `stale_claims_dropped` trên cụm C1+ thấy nghi cần hai người | Kẻ gian chuyển tiền liên tục để ép bỏ claim |

**Giới hạn đã biết:** quen biết ngoài đời không để dấu trên sổ; tài khoản thuê không liên kết với người yêu cầu không bị loại khỏi phép tính tín hiệu; nhóm duyệt nhỏ thì rút ngẫu nhiên yếu; Ponzi nhỏ hơn `harm_high` bị hoãn khi trần cạn.

## 11. Test phải đạt

| Mã | Tình huống | Kết quả phải có |
| --- | --- | --- |
| 7.T1 | Người yêu cầu dùng 20 tài khoản liên kết tạo fan-in rồi yêu cầu | Không tín hiệu; niêm phong |
| 7.T2 | Yêu cầu trên cụm đang có vụ mở; trên cụm không có; bị từ chối; hết hạn | Người yêu cầu thấy cùng một dòng, cùng lúc |
| 7.T3 | Ba người thay nhau yêu cầu cùng cụm | Người duyệt lấy tiếp theo thứ tự cũ |
| 7.T4 | Căn cứ mở ra không khớp `basis_commitment` | Báo động, khóa quyền yêu cầu |
| 7.T5 | Báo cáo khai giao dịch không có trong sổ | Không thành cớ |
| 7.T6 | 5 báo cáo, hai cái chung thiết bị | Đếm 4; niêm phong |
| 7.T7 | 5 báo cáo độc lập, một người rút từ chối | Niêm phong, không bỏ |
| 7.T8 | Người xác nhận báo cáo được rút làm người duyệt | Bị loại |
| 7.T9 | Niêm phong: agent hạ Ponzi bằng `novel_legit` | Vượt ngưỡng |
| 7.T10 | Niêm phong chạm K | Không chấm được; rút hai người |
| 7.T11 | Người duyệt vụ niêm phong mở API đọc hồ sơ | Từ chối; chỉ có thẻ |
| 7.T12 | Một đồng ý, một từ chối | `scored_unread`; không mở |
| 7.T13 | Luật phát hiện bật khi cụm đang có vụ niêm phong lấy mẫu | Vụ thường mới |
| 7.T14 | Vụ hoãn vì trần, thử đóng | Từ chối |
| 7.T15 | Phát lại lượt lấy mẫu với seed đã mở | Đúng tập cũ |
| 7.T16 | Ước lượng trên dân số giả lập, 400 lần | Không chệch (trung bình trong ±10% khi đủ 12 tháng); cận trên phủ ≥ 95% |
| 7.T17 | Cụm được chọn có cảnh báo sau đó | Vẫn chấm, vẫn tính |
| 7.T18 | Chấm mù: gọi API lấy kết luận trước `DossierReviewed` | Từ chối |
| 7.T19 | Một chủ thể trong ba vụ cùng kỳ | Đồng hồ `total` đếm 1 |
| 7.T20 | Mở bảng 400 nhà đầu tư dạng tên giả | Trần không đổi |
| 7.T21 | Giải tên người thứ 21 | Cần người thứ hai |
| 7.T22 | Còn 3 chỗ, cụm 20 người | Được mở; đồng hồ vượt; vụ sau niêm phong |
| 7.T23 | Trần 85%, hàng đợi | Xếp đúng theo harm |
| 7.T24 | Trần 100%, harm 3 tỷ, hai người đồng ý | Mở ngay |
| 7.T25 | Trần 100%, harm 500 triệu | Hoãn |
| 7.T26 | `PolicyVersionActivated{loosen}` khi đồng hồ ở 82%, hiệu lực kỳ sau | Từ chối |
| 7.T27 | `sealed_escalation` từ cớ yếu | Trừ đồng hồ `human_request` và `total` |
| 7.T28 | Cớ yếu dùng hết 1/3 đồng hồ niêm phong | Cớ yếu chờ; lấy mẫu vẫn chạy |
| 7.T29 | Phát lại mọi lượt rút của kỳ | Đúng người |
| 7.T30 | Người đầu bỏ lượt ba lần trên các vụ khác nhau, hai lần trên một vụ | Người kế cùng thứ tự; báo động ở lần thứ ba của một vụ |
| 7.T31 | Nhóm còn 1 người đủ điều kiện | Chờ, báo động; không nới |
| 7.T32 | Nhân viên đã khai không có tài khoản | `clear` |
| 7.T33 | Vét cạn mọi tổ hợp điều kiện của mục 6 | Không có kết luận gỡ nghi rủi ro nào qua được với một người |
| 7.T34 | Người thứ nhất khai `approvals_required = 1` khi phải là 2 | Từ chối |
| 7.T35 | Người thứ hai thử đọc kết luận của người thứ nhất trước khi ghi | Từ chối |
| 7.T36 | Nới phạm vi ba lần, mỗi lần dưới trần, cộng lại vượt | Lần thứ ba cần người |
| 7.T37 | Cụm vừa niêm phong hôm qua, cớ yếu mới | Chờ tới ngày thứ 7 rồi chạy |
