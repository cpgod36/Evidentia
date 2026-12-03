# Phần 1. Sự kiện, phong bì và sổ

Phần này đặc tả lớp dưới cùng: một dữ kiện trông thế nào, được ghi vào sổ ra sao, và tầng ghi từ chối những gì. Danh sách đầy đủ 64 sự kiện cùng kiểu và nhãn của từng trường nằm ở [danh-muc-su-kien.yaml](danh-muc-su-kien.yaml). File đó là bản quy phạm: lược đồ và test được sinh từ nó, không chép tay.

Ba thuật ngữ dùng xuyên suốt:

- **Sổ**: chuỗi sự kiện chỉ ghi thêm của một tổ chức. Trạng thái của mọi thực thể được tính lại từ sổ.
- **Tầng ghi**: dịch vụ duy nhất được thêm vào sổ. Mọi luật ở mục 4 chạy ở đây, nên không đường nào đi vòng qua được.
- **Ngăn**: nhãn cho biết dữ kiện thuộc một cuộc điều tra, tách khỏi mức nhạy cảm.

## 1. Phong bì

| Trường | Kiểu | Ai điền | Ràng buộc |
| --- | --- | --- | --- |
| `id` | ULID | Tầng ghi | Phần thời gian của ULID lấy từ `recorded_at` |
| `type` | chuỗi | Bên gửi | Có trong danh mục, hoặc là `<Tên>Corrected` của một sự kiện có trong danh mục |
| `schema_version` | int | Bên gửi | Phiên bản lược đồ đang hiệu lực của `type` |
| `institution_id` | chuỗi | Tầng ghi | Suy từ danh tính bên gửi, không nhận từ nội dung gửi |
| `occurred_at` | time | Bên gửi | ≤ `recorded_at` + `policy.clock_skew` (khởi điểm 5 giây). Riêng `ExternalEventPublished` được ở tương lai |
| `recorded_at` | time | Tầng ghi | Xem 1.W2 |
| `ledger_offset` | int | Tầng ghi | Tăng liên tục từ 1, không có lỗ |
| `source` | `{system, channel}` | Bên gửi | Khớp danh tính đã xác thực của bên gửi |
| `actor` | `{kind, id}` | Tầng ghi | Suy từ danh tính bên gửi. `kind` phải nằm trong `by` của danh mục |
| `assertion` | enum | Bên gửi | Nằm trong `assert` của danh mục, và qua 1.W5 |
| `confidence` | ratio | Nguồn ghi ở `conf` của danh mục | Xem 1.W6 |
| `derived_from` | list<event_ref> | Bên gửi | Bắt buộc, không rỗng, khi `inferred` |
| `correlation_id` | ULID | Bên gửi | Sự kiện có `case_id` thì bằng `case_id` |
| `causation_id` | ULID | Bên gửi | Nếu có, phải trỏ tới sự kiện đã nằm trong sổ hoặc trong cùng lô |
| `sensitivity` | S0–S3 | Tầng ghi | Mức cao nhất trong các trường payload **có giá trị** |
| `share_tier` | T0–T3 | Tầng ghi | Mức mở nhất trong các trường payload có giá trị, tức mức tối đa một phần của dữ kiện được ra ngoài. Cổng ra vẫn xét từng trường, nên trường T0 không bao giờ đi theo |
| `compartment` | tập `{kind, id}` | Tầng ghi | Tính theo mục 5, không nhận từ bên gửi |
| `release` | `{kind, from, approved_by}` | Tầng ghi | Chỉ khi `kind` nằm trong `release` của danh mục |

Bên gửi không điền được năm thứ quyết định quyền đọc và nguồn gốc: `institution_id`, `actor`, `sensitivity`, `share_tier`, `compartment`. Gửi kèm thì tầng ghi bỏ qua và ghi đè.

**Chia đôi phong bì.** Sự kiện có ngăn được lưu thành hai phần:

- *Phần đầu để rõ*: `id`, `type`, `schema_version`, `institution_id`, `occurred_at`, `recorded_at`, `ledger_offset`, `actor.kind`, `assertion`, `sensitivity`, `share_tier`, `compartment`, `release`.
- *Phần mã hóa*: payload, `source`, `actor.id`, `confidence`, `derived_from`, `correlation_id`, `causation_id`.

`derived_from` phải nằm trong phần mã hóa, vì nó trỏ thẳng tới giao dịch của chủ thể. Sự kiện không có ngăn thì để rõ toàn bộ; quyền đọc theo nhãn S.

"Để rõ" nói về cách lưu, để kiểm chuỗi hash và tính ngăn mà không cần khóa. Người đọc không mở được một sự kiện thì nhận phần đầu **đã bỏ `compartment` và `release`**, vì hai trường này nêu mã vụ, mã cảnh báo và người duyệt.

**Dạng chuẩn để tính hash.** Mọi hash nội dung (`Override.id`, `claim_id`, `values_hash`, `override_key`) tính bằng SHA-256 trên JSON dạng chuẩn RFC 8785: khóa xếp thứ tự, không khoảng trắng thừa. Tập hợp được xếp tăng dần trước khi tính. Số tiền là số nguyên, số thập phân viết dạng chuỗi, nên không phụ thuộc cách máy làm tròn.

## 2. Sổ

**Giao diện.** Tầng ghi có đúng một lệnh ghi và ba lệnh đọc:

| Lệnh | Vào | Ra |
| --- | --- | --- |
| `append(batch, expected)` | Danh sách 1–200 sự kiện; `expected` là `{case_id: offset}`, offset mới nhất của mỗi vụ mà bên gửi đã thấy (bắt buộc khi lô có sự kiện họ control, derived hoặc audit của một vụ) | Danh sách `{id, ledger_offset}`, hoặc một lỗi cho cả lô |
| `read(reader, from, to, filter)` | Danh tính người đọc, khoảng offset | Sự kiện đã lọc theo nhãn và ngăn |
| `as_of(T)` | Một thời điểm | Offset lớn nhất có `recorded_at` ≤ T |
| `head()` | | Offset cuối và mốc đã chốt |

**Lô ghi.** Một lô được ghi trọn hoặc không ghi gì. Các sự kiện trong lô có offset liền nhau và **cùng một `recorded_at`**; hai lô không bao giờ trùng `recorded_at`. Vì vậy:

- `as_of(T)` không bao giờ cắt ngang một lô.
- Trong cùng lô, sự kiện được trỏ tới nhau bất kể thứ tự. Nhờ đó `ActionRequested.dossier_id` và `DossierSubmitted.draft_action_ids` trỏ được vào nhau.
- Offset chốt của một lượt đọc (`at_ledger_offset`, `dossier_offset`) phải là offset cuối của một lô.

Những nhóm sau **phải** nằm trong một lô:

| Lô | Gồm |
| --- | --- |
| Nộp hồ sơ | `DossierSubmitted` + mọi `ActionRequested` nháp của nó + `CaseStatusChanged` sang `submitted` |
| Mở vụ | `CaseOpened` + `CaseStatusChanged` (`opened` → `investigating` hoặc `sealed_scoring`) + `AlertTriaged` nếu cớ là cảnh báo |
| Đóng vụ | `CaseClosed` + `CaseStatusChanged` sang `closed` |
| Gộp cảnh báo | `AlertTriaged{merge}` một mình, kèm bọc lại khóa ở mục 5 |

**Tranh chấp.** Nếu vụ đã có sự kiện mới hơn `expected`, lô bị từ chối với `stale_case`. Sự kiện không mang `case_id` mà thuộc một vụ (ví dụ `ActionApproved`) cũng tính. `RecordAccessed` **không** tính và không cần `expected`: đọc không đổi trạng thái vụ, nếu tính thì một người mở hồ sơ làm người khác ký không được. Bên gửi đọc lại rồi thử lại. Nhờ vậy hai tiến trình không thể cùng đếm "lần lỗi thứ 2" hay cùng chuyển một trạng thái.

**Đọc theo thời điểm.** `as_of(T)` chỉ trả lời khi T nhỏ hơn mốc đã chốt. Sau khi đã trả lời cho T, tầng ghi không gán `recorded_at` ≤ T nữa. Thiếu luật này, cùng một câu hỏi `as_of(T)` hỏi hai lần có thể ra hai đáp án.

**Đồng hồ.** Đồng hồ của tầng ghi là một đầu vào. Tenant dữ liệu giả lập dùng đồng hồ giả lập; tenant thật không nhận đồng hồ từ ngoài.

**Ghi lặp.** Mỗi sự kiện có khóa tự nhiên (`key` trong danh mục), duy nhất trong một tổ chức.

- Gửi lại cùng khóa, cùng nội dung: trả lại `id` cũ, không ghi thêm.
- Cùng khóa, khác nội dung: từ chối với `conflict`. Muốn sửa thì dùng `<Tên>Corrected`.

**Dữ liệu đến muộn và sai thứ tự.** Với họ `world`, tham chiếu tới thứ chưa có trong sổ được chấp nhận (`TransferCompleted` có thể tới trước `TransferInitiated`). Phép chiếu giữ dữ kiện ở trạng thái "chờ" cho tới khi đủ, và dữ kiện chờ không vào `FUNDS`, `FUNDED_BY` hay bất kỳ công cụ nào. Với ba họ còn lại, tham chiếu phải có sẵn trong sổ hoặc trong cùng lô.

**Đính chính.** `<Tên>Corrected` có cùng lược đồ payload với bản gốc, mang **toàn bộ** giá trị đúng (không phải phần chênh), cộng `corrects_id` và `correction_reason`.

- `corrects_id` luôn trỏ về bản gốc, kể cả khi đính chính lần thứ hai. Tại `as_of(T)`, bản có offset lớn nhất trong các bản ≤ T thắng.
- `occurred_at` là thời điểm đúng của sự việc, có thể khác bản gốc.
- Khi khóa của loại sự kiện (`key` trong danh mục, không tính `occurred_at`) chỉ có một trường, bản đính chính giữ nguyên trường đó (1.Q18). Muốn đổi định danh thì ghi sự kiện mới hoặc sự kiện chuyên dụng. Sự kiện quan hệ có từ hai trường khóa (như `DeviceBound`) được đổi một đầu.
- Chỉ bên gửi có cùng `source.system` với bản gốc được đính chính.
- Với họ `control` và `audit`, đính chính chỉ là **chú giải**: hiện cho người đọc, nhưng máy trạng thái, bộ đếm (K, lượt override, vòng hỏi lại, trần) và việc đếm người duyệt vẫn dùng bản gốc. Nếu không, sửa một `ActionRejected` là một cách duyệt trộm. Muốn đổi hiệu lực thật thì dùng sự kiện chuyên dụng: `ActionRevoked`, `EntityResolutionRevised`, `TransferReversed`.

**Chuỗi hash.** `h_n = SHA256(h_{n-1} ‖ phần_đầu_n ‖ nội_dung_n)`, trong đó `nội_dung_n` là bản mã nếu sự kiện có ngăn, là payload dạng chuẩn nếu không. Hủy khóa không làm gãy chuỗi.

## 3. Nhãn

**Mỗi trường payload có ba nhãn** ghi trong danh mục: S (nhạy cảm), T (chia sẻ, mặc định T0), `author` (mặc định `system`). Gói mở rộng phải khai đủ ba nhãn cho trường mới; thiếu nhãn S thì không nạp được gói.

- Nhãn nằm ở lược đồ, không nằm ở từng bản ghi. Vì vậy không bên gửi nào hạ được nhãn.
- Trường gộp (list, map, kiểu cấu trúc) mang nhãn chặt nhất của mọi phần tử.
- `author` quyết định rào chống chèn lệnh: `external` là chữ hoặc giá trị do khách hàng, đối tác hay người ngoài đưa ra, **kể cả số và giá trị liệt kê do khách tự khai**.
- `purpose_category` là giá trị suy từ `purpose_text`: S1, `author = external`. Nó chỉ nhận giá trị trong danh sách đóng `purpose_category` của registry, do bộ phân loại tất định chạy trong tổ chức điền. Nó vào được prompt (S1), nhưng vì là `external` nên mọi claim dùng nó đều bị nhiễm.
- `Hypothesis.statement` là chữ tự do của agent. Agent trên model ngoài tổ chức để trống trường này; giao diện dựng câu từ `statement_template` và các tham chiếu. Agent chạy trong tổ chức được viết, và chữ đó mang rào của văn xuôi không trích claim.

## 4. Luật của tầng ghi

Vi phạm luật nào thì cả lô bị từ chối, kèm mã luật. Mọi lần từ chối được ghi vào nhật ký vận hành của tầng ghi (không phải sổ), chỉ gồm mã luật, danh tính bên gửi và hash của lô.

| Luật | Nội dung |
| --- | --- |
| **1.W1** Lược đồ | Đúng `type`, `schema_version`, đủ trường bắt buộc, không có trường lạ, đúng kiểu, giá trị `reg<L>` có trong registry tại `as_of` lúc ghi |
| **1.W2** Thời gian | `recorded_at` của lô = max(đồng hồ, `recorded_at` lô trước + 1 micro giây) |
| **1.W3** Người ghi | `actor.kind` nằm trong `by`; danh tính suy từ xác thực |
| **1.W4** Nguồn gốc | `inferred` thì `derived_from` không rỗng, và mọi phần tử có trong sổ hoặc trong lô. Dữ kiện `inferred` không được có mặt ở nơi luật đòi `observed` |
| **1.W5** Không nâng loại | `actor.kind = agent` thì `assertion` phải là `inferred`, trừ các sự kiện ghi việc agent đã làm: `AgentStepRecorded`, `ActionRequested`, `CaseOpened`, `CaseScopeChanged`. `attested` chỉ dành cho `human`, hoặc cho `system` khi danh mục cho phép (`KYCVerified`, `BusinessProfileVerified`) |
| **1.W6** Độ tin cậy | Xem bảng dưới |
| **1.W7** Nhãn | `sensitivity`, `share_tier` do tầng ghi tính từ danh mục; registry không chứa trường thiếu nhãn |
| **1.W8** Ngăn | `compartment` do tầng ghi tính theo mục 5. Sự kiện có tham chiếu kéo ngăn mà danh mục ghi `compart: none` là lỗi lược đồ, phát hiện lúc build |
| **1.W9** Lối ra | `release` chỉ có khi danh mục cho phép, và đủ điều kiện của loại đó. Không có lối ra thứ năm |
| **1.W10** Khóa vụ | Không ghi được sự kiện vào ngăn đã hủy khóa |
| **1.W11** Luật riêng | Mọi dòng `rules` của danh mục được dịch thành kiểm tra chạy lúc ghi |
| **1.W12** Trạng thái | Sự kiện của vụ phải hợp lệ với trạng thái hiện tại của vụ (bảng chuyển trạng thái ở phần 4) |
| **1.W13** Chính sách | Sự kiện của một vụ dùng bản chính sách ghi ở `CaseOpened` cho tới khi vụ đóng. Sự kiện không thuộc một vụ (xếp hàng, trần, lấy mẫu, luật, gói) dùng bản đang hiệu lực. Riêng trần dân số, danh sách nhà cung cấp model và luật của cổng ra luôn theo bản đang hiệu lực, kể cả với vụ đang mở |
| **1.W14** Tiền | `amount` ≥ 0, số nguyên. Trong một tài khoản, `posting_seq` không trùng; `balance_after` bằng số dư trước cộng hoặc trừ `amount`. Lỗ trong `posting_seq` được chấp nhận và đưa tài khoản về trạng thái chờ từ lỗ đó trở đi |
| **1.W15** Một lần di chuyển | Một `transfer_id` có tối đa một sự kiện khởi đầu: `TransferInitiated` hoặc `InboundTransferReceived` |

Tổng bút toán của một giao dịch phải bằng 0 theo `amount_base`. Luật này kiểm ở phép chiếu, không ở tầng ghi, vì các bút toán tới rời nhau. Giao dịch chưa cân không vào `FUNDED_BY` và hiện trong danh sách dữ liệu lỗi.

**Nguồn của `confidence` (1.W6).** Sự kiện `inferred` lấy `confidence` từ đúng một nguồn do danh mục khai:

| `conf` | Nguồn | Sự kiện |
| --- | --- | --- |
| `detector` | Điểm của tầng phát hiện, bằng `score` | `AlertRaised` |
| `resolver` | Dịch vụ gộp danh tính | `EntityResolved`, `EntityResolutionRevised` |
| `matcher` | Công cụ ghép, bằng `match_confidence` hoặc `confidence` trong payload | `FindingDerived`, `CasesLinked` |
| `g` | Hàm g, và chỉ khi giả thuyết đứng đầu là một mẫu nghi ngờ | `DossierSubmitted` |
| `none` | Không được có giá trị | `AlertTriaged`, `BehaviorBaselineUpdated`, `HypothesisProposed`, `EvidenceAttached`, `HypothesisChallenged`, `DossierQuestionAnswered`, và hai sự kiện đề xuất của vòng học |

Không sự kiện nào nhận `confidence` do LLM đặt.

## 5. Ngăn điều tra

### 5.1 Cách tính

Ngăn của một sự kiện là hợp của:

1. ngăn do chính nó tạo, nếu danh mục ghi `own:<kind>`;
2. ngăn của mọi thực thể và sự kiện mà payload trỏ tới, trừ các loại trong `no_pull`;
3. ngăn của mọi phần tử trong `derived_from`.

Sáu loại ngăn: `case`, `alert`, `sample`, `request`, `report`, `trace`. Ngăn của `Hypothesis`, `Evidence`, `Dossier`, `Disposition`, `Report`, `Action`, `DerivedFinding` là ngăn của vụ chứa chúng.

**Ngăn của một thực thể không bắc cầu.** Trỏ tới vụ B chỉ kéo `{case, B}`, không kéo thêm những ngăn mà `CaseOpened` của B từng mang. Nếu bắc cầu, một chuỗi vụ nối nhau sẽ gộp thành một ngăn, và người của vụ cuối đọc được cả chuỗi.

**Thu nhận.** Khi một cảnh báo, báo cáo, yêu cầu hay phần tử mẫu thành cớ của vụ C, ngăn của nó được **thu vào** `{case, C}`: người được giao vụ C đọc được nó. Việc thu nhận tính từ sổ, qua đúng ba sự kiện:

| Sự kiện | Thu vào vụ |
| --- | --- |
| `CaseOpened` | Cớ ở `trigger_ref`; nếu cớ là `InvestigationDecided` thì cả yêu cầu hoặc mọi báo cáo trong `decision_for` |
| `AlertTriaged{open_case, merge}` | Cảnh báo đó |
| `CaseStatusChanged` có `trigger_ref` | Cớ mới khi mở lại từ `monitoring` |

Ngoại lệ: vụ `sealed_escalation` **không** thu ngăn của vụ niêm phong gốc. Vụ mới bắt đầu sạch, agent điều tra lại từ dữ liệu giao dịch. Nếu thu, dữ liệu vốn không ai được đọc sẽ thành đọc được qua hai chữ ký.

### 5.2 Ai đọc được

Người đọc thấy phần mã hóa của một sự kiện khi đủ cả ba:

1. có vai điều tra (hoặc vai ghi ở `read_role` của danh mục);
2. được giao một vụ có ngăn nằm trong, hoặc đã thu nhận, **một** ngăn của sự kiện. Nếu sự kiện có ngăn vụ thì **chỉ xét ngăn vụ**: ngăn cảnh báo, báo cáo hay mẫu đi kèm không mở nó. Với `compart: element` thì xét từng phần tử, phần tử khác hiện là "một vụ khác";
3. có quyền đọc mức S của từng trường; trường thiếu quyền bị che.

Vụ có `read_mode = sealed` thì không người nào đạt điều kiện 2; chỉ agent niêm phong và bộ kiểm đọc được. `assignees` lấy từ `CaseStatusChanged` mới nhất. Vụ đã đóng thì chỉ vai kiểm toán đọc, với `purpose = audit`. Mỗi lượt người đọc sinh `RecordAccessed` **trước khi** trả dữ liệu; ghi không được thì không trả.

Vì sao chỉ xét ngăn vụ: `CaseOpened` mang cả ngăn của cớ. Hai vụ cùng thu nhận một cảnh báo thì, nếu ngăn cảnh báo mở được, người của vụ này đọc được `CaseOpened` của vụ kia, kể cả vụ niêm phong. Khóa cũng bọc theo đúng luật này.

**Người trực.** Cảnh báo, yêu cầu và báo cáo chưa vào vụ nào thì không ai đạt điều kiện 2, nhưng phải có người loại cảnh báo (1.Q11) và duyệt yêu cầu (phần 7). Người trực đọc được một mục khi đủ cả:

- có vai `triage` (cảnh báo) hoặc `approver` (yêu cầu, báo cáo);
- mục đó do tầng điều phối giao cho chính người đó; người trực không tự chọn hay tìm mục;
- mục chưa có `AlertTriaged` hay `InvestigationDecided`, và chưa vụ nào thu nhận;
- không phải người yêu cầu, người ghi hay người xác nhận (`attested_by`) của mục.

Mỗi lượt đọc ghi `RecordAccessed{queue_ref}` trước. Người trực thấy loại, điểm, mã lý do và chủ thể dưới tên giả riêng của mục; không thấy tài khoản, giao dịch, phạm vi, người yêu cầu hay `derived_from`, và không giải tên được. Vì chỉ là tên giả, lượt đọc này không tính vào trần dân số (phần 7 mục 4.1).

`ConflictCheckPerformed` chỉ tầng điều phối đọc. `PopulationCapReached` không có ngăn, chỉ tầng điều phối và kiểm toán đọc, và không chứa tham chiếu nào.

### 5.3 Khóa

| Khóa | Tạo lúc | Hủy lúc |
| --- | --- | --- |
| Khóa vụ (`CaseOpened.key_ref`) | `CaseOpened` | Tới `retention_until` của `CaseClosed` |
| Khóa cớ (`AlertRaised`, `VictimReportReceived`, `InvestigationRequested`; mỗi phần tử của `selected_refs` một khóa) | Lúc ghi sự kiện | Tới `retention_until` nếu không vụ nào thu nhận |

- Khi thu nhận: khóa cớ được bọc bằng khóa vụ, rồi bản bọc gốc bị hủy. Cớ được thêm vào vụ thứ hai thì bọc thêm bằng khóa vụ đó; nội dung mất khi **vụ cuối cùng** hủy khóa.
- `VictimReportReceived` bị mất theo khóa vụ không ảnh hưởng hồ sơ khiếu nại của chăm sóc khách hàng: hồ sơ đó nằm ở hệ thống của họ, ngoài sổ.
- Dữ kiện nhiều ngăn mã hóa theo phần tử: mỗi phần tử của `ranked_refs`, `case_ids`, `shared_refs`, `source_case_ids` một khóa con của ngăn nó thuộc về. Trường gộp (`scores`, `indicators_draft`, `definition`) bọc cho từng ngăn, đọc được khi còn ít nhất một ngăn.
- Hủy khóa phải kèm xóa mọi bản đã giải mã trong phép chiếu và bộ nhớ đệm. Tầng phép chiếu khai mọi nơi nó giữ bản rõ; nơi không khai thì không được giữ.
- Khóa của một tổ chức không rời tổ chức đó.

### 5.4 Bốn lối ra

| `kind` | Sự kiện được mang | Điều kiện lúc ghi | `approved_by` |
| --- | --- | --- | --- |
| `action` | `ActionExecuted` (và hai sự kiện liên tổ chức) | Đủ số `ActionApproved` từ những người khác nhau | Danh sách người duyệt |
| `aggregate` | `TypologyPublished`, `DetectorRuleActivated` | Lược đồ kín, đủ `policy.k_sources` nguồn mới so với bản trước; bản chỉ sửa lỗi không dùng vụ nguồn thì miễn | Người phát hành |
| `history_count` | `AgentStepRecorded` của `customer_history` | Chỉ số đếm theo loại và kết cục; do tầng điều phối dựng; không có `derived_from` tới vụ nguồn | `policy_version` |
| `model_projection` | Không phải sự kiện; ghi ở nhật ký cổng ra (phần 8) | Nhà cung cấp trong danh sách, chỉ S0–S1 đã biến đổi, không chữ tự do | `policy_version` |

`release.from` là danh sách mã ngẫu nhiên, mỗi ngăn nguồn một mã. Bảng nối mã về ngăn được mã hóa bằng khóa ngăn đó.

Với `kind = action`, `ActionExecuted` vẫn **ở trong ngăn**. Thứ đi ra là một bản phát hành riêng với đúng các trường tối thiểu, do cổng ra dựng và giữ, trỏ bằng `release_ref`. Bản phát hành không chứa `case_id`, `case_ref` hay `action_id`.

## 6. Danh mục

64 sự kiện, chia theo nhóm. "Chạy trọn" nghĩa là kịch bản demo phải đi qua sự kiện đó; "chỉ lược đồ" nghĩa là ghi được, có test ghi, nhưng không kịch bản demo nào cần.

| Nhóm | Tổng | Chạy trọn | Chỉ lược đồ |
| --- | --- | --- | --- |
| Thế giới | 9 | 9 | |
| Tiền | 5 | 5 | |
| Tín hiệu bên ngoài | 3 | 2 | `PayeeCheckPerformed` |
| Phát hiện | 7 | 7 | |
| Vòng đời vụ | 11 | 11 | |
| Điều tra | 10 | 10 | |
| Quyết định | 8 | 8 | |
| Học và quản trị | 6 | 3 | `TypologyProposed`, `TypologyRetired`, `DetectorRuleProposed` |
| Liên tổ chức | 5 | 0 | cả 5 |
| **Tổng** | **64** | **55** | **9** |

Bốn họ, quyết định cách xử lý ghi lặp, đính chính và tham chiếu:

| Họ | Nghĩa | Số | Tham chiếu chưa có trong sổ | Đính chính |
| --- | --- | --- | --- | --- |
| `world` | Dữ kiện từ hệ thống nguồn | 17 | Được, vào trạng thái chờ | Có hiệu lực |
| `derived` | Suy ra từ dữ kiện khác | 12 | Không | Có hiệu lực |
| `control` | Điều phối và quyết định | 32 | Không | Chỉ là chú giải |
| `audit` | Nhật ký việc đã làm | 3 | Không | Chỉ là chú giải |

## 7. Trường thêm hoặc đổi so với thiết kế

Mọi trường trong bảng sự kiện của thiết kế đều có trong danh mục. Những chỗ khác:

| Sự kiện | Thay đổi | Vì sao |
| --- | --- | --- |
| `EvidenceRevalidated`, `AgentStepRecorded` | `ledger_offset` trong payload đổi tên thành `at_ledger_offset` | Trùng tên với trường phong bì, hai nghĩa khác nhau: vị trí của sự kiện và vị trí đã đọc tới |
| `EvidenceRevalidated` | Thêm `changed` | Định nghĩa "đổi" nằm trong văn xuôi; ghi ra trường để test được |
| `HypothesisChallenged` | Thêm `case_id`, `round` | Phân biệt phản biện lần đầu và sau `revising` |
| `HypothesisProposed` | Thêm `statement_template`; `statement` thành không bắt buộc | Agent trên model ngoài không được viết chữ tự do |
| `TransferInitiated` | Thêm `purpose_category` | Danh mục suy từ nội dung chuyển khoản cần một chỗ có nhãn rõ |
| `ActionApproved`, `ActionRejected` | Thêm `escalation` | Thiết kế đòi ghi lý do khi leo thang 48 giờ mà chưa có trường |
| `ActionExecuted` | Thêm `release_ref` | Trỏ tới bản phát hành ở cổng ra |
| `AgentStepRecorded` | Thêm `tokens_in`, `tokens_out`, `prompt_hmac`, `gate_seq` (chỉ cho `model_call`) | Đếm ngân sách token từ sổ; đối chiếu sổ với nhật ký cổng (4.Q1, 8.L4) |
| `DossierSubmitted` | Thêm `flags` | `stale_claims_dropped` là đầu vào của luật cần hai người (7.Q15); `report_followup` (9.A6) |
| `ActionRequested` | Thêm `reason_codes` | Người đề xuất cảnh báo mà lõi không tự nháp phải nêu lý do |
| `ActionRejected`, `ActionRevoked` | Khóa thêm `rejected_by`, `revoked_by` | Bác và thu hồi cần hai người (9.Q1) |
| `RecordAccessed` | Thêm `queue_ref`; `case_id` thành không bắt buộc; `purpose` thêm `triage`, `approve_request` | Lượt đọc của người trực trên mục chưa vào vụ nào (1.Q17) |
| `RecordAccessed` | Thêm `reason_code` | Giải tên một đối tác phải kèm mã lý do (7 mục 4.2), thiết kế chưa có trường |
| `RevealRequested` (mới), `RecordAccessed` | Thêm sự kiện; thêm `approved_by` | Giải tên quá `reveal_per_case` cần người thứ hai (7 mục 6): yêu cầu chờ duyệt phải nằm trong sổ, người duyệt ghi vào lượt đọc |
| `DossierQuestionAnswered` | Thêm `question` | Mọi người được giao của vụ thấy cùng câu hỏi (9 mục 1.5); `question_ref` chỉ là id |
| `ConflictCheckPerformed` | Thêm `report_ids` | Nhánh 5 báo cáo không có `request_id` lẫn `case_id` |
| `CasesLinked` | Thêm `proposed_by`; actor là `coordinator` | Thiết kế ghi nguồn là "agent, người" ở một chỗ và "tầng điều phối dựng" ở chỗ khác |
| `PopulationCapReached` | Thêm `cap_scope` | Trần theo gói và theo `parent_group` cần biết là gói nào, nhóm nào |
| `AlertRaised`, `VictimReportReceived`, `InvestigationRequested`, `RandomSampleDrawn` | `key_ref`, `retention_until` ghi hẳn vào payload (với mẫu ngẫu nhiên, khóa nằm ở từng phần tử) | Thiết kế yêu cầu nhưng bảng sự kiện chưa liệt kê |
| `EvidenceAttached` | Thêm `case_id` | Tính ngăn không phải đi qua giả thuyết |
| `PartyRegistered`, `MerchantOnboarded`, `BusinessProfileDeclared`, `BusinessProfileVerified`, `PostingRecorded`, `ReviewQueueRanked` | Thêm thuộc tính thực thể mà sự kiện phải sinh ra (`display_name`, `legal_name`, `description`, `profile_ref`, `fx_source`, `policy_version`) | Thực thể có thuộc tính mà không sự kiện nào mang |

## 8. Quyết định của đặc tả (đã duyệt 30/11)

| Mã | Quyết định | Nếu không làm vậy |
| --- | --- | --- |
| **1.Q1** | Trong một lô, mọi sự kiện cùng `recorded_at`; hai lô không trùng | Cần thêm trường lô vào phong bì, và `as_of` có thể cắt ngang lô |
| **1.Q2** | `confidence` chỉ bắt buộc khi sự kiện có nguồn tất định để sinh nó; loại `none` thì cấm có. Thiết kế hiện ghi "bắt buộc khi `inferred`" | Agent phải tự đặt một con số khi đề xuất giả thuyết, trái với luật "LLM không tự cho điểm" |
| **1.Q3** | Đính chính trên họ `control` và `audit` chỉ là chú giải | Đính chính một phiếu từ chối thành phiếu duyệt; đính chính nhật ký để xóa bộ đếm K |
| **1.Q4** | Thêm hai loại ngăn `request` và `report`; `VictimReport` kéo ngăn | `InvestigationDecided` trên 5 báo cáo không mang ngăn nào, lộ việc đang xét điều tra |
| **1.Q5** | Ngăn không bắc cầu qua vụ; cớ được thu vào vụ qua ba sự kiện | Ngăn phình dần theo chuỗi vụ nối nhau |
| **1.Q6** | Vụ `sealed_escalation` không thu ngăn của vụ niêm phong gốc | Dữ liệu niêm phong đọc được qua hai chữ ký |
| **1.Q7** | Khóa cớ được bọc cho nhiều vụ; mất khi vụ cuối hủy khóa | Cớ bị mất theo vụ đầu, vụ thứ hai không còn căn cứ |
| **1.Q8** | `derived_from`, `correlation_id`, `actor.id` của sự kiện có ngăn nằm trong phần mã hóa | Phần đầu để rõ trỏ thẳng tới giao dịch của chủ thể |
| **1.Q9** | `expected` theo từng vụ, từ chối `stale_case` | Hai tiến trình cùng ghi, bộ đếm lệch |
| **1.Q10** | `purpose_category` là S1, `author = external` | Hoặc agent trên model ngoài không biết gì về nội dung, hoặc S2 lọt ra prompt |
| **1.Q11** | Agent không ghi được `AlertTriaged{dismiss}` | AI tự loại cảnh báo mà không người nào xem. Hệ quả: cần người xem hàng cảnh báo định loại; cảnh báo chưa ai xem thì nằm chờ theo ưu tiên |
| **1.Q12** | `justification` của hành động là danh sách `claim_id`, không phải văn xuôi | Chữ tự do của agent nằm ngay chỗ người duyệt bấm nút |
| **1.Q13** | Vụ giữ bản chính sách lúc mở cho việc chấm; trần và cổng ra luôn theo bản mới nhất | Đang điều tra mà ngưỡng đổi thì claim cũ và mới đo bằng hai thước; ngược lại, siết cổng ra mà vụ cũ vẫn dùng luật lỏng |

Bốn quyết định thêm khi xây tầng ghi (đã duyệt 02/12):

| Mã | Quyết định | Nếu không làm vậy |
| --- | --- | --- |
| **1.Q14** | Sự kiện có ngăn vụ chỉ mở qua ngăn vụ | Hai vụ chung một cảnh báo đọc được `CaseOpened` của nhau, kể cả vụ niêm phong |
| **1.Q15** | Phần đầu trả cho người không mở được thì bỏ `compartment` và `release` | Mã vụ, mã cảnh báo và người duyệt lộ ra ở phần đầu |
| **1.Q16** | `RecordAccessed` không tính vào `stale_case` | Mở xem hồ sơ làm người khác ký bị từ chối |
| **1.Q17** | Người trực đọc mục được giao, dưới tên giả, có `RecordAccessed{queue_ref}` | Không ai đọc được cảnh báo để loại, hay yêu cầu để duyệt |
| **1.Q18** | Đính chính không đổi được trường khóa khi khóa chỉ có một trường (không tính `occurred_at`); sự kiện quan hệ thì được | Đổi `party_id` hay `account_id` qua đính chính thì thực thể cũ biến mất, mọi sự kiện trỏ tới nó bị treo. Đổi một đầu của `DeviceBound` thì không thực thể nào mất, và 2.T20 cần nó |

## 9. Tham số

| Tham số | Khởi điểm | Ghi chú |
| --- | --- | --- |
| `policy.clock_skew` | 5 giây | Cho `occurred_at` vượt `recorded_at` |
| `policy.batch_max` | 200 | Cỡ lô tối đa |
| `policy.retention_alert`, `retention_report`, `retention_request`, `retention_sample` | 90 ngày | Hạn khóa cớ khi không mở vụ |
| `policy.retention_case` | 5 năm | Giả định, phải đối chiếu văn bản về lưu hồ sơ |
| `policy.retention_sealed_case` | 1 năm | Giả định, cho vụ bị bác hoặc `scored_unread` |
| `policy.k_sources` | 5 cho luật mới hoặc luật siết, 10 cho luật nới hoặc huấn luyện lại | Lối ra `aggregate` |

## 10. Test phải đạt

Test sinh từ danh mục, chạy cho cả 64 sự kiện:

| Mã | Kiểm |
| --- | --- |
| 1.T1 | Bản ghi hợp lệ tối thiểu ghi được; bỏ từng trường bắt buộc thì bị từ chối `W1`; thêm trường lạ thì bị từ chối `W1` |
| 1.T2 | Mỗi `actor.kind` ngoài `by` bị từ chối `W3` |
| 1.T3 | Mọi trường có nhãn S; `sensitivity` và `share_tier` đúng bằng giá trị tính từ các trường có giá trị |
| 1.T4 | Mọi sự kiện có tham chiếu kéo ngăn trong lược đồ phải có `compart` khác `none`. Sinh từ kiểu tham chiếu, không liệt kê tên trường |
| 1.T5 | `inferred` thiếu `derived_from` bị từ chối `W4`; `conf: none` mà có `confidence` bị từ chối `W6`; ngược lại cũng vậy |
| 1.T6 | Mỗi dòng `rules` có ít nhất một ca đạt và một ca vi phạm |

Test tính chất, chạy trên chuỗi sinh ngẫu nhiên:

| Mã | Kiểm |
| --- | --- |
| 1.T7 | `as_of(T)` hỏi bao nhiêu lần, lúc nào, cũng ra một đáp án; không bao giờ cắt ngang lô |
| 1.T8 | Phát lại sổ từ đầu ra đúng mọi phép chiếu từng có, tại mọi offset cuối lô |
| 1.T9 | Xáo thứ tự tới của sự kiện họ `world` (trong cùng tập) ra cùng phép chiếu cuối |
| 1.T10 | Gửi lại toàn bộ chuỗi một lần nữa không làm sổ dài thêm |
| 1.T11 | Hủy khóa bất kỳ: chuỗi hash vẫn kiểm được; không nơi nào còn đọc được nội dung, kể cả bộ nhớ đệm |
| 1.T12 | Với mọi cặp (người đọc, sự kiện) ngẫu nhiên: người không được giao vụ không thấy gì ngoài phần đầu |

Test tình huống:

| Mã | Tình huống | Kết quả phải có |
| --- | --- | --- |
| 1.T13 | Nộp hồ sơ kèm hai hành động nháp trong một lô, rồi thử ghi `ActionRequested` của agent ngoài lô | Lô đầu ghi được; lần sau bị từ chối |
| 1.T14 | Hai tiến trình cùng ghi `DossierReturned` lần thứ 2 của một vụ | Một ghi được, một nhận `stale_case` |
| 1.T15 | Agent ghi một sự kiện `attested`, hoặc `EvidenceAttached` với `observed` | Từ chối `W5` |
| 1.T16 | Đính chính `ActionRejected` thành `ActionApprovedCorrected`, hoặc sửa nội dung một `ActionRejected` | Cái đầu bị từ chối (khác `type`); cái sau ghi được nhưng hành động vẫn bị từ chối |
| 1.T17 | `TransferCompleted` tới trước `TransferInitiated` 3 ngày | Giao dịch ở trạng thái chờ, không vào `FUNDS`; đủ thì vào, và `as_of` trước đó vẫn không thấy |
| 1.T18 | Hoàn tiền, rồi đính chính số tiền hoàn | `as_of` trước và sau đính chính ra hai số, đều đúng với thời điểm |
| 1.T19 | Cảnh báo không mở vụ, quá `retention_until` | Nội dung cảnh báo không đọc được; phần đầu và chuỗi hash còn |
| 1.T20 | Báo cáo của nạn nhân được thu vào một vụ niêm phong, rồi một cảnh báo mở vụ thường trích cùng báo cáo | Hủy khóa vụ niêm phong xong, vụ thường vẫn đọc được báo cáo |
| 1.T21 | Vụ `sealed_escalation`: người được giao thử đọc `AgentStepRecorded` của vụ niêm phong gốc | Bị từ chối |
| 1.T22 | `CasesLinked` giữa vụ A và B; người của A đọc | Thấy phần tử của A; phần của B hiện "một vụ khác" |
| 1.T23 | `customer_history` trong vụ B, chủ thể từng có vụ A; sau đó hủy khóa vụ A | Hồ sơ B vẫn đọc được, chỉ có số đếm, không mang ngăn A |
| 1.T24 | Chăm sóc khách hàng (có quyền S2) tra tài khoản đang bị điều tra | Không thấy dấu hiệu nào của cuộc điều tra |
| 1.T25 | `EntityResolutionRevised` gửi kèm `case_id`, hoặc `reason_code` trỏ tới một vụ | Từ chối `W1` |
| 1.T26 | Mất kết nối kho lúc ghi `RecordAccessed` | Người đọc không nhận được dữ liệu |
| 1.T27 | Duyệt `user_warning` qua leo thang 48 giờ mà không có `escalation` | Từ chối `W11` |
| 1.T28 | `PolicyVersionActivated` khai `neutral` nhưng nới một trần, một người ký | Từ chối `W11` |
| 1.T29 | Bộ chính sách đổi giữa lúc agent điều tra: ngưỡng τ mới, và một nhà cung cấp model bị gỡ khỏi danh sách | Hồ sơ nộp với bản ở `CaseOpened` ghi được, nộp với bản mới bị từ chối `W13`; prompt tiếp theo tới nhà cung cấp bị gỡ bị chặn ngay |
| 1.T30 | `CaseOpened{data_revision}` hoặc `{inbound_trace}` ở lõi demo | Từ chối `W11` |
| 1.T31 | Hai vụ thu nhận cùng một cảnh báo, một vụ niêm phong; người của vụ thường đọc | Đọc được cảnh báo và `CaseOpened` của vụ mình; không đọc được `CaseOpened` của vụ kia |
| 1.T32 | Người không được giao vụ đọc một sự kiện của vụ | Không thấy mã vụ, mã cảnh báo hay người duyệt ở phần đầu |
| 1.T33 | Người thứ hai mở hồ sơ giữa lúc người thứ nhất đọc và ký | Người thứ nhất vẫn ký được |
| 1.T34 | Người trực đọc: mục được giao; mục không được giao; mục do chính mình yêu cầu; mục đã quyết hoặc đã vào vụ; mất kết nối kho lúc ghi `RecordAccessed` | Chỉ mục đầu trả dữ liệu, chủ thể là tên giả; bốn ca sau không trả gì |
| 1.T35 | Đính chính một sự kiện thế giới khóa một trường, đổi trường đó (ví dụ `PartyRegisteredCorrected` đổi `party_id`); đính chính chỉ đổi `occurred_at`; `DeviceBoundCorrected` đổi `device_id` | Cái đầu bị từ chối `W1`; hai cái sau ghi được |
