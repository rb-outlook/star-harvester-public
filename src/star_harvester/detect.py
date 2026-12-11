"""Best-effort stack detection for a cloned repo.

Looks for well-known marker files and maps them to a Docker base image and a
shell command that attempts to install dependencies and build.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class StackInfo:
    kind: str  # docker | node | python | go | rust | maven | make | unknown
    base_image: str | None = None
    build_command: str | None = None  # shell run inside the container
    has_dockerfile: bool = False
    has_compose: bool = False
    dockerfile_rel: str | None = None  # e.g. "Dockerfile" or "docker/Dockerfile"
    markers: list[str] = field(default_factory=list)
    notes: str = ""


def _exists(path: Path, *names: str) -> str | None:
    for name in names:
        if (path / name).exists():
            return name
    return None


def _min_major(constraint: str) -> int | None:
    """Best-effort minimum major version from an engines / packageManager range."""
    if not constraint:
        return None
    lowers = re.findall(r"(?:>=|>|\^|~|=)\s*v?(\d+)", constraint)
    if lowers:
        return max(int(x) for x in lowers)
    m = re.search(r"v?(\d+)", constraint)
    return int(m.group(1)) if m else None


def _node_image_for_major(major: int) -> str:
    if major >= 24:
        return "node:24-slim"
    if major >= 22:
        return "node:22-slim"
    return "node:20-slim"


def _node_stack(path: Path) -> StackInfo:
    """Detect Node from package.json, honoring engines / packageManager when set."""
    markers = ["package.json"]
    major = 20
    npm_major: int | None = None
    notes_parts: list[str] = []

    try:
        data = json.loads((path / "package.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        data = {}

    engines = data.get("engines") if isinstance(data.get("engines"), dict) else {}
    node_req = str(engines.get("node") or "")
    npm_req = str(engines.get("npm") or "")
    package_manager = str(data.get("packageManager") or "")

    parsed = _min_major(node_req)
    if parsed is not None:
        major = parsed
        notes_parts.append(f"engines.node={node_req!r} -> node major {major}")

    npm_major = _min_major(npm_req)
    if npm_major is None and package_manager.startswith("npm@"):
        npm_major = _min_major(package_manager.split("@", 1)[1])
        if npm_major is not None:
            notes_parts.append(f"packageManager={package_manager!r}")
    elif npm_major is not None:
        notes_parts.append(f"engines.npm={npm_req!r}")

    image = _node_image_for_major(major)
    cmd_parts: list[str] = []
    if npm_major is not None and npm_major >= 11:
        # Node 20/22 images often ship npm 10; bump when the repo requires 11+.
        cmd_parts.append(f"npm install -g npm@{npm_major}")
    cmd_parts.append("npm install && npm run build --if-present")

    return StackInfo(
        kind="node",
        base_image=image,
        build_command=" && ".join(cmd_parts),
        markers=markers,
        notes="; ".join(notes_parts),
    )


def detect_stack(path: Path) -> StackInfo:
    markers: list[str] = []

    dockerfile_rel = None
    if (path / "Dockerfile").is_file():
        dockerfile_rel = "Dockerfile"
    elif (path / "docker" / "Dockerfile").is_file():
        # Common layout (e.g. Documenso) - production Dockerfile under docker/.
        dockerfile_rel = "docker/Dockerfile"

    compose = _exists(path, "docker-compose.yml", "docker-compose.yaml", "compose.yaml", "compose.yml")
    if dockerfile_rel:
        markers.append(dockerfile_rel)
    if compose:
        markers.append(compose)

    if dockerfile_rel or compose:
        return StackInfo(
            kind="docker",
            has_dockerfile=bool(dockerfile_rel),
            has_compose=bool(compose),
            dockerfile_rel=dockerfile_rel,
            markers=markers,
            notes="Repo ships its own container definition; building that image.",
        )

    if _exists(path, "package.json"):
        return _node_stack(path)

    py_marker = _exists(path, "pyproject.toml", "requirements.txt", "setup.py")
    if py_marker:
        if py_marker == "requirements.txt":
            cmd = "pip install --no-cache-dir -r requirements.txt"
        else:
            cmd = "pip install --no-cache-dir ."
        return StackInfo(
            kind="python",
            base_image="python:3.11-slim",
            build_command=cmd,
            markers=[py_marker],
        )

    if _exists(path, "go.mod"):
        return StackInfo(
            kind="go",
            base_image="golang:1.22",
            build_command="go build ./...",
            markers=["go.mod"],
        )

    if _exists(path, "Cargo.toml"):
        return StackInfo(
            kind="rust",
            base_image="rust:1-slim",
            build_command="cargo build --release",
            markers=["Cargo.toml"],
        )

    if _exists(path, "pom.xml"):
        return StackInfo(
            kind="maven",
            base_image="maven:3-eclipse-temurin-21",
            build_command="mvn -q -DskipTests package",
            markers=["pom.xml"],
        )

    make_marker = _exists(path, "Makefile", "makefile")
    if make_marker:
        return StackInfo(
            kind="make",
            base_image="buildpack-deps:bookworm",
            build_command="make",
            markers=[make_marker],
        )

    return StackInfo(
        kind="unknown",
        notes="No recognized build system found; skipping build attempt.",
    )
