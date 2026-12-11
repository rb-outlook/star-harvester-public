"""Shallow-clone the chosen repo into the work directory."""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

from star_harvester.config import AppContext
from star_harvester.discover import Repo
from star_harvester.firewall import block_reason


def workdir_for(ctx: AppContext, repo: Repo) -> Path:
    return ctx.work_dir / repo.full_name.replace("/", "__")


def _rmtree_retry(dest: Path, attempts: int = 4) -> None:
    """Remove a prior workdir; Windows often locks files briefly after Docker mounts."""
    for i in range(attempts):
        if not dest.exists():
            return
        shutil.rmtree(dest, ignore_errors=True)
        if not dest.exists():
            return
        time.sleep(0.5 * (i + 1))
    if dest.exists():
        shutil.rmtree(dest)  # last try: surface the OSError


def clone_repo(ctx: AppContext, repo: Repo, timeout: int = 300) -> Path:
    """Shallow clone repo.clone_url into the work directory and return the path.

    Re-checks the firewall defensively before touching the network.
    """
    reason = block_reason(repo, ctx)
    if reason:
        raise PermissionError(f"Refusing to clone firewalled repo: {reason}")

    ctx.ensure_dirs()
    dest = workdir_for(ctx, repo)
    _rmtree_retry(dest)

    cmd = [
        "git",
        "-c",
        "core.autocrlf=false",
        "-c",
        "core.eol=lf",
        "clone",
        "--depth",
        "1",
        repo.clone_url,
        str(dest),
    ]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(f"git clone failed ({result.returncode}): {err}")
    return dest
