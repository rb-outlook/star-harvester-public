"""Configuration and runtime context.

File config comes from config.yaml. Secrets come from the environment (.env),
are referenced by name only, and are never logged or persisted
(see docs/SECRETS.md).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field


class DiscoveryConfig(BaseModel):
    min_stars: int = 50
    days: int = 14
    languages: list[str] = Field(default_factory=list)
    candidate_pool: int = 40
    shortlist_size: int = 10
    require_english_description: bool = True


class SelectionConfig(BaseModel):
    shortlist_time: str = "22:30"
    cutoff_time: str = "23:00"
    web_host: str = "127.0.0.1"
    web_port: int = 8787
    poll_interval_seconds: int = 3
    open_browser: bool = True
    show_readme: bool = True        # fetch + show a README excerpt per card
    readme_chars: int = 900         # length of README excerpt shown on each card
    # How long to keep the paste-prompt page open when OpenAI isn't used.
    prompt_page_timeout_seconds: int = 1800


class BuildConfig(BaseModel):
    enable_docker: bool = True
    timeout_seconds: int = 1800
    memory: str = "8g"
    cpus: str = "2"
    pids_limit: int = 512


class ProductHuntConfig(BaseModel):
    enable: bool = True
    limit: int = 10
    order: str = "RANKING"  # RANKING | VOTES | NEWEST | FEATURED_AT


class LLMConfig(BaseModel):
    model: str = "gpt-4.1"
    max_tokens: int = 2000
    readme_char_limit: int = 12000


class FirewallConfig(BaseModel):
    extra_blocked_repos: list[str] = Field(default_factory=list)
    extra_blocked_owners: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)


class PathsConfig(BaseModel):
    state_dir: str = "state"
    output_dir: str = "output"
    work_dir: str = ".work"
    # Local path to a SharePoint/OneDrive-synced library for collaborator docs.
    # Empty = publish disabled (placeholder until you sync a library).
    publish_dir: str = ""


class ControllerConfig(BaseModel):
    web_port: int = 8788
    page_timeout_seconds: int = 1800
    open_browser: bool = True
    auto_publish: bool = True  # after run-once, if publish_dir is set


class Config(BaseModel):
    discovery: DiscoveryConfig = Field(default_factory=DiscoveryConfig)
    selection: SelectionConfig = Field(default_factory=SelectionConfig)
    producthunt: ProductHuntConfig = Field(default_factory=ProductHuntConfig)
    build: BuildConfig = Field(default_factory=BuildConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    firewall: FirewallConfig = Field(default_factory=FirewallConfig)
    paths: PathsConfig = Field(default_factory=PathsConfig)
    controller: ControllerConfig = Field(default_factory=ControllerConfig)


@dataclass
class Secrets:
    """Secret values, held only in memory for the duration of a run."""

    github_token: str | None
    openai_api_key: str | None
    producthunt_api_key: str | None
    producthunt_api_secret: str | None


@dataclass
class AppContext:
    config: Config
    root: Path
    secrets: Secrets

    @property
    def state_dir(self) -> Path:
        return self.root / self.config.paths.state_dir

    @property
    def output_dir(self) -> Path:
        return self.root / self.config.paths.output_dir

    @property
    def work_dir(self) -> Path:
        return self.root / self.config.paths.work_dir

    @property
    def publish_dir_path(self) -> Path | None:
        raw = (self.config.paths.publish_dir or "").strip()
        if not raw:
            return None
        path = Path(raw)
        return path if path.is_absolute() else self.root / path

    def ensure_dirs(self) -> None:
        for path in (self.state_dir, self.output_dir, self.work_dir):
            path.mkdir(parents=True, exist_ok=True)


def project_root() -> Path:
    """Repo root = two levels above this file (src/star_harvester/config.py)."""
    return Path(__file__).resolve().parents[2]


def load_config(root: Path | None = None) -> AppContext:
    root = root or project_root()
    load_dotenv(root / ".env")

    config_path = root / "config.yaml"
    data: dict = {}
    if config_path.exists():
        with config_path.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}

    config = Config.model_validate(data)
    secrets = Secrets(
        github_token=os.getenv("GITHUB_TOKEN") or None,
        openai_api_key=os.getenv("OPENAI_API_KEY") or None,
        producthunt_api_key=os.getenv("PRODUCTHUNT_API_KEY") or None,
        producthunt_api_secret=os.getenv("PRODUCTHUNT_API_SECRET") or None,
    )
    return AppContext(config=config, root=root, secrets=secrets)
