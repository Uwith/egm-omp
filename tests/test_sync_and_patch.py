#!/usr/bin/env python3
"""Unit tests for sync_and_patch.py and validate.py."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import sync_and_patch  # noqa: E402
import validate  # noqa: E402

SHA_1 = "1" * 40
SHA_2 = "2" * 40


def _make_upstream_fixture(
    root: Path,
    *,
    skill_dir_name: str = "egm_brainstorm",
    skill_fm_name: str = "egm-brainstorm",
    include_schema: bool = True,
    indent: int = 4,
) -> Path:
    (root / ".claude-plugin" / "agents").mkdir(parents=True, exist_ok=True)
    (root / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps({"name": "egm", "plugins": [{"name": "egm", "source": "./"}]}, indent=2) + "\n",
        encoding="utf-8",
    )
    (root / ".claude-plugin" / "plugin.json").write_text(
        json.dumps(
            {
                "name": "egm",
                "agents": ["./.claude-plugin/agents/design_critic.md"],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (root / ".claude-plugin" / "agents" / "design_critic.md").write_text(
        "# Design Critic\n", encoding="utf-8"
    )

    plugin_obj: dict = {}
    if include_schema:
        plugin_obj["$schema"] = "https://example.com/plugin.schema.json"
    plugin_obj["name"] = "egm"
    plugin_obj["version"] = "0.2.0"
    plugin_obj["license"] = "Apache-2.0"
    (root / "plugin.json").write_text(
        json.dumps(plugin_obj, indent=indent) + "\n",
        encoding="utf-8",
    )

    (root / "LICENSE").write_text("Apache License 2.0\n", encoding="utf-8")
    (root / "agents").mkdir(exist_ok=True)
    (root / "agents" / "design_critic.md").write_text("# Design Critic\n", encoding="utf-8")
    (root / "resources").mkdir(exist_ok=True)
    (root / "resources" / "README.md").write_text("# Resources\n", encoding="utf-8")
    (root / "assets").mkdir(exist_ok=True)
    (root / "assets" / "icon.svg").write_text("<svg/>\n", encoding="utf-8")

    skill_dir = root / "skills" / skill_dir_name
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {skill_fm_name}\ndisable-model-invocation: true\n---\n\n# Body\nVerbatim content.\n",
        encoding="utf-8",
    )

    # Non-managed directory to verify filtering and no-op SHA behavior.
    (root / "site").mkdir(exist_ok=True)
    (root / "site" / "index.html").write_text("<html>v1</html>\n", encoding="utf-8")
    return root


class SyncAndPatchTests(unittest.TestCase):
    def test_patch_underscores_and_schema_and_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            upstream = _make_upstream_fixture(
                tmp_path / "upstream",
                skill_dir_name="egm_brainstorm",
                skill_fm_name="egm-brainstorm",
                include_schema=True,
                indent=4,
            )
            target = tmp_path / "target"
            target.mkdir()
            (target / "README.md").write_text("local readme\n", encoding="utf-8")

            rc = sync_and_patch.sync_and_patch(
                repo_root=target,
                source_dir=upstream,
                upstream_sha=SHA_1,
            )
            self.assertEqual(rc, 0)
            self.assertEqual((target / ".upstream-sha").read_text(encoding="utf-8").strip(), SHA_1)
            self.assertTrue((target / "skills" / "egm-brainstorm" / "SKILL.md").is_file())
            self.assertFalse((target / "skills" / "egm_brainstorm").exists())
            self.assertFalse((target / "site").exists())
            self.assertEqual((target / "README.md").read_text(encoding="utf-8"), "local readme\n")

            expected_skill = (upstream / "skills" / "egm_brainstorm" / "SKILL.md").read_bytes()
            actual_skill = (target / "skills" / "egm-brainstorm" / "SKILL.md").read_bytes()
            self.assertEqual(actual_skill, expected_skill)

            plugin_text = (target / "plugin.json").read_text(encoding="utf-8")
            plugin_data = json.loads(plugin_text)
            self.assertNotIn("$schema", plugin_data)
            self.assertEqual(list(plugin_data.keys()), ["name", "version", "license"])
            self.assertIn('\n    "name": "egm"', plugin_text)
            self.assertEqual(validate.validate_tree(target, check_sha=True), [])

            # Second run with --force must be idempotent.
            rc2 = sync_and_patch.sync_and_patch(
                repo_root=target,
                source_dir=upstream,
                upstream_sha=SHA_1,
                force=True,
            )
            self.assertEqual(rc2, 0)
            self.assertEqual((target / "plugin.json").read_text(encoding="utf-8"), plugin_text)
            self.assertEqual(
                (target / "skills" / "egm-brainstorm" / "SKILL.md").read_bytes(),
                expected_skill,
            )

    def test_no_schema_is_left_byte_for_byte_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            upstream = _make_upstream_fixture(
                tmp_path / "upstream",
                skill_dir_name="egm-brainstorm",
                skill_fm_name="egm-brainstorm",
                include_schema=False,
                indent=2,
            )
            raw_plugin = '{\n  "name": "egm",\n  "version": "0.2.0"\n}\n'
            (upstream / "plugin.json").write_text(raw_plugin, encoding="utf-8")

            target = tmp_path / "target"
            target.mkdir()
            rc = sync_and_patch.sync_and_patch(
                repo_root=target,
                source_dir=upstream,
                upstream_sha=SHA_1,
            )
            self.assertEqual(rc, 0)
            self.assertEqual((target / "plugin.json").read_text(encoding="utf-8"), raw_plugin)

    def test_noop_sync_does_not_update_upstream_sha(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            upstream = _make_upstream_fixture(tmp_path / "upstream")
            target = tmp_path / "target"
            target.mkdir()

            self.assertEqual(
                sync_and_patch.sync_and_patch(
                    repo_root=target,
                    source_dir=upstream,
                    upstream_sha=SHA_1,
                ),
                0,
            )
            self.assertEqual((target / ".upstream-sha").read_text(encoding="utf-8").strip(), SHA_1)

            # Change only an unmanaged file and bump upstream SHA.
            (upstream / "site" / "index.html").write_text("<html>v2</html>\n", encoding="utf-8")
            self.assertEqual(
                sync_and_patch.sync_and_patch(
                    repo_root=target,
                    source_dir=upstream,
                    upstream_sha=SHA_2,
                ),
                0,
            )
            self.assertEqual((target / ".upstream-sha").read_text(encoding="utf-8").strip(), SHA_1)

    def test_validation_failures_do_not_mutate_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            upstream = _make_upstream_fixture(tmp_path / "upstream")
            target = tmp_path / "target"
            target.mkdir()

            # Initial valid sync.
            sync_and_patch.sync_and_patch(
                repo_root=target,
                source_dir=upstream,
                upstream_sha=SHA_1,
            )

            # Break upstream frontmatter name mismatch.
            (upstream / "skills" / "egm_brainstorm" / "SKILL.md").write_text(
                "---\nname: wrong-name\n---\n", encoding="utf-8"
            )
            with self.assertRaises(sync_and_patch.SyncError):
                sync_and_patch.sync_and_patch(
                    repo_root=target,
                    source_dir=upstream,
                    upstream_sha=SHA_2,
                )
            # Existing target remains intact at SHA_1.
            self.assertEqual((target / ".upstream-sha").read_text(encoding="utf-8").strip(), SHA_1)
            self.assertEqual(validate.validate_tree(target, check_sha=True), [])

    def test_validate_catches_bad_dir_missing_skill_md_and_invalid_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = _make_upstream_fixture(
                tmp_path / "repo",
                skill_dir_name="egm_bad",
                skill_fm_name="egm_bad",
                include_schema=True,
            )
            (root / ".upstream-sha").write_text(SHA_1 + "\n", encoding="utf-8")
            (root / ".claude-plugin" / "marketplace.json").write_text("{bad json", encoding="utf-8")
            (root / "skills" / "egm_bad" / "SKILL.md").unlink()

            errors = validate.validate_tree(root, check_sha=True)
            joined = "\n".join(errors)
            self.assertIn("marketplace.json", joined)
            self.assertIn("$schema", joined)
            self.assertIn("^[a-z0-9-]+$", joined)
            self.assertIn("missing SKILL.md", joined)

    def test_live_repo_passes_validation_when_synced(self) -> None:
        if (REPO_ROOT / ".upstream-sha").is_file():
            self.assertEqual(validate.validate_tree(REPO_ROOT, check_sha=True), [])


if __name__ == "__main__":
    unittest.main()
