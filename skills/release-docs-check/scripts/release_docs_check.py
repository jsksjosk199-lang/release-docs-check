#!/usr/bin/env python3
"""Check release Markdown and local assets in a directory or Git revision."""

import argparse
import html
import json
import os
import posixpath
import re
import string
import subprocess
import sys
import unicodedata
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit


MARKDOWN_SUFFIXES = {".md", ".markdown"}
IGNORED_DIRECTORIES = {".git", ".venv", "node_modules", "__pycache__"}
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
ATX = re.compile(r"^ {0,3}#{1,6}(?:\s+|$)(.*)$")
SETEXT = re.compile(r"^ {0,3}(?:=+|-+)\s*$")
DEFINITION = re.compile(r"^ {0,3}\[([^]\n]+)\]:[ \t]*(.+)$")
CODE = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)")
ESCAPE = re.compile(r"\\([" + re.escape(string.punctuation) + r"])")
AUTOLINK = re.compile(r"<(?:[a-z][a-z0-9+.-]*:[^ <>]+|[^<> @]+@[^<> @]+)>", re.IGNORECASE)


class InputError(ValueError):
    """Project files or command inputs are invalid."""


@dataclass(frozen=True)
class Link:
    line: int
    target: str
    kind: str


@dataclass(frozen=True)
class Finding:
    file: str
    line: int
    code: str
    target: str
    message: str


@dataclass
class Document:
    anchors: set[str]
    links: list[Link]
    missing_references: list[Link]


def markdown_file(path: str) -> bool:
    return PurePosixPath(path).suffix.casefold() in MARKDOWN_SUFFIXES


class Snapshot:
    def __init__(self, root: Path, revision: str | None):
        if not root.is_dir():
            raise InputError(f"Project directory does not exist: {root}")
        self.root = root
        self.files: dict[str, str] = {}
        self.dirs = {"."}
        self.objects: dict[str, str] = {}
        self.revision = revision
        if revision is not None:
            self.load_git_tree(revision)
        else:
            self.load_directory()
        self.by_folded_name: dict[str, list[str]] = {}
        for name in sorted(self.files.keys() | self.dirs):
            self.by_folded_name.setdefault(name.casefold(), []).append(name)

    def git(self, *args: str) -> bytes:
        result = subprocess.run(["git", "-C", str(self.root), *args], capture_output=True)
        if result.returncode:
            raise InputError(result.stderr.decode("utf-8", errors="replace").strip() or "Git command failed.")
        return result.stdout

    def load_git_tree(self, revision: str) -> None:
        if self.git("rev-parse", "--show-prefix").strip():
            raise InputError("Set --root to the Git working tree root when using --git-ref.")
        tree = self.git("rev-parse", "--verify", "--end-of-options", f"{revision}^{{tree}}").strip().decode("ascii")
        for record in self.git("ls-tree", "-rz", "--full-tree", tree).split(b"\0"):
            if not record:
                continue
            metadata, path = record.split(b"\t", 1)
            mode, _, object_id = metadata.decode("ascii").split()
            name = path.decode("utf-8", errors="surrogateescape")
            self.files[name] = mode
            self.objects[name] = object_id
            self.dirs.update(parent.as_posix() for parent in PurePosixPath(name).parents)

    def load_directory(self) -> None:
        for base, dirs, files in os.walk(self.root, followlinks=False, onerror=raise_walk_error):
            path = Path(base)
            dirs[:] = sorted(name for name in dirs if name not in IGNORED_DIRECTORIES)
            for name in list(dirs) + files:
                item = path / name
                relative = item.relative_to(self.root).as_posix()
                is_junction = getattr(item, "is_junction", lambda: False)
                if item.is_symlink() or is_junction() or not item.resolve().is_relative_to(self.root):
                    self.files[relative] = "120000"
                    if name in dirs:
                        dirs.remove(name)
                elif item.is_dir():
                    self.dirs.add(relative)
                elif item.is_file():
                    self.files[relative] = "100644"

    def load_text(self, name: str) -> str:
        if self.revision is not None:
            raw = self.git("cat-file", "blob", self.objects[name])
        else:
            path = (self.root / name).resolve()
            if not path.is_relative_to(self.root):
                raise InputError(f"File resolves outside the project: {name}")
            raw = path.read_bytes()
        return raw.decode("utf-8-sig")


def raise_walk_error(error: OSError) -> None:
    raise error


class LocalHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.anchors: set[str] = set()
        self.links: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "a":
            self.anchors.update(value for key in ("id", "name") if (value := values.get(key)))
            if values.get("href"):
                self.links.append((values["href"], "link"))
        if tag in {"img", "source"} and values.get("src"):
            self.links.append((values["src"], "image"))


def without_comments(line: str, open_comment: bool) -> tuple[str, bool]:
    parts = []
    offset = 0
    while offset < len(line):
        token = "-->" if open_comment else "<!--"
        start = line.find(token, offset)
        if start < 0:
            parts.append(" " * (len(line) - offset) if open_comment else line[offset:])
            return "".join(parts), open_comment
        end = start + len(token)
        if open_comment:
            parts.append(" " * (end - offset))
        else:
            inline_code = next((match for match in CODE.finditer(line, offset)
                                if match.start() < start < match.end()), None)
            if inline_code:
                parts.append(line[offset:inline_code.end()])
                offset = inline_code.end()
                continue
            parts.extend((line[offset:start], " " * len(token)))
        offset = end
        open_comment = not open_comment
    return "".join(parts), open_comment


def visible_lines(text: str) -> list[tuple[int, str]]:
    lines = text.splitlines()
    if lines and lines[0].strip() == "---" and len(lines) > 1 and re.match(r"[\w-]+:\s", lines[1]):
        for index in range(2, len(lines)):
            if lines[index].strip() in {"---", "..."}:
                lines[:index + 1] = [""] * (index + 1)
                break
    active_fence = ""
    open_comment = False
    result = []
    for number, line in enumerate(lines, 1):
        fence = FENCE.match(line)
        if active_fence:
            if fence and fence[1].startswith(active_fence) and not fence[2].strip():
                active_fence = ""
            result.append((number, ""))
        elif fence and not open_comment:
            active_fence = fence[1]
            result.append((number, ""))
        else:
            if not open_comment and line.startswith(("    ", "\t")):
                result.append((number, ""))
                continue
            visible, open_comment = without_comments(line, open_comment)
            result.append((number, visible))
    return result


def slug(text: str) -> str:
    text = re.sub(r"[!]?\[([^]]+)\](?:\([^)]*\)|\[[^]]*\])", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(ESCAPE.sub(r"\1", text)).lower().replace(" ", "-")
    return "".join(char for char in text if char in "_-" or unicodedata.category(char)[0] in "LMN")


def label_key(label: str) -> str:
    return " ".join(ESCAPE.sub(r"\1", label).casefold().split())


def is_escaped(text: str, index: int) -> bool:
    start = index
    while index and text[index - 1] == "\\":
        index -= 1
    return (start - index) % 2 != 0


def closing_bracket(text: str, opening: int) -> int | None:
    depth = 1
    for index in range(opening + 1, len(text)):
        if is_escaped(text, index):
            continue
        if text[index] == "[":
            depth += 1
        if text[index] == "]":
            depth -= 1
            if not depth:
                return index
    return None


def destination(text: str) -> tuple[str, int] | None:
    """Get a single-line angle-wrapped or bare destination and its end offset."""
    start = len(text) - len(text.lstrip())
    if start == len(text):
        return None
    if text[start] == "<":
        closing = next((i for i in range(start + 1, len(text))
                        if text[i] == ">" and not is_escaped(text, i)), None)
        return (text[start + 1:closing], closing + 1) if closing is not None else None
    depth = 0
    end = start
    for end in range(start, len(text)):
        char = text[end]
        if is_escaped(text, end):
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            if not depth:
                break
            depth -= 1
        elif char.isspace() and not depth:
            break
    else:
        end = len(text)
    if depth:
        return None
    return text[start:end], end


def inline_links(line: str, number: int, definitions: dict[str, str]) -> tuple[list[Link], list[Link]]:
    hidden = lambda match: " " * len(match[0])
    line = AUTOLINK.sub(hidden, CODE.sub(hidden, line))
    links = []
    missing = []
    consumed: set[int] = set()
    for opener in re.finditer(r"\[", line):
        start = opener.start()
        if start in consumed or is_escaped(line, start):
            continue
        end = closing_bracket(line, start)
        if end is None:
            continue
        kind = "image" if start > 0 and line[start - 1] == "!" and not is_escaped(line, start - 1) else "link"
        name = line[start + 1:end]
        tail = line[end + 1:]
        if tail.startswith("("):
            parsed = destination(tail[1:])
            if parsed:
                target, offset = parsed
                rest = tail[1 + offset:]
                if re.match(r'''^(?:[ \t]+(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\([^)]*\)))?[ \t]*\)''', rest):
                    links.append(Link(number, target, kind))
            continue
        if tail.startswith("["):
            ref_end = closing_bracket(tail, 0)
            if ref_end is not None:
                name = tail[1:ref_end] or name
                consumed.add(end + 1)
                key = label_key(name)
                if key and not key.startswith("^") and key not in definitions:
                    missing.append(Link(number, name, kind))
        key = label_key(name)
        if key in definitions:
            links.append(Link(number, definitions[key], kind))
    return links, missing


def parse_markdown(text: str) -> Document:
    lines = visible_lines(text)
    definitions = {}
    definition_lines = set()
    for number, line in lines:
        definition = DEFINITION.match(line)
        if definition and not definition[1].startswith("^"):
            parsed = destination(definition[2])
            if parsed and parsed[0]:
                definitions.setdefault(label_key(definition[1]), parsed[0])
                definition_lines.add(number)

    anchors: set[str] = set()
    heading_ids: set[str] = set()
    links = []
    missing = []
    previous = ""
    for number, line in lines:
        if number in definition_lines:
            previous = ""
            continue
        heading = ATX.match(line)
        title = re.sub(r"[ \t]+#+[ \t]*$", "", heading[1]) if heading else ""
        if not heading and previous and SETEXT.fullmatch(line):
            title = previous.strip()
        if title:
            base = slug(title.strip())
            candidate = base
            repeat = 1
            while candidate in heading_ids:
                candidate = f"{base}-{repeat}"
                repeat += 1
            heading_ids.add(candidate)
        if heading or SETEXT.fullmatch(line) or re.match(r"^\s*(?:[>]|[-+*]\s|\d+[.)]\s)", line):
            previous = ""
        else:
            previous = line

        parser = LocalHTML()
        parser.feed(CODE.sub(lambda match: " " * len(match[0]), line))
        anchors.update(parser.anchors)
        links.extend(Link(number, target, kind) for target, kind in parser.links)
        parsed_links, parsed_missing = inline_links(line, number, definitions)
        links.extend(parsed_links)
        missing.extend(parsed_missing)
    return Document(anchors | heading_ids, links, missing)


def select_files(snapshot: Snapshot, inputs: list[str]) -> list[str]:
    selected = set()
    candidates = {name for name, mode in snapshot.files.items()
                  if mode.startswith("100") and markdown_file(name)}
    for selection in inputs or ["."]:
        name = posixpath.normpath(selection.replace("\\", "/"))
        if name in snapshot.dirs:
            prefix = "" if name == "." else name + "/"
            selected.update(path for path in candidates if path.startswith(prefix))
        elif snapshot.files.get(name, "").startswith("100"):
            selected.add(name)
        else:
            raise InputError(f"Selection is missing or unreadable in this snapshot: {selection}")
    if not selected:
        raise InputError("No Markdown files found in the selected scope.")
    return sorted(selected)


def check_link(snapshot: Snapshot, cache: dict[str, Document], file: str, link: Link) -> Finding | None:
    def finding(code: str, message: str) -> Finding:
        return Finding(file, link.line, code, link.target, message)

    try:
        url = urlsplit(html.unescape(ESCAPE.sub(r"\1", link.target)))
    except ValueError as error:
        return finding("invalid-url", str(error))
    if url.scheme or url.netloc or link.target.startswith("//"):
        return None
    local = unquote(url.path)
    if "\\" in local or "\0" in local:
        return finding("invalid-path", "Use forward slashes in repository URLs.")
    parent = "" if local.startswith("/") else posixpath.dirname(file)
    name = posixpath.normpath(posixpath.join(parent, local.lstrip("/"))) if local else file
    if name == ".." or name.startswith("../"):
        return finding("outside-root", "Path resolves outside the repository root.")
    mode = snapshot.files.get(name)
    if mode is None and name not in snapshot.dirs:
        matches = snapshot.by_folded_name.get(name.casefold())
        if matches:
            return finding("case-mismatch", f"Snapshot casing: {', '.join(matches)}")
        return finding("missing-image" if link.kind == "image" else "missing-path", f"Missing from snapshot: {name}")
    if mode and not mode.startswith("100"):
        return finding("unverifiable-target", f"Target is a symlink or submodule: {name}")
    if link.kind == "image" and name in snapshot.dirs:
        return finding("invalid-image", f"Image resolves to a directory: {name}")
    if url.fragment and (markdown_file(name) or name == file) and name not in snapshot.dirs and link.kind == "link":
        if name not in cache:
            cache[name] = parse_markdown(snapshot.load_text(name))
        anchor = unquote(url.fragment)
        if anchor not in cache[name].anchors:
            return finding("missing-anchor", f"No heading or custom anchor named {anchor!r} in {name}.")
    return None


def scan(snapshot: Snapshot, files: list[str]) -> dict:
    cache: dict[str, Document] = {}
    findings = []
    checked = 0
    for file in files:
        if file not in cache:
            cache[file] = parse_markdown(snapshot.load_text(file))
        document = cache[file]
        for missing in document.missing_references:
            findings.append(Finding(file, missing.line, "undefined-reference", missing.target,
                                    "Add a definition for this Markdown reference label."))
        for link in document.links:
            checked += 1
            finding = check_link(snapshot, cache, file, link)
            if finding:
                findings.append(finding)
    findings.sort(key=lambda item: (item.file, item.line, item.code, item.target))
    return {"version": 1, "files": len(files), "links_seen": checked,
            "findings": [asdict(item) for item in findings]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", metavar="PATH", help="Repository-relative files or directories")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="Project root, defaults to the current directory")
    parser.add_argument("--git-ref", metavar="REV", help="Audit Git blobs at a ref instead of the working tree")
    parser.add_argument("--json", action="store_true", help="Output a JSON report")
    args = parser.parse_args(argv)
    try:
        snapshot = Snapshot(args.root.resolve(), args.git_ref)
        report = scan(snapshot, select_files(snapshot, args.paths))
    except (OSError, ValueError, RuntimeError) as error:
        print(f"release-docs-check: {error}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=True, indent=2))
    else:
        for item in report["findings"]:
            print(f"{item['file']}:{item['line']} {item['code']} {item['target']!r}: {item['message']}")
        print(f"{report['files']} Markdown file(s), {report['links_seen']} link(s) seen, "
              f"{len(report['findings'])} finding(s).")
    return 1 if report["findings"] else 0


if __name__ == "__main__":
    sys.exit(main())
