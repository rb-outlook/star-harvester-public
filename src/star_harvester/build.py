"""Sandboxed best-effort build in Docker.

Runs unknown internet code inside a resource-limited, capability-dropped
container. This is a best-effort attempt to install/build the repo and capture
what happened - not a guarantee that the project runs.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from star_harvester.config import AppContext
from star_harvester.detect import StackInfo

LOG_LIMIT = 16000  # chars of build log to retain in the report
WRAPPER_DOCKERFILE = ".starharvester.Dockerfile"

# Docker Desktop installs the CLI here; Machine PATH is updated but existing
# shells (and some agent sessions) keep a stale PATH until restart.
_DOCKER_CLI_CANDIDATES = (
    Path(r"C:\Program Files\Docker\Docker\resources\bin\docker.exe"),
    Path(r"C:\Program Files\Docker\Docker\resources\bin\com.docker.cli.exe"),
)

_BUILD_RUN = re.compile(
    r"^(RUN\s+(?:turbo\s+run\s+build|npm\s+run\s+build|pnpm\s+(?:run\s+)?build|"
    r"yarn\s+(?:run\s+)?build|bun\s+run\s+build))",
    re.MULTILINE | re.IGNORECASE,
)


def docker_bin() -> str | None:
    """Resolve the docker CLI even when PATH is stale after install."""
    found = shutil.which("docker")
    if found:
        return found
    for candidate in _DOCKER_CLI_CANDIDATES:
        if candidate.is_file():
            bin_dir = str(candidate.parent)
            path = os.environ.get("PATH", "")
            if bin_dir.lower() not in path.lower():
                os.environ["PATH"] = bin_dir + os.pathsep + path
            return str(candidate)
    return None


@dataclass
class BuildResult:
    attempted: bool
    success: bool | None
    method: str  # dockerfile | container-run | skipped
    exit_code: int | None
    duration_s: float
    log: str
    notes: str


def docker_available() -> bool:
    binary = docker_bin()
    if binary is None:
        return False
    try:
        result = subprocess.run(
            [binary, "info"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


def _truncate(text: str) -> str:
    if len(text) <= LOG_LIMIT:
        return text
    # Keep the end - that's where build failures usually show up.
    return "... [log truncated] ...\n" + text[-LOG_LIMIT:]


def _limits(ctx: AppContext) -> list[str]:
    b = ctx.config.build
    return [
        f"--memory={b.memory}",
        f"--cpus={b.cpus}",
        f"--pids-limit={b.pids_limit}",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
    ]


def _decode_pipe(data: str | bytes | None) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", "replace")
    return data


def _heap_mb(memory: str) -> int:
    """Derive a Node --max-old-space-size (MB) from the container memory budget."""
    m = re.match(r"^\s*(\d+)\s*([gmk]?)\s*$", memory.strip().lower())
    if not m:
        return 4096
    n = int(m.group(1))
    unit = m.group(2) or "m"
    if unit == "g":
        total_mb = n * 1024
    elif unit == "k":
        total_mb = max(n // 1024, 512)
    else:
        total_mb = n
    # Leave headroom for the OS / non-JS processes inside the build step.
    return max(1024, total_mb - 1536)


def _run(cmd: list[str], timeout: int) -> tuple[int, str, float]:
    # Always decode as UTF-8 with replacement: Docker/npm logs often contain
    # bytes that break the Windows default cp1252 text mode and kill the
    # subprocess stdout reader thread (hang or UnicodeDecodeError).
    start = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        duration = time.monotonic() - start
        log = (proc.stdout or "") + "\n" + (proc.stderr or "")
        return proc.returncode, log, duration
    except subprocess.TimeoutExpired as exc:
        duration = time.monotonic() - start
        out = _decode_pipe(exc.stdout)
        err = _decode_pipe(exc.stderr)
        return 124, f"{out}\n{err}\n[timed out after {timeout}s]", duration


def _dockerfile_for_build(path: Path, rel: str, memory: str) -> tuple[str, str]:
    """Return (dockerfile_rel, note). May write a wrapper that raises Node's heap."""
    src = path / rel
    try:
        text = src.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return rel, ""

    if "max-old-space-size" in text or not _BUILD_RUN.search(text):
        return rel, ""

    heap = _heap_mb(memory)
    env_line = f'ENV NODE_OPTIONS="--max-old-space-size={heap}"\n'
    wrapped = _BUILD_RUN.sub(env_line + r"\1", text, count=1)
    wrapper = path / WRAPPER_DOCKERFILE
    wrapper.write_text(wrapped, encoding="utf-8", newline="\n")
    return (
        WRAPPER_DOCKERFILE,
        f" injected NODE_OPTIONS=--max-old-space-size={heap} before build RUN",
    )


def build_dockerfile(ctx: AppContext, path: Path, tag: str, dockerfile_rel: str | None = None) -> BuildResult:
    b = ctx.config.build
    binary = docker_bin() or "docker"
    rel = dockerfile_rel or "Dockerfile"
    build_rel, inject_note = _dockerfile_for_build(path, rel, b.memory)
    cmd = [
        binary,
        "build",
        f"--memory={b.memory}",
        "-f",
        str(path / build_rel),
        "-t",
        tag,
        str(path),
    ]
    code, log, duration = _run(cmd, b.timeout_seconds)
    notes = f"Built the repo's own Dockerfile ({rel})."
    if inject_note:
        notes += inject_note
    if build_rel != rel:
        notes += f" via {build_rel}."
    return BuildResult(
        attempted=True,
        success=(code == 0),
        method="dockerfile",
        exit_code=code,
        duration_s=round(duration, 1),
        log=_truncate(log),
        notes=notes,
    )


def build_in_container(ctx: AppContext, path: Path, stack: StackInfo) -> BuildResult:
    b = ctx.config.build
    binary = docker_bin() or "docker"
    # Bind-mount the clone read-write so dependency installs work, then discard.
    mount = f"{path.resolve()}:/work"
    build_cmd = stack.build_command or "true"
    if stack.kind == "node" and "max-old-space-size" not in build_cmd:
        heap = _heap_mb(b.memory)
        build_cmd = f'export NODE_OPTIONS="--max-old-space-size={heap}"; {build_cmd}'
    cmd = [
        binary,
        "run",
        "--rm",
        *_limits(ctx),
        "-v",
        mount,
        "-w",
        "/work",
        stack.base_image or "buildpack-deps:bookworm",
        "sh",
        "-c",
        build_cmd,
    ]
    code, log, duration = _run(cmd, b.timeout_seconds)
    return BuildResult(
        attempted=True,
        success=(code == 0),
        method="container-run",
        exit_code=code,
        duration_s=round(duration, 1),
        log=_truncate(log),
        notes=f"Ran '{build_cmd}' in {stack.base_image}.",
    )


def run_build(ctx: AppContext, path: Path, stack: StackInfo, tag: str) -> BuildResult:
    if not ctx.config.build.enable_docker:
        return BuildResult(
            attempted=False, success=None, method="skipped", exit_code=None,
            duration_s=0.0, log="", notes="Docker disabled in config.",
        )
    if not docker_available():
        return BuildResult(
            attempted=False, success=None, method="skipped", exit_code=None,
            duration_s=0.0, log="",
            notes="Docker not available (engine not running?). Skipped build.",
        )
    if stack.kind == "unknown":
        return BuildResult(
            attempted=False, success=None, method="skipped", exit_code=None,
            duration_s=0.0, log="", notes=stack.notes or "Unknown stack; skipped.",
        )
    if stack.has_dockerfile:
        return build_dockerfile(ctx, path, tag, stack.dockerfile_rel)
    return build_in_container(ctx, path, stack)
