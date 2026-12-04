r"""Copy Great Docs' generated Quarto project and adapt it for q2 (Quarto 2).

`great-docs build` writes a Quarto 1 project to `docs/_quarto/default/`. This
copies it to `docs/_q2/` and applies the changes q2 needs, each of which is
something Great Docs would have to do itself to support q2:

- `project.render` globs: q2 matches `*.qmd` against the project root only, so
  they get a `**/` prefix (Quarto 1 matches them at any depth)
- `.doc-Kind.FUNCTION` classes: the `.` in the middle is a parse error in q2
  (Great Docs bug: the enum's repr ends up in the class name)
- Pandoc definition lists (`term`, blank line, `:   definition`): q2 doesn't
  support them, so they become `::: {.definition-list}` divs
- unescaped `*` and `_` in the parameter names (`*args`), member headings and
  member-table links (`[\__init__()](#__init__)`) that Great Docs writes: Pandoc
  reads an unpaired one literally, q2 reports an unclosed emphasis
- literal brackets in parameter lines (`[list[str]]{.doc-parameter-annotation}`):
  q2 reads `[str]` as an empty span and drops the brackets, so the page shows
  `liststr`; they're escaped, as are `*` and `_` in defaults (`"_right"`)
- HTML blocks (`<style>`, `<table>` on the home and package-info pages): q2
  has no CommonMark HTML blocks, so they're put in `{=html}` fences
- `template-partials`: q2 resolves them against each document's directory
  rather than the project, so they're made absolute
- `body-classes`: q2 uses a page's classes instead of the layout ones
  (`nav-sidebar floating nav-fixed`) rather than adding to them, so they're
  added back
- the GitHub widget `<div>` in the navbar: q2 drops it, a `<span>` is kept
- sidebar texts: q2 shows them as plain text, so the escaping done for Quarto 1
  is undone
- Lua filters: q2 has no `quarto.project`, so the interlinks filter (which reads
  `_inv/index.lua` from `quarto.project.offset`) gets the project directory
  instead, and the page-url filter (canonical and og:url links) is skipped. q2
  also doesn't percent-encode the backticks of `[](`~name`)` link targets, which
  is the only form the interlinks filter recognises

Run `great-docs build` first (with `scripts/bin` on PATH, so the sidebar texts
in `_quarto.yml` are escaped). Afterwards, run `q2 render` in `docs/_q2/`, then
GD's `scripts/post-render.py` there (see notes/FINDINGS.md, "q2").

Usage: python scripts/q2_prepare.py
"""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "docs" / "_quarto" / "default"
DEST = ROOT / "docs" / "_q2"

KIND_CLASS_RE = re.compile(r"\.doc-Kind\.([A-Z_]+)")
DD_RE = re.compile(r"^:(?: {3}| *$)")  # `:   text`, or an empty `:`
# `[*exprs]{.doc-parameter-name}`, `### [\__call__()]{.doc-object-name ...}` and
# `| [\__init__()](#__init__)`
GD_NAME_RE = re.compile(
    r"\[([^\]\n]*[*_][^\]\n]*)\](?=\{\.doc-parameter-name\}|\{\.doc-object-name|\(#)"
)


def escape_gd_names(text: str) -> tuple[str, int]:
    def escape(m: re.Match) -> str:
        return "[" + re.sub(r"(?<!\\)([*_])", r"\\\1", m.group(1)) + "]"

    return GD_NAME_RE.subn(escape, text)


def escape_markup(s: str) -> str:
    """Escape the literal text of a line made of Great Docs spans

    `[name]{.cls}` spans and `[text](url)` links are kept; any other bracket pair
    (`list[str]`, the outer brackets of `Literal[["auto"]{.st}]`) is escaped, as
    are `*`, `_` and braces outside attribute blocks (`"_right"` in a default,
    `{str:DataType,}` in a docstring type).
    """
    out: list[str] = []
    closers: list[bool] = []  # for each open `[`: is it a span/link?
    i = 0
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            out.append(s[i : i + 2])
            i += 2
            continue
        if c == "[":
            # find the matching `]` to see whether `{` or `(` follows it
            depth, j = 0, i
            while j < len(s):
                if s[j] == "\\":
                    j += 2
                    continue
                depth += {"[": 1, "]": -1}.get(s[j], 0)
                if depth == 0:
                    break
                j += 1
            keep = j + 1 < len(s) and s[j + 1] in "{("
            closers.append(keep)
            out.append("[" if keep else "\\[")
        elif c == "]" and closers:
            keep = closers.pop()
            out.append("]" if keep else "\\]")
            # copy the attribute block or link target through unchanged
            if keep and i + 1 < len(s) and s[i + 1] in "{(":
                end = s.index("}" if s[i + 1] == "{" else ")", i)
                out.append(s[i + 1 : end + 1])
                i = end
        elif c in "*_{}":
            out.append("\\" + c)
        else:
            out.append(c)
        i += 1
    return "".join(out)


def escape_gd_code_lines(text: str) -> tuple[str, int]:
    """Escape literal text in parameter/attribute lines (`* <code>[name]{...} ...`)"""
    count = 0

    def fix(m: re.Match) -> str:
        nonlocal count
        new = m.group(1) + escape_markup(m.group(2))
        count += new != m.group(0)
        return new

    return re.subn(r"(?m)^(\* <code>|<code>)(\[.*)$", fix, text)[0], count


HTML_BLOCK_RE = re.compile(
    r"<(style|script|table|div|h[1-6]|p|details|section|figure|ul|ol|center|svg)[\s>]",
    re.IGNORECASE,
)


def wrap_html_blocks(text: str) -> tuple[str, int]:
    """Put HTML blocks (a line starting with a block-level tag) in `{=html}` fences

    q2 has no CommonMark HTML blocks: it reads the tags as inline raw HTML and
    the rest as markdown (so CSS in a `<style>` is a parse error). A `<style>`
    or `<script>` block ends at its closing tag, any other at a blank line.
    """
    lines = text.split("\n")
    out: list[str] = []
    count = 0
    i = 0
    in_fence = False
    while i < len(lines):
        line = lines[i]
        if line.startswith("```"):
            in_fence = not in_fence
        m = None if in_fence else HTML_BLOCK_RE.match(line)
        if m is None:
            out.append(line)
            i += 1
            continue
        tag = m.group(1).lower()
        j = i
        if tag in ("style", "script"):
            while j < len(lines) and f"</{tag}>" not in lines[j].lower():
                j += 1
        else:
            while j + 1 < len(lines) and lines[j + 1].strip():
                j += 1
        out += ["```{=html}", *lines[i : j + 1], "```"]
        count += 1
        i = j + 1
    return "\n".join(out), count


def convert_definition_lists(text: str) -> tuple[str, int]:
    """Rewrite Pandoc definition lists as q2 `.definition-list` divs

    A term is a non-blank, unindented line followed by a blank line and a
    `:   ` line. Definitions are indented by four spaces, which is also the
    content indent of the `  - ` item they become, so they're kept as is.
    """
    lines = text.split("\n")
    out: list[str] = []
    count = 0
    i = 0
    in_fence = False

    def is_term(j: int) -> bool:
        return (
            j + 2 < len(lines)
            and lines[j].strip() != ""
            and not lines[j].startswith((" ", ":::", "```"))
            and lines[j + 1].strip() == ""
            and DD_RE.match(lines[j + 2]) is not None
        )

    while i < len(lines):
        line = lines[i]
        if line.startswith("```"):
            in_fence = not in_fence
        if in_fence or not is_term(i):
            out.append(line)
            i += 1
            continue

        count += 1
        out.append("::: {.definition-list}")
        while is_term(i):
            out.append(f"* {lines[i]}")
            out.append("")
            i += 2
            # one or more definitions, each `:   first line` + indented lines
            while i < len(lines) and DD_RE.match(lines[i]):
                first = lines[i][4:] if len(lines[i]) > 4 else ""
                out.append(f"  - {first}".rstrip() if first.strip() else "  -  ")
                i += 1
                while i < len(lines) and (
                    lines[i].startswith("    ") or lines[i].strip() == ""
                ):
                    # a blank line ends the definition unless indented text follows
                    if lines[i].strip() == "":
                        nxt = next((x for x in lines[i:] if x.strip()), "")
                        if not nxt.startswith("    ") and not DD_RE.match(nxt):
                            break
                    out.append(lines[i])
                    i += 1
            # skip blank lines between items, but only when another item follows
            j = i
            while j < len(lines) and lines[j].strip() == "":
                j += 1
            if is_term(j):
                out.append("")
                i = j
        out.append(":::")
    return "\n".join(out), count


BODY_CLASSES_RE = re.compile(r"(?m)^body-classes: *(.*)$")


def sidebar_hrefs(items: list) -> set[str]:
    hrefs: set[str] = set()
    for item in items:
        if isinstance(item, dict):
            if isinstance(item.get("href"), str):
                hrefs.add(item["href"])
            hrefs |= sidebar_hrefs(item.get("contents", []))
    return hrefs


def unescape_sidebar_texts(items: list) -> None:
    """Undo `scripts/escape_sidebar.py`: q2 shows sidebar texts as plain text"""
    for item in items:
        if isinstance(item, dict):
            if isinstance(item.get("text"), str):
                item["text"] = re.sub(r"\\([_*])", r"\1", item["text"])
            unescape_sidebar_texts(item.get("contents", []))


def add_body_classes(text: str, in_sidebar: bool) -> str:
    """q2 uses a page's `body-classes` instead of its layout classes, not with them

    Quarto 1 appends them to `nav-sidebar floating nav-fixed ... quarto-light`,
    and without those the sidebar is laid over the page content.
    """
    base = "nav-sidebar floating nav-fixed" if in_sidebar else "nav-fixed"
    return BODY_CLASSES_RE.sub(
        lambda m: f"body-classes: {base} {m.group(1)} quarto-light", text, count=1
    )


def main() -> None:
    if not SRC.exists():
        sys.exit(f"{SRC} doesn't exist; run `great-docs build` first")
    if DEST.exists():
        shutil.rmtree(DEST)
    shutil.copytree(
        SRC,
        DEST,
        ignore=shutil.ignore_patterns("_site", ".quarto", "*_files"),
    )

    config_path = DEST / "_quarto.yml"
    config = yaml.safe_load(config_path.read_text())
    config["project"]["render"] = [
        p if p.startswith("!") or "/" in p else f"**/{p}"
        for p in config["project"]["render"]
    ]
    html = config["format"]["html"]
    html["template-partials"] = [
        str(DEST / p) for p in html.get("template-partials", [])
    ]
    for side in ("left", "right"):
        for item in config["website"].get("navbar", {}).get(side, []):
            text = item.get("text") if isinstance(item, dict) else None
            # q2 silently drops a `<div>` in navbar text (a `<span>` is kept)
            if isinstance(text, str) and text.startswith("<div"):
                item["text"] = re.sub(r"<(/?)div\b", r"<\1span", text)
    sidebar_pages = sidebar_hrefs(config["website"].get("sidebar", []))
    unescape_sidebar_texts(config["website"].get("sidebar", []))
    config_path.write_text(yaml.safe_dump(config, sort_keys=False, allow_unicode=True))

    lua_patches = {
        "interlinks/interlinks.lua": (
            'local root = quarto.project.offset or "."',
            f'local root = (quarto.project and quarto.project.offset) or "{DEST}"',
        ),
        # Pandoc percent-encodes the backticks of `[](`~top_k`)`, q2 doesn't
        "interlinks/interlinks.lua#2": (
            "local function parse_target(target)\n",
            'local function parse_target(target)\n  target = target:gsub("`", "%%60")\n',
        ),
        "page-url/page-url.lua": (
            "if base == nil or quarto.doc.output_file == nil then return nil end",
            "if base == nil or quarto.doc.output_file == nil or quarto.project == nil"
            " then return nil end",
        ),
    }
    for rel, (old, new) in lua_patches.items():
        path = DEST / "_extensions" / rel.partition("#")[0]
        text = path.read_text()
        if old not in text:
            sys.exit(f"{rel}: patch target not found")
        path.write_text(text.replace(old, new))

    n_kind = n_dl = n_names = n_code = n_html = 0
    for qmd in DEST.rglob("*.qmd"):
        text = qmd.read_text()
        text, k = KIND_CLASS_RE.subn(lambda m: f".doc-{m.group(1).lower()}", text)
        text, d = convert_definition_lists(text)
        text, n = escape_gd_names(text)
        text, c = escape_gd_code_lines(text)
        text, h = wrap_html_blocks(text)
        text = add_body_classes(text, qmd.relative_to(DEST).as_posix() in sidebar_pages)
        n_kind += k
        n_dl += d
        n_names += n
        n_code += c
        n_html += h
        qmd.write_text(text)
    print(f"Wrote {DEST.relative_to(ROOT)}: fixed {n_kind} kind classes, "
          f"converted {n_dl} definition lists, escaped {n_names} names and "
          f"{n_code} parameter lines, wrapped {n_html} HTML blocks",
          file=sys.stderr)  # fmt: skip


if __name__ == "__main__":
    main()
