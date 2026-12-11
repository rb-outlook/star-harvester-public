"""SH Controller: local readiness, smoke tests, controls, and recent activity.

On-demand only (CLI + optional 127.0.0.1 web). Never prints secret values.
Collaborators use the shared publish folder, not this controller.
"""

from __future__ import annotations

import html
import json
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import httpx
from rich.console import Console
from rich.table import Table

from star_harvester import __version__
from star_harvester import build as build_mod
from star_harvester import producthunt as ph_mod
from star_harvester import publish as publish_mod
from star_harvester import queue as queue_mod
from star_harvester.config import AppContext

TASK_NAME = "StarHarvester-Nightly"
Status = str  # pass | warn | fail


@dataclass
class Check:
    name: str
    status: Status
    detail: str
    fix: str | None = None


@dataclass
class ControllerReport:
    installed: list[Check] = field(default_factory=list)
    smoke: list[Check] = field(default_factory=list)
    needs_work: list[str] = field(default_factory=list)
    controls: list[tuple[str, str]] = field(default_factory=list)
    recent: list[str] = field(default_factory=list)

    @property
    def has_failures(self) -> bool:
        return any(c.status == "fail" for c in (*self.installed, *self.smoke))


def _check(name: str, status: Status, detail: str, fix: str | None = None) -> Check:
    return Check(name=name, status=status, detail=detail, fix=fix)


def _python_check() -> Check:
    ver = sys.version.split()[0]
    ok = sys.version_info >= (3, 11)
    return _check(
        "Python",
        "pass" if ok else "fail",
        ver,
        None if ok else "Install Python 3.11+",
    )


def _venv_check(ctx: AppContext) -> Check:
    venv_py = ctx.root / ".venv" / "Scripts" / "python.exe"
    if venv_py.exists():
        return _check("venv", "pass", str(venv_py))
    return _check(
        "venv",
        "warn",
        "`.venv` not found",
        "py -3.11 -m venv .venv && .\\.venv\\Scripts\\python.exe -m pip install -e .",
    )


def _package_check() -> Check:
    return _check("star-harvester", "pass", f"importable v{__version__}")


def _which_check(name: str, binary: str, fix: str) -> Check:
    path = shutil.which(binary)
    if path:
        return _check(name, "pass", path)
    return _check(name, "fail", f"{binary} not on PATH", fix)


def _docker_cli_check() -> Check:
    binary = build_mod.docker_bin()
    if binary:
        return _check("Docker CLI", "pass", binary)
    return _check(
        "Docker CLI",
        "fail",
        "docker not found on PATH or in Program Files",
        "Install Docker Desktop (scripts/install-docker.ps1)",
    )


def _docker_engine_check(ctx: AppContext) -> Check:
    if not ctx.config.build.enable_docker:
        return _check("Docker engine", "warn", "build.enable_docker is false")
    if build_mod.docker_bin() is None:
        return _check(
            "Docker engine",
            "fail",
            "docker CLI missing",
            "Install Docker Desktop",
        )
    if build_mod.docker_available():
        return _check("Docker engine", "pass", "docker info ok")
    return _check(
        "Docker engine",
        "fail",
        "docker info failed",
        "Start Docker Desktop and wait until it is running",
    )


def _dirs_check(ctx: AppContext) -> Check:
    try:
        ctx.ensure_dirs()
        logs = ctx.root / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        return _check(
            "Runtime dirs",
            "pass",
            f"state, output, work, logs under {ctx.root}",
        )
    except OSError as exc:
        return _check("Runtime dirs", "fail", str(exc), "Fix folder permissions")


def _env_file_check(ctx: AppContext) -> Check:
    path = ctx.root / ".env"
    if path.exists():
        return _check(".env", "pass", "present (values not shown)")
    return _check(
        ".env",
        "warn",
        "missing",
        "Copy .env.example to .env and paste keys from Proton Pass",
    )


def _github_smoke(ctx: AppContext) -> Check:
    if not ctx.secrets.github_token:
        return _check(
            "GitHub API",
            "fail",
            "GITHUB_TOKEN not set",
            "Create a fine-grained PAT (public repos) and set GITHUB_TOKEN in .env",
        )
    try:
        with httpx.Client(timeout=15) as client:
            resp = client.get(
                "https://api.github.com/rate_limit",
                headers={
                    "Authorization": f"Bearer {ctx.secrets.github_token}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                    "User-Agent": "star-harvester",
                },
            )
        if resp.status_code != 200:
            return _check(
                "GitHub API",
                "fail",
                f"HTTP {resp.status_code}",
                "Check GITHUB_TOKEN scopes / expiry",
            )
        remaining = (
            ((resp.json() or {}).get("resources") or {}).get("search") or {}
        ).get("remaining")
        detail = "authenticated"
        if remaining is not None:
            detail = f"search remaining={remaining}"
        return _check("GitHub API", "pass", detail)
    except httpx.HTTPError as exc:
        return _check("GitHub API", "fail", str(exc), "Check network / token")


def _producthunt_smoke(ctx: AppContext) -> Check:
    if not ctx.config.producthunt.enable:
        return _check("Product Hunt", "warn", "producthunt.enable is false")
    key = ctx.secrets.producthunt_api_key
    secret = ctx.secrets.producthunt_api_secret
    if not key or not secret:
        return _check(
            "Product Hunt",
            "warn",
            "API key/secret not set (optional)",
            "Set PRODUCTHUNT_API_KEY and PRODUCTHUNT_API_SECRET in .env",
        )
    try:
        ph_mod._client_credentials_token(key, secret)
        return _check("Product Hunt", "pass", "client_credentials token ok")
    except (httpx.HTTPError, RuntimeError) as exc:
        return _check(
            "Product Hunt",
            "fail",
            str(exc),
            "Verify Product Hunt API key/secret",
        )


def _openai_check(ctx: AppContext) -> Check:
    if ctx.secrets.openai_api_key:
        return _check("OpenAI", "pass", "OPENAI_API_KEY set")
    return _check(
        "OpenAI",
        "warn",
        "not set : manual prompt-page mode",
        "Optional: set OPENAI_API_KEY, or paste prompts from the copy page",
    )


def _port_check(host: str, port: int, label: str) -> Check:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, port))
        return _check(label, "pass", f"{host}:{port} free")
    except OSError:
        return _check(
            label,
            "warn",
            f"{host}:{port} in use",
            "Close the other process or change the port in config.yaml",
        )
    finally:
        sock.close()


def _scheduled_task_check() -> Check:
    try:
        result = subprocess.run(
            ["schtasks", "/Query", "/TN", TASK_NAME],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return _check("Nightly task", "warn", str(exc))
    if result.returncode == 0:
        return _check("Nightly task", "pass", f"{TASK_NAME} registered")
    return _check(
        "Nightly task",
        "warn",
        "not registered",
        "powershell -ExecutionPolicy Bypass -File .\\scripts\\register-task.ps1",
    )


def _publish_check(ctx: AppContext) -> Check:
    dest = publish_mod.publish_dir(ctx)
    if dest is None:
        return _check(
            "Shared publish folder",
            "warn",
            "paths.publish_dir not set (placeholder)",
            "Set paths.publish_dir to a synced team folder (see README)",
        )
    if dest.exists() and dest.is_dir():
        try:
            dest.joinpath(".sh-write-test").write_text("ok", encoding="utf-8")
            dest.joinpath(".sh-write-test").unlink(missing_ok=True)
            return _check("Shared publish folder", "pass", str(dest))
        except OSError as exc:
            return _check(
                "Shared publish folder",
                "fail",
                f"not writable: {exc}",
                "Fix OneDrive sync / folder permissions",
            )
    return _check(
        "Shared publish folder",
        "warn",
        f"path set but missing: {dest}",
        "Create the folder or finish OneDrive sync, then re-run controller",
    )


def _controls(ctx: AppContext) -> list[tuple[str, str]]:
    d = ctx.config.discovery
    s = ctx.config.selection
    b = ctx.config.build
    p = ctx.config.producthunt
    llm = ctx.config.llm
    seen = queue_mod.load_seen(ctx)
    pub = publish_mod.publish_dir(ctx)
    langs = ", ".join(d.languages) if d.languages else "(any)"
    return [
        ("discovery.min_stars", str(d.min_stars)),
        ("discovery.days", str(d.days)),
        ("discovery.languages", langs),
        ("discovery.shortlist_size", str(d.shortlist_size)),
        ("selection.shortlist_time", s.shortlist_time),
        ("selection.cutoff_time", s.cutoff_time),
        ("selection.web_port", str(s.web_port)),
        ("controller.web_port", str(ctx.config.controller.web_port)),
        ("build.enable_docker", str(b.enable_docker)),
        ("build.memory/cpus/timeout", f"{b.memory} / {b.cpus} / {b.timeout_seconds}s"),
        ("producthunt.enable/limit/order", f"{p.enable} / {p.limit} / {p.order}"),
        ("llm.model", llm.model),
        ("llm.mode", "OpenAI API" if ctx.secrets.openai_api_key else "paste-prompt page"),
        ("paths.publish_dir", str(pub) if pub else "(unset)"),
        ("controller.auto_publish", str(ctx.config.controller.auto_publish)),
        ("dedup.seen_count", str(len(seen))),
        ("dedup.hint", "Clear state/seen.json to reconsider a past repo"),
    ]


def _recent_activity(ctx: AppContext) -> list[str]:
    lines: list[str] = []
    logs = ctx.root / "logs"
    if logs.exists():
        log_files = sorted(logs.glob("run-*.log"), reverse=True)
        if log_files:
            latest = log_files[0]
            tail = ""
            try:
                text = latest.read_text(encoding="utf-8", errors="replace").strip().splitlines()
                if text:
                    tail = text[-1][:120]
            except OSError:
                pass
            lines.append(f"log: {latest.name}" + (f": {tail}" if tail else ""))
        else:
            lines.append("log: none yet")
    else:
        lines.append("log: logs/ not created yet")

    if not ctx.output_dir.exists():
        lines.append("runs: no output/ yet")
        return lines

    runs: list[tuple[str, Path]] = []
    for folder in ctx.output_dir.iterdir():
        if not folder.is_dir():
            continue
        meta = folder / "metadata.json"
        stamp = ""
        if meta.exists():
            try:
                stamp = json.loads(meta.read_text(encoding="utf-8")).get("processed_at") or ""
            except (json.JSONDecodeError, OSError):
                stamp = ""
        runs.append((stamp, folder))
    runs.sort(key=lambda x: x[0], reverse=True)
    for stamp, folder in runs[:5]:
        summary = folder.name
        meta_path = folder / "metadata.json"
        if meta_path.exists():
            try:
                data = json.loads(meta_path.read_text(encoding="utf-8"))
                build = data.get("build") or {}
                status = (
                    "skipped"
                    if not build.get("attempted")
                    else ("ok" if build.get("success") else "failed")
                )
                summary = (
                    f"{data.get('repo', {}).get('full_name', folder.name)} "
                    f"by={data.get('decided_by')} build={status} at={stamp[:19]}"
                )
            except (json.JSONDecodeError, OSError):
                pass
        lines.append(f"run: {summary}")
    if len(runs) == 0:
        lines.append("runs: none yet")
    return lines


def run_checks(ctx: AppContext) -> ControllerReport:
    host = ctx.config.selection.web_host
    installed = [
        _python_check(),
        _venv_check(ctx),
        _package_check(),
        _which_check("git", "git", "Install Git for Windows"),
        _docker_cli_check(),
        _docker_engine_check(ctx),
        _dirs_check(ctx),
    ]
    smoke = [
        _env_file_check(ctx),
        _github_smoke(ctx),
        _producthunt_smoke(ctx),
        _openai_check(ctx),
        _port_check(host, ctx.config.selection.web_port, "Selection port"),
        _port_check(host, ctx.config.controller.web_port, "Controller port"),
        _scheduled_task_check(),
        _publish_check(ctx),
    ]
    needs: list[str] = []
    for check in (*installed, *smoke):
        if check.status in {"fail", "warn"} and check.fix:
            needs.append(f"[{check.status}] {check.name}: {check.fix}")
    return ControllerReport(
        installed=installed,
        smoke=smoke,
        needs_work=needs,
        controls=_controls(ctx),
        recent=_recent_activity(ctx),
    )


def print_report(report: ControllerReport, console: Console | None = None) -> None:
    console = console or Console()

    def section(title: str, checks: list[Check]) -> None:
        table = Table(title=title, show_header=True, header_style="bold")
        table.add_column("Status", width=6)
        table.add_column("Check")
        table.add_column("Detail")
        for c in checks:
            color = {"pass": "green", "warn": "yellow", "fail": "red"}.get(c.status, "white")
            table.add_row(f"[{color}]{c.status}[/{color}]", c.name, c.detail)
        console.print(table)

    console.print("[bold]SH Controller[/bold] : local only (collaborators use paths.publish_dir)")
    section("Installed", report.installed)
    section("Smoke tests", report.smoke)

    if report.needs_work:
        console.print("\n[bold yellow]Needs work[/bold yellow]")
        for line in report.needs_work:
            console.print(f"  • {line}")
    else:
        console.print("\n[green]Needs work: nothing outstanding[/green]")

    ctrl = Table(title="Controls (edit config.yaml / .env)", show_header=True)
    ctrl.add_column("Knob")
    ctrl.add_column("Value")
    for k, v in report.controls:
        ctrl.add_row(k, v)
    console.print(ctrl)

    console.print("\n[bold]Recent activity[/bold]")
    for line in report.recent:
        console.print(f"  {line}")
    console.print(
        "\n[dim]Edit config.yaml / .env to change knobs; re-run controller to verify.[/dim]"
    )


def _template_path() -> Path:
    return Path(__file__).resolve().parents[2] / "web" / "controller.html"


def _status_class(status: Status) -> str:
    return {"pass": "ok", "warn": "warn", "fail": "fail"}.get(status, "")


def _render_web(report: ControllerReport) -> str:
    template = _template_path().read_text(encoding="utf-8")

    def rows(checks: list[Check]) -> str:
        parts = []
        for c in checks:
            parts.append(
                "<tr>"
                f'<td class="{_status_class(c.status)}">{html.escape(c.status)}</td>'
                f"<td>{html.escape(c.name)}</td>"
                f"<td>{html.escape(c.detail)}</td>"
                "</tr>"
            )
        return "\n".join(parts)

    needs = (
        "<ul>"
        + "".join(f"<li>{html.escape(x)}</li>" for x in report.needs_work)
        + "</ul>"
        if report.needs_work
        else "<p class='ok'>Nothing outstanding.</p>"
    )
    controls = "\n".join(
        f"<tr><td>{html.escape(k)}</td><td><code>{html.escape(v)}</code></td></tr>"
        for k, v in report.controls
    )
    recent = "<ul>" + "".join(f"<li>{html.escape(x)}</li>" for x in report.recent) + "</ul>"

    return (
        template.replace("{{INSTALLED_ROWS}}", rows(report.installed))
        .replace("{{SMOKE_ROWS}}", rows(report.smoke))
        .replace("{{NEEDS_WORK}}", needs)
        .replace("{{CONTROL_ROWS}}", controls)
        .replace("{{RECENT}}", recent)
    )


def show_web(ctx: AppContext, report: ControllerReport) -> None:
    """Serve SH Controller on localhost until Done or timeout."""
    cfg = ctx.config.controller
    host = ctx.config.selection.web_host
    port = cfg.web_port
    timeout_s = max(30, cfg.page_timeout_seconds)
    deadline = datetime.now() + timedelta(seconds=timeout_s)
    page_html = _render_web(report)
    done = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def _send(self, body: str, status: int = 200):
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if urlparse(self.path).path in ("/", "/index.html", "/controller"):
                self._send(page_html)
            else:
                self._send("<h1>Not found</h1>", status=404)

        def do_POST(self):
            if urlparse(self.path).path != "/done":
                self._send("<h1>Not found</h1>", status=404)
                return
            done.set()
            self._send(
                "<!DOCTYPE html><html><body style='font-family:sans-serif;"
                "background:#0d1117;color:#e6edf3;padding:3rem;text-align:center'>"
                "<h1>SH Controller closed</h1><p>You can close this tab.</p></body></html>"
            )

    httpd = ThreadingHTTPServer((host, port), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    url = f"http://{host}:{port}/"
    print(f"[controller] SH Controller at {url} (timeout {timeout_s}s)")
    if cfg.open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        while not done.is_set() and datetime.now() < deadline:
            time.sleep(ctx.config.selection.poll_interval_seconds)
        if not done.is_set():
            print("[controller] Timed out; continuing.")
    finally:
        httpd.shutdown()
        httpd.server_close()
