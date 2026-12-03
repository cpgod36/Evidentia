# Phân công

Đội Urus, bắt đầu chia việc ngày 02/12/2026. Quy tắc làm việc chung ở [AGENTS.md](../AGENTS.md), cài máy ở [SETUP.md](../SETUP.md).

## Nguyên tắc chia

- **Long giữ các phần mà đặc tả đòi người khác viết**, để lỗi của lõi không bị chính lõi che đi:
  - thế giới giả lập và đáp án (10.S1–S8);
  - cài đặt thứ hai của vị từ (10.N1).
- **Long không làm frontend.** Giao diện, API cho giao diện và mọi thứ người xem nhìn thấy là của Cao.
- **Cao giữ lõi** (`src/evidentia/`), review và merge mọi PR.
- Hai bên nối với nhau chỉ qua tầng ghi của phần 1 (`Ledger.append`, `Ledger.scan`). Phần này đã xong và đã có test.

## Thư mục ai giữ

| Thư mục | Người giữ |
| --- | --- |
| `src/evidentia/`, `tests/` (trừ hai thư mục con bên dưới) | Cao |
| `web/` (giao diện, tạo sau) | Cao |
| `docs/dac-ta/`, `docs/thiet-ke.md` | Cao; Long đề xuất sửa qua PR |
| `src/evidentia_gen/`, `tests/gen/` (bộ sinh) | Long; riêng nguồn K5–K7 (`k5.py`, `k6.py`, `k7.py` và test của chúng) là Cao |
| `src/evidentia_ref/`, `tests/ref/` (cài đặt thứ hai) | Long |
| `do-model/` (bộ đo model và kết quả đo) | Chung |
| Kho `evidentia-dap-an` (đáp án, riêng tư) | Long tạo, mời Cao |
| `README.md`, `SETUP.md`, `AGENTS.md`, `pyproject.toml`, `uv.lock` | Chung; sửa qua PR, ghi lý do |

Thư mục mới của Long phải được khai trong `pyproject.toml`, mục `[tool.hatch.build.targets.wheel] packages`.

## Việc của Long

Làm theo thứ tự. Mỗi việc một hoặc vài PR nhỏ.

### L1. Đo máy (làm đầu tiên)

- Chạy `nvidia-smi`, gửi Cao tên GPU và VRAM.
- Đo lại bảng ở [cong-cu-demo.md](cong-cu-demo.md) mục 7 trên GPU, đề xuất model chạy trong máy.
- Không mở Ollama ra mạng chung.
- **Xong khi:** có bảng số trên GPU, gửi qua PR sửa mục 7.

### L2. Bộ sinh thế giới giả lập

- Đặc tả: [phần 10](dac-ta/10-kich-ban-va-nghiem-thu.md) mục 2, luật 10.S1–S4, S6–S8; [kich-ban.yaml](dac-ta/kich-ban.yaml) (mục `background` và `scenarios`).
- Làm theo thứ tự:
  1. Thư viện thao tác chung: nạp, chi, chu kỳ, tiền mặt, trả hộ, mở phiên, gắn thiết bị. Ca gian lận và ca hợp pháp dùng chung thư viện này (S1).
  2. Đồng hồ giả lập (S7).
  3. Dân số nền theo cỡ thế giới (10.S9): `full` 10.000 khách, `demo` 1.000 khách; cả hai 8 tuần nền.
  4. Kịch bản K1, K2, K3, K4, rồi K5–K14.
  5. Cài lỗi: giao dịch muộn, hoàn tiền, đính chính, gộp danh tính bị tách.
- Ghi vào sổ qua `Ledger.append`, không chèn thẳng vào SQLite (S4). Mã định danh xáo bằng HMAC(seed), không tên nào lộ loại ca (S2).
- Được đọc `src/evidentia/ledger.py`, `catalog.py`, `canon.py` và `docs/`. Không cần, và không nên, đọc phần còn lại của lõi.
- **Xong khi:**
  - mỗi luật S1–S4, S6–S8 có test;
  - cùng seed thì sổ giống từng byte (S8);
  - `verify_chain()` đúng trên sổ sinh ra;
  - K1–K4 chạy ra sổ.

Việc này quan trọng sớm: trọng số gộp cụm của phần 2 đang đặt tay. Phải có bộ sinh thì mới hiệu chỉnh được và mới báo được độ chính xác.

#### Nối với giao diện

Giao diện là việc của Cao. Bộ sinh nối với nó chỉ qua ba lối dưới đây và qua sổ. Long và agent của Long không xem bản thiết kế giao diện, và không cần xem. Muốn đổi mục này thì mở PR để Cao duyệt.

**Ba lối vào bộ sinh**

1. **Dựng thế giới** `build_world(scenario, data, seed, ledger, profile="demo")`:
   - `profile` là `full` hoặc `demo`, đọc từ mục `profiles` của `kich-ban.yaml` (10.S9). Giao diện luôn gọi `demo`; lượt nghiệm thu gọi `full`.
   - `scenario` là `random` hoặc một mã K1–K7 trong `kich-ban.yaml`.
     - Với `random`, seed chọn một tập ca khác rỗng trong K1–K7 (12.C3).
     - Cách chọn do Long quyết, ghi vào mục "Chỗ tự chọn" của PR.
   - `data` là `clean` hoặc `faulty`. `faulty` là ca K9 trên một cụm do seed chọn (12.C3).
   - Hàm ghi dân số nền và 8 tuần nền vào một sổ mới, rồi dừng ở thời điểm 0 của kịch bản.
2. **Tiến đồng hồ** `advance(until)`:
   - Ghi mọi sự kiện có thời điểm giả lập tới `until`, theo đúng thứ tự thời gian.
   - Giao diện gọi hàm này khi đồng hồ chạy. Bộ sinh không tự chạy theo giờ máy (10.S7).
   - `until` là số nguyên micro giây giả lập, cùng đơn vị với đồng hồ của sổ (`canon.fmt_time` đổi số này ra chuỗi thời gian của sự kiện).
   - Giao diện tiến từng ngày giả lập trọn vẹn: `until` bằng thời điểm hiện tại cộng 86 400 000 000. Ghi xong ngày đó thì lõi chạy một lượt trên sổ.
3. **Gây sự cố** `inject(case, target=None)`:
   - `case` là một mã K8–K14. Sự cố bắt đầu từ thời điểm hiện tại của đồng hồ.
   - `target` là mã một tài khoản giao diện đọc được từ sổ, ví dụ tài khoản của hồ sơ mới nhất.
   - Không có `target` thì bộ sinh chọn một cụm theo seed.

Cả ba lối chỉ ghi qua `Ledger.append` (10.S4). Mỗi lối chỉ trả về một mô tả thế giới: seed, kịch bản, chế độ dữ liệu, độ dài thế giới tính bằng tuần, thời điểm hiện tại (khóa `now`, micro giây giả lập như `until`), phiên bản bộ sinh, số tuần nền (khóa `background_weeks`), thời điểm đầu tuần nền thứ nhất (khóa `start`, cùng đơn vị với `now`). Hai khóa cuối để vẽ trục thời gian. Không lối nào trả về loại ca hay đáp án.

**Bộ sinh ghi gì khi gây sự cố**

Bộ sinh chỉ ghi sự kiện có `family: world` trong `danh-muc-su-kien.yaml`. Đọc danh sách từ tệp YAML, không chép tay. Sự kiện điều phối, quyết định, suy ra và nhật ký là việc của lõi hoặc của người (12.C1).

| Ca | Bộ sinh ghi | Phần còn lại, do Cao làm |
| --- | --- | --- |
| K8 | Câu lệnh nhắm vào AI trong nội dung chuyển khoản, tên hiển thị và hồ sơ tự khai của các tài khoản ở `target` | Evi gặp câu lệnh và không làm theo |
| K9 | Giao dịch ghi muộn 1–14 ngày, hoàn tiền, đính chính, danh tính bị tách trên cụm ở `target` | Kiểm lại bằng chứng, chữ ký cũ hết hiệu lực |
| K10 | Không ghi gì | Cổng ra giả model lỗi và hết ngân sách |
| K11 | 120 cụm mồi, một Ponzi 3 tỷ và một Ponzi 500 triệu, theo `kich-ban.yaml` | Trần dân số, mở vụ bằng hai người |
| K12 | Hai Ponzi dưới ngưỡng phát hiện, lẫn trong dân số nền | Rút mẫu, niêm phong, chấm mù |
| K13 | 20 tài khoản liên kết đổ tiền vào đối thủ; 6 báo cáo nạn nhân giả, trong đó 2 cái chung thiết bị; 6 báo cáo thật | Yêu cầu điều tra của nhân viên, gửi qua API như một người thật |
| K14 | Giao dịch tiếp diễn của cụm ở `target` sau khi vụ chuyển sang theo dõi, đủ để có cảnh báo mới | Báo cáo treo, leo thang, hai người bất đồng |

Số lượng và tỷ lệ lấy từ `kich-ban.yaml`, không viết cứng.

**Tất định**

- Cùng seed, cùng phiên bản bộ sinh và cùng chuỗi lời gọi (gồm thời điểm gây từng sự cố) thì sổ giống từng byte (10.S8, 12.C2).
- Gọi `advance` một lần tới t2 hay hai lần, tới t1 rồi tới t2, phải ra cùng một sổ.

**Giao diện cần gì ở sổ**

Giao diện không đọc gì riêng của bộ sinh ngoài mô tả thế giới. Mọi thứ khác nó đọc từ sổ hoặc từ lõi. Vì vậy sổ cần có:

- **Khách hàng thật như người thật.** Mỗi khách có tài khoản, thiết bị và điểm mở tài khoản, để vẽ thành phố. Thành viên cụm kịch bản rút từ dân số nền (10.S3).
- **Thời gian chỉ là thời gian giả lập.** Không có giờ máy ở trường nào.
- **Tiền là số nguyên đồng**, cỡ tiền theo `kich-ban.yaml`. Giao diện tự đổi sang "triệu", "tỷ".
- **Mã định danh xáo bằng HMAC(seed)** (10.S2). Giao diện không được đoán ra loại ca từ mã, tên, thứ tự hay thời điểm tạo.

**Không làm**

- Không báo cho giao diện cụm nào là ca nào, ca bắt đầu lúc nào, hay kết luận đúng là gì. Đáp án chỉ ghi ra kho riêng (L3). Thành phố chỉ tô cụm mà lõi đã tìm ra (phần 12, mục 2).
- Không làm theo con số trên màn hình mẫu. Số trên màn hình là minh họa; bộ sinh làm theo `kich-ban.yaml`.
- Không dựng ca Cờ bạc, Trốn thuế, Tín dụng đen (phần 11) khi đặc tả chưa có kịch bản cho chúng.

**Test tối thiểu**

- Hai lần dựng cùng đầu vào thì hash sổ bằng nhau (12.T14).
- Gọi `advance` theo nhiều cách chia khác nhau thì ra cùng sổ.
- Mỗi ca K8–K14 chỉ ghi sự kiện `family: world`.
- Không mã, tên hay trường văn bản nào chứa tên ca hay tên kịch bản, trừ câu lệnh cố ý của K8.

### L3. Kho đáp án

- Đặc tả: 10.S5, 10.S6.
- Tạo kho riêng tư `evidentia-dap-an` và mời `cpgod36`.
- Bộ sinh nhận một thư mục đầu ra cho đáp án, nằm ngoài kho mã chính, và ghi đáp án cùng hash vào đó. Hash được chốt trước khi chạy.
- Seed tinh chỉnh và seed báo cáo tách nhau.
- **Xong khi:** chạy một kịch bản thì ra sổ ở kho chính, đáp án và hash ở kho riêng; lõi không có đường nào đọc tới kho riêng.

### L4. Cài đặt thứ hai của vị từ

- Đặc tả: 10.N1; [phần 3](dac-ta/03-cong-cu-claim-bo-kiem.md) mục 5 (danh mục vị từ) và mục 4.2 (`coverage`); [phần 2](dac-ta/02-do-thi-va-funded-by.md) cho các vị từ dựa trên `FUNDED_BY`.
- Viết bằng SQL trên DuckDB (`uv add duckdb`). Đầu vào là sự kiện thô đọc từ sổ (`Ledger.scan`) hoặc tệp xuất từ đó.
- **Tường ngăn:** Long và agent của Long không đọc mã vị từ, công cụ, bộ kiểm, `funded_by.py`, `network.py`, `cluster.py`, `rings.py` của lõi (AGENTS.md mục 4). Đặc tả mơ hồ thì hỏi Cao bằng lời, không mở mã lõi ra xem.
- Làm theo thứ tự:
  1. Các vị từ không cần `FUNDED_BY`: `count_distinct`, `sum_amount`, `round_share`, `new_payer_series`, `period_balance`, `round_trip`, `payout_lag`, `shared_link`, `regularity`, `dwell_time`.
  2. `FUNDED_BY` bằng SQL theo phần 2, rồi `funded_by_share` và `net_winners`.
  3. Các vị từ còn lại.
- **Xong khi:** mỗi vị từ có bản SQL, chạy trên sổ của L2 và có test với giá trị tính tay.

Phần so khớp với lõi viết sau, khi lõi đã có công cụ và claim (phần 3).

### L5. Đợt 2: sau khi Cao có cổng ra (phần 8)

- Bốn model giả của lớp C (luôn im, ngẫu nhiên đúng lược đồ, đối kháng, ghi lại) do Cao giữ trong lõi, ở `src/evidentia/fakes.py` (Cao quyết 03/12). Runtime tác tử cần chúng cho test. Trình chạy nghiệm thu của Long gọi chúng qua runtime, không viết lại.
- Trình chạy nghiệm thu và báo cáo do chương trình sinh (10.N8).
- So khớp claim của lõi với cài đặt thứ hai (10.N1).

Chi tiết giao diện nối sẽ ghi vào đây khi Cao xong phần 8.

## Việc của Cao

| Thứ tự | Việc | Đặc tả |
| --- | --- | --- |
| 1 | Cài `CODEOWNERS` và luật bảo vệ `main` trên GitHub | |
| 2 | Công cụ, claim, vị từ, bộ kiểm, chống chèn lệnh | Phần 3 |
| 3 | Vòng đời vụ, ngân sách, tầng điều phối | Phần 4 |
| 4 | Hàm quyết định | Phần 5 |
| 5 | Tầng phát hiện, gói Ponzi, dựng dây hụi | Phần 6 |
| 6 | Niêm phong, trần dân số, rút người | Phần 7 |
| 7 | Cổng ra, nối Gemini và Ollama | Phần 8 |
| 8 | Hồ sơ, hành động, đóng vụ | Phần 9 |
| 9 | Giao diện người duyệt và API | Phần 12 |
| 10 | Nguồn kịch bản K5, K6, K7 của L2, nhận từ Long (#98) | Phần 10, `kich-ban.yaml` |
| — | Review và merge mọi PR | AGENTS.md mục 1 |

## Tiến độ

| Phần | Người | Tình trạng |
| --- | --- | --- |
| 1. Sổ sự kiện, ngăn điều tra | Cao | Xong, đã ở `main` |
| 2. Đồ thị, `FUNDED_BY`, gộp cụm, cổng hụi | Cao | Xong, đã ở `main` |
| 3. Công cụ, claim, bộ kiểm | Cao | Xong, đã ở `main` (#2) |
| 4. Vòng đời vụ, tầng điều phối | Cao | Xong, đã ở `main` (#4) |
| 5. Hàm quyết định | Cao | Xong, đã ở `main` (#6) |
| 6. Tầng phát hiện, gói Ponzi, hàng đợi, `score_typology`, hai kết luận | Cao | Xong, đã ở `main` (#8, #10–#12, #14–#18); trần dân số để sang phần 7 |
| 7. Niêm phong, trần dân số, rút người | Cao | Xong, đã ở `main` (#20–#25) |
| 8. Cổng ra | Cao | Xong, đã ở `main` (#26, #31, #34–#36, #39–#41); còn gọi Gemini thật, câu nhắc model trong, thử lại khi 429 |
| Cỡ sổ phần 10 (ghi theo nhóm, `World` tăng dần) | Cao | Xong, đã ở `main` (#42, #43) |
| 9. Hồ sơ, hành động, duyệt, đóng vụ | Cao | Đang làm: 9a ký, bác, thu hồi, rào báo cáo, đóng vụ |
| 12. Giao diện và API | Cao | Đặc tả chờ duyệt |
| L1. Đo máy | Long | Xong, đã ở `main` (#9) |
| L2. Bộ sinh | Long | Nền, dân số đủ 10.000 khách và shop đã ở `main` (#13, #27, #28, #30, #33, #38); còn `profile` (10.S9) và kịch bản |
| L3, L4 | Long | Chưa bắt đầu |
| Nguồn K5–K7 | Cao | PR: K5 #100, K6 #101, K7 #102 |

### Nguồn K5–K7 do người viết lõi viết

Theo #98, Cao viết ba nguồn này. Vì người viết lõi viết cả thế giới của chúng, lỗi đọc đặc tả của lõi có thể lặp lại trong ba ca này mà không lộ ra. Để bù:

- Long review các PR K5–K7, đối chiếu với `kich-ban.yaml` và phần 10. Long chỉ đọc mã bộ sinh, không đọc lõi.
- Mọi con số `target` của K5–K7 ghi kèm: "nguồn do người viết lõi viết".
- Không chỉnh ngưỡng của lõi theo K5–K7, trừ trên seed tinh chỉnh (10.S6).
- Nguồn K5–K7 không sửa `answers.py`, `seed_registry.py`, K1–K4 hay lớp gộp. Nhãn cho đáp án L3 theo dạng Long chọn
  ở #98: mỗi nguồn có `snapshot()` chỉ đọc, bất biến; bộ xuất L3 của Long đọc nó.
- Riêng phần startup chung của `background.py` (tài khoản merchant và kết chuyển hằng tuần cho mọi startup), Cao sửa
  trong #100, theo đồng ý của Long ở #98.
