"""python -m unittest

The tests that print a PDF are skipped when Chrome is not installed.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIX = HERE / "fixtures"
EVIDENCE = [FIX / "register-cve.md", FIX / "register-ach.md"]
VOCAB = FIX / "vocab.txt"
NO_PDF = FIX / "does-not-exist.pdf"
# Fake contact only. Never real personal data in tests.
CONTACT = {
    "name": "Test Person",
    "email": "test@example.com",
    "phone": "+00 0000 0000",
    "location": "Testville, Test Country",
    "linkedin": "linkedin.com/in/test-person",
    "github": "github.com/test-person",
    "website": "test-person.example.com",
}

from cited_cv import check, page, render, source  # noqa: E402


def write_temp_cv(text: str) -> Path:
    d = Path(tempfile.mkdtemp(prefix="cvtest-"))
    p = d / "cv.md"
    p.write_text(text, encoding="utf-8")
    return p


class Pages(unittest.TestCase):
    """The pages say what is really there."""

    def test_links_open_and_the_number_of_tests_is_right(self):
        root = Path(__file__).resolve().parent.parent
        for page in root.glob("*.md"):
            for link in re.findall(r"\]\((?!https?:)([^)#\s]+)", page.read_text(encoding="utf-8")):
                self.assertTrue((root / link).exists(), f"{page.name}: {link}")
        tests = len(re.findall(r"^    def test_", Path(__file__).read_text(encoding="utf-8"), re.M))
        self.assertIn(f"runs {tests} tests", (root / "README.md").read_text(encoding="utf-8"))


class ParseTests(unittest.TestCase):
    def test_parse_reads_sections_entries_and_ids(self):
        cv = source.parse_cv((FIX / "good.md").read_text(encoding="utf-8"))
        self.assertEqual(cv.name, "Test Person")
        self.assertEqual(cv.meta["role"], "data-analyst")
        self.assertEqual(cv.meta["pages"], 1)
        self.assertEqual([s.title for s in cv.sections], ["Summary", "Experience", "Skills"])
        exp = cv.sections[1]
        first = exp.entries[0]
        self.assertEqual(first.heading, "Software Development Intern | Example Company (remote)")
        self.assertEqual(first.dates, "Sep 2026 - Jan 2027")
        self.assertEqual(first.lines[0].ids, ["CVE-03"])
        self.assertEqual(first.lines[0].text, "Built small internal tools with a team of four.")
        summary = cv.sections[0].entries[0]
        self.assertIsNone(summary.heading)
        self.assertIsNone(summary.dates)
        self.assertEqual(summary.lines[0].ids, ["CVE-02", "SK-03"])

    def test_evidence_ids_reads_first_column_only(self):
        ids = source.evidence_ids(EVIDENCE)
        for i in ["CVE-01", "CVE-05", "SK-03", "ACH-01", "ACH-02", "PUB-01"]:
            self.assertIn(i, ids)
        self.assertNotIn("CVE-50", ids)  # appears in a later column
        self.assertNotIn("ACH-77", ids)  # appears outside a table
        self.assertNotIn("ID", ids)


class HyphenWrapTests(unittest.TestCase):
    def test_line_wrapped_after_hyphen_still_matches(self):
        pdf_txt = "• Went through a series of code-\n\n   reviewed changes. Sep 2026 - Jan 2027"
        hay = check._norm(pdf_txt)
        self.assertIn("a series of code-reviewed changes.", hay)
        self.assertIn("Sep 2026 - Jan 2027", hay)


class SourceCheckTests(unittest.TestCase):
    def test_line_without_id_fails(self):
        r = check.check(FIX / "missing-id.md", NO_PDF, EVIDENCE)
        self.assertFalse(r.ok)
        hits = [p for p in r.problems if "no evidence ID" in p]
        self.assertEqual(len(hits), 1, r.problems)
        self.assertIn("Led a migration that nobody wrote down", hits[0])

    def test_unknown_id_fails(self):
        r = check.check(FIX / "unknown-id.md", NO_PDF, EVIDENCE)
        self.assertFalse(r.ok)
        hits = [p for p in r.problems if "CVE-99" in p]
        self.assertEqual(len(hits), 1, r.problems)
        self.assertIn("Cut report time by half.", hits[0])
        self.assertFalse(any("CVE-03" in p for p in r.problems), r.problems)

    def test_unknown_heading_fails(self):
        p = write_temp_cv((FIX / "good.md").read_text(encoding="utf-8").replace("## Skills", "## Hobbies"))
        r = check.check(p, NO_PDF, EVIDENCE)
        self.assertTrue(any("Hobbies" in x for x in r.problems), r.problems)

    def test_bad_characters_fail(self):
        fffd = check.char_problems("Built \ufffd tools")
        self.assertTrue(fffd)
        self.assertIn("U+FFFD", fffd[0])
        self.assertIn("REPLACEMENT CHARACTER", fffd[0])
        smart = check.char_problems("He said \u201chi\u201d")
        self.assertTrue(any("U+201C" in p and "LEFT DOUBLE QUOTATION MARK" in p for p in smart), smart)
        self.assertTrue(any("smart quote" in p for p in smart), smart)
        en = check.char_problems("2025 \u2013 2026")
        self.assertTrue(any("U+2013" in p for p in en), en)
        self.assertEqual(check.char_problems("\u2022 Built - a | b 'x' Caf\u00e9 10 m\u00b2 (ok) 100%"), [])

    def test_bad_character_in_cv_source_fails_check(self):
        text = (FIX / "good.md").read_text(encoding="utf-8").replace("clean data", "clean \ufffd data")
        r = check.check(write_temp_cv(text), NO_PDF, EVIDENCE)
        self.assertTrue(any("U+FFFD" in p for p in r.problems), r.problems)

    def test_order_check_flags_moved_date(self):
        cv = source.parse_cv((FIX / "good.md").read_text(encoding="utf-8"))
        good_text = "\n".join(check.expected_items(cv))
        self.assertEqual(check.order_problems(cv, good_text), [])
        # Dates pulled off their entry line, the way a right-margin tab can come back.
        moved = good_text.replace(" | Sep 2026 - Jan 2027", "").replace("Summary", "Sep 2026 - Jan 2027\nSummary")
        probs = check.order_problems(cv, moved)
        self.assertTrue(any("Sep 2026 - Jan 2027" in p for p in probs), probs)
        swapped = good_text.replace("Experience", "@@").replace("Skills", "Experience").replace("@@", "Skills")
        self.assertTrue(check.order_problems(cv, swapped))

    def test_keywords(self):
        found, missing = check.match_keywords(
            "SQL, Power BI and Python", "I use SQL and Python daily. Not mysql.", ["SQL", "Python", "Power BI", "Tableau"]
        )
        self.assertEqual(found, ["Python", "SQL"])
        self.assertEqual(missing, ["Power BI"])
        # whole word, case-insensitive
        found, missing = check.match_keywords("needs sql", "mysql only", ["SQL"])
        self.assertEqual((found, missing), ([], ["SQL"]))

    def test_keywords_through_check(self):
        r = check.check(FIX / "good.md", NO_PDF, EVIDENCE, ad_path=FIX / "ad.txt", vocab_path=VOCAB)
        self.assertEqual(r.keywords_found, ["Python", "SQL"])
        self.assertEqual(r.keywords_missing, ["Power BI"])

    def test_missing_pdf_is_a_problem(self):
        r = check.check(FIX / "good.md", NO_PDF, EVIDENCE)
        self.assertFalse(r.ok)
        self.assertTrue(any("PDF not found" in p for p in r.problems), r.problems)


# ---------------------------------------------------------------------------
# The page Chrome prints, and the Word file with the same layout.
# ---------------------------------------------------------------------------
import html.parser  # noqa: E402
import re  # noqa: E402
import struct  # noqa: E402
import urllib.request  # noqa: E402
import zipfile  # noqa: E402

FOUR = FIX / "four-part.md"
HAS_CHROME = render.find_chrome() is not None
TTF_MAGIC = b"\x00\x01\x00\x00"


def _cv(path=FIX / "good.md"):
    return source.parse_cv(Path(path).read_text(encoding="utf-8"))


class _Tree(html.parser.HTMLParser):
    """Collects every element (tag, attrs, text, parent tags) and the visible body text."""

    def __init__(self):
        super().__init__()
        self.stack, self.elements, self.body_text, self.in_body, self.in_style = [], [], [], False, False

    def handle_starttag(self, tag, attrs):
        el = {"tag": tag, "attrs": dict(attrs), "text": "", "parents": [e["tag"] for e in self.stack]}
        self.elements.append(el)
        if tag == "body":
            self.in_body = True
        if tag == "style":
            self.in_style = True
        if tag not in ("meta", "link", "br"):
            self.stack.append(el)

    def handle_endtag(self, tag):
        if tag == "style":
            self.in_style = False
        while self.stack:
            if self.stack.pop()["tag"] == tag:
                break

    def handle_data(self, data):
        for el in self.stack:
            el["text"] += data
        if self.in_body and not self.in_style:
            self.body_text.append(data)


def parse_html(text):
    t = _Tree()
    t.feed(text)
    return t


def find(tree, tag, cls=None):
    return [e for e in tree.elements
            if e["tag"] == tag and (cls is None or cls in e["attrs"].get("class", "").split())]


def _css_without_faces(html):
    css = html.split("<style>", 1)[1].split("</style>", 1)[0]
    return re.sub(r"@font-face\s*\{[^}]*\}", "", css)


class EntryFieldTests(unittest.TestCase):
    def test_four_part_heading_gives_title_org_location_dates(self):
        e = _cv(FOUR).sections[1].entries[0]
        self.assertEqual((e.title, e.org, e.location, e.dates),
                         ("Software Development Intern", "Example Company", "Remote", "Sep 2026 - Jan 2027"))
        self.assertEqual(e.title_line, "Software Development Intern | Example Company | Remote | Sep 2026 - Jan 2027")

    def test_three_part_heading_has_no_location(self):
        e = _cv().sections[1].entries[0]
        self.assertEqual((e.title, e.org, e.location),
                         ("Software Development Intern", "Example Company (remote)", None))

    def test_heading_without_org(self):
        e = source.Entry("Solo Project", "2025", [])
        self.assertEqual((e.title, e.org, e.location), ("Solo Project", None, None))

    def test_five_part_heading_is_refused(self):
        text = (FIX / "good.md").read_text(encoding="utf-8").replace(
            "### Data Volunteer | Example Club |", "### Data Volunteer | Example Club | Town | Extra |")
        with self.assertRaises(ValueError):
            source.parse_cv(text)

    def test_project_heading_maps_name_tools_context_link(self):
        cv = _cv(FOUR)
        f = source.entry_fields(cv.sections[2], cv.sections[2].entries[0])
        self.assertEqual((f.kind, f.name, f.tools, f.context, f.link, f.dates),
                         ("project", "Car Price Study", "Python, pandas", "University module",
                          "github.com/test-person/car-prices", "2025"))

    def test_short_project_heading_is_name_and_context(self):
        e = source.Entry("Car Price Study | University module", "2025", [])
        f = source.entry_fields(source.Section("Projects", [e]), e)
        self.assertEqual((f.name, f.tools, f.context), ("Car Price Study", None, "University module"))

    def test_job_heading_maps_org_location_role(self):
        cv = _cv(FOUR)
        f = source.entry_fields(cv.sections[1], cv.sections[1].entries[0])
        self.assertEqual((f.kind, f.org, f.location, f.role, f.dates),
                         ("job", "Example Company", "Remote", "Software Development Intern", "Sep 2026 - Jan 2027"))

    def test_technical_skills_heading_allowed(self):
        self.assertIn("Technical Skills", source.ALLOWED_HEADINGS)
        self.assertTrue(source.is_skills(_cv(FOUR).sections[3]))

    def test_headline_comes_from_front_matter(self):
        self.assertEqual(_cv(FOUR).meta["headline"], "Data Analyst \u00b7 Python \u00b7 SQL")


class HtmlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = page
        cls.html = page.build_html(_cv(FOUR), CONTACT)
        cls.tree = parse_html(cls.html)

    def test_tech_is_the_default_theme(self):
        self.assertEqual(self.page.DEFAULT_THEME, "tech")
        self.assertIn('data-theme="tech"', self.html)
        self.assertEqual(set(self.page.THEMES), {"tech", "tech-serif"})
        self.assertIn("SourceSans3-Bold.ttf", self.html)

    def test_unknown_theme_is_refused(self):
        with self.assertRaises(ValueError):
            self.page.build_html(_cv(), CONTACT, theme="navy")

    def test_title_is_name_cv(self):
        self.assertEqual(find(self.tree, "title")[0]["text"], "Test Person CV")

    def test_semantic_structure(self):
        self.assertEqual([e["text"] for e in find(self.tree, "h1")], ["Test Person"])
        self.assertEqual([e["text"] for e in find(self.tree, "h2")], ["Education", "Experience", "Projects", "Technical Skills"])
        bullets = [e["text"] for e in find(self.tree, "li") if "ul" in e["parents"]]
        self.assertIn("Built small internal tools with a team of four.", bullets)
        self.assertEqual(len(find(self.tree, "div", "entry")), 4)

    def test_experience_rows_org_location_then_role_dates(self):
        rows = [" ".join(e["text"].split()) for e in find(self.tree, "div", "row")]
        self.assertIn("Example Company Sep 2026 \u2013 Jan 2027", rows)
        self.assertIn("Software Development Intern Remote", rows)
        orgs = [e["text"] for e in find(self.tree, "span", "org")]
        roles = [e["text"] for e in find(self.tree, "span", "role")]
        self.assertEqual(orgs[:3], ["Example University", "Example Company", "Example Club"])
        self.assertEqual(roles[:3], ["BSc Data Science", "Software Development Intern", "Data Volunteer"])
        self.assertEqual([e["text"] for e in find(self.tree, "span", "location")],
                         ["Testville, Test Country", "Remote"])

    def test_project_is_one_row_name_tools_context_then_link_and_dates(self):
        self.assertEqual(len(find(self.tree, "div", "project")), 1)
        self.assertEqual([e["text"] for e in find(self.tree, "span", "name")], ["Car Price Study"])
        self.assertEqual([e["text"] for e in find(self.tree, "span", "tools")], ["Python, pandas"])
        self.assertEqual([e["text"] for e in find(self.tree, "span", "context")], ["University module"])
        rows = [e for e in find(self.tree, "div", "row") if "Car Price Study" in e["text"]]
        self.assertEqual(len(rows), 1)
        self.assertEqual(" ".join(rows[0]["text"].split()),
                         "Car Price Study | Python, pandas | University module "
                         "github.com/test-person/car-prices \u00b7 2025")
        self.assertEqual(len(find(self.tree, "span", "org")), 3)

    def test_text_width_uses_the_font_metrics(self):
        regular = self.page.THEMES["tech"]["faces"][0][2]
        narrow = self.page.text_width("iiiiiiiiii", regular, 10)
        wide = self.page.text_width("WWWWWWWWWW", regular, 10)
        self.assertLess(narrow, wide / 2)
        self.assertAlmostEqual(self.page.text_width("Data", regular, 21), 2 * self.page.text_width("Data", regular, 10.5))
        self.assertGreater(wide, 50)  # points: a W is wider than half an em
        self.assertLess(wide, 120)

    def test_context_stays_inline_when_it_fits(self):
        f = source.EntryFields("project", "Apr 2025 - Jul 2025", None, name="Human Activity Recognition",
                               tools="Python, scikit-learn, pandas, seaborn", context="Individual coursework")
        self.assertTrue(self.page.context_inline(f, "tech"))
        f.context = "Capstone, team of 5, project leader, with a longer note about the module"
        self.assertFalse(self.page.context_inline(f, "tech"))

    def test_long_project_context_moves_to_a_second_row(self):
        text = FOUR.read_text(encoding="utf-8").replace(
            "| University module |",
            "| Capstone project in the final year, team of five students, project leader and presenter |")
        tree = parse_html(self.page.build_html(source.parse_cv(text), CONTACT))
        rows = [" ".join(e["text"].split()) for e in find(tree, "div", "row")]
        self.assertIn("Car Price Study | Python, pandas github.com/test-person/car-prices · 2025", rows)
        self.assertIn("Capstone project in the final year, team of five students, project leader and presenter", rows)

    def test_dates_use_en_dash_and_tabular_numbers(self):
        dates = [e["text"] for e in find(self.tree, "span", "dates")]
        self.assertIn("Sep 2023 \u2013 Jul 2027", dates)
        self.assertNotIn("Sep 2023 - Jul 2027", self.html)
        self.assertRegex(_css_without_faces(self.html), r"\.dates\s*\{[^}]*font-variant-numeric:\s*tabular-nums")

    def test_rows_are_flex_space_between(self):
        self.assertRegex(_css_without_faces(self.html), r"\.row\s*\{[^}]*display:\s*flex;[^}]*justify-content:\s*space-between")

    def test_print_rules(self):
        css = _css_without_faces(self.html)
        self.assertRegex(css, r"@page\s*\{\s*size:\s*A4;\s*margin:\s*0;?\s*\}")
        self.assertRegex(css, r"\.entry\s*\{[^}]*break-inside:\s*avoid")
        self.assertRegex(css, r"--page-padding:\s*13mm 15mm 12mm;")

    def test_letter_paper(self):
        html = self.page.build_html(_cv(), CONTACT, paper="letter")
        self.assertRegex(html, r"@page\s*\{\s*size:\s*letter;\s*margin:\s*0;?\s*\}")
        with self.assertRaises(ValueError):
            self.page.build_html(_cv(), CONTACT, paper="a5")

    def test_no_evidence_ids_or_braces_in_body(self):
        body = "".join(self.tree.body_text)
        self.assertIn("Built small internal tools", body)
        for bad in ("{", "}", "CVE-", "SK-", "ACH-"):
            self.assertNotIn(bad, body)
        for e in self.tree.elements:
            for v in e["attrs"].values():
                self.assertNotIn("CVE-", v or "")

    def test_contact_in_body_with_real_links_showing_url(self):
        anchors = {e["attrs"]["href"]: e["text"] for e in find(self.tree, "a")}
        self.assertEqual(anchors, {
            "mailto:test@example.com": "test@example.com",
            "https://linkedin.com/in/test-person": "linkedin.com/in/test-person",
            "https://github.com/test-person": "github.com/test-person",
            "https://test-person.example.com": "test-person.example.com",
            "https://github.com/test-person/car-prices": "github.com/test-person/car-prices",
        })
        contact = find(self.tree, "p", "contact")[0]
        self.assertIn("header", contact["parents"])
        self.assertIn("+00 0000 0000", contact["text"])
        self.assertIn(" | ", contact["text"])

    def test_headline_rendered_only_when_present(self):
        self.assertEqual(find(self.tree, "p", "headline")[0]["text"], "Data Analyst \u00b7 Python \u00b7 SQL")
        plain = parse_html(self.page.build_html(_cv(), CONTACT))
        self.assertEqual(find(plain, "p", "headline"), [])

    def test_skills_are_label_value_lines(self):
        strongs = [e["text"] for e in find(self.tree, "strong")]
        self.assertIn("Technical:", strongs)
        self.assertIn("Languages:", strongs)
        skills = find(self.tree, "ul", "skills")
        self.assertEqual(len(skills), 1)

    def test_summary_is_a_paragraph(self):
        tree = parse_html(self.page.build_html(_cv(), CONTACT))
        self.assertEqual(len(find(tree, "p", "summary")), 1)

    def test_text_is_escaped(self):
        self.assertIn("statistics &amp; databases.", self.html)

    def test_all_colours_are_black(self):
        for theme in self.page.THEMES:
            with self.subTest(theme=theme):
                css = _css_without_faces(self.page.build_html(_cv(), CONTACT, theme=theme))
                for token in re.findall(r"#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)", css):
                    self.assertIn(token.lower(), {"#000", "#000000", "#fff", "#ffffff"}, theme)
                self.assertNotRegex(css, r"background(-color)?:(?!\s*#fff)")

    def test_fonts_are_local_truetype_with_a_face_for_every_weight(self):
        for theme in self.page.THEMES:
            with self.subTest(theme=theme):
                html = self.page.build_html(_cv(FOUR), CONTACT, theme=theme)
                faces = re.findall(r"@font-face\s*\{([^}]*)\}", html)
                self.assertGreaterEqual(len(faces), 3)
                have = set()
                for f in faces:
                    url = re.search(r"url\(\"(file:///[^\"]+)\"\)", f).group(1)
                    path = Path(urllib.request.url2pathname(url[len("file:"):]))
                    self.assertTrue(path.exists(), path)
                    self.assertEqual(path.suffix.lower(), ".ttf")
                    self.assertEqual(path.read_bytes()[:4], TTF_MAGIC, path)
                    w = re.search(r"font-weight:\s*(\d+)", f).group(1)
                    st = re.search(r"font-style:\s*(\w+)", f).group(1)
                    have.add((w, st))
                css = _css_without_faces(html)
                self.assertIn("font-synthesis: none", css)
                for w in set(re.findall(r"font-weight:\s*(\d+)", css)) | {"400"}:
                    self.assertIn((w, "normal"), have, f"{theme}: weight {w} has no font file")
                if "italic" in css:
                    self.assertIn(("400", "italic"), have)

    def test_bundled_fonts_are_static_truetype(self):
        files = [f for f in (HERE.parent / "cited_cv" / "fonts").rglob("*") if f.is_file()]
        self.assertTrue(files)
        for f in files:
            if f.name.upper().startswith("LICENSE"):
                continue
            with self.subTest(f=f.name):
                self.assertEqual(f.suffix.lower(), ".ttf")
                b = f.read_bytes()
                self.assertEqual(b[:4], TTF_MAGIC)
                n = struct.unpack(">H", b[4:6])[0]
                tags = {b[12 + 16 * i: 16 + 16 * i] for i in range(n)}
                self.assertNotIn(b"fvar", tags)  # not a variable font
                self.assertIn(b"glyf", tags)     # TrueType outlines, not CFF


class DocxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from docx import Document
        cls.tmp = Path(tempfile.mkdtemp(prefix="cvdocx-"))
        cls.path = cls.tmp / "cv.docx"
        render.build_docx(_cv(FOUR), CONTACT, cls.path)
        cls.doc = Document(str(cls.path))
        z = zipfile.ZipFile(cls.path)
        cls.xml = z.read("word/document.xml").decode("utf-8")
        cls.styles = z.read("word/styles.xml").decode("utf-8")
        cls.rels = z.read("word/_rels/document.xml.rels").decode("utf-8")
        z.close()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_section_titles_use_heading_1(self):
        heads = [p.text for p in self.doc.paragraphs if p.style.name == "Heading 1"]
        self.assertEqual(heads, ["Education", "Experience", "Projects", "Technical Skills"])

    def test_heading_is_black_bold_caps_with_bottom_rule(self):
        h1 = self.doc.styles["Heading 1"]
        self.assertTrue(h1.font.bold)
        self.assertTrue(h1.font.all_caps)
        self.assertEqual(h1.font.size.pt, 10.5)
        self.assertEqual(str(h1.font.color.rgb), "000000")
        self.assertRegex(h1.element.pPr.xml, r'<w:bottom [^>]*w:val="single"[^>]*w:sz="5"[^>]*w:color="000000"')

    def test_calibri_10_5pt(self):
        normal = self.doc.styles["Normal"]
        self.assertEqual(normal.font.name, "Calibri")
        self.assertEqual(normal.font.size.pt, 10.5)
        self.assertNotIn("Times New Roman", self.xml)

    def test_dates_on_right_tab_stop_no_tables(self):
        self.assertEqual(len(self.doc.tables), 0)
        self.assertNotIn("txbxContent", self.xml)
        rows = [p for p in self.doc.paragraphs if "\t" in p.text and not p.text.startswith("•")]
        texts = [p.text for p in rows]
        self.assertIn("Example Company\tSep 2026 \u2013 Jan 2027", texts)
        self.assertIn("Software Development Intern\tRemote", texts)
        self.assertIn("Car Price Study | Python, pandas | University module\t"
                      "github.com/test-person/car-prices \u00b7 2025", texts)
        for p in rows:
            stops = list(p.paragraph_format.tab_stops)
            self.assertEqual(len(stops), 1, p.text)
            self.assertEqual(int(stops[0].alignment), 2)  # WD_TAB_ALIGNMENT.RIGHT

    def test_org_bold_role_and_dates_italic(self):
        p = [p for p in self.doc.paragraphs if p.text.startswith("Example Company\t")][0]
        self.assertTrue(p.runs[0].bold)
        p = [p for p in self.doc.paragraphs if p.text.startswith("Software Development Intern\t")][0]
        self.assertTrue(all(r.italic for r in p.runs if r.text.strip()))
        p = [p for p in self.doc.paragraphs if p.text.startswith("Car Price Study")][0]
        self.assertTrue(p.runs[0].bold)
        self.assertEqual([r.text for r in p.runs if r.italic], ["Python, pandas", "University module"])

    def test_long_project_context_moves_to_a_second_row(self):
        from docx import Document
        text = FOUR.read_text(encoding="utf-8").replace(
            "| University module |",
            "| Capstone project in the final year, team of five students, project leader and presenter |")
        src = self.tmp / "long-context.md"
        src.write_text(text, encoding="utf-8")
        path = self.tmp / "long-context.docx"
        render.build_docx(source.parse_cv(text), CONTACT, path)
        texts = [p.text for p in Document(str(path)).paragraphs]
        self.assertIn("Car Price Study | Python, pandas\tgithub.com/test-person/car-prices · 2025", texts)
        self.assertIn("Capstone project in the final year, team of five students, project leader and presenter", texts)

    def test_no_colour_other_than_black(self):
        for xml in (self.xml, self.styles):
            for c in re.findall(r'<w:color w:val="([0-9A-Fa-f]{6}|auto)"', xml):
                self.assertIn(c.upper(), {"000000", "AUTO"})
        self.assertNotIn("w:themeColor", self.xml)

    def test_contact_links_are_hyperlinks(self):
        for target in ("mailto:test@example.com", "https://linkedin.com/in/test-person",
                       "https://github.com/test-person", "https://test-person.example.com",
                       "https://github.com/test-person/car-prices"):
            self.assertIn(f'Target="{target}"', self.rels)
        self.assertEqual(self.xml.count("<w:hyperlink "), 5)

    def test_name_centred_and_bullets_hang(self):
        name = self.doc.paragraphs[0]
        self.assertEqual(name.text, "Test Person")
        self.assertEqual(int(name.alignment), 1)  # centre
        self.assertEqual(self.doc.paragraphs[1].text, "Data Analyst \u00b7 Python \u00b7 SQL")
        bullet = [p for p in self.doc.paragraphs if p.text.startswith("\u2022\tBuilt")][0]
        self.assertLess(bullet.paragraph_format.first_line_indent, 0)
        self.assertEqual(bullet.paragraph_format.left_indent, -bullet.paragraph_format.first_line_indent)

    def test_skills_label_is_bold(self):
        p = [p for p in self.doc.paragraphs if p.text.startswith("Technical:")][0]
        self.assertTrue(p.runs[0].bold)
        self.assertEqual(p.runs[0].text, "Technical:")

    def test_serif_docx_uses_georgia(self):
        from docx import Document
        path = self.tmp / "serif.docx"
        render.build_docx(_cv(), CONTACT, path, theme="tech-serif")
        self.assertEqual(Document(str(path)).styles["Normal"].font.name, "Georgia")


def _pdf_with_type3_font(path):
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type3 /FontBBox [0 0 1 1] /FontMatrix [1 0 0 1 0 0] /CharProcs << >>"
        b" /Encoding << /Type /Encoding /Differences [] >> /FirstChar 0 /LastChar 0 /Widths [0] >>",
        b"<< /Length 0 >>\nstream\n\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    Path(path).write_bytes(bytes(out))


class CheckerUnitTests(unittest.TestCase):
    def test_en_dash_allowed_only_in_pdf_date_ranges(self):
        self.assertEqual(check.char_problems("Intern Sep 2026 \u2013 Jan 2027", "PDF text", pdf=True), [])
        self.assertEqual(check.char_problems("2025 \u2013 Present", "PDF text", pdf=True), [])
        self.assertTrue(check.char_problems("fast \u2013 and cheap", "PDF text", pdf=True))
        self.assertTrue(check.char_problems("Sep 2026 \u2013 Jan 2027", "CV source"))

    def test_middle_dot_allowed(self):
        self.assertEqual(check.char_problems("Data Analyst \u00b7 SQL"), [])

    def test_order_check_accepts_designed_entry_rows(self):
        cv = _cv(FOUR)
        text = ("Test Person\nData Analyst \u00b7 Python \u00b7 SQL\nEDUCATION\n"
                "Example University      Testville, Test Country\nBSc Data Science   Sep 2023 \u2013 Jul 2027\n"
                "\u2022 Modules include statistics & databases.\nEXPERIENCE\n"
                "Example Company   Remote\nSoftware Development Intern   Sep 2026 \u2013 Jan 2027\n"
                "\u2022 Built small internal tools with a team of four.\n\u2022 Wrote tests for the data import scripts.\n"
                "Example Club\nData Volunteer   Jan 2025 \u2013 Jun 2025\n"
                "\u2022 Kept the member list in a spreadsheet and removed duplicate rows.\nPROJECTS\n"
                "Car Price Study | Python, pandas   2025\nUniversity module   github.com/test-person/car-prices\n"
                "\u2022 Cleaned a public data set of used car listings in Python.\n"
                "TECHNICAL SKILLS\nTechnical: Python, SQL, Excel\nLanguages: English (fluent)\n")
        self.assertEqual(check.order_problems(cv, text), [])
        moved = text.replace("   Sep 2026 \u2013 Jan 2027\n", "\n").replace("TECHNICAL SKILLS", "Sep 2026 \u2013 Jan 2027\nTECHNICAL SKILLS")
        probs = check.order_problems(cv, moved)
        self.assertTrue(any("Sep 2026 - Jan 2027" in p for p in probs), probs)

    def test_headline_is_an_expected_item(self):
        self.assertIn("Data Analyst \u00b7 Python \u00b7 SQL", check.expected_items(_cv(FOUR)))

    def test_type3_font_is_found(self):
        pdf = Path(tempfile.mkdtemp(prefix="cvt3-")) / "t3.pdf"
        _pdf_with_type3_font(pdf)
        probs = check.font_problems(pdf)
        self.assertTrue(any("Type3" in p for p in probs), probs)


@unittest.skipUnless(HAS_CHROME, "Chrome not installed")
class ChromeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = page
        cls.tmp = Path(tempfile.mkdtemp(prefix="cvchrome-"))
        cls.docx, cls.pdf = render.render(FOUR, cls.tmp / "tech", CONTACT)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _pdf_from_html(self, html, name):
        src = self.tmp / f"{name}.html"
        src.write_text(html, encoding="utf-8")
        pdf = self.tmp / f"{name}.pdf"
        render.print_pdf(src, pdf)
        return pdf

    def test_render_writes_docx_pdf_and_html(self):
        self.assertTrue(self.docx.exists())
        self.assertTrue(self.pdf.with_suffix(".html").exists())
        self.assertEqual(self.pdf.read_bytes()[:5], b"%PDF-")

    def test_chrome_pdf_passes_the_full_check(self):
        r = check.check(FOUR, self.pdf, EVIDENCE)
        self.assertTrue(r.ok, r.problems)
        self.assertEqual(check.pdf_pages(self.pdf), 1)

    def test_no_type3_and_titles_bold(self):
        self.assertEqual(check.font_problems(self.pdf), [])
        self.assertEqual(check.heading_font_problems(_cv(FOUR), self.pdf), [])
        names = check.pdf_font_names(self.pdf)
        self.assertTrue(any("Bold" in n for n in names), names)

    def test_links_are_clickable(self):
        self.assertEqual(sorted(check.pdf_links(self.pdf)), sorted([
            "mailto:test@example.com", "https://linkedin.com/in/test-person",
            "https://github.com/test-person", "https://test-person.example.com/",  # Chrome adds the "/"
            "https://github.com/test-person/car-prices"]))
        self.assertEqual(check.link_problems(self.pdf), [])

    def test_pdf_has_title_and_no_ids(self):
        import pypdf
        self.assertEqual(pypdf.PdfReader(str(self.pdf)).metadata.title, "Test Person CV")
        text = check.pdf_line_text(self.pdf)
        self.assertNotIn("CVE-", text)
        self.assertIn("Sep 2026 \u2013 Jan 2027", text)
        self.assertIn("\u2022", text)

    def test_all_text_black(self):
        self.assertEqual(check.colour_problems(self.pdf), [])

    def test_pdf_is_finished_for_pdf_ua(self):
        # pdf_ua runs after Chrome: PDF/UA identifier, Strong role-mapped, link descriptions.
        import pypdf
        r = pypdf.PdfReader(str(self.pdf))
        root = r.trailer["/Root"]
        self.assertIn(b"<pdfuaid:part>1</pdfuaid:part>", root["/Metadata"].get_object().get_data())
        self.assertEqual(root["/StructTreeRoot"]["/RoleMap"]["/Strong"], "/Span")
        for a in r.pages[0]["/Annots"]:
            self.assertTrue(str(a.get_object().get("/Contents") or "").strip())

    def test_content_stream_is_in_reading_order(self):
        # Parsers that read text in drawing order must get bullets after their entry, not at the end.
        import pypdf
        raw = pypdf.PdfReader(str(self.pdf)).pages[0].extract_text()
        self.assertEqual(check.order_problems(_cv(FOUR), raw), [])

    def test_order_check_reads_lines_like_a_parser(self):
        lines = check.pdf_line_text(self.pdf)
        self.assertIn("Example Company Sep 2026 \u2013 Jan 2027", lines.splitlines())

    def test_grey_text_fails(self):
        html = self.page.build_html(_cv(FOUR), CONTACT).replace("</style>", ".role { color: #777; }</style>")
        pdf = self._pdf_from_html(html, "grey")
        probs = check.colour_problems(pdf)
        self.assertTrue(probs and "#777777" in probs[0], probs)
        self.assertFalse(check.check(FOUR, pdf, EVIDENCE).ok)

    def test_regular_weight_section_title_fails(self):
        html = self.page.build_html(_cv(FOUR), CONTACT).replace("</style>", "h2 { font-weight: 400; }</style>")
        probs = check.heading_font_problems(_cv(FOUR), self._pdf_from_html(html, "thin"))
        self.assertEqual(len(probs), 4, probs)
        self.assertIn("Education", probs[0])

    def test_missing_link_fails(self):
        html = re.sub(r'<a href="https://github.com/test-person">([^<]*)</a>', r"<span>\1</span>",
                      self.page.build_html(_cv(FOUR), CONTACT))
        probs = check.link_problems(self._pdf_from_html(html, "nolink"))
        self.assertTrue(any("github.com/test-person" in p for p in probs), probs)

    def test_serif_theme_passes(self):
        _, pdf = render.render(FIX / "good.md", self.tmp / "serif", CONTACT, theme="tech-serif")
        r = check.check(FIX / "good.md", pdf, EVIDENCE)
        self.assertTrue(r.ok, r.problems)
        self.assertTrue(any("SourceSerif4" in n for n in check.pdf_font_names(pdf)))

    def test_letter_paper_is_printed_at_letter_size(self):
        _, pdf = render.render(FOUR, self.tmp / "letter", CONTACT, paper="letter")
        import pypdf
        box = pypdf.PdfReader(str(pdf)).pages[0].mediabox
        self.assertEqual((round(float(box.width)), round(float(box.height))), (612, 792))
        self.assertTrue(check.check(FOUR, pdf, EVIDENCE).ok)

    def test_later_pages_keep_their_margins(self):
        _, pdf = render.render(FIX / "too-long.md", self.tmp / "long", CONTACT)
        self.assertGreaterEqual(check.pdf_pages(pdf), 2)
        import pdfplumber
        with pdfplumber.open(str(pdf)) as doc:
            for page in doc.pages[1:]:
                self.assertGreater(min(c["top"] for c in page.chars), 13 / 25.4 * 72 - 2)  # 13 mm top
                self.assertLess(max(c["bottom"] for c in page.chars), page.height - (12 / 25.4 * 72 - 2))  # 12 mm bottom

    def test_long_cv_fails_page_limit(self):
        _, pdf = render.render(FIX / "too-long.md", self.tmp / "toolong", CONTACT)
        r = check.check(FIX / "too-long.md", pdf, EVIDENCE)
        self.assertTrue(any("pages, limit 1" in p for p in r.problems), r.problems)

    def test_command_builds_and_checks(self):
        out_dir = self.tmp / "cli"
        cfile = self.tmp / "contact.json"
        cfile.write_text(json.dumps(CONTACT), encoding="utf-8")
        args = [sys.executable, "-m", "cited_cv", str(FIX / "good.md"), "--contact", str(cfile), "--out", str(out_dir)]
        for file in EVIDENCE:
            args += ["--evidence", str(file)]
        out = subprocess.run(args, capture_output=True, text=True, timeout=180, cwd=HERE.parent)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("PASS", out.stdout)
        for name in ("good.pdf", "good.docx", "good.html"):
            self.assertTrue((out_dir / name).exists(), name)
        args[3] = str(FIX / "missing-id.md")
        out = subprocess.run(args, capture_output=True, text=True, timeout=180, cwd=HERE.parent)
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertIn("no evidence ID", out.stdout)


if __name__ == "__main__":
    unittest.main()
