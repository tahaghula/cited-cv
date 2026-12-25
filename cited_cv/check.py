"""Reads the PDF back the way a screening system does, and fails the CV when something was lost or cannot be proved.

The text is grouped into lines by baseline, as OpenResume and pdf.js do. An entry's parts (title, organisation,
location, dates) may come back in any order, but entries, headings and bullets must keep the order they were written in.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber
import pypdf

from . import source

VOCAB = Path(__file__).with_name("keywords.txt")

# Printable ASCII plus these. The en dash and em dash are NOT allowed (use "-").
EXTRA_ALLOWED = {"\u2022", "\u00b2", "\u00e9", "\u00b7"}  # bullet, superscript two, e acute, middle dot
WHITESPACE_OK = {"\n", "\r", "\t", "\f"}
CHAR_NOTES = {
    "\ufffd": "broken character",
    "\u2018": "smart quote, use '",
    "\u2019": "smart quote, use '",
    "\u201c": "smart quote, use \"",
    "\u201d": "smart quote, use \"",
    "\u2013": "en dash, use -",
    "\u2014": "em dash, use -",
    "\u00a0": "non-breaking space",
    "\uf0b7": "Symbol-font bullet",
}


@dataclass
class Report:
    ok: bool
    problems: list[str] = field(default_factory=list)
    keywords_found: list[str] = field(default_factory=list)
    keywords_missing: list[str] = field(default_factory=list)


def _char_ok(ch: str) -> bool:
    return (" " <= ch <= "~") or ch in EXTRA_ALLOWED or ch in WHITESPACE_OK


_DATE_RANGE_DASH = re.compile(
    r"(?<=\b(?:19|20)\d{2}) ?\u2013 ?(?=(?:[A-Z][a-z]{2,8}\.? )?(?:(?:19|20)\d{2}\b|Present\b))")


def char_problems(text: str, where: str = "text", pdf: bool = False) -> list[str]:
    """One problem per bad character, naming it and the first line it is on.
    With pdf=True an en dash inside a date range ("2024 \u2013 Present") is allowed."""
    if pdf:
        text = _DATE_RANGE_DASH.sub(" - ", text)
    problems: list[str] = []
    seen: set[str] = set()
    for lineno, line in enumerate(text.splitlines(), 1):
        for ch in line:
            if _char_ok(ch) or ch in seen:
                continue
            seen.add(ch)
            name = unicodedata.name(ch, "UNNAMED")
            note = CHAR_NOTES.get(ch)
            label = f"U+{ord(ch):04X} {name}" + (f" ({note})" if note else "")
            problems.append(f"bad character {label} in {where}, line {lineno}: {line.strip()!r}")
    return problems


def expected_items(cv: source.Cv) -> list[str]:
    """Everything that must come back from the PDF, in source order."""
    items = [cv.name]
    if cv.meta.get("headline"):
        items.append(cv.meta["headline"])
    for s in cv.sections:
        items.append(s.title)
        for e in s.entries:
            if e.title_line:
                items.append(e.title_line)
            for line in e.lines:
                items.append(line.text)
    return items


_HYPHEN_WRAP = re.compile(r"(\w)-[ \t]*\r?\n\s*(?=\w)")


def _norm(text: str) -> str:
    # Word wraps lines after a hyphen ("code-" / "reviewed"); rejoin those
    # before collapsing whitespace, so the word reads "code-reviewed".
    text = _HYPHEN_WRAP.sub(r"\1-", text)
    return " ".join(text.replace("\u2013", "-").split())


def _expected_groups(cv: source.Cv) -> list[list[str]]:
    """expected_items, with each entry line split into its parts (title, organisation,
    location, link, dates): one group per item, parts in any order within a group."""
    groups = [[cv.name]]
    if cv.meta.get("headline"):
        groups.append([cv.meta["headline"]])
    for s in cv.sections:
        groups.append([s.title])
        for e in s.entries:
            if e.heading:
                groups.append(e.parts + ([e.dates] if e.dates else []))
            elif e.dates:
                groups.append([e.dates])
            groups += [[line.text] for line in e.lines]
    return groups


def order_problems(cv: source.Cv, pdf_txt: str) -> list[str]:
    """Each heading, entry line (with its dates) and bullet must appear in source order.
    Case is ignored (section titles may be set in capitals)."""
    hay = _norm(pdf_txt).casefold()
    problems: list[str] = []
    pos = 0
    groups = _expected_groups(cv)
    for gi, group in enumerate(groups):
        # A part must start before the next group does, or it was moved out of its entry.
        nxt = [hay.find(_norm(n).casefold(), pos) for n in (groups[gi + 1] if gi + 1 < len(groups) else [])]
        limit = min([n for n in nxt if n >= 0], default=len(hay))
        end = pos
        for item in group:
            needle = _norm(item).casefold()
            at = hay.find(needle, pos)
            if at < 0 or (len(group) > 1 and at > limit):
                where = "out of source order" if needle in hay else "missing"
                problems.append(f"PDF text {where}: {item!r}")
                continue
            end = max(end, at + len(needle))
        pos = end
    return problems


# ---- PDF audit: fonts, section-title weight, links, colour -----------------

def _page_fonts(resources, seen: set) -> list:
    """Font dictionaries in a resources dictionary, including inside form XObjects."""
    out = []
    if resources is None:
        return out
    resources = resources.get_object()
    fonts = resources.get("/Font")
    if fonts is not None:
        out += [f.get_object() for f in fonts.get_object().values()]
    xobjects = resources.get("/XObject")
    if xobjects is not None:
        for x in xobjects.get_object().values():
            ref = getattr(x, "idnum", None)
            if ref in seen:
                continue
            seen.add(ref)
            x = x.get_object()
            if x.get("/Subtype") == "/Form":
                out += _page_fonts(x.get("/Resources"), seen)
    return out


def _fonts(pdf_path: Path) -> list[tuple[int, str, str]]:
    """(page number, font subtype, base font name) for every font used."""
    out = []
    for n, page in enumerate(pypdf.PdfReader(str(pdf_path)).pages, 1):
        for f in _page_fonts(page.get("/Resources"), set()):
            name = str(f.get("/BaseFont", f.get("/Name", "(unnamed)")))
            out.append((n, str(f.get("/Subtype")), name.lstrip("/")))
    return out


def pdf_font_names(pdf_path: Path) -> set[str]:
    return {name for _, _, name in _fonts(pdf_path)}


def font_problems(pdf_path: Path) -> list[str]:
    """Any Type3 font fails: its glyphs are drawings, so names (and Bold) are lost."""
    return [f"Type3 font on page {n}: {name} (use a static TrueType font, no faked bold)"
            for n, subtype, name in _fonts(pdf_path) if subtype == "/Type3"]


def _pdf_lines(pdf_path: Path) -> list[tuple[str, set[str]]]:
    """(text, font names) for every text line, in page order."""
    out = []
    with pdfplumber.open(str(pdf_path)) as doc:
        for page in doc.pages:
            for line in page.extract_text_lines(return_chars=True):
                fonts = {c["fontname"] for c in line["chars"] if c["text"].strip()}
                out.append((" ".join(line["text"].split()), fonts))
    return out


def heading_font_problems(cv: source.Cv, pdf_path: Path) -> list[str]:
    """Each section title must be a line of its own, set in a font whose name has 'Bold'."""
    lines = _pdf_lines(pdf_path)
    problems = []
    for s in cv.sections:
        hits = [fonts for text, fonts in lines if text.casefold() == s.title.casefold()]
        if not hits:
            problems.append(f"section title {s.title!r} is not on a line of its own in the PDF")
            continue
        weak = sorted(f for f in hits[0] if "bold" not in f.lower())
        if weak:
            problems.append(f"section title {s.title!r} font is not Bold: {', '.join(weak)}")
    return problems


def pdf_links(pdf_path: Path) -> list[str]:
    """Targets of the clickable link annotations, in page order."""
    out = []
    for page in pypdf.PdfReader(str(pdf_path)).pages:
        for a in page.get("/Annots") or []:
            a = a.get_object()
            action = a.get("/A")
            if a.get("/Subtype") == "/Link" and action is not None and "/URI" in action.get_object():
                out.append(str(action.get_object()["/URI"]))
    return out


_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_TLDS = "com|org|net|io|dev|me|ai|co|app|uk|my|om|ae|sa|qa|edu|info|tech|site|page|xyz"
_URL = re.compile(rf"(?<![\w@/.-])(?:https?://)?(?:www\.)?(?:[a-z0-9-]+\.)+(?:{_TLDS})\b(?:/[^\s|,;()]*)?")


def _link_key(text: str) -> str:
    t = text.strip().lower()
    t = re.sub(r"^(mailto:|https?://)", "", t)
    t = re.sub(r"^www\.", "", t)
    return t.rstrip("/.")


def link_problems(pdf_path: Path, text: str | None = None) -> list[str]:
    """Every web or email address shown must be clickable, and every link must be shown."""
    if text is None:
        text = pdf_line_text(pdf_path)
    flat = _norm(text)
    shown = [m.group(0) for m in _EMAIL.finditer(flat)]
    shown += [m.group(0) for m in _URL.finditer(_EMAIL.sub(" ", flat))]
    shown_keys = {_link_key(t): t for t in shown}
    link_keys = {_link_key(u): u for u in pdf_links(pdf_path)}
    problems = [f"address shown but not clickable: {t}" for k, t in shown_keys.items() if k not in link_keys]
    problems += [f"link to {u} has no matching address on the page" for k, u in link_keys.items() if k not in shown_keys]
    if problems:
        problems.insert(0, f"{len(link_keys)} link annotations for {len(shown_keys)} addresses shown")
    return problems


def _hex(color) -> str | None:
    """'#rrggbb' for a pdfplumber colour, or None when it is black."""
    if color is None:
        return None
    if isinstance(color, (int, float)):
        color = (color,)
    if not isinstance(color, (tuple, list)) or not all(isinstance(c, (int, float)) for c in color):
        return f"pattern {color!r}"
    if len(color) == 1:
        rgb = (color[0],) * 3
    elif len(color) == 3:
        rgb = tuple(color)
    elif len(color) == 4:
        c, m, y, k = color
        rgb = ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
    else:
        return f"colour {color!r}"
    if max(rgb) <= 0.004:
        return None
    return "#" + "".join(f"{round(v * 255):02x}" for v in rgb)


def colour_problems(pdf_path: Path) -> list[str]:
    """Any text that is not black, one problem per colour with a sample of its text."""
    found: dict[str, list] = {}
    with pdfplumber.open(str(pdf_path)) as doc:
        for n, page in enumerate(doc.pages, 1):
            for ch in page.chars:
                if not ch["text"].strip():
                    continue
                h = _hex(ch.get("non_stroking_color"))
                if h:
                    found.setdefault(h, [n, ""])[1] += ch["text"]
    return [f"text is not black: {h} on page {n}: {sample[:40]!r}" for h, (n, sample) in found.items()]


def pdf_line_text(pdf_path: Path) -> str:
    """The PDF's text as a parser groups it: characters on one baseline form a line
    (OpenResume / pdf.js style), lines top to bottom, page by page. A date set at the
    right margin stays on its title's line."""
    return "\n".join(text for text, _ in _pdf_lines(pdf_path))


def pdf_pages(pdf_path: Path) -> int:
    return len(pypdf.PdfReader(str(pdf_path)).pages)


def _term_pattern(term: str) -> re.Pattern:
    body = r"\s+".join(re.escape(w) for w in term.split())
    return re.compile(rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])", re.IGNORECASE)


def match_keywords(ad_text: str, cv_text: str, vocab: list[str]) -> tuple[list[str], list[str]]:
    """Terms in the ad: (found in CV, missing from CV), each sorted. Whole word, any case."""
    found, missing = [], []
    for term in vocab:
        pat = _term_pattern(term)
        if pat.search(ad_text):
            (found if pat.search(cv_text) else missing).append(term)
    key = str.casefold
    return sorted(found, key=key), sorted(missing, key=key)


def _read_vocab(path: Path) -> list[str]:
    terms = []
    for line in path.read_text(encoding="utf-8").splitlines():
        t = line.strip()
        if t and not t.startswith("#") and t not in terms:
            terms.append(t)
    return terms


def check(
    cv_path: Path,
    pdf_path: Path,
    evidence_paths: list[Path],
    ad_path: Path | None = None,
    *,
    vocab_path: Path | None = None,
) -> Report:
    problems: list[str] = []
    found: list[str] = []
    missing: list[str] = []

    text = Path(cv_path).read_text(encoding="utf-8").lstrip("\ufeff")
    problems += char_problems(text, "CV source")
    try:
        cv = source.parse_cv(text)
    except ValueError as e:
        problems.append(f"CV format: {e}")
        return Report(False, problems, [], [])

    for key in ("role", "pages"):
        if key not in cv.meta:
            problems.append(f"front matter has no '{key}'")
    limit = cv.meta.get("pages")

    for s in cv.sections:
        if s.title not in source.ALLOWED_HEADINGS:
            problems.append(f"heading {s.title!r} is not one of: {', '.join(source.ALLOWED_HEADINGS)}")

    known: set[str] = set()
    for reg in evidence_paths:
        if Path(reg).exists():
            known |= source.evidence_ids([Path(reg)])
        else:
            problems.append(f"evidence file not found: {reg}")
    for s in cv.sections:
        for e in s.entries:
            for line in e.lines:
                if not line.ids:
                    problems.append(f"no evidence ID: {line.text!r}")
                for i in line.ids:
                    if i not in known:
                        problems.append(f"evidence ID {i} not in the evidence file: {line.text!r}")

    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        problems.append(f"PDF not found: {pdf_path}")
    else:
        try:
            txt = pdf_line_text(pdf_path)
            pages = pdf_pages(pdf_path)
            if isinstance(limit, int) and pages > limit:
                problems.append(f"{pages} pages, limit {limit}")
            problems += char_problems(txt, "PDF text", pdf=True)
            problems += order_problems(cv, txt)
            if "{" in txt or "}" in txt:
                problems.append("PDF still shows '{' or '}' (evidence IDs or the contact placeholder)")
            problems += font_problems(pdf_path)
            problems += heading_font_problems(cv, pdf_path)
            problems += link_problems(pdf_path, txt)
            problems += colour_problems(pdf_path)
        except (pypdf.errors.PyPdfError, ValueError) as e:
            problems.append(f"could not read PDF: {e}")

    if ad_path is not None:
        vocab_file = Path(vocab_path) if vocab_path else VOCAB
        if not vocab_file.exists():
            problems.append(f"keyword list not found: {vocab_file}")
        else:
            cv_words = "\n".join(expected_items(cv))
            found, missing = match_keywords(
                Path(ad_path).read_text(encoding="utf-8"), cv_words, _read_vocab(vocab_file)
            )

    return Report(not problems, problems, found, missing)
