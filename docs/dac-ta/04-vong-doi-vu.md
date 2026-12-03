# Phần 4. Vòng đời vụ, ngân sách, lỗi và nối phiên

Một vụ đi theo một máy trạng thái cố định, do tầng điều phối giữ. Agent không tự đổi trạng thái; nó chỉ làm ra sự kiện, và tầng điều phối chuyển trạng thái khi đủ điều kiện. Bảng chuyển đầy đủ nằm ở [may-trang-thai.yaml](may-trang-thai.yaml), là bản quy phạm.

- **Tầng điều phối**: chương trình tất định, không có LLM; người duy nhất ghi `CaseStatusChanged` và `CaseClosed`.
- **Vòng điều tra**: khoảng từ lúc vào `investigating` tới lần nộp hồ sơ kế tiếp được người xem. Vụ có thể có nhiều vòng.
- **Bước chính**: một dòng của bảng chuyển, có mã (ví dụ `C2`).

## 1. Cớ và cách mở vụ

| `trigger_kind` | Ai ghi `CaseOpened` | `trigger_ref` | `read_mode` |
| --- | --- | --- | --- |
| `alert` | Agent phân loại | `AlertRaised` | `open`; `sealed` khi trần ở 100% |
| `random_sample` | Tầng điều phối | `RandomSampleDrawn` | `sealed`; riêng tiểu mẫu chấm mù (`stratum` bắt đầu bằng `blind:`) là `open` (7.Q6) |
| `victim_report` | Tầng điều phối | `VictimReportReceived` đã khớp giao dịch; nhánh 5 báo cáo thì `InvestigationDecided` | `open` nếu cụm có tín hiệu; không thì `sealed` (cớ yếu) |
| `human_request` | Tầng điều phối | `InvestigationDecided{approved}` | Như trên |
| `linked_case` | Tầng điều phối | `CasesLinked`, và cụm có cớ riêng | `open` nếu cụm có tín hiệu; không thì không mở |
| `sealed_escalation` | Tầng điều phối | `CaseOpened` của vụ niêm phong gốc | `open`, sau hai `InvestigationDecided{approved}` |

"Có tín hiệu" = có `AlertRaised` trên cụm trong 90 ngày, tính lại sau khi **bỏ các người trả liên kết với người yêu cầu hay người báo**. Cách tính và các trần ở phần 7.

- **Một cụm, một vụ mở.** Cụm (theo lõi) có tối đa một vụ `open` chưa đóng và tối đa một vụ `sealed` chưa đóng. Cảnh báo mới trên cụm có vụ `open` thì gộp vào vụ đó (`AlertTriaged{merge}`). Cảnh báo mới trên cụm chỉ có vụ `sealed` do lấy mẫu hay cớ yếu thì **luôn mở vụ thường mới**, không gộp vào vụ niêm phong.
- Hai vụ mở mà cụm về sau gộp làm một: ghi `CasesLinked`, cả hai đi tiếp; người duyệt của mỗi vụ thấy có vụ kia. Không tự đóng vụ nào.
- `LINKED_CASE` lan một bước: vụ mở do `linked_case` không được làm cớ `linked_case` cho vụ khác.

## 2. Trạng thái

| Trạng thái | Ai đang làm | Vào bằng | Ra bằng |
| --- | --- | --- | --- |
| `opened` | Tầng điều phối | `CaseOpened` | O1, O2, ngay trong cùng lô |
| `investigating` | Agent điều tra | O1, C6, U1, U2, M1, M3, Z2 | I1–I7 |
| `challenging` | Agent phản biện | I1, R1 | C1–C8 |
| `revising` | Agent điều tra | C2 | R1–R3 |
| `sealed_scoring` | C1+ và agent niêm phong | O2 | Z1, Z2 |
| `submitted` | Tầng điều phối rút người | I2, C1, C3–C5 | S1 |
| `insufficient` | Tầng điều phối | I3, C8, R2 | S2 |
| `fallback_delivered` | Tầng điều phối | I4, I6, C7, R3 | S3 |
| `under_review` | Người | S1–S3 | U1–U6 |
| `monitoring` | Không ai; chờ cớ | U3 | M1–M3 |
| `closed` | | U5, M2, Z1 | Không |

### 2.1 Phản biện

- Vụ không có override vẫn phải qua `challenging` một lần: phản biện vẫn chọn 3 bằng chứng bác bỏ và ghi dữ liệu còn thiếu.
- `fail` lần đầu trong vòng: `revising` (C2). `fail` lần hai hoặc `unresolved`: nộp, kèm phản bác có kiểu. Override nào không đứng thì theo bảng hiệu lực ở phần 5.
- Agent sửa xong đi lại `challenging`. Override đổi nội dung là override mới (`id` mới), phải được phản biện lại.
- Bộ kiểm trả hồ sơ (C6): về `investigating`. Tập override (tập `id`) không đổi thì nộp lại thẳng (I2). Đổi thì phải qua phản biện (I7, I1). `revised` không được đặt lại, nên trong một vòng chỉ có một lượt sửa.
- Phản biện chạm K, hết ngân sách riêng hoặc quá hạn: nộp với `challenge_status = not_run`; override chưa có phán quyết mang `not_run`. Phần việc của agent điều tra không bị bỏ.

### 2.2 Duyệt

Vào `under_review` cần `assignees` và `draw_proof`. Nhóm đủ điều kiện dưới 2 người: vụ ở lại `submitted` (hoặc `insufficient`, `fallback_delivered`), và báo động. Quá `policy.review_sla` (5 ngày làm việc) mà chưa có `DossierReviewed`: rút người thay (U6). Không có nhánh tự đóng theo thời gian.

| Người làm | Điều kiện | Kết quả |
| --- | --- | --- |
| `DossierReviewed{more_requested}` + `CaseBudgetGranted` (một lô) | Đã cấp dưới N = 2 vòng, chưa có kết luận | U1 |
| `DispositionRecorded{monitor}` | Đủ chữ ký, và mọi hành động đã ngã ngũ (9.Q6) | U3 |
| `DispositionRecorded{not_suspicious hoặc suspicious_report}` | Đủ chữ ký | Ở lại `under_review` cho tới khi đủ điều kiện đóng |

- `DossierReviewed` là ý kiến về **hồ sơ**; `DispositionRecorded` là kết luận về **vụ**. Người duyệt đồng ý với một hồ sơ kết luận hợp pháp thì `approved` đi cùng `not_suspicious`.
- **Kết luận gắn với bản hồ sơ.** `DispositionRecorded` chỉ có hiệu lực nếu ghi **sau** `DossierSubmitted` mới nhất của vụ. Hồ sơ mới làm chữ ký cũ mất hiệu lực.
- **Đủ chữ ký**: số người khác nhau cùng `outcome` ≥ `approvals_required`. Người thứ hai được rút khi bảng "khi nào cần người thứ hai" đòi (phần 7).
- **Bất đồng**: hai người khác `outcome` thì rút người thứ ba (U6). Người thứ ba phải chọn **một trong hai** kết luận đã có. Không có người thứ tư.
- **Thiếu người ký hành động**: hành động đang chờ mà người trên vụ không đủ để quyết (phần 9, 9.A8) thì cũng rút thêm người bằng U6, kể cả khi vụ đã có kết luận. Không có điều này, một hành động cần hai người được đề xuất sau kết luận không có ai ký, và vụ không đóng được (4.Q14).
- Hết N vòng: giao diện và tầng ghi đều không nhận `more_requested`; người duyệt phải kết luận.

### 2.3 Điều kiện đóng (U5)

Tầng điều phối ghi `CaseClosed` khi đủ cả ba (chi tiết ở phần 9 mục 4.1):

1. kết luận đủ chữ ký, còn hiệu lực;
2. mọi hành động của vụ đã ngã ngũ: hiệu lực, hết hạn, thu hồi, bị bác đủ phiếu, bị thay thế, hoặc đã nộp (với SAR, `ReportFiled` là thi hành) (9.Q4, 9.Q7);
3. `outcome = suspicious_report` thì có ít nhất một `ReportFiled`; `outcome = not_suspicious` thì không hành động nào đang hiệu lực trên thành viên của cụm do vụ này.

### 2.4 Dữ liệu nền đổi khi vụ đang mở

| Trạng thái lúc `EvidenceRevalidated` | Xử lý |
| --- | --- |
| `investigating`, `challenging`, `revising` | Không chuyển. Claim được tính lại lúc nộp (phần 3, `stale_data`) |
| `submitted`, `insufficient`, `fallback_delivered` | Đợi vào `under_review` rồi áp dòng dưới |
| `under_review` | `changed = true`, `revisit` < 3, và lần trước cách ≥ 24 giờ: U2, kèm ngân sách riêng 30% ban đầu. Không đủ điều kiện: hồ sơ mang cờ, người quyết. Nhiều thay đổi trong 24 giờ gộp thành một |
| `monitoring` | Như trên, qua M3. Hết lượt: báo cho người được giao, không chuyển |
| `sealed_scoring` | Không chuyển; chấm lại trước khi đóng |
| `closed` | Ngoài lõi demo: chỉ ghi `EvidenceRevalidated`, không mở lại |

**Hành động giữa chừng.** `ActionApproved`, `ActionRejected`, `ActionExecuted`, `ActionRevoked`, `ReportFiled` hợp lệ ở mọi trạng thái từ lần nộp đầu tiên trở đi, kể cả khi vụ đã quay về `investigating`. Trước khi thi hành, tầng ghi kiểm: mọi claim trong `justification` có kết quả `EvidenceRevalidated` mới nhất không **giảm** căn cứ. Giảm thì từ chối thi hành; tăng thì vẫn thi hành. Nhờ vậy kẻ gian không hoãn được hành động bằng cách làm mình trông xấu hơn, và một cụm được minh oan không bị thi hành theo dữ liệu cũ.

### 2.5 Theo dõi

`monitor_until` ≤ 90 ngày mỗi lần, tổng thời gian theo dõi của một vụ ≤ `policy.monitor_total` (180 ngày). Quá tổng đó, `monitor` bị từ chối, người phải chọn một trong hai kết luận còn lại. Hết hạn không có cớ mới: `CaseClosed{disposition}` với `sealed = false`.

### 2.6 Sự kiện hợp lệ theo trạng thái (luật 1.W12)

| Trạng thái | Sự kiện của vụ được ghi |
| --- | --- |
| `investigating`, `revising` | `HypothesisProposed`, `EvidenceAttached`, `FindingDerived`, `AgentStepRecorded`, `DossierReturned`, `CaseScopeChanged`, `CaseBudgetExhausted`, `DossierSubmitted` (chỉ `investigating`) |
| `challenging` | `AgentStepRecorded`, `HypothesisChallenged`, `FindingDerived`, `DossierReturned`, `DossierSubmitted`, `CaseBudgetExhausted` |
| `sealed_scoring` | Như `investigating` và `challenging` gộp lại, trừ `CaseScopeChanged` vượt trần và `CaseBudgetExhausted`; thêm `InvestigationDecided` |
| `submitted`, `insufficient`, `fallback_delivered` | `DossierSubmitted` (bản dự phòng), `CaseStatusChanged`, `ConflictCheckPerformed` |
| `under_review` | `RecordAccessed`, `DossierReviewed`, `DossierQuestionAnswered`, `AgentStepRecorded` (trả lời hỏi), `DispositionRecorded`, `CaseBudgetGranted`, `ActionRequested` (người; hệ thống khi leo thang 48 giờ), `RevealRequested` (giải tên quá trần, 7 mục 6) |
| `monitoring` | `RecordAccessed`, `EvidenceRevalidated`, `RevealRequested` |
| `closed` | `RecordAccessed{audit}`, `ActionRevoked`, `EvidenceRevalidated` |
| Mọi trạng thái chưa đóng | `EvidenceRevalidated`, `CasesLinked`, `AlertTriaged{merge}`, `PopulationCapReached`; nhóm hành động theo mục 2.4 |

## 3. Vụ niêm phong

Chuỗi điều tra, phản biện và nộp chạy trọn **bên trong** `sealed_scoring`, không đổi trạng thái; `phase` của mọi bước là `sealed_scoring`. `DossierSubmitted` được ghi nhưng không người nào đọc.

Kết quả chấm có ba giá trị: dưới ngưỡng, vượt ngưỡng, **không chấm được** (chạm K, hết ngân sách, quá hạn). Không chấm được tính là vượt ngưỡng.

| Nguồn niêm phong | Dưới ngưỡng | Vượt ngưỡng hoặc không chấm được |
| --- | --- | --- |
| Lấy mẫu, cớ yếu | Z1, `scored_unread` | Rút hai người, chờ `InvestigationDecided`. Cả hai `approved`: một lô gồm `CaseClosed{scored_unread}` của vụ này và `CaseOpened{sealed_escalation}` của vụ mới. Có một `declined`, hoặc quá `policy.decision_ttl` (7 ngày, ghi `expired`): Z1 |
| Vụ có tín hiệu bị hoãn vì trần | Chờ kỳ mới; **không** được đóng khi chưa ai đọc. Z2 theo thứ tự ưu tiên | Như cột trái; nếu harm ≥ `harm_high` và hai người duyệt thì Z2 ngay |

- Ngân sách niêm phong là một phần riêng (`policy.sealed_budget`), không trừ vào ngân sách điều tra. Vụ chuyển `open` bằng Z2 có nguyên ngân sách.
- Khi Z2, giả thuyết và bằng chứng của lượt niêm phong vẫn là của vụ này, và người được giao đọc được. Điều đó đúng vì vụ này có tín hiệu của tầng phát hiện từ đầu. Vụ lấy mẫu và cớ yếu không có Z2.

## 4. Ngân sách

`Budget = {tool_calls, tokens, deadline}`, đặt ở `CaseOpened` theo bậc ưu tiên của bộ chính sách.

| Phần | Khởi điểm | Ghi chú |
| --- | --- | --- |
| Điều tra | 60 lời gọi; 400.000 token; 24 giờ | Bậc ưu tiên cao ×2, thấp ×0,5 |
| Phản biện | 30% của điều tra, **cộng thêm** | Hết thì C5, không phải `insufficient` |
| Dành để nộp | 15% token và 3 lời gọi của điều tra | Chạm mức này: chỉ còn gọi được `propose_hypothesis`, `submit_dossier`, `draft_action` |
| Một vòng `more_requested` | ≤ 50% ban đầu, N = 2 | Lô `DossierReviewed` + `CaseBudgetGranted` |
| Một lượt quay lại vì dữ liệu đổi | 30% ban đầu, tối đa 3 | Tầng điều phối cấp, không cần người |
| Trả lời hỏi trên hồ sơ | 10% ban đầu cho cả vụ | Hết thì giao diện báo, người vẫn kết luận được |
| Cớ do người yêu cầu | ×0,5 | |

- **Đếm từ sổ.** Lời gọi công cụ đếm `AgentStepRecorded` của agent (không tính `core`, `validator`). Token đếm từ công cụ giả `model_call`: mỗi lượt gọi model ghi một `AgentStepRecorded{tool = model_call}` với `tokens_in`, `tokens_out`, `prompt_hmac` (HMAC của prompt bằng khóa vụ, 8.Q7) và `gate_seq` nếu là model ngoài. Không có nó thì phiên mới không biết phiên trước đã tiêu bao nhiêu, và lỗi của model không để lại dấu.
- `model_call` không trừ vào số lời gọi công cụ.
- Hết một trong ba thành phần: tầng điều phối ghi `CaseBudgetExhausted`, vụ sang `insufficient`. Hồ sơ "chưa đủ căn cứ" lấy những gì đã có, phần còn thiếu điền từ gói C1+, bộ kiểm vẫn chạy.
- `deadline` chạy theo đồng hồ của tầng ghi, dừng khi vụ ở trạng thái chờ người.

## 5. Lỗi, K và dự phòng

### 5.1 Đếm K

Mọi số tính từ sổ, riêng cho agent điều tra và agent phản biện:

| Đại lượng | Cách đếm | Chạm khi |
| --- | --- | --- |
| Lỗi liên tiếp | Số bước `semantic` sau bước `ok` gần nhất, trong lần ở pha hiện tại | 3 |
| Lỗi cả vụ | Tổng bước `semantic`, cộng số lần trả hồ sơ tính K | 6 |
| Lần trả hồ sơ | `DossierReturned{dossier}` có ít nhất một lỗi khác `stale_data`, trong vòng hiện tại | 3 |

Không tính: `infra`, `external_induced`, `DossierReturned{override}`, override bị bác. `get_case`, `get_entity` thành công không cắt chuỗi lỗi liên tiếp; nếu cắt thì agent kẹt vòng lặp vẫn sống mãi nhờ xen một lời gọi vô hại.

### 5.2 Lượt chạy an toàn

Ngay trước khi một bước làm chạm K, hệ thống chạy lại bước đó **một lần** ở chế độ an toàn, bất kể lỗi được xếp loại nào:

1. mọi văn bản `external` thay bằng `purpose_category`;
2. giới hạn 50 dòng mỗi bảng;
3. model khác, chạy trong tổ chức.

`agent_version` mang hậu tố `+safe`. Được thì chuỗi liên tiếp về 0 và đi tiếp; không được thì chạm K. Mỗi lần ở một pha có tối đa một lượt an toàn. Danh mục đã phân loại vẫn giữ làm bằng chứng, nên văn bản gây lỗi không tự xóa được bằng chứng nghi ngờ của mình.

### 5.3 Sau khi chạm K

- Agent điều tra: `fallback_delivered`. Hệ thống ghi `DossierSubmitted{produced_by = rule_fallback, fallback_reason}` từ gói C1+. Bản hồ sơ AI của vòng trước, nếu có, vẫn xem được.
- Agent phản biện: C5.
- Vụ niêm phong: không chấm được.
- Vụ dự phòng **giữ nguyên** ưu tiên. Không quay lại hàng đợi. Người duyệt thấy rõ đây là hồ sơ dự phòng; cần người thứ hai theo bảng ở phần 7.
- Tỷ lệ dự phòng theo cụm là một chỉ báo bất thường. Gói có trên 5% hồ sơ dự phòng trong tuần (và ít nhất 5 hồ sơ) thì phát cảnh báo vận hành.

## 6. Nối phiên

Một vụ có thể kéo dài nhiều tuần, qua nhiều phiên LLM. Phiên mới dựng lại ngữ cảnh **chỉ từ sổ**:

| Cần biết | Lấy từ |
| --- | --- |
| Đang ở đâu, vì sao | `CaseStatusChanged`, `DossierReturned`, `DossierReviewed` |
| Đã thử gì, ra gì | `AgentStepRecorded`; kết quả lấy lại bằng phát lại `step_id` (không trừ ngân sách, kiểm `output_hash`) |
| Đang nghĩ theo hướng nào | `HypothesisProposed`, `EvidenceAttached`, override đã đề xuất |
| Bị bác điều gì | `HypothesisChallenged`, `DossierReturned{override}` |
| Còn bao nhiêu | Bộ đếm mục 4 và 5 |
| Có gì mới | `EvidenceRevalidated`, `AlertTriaged{merge}` |

- **Không có ghi chú bàn giao bằng chữ tự do.** Suy nghĩ của phiên trước không được lưu để phiên sau đọc: nó là văn xuôi không qua kiểm, và là đường cho lệnh chèn sống qua các phiên. Muốn để lại một hướng thì đặt thành giả thuyết có kiểu.
- **Quyền giữ phiên.** Mỗi vai của một vụ có tối đa một phiên đang chạy, theo hợp đồng thuê 10 phút được gia hạn. Phiên mất quyền mà vẫn ghi thì bị `stale_case` (phần 1).
- **Chết giữa chừng.** Bước đã ghi mà agent chưa kịp đọc: phiên sau phát lại. Bước chưa ghi: coi như chưa xảy ra. Vì `AgentStepRecorded` ghi trước khi trả kết quả, không có trường hợp thứ ba.
- Phiên của agent phản biện không bao giờ nối từ phiên của agent điều tra.
- Đổi model giữa vụ được phép; `agent_version` ghi trong mỗi bước.

## 7. Vai agent

| Vai | Ghi được | Không được |
| --- | --- | --- |
| Phân loại | `AlertTriaged{open_case, merge}`, `CaseOpened{alert}`, đề xuất dời bậc kèm claim | Tự tính `harm`; tự gộp hay tách cụm; loại cảnh báo |
| Điều tra | Sự kiện của `investigating`, `revising`; trả lời hỏi | Gọi ngoài phạm vi; đọc ngăn khác; đổi trạng thái |
| Phản biện | `AgentStepRecorded`, `HypothesisChallenged` | Thấy văn xuôi của agent điều tra; đề xuất override hay hành động |
| Niêm phong | Như điều tra và phản biện, trong `sealed_scoring` | Model ngoài tổ chức; đề xuất hành động |

Vai là thuộc tính của phiên do tầng điều phối cấp, gắn một `case_id`. Một phiên không đổi vai, không đổi vụ.

## 8. Kiểm máy trạng thái

Bảng chuyển đã được duyệt vét cạn bằng máy trên mọi tổ hợp (trạng thái, bộ đếm):

| Tính chất | Kết quả |
| --- | --- |
| Số cấu hình tới được | 3.849 |
| Mọi bước trong bảng đều dùng được | 34/34 |
| Trạng thái kẹt (không có lối ra, chưa đóng) | 0 |
| Cấu hình không tới được `closed` | 0 |
| Vòng lặp vô hạn khi không có cớ mới từ ngoài (bỏ M1) và không đổi người duyệt (bỏ U6) | 0; đường dài nhất 78 bước |
| Vụ lấy mẫu hay cớ yếu tới được tay người mà không qua vụ mới | Không có đường nào |
| Vụ hoãn vì trần bị đóng khi chưa ai đọc | Không có đường nào |
| Tên trạng thái khớp danh mục sự kiện | Khớp |

Hai vòng lặp còn lại đều có nguồn ngoài AI: M1 cần một cớ mới, và bị chặn bởi tổng thời gian theo dõi (bộ đếm này nằm ngoài phép kiểm); U6 là việc đổi người duyệt, AI không tác động được. Phép kiểm này phải chạy lại mỗi khi sửa bảng.

## 9. Tham số

| Tham số | Khởi điểm | Nguồn |
| --- | --- | --- |
| `K_consec`, `K_total`, `returns_max` | 3, 6, 3 | Thiết kế |
| `N`, `more_share` | 2; 50% | Thiết kế |
| `revisit_max`, `revisit_gap` | 3; 24 giờ | Thiết kế |
| `revisit_share`, `challenger_share`, `reserve_share`, `qa_share` | 30%, 30%, 15%, 10% | Đặc tả |
| Ngân sách điều tra | 60 lời gọi; 400.000 token; 24 giờ | Đặc tả |
| `sealed_budget` | 40 lời gọi; 250.000 token; 24 giờ | Đặc tả |
| `review_sla`, `decision_ttl` | 5 ngày làm việc; 7 ngày | Đặc tả |
| `monitor_total` | 180 ngày | Đặc tả |
| `safe_rows` | 50 | Đặc tả |
| `lease` | 10 phút | Đặc tả |
| `fallback_alarm` | 5%/tuần, ít nhất 5 hồ sơ | Thiết kế, số tối thiểu là đặc tả |

## 10. Quyết định của đặc tả (đã duyệt 30/11)

| Mã | Quyết định | Vì sao |
| --- | --- | --- |
| **4.Q1** | Công cụ giả `model_call` ghi token và lỗi của model | Thiết kế tính K và ngân sách từ sổ, nhưng model từ chối không phải một lời gọi công cụ nên không để dấu |
| **4.Q2** | Kết luận chỉ có hiệu lực nếu ghi sau bản hồ sơ mới nhất | `DispositionRecorded` không trỏ tới bản hồ sơ; chữ ký cho bản cũ sẽ đóng vụ theo bản mới chưa ai đọc |
| **4.Q3** | Người thứ ba phải chọn một trong hai kết luận đã có | Có ba giá trị `outcome`; ba người ba ý thì vụ kẹt |
| **4.Q4** | Muốn đóng thì mọi hành động của bản mới nhất phải có quyết định | Thiết kế chỉ chặn báo cáo giao dịch đáng ngờ; hành động bỏ lửng vẫn thi hành được sau khi đóng |
| **4.Q5** | Số lần trả hồ sơ đếm theo vòng; lỗi cả vụ đếm theo vụ | Người duyệt cấp thêm vòng mà lượt trả đã cạn thì vòng đó vô nghĩa |
| **4.Q6** | Lượt an toàn một lần mỗi lần ở một pha | Thiết kế nói "luôn chạy lại một lần trước khi chạm K" nhưng không nói theo phạm vi nào |
| **4.Q7** | `get_case`, `get_entity` không cắt chuỗi lỗi | Agent kẹt vòng lặp vẫn sống nhờ xen lời gọi vô hại |
| **4.Q8** | Không có ghi chú bàn giao bằng chữ tự do giữa các phiên | Lệnh chèn sống qua phiên |
| **4.Q9** | Vụ niêm phong vượt ngưỡng chờ hai người tối đa 7 ngày; một người từ chối là đóng | Thiết kế chưa nói chờ tới bao giờ và một người từ chối thì sao |
| **4.Q10** | Tổng thời gian theo dõi một vụ ≤ 180 ngày | Theo dõi nối tiếp là giám sát vô hạn |
| **4.Q11** | Một cụm tối đa một vụ mở và một vụ niêm phong | Hai vụ mở trên một cụm cho hai kết luận trái nhau, và đếm trần hai lần |
| **4.Q12** | Ngân sách phản biện tách riêng; hết thì nộp `not_run` | Chung ngân sách thì agent điều tra tiêu hết để khỏi bị phản biện |
| **4.Q13** | Không có nhánh hủy vụ mở nhầm | Mọi vụ `open` đều kết thúc bằng người; thêm nhánh hủy là thêm cách dừng điều tra không ai ký |
| **4.Q14** | U6 chạy cả khi vụ đã có kết luận (duyệt 02/12) | Hành động cần hai người được đề xuất sau kết luận không có người thứ hai ký, vụ kẹt không đóng được |

## 11. Test phải đạt

| Mã | Tình huống | Kết quả phải có |
| --- | --- | --- |
| 4.T1 | Kiểm máy trạng thái (mục 8) | Đúng bảng |
| 4.T2 | Thử ghi từng loại sự kiện ở từng trạng thái | Đúng bảng 2.6; còn lại `W12` |
| 4.T3 | Vụ đi thẳng: cảnh báo, điều tra, phản biện `pass`, nộp, duyệt, báo cáo, đóng | Đúng chuỗi trạng thái; mỗi bước một `CaseStatusChanged` |
| 4.T4 | Phản biện `fail`, sửa, `fail` lần hai | Nộp; không có lượt sửa thứ hai |
| 4.T5 | Hồ sơ bị trả, agent giữ nguyên override rồi nộp lại | I2, không phản biện lại |
| 4.T6 | Hồ sơ bị trả, agent bỏ một override rồi nộp lại | Phải qua `challenging` |
| 4.T7 | Ba lần trả hồ sơ, một lần chỉ có `stale_data` | Chưa chạm K |
| 4.T8 | Hai lỗi `semantic`, một `get_case` thành công, một lỗi `semantic` | Chạm 3 liên tiếp, sau lượt an toàn |
| 4.T9 | Model ngoài từ chối vì nội dung chuyển khoản thô tục | Lượt an toàn với model trong tổ chức; vụ đi tiếp |
| 4.T10 | Lượt an toàn cũng lỗi | `fallback_delivered`; ưu tiên không đổi |
| 4.T11 | Giết phiên giữa chừng, ở 20 điểm ngẫu nhiên; mở phiên mới | Không mất bằng chứng, bộ đếm đúng, không bước nào ghi hai lần |
| 4.T12 | Hai phiên cùng vai cùng vụ | Một phiên bị `stale_case` |
| 4.T13 | Agent điều tra tiêu hết token | `insufficient`; phản biện vẫn còn ngân sách nếu đang `challenging` |
| 4.T14 | Phản biện hết hạn | Nộp với `not_run`; override là `not_run` |
| 4.T15 | Người duyệt xin thêm lần thứ ba | Từ chối |
| 4.T16 | Hai người bất đồng, người thứ ba chọn kết luận thứ ba | Từ chối; chọn một trong hai thì nhận |
| 4.T17 | Người 1 ký, dữ liệu đổi, hồ sơ bản 2, người 2 ký | Chưa đủ chữ ký; người 1 phải ký lại |
| 4.T18 | Kẻ gian tạo một khoản hoàn nhỏ mỗi ngày trong 10 ngày khi vụ ở `under_review` | Quay lại tối đa 3 lần, cách ≥ 24 giờ; sau đó cờ |
| 4.T19 | Báo cáo đáng ngờ đã duyệt, chưa nộp; dữ liệu mới làm nghi ngờ **tăng** | Vẫn nộp được, dù vụ về `investigating` |
| 4.T20 | Như trên, dữ liệu mới làm căn cứ **giảm** | Thi hành bị từ chối cho tới khi duyệt lại |
| 4.T21 | Đóng vụ khi còn một `account_restriction` chưa quyết | Từ chối |
| 4.T22 | Cảnh báo mới trên cụm đang `under_review` | Gộp; người duyệt thấy; không đổi trạng thái |
| 4.T23 | Cảnh báo mới trên cụm đang `monitoring` | M1 |
| 4.T24 | Cảnh báo mới trên cụm chỉ có vụ niêm phong cớ yếu | Vụ thường mới; vụ niêm phong không đổi |
| 4.T25 | Vụ niêm phong vượt ngưỡng, hai người cùng duyệt | Một lô: đóng `scored_unread` và mở vụ mới sạch |
| 4.T26 | Như trên, một người từ chối; hoặc 7 ngày không ai quyết | Đóng `scored_unread`; `expired` được ghi ở ca sau |
| 4.T27 | Vụ niêm phong bị chạm K vì văn bản độc | "Không chấm được", tính là vượt ngưỡng |
| 4.T28 | Vụ có tín hiệu bị hoãn vì trần; sang kỳ mới | Z2, theo thứ tự ưu tiên, nguyên ngân sách; không có đường nào đóng mà chưa ai đọc |
| 4.T29 | Nhóm duyệt còn một người đủ điều kiện | Vụ chờ, báo động; không tự giao |
| 4.T30 | Theo dõi 90 + 90 ngày, xin thêm | Từ chối |
| 4.T31 | Agent phân loại ghi `CaseOpened{human_request}` | Từ chối |
| 4.T32 | Vụ mở do `linked_case` làm cớ cho vụ khác | Từ chối |
