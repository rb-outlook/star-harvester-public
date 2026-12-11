"""History tab: what got installed (or skipped) each night.

Reads output/<owner>__<repo>/metadata.json (one per processed repo, written by
pipeline.run_once) plus state/skips.json (nights the user hit Skip) and merges
them into one newest-first timeline for display on the shortlist page.
"""

from __future__ import annotations

import html
import json
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote

from star_harvester import queue as queue_mod
from star_harvester.config import AppContext


@dataclass
class HistoryEntry:
    at: str  # ISO timestamp, used for sorting and display
    kind: str  # "run" | "skip"
    full_name: str | None = None
    html_url: str | None = None
    stars: int | None = None
    language: str | None = None
    decided_by: str | None = None
    build_status: str | None = None  # "success" | "failed" | "skipped" | None
    output_rel: str | None = None
    plan_uri: str | None = None  # same-origin /plan/<folder> link, if business-plan.md exists


def _load_run_entries(ctx: AppContext) -> list[HistoryEntry]:
    entries: list[HistoryEntry] = []
    if not ctx.output_dir.exists():
        return entries
    for folder in ctx.output_dir.iterdir():
        if not folder.is_dir():
            continue
        plan_path = folder / "business-plan.md"
        plan_uri = f"/plan/{quote(folder.name)}" if plan_path.exists() else None

        meta_path = folder / "metadata.json"
        if not meta_path.exists():
            entries.append(
                HistoryEntry(at="", kind="run", full_name=folder.name, plan_uri=plan_uri)
            )
            continue
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            entries.append(
                HistoryEntry(at="", kind="run", full_name=folder.name, plan_uri=plan_uri)
            )
            continue
        repo = data.get("repo") or {}
        build = data.get("build") or {}
        build_status = (
            "skipped" if not build.get("attempted")
            else ("success" if build.get("success") else "failed")
        )
        entries.append(
            HistoryEntry(
                at=data.get("processed_at") or "",
                kind="run",
                full_name=repo.get("full_name") or folder.name,
                html_url=repo.get("html_url"),
                stars=repo.get("stars"),
                language=repo.get("language"),
                decided_by=data.get("decided_by"),
                build_status=build_status,
                output_rel=folder.name,
                plan_uri=plan_uri,
            )
        )
    return entries


def _load_skip_entries(ctx: AppContext) -> list[HistoryEntry]:
    return [HistoryEntry(at=ts, kind="skip") for ts in queue_mod.load_skips(ctx)]


def load_history(ctx: AppContext) -> list[HistoryEntry]:
    """Newest-first timeline of every processed or skipped night."""
    entries = _load_run_entries(ctx) + _load_skip_entries(ctx)
    entries.sort(key=lambda e: e.at, reverse=True)
    return entries


def _humanize(iso_ts: str) -> str:
    if not iso_ts:
        return "unknown date"
    try:
        ts = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
    except ValueError:
        return iso_ts[:19]
    return ts.strftime("%Y-%m-%d %H:%M")


_STATUS_COLOR = {
    "success": "#3fb950",
    "failed": "#f85149",
    "skipped": "#8b949e",
}


def _render_entry(entry: HistoryEntry) -> str:
    when = html.escape(_humanize(entry.at))

    if entry.kind == "skip":
        return (
            '<div class="hist-row hist-skip">'
            f'<span class="hist-date">{when}</span>'
            '<span class="hist-name">Skipped &mdash; nothing chosen</span>'
            "</div>"
        )

    name = html.escape(entry.full_name or "unknown")
    name_html = name
    if entry.html_url:
        url = html.escape(entry.html_url)
        name_html = f'<a href="{url}" target="_blank" rel="noopener">{name}</a>'

    badges = []
    if entry.stars is not None:
        badges.append(f'<span class="badge">&#9733; {entry.stars:,}</span>')
    if entry.language:
        badges.append(f'<span class="badge">{html.escape(entry.language)}</span>')
    if entry.decided_by:
        badges.append(f'<span class="badge">by {html.escape(entry.decided_by)}</span>')
    if entry.build_status:
        color = _STATUS_COLOR.get(entry.build_status, "#8b949e")
        badges.append(
            f'<span class="badge" style="border-color:{color};color:{color}">'
            f"build {html.escape(entry.build_status)}</span>"
        )

    plan_link = ""
    if entry.plan_uri:
        uri = html.escape(entry.plan_uri)
        plan_link = f'<a class="hist-plan" href="{uri}" target="_blank" rel="noopener">Prompt / Plan</a>'

    return (
        '<div class="hist-row">'
        f'<span class="hist-date">{when}</span>'
        f'<span class="hist-name">{name_html}</span>'
        f'<span class="hist-badges">{"".join(badges)}</span>'
        f"{plan_link}"
        "</div>"
    )


def render_history_content(entries: list[HistoryEntry]) -> str:
    if not entries:
        return '<div class="panel-note">No runs yet.</div>'
    rows = "\n".join(_render_entry(e) for e in entries)
    return f'<div class="hist-list">{rows}</div>'
