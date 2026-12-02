import json
import subprocess
import sys

import pytest

from tests.gen.measure_memory import memory_counters


def test_memory_counters_detect_committed_allocation_in_fresh_process():
    if sys.platform != "win32":
        with pytest.raises(NotImplementedError):
            memory_counters()
        return
    code = """
import json
from tests.gen.measure_memory import memory_counters
before = memory_counters()
data = bytearray(64 * 1024 * 1024)
data[::4096] = b'x' * (len(data) // 4096)
after = memory_counters()
print(json.dumps({'before': before, 'after': after}))
"""
    result = subprocess.run([sys.executable, "-c", code], check=True, capture_output=True, text=True)
    data = json.loads(result.stdout)
    assert data["after"]["private_commit_bytes"] >= data["before"]["private_commit_bytes"] + 32 * 1024 * 1024
    assert data["after"]["peak_working_set_bytes"] >= data["after"]["working_set_bytes"] > 0
    assert data["after"]["peak_commit_bytes"] >= data["after"]["private_commit_bytes"]
