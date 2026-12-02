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
| `src/evidentia_gen/`, `tests/gen/` (bộ sinh) | Long |
| `src/evidentia_ref/`, `tests/ref/` (cài đặt thứ hai) | Long |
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
  3. Dân số nền: 10.000 khách, 8 tuần nền.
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

- Bốn model giả cho nghiệm thu lớp A: luôn im, ngẫu nhiên đúng lược đồ, đối kháng, ghi lại.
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
| — | Review và merge mọi PR | AGENTS.md mục 1 |

## Tiến độ

| Phần | Người | Tình trạng |
| --- | --- | --- |
| 1. Sổ sự kiện, ngăn điều tra | Cao | Xong, đã ở `main` |
| 2. Đồ thị, `FUNDED_BY`, gộp cụm, cổng hụi | Cao | Xong, đã ở `main` |
| L1–L4 | Long | Chưa bắt đầu |
| 3–9, 12 | Cao | Chưa bắt đầu |
