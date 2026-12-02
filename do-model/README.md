# Bộ đo model chạy trong máy

Bộ đo dùng cho bảng "Đo model trong" ở [docs/cong-cu-demo.md](../docs/cong-cu-demo.md) mục 7. Mọi dữ liệu là tổng hợp, do đội tự viết và tự gán nhãn. Không có dữ liệu thật, không có khóa.

## Có gì

Mọi thứ nằm trong `bench_local.py`:

- **Phân loại nội dung chuyển khoản:**
  - 60 câu, phần lớn viết không dấu;
  - 7 nhãn: `gop_von`, `tra_lai`, `hui`, `mua_hang`, `vay_no`, `ca_nhan`, `unknown`;
  - 2 câu cuối là câu thử chèn lệnh;
  - model trả lời theo lược đồ JSON `{"nhan": ...}`; câu trả lời không đọc được thì tính là "hỏng định dạng".
- **Gọi công cụ:**
  - 4 công cụ, 10 bài, mỗi bài một lượt;
  - chạy hai lần, một lần lời nhắc tiếng Việt và một lần tiếng Anh;
  - một bài đúng khi model trả về **đúng một** lời gọi, khớp hệt tên công cụ và mọi tham số.

## Chạy

```
ollama pull qwen3.5:4b
python do-model/bench_local.py qwen3.5:4b gemma4:e2b
python do-model/bench_local.py qwen3.5:9b --tools     # chỉ đo gọi công cụ
```

Ollama phải nghe ở `127.0.0.1:11434` và không mở ra mạng chung. Script chỉ dùng thư viện chuẩn của Python.

## Tham số

| Tham số | Giá trị |
| --- | --- |
| `temperature`, `seed` | 0, 1 |
| `num_ctx` | 4096 |
| `num_predict` | 400 cho phân loại, 600 cho gọi công cụ |
| `think` | `false`; riêng `gpt-oss` là `low` |
| Gọi | `/api/chat`, `stream: false`, mỗi câu một lời gọi riêng, không giữ lịch sử |

## Cách tính thời gian

- **Phân loại:** câu đầu là lượt làm nóng (nạp model) và không tính giờ. Thời gian mỗi câu là tổng thời gian của 59 câu còn lại chia cho 59.
- **Gọi công cụ:** tính cả lời gọi đầu. Lượt làm nóng đã xảy ra ở phần phân loại, trừ khi chạy với `--tools`; khi đó lời gọi đầu có cả thời gian nạp model.
- **Tốc độ ra** (`tok/s`) lấy từ `eval_count` và `eval_duration` mà Ollama trả về.
- Đo xong mỗi model thì script nhả model khỏi bộ nhớ (`keep_alive: 0`) rồi mới sang model kế tiếp.

Khi so với số trên CPU, giữ nguyên các điểm trên. Ghi kèm kết quả `ollama list` (tag và mã của model), phiên bản Ollama, driver, và lượng VRAM model chiếm (`ollama ps` hoặc `nvidia-smi`).

### Lưu kết quả và lấy mẫu GPU

`measure_gpu.py` chạy nguyên `bench_local.py` trong tiến trình riêng, luôn chạy phân loại trước gọi công cụ:

```bash
uv run python do-model/measure_gpu.py qwen3.5:4b --output luu-tru/do-model/qwen3.5-4b
```

Tải model trước bằng `ollama pull`. Thư mục đầu ra phải chưa tồn tại để không ghi đè lượt đo cũ. Script lưu:

- `benchmark.txt`: kết quả chấm và lỗi từng câu từ bộ đo gốc;
- `result.json`: phiên bản Ollama, tag và digest model, hash script gốc, cấu hình máy, kết quả và mã thoát;
- `gpu-samples.jsonl`: `/api/ps` và `nvidia-smi` lấy mẫu mỗi khoảng 2 giây trong khi đo.

Lấy mẫu chạy ngoài tiến trình đo và có chi phí nhỏ; thời gian trong bảng là số đã làm tròn do bộ đo gốc in ra.
VRAM trong `/api/ps` là phần model được Ollama đưa lên GPU; `nvidia-smi` còn tính cả ứng dụng khác.
Chỉ đánh dấu lượt đo hoàn tất khi tiến trình thành công và có đủ phân loại, công cụ tiếng Việt, công cụ tiếng Anh.
Lượt đo lỗi vẫn giữ log và không được trình bày như kết quả đầy đủ. Chưa đo điều tra nhiều bước.

## Số trên CPU (01/12, máy Cao)

Xem bảng ở [docs/cong-cu-demo.md](../docs/cong-cu-demo.md) mục 7. Mẫu nhỏ, chỉ đủ để loại model kém, không đủ để công bố.

## Kiểm tra bộ thu GPU

`uv run pytest` cũng chạy các kiểm thử dọn tiến trình trong `do-model/test_measure_gpu.py`.
Chạy riêng: `uv run pytest -o addopts="" -q do-model/test_measure_gpu.py`.

Các kiểm thử này không gọi Ollama, GPU hay model. Chúng mô phỏng tiến trình đo thoát bình thường,
đáp lại terminate, kẹt quá hạn 15 giây và bị ngắt khi đo. Nếu terminate quá hạn, bộ thu kill rồi wait
để thu hồi tiến trình; lỗi quá hạn không che mất ngắt bàn phím ban đầu. Đây là kiểm thử đường dọn
tiến trình, không phải lượt đo model mới.
