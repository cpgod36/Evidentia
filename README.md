<div align="center">

<img src="web/readme/banner.svg" alt="Evidentia: an agent-native data architecture for fintech. Every conclusion traces back to the original transaction." width="100%">

![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-append--only_ledger-003B57?style=flat-square&logo=sqlite&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?style=flat-square&logo=react&logoColor=black)
![Tests](https://img.shields.io/badge/tests-2%2C600%2B-4ADE80?style=flat-square&logo=pytest&logoColor=white)
![Ruff](https://img.shields.io/badge/lint-ruff-D7FF64?style=flat-square&logo=ruff&logoColor=black)

[Live demo](https://agreeable-field-0e2d65900.4.azurestaticapps.net/) ·
[Architecture](#architecture) ·
[Quick start](#quick-start) ·
[Documentation](#documentation)

</div>

---

## Why Evidentia

Most fintech data stacks were built for people reading reports, not for AI agents doing the work. Bolt an AI onto
one and you get an assistant that:

- can invent a number nobody catches,
- calls something "suspicious" but cannot point to the evidence,
- can be steered by an instruction hidden inside the data,
- and, when it is wrong, leaves no trail of who decided what.

Evidentia does not add an AI module to an old stack. It **rebuilds the data layer** so that an AI can use it,
check it and be held accountable for it.

On that layer runs the first application, **Evidentia Investigations**. Its agent, **Evi**, watches the flow of
money, spots patterns such as a Ponzi scheme, investigates on its own and files a dossier in which every sentence is
backed by a receipt. A human reviews it, decides and signs. Evi proposes; people conclude.

<p align="center">
  <img src="web/readme/receipt.svg" alt="A dossier sentence is a typed claim. Its amount comes from the ledger, it carries a receipt pointing to exact ledger rows, and a separate checker re-runs it before a reviewer sees it." width="100%">
</p>

## The demo

<a href="https://agreeable-field-0e2d65900.4.azurestaticapps.net/">
  <img src="web/readme/city.jpg" alt="The simulated city in the demo, with Evi on top of the central tower" width="100%">
</a>

The demo runs Evidentia over a simulated city. Buildings stand for groups of accounts, and **Evi** watches from the
top of the central tower. When a suspicious pattern shows up, Evi investigates and files a dossier.

<img src="web/readme/dossier.jpg" alt="A dossier screen: money flow drawn over the city, every transaction listed with its ID, and a plain-language summary" width="100%">

A dossier on screen: the money flow drawn over the city, every transaction listed with its ID, and a short
summary in plain words. The screens are in Vietnamese, and all data is synthetic.

## Highlights

| | |
| --- | --- |
| **Append-only event ledger** | Nothing is updated or deleted: a correction is a new event. Every event keeps two clocks (when it happened and when the system learned it), its provenance and who wrote it. |
| **Facts, guesses and decisions kept apart** | What the system observed, what the AI suspects and what a person confirmed are different kinds of record. A guess can never be stored as a fact. |
| **Tools with receipts** | The agent never reads raw data. It calls deterministic tools scoped to its case, and every result carries a receipt pointing to the exact ledger rows, even when the answer is "nothing found". Every call is logged and metered. |
| **Typed claims, independently re-checked** | Each sentence in a dossier is a typed claim tied to receipts. A separate checker re-runs it against the ledger. Amounts and dates are filled in from data, never typed by the model. |
| **One way out** | Data reaches a model only through a gate that is closed by default. The gate builds the text itself from labelled values, scans it, and logs every send, allowed or refused. |
| **Defences against injected text** | Text written outside the institution, such as a transfer note, is fenced off and treated as data, never as instructions. |
| **Money flow that follows the money** | A time-aware graph with `FUNDED_BY` edges shows which incoming money each payment was made of, across clustered accounts. |
| **Humans stay in charge** | Sealed spot checks measure the agent against known answers. Random samples measure what the detectors miss. Two reviewers who disagree escalate to a third. |
| **Pattern packs as data** | Each kind of violation is a pack (indicators, rules and legitimate look-alikes) plugged into the core. When the law changes, the policy file changes, not the code. |

## Architecture

<p align="center">
  <img src="web/readme/architecture.svg" alt="Architecture: ledger, graph, detection, agent tools, dossier with checker, human review. Pattern packs and policy are data plugged into the core." width="100%">
</p>

The three highlighted layers carry the guarantees:

1. **The ledger** makes history permanent and every fact attributable.
2. **The tools** are the only way the agent sees data, and each answer comes with its receipt.
3. **The dossier and its checker** let nothing reach a reviewer that the ledger cannot back up.

### How a case moves through the system

```mermaid
sequenceDiagram
    autonumber
    participant Ledger
    participant Detector
    participant Evi as Evi (agent)
    participant Tools
    participant Checker
    participant Reviewer

    Ledger->>Detector: new events
    Detector->>Evi: signal on a cluster of accounts
    loop investigation, scoped to the case and metered
        Evi->>Tools: query
        Tools-->>Evi: result + receipt
    end
    Evi->>Checker: draft dossier of typed claims
    Checker-->>Evi: every claim re-run against the ledger
    Evi->>Reviewer: dossier with evidence
    Reviewer->>Ledger: decision and signature, recorded as events
```

## Quick start

You need [uv](https://docs.astral.sh/uv/), which fetches Python 3.12 for you.

```bash
git clone https://github.com/cpgod36/Evidentia.git
cd Evidentia

uv sync
uv run pytest -o addopts="" -q      # 2,600+ tests
uv run ruff check .
```

Run the API together with the reviewer screens (Node 22 or later is needed only to build the screens):

```bash
cd web && npm ci && npm run build && cd ..
uv run python -m evidentia_server.main    # http://127.0.0.1:8000
```

See [SETUP.md](SETUP.md) for settings, local models and troubleshooting.

## Project layout

```
src/evidentia/          the core: ledger, graph, FUNDED_BY, clustering, tools, claims, checker, gate, case lifecycle
src/evidentia/api/      the HTTP API behind the reviewer screens
src/evidentia_server/   the server that runs the core over a simulated world
src/evidentia_gen/      the synthetic world generator: population, base income, transactions, scenarios
packs/ponzi/            the first pattern pack: indicators, rules, policy, legitimate look-alikes
web/                    reviewer screens (React, TypeScript, Vite)
do-model/               benchmarks for local models on synthetic data
tests/                  pytest and Hypothesis property tests
docs/                   architecture design and the numbered specification
```

## Design principles

- **Deterministic.** Same input and same seed give byte-identical output. No wall clock, no unseeded randomness.
- **Exact money.** Amounts are integers in the smallest unit; ratios are `Fraction`s. No floats for money or for
  anything that is hashed.
- **One source of truth.** Event types live in a machine-readable catalog
  ([`danh-muc-su-kien.yaml`](docs/dac-ta/danh-muc-su-kien.yaml)); the code reads it instead of copying it.
- **Rules you can trace.** Tests are named after the specification rule they check, so every "must" and
  "must not" leads to its tests.
- **Synthetic data only.** Everything here runs on generated data. Local models listen on `127.0.0.1` only.

## Tech stack

| Layer | Technology |
| --- | --- |
| Core | Python 3.12, uv, SQLite, PyYAML |
| API | FastAPI, Uvicorn |
| Screens | React 19, TypeScript, Vite |
| Testing | pytest, Hypothesis, pytest-xdist, Ruff |
| Models | pluggable transports: Gemini API, or local models through Ollama |

## Documentation

The design documents are written in Vietnamese.

| Document | What it covers |
| --- | --- |
| [docs/thiet-ke.md](docs/thiet-ke.md) | The architecture design |
| [docs/dac-ta/00-muc-luc.md](docs/dac-ta/00-muc-luc.md) | The specification: 12 parts with numbered rules and tests |
| [docs/ho-so-mau.md](docs/ho-so-mau.md) | Six sample dossiers, written out in full |
| [docs/cong-cu-demo.md](docs/cong-cu-demo.md) | Tool choices and why |
| [docs/proposal.md](docs/proposal.md) | The original proposal |

## Team Urus

Built for **MoMo Tech Contest 2026**.

- **Phan Chí Cao** ([@cpgod36](https://github.com/cpgod36)): architecture, core, screens
- **Võ Phùng Nhật Long** ([@nhlcngdz](https://github.com/nhlcngdz)): simulated world, local model benchmarks
