# Quy tắc làm việc chung

Áp dụng cho cả người (Cao, Long) và agent viết mã (Claude Code, Codex). Agent phải theo đúng những quy tắc này, kể cả khi lời nhắc không nhắc lại.

Đội: Phan Chí Cao (`cpgod36`, trưởng nhóm) và Võ Phùng Nhật Long (`nhlcngdz`). Ai làm phần nào: [docs/phan-cong.md](docs/phan-cong.md).

## 1. Review và merge

1. **Chỉ Cao (`cpgod36`) được review và merge vào `main`.** Cao tự merge PR của chính mình.
2. Long và agent của Long **không bao giờ** merge, approve hay bấm "Merge" PR nào, kể cả khi GitHub cho phép.
3. Không ai push thẳng lên `main`. Mọi thay đổi vào `main` đi qua PR.
4. Không force-push lên nhánh của người khác. Không xóa nhánh của người khác.
5. Agent không tự commit, push hay mở PR khi người dùng chưa bảo.
6. Agent không merge, với một ngoại lệ: agent của Cao được merge PR của chính Cao khi Cao đã cho phép, toàn bộ test đạt, `ruff check .` sạch, PR đủ bốn mục ở mục 8, và không còn chỗ đặc tả nào chờ Cao quyết. Agent của Long không merge, trong mọi trường hợp.

## 2. Chia việc

1. **Long không làm frontend.** Long và agent của Long không tạo hay sửa giao diện: React, HTML, CSS, TypeScript, thư mục `web/`, hay mã trong `mo-phong/`. Giao diện là việc của Cao.
2. Mỗi người chỉ sửa thư mục mình giữ, theo bảng ở [docs/phan-cong.md](docs/phan-cong.md). Cần sửa chỗ của người kia thì hỏi trước, hoặc ghi rõ lý do trong PR.
3. Long không sửa lõi `src/evidentia/`. Cần lõi thêm hay đổi gì thì báo Cao.
4. Bản thiết kế giao diện không vào kho. Không commit thư mục `mo-phong/`, liên kết tới bản thiết kế hay ảnh chụp màn thiết kế. Giao diện chỉ được tả bằng lời ở phần 12 của đặc tả. Tệp `.html`, `.css`, `.tsx`, `.jsx` và tệp ảnh chỉ được nằm trong `web/`. `tests/test_repo_rules.py` kiểm các điều này.
5. Bộ sinh nối với giao diện chỉ qua hợp đồng ở [docs/phan-cong.md](docs/phan-cong.md), mục L2 "Nối với giao diện". Bộ sinh không làm theo con số trên màn hình mẫu.

## 3. Đặc tả là nguồn sự thật

1. Đọc phần đặc tả liên quan trong `docs/dac-ta/` trước khi viết mã. Khi đặc tả và [docs/thiet-ke.md](docs/thiet-ke.md) nói khác nhau, thiết kế thắng, trừ mục ghi là "quyết định của đặc tả".
2. `docs/dac-ta/danh-muc-su-kien.yaml` là nguồn duy nhất của các loại sự kiện. Không chép tay danh sách sự kiện hay trường vào mã. Đọc từ YAML.
3. Chỗ đặc tả chưa nói rõ: không đoán im lặng. Chọn một cách, rồi ghi vào mục "Chỗ tự chọn" của PR.
4. Không sửa `docs/dac-ta/` hay `docs/thiet-ke.md` khi Cao chưa đồng ý. Thấy đặc tả sai thì nêu trong PR, kèm phép tính hoặc test chứng minh.
5. Số nào là tham số thì đọc từ bộ chính sách (`policy.ten_tham_so`), không viết cứng.

## 4. Tường ngăn giữa các phần

Đặc tả yêu cầu vài phần phải viết độc lập để lỗi của phần này không che lỗi của phần kia.

1. **Cài đặt thứ hai của vị từ (10.N1)** chỉ được dựa vào đặc tả và sự kiện thô. Người viết và agent của người viết **không đọc** mã công cụ, claim, bộ kiểm, vị từ, `FUNDED_BY` hay gộp cụm của lõi (`src/evidentia/`, trừ `ledger.py`, `catalog.py`, `canon.py` dùng để đọc sổ). Không import gì từ lõi ngoài ba tệp đó.
2. **Đáp án (10.S5)** nằm ở kho riêng. Mã lõi, agent điều tra, công cụ và gói không được đọc đáp án. Agent của Cao không mở kho đáp án.
3. **Tên gói và tên kịch bản** (`ponzi`, `K1`…`K14`, tên ca) không được xuất hiện trong `src/evidentia/` (10.N6). Lõi không import bộ sinh.
4. Bộ sinh ghi vào sổ qua đúng tầng ghi (`Ledger.append`), không chèn thẳng vào SQLite (10.S4).

## 5. Mã

1. Python 3.12, quản lý bằng uv. Tên biến và hàm bằng tiếng Anh. Tài liệu, commit và PR bằng tiếng Việt.
2. Tiền là số nguyên (đơn vị nhỏ nhất). Tỷ lệ dùng `Fraction`. Không dùng `float` cho tiền hay cho thứ đi vào hash.
3. Tất định: cùng đầu vào, cùng seed thì ra đúng từng byte. Không dùng giờ máy, `random` không seed, hay thứ tự của `set` khi kết quả phụ thuộc thứ tự.
4. Không dùng: LangChain, LangGraph, dịch vụ agent đám mây, Neo4j, Kafka, cơ sở dữ liệu vector, Docker, LLM để sinh dữ liệu (lý do ở [docs/cong-cu-demo.md](docs/cong-cu-demo.md) mục 8).
5. Thêm thư viện bằng `uv add`, commit cả `uv.lock`, ghi lý do trong PR.
6. Dòng tối đa 120 ký tự. `ruff check .` phải sạch.

## 6. Test

1. Mỗi luật "**Phải**" hay "**không được**" trong đặc tả có ít nhất một test. Tên test mang số luật hoặc số test của đặc tả, ví dụ `test_T18_...`, `test_S8_...`.
2. Mỗi test kiểm được một lỗi thật: cài lỗi vào mã thì test phải đỏ. Test luôn xanh dù mã sai là test hỏng.
3. Dùng Hypothesis cho luật có dạng "với mọi đầu vào".
4. Trước khi mở PR: `uv run pytest -o addopts="" -q` đạt hết và `uv run ruff check .` sạch. Không tắt, bỏ qua hay xóa test của người khác để cho xanh.
5. Không báo "đã xong" hay "đã có test cho X" khi chưa chạy. Báo đúng số test đạt và trượt.

## 7. Bảo mật và dữ liệu

1. Khóa API chỉ ở `.env`. Không commit, không in ra, không dán vào chat, không ghi vào log hay test. Agent không đọc nội dung `.env`.
2. Gemini bản miễn phí chỉ nhận **dữ liệu tổng hợp**. Trường `purpose_text` (nội dung chuyển khoản) không bao giờ gửi cho Gemini. Việc chỉ được chạy trong tổ chức thì chạy trên Ollama; Ollama tắt thì báo lỗi, không gọi Gemini thay.
3. Không đưa tên thành viên, email hay số điện thoại vào yêu cầu gửi ra dịch vụ ngoài.
4. Ollama chỉ nghe ở `127.0.0.1`. Không mở ra mạng chung.
5. Không tải hay chạy mã từ nguồn không rõ.

## 8. Nhánh, commit, PR

1. Mỗi việc một nhánh từ `main`, đặt tên `<nguoi>/<viec>`, ví dụ `long/bo-sinh-nen`, `cao/phan-3-cong-cu`.
2. Commit nhỏ, tiêu đề tiếng Việt ngắn nói việc gì. Agent ghi thêm dòng `Co-Authored-By` của mình.
3. PR vào `main`, mời `cpgod36` review. Nội dung PR gồm:
   - **Làm gì**: phần, luật, test của đặc tả được phủ.
   - **Kiểm thế nào**: số test đạt, lệnh đã chạy.
   - **Chỗ tự chọn**: chỗ đặc tả chưa rõ và cách đã chọn.
   - **Giới hạn**: điều chưa làm hoặc đã biết là còn hở.
4. PR giữ nhỏ, một việc. PR lớn thì tách.
5. Cao yêu cầu sửa thì sửa trên cùng nhánh rồi push. Không tự đóng PR rồi mở PR mới.
