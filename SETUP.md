# Setup

Evidentia runs on Windows, macOS and Linux. The commands below use bash syntax; on Windows, Git Bash and PowerShell
both work.

## 1. Tools

| Tool | Version | Notes |
| --- | --- | --- |
| Git | 2.40 or later | |
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | 0.13 or later | Fetches Python 3.12 by itself; no separate Python install needed |
| Node.js | 22 or later | Only to build the reviewer screens in `web/` |
| [Ollama](https://ollama.com/) | latest | Optional, only to run a model on your own machine (section 6) |

## 2. Get the code

```bash
git clone https://github.com/cpgod36/Evidentia.git
cd Evidentia
```

The repository ships a `.gitattributes` that keeps LF line endings; there is no need to change `core.autocrlf`.

## 3. Install and run the tests

```bash
uv sync                                   # creates .venv with the dev group (pytest, Hypothesis, Ruff)
uv run pytest -o addopts="" -q            # the whole suite
uv run ruff check .                       # lint, should be clean
```

On a multi-core machine the suite runs much faster in parallel:

```bash
uv run pytest -o addopts="" -q -n auto --dist loadgroup
```

Run one file or one rule:

```bash
uv run pytest -o addopts="" -q tests/test_cluster.py
uv run pytest -o addopts="" -q -k T18
```

If Vietnamese text prints badly on Windows, set `PYTHONIOENCODING=utf-8`.

## 4. Run the server and the screens

```bash
cd web
npm ci
npm run build                             # writes web/dist
cd ..
uv run python -m evidentia_server.main    # http://127.0.0.1:8000
```

The server serves the built screens at `/` next to the API. Without `web/dist` it serves the API alone. Settings come
from environment variables:

| Variable | Meaning | Default |
| --- | --- | --- |
| `EVIDENTIA_SEED` | Seed of the default simulated world | `7` |
| `EVIDENTIA_PROFILE` | Size of the simulated world | `demo` |
| `EVIDENTIA_TAPES` | Folder of recorded model runs, one JSON tape per file | none |
| `EVIDENTIA_HOST`, `EVIDENTIA_PORT` | Where to listen | `127.0.0.1`, `8000` |

For live reloading while working on the screens, run `npm run dev` in `web/` with the server running.

## 5. API keys

Keys for hosted models go in a `.env` file at the repository root. `.env` is already in `.gitignore`.

- Never commit a key, paste it into an issue or print it to a log.
- Send only synthetic data to a free hosted tier.

## 6. Local models (Ollama)

```bash
ollama pull qwen3.5:9b
ollama pull gemma4:e2b
```

Ollama has no password, so keep it on `127.0.0.1`: do not set `OLLAMA_HOST=0.0.0.0` or open port 11434 to a shared
network. To reach a model on another machine, use an SSH tunnel or a private network such as Tailscale.

Benchmarks for these models on synthetic data are in [do-model/](do-model/).
