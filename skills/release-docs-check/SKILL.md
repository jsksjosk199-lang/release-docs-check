---
name: release-docs-check
description: Audit Markdown release documentation for broken repository-relative links, fragment anchors, image paths, undefined references, and file name casing. Use before publishing a README, documentation update, or Git tag.
---

# Release Docs Check

Use the [CLI](scripts/release_docs_check.py) with Python 3.10 or newer. Pass selected paths relative to the candidate repository root, or omit them to inspect all Markdown there. Git is needed to inspect a revision.

```bash
python scripts/release_docs_check.py --root /path/to/repo --json README.md docs
python scripts/release_docs_check.py --root /path/to/repo --git-ref v1.0.0 --json
```

Resolve `scripts/release_docs_check.py` under this skill directory. Use the working tree for draft fixes and the exact Git revision for release checks. In Git mode the script reads stored document blobs and looks up their targets in the same tree. A workstation copy can pass while the published tree still lacks an untracked asset.

Report each finding with its file, line, destination, and expected correction. For `case-mismatch`, use the snapshot spelling. For `missing-anchor`, read the target heading or explicit anchor before proposing a replacement. For a missing asset in a Git tree, determine whether the file is absent from the revision or the link points to the wrong path.

The script only reads inputs. Return the checked revision or working-tree scope and the result. Markdown parsing covers conventional single-line repository documentation. Hosted URLs, render quality, site generators, and application-specific router paths need their own checks.
