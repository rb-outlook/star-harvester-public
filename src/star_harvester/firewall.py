"""Firewall enforcement (see docs/FIREWALL.md).

MyFreeMeds and Reinvent Healthcare are out of scope and must never be cloned,
API-read, or otherwise touched. This module blocks the specific firewalled repo
and any candidate whose name/description matches firewalled brand keywords, plus
any extra owners/repos configured in config.yaml.
"""

from __future__ import annotations

from star_harvester.config import AppContext
from star_harvester.discover import Repo

# Always-on, hardcoded blocklist. Config can add to this but never remove.
HARD_BLOCKED_REPOS = {"rb-outlook/mfm-eligibility-pipeline"}
HARD_BLOCKED_KEYWORDS = [
    "myfreemeds",
    "my free meds",
    "reinvent healthcare",
    "mfm-eligibility",
]


def block_reason(repo: Repo, ctx: AppContext) -> str | None:
    """Return a human-readable reason if the repo is firewalled, else None."""
    full_name = repo.full_name.lower()
    owner = repo.owner.lower()

    blocked_repos = {r.lower() for r in HARD_BLOCKED_REPOS}
    blocked_repos |= {r.lower() for r in ctx.config.firewall.extra_blocked_repos}
    if full_name in blocked_repos:
        return "firewalled repo (explicit blocklist)"

    blocked_owners = {o.lower() for o in ctx.config.firewall.extra_blocked_owners}
    if owner in blocked_owners:
        return "firewalled owner (explicit blocklist)"

    haystack = f"{full_name} {repo.description or ''}".lower()
    keywords = list(HARD_BLOCKED_KEYWORDS) + [
        k.lower() for k in ctx.config.firewall.keywords
    ]
    for keyword in keywords:
        if keyword and keyword.lower() in haystack:
            return f"matched firewall keyword '{keyword}'"

    return None


def is_blocked(repo: Repo, ctx: AppContext) -> bool:
    return block_reason(repo, ctx) is not None


def filter_allowed(
    repos: list[Repo], ctx: AppContext
) -> tuple[list[Repo], list[tuple[Repo, str]]]:
    """Split repos into (allowed, [(blocked_repo, reason), ...])."""
    allowed: list[Repo] = []
    blocked: list[tuple[Repo, str]] = []
    for repo in repos:
        reason = block_reason(repo, ctx)
        if reason:
            blocked.append((repo, reason))
        else:
            allowed.append(repo)
    return allowed, blocked
