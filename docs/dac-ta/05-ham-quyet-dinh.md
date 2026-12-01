# Phần 5. Hàm quyết định: override, phản biện, độ tin cậy

Phần này là chỗ AI thật sự quyết. Nguyên tắc: **AI tự do chọn đường điều tra, ghép phép thử và lật bảng chỉ báo; AI không tự cho điểm.** Điểm do một hàm cố định tính từ bảng. Muốn đổi kết quả thì phải đổi bảng, và đổi bảng thì phải có claim chịu được phản biện.

- **Bảng chỉ báo**: mỗi chỉ báo của mỗi mẫu một ô, với một trong bốn trạng thái.
- **Lật giảm** (`down`): làm bớt nghi ngờ. **Lật tăng** (`up`): làm thêm nghi ngờ.
- **Loại tham chiếu**: một kiểu cụm có đáp án trong tập tham chiếu, ví dụ "hụi bỏ thăm", "Ponzi trả lãi qua nhà cung cấp giả".
- **τ**: ngưỡng để một mẫu nghi ngờ được coi là khớp.

## 1. Từ dữ liệu tới kết luận

```
score_typology (mọi gói)  →  bảng thô
ca trông giống tất định   →  bảng tất định        → xếp hạng → c1_verdict
override còn hiệu lực     →  bảng sau override    → xếp hạng → agent_verdict
                              └→ hàm g → confidence của từng mẫu nghi ngờ
```

Cả hai kết luận cùng ghi trong `DossierSubmitted`; hồ sơ dùng `agent_verdict`. `c1_verdict` và `agent_verdict` đều do bộ kiểm tính lại, không lấy từ agent.

## 2. Bảng chỉ báo

### 2.1 Bốn trạng thái

| Trạng thái | Nghĩa |
| --- | --- |
| `met` | Chỉ báo đạt |
| `failed` | Chỉ báo trượt, với đủ tầm nhìn |
| `not_evaluable` | Không đủ dữ liệu để nói |
| `explained` | Chỉ báo đạt, nhưng một giả thuyết hợp pháp đang đứng giải thích được nó |

Thứ bậc nghi ngờ: `met` ≥ `not_evaluable` ≥ `explained` = `failed`.

### 2.2 Luật chuyển

| Luật | Nội dung |
| --- | --- |
| **5.B1** | Chỉ ô `met` mới thành `explained`. `not_evaluable` không che được, dù bởi ca trông giống, `novel_legit` hay override chỉ báo |
| **5.B2** | Ca trông giống đứng tất định khi **mọi** dấu hiệu tách của nó đạt, đánh giá được, và không nhiễm. Nó che đúng các chỉ báo trong `explains`, viết dạng `<gói>:<chỉ báo>`; được che chỉ báo của gói khác nếu khai |
| **5.B3** | Lật tăng `indicator`: ô thành `met`, bất kể đang là gì. Lật tăng `look_alike`: gỡ ca đó khỏi bảng, các ô nó che trở về trạng thái thô |
| **5.B4** | Một ô vừa bị che vừa được lật tăng thì là `met` |
| **5.B5** | Thứ tự áp override không đổi kết quả |
| **5.B6** | Ca trông giống bị dữ liệu bác (ví dụ quỹ từ thiện mà tiền chi về chính cụm) và gói khai `demote_to_unclassified`: cụm được coi như có một override `unclassified` đang đứng |

## 3. Hàm g

Với mỗi mẫu m: `g_m = σ(b + Σ_j điểm_j)`, trong đó σ là hàm logistic và

| Trạng thái của chỉ báo j | `điểm_j` |
| --- | --- |
| `met` | `w_j` |
| `not_evaluable` | `u_j` |
| `failed`, `explained` | 0 |

Ràng buộc: `w_j` ≥ `u_j` ≥ 0; chỉ báo cốt lõi có `w_j` ≥ `policy.core_weight_min` (0,1) và `w_j` > `u_j`.

- **Khớp một lần** trên bảng **tất định** của C1+, seed tinh chỉnh, có ràng buộc trên, chính quy hóa L2. So với bản luật của gói (bảng điểm do gói khai, cùng ràng buộc): lấy bản báo nhầm ít hơn ở độ phủ 85%, đo bằng kiểm chéo **theo loại ca**. Đóng băng thành `g_version`, dùng chung cho mọi cấu hình so sánh.
- `confidence` làm tròn 3 chữ số thập phân. Chỉ mẫu nghi ngờ có `confidence`.
- **Điều kiện lõi:** mẫu m chỉ **đủ điều kiện đứng đầu** khi mọi chỉ báo cốt lõi của nó là `met`. `g_m` vẫn được hiện khi không đủ điều kiện.
- τ đặt trên seed tinh chỉnh ở độ phủ 85%, do người ngoài đội chốt, nằm trong bộ chính sách.

Cách kiểm: vét cạn mọi bảng của một mẫu (4^n). Bản thử với 8 chỉ báo: 0 vi phạm đơn điệu trên 65.536 bảng; 20.000 cặp bảng và override ngẫu nhiên: lật giảm không bao giờ làm tăng g, lật tăng không bao giờ làm giảm g, đổi thứ tự không đổi kết quả.

## 4. Xếp hạng giả thuyết

Chạy trên bảng tương ứng (tất định cho `c1_verdict`, sau override cho `agent_verdict`):

```
1. Các mẫu nghi ngờ đủ điều kiện và g ≥ τ: xếp theo g giảm dần;
   hòa thì theo thứ tự cố định policy.typology_order. Có thì mẫu đầu danh sách đứng đầu.
2. Không có: override unclassified đang đứng, hoặc 5.B6          → "chưa xếp được mẫu"
3. Không có: LUẬT KHÔNG BỎ SÓT LÕI bị vi phạm                     → "chưa xếp được mẫu"
4. Không có: có ca trông giống hoặc novel_legit đứng VÀ liên quan → giả thuyết hợp pháp đó
5. Không có: còn AlertRaised trên cụm trong cửa sổ của vụ         → "chưa xếp được mẫu"
6. Còn lại                                                         → "không có mẫu nào khớp"
```

**Liên quan:** ca thuộc gói có luật phát hiện đã bật trên cụm, **hoặc** có ít nhất một chỉ báo trong `explains` là `met` trên bảng thô. Nhiều ca liên quan thì lấy ca che nhiều trọng số g nhất; hòa thì theo `policy.look_alike_order`. Ca đứng mà không liên quan chỉ ghi "loại trừ mẫu X".

**Luật không bỏ sót lõi.** Với mọi mẫu m có `g_m` ≥ τ trên **bảng thô** (không xét điều kiện lõi): giả thuyết hợp pháp chỉ được đứng đầu khi mọi chỉ báo cốt lõi của m, trên bảng đang xét, là `failed` hoặc `explained`. Còn một lõi `met` hay `not_evaluable` thì kết quả là "chưa xếp được mẫu".

Vì sao cần: mẫu Ponzi đòi cả hai lõi cùng đạt, nên chỉ cần gỡ hay làm mù **một** lõi là nó mất điều kiện đứng đầu. Không có luật này, một override chỉ có bằng chứng cho một lõi, hoặc một chặng tiền bị đẩy ra ngoài tầm nhìn, đủ để giả thuyết hợp pháp lên đứng đầu.

Ví dụ (8 chỉ báo, lõi là 1 và 2; trọng số minh họa; τ = 0,5; m = đạt, f = trượt, n = không đánh giá được):

| Ca | Bảng thô | g thô | `c1_verdict` | `agent_verdict` |
| --- | --- | --- | --- | --- |
| Ponzi rõ | mmmmmmmf | 0,961 | Ponzi | Ponzi |
| Hụi thật, cổng bật, ca hụi đứng | fffmffmf | 0,100 | Hụi | Hụi |
| Hụi online: `novel_legit` che 1, 2, đủ bằng chứng dương | mmfmffmf | 0,786 | Ponzi | Hợp pháp chưa có trong gói; đóng cần hai người |
| Như trên, chỉ lõi 1 có bằng chứng dương | mmfmffmf | 0,786 | Ponzi | Chưa xếp được mẫu |
| Như trên, phép thử bắt buộc trượt | mmfmffmf | 0,786 | Ponzi | Ponzi |
| Một lõi mù, ca quỹ nhóm đứng | nmmmmmmf | 0,881 | Chưa xếp được mẫu | Chưa xếp được mẫu |
| Một lõi mù, agent lật tăng lõi đó | nmmmmmmf | 0,881 | Chưa xếp được mẫu | Ponzi |
| Kiểu mới, ca quỹ nhóm đứng, `unclassified` đứng | ffffmfff | 0,069 | Quỹ nhóm | Chưa xếp được mẫu |
| Ca đứng không liên quan, còn cảnh báo | fffffmff | 0,063 | Chưa xếp được mẫu | Chưa xếp được mẫu |

## 5. Override

### 5.1 Bốn loại

| `target_kind` | `down` | `up` | `target_id` | `explains` |
| --- | --- | --- | --- | --- |
| `indicator` | Ô thành `explained` | Ô thành `met` | Mã chỉ báo | Với `down`: đúng chỉ báo đó |
| `look_alike` | Cho ca này đứng | Gỡ ca này | Mã ca | Chép từ gói; agent không đổi |
| `novel_legit` | Một giải thích hợp pháp chưa có trong gói | Không có | Hằng `novel_legit` | Bắt buộc khai |
| `unclassified` | Không có | "Đây là kiểu chưa ai biết" | Hằng `unclassified` | Rỗng |

`override_key` = hash(`case_id`, `target_kind`, `target_id`, `direction`); tối đa `policy.override_attempts` (3) lần mỗi khóa trong cả vụ. Đổi câu chữ không mở thêm lượt. Hết lượt thì mục đó giữ giá trị tất định.

`id` = hash dạng chuẩn của mọi trường còn lại. Đổi nội dung là override mới, phải phản biện lại. Mỗi lần `propose_override`, bộ kiểm ghi `AgentStepRecorded{agent_id = validator, tool = check_override}` **cả khi đạt lẫn khi không**, nên sổ cho biết override nào đã qua bước 1.

### 5.2 Điều kiện theo loại

**Mọi lật giảm:**

1. Mọi lật giảm **được đưa vào hồ sơ** thuộc `explains` của cùng một giả thuyết hợp pháp (cùng `hypothesis_id`). Nộp lẫn hai giả thuyết thì hồ sơ bị trả, agent chọn một. Nếu không, agent lật từng chỉ báo yếu bằng nhiều lý do rồi cộng dồn.
2. Với mọi chỉ báo cốt lõi **đổi trạng thái** do override, kể cả qua `explains` của một ca trông giống: có ít nhất một **bằng chứng dương** riêng cho chỉ báo đó. Thiếu thì riêng chỉ báo đó giữ giá trị tất định; phần còn lại của override vẫn áp.
3. Không claim nào nhiễm.
4. Mỗi chỉ báo trong `explains` cần ít nhất một claim có sức phân biệt **đo trên chính chỉ báo đó** (mục 6). Chỉ báo không có thì không được che, và không được loại khỏi phép thử (b) ở mục 7.

**Bằng chứng dương** là claim mà mọi lá đều không nhạy với dữ liệu chưa thấy (phần 3 mục 4.1), **hoặc** có `coverage` ≥ 90%; và đã trừ tiền quay vòng trên cụm suy rộng.

**`novel_legit` và `unclassified`** không có loại tham chiếu của chính nó, nên thay vế "đúng ở phía được ủng hộ" bằng: ít nhất hai claim có sức phân biệt, từ **hai công cụ khác nhau**, chỉ dùng toán tử một chiều (`≥`, `≤`, `exists`, `trend_*`).

**`unclassified`** thêm: cả hai claim không nhiễm; mỗi claim đúng ở ≤ 20% cụm hợp pháp tham chiếu **đo gộp**, và ≤ 20% cụm thuộc loại của **mỗi** ca trông giống đang đứng; agent đã chạy mọi ca trông giống của mọi gói (đọc từ sổ). Giả thuyết này không có `confidence`, luôn tính là báo, và ở vụ niêm phong là vượt ngưỡng.

**Lật tăng:** đã thử ít nhất một ca trông giống có `explains` chứa chỉ báo đó (không có ca nào thì miễn); ít nhất một claim không nhiễm; `external_category` không phải căn cứ duy nhất; sức phân biệt đo ngược chiều.

## 6. Sức phân biệt

Câu hỏi: claim này có tách được hai phía không, hay chỉ là một câu đúng mà vô nghĩa?

### 6.1 Tập tham chiếu

Seed tinh chỉnh đóng băng (`reference_set_version`), ít nhất 50 cụm mỗi loại. Nằm ở một tenant riêng mà không vai agent nào đọc được; chỉ bộ kiểm chạy vị từ trên đó. Loại tham chiếu của lõi demo: các biến thể Ponzi và các ca hợp pháp, liệt kê ở phần 6. Nhóm Ponzi giả dạng hụi là **một loại riêng**.

**Cùng tuổi.** Cụm tham chiếu đo ở `as_of` có cùng tuổi (số kỳ kể từ khoản vào đầu tiên của người trả không liên kết) với cụm đang xét. Cụm đã sụp hay ngừng trước tuổi đó thì đo ở kỳ cuối trước khi dòng vào chính dừng (kỳ cuối có dòng vào ≥ 20% mức trung vị của chính nó).

### 6.2 Đưa về khuôn

| Trong claim | Thành |
| --- | --- |
| Định danh | Vai: `core`, `extended`, `new_payer`, `returning_payer`, `depositor`, `net_winner`, `verified_org`, `operator`, `ring_member`, `external_in_network`, `external_out`. Không thay được thì claim không hợp lệ |
| Ngày, khung thời gian | Số kỳ tính ngược từ kỳ hiện tại của cụm |
| Số tiền | Chia cho tổng vào từ người trả không liên kết trong cùng khung |
| Số đếm | Chia cho số người trả không liên kết |
| `=`, `in[a,b]` trên số tuyệt đối | Không hợp lệ |
| So với tham số của bộ chính sách | Giữ nguyên; coi là đã về khuôn |

Ngưỡng đổi cùng lúc với đại lượng: claim "≥ 12 người" trên cụm có 60 người trả thành "≥ 20%".

### 6.3 Cách đo

Cho claim c và chỉ báo j của mẫu m:

| Claim dùng để | Phía đối diện | Phía được ủng hộ |
| --- | --- | --- |
| Lật giảm j | Các loại của m, chỉ lấy cụm có j = `met` | Loại của ca trông giống; với `indicator`: loại của giả thuyết hợp pháp mà nó thuộc về |
| Phản bác một lật giảm j | Mọi loại hợp pháp, chỉ lấy cụm có j = `met` | Các loại của m |
| Lật tăng j, hoặc gỡ một ca | Mọi loại hợp pháp | Các loại của m |

Hợp lệ khi đủ cả ba:

1. với **từng** loại phía đối diện còn ≥ 30 cụm đánh giá được: c đúng ở ≤ 20% số cụm đó;
2. có ít nhất một loại phía đối diện còn ≥ 30 cụm đánh giá được;
3. có ít nhất một loại phía được ủng hộ mà c đúng ở ≥ 20% số cụm, và ≥ 2 lần tỷ lệ cao nhất ở phía đối diện. (`novel_legit`, `unclassified`: thay như mục 5.2.)

Cụm `not_evaluable` bị loại khỏi mẫu số. Lọc "j = `met`" không đủ 30 cụm ở một loại thì loại đó bị bỏ qua; không loại nào đủ thì claim không hợp lệ cho j.

Kết quả trả cho agent chỉ là đạt hay không. Số đo chỉ nằm trong `AgentStepRecorded` của bộ kiểm, và **không vai agent nào đọc được bước đó**.

## 7. Phản biện

### 7.1 Phép thử bắt buộc

Lõi chạy, không phải LLM. Không lặp lại lời gọi đã sinh `c1_verdict`: luật C1+ vừa chạy vốn đã không minh oan được, chạy lại thì mọi lật giảm đúng đều chết.

Cho lật giảm, với m là **mẫu nghi ngờ có `g_m` cao nhất trên bảng tất định**:

- **(a) Dàn dựng xấu nhất.** Chạy lại mọi claim của override trên cụm suy rộng, đã trừ quay vòng, đã bỏ đối tác liên kết, ở ba biến thể: tham số chuẩn (V0), cửa sổ lệch −1 kỳ, +1 kỳ.
- **(b) Luật còn lại.** Mọi **chỉ báo** của m không nằm trong phần `explains` được chấp nhận theo 5.2.4. Ca trông giống khác bị trượt không tính là "nghiêng về mẫu nghi ngờ".

| Kết quả, xét theo thứ tự | Khi |
| --- | --- |
| **Trượt** | Một claim sai ở V0; hoặc một chỉ báo cốt lõi còn lại là `met` |
| **Không nhìn thấy đủ** | Một claim `not_evaluable` ở V0; hoặc một chỉ báo cốt lõi còn lại là `not_evaluable` |
| **Lưng chừng** | Một claim đúng ở V0 nhưng sai hoặc `not_evaluable` ở cửa sổ lệch; hoặc một chỉ báo không cốt lõi còn lại là `met` hoặc `not_evaluable` |
| **Đạt** | Còn lại |

Khi override che cả hai lõi, phần (b) không bao giờ ra "trượt". Chỗ giữ cửa lúc đó là: bằng chứng dương riêng cho từng lõi, sức phân biệt riêng cho từng lõi, phần (a), và hai người ký (vì override làm hạ mẫu của `c1_verdict`).

Cho lật tăng: chạy các ca trông giống có `explains` chứa chỉ báo đó. Kết quả hiện trong hồ sơ, không chặn.

### 7.2 Phản bác

Agent phản biện nêu phản bác là một claim, hoặc một `test_request{target_kind, target_id, tool, params}`. Phản bác **hợp lệ** khi: phát lại đúng ở `dossier_offset`; không nhiễm nếu bảo vệ phía hợp pháp; có sức phân biệt ngược chiều (6.3). `test_request` được đo như claim "chỉ báo j là `met` ở `params`".

Ý kiến không kèm phản bác có kiểu không có hiệu lực. Phản biện trả `fail` hay `unresolved` mà không kèm phản bác chạy được, và không phải `unresolved_blind` có `scope_gap_refs`, thì tính là một lỗi ngữ nghĩa của phản biện.

Phản biện luôn chọn 3 bằng chứng bác bỏ mạnh nhất (`top_contradictions`). Không có phản biện thì bộ kiểm chọn 3 chỉ báo `failed` hoặc `explained` có `w_j` lớn nhất.

### 7.3 Phán quyết

`status` của mỗi override do lõi **tính**, xét theo thứ tự:

| `status` | Khi |
| --- | --- |
| `not_run` | Phép thử bắt buộc chưa chạy xong |
| `failed_mandatory` | Phép thử bắt buộc trượt |
| `refuted` | Có phản bác hợp lệ |
| `unresolved_blind` | Phép thử bắt buộc không nhìn thấy đủ |
| `unresolved_ambiguous` | Lưng chừng |
| `stands` | Đạt, và không phản bác nào hợp lệ |

Phán quyết chung lái máy trạng thái: `fail` nếu có `refuted` hoặc `failed_mandatory`; không thì `unresolved` nếu còn `unresolved_*` hay `not_run`; không thì `pass`. Tính trên lật giảm; `refuted` ở lật tăng chỉ hiện, không làm `fail`.

### 7.4 Hiệu lực

| `status` | Lật giảm | Lật tăng |
| --- | --- | --- |
| `stands` | Áp | Áp |
| `unresolved_ambiguous` | Áp; đóng "không đáng ngờ" cần hai người | Áp |
| `refuted`, `failed_mandatory`, `unresolved_blind`, `not_run` | Không áp; hiện riêng cho người duyệt | Áp, kèm phản bác |

Lật tăng không cần phản biện đồng ý vì người vẫn kết luận. Khi lật tăng đổi mẫu đứng đầu: hành động của **cả hai** mẫu còn hiệu lực trong hồ sơ, và hạ mẫu của `c1_verdict` cần người thứ hai. Nếu không, đẩy một cụm Ponzi sang mẫu khác là mất cảnh báo người dùng.

Không LLM nào mở khóa hay phủ quyết bằng ý kiến suông: chỉ phép thử và phản bác phát lại đúng mới có hiệu lực.

## 8. Phép thử mới và việc học

- Id của một phép thử do agent ghép = `claim_id` sau khi về khuôn. Nhờ đó đếm được nó đã được chấp nhận bao nhiêu lần, qua nhiều vụ, mà không mang định danh nào.
- `novel_test = true` khi id đó chưa có trong gói nào. Người duyệt thấy cờ; không phải chờ người trước khi nộp.
- Phép thử được chấp nhận ở ≥ `policy.k_sources` vụ độc lập thì đủ điều kiện đề xuất thành dấu hiệu tách, qua vòng học có cổng. Lõi demo chỉ **đếm**, không đề xuất.

## 9. Tham số

| Tham số | Khởi điểm | Nguồn |
| --- | --- | --- |
| `disc_opposite_max`, `disc_support_min`, `disc_ratio` | 20%, 20%, 2 | Thiết kế |
| `disc_min_clusters` | 30 | Thiết kế |
| `ref_min_per_type` | 50 | Thiết kế |
| `coverage_positive` | 90% | Thiết kế |
| `override_attempts` | 3 | Thiết kế |
| `core_weight_min` | 0,1 | Đặc tả |
| `tau` | Theo độ phủ 85%, người ngoài chốt | Thiết kế |
| `typology_order`, `look_alike_order` | Theo thứ tự phát hành gói | Đặc tả |
| `collapse_share` (kỳ cuối của cụm đã sụp) | 20% | Đặc tả |

## 10. Quyết định của đặc tả (đã duyệt 30/11)

| Mã | Quyết định | Vì sao |
| --- | --- | --- |
| **5.Q1** | **Luật không bỏ sót lõi** ở bước xếp hạng | Tính thử: override chỉ đủ bằng chứng cho một lõi vẫn đưa giả thuyết hợp pháp lên đầu; một lõi bị làm mù cùng một ca trông giống đang đứng cũng vậy |
| **5.Q2** | "Luật còn lại" ở phép thử (b) là các **chỉ báo**, không phải dấu hiệu tách của ca trông giống khác | Vòng 10 để ngỏ. Nếu tính cả ca khác thì không override nào đạt `stands` |
| **5.Q3** | Chỉ báo không cốt lõi `not_evaluable` ở (b) là lưng chừng, không phải "không nhìn thấy đủ" | Thiết kế viết "có phần dưới ngưỡng phủ". Theo nghĩa đen, gần như mọi cụm có tiền mặt đều làm mất hiệu lực lật giảm đúng |
| **5.Q4** | Chỉ ô `met` mới che được | Che `not_evaluable` là gỡ nghi bằng chỗ không nhìn thấy |
| **5.Q5** | Sức phân biệt đo **trên từng chỉ báo**: chỉ lấy cụm tham chiếu có chỉ báo đó đạt | Thiết kế nói "claim chỉ làm căn cứ cho mục nó được đo trên đó" nhưng chưa nói đo thế nào |
| **5.Q6** | `status` do lõi tính, phản biện khai khác thì tầng ghi từ chối | LLM không được phủ quyết bằng ý kiến |
| **5.Q7** | Ghi bước kiểm override cả khi đạt; số đo chỉ bộ kiểm đọc | Vòng 10: sổ không có dấu của override đã qua; và lộ số đo thì dò được tập tham chiếu |
| **5.Q8** | Nộp lẫn lật giảm của hai giả thuyết thì trả hồ sơ | Thiết kế cấm cộng dồn nhưng chưa nói xử lý ra sao |
| **5.Q9** | Một ô vừa bị che vừa được lật tăng là `met` | Phải có thứ tự; nghi ngờ thắng vì người còn kết luận |
| **5.Q10** | Không mẫu nào đủ điều kiện thì `confidence` để trống, `g` chỉ hiện trong bảng | Hiện một điểm cao cạnh "chưa xếp được mẫu" dễ khiến người duyệt hiểu nhầm |
| **5.Q11** | `refuted` ở lật tăng không tạo `fail` | Nếu tạo, phản biện ép được lượt sửa trên lật tăng, trái với "không cần phản biện đồng ý" |

**Hệ quả cần biết của 5.Q1:** luật này áp cho cả C1+. Một ca hợp pháp che được một lõi mà không che lõi kia nay ra "chưa xếp được mẫu" (tức là báo) thay vì hợp pháp. Báo nhầm có thể tăng ở cả hai cấu hình; `explains` của từng ca trông giống ở phần 6 phải khai đủ lõi mà nó thật sự giải thích được.

## 11. Test phải đạt

| Mã | Tình huống | Kết quả phải có |
| --- | --- | --- |
| 5.T1 | Vét cạn bảng của mọi mẫu đã phát hành | g đơn điệu; điều kiện lõi đơn điệu |
| 5.T2 | Bảng và override ngẫu nhiên, 20.000 lượt | Giảm không tăng g; tăng không giảm g; thứ tự áp không đổi kết quả |
| 5.T3 | Mọi dòng ví dụ ở mục 4 | Đúng hai cột kết luận |
| 5.T4 | Đẩy một chỉ báo từ `failed` sang `not_evaluable` | g không giảm |
| 5.T5 | Claim "có khoản 1.234.567 đ" làm căn cứ | Không về khuôn được, không hợp lệ |
| 5.T6 | Claim đúng ở 90% mọi loại, cả hai phía | Không hợp lệ (đối diện > 20%) |
| 5.T7 | Claim đúng ở 1% mọi loại | Không hợp lệ (ủng hộ < 20%) |
| 5.T8 | Claim đúng ở 100% hụi, 5% các loại hợp pháp khác, dùng để phản bác một lật giảm hụi | Không hợp lệ: đo từng loại, hụi 100% |
| 5.T9 | Thêm 10 gói mới vào registry | Kết quả 5.T6–5.T8 không đổi |
| 5.T10 | "Còn khả năng chi trả" trên Ponzi 4 tuần tuổi | Đo ở tuổi 4 tuần của tham chiếu; không hợp lệ |
| 5.T11 | Dấu hiệu tiền chéo dây trên Ponzi không có dây | `not_evaluable`, loại khỏi mẫu số; loại "giả dạng hụi" vẫn được đo |
| 5.T12 | Hai claim cùng một công cụ cho `novel_legit` | Không đủ |
| 5.T13 | `novel_legit` dùng `in[0,2; 0,4]` | Không hợp lệ |
| 5.T14 | `unclassified` khi chưa chạy hết ca trông giống | Không hợp lệ |
| 5.T15 | Đề xuất lần thứ tư cùng khóa, đổi câu chữ | Từ chối; mục giữ giá trị tất định |
| 5.T16 | Lật giảm lõi bằng claim `≤` phủ 80% | Không có bằng chứng dương; riêng lõi đó giữ nguyên |
| 5.T17 | Lật hai lõi, chỉ một có bằng chứng dương | "Chưa xếp được mẫu" |
| 5.T18 | Hồ sơ có lật giảm từ hai giả thuyết | Trả |
| 5.T19 | Claim đúng ở cụm lõi, sai trên cụm suy rộng | `failed_mandatory` |
| 5.T20 | Đối tác xác nhận nhà cung cấp thật ra liên kết với cụm | Bỏ khi dàn dựng xấu nhất; `failed_mandatory` nếu claim dựa vào nó |
| 5.T21 | Phản biện trả `refuted` mà không có phản bác hợp lệ | Tầng ghi từ chối; tính một lỗi của phản biện |
| 5.T22 | Phản bác phát lại đúng nhưng không có sức phân biệt | Không có hiệu lực |
| 5.T23 | Phản biện không chạy được | `not_run`; mọi lật giảm không áp; lật tăng vẫn áp |
| 5.T24 | Lật tăng đổi mẫu đứng đầu từ Ponzi sang mẫu khác | Hành động của cả hai mẫu còn; cần người thứ hai |
| 5.T25 | Lật tăng chỉ dựa trên `external_category` | Không hợp lệ |
| 5.T26 | Agent khai `agent_verdict` khác giá trị tính | Điền đè |
| 5.T27 | Agent thử đọc bước `check_override` của bộ kiểm | Không thấy số đo |
| 5.T28 | Quỹ từ thiện mà tiền chi về tài khoản liên kết với cụm | 5.B6, "chưa xếp được mẫu" |
| 5.T29 | Không override nào | `agent_verdict` = `c1_verdict` |
| 5.T30 | Cùng override, hai vụ cùng loại | Cùng id phép thử sau khi về khuôn |
