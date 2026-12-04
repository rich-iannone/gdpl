# Great Docs on the Polars Python API: findings

Experiment: build the Polars Python API reference (https://docs.pola.rs/api/python/stable/reference/)
with Great Docs, from the Polars sources at commit `04e0a7e6` (2026-10-20).

- Polars sources: `src/polars` (copied from `py-polars/src/polars`); the compiled runtime comes
  from the `polars-runtime-32==2.0.0` wheel
- the upstream Sphinx reference (`py-polars/docs/source/reference/`) is in
  `upstream/sphinx-reference/`
- `scripts/gen_reference.py` turns that into `reference.sections` in `docs/great-docs.yml`, so
  the site has the same structure as the Sphinx one: 1486 entries in 122 sections, all resolved
- build: `PATH=$PWD/scripts/bin:$PATH .venv/bin/great-docs build` (the `scripts/bin/quarto`
  shim works around finding 1)

File references are to `~/py_projects/great-docs/great_docs/`.

## Results

With the sidebar workaround (finding 1), the full site builds with Quarto: 1532 pages (1486
reference entries, the reference index, the auto-split method pages, home, license, ...).

| step | time |
|---|---|
| API reference generation (`.qmd` files) | 4.3 s |
| `quarto render` | 42 m 32 s |
| GD post-render (`post-render.py`) | 7 m 51 s |
| whole `great-docs build` | 50 m 33 s |

The build banner estimated "~94 min". The build then failed at the very end, but only because
my sidebar-escaping script had dropped GD's header comment from `_quarto.yml` (GD recognises its
build directory by it); that's fixed, and the site was assembled by hand.

- `docs/_site` is 675 MB, 667 MB of it `reference/`: each page is about 447 KB, mostly the
  inlined 1528-item sidebar (finding 12 would help, so would loading the sidebar once as JSON)
- the render printed 6124 warnings, all of them `WARNING (main.lua:10085)` with no text in GD's
  log (it's Quarto's warning about stray `:::` fence markers left in a document; see findings 14
  and 26)
- many pages show raw Sphinx markup (`:func:`, `.. versionchanged::`, `.. warning::`,
  `.. engine-support::`); see findings 14 and 15
- q2 (Quarto 2) renders the same project in about 71 s; see the q2 section

## Blockers

### 1. Sidebar texts aren't markdown-escaped, and dunder names make every page render take 15+ minutes

**This alone makes the site unbuildable.** The first full render made no progress (pandoc at
100% CPU on the first page) and was killed; a one-page render (`quarto render reference/Catalog.get_table_info.qmd`) was
still going after 14 CPU-minutes.

Cause: `_page_sidebar_text()` (`_apiref/write.py:104`) returns the raw object name, which goes
into the sidebar as `text:`. Quarto parses every sidebar text as markdown, in the
`quarto-navigation-envelope` that it adds to *every page that has the sidebar* (one
`[text]{.hidden render-id=...}` span per item). Pandoc's emphasis parser backtracks
exponentially on many `__` runs in one document. Polars has 16 such sidebar items
(`DataFrame.__array__`, `DataFrame.__arrow_c_stream__`, `GroupBy.__iter__`,
`Series.__getitem__`, `QueryOptFlags.__copy__`, ...).

Pure-pandoc reproduction (400 spans, k of them dunder names):

| dunder items | `pandoc` time |
|---|---|
| 2 | 0.40 s |
| 4 | 0.51 s |
| 6 | 0.86 s |
| 8 | 1.92 s |

so 16 is out of reach. Pages that aren't in the sidebar rendered normally, which made this
hard to spot.

With `_` escaped as `\_` in the sidebar texts, a one-page render with the full 1528-item sidebar
takes 16 s (a bare Quarto site with a 1500-item sidebar takes about 14 s).

Fix: escape markdown in sidebar texts where `write.py:160` builds the item
(`re.sub(r"([\\`*_{}\[\]<>#|~^])", r"\\\1", text)`), or emit them as code (`` `name` ``).
Check any other place that writes sidebar or navbar `text:` from object names. Workaround used
here: `scripts/bin/quarto` + `scripts/escape_sidebar.py` rewrite `_quarto.yml` just before
`quarto render`.

### 2. A dynamic-mode error anywhere sends the whole reference back to static analysis

`core.py:16850`: any exception from `APIReference.build()` in dynamic mode retries everything
statically, which (for Polars) is much worse, and usually fails as well. The first trigger was:

```
TypeError: the truth value of an Expr is ambiguous
  _apiref/introspect.py:949  if not (module and qualified and callable(current_part)):
```

`_canonical_path()` walks `polars` → `functions` → `col` (the `pl.col` *instance*, which
shadows the `polars.functions.col` module) → `Col`, and `pl.col.Col` is an `Expr` because
`Col.__getattr__` builds a column expression for any name. Its `__module__` and `__qualname__`
are `Expr`s too.

Fixes:

- `_canonical_path()`: require `isinstance(module, str) and isinstance(qualified, str)`.
  Anything read with `getattr` from user objects can have `__getattr__` behind it.
- Fall back per item (log it, and use static analysis for that object only), not for the whole
  reference.

### 3. One unimportable member aborts the build (function-local imports become members)

`CredentialProviderGCP.__init__` does `import google.auth`. griffe records that as an alias
member, `Resolver._fetch_members()` (`_apiref/resolve.py:370-400`) calls `resolve_alias()` on
every candidate without a `try`, and `get_object` raises `ImportError ... accessing 'google'`.
This happens in both static and dynamic modes, so the build fails. Optional dependencies are
common, so this will affect many packages.

Worked around by installing `google-auth`. Fixes: don't collect members of functions, and skip
(with a warning) members whose alias can't be resolved.

### 4. One bad reference name fails the whole build and leaves the stale site

A typo in `reference.sections` stops the build, and the old `_site` stays in place, which looks
like a successful build in a browser. A missing entry should be an error listing all bad names
(it is), but the old site should be removed or the failure should be obvious.

## Configuration and resolution

### 5. Griffe resolves 11 top-level functions to same-named submodules

`col`, `lit`, `len`, `repeat`, `escape_regex`, `sql`, `date_range`, `datetime_range`,
`int_range`, `linear_space` and `time_range` are both a function (or instance) exported from
`polars` and a submodule (`polars/functions/col.py`, ...). Statically, `polars.col` is the
module, so GD documents a module page with junk members.

Dynamic mode should prefer the runtime object when the static one is a module but the runtime
one isn't. `gen_reference.py` works around it by pointing at the defining module with a colon
(`functions.col:Col`, `sql.functions:sql`), see `_shadowed_names()`.

### 6. The config validator only checks the first dotted component, and doesn't understand `:`

`core.py:9157` checks `name.split(".")[0]` against the package members. So `sql:functions.sql`
is rejected ("not found ... `sql:functions`") and `sql.functions:sql` passes, while the two
should mean the same thing. It also can't catch a typo after the first component.

### 7. Modules that `import polars` doesn't load can't be reached in dynamic mode

`polars.testing` isn't imported by `polars/__init__.py`, so `_locate_runtime_attr()`
(`_apiref/introspect.py:540-650`) fails with "No attribute named `testing`" for all 12
`testing.*` entries. When an attribute walk fails, it should try `importlib.import_module` on
the prefix before giving up. Workaround: `testing.asserts.frame:assert_frame_equal`.

### 8. `module:object` paths leak into page titles

`functions.col:Col` gives a page titled `functions.col:Col` (the filename uses `.`). The `:` is
an addressing detail; the title should be the public name (`col`), which leads to:

### 9. No way to document namespace accessors or set a display name

Polars documents `Expr.str.contains`, `Series.dt.year`, `DataFrame.plot`, and so on (23
accessors, about 600 entries). GD can't document an object reached through a property, so
`gen_reference.py` maps them to the implementing classes, and the pages are titled
`expr.string.ExprStringNameSpace.contains`.

Suggestions:

- a `title:` (or `display_name:`) option on reference entries
- maybe first-class support for accessor properties whose return type is a class, which is a
  common pattern (pandas, xarray, Polars)

### 10. Dict entries drop every option except `name`, `members` and `include_inherited`

`core.py:9420+`: `dynamic`, `signature_name` and the other spec options in a dict entry are
dropped silently. Either pass them through or reject unknown keys.

### 11. Title sections with no contents are dropped, and their subtitles join the previous title

`core.py:9430` (`if not contents_config: continue`) and the similar check at `core.py:9061`.
The Sphinx structure has many pages ("Functions", "Input/output") whose content is all in
subpages. Their subtitled sections then appear under the *previous* title. A heading-only title
should be kept. `gen_reference.py: fold_empty_titles()` works around this by moving the first
subsection's entries up (11 cases).

### 12. The sidebar is flat

Subtitle sections ("Aggregation", "Attributes", ...) become top-level sidebar sections rather
than being nested under their title section, which gives 126 top-level groups. Nesting by title
would make the sidebar navigable.

### 13. Auto-split creates pages for dunder methods

Large classes that are split (QueryOptFlags, Engine, RemoteEngine) get pages for
`__copy__`, `__deepcopy__`, `__str__`, `__repr__`. Private and dunder members should be
excluded unless asked for.

## Docstrings

### 14. RST callouts nested in parameter descriptions aren't re-indented

`_builtin/directives/_rst_directives.py:126`: `converted.extend(replacement.splitlines())`
ignores `directive_indent`. A `.. warning::` inside a parameter description comes out at
column 0, so the numpy parser ends the parameter there and reads the following lines as new
parameters ("This", "at"). The build log has 273 `Could not parse line '::: {.callout-warning}'`
warnings (139 distinct places). Polars has 297 `.. warning::` directives.

On dynamic-only pages (e.g. `Catalog.get_table_info`) the `.. warning::` isn't converted at all
and shows as raw text in `.doc-text`.

### 15. Sphinx roles, links and math aren't normalized under `parser: numpy`

`:func:`, `:class:`, `` `text <url>`_ `` and `:math:` are only rewritten with the sphinx parser.
Polars uses the numpy section style *and* Sphinx roles (like most numpy-style projects). The
normalization should run for any parser. There's also no way to register a handler for custom
directives: `.. engine-support::` (509 uses in Polars) shows as raw text.

### 16. Inventory ambiguity warnings

390 `'X' is ambiguous (...); references to it stay unlinked` lines in the build log (for 4936
indexed names), such as `with_columns` (`DataFrame` and `LazyFrame`). This is noise for the user,
and the cross-links are lost. Prefer the candidate in the same class or module as the referring
docstring, and summarise ambiguity in one line (with a flag to list them).

### 17. Type aliases are classified as constants

For example `polars._typing` aliases used in signatures.

### 18. Submodule `__all__` is ignored during discovery

`great-docs init`/`scan` put objects into the reference that the submodule's `__all__` excludes
(e.g. `PyExpr` from `polars.selectors`, plugin internals).

## Rendering

### 19. Signature default `'"'` renders as `"""`

`write_csv(quote_char='"')`. The default's repr should be kept as is.

### 20. `.doc-Kind.FUNCTION` CSS class

`_apiref/_render/mixin_call.py:138` and `_render/docmodule.py:39` use `f"doc-{self.obj.kind}"`;
on Python 3.12, f-string formatting of a `(str, Enum)` gives `Kind.FUNCTION`. Use `kind_slug`
like the other renderers.

### 21. Section `desc` with `:::` callouts gives "Div unclosed" warnings

The `api-reference` block in `_quarto.yml` is parsed by Quarto as metadata markdown, which
doesn't handle fenced divs. Descriptions should be rendered on the page only (or kept out of
parsed metadata).

### 22. og/twitter titles contain raw span markup

The social meta tags show the `<span ...>` of the page title.

### 23. Version badge shows "vpy-2.0.0"

Polars' tags are `py-2.0.0`; `_package_meta.json` stores `version=py-2.0.0` and the badge adds a
`v`. The version should come from the package metadata (`2.0.0`), not the git tag.

### 24. With `source.path` set, source links keep only the file's basename

`core.py:7081` (and the same code at `core.py:6918`) builds the link path as
`f"{source_path}/{Path(filepath).name}"`, so the package-relative directories are lost:
`DataFrame` links to `py-polars/src/polars/frame.py` rather than
`py-polars/src/polars/dataframe/frame.py`. 1418 of the site's 1537 source links point at files
that don't exist; only objects defined in top-level modules of the package are right. It should
be `source_path / filepath.relative_to(package_root)`.

### 25. Sidebar "Filter" box overlaps items when sticky

## Build logs and performance

### 26. Step counter

"Step 20/19 - Build site with Quarto" (and "Step 21/19" after it). Also, step 1 prints both
"Using explicit reference configuration from great-docs.yml" and "Auto-generated 125 section(s)
from package exports" (`core.py:11753`), which contradict each other.

The Quarto warnings are shown as `WARNING (main.lua:10085)` without their text (6124 of them on
this site), so there's no way to tell from GD's output what's wrong. Show Quarto's message, and
group repeated warnings with a count.

### 27. `site_url` guess

`init` guessed `https://pola-rs.github.io/polars`; the repo has a homepage URL
(`https://pola.rs`) that would be a better guess, or leave it empty.

### 28. Performance

- `great-docs scan` and `init` take about 2m45s each on Polars (most of it seems to be
  docstring parsing, done more than once)
- API reference generation is fast: 4.3 s for 1486 entries
- Quarto's render dominates (see Results)
- post-render takes 7m51s; much of it is the `.md` companion pages, which run
  `quarto pandoc -f html -t gfm` once per page (`post-render.py:1384`), so every page pays a
  Quarto (deno) startup. Converting in-process, or one pandoc call over many files, would cut
  that
- the build banner's estimate ("~94 min") was about twice the actual time

## q2 (Quarto 2)

[q2](https://github.com/quarto-dev/q2) v0.34.0 (the release binary, in `.tools/q2/`) against the
same project GD generates for Quarto 1.9.37:

```sh
PATH=$PWD/scripts/bin:$PATH .venv/bin/great-docs build   # or just the .qmd generation
.venv/bin/python scripts/q2_prepare.py                   # docs/_quarto/default -> docs/_q2
cd docs/_q2
../../.tools/q2/q2 render --no-render-scripts --json-errors 2> ../../notes/q2-render.json
../../.venv/bin/python scripts/post-render.py            # GD's post-render, unchanged
```

`q2_prepare.py` makes the changes GD would have to make itself (listed below); its docstring has
the details. Post-render was run by hand so it could be timed separately.

| | Quarto 1.9.37 | q2 0.34.0 |
|---|---|---|
| pages rendered | 1532 | 1355 (177 fail to parse, see below) |
| render | 42 m 32 s | 69 s (185 s CPU: q2 renders in parallel) |
| GD post-render | 7 m 51 s | 2 m 59 s (still calls Quarto 1's `quarto pandoc` for `.md` pages) |
| `_site` | 675 MB | 584 MB |

So the render is about 37 times faster, and post-render becomes the slow step. Pages that render
look the same as with Quarto 1 after GD's post-render (`notes/shots/q2_*.png`): sidebar, navbar
widgets, version badge, signatures, interlinks, See Also.

### What GD would need to change for q2

Everything GD writes into `.qmd` has to be valid under q2's stricter markdown, which reports an
error where Pandoc guesses (q2's guide: `q2 docs llms`, "Migrating Markdown to Quarto 2"):

- the `.doc-Kind.FUNCTION` class (finding 20) is a parse error, on every page
- unescaped `*` and `_` in parameter names (`*args`), member headings (`__call__()`) and
  member-table links: "unclosed emphasis" errors
- literal brackets in annotations: `[list[str]]{.doc-parameter-annotation}` renders as `liststr`
  with only a warning (q2 reads `[str]` as an empty span), and the outer brackets of
  `Literal[["auto"]{.st}]` vanish the same way. The same goes for `{...}` in docstring types
  (`{str:DataType,}`) and `_` in defaults (`"_right"`)
- Pandoc definition lists (GD's parameter lists) aren't supported (Q-2-54); q2 has a
  `::: {.definition-list}` div (`* term` + `  - definition`)
- HTML blocks: q2 has no CommonMark HTML blocks, so the `<style>` on the home page and the
  `<table>`s on package-info are parse errors; they need ```` ```{=html} ```` fences
- `project.render` globs (`*.qmd`) only match the project root in q2, so the `reference/` pages
  are excluded from the render list; they need a `**/` prefix
- `template-partials` are resolved against each document's directory, so they need to be absolute
  (or project-relative with a leading `/`, which I didn't try)
- Lua: there's no `quarto.project` (the interlinks filter reads `_inv/index.lua` from
  `quarto.project.offset`; page-url builds canonical links from it), and link targets aren't
  percent-encoded (interlinks only matches `%60...%60`, so every `` [](`~name`) `` stays a broken
  link)
- `body-classes` in front matter *replaces* q2's layout classes (`nav-sidebar floating nav-fixed
  quarto-light`) instead of being added to them, and without them the sidebar is laid over the
  page. GD could add `doc-api-page` in post-render, as it already does `gd-ref-sidebar`
- navbar text: GD writes `<div id="github-widget" ...>` and relies on Quarto 1 escaping it, for
  post-render to unescape (`inject_github_widget()`); q2 drops a `<div>` in navbar text silently,
  and keeps a `<span>`
- sidebar texts are plain text in q2 (not markdown), so the escaping for finding 1 must be
  Quarto 1 only (q2 shows `\_`)
- post-render: its HTML regexes target Quarto 1's markup, but most of them worked on q2's output
  (script paths, version badge, sidebar classes, `.md` pages). `.md` generation needs
  `quarto pandoc`; `q2 pandoc` is "not yet implemented", and q2's gfm output needs an external
  pandoc

### 177 pages fail on docstring content

These are author-written docstrings that Pandoc accepts and q2 rejects, so these fixes belong in
GD's docstring conversion, not in q2_prepare.py. A page with one error isn't rendered at all.
Pages with at least one error of each kind:

| kind | pages | example |
|---|---|---|
| Sphinx markup GD didn't convert (findings 14, 15) | 52 | `` `Altair <https://...>`_ ``, `.. math::`, `.. _structured array:` |
| apostrophe after a space or code span | 33 | `Polars' query engine`, `` [`StructArray`]'s `` |
| braces in prose | 28 | `{name:type} pairs`, `Dtypes in {Int8, UInt8}` |
| `*` or `_` at a word boundary | 27 | mostly inside unconverted RST |
| interval notation | 23 | `(t_0 - window_size, t_0]`, `[start, start + period)` |
| indented text read as code (RST directive bodies) | 16 | the body of `.. warning::` |
| other | 6 | `` aren`t ``, an unclosed `"` |

(25 more pages report errors that are only a knock-on effect of an earlier one.) Among them are
`index.qmd` (the README's `Polars'`) and `reference/index.qmd` (an `arrays'` in a summary), so the
home page and the reference index are missing.

Ways to handle this in GD: convert all RST (findings 14 and 15 cover a third of the pages);
escape prose for q2 when converting docstrings (`'` after a space, braces, unpaired brackets), or
render docstring text as Pandoc markdown to HTML first; and when one docstring fails, fall back to
a `pre` block for that docstring rather than losing the page.

### q2 issues (to report upstream)

- one page that fails to parse produces one "Sidebar references missing document" warning per
  sidebar link per rendered page: 177 missing pages gave 237,952 warnings (and 1355 for the
  navbar). One warning per missing document would do
- `body-classes` replacing the layout classes (above) breaks Quarto 1 sites; if it's
  deliberate, it should be in the migration guide
- block-level raw HTML in navbar text is dropped silently, even as `` `<div>`{=html} ``
- no `quarto.project` in the Lua API (`quarto.project.offset`, `quarto.project.directory`)
- `q2 pandoc` isn't implemented
- there's no lenient mode: a page with one markdown error isn't rendered at all, which makes
  moving a large existing site over all-or-nothing per page

## Not Great Docs bugs

- Polars' `DataFrame.to_numpy` (and a few others) put "Returns" text under Parameters
- `gen_reference.py` drops 24 duplicate entries (objects listed on two Sphinx pages)

## What works well

- API reference generation handles 1486 entries without trouble, quickly
- DataFrame pages, doctest outputs (Polars' box-drawing tables), numpy parameters, Notes,
  `versionchanged`/`deprecated` and examples render nicely
- the sidebar filter
- `module:object` addressing made it possible to work around every resolution problem
  without touching GD
