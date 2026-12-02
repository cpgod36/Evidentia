# Phần 2. Đồ thị, gộp danh tính và `FUNDED_BY`

Phần này đặc tả lớp nằm giữa sổ và công cụ của agent: từ chuỗi sự kiện tính ra đồ thị, cụm, và câu trả lời cho câu hỏi "khoản chi này lấy tiền từ ai". Không có LLM ở bất kỳ bước nào. Mọi con số agent nhìn thấy về sau đều bắt nguồn từ đây.

Ba thuật ngữ:

- **Phép chiếu**: một bảng hay đồ thị tính từ sổ bằng hàm tất định. Xóa đi tính lại phải ra y hệt.
- **Cụm**: một `ResolvedEntity`, tức các tài khoản và hồ sơ được suy ra là có chung người điều khiển.
- **Lô tiền** (lot): một phần tiền còn nằm trong tài khoản, mang nhãn nó từ đâu tới.

## 1. Phép chiếu

### 1.1 Luật chung

| Luật | Nội dung |
| --- | --- |
| **2.P1** Tất định | Phép chiếu là hàm của (sổ tới offset L, tham số, `algo_version`). Không đọc đồng hồ, không số ngẫu nhiên, không phụ thuộc thứ tự luồng xử lý |
| **2.P2** Đọc theo offset | Mọi kết quả mang `at_ledger_offset` là offset cuối của một lô ghi |
| **2.P3** Bản đính chính | Tại offset L, với mỗi sự kiện gốc, dùng bản có offset lớn nhất ≤ L (phần 1) |
| **2.P4** Dữ kiện chờ | Dữ kiện chưa đủ tham chiếu không vào phép chiếu, và hiện trong danh sách `pending` của kết quả |
| **2.P5** Số nguyên | Tiền là số nguyên. Chia tỷ lệ làm tròn xuống, phần dư chia mỗi lô một đơn vị, theo phần lẻ giảm dần, hòa thì lô vào trước được trước. Tổng trước và sau chia luôn bằng nhau |
| **2.P6** Không ghi đè | Tính lại ra kết quả khác thì tăng `projection_version`; bản cũ còn phát lại được từ khóa của nó |
| **2.P7** Nhãn | Cạnh mang mức S và T chặt nhất của mọi đầu vào. Gói không hạ được nhãn |
| **2.P8** Ngăn | Phép chiếu dùng phạm vi của vụ, hoặc dùng `FindingDerived` của vụ, thuộc ngăn vụ đó và chỉ nằm trong kho mã hóa bằng khóa vụ. Phép chiếu của tầng phát hiện dùng tham số chuẩn, không đụng vụ nào, thì không thuộc ngăn |

### 1.2 Các phép chiếu của lõi demo

| Phép chiếu | Đầu vào | Dùng cho |
| --- | --- | --- |
| Đồ thị quan sát | Họ `world` | Mọi công cụ |
| `FUNDS` theo ngày | `TransferCompleted`, `InboundTransferReceived` | Lần nhiều chặng |
| Cụm | `EntityResolved`, `EntityResolutionRevised` | Mọi công cụ theo cụm |
| Nối chặng qua `internal` | `end_to_end_id` | `FUNDED_BY`, `FUNDS` |
| Tiền quay vòng | `FUNDS`, cụm | Trừ quay vòng |
| `FUNDED_BY` | `PostingRecorded`, `TransferReversed`, và các mục trên | `source_of_funds` |
| Vị thế ròng theo kỳ | `FUNDS`, cụm | `counterparty_net_position` |
| Hồ sơ hành vi | `BehaviorBaselineUpdated` | `baseline_drift` |

### 1.3 Quan hệ có trong lõi demo

27 quan hệ của thiết kế giữ nguyên nghĩa. Trong lõi demo:

- **Có dữ liệu (22):** `HOLDS`, `CONTROLS`, `MEMBER_OF`, `VERIFIED_BY`, `AT_INSTITUTION`, `SENT_FROM`/`SENT_TO`, `FUNDS`, `USES_DEVICE`, `REGISTERED_PHONE`/`REGISTERED_EMAIL`, `ON_DEVICE`/`FROM_IP`, `INITIATED_IN`, `SETTLES_TO`, `REPORTS`, `ABOUT`, `SUPPORTS`/`CONTRADICTS`, `MATCHES`, `HAS_BUSINESS_PROFILE`, `HAS_BASELINE`, `OPENED_AT`, `FUNDED_BY`, `PART_OF_FINDING`, `LINKED_CASE`.
- **Chỉ có lược đồ:** `HAS_DOCUMENT`, `HAS_BIOMETRIC`, `SIMILAR_FACE`, `BOUND_TO` (sự kiện sinh ra chúng chưa phát ở MVP), `COINCIDES_WITH` (thuộc gói cờ bạc).

Cạnh quan sát có `valid_from` = `occurred_at` của sự kiện sinh ra nó; `valid_to` trống trừ khi có sự kiện kết thúc.

`FUNDS` gộp theo (điểm đi, điểm đến, ngày giá trị). Hỏi một khung thời gian thì cộng các ngày; khung lệch nửa ngày được làm tròn ra ngoài về trọn ngày. Giao dịch bị đảo toàn phần không có mặt; đảo một phần thì trừ phần đã đảo, kể từ offset mà sổ biết việc đảo.

## 2. Gộp danh tính: `resolve_cluster`

### 2.1 Bốn họ căn cứ

Căn cứ luôn xét giữa một ứng viên (tài khoản hoặc hồ sơ) và **tập lõi hiện tại** của cụm, không xét giữa hai ứng viên với nhau. IP không bao giờ là căn cứ.

| Họ | Căn cứ ở lõi demo | Mức 1 | Mức 2 | Mức 3 |
| --- | --- | --- | --- | --- |
| `technical` | Chung thiết bị, số điện thoại, email; các phiên trên cùng thiết bị | Một định danh chung | Một định danh chung, dùng xen kẽ trong cùng ngày ≥ 3 ngày | Hai loại định danh chung |
| `identity` | Cùng `party_id` | | | Cùng một `Party` đứng tên |
| `onboarding` | Mở tại cùng chi nhánh, đại lý hay nhân viên, trong `policy.onboarding_gap` (14 ngày) | Điểm mở có hạng hiếm ≥ 0,9 | ≥ 0,97 | ≥ 0,99 |
| `coordinated_flow` | Mục 2.2 | | Đạt đủ ba điều | Đạt, lặp ≥ 4 kỳ |

- Định danh chung bởi quá `policy.shared_id_max` (8) hồ sơ thì không tính: đó là máy công cộng, không phải người điều khiển.
- Hạng hiếm của một điểm mở = 1 − (số tài khoản mở ở đó trong 14 ngày quanh thời điểm xét ÷ tổng số tài khoản mở trong tổ chức cùng thời gian).
- Giấy tờ và sinh trắc học thuộc họ `identity` trong thiết kế nhưng sự kiện của chúng chưa phát ở MVP. Vì vậy ở lõi demo, hai hồ sơ **khác người** chỉ vào được lõi nhờ hai trong ba họ còn lại. Đã xét việc thêm `IdentityDocumentSubmitted` và quyết định không thêm (30/11): tài khoản thuê hay mua lại dùng giấy tờ thật của người bán nên giấy tờ không trùng; hệ quả chấp nhận là recall của bậc lõi có thể thấp hơn.

### 2.2 Họ dòng tiền điều phối

Tính trên `FUNDS`, không trên `FUNDED_BY` (vì `FUNDED_BY` cần biết cụm trước). Ứng viên M đạt khi đủ cả ba:

1. M **chủ động gửi** tiền cho tập lõi, hoặc lõi gửi cho M rồi M gửi tiếp, ít nhất 2 kỳ; kỳ là `policy.flow_period` (7 ngày), hai kỳ cách nhau không quá 6 kỳ.
2. Quá nửa giá trị M gửi vào lõi truy ngược trong ≤ 2 chặng về **ít nhất 5 người trả** ngoài cụm, không liên kết với nhau (mục 3.2). Lương từ một nơi trả không đạt. Nếu M dùng chung máy với lõi, người trả được **đếm chung** cho M và mọi hồ sơ khác cũng chung máy với lõi và cũng gửi vào lõi; chia 8 người trả thành 4 và 4 qua hai tài khoản đứng tên hộ không né được luật này (duyệt 02/12).
3. Tiền đó đi tiếp tới chính những người đã trả vào cụm, **hoặc** được gom từ ≥ 2 tài khoản thành viên về một tài khoản. Vợ chồng chuyển tiền sinh hoạt không đạt.

Mỗi thành viên mang thêm `c_noflow` và `tier_noflow`, tính lại khi bỏ họ này. Bộ kiểm dùng chúng để chống lập luận vòng tròn theo từng claim (phần 3).

### 2.3 Độ tin cậy và bậc

Độ tin cậy `c` của một thành viên tính trong hai bước, đóng băng theo `er_version`:

1. Điểm thô = tổng có trọng số **không âm** của mức bốn họ, học bằng hồi quy logistic trên seed tinh chỉnh.
2. Hiệu chỉnh đơn điệu (isotonic) trên seed tinh chỉnh, để `c` bằng tần suất đúng quan sát được.

Trọng số không âm nghĩa là thêm căn cứ không bao giờ làm giảm `c`. Không nhân xác suất của các họ với nhau.

| Bậc | Điều kiện | Dùng cho |
| --- | --- | --- |
| `core` | `c` ≥ 0,9 **và** căn cứ từ ≥ 2 họ, hoặc họ `identity` mức 3 | Claim, và "bên trong cụm" của `FUNDED_BY` |
| `extended` | 0,6 ≤ `c` < 0,9, hoặc `c` ≥ 0,9 mà chỉ một họ | Trừ tiền quay vòng, claim chặn trên |
| `reference` | 0,3 ≤ `c` < 0,6 | Chỉ hiển thị |

Thành viên làm đích hành động cần thêm `c` ≥ `policy.action_member_threshold`, hiệu chỉnh riêng (precision ≥ 0,99, cận dưới 95%, phân tầng theo cỡ cụm).

**Cụm suy rộng** = `core` ∪ `extended`. Không gồm `reference`.

### 2.4 Thuật toán

```
vào: seed_refs, offset L
lõi ← các Party của seed_refs và mọi tài khoản họ đứng tên
lặp tối đa policy.er_rounds (10):
    với mọi ứng viên có ít nhất một căn cứ với lõi: tính c, số họ
    thêm vào lõi mọi ứng viên đạt điều kiện core
    nếu không thêm ai: dừng
extended, reference ← tính một lần với lõi cuối cùng
```

- Chỉ lõi kéo thêm lõi. `extended` không kéo ai, nên một chuỗi quen biết yếu không nối thành cụm khổng lồ.
- Trong một vòng, mọi ứng viên được xét với cùng một lõi rồi thêm cùng lúc, nên kết quả không phụ thuộc thứ tự.
- Lõi vượt `policy.cluster_max` (200 tài khoản) thì dừng, gắn `oversize`, và cụm chuyển người xem; không tự cắt.
- Cụm chạy lại mỗi ngày và mỗi khi có cảnh báo mới. Hai cụm có lõi giao nhau thì gộp thành một. Một tài khoản thuộc lõi của nhiều nhất một cụm.
- **Giữ danh tính qua các lần chạy:** cụm mới nhận `resolved_entity_id` của cụm cũ có chung nhiều thành viên lõi nhất; hòa thì id nhỏ hơn. Cụm cũ tách làm nhiều: phần lớn nhất giữ id, phần còn lại nhận id mới, liệt kê ở `successor_ids`.
- Chỉ phát `EntityResolutionRevised` khi tập thành viên hoặc bậc thay đổi; `c` dao động trong cùng bậc thì không phát.

**Tiêu chuẩn chấp nhận** (đo ở thế giới cài lỗi, seed báo cáo): bậc lõi precision ≥ 0,95 và recall ≥ 0,7.

## 3. Đối tác, liên kết, kỳ

### 3.1 Đơn vị đối tác

Mọi phép đếm "người trả", "người nhận", "người mới" đếm theo **đơn vị đối tác**, không theo tài khoản:

- tài khoản trong tổ chức: cụm lõi chứa nó, nếu có; không thì `Party` đứng tên;
- tài khoản ngoài: `ExternalAccount`, mỗi token một đơn vị;
- qua tài khoản `internal`: đơn vị ở đầu bên kia theo `end_to_end_id`; không ghép được thì "chưa phân giải", không đếm vào người, chỉ tính tiền.

Đơn vị thuộc cụm suy rộng không phải đối tác.

### 3.2 Liên kết

Hai đơn vị **liên kết** khi có một trong các điều: cùng một `ResolvedEntity` ở bậc `core` hoặc `extended`; chung thiết bị, số điện thoại hoặc email (dưới `policy.shared_id_max`); một bên được ủy quyền trên tài khoản của bên kia (khi `AccountHolderAdded` được bật; chưa phát ở MVP). Cùng điểm mở tài khoản một mình không phải liên kết.

**Người trả độc lập:** có `KYCVerified`, tài khoản ≥ 90 ngày tuổi **tại thời điểm trả**, không liên kết với cụm suy rộng, với nhau, hay với người báo của vụ.

### 3.3 Người mới, kỳ

- **Người trả mới** ở kỳ k: đơn vị đối tác có khoản trả đầu tiên vào cụm nằm trong kỳ k. "Đầu tiên" tính từ đầu sổ, không từ đầu cửa sổ.
- **Kỳ** mặc định 7 ngày, tính theo lưới cố định từ thứ Hai. Gói đặt được kỳ khác trong tham số chuẩn. Kỳ của một dây hụi là kỳ của chính dây đó.
- **Tuổi cụm** = số kỳ kể từ khoản vào đầu tiên của người trả không liên kết.

## 4. Nối chặng qua tài khoản `internal`

1. Gom mọi giao dịch có cùng `end_to_end_id`.
2. Chuỗi hợp lệ: đầu ra của chặng trước là đầu vào của chặng sau, mọi điểm giữa là tài khoản `internal`.
3. Đầu thật là điểm ngoài cùng của chuỗi. Số tiền đi xuyên = số nhỏ nhất trên các chặng; phần chênh (phí) ghi riêng.
4. Không ghép được, hoặc có từ hai cách ghép trở lên: phần tiền đó là `unresolved`.

Không bao giờ chia tỷ lệ qua tài khoản `internal`: tài khoản trung gian gộp tiền của hàng nghìn khách.

## 5. Tiền quay vòng

Câu hỏi: trong khoản một đối tác trả vào cụm, bao nhiêu là tiền từ chính cụm đi ra trước đó?

**Cách tính: cận trên, đi theo thời gian.** Mỗi tài khoản nhìn thấy được, ngoài cụm suy rộng, mang một số dư đánh dấu R và số chặng đã đi:

1. Cụm suy rộng trả tài khoản v số tiền a: R_v += a, chặng 1.
2. v trả u số tiền b: phần đánh dấu đi theo = min(b, R_v); R_v giảm bấy nhiêu; R_u tăng bấy nhiêu, chặng + 1. Quá `policy.k_hops` (3) chặng thì phần đánh dấu mất.
3. v trả vào cụm suy rộng số tiền b: phần quay vòng của khoản đó = min(b, R_v); R_v giảm bấy nhiêu.
4. Phần đánh dấu hết hạn sau `policy.circ_days` (90 ngày) kể từ lúc rời cụm.

Đây là cận trên vì tiền đánh dấu luôn được coi là đi trước. Phép trừ chỉ dùng ở chỗ cận trên là phía thận trọng:

| Dùng ở | Trừ thế nào |
| --- | --- |
| Doanh thu, chi nhà cung cấp dùng để gỡ nghi | Trừ phần quay vòng |
| Vốn của người vận hành (mục 6.3) | Phần quay vòng không được tính |
| Vị thế ròng và `harm` | Bỏ **cả cặp chân**: phần quay vòng khỏi số đã nạp, và cùng số đó khỏi số đã nhận trực tiếp của đối tác ấy (tối đa tới hết số đã nhận trực tiếp). Nhà đầu tư nhận lãi 3 rồi nạp lại 3 vẫn có vị thế đúng; người nạp bằng tiền chủ mồi đưa qua người khác thì về 0 |
| Nguồn trong `FUNDED_BY` | Không trừ. Phần quay vòng của khoản vào mang `source_kind = unverified_source`, vẫn là tiền từ ngoài cụm và giữ tên đối tác |

## 6. `FUNDED_BY`

### 6.1 Đầu vào

- **Bên trong**: tài khoản của thành viên lõi nằm trong phạm vi, tại `resolved_entity_id@version`. Biến thể `members = core+extended` được tính thêm cho mọi claim chặn trên.
- **Từ đầu sổ**: lô tiền được dựng từ bút toán đầu tiên của mỗi tài khoản mà sổ có, không từ đầu cửa sổ. Cửa sổ chỉ chọn những khoản ra nào được trả lời. Nhờ vậy chọn khéo cửa sổ không đổi được nguồn.
- Số dư có trước bút toán đầu tiên là một lô `opening_balance`.

### 6.2 Thứ tự xử lý

1. Trong một tài khoản: (`value_date`, `posting_seq`).
2. Chuyển nội bộ: bút toán nợ trước bút toán có của cùng giao dịch.
3. Giữa các tài khoản: xếp theo thứ tự thỏa 1 và 2; hòa thì theo (`value_date`, `completed_at`, `transfer_id`).
4. Nếu 1 và 2 tạo vòng (bút toán lùi ngày), phá vòng ở bút toán có khóa nhỏ nhất của 3 và gắn `order_ambiguous` cho mọi khoản ra cùng ngày. Khoản ra có cờ này được tính ở cả hai cách phá; trái nhau thì `unresolved`.

Tài khoản có lỗ trong `posting_seq` bị đóng băng từ lỗ đó: khoản ra sau lỗ nhận toàn bộ `unresolved`.

### 6.3 Nhãn của khoản vào

| `source_kind` | Khi nào |
| --- | --- |
| `in_network` | Từ tài khoản của tổ chức này hoặc tổ chức thành viên, không phải các loại dưới |
| `operator` | Từ tổ chức có `BusinessProfileVerified` khớp, không liên kết với cụm suy rộng, vào tài khoản do một `Party` lõi đứng tên, và không quay vòng. Chỉ tới hạn mức vốn ròng K |
| `unverified_source` | Tiền mặt, onchain, tổ chức ngoài mạng, phần quay vòng, thành viên `extended`, và phần `operator` vượt K |
| `opening_balance` | Số dư có trước sổ. Không quy cho ai |
| `unresolved` | Chặng không ghép được; chặng thuộc thành viên cụm nhưng nằm ngoài phạm vi hay ở tổ chức khác; tài khoản đóng băng |

Khoản vào có nhiều nhãn thì tách thành nhiều lô.

**Vốn ròng K** = tổng khoản vào thỏa điều kiện `operator`, trừ đi:

- khoản ra tới cá nhân không có `BusinessProfileVerified` phủ ngành nghề, tới thành viên `extended`, hoặc tới chặng chưa phân giải;
- riêng người nạp: chỉ trừ phần nhận vượt số họ đã nạp.

Chi tới tổ chức đã xác minh, không liên kết, không bị trừ. K ≥ 0, tính từ đầu sổ tới cuối cửa sổ. Lô `operator` được giữ nhãn theo thứ tự vào cho tới hết K; phần sau đổi nhãn `unverified_source`. Nhãn giống nhau ở mọi phương pháp; phương pháp chỉ đổi thứ tự tiêu.

### 6.4 Ba phương pháp của lõi

Mỗi tài khoản giữ danh sách lô theo thứ tự vào. Khoản ra số tiền a:

| Phương pháp | Lấy lô nào |
| --- | --- |
| `pro_rata` | Mọi lô, theo tỷ lệ số dư |
| `fifo` | Lô vào trước lấy trước |
| `operator_net_first` | Lô `operator` trước, theo thứ tự vào; hết thì phần còn lại theo `pro_rata` |

Chuyển nội bộ lấy lô đúng theo phương pháp, rồi đặt các lô đó vào cuối danh sách của tài khoản nhận, giữ thứ tự tương đối. Nhãn và nguồn gốc đi theo lô. Không cần phép nhân `share` riêng: lô tới đâu, nguồn tới đó.

Kết quả cho mỗi khoản ra p và mỗi phương pháp: danh sách `{source, source_kind, counterparty_unit, amount, share}` với tổng `amount` = số tiền của p.

### 6.5 Hoàn tiền và tra soát

Hoàn khoản vào t một số r, ghi nợ tài khoản X. Cạnh của khoản hoàn: 100% tới t, `allocation_method = specific`. Các lô khác được chỉnh để không ai nhận nhầm tiền đã rút:

1. Lấy phần còn lại của t ngay tại X.
2. Còn thiếu thì rút phần thiếu D từ X theo phương pháp đang tính.
3. Phần còn lại của t ở tài khoản bên trong khác: lấy ra, và đặt phần tương ứng của D vào chỗ đó (đổi chỗ).
4. Phần t đã chi mất: thay bằng phần còn lại của D trên các cạnh đã dùng t, chia tỷ lệ theo số tiền mỗi cạnh. Các cạnh này mang `reassigned = true`.

Tổng mỗi khoản ra và số dư mỗi tài khoản không đổi. Ngược lại, khoản ra bị hoàn về thì các lô của nó được trả lại nguyên vẹn, vào cuối danh sách, kể từ lúc hoàn.

Nếu khoản ra và khoản vào đã khớp được đích danh bằng `TransferReversed`, hai bên cùng không tính là nạp hay nhận trong vị thế ròng.

### 6.6 `unresolved` tính cả hai đầu

Với mỗi câu hỏi "phần được tài trợ bởi nguồn thỏa `filter`", mỗi phương pháp trả một khoảng: cận dưới coi phần `unresolved` là không thỏa, cận trên coi là thỏa. Claim chỉ đạt khi **mọi phương pháp và cả hai đầu** cùng thỏa ngưỡng; trượt khi không đầu nào ở phương pháp nào thỏa; còn lại `not_evaluable`. Cộng theo `filter` trước, rồi mới so ngưỡng.

`opening_balance` không quy cho ai nên cũng được tính cả hai đầu như `unresolved`. `unverified_source` là nguồn ngoài cụm và có tên đối tác, nên được tính bình thường.

### 6.7 Khóa phép chiếu

```
khóa = SHA256(dạng chuẩn của {
  at_ledger_offset, cluster: resolved_entity_id@version, members: core | core+extended,
  scope, window, allocation_method, algo_version, allocation_policy_hash,
  pack: typology_id@version?, finding_projection_version? })
```

`allocation_policy_hash` chỉ phủ các tham số ở mục 9 có đánh dấu "phân bổ". `edge_id` = hash(khóa, khoản ra, nguồn). Cùng khóa thì ra cùng cạnh, cùng `edge_id`.

## 7. Phương pháp của gói: `same_ring_period`

Khớp khoản góp với khoản hốt cùng dây, cùng kỳ. Không có nó, hụi thật trông như Ponzi: người hốt nhận nhiều hơn đã góp, bằng tiền của người khác.

Thứ tự phân bổ: (1) hoàn tiền đích danh, (2) `same_ring_period` nếu **cổng bật**, (3) một trong ba phương pháp của lõi cho phần còn lại. Vì vậy vẫn có ba kết quả để so, mỗi kết quả dùng chung bước 1 và 2.

### 7.1 Đầu vào

Danh sách dây từ `FindingDerived{finding_kind = rotating_group}`. Mỗi dây: các chân, các kỳ, khoản góp và khoản hốt của từng kỳ. `FindingDerived` chỉ cho biết **cách ghép**; mọi số dưới đây tính lại từ dòng tiền.

### 7.2 Chân của chủ hụi

Chủ hụi thường giữ một chân và hốt kỳ đầu. Khi đó tiền góp của kỳ đầu nằm lại trong cụm, và mỗi kỳ sau phần góp của chủ không hiện thành khoản vào từ ngoài. Luật:

- mỗi dây tối đa **một** chân chủ, riêng dây gộp thì tối đa bằng `merged_rings` (6.Q6); kỳ chủ hốt được coi là đã trả cho chính chủ;
- từ kỳ sau, phần góp của chân chủ được ghi nhận bằng phần góp trung vị của các chân khác trong kỳ, lấy từ tiền kỳ chủ đã hốt, tới khi hết số đó;
- phần tiền kỳ đầu đã ghi nhận như vậy không được tính thêm là vốn của người vận hành.

### 7.3 Cổng

| Điều kiện | Cách tính | Ngưỡng |
| --- | --- | --- |
| Không thêm chân | Số chân của mỗi dây không đổi sau kỳ đầu. Thế chân (một suất sang tay: người cũ ngừng, người mới góp cùng mức từ kỳ kế tiếp) không tính. Chân **hốt** trong kỳ đó không góp là đương nhiên, không phải đã ngừng, nên không thế được (10.Q1) | Đúng với mọi dây |
| Tiền chéo dây | Σ max(0, hốt − góp) theo từng kỳ từng dây ÷ Σ hốt. Trong một dây gộp, kỳ nào có nhiều lượt hốt thì cộng thêm phần vượt trung bình của từng lượt (6.Q6). Đây là cận trên của tiền lấy từ chỗ khác | ≤ 5% |
| Lệch cân bằng | Σ \|góp − hốt − phí\| ÷ Σ góp, cộng mọi dây theo kỳ của dây | ≤ 5% |
| **Hụt ròng** | max(0, Σ hốt − Σ góp − K) ÷ Σ hốt, trên cả cụm | ≤ 1% |
| Phủ | Tiền ghép được vào các dây ÷ tổng tiền giữa cụm và thành viên các dây | ≥ 80% |
| Bền | Năm dòng trên đạt ở kỳ này **và** kỳ ngay trước (tính lại trên dữ liệu tới cuối kỳ trước). Chỉ đạt kỳ này: cổng tắt và mang cờ `transient` (10.Q2) | `policy.ring_gate_periods` = 2 |

Phí của một dây = trung vị của (góp − hốt) ÷ góp qua các kỳ, kẹp trong [0; `policy.ring_fee_max`] (5%). Dòng "Hụt ròng" là điều kiện đặc tả thêm (2.Q6).

Số tính thử (dây trả đều, phí 3% trừ khi ghi khác):

| Trường hợp | Chéo dây | Lệch | Hụt ròng | Cổng |
| --- | --- | --- | --- | --- |
| 10 chân, chủ không giữ chân | 0% | 0% | 0% | Bật |
| 10 chân, chủ hốt kỳ đầu | 0% | 0% | 0% | Bật |
| Như trên, **không có** luật chân chủ | 7,2% | 17,0% | 0% | Tắt (sai) |
| Bỏ thăm 15 chân, chủ hốt kỳ đầu | 0,3% | 0,9% | 0% | Bật |
| Ba dây thật khác cỡ | 0,1% | 0,3% | 0% | Bật |
| 20 chân, một người vỡ từ giữa dây | 1,0% | 2,6% | 0% | Bật |
| 10 chân, một người vỡ từ giữa dây | 3,6% | 5,3% | 2,1% | Tắt (giới hạn đã biết) |
| Cùng dây vỡ đó, trong cụm có 4 dây | 0,4% | 0,6% | 0% | Bật |
| Hụi giả trả trội 3% mỗi vòng | 2,9% | 3,0% | 2,9% | Tắt (nhờ hụt ròng) |
| Hụi giả trả trội 5% mỗi vòng | 4,8% | 5,0% | 4,8% | Tắt (nhờ hụt ròng) |
| Hụi giả trả trội 10% mỗi vòng | 9,1% | 10,0% | 9,1% | Tắt |

Cổng tắt không có nghĩa là Ponzi. Nó chỉ nghĩa là khoản hốt được phân bổ bằng ba phương pháp của lõi, rồi các chỉ báo và ca trông giống quyết tiếp.

## 8. Vị thế ròng theo kỳ

Cho mỗi đơn vị đối tác và mỗi kỳ: đã nạp, đã nhận, vị thế cộng dồn (nhận − nạp), kỳ đầu tiên nạp, kỳ đầu tiên nhận. Sau khi bỏ cặp hoàn tiền (6.5) và cặp quay vòng (mục 5).

- **Người nạp**: đơn vị đã nạp **trước** khi nhận lần đầu, và tổng đã nạp ≥ `policy.depositor_min_ratio` (10%) tổng đã nhận. Đây là nhãn tính sẵn; gói dùng nó, không định nghĩa lại.
- **Người hốt sớm của dây lớn**: người hốt kỳ đầu của dây trên 10 chân mới góp dưới 10% số nhận tại lúc nhận, nên theo luật trên bị loại khỏi "người nạp" cho tới khi góp đủ. Xét theo **tổng góp tới thời điểm đang xét**, và với đơn vị là chân của một dây đã dựng thì điều kiện 10% được bỏ. Người góp một kỳ rồi hốt rồi biến mất vẫn là người nạp, nên không trốn được phép tính.
- Tiền chưa phân giải hiện thành một dòng riêng, không chia cho ai.

## 9. Tham số

| Tham số | Khởi điểm | Phân bổ | Nguồn |
| --- | --- | --- | --- |
| `k_hops` | 3 | Có | Đặc tả |
| `circ_days` | 90 | Có | Đặc tả |
| `depositor_min_ratio` | 10% | | Thiết kế |
| `ring_cross_tol`, `ring_balance_tol` | 5%, 5% | Có | Thiết kế |
| `ring_deficit_tol` | 1% | Có | Đặc tả |
| `ring_fee_max` | 5% | Có | Đặc tả |
| `ring_coverage_min` | 80% | Có | Thiết kế |
| `ring_gate_periods` | 2 | Có | Đặc tả |
| `shared_id_max` | 8 | | Đặc tả |
| `onboarding_gap` | 14 ngày | | Đặc tả |
| `flow_period` | 7 ngày | | Đặc tả |
| `er_rounds`, `cluster_max` | 10, 200 | | Đặc tả |
| `core_threshold`, `extended_threshold`, `reference_threshold` | 0,9; 0,6; 0,3 | Có | Thiết kế, riêng 0,3 là đặc tả |
| `action_member_threshold` | Hiệu chỉnh | | Thiết kế |

Mọi số của đặc tả phải được hiệu chỉnh trên seed tinh chỉnh trước khi báo cáo.

## 10. Quyết định của đặc tả (đã duyệt 30/11)

| Mã | Quyết định | Vì sao |
| --- | --- | --- |
| **2.Q1** | `FUNDED_BY` của một vụ thuộc ngăn của vụ; bản của tầng phát hiện dùng tham số chuẩn và không thuộc ngăn | Phạm vi nằm trong khóa phép chiếu, nên cạnh tự nó lộ phạm vi điều tra |
| **2.Q2** | "Bên trong cụm" là bậc lõi; tiền từ thành viên mở rộng là `unverified_source`. Claim chặn trên tính thêm với lõi và mở rộng | Thiết kế chưa nói bậc nào. Dùng lõi để gộp yếu không che được nguồn |
| **2.Q3** | Cụm suy rộng = lõi và mở rộng, không gồm dưới 0,6 | Thiết kế có hai cách nói khác nhau |
| **2.Q4** | Lô tiền dựng từ đầu sổ; vốn ròng K tính từ đầu sổ tới cuối cửa sổ | Agent chọn cửa sổ thì đổi được nguồn và đổi được vốn |
| **2.Q5** | Tiền "của người vận hành" chỉ là tiền từ tổ chức đã xác minh, không liên kết, không quay vòng | Thiết kế nói tới vốn ròng nhưng chưa nói khoản nào được tính là vốn |
| **2.Q6** | Thêm điều kiện **hụt ròng ≤ 1%** vào cổng `same_ring_period` | Tính thử: hụi giả trả trội 3–5% mỗi vòng lọt qua hai ngưỡng 5% cũ, vì hụi thật luôn thu đủ để trả nhưng hai ngưỡng cũ không phân biệt thiếu với thừa |
| **2.Q7** | Thêm **luật chân chủ hụi** | Tính thử: hụi thật 10 chân mà chủ hốt kỳ đầu bị trượt cổng (chéo 7,2%, lệch 17,0%); 20 chân vẫn trượt vì lệch 7,0% |
| **2.Q8** | Hoàn tiền: đổi chỗ lô và gán lại các cạnh đã chi, không để âm và không sinh `unresolved` | Nếu sinh `unresolved`, kẻ gian nạp rồi hoàn để làm mù phép tính |
| **2.Q9** | Tiền quay vòng là cận trên theo thời gian, đi tối đa 3 chặng, 90 ngày; vị thế ròng bỏ cả cặp chân | Chỉ bỏ một chân thì nhà đầu tư tái đầu tư bị tính sai |
| **2.Q10** | `opening_balance` tính cả hai đầu khoảng | Không quy cho ai thì không được nghiêng về phía nào |
| **2.Q11** | Bậc lõi: chấp nhận họ `identity` mức 3 (cùng `Party`) đứng một mình | Một người đứng tên hai tài khoản là dữ kiện quan sát, không phải suy luận. Thiết kế đòi hai họ cho mọi trường hợp |
| **2.Q12** | Độ tin cậy: hồi quy trọng số không âm rồi hiệu chỉnh đơn điệu | Cần một cách cụ thể thỏa "không nhân điểm chưa hiệu chỉnh" |
| **2.Q13** | Chân của một dây đã dựng được miễn điều kiện 10% khi xét "người nạp" | Lỗi nhẹ vòng 10: người hốt kỳ đầu của dây lớn |

## 11. Test phải đạt

Ví dụ có số chính xác. Ký hiệu: X, Y bên trong cụm; A, B, C đối tác; số là đồng.

| Mã | Dữ liệu | Kết quả |
| --- | --- | --- |
| 2.T1 | A→X 60 (t1), B→X 40 (t2), X→Y 50, C→Y 50 (t3), Y→A 30 | `pro_rata` và `operator_net_first`: t1 9, t2 6, t3 15. `fifo`: t1 30 |
| 2.T2 | A→X 100 (t1), X→C 60, B→X 100 (t2), hoàn t1 100 từ X | Cả ba phương pháp: khoản cho C lấy 60 từ t2 (`reassigned`); khoản hoàn 100% t1; X còn 40 |
| 2.T3 | A→X 100 (t1), X→Y 100, B→X 100 (t2), hoàn t1 100 từ X, Y→C 100 | Cả ba: khoản cho C 100% từ t2; X và Y còn 0 |
| 2.T4 | Tổ chức đã xác minh→X 100 (s1), K = 30, A→X 100 (t1), X→B 80 | `pro_rata`: operator 12, unverified 28, t1 40. `fifo`: operator 30, unverified 50. `operator_net_first`: operator 30, unverified 21, t1 29 |
| 2.T5 | Ponzi 3%/tuần, 16 tuần, chủ chưa rút | "Người nạp khác người nhận" ≥ 85% ở mọi phương pháp (tính thử 3 seed: 98,7–99,1%) |
| 2.T6 | Khoản chi 100, nguồn là hai người mới; `pro_rata` chia 50/50, `fifo` chia 100/0 | Claim "100% từ người mới" đạt, vì cộng trước rồi mới so |
| 2.T7 | Mọi dòng của bảng ở mục 7.3 | Đúng cột Cổng; số lệch không quá 0,1 điểm |

Test tính chất, chạy trên chuỗi sinh ngẫu nhiên:

| Mã | Kiểm |
| --- | --- |
| 2.T8 | Bảo toàn: với mọi phương pháp, mọi lúc, tổng lô của một tài khoản = số dư sổ; tổng cạnh của một khoản ra = số tiền của nó; mỗi khoản vào được dùng và còn lại đúng bằng số đã vào |
| 2.T9 | Đổi cửa sổ không đổi cạnh của khoản ra nằm trong cả hai cửa sổ, khi K không đổi |
| 2.T10 | Chia một khoản vào thành hai khoản liền nhau của cùng đối tác không đổi tổng theo đối tác (sai số 1 đồng mỗi lô) |
| 2.T11 | Thêm một chặng nội bộ X→Y→X đủ số dư không đổi tổng theo đối tác ở `pro_rata`, khi chuyển toàn bộ số dư và Y đang rỗng |
| 2.T12 | Cùng khóa, chạy 100 lần, đổi số luồng: cùng `edge_id`, cùng số |
| 2.T13 | Tính ở offset L hôm nay và tính lại ở L sau khi có dữ liệu đến muộn: giống nhau |
| 2.T14 | Thêm căn cứ cho một thành viên không bao giờ làm giảm `c` hay hạ bậc |
| 2.T15 | Xáo thứ tự seed và thứ tự ứng viên: cùng cụm |

Test tình huống:

| Mã | Tình huống | Kết quả phải có |
| --- | --- | --- |
| 2.T16 | 500 tài khoản chung IP văn phòng | Không gộp |
| 2.T17 | Vợ chồng chung máy, chuyển tiền sinh hoạt hằng tuần | Không cùng lõi |
| 2.T18 | Hai tài khoản đứng tên hộ, chung máy với chủ, gom tiền từ 8 người trả về chủ ba tuần liền | Cùng lõi; bỏ họ dòng tiền thì `tier_noflow` tụt xuống mở rộng |
| 2.T19 | Chuỗi 6 người, mỗi cặp kề nhau có liên kết yếu | Không thành một cụm |
| 2.T20 | Cụm tách đôi sau khi một `DeviceBound` bị đính chính | `EntityResolutionRevised` với `successor_ids`; cụm cũ ở offset trước vẫn phát lại được |
| 2.T21 | Chi qua tài khoản `internal`, có và không có `end_to_end_id` | Có: ra đúng đầu thật. Không: `unresolved`, tính cả hai đầu |
| 2.T22 | Chủ mồi đưa tiền cho 5 người, họ nạp lại vào cụm | Phần nạp đó không vào `harm`; là `unverified_source`; không vào K |
| 2.T23 | Nhà đầu tư nhận lãi 3, nạp lại 3, vốn gốc 100 | Vị thế ròng −100 |
| 2.T24 | "Nhà cung cấp" giả nhận 50 rồi trả lại chủ 50 qua hai chặng | 50 đó không thành vốn người vận hành |
| 2.T25 | Kẻ gian nạp 100 rồi hoàn ngay, lặp 50 lần | Nguồn của các khoản chi khác không đổi; không sinh `unresolved` |
| 2.T26 | Lỗ `posting_seq` ở tài khoản X | Khoản ra sau lỗ là `unresolved`; lấp lỗ thì tính lại, `projection_version` tăng |
| 2.T27 | Vụ A và vụ B cùng cụm, khác phạm vi | Cạnh khác khóa, mỗi bên thuộc ngăn của mình; người của A không đọc được cạnh của B |
| 2.T28 | Hụi giả: mỗi dây thêm hai chân ở kỳ 3 | Cổng tắt ở điều kiện thêm chân |
| 2.T29 | Thế chân thật ở kỳ 4 | Cổng vẫn bật |
