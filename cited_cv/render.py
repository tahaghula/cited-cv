"""Writes the CV as a PDF (printed by Chrome) and as a Word file with the same layout.

The Word file uses fonts people already have: Calibri for the "tech" theme, Georgia for "tech-serif".
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor

from . import page, pdf_ua, source

BODY_PT = 10.5
BULLET = "\u2022\t"
HANG_PT = 11
CONTACT_ORDER = page.CONTACT_ORDER
LINK_KEYS = page.LINK_KEYS
CHROME_TIMEOUT_SEC = 120
CONTACT_LINE_CHARS = 105  # a full line at 9.5-10 pt on A4 with 15 mm side margins is about 125
PAPER_MM = {"a4": (210, 297), "letter": (215.9, 279.4)}
# Word twins of the HTML themes (page.THEMES). Source Sans 3 and Source Serif 4 are not
# on recipients' machines, so the tech twins use Calibri and Georgia.
_TECH_DOCX = {
    "font": "Calibri", "name_pt": 20, "contact_pt": 9.5, "head_pt": 10.5, "head_rule_sz": 5,
    "head_tracking_pt": 0.85, "head_before": 9, "head_after": 4, "entry_gap": 6, "bullet_gap": 1.5,
    "margins_mm": (13, 15, 12), "org_bold": True,
}
DOCX_THEMES = {
    "tech": _TECH_DOCX,
    "tech-serif": dict(_TECH_DOCX, font="Georgia"),
}
def _set_font(font, el, name: str, size_pt: float | None = None, bold: bool | None = None) -> None:
    font.name = name
    if size_pt is not None:
        font.size = Pt(size_pt)
    if bold is not None:
        font.bold = bold
    rpr = el.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(rfonts)
    # Theme fonts override explicit ones, so drop them and name the font everywhere.
    for attr in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
        rfonts.attrib.pop(qn(attr), None)
    for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        rfonts.set(qn(attr), name)


def _all_styles_black(doc) -> None:
    """Every colour in styles.xml (built-in headings come blue) becomes black."""
    for c in doc.styles.element.iter(qn("w:color")):
        for attr in ("w:themeColor", "w:themeShade", "w:themeTint"):
            c.attrib.pop(qn(attr), None)
        c.set(qn("w:val"), "000000")


def _para_format(p, before: float = 0, after: float = 0) -> None:
    pf = p.paragraph_format
    pf.space_before = Pt(before)
    pf.space_after = Pt(after)
    pf.line_spacing = 1.0


def _bottom_border(ppr, sz: int) -> None:
    pbdr = ppr.find(qn("w:pBdr"))
    if pbdr is None:
        pbdr = OxmlElement("w:pBdr")
        ppr.append(pbdr)
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), str(sz))  # eighths of a point: 5 = 0.625 pt, 6 = 0.75 pt
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), "000000")
    pbdr.append(bottom)


def _contact_items(contact: dict) -> list[tuple[str, str | None]]:
    """(text shown, link target or None) in CONTACT_ORDER."""
    items = []
    for key in CONTACT_ORDER:
        value = str(contact.get(key) or "").strip()
        if not value:
            continue
        if key == "email":
            items.append((value, "mailto:" + value))
        elif key in LINK_KEYS:
            items.append((value.split("://", 1)[-1], page._href(value)))
        else:
            items.append((value, None))
    return items


def _contact_lines(contact: dict) -> list[list[tuple[str, str | None]]]:
    """Contact items packed into lines short enough that Word never wraps inside an item
    (a wrapped URL breaks at its hyphen)."""
    lines: list[list[tuple[str, str | None]]] = []
    for item in _contact_items(contact):
        width = sum(len(t) + 3 for t, _ in lines[-1]) if lines else 0
        if lines and width + len(item[0]) <= CONTACT_LINE_CHARS:
            lines[-1].append(item)
        else:
            lines.append([item])
    return lines


def _add_hyperlink(p, text: str, url: str, bold: bool = False, italic: bool = False) -> None:
    r_id = p.part.relate_to(url, RT.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), r_id)
    run = OxmlElement("w:r")
    rpr = OxmlElement("w:rPr")
    for flag, on in (("w:b", bold), ("w:i", italic)):
        if on:
            rpr.append(OxmlElement(flag))
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "000000")
    rpr.append(color)
    run.append(rpr)
    t = OxmlElement("w:t")
    t.text = text
    t.set(qn("xml:space"), "preserve")
    run.append(t)
    link.append(run)
    p._p.append(link)


def _row(doc, text_width, left: list[tuple[str, dict]], right: list[tuple[str, dict]] | None):
    """One entry row: left runs, then a tab to the right margin, then right runs.
    Each run is (text, {"bold":..., "italic":..., "link": url})."""
    p = doc.add_paragraph()
    _para_format(p, 0, 0)
    p.paragraph_format.tab_stops.add_tab_stop(text_width, WD_TAB_ALIGNMENT.RIGHT)
    p.paragraph_format.keep_with_next = True

    def put(text, fmt):
        if fmt.get("link"):
            _add_hyperlink(p, text, fmt["link"], fmt.get("bold", False), fmt.get("italic", False))
        else:
            r = p.add_run(text)
            r.bold = fmt.get("bold") or None
            r.italic = fmt.get("italic") or None

    for text, fmt in left:
        put(text, fmt)
    if right:
        p.add_run("\t")
        for text, fmt in right:
            put(text, fmt)
    return p


def _link_run(url: str) -> tuple[str, dict]:
    return url.split("://", 1)[-1], {"link": page._href(url)}


def _entry_rows(doc, text_width, section, entry, theme: dict, theme_name: str):
    """Add the entry's rows (the same layout as the HTML theme); returns the first row's paragraph."""
    f = source.entry_fields(section, entry)
    dates = page.dates_text(f.dates) if f.dates else None
    if f.kind == "project":
        left = [(f.name or "", {"bold": True})]
        if f.tools:
            left += [(" | ", {}), (f.tools, {"italic": True})]
        inline = page.context_inline(f, theme_name)
        if f.context and inline:
            left += [(" | ", {}), (f.context, {"italic": True})]
        right = [_link_run(f.link)] if f.link else []
        if dates:
            right += ([(" \u00b7 ", {})] if right else []) + [(dates, {})]
        first = _row(doc, text_width, left, right or None)
        if f.context and not inline:
            _row(doc, text_width, [(f.context, {"italic": True})], None)
        return first
    if f.org is None:
        return _row(doc, text_width, [(f.role or "", {"bold": True})], [(dates, {})] if dates else None)
    left = [(f.org, {"bold": theme["org_bold"]})]
    if f.link:
        left += [(" | ", {}), _link_run(f.link)]
    role = [(f.role or "", {"italic": True})]
    first = _row(doc, text_width, left, [(dates, {})] if dates else None)
    _row(doc, text_width, role, [(f.location, {"italic": True})] if f.location else None)
    return first


def build_docx(cv: source.Cv, contact: dict, docx_path: Path, theme: str = page.DEFAULT_THEME,
               paper: str = "a4") -> None:
    if theme not in DOCX_THEMES:
        raise ValueError(f"unknown theme {theme!r}; choose from {', '.join(DOCX_THEMES)}")
    t = DOCX_THEMES[theme]
    font = t["font"]
    doc = Document()
    sec = doc.sections[0]
    w_mm, h_mm = PAPER_MM[paper]
    sec.page_width, sec.page_height = Mm(w_mm), Mm(h_mm)
    top, side, bottom = t["margins_mm"]
    sec.top_margin, sec.bottom_margin = Mm(top), Mm(bottom)
    sec.left_margin = sec.right_margin = Mm(side)
    text_width = Mm(w_mm - 2 * side)

    normal = doc.styles["Normal"]
    _set_font(normal.font, normal.element, font, BODY_PT)
    normal.font.color.rgb = RGBColor(0, 0, 0)
    normal.paragraph_format.space_after = Pt(0)
    normal.paragraph_format.line_spacing = 1.0

    h1 = doc.styles["Heading 1"]
    _set_font(h1.font, h1.element, font, t["head_pt"], bold=True)
    h1.font.color.rgb = RGBColor(0, 0, 0)
    h1.font.italic = False
    h1.font.all_caps = True
    spacing = OxmlElement("w:spacing")  # letter-spacing, in twentieths of a point
    spacing.set(qn("w:val"), str(round(t["head_tracking_pt"] * 20)))
    h1.element.get_or_add_rPr().append(spacing)
    h1.paragraph_format.space_before = Pt(t["head_before"])
    h1.paragraph_format.space_after = Pt(t["head_after"])
    h1.paragraph_format.keep_with_next = True
    h1.paragraph_format.line_spacing = 1.0
    _bottom_border(h1.element.get_or_add_pPr(), t["head_rule_sz"])
    _all_styles_black(doc)

    p = doc.add_paragraph()
    _para_format(p, 0, 1)
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run(cv.name)
    r.font.size = Pt(t["name_pt"])
    r.font.bold = True

    if cv.meta.get("headline"):
        p = doc.add_paragraph()
        _para_format(p, 0, 1)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(cv.meta["headline"])
        r.italic = True
        r.font.size = Pt(10)

    for line in _contact_lines(contact):
        p = doc.add_paragraph()
        _para_format(p, 0, 0)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        for i, (text, url) in enumerate(line):
            if i:
                p.add_run(" | ").font.size = Pt(t["contact_pt"])
            if url:
                _add_hyperlink(p, text, url)
                p._p[-1].find(qn("w:r")).find(qn("w:rPr")).append(_size_el(t["contact_pt"]))
            else:
                p.add_run(text).font.size = Pt(t["contact_pt"])

    for s in cv.sections:
        doc.add_paragraph(s.title, style="Heading 1")
        if source.is_skills(s):
            for ln in (ln for e in s.entries for ln in e.lines):
                p = doc.add_paragraph()
                _para_format(p, 0, 1)
                label, sep, value = ln.text.partition(": ")
                if sep and 0 < len(label) <= 40:
                    p.add_run(label + ":").bold = True
                    p.add_run(" " + value)
                else:
                    p.add_run(ln.text)
            continue
        for i, e in enumerate(s.entries):
            if s.title == "Summary" and e.heading is None:
                for ln in e.lines:
                    p = doc.add_paragraph(ln.text)
                    _para_format(p, 0, 2)
                continue
            if e.heading:
                first = _entry_rows(doc, text_width, s, e, t, theme)
                if i:  # the gap between entries goes before an entry's first row
                    first.paragraph_format.space_before = Pt(t["entry_gap"])
            for k, ln in enumerate(e.lines):
                p = doc.add_paragraph(BULLET + ln.text)
                _para_format(p, t["bullet_gap"], 0)
                p.paragraph_format.left_indent = Pt(HANG_PT)
                p.paragraph_format.first_line_indent = Pt(-HANG_PT)
                p.paragraph_format.tab_stops.add_tab_stop(Pt(HANG_PT))

    cp = doc.core_properties
    cp.title = f"{cv.name} CV"
    cp.author = cv.name
    cp.last_modified_by = cv.name
    cp.comments = ""
    doc.save(str(docx_path))


def _size_el(pt: float):
    sz = OxmlElement("w:sz")
    sz.set(qn("w:val"), str(int(pt * 2)))
    return sz


CHROME_NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome")
CHROME_PATHS = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
)


def find_chrome() -> str | None:
    """CHROME_PATH if it is set, otherwise the first Chrome or Chromium found."""
    chosen = os.environ.get("CHROME_PATH")
    if chosen:
        return chosen
    return next((found for found in map(shutil.which, CHROME_NAMES) if found), None) or next(
        (path for path in CHROME_PATHS if Path(path).exists()), None)


def print_pdf(html_path: Path, pdf_path: Path, finish: bool = True) -> None:
    """Chrome prints the page, then pdf_ua adds the tags that Chrome leaves out."""
    chrome = find_chrome()
    if not chrome:
        raise RuntimeError("Chrome not found. Install it, or set CHROME_PATH to a Chrome or Chromium program.")
    Path(pdf_path).unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix="cited-cv-", ignore_cleanup_errors=True) as profile:
        out = subprocess.run(
            [chrome, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
             "--no-pdf-header-footer", f"--print-to-pdf={Path(pdf_path).resolve()}", Path(html_path).resolve().as_uri()],
            capture_output=True, text=True, timeout=CHROME_TIMEOUT_SEC)
    if not Path(pdf_path).exists():
        raise RuntimeError(f"Chrome did not write the PDF: {out.stderr.strip()[-500:]}")
    if finish:
        pdf_ua.fix_pdf(pdf_path)


def render(cv_path: Path, out_dir: Path, contact: dict, theme: str = page.DEFAULT_THEME, paper: str = "a4") -> tuple[Path, Path]:
    """Writes <name>.docx, <name>.html and <name>.pdf. Returns the Word file and the PDF."""
    if theme not in DOCX_THEMES:
        raise ValueError(f"unknown theme {theme!r}; choose from {', '.join(DOCX_THEMES)}")
    cv = source.parse_cv(Path(cv_path).read_text(encoding="utf-8"))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = Path(cv_path).stem
    docx_path, pdf_path = out / f"{stem}.docx", out / f"{stem}.pdf"
    build_docx(cv, contact, docx_path, theme, paper)
    print_pdf(page.write_html(cv, contact, out / f"{stem}.html", theme, paper), pdf_path)
    return docx_path, pdf_path
