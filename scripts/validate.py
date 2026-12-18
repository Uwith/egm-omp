#!/usr/bin/env python3
"""Validate an egm-omp repository or staged sync tree."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SKILL_DIR_RE = re.compile(r"^[a-z0-9-]+$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.DOTALL)
NAME_LINE_RE = re.compile(r"^name:\s*(.+?)\s*$", re.MULTILINE)


class ValidationError(Exception):
    """Raised when one or more repository structure checks fail."""


def _load_json_object(path: Path, label: str) -> dict:
    if not path.is_file():
        raise ValidationError(f"Missing required JSON file: {label}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValidationError(f"Invalid JSON in {label}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValidationError(f"Expected JSON object in {label}, got {type(data).__name__}")
    return data


def _extract_frontmatter_name(skill_md: Path) -> str | None:
    text = skill_md.read_text(encoding="utf-8")
    fm_match = FRONTMATTER_RE.match(text)
    if not fm_match:
        return None
    name_match = NAME_LINE_RE.search(fm_match.group(1))
    if not name_match:
        return None
    raw = name_match.group(1).strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
        raw = raw[1:-1]
    return raw


def validate_tree(root: Path, check_sha: bool = True) -> list[str]:
    """Validate structure and compatibility invariants; return list of errors."""
    errors: list[str] = []
    root = root.resolve()

    # 1. .claude-plugin/marketplace.json
    try:
        marketplace = _load_json_object(
            root / ".claude-plugin" / "marketplace.json",
            ".claude-plugin/marketplace.json",
        )
        plugins = marketplace.get("plugins")
        if not isinstance(plugins, list) or not plugins:
            errors.append(".claude-plugin/marketplace.json: 'plugins' must be a non-empty list")
        elif not any(isinstance(p, dict) and p.get("name") == "egm" for p in plugins):
            errors.append(".claude-plugin/marketplace.json: 'plugins' must contain an 'egm' entry")
    except ValidationError as exc:
        errors.append(str(exc))

    # 2. .claude-plugin/plugin.json
    try:
        claude_plugin = _load_json_object(
            root / ".claude-plugin" / "plugin.json",
            ".claude-plugin/plugin.json",
        )
        agents = claude_plugin.get("agents")
        if agents is not None:
            agent_list = [agents] if isinstance(agents, str) else agents
            if not isinstance(agent_list, list) or not all(isinstance(a, str) for a in agent_list):
                errors.append(".claude-plugin/plugin.json: 'agents' must be a string or list of strings")
            else:
                for rel_agent in agent_list:
                    agent_path = (root / rel_agent).resolve()
                    if not agent_path.is_relative_to(root) or not agent_path.is_file():
                        errors.append(f".claude-plugin/plugin.json: missing agent file '{rel_agent}'")
    except ValidationError as exc:
        errors.append(str(exc))

    # 3. Root plugin.json (must not contain $schema)
    try:
        root_plugin = _load_json_object(root / "plugin.json", "plugin.json")
        if "$schema" in root_plugin:
            errors.append("plugin.json: must not contain '$schema' key")
    except ValidationError as exc:
        errors.append(str(exc))

    # 4. LICENSE
    license_path = root / "LICENSE"
    if not license_path.is_file() or not license_path.read_text(encoding="utf-8").strip():
        errors.append("Missing or empty LICENSE file")

    # 5. skills/ directory and SKILL.md frontmatter consistency
    skills_dir = root / "skills"
    if not skills_dir.is_dir():
        errors.append("Missing required directory: skills/")
    else:
        skill_subdirs = sorted(p for p in skills_dir.iterdir() if p.is_dir())
        if not skill_subdirs:
            errors.append("skills/ directory contains no skill subdirectories")
        for subdir in skill_subdirs:
            name = subdir.name
            if not SKILL_DIR_RE.match(name):
                errors.append(f"skills/{name}: directory name must match ^[a-z0-9-]+$")
            skill_md = subdir / "SKILL.md"
            if not skill_md.is_file():
                errors.append(f"skills/{name}: missing SKILL.md")
            else:
                fm_name = _extract_frontmatter_name(skill_md)
                if fm_name is None:
                    errors.append(f"skills/{name}/SKILL.md: missing YAML frontmatter 'name'")
                elif fm_name != name:
                    errors.append(
                        f"skills/{name}/SKILL.md: frontmatter name '{fm_name}' != directory '{name}'"
                    )

    # 6. .upstream-sha
    if check_sha:
        sha_path = root / ".upstream-sha"
        if not sha_path.is_file():
            errors.append("Missing .upstream-sha file")
        else:
            sha = sha_path.read_text(encoding="utf-8").strip()
            if not SHA_RE.match(sha):
                errors.append(f".upstream-sha: expected 40-char lowercase hex SHA, got '{sha}'")

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate egm-omp repository structure.")
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Repository root to validate (default: parent of scripts/)",
    )
    parser.add_argument(
        "--skip-sha",
        action="store_true",
        help="Skip .upstream-sha validation",
    )
    args = parser.parse_args(argv)

    errors = validate_tree(args.repo_root, check_sha=not args.skip_sha)
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    print(f"Validation passed: {args.repo_root.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
