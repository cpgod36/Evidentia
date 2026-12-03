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
Thao tác merchant riêng không tự chọn số shop; chế độ nền ghép phía dưới đọc cơ cấu từ đặc tả và
nối chi tiêu vào shop. Chưa phục hồi trạng thái nguồn sau khởi động lại. Các thao tác này không
quyết định phân loại hay kết luận điều tra.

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
24 tuần dành cho kịch bản. Chế độ cơ cấu bên dưới ghép cá nhân, shop và startup; chưa dựng dòng tiền
của các dây hụi/nhóm/quỹ trong bảng `background` của `kich-ban.yaml`. Cao đã xác nhận cách hiểu số nhóm
và cho phép đặt tham số riêng có phiên bản
ở [issue #3](https://github.com/cpgod36/evidentia/issues/3#issuecomment-7338750987).

Mỗi khách có ngày mở được xáo theo seed trước giai đoạn nền, chủ thể, tài khoản, KYC và thiết bị riêng.
Phiên đăng nhập đầu tiên được ghi ngay lúc mở tài khoản, dùng thiết bị và IP xáo theo seed của khách.
Từ phiên bản 2, chính sách thay 32 điểm số đồng đều bằng một điểm số, ba chi nhánh, bốn đại lý và bốn
nhân viên. Trọng số chọn điểm là số nguyên trong YAML, khác nhau giữa các điểm; trọng số không phải
chỉ tiêu số khách cố định. Đại lý và nhân viên có điểm cha đăng ký trước; kênh mở tài khoản cũng đọc
từ cấu hình. Đây là lựa chọn phân bố ban đầu, chưa được hiệu chỉnh theo kết quả phát hiện.
`Operations.onboarding_point(..., kind=..., parent=...)` và `account(..., channel=...)` dùng chung
cho nền và các ca; kiểu điểm và kênh hợp lệ vẫn do danh mục YAML của sổ kiểm.
Phiên bản 3 thêm các nhịp thu nhập 1, 2 và 4 tuần, chọn theo trọng số trong YAML; số tiền quy theo tuần
ổn định theo người. Mỗi kỳ nhận gộp thu nhập của chu kỳ. Ngày nhận trong tuần cũng ổn định theo người.
Mỗi tuần lập 2–4 khoản chi cho các khách khác nhau (giới hạn bởi dân số), cùng khả năng rút tiền mặt.
Ngân sách chi thay đổi theo tuần, có thể vượt thu nhập quy theo tuần để dùng tiền tích lũy; mỗi khoản
được chặn ở số dư hiện có. Tuần không nhận thu nhập vẫn có sinh hoạt từ tiền tích lũy và tiền nhận.
Khoản chi không đủ tiền có thể bị giảm hoặc không phát sinh; số tiền lần thử đầu được giữ khi ghi lỗi
rồi thử lại. Các tỷ lệ chỉ dùng số nguyên và Fraction. Chế độ không truyền cơ cấu vẫn là nền cá nhân
đơn giản để kiểm thử; muốn ghép đúng số khách và tổ chức thì dùng chế độ cơ cấu phiên bản 5 bên dưới.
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
Các test bổ sung kiểm phiên tại ngày mở trước giao dịch nền, điểm cha, kênh mở, lựa chọn theo trọng số
và tính ghi một lần khi thử lại. Seed 31 chỉ dùng kiểm thử/tinh chỉnh, không dùng làm seed báo cáo
giữ lại theo 10.S6.

Lượt kiểm quy mô ngày 02/12/2026, seed 31, chính sách mặc định: 10.000 khách, 823.002 sự kiện ở cuối
8 tuần nền, 921.282 sự kiện sau thêm 1 tuần. Toàn bộ 10.000 khách có giao dịch ở cả hai giai đoạn;
chuỗi hash hợp lệ ở cả hai mốc, không phát sự kiện ngoài họ `world` và không thấy ví khách âm.
[Báo cáo quy mô và hash mã/chính sách](../../tests/gen/results/background-10000-seed31.json).
Lượt này dùng `Ledger(":memory:")`; lượt ghi tệp đã dừng vì I/O chậm. Chưa xác nhận hiệu năng ghi
tệp ở quy mô này. Bằng chứng so byte SQLite và tệp khóa là các test quy mô nhỏ, được ghi riêng.
Báo cáo quy mô trên là bản chụp phiên bản 1 trong PR #13; chưa chạy lại 10.000 khách với phiên bản 3.

Chưa có K1–K14, dòng tiền hụi/quỹ, bộ cài lỗi, xuất đáp án, hồi phục trạng thái nguồn sau khởi động lại
hay điều khiển từ giao diện. Mốc nền có khôi phục giới hạn được mô tả ở mục checkpoint bên dưới. Chưa công bố `build_world` hoặc `inject` dạng giả để tránh bị hiểu là đã thực hiện
hợp đồng đầy đủ. Các lớp nền ở đây chưa thay ba lối vào của hợp đồng PR #7; các bước sau mới nối chúng.

### Lệch pha thu nhập (phiên bản 4)

Mỗi cá nhân có pha nhận thu nhập riêng suy từ seed trong chu kỳ 1/2/4 tuần. Không còn gom tất cả
người có chu kỳ bốn tuần vào cùng tuần nhận. Với pha khác không, lịch ghi kỳ thu nhập liền trước
giai đoạn nền, sau khi tài khoản đã mở, bằng thao tác nạp chung; nguồn có số dư để chi tới kỳ nhận sau.
Không tự cộng số dư hoặc bỏ qua tầng ghi. Giới hạn chu kỳ bảo đảm kỳ thu nhập này sau ngày mở.

Kiểm thử dùng seed tinh chỉnh 31 chứng minh nhóm chu kỳ bốn tuần có tiền vào trong cả bốn tuần,
kiểm nhịp từng người, ngày mở trước thu nhập, không âm, chia advance và byte tệp sổ/khóa.
Cao đã chốt số cá nhân là population trừ số tổ chức: 9.697 cá nhân, 300 shop, 3 startup ở cấu hình mặc định.

## Nền ghép cá nhân, shop và startup (phiên bản 5)

```python
from evidentia_gen.commerce import load_commerce_policy
from evidentia_gen.population import load_population_composition

policy = load_background_policy()
composition = load_population_composition("docs/dac-ta/kich-ban.yaml", population=policy.population)
clock = SimulatedClock(policy.setup_start)
ledger = Ledger(":memory:", institution_id="inst:synthetic", ledger_kind="synthetic", clock=clock, seed=b"31")
world = BackgroundPopulation(31, ledger, policy, composition=composition, commerce=load_commerce_policy())
world.advance(policy.scenario_start)
```

Số shop/startup đọc từ đặc tả, số cá nhân tính bằng phép trừ, không chép cứng phần bù. Cả 10.000 khách
có chủ thể, tài khoản, KYC, thiết bị và phiên lúc mở; điểm và ngày mở cùng được xáo theo seed. Tài khoản
clearing và chủ thể của tổ chức chính nằm ngoài số khách. Shop có `merchant_settlement` và merchant;
startup có tài khoản `current`. Cả hai có hồ sơ kinh doanh tự khai và sự kiện xác minh riêng theo YAML.

Chi của cá nhân chọn hỗn hợp bạn bè và shop, có shop ưa dùng ổn định để tạo khách quay lại. Shop và
startup có doanh thu từ đối tác ngoài, trả lương cho cá nhân sẵn có và chi nhà cung cấp ngoài. Mọi
khoản chi dùng cùng `Operations`; `pay_external` ghi đích ngoài thực tế, cùng hai bút toán qua clearing.
Nguồn không tự cộng số dư và không cho ví khách âm. Thử lại sau lỗi giữ số tiền đã tính.

`commerce.yaml` phiên bản 1 giữ các lựa chọn ban đầu: tỷ lệ chọn shop 3/5, quy mô tự khai 10–100 triệu,
doanh thu ngoài quy theo chu kỳ 4 tuần, trả nhà cung cấp 1/2 và lương 1/4 doanh thu đó. Thời điểm, nhân
viên nhận lương và đối tác chọn theo HMAC. Đây là phân bố tổng hợp, chưa hiệu chỉnh theo bộ phát hiện
hay dữ liệu thực; chu kỳ 4 tuần chưa thay cho lịch tháng dương lịch.

`residents` gồm toàn bộ khách; `layout` và các pool là nội bộ. `select_members` chỉ chọn cá nhân từ
toàn bộ pool, kể cả phần bổ sung; không thêm người theo kịch bản. `describe()` vẫn chỉ trả metadata
chung, không trả loại khách, thành viên hay đáp án. Chưa có Generator/K1–K14 hoặc dòng tiền hụi/quỹ.

`tests/gen/test_composed_world.py` kiểm số khách và loại tài khoản, merchant/hồ sơ, giao dịch trước và
trong kịch bản, mua lặp, lương, nhà cung cấp ngoài, số dư và thứ tự bút toán, thử lại khi onboarding lỗi,
Hypothesis cho chia advance và byte SQLite/khóa. Lượt đo quy mô được ghi riêng, không thay kiểm thử
nhỏ về tính giống byte và không phải bằng chứng chất lượng phát hiện.

Đo ngày 02/12/2026, seed 31 chỉ dùng tinh chỉnh: 9.697 cá nhân, 300 shop, 3 startup; 1.586.520 sự kiện
ở cuối 8 tuần nền và 1.776.915 sau thêm 1 tuần. Toàn bộ 10.000 khách có giao dịch và bút toán chi ở cả
hai giai đoạn; số dư/thứ tự bút toán khớp tính lại từ sự kiện, không âm ví khách, chuỗi hash hợp lệ ở
cả hai mốc. [Báo cáo cùng hash nguồn](../../tests/gen/results/composed-10000-seed31.json).

Lượt 8+1 tuần trên là bản chụp trong bộ nhớ trước đây; lượt 32 tuần ghi tệp được báo riêng bên dưới.
Chưa đo cụm lõi. Thời gian chạy có
kiểm thử khác chạy đồng thời, không dùng để so hiệu năng. Bằng chứng giống byte vẫn ở kiểm thử nhỏ.
Chạy lại bộ thu bằng `uv run python -m tests.gen.measure_composed_world --output luu-tru/world-v5-seed31`.
Thư mục đầu ra phải mới; có thể truyền `--seed` để kiểm tra seed tinh chỉnh khác. Bộ thu không gọi model,
không đọc thuật toán gom cụm và không thay đồng hồ giả lập bằng giờ máy.

### Đo theo tuần và đối chiếu tính tất định

Bộ thu tách giai đoạn mở tài khoản/thu nhập trước nền thành `setup` (tuần 0), sau đó đếm từng loại
sự kiện trong mỗi tuần mô phỏng nửa mở. Vì vậy tuần 1 không bị cộng thêm các sự kiện mở tài khoản.
Mỗi dòng báo cáo có khoảng thời gian, số tăng, tổng tích lũy và hash đầu sổ. Các loại không xuất hiện
trong tuần có số 0. Thời gian sinh và thời gian kiểm lại sổ được ghi riêng.

Hai tiến trình độc lập, đủ 10.000 khách, seed 31, một tuần đều có 257.545 sự kiện và cùng hash cuối
`1121e0a3049fd768bad3da758a6c0b14aada286ab78a7872c8d3ec46282ca828`.
Setup có 69.190 sự kiện; tuần 1 có 188.355, gồm 75.342 bút toán, 37.671 phiên, 37.671 hoàn tất,
31.325 khởi tạo chuyển khoản và 6.346 nhận tiền ngoài. Đây là sự kiện, không phải 188.355 giao dịch.
[Lượt A](../../tests/gen/results/composed-repeat-10000-seed31-a.json) và
[lượt B](../../tests/gen/results/composed-repeat-10000-seed31-b.json) giữ metadata/hash nguồn và kết quả từng mốc.
Đây là bằng chứng giống hash ở đủ quy mô, không khẳng định mọi byte tệp SQLite/khóa ở đủ quy mô giống nhau.

```console
uv run python -m tests.gen.measure_composed_world --weeks 1 --seed 31 --group-appends --output luu-tru/repeat-a
uv run python -m tests.gen.measure_composed_world --weeks 1 --seed 31 --group-appends --output luu-tru/repeat-b
uv run python -m tests.gen.measure_composed_world --weeks 32 --seed 31 --storage sqlite --group-appends --output luu-tru/world-32w
```

`--storage sqlite` ghi trực tiếp vào `world.db` và `world.db.keys`; đóng rồi mở lại để xác nhận hash đã lưu.
Giữ nguyên cấu hình SQLite của lõi, không đổi WAL hay synchronous. `--group-appends` dùng `Ledger.group()`
đã có ở main qua #42: mỗi append vẫn nguyên tử, giữ recorded_at riêng và được kiểm với các lần trước;
chỉ gom commit tới lúc nhóm kết thúc. Các mốc trong nhóm chưa bền trên đĩa, được đánh dấu trong báo cáo.
Kết quả hoàn tất chỉ được ghi sau khi nhóm commit, đóng và mở lại tệp khớp head. Kiểm thử nhỏ đối chiếu
hash giữa bộ nhớ/tệp, ghi từng lần/theo nhóm và sau mở lại. Không đổi mã lõi hoặc gộp các append thành lô khác.

`progress.json` được thay nguyên tử trong khi chạy; chỉ `report.json` có trạng thái `complete` là kết quả
hoàn tất. Bộ thu từ chối ghi đè thư mục cũ và phát hiện mã nguồn/bộ thu thay đổi giữa lượt đo. Không hỗ trợ
tiếp tục trạng thái nguồn sau khi tiến trình dừng; lượt lỗi được giữ riêng, không báo thành công.

### Kết quả đủ 32 tuần trên tệp SQLite

Ngày 02/12/2026, seed tinh chỉnh 31, đủ 10.000 khách: **6,149,290 sự kiện** trong 32 tuần,
tệp sổ **10,176,012,288 byte (10.176 GB)** sau khi đóng; tệp khóa
**32,768 byte**. Tổng thời gian thực **30.55 phút**
(1832.72s), trong đó sinh 1671.95s, kiểm lại
159.83s và commit nhóm 0.02s. Đầu lượt có bộ kiểm thử
khác chạy đồng thời; đây là thời gian thực đo, không phải phép so hiệu năng có cô lập.
Giữ cấu hình SQLite **DELETE/FULL**, dùng **Ledger.group()** từ main #42.

Chuỗi hash hợp lệ ở cuối tuần 8 và 32. Số dư và posting_seq khớp tính lại từ sự kiện, không ví khách âm;
toàn bộ 10.000 khách có giao dịch và bút toán chi trước lẫn trong giai đoạn kịch bản. Đóng rồi mở lại tệp
cho cùng head cuối. Prefix tuần 1 khớp cả hai lượt trong bộ nhớ đủ dân số; các mốc 8+1 tuần cũng khớp
bản đo lịch sử. Mã nguồn và bộ thu không thay đổi giữa lượt, giống từng byte với bản đã rebase.

[Báo cáo đủ từng loại, từng tuần, hash và cấu hình](../../tests/gen/results/composed-sqlite-32w-10000-seed31.json).
Tệp SQLite lớn được giữ ngoài kho mã, không nằm trong commit. Không dùng kết quả này để khẳng định
chất lượng phát hiện hay mức bảo đảm mất điện của cấu hình mặc định.

## Thao tác quỹ nhóm dùng chung

`GroupOperations` trong `groups.py` giữ nhiều quỹ trên các tài khoản đã tồn tại. `create` chọn người giữ
và danh sách người góp; không mở thêm khách. `contribute` và `pay` dùng `Operations.transfer`, ghi qua
`Ledger.append`; không có sự kiện riêng gắn nhãn loại nhóm. Người nhận có thể là thành viên hoặc người ngoài.
Caller chịu trách nhiệm mở phiên và tiến đồng hồ trước thao tác, như các thao tác nguồn chung khác.

Mỗi quỹ chỉ chi số đã nhận của chính nó, dù người giữ còn tiền riêng hoặc đang giữ quỹ khác. `available`
trả tiền chưa được dành cho các quỹ; bộ dựng nhóm phải dùng số này khi tính ngân sách sinh hoạt của người giữ.
Nếu caller chi trực tiếp vào phần đã dành cho quỹ, thao tác nhóm tiếp theo từ chối thay vì dùng tiền chéo quỹ.
Tiền dành cho quỹ vẫn là tiền đã chuyển trong sổ, không phải tiền mới. Trạng thái chỉ cập nhật sau ghi thành công.
Thử lại cùng khóa/đầu vào không cộng hoặc chi lần hai; cùng khóa với đầu vào khác bị từ chối.

Đây là thư viện thao tác, chưa tự dựng các dây hụi/quỹ/từ thiện hay lịch góp, bỏ thăm, trả phí và chia lãi.
Người giữ không đồng thời là người góp trong cùng quỹ; không hỗ trợ chi cho chính người giữ. Mỗi Operations
dùng một GroupOperations. Chưa tự khôi phục trạng thái sau khởi động lại hoặc sau refund/correction từ ngoài
lớp này. Trạng thái/thành viên quỹ là nội bộ, không trả qua API người xem và không phải kết luận hợp pháp.

`tests/gen/test_groups.py` kiểm bảo toàn tiền, nhiều quỹ chung người giữ, chi cho người ngoài, chặn chi chéo,
thử lại sau lỗi append, khóa xung đột, đầu vào sai và giống byte SQLite/khóa khi chạy lại cùng seed.

## Hai cỡ nền full và demo (10.S9)

`profiles.load_world_configuration(specification, profile="demo")` đọc ba chiều dân số/thời gian từ
`profiles` của `kich-ban.yaml`. `full` có 10.000 khách, 8 + 24 tuần; `demo` có 1.000 khách, 8 + 12 tuần.
Mỗi dòng nền của demo lấy `max(1, count_full * population_demo // population_full)`, dùng số nguyên.
Demo có 30 shop, 1 startup và 969 cá nhân; số cá nhân là phần còn lại. Các nhóm là 2/1/1/3/1 tương ứng
L1/L2/L5/L7/L8. Chỉ cấu hình số nhóm; dòng tiền của các nhóm này còn được làm riêng.

`load_profile_policy` kiểm ba chiều đang có trong `background.yaml` phải khớp full của đặc tả rồi mới
áp cỡ được chọn. Giữ ba trường cũ để tương thích caller cũ; không cho cấu hình mới âm thầm dùng hai bộ số
khác nhau. Cấu hình sai/thiếu và cỡ không hỗ trợ bị từ chối. Không sửa hoặc co phần `scenarios`.

```python
from evidentia_gen.profiles import build_background, load_profile_policy

spec = "docs/dac-ta/kich-ban.yaml"
policy = load_profile_policy(spec, "demo")
clock = SimulatedClock(policy.setup_start)
ledger = Ledger(":memory:", institution_id="inst:synthetic", ledger_kind="synthetic", clock=clock, seed=b"31")
world = build_background(31, ledger, specification=spec)  # mặc định demo và quỹ nhóm, tại setup_start
with ledger.group():
    world.advance(policy.scenario_start)  # đủ tám tuần nền
ledger.db.close()
```

Đây là lớp cấu hình và bộ dựng nền nội bộ, chưa phải Generator.build_world(scenario, data, seed, ledger).
Chưa dựng ca, inject hoặc đáp án; không công bố các lối đó dưới dạng giả. Khi có bộ dựng ca, build_world
sẽ chuyển profile xuống lớp này. T19/T20 còn chờ K1/K11. Số nghiệm thu và tinh chỉnh ngưỡng chỉ dùng full
(10.S10); demo dành cho trình diễn, không thay kết quả đánh giá full đã công bố.

T18 kiểm thực tế 1.000 khách qua đủ 20 tuần và hash chain; kiểm tỷ lệ với nhiều dân số bằng Hypothesis.
T21 dựng hai lần qua cùng bộ dựng profile ở quy mô nhỏ, so byte SQLite/khóa và head cho cả full/demo;
hai profile cho sổ khác nhau. Đây chưa phải hai lượt demo 1.000 khách so toàn bộ byte tệp.

## Nền kho đáp án và niêm phong trước khi chạy (L3)

`answers.py` cung cấp lược đồ đáp án có kiểu và cơ chế niêm phong SHA-256 trước khi chạy (10.S5, 10.S6),
chỉ dùng `evidentia.canon` (`canonical`, `sha256_hex`) và `evidentia.ledger` (`Ledger`), không import các phần
điều tra của lõi:

- `ExpectedTop(hypothesis_kind, id)`: khớp dạng `Verdict.top` trong `docs/dac-ta/danh-muc-su-kien.yaml`
  (`typology`, `look_alike`, `novel_legit`, `unclassified`, `no_match`).
- `AnswerCase`: gồm `case_id`, `scenario_id` (`K1`…`K14` theo `docs/dac-ta/kich-ban.yaml`),
  `expected_top`, `started_at` (số nguyên micro giây giả lập không âm, cùng đơn vị với đồng hồ sổ),
  `entity_ids` (ít nhất một mã thực thể thực của bộ sinh dạng `id:<64 ký tự hex thường>`, không bọc tiền tố
  `party:`/`acc:` hay bịa bí danh), `decisive_event_ids` và `details`. Không giữ trường `label` tự do hay
  phím tắt tương thích ngược.
- `AnswerManifest`: gồm `seed`, `seed_use` (`tuning` | `report`), `profile` (`full` | `demo`),
  `ledger_head_hash` (SHA-256 64 ký tự hex thường của đầu sổ), `generator_version`, `cases`,
  `manifest_version` và `metadata`. Cấm `float` ở mọi cấp.
- Ràng buộc với sổ thật khi niêm phong (thay đổi phá vỡ API nội bộ `seal_answers`):
  `seal_answers(manifest, output_dir, ledger, *, protected_roots=(), seed_registry=None)` bắt buộc nhận
  `ledger: Ledger` (fail-closed nếu thiếu hoặc sai kiểu). Hàm gọi `validate_manifest_ledger(manifest, ledger)` để
  đối chiếu `ledger.head()["hash"] == manifest.ledger_head_hash`, đồng thời quét `PartyRegistered` (`party_id`)
  và `AccountOpened` (`account_id`) tới đúng `ledger_offset` của đầu sổ đó để bảo đảm mọi `entity_ids` đều có
  thật trong sổ. Mọi lỗi lệch đầu sổ hoặc mã không thuộc sổ đều bị từ chối trước khi giữ chỗ seed hay tạo thư
  mục/tệp. `verify_sealed_answers(..., ledger=None)` cũng hỗ trợ truyền thêm `ledger` để đối chiếu lại nếu cần.
- Bảo vệ đường dẫn cho cả chạy từ mã nguồn lẫn cài từ wheel: `discover_code_root()` tìm gốc kho mã theo
  `pyproject.toml` (không fallback về vị trí cài đặt thư viện). `validate_output_dir` và `seal_answers`
  từ chối ghi vào trong gốc kho mã, và **từ chối an toàn (fail-closed)** với `ProtectedPathError` nếu
  không xác định được gốc kho mã và người gọi không truyền `protected_roots` là thư mục đang tồn tại.
- `seal_answers` ghi không ghi đè (`xb`), kiểm chứng hai bước qua `verify_sealed_answers`, và khi ghi
  `answers.sha256` gặp bất kỳ lỗi nào (kể cả `OSError` hay lỗi khác ngoài `FileExistsError`), chỉ xóa các
  tệp do chính lần gọi đó tạo ra, tuyệt đối không xóa tệp có sẵn.

`tests/gen/test_answers.py` kiểm các luật trên bằng sổ giả lập tổng hợp (không dùng đáp án thật), bao gồm
test dựng sổ `BackgroundPopulation` nhỏ rồi niêm phong ca lấy `party_id`/`account_id` từ chính sổ đó,
từ chối mã `id:<64 hex>` lạ hoặc không phải thực thể (`device_id`, `onboarding_point_id`) và đầu sổ lệch
trước khi tạo artifact, đồng bộ YAML đặc tả, đột biến tệp `.sha256`/khóa lạ, giả lập wheel và dọn tệp khi lỗi.

### Sổ đăng ký seed tách tinh chỉnh / báo cáo (`seed_registry.py`)

`SeedRegistry` quản lý một tệp JSON đơn có phiên bản (`seed_registry.json`, trường `registry_version` và
`seeds`) để tách biệt seed `tuning` và `report` theo 10.S6:

- Gắn cùng seed với cùng vai trò giữ nguyên tệp byte-đối-byte; gắn với vai trò ngược lại báo `SeedConflictError`
  và không sửa tệp.
- Encode tất định bằng `evidentia.canon.canonical`, ghi nguyên tử qua tệp tạm (`fsync` + `os.replace`) và khóa
  độc quyền bằng `O_CREAT | O_EXCL` (`RegistryLockError` khi bận hoặc còn khóa cũ); chặn khóa JSON trùng, `float`
  và khóa seed không chuẩn (`SeedRegistryCorruptError`).
- Kế thừa trực tiếp bộ kiểm tra gốc kho mã từ `answers.py`: chặn cả đường dẫn tệp lẫn thư mục cha/symlink
  trỏ vào gốc kho mã, và từ chối an toàn (`ProtectedPathError`) khi chạy ở môi trường kiểu wheel mà không có
  `protected_roots` hợp lệ.
- `seal_answers(manifest, output_dir, ledger, *, protected_roots=..., seed_registry=reg)` chạy
  `validate_output_dir` và `validate_manifest_ledger(manifest, ledger)` trước khi gọi
  `reg.reserve(manifest.seed, manifest.seed_use)` và trước khi tạo/ghi `answers.json`/`answers.sha256`.
  Vì vậy mã thực thể lạ hoặc lệch đầu sổ bị chặn trước khi giữ chỗ seed hay ghi tệp. Nếu `reserve` đạt mà
  bước ghi đĩa sau đó lỗi, bản giữ chỗ trong registry vẫn có thể còn lại.

`tests/gen/test_seed_registry.py` kiểm bằng sổ tổng hợp thật nhỏ và fixture khớp lược đồ kiểu của `answers.py`
(`id:<64 hex>` và `ledger.head()["hash"]`), bao gồm tính tất định theo thứ tự chèn, xung đột vai trò, tải lại
sau khởi động lại, trạng thái hỏng, khóa bận/đua đa luồng, fail-closed ở môi trường kiểu wheel và tích hợp
`seal_answers` (kể cả chặn mã lạ/lệch sổ trước khi giữ chỗ hoặc tạo tệp).

**Giới hạn và đề xuất cho bước nối tiếp (`#88`):** chưa nối vào bộ sinh thế giới (`build_world` / kịch bản)
hay tạo kho riêng `evidentia-dap-an`. Khi nối ở bước sau, bộ sinh cần dùng
`seal_answers(manifest, output_dir, ledger, *, protected_roots=..., seed_registry=...)`, truyền tường minh
`ledger` đã dựng cùng `protected_roots` khi chạy dưới dạng wheel, gắn đúng `profile`,
`ledger_head_hash = ledger.head()["hash"]`, `started_at` theo đồng hồ giả lập và `entity_ids` là mã
`id:<64 ký tự hex thường>` lấy trực tiếp từ `PartyRegistered.party_id` / `AccountOpened.account_id` của sổ đó.

## Lịch quỹ nhóm cùng đời sống nền

`FundBackground(world, load_fund_policy())` gắn vào nguồn ghép trước lần `advance` đầu tiên. Số quỹ đọc
từ `composition.groups`, theo khóa chính sách `L7_quy_nhom`; khi cơ cấu đã co cho demo thì số quỹ cũng co.
Không thêm khách và không bịa thiết bị chung. Mỗi nhóm chọn ổn định theo seed 3–6 người góp và một
người giữ từ pool cá nhân, cùng 1–3 tổ chức đã xác minh sẵn có trong nền (`world._businesses`, gồm shop
và startup có `BusinessProfileVerified` kết quả `match`). Các nhóm có thể trùng người; thành viên và
nhóm tổ chức nhận của mỗi quỹ cố định qua các tuần.

Tham số có phiên bản ở `funds.yaml` (phiên bản 2):
- **Quan hệ trước quỹ:** trước `start_week` (tuần 2), tối thiểu `prior_tie_numerator / prior_tie_denominator`
  (3/4, luôn ≥ 50% kể cả khi tính thêm người giữ) thành viên của mỗi quỹ thực hiện chuyển tiền qua lại thật
  (`prior_transfer_rounds: 2` lượt trong các tuần 0–1 của 8 tuần nền, mỗi chiều `prior_transfer_amount: 5000`
  đồng giới hạn ở tiền khả dụng) bằng `Operations.session` và `Operations.transfer`. Các lượt này đặt ngay
  sau `funding-time` của người gửi và trước giờ chi tiêu tuần nên mọi nhịp thu nhập quy chuẩn (1, 2 và 4 tuần,
  với kỳ lương trước nền cho pha > 0 và kỳ tuần 0 cho pha 0) đều đủ số dư thật và hoàn tất trước khi quỹ bắt đầu thu.
- **Thu và chi quỹ:** từ `start_week` (tuần 2), góp tối đa 10.000 vào ngày thứ 5, chi toàn bộ số dư quỹ vào
  ngày thứ 6 mỗi hai tuần (`pay_period_weeks: 2`), chia đều cho 1–3 tổ chức đã xác minh đã chọn của quỹ
  (100% ≥ 60% tới ≤ 3 tổ chức đã xác minh; không chi cho cá nhân ngoài nhóm hay hoàn quá số nạp).
  Khoản góp giới hạn bởi tiền khả dụng thực tế; hết tiền thì không góp, không tự nạp bù. Đây là lựa chọn
  khởi điểm cho quỹ chung mục đích, chưa hiệu chỉnh theo bộ phát hiện hoặc dữ liệu thực.

Tiền đang giữ được trừ khỏi ngân sách sinh hoạt qua `world.available_balance`. Khi tính khoản chi cá nhân
hoặc thương mại, nguồn dùng tiền chưa dành cho quỹ. Mỗi kỳ chi chỉ lấy tổng đã nhận của quỹ đó và chốt
phân bổ cho các tổ chức nhận trước khi ghi từng giao dịch. Số tiền đã chọn được giữ khi thử lại sau lỗi
ghi (cả chuyển tiền trước quỹ, góp quỹ và chi quỹ). Lịch dùng cùng `EventSchedule` và đồng hồ của nền;
chia `advance` không đổi sổ.

```python
from evidentia_gen.funds import FundBackground, load_fund_policy

# world là BackgroundPopulation ghép cơ cấu, còn ở setup_start.
funds = FundBackground(world, load_fund_policy())
with ledger.group():
    world.advance(world.policy.end)
```

`build_background` mặc định `include_funds=True`, opt-out bằng `False`; bộ đo giữ cờ `--include-funds`.
Không dựng hộ hụi/bỏ thăm/từ thiện và chưa kết luận rằng lõi nhận đúng hay không báo nhầm các nhóm này.
Chưa có phục hồi trạng thái sau khởi động lại ở mốc tùy ý ngoài `checkpoint.py`, hoặc restate sau đính
 chính/hoàn tiền từ ngoài lớp thao tác quỹ.

### Đo demo có quỹ nhóm

Bộ dựng `build_background(..., include_funds=True)` gắn quỹ trước khi tiến thời gian; cờ phải là boolean.
Số quỹ lấy từ cơ cấu đã co: demo 3, full 30 với đặc tả hiện tại. Không co số người của kịch bản.
CLI phép đo có thể tái lập đủ 20 tuần ra tệp mới:

```console
uv run python -m tests.gen.measure_composed_world --profile demo --include-funds --weeks 20 --seed 31 --storage sqlite --group-appends --output luu-tru/demo-funds
```

Các bản chụp dưới đây là **bản lịch sử thuộc `funds.yaml` phiên bản 1** (trước khi sửa sang chi 1–3 tổ chức
đã xác minh và chuyển tiền qua lại từ trước); số đo trên phiên bản 2 đang chờ chạy lại:
- [Báo cáo demo có quỹ (lịch sử v1)](../../tests/gen/results/demo-funds-1000-seed31.json) và
  [đối chiếu hoạt động quỹ (lịch sử v1)](../../tests/gen/results/demo-funds-activity-seed31.json).

## Lưu mốc nền và đo RAM khi mở lại

`checkpoint.save_checkpoint` chỉ hỗ trợ cuối giai đoạn nền đã commit, tại `scenario_start - 1`, cho nguồn
full/demo mặc định có/không quỹ. Không hỗ trợ kịch bản, hụi, callback tùy chỉnh hoặc mốc ngày bất kỳ.
Nó lưu trạng thái nguồn JSON có phiên bản (tài khoản, giao dịch, khóa thử lại, quỹ), không lưu khóa mã hóa
hoặc mã Python. Đường dẫn phải mới. Tệp chứa trạng thái tổng hợp nội bộ; giữ ngoài kho và ngoài API người xem.

`resume_background(database, checkpoint, expected_sha256=..., specification=...)` yêu cầu SHA từ manifest
tin cậy, cặp SQLite/khóa mặc định đã có, cùng mã nguồn/danh mục/chính sách và đúng head của mốc đã lưu.
Kiểm chuỗi hash và đối chiếu số dư/sequence với bút toán cuối trước khi trả nguồn. Lịch tương lai được dựng
lại từ seed/chính sách, không phát lại toàn bộ tám tuần hoặc deserialize closure/pickle. Caller đóng
`world.ops.writer.ledger.db` khi xong; không coi checksum là xác thực một manifest do người lạ cung cấp.

```console
uv run python -m tests.gen.measure_memory --output luu-tru/demo-memory
```

Bộ đo Windows dùng tiến trình mới cho mỗi pha: dựng demo đủ 20 tuần và lưu mốc 8 tuần; sau đó mở bản 8 tuần
và tiến 84 ngày tới hết 20 tuần. Mốc được sao chép cùng cặp SQLite/khóa khi writer duy nhất đã commit.
Pha mở lại kiểm hash cuối phải bằng pha dựng liên tục. Tệp report chỉ có complete khi cả hai pha đạt.
Thư mục kết quả phải mới; không commit tệp SQLite/khóa/checkpoint lớn.

Số RAM là peak working set và peak commit của riêng tiến trình theo
[GetProcessMemoryInfo](https://learn.microsoft.com/en-us/windows/win32/api/psapi/ns-psapi-process_memory_counters_ex).
Không dùng tracemalloc/cỡ tệp để suy RAM, không coi đây là đo Linux cgroup hoặc toàn bộ máy chủ 1 GB.
Chưa đo phần lõi phát hiện/API/giao diện.

Các bản chụp RAM dưới đây đều thuộc **bản lịch sử (`funds.yaml` v1)**; chưa chạy lại trên v2:
- [Báo cáo RAM trước rebase (lịch sử v1, có `historical: true`)](../../tests/gen/results/demo-memory-seed31.json)
- [Báo cáo RAM sau rebase (lịch sử v1)](../../tests/gen/results/demo-memory-rebased-seed31.json)

## Đo chung bộ sinh quỹ và CoreRun theo ngày

`tests/gen/measure_funds_core.py` đo riêng và gộp thời gian `perf_counter()` cho `world.advance(until)` và
`CoreRun.day(until)` qua API công khai của `evidentia.run_core` (`load_setup`, `install`, `CoreRun`),
không gọi model, không đọc đáp án riêng và không đọc mã nguồn lõi hay gói.

```console
uv run python -m tests.gen.measure_funds_core --profile demo --seed 31 --storage sqlite --output luu-tru/funds-core-demo
```

Số đo thực tế của `measure_funds_core.py` và `measure_memory.py` trên `funds.yaml` v2 hiện **chưa chạy**
(chờ coordinator thực thi và báo cáo); không suy đoán hay khẳng định đạt ngưỡng 2 giây của 12.T23.
