"""Local page to copy the monetization chatbot prompt.

Shown after a run when Anthropic isn't available (or the API call failed).
Reuses the selection web host/port. Blocks until the user clicks Done or the
configured timeout elapses so scheduled nightly runs don't hang forever.
"""

from __future__ import annotations

import html
import threading
import time
import webbrowser
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from star_harvester.config import AppContext
from star_harvester.discover import Repo


def _template_path() -> Path:
    return Path(__file__).resolve().parents[2] / "web" / "prompt.html"


def _render_page(
    repo: Repo,
    prompt: str,
    reason: str,
    output_hint: str,
) -> str:
    template = _template_path().read_text(encoding="utf-8")
    return (
        template.replace("{{REPO_NAME}}", html.escape(repo.full_name))
        .replace("{{REPO_URL}}", html.escape(repo.html_url))
        .replace("{{REASON}}", html.escape(reason))
        .replace("{{PROMPT}}", html.escape(prompt))
        .replace("{{OUTPUT_HINT}}", html.escape(output_hint))
    )


def _done_page() -> str:
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<title>Done</title>"
        "<style>body{font-family:sans-serif;background:#0d1117;color:#e6edf3;"
        "padding:3rem;text-align:center}</style></head><body>"
        "<h1>Got it</h1>"
        "<p>You can close this tab. Star Harvester is finishing up.</p>"
        "</body></html>"
    )


def show_prompt(
    ctx: AppContext,
    repo: Repo,
    prompt: str,
    reason: str,
    output_hint: str,
) -> None:
    """Open a local copy page; return when Done is clicked or timeout hits."""
    cfg = ctx.config.selection
    timeout_s = max(30, cfg.prompt_page_timeout_seconds)
    deadline = datetime.now() + timedelta(seconds=timeout_s)
    page_html = _render_page(repo, prompt, reason, output_hint)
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
            parsed = urlparse(self.path)
            if parsed.path in ("/", "/index.html", "/prompt"):
                self._send(page_html)
            else:
                self._send("<h1>Not found</h1>", status=404)

        def do_POST(self):
            parsed = urlparse(self.path)
            if parsed.path != "/done":
                self._send("<h1>Not found</h1>", status=404)
                return
            done.set()
            self._send(_done_page())

    httpd = ThreadingHTTPServer((cfg.web_host, cfg.web_port), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    url = f"http://{cfg.web_host}:{cfg.web_port}/"
    print(f"[prompt] Copy page available at {url} (timeout {timeout_s}s)")
    if cfg.open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    try:
        while not done.is_set() and datetime.now() < deadline:
            time.sleep(cfg.poll_interval_seconds)
        if not done.is_set():
            print("[prompt] Timed out waiting for Done; continuing.")
    finally:
        httpd.shutdown()
        httpd.server_close()
