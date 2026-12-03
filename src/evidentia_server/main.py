"""The trial server (part 12 section 4.2).

    uv run python -m evidentia_server.main           ->  serves on 127.0.0.1:8000
    app(...)                                          ->  the FastAPI app, for tests or another runner

Settings come from the environment, never from a file in the repository:
    EVIDENTIA_SEED      the default world's seed (12.O1), default 7
    EVIDENTIA_PROFILE   the world size of part 10 (10.S9), default demo
    EVIDENTIA_TAPES     a folder of recorded runs, one JSON tape per file (12.O3, 12.O4); none: no recorded model
    EVIDENTIA_HOST, EVIDENTIA_PORT   where to listen, default 127.0.0.1:8000

No live provider is wired here: a live run costs money and needs the owner's approval first, so the panel shows
the provider rows and refuses them (`live_quota`, 12.O6). There is no inside model either (section 4.2) unless a
fake or a tape stands for it (12.O7).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi import FastAPI

from evidentia import run_core as rc
from evidentia.api import create_app
from evidentia.api import models as md
from evidentia.api.demo import DemoPolicy

from .compose import Composer, Default, default_model
from .worlds import ROOT, Size, background

PACKS = [(ROOT / "docs" / "dac-ta" / "goi-ponzi.yaml", ROOT / "packs" / "ponzi" / "code.py")]
POLICY = ROOT / "packs" / "ponzi" / "policy.yaml"
G = ROOT / "packs" / "ponzi" / "g.yaml"
SCENARIO, DATA = "background", "clean"


def tapes(folder: Path | None) -> list[md.Tape]:
    """Every `*.json` in the folder, in name order; a file that is not a tape stops the server (12.O4)."""
    if folder is None:
        return []
    return [md.Tape.of(json.loads(f.read_text(encoding="utf-8"))) for f in sorted(folder.glob("*.json"))]


def app(seed: int = 7, size: Size | None = None, tape_folder: Path | None = None,
        policy: DemoPolicy | None = None) -> FastAPI:
    policy = policy or DemoPolicy()
    setup = rc.load_setup(PACKS, POLICY, G)
    desk = md.ModelDesk(setup.values, tapes(tape_folder),
                        md.LiveRuns(policy.demo_live_runs_per_day, policy.demo_live_runs_per_session),
                        transports=None, seed=b"evidentia-desk")
    composer = Composer(setup, desk, background(size or Size.profile()),
                        Default(SCENARIO, DATA, seed, default_model(desk, SCENARIO, seed)))
    return create_app(composer.first, policy, rebuild=composer.rebuild, models=desk)


def from_env() -> FastAPI:
    folder = os.environ.get("EVIDENTIA_TAPES")
    return app(int(os.environ.get("EVIDENTIA_SEED", "7")), Size.profile(os.environ.get("EVIDENTIA_PROFILE", "demo")),
               Path(folder) if folder else None)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(from_env(), host=os.environ.get("EVIDENTIA_HOST", "127.0.0.1"),
                port=int(os.environ.get("EVIDENTIA_PORT", "8000")))
