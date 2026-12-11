"""Discovery via the GitHub Search API.

Finds the most-starred repos created in the last N days, optionally filtered
by language. Returns a candidate pool that is later firewall-filtered and
deduped before being shortlisted.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from html import unescape

import httpx
from pydantic import BaseModel

from star_harvester.config import AppContext

GITHUB_API = "https://api.github.com"
SEARCH_ENDPOINT = f"{GITHUB_API}/search/repositories"


class Repo(BaseModel):
    full_name: str
    owner: str
    name: str
    html_url: str
    clone_url: str
    description: str | None = None
    stargazers_count: int = 0
    language: str | None = None
    license_spdx: str | None = None
    pushed_at: str | None = None
    default_branch: str = "main"
    # Extra signals for the selection page (free from the search response).
    forks_count: int = 0
    open_issues_count: int = 0
    topics: list[str] = []
    homepage: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    # Populated lazily for the shortlist page only.
    readme_excerpt: str | None = None

    @classmethod
    def from_api(cls, item: dict) -> "Repo":
        owner = (item.get("owner") or {}).get("login", "")
        license_obj = item.get("license") or {}
        return cls(
            full_name=item.get("full_name", ""),
            owner=owner,
            name=item.get("name", ""),
            html_url=item.get("html_url", ""),
            clone_url=item.get("clone_url", ""),
            description=item.get("description"),
            stargazers_count=int(item.get("stargazers_count") or 0),
            language=item.get("language"),
            license_spdx=(license_obj.get("spdx_id") if license_obj else None),
            pushed_at=item.get("pushed_at"),
            default_branch=item.get("default_branch") or "main",
            forks_count=int(item.get("forks_count") or 0),
            open_issues_count=int(item.get("open_issues_count") or 0),
            topics=list(item.get("topics") or []),
            homepage=(item.get("homepage") or None),
            created_at=item.get("created_at"),
            updated_at=item.get("updated_at"),
        )


def _headers(ctx: AppContext) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "star-harvester",
    }
    if ctx.secrets.github_token:
        headers["Authorization"] = f"Bearer {ctx.secrets.github_token}"
    return headers


def _query(min_stars: int, since: str, language: str | None) -> str:
    parts = [f"stars:>={min_stars}", f"created:>{since}"]
    if language:
        parts.append(f"language:{language}")
    return " ".join(parts)


def _search_one(ctx: AppContext, language: str | None, per_page: int) -> list[Repo]:
    cfg = ctx.config.discovery
    since = (date.today() - timedelta(days=cfg.days)).isoformat()
    params = {
        "q": _query(cfg.min_stars, since, language),
        "sort": "stars",
        "order": "desc",
        "per_page": min(per_page, 100),
    }
    with httpx.Client(timeout=30) as client:
        resp = client.get(SEARCH_ENDPOINT, params=params, headers=_headers(ctx))
        resp.raise_for_status()
        items = resp.json().get("items", [])
    return [Repo.from_api(item) for item in items]


_NON_LATIN_SCRIPT = re.compile(
    "["
    "一-鿿"  # CJK unified ideographs (Chinese)
    "぀-ヿ"  # hiragana + katakana (Japanese)
    "가-힯"  # hangul syllables (Korean)
    "Ѐ-ӿ"  # Cyrillic
    "؀-ۿ"  # Arabic
    "֐-׿"  # Hebrew
    "ऀ-ॿ"  # Devanagari
    "฀-๿"  # Thai
    "Ͱ-Ͽ"  # Greek
    "]"
)


def is_english_text(text: str | None) -> bool:
    """Heuristic-only: no description = can't tell, so keep it. Reject text
    whose script is predominantly CJK/Japanese/Korean/Cyrillic/Arabic/Hebrew/
    Devanagari/Thai/Greek (spoken-language detection, not programming
    language - that's the separate `languages` filter)."""
    if not text or not text.strip():
        return True
    non_latin = len(_NON_LATIN_SCRIPT.findall(text))
    return non_latin / len(text) <= 0.15


def search_trending(ctx: AppContext) -> list[Repo]:
    """Return the candidate pool of trending repos, most-starred first."""
    cfg = ctx.config.discovery
    languages = cfg.languages or [None]

    seen: set[str] = set()
    merged: list[Repo] = []
    for language in languages:
        for repo in _search_one(ctx, language, cfg.candidate_pool):
            if repo.full_name and repo.full_name not in seen:
                seen.add(repo.full_name)
                merged.append(repo)

    merged.sort(key=lambda r: r.stargazers_count, reverse=True)
    return merged[: cfg.candidate_pool]


def filter_english(ctx: AppContext, repos: list[Repo], readme_chars: int) -> list[Repo]:
    """Spoken-language filter, two stages so most repos never need a network
    call: reject on `description` script first (no fetch); a repo with no/
    English description but a non-English README (e.g. "(no description)"
    repos) only gets caught by fetching its README and checking that too."""
    survivors = [r for r in repos if is_english_text(r.description)]
    for repo in survivors:
        if repo.readme_excerpt is None:
            repo.readme_excerpt = fetch_readme_excerpt(ctx, repo, readme_chars)
    return [r for r in survivors if is_english_text(r.readme_excerpt)]


def fetch_repo(ctx: AppContext, full_name: str) -> Repo:
    """Fetch a single public repo by owner/name (for test / forced runs)."""
    name = full_name.strip().removeprefix("https://github.com/").strip("/")
    if name.count("/") != 1:
        raise ValueError(f"Expected owner/name, got: {full_name!r}")
    url = f"{GITHUB_API}/repos/{name}"
    with httpx.Client(timeout=30) as client:
        resp = client.get(url, headers=_headers(ctx))
        if resp.status_code == 404:
            raise ValueError(f"GitHub repo not found: {name}")
        resp.raise_for_status()
        return Repo.from_api(resp.json())


_CODE_FENCE = re.compile(r"```.*?```", re.DOTALL)
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_HTML_TAG = re.compile(r"<[^>]+>")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_BADGE_LINE = re.compile(r"^\s*(\[!\[|!\[|\[img|<p|<div|<a).*", re.IGNORECASE)


def summarize_markdown(text: str, max_chars: int) -> str:
    """Reduce README markdown to a short, readable plain-text excerpt."""
    text = _CODE_FENCE.sub("", text)
    text = _HTML_COMMENT.sub("", text)
    text = _IMAGE.sub("", text)
    text = _LINK.sub(r"\1", text)
    text = _HTML_TAG.sub("", text)
    text = unescape(text).replace("\xa0", " ")  # decode &nbsp; etc. to real chars

    kept: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            if kept and kept[-1] != "":
                kept.append("")
            continue
        if _BADGE_LINE.match(line):
            continue
        line = line.lstrip("#").strip()          # heading marks
        line = re.sub(r"^[-*+]\s+", "\u2022 ", line)  # bullets
        line = re.sub(r"[*_`>]", "", line)        # residual emphasis marks
        if line:
            kept.append(line)

    excerpt = " ".join(part for part in kept if part).strip()
    excerpt = re.sub(r"\s+", " ", excerpt)
    if len(excerpt) > max_chars:
        cut = excerpt[:max_chars]
        if " " in cut:
            cut = cut[: cut.rfind(" ")]
        excerpt = cut.rstrip(" ,.;:") + "\u2026"
    return excerpt


def fetch_readme_excerpt(ctx: AppContext, repo: Repo, max_chars: int) -> str | None:
    """Best-effort fetch of the repo README as a short plain-text excerpt."""
    url = f"{GITHUB_API}/repos/{repo.full_name}/readme"
    headers = _headers(ctx)
    headers["Accept"] = "application/vnd.github.raw+json"
    try:
        with httpx.Client(timeout=15) as client:
            resp = client.get(url, headers=headers)
        if resp.status_code != 200 or not resp.text:
            return None
        return summarize_markdown(resp.text, max_chars) or None
    except httpx.HTTPError:
        return None


def enrich_with_readme(ctx: AppContext, repos: list[Repo], max_chars: int) -> None:
    """Populate readme_excerpt in-place for each repo (best-effort). Repos
    that already have one (e.g. fetched by filter_english) are left alone."""
    for repo in repos:
        if repo.readme_excerpt is None:
            repo.readme_excerpt = fetch_readme_excerpt(ctx, repo, max_chars)
