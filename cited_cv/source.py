"""The CV text format, and the list of evidence its lines point to.

Format:
    ---
    role: data-analyst        # comments allowed
    pages: 1
    ---
    # Name
    {{contact}}
    ## Section title
    ### Title | Org | Dates     (optional entry line; last part is the dates)
    - Line text {CVE-01,SK-02}

Optional front matter: `headline: Data Analyst · Python · SQL` (a line under the name).

Entry lines (the dates part is optional; it is the last part when it holds a year
or "Present"). Any part after the first that looks like a link with a path
(github.com/me/repo, https://...) is the entry's link. At most three other parts.
  Projects section:   ### Name | Context | Dates
                      ### Name | Tools used | Context | [link |] Dates
  Every other section ### Title | Organisation | Dates
                      ### Title | Organisation | Location | Dates
  (Education: Title is the degree, Organisation the university.)
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

ALLOWED_HEADINGS = [
    "Summary", "Experience", "Projects", "Education",
    "Certifications", "Skills", "Technical Skills", "Languages", "Publications",
]
SKILLS_HEADINGS = {"Skills", "Technical Skills"}
CONTACT_PLACEHOLDER = "{{contact}}"
MAX_HEADING_PARTS = 3  # not counting the dates and a link

_IDS_AT_END = re.compile(r"\s*\{([^{}]*)\}\s*$")
_YEAR = re.compile(r"\b(19|20)\d{2}\b|\bPresent\b", re.IGNORECASE)
_EVIDENCE_ID = re.compile(r"^[A-Z]{1,5}-\d{1,4}$")
_LINK = re.compile(r"^(https?://\S+|(?:[\w-]+\.)+[A-Za-z]{2,}/\S*)$")


def is_link(text: str) -> bool:
    """A web address with a path or a scheme (github.com/me/repo), not 'Node.js'."""
    return bool(_LINK.match(text.strip()))


@dataclass
class Line:
    text: str
    ids: list[str] = field(default_factory=list)


@dataclass
class Entry:
    heading: str | None
    dates: str | None
    lines: list[Line] = field(default_factory=list)

    @property
    def title_line(self) -> str | None:
        """The entry line as rendered: 'Title | Org | Dates'."""
        parts = [p for p in (self.heading, self.dates) if p]
        return " | ".join(parts) if parts else None

    @property
    def parts(self) -> list[str]:
        """The heading parts, without the dates."""
        return [p.strip() for p in self.heading.split("|")] if self.heading else []

    def _plain(self, i: int) -> str | None:
        plain = [p for k, p in enumerate(self.parts) if k == 0 or not is_link(p)]
        return plain[i] if len(plain) > i else None

    @property
    def title(self) -> str | None:
        return self._plain(0)

    @property
    def org(self) -> str | None:
        return self._plain(1)

    @property
    def location(self) -> str | None:
        return self._plain(2)

    @property
    def link(self) -> str | None:
        return next((p for p in self.parts[1:] if is_link(p)), None)


@dataclass
class Section:
    title: str
    entries: list[Entry] = field(default_factory=list)


def is_skills(section: Section) -> bool:
    return section.title in SKILLS_HEADINGS


@dataclass
class EntryFields:
    """What a designed layout shows for one entry.

    kind "project": row 1 = name | tools (italic) .. dates; row 2 = context (italic) .. link.
    kind "job":     row 1 = org (bold) .. location;      row 2 = role (italic) .. dates (italic).
    """
    kind: str
    dates: str | None = None
    link: str | None = None
    name: str | None = None
    tools: str | None = None
    context: str | None = None
    org: str | None = None
    location: str | None = None
    role: str | None = None


def entry_fields(section: Section, entry: Entry) -> EntryFields:
    plain = [p for p in (entry.title, entry.org, entry.location) if p]
    if section.title == "Projects":
        f = EntryFields("project", entry.dates, entry.link, name=plain[0] if plain else None)
        if len(plain) == 2:
            f.context = plain[1]
        elif len(plain) == 3:
            f.tools, f.context = plain[1], plain[2]
        return f
    return EntryFields("job", entry.dates, entry.link, role=entry.title, org=entry.org, location=entry.location)


@dataclass
class Cv:
    meta: dict
    name: str
    sections: list[Section] = field(default_factory=list)


def _parse_meta(lines: list[str]) -> tuple[dict, int]:
    """Read the front matter. Returns (meta, index of first body line)."""
    if not lines or lines[0].strip() != "---":
        raise ValueError("line 1: CV must start with '---' front matter")
    meta: dict = {}
    for i in range(1, len(lines)):
        raw = lines[i].split("#", 1)[0].strip()
        if lines[i].strip() == "---":
            if "pages" in meta:
                try:
                    meta["pages"] = int(meta["pages"])
                except ValueError:
                    raise ValueError(f"front matter: pages must be a number, got {meta['pages']!r}")
            return meta, i + 1
        if not raw:
            continue
        if ":" not in raw:
            raise ValueError(f"line {i + 1}: front matter needs 'key: value', got {lines[i]!r}")
        key, value = raw.split(":", 1)
        meta[key.strip()] = value.strip()
    raise ValueError("front matter is not closed with '---'")


def _split_ids(text: str) -> tuple[str, list[str]]:
    m = _IDS_AT_END.search(text)
    if not m:
        return text.strip(), []
    ids = [i.strip() for i in m.group(1).split(",") if i.strip()]
    return text[: m.start()].strip(), ids


def parse_cv(text: str) -> Cv:
    lines = text.lstrip("﻿").splitlines()
    meta, start = _parse_meta(lines)
    name: str | None = None
    sections: list[Section] = []
    for n in range(start, len(lines)):
        raw = lines[n].rstrip()
        s = raw.strip()
        where = f"line {n + 1}"
        if not s:
            continue
        if s == CONTACT_PLACEHOLDER:
            continue
        if s.startswith("### "):
            if not sections:
                raise ValueError(f"{where}: entry line before any '## ' section")
            body = s[4:].strip()
            if "{" in body or "}" in body:
                raise ValueError(f"{where}: evidence IDs go on the '- ' lines, not the entry line")
            parts = [p.strip() for p in body.split("|")]
            dates = None
            if len(parts) > 1 and _YEAR.search(parts[-1]):
                dates = parts.pop()
            plain = [p for k, p in enumerate(parts) if k == 0 or not is_link(p)]
            if len(plain) > MAX_HEADING_PARTS:
                raise ValueError(
                    f"{where}: entry line has {len(plain)} parts before the dates, at most "
                    f"{MAX_HEADING_PARTS} (Title | Organisation | Location, or Name | Tools | Context)")
            sections[-1].entries.append(Entry(" | ".join(parts), dates, []))
        elif s.startswith("## "):
            sections.append(Section(s[3:].strip(), []))
        elif s.startswith("# "):
            if name is not None:
                raise ValueError(f"{where}: second '# ' name line")
            name = s[2:].strip()
        elif s.startswith("- "):
            if not sections:
                raise ValueError(f"{where}: '- ' line before any '## ' section")
            sec = sections[-1]
            if not sec.entries:
                sec.entries.append(Entry(None, None, []))
            line_text, ids = _split_ids(s[2:])
            sec.entries[-1].lines.append(Line(line_text, ids))
        else:
            raise ValueError(f"{where}: not a CV line (use #, ##, ###, - or {CONTACT_PLACEHOLDER}): {s!r}")
    if not name:
        raise ValueError("CV has no '# Name' line")
    return Cv(meta, name, sections)


def evidence_ids(paths: list[Path]) -> set[str]:
    """IDs in the first column of the Markdown tables in the given files."""
    ids: set[str] = set()
    for path in paths:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s.startswith("|"):
                continue
            cells = s.strip("|").split("|")
            first = cells[0].strip().strip("*`[] ").strip()
            if _EVIDENCE_ID.match(first):
                ids.add(first)
    return ids
