# Release Docs Check

Catch the broken GitHub README link that works on your laptop. This local CLI checks Markdown paths, heading anchors, file name casing, and images in your working tree or the Git revision you intend to ship.

| Finding | Example |
| --- | --- |
| `case-mismatch` | The README links to `Docs/Guide.md`, but the tree contains `docs/Guide.md`. |
| `missing-anchor` | The link still points to a heading that was renamed. |
| `missing-image` | A screenshot was created locally and missed the release commit. |
| `undefined-reference` | A full Markdown reference points to a label with no definition. |

## Try it

Run from this repository with Python 3.10 or later.

```bash
python skills/release-docs-check/scripts/release_docs_check.py examples/guide.md
python skills/release-docs-check/scripts/release_docs_check.py examples/broken.fixture
```

The [passing example](examples/guide.md) includes a same-file heading link, a duplicate heading anchor, an explicit HTML anchor, and a reference-style image. The failing example shows the release blockers with their line numbers.

```text
examples/broken.fixture:3 case-mismatch 'Guide.md': Snapshot casing: examples/guide.md
examples/broken.fixture:4 missing-anchor 'guide.md#old-setup': No heading or custom anchor named 'old-setup' in examples/guide.md.
examples/broken.fixture:5 missing-image 'assets/untracked.png': Missing from snapshot: examples/assets/untracked.png
```

## Check your release

Use a full path to the script if it lives outside the repository you're checking. Supply `--root` as the base for relative paths. Supply optional positional paths to limit the Markdown files scanned. Link destinations can still resolve anywhere inside that root.

```bash
python /path/to/release_docs_check.py --root /path/to/repo README.md docs
python /path/to/release_docs_check.py --root /path/to/repo --git-ref HEAD --json README.md docs
```

The second command reads the exact committed Markdown files, paths, and image references from `HEAD`. Use the release tag or commit SHA for reproducible results. Git mode uses the local object database and works without network access.

Exit `0` means no findings. Exit `1` means findings. Exit `2` means the selected input or snapshot could not be read. JSON reports include each file, line, finding code, raw target, and message.

## Agent Skill

Add the [skill folder](skills/release-docs-check/SKILL.md) to your agent's skills directory. Ask the agent to use `release-docs-check` on your release candidate and give the file and line for each finding.

## Scope

The parser covers single-line inline links and images, full and collapsed reference links, defined shortcut references, ATX and basic Setext headings, and single-line HTML `a`, `img`, and `source` attributes. It ignores line-level fenced code blocks, indented code, comments, external URLs, and query components. URL paths are resolved with GitHub-style repository roots and exact filename casing. Symlinks and submodules are reported as unverifiable targets.

Checks for anchors in Markdown cover ordinary GitHub-style heading IDs and `a` names or IDs. Complex CommonMark containers, multiline constructs, generated routes, extensionless site links, browser rendering, non-Markdown fragments, and image decoding are outside the checks.

## Related checks

- [Artifact Acceptance](https://github.com/jsksjosk199-lang/artifact-acceptance) — Check that all promised files are present in the release bundle and record their hashes.

Run the tests with `python -m unittest discover -s tests`. Git is required for the revision-mode test.
