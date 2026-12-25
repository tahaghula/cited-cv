"""Render a parsed CV to one HTML page for Chrome to print.

Black text on white, one column, real elements: <h1> name, <h2> section titles,
entry rows as flex space-between, <ul>/<li> bullets, contact details and links
(<a href> showing the address) in the body. Evidence IDs never reach the page.

Themes (type and spacing values in THEME_VARS, layout choices in THEMES):
  tech        default. Source Sans 3: name 20 pt bold, 9.5 pt contact line, 10.5 pt bold UPPERCASE
              section titles over a 0.6 pt rule, 9 / 6 / 1.5 pt spacing.
  tech-serif  the tech layout in Source Serif 4.

Fonts come from local static TrueType files through @font-face (file:// URLs),
with font-synthesis off, so Chrome embeds real Regular/Italic/Semibold/Bold faces
and never falls back to Type3 or faked bold.

Entry rows (source.entry_fields maps the markdown parts):
  job:           row 1: organisation .. dates;     row 2: role (italic) .. location (italic)
  project:       one row: name | tools (italic) | context (italic) .. link · dates;
                 when that row would wrap, the context moves to a second row (italic).
"""
from __future__ import annotations

import functools
import html
import os
import re
import struct
from pathlib import Path

from . import source

HERE = Path(__file__).resolve().parent
FONTS = HERE / "fonts"
DEFAULT_THEME = "tech"
CONTACT_ORDER = ["location", "phone", "email", "linkedin", "github", "website", "work_rights"]
LINK_KEYS = {"linkedin", "github", "website"}
PAPERS = {"a4": ("A4", "210mm", "297mm"), "letter": ("letter", "215.9mm", "279.4mm")}

_SOURCE_SANS = [
    (400, "normal", FONTS / "source-sans-3" / "SourceSans3-Regular.ttf"),
    (400, "italic", FONTS / "source-sans-3" / "SourceSans3-It.ttf"),
    (600, "normal", FONTS / "source-sans-3" / "SourceSans3-Semibold.ttf"),
    (700, "normal", FONTS / "source-sans-3" / "SourceSans3-Bold.ttf"),
]
_SOURCE_SERIF = [
    (400, "normal", FONTS / "source-serif-4" / "SourceSerif4-Regular.ttf"),
    (400, "italic", FONTS / "source-serif-4" / "SourceSerif4-It.ttf"),
    (600, "normal", FONTS / "source-serif-4" / "SourceSerif4-Semibold.ttf"),
    (700, "normal", FONTS / "source-serif-4" / "SourceSerif4-Bold.ttf"),
]
# ---- Theme values: adjust type and spacing here, one block per theme. -------
_TECH_VARS = """
    --body-size: 10.5pt;      --leading: 1.22;
    --page-padding: 13mm 15mm 12mm;
    --name-size: 20pt;        --name-caps: normal;       --name-tracking: 0.2pt;
    --headline-size: 10pt;    --headline-gap: 2pt;
    --contact-size: 9.5pt;    --contact-gap: 3pt;
    --h2-size: 10.5pt;        --h2-caps: normal;         --h2-transform: uppercase; --h2-tracking: 0.08em;
    --h2-rule: 0.6pt;         --h2-rule-gap: 1.5pt;
    --header-gap: 8pt;        --section-gap: 9pt;        --h2-after: 4pt;
    --row-gap: 0.5pt;         --entry-gap: 6pt;
    --bullets-before: 1.5pt;  --bullet-gap: 1.5pt;       --bullet-indent: 11pt;   --bullet-at: 3pt;
    --org-weight: 600;        --label-weight: 600;       --minor-size: 10pt;
    --skill-gap: 1pt;
"""
THEME_VARS = {
    "tech": _TECH_VARS,
    "tech-serif": _TECH_VARS.replace("--body-size: 10.5pt", "--body-size: 10pt")
                            .replace("--leading: 1.22", "--leading: 1.25"),
}
# body_pt and text_mm must match THEME_VARS (body size, page width minus side padding); they
# decide whether a project row fits on one line (see context_inline).
THEMES = {
    "tech": {"family": "CV Source Sans 3", "faces": _SOURCE_SANS, "sep": " | ",
             "body_pt": 10.5, "text_mm": 180},
    "tech-serif": {"family": "CV Source Serif 4", "faces": _SOURCE_SERIF, "sep": " | ",
                   "body_pt": 10, "text_mm": 180},
}
ROW_GAP_PT = 10   # the .row flex gap
FIT_SAFETY = 0.97  # leave 3% for kerning and rounding
# -----------------------------------------------------------------------------

LAYOUT_CSS = """
@page { size: %(page_size)s; margin: 0; }
* { box-sizing: border-box; margin: 0; padding: 0; }
html { background: #fff; }
body {
  font-family: "%(family)s", sans-serif; font-size: var(--body-size); line-height: var(--leading);
  color: #000; font-synthesis: none; font-kerning: normal;
}
.page {
  width: %(page_w)s; min-height: %(page_h)s; margin: 0 auto; padding: var(--page-padding);
  -webkit-box-decoration-break: clone; box-decoration-break: clone;
}
@media print { .page { width: auto; min-height: 0; } }
a { color: #000; text-decoration: none; }
header { text-align: center; margin-bottom: var(--header-gap); }
h1 {
  font-size: var(--name-size); font-weight: 700; line-height: 1.1;
  font-variant-caps: var(--name-caps); letter-spacing: var(--name-tracking);
}
.headline { font-size: var(--headline-size); font-style: italic; margin-top: var(--headline-gap); }
.contact { font-size: var(--contact-size); margin-top: var(--contact-gap); }
.contact .item { white-space: nowrap; }
section + section { margin-top: var(--section-gap); }
h2 {
  font-size: var(--h2-size); font-weight: 700; line-height: 1.15;
  font-variant-caps: var(--h2-caps); text-transform: var(--h2-transform); letter-spacing: var(--h2-tracking);
  border-bottom: var(--h2-rule) solid #000; padding-bottom: var(--h2-rule-gap); margin-bottom: var(--h2-after);
  break-after: avoid;
}
.entry { break-inside: avoid; }
.entry + .entry { margin-top: var(--entry-gap); }
.row { display: flex; justify-content: space-between; align-items: baseline; gap: 10pt; }
.row + .row { margin-top: var(--row-gap); }
.row .left { min-width: 0; }
.row .right { flex-shrink: 0; white-space: nowrap; text-align: right; }
.org, .name { font-weight: var(--org-weight); }
.role, .tools, .context, .second .right { font-style: italic; }
.second .right { font-size: var(--minor-size); }
.dates { font-variant-numeric: tabular-nums; white-space: nowrap; }
ul { list-style: none; margin-top: var(--bullets-before); }
li { padding-left: var(--bullet-indent); }
li + li { margin-top: var(--bullet-gap); }
li::before {
  content: "\\2022"; display: inline-block; font-size: 0.85em;
  width: calc(var(--bullet-indent) - var(--bullet-at)); margin-left: calc(var(--bullet-at) - var(--bullet-indent));
}
ul.skills { margin-top: 0; }
ul.skills li { padding-left: 0; }
ul.skills li + li { margin-top: var(--skill-gap); }
ul.skills li::before { content: none; }
ul.skills strong { font-weight: var(--label-weight); }
.summary + .summary { margin-top: 2pt; }
"""

_DATE_DASH = re.compile(r"\s+-\s+")


def _e(text: str) -> str:
    return html.escape(text, quote=True)


def _href(value: str) -> str:
    v = value.strip()
    return v if re.match(r"^[a-z]+:", v, re.IGNORECASE) else "https://" + v


def _link(value: str) -> str:
    shown = re.sub(r"^https?://", "", value.strip())
    return f'<a href="{_e(_href(value))}">{_e(shown)}</a>'


def dates_text(dates: str) -> str:
    """'Sep 2024 - Present' -> 'Sep 2024 \u2013 Present' (en dash)."""
    return _DATE_DASH.sub(" \u2013 ", dates.strip())


def _contact_items(contact: dict) -> list[str]:
    items = []
    for key in CONTACT_ORDER:
        value = str(contact.get(key) or "").strip()
        if not value:
            continue
        if key == "email":
            items.append(f'<a href="mailto:{_e(value)}">{_e(value)}</a>')
        elif key in LINK_KEYS:
            items.append(_link(value))
        else:
            items.append(_e(value))
    return items


def _font_faces(theme: dict) -> str:
    rules = []
    for weight, style, path in theme["faces"]:
        if not Path(path).exists():
            raise FileNotFoundError(f"font file missing: {path}")
        rules.append(
            f'@font-face {{ font-family: "{theme["family"]}"; src: url("{Path(path).as_uri()}") format("truetype"); '
            f"font-weight: {weight}; font-style: {style}; font-display: block; }}"
        )
    return "\n".join(rules)


def _row(cls: str, left: str, right: str | None) -> str:
    out = f'<div class="row {cls}"><span class="left">{left}</span>'
    if right:
        out += f' <span class="right">{right}</span>'
    return out + "</div>"


SEP = '<span class="sep"> | </span>'
DOT = '<span class="sep"> \u00b7 </span>'


@functools.lru_cache(maxsize=None)
def _metrics(path: str) -> tuple[int, dict, list]:
    """(unitsPerEm, char code -> glyph id, advance widths) from a TrueType file (cmap format 4 or 12)."""
    b = Path(path).read_bytes()
    n = struct.unpack(">H", b[4:6])[0]
    tables = {}
    for i in range(n):
        tag, _, off, length = struct.unpack(">4sIII", b[12 + 16 * i: 28 + 16 * i])
        tables[tag.decode("latin-1")] = off
    upem = struct.unpack(">H", b[tables["head"] + 18: tables["head"] + 20])[0]
    n_hmetrics = struct.unpack(">H", b[tables["hhea"] + 34: tables["hhea"] + 36])[0]
    hmtx = tables["hmtx"]
    advances = [struct.unpack(">H", b[hmtx + 4 * i: hmtx + 4 * i + 2])[0] for i in range(n_hmetrics)]
    cmap = tables["cmap"]
    best = None
    for i in range(struct.unpack(">H", b[cmap + 2: cmap + 4])[0]):
        pid, eid, off = struct.unpack(">HHI", b[cmap + 4 + 8 * i: cmap + 12 + 8 * i])
        fmt = struct.unpack(">H", b[cmap + off: cmap + off + 2])[0]
        if (pid, eid, fmt) in ((3, 10, 12), (0, 4, 12)) or (best is None and (pid, eid, fmt) in ((3, 1, 4), (0, 3, 4))):
            best = (cmap + off, fmt)
    if best is None:
        raise ValueError(f"no Unicode cmap in {path}")
    start, fmt = best
    glyphs: dict[int, int] = {}
    if fmt == 12:
        groups = struct.unpack(">I", b[start + 12: start + 16])[0]
        for g in range(groups):
            lo, hi, gid = struct.unpack(">III", b[start + 16 + 12 * g: start + 28 + 12 * g])
            if lo > 0xFFFF:
                continue
            for c in range(lo, min(hi, 0xFFFF) + 1):
                glyphs[c] = gid + c - lo
    else:
        segs = struct.unpack(">H", b[start + 6: start + 8])[0] // 2
        ends = struct.unpack(f">{segs}H", b[start + 14: start + 14 + 2 * segs])
        p = start + 16 + 2 * segs
        starts = struct.unpack(f">{segs}H", b[p: p + 2 * segs])
        deltas = struct.unpack(f">{segs}h", b[p + 2 * segs: p + 4 * segs])
        ro_at = p + 4 * segs
        ranges = struct.unpack(f">{segs}H", b[ro_at: ro_at + 2 * segs])
        for k in range(segs):
            for c in range(starts[k], ends[k] + 1):
                if c == 0xFFFF:
                    continue
                if ranges[k] == 0:
                    gid = (c + deltas[k]) & 0xFFFF
                else:
                    at = ro_at + 2 * k + ranges[k] + 2 * (c - starts[k])
                    gid = struct.unpack(">H", b[at: at + 2])[0]
                    gid = (gid + deltas[k]) & 0xFFFF if gid else 0
                glyphs[c] = gid
    return upem, glyphs, advances


def text_width(text: str, font_path, size_pt: float) -> float:
    """Advance width of text in points (no kerning)."""
    upem, glyphs, advances = _metrics(str(font_path))
    units = 0
    for ch in text:
        gid = glyphs.get(ord(ch), 0)
        units += advances[min(gid, len(advances) - 1)]
    return units * size_pt / upem


def _face(theme: dict, weight: int, style: str = "normal"):
    for w, st, path in theme["faces"]:
        if (w, st) == (weight, style):
            return path
    return next(path for w, st, path in theme["faces"] if st == style)


def context_inline(f: source.EntryFields, theme_name: str) -> bool:
    """True when a project's first row (name | tools | context .. link · dates) fits on one line."""
    t = THEMES[theme_name]
    size = t["body_pt"]
    regular, italic = _face(t, 400), _face(t, 400, "italic")
    name_face = _face(t, 600) if any(w == 600 for w, _, _ in t["faces"]) else _face(t, 700)
    width = text_width(f.name or "", name_face, size)
    for part in (f.tools, f.context):
        if part:
            width += text_width(" | ", regular, size) + text_width(part, italic, size)
    right = " \u00b7 ".join(p for p in (f.link, dates_text(f.dates) if f.dates else None) if p)
    if right:
        width += ROW_GAP_PT + text_width(right, regular, size)
    return width <= t["text_mm"] / 25.4 * 72 * FIT_SAFETY


def _entry_rows(section: source.Section, entry: source.Entry, theme: dict) -> str:
    f = source.entry_fields(section, entry)
    dates = f'<span class="dates">{_e(dates_text(f.dates))}</span>' if f.dates else None
    if f.kind == "project":
        left = f'<span class="name">{_e(f.name or "")}</span>'
        if f.tools:
            left += f'{SEP}<span class="tools">{_e(f.tools)}</span>'
        inline = context_inline(f, theme["name"])
        if f.context and inline:
            left += f'{SEP}<span class="context">{_e(f.context)}</span>'
        right = [x for x in (_link(f.link) if f.link else None, dates) if x]
        out = _row("first", left, DOT.join(right) or None)
        if f.context and not inline:
            out += _row("second", f'<span class="context">{_e(f.context)}</span>', None)
        return out
    if f.org is None:  # a single-part heading: title and dates on one row
        return _row("first", f'<span class="org">{_e(f.role or "")}</span>', dates)
    left = f'<span class="org">{_e(f.org)}</span>'
    if f.link:
        left += SEP + _link(f.link)
    loc = f'<span class="location">{_e(f.location)}</span>' if f.location else None
    role = f'<span class="role">{_e(f.role or "")}</span>'
    return _row("first", left, dates) + _row("second", role, loc)


def _skill_line(text: str) -> str:
    label, sep, value = text.partition(": ")
    if sep and 0 < len(label) <= 40:
        return f"<li><strong>{_e(label)}:</strong> {_e(value)}</li>"
    return f"<li>{_e(text)}</li>"


def _section(section: source.Section, theme: dict) -> str:
    out = [f"<section><h2>{_e(section.title)}</h2>"]
    if source.is_skills(section):
        lines = [ln for e in section.entries for ln in e.lines]
        out.append('<ul class="skills">' + "".join(_skill_line(ln.text) for ln in lines) + "</ul>")
    else:
        for e in section.entries:
            if section.title == "Summary" and e.heading is None:
                out += [f'<p class="summary">{_e(ln.text)}</p>' for ln in e.lines]
                continue
            kind = source.entry_fields(section, e).kind
            cls = "entry project" if (kind == "project" and e.heading) else "entry"
            body = _entry_rows(section, e, theme) if e.heading else ""
            if e.lines:
                body += "<ul>" + "".join(f"<li>{_e(ln.text)}</li>" for ln in e.lines) + "</ul>"
            out.append(f'<div class="{cls}">{body}</div>')
    out.append("</section>")
    return "".join(out)


def build_html(cv: source.Cv, contact: dict, theme: str = DEFAULT_THEME, paper: str = "a4") -> str:
    if theme not in THEMES:
        raise ValueError(f"unknown theme {theme!r}; choose from {', '.join(THEMES)}")
    if paper not in PAPERS:
        raise ValueError(f"unknown paper {paper!r}; choose from {', '.join(PAPERS)}")
    t = dict(THEMES[theme], name=theme)
    size, w, h = PAPERS[paper]
    css = (
        _font_faces(t)
        + "\n:root {" + THEME_VARS[theme] + "}\n"
        + LAYOUT_CSS % {"page_size": size, "page_w": w, "page_h": h, "family": t["family"]}
    )
    sep = f'<span class="sep">{_e(t["sep"])}</span>'
    contact_html = sep.join(f'<span class="item">{i}</span>' for i in _contact_items(contact))
    head = [f"<h1>{_e(cv.name)}</h1>"]
    if cv.meta.get("headline"):
        head.append(f'<p class="headline">{_e(cv.meta["headline"])}</p>')
    if contact_html:
        head.append(f'<p class="contact">{contact_html}</p>')
    body = "".join(_section(s, t) for s in cv.sections)
    return (
        f'<!doctype html>\n<html lang="en" data-theme="{theme}">\n<head>\n<meta charset="utf-8">\n'
        f'<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{_e(cv.name)} CV</title>\n<style>\n{css}\n</style>\n</head>\n"
        f'<body>\n<main class="page">\n<header>{"".join(head)}</header>\n{body}\n</main>\n</body>\n</html>\n'
    )


def write_html(cv: source.Cv, contact: dict, path: Path, theme: str = DEFAULT_THEME, paper: str = "a4") -> Path:
    path = Path(path)
    path.write_text(build_html(cv, contact, theme, paper), encoding="utf-8")
    return path
