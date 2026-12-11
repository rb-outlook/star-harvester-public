"""Render the build report markdown."""

from __future__ import annotations

from datetime import datetime, timezone

from star_harvester.build import BuildResult
from star_harvester.detect import StackInfo
from star_harvester.discover import Repo
from star_harvester.select import Selection


def _status_line(result: BuildResult) -> str:
    if not result.attempted:
        return "SKIPPED"
    if result.success:
        return "SUCCESS"
    return "FAILED"


def render_build_report(
    repo: Repo, selection: Selection, stack: StackInfo, result: BuildResult
) -> str:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"# Build Report - {repo.full_name}",
        "",
        f"- Generated: {now}",
        f"- Repo: [{repo.full_name}]({repo.html_url})",
        f"- Stars: {repo.stargazers_count:,}",
        f"- Language: {repo.language or 'n/a'}",
        f"- License: {repo.license_spdx or 'none/unknown'}",
        f"- Selected by: {selection.decided_by}",
        "",
        "## Detected stack",
        f"- Kind: `{stack.kind}`",
        f"- Base image: `{stack.base_image or 'n/a'}`",
        f"- Markers: {', '.join(stack.markers) if stack.markers else 'none'}",
        f"- Build command: `{stack.build_command or 'n/a'}`",
    ]
    if stack.notes:
        lines.append(f"- Notes: {stack.notes}")

    lines += [
        "",
        "## Build attempt",
        f"- Status: **{_status_line(result)}**",
        f"- Method: `{result.method}`",
        f"- Exit code: {result.exit_code}",
        f"- Duration: {result.duration_s}s",
    ]
    if result.notes:
        lines.append(f"- Notes: {result.notes}")

    lines += [
        "",
        "## Build log",
        "",
        "```",
        result.log.strip() or "(no output)",
        "```",
        "",
    ]
    return "\n".join(lines)
