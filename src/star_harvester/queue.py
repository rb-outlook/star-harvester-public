"""Dedup state so each night processes a distinct repo.

seen.json records every repo we have already processed. queue.json stores the
most recent shortlist snapshot for debugging/inspection.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from star_harvester.config import AppContext
from star_harvester.discover import Repo


def _seen_path(ctx: AppContext):
    return ctx.state_dir / "seen.json"


def _queue_path(ctx: AppContext):
    return ctx.state_dir / "queue.json"


def _skips_path(ctx: AppContext):
    return ctx.state_dir / "skips.json"


def record_skip(ctx: AppContext) -> None:
    """Log a night where the user skipped without picking anything, so the
    history tab shows it even though no output/<owner>__<repo> folder exists."""
    ctx.ensure_dirs()
    path = _skips_path(ctx)
    skips: list[str] = []
    if path.exists():
        try:
            skips = json.loads(path.read_text(encoding="utf-8")).get("skips", [])
        except (json.JSONDecodeError, OSError):
            skips = []
    skips.append(datetime.now(timezone.utc).isoformat())
    path.write_text(
        json.dumps({"skips": skips}, indent=2), encoding="utf-8"
    )


def load_skips(ctx: AppContext) -> list[str]:
    path = _skips_path(ctx)
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("skips", [])
    except (json.JSONDecodeError, OSError):
        return []


def load_seen(ctx: AppContext) -> set[str]:
    path = _seen_path(ctx)
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return set()
    return set(data.get("seen", []))


def is_seen(ctx: AppContext, full_name: str) -> bool:
    return full_name in load_seen(ctx)


def mark_seen(ctx: AppContext, full_name: str) -> None:
    ctx.ensure_dirs()
    seen = load_seen(ctx)
    seen.add(full_name)
    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "seen": sorted(seen),
    }
    _seen_path(ctx).write_text(json.dumps(payload, indent=2), encoding="utf-8")


def filter_unseen(ctx: AppContext, repos: list[Repo]) -> list[Repo]:
    seen = load_seen(ctx)
    return [r for r in repos if r.full_name not in seen]


def record_shortlist(ctx: AppContext, repos: list[Repo]) -> None:
    ctx.ensure_dirs()
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "shortlist": [
            {
                "full_name": r.full_name,
                "stars": r.stargazers_count,
                "language": r.language,
                "html_url": r.html_url,
            }
            for r in repos
        ],
    }
    _queue_path(ctx).write_text(json.dumps(payload, indent=2), encoding="utf-8")
