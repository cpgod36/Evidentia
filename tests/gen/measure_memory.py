"""Đo RAM Windows của nguồn demo: dựng đủ horizon, rồi mở mốc nền và advance từng ngày.

Chạy từ repo: uv run python -m tests.gen.measure_memory --output thu-muc-moi
Không đo RAM của lõi phát hiện, API hoặc máy chủ Linux/cgroup.
"""

import argparse
import ctypes
import json
import os
import platform
import shutil
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path
from time import perf_counter

from evidentia.ledger import Ledger
from evidentia_gen import SimulatedClock
from evidentia_gen.background import DAY, WEEK
from evidentia_gen.checkpoint import file_sha256, resume_background, save_checkpoint, source_fingerprints
from evidentia_gen.profiles import build_background, load_profile_policy

REPO = Path(__file__).resolve().parents[2]
METHOD = "https://learn.microsoft.com/en-us/windows/win32/api/psapi/ns-psapi-process_memory_counters_ex"


class _MemoryCounters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
        (name, ctypes.c_size_t) for name in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
            "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage", "PrivateUsage",
        )]


def memory_counters():
    if sys.platform != "win32":
        raise NotImplementedError("this collector uses Windows process counters")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    current = kernel.GetCurrentProcess
    current.argtypes, current.restype = [], wintypes.HANDLE
    query = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    query.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MemoryCounters), wintypes.DWORD]
    query.restype = wintypes.BOOL
    counters = _MemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    if not query(current(), ctypes.byref(counters), counters.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return {"working_set_bytes": counters.WorkingSetSize, "peak_working_set_bytes": counters.PeakWorkingSetSize,
            "private_commit_bytes": counters.PrivateUsage, "peak_commit_bytes": counters.PeakPagefileUsage}


def write_json(path, data):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    temporary.replace(path)


def build_worker(output, spec):
    started = perf_counter()
    sources = source_fingerprints(spec)
    output.joinpath("full").mkdir()
    output.joinpath("prebuilt").mkdir()
    database = output / "full/world.db"
    policy = load_profile_policy(spec, "demo")
    clock = SimulatedClock(policy.setup_start)
    ledger = Ledger(database, institution_id="inst:synthetic", ledger_kind="synthetic", clock=clock, seed=b"31")
    samples = {"before_world": memory_counters()}
    try:
        world = build_background(31, ledger, specification=spec, profile="demo", include_funds=True)
        baseline = policy.scenario_start - policy.background_weeks * WEEK
        for week in range(1, policy.background_weeks + policy.scenario_weeks + 1):
            with ledger.group():
                world.advance(baseline + week * WEEK - 1)
            if week == policy.background_weeks:
                samples["after_background"] = memory_counters()
                state = output / "prebuilt/source.json"
                digest = save_checkpoint(world, state, specification=spec, profile="demo")
                assert not ledger.db.in_transaction
                # Một writer đã commit, chưa có thao tác mới: sao chép cặp sổ/khóa cùng mốc.
                shutil.copyfile(database, output / "prebuilt/world.db")
                shutil.copyfile(str(database) + ".keys", output / "prebuilt/world.db.keys")
                write_json(output / "prebuilt/manifest.json", {"checkpoint_sha256": digest, "head": ledger.head(),
                                                              "at": clock.now_us(), "seed": 31, "profile": "demo"})
                samples["after_checkpoint_and_copy"] = memory_counters()
            write_json(output / "progress.json", {"phase": "build", "week": week, "memory": memory_counters(),
                                                   "elapsed_seconds": perf_counter() - started})
        assert ledger.verify_chain()
        assert all(world.ops.balance(r.account) >= 0 for r in world.residents)
        assert sources == source_fingerprints(spec), "source changed during measurement"
        result = {"status": "complete", "pid": os.getpid(), "head": ledger.head(), "samples": samples,
                  "memory": memory_counters(), "elapsed_seconds": perf_counter() - started,
                  "database_bytes": database.stat().st_size, "checkpoint_bytes": state.stat().st_size,
                  "customers": len(world.residents), "funds": len(world._fund_background._funds),
                  "weeks": policy.background_weeks + policy.scenario_weeks,
                  "sources": sources, "collector_sha256": file_sha256(__file__)}
    finally:
        ledger.db.close()
    result["database_bytes"] = database.stat().st_size
    write_json(output / "build.json", result)


def resume_worker(output, spec):
    started = perf_counter()
    sources = source_fingerprints(spec)
    output.joinpath("resumed").mkdir()
    manifest = json.loads(output.joinpath("prebuilt/manifest.json").read_text(encoding="utf-8"))
    database = output / "resumed/world.db"
    shutil.copyfile(output / "prebuilt/world.db", database)
    shutil.copyfile(output / "prebuilt/world.db.keys", str(database) + ".keys")
    samples = {"before_restore": memory_counters()}
    load_started = perf_counter()
    world = resume_background(database, output / "prebuilt/source.json",
                              expected_sha256=manifest["checkpoint_sha256"], specification=spec)
    load_seconds = perf_counter() - load_started
    ledger = world.ops.writer.ledger
    samples["after_restore"] = memory_counters()
    assert ledger.head() == manifest["head"]
    days = 0
    timings = []
    try:
        while world.schedule.clock.now_us() < world.policy.end - 1:
            mark = perf_counter()
            with ledger.group():
                world.advance(min(world.schedule.clock.now_us() + DAY, world.policy.end - 1))
            timings.append(perf_counter() - mark)
            days += 1
            if days % 7 == 0:
                write_json(output / "progress.json", {"phase": "resume_daily", "days": days,
                                                       "memory": memory_counters(),
                                                       "elapsed_seconds": perf_counter() - started})
        assert ledger.verify_chain()
        assert sources == source_fingerprints(spec), "source changed during measurement"
        expected = json.loads(output.joinpath("build.json").read_text(encoding="utf-8"))["head"]
        assert ledger.head() == expected, "resumed daily head differs from full build"
        result = {"status": "complete", "pid": os.getpid(), "head": ledger.head(), "samples": samples,
                  "memory": memory_counters(), "elapsed_seconds": perf_counter() - started,
                  "restore_seconds": load_seconds, "days": days, "daily_seconds": timings,
                  "head_matches_full_build": True, "sources": sources, "collector_sha256": file_sha256(__file__)}
    finally:
        ledger.db.close()
    result["database_bytes"] = database.stat().st_size
    write_json(output / "resume.json", result)


def measure(output):
    memory_counters()  # Từ chối nền tảng không hỗ trợ trước khi tạo thư mục.
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    try:
        for worker in ("build", "resume"):
            print(json.dumps({"phase": worker, "status": "starting", "output": str(output)}), flush=True)
            with output.joinpath(worker + ".log").open("w", encoding="utf-8") as log:
                subprocess.run([sys.executable, "-m", "tests.gen.measure_memory", "--worker", worker,
                                "--output", str(output)], stdout=log, stderr=subprocess.STDOUT, check=True)
        build = json.loads(output.joinpath("build.json").read_text(encoding="utf-8"))
        resumed = json.loads(output.joinpath("resume.json").read_text(encoding="utf-8"))
        assert build["pid"] != resumed["pid"]
        assert build["head"] == resumed["head"] and build["sources"] == resumed["sources"]
        assert build["collector_sha256"] == resumed["collector_sha256"] == file_sha256(__file__)
        result = {"status": "complete", "profile": "demo", "seed": 31, "seed_use": "tuning_only",
                  "build": build, "resume_daily": resumed, "memory_method": METHOD,
                  "platform": {"system": platform.system(), "release": platform.release(),
                               "machine": platform.machine(), "python": sys.version.split()[0]},
                  "limits": ["Windows process working-set/commit peaks, not whole server or Linux cgroup RAM",
                             "No core detector/API/frontend memory measured; no certification of a 1GB server",
                             "Checkpoint supports only default source at committed end of background",
                             "Logical heads compared; physical database byte equality not claimed for different commit grouping"]}
        write_json(output / "report.json", result)
        write_json(output / "progress.json", {"status": "complete", "head": build["head"]})
        print(json.dumps({"status": "complete", "output": str(output)}), flush=True)
        return result
    except BaseException as error:
        write_json(output / "progress.json", {"status": "failed", "error_type": type(error).__name__,
                                              "error": str(error)})
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--worker", choices=("build", "resume"))
    args = parser.parse_args()
    spec = REPO / "docs/dac-ta/kich-ban.yaml"
    if args.worker == "build":
        build_worker(args.output, spec)
    elif args.worker == "resume":
        resume_worker(args.output, spec)
    else:
        measure(args.output)


if __name__ == "__main__":
    main()
