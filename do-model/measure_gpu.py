"""Chạy nguyên bộ đo của Cao, lưu log và lấy mẫu GPU/Ollama bên ngoài tiến trình đo.

Chạy: python do-model/measure_gpu.py <model> --output <thư_mục_mới>
Không thay prompt, dữ liệu, cách chấm hay thứ tự phân loại rồi gọi công cụ.
"""

import argparse
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

BASE = "http://127.0.0.1:11434"


def api(path):
    with urllib.request.urlopen(BASE + path, timeout=5) as response:
        return json.load(response)


def command(args):
    result = subprocess.run(
        args, check=False, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
    )
    return {"returncode": result.returncode, "stdout": result.stdout.strip(), "stderr": result.stderr.strip()}


def summary(text):
    result = {}
    match = re.search(r"phân loại (\d+)/(\d+), hỏng định dạng (\d+), ([\d.]+) giây/câu", text)
    if match:
        result["classification"] = {
            "correct": int(match[1]), "total": int(match[2]), "malformed": int(match[3]),
            "seconds_per_case_rounded": match[4],
        }
    for match in re.finditer(r"công cụ (VI|EN) (\d+)/(\d+), ([\d.]+) giây/lời gọi, ([\d.]+) tok/s ra", text):
        result["tools_" + match[1].lower()] = {
            "correct": int(match[2]), "total": int(match[3]),
            "seconds_per_call_rounded": match[4], "output_tokens_per_second_rounded": match[5],
        }
    return result


def _stop_process(proc):
    """Dừng tiến trình đo; thu hồi cả tiến trình không đáp lại terminate."""
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model")
    parser.add_argument("--output", type=Path, required=True, help="Thư mục mới, không ghi đè lần đo trước")
    args = parser.parse_args()
    bench = Path(__file__).with_name("bench_local.py")
    # Kiểm tra máy chủ và model trước khi tạo thư mục kết quả.
    tags = api("/api/tags")
    if args.model not in {model["name"] for model in tags["models"]}:
        parser.error("Model chưa được tải trong Ollama")
    metadata = {
        "model": args.model, "started_at": datetime.now(UTC).isoformat(),
        "python": platform.python_version(), "platform": platform.platform(),
        "ollama": api("/api/version"), "tags": tags,
        "benchmark_sha256": hashlib.sha256(bench.read_bytes()).hexdigest(),
        "collector_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "git_revision": command(["git", "rev-parse", "HEAD"]),
        "sampling_interval_seconds": 2, "timing_note": "Giữ nguyên bộ đo; lấy mẫu GPU ngoài tiến trình đo.",
        "gpu": command(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"]),
    }
    args.output.mkdir(parents=True, exist_ok=False)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    started = time.monotonic()
    with (args.output / "benchmark.txt").open("w", encoding="utf-8") as log:
        proc = subprocess.Popen([sys.executable, "-u", str(bench), args.model], stdout=log, stderr=log, env=env)
        try:
            with (args.output / "gpu-samples.jsonl").open("w", encoding="utf-8") as samples:
                while proc.poll() is None:
                    sample = {"elapsed_seconds": round(time.monotonic() - started, 3)}
                    try:
                        sample["ollama_ps"] = api("/api/ps")
                        sample["nvidia_smi"] = command([
                            "nvidia-smi", "--query-gpu=memory.used,memory.total,utilization.gpu,temperature.gpu",
                            "--format=csv,noheader,nounits",
                        ])
                    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                        sample["sampling_error"] = str(error)
                    samples.write(json.dumps(sample, ensure_ascii=False) + "\n")
                    samples.flush()
                    time.sleep(2)
        finally:
            _stop_process(proc)
    metadata["exit_code"] = proc.returncode
    metadata["finished_at"] = datetime.now(UTC).isoformat()
    metadata["wall_seconds"] = round(time.monotonic() - started, 3)
    text = (args.output / "benchmark.txt").read_text(encoding="utf-8")
    metadata["results"] = summary(text)
    metadata["complete"] = proc.returncode == 0 and len(metadata["results"]) == 3
    (args.output / "result.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(text, end="")
    print("Kết quả:", args.output)
    return 0 if metadata["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
