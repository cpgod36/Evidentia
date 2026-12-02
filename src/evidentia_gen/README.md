# Nền bộ sinh thế giới tổng hợp

Đây là bước nền L2, theo `docs/phan-cong.md` và phần 10 của đặc tả. Chỉ dùng giao diện của
`ledger.py`, `catalog.py`, `canon.py`; không dùng mã điều tra hay phép chiếu của lõi.

## Có trong bước này

- `SeededIds(seed)`: seed là số nguyên không âm. HMAC-SHA256 trên tọa độ có kiểu, có phân miền;
  mã và tên công khai chỉ có tiền tố `id:` và digest, không chứa tọa độ hay tên ca.
- `SimulatedClock(start)`: chuỗi UTC có micro giây hoặc số nguyên micro giây từ epoch;
  chỉ tiến, không đọc giờ máy và không nhận float/bool.
- `EventSchedule(clock)`: xếp thao tác theo thời điểm rồi khóa ổn định. `advance(until)` ghi từng
  thao tác ở thời điểm của chính nó, không dùng thời điểm cuối của lần tua. Thao tác lỗi được giữ lại
  để thử lại; callback phải nguyên tử như các thao tác ghi bên dưới.
- `WorldWriter`: kiểm `family: world` bằng danh mục YAML mà sổ đã nạp, rồi gọi `Ledger.append`.
  Chỉ nhận sổ `synthetic`. Kiểu dữ liệu, trường và quyền người ghi vẫn do tầng ghi của lõi kiểm.
- `Operations`: tạo chủ thể, điểm mở, tài khoản, KYC, thiết bị, phiên; nạp từ ngoài và chuyển tiền.
  Chuyển tiền mặt dùng cùng thao tác chuyển với `rail="cash"`; người trả hộ dùng tài khoản trả thực tế
  làm nguồn. Ca hợp pháp và gian lận sẽ cùng dùng các thao tác này, không có cờ loại ca.

Mọi số tiền trong bước này dùng một đồng tiền theo `SourcePolicy`, cũng là đồng tiền cơ sở.
`amount_base = amount`; chưa có quy đổi ngoại tệ. Nạp từ ngoài có bút toán nợ tài khoản đối ứng
`internal` và bút toán có tài khoản khách. Tài khoản đối ứng được âm; tài khoản khách không được
chi quá số dư. Tài khoản `internal` phải đứng tên chủ thể của tổ chức theo đặc tả.

Một lần nạp/chuyển ghi sự kiện khởi đầu, hoàn tất và hai bút toán trong cùng một lô. Trạng thái nguồn
chỉ cập nhật sau khi lô được chấp nhận. Dùng lại khóa thao tác với cùng tham số trả kết quả cũ,
không chi lần hai; đổi tham số trên cùng khóa là lỗi. Các khóa thao tác là nội bộ và không ra giao diện.

## Thao tác cho dữ liệu thay đổi

Đây là các thành phần chuẩn bị cho K9, chưa phải bộ cài lỗi K9 tự động:

- `ops.refund(key, transfer, amount=None, reason_code=...)`: hoàn một phần hoặc toàn bộ phần còn lại
  của giao dịch đã phát hoàn tất. Ghi giao dịch đảo, hai bút toán và `TransferReversed` trong cùng lô
  5 sự kiện. Tổng các lần hoàn không vượt gốc, không chi quá tiền hiện còn ở ví nhận; gọi lại cùng
  khóa không hoàn hai lần, kể cả khi `amount=None`. Hoàn khoản nạp ngoài trả về đúng đối tác ngoài
  trong sự kiện, với bút toán đối ứng qua tài khoản `internal`. Chưa hỗ trợ hoàn một giao dịch đảo.
- `ops.transfer(..., complete=False)` hoặc `ops.deposit(..., complete=False)`: ghi khởi đầu và hai
  bút toán đúng lúc nguồn hạch toán, giữ thứ tự `posting_seq` và số dư ngay cả khi có giao dịch khác.
  Sau đó lịch gọi `ops.complete(transfer)` tại thời điểm giao nhận muộn. `occurred_at` và `completed_at`
  giữ thời điểm thật ở nguồn, `recorded_at` lấy thời điểm giao nhận. Phát hoàn tất không ghi lại bút toán.
  Đây là mô phỏng sự kiện hoàn tất đến muộn, không tự tạo lỗ `posting_seq` hay trì hoãn toàn bộ lô tiền.
- `writer.append(events, occurred_at=...)`: lớp ghi nguồn có thể cung cấp thời điểm xảy ra khác thời
  điểm nhận; thời gian vẫn được tầng ghi kiểm. Không tua ngược đồng hồ để giả lập dữ liệu đến muộn.
- `writer.correct(event_ref, full_payload, reason_code=..., occurred_at=...)`: ghi sự kiện `Corrected`
  với **toàn bộ** payload đúng. Tham chiếu một bản đính chính cũ vẫn được đưa về bản gốc. Mặc định giữ
  thời điểm xảy ra gốc; có thể sửa thời điểm bằng tham số. Không ghi đè sự kiện cũ. Helper giữ nguyên
  các trường payload thuộc khóa tự nhiên trong YAML và không nhận metadata đính chính do bên gọi tự điền.

`correct` là lớp ghi sự kiện thô, không sửa lại bộ nhớ số dư, lịch sử hoàn tiền hay khóa idempotency
trong `Operations`. Dùng nó cho thông tin mô tả không đổi bút toán. Đính chính tiền, tài khoản hoặc
chuỗi hạch toán khi nguồn vẫn đang chạy cần cơ chế đồng bộ riêng, chưa có trong bước này.
Từ PR #15, lõi chặn đổi khóa đơn theo 1.Q18; `DeviceBound` có khóa ghép vẫn được đổi một đầu.
Helper hiện giữ ràng buộc bảo thủ cho cả khóa ghép; Cao đã đồng ý có thể giữ giới hạn này.

`tests/gen/test_fault_operations.py` kiểm hoàn nhiều phần, hoàn khoản nạp ngoài, lỗi ghi không tiêu mất
hạn mức hoàn, hoàn tất đến muộn khi có giao dịch xen giữa, đọc tại offset trước khi nhận, đính chính
nhiều lần/cùng nguồn/đầy đủ payload, cùng tính bất biến theo lịch và byte SQLite/tệp khóa.

## Merchant và hồ sơ kinh doanh ở nguồn

`ops.merchant(key, account, mcc=...)` đăng ký một merchant với mã/tên HMAC. Helper yêu cầu tài khoản
`merchant_settlement` do tổ chức đã tạo ở nguồn đứng tên. Shop nhận tiền khách và chi cho nhà cung cấp
bằng `ops.transfer` chung; không có số dư hay cách hạch toán riêng dành cho shop.

`ops.business_profile(key, party, activity_kind=..., sales_channel=..., ...)` ghi hồ sơ tự khai,
trả `event_ref` nội bộ. `ops.verify_business_profile(key, profile_ref, method=..., verifier_key=...,
fields=[...], result=...)` ghi kết quả xác minh tham chiếu đúng hồ sơ gốc, với assertion do danh mục YAML
quy định. Nguồn chỉ xác minh các trường đã có trong hồ sơ; tập trường được phép xác minh, phương pháp
và kết quả hợp lệ vẫn do tầng ghi kiểm từ YAML. `verifier_key` được HMAC trước khi ghi.

Mỗi bước là một lần ghi nguyên tử, giữ tính ghi một lần khi thử lại, kể cả sau khi đồng hồ đã tiến.
Hồ sơ tự khai và kết quả xác minh là hai sự kiện riêng; helper không tự coi hồ sơ tự khai là đã xác minh.
Chưa dựng phân bố 300 shop, chưa nối chi tiêu nền vào shop, chưa phục hồi trạng thái nguồn sau khi
khởi động lại. Các thao tác này không quyết định phân loại hay kết luận điều tra.

## Cách dùng tối thiểu

```python
from evidentia.ledger import Identity, Ledger
from evidentia_gen import EventSchedule, Operations, SeededIds, SimulatedClock, SourcePolicy, WorldWriter

clock = SimulatedClock("2026-01-05T00:00:00.000000Z")
ledger = Ledger(":memory:", institution_id="inst:synthetic", ledger_kind="synthetic", clock=clock, seed=b"17")
ops = Operations(WorldWriter(ledger, Identity("system", "source", "source")), SeededIds(17),
                 SourcePolicy(currency="VND", fx_source="unit_vnd"))
point = ops.onboarding_point("point-0")
bank = ops.account("clearing", ops.party("bank", kind="organization"), point, kind="internal")
account = ops.account("customer-0", ops.party("customer-0"), point)
schedule = EventSchedule(clock)
schedule.schedule(clock.now_us() + 1_000_000, ops.ids.ref("schedule", 0),
                  lambda: ops.deposit("deposit-0", account, 100_000, clearing=bank, external_key="outside-0"))
schedule.advance(clock.now_us() + 2_000_000)
assert ops.balance(account) == 100_000
assert ledger.verify_chain()
ledger.db.close()
```

Sổ phải mới khi khởi tạo `Operations`. Dùng cùng seed cho mã, khóa sổ và cùng cấu hình nguồn khi
so tính tái lập. Trong lúc lịch chạy, để lịch điều khiển đồng hồ; không tự tua đồng hồ vượt sự kiện chờ.
Không trộn ghi tiền ngoài `Operations` với trạng thái số dư trong bộ nhớ của nó.

## Kiểm chứng và giới hạn

`tests/gen/test_foundation.py` dùng sổ thật và số dư tính tay; Hypothesis kiểm mọi dãy tiền và nhiều cách
chia lần tua. Test còn so byte của cả tệp SQLite và tệp khóa từ hai lịch tua khác nhau, kiểm giới hạn họ
sự kiện từ YAML, tính nguyên tử khi bị từ chối và tính ghi một lần khi gọi lại.

## Dân số và sinh hoạt nền

`background.py` bổ sung `BackgroundPopulation` và `load_background_policy()`. Chính sách khởi điểm
trong `background.yaml` có phiên bản: mặc định 10.000 khách, 8 tuần nền và tiếp tục sinh hoạt trong
24 tuần dành cho kịch bản. Đây là nền chung; chưa dựng các nhóm hụi/shop/quỹ của bảng `background`
trong `kich-ban.yaml`. Cao đã chốt ở issue #3: hụi/quỹ là số nhóm/dây, shop/startup là tổ chức;
thành viên rút từ 9.000 người và được tham gia nhiều nhóm. Tham số riêng đặt trong gói bộ sinh,
có phiên bản; số nào đã có trong `kich-ban.yaml` phải đọc từ đó, không sửa đặc tả.

Mỗi khách có ngày mở được xáo theo seed trước giai đoạn nền, chủ thể, tài khoản, KYC và thiết bị riêng.
Theo tuần, khách mở phiên, nạp từ một nguồn ngoài, chi cho một khách khác và có thể rút tiền mặt.
Thời điểm, người nhận, mức tiền và lựa chọn rút được suy từ HMAC; không dùng giờ máy hay random toàn cục.
Mức tiền, tỷ lệ, độ trễ, số điểm mở và số nguồn ngoài đều đọc từ chính sách, không viết cứng trong hàm.
Đây là phân bố nền do Long chọn ban đầu, chưa hiệu chỉnh theo dữ liệu thật hay bộ phát hiện.

```python
from evidentia_gen.background import BackgroundPopulation, load_background_policy

policy = load_background_policy()
clock = SimulatedClock(policy.setup_start)
ledger = Ledger(":memory:", institution_id="inst:synthetic", ledger_kind="synthetic", clock=clock, seed=b"31")
population = BackgroundPopulation(31, ledger, policy)
population.advance(policy.scenario_start)  # có đủ 8 tuần nền, dừng ở thời điểm 0 của kịch bản
population.advance(policy.scenario_start + 7 * 86400 * 1_000_000)  # sinh hoạt nền vẫn tiếp tục
ledger.db.close()
```

`residents` và `select_members(count, namespace)` là giao diện **nội bộ** cho bộ dựng ca. Chúng chọn
người từ dân số đã có, không tạo tài khoản chỉ mang giao dịch kịch bản. Không trả chúng qua API người xem.
`describe()` chỉ trả seed, quy mô, số tuần, giờ hiện tại và phiên bản, không trả thành viên, nhãn hay đáp án.
Lịch chỉ lập các thao tác của tuần khi đồng hồ đến tuần đó, tránh dựng toàn bộ hàng triệu callback từ đầu.

`tests/gen/test_background.py` kiểm ngày mở, KYC/thiết bị, mọi khách đều giao dịch trước và sau thời điểm 0,
cân bằng bút toán, không âm ví khách, không lộ namespace chọn ca, chia nhỏ `advance`, và byte tệp SQLite/khóa.

Lượt kiểm quy mô ngày 02/12/2026, seed 31, chính sách mặc định: 10.000 khách, 823.002 sự kiện ở cuối
8 tuần nền, 921.282 sự kiện sau thêm 1 tuần. Toàn bộ 10.000 khách có giao dịch ở cả hai giai đoạn;
chuỗi hash hợp lệ ở cả hai mốc, không phát sự kiện ngoài họ `world` và không thấy ví khách âm.
[Báo cáo quy mô và hash mã/chính sách](../../tests/gen/results/background-10000-seed31.json).
Lượt này dùng `Ledger(":memory:")`; lượt ghi tệp đã dừng vì I/O chậm. Chưa xác nhận hiệu năng ghi
tệp ở quy mô này. Bằng chứng so byte SQLite và tệp khóa là các test quy mô nhỏ, được ghi riêng.
Báo cáo này là bản chụp phần nền trong PR #13; không phải lượt chạy lại 10.000 khách với các thao tác mới.

Chưa có K1–K14, nhóm nền chuyên biệt, bộ cài lỗi, xuất đáp án, hồi phục trạng thái nguồn sau khởi động lại
hay điều khiển từ giao diện. Chưa công bố `build_world` hoặc `inject` dạng giả để tránh bị hiểu là đã thực hiện
hợp đồng đầy đủ. Các lớp nền ở đây chưa thay ba lối vào của hợp đồng PR #7; các bước sau mới nối chúng.
