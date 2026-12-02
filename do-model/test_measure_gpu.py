"""Dọn tiến trình đo bị ngắt; không gọi Ollama hay GPU khi kiểm thử."""

import importlib.util
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

spec = importlib.util.spec_from_file_location("measure_gpu_under_test", Path(__file__).with_name("measure_gpu.py"))
collector = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collector)


def test_exited_process_is_left_alone():
    proc = Mock(spec=subprocess.Popen)
    proc.poll.return_value = 0
    collector._stop_process(proc)
    assert proc.method_calls == [call.poll()]


def test_cooperative_process_is_terminated_and_reaped():
    proc = Mock(spec=subprocess.Popen)
    proc.poll.return_value = None
    proc.wait.return_value = -15
    collector._stop_process(proc)
    assert proc.method_calls == [call.poll(), call.terminate(), call.wait(timeout=15)]


def test_stuck_process_is_killed_and_reaped_after_terminate_timeout():
    proc = Mock(spec=subprocess.Popen)
    proc.poll.return_value = None
    proc.wait.side_effect = [subprocess.TimeoutExpired("benchmark", 15), -9]
    collector._stop_process(proc)
    assert proc.method_calls == [
        call.poll(), call.terminate(), call.wait(timeout=15), call.kill(), call.wait(),
    ]


def test_interrupted_measurement_preserves_interrupt_and_reaps_stuck_process(tmp_path, monkeypatch):
    output = tmp_path / "measurement"
    original_popen = subprocess.Popen
    proc = Mock(spec=original_popen)
    proc.poll.return_value = None
    proc.wait.side_effect = [subprocess.TimeoutExpired("benchmark", 15), -9]

    def api(path):
        if path == "/api/tags":
            return {"models": [{"name": "synthetic:model"}]}
        return {}

    monkeypatch.setattr(collector, "api", api)
    monkeypatch.setattr(collector, "command", lambda args: {})
    # Chỉ thay phụ thuộc của collector: platform.platform() có thể tự gọi subprocess.
    monkeypatch.setattr(collector, "subprocess", SimpleNamespace(
        Popen=lambda *args, **kwargs: proc, TimeoutExpired=subprocess.TimeoutExpired))
    assert subprocess.Popen is original_popen
    monkeypatch.setattr(collector.sys, "argv", ["measure_gpu.py", "synthetic:model", "--output", str(output)])
    monkeypatch.setattr(collector.time, "sleep", Mock(side_effect=KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        collector.main()
    proc.kill.assert_called_once_with()
    assert proc.wait.call_args_list == [call(timeout=15), call()]
    # Hai context quản lý tệp vẫn thoát khi ngắt; trên Windows đổi tên xác nhận không giữ handle.
    (output / "benchmark.txt").rename(output / "closed-benchmark.txt")
    (output / "gpu-samples.jsonl").rename(output / "closed-gpu-samples.jsonl")
