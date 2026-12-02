import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/release-docs-check/scripts/release_docs_check.py"


class ReleaseDocsTests(unittest.TestCase):
    def cli(self, *args, status):
        result = subprocess.run([sys.executable, str(SCRIPT), "--json", *map(str, args)],
                                cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, status, result.stdout or result.stderr)
        return json.loads(result.stdout) if status != 2 else result.stderr

    def test_passing_and_failing_examples(self):
        good = self.cli("examples/guide.md", status=0)
        self.assertEqual(good["links_seen"], 4)
        broken = self.cli("examples/broken.fixture", status=1)
        self.assertEqual([(item["line"], item["code"]) for item in broken["findings"]],
                         [(3, "case-mismatch"), (4, "missing-anchor"), (5, "missing-image")])

    def test_code_and_comments_with_unclosed_example(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text("```html\n<!--\n[ignored](missing.md)\n```\n"
                                             "`[ignore](no.md)` and `<!--`\n"
                                             "<!-- [hidden](ghost.md)\n[hidden](gone.md) -->\n"
                                             "[visible](absent.md)\n", encoding="utf-8")
            result = self.cli("--root", root, status=1)
            self.assertEqual([(item["line"], item["target"]) for item in result["findings"]],
                             [(8, "absent.md")])

    def test_spaces_unicode_headings_and_parent_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            (docs / "Guide (v2).md").write_text("复习（第二版）\n----------------\n"
                                               "## Hello_World\n## Hello_World\n", encoding="utf-8")
            (root / "README.md").write_text("[Unicode](<docs/Guide (v2).md#复习第二版>)\n"
                                             "[Duplicate](/docs/Guide%20%28v2%29.md#hello_world-1)\n"
                                             "[Picture](../../outside.png)\n"
                                             "[name][missing]\n", encoding="utf-8")
            report = self.cli("--root", root, status=1)
            self.assertEqual([(item["line"], item["code"]) for item in report["findings"]],
                             [(3, "outside-root"), (4, "undefined-reference")])

    def test_relative_html_assets_and_named_fragment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text("<a id='Target'></a>\n<a href='#Target'>Skip</a>\n"
                                             "<img src='missing.png' alt='diagram'>\n", encoding="utf-8")
            report = self.cli("--root", root, status=1)
            self.assertEqual(report["links_seen"], 2)
            self.assertEqual([item["code"] for item in report["findings"]], ["missing-image"])

    @unittest.skipUnless(shutil.which("git"), "git not available")
    def test_revision_uses_committed_text_and_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            doc = root / "README.md"
            doc.write_text("![Local image](local.png)\n", encoding="utf-8")
            (root / "local.png").write_bytes(b"demo")

            def git(*args):
                subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=True)

            git("init", "-q")
            git("add", "README.md")
            git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "-c", "commit.gpgsign=false", "commit", "-qm", "Create a fixture revision")
            self.cli("--root", root, status=0)
            doc.write_text("# Updated draft with no links\n", encoding="utf-8")
            report = self.cli("--root", root, "--git-ref", "HEAD", "README.md", status=1)
            self.assertEqual([item["code"] for item in report["findings"]], ["missing-image"])


if __name__ == "__main__":
    unittest.main()
