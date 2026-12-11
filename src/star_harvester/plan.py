"""License-aware business-plan generation.

When OPENAI_API_KEY is set, calls the OpenAI API. Otherwise (or on API
failure) writes a filled, paste-ready chatbot prompt into business-plan.md and
exposes the raw prompt for the local copy page.

Monetization options are gated by license: permissive licenses allow the widest
commercial use; copyleft licenses constrain proprietary/SaaS resale; missing
licenses mean "all rights reserved" and are the riskiest. The license
classification is surfaced first and fed to the model as a hard constraint.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from star_harvester.build import BuildResult
from star_harvester.config import AppContext
from star_harvester.detect import StackInfo
from star_harvester.discover import Repo

PERMISSIVE = {"MIT", "APACHE-2.0", "BSD-2-CLAUSE", "BSD-3-CLAUSE", "ISC", "0BSD", "UNLICENSE", "MPL-2.0", "ZLIB"}
COPYLEFT = {"GPL-2.0", "GPL-3.0", "AGPL-3.0", "LGPL-2.1", "LGPL-3.0", "GPL-2.0-ONLY", "GPL-3.0-ONLY", "GPL-3.0-OR-LATER", "AGPL-3.0-ONLY", "AGPL-3.0-OR-LATER"}


@dataclass
class PlanResult:
    """markdown always written to business-plan.md; paste_prompt opens the copy page."""

    markdown: str
    paste_prompt: str | None = None
    reason: str | None = None


def classify_license(spdx: str | None) -> tuple[str, str]:
    """Return (class, guidance) for an SPDX id."""
    if not spdx or spdx.upper() in {"NOASSERTION", "NONE"}:
        return (
            "none/unknown",
            "No clear open-source license = all rights reserved by default. "
            "Commercial use likely requires explicit permission from the owner.",
        )
    key = spdx.upper()
    if key in PERMISSIVE:
        return (
            "permissive",
            "Permissive license: broad commercial use allowed, including SaaS, "
            "resale, and proprietary derivatives, subject to attribution.",
        )
    if key in COPYLEFT:
        return (
            "copyleft",
            "Copyleft license: derivatives/distribution must stay open under the "
            "same terms. AGPL also covers network/SaaS use. Constrains proprietary "
            "resale; monetize via hosting, support, or dual-licensing.",
        )
    return (
        f"other ({spdx})",
        "Non-standard/other license: review terms directly before commercial use.",
    )


def read_readme(path: Path, limit: int) -> str:
    for name in ("README.md", "README.rst", "README.txt", "README"):
        candidate = path / name
        if candidate.exists():
            try:
                return candidate.read_text(encoding="utf-8", errors="replace")[:limit]
            except OSError:
                continue
    return "(no README found)"


def _prompt(repo: Repo, stack: StackInfo, build: BuildResult, license_class: str, license_guidance: str, readme: str) -> str:
    build_status = (
        "not attempted" if not build.attempted
        else ("succeeded" if build.success else "failed")
    )
    return f"""You are a pragmatic technical business analyst. Given an open-source GitHub repo, write a concise, realistic monetization brief. Be specific and avoid hype. Do not propose anything the license forbids.

REPO: {repo.full_name}
DESCRIPTION: {repo.description or "(none)"}
LANGUAGE: {repo.language or "unknown"}
STARS: {repo.stargazers_count}
DETECTED STACK: {stack.kind}
LOCAL BUILD: {build_status}
LICENSE: {repo.license_spdx or "none/unknown"} -> {license_class}
LICENSE CONSTRAINT (obey strictly): {license_guidance}

README (truncated):
{readme}

Write markdown with these sections:
1. What it is (2-3 sentences, plain language)
2. Who would pay and why (target customers, concrete pain)
3. Monetization angles (3-5 bullets, each license-compliant; note the model: SaaS/hosting, support, dual-license, integration, productized service, etc.)
4. Effort & moat (how hard to turn into a product; what's defensible)
5. Risks & license notes (call out the license class explicitly)
6. Verdict (1-5 score on near-term money potential + one sentence why)

Keep it under ~500 words."""


def _pasteable_prompt_doc(
    repo: Repo,
    prompt: str,
    license_class: str,
    license_guidance: str,
    reason: str,
) -> str:
    """Write a ready-to-paste chatbot prompt when OpenAI isn't available."""
    return "\n".join([
        f"# Monetization Brief - {repo.full_name}",
        "",
        f"> {reason}",
        "> Copy everything below the line into ChatGPT, Claude, Gemini, or Cursor,",
        "> then paste the reply back here (or save it as business-plan.md).",
        "",
        f"- Repo: [{repo.full_name}]({repo.html_url})",
        f"- Stars: {repo.stargazers_count:,}",
        f"- Language: {repo.language or 'n/a'}",
        f"- License: {repo.license_spdx or 'none/unknown'} ({license_class})",
        "",
        f"> License constraint: {license_guidance}",
        "",
        "---",
        "",
        "## Prompt to paste",
        "",
        "```",
        prompt,
        "```",
        "",
    ])


def generate_plan(
    ctx: AppContext, repo: Repo, path: Path, stack: StackInfo, build: BuildResult
) -> PlanResult:
    license_class, license_guidance = classify_license(repo.license_spdx)
    readme = read_readme(path, ctx.config.llm.readme_char_limit)
    prompt = _prompt(repo, stack, build, license_class, license_guidance, readme)

    if not ctx.secrets.openai_api_key:
        reason = "OPENAI_API_KEY not set - no API call was made."
        return PlanResult(
            markdown=_pasteable_prompt_doc(
                repo, prompt, license_class, license_guidance, reason
            ),
            paste_prompt=prompt,
            reason=reason,
        )

    try:
        from openai import OpenAI

        client = OpenAI(api_key=ctx.secrets.openai_api_key)
        response = client.chat.completions.create(
            model=ctx.config.llm.model,
            max_tokens=ctx.config.llm.max_tokens,
            messages=[{"role": "user", "content": prompt}],
        )
        body = (response.choices[0].message.content or "").strip()
    except Exception as exc:  # noqa: BLE001 - surface any API failure in the file
        reason = f"OpenAI call failed ({exc}) - use the prompt below instead."
        return PlanResult(
            markdown=_pasteable_prompt_doc(
                repo, prompt, license_class, license_guidance, reason
            ),
            paste_prompt=prompt,
            reason=reason,
        )

    header = (
        f"# Monetization Brief - {repo.full_name}\n\n"
        f"- Repo: [{repo.full_name}]({repo.html_url})\n"
        f"- Stars: {repo.stargazers_count:,}\n"
        f"- License: {repo.license_spdx or 'none/unknown'} ({license_class})\n\n"
        f"> License constraint: {license_guidance}\n\n---\n\n"
    )
    return PlanResult(markdown=header + body + "\n")
