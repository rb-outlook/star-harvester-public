"""Nightly selection gate.

Serves the top-N shortlist on a local web page. The user clicks "Choose" to
select a repo; if no choice arrives before the cutoff, the tool auto-picks the
repo with the most stars among the shortlist.
"""

from __future__ import annotations

import html
import json
import re
import threading
import time
import webbrowser
from dataclasses import dataclass
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from star_harvester import discover as discover_mod
from star_harvester import history as history_mod
from star_harvester import producthunt as ph_mod
from star_harvester.config import AppContext
from star_harvester.discover import Repo
from star_harvester.producthunt import PHProduct


@dataclass
class Selection:
    repo: Repo | None
    decided_by: str  # "user" | "auto" | "skip"


def _template_path() -> Path:
    return Path(__file__).resolve().parents[2] / "web" / "shortlist.html"


def _meta_line(repo: Repo, *, featured: bool) -> str:
    lang = html.escape(repo.language or "n/a")
    stars = f"{repo.stargazers_count:,}"
    parts = [f"&#9733; {stars}", lang]
    if featured:
        parts.append(html.escape(repo.license_spdx or "no license"))
    return f'<div class="meta-mono">{" &middot; ".join(parts)}</div>'


def _link_label(url: str) -> str:
    parsed = urlparse(url)
    host = parsed.netloc or parsed.path.split("/")[0]
    if host.startswith("www."):
        host = host[4:]
    return host or url


def _card_desc_text(repo: Repo) -> str:
    """Prefer README excerpt (from GitHub) over the one-line repo description."""
    if repo.readme_excerpt and repo.readme_excerpt.strip():
        return repo.readme_excerpt.strip()
    if repo.description and repo.description.strip():
        return repo.description.strip()
    return "(no description)"


def _render_card(index: int, repo: Repo) -> str:
    featured = index == 0
    desc = html.escape(_card_desc_text(repo))
    desc_class = "desc" if featured else "desc desc--clamp"
    name = html.escape(repo.full_name)
    url = html.escape(repo.html_url)
    heading = "h2" if featured else "h3"
    meta = _meta_line(repo, featured=featured)

    extra_html = ""
    if featured:
        if repo.homepage:
            hp = html.escape(repo.homepage)
            extra_html += (
                f'<div class="homepage"><a href="{hp}" target="_blank" '
                f'rel="noopener">{hp}</a></div>'
            )
        if repo.topics:
            chips = "".join(
                f'<span class="topic">{html.escape(t)}</span>' for t in repo.topics[:4]
            )
            extra_html += f'<div class="topics">{chips}</div>'

    view_link = ""
    if featured:
        view_link = (
            f'<a class="ext" href="{url}" target="_blank" rel="noopener">View</a>'
        )

    return f"""
    <div class="card">
      <div class="card-body">
        <{heading}><a class="repo" href="{url}" target="_blank" rel="noopener">{name}</a></{heading}>
        {meta}
        <p class="{desc_class}">{desc}</p>
        {extra_html}
      </div>
      <div class="actions">
        <form method="POST" action="/choose">
          <input type="hidden" name="index" value="{index}" />
          <button class="choose" type="submit">Choose</button>
        </form>
        {view_link}
      </div>
    </div>
    """


def _render_ph_card(product: PHProduct) -> str:
    name = html.escape(product.name)
    url = html.escape(product.url)
    tagline = html.escape(product.tagline or "(no tagline)")

    thumb = ""
    if product.thumbnail_url:
        thumb = (
            f'<img class="thumb" src="{html.escape(product.thumbnail_url)}" '
            f'alt="" loading="lazy" />'
        )

    meta = (
        f'<div class="meta-mono">&#9650; {product.votes_count:,} votes'
        f" &middot; &#128172; {product.comments_count:,} comments</div>"
    )

    topics_html = ""
    if product.topics:
        chips = "".join(
            f'<span class="topic">{html.escape(t)}</span>' for t in product.topics[:6]
        )
        topics_html = f'<div class="topics">{chips}</div>'

    website_btn = ""
    if product.website:
        label_raw = _link_label(product.website)
        if "producthunt.com" not in label_raw.lower():
            ws = html.escape(product.website)
            label = html.escape(label_raw)
            website_btn = (
                f'<a class="ext" href="{ws}" target="_blank" rel="noopener">{label}</a>'
            )

    return f"""
    <div class="card card--ph">
      <div class="card-body">
        <div class="lead">
          {thumb}
          <div class="lead-text">
            <h2><a class="repo" href="{url}" target="_blank" rel="noopener">{name}</a></h2>
            {meta}
          </div>
        </div>
        <p class="desc desc--clamp">{tagline}</p>
        {topics_html}
      </div>
      <div class="actions">
        <a class="ext" href="{url}" target="_blank" rel="noopener">View on PH</a>
        {website_btn}
      </div>
    </div>
    """


def _render_ph_content(products: list[PHProduct], status: str, ctx: AppContext) -> str:
    if not ctx.config.producthunt.enable:
        return '<div class="panel-note">Product Hunt tab is disabled in config.yaml.</div>'

    if status == "no_token":
        return (
            '<div class="setup">'
            "<h3>Enable the Product Hunt tab</h3>"
            "<p>Set <code>PRODUCTHUNT_API_KEY</code> and "
            "<code>PRODUCTHUNT_API_SECRET</code> in <code>.env</code> to show the "
            "top products here.</p>"
            "<ol>"
            "<li>Create an app at "
            '<a href="https://www.producthunt.com/v2/oauth/applications" '
            'target="_blank" rel="noopener">producthunt.com/v2/oauth/applications</a>.</li>'
            "<li>Copy the app's <em>API key</em> and <em>API secret</em>.</li>"
            "<li>Paste them into <code>.env</code> as "
            "<code>PRODUCTHUNT_API_KEY</code> and "
            "<code>PRODUCTHUNT_API_SECRET</code>, then re-run.</li>"
            "</ol>"
            "</div>"
        )

    if status.startswith("error"):
        return f'<div class="panel-note">Could not load Product Hunt: {html.escape(status)}</div>'

    if not products:
        return '<div class="panel-note">No Product Hunt products returned.</div>'

    cards = "\n".join(_render_ph_card(p) for p in products)
    note = (
        '<div class="panel-note">Top products on Product Hunt right now '
        "(informational - not cloned or built).</div>"
    )
    return note + f'<div class="grid grid--ph">{cards}</div>'


def fixture_repos() -> list[Repo]:
    """Sample shortlist for preview-shortlist (matches Option B demo names/stars)."""
    samples = [
        ("owner/repo-name", 4120, "TypeScript", "MIT",
         "A trending repo picked from GitHub's nightly shortlist.",
         ["llm", "agents", "cli"],
         "Star Harvester picks one trending repo each night, clones it in Docker, and generates a license-aware monetization brief. The shortlist page shows the top candidates with README excerpts pulled from GitHub."),
        ("another/project", 1880, "TypeScript", "Apache-2.0",
         "A lightweight event-sourcing library for building auditable state machines in TypeScript.",
         ["events", "typescript"],
         "Build auditable state machines with append-only events, snapshots, and replay. Designed for Node and browser runtimes with zero dependencies and full TypeScript inference."),
        ("a-third/candidate", 1204, "Go", "MIT",
         "CLI for tailing multiple Kubernetes clusters' logs in one merged, color-coded stream.",
         ["kubernetes", "cli"],
         "Merge log streams from multiple kubeconfig contexts into one terminal view. Color-codes by cluster, supports label selectors, and handles reconnect on pod restart."),
        ("fourth/repo", 980, "Rust", "MIT",
         "Self-hosted alternative to Notion's database views, built on SQLite + htmx.",
         ["sqlite", "htmx"],
         "Run a personal database UI on a single SQLite file. Views, filters, and forms rendered server-side with htmx: no JavaScript framework required."),
        ("fifth/repo", 845, "Rust", "Apache-2.0",
         "Rust crate for zero-copy parsing of Protobuf wire format on embedded targets.",
         ["protobuf", "embedded"],
         "Parse Protobuf messages without allocating on embedded targets. Supports no_std, fixed buffers, and incremental decoding from UART or SPI streams."),
        ("sixth/repo", 790, "JavaScript", "MIT",
         "Browser extension that summarizes long GitHub PR threads into a single timeline.",
         ["github", "extension"],
         "Collapses noisy PR review threads into a chronological timeline with one-line summaries per comment. Works on github.com pull requests and issue discussions."),
        ("seventh/repo", 712, "Go", "MIT",
         "Terminal UI for reviewing and bulk-merging Dependabot PRs across an org.",
         ["dependabot", "tui"],
         "Review open Dependabot PRs across every repo in a GitHub org from one TUI. Batch approve, merge, or dismiss with keyboard shortcuts."),
        ("eighth/repo", 664, "Python", "GPL-3.0",
         "Static-analysis linter that flags accidental N+1 queries in Django ORM code.",
         ["django", "lint"],
         "Scans Django view and serializer code for ORM access patterns that cause N+1 queries. Reports file, line, and suggested prefetch or select_related fix."),
        ("ninth/repo", 601, "JavaScript", "MIT",
         "Minimal state-management library for Svelte with time-travel debugging built in.",
         ["svelte", "state"],
         "Tiny reactive store for Svelte with action log and time-travel debugging in devtools. No boilerplate stores: wrap any object or array."),
        ("tenth/repo", 588, "TypeScript", "MIT",
         "Local-first note-taking app that syncs via CRDTs over WebRTC, no server required.",
         ["crdt", "webrtc"],
         "Take notes offline and sync peer-to-peer over WebRTC using CRDTs. No account, no server: just share a room code with your devices or collaborators."),
    ]
    repos: list[Repo] = []
    for full_name, stars, lang, license_spdx, description, topics, readme in samples:
        owner, name = full_name.split("/", 1)
        repos.append(
            Repo(
                full_name=full_name,
                owner=owner,
                name=name,
                html_url=f"https://github.com/{full_name}",
                clone_url=f"https://github.com/{full_name}.git",
                description=description,
                stargazers_count=stars,
                language=lang,
                license_spdx=license_spdx,
                topics=topics,
                readme_excerpt=readme,
            )
        )
    return repos


def render_shortlist_page(
    candidates: list[Repo],
    cutoff: datetime,
    ctx: AppContext,
    ph_products: list[PHProduct],
    ph_status: str,
) -> str:
    """Render the shortlist HTML page (used by the selection gate and preview CLI)."""
    return _render_page(candidates, cutoff, ctx, ph_products, ph_status)


def patch_for_static_hosting(html: str) -> str:
    """Strip POST actions for static hosts (Hostinger, GitHub Pages, etc.)."""
    html = re.sub(
        r'<form class="skip-form"[^>]*>.*?</form>\s*',
        "",
        html,
        count=1,
        flags=re.DOTALL,
    )
    html = re.sub(
        r'<form method="POST" action="/choose">.*?</form>\s*',
        "",
        html,
        flags=re.DOTALL,
    )
    banner = (
        '<p class="panel-note static-banner">'
        "View-only snapshot: repo selection runs on the home machine each night."
        "</p>"
    )
    return html.replace(
        '<header class="hero-fixed">',
        banner + "\n  <header class=\"hero-fixed\">",
        1,
    )


_PLAN_LINK_RE = re.compile(r'href="/plan/([^"]+)"')


def render_static_plan_page(repo_full_name: str, markdown_text: str) -> str:
    """Standalone plan page matching the shortlist visual system."""
    name = html.escape(repo_full_name)
    body = html.escape(markdown_text)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{name}: Prompt / Plan</title>
<link rel="preconnect" href="https://fonts.googleapis.com" />
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
<link href="https://fonts.googleapis.com/css2?family=DM+Sans:opsz,wght@9..40,400;9..40,500;9..40,600&family=IBM+Plex+Mono:wght@500&family=Outfit:wght@500;600;700&display=swap" rel="stylesheet" />
<script>
(function () {{
  try {{
    var t = localStorage.getItem('star-harvester-theme');
    if (t === 'light' || t === 'dark') document.documentElement.setAttribute('data-theme', t);
    else if (window.matchMedia('(prefers-color-scheme: dark)').matches) document.documentElement.setAttribute('data-theme', 'dark');
  }} catch (e) {{}}
}})();
</script>
<style>
:root, [data-theme="light"] {{
  color-scheme: light;
  --color-paper: oklch(98% 0.006 250);
  --color-surface: oklch(100% 0 0);
  --color-ink: oklch(22% 0.02 258);
  --color-ink-2: oklch(38% 0.018 257);
  --color-muted: oklch(52% 0.012 255);
  --color-rule: oklch(90% 0.008 255);
  --color-accent: oklch(52% 0.19 256);
  --color-focus: oklch(58% 0.19 256);
  --font-display: "Outfit", system-ui, sans-serif;
  --font-body: "DM Sans", system-ui, sans-serif;
  --font-mono: "IBM Plex Mono", ui-monospace, monospace;
  --radius-lg: 16px;
  --radius-pill: 999px;
  --shadow-sm: 0 1px 2px oklch(22% 0.02 258 / 0.06);
}}
[data-theme="dark"] {{
  color-scheme: dark;
  --color-paper: oklch(14% 0.018 258);
  --color-surface: oklch(18% 0.018 258);
  --color-ink: oklch(96% 0.008 258);
  --color-ink-2: oklch(84% 0.01 258);
  --color-muted: oklch(62% 0.012 255);
  --color-rule: oklch(28% 0.014 258);
  --color-accent: oklch(68% 0.17 256);
  --color-focus: oklch(72% 0.17 256);
  --shadow-sm: 0 1px 2px oklch(0% 0 0 / 0.35);
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  background: var(--color-paper);
  color: var(--color-ink-2);
  font-family: var(--font-body);
  line-height: 1.6;
  -webkit-font-smoothing: antialiased;
}}
.wrap {{ max-width: 760px; margin: 0 auto; padding: 1.5rem 1.5rem 3rem; }}
.top {{
  display: flex; align-items: center; justify-content: space-between; gap: 1rem;
  margin-bottom: 1.5rem; padding-bottom: 1rem; border-bottom: 1px solid var(--color-rule);
}}
.back {{
  color: var(--color-accent); text-decoration: none; font-weight: 600; font-size: .88rem;
}}
.back:hover {{ text-decoration: underline; }}
.back:focus-visible {{ outline: 2px solid var(--color-focus); outline-offset: 2px; border-radius: 6px; }}
.theme-toggle {{
  display: inline-flex; padding: 3px; gap: 2px;
  border: 1px solid var(--color-rule); border-radius: var(--radius-pill);
  background: color-mix(in oklch, var(--color-ink) 5%, var(--color-paper));
}}
.theme-btn {{
  background: transparent; border: 0; border-radius: var(--radius-pill);
  padding: .4rem .7rem; font: 500 .78rem var(--font-body); color: var(--color-muted); cursor: pointer;
}}
.theme-btn.is-active {{ background: var(--color-surface); color: var(--color-ink); font-weight: 600; box-shadow: var(--shadow-sm); }}
h1 {{
  font-family: var(--font-display); font-size: 1.35rem; font-weight: 700;
  letter-spacing: -0.03em; color: var(--color-ink); margin: 0 0 1rem; line-height: 1.25;
}}
.eyebrow {{
  font: 600 .72rem var(--font-mono); letter-spacing: .08em; text-transform: uppercase;
  color: var(--color-accent); display: block; margin-bottom: .5rem;
}}
.plan-body {{
  white-space: pre-wrap; word-wrap: break-word; overflow-wrap: anywhere;
  background: var(--color-surface); border: 1px solid var(--color-rule);
  border-radius: var(--radius-lg); padding: 1.25rem 1.35rem; line-height: 1.7;
  font-size: .92rem; box-shadow: var(--shadow-sm);
}}
</style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <a class="back" href="../index.html">&larr; Back to shortlist</a>
    <div class="theme-toggle" role="group" aria-label="Color theme">
      <button class="theme-btn is-active" type="button" data-theme="light">Light</button>
      <button class="theme-btn" type="button" data-theme="dark">Dark</button>
    </div>
  </div>
  <span class="eyebrow">Prompt / Plan</span>
  <h1>{name}</h1>
  <div class="plan-body">{body}</div>
</div>
<script>
(function () {{
  var storageKey = 'star-harvester-theme';
  var root = document.documentElement;
  function applyTheme(theme) {{
    root.setAttribute('data-theme', theme);
    document.querySelectorAll('.theme-btn').forEach(function (btn) {{
      btn.classList.toggle('is-active', btn.dataset.theme === theme);
    }});
    try {{ localStorage.setItem(storageKey, theme); }} catch (e) {{}}
  }}
  applyTheme(root.getAttribute('data-theme') || 'light');
  document.querySelectorAll('.theme-btn').forEach(function (btn) {{
    btn.addEventListener('click', function () {{ applyTheme(btn.dataset.theme); }});
  }});
}})();
</script>
</body>
</html>
"""


def export_static_plans(ctx: AppContext, plans_dir: Path) -> int:
    """Write one HTML file per output/*/business-plan.md. Returns count exported."""
    plans_dir.mkdir(parents=True, exist_ok=True)
    count = 0
    if not ctx.output_dir.exists():
        return 0

    for folder in sorted(ctx.output_dir.iterdir()):
        if not folder.is_dir():
            continue
        plan_path = folder / "business-plan.md"
        if not plan_path.is_file():
            continue

        repo_name = folder.name.replace("__", "/")
        meta_path = folder / "metadata.json"
        if meta_path.is_file():
            try:
                data = json.loads(meta_path.read_text(encoding="utf-8"))
                repo_name = (data.get("repo") or {}).get("full_name") or repo_name
            except (json.JSONDecodeError, OSError):
                pass

        markdown_text = plan_path.read_text(encoding="utf-8", errors="replace")
        out_path = plans_dir / f"{folder.name}.html"
        out_path.write_text(
            render_static_plan_page(repo_name, markdown_text),
            encoding="utf-8",
        )
        count += 1
    return count


def patch_plan_links_for_static(html: str) -> str:
    """Rewrite /plan/<folder> links to static plans/<folder>.html."""

    def repl(match: re.Match[str]) -> str:
        return f'href="plans/{match.group(1)}.html"'

    return _PLAN_LINK_RE.sub(repl, html)


def _render_page(
    candidates: list[Repo],
    cutoff: datetime,
    ctx: AppContext,
    ph_products: list[PHProduct],
    ph_status: str,
) -> str:
    template = _template_path().read_text(encoding="utf-8")
    gh_cards = "\n".join(_render_card(i, r) for i, r in enumerate(candidates))
    ph_content = _render_ph_content(ph_products, ph_status, ctx)
    history_content = history_mod.render_history_content(history_mod.load_history(ctx))
    return (
        template.replace("{{GITHUB_CARDS}}", gh_cards)
        .replace("{{PH_CONTENT}}", ph_content)
        .replace("{{PH_LIMIT}}", str(ctx.config.producthunt.limit))
        .replace("{{CUTOFF}}", cutoff.strftime("%I:%M %p"))
        .replace("{{HISTORY_CONTENT}}", history_content)
    )


def _confirmation_page(repo: Repo) -> str:
    name = html.escape(repo.full_name)
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<title>Selected</title>"
        "<style>body{font-family:sans-serif;background:#0d1117;color:#e6edf3;"
        "padding:3rem;text-align:center}a{color:#58a6ff}</style></head><body>"
        f"<h1>Selected: {name}</h1>"
        "<p>You can close this tab. Star Harvester is cloning and building it now.</p>"
        "</body></html>"
    )


def _plan_page(repo_full_name: str, markdown_text: str) -> str:
    name = html.escape(repo_full_name)
    body = html.escape(markdown_text)
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<title>{name} - Plan</title>"
        "<style>body{font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;"
        "background:#0d1117;color:#e6edf3;padding:2rem;max-width:900px;margin:0 auto}"
        "h1{font-size:1.3rem}"
        "pre{white-space:pre-wrap;word-wrap:break-word;background:#161b22;"
        "border:1px solid #30363d;border-radius:8px;padding:1.25rem;line-height:1.5;"
        "font-size:.9rem}</style></head><body>"
        f"<h1>{name}</h1><pre>{body}</pre></body></html>"
    )


def _skip_confirmation_page() -> str:
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<title>Skipped</title>"
        "<style>body{font-family:sans-serif;background:#0d1117;color:#e6edf3;"
        "padding:3rem;text-align:center}</style></head><body>"
        "<h1>Skipped for tonight</h1>"
        "<p>No repo was chosen. You can close this tab; tonight's run is closed out.</p>"
        "</body></html>"
    )


def _auto_pick(candidates: list[Repo]) -> Repo:
    return max(candidates, key=lambda r: r.stargazers_count)


def run_selection(
    candidates: list[Repo], cutoff: datetime, ctx: AppContext
) -> Selection:
    """Block until the user picks a repo or the cutoff passes."""
    cfg = ctx.config.selection
    if not candidates:
        raise ValueError("run_selection called with no candidates")

    if cfg.show_readme:
        print("[select] Fetching README excerpts for the shortlist...")
        discover_mod.enrich_with_readme(ctx, candidates, cfg.readme_chars)

    ph_products: list[PHProduct] = []
    ph_status = "disabled"
    if ctx.config.producthunt.enable:
        print("[select] Fetching Product Hunt top products...")
        ph_products, ph_status = ph_mod.fetch_top(ctx)
        if ph_status != "ok":
            print(f"[select] Product Hunt: {ph_status}")

    state: dict[str, int | bool | None] = {"chosen": None, "skip": False}
    lock = threading.Lock()
    page_html = _render_page(candidates, cutoff, ctx, ph_products, ph_status)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # silence default logging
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
            if parsed.path in ("/", "/index.html"):
                self._send(page_html)
                return
            if parsed.path.startswith("/plan/"):
                folder_name = unquote(parsed.path[len("/plan/"):])
                if "/" in folder_name or "\\" in folder_name or ".." in folder_name:
                    self._send("<h1>Invalid path</h1>", status=400)
                    return
                plan_path = ctx.output_dir / folder_name / "business-plan.md"
                if not plan_path.is_file():
                    self._send("<h1>Plan not found</h1>", status=404)
                    return
                text = plan_path.read_text(encoding="utf-8", errors="replace")
                self._send(_plan_page(folder_name.replace("__", "/"), text))
                return
            self._send("<h1>Not found</h1>", status=404)

        def do_POST(self):
            parsed = urlparse(self.path)
            if parsed.path == "/skip":
                with lock:
                    if state["chosen"] is None:
                        state["skip"] = True
                self._send(_skip_confirmation_page())
                return
            if parsed.path != "/choose":
                self._send("<h1>Not found</h1>", status=404)
                return
            length = int(self.headers.get("Content-Length", 0) or 0)
            raw = self.rfile.read(length).decode("utf-8") if length else ""
            fields = parse_qs(raw)
            try:
                index = int(fields.get("index", ["-1"])[0])
            except ValueError:
                index = -1
            if 0 <= index < len(candidates):
                with lock:
                    if state["chosen"] is None and not state["skip"]:
                        state["chosen"] = index
                self._send(_confirmation_page(candidates[index]))
            else:
                self._send("<h1>Invalid selection</h1>", status=400)

    httpd = ThreadingHTTPServer((cfg.web_host, cfg.web_port), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    url = f"http://{cfg.web_host}:{cfg.web_port}/"
    print(f"[select] Shortlist available at {url}")
    if cfg.open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    try:
        while True:
            with lock:
                chosen = state["chosen"]
                skip = state["skip"]
            if chosen is not None:
                return Selection(repo=candidates[chosen], decided_by="user")
            if skip:
                print("[select] Skipped for tonight; no repo processed.")
                return Selection(repo=None, decided_by="skip")
            if datetime.now() >= cutoff:
                repo = _auto_pick(candidates)
                print(f"[select] Cutoff reached; auto-picked {repo.full_name}")
                return Selection(repo=repo, decided_by="auto")
            time.sleep(cfg.poll_interval_seconds)
    finally:
        httpd.shutdown()
        httpd.server_close()
