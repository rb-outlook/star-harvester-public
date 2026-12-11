"""Publish harvest outputs to a shared document library folder.

Collaborators get files from the synced publish folder, not SH Controller access.
Copies only business-plan.md, build-report.md, and metadata.json: never .env,
tokens, or .work/ clones.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from star_harvester.config import AppContext

PUBLISH_FILES = ("business-plan.md", "build-report.md", "metadata.json")


@dataclass
class PublishResult:
    ok: bool
    message: str
    dest: Path | None = None


def publish_dir(ctx: AppContext) -> Path | None:
    raw = (ctx.config.paths.publish_dir or "").strip()
    if not raw:
        return None
    path = Path(raw)
    if not path.is_absolute():
        path = ctx.root / path
    return path


def _run_folder_name(out_dir: Path) -> str:
    """Prefer processed_at date from metadata; fall back to today + folder name."""
    meta_path = out_dir / "metadata.json"
    date_part = datetime.now().strftime("%Y-%m-%d")
    if meta_path.exists():
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
            processed = data.get("processed_at") or ""
            if processed:
                date_part = processed[:10]
        except (json.JSONDecodeError, OSError):
            pass
    return f"{date_part}__{out_dir.name}"


def latest_output_dir(ctx: AppContext) -> Path | None:
    if not ctx.output_dir.exists():
        return None
    dirs = [p for p in ctx.output_dir.iterdir() if p.is_dir()]
    if not dirs:
        return None

    def sort_key(p: Path) -> str:
        meta = p / "metadata.json"
        if meta.exists():
            try:
                data = json.loads(meta.read_text(encoding="utf-8"))
                return data.get("processed_at") or ""
            except (json.JSONDecodeError, OSError):
                return ""
        return ""

    dirs.sort(key=sort_key, reverse=True)
    return dirs[0]


def publish_output(ctx: AppContext, out_dir: Path | None = None) -> PublishResult:
    """Copy a run's shareable artifacts into the configured publish_dir."""
    dest_root = publish_dir(ctx)
    if dest_root is None:
        return PublishResult(
            ok=False,
            message=(
                "publish_dir not set : create a synced team folder, "
                "then set paths.publish_dir in config.yaml"
            ),
        )

    source = out_dir or latest_output_dir(ctx)
    if source is None or not source.is_dir():
        return PublishResult(ok=False, message="No output run found to publish")

    missing = [name for name in PUBLISH_FILES if not (source / name).exists()]
    if missing:
        return PublishResult(
            ok=False,
            message=f"Missing files in {source.name}: {', '.join(missing)}",
        )

    try:
        dest_root.mkdir(parents=True, exist_ok=True)
        dest = dest_root / _run_folder_name(source)
        dest.mkdir(parents=True, exist_ok=True)
        for name in PUBLISH_FILES:
            shutil.copy2(source / name, dest / name)
    except OSError as exc:
        return PublishResult(ok=False, message=f"Publish failed: {exc}")

    return PublishResult(ok=True, message=f"Published to {dest}", dest=dest)
