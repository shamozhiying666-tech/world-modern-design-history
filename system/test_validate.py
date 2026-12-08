"""Isolated fixture tests; no private readings are required."""

from copy import deepcopy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from validate import validate  # noqa: E402


SCRIPT = Path(__file__).with_name("validate.py")
PROFILES = {
    "copys_core": "person institution place work publication term procedure event",
    "handbook_extension": "family political_entity civilization culture building archive concept",
}


class ValidateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "system").mkdir()
        self.tax = {
            "taxonomy_version": "1.0",
            "classes": [
                {"id": value, "label_zh": f"示例 {value}", "profile": profile}
                for profile, values in PROFILES.items()
                for value in values.split()
            ],
        }
        self.registry = {
            "work_id": "test-collection",
            "works": [
                {"id": "alpha", "chapter_start": 1, "chapter_end": 18, "independence_group": "g1"},
                {"id": "beta", "chapter_start": 19, "chapter_end": 37, "independence_group": "g2"},
            ],
            "chapters": [
                {
                    "chapter": chapter,
                    "source_id": "alpha" if chapter <= 18 else "beta",
                    "pdf_pages": 43 if chapter <= 19 else 42,
                    "reading_path": f"local/readings/{chapter:02}.md",
                }
                for chapter in range(1, 38)
            ],
        }

    def write_fixture(self):
        for name, data in (("taxonomy", self.tax), ("source-registry", self.registry)):
            (self.root / "system" / f"{name}.yml").write_text(
                yaml.safe_dump(data, allow_unicode=True), encoding="utf-8"
            )

    def test_valid_fixture_optional_readings(self):
        self.write_fixture()
        self.assertEqual(validate(self.root), [])
        self.registry["chapters"][0].pop("reading_path")
        self.write_fixture()
        self.assertEqual(validate(self.root), [])

    def test_duplicate_and_wrong_profile(self):
        self.tax["classes"][0]["profile"] = "handbook_extension"
        self.tax["classes"][1]["id"] = self.tax["classes"][2]["id"]
        self.write_fixture()
        errors = "\n".join(validate(self.root))
        self.assertIn("duplicate class", errors)
        self.assertIn("copys_core: missing class IDs: institution, person", errors)
        self.assertIn("handbook_extension: unexpected class IDs: person", errors)

    def test_duplicate_and_missing_chapter(self):
        self.registry["chapters"][-1] = deepcopy(self.registry["chapters"][-2])
        self.write_fixture()
        errors = "\n".join(validate(self.root))
        self.assertIn("duplicate chapter 36", errors)
        self.assertIn("missing chapters: 37", errors)

    def test_bad_page_counts_and_work_range(self):
        self.registry["works"][1]["chapter_start"] = 18
        self.registry["chapters"][0].update(pdf_pages=True, source_id="beta")
        self.write_fixture()
        errors = "\n".join(validate(self.root))
        self.assertIn("chapter 18 already covered", errors)
        self.assertIn("pdf_pages: expected a positive integer", errors)
        self.assertIn("chapter 1 not in range", errors)
        self.assertIn("expected 1573 PDF pages total", errors)

    def test_unsafe_reading_paths(self):
        for candidate in ("../outside", "a/../b", "/tmp/abs", "C:/x", "a\\b", "a//b"):
            with self.subTest(candidate=candidate):
                self.registry["chapters"][0]["reading_path"] = candidate
                self.write_fixture()
                self.assertIn("unsafe repository-relative path", "\n".join(validate(self.root)))

    def test_require_local_reading_paths(self):
        self.write_fixture()
        self.assertEqual(len(validate(self.root, require_reading_paths=True)), 37)
        for row in self.registry["chapters"]:
            path = self.root / row["reading_path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        self.assertEqual(validate(self.root, require_reading_paths=True), [])

    def test_symlink_escape(self):
        with tempfile.TemporaryDirectory() as other_dir:
            target = Path(other_dir)
            try:
                (self.root / "local").symlink_to(target, target_is_directory=True)
            except (NotImplementedError, OSError):
                self.skipTest("directory symlinks unavailable")
            self.write_fixture()
            self.assertIn("path escapes repository via symlink", "\n".join(validate(self.root)))

    def test_duplicate_yaml_key(self):
        self.write_fixture()
        path = self.root / "system/taxonomy.yml"
        with path.open("a", encoding="utf-8") as out:
            out.write("taxonomy_version: 2\n")
        self.assertIn("duplicate mapping key", "\n".join(validate(self.root)))

    def test_cli_unknown_flag_and_bad_root(self):
        args = [sys.executable, "-B", str(SCRIPT)]
        bad_flag = subprocess.run([*args, "--not-a-flag"], capture_output=True, text=True)
        self.assertEqual(bad_flag.returncode, 2)
        self.assertIn("unrecognized arguments", bad_flag.stderr)
        bad_root = subprocess.run(
            [*args, "--repo-root", str(self.root / "missing")], capture_output=True, text=True
        )
        self.assertEqual(bad_root.returncode, 1)
        self.assertIn("not accessible", bad_root.stderr)


if __name__ == "__main__":
    unittest.main()
