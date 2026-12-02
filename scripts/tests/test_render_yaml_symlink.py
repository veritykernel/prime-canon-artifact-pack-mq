from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SOURCE = Path(__file__).resolve().parents[2]
SUBJECT = "subject-0001"
sys.path.insert(0, str(SOURCE / "scripts"))
from secure_repo_yaml import read_repo_yaml, replace_repo_yaml


class RenderYamlSymlinkTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.repo = self.root / "repo"
        for name in ("canon", "receipts", "views", "schemas", "control", "work_orders"):
            source = SOURCE / name
            if source.exists():
                shutil.copytree(source, self.repo / name)

    def render(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SOURCE / "scripts" / "build_rendered_projection.py"),
             str(self.repo), SUBJECT],
            capture_output=True, text=True, timeout=20,
        )

    def assert_symlink_rejected(self, path: Path) -> None:
        outside = self.root / "outside.yaml"
        original = path.read_bytes()
        outside.write_bytes(original)
        path.unlink()
        path.symlink_to(outside)
        result = self.render()
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertIn("unsafe repository YAML", result.stderr)
        self.assertEqual(outside.read_bytes(), original)
        self.assertTrue(path.is_symlink())

    def test_regular_render_succeeds(self) -> None:
        result = self.render()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_current_view_symlink_cannot_overwrite_external_file(self) -> None:
        self.assert_symlink_rejected(self.repo / "views/current" / f"{SUBJECT}.yaml")

    def test_corpus_index_symlink_cannot_overwrite_external_file(self) -> None:
        self.assert_symlink_rejected(self.repo / "canon/corpora" / SUBJECT / "index.yaml")

    def test_node_symlink_cannot_overwrite_external_file(self) -> None:
        self.assert_symlink_rejected(self.repo / "canon/nodes" / SUBJECT / "node-0001.yaml")

    def test_receipt_symlink_cannot_overwrite_external_file(self) -> None:
        self.assert_symlink_rejected(self.repo / "receipts/immutable" / SUBJECT / "render-execution.yaml")

    def test_current_view_parent_symlink_cannot_redirect_render(self) -> None:
        current = self.repo / "views/current"
        outside = self.root / "outside"
        shutil.copytree(current, outside)
        shutil.rmtree(current)
        current.symlink_to(outside, target_is_directory=True)
        before = (outside / f"{SUBJECT}.yaml").read_bytes()
        result = self.render()
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertIn("unsafe repository YAML parent", result.stderr)
        self.assertEqual((outside / f"{SUBJECT}.yaml").read_bytes(), before)

    def test_repository_ancestor_symlink_is_rejected(self) -> None:
        alias = self.root / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        linked_repo = alias / "repo"
        path = linked_repo / "views/current" / f"{SUBJECT}.yaml"
        with self.assertRaisesRegex(SystemExit, "unsafe repository YAML parent"):
            read_repo_yaml(linked_repo, path)

    def test_exclusive_temp_collision_preserves_other_file(self) -> None:
        view = self.repo / "views/current" / f"{SUBJECT}.yaml"
        original = view.read_bytes()
        collision = view.parent / f".{view.name}.{'a' * 24}.tmp"
        collision.write_text("KEEP")
        with patch("secure_repo_yaml.secrets.token_hex", return_value="a" * 24):
            with self.assertRaises(FileExistsError):
                replace_repo_yaml(
                    self.repo, view, b"replacement",
                    expected_sha256=hashlib.sha256(original).hexdigest(),
                )
        self.assertEqual(collision.read_text(), "KEEP")
        self.assertEqual(view.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
