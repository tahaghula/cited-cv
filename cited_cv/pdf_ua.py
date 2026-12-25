"""Finish a Chrome-printed tagged PDF so it meets PDF/UA-1 (ISO 14289-1), without changing how it looks.

Chrome gives a good tag tree, but veraPDF finds five gaps that the HTML cannot close
(checked on Chrome 157: aria-hidden content is left untagged, never marked as an artifact; aria-label does
not reach the link annotation). This step closes them after printing:

  7.1-8    no XMP metadata stream     -> add one with pdfuaid:part=1, dc:title, dc:language, dates, producer
  7.1-5    Strong / Em not role-mapped -> RoleMap Strong/Em -> Span (any other non-standard type -> NonStruct)
  7.18.1-2 / 7.18.5-2 links without a description -> each link annotation gets /Contents ("Email ...", "Link to ...")
  7.2-20   list items hold content directly -> wrapped in an LBody (Chrome writes LI > text, PDF/UA wants
           LI > Lbl / LBody), ParentTree repointed
  7.1-3    content neither tagged nor an artifact (the white page fill, the CSS ::before bullets)
           -> wrapped in /Artifact BMC ... EMC in the page content stream
  also: /Lang, /MarkInfo /Marked, /ViewerPreferences /DisplayDocTitle are set when missing.

Only marked-content operators are added to the page content, at byte offsets of the original stream, so the pages
draw exactly as before (the tests compare rendered pixels and extracted text). Uses pypdf (BSD-3-Clause), pure Python.

API:  fix_pdf(src, dst=None, title=None, lang=None) -> report dict   (dst None = rewrite src in place)
"""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

# ---- content-stream tokenizer --------------------------------------------------------------------------------------
_WS = b" \t\r\n\f\x00"
_DELIM = b"()<>[]{}/%"
_NUMBER = re.compile(rb"^[+-]?(\d+\.?\d*|\.\d+)$")
_KEYWORDS = {b"true", b"false", b"null"}


def _skip_string(data: bytes, i: int) -> int:
    """data[i] == '('; return the index after the matching ')' (nested parens, backslash escapes)."""
    depth = 0
    while i < len(data):
        c = data[i]
        if c == 0x5C:  # backslash
            i += 2
            continue
        if c == 0x28:
            depth += 1
        elif c == 0x29:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return i


def tokenize(data: bytes):
    """Yield (operator, start, end) for each operation in a content stream: start is the offset of its first operand
    (or of the operator when it has none), end the offset just after the operator. An inline image BI ... ID ... EI
    comes out as one operation named "BI"."""
    i, n, start = 0, len(data), None
    while i < n:
        c = data[i]
        if c in _WS:
            i += 1
            continue
        if c == 0x25:  # % comment
            while i < n and data[i] not in b"\r\n":
                i += 1
            continue
        tok_start = i
        if c == 0x28:
            i = _skip_string(data, i)
        elif c == 0x3C:  # < hex string or << dict
            if data[i + 1: i + 2] == b"<":
                i += 2
            else:
                i = data.find(b">", i) + 1 or n
        elif c == 0x3E:  # >>
            i += 2 if data[i + 1: i + 2] == b">" else 1
        elif c in b"[]{})":  # a stray ")" only appears in a broken stream: skip it
            i += 1
            if c == 0x29:
                continue
        elif c == 0x2F:  # /Name
            i += 1
            while i < n and data[i] not in _WS and data[i] not in _DELIM:
                i += 1
        else:
            while i < n and data[i] not in _WS and data[i] not in _DELIM:
                i += 1
            word = data[tok_start:i]
            if not _NUMBER.match(word) and word not in _KEYWORDS:
                op_start = tok_start if start is None else start
                if word == b"BI":
                    # skip to the image data after ID, then to an EI that stands alone
                    m = re.search(rb"[\s]ID[\s]", data[i:])
                    j = i + (m.end() if m else 0)
                    m = re.search(rb"[\s]EI(?=[\s]|$)", data[j:])
                    i = j + m.end() if m else n
                yield word.decode("latin-1"), op_start, i
                start = None
                continue
        if start is None:
            start = tok_start
    return


_PATH_START = {"m", "re"}
_PATH_BUILD = {"m", "l", "c", "v", "y", "h", "re", "W", "W*"}
_PATH_PAINT = {"f", "F", "f*", "S", "s", "B", "B*", "b", "b*"}
_TEXT_SHOW = {"Tj", "TJ", "'", '"'}
_SINGLE = {"Do", "sh", "BI"}


def artifact_unmarked(data: bytes) -> tuple[bytes, int]:
    """Wrap every painting operation that sits outside all marked content in /Artifact BMC ... EMC.
    A whole text object (BT ... ET) is wrapped when nothing in it is marked; inside a partly marked text object only
    the unmarked show operators are wrapped. A path is wrapped from its first construction operator to its painting
    operator; a clip-only path (ending in n) paints nothing and is left alone. Returns (new data, sequences added)."""
    ops = list(tokenize(data))
    spans: list[tuple[int, int]] = []
    depth, k = 0, 0
    while k < len(ops):
        op, s, e = ops[k]
        if op in ("BDC", "BMC"):
            depth += 1
        elif op == "EMC":
            depth = max(0, depth - 1)
        elif depth == 0 and op == "BT":
            j = k + 1
            while j < len(ops) and ops[j][0] != "ET":
                j += 1
            inner = ops[k + 1: j]
            if not any(o in ("BDC", "BMC") for o, _, _ in inner):
                if any(o in _TEXT_SHOW for o, _, _ in inner):
                    spans.append((s, ops[j][2] if j < len(ops) else len(data)))
            else:
                d = 0
                for o, s2, e2 in inner:
                    if o in ("BDC", "BMC"):
                        d += 1
                    elif o == "EMC":
                        d = max(0, d - 1)
                    elif d == 0 and o in _TEXT_SHOW:
                        spans.append((s2, e2))
            k = j
        elif depth == 0 and op in _PATH_START:
            j = k
            while j + 1 < len(ops) and ops[j + 1][0] in _PATH_BUILD:
                j += 1
            if j + 1 < len(ops) and ops[j + 1][0] in _PATH_PAINT:
                spans.append((s, ops[j + 1][2]))
                j += 1
            k = j
        elif depth == 0 and op in _SINGLE:
            spans.append((s, e))
        k += 1
    if not spans:
        return data, 0
    out, last = [], 0
    for s, e in spans:
        out += [data[last:s], b"\n/Artifact BMC\n", data[s:e], b"\nEMC\n"]
        last = e
    out.append(data[last:])
    return b"".join(out), len(spans)


# ---- XMP --------------------------------------------------------------------------------------------------------------
def pdf_date_to_xmp(value) -> str | None:
    """'D:20261115171339+00'00'' -> '2026-11-15T17:13:39+00:00'."""
    if not value:
        return None
    m = re.match(r"D:(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})(Z|[+-]\d{2}'?\d{2}'?)?", str(value))
    if not m:
        return None
    y, mo, d, h, mi, s, tz = m.groups()
    tz = tz or ""
    if tz and tz != "Z":
        tz = f"{tz[:3]}:{tz.replace(chr(39), '')[3:5]}"
    return f"{y}-{mo}-{d}T{h}:{mi}:{s}{tz}"


def build_xmp(title: str, lang: str | None, producer: str | None = None, creator: str | None = None,
              created=None, modified=None) -> bytes:
    rows = ["<dc:format>application/pdf</dc:format>",
            f'<dc:title><rdf:Alt><rdf:li xml:lang="x-default">{escape(title)}</rdf:li></rdf:Alt></dc:title>']
    if lang:
        rows.append(f"<dc:language><rdf:Bag><rdf:li>{escape(lang)}</rdf:li></rdf:Bag></dc:language>")
    if producer:
        rows.append(f"<pdf:Producer>{escape(producer)}</pdf:Producer>")
    if creator:
        rows.append(f"<xmp:CreatorTool>{escape(creator)}</xmp:CreatorTool>")
    for tag, value in (("CreateDate", created), ("ModifyDate", modified)):
        if pdf_date_to_xmp(value):
            rows.append(f"<xmp:{tag}>{pdf_date_to_xmp(value)}</xmp:{tag}>")
    rows.append("<pdfuaid:part>1</pdfuaid:part>")
    body = "\n    ".join(rows)
    return (
        '<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
        ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        '  <rdf:Description rdf:about=""\n'
        '    xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:pdf="http://ns.adobe.com/pdf/1.3/"\n'
        '    xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:pdfuaid="http://www.aiim.org/pdfua/ns/id/">\n'
        f"    {body}\n"
        "  </rdf:Description>\n </rdf:RDF>\n</x:xmpmeta>\n"
        '<?xpacket end="w"?>'
    ).encode("utf-8")


# ---- structure types and links ---------------------------------------------------------------------------------------
STANDARD_TYPES = set(
    "Document Part Art Sect Div BlockQuote Caption TOC TOCI Index NonStruct Private P H H1 H2 H3 H4 H5 H6 L LI Lbl "
    "LBody Table TR TH TD THead TBody TFoot Span Quote Note Reference BibEntry Code Link Annot Ruby RB RT RP Warichu "
    "WT WP Figure Formula Form".split())
# PDF 2.0 / HTML types Chrome may write, mapped to the nearest PDF 1.7 type; anything else unknown -> NonStruct.
ROLE_DEFAULTS = {"Strong": "Span", "Em": "Span", "Sub": "Span", "Mark": "Span", "Title": "P", "FENote": "Note",
                 "Aside": "Div", "DocumentFragment": "Div"}


def link_description(uri: str) -> str:
    u = str(uri).strip()
    for prefix, label in (("mailto:", "Email"), ("tel:", "Phone")):
        if u.lower().startswith(prefix):
            return f"{label} {u[len(prefix):].split('?')[0]}"
    return "Link to " + re.sub(r"^https?://", "", u).rstrip("/")


def _is_elem(o) -> bool:
    from pypdf.generic import DictionaryObject
    return isinstance(o, DictionaryObject) and "/S" in o and o.get("/Type") not in ("/MCR", "/OBJR")


def struct_elements(tree):
    """Yield (indirect reference, element dict) for every structure element under the tree root, in tree order."""
    seen = set()

    def kids(node):
        k = node.get("/K")
        return [] if k is None else (list(k) if isinstance(k, list) else [k])

    stack = list(reversed(kids(tree.get_object())))
    while stack:
        ref = stack.pop()
        if not hasattr(ref, "idnum"):
            continue  # direct objects: MCIDs, MCR/OBJR dicts
        if ref.idnum in seen:
            continue
        seen.add(ref.idnum)
        node = ref.get_object()
        if not _is_elem(node):
            continue
        yield ref, node
        stack.extend(reversed(kids(node)))


def _number_tree_pairs(node):
    """(key, value) pairs of a number tree (the ParentTree), with the arrays that hold them."""
    node = node.get_object()
    nums = node.get("/Nums")
    if nums is not None:
        for i in range(0, len(nums) - 1, 2):
            yield nums, i + 1, int(nums[i])
    for kid in node.get("/Kids") or []:
        yield from _number_tree_pairs(kid)


def parent_tree_values(tree) -> dict:
    """ParentTree as {key: value}: a page's array of elements by MCID, or an annotation's element."""
    pt = tree.get_object().get("/ParentTree")
    if pt is None:
        return {}
    out = {}
    for arr, i, key in _number_tree_pairs(pt):
        value = arr[i].get_object()
        out[key] = value if isinstance(value, list) else arr[i]
    return out


def _standard(t: str, role_map) -> str:
    for _ in range(10):
        if t in STANDARD_TYPES or role_map is None or f"/{t}" not in role_map:
            return t
        t = str(role_map[f"/{t}"])[1:]
    return t


def _wrap_list_bodies(writer, tree, role_map) -> int:
    """Chrome puts a list item's content straight under LI; PDF/UA-1 allows only Lbl and LBody there (7.2-20).
    Move everything except Lbl into a new LBody and repoint the ParentTree at it. Returns how many items changed."""
    from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, NameObject

    moved: dict[int, object] = {}
    count = 0
    for ref, li in list(struct_elements(tree)):
        if _standard(str(li["/S"])[1:], role_map) != "LI":
            continue
        k = li.get("/K")
        kids = [] if k is None else (list(k) if isinstance(k, list) else [k])

        def part(x):
            o = x.get_object() if hasattr(x, "get_object") else x
            return _standard(str(o["/S"])[1:], role_map) if _is_elem(o) else None

        if not kids or all(part(x) in ("Lbl", "LBody") for x in kids):
            continue
        labels = [x for x in kids if part(x) == "Lbl"]
        rest = [x for x in kids if part(x) != "Lbl"]
        body = DictionaryObject({NameObject("/Type"): NameObject("/StructElem"), NameObject("/S"): NameObject("/LBody"),
                                 NameObject("/P"): ref, NameObject("/K"): ArrayObject(rest)})
        if "/Pg" in li:
            body[NameObject("/Pg")] = li["/Pg"]
        body_ref = writer._add_object(body)
        for x in rest:
            o = x.get_object() if hasattr(x, "get_object") else x
            if _is_elem(o):
                o[NameObject("/P")] = body_ref
            else:
                moved[ref.idnum] = body_ref  # an MCID or annotation now belongs to the LBody
        li[NameObject("/K")] = ArrayObject(labels + [body_ref])
        count += 1
    pt = tree.get("/ParentTree")
    if moved and pt is not None:
        for arr, i, _ in _number_tree_pairs(pt):
            v = arr[i]
            if isinstance(v, IndirectObject) and v.idnum in moved:
                arr[i] = moved[v.idnum]
            else:
                vals = v.get_object()
                if isinstance(vals, list):
                    for j, e in enumerate(vals):
                        if isinstance(e, IndirectObject) and e.idnum in moved:
                            vals[j] = moved[e.idnum]
    return count


# ---- the fix -------------------------------------------------------------------------------------------------------------
def fix_pdf(src, dst=None, title: str | None = None, lang: str | None = None) -> dict:
    """Make a Chrome-printed tagged PDF PDF/UA-1 ready. Writes dst (or replaces src). Returns what was changed."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import (BooleanObject, DecodedStreamObject, DictionaryObject, NameObject, TextStringObject)

    src = Path(src)
    dst = Path(dst) if dst else src
    reader = PdfReader(str(src))
    root_in = reader.trailer["/Root"]
    if "/StructTreeRoot" not in root_in:
        raise ValueError(f"{src.name} has no tag tree; print it with tagged: true first")
    info = dict(reader.metadata or {})
    writer = PdfWriter(clone_from=reader)
    root = writer._root_object
    report = {"artifacts": 0, "links": 0, "role_map": {}, "list_bodies": 0, "title": None, "lang": None}

    # page content: mark untagged drawing as artifacts
    for page in writer.pages:
        data = page._get_contents_as_bytes() or b""
        new, n = artifact_unmarked(data)
        if n:
            stream = DecodedStreamObject()
            stream.set_data(new)
            page.replace_contents(stream.flate_encode())
            report["artifacts"] += n
        for annot in page.get("/Annots") or []:
            a = annot.get_object()
            if a.get("/Subtype") == "/Link" and not str(a.get("/Contents") or "").strip():
                uri = (a.get("/A") or {}).get("/URI")
                a[NameObject("/Contents")] = TextStringObject(link_description(uri) if uri else "Link")
                report["links"] += 1
        if page.get("/Annots") and page.get("/Tabs") != "/S":
            page[NameObject("/Tabs")] = NameObject("/S")

    # role map for non-standard structure types
    tree = root["/StructTreeRoot"].get_object()
    role_map = tree.get("/RoleMap")
    role_map = role_map.get_object() if role_map is not None else DictionaryObject()
    types = {str(e["/S"])[1:] for _, e in struct_elements(tree)}
    for t in sorted(types - STANDARD_TYPES):
        if f"/{t}" not in role_map:
            role_map[NameObject(f"/{t}")] = NameObject("/" + ROLE_DEFAULTS.get(t, "NonStruct"))
            report["role_map"][t] = ROLE_DEFAULTS.get(t, "NonStruct")
    if role_map:
        tree[NameObject("/RoleMap")] = role_map
    report["list_bodies"] = _wrap_list_bodies(writer, tree, role_map)

    # catalog: language, marked, show the title
    lang = lang or (str(root["/Lang"]) if "/Lang" in root else None) or "en"
    root[NameObject("/Lang")] = TextStringObject(lang)
    root[NameObject("/MarkInfo")] = DictionaryObject({NameObject("/Marked"): BooleanObject(True)})
    prefs = root.get("/ViewerPreferences")
    prefs = prefs.get_object() if prefs is not None else DictionaryObject()
    prefs[NameObject("/DisplayDocTitle")] = BooleanObject(True)
    root[NameObject("/ViewerPreferences")] = prefs

    # document info (kept as Chrome wrote it, title set) and a matching XMP stream with the PDF/UA identifier
    title = title or str(info.get("/Title") or "").strip() or src.stem
    info["/Title"] = title
    writer.metadata = None
    writer.add_metadata({k: v for k, v in info.items() if v is not None})
    xmp = DecodedStreamObject()
    xmp.set_data(build_xmp(title, lang, info.get("/Producer"), info.get("/Creator"),
                           info.get("/CreationDate"), info.get("/ModDate")))
    xmp.update({NameObject("/Type"): NameObject("/Metadata"), NameObject("/Subtype"): NameObject("/XML")})
    root[NameObject("/Metadata")] = writer._add_object(xmp)
    report.update(title=title, lang=lang)

    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(suffix=".pdf", dir=str(dst.parent))
    os.close(fd)
    try:
        with open(tmp, "wb") as f:
            writer.write(f)
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return report
