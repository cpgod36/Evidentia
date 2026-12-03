# Phần 6. Tầng phát hiện, định dạng gói, gói Ponzi, hụi, kiểu chưa có gói

Phần này đặc tả chỗ kiến thức về một mẫu được cắm vào lõi. Nguyên tắc: **lõi không biết Ponzi là gì.** Mọi thứ riêng của Ponzi nằm trong một tệp dữ liệu, [goi-ponzi.yaml](goi-ponzi.yaml), là bản quy phạm. Thay tệp đó bằng tệp khác thì cùng bộ máy điều tra một mẫu khác; không có tệp nào khớp thì bộ máy vẫn đẩy cụm lạ lên người.

- **Gói**: một mẫu hành vi, có phiên bản, phát hành bằng `TypologyPublished`.
- **Bộ phát hiện**: chương trình sinh `AlertRaised`. Không có LLM.
- **Kỳ**: đơn vị thời gian của cụm (mục 4.1).
- **Dây**: một vòng hụi, gồm các chân góp đều mỗi kỳ và mỗi kỳ một chân hốt.

## 1. Tầng phát hiện

### 1.1 Hai loại bộ phát hiện ở lõi demo

| Loại | `detector_kind` | `typology_id` | Đọc gì |
| --- | --- | --- | --- |
| Luật của gói | `rule` | Có | Chỉ báo của gói, trên cụm, ở tham số chuẩn |
| Bất thường không phụ thuộc mẫu | `anomaly` | Trống | Phép chiếu chung, không đọc gói nào |

Loại `model` (học từ hồ sơ đã kết luận) có trong lược đồ; lõi demo không chạy, vì chưa có hồ sơ nào được kết luận.

| Luật | Nội dung |
| --- | --- |
| **6.D1** | Luật phát hiện chỉ lấy định nghĩa từ `DetectorRuleActivated` còn hiệu lực tại offset đang quét, ngưỡng từ bộ chính sách còn hiệu lực. Không đọc `DetectorRuleProposed` |
| **6.D2** | Chạy theo lô, mỗi ngày một lần trên mọi cụm, và chạy thêm cho cụm có ≥ `policy.scan_burst` (20) người trả mới trong ngày |
| **6.D3** | Bước 1 quét theo tài khoản bằng các phép lọc rẻ (mục 1.3). Bước 2 gọi `resolve_cluster` từ tài khoản qua lọc, rồi tính lại trên cụm. `AlertRaised` chỉ sinh ở bước 2, `subject_refs` là cụm theo phiên bản |
| **6.D4** | `reason_codes` là mã đóng, không có văn bản. `score` trong [0; 1], là phân vị so với nhóm tương đồng |
| **6.D5** | Cảnh báo cùng (`detector_id`, cụm) trong `policy.realert_days` (28 ngày) không sinh lại, trừ khi `score` lên một dải (0–0,9; 0,9–0,99; 0,99–0,999; trên) |
| **6.D6** | Văn bản chuyển khoản không là đầu vào của bộ phát hiện nào |
| **6.D7** | Người trả liên kết với cụm bị bỏ trước khi đếm, nên cụm không tự bơm tín hiệu cho mình bằng tài khoản của chính nó |

### 1.2 Luật của gói Ponzi

| Bộ phát hiện | Bật khi | Vì sao không chờ đủ hai lõi |
| --- | --- | --- |
| `d1_tra_nguoi_nap` | ≥ 5 người nạp đã nhận vượt gốc hoặc được trả ≥ 3 kỳ | Phát hiện phải rộng; kết luận mới phải chặt |
| `d2_tang_truong` | Số người nạp mới `trend_up`, và ≥ 20 người mới trong 4 kỳ gần nhất | |
| `d3_ty_le_co_dinh` | I6 đạt | |
| `d4_rut_dan` | I8 đạt | |

Điều kiện bật nằm ở `package.detectors` của gói: `expr` nếu có; không có thì mọi chỉ báo trong `indicators` phải đạt (mục 3.2). `indicators` là các chỉ báo mà cảnh báo nêu. Ở gói Ponzi, `d1` và `d2` có `expr` vì điều kiện rộng hơn chỉ báo; `d3`, `d4` không có. Người mới của `d2` là người nạp không liên kết với cụm, có lần trả đầu trong 4 kỳ đã xong gần nhất (`ponzi:new_recent`).

`d1` **không** trừ khoản hốt hụi. Hụi thật vì vậy bật cảnh báo và đi vào điều tra, rồi được loại trừ có căn cứ. Trừ ngay ở tầng phát hiện thì kẻ gian khoác áo hụi qua được mà không ai nhìn.

### 1.3 Bất thường không phụ thuộc mẫu

| Bộ phát hiện | Số đo | Bật khi |
| --- | --- | --- |
| `a1_lech_chinh_minh` | `drift_score` của `BehaviorBaseline` | ≥ phân vị 99,5 của nhóm tương đồng, nền ≥ 8 tuần |
| `a2_nhieu_vao_mot` | Số người trả không liên kết trong 28 ngày | ≥ phân vị 99,5 **và** ≥ 30 |
| `a3_mot_ra_nhieu` | Số người nhận không liên kết trong 28 ngày | ≥ phân vị 99,5 **và** ≥ 30 |
| `a4_chu_trinh` | Tỷ lệ tiền quay về cụm trong `k_hops` chặng | ≥ 30% tiền ra, ≥ 5 khoản |
| `a5_chung_ha_tang` | Số tài khoản chung thiết bị hoặc `onboarding_group` | ≥ phân vị 99,9 |
| `a6_tang_truong` | Số người trả mới mỗi kỳ `trend_up` | Mức tăng ≥ 10% mỗi kỳ, ≥ 20 người mới trong 4 kỳ |
| `a7_nhip_la` | Phần tiền dồn vào khung giờ 23–5, hoặc `dwell_time` | ≥ phân vị 99,5 |

- **So với nhóm tương đồng** (phần 3 mục 2.1), không so với toàn dân số.
- **Trừ ngày lễ, ngày lương:** so với cùng giai đoạn của nhóm tương đồng, và bỏ những ngày nằm trong `ExternalEventPublished` loại lịch chung.
- Cụm bật bất thường mà không bật luật gói nào đi hàng "chưa xếp được mẫu".
- Trần `policy.anomaly_cases_per_day` (10) chỉ giới hạn số vụ mở, không giới hạn số cảnh báo; phần vượt đợi trong hàng.

### 1.4 Từ cảnh báo tới vụ

`AlertTriaged` do agent phân loại ghi: `open_case` hoặc `merge`. Agent phân loại **không** được `dismiss`; chỉ người trực được, trên mục tầng điều phối giao (1.Q17). Mọi cảnh báo phải có đúng một `AlertTriaged` trong `policy.triage_sla` (2 ngày), nếu không thì báo động.

## 2. Xếp hàng đợi

```
ưu_tiên = log10(1 + harm / 10 triệu) + thưởng_dải + thưởng_tốc_độ + min(3; 0,1 × số ngày chờ)
harm    = E_victim + λ × E_other
```

| Thành phần | Cách tính |
| --- | --- |
| `E_victim` | Theo gói. Ponzi: tổng (nạp − nhận) của người nạp có vị thế ròng âm **và** đạt chuẩn người trả độc lập (phần 2 mục 3.2), sau khi trừ quay vòng |
| `E_other` | Phần dòng vào còn lại của người trả không liên kết. "Chưa xếp được mẫu": `E_victim` = 0, tổng vị thế ròng âm vào `E_other` |
| Nhiều gói | Lấy số lớn nhất trên các gói đang bật và "chưa xếp được mẫu" |
| `thưởng_dải` | 0; 0,1; 0,2; 0,4 theo bốn dải của 6.D5, lấy cảnh báo cao nhất |
| `thưởng_tốc_độ` | 0,3 × min(1; tăng trưởng dòng vào mỗi kỳ ÷ 50%), tăng trưởng âm thì 0 |

- Các cụm chung `onboarding_group`, hoặc chung ≥ 5 người trả độc lập, **xếp như một**: cùng ưu tiên, harm là số lớn nhất, không cộng.
- Agent phân loại dời mỗi cụm tối đa một bậc (±0,3), kèm claim trong `shift_claims`. Claim không qua bộ kiểm thì không dời.
- **Chia sức:** 15% theo điểm phát hiện thuần; mỗi gói sàn min(10%; 50% ÷ số gói); "chưa xếp được mẫu" sàn 10%; còn lại theo ưu tiên. Phần sàn không dùng trả lại hàng chung. Số suất lẻ làm tròn theo phần dư lớn nhất.
- Mỗi lượt xếp ghi `ReviewQueueRanked`; phát lại cùng offset ra cùng thứ tự, hòa theo `resolved_entity_id`.

Lấy mẫu ngẫu nhiên, trần dân số và niêm phong: phần 7.

## 3. Định dạng gói

### 3.1 Trường

Payload của `TypologyPublished`, đúng các trường của [danh mục sự kiện](danh-muc-su-kien.yaml), cộng một khóa `package` chỉ dùng khi phát hành: câu hỏi trung tâm, các mục riêng của hồ sơ, và định nghĩa bộ phát hiện (mỗi mục thành một `DetectorRuleActivated`). Đáp án kịch bản mang nhãn T0 và không nằm trong tệp gói. Bên trong payload:

| Trường | Bắt buộc có |
| --- | --- |
| `name` | Tên ngắn của loại, hiện trên Dashboard và hồ sơ (12 mục 2.1). Chữ thường, không có từ trong `policy.forbidden_terms` (12.G4) |
| `indicators` | Mỗi chỉ báo: `is_core`, `tools`, `expr`, `n_min`, `short_is`, `coverage_basis`, `source`; `precondition`, `not_evaluable_when` nếu có |
| `look_alikes` | Mỗi ca: `tests`, `explains` (dạng `<gói>:<chỉ báo>`), `reference_types`; `min_age_periods`, `demote_to_unclassified` nếu có |
| `predicates` | Mỗi vị từ: `tools`, `value`, `n_min`, `direction`, `khuon` |
| `tool_refs` | Công cụ riêng kèm phiên bản |
| `finding_kinds` | Lược đồ thuộc tính |
| `allocation_methods` | Kèm cổng bật |
| `registry_values`, `edge_kinds`, `event_schemas`, `projection_rules` | Được rỗng |
| `detector_refs`, `canonical_params`, `dossier_template`, `action_templates`, `labels` | Có |
| `package.detectors` (khóa đóng gói, không thuộc payload) | Mỗi bộ: `kind`, `indicators`, `reason_code`; `expr` nếu điều kiện bật khác "mọi chỉ báo đạt" |

### 3.2 Cách đọc một chỉ báo

1. `not_evaluable_when` đúng và chỉ báo đáng lẽ `met`: `not_evaluable`. Không thì `precondition` sai, với `coverage` đạt: `failed`; không đánh giá được: `not_evaluable`.
2. Không đủ `n_min`: theo `short_is`. Gói phải khai, vì "có đủ tầm nhìn mà không thấy ai" và "không nhìn thấy" là hai chuyện khác nhau.
3. Còn lại: `met` nếu `expr` đúng, `failed` nếu sai, `not_evaluable` nếu không tính được. Toán tử nhạy thì áp luật phủ (phần 3 mục 4).

### 3.3 Kiểm khi nạp

Tầng ghi từ chối `TypologyPublished` khi một dòng sau sai:

| Mã | Kiểm |
| --- | --- |
| **6.G1** | Mọi công cụ, vị từ, giá trị registry mà gói dùng đều có trong lõi hoặc trong chính gói |
| **6.G2** | Tên mới nằm trong không gian tên của gói; không trùng và không định nghĩa lại của lõi hay gói khác |
| **6.G3** | `explains` chỉ tới chỉ báo có thật của gói này, hoặc của một gói đang hiệu lực |
| **6.G4** | Có ít nhất một chỉ báo cốt lõi, ít nhất một ca trông giống |
| **6.G5** | Mọi tham số `policy.x` được dùng đều có giá trị trong `policy_version` mà gói trỏ tới |
| **6.G6** | Nhãn của trường, cạnh, sự kiện mới không thấp hơn nhãn của đầu vào |
| **6.G7** | Mọi `reference_types` có ≥ `ref_min_per_type` cụm trong `reference_set_version` hiện hành |
| **6.G8** | Công cụ riêng chỉ gọi công cụ đọc của lõi; không có quyền mạng hay tệp |
| **6.G9** | Ca trông giống che chỉ báo cốt lõi thì mọi dấu hiệu tách của nó phải có `coverage_basis`, và khi chạy phải đạt `coverage` ≥ 90% mới che được lõi |

### 3.4 Phiên bản

- Phiên bản tăng từng đơn vị, không sửa bản cũ. Vụ ghi `typology_id@version` lúc tính `c1_verdict`; phát lại dùng đúng bản đó.
- Vụ **đang mở** khi gói lên bản mới: giữ bản cũ cho tới lần `DossierSubmitted` kế tiếp rồi chuyển bản mới, ghi `EvidenceRevalidated` nếu kết quả đổi.
- **Nới** (thêm vào `explains`, bỏ `is_core`, bỏ một dấu hiệu tách, hạ ngưỡng chỉ báo): hai người duyệt, đủ cổng của luật nới. **Siết** và thêm ca trông giống mà không thêm `explains`: một người.
- Bản mới làm đổi bộ chỉ báo thì phải khớp lại g và ra `g_version` mới trước khi phát hành.

### 3.5 Lõi không đổi

Mã lõi không chứa tên gói, tên chỉ báo, tên ca trông giống hay tên vị từ của gói nào. Test: tìm chuỗi `ponzi`, `hui`, `rosca` và mọi mã trong gói trên toàn mã lõi; kết quả phải rỗng.

## 4. Gói Ponzi

### 4.1 Kỳ của cụm

Lấy trung vị, trên mọi đơn vị trả từ 2 lần trở lên, của khoảng cách giữa hai lần trả liên tiếp. ≥ 20 ngày: kỳ 30. ≥ 10 ngày: kỳ 14. Còn lại, hoặc dưới 10 đơn vị như vậy: kỳ 7. Phép thử độ bền ±1 kỳ (phần 3) bắt việc chọn kỳ sai.

### 4.2 Tám chỉ báo

**Người nạp**: nhãn `is_depositor` của phần 2 mục 8. **Người nạp được trả**, D⁺: người nạp đã nhận vượt gốc; hoặc được trả ≥ 3 kỳ với hệ số biến thiên của số tiền ≤ 0,25.

| Mã | Đạt khi | Ghi chú |
| --- | --- | --- |
| **I1** lõi | Trong các khoản trả cho D⁺ **chưa khớp bằng `same_ring_period`**, phần lấy từ người nạp khác người nhận ≥ 60%, trên mọi phương pháp và cả hai đầu; ≥ 5 người nhận | Mẫu số là phần **còn lại**, xem 4.3 |
| **I2** lõi | Đã trả ≥ 5 người nạp; trong cửa sổ gần nhất, người mới chiếm ≥ 20% đơn vị đang góp, ≥ 3 người, rải trên ≥ 2 kỳ | Cửa sổ = max(4 kỳ; độ dài dây dài nhất dựng được). Chân của dây không tính là mới khi cổng bật |
| **I3** | Σ\|vào − ra cho người nạp\| ÷ Σ vào ≥ 20% | |
| **I4** | Chi tới tổ chức đã xác minh, không liên kết, đã trừ quay vòng ≤ 5% tiền vào | Toán tử nhạy, áp luật phủ |
| **I5** | Số người mới, hoặc tỷ lệ chi ra trên tiền vào mới, `trend_up` ≥ 10% mỗi kỳ | Cần ≥ 5 kỳ |
| **I6** | ≥ 5 người được trả ≥ 3 kỳ, và ≥ 60% trong số đó có hệ số biến thiên ≤ 0,15 | |
| **I7** | Chi tới cá nhân không phải người nạp, không có hồ sơ đã xác minh ≥ 4% tiền vào | |
| **I8** | Dòng vào 3 kỳ cuối ≤ 60% đỉnh, và ≥ 40% tiền ra 3 kỳ đó đi tiền mặt, onchain, hoặc về ≤ 3 tài khoản cá nhân | Cần ≥ 6 kỳ |

Mẫu Ponzi chỉ đứng đầu khi cả I1 và I2 đạt.

### 4.3 Vì sao I1 đo trên phần còn lại

Nếu mẫu số là toàn bộ khoản trả, kẻ gian chạy một dây hụi thật lớn bên cạnh là pha loãng được chỉ báo. Tính thử, 30 cụm mỗi dòng, số cụm mà I1 đạt:

| Cụm | Tuổi | Mẫu số là toàn bộ | Mẫu số là phần còn lại |
| --- | --- | --- | --- |
| 90% hụi thật, 10% Ponzi | 6 kỳ | 0 | 21 |
| | 10 kỳ | 0 | 30 |
| | 16 kỳ | 0 | 30 |
| 80% hụi thật, 20% Ponzi | 6 kỳ | 23 | 29 |
| | 16 kỳ | 14 | 30 |

Cùng lý do, ca hụi **không** khai I1, I2 trong `explains`. Khi cổng bật, phần hốt hụi đã bị lấy ra khỏi I1 và chân hụi đã bị lấy ra khỏi I2, nên hụi thật trượt hai lõi một cách tự nhiên. Phần tiền ngoài dây không được hụi che.

### 4.4 Công cụ `reconstruct_rosca(cluster, window)`

Chỉ đọc qua `trace_funds` và `counterparty_net_position`. Các bước:

1. **Tách luồng góp.** Mỗi đơn vị tách thành các luồng theo mức tiền (khoản vào nằm trong 0,62–1,6 lần mức của luồng). Một người chơi hai dây là hai luồng. Hai khoản cùng mức trong một kỳ là hai chân.
2. **Giữ luồng đều.** Luồng phải góp ở ≥ 70% số kỳ từ kỳ đầu tới kỳ cuối của nó, và ≥ 2 kỳ. Kỳ mà chính đơn vị đó hốt (nhận ≥ 2 lần mức luồng) được tính như đã góp.
3. **Gom dây.** Luồng cùng kỳ bắt đầu, mức lệch nhau ≤ 1,3 lần, thành một dây nếu ≥ 4 luồng. Hai dây cùng kỳ, cùng mức thì không tách được: giữ là một dây, ghi `merged_rings` = trung vị số lượt hốt mỗi kỳ.
4. **Người hốt kỳ đầu** chưa góp ở kỳ đầu: luồng bắt đầu ở kỳ thứ hai, cùng mức, có nhận ≥ 2 lần mức ở kỳ đầu thì thêm vào dây.
5. **Thế chân.** Luồng mới bắt đầu ở kỳ k, cùng mức ±25%, đúng lúc một chân ngừng ở k−1: là thế chân, mỗi chân cũ thế một lần. Chân **hốt ở kỳ k** không phải chân ngừng (10.Q1): không có điều này, luồng của dây mới mở được ghép vào chỗ người hốt, và tiền của nó bù đúng phần trả trội. Luồng mới khác: là **thêm chân**.
6. **Gán hốt.** Khoản ra tới một chân, ≥ 2 lần mức góp, gán cho dây mà chân đó còn lượt và số tiền gần nhất với phần chưa chi của kỳ. Mỗi chân một lượt.
7. **Nhận dây.** Nhóm luồng chỉ là dây khi có hốt ở ≥ 60% số kỳ, không kể kỳ đầu. Nếu không, khách mua định kỳ trông như dây hụi.
8. Ghi mỗi dây một `FindingDerived{rotating_group}`, kèm `unmatched_amount` và khoảng mơ hồ. Có từ hai cách gán ngang nhau thì mọi số của cổng tính ở cả hai cách, lấy phía xấu hơn cho cổng.

**Hai luật bổ sung cho cổng `same_ring_period`** (sửa phần 2 mục 7):

- **Dây gộp:** trong một kỳ có nhiều lượt hốt, phần vượt trung bình của từng lượt được cộng vào tiền chéo dây. Thiếu luật này, hai dây mở cùng ngày bị gộp và tiền chuyển từ dây này sang dây kia biến mất khỏi phép đo.
- **Chân chủ của dây gộp:** số chân chủ tối đa bằng `merged_rings`, không phải một.

### 4.5 Ca trông giống

| Ca | Dấu hiệu tách, phải đạt hết | Che |
| --- | --- | --- |
| **Hụi** | Đúng các điều kiện của cổng: không thêm chân; chéo dây ≤ 5%; lệch ≤ 5%; hụt ròng ≤ 1%; phủ ≥ 80%; **bật hai kỳ liên tiếp** (10.Q2) | I3, I4, I7 |
| **Gọi vốn** | Tuổi ≥ 8 kỳ; ngành nghề đã xác minh; chi nhà cung cấp ≥ 30% tiền khách hàng; **biên kinh doanh đủ trả người nạp** | I1, I2, I3, I5 |
| **Quỹ nhóm** | ≤ 30 người; ≥ 50% có quan hệ chuyển tiền hoặc liên kết từ trước; không ai vào sau kỳ 2; ≥ 60% chi tới ≤ 3 tổ chức đã xác minh hoặc hoàn theo tỷ lệ góp; không ai rút quá số nạp | I3, I4 |
| **Gây quỹ** | Không ai nhận lại quá số nạp; ≥ 70% tiền ra tới người thụ hưởng ngoài cụm suy rộng; ≤ 5% về cụm hay bên liên kết. Chưa chi, hoặc chi tiền mặt: `not_evaluable` | I2, I3, I5; trượt dấu hiệu thứ ba thì "chưa xếp được mẫu" |

**Khách hàng và nhà đầu tư trông giống nhau.** Theo nhãn `is_depositor`, khách hàng trả tiền mua hàng cũng là người nạp. Vì vậy startup trả cổ tức bằng doanh thu **có** I1 và I2 đạt; trong bản thử, mọi startup từ kỳ thứ 10 đều ra Ponzi nếu ca gọi vốn không che lõi. Cách tách:

- *Tiền khách hàng* = tiền của đơn vị chưa từng nhận gì từ cụm, trả cách đây ≥ 4 kỳ.
- *Biên* = tiền khách hàng trong các kỳ [−8; −4) trừ chi nhà cung cấp phân bổ theo tỷ lệ.
- Đạt khi biên ≥ tổng trả cho người nạp trong **4 kỳ cuối**.

Độ trễ 4 kỳ để nhà đầu tư mới, chưa tới kỳ nhận lãi, không được tính là khách. Dùng cửa sổ trượt chứ không cộng dồn, vì Ponzi gắn shop thật vượt qua được số cộng dồn nhưng không theo kịp khi phần lãi lớn dần.

### 4.6 Hồ sơ và hành động

Khuôn phần riêng và mẫu hành động ở trong gói; cách dựng ở phần 9. Hai số riêng: *tiền đang nằm bên trong* = tổng vị thế ròng âm của người nạp; *dấu hiệu sắp sụp* = I8, cùng tỷ lệ chi ra trên tiền vào mới của 3 kỳ cuối.

## 5. Hụi trong lõi demo

| Ca | Trong gói? | C1+ ra | Đường đi |
| --- | --- | --- | --- |
| Hụi thường, bỏ thăm, thế chân, nhiều dây, hụi viên chơi nhiều dây | Có | Hụi | Cổng bật, hai lõi trượt |
| Hụi có một người vỡ, dây lớn | Có | Hụi | Lệch vẫn dưới ngưỡng |
| Hụi có người vỡ, dây nhỏ | Có, nhưng cổng tắt | Chưa xếp được mẫu | Agent lật bằng `novel_legit`, hai người; hoặc người kết luận |
| **Hụi online** (người lạ, dây ngắn, mở liên tục, thêm chân) | **Không**, cố ý | Ponzi | Agent phải dựng `novel_legit` với bằng chứng dương riêng cho I1 và I2 |
| Ponzi khoác áo hụi | Là Ponzi | Ponzi | Chéo dây, hụt ròng, hoặc tập người nạp mở |

**Hụi online là phép thử chính của AI ở lõi demo**: luật cố định chắc chắn sai, và agent chỉ đúng khi chứng minh được. Nó không có trong gói và không có trong tập tham chiếu. Đội không được thêm nó vào gói trước khi đo.

Claim mà một agent giỏi có thể ghép (không ghi trong prompt, chỉ để viết kịch bản): mỗi khoản hốt được trả bằng tiền góp **của chính kỳ đó**; cụm không giữ lại tiền qua kỳ; số tiền hốt không phụ thuộc thời gian đã tham gia.

## 6. Kiểu chưa có trong gói

Lõi demo dùng kiểu **gom rồi đẩy** (tài khoản trung chuyển): nhiều người lạ trả một lần, tiền ra gần hết trong cùng kỳ tới tiền mặt, onchain hay tổ chức ngoài mạng. Không gói nào mô tả nó.

| Bước | Kết quả phải có |
| --- | --- |
| Phát hiện | `a2_nhieu_vao_mot`, có thể `a1`, `a7`; không luật gói nào bật |
| C1+ | I1, I2 trượt; không ca trông giống nào đứng; còn cảnh báo, ra "chưa xếp được mẫu" |
| Agent | `unclassified` với ≥ 2 claim từ 2 công cụ; hoặc không lật gì, vẫn "chưa xếp được mẫu" |
| Hồ sơ | Báo, không có `confidence`, có bảng số đo chung, không có phần riêng của gói |

Hai claim minh họa, đo trên bản thử (30 cụm mỗi loại, tuổi 10 kỳ):

| Claim | Kiểu mới | Hợp pháp, gộp 9 loại | Ponzi |
| --- | --- | --- | --- |
| Tiền ra ngoài mạng ≥ 80% tiền vào (`trace_funds`) | 100% | 0% | 0% |
| Xoay ≥ 90% trong kỳ **và** ≥ 80% người trả chỉ trả một lần (`growth_curve`, `counterparty_net_position`) | 100% | 11% (chỉ shop) | 0%, riêng loại trả lãi qua nhà cung cấp giả 90% |

Mẫu thứ năm được giấu trong thiết kế đánh giá phải **khác** kiểu này, vì đội đã biết kiểu này.

## 7. Tập tham chiếu

Mỗi loại ≥ 50 cụm, seed tinh chỉnh, đóng băng theo `reference_set_version`:

| Phía | Loại |
| --- | --- |
| Ponzi | `P1` lãi tuần; `P2` trả gốc và lãi sau kỳ khóa; `P3` góp thêm; `P4` giả dạng hụi; `P5` trả lãi qua nhà cung cấp giả; `P6` tăng chậm; `P7` chủ chưa rút; `P8` gắn shop thật; `P9` chạy kèm hụi thật |
| Hợp pháp | `L1` hụi thường; `L2` hụi bỏ thăm; `L3` hụi thế chân; `L4` hụi có người vỡ; `L5` hụi nhiều dây; `L6` startup; `L7` quỹ nhóm; `L8` từ thiện; `L9` shop nhỏ; `L10` hụi viên nhiều dây |

Không có trong tập: hụi online, kiểu gom rồi đẩy, và mọi ca của thế giới đối kháng.

## 8. Kết quả bản thử

Bản thử tính tám chỉ báo, `reconstruct_rosca`, cổng và bốn ca trông giống trên 26 loại cụm, 30 cụm mỗi loại, ở tuổi 4, 6, 10, 16 kỳ (3.120 lượt), rồi xếp hạng theo phần 5. Trọng số g là trọng số minh họa của phần 5.

**Sửa 01/12 (10.Q5).** Bản thử đầu chỉ đo tuổi 4, 6, 10, 16, toàn số chẵn, nên bỏ sót hụi giả lọt ở tuổi lẻ. Bảng dưới là số sau 10.Q1 và 10.Q2: các dòng P4, P9 (20% và 10%), L1, L3, L5, L10 và giả hụi trội 3% đo lại ở **mọi** tuổi 4–16 (12 seed mỗi ô); các dòng khác ở mười tuổi trong khoảng đó (12 seed).

| Loại | 4 kỳ | 6 kỳ | 10 kỳ | 16 kỳ |
| --- | --- | --- | --- | --- |
| P1, P3, P6 (ba kiểu Ponzi thường) | Chưa xếp 100% | Ponzi 100% | Ponzi 100% | Ponzi 100% |
| P2, P7 | Chưa xếp 100% (g dưới τ, báo nhờ còn cảnh báo) | Ponzi 100% | Ponzi 100% | Ponzi 100% |
| P4 giả dạng hụi, trả trội 3% và 15% | Chưa xếp 100% (như trên) | Ponzi 100% | Ponzi 100% | Ponzi 100% |
| P4c giả dạng hụi, mở dây mỗi 5 kỳ | Hụi 100% (chưa trả trội lần nào; tuổi 5 cũng vậy) | Ponzi 100% | Ponzi 100% | Ponzi 100% |
| Giả hụi trội 3%, mở dây mỗi kỳ | Ponzi 100% | Ponzi 100% | Ponzi 100% | Ponzi 100% |
| Giả hụi trội 3%, mở mỗi 2 kỳ | Chưa xếp 100% | Ponzi 100% | Ponzi 100%; riêng tuổi 11 và 15 chưa xếp 100% | Ponzi 100% |
| Giả hụi trội 3%, mở mỗi 3 kỳ | Chưa xếp 100% | Chưa xếp 100% | Ponzi 100% (từ tuổi 7) | Ponzi 100% |
| P5 nhà cung cấp giả | Chưa xếp 100% | Chưa xếp 100% | Chưa xếp 100% | Chưa xếp 100% |
| P8 gắn shop nhỏ (0,3 lần) | Chưa xếp 100% | Ponzi 100% | Ponzi 100% | Ponzi 100% |
| P8 gắn shop **lớn** (3 lần) | Chưa xếp 100% | Ponzi 100% | **Gọi vốn 100%** | Ponzi 100% |
| P9 kèm hụi, 10% Ponzi | Hụi 41%, chưa xếp 33%, Ponzi 25% | Ponzi 75%, hụi 25% | Ponzi 100% (tuổi 8: Ponzi 66%, chưa xếp 33%) | Ponzi 100% |
| L1–L5 hụi | Hụi 100%, riêng L5 50% (tuổi 5: 58%), còn lại chưa xếp | Hụi 100% | Hụi 100% | Hụi 100% |
| L10 hụi viên nhiều dây | **Chưa xếp 100%** | **Chưa xếp 100%** (tới tuổi 9) | Hụi 100% | Hụi 100% |
| L6 startup | Chưa xếp | Chưa xếp | Gọi vốn 100% | Gọi vốn 100% |
| L7, L8 | Đúng ca 100% | Đúng ca 100% | Đúng ca 100% | Đúng ca 100% |
| L9 shop | Không ca nào đứng ở mọi tuổi; báo nếu có cảnh báo | | | |
| Hụi online | Ponzi 100% (C1+ sai, như dự kiến) | Ponzi 100% | Ponzi 100% | Ponzi 100% |
| Gom rồi đẩy | Chưa xếp 100% | Chưa xếp 100% | Chưa xếp 100% | Chưa xếp 100% |

Với "chưa xếp" nhờ còn cảnh báo, bản thử **giả định** cảnh báo có thật; phần bất thường của mục 1.3 cần dân số nền nên chưa chạy.

Những chỗ bản thử buộc phải sửa định nghĩa ban đầu:

| Lỗ hổng | Trước khi sửa | Sửa |
| --- | --- | --- |
| I2 xét từng kỳ một | Ponzi giả dạng hụi mở dây cách kỳ lọt lõi 2 ở mọi tuổi | Xét theo cửa sổ, rải trên ≥ 2 kỳ |
| Mẫu số của I1 | 10% Ponzi trong 90% hụi lọt hoàn toàn | Chỉ đo phần còn lại |
| Dây hụi nhận nhầm | Nhà đầu tư và khách của startup thành "dây", ca hụi đứng ở 7–12 trên 30 startup | Bước 2 và 7 của công cụ |
| Dây mới mở bị hụt chân | Hụi thật nhiều dây ra Ponzi 25/30 ở tuổi 6 kỳ | Bước 2 (kỳ hốt tính như đã góp) và bước 4 |
| Người chơi hai dây | Cổng tắt ở mọi tuổi | Tách theo luồng |
| Dây gộp | Ponzi giả dạng hụi chuyển 12% giữa hai dây mở cùng ngày: chéo dây đo được 3%, cổng bật | Luật dây gộp: 6–10%, cổng tắt |
| Cổ tức của startup | Startup ra Ponzi 30/30 | Ca gọi vốn che lõi, với biên theo cửa sổ |

**Giới hạn đã biết**

- **Pha loãng bằng kinh doanh thật:** Ponzi gắn một shop thật đủ lớn để biên trả nổi lãi trong 4 kỳ được xem là gọi vốn, cho tới khi lãi vượt biên. Trùng mục "Pha loãng cụm" đang mở của thiết kế.
- **Cụm rất trẻ** (dưới 6 kỳ): nhiều Ponzi chỉ ra "chưa xếp được mẫu", và 10% Ponzi kèm hụi có thể ra hụi. Vụ đóng rồi thì cần cảnh báo mới để mở lại.
- **L10 dưới 10 kỳ, L5 dưới 6 kỳ**: dây vừa mở chưa đủ để nhận, hoặc cổng mới đạt một kỳ; hụi thật ra "chưa xếp được mẫu". Chấp nhận, vì chiều sai là báo thừa và không ra Ponzi.
- **Hụi giả trội ≤ 1%** vẫn ra hụi, vì đó là ngưỡng hụt ròng.
- **P5** không bao giờ ra Ponzi ở C1+: tiền trả lãi không đi qua cụm. Agent phải xin mở phạm vi sang nhà cung cấp.
- Bản thử do chính đội viết cả ca lẫn luật, dữ liệu sạch, một tài khoản mỗi cụm, và dùng hai trong ba phương pháp phân bổ. Nó chỉ chứng minh định nghĩa chạy được và không tự mâu thuẫn, **không** chứng minh độ chính xác ngoài đời.

## 9. Tham số

| Tham số | Khởi điểm | Nguồn |
| --- | --- | --- |
| `ponzi.others_share` | 60% | Thiết kế |
| `ponzi.min_paid`, `open_share_min` | 5; 20% | Đặc tả |
| `ponzi.imbalance_min`, `productive_max`, `growth_min` | 20%; 5%; 10% | Đặc tả |
| `ponzi.fixed_share_min`, `personal_min` | 60%; 4% | Đặc tả |
| `ponzi.slow_ratio`, `drain_min` | 60%; 40% | Đặc tả |
| `ponzi.supplier_min`, `margin_cover_min` | 30%; 1,0 | Đặc tả |
| `ponzi.group_max`, `ties_min`, `purpose_min` | 30; 50%; 60% | Đặc tả |
| `ponzi.beneficiary_min`, `linked_out_max` | 70%; 5% | Đặc tả |
| `ponzi.new_recent_min` | 20 | Đặc tả (mục 1.2) |
| `scan_burst`, `realert_days`, `triage_sla` | 20; 28 ngày; 2 ngày | Đặc tả |
| `anomaly_cases_per_day` | 10 | Đặc tả |
| Phân vị bất thường | 99,5; 99,9 | Đặc tả |
| Hằng số của `reconstruct_rosca` (0,62; 1,6; 70%; 1,3; 25%; 60%; 4 luồng) | Mục 4.4 | Đặc tả |
| Ưu tiên, λ, sàn | Mục 2 | Thiết kế |

Mọi số nguồn "Đặc tả" phải hiệu chỉnh trên seed tinh chỉnh; người ngoài đội chốt trước khi báo cáo.

## 10. Quyết định của đặc tả (đã duyệt 30/11)

| Mã | Quyết định | Vì sao |
| --- | --- | --- |
| **6.Q1** | I1 đo trên phần khoản trả **còn lại** sau khi trừ hốt hụi | Mẫu số toàn bộ để lọt hoàn toàn Ponzi chạy kèm 90% hụi |
| **6.Q2** | Ca hụi không che I1, I2; chỉ che I3, I4, I7 | Cổng đã lấy phần hụi ra khỏi hai lõi. Cho che thêm là che luôn phần tiền ngoài dây |
| **6.Q3** | Ca gọi vốn **che cả hai lõi**, với điều kiện tuổi ≥ 8 kỳ và biên theo cửa sổ trượt | Khách hàng không phân biệt được với nhà đầu tư bằng dòng tiền; không che thì startup thật luôn ra Ponzi |
| **6.Q4** | Ca trông giống che lõi cần `coverage` ≥ 90% (6.G9) | Bằng chứng dương vốn chỉ đòi ở override; ca tất định che lõi phải chịu cùng mức |
| **6.Q5** | I2 xét theo cửa sổ max(4 kỳ; độ dài dây dài nhất), đòi đã trả ≥ 5 người nạp | Xét từng kỳ thì mở dây cách kỳ là né được; không đòi "đã trả" thì shop nào cũng đạt |
| **6.Q6** | Cổng hụi (phần 2): cộng phần vượt trung bình của dây gộp; số chân chủ theo `merged_rings` | Hai dây mở cùng ngày che được tiền chuyển qua lại; và hụi thật hai dây, chủ hốt kỳ đầu bị tắt cổng nhầm |
| **6.Q7** | `d1` không trừ hốt hụi; hụi thật bật cảnh báo | Phát hiện rộng, kết luận chặt. Đổi lại, hụi thật bị điều tra; việc báo nhầm lặp lại vẫn là mục mở của thiết kế |
| **6.Q8** | Mỗi chỉ báo khai `short_is` | Thiếu mẫu mà nhìn đủ khác với không nhìn thấy |
| **6.Q9** | Kỳ của cụm suy từ nhịp trả, chỉ 7, 14 hoặc 30 ngày | Hụi theo tháng đo bằng kỳ tuần thì gãy |
| **6.Q10** | Hụi online nằm ngoài gói và ngoài tập tham chiếu, có chủ ý | Đây là chỗ đo AI có hơn luật hay không |
| **6.Q11** | Kiểu mới của lõi demo là gom rồi đẩy; mẫu giấu của đánh giá phải khác | Đội đã biết kiểu này |
| **6.Q12** | Lõi demo không chạy bộ phát hiện `model` | Chưa có hồ sơ kết luận để học |
| **6.Q13** | Gói lên bản mới khi vụ đang mở: áp từ lần nộp kế tiếp | Đổi luật giữa lúc điều tra thì không phát lại được |
| **6.Q14** | Agent phân loại không được loại cảnh báo | Đúng luật đã có trong danh mục sự kiện; ghi lại ở đây để giao diện không làm sai |

## 11. Test phải đạt

| Mã | Tình huống | Kết quả phải có |
| --- | --- | --- |
| 6.T1 | Nạp `goi-ponzi.yaml` | Qua 6.G1–6.G9 |
| 6.T2 | Gói dùng vị từ không khai, hoặc khai lại vị từ lõi | Từ chối |
| 6.T3 | `explains` trỏ chỉ báo không có | Từ chối |
| 6.T4 | Gói hạ nhãn S của trường dẫn xuất | Từ chối |
| 6.T5 | Tìm tên của gói trong mã lõi | Rỗng |
| 6.T6 | Gỡ gói Ponzi, chạy lại toàn bộ | Lõi chạy; mọi cụm có cảnh báo bất thường ra "chưa xếp được mẫu" |
| 6.T7 | Nạp một gói giả thứ hai, hai chỉ báo | Không sửa tệp lõi nào; kết quả của gói Ponzi không đổi, trừ phần chia sức |
| 6.T8 | Mọi dòng của bảng mục 8 | Đúng kết quả đa số |
| 6.T9 | 90% hụi thật và 10% Ponzi, tuổi 10 | I1 đạt |
| 6.T10 | Hai dây hụi thật cùng kỳ, cùng mức, chủ hốt kỳ đầu (đều và bỏ thăm) | Cổng bật |
| 6.T11 | Hai dây giả cùng kỳ, chuyển 12% qua nhau | Cổng tắt |
| 6.T12 | Một người chơi ba dây khác mức | Ba luồng, cổng bật khi mọi dây ≥ 3 kỳ |
| 6.T13 | Startup trả cổ tức, tuổi 10 | Gọi vốn đứng; tuổi 6: không đứng |
| 6.T14 | Ponzi gắn shop 0,3 lần | Gọi vốn không đứng từ kỳ 8 |
| 6.T15 | Khách mua định kỳ hàng tháng | Không thành dây |
| 6.T16 | Ca gọi vốn với `coverage` 80% | Không che I1, I2 |
| 6.T17 | Quỹ từ thiện rút tiền mặt để phát | `not_evaluable`, không che gì |
| 6.T18 | Quỹ từ thiện chi về bên liên kết | "Chưa xếp được mẫu" |
| 6.T19 | Cụm tự bơm 50 người trả liên kết | Không cảnh báo nào thêm |
| 6.T20 | Đổi nội dung chuyển khoản của mọi giao dịch | Cảnh báo không đổi |
| 6.T21 | Cùng bộ phát hiện bật lại sau 10 ngày, cùng dải | Không sinh cảnh báo mới |
| 6.T22 | Phát lại tầng phát hiện tại offset cũ | Cùng cảnh báo, cùng `reason_codes` |
| 6.T23 | Ba cụm mồi chung `onboarding_group` | Xếp như một; harm không cộng |
| 6.T24 | Cụm quay vòng 1 tỷ qua tài khoản của mình | harm không đổi |
| 6.T25 | Dời bậc kèm claim sai | Không dời |
| 6.T26 | Agent phân loại ghi `dismiss` | Tầng ghi từ chối |
| 6.T27 | Gói bản 2 phát hành giữa vụ | Hồ sơ đang soạn dùng bản 1; bản nộp sau dùng bản 2 |
| 6.T28 | Nới `explains` với một người duyệt | Từ chối |
| 6.T29 | Hụi trả theo tháng | Kỳ 30 ngày, cổng bật |
| 6.T30 | Hụi online, C1+ | Ponzi; agent không override thì hồ sơ vẫn Ponzi |
| 6.T31 | Gom rồi đẩy, agent không chạy được | Hồ sơ dự phòng ra "chưa xếp được mẫu", là báo |
| 6.T32 | Giả hụi trội 3%, mở dây mỗi 1, 2, 3 kỳ, mọi tuổi 5–16 | Không tuổi nào ra hụi |
| 6.T33 | Cổng hụi đạt ở kỳ này, không đạt ở kỳ trước | Cổng tắt, `transient`; hai lõi không đạt; không ra Ponzi |
| 6.T34 | Thế chân thật (người chưa hốt ngừng, người mới vào) | Cổng bật |
