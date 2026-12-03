"""Checkpoint JSON của nền tại cuối 8 tuần, trước kỳ đầu kịch bản.

Chỉ cho nguồn full/demo mặc định có/không quỹ; không phải resume tùy ý của
Generator hoặc kịch bản. Không lưu khóa mã hóa, không deserialize mã Python.
"""

import base64
import hashlib
import heapq
import inspect
import json
from dataclasses import asdict
from pathlib import Path

from evidentia.catalog import CATALOG_PATH, load_catalog
from evidentia.ledger import Ledger

from .background import BackgroundPopulation
from .clock import SimulatedClock
from .commerce import load_commerce_policy
from .funds import load_fund_policy
from .groups import _Pool
from .operations import _Account, _Movement
from .profiles import build_background, load_profile_policy, load_world_configuration


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def source_fingerprints(specification):
    package = Path(__file__).parent
    core = Path(inspect.getfile(Ledger)).parent
    paths = {"gen/" + p.name: p for p in sorted(package.iterdir()) if p.suffix in (".py", ".yaml")}
    paths.update({"core/" + name: core / name for name in ("ledger.py", "catalog.py", "canon.py")})
    paths.update(specification=Path(specification), catalog=CATALOG_PATH)
    return {name: file_sha256(path) for name, path in paths.items()}


def _wire(value):
    return json.dumps(value, sort_keys=True)


def _bootstrap(seed, institution, specification, profile, include_funds):
    policy = load_profile_policy(specification, profile)
    ledger = Ledger(":memory:", institution_id=institution, ledger_kind="synthetic",
                    clock=SimulatedClock(policy.setup_start), seed=str(seed).encode())
    try:
        world = build_background(seed, ledger, specification=specification, profile=profile, include_funds=include_funds)
        return world, ledger
    except BaseException:
        ledger.db.close()
        raise


def save_checkpoint(world: BackgroundPopulation, path, *, specification, profile="demo") -> str:
    """Trả SHA cần giữ trong manifest tin cậy; không ghi đè checkpoint cũ."""
    ledger = world.ops.writer.ledger
    target = world.policy.scenario_start - 1
    if world.schedule.clock.now_us() != target or ledger.db.in_transaction:
        raise ValueError("checkpoint requires committed end of background, before scenario start")
    if ledger.registry or ledger.gates or ledger.cat != load_catalog() or hasattr(world, "_rotation_background"):
        raise ValueError("custom ledger or extra source components are unsupported")
    if ledger.seed != str(world._seed).encode():
        raise ValueError("checkpoint requires the standard synthetic seed encoding")
    configuration = load_world_configuration(specification, profile)
    policy = load_profile_policy(specification, profile)
    if (world.policy != policy or world.layout is None or world.layout.composition != configuration.composition
            or world.commerce != load_commerce_policy()):
        raise ValueError("world must match the declared profile and default policies")
    fund = getattr(world, "_fund_background", None)
    if fund is not None and fund.policy != load_fund_policy():
        raise ValueError("custom fund policy is unsupported")
    template, bootstrap = _bootstrap(world._seed, ledger.institution_id, specification, profile, fund is not None)
    try:
        actual = sorted((item.at, item.key) for item in world.schedule._queue)
        expected = sorted((item.at, item.key) for item in template.schedule._queue if item.at > target)
        if actual != expected:
            raise ValueError("custom or partially planned schedule is unsupported")
    finally:
        bootstrap.db.close()
    ops = world.ops
    data = {
        "version": 1, "seed": world._seed, "profile": profile, "include_funds": fund is not None,
        "institution_id": ledger.institution_id, "at": target, "head": ledger.head(),
        "sources": source_fingerprints(specification), "policy": asdict(policy),
        "accounts": {k: asdict(v) for k, v in ops._accounts.items()}, "party_kinds": ops._party_kinds,
        "movements": {k: asdict(v) for k, v in ops._movements.items()},
        "done": {k: [base64.b64encode(v[0]).decode("ascii"), v[1]] for k, v in ops._done.items()},
        "expenses": world._expense_amounts,
        "fund": {"amounts": fund._amounts, "pools": {k: asdict(v) for k, v in fund.ops._pools.items()},
                 "done": fund.ops._done} if fund is not None else None,
    }
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, ensure_ascii=False)
        stream.write("\n")
    return file_sha256(path)


def resume_background(database, checkpoint, *, expected_sha256: str, specification) -> BackgroundPopulation:
    """Mở sổ/khóa mặc định đã dựng, dựng lại lịch tương lai và phục hồi cache nguồn.

    expected_sha256 phải đến từ manifest tin cậy, không tự lấy từ tệp được nạp.
    Caller sở hữu kết nối world.ops.writer.ledger và phải đóng nó khi xong.
    """
    if file_sha256(checkpoint) != expected_sha256:
        raise ValueError("checkpoint checksum mismatch")
    with Path(checkpoint).open(encoding="utf-8") as stream:
        data = json.load(stream)
    if type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError("unsupported checkpoint version")
    if data["sources"] != source_fingerprints(specification):
        raise ValueError("source or specification changed since checkpoint")
    database = Path(database)
    if not database.is_file() or not Path(str(database) + ".keys").is_file():
        raise ValueError("existing database and default key file are required")
    world, bootstrap = _bootstrap(data["seed"], data["institution_id"], specification,
                                  data["profile"], data["include_funds"])
    opened = None
    try:
        if data["at"] != world.policy.scenario_start - 1 or _wire(asdict(world.policy)) != _wire(data["policy"]):
            raise ValueError("checkpoint is not the declared background boundary")
        ops = world.ops
        ops._accounts = {k: _Account(**v) for k, v in data["accounts"].items()}
        ops._party_kinds = data["party_kinds"]
        ops._movements = {k: _Movement(**v) for k, v in data["movements"].items()}
        ops._done = {k: (base64.b64decode(v[0], validate=True), v[1]) for k, v in data["done"].items()}
        world._expense_amounts = data["expenses"]
        if data["include_funds"]:
            fund = world._fund_background
            fund._amounts = data["fund"]["amounts"]
            fund.ops._pools = {k: _Pool(v["treasurer"], tuple(v["members"]), v["balance"])
                               for k, v in data["fund"]["pools"].items()}
            fund.ops._done = {k: (tuple(v[0]), v[1]) for k, v in data["fund"]["done"].items()}
        world.schedule._queue = [item for item in world.schedule._queue if item.at > data["at"]]
        heapq.heapify(world.schedule._queue)
        world.schedule.clock.advance_to(data["at"])
        opened = Ledger(database, institution_id=data["institution_id"], ledger_kind="synthetic",
                        clock=world.schedule.clock, seed=str(data["seed"]).encode())
        if opened.head() != data["head"] or not opened.verify_chain():
            raise ValueError("ledger does not match checkpoint head or chain")
        accounts = {r.account for r in world.residents} | {world._clearing}
        if accounts != set(ops._accounts):
            raise ValueError("checkpoint account population mismatch")
        latest = {}
        for start in range(1, data["head"]["ledger_offset"] + 1, 5000):
            for event in opened.scan(start, start + 4999, type_="PostingRecorded"):
                p = event["payload"]
                latest[p["account_id"]] = (p["balance_after"], p["posting_seq"])
        if set(latest) - accounts or any((a.balance, a.sequence) != latest.get(k, (0, 0))
                                         for k, a in ops._accounts.items()):
            raise ValueError("checkpoint monetary state differs from ledger")
        ops.writer.ledger = opened
        return world
    except BaseException:
        if opened is not None:
            opened.db.close()
        raise
    finally:
        bootstrap.db.close()
