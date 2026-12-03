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
  - `seal_answers(manifest, output_dir, *, protected_roots=()) -> SealedAnswerRef`: kiểm tra `output_dir` sau khi phân giải đường dẫn và symlink phải nằm ngoài kho mã được bảo vệ, ghi độc quyền không ghi đè `answers.json` và `answers.sha256`, chỉ trả đường dẫn và mã SHA-256 cho bên gọi riêng tư.
  - `verify_sealed_answers(manifest_path, expected_sha256, *, seal_path=None) -> AnswerManifest`: đối chiếu SHA-256 đã chốt trước khi chạy, từ chối tệp bị sửa, sai định dạng chuẩn hoặc chứa `float`.
- **Quyết định**: tái sử dụng `canonical`/`sha256_hex` từ `src/evidentia/canon.py`; không thêm đường đọc hay hook import nào vào lõi `src/evidentia/`.
- **Giới hạn**: đây mới là phần nền L3 tối giản, chưa phải toàn bộ L3; chưa tích hợp xuất đáp án thật từ bộ sinh; kho đáp án riêng tư và quyền truy cập vẫn tách biệt ngoài kho này; kiểm tra đường dẫn/symlink ở đây chỉ ở tầng ứng dụng, không thay thế hay bảo đảm cô lập quyền ở mức hệ điều hành.

Seed_use chỉ là nhãn phân loại; chưa có registry ngăn hai tập seed giao nhau. Caller phải chốt và giữ hash độc lập trước lượt thử, đồng thời khai mọi checkout cần bảo vệ trong protected_roots. Phần nối vòng đời thí nghiệm sẽ làm sau.

## Đội

- Phan Chí Cao ([@cpgod36](https://github.com/cpgod36)): trưởng nhóm, lõi, giao diện, review và merge.
- Võ Phùng Nhật Long ([@nhlcngdz](https://github.com/nhlcngdz)): thế giới giả lập, cài đặt thứ hai của vị từ, model chạy trong máy.

Kho mã riêng tư.
