"""Nightly orchestrator: discover -> firewall/dedup -> shortlist -> select ->
clone -> detect -> build -> report -> plan -> persist.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta

from star_harvester import build as build_mod
from star_harvester import clone as clone_mod
from star_harvester import detect as detect_mod
from star_harvester import discover as discover_mod
from star_harvester import plan as plan_mod
from star_harvester import prompt_page as prompt_page_mod
from star_harvester import publish as publish_mod
from star_harvester import queue as queue_mod
from star_harvester import report as report_mod
from star_harvester import select as select_mod
from star_harvester.config import AppContext
from star_harvester.firewall import block_reason, filter_allowed


@dataclass
class RunResult:
    repo_full_name: str
    decided_by: str
    build_status: str
    output_dir: str


def _cutoff_datetime(ctx: AppContext, override_seconds: int | None) -> datetime:
    now = datetime.now()
    if override_seconds is not None:
        return now + timedelta(seconds=override_seconds)
    hh, mm = (int(x) for x in ctx.config.selection.cutoff_time.split(":"))
    cutoff = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if cutoff <= now:
        # Already past today's cutoff; give a short grace window instead of skipping.
        cutoff = now + timedelta(seconds=max(30, ctx.config.selection.poll_interval_seconds))
    return cutoff


def build_shortlist(ctx: AppContext):
    """Discover, firewall-filter, dedup, and return the shortlist of repos."""
    candidates = discover_mod.search_trending(ctx)
    allowed, blocked = filter_allowed(candidates, ctx)
    for repo, reason in blocked:
        print(f"[firewall] skipped {repo.full_name}: {reason}")
    unseen = queue_mod.filter_unseen(ctx, allowed)
    if ctx.config.discovery.require_english_description:
        unseen = discover_mod.filter_english(ctx, unseen, ctx.config.selection.readme_chars)
    shortlist = unseen[: ctx.config.discovery.shortlist_size]
    queue_mod.record_shortlist(ctx, shortlist)
    return shortlist


def run_once(
    ctx: AppContext,
    cutoff_override_seconds: int | None = None,
    forced_repo: str | None = None,
) -> RunResult:
    ctx.ensure_dirs()

    if forced_repo:
        repo = discover_mod.fetch_repo(ctx, forced_repo)
        reason = block_reason(repo, ctx)
        if reason:
            raise PermissionError(f"Refusing firewalled repo {repo.full_name}: {reason}")
        shortlist = [repo]
        queue_mod.record_shortlist(ctx, shortlist)
        print(f"[pipeline] Forced shortlist: {repo.full_name}")
    else:
        shortlist = build_shortlist(ctx)
        if not shortlist:
            raise RuntimeError(
                "No eligible repos after firewall/dedup filtering. "
                "Loosen discovery filters in config.yaml or clear state/seen.json."
            )

    cutoff = _cutoff_datetime(ctx, cutoff_override_seconds)
    selection = select_mod.run_selection(shortlist, cutoff, ctx)
    if selection.decided_by == "skip":
        print("[pipeline] Skipped for tonight; no repo processed.")
        queue_mod.record_skip(ctx)
        return RunResult(
            repo_full_name="",
            decided_by="skip",
            build_status="skipped_by_user",
            output_dir="",
        )
    repo = selection.repo
    print(f"[pipeline] Selected {repo.full_name} (by {selection.decided_by})")

    clone_path = clone_mod.clone_repo(ctx, repo)
    stack = detect_mod.detect_stack(clone_path)
    print(f"[pipeline] Detected stack: {stack.kind}")

    tag = "starharvester/" + repo.full_name.replace("/", "__").lower()
    build_result = build_mod.run_build(ctx, clone_path, stack, tag)
    print(f"[pipeline] Build: attempted={build_result.attempted} success={build_result.success}")

    build_report = report_mod.render_build_report(repo, selection, stack, build_result)
    plan = plan_mod.generate_plan(ctx, repo, clone_path, stack, build_result)

    out_dir = ctx.output_dir / repo.full_name.replace("/", "__")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "build-report.md").write_text(build_report, encoding="utf-8")
    (out_dir / "business-plan.md").write_text(plan.markdown, encoding="utf-8")

    if plan.paste_prompt:
        relative = out_dir.relative_to(ctx.root) if out_dir.is_relative_to(ctx.root) else out_dir
        prompt_page_mod.show_prompt(
            ctx,
            repo,
            plan.paste_prompt,
            plan.reason or "Paste this prompt into your chatbot.",
            output_hint=f"{relative}/business-plan.md",
        )

    build_status = (
        "skipped" if not build_result.attempted
        else ("success" if build_result.success else "failed")
    )
    metadata = {
        "processed_at": datetime.now().isoformat(),
        "repo": {
            "full_name": repo.full_name,
            "html_url": repo.html_url,
            "stars": repo.stargazers_count,
            "language": repo.language,
            "license_spdx": repo.license_spdx,
        },
        "decided_by": selection.decided_by,
        "shortlist": [r.full_name for r in shortlist],
        "stack": stack.kind,
        "build": {
            "attempted": build_result.attempted,
            "success": build_result.success,
            "method": build_result.method,
            "exit_code": build_result.exit_code,
            "duration_s": build_result.duration_s,
        },
        "clone_path": str(clone_path),
    }
    (out_dir / "metadata.json").write_text(
        json.dumps(metadata, indent=2), encoding="utf-8"
    )

    queue_mod.mark_seen(ctx, repo.full_name)

    if ctx.config.controller.auto_publish and publish_mod.publish_dir(ctx):
        published = publish_mod.publish_output(ctx, out_dir)
        print(f"[publish] {published.message}")

    return RunResult(
        repo_full_name=repo.full_name,
        decided_by=selection.decided_by,
        build_status=build_status,
        output_dir=str(out_dir),
    )
