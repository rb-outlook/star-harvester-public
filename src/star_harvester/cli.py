"""Command-line interface for Star Harvester."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from star_harvester import controller as controller_mod
from star_harvester import producthunt as ph_mod
from star_harvester import publish as publish_mod
from star_harvester import select as select_mod
from star_harvester.config import load_config
from star_harvester.discover import search_trending
from star_harvester.firewall import filter_allowed
from star_harvester.pipeline import build_shortlist, run_once
from star_harvester import queue as queue_mod

app = typer.Typer(add_completion=False, help="Nightly trending-repo harvester.")
controller_app = typer.Typer(
    add_completion=False,
    help="SH Controller: local readiness console and publish helpers.",
)
app.add_typer(controller_app, name="controller")
console = Console()


def _ctx(root: Optional[Path]):
    return load_config(root)


@app.command("run-once")
def run_once_cmd(
    root: Optional[Path] = typer.Option(None, help="Project root (defaults to repo root)."),
    cutoff_in: Optional[int] = typer.Option(
        None, help="Override cutoff to now + N seconds (for testing the gate)."
    ),
    repo: Optional[str] = typer.Option(
        None,
        help="Skip discovery; use this GitHub owner/name (or URL) as the shortlist.",
    ),
):
    """Run one full nightly cycle: shortlist -> select -> clone -> build -> plan."""
    ctx = _ctx(root)
    result = run_once(ctx, cutoff_override_seconds=cutoff_in, forced_repo=repo)
    if result.decided_by == "skip":
        console.print("[yellow]Skipped[/yellow]: no repo processed tonight.")
        return
    console.print(
        f"[green]Done[/green] {result.repo_full_name} "
        f"(by {result.decided_by}, build={result.build_status})"
    )
    console.print(f"Output: {result.output_dir}")


@app.command("discover")
def discover_cmd(
    root: Optional[Path] = typer.Option(None),
    show_blocked: bool = typer.Option(False, help="Also list firewall-blocked repos."),
):
    """Show the current trending candidate pool (no cloning)."""
    ctx = _ctx(root)
    candidates = search_trending(ctx)
    allowed, blocked = filter_allowed(candidates, ctx)

    table = Table(title="Trending candidates (allowed)")
    table.add_column("#", justify="right")
    table.add_column("Repo")
    table.add_column("Stars", justify="right")
    table.add_column("Lang")
    table.add_column("License")
    for i, repo in enumerate(allowed, 1):
        table.add_row(
            str(i), repo.full_name, f"{repo.stargazers_count:,}",
            repo.language or "-", repo.license_spdx or "-",
        )
    console.print(table)

    if show_blocked and blocked:
        console.print("[red]Firewall-blocked:[/red]")
        for repo, reason in blocked:
            console.print(f"  - {repo.full_name}: {reason}")


@app.command("shortlist")
def shortlist_cmd(root: Optional[Path] = typer.Option(None)):
    """Show tonight's shortlist (after firewall + dedup)."""
    ctx = _ctx(root)
    shortlist = build_shortlist(ctx)
    table = Table(title="Tonight's shortlist")
    table.add_column("#", justify="right")
    table.add_column("Repo")
    table.add_column("Stars", justify="right")
    table.add_column("Lang")
    for i, repo in enumerate(shortlist, 1):
        table.add_row(str(i), repo.full_name, f"{repo.stargazers_count:,}", repo.language or "-")
    console.print(table)


def _write_shortlist_html(
    ctx,
    *,
    live: bool,
    static: bool,
    output: Path,
) -> None:
    if live:
        candidates = build_shortlist(ctx)
        if not candidates:
            console.print("[yellow]No live shortlist available; using fixtures.[/yellow]")
            candidates = select_mod.fixture_repos()
        elif ctx.config.selection.show_readme:
            from star_harvester import discover as discover_mod

            discover_mod.enrich_with_readme(
                ctx, candidates, ctx.config.selection.readme_chars
            )
    else:
        candidates = select_mod.fixture_repos()

    ph_products = []
    ph_status = "disabled"
    if ctx.config.producthunt.enable:
        ph_products, ph_status = ph_mod.fetch_top(ctx)

    cutoff_cfg = ctx.config.selection.cutoff_time
    hour, minute = (int(x) for x in cutoff_cfg.split(":"))
    cutoff = datetime.now().replace(hour=hour, minute=minute, second=0, microsecond=0)
    if cutoff <= datetime.now():
        cutoff += timedelta(days=1)

    page_html = select_mod.render_shortlist_page(
        candidates, cutoff, ctx, ph_products, ph_status
    )
    if static:
        plans_dir = ctx.root / "plans"
        exported = select_mod.export_static_plans(ctx, plans_dir)
        page_html = select_mod.patch_plan_links_for_static(page_html)
        page_html = select_mod.patch_for_static_hosting(page_html)
        console.print(f"[dim]Exported {exported} plan page(s) to {plans_dir}[/dim]")

    out_path = output if output.is_absolute() else ctx.root / output
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(page_html, encoding="utf-8")
    console.print(f"[green]Wrote[/green] {out_path}")


@app.command("preview-shortlist")
def preview_shortlist_cmd(
    root: Optional[Path] = typer.Option(None),
    live: bool = typer.Option(
        False, help="Use live shortlist from GitHub instead of fixture data."
    ),
    static: bool = typer.Option(
        False, help="Strip Choose/Skip forms for static hosting (Hostinger, etc.)."
    ),
    output: Optional[Path] = typer.Option(
        None, help="Write HTML to this path (default: web/preview-shortlist.html)."
    ),
):
    """Write web/preview-shortlist.html from fixture or live shortlist data."""
    ctx = _ctx(root)
    out_path = output or Path("web/preview-shortlist.html")
    _write_shortlist_html(ctx, live=live, static=static, output=out_path)
    if output is None:
        console.print("Open http://127.0.0.1:8765/preview-shortlist.html (serve web/ first)")


@app.command("build-static-site")
def build_static_site_cmd(
    root: Optional[Path] = typer.Option(None),
    live: bool = typer.Option(True, help="Use live shortlist data (needs .env tokens)."),
):
    """Build index.html at repo root for Hostinger / static Git deploy."""
    ctx = _ctx(root)
    _write_shortlist_html(ctx, live=live, static=True, output=Path("index.html"))
    console.print("[dim]Push to Git or redeploy on Hostinger to publish.[/dim]")


def _run_controller(root: Optional[Path], no_web: bool) -> None:
    ctx = _ctx(root)
    report = controller_mod.run_checks(ctx)
    controller_mod.print_report(report, console)
    if not no_web and ctx.config.controller.open_browser:
        controller_mod.show_web(ctx, report)
    raise typer.Exit(code=1 if report.has_failures else 0)


@controller_app.callback(invoke_without_command=True)
def controller_cmd(
    ctx: typer.Context,
    root: Optional[Path] = typer.Option(None, help="Project root."),
    no_web: bool = typer.Option(False, help="CLI report only; do not open the web UI."),
):
    """SH Controller: installed tooling, smoke tests, controls, recent runs."""
    if ctx.invoked_subcommand is not None:
        return
    _run_controller(root, no_web)


@controller_app.command("publish")
def controller_publish_cmd(
    root: Optional[Path] = typer.Option(None),
    run_dir: Optional[Path] = typer.Option(
        None, help="Specific output/<owner>__<repo> folder (default: latest)."
    ),
):
    """Copy the latest (or given) run's docs into paths.publish_dir."""
    ctx = _ctx(root)
    source = run_dir
    if source is not None and not source.is_absolute():
        source = ctx.root / source
    result = publish_mod.publish_output(ctx, source)
    if result.ok:
        console.print(f"[green]{result.message}[/green]")
    else:
        console.print(f"[yellow]{result.message}[/yellow]")
        raise typer.Exit(code=1)


@app.command("status")
def status_cmd(
    root: Optional[Path] = typer.Option(None),
    no_web: bool = typer.Option(True, help="Kept for compatibility; status is CLI-only."),
):
    """Alias for SH Controller (CLI report only)."""
    _ = no_web
    ctx = _ctx(root)
    report = controller_mod.run_checks(ctx)
    controller_mod.print_report(report, console)
    # Keep a one-line legacy summary for scripts that grepped the old output.
    seen = queue_mod.load_seen(ctx)
    console.print(f"[dim]seen={len(seen)} output={ctx.output_dir}[/dim]")
    raise typer.Exit(code=1 if report.has_failures else 0)


if __name__ == "__main__":
    app()
