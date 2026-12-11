# Star Harvester

Star Harvester is a nightly (or on-demand) pipeline that surfaces trending open-source GitHub repositories, lets you pick one from a local web shortlist, builds it in a resource-limited Docker sandbox, and produces a license-aware monetization brief.

It was built for builders who want a disciplined ritual: discover what is gaining stars, inspect candidates safely, and capture a reusable business narrative without manually repeating the same research steps.

## What it does

1. **Discover**: Queries the GitHub Search API for repositories created in the last N days with at least M stars (filters in `config.yaml`).
2. **Firewall and dedup**: Drops blocked owners, repos, and keywords; skips repos already recorded in `state/seen.json`.
3. **Shortlist UI**: Serves a local page (default `127.0.0.1:8787`) with the top candidates, optional README excerpts, and an optional Product Hunt tab.
4. **Select**: You choose a repo before the cutoff time (default 11:00 PM local); otherwise the highest-starred shortlist entry wins.
5. **Clone and detect**: Clones into `.work/` and infers stack (Node, Python, Rust, Go, etc.).
6. **Sandbox build**: Best-effort build inside Docker with memory, CPU, PID limits, capabilities dropped, and a hard timeout.
7. **Report and plan**: Writes `build-report.md` and `business-plan.md` (OpenAI if keyed, else a paste-ready prompt page).
8. **Optional publish**: Copies run artifacts to a folder you sync (OneDrive, Dropbox, etc.) when `paths.publish_dir` is set.

One distinct repo per run is tracked in `state/seen.json` so you do not repeat the same project every night.

## Architecture

```mermaid
flowchart LR
  subgraph discover [Discover]
    GH[GitHub Search API]
    FW[Firewall filter]
    Q[seen.json dedup]
  end
  subgraph interact [Select]
    WEB[Shortlist web UI]
    PH[Product Hunt API optional]
  end
  subgraph run [Run]
    CL[Clone to .work]
    DT[Stack detect]
    DK[Docker build]
    RP[build-report.md]
    PL[business-plan.md]
  end
  GH --> FW --> Q --> WEB
  PH --> WEB
  WEB --> CL --> DT --> DK --> RP --> PL
```

| Component | Module | Role |
|-----------|--------|------|
| CLI | `cli.py` | Typer commands: `run-once`, `discover`, `shortlist`, `controller`, `build-static-site` |
| Pipeline | `pipeline.py` | Orchestrates discover → select → clone → build → plan |
| Firewall | `firewall.py` | Hard and configured blocks before any clone |
| Build | `build.py` | Docker-invoked build with timeouts and logs |
| Plan | `plan.py` / `prompt_page.py` | OpenAI brief or local paste UI |
| Controller | `controller.py` | Local readiness console (ports, smoke checks, recent runs) |

Outputs land under `output/<owner>__<repo>/` as `metadata.json`, `build-report.md`, and `business-plan.md`.

## Requirements

- **Python 3.11+**
- **git**
- **Docker** (Docker Desktop on Windows, or Docker Engine on Linux/macOS)
- **PowerShell 7**: optional but recommended for `scripts/*.ps1` scheduling helpers on Windows

Linux and macOS can run the Python entrypoint directly; Windows paths in docs use PowerShell examples.

## Configuration

1. Copy `.env.example` to `.env` and set at least `GITHUB_TOKEN`. See [docs/SECRETS.md](docs/SECRETS.md).
2. Edit `config.yaml` for discovery filters, selection times, Docker limits, LLM model, and `paths.publish_dir`.

Secrets never belong in `config.yaml`.

## Setup

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e .
Copy-Item .env.example .env
```

Linux/macOS:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e .
cp .env.example .env
```

Install Docker using your platform docs or `scripts/install-docker.ps1` on Windows.

## Usage

```powershell
# Readiness console (local web UI on controller.web_port, default 8788)
python -m star_harvester controller

# CLI status checks only
python -m star_harvester status

# Preview discovery (optional --show-blocked)
python -m star_harvester discover --show-blocked

# Tonight's shortlist without full run
python -m star_harvester shortlist

# Full cycle; shorten selection window for testing
python -m star_harvester run-once --cutoff-in 20

# Force a specific public repo (still subject to firewall)
python -m star_harvester run-once --repo owner/name --cutoff-in 5
```

### Nightly scheduling (Windows)

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\register-task.ps1
```

Default schedule opens the shortlist at 10:30 PM and applies the cutoff at 11:00 PM (`config.yaml`).

### Optional static site export

`python -m star_harvester build-static-site` writes `index.html` (and optionally `plans/`) for read-only hosting. Generated snapshots are not committed in this repository; run export locally when you need a static mirror.

## Sample output

See [docs/samples/monetization-brief-example.md](docs/samples/monetization-brief-example.md) for the paste-prompt style brief. Your live runs include repo-specific README excerpts and build results.

## Safety: untrusted code in Docker

Star Harvester **clones and executes build steps for arbitrary public repositories**. Mitigations are **best-effort**, not a guarantee:

- Builds run in Docker with `--memory`, `--cpus`, `--pids-limit`, `--cap-drop=ALL`, and `--security-opt=no-new-privileges`, plus a configurable timeout.
- Firewall blocks known out-of-scope repos and keywords ([docs/FIREWALL.md](docs/FIREWALL.md)).
- Use a dedicated machine or VM, keep Docker updated, and do not mount sensitive host paths into build containers.
- Review `build.py` and your `config.yaml` limits before pointing the tool at the open internet.

## Collaborator handoff

Set `paths.publish_dir` to a folder synced via your team cloud drive. With `controller.auto_publish: true`, each run copies `business-plan.md`, `build-report.md`, and `metadata.json` into a dated subfolder. Collaborators do not need the Controller UI.

## License

MIT : see [LICENSE](LICENSE). Copyright Richard Balius, 2026.