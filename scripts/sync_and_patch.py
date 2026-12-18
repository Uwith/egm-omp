#!/usr/bin/env python3
"""Sync runtime files from google/elephant-goldfish-model and apply omp patches."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import validate  # noqa: E402

DEFAULT_UPSTREAM_URL = "https://github.com/google/elephant-goldfish-model.git"
UPSTREAM_REPO_HTTP = "https://github.com/google/elephant-goldfish-model"

REQUIRED_DIRS = (
    ".claude-plugin",
    "skills",
    "agents",
    "resources",
    "assets",
)
REQUIRED_FILES = (
    "LICENSE",
    "plugin.json",
)
OPTIONAL_DIRS = (
    "docs/assets",
)
OPTIONAL_FILES = (
    "NOTICE",
    "NOTICE.txt",
    "docs/claude.md",
    "docs/codex.md",
    "docs/harnesses.md",
    "docs/index.md",
    "docs/getting_started.md",
    "docs/faq.md",
    "docs/privacy.md",
    "docs/releases.md",
)

INDENT_RE = re.compile(r"^( +)\S", re.MULTILINE)


class SyncError(Exception):
    """Raised when syncing, patching, or validating upstream content fails."""


def _run_git(args: list[str], cwd: Path | None = None) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise SyncError(
            f"git {' '.join(args)} failed (exit {proc.returncode}): {proc.stderr.strip()}"
        )
    return proc.stdout.strip()


def _resolve_remote_head(upstream_url: str) -> str:
    out = _run_git(["ls-remote", upstream_url, "HEAD"])
    if not out:
        raise SyncError(f"Empty response from git ls-remote {upstream_url} HEAD")
    sha = out.split()[0].strip().lower()
    if not validate.SHA_RE.match(sha):
        raise SyncError(f"Unexpected remote HEAD SHA: {sha!r}")
    return sha


def _copy_file_safe(src: Path, dst: Path, src_root: Path) -> None:
    if src.is_symlink():
        raise SyncError(f"Refusing to copy symlink from upstream: {src.relative_to(src_root)}")
    resolved = src.resolve()
    if not resolved.is_relative_to(src_root.resolve()):
        raise SyncError(f"Path escapes upstream root: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def _copy_tree_safe(src_dir: Path, dst_dir: Path, src_root: Path) -> None:
    if src_dir.is_symlink():
        raise SyncError(f"Refusing to copy symlinked directory: {src_dir.relative_to(src_root)}")
    for root, dirs, files in os.walk(src_dir, followlinks=False):
        root_path = Path(root)
        rel_dir = root_path.relative_to(src_dir)
        for d in dirs:
            d_path = root_path / d
            if d_path.is_symlink():
                raise SyncError(
                    f"Refusing to copy symlinked directory: {d_path.relative_to(src_root)}"
                )
        for f in files:
            src_file = root_path / f
            dst_file = dst_dir / rel_dir / f
            _copy_file_safe(src_file, dst_file, src_root)


def _stage_runtime_files(src_root: Path, staged_root: Path) -> None:
    src_root = src_root.resolve()
    for rel_dir in REQUIRED_DIRS:
        src_dir = src_root / rel_dir
        if not src_dir.is_dir():
            raise SyncError(f"Upstream missing required directory: {rel_dir}")
        _copy_tree_safe(src_dir, staged_root / rel_dir, src_root)

    for rel_file in REQUIRED_FILES:
        src_file = src_root / rel_file
        if not src_file.is_file():
            raise SyncError(f"Upstream missing required file: {rel_file}")
        _copy_file_safe(src_file, staged_root / rel_file, src_root)

    for rel_dir in OPTIONAL_DIRS:
        src_dir = src_root / rel_dir
        if src_dir.is_dir():
            _copy_tree_safe(src_dir, staged_root / rel_dir, src_root)

    for rel_file in OPTIONAL_FILES:
        src_file = src_root / rel_file
        if src_file.is_file():
            _copy_file_safe(src_file, staged_root / rel_file, src_root)


def _patch_skill_directories(staged_root: Path) -> list[str]:
    notes: list[str] = []
    skills_dir = staged_root / "skills"
    renamed: list[tuple[str, str]] = []
    for subdir in sorted(p for p in skills_dir.iterdir() if p.is_dir()):
        if "_" in subdir.name:
            new_name = subdir.name.replace("_", "-")
            target = skills_dir / new_name
            if target.exists():
                raise SyncError(
                    f"Cannot rename skills/{subdir.name} -> skills/{new_name}: target already exists"
                )
            subdir.rename(target)
            renamed.append((subdir.name, new_name))

    if renamed:
        pairs = ", ".join(f"{old} -> {new}" for old, new in renamed)
        notes.append(f"Patch 1 applied: renamed skill directories ({pairs}).")
    else:
        notes.append(
            "Patch 1 notice: no underscores found in skills/ subdirectories; "
            "upstream may already satisfy omp hyphen naming."
        )
    return notes


def _detect_json_indent(raw_text: str) -> int:
    match = INDENT_RE.search(raw_text)
    if match:
        return len(match.group(1))
    return 2


def _patch_root_plugin_json(staged_root: Path) -> list[str]:
    notes: list[str] = []
    plugin_json = staged_root / "plugin.json"
    raw_text = plugin_json.read_text(encoding="utf-8")
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise SyncError(f"Upstream plugin.json is invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise SyncError(f"Upstream plugin.json must be a JSON object, got {type(data).__name__}")

    if "$schema" in data:
        indent = _detect_json_indent(raw_text)
        del data["$schema"]
        plugin_json.write_text(
            json.dumps(data, indent=indent, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        notes.append("Patch 2 applied: removed '$schema' from root plugin.json.")
    else:
        notes.append(
            "Patch 2 notice: root plugin.json has no '$schema' key; left untouched."
        )
    return notes


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _collect_managed_files(root: Path) -> dict[str, Path]:
    managed: dict[str, Path] = {}
    for rel_dir in REQUIRED_DIRS + OPTIONAL_DIRS:
        base = root / rel_dir
        if base.is_dir():
            for path in base.rglob("*"):
                if path.is_file():
                    managed[path.relative_to(root).as_posix()] = path
    for rel_file in REQUIRED_FILES + OPTIONAL_FILES:
        path = root / rel_file
        if path.is_file():
            managed[rel_file] = path
    return managed


def _apply_staged_changes(repo_root: Path, staged_root: Path) -> tuple[list[str], list[str], list[str]]:
    existing = _collect_managed_files(repo_root)
    incoming = _collect_managed_files(staged_root)

    added: list[str] = []
    modified: list[str] = []
    deleted: list[str] = []

    for rel in sorted(set(existing) - set(incoming)):
        target = repo_root / rel
        target.unlink()
        deleted.append(rel)

    for rel in sorted(incoming):
        src = incoming[rel]
        dst = repo_root / rel
        if rel not in existing:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            added.append(rel)
        elif _file_sha256(src) != _file_sha256(dst):
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            modified.append(rel)

    # Prune empty directories left behind under managed roots.
    for rel_dir in REQUIRED_DIRS + OPTIONAL_DIRS + ("docs",):
        base = repo_root / rel_dir
        if base.is_dir():
            for dirpath, _, _ in os.walk(base, topdown=False):
                p = Path(dirpath)
                try:
                    if not any(p.iterdir()):
                        p.rmdir()
                except OSError:
                    pass

    return added, modified, deleted


def _append_summary(summary_file: Path | None, lines: list[str]) -> None:
    if summary_file is None:
        return
    summary_file.parent.mkdir(parents=True, exist_ok=True)
    with summary_file.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def sync_and_patch(
    repo_root: Path,
    upstream_url: str = DEFAULT_UPSTREAM_URL,
    force: bool = False,
    summary_file: Path | None = None,
    source_dir: Path | None = None,
    upstream_sha: str | None = None,
) -> int:
    repo_root = repo_root.resolve()
    sha_file = repo_root / ".upstream-sha"
    current_sha = sha_file.read_text(encoding="utf-8").strip() if sha_file.is_file() else ""

    if source_dir is None:
        remote_sha = _resolve_remote_head(upstream_url)
        if current_sha == remote_sha and not force:
            msg = f"Up to date with upstream ({remote_sha[:7]}); skipping sync."
            print(msg)
            _append_summary(summary_file, ["### EGM-OMP Sync", "", f"- {msg}"])
            return 0
    else:
        source_dir = source_dir.resolve()
        if upstream_sha:
            remote_sha = upstream_sha.strip().lower()
        elif (source_dir / ".git").exists():
            remote_sha = _run_git(["rev-parse", "HEAD"], cwd=source_dir).lower()
        else:
            raise SyncError("--upstream-sha is required when --source-dir is not a git repo")
        if not validate.SHA_RE.match(remote_sha):
            raise SyncError(f"Invalid upstream SHA: {remote_sha!r}")
        if current_sha == remote_sha and not force:
            msg = f"Up to date with upstream ({remote_sha[:7]}); skipping sync."
            print(msg)
            _append_summary(summary_file, ["### EGM-OMP Sync", "", f"- {msg}"])
            return 0

    with tempfile.TemporaryDirectory(prefix="egm-omp-sync-") as tmp:
        tmp_path = Path(tmp)
        if source_dir is None:
            clone_dir = tmp_path / "upstream"
            _run_git(["clone", "--depth", "1", upstream_url, str(clone_dir)])
            resolved_sha = _run_git(["rev-parse", "HEAD"], cwd=clone_dir).lower()
        else:
            clone_dir = source_dir
            resolved_sha = remote_sha

        staged_dir = tmp_path / "staged"
        staged_dir.mkdir(parents=True, exist_ok=True)
        _stage_runtime_files(clone_dir, staged_dir)

        patch_notes: list[str] = []
        patch_notes.extend(_patch_skill_directories(staged_dir))
        patch_notes.extend(_patch_root_plugin_json(staged_dir))

        errors = validate.validate_tree(staged_dir, check_sha=False)
        if errors:
            detail = "\n".join(f"  - {e}" for e in errors)
            raise SyncError(f"Staged tree failed validation:\n{detail}")

        added, modified, deleted = _apply_staged_changes(repo_root, staged_dir)
        has_file_changes = bool(added or modified or deleted)

        if has_file_changes or not sha_file.is_file():
            sha_file.write_text(f"{resolved_sha}\n", encoding="utf-8")
            sha_updated = True
        else:
            sha_updated = False

    short_sha = resolved_sha[:7]
    for note in patch_notes:
        print(note)

    if has_file_changes:
        print(
            f"Synced upstream {short_sha}: "
            f"+{len(added)} added, ~{len(modified)} modified, -{len(deleted)} deleted."
        )
    elif sha_updated:
        print(f"Initialized .upstream-sha to {short_sha} (no managed file diffs).")
    else:
        print(
            f"No managed runtime file changes at upstream {short_sha}; "
            ".upstream-sha left unchanged."
        )

    summary_lines = [
        "### EGM-OMP Sync Summary",
        "",
        f"- Upstream commit: [`{short_sha}`]({UPSTREAM_REPO_HTTP}/commit/{resolved_sha})",
        f"- Runtime changes: +{len(added)} added, ~{len(modified)} modified, -{len(deleted)} deleted",
        f"- `.upstream-sha` updated: {'yes' if sha_updated else 'no (no managed runtime changes)'}",
    ]
    for note in patch_notes:
        summary_lines.append(f"- {note}")
    _append_summary(summary_file, summary_lines)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sync and patch google/elephant-goldfish-model for Oh My Pi (omp)."
    )
    parser.add_argument(
        "--upstream-url",
        default=DEFAULT_UPSTREAM_URL,
        help=f"Upstream git URL (default: {DEFAULT_UPSTREAM_URL})",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=SCRIPTS_DIR.parent,
        help="Target mirror repository root (default: parent of scripts/)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force sync even if .upstream-sha matches upstream HEAD",
    )
    parser.add_argument(
        "--summary-file",
        type=Path,
        default=None,
        help="Optional Markdown file to append sync summary (e.g. $GITHUB_STEP_SUMMARY)",
    )
    parser.add_argument(
        "--source-dir",
        type=Path,
        default=None,
        help="Optional local upstream directory instead of cloning (for testing)",
    )
    parser.add_argument(
        "--upstream-sha",
        default=None,
        help="Optional upstream SHA override when using --source-dir",
    )
    args = parser.parse_args(argv)

    try:
        return sync_and_patch(
            repo_root=args.repo_root,
            upstream_url=args.upstream_url,
            force=args.force,
            summary_file=args.summary_file,
            source_dir=args.source_dir,
            upstream_sha=args.upstream_sha,
        )
    except SyncError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
