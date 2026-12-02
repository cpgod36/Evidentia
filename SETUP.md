# Cài máy

Cho người mới vào dự án. Chạy được trên Windows, macOS và Linux. Lệnh dưới đây dùng cú pháp bash; trên Windows dùng Git Bash hoặc PowerShell đều được.

## 1. Cài công cụ

| Công cụ | Bản | Ghi chú |
| --- | --- | --- |
| Git | 2.40 trở lên | |
| uv | 0.13 trở lên | [docs.astral.sh/uv](https://docs.astral.sh/uv/getting-started/installation/). uv tự tải Python 3.12, không cần cài Python riêng |
| GitHub CLI `gh` | tùy chọn | Mở PR từ dòng lệnh cho tiện |
| Ollama | bản mới nhất | Chỉ cần cho việc chạy model trong máy (xem mục 5) |

Không cần Docker, không cần Node, trừ khi làm giao diện. Giao diện do Cao làm.

## 2. Lấy mã

Nhận lời mời vào kho `cpgod36/evidentia` trên GitHub trước, rồi:

```bash
git clone https://github.com/cpgod36/evidentia.git
cd evidentia
git config user.name  "Tên của bạn"
git config user.email "email-github-cua-ban"
```

Kho đã có `.gitattributes` ép xuống dòng kiểu LF. Không cần chỉnh `core.autocrlf`.

## 3. Cài thư viện và chạy test

```bash
uv sync                                   # tạo .venv, cài cả nhóm dev (pytest, hypothesis, ruff)
uv run pytest -o addopts="" -q            # toàn bộ test, khoảng 30 giây
uv run ruff check .                       # soát mã, phải sạch
```

Đúng thì pytest báo toàn bộ test đạt (`passed`), không có `failed` hay `error`. Nếu không như vậy thì báo Cao trước khi làm gì khác.

Trên Windows, khi in tiếng Việt ra màn hình bị lỗi mã hóa, đặt biến `PYTHONIOENCODING=utf-8`.

Chạy một tệp hoặc một test:

```bash
uv run pytest -o addopts="" -q tests/test_cluster.py
uv run pytest -o addopts="" -q -k T18
```

Thêm thư viện: `uv add <ten>` (hoặc `uv add --dev <ten>` cho thứ chỉ dùng khi test). Commit cả `pyproject.toml` và `uv.lock`, và ghi lý do trong PR.

## 4. Khóa API

Khóa chỉ để trong tệp `.env` ở gốc kho. Tệp này đã nằm trong `.gitignore`.

- Không commit, không dán vào chat, không in ra log, không gửi qua tin nhắn.
- Mỗi người dùng khóa của chính mình. Cao không gửi khóa Gemini của Cao cho ai.
- Việc của Long hiện tại không cần khóa nào.

Tên biến Gemini: `GEMINI_API_KEY1` … `GEMINI_API_KEY5`. Bản miễn phí của Gemini chỉ được nhận dữ liệu tổng hợp (xem [AGENTS.md](AGENTS.md)).

## 5. Ollama (model chạy trong máy)

```bash
nvidia-smi                                # xem tên GPU và VRAM, gửi kết quả cho Cao
ollama pull qwen3.5:9b
ollama pull gemma4:e2b
```

Ollama không có mật khẩu. **Không** đặt `OLLAMA_HOST=0.0.0.0` và không mở cổng 11434 ra mạng chung, kể cả wifi trường hay quán. Cần nối hai máy thì dùng Tailscale hoặc đường hầm SSH.

## 6. Agent viết mã

- **Codex** (Long): tự đọc [AGENTS.md](AGENTS.md) ở gốc kho.
- **Claude Code** (Cao): đọc [CLAUDE.md](CLAUDE.md), tệp này nạp lại AGENTS.md.

Hai agent theo cùng một bộ quy tắc. Không cần dán quy tắc vào lời nhắc.

## 7. Quy trình mỗi việc

```bash
git switch main && git pull
git switch -c long/ten-viec               # nhánh mới cho mỗi việc
# ... viết mã và test ...
uv run pytest -o addopts="" -q && uv run ruff check .
git push -u origin long/ten-viec
gh pr create --base main --reviewer cpgod36
```

Sau đó dừng lại. Chỉ Cao review và merge. Quy tắc đầy đủ ở [AGENTS.md](AGENTS.md).
