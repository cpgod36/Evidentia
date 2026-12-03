# Evidentia

Kiến trúc dữ liệu cho điều tra tài chính, đặt AI ở trung tâm. Đội Urus, MoMo Tech Contest 2026.

AI tự phát hiện dấu hiệu trong sổ giao dịch, tự điều tra, rồi đưa ra hồ sơ có bằng chứng truy được tới từng sự kiện. Người duyệt đọc hồ sơ và quyết định. AI không tự kết luận ai có tội.

Ứng dụng đầu tiên trên kiến trúc này là **Evidentia Investigations**. Bản demo dùng một tổ chức tài chính giả lập với dữ liệu tổng hợp. Bản MVP nhắm bốn loại: Ponzi, cờ bạc, trốn thuế, tín dụng đen. Lõi demo làm trọn loại đầu tiên.

## Đọc gì trước

| Tệp | Nội dung |
| --- | --- |
| [docs/thiet-ke.md](docs/thiet-ke.md) | Thiết kế kiến trúc. Khi có mâu thuẫn, bản này thắng |
| [docs/dac-ta/00-muc-luc.md](docs/dac-ta/00-muc-luc.md) | Đặc tả lõi demo, 12 phần, có số luật và số test |
| [docs/cong-cu-demo.md](docs/cong-cu-demo.md) | Công cụ đã chọn và lý do |
| [docs/phan-cong.md](docs/phan-cong.md) | Ai làm phần nào, thứ tự, tiến độ |
| [SETUP.md](SETUP.md) | Cài máy và chạy test |
| [AGENTS.md](AGENTS.md) | Quy tắc làm việc chung, cho người và cho agent viết mã |

## Cấu trúc

```
src/evidentia/          lõi: sổ sự kiện, ngăn điều tra, đồ thị, FUNDED_BY, gộp cụm
tests/                  test của lõi (pytest, Hypothesis)
docs/dac-ta/            đặc tả; danh-muc-su-kien.yaml là nguồn duy nhất của 64 loại sự kiện
docs/                   thiết kế, đề bài, công cụ, phân công
```

Các thư mục mới (bộ sinh thế giới giả lập, cài đặt thứ hai của vị từ, giao diện) được tạo theo [phân công](docs/phan-cong.md).

## Chạy nhanh

```bash
uv sync
uv run pytest -o addopts="" -q
uv run ruff check .
```

Chi tiết ở [SETUP.md](SETUP.md).

## Nền tảng kho đáp án (L3 bước đầu)

- **API (`src/evidentia_gen/answers.py`)**:
  - `AnswerCase`, `AnswerManifest`: mô tả danh sách ca giả lập có phiên bản (`manifest_version`, `seed`, `seed_use` là `"tuning"` hoặc `"report"`, `generator_version`, `cases`, `metadata`); chuẩn hóa byte JSON tất định qua `evidentia.canon.canonical` và từ chối `float`.
  - `seal_answers(manifest, output_dir, *, protected_roots=(), seed_registry=None) -> SealedAnswerRef`: kiểm tra `output_dir` sau khi phân giải đường dẫn và symlink phải nằm ngoài kho mã được bảo vệ, ghi độc quyền không ghi đè `answers.json` và `answers.sha256`, chỉ trả đường dẫn và mã SHA-256 cho bên gọi riêng tư. Tham số `seed_registry` là tùy chọn (opt-in): caller cũ không truyền vẫn chạy bình thường; khi truyền vào, `seal_answers` gọi `seed_registry.reserve(manifest.seed, manifest.seed_use)` trước khi tạo hoặc ghi tệp đáp án.
  - `verify_sealed_answers(manifest_path, expected_sha256, *, seal_path=None) -> AnswerManifest`: đối chiếu SHA-256 đã chốt trước khi chạy, từ chối tệp bị sửa, sai định dạng chuẩn hoặc chứa `float`.
- **Seed registry (`src/evidentia_gen/seed_registry.py`)**:
  - `SeedRegistry(registry_path, *, protected_roots=())`: sổ đăng ký JSON có phiên bản (`registry_version = 1`), khóa vĩnh viễn mỗi seed nguyên không âm với `"tuning"` hoặc `"report"` trong phạm vi **một tệp registry dùng chung cho mỗi thí nghiệm**.
  - Gán lặp lại cùng vai trò là bất biến (giữ nguyên nội dung tệp); gán sang vai trò đối lập bị từ chối (`SeedConflictError`) và không làm đổi tệp. Từ chối `bool`, `float`, số âm, `seed_use` không hợp lệ và trạng thái JSON hỏng (`SeedRegistryCorruptError`).
  - Bảo vệ đường dẫn ngoài kho mã qua `validate_output_dir`, từ chối symlink tệp/khóa, tuần tự hóa các lượt ghi đồng thời bằng khóa độc quyền (`RegistryLockError`, bận thì fail-closed) và thay thế một tệp nguyên tử (`os.replace`).
- **Tích hợp xuất đáp án K1 (`src/evidentia_gen/k1_answers.py` & `tests/gen/measure_k1_answers.py`)**:
  - `build_k1_manifest(source, *, seed_use, profile="custom", generator_version=None) -> AnswerManifest` và `export_k1_answers(source, output_dir, *, seed_use, seed_registry, profile="custom", generator_version=None, protected_roots=()) -> SealedAnswerRef`: đọc trực tiếp chủ quỹ/nhóm góp đã thực chạy của `K1Source` và các sự kiện `TransferInitiated` thật trên sổ (`event["id"]`, không dùng mã dự đoán từ `SeededIds` làm ID sự kiện quan sát), kèm nguồn gốc (`generator_version`, `ledger_head`, `profile`, `world_dimensions`).
  - Bắt buộc truyền `seed_registry` và `seed_use`; sử dụng `seal_answers` để niêm phong ra thư mục ngoài kho mã, không ghi đè, không thêm hook đọc đáp án ở lõi hay giao diện, và không gọi thuật toán phát hiện/đánh giá.
  - CLI `tests/gen/measure_k1_answers.py` (mặc định `profile="demo"` 1.000 khách / 8+12 tuần, `seed=31`, `seed_use="tuning"`; bắt buộc truyền `--output` và `--registry` ngoài kho mã): dựng nền + `K1Source`, kiểm bất biến chuỗi và bút toán, niêm phong ra ngoài, kiểm lại chữ ký SHA-256, chỉ in tóm tắt phi đáp án/đường dẫn/hash (không in danh sách thành viên hay nhãn ra `stdout`, không tự chạy bộ phát hiện).
- **Quyết định**: tái sử dụng `canonical`/`sha256_hex` từ `src/evidentia/canon.py`; không thêm đường đọc hay hook import nào vào lõi `src/evidentia/`.
- **Giới hạn**:
  - Hiện mới nối xuất đáp án cho `K1Source` (chưa bao phủ K2–K14, chưa phải toàn bộ L3, chưa phải kết quả nghiệm thu đầy đủ cho K1 hay đánh giá hộp đen/model).
  - Trên cỡ `demo` (12 tuần kịch bản), `collapse_period` (16) của K1 nằm ngoài chân trời nên phạm vi xuất ghi nhận đúng số kỳ đã quan sát (`collapsed=false`); số liệu nghiệm thu chuẩn vẫn theo cỡ `full` (10.S10).
  - Mã hash niêm phong phải được chốt độc lập **trước** khi chạy phân loại hay thử nghiệm agent; phần tích hợp này chưa tự thiết lập kho đáp án riêng tư hay quyền truy cập mức hệ điều hành (ACL).
  - Phải dùng **một tệp registry chung cho mỗi thí nghiệm**; không có cơ chế bảo đảm toàn cục giữa nhiều tệp registry riêng lẻ.
  - Nếu tiến trình ghi sập đột ngột giữa chừng (crash/SIGKILL), tệp `.lock` cũ có thể còn sót lại (stale lock) và chặn các lượt ghi sau cho tới khi người vận hành kiểm tra và xóa thủ công.
  - Nếu `seal_answers(..., seed_registry=...)` gọi `reserve` thành công nhưng bước ghi `answers.json`/`answers.sha256` sau đó thất bại, phần giữ chỗ seed trong registry vẫn có thể còn lại.
  - Kiểm tra đường dẫn/symlink ở tầng ứng dụng không thay thế hay bảo đảm cô lập quyền ở mức hệ điều hành. Caller vẫn phải chốt và giữ hash độc lập trước lượt thử, đồng thời khai mọi checkout cần bảo vệ trong `protected_roots`.

## Đội

- Phan Chí Cao ([@cpgod36](https://github.com/cpgod36)): trưởng nhóm, lõi, giao diện, review và merge.
- Võ Phùng Nhật Long ([@nhlcngdz](https://github.com/nhlcngdz)): thế giới giả lập, cài đặt thứ hai của vị từ, model chạy trong máy.

Kho mã riêng tư.
