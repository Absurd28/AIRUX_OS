"""Turning AIRA's text into a file: plain text, PDF, Word, Excel or CSV. Each function returns the bytes of the file."""
from __future__ import annotations

import csv
import io
import re
import subprocess
from pathlib import Path

KINDS = {".txt": "text", ".md": "text", ".pdf": "pdf", ".docx": "word", ".xlsx": "table", ".csv": "table"}


def blocks(text: str) -> list[tuple[str, str]]:
    """[(title | heading | item | para, text)]. Lines that belong together stay in one paragraph."""
    out: list[tuple[str, str]] = []
    fresh = True
    for line in text.replace("\r\n", "\n").split("\n"):
        line = line.strip()
        m = re.match(r"(#{1,6}|[-*•])\s+(.*)", line)
        if m:
            out.append(({"#": "title"}.get(m.group(1), "heading") if m.group(1)[0] == "#" else "item", m.group(2)))
            fresh = True
        elif not line:
            fresh = True
        elif fresh or not out:
            out.append(("para", line))
            fresh = False
        else:
            out[-1] = ("para", out[-1][1] + "\n" + line)
    return out


BIGGEST = 20 << 20


def read(p: Path) -> str:
    """The text in a PDF or Word file. RuntimeError, in words to say, if there is none."""
    if p.stat().st_size > BIGGEST:
        raise RuntimeError(f"{p.name} is too big for me to read")
    try:
        if p.suffix.lower() == ".docx":
            import docx
            marks = {"Title": "# ", "Heading 1": "## ", "List Bullet": "- "}
            text = "\n\n".join(marks.get(x.style.name, "") + x.text for x in docx.Document(str(p)).paragraphs if x.text.strip())
        else:
            text = "\n\n".join(_pages(p, 1, 30))
    except RuntimeError:
        raise
    except Exception as exc:                       # a damaged or locked file can fail in many ways
        raise RuntimeError(f"I can't read {p.name}; it may be damaged or locked with a password") from exc
    if not re.search(r"\w", text):
        raise RuntimeError(f"{p.name} has no text I can read, only pictures perhaps")
    return text


def _pages(p: Path, first: int, last: int) -> list[str]:
    """The text of each page, through poppler's pdftotext: the reader AIRUX already ships."""
    try:
        r = subprocess.run(["pdftotext", "-f", str(first), "-l", str(last), "-enc", "UTF-8", str(p), "-"], capture_output=True, timeout=120)
    except FileNotFoundError:
        raise RuntimeError("pdftotext is not installed (package poppler-utils)") from None
    if r.returncode:
        raise RuntimeError(f"I can't read {p.name}; it may be damaged or locked with a password")
    return r.stdout.decode("utf-8", "replace").split("\f")[:-1]


MOST_LETTERS = 60_000                 # what AIRA can sum up in one go: about 25 full pages


def parts(p: Path, first: int = 1, last: int = 0) -> tuple[list[tuple[int, str]], str, int]:
    """([(number, text)], what the numbers count, how many there are). A PDF has pages. A Word file has them only if Word noted where they
    break; else its paragraphs are counted, as the lines are in a text file. RuntimeError, in words to say, if it can't be read."""
    if p.stat().st_size > BIGGEST:
        raise RuntimeError(f"{p.name} is too big for me to read")
    kind = p.suffix.lower()
    try:
        if kind == ".pdf":
            pages = _pages(p, 1, 100_000)
            total, what, out, size = len(pages), "page", [], 0
            for n in range(first, min(last or total, total) + 1):
                # a PDF breaks its lines anywhere: a sentence is one line again, so that it is read, and checked, whole
                out.append((n, re.sub(r"(?<![.!?:;\s])[ \t]*\n[ \t]*(?=\S)", " ", pages[n - 1])))
                size += len(out[-1][1])
                if size > MOST_LETTERS:
                    break
            return _some(p, out), what, total
        if kind == ".docx":
            import docx
            from docx.oxml.ns import qn
            page, out, breaks = 1, [], 0
            for x in docx.Document(str(p)).element.body.iter(qn("w:p")):
                if t := "".join(y.text or "" for y in x.iter(qn("w:t"))).strip():
                    out.append((page, t))
                here = sum(1 for y in x.iter(qn("w:lastRenderedPageBreak"))) or sum(1 for y in x.iter(qn("w:br")) if y.get(qn("w:type")) == "page")
                page, breaks = page + here, breaks + here
            what = "page" if breaks else "paragraph"
        else:
            raw = p.read_bytes()
            if b"\0" in raw[:4000] and raw[:2] not in (b"\xff\xfe", b"\xfe\xff"):
                raise RuntimeError(f"{p.name} is not a text file")
            out, what, breaks = [(n, x) for n, x in enumerate(raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", "replace").splitlines(), 1) if x.strip()], "line", 0
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"I can't read {p.name}; it may be damaged or locked with a password") from exc
    if kind == ".docx" and breaks:
        out = [(n, "\n".join(t for m, t in out if m == n)) for n in dict.fromkeys(n for n, _ in out)]
    elif kind == ".docx":
        out = [(n, t) for n, (_, t) in enumerate(out, 1)]
    total, kept, size = out[-1][0] if out else 0, [], 0
    for n, t in out:
        if n >= first and n <= (last or total) and size <= MOST_LETTERS:
            kept.append((n, t))
            size += len(t)
    return _some(p, kept), what, total


def _some(p: Path, out: list[tuple[int, str]]) -> list[tuple[int, str]]:
    if not any(re.search(r"\w", t) for _, t in out):
        raise RuntimeError(f"{p.name} has no text I can read there, only pictures perhaps")
    return out


def text_file(text: str, kind: str = ".txt") -> bytes:
    if kind == ".txt":
        text = re.sub(r"^#{1,6}\s+", "", text, flags=re.M)
    return (text.strip() + "\n").encode("utf-8")


_FONTS = Path("/usr/share/fonts/truetype")
FONTS = (_FONTS / "noto/NotoSans-Regular.ttf", _FONTS / "dejavu/DejaVuSans.ttf")


def pdf(text: str) -> bytes:
    """Made here, with the fonts AIRUX ships."""
    import logging

    from fpdf import FPDF
    logging.getLogger("fontTools").setLevel(logging.ERROR)         # it reports every font table it leaves out
    regular = next((f for f in FONTS if f.is_file()), None)
    if regular is None:
        raise RuntimeError("I can't find a font for the PDF (package fonts-noto-core or fonts-dejavu)")
    doc = FPDF(format="A4")
    doc.set_margins(20, 22, 20)
    doc.set_auto_page_break(True, 22)
    doc.add_font("body", "", regular)
    doc.add_font("body", "B", bold if (bold := regular.with_name(regular.name.replace("-Regular", "").replace(".ttf", "-Bold.ttf"))).is_file() else regular)
    known = doc.fonts["body"].cmap
    if missing := {c for _, t in blocks(text) for c in t if ord(c) not in known and c != "\n"}:
        raise RuntimeError(f"my PDF letters don't have {' '.join(sorted(missing)[:5])}")
    doc.add_page()
    was = ""
    for kind, t in blocks(text):
        if was == "item" != kind:
            doc.ln(2)
        was = kind
        size, style, before, after = {"title": (18, "B", 0, 4), "heading": (13.5, "B", 3, 1.5), "item": (11.5, "", 0, 1), "para": (11.5, "", 0, 3)}[kind]
        doc.set_font("body", style, size)
        doc.ln(before)
        if kind == "item":
            doc.set_x(24)
            doc.cell(5, size * .53, "\u2022")
        doc.multi_cell(0, size * .53, t, align="L", new_x="LMARGIN", new_y="NEXT")
        doc.ln(after)
    return bytes(doc.output())


def word(text: str) -> bytes:
    import docx
    doc = docx.Document()
    for kind, t in blocks(text):
        if kind in ("title", "heading"):
            doc.add_heading(t, 0 if kind == "title" else 1)
        else:
            doc.add_paragraph(t, style="List Bullet" if kind == "item" else None)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def table(columns: list[str], rows: list[list[str]], kind: str) -> bytes:
    rows = [(r + [""] * len(columns))[:len(columns)] for r in rows]
    if kind == ".csv":
        f = io.StringIO()
        # a cell that starts like a formula would run in a spreadsheet, so it gets a quote in front
        csv.writer(f).writerows([["'" + c if c[:1] in "=+@" or re.match(r"-\D", c) else c for c in r] for r in [columns, *rows]])
        return f.getvalue().encode("utf-8-sig")
    import xlsxwriter
    out = io.BytesIO()
    book = xlsxwriter.Workbook(out, {"in_memory": True})
    sheet, bold = book.add_worksheet(), book.add_format({"bold": True, "bottom": 1})
    for c, name in enumerate(columns):
        sheet.write_string(0, c, name, bold)
        sheet.set_column(c, c, min(40, max([len(name), *(len(r[c]) for r in rows)]) + 3))
    for y, r in enumerate(rows, 1):
        for c, cell in enumerate(r):
            if re.fullmatch(r"-?(?:0|[1-9]\d{0,14})(?:\.\d+)?", cell.strip()):      # not phone numbers with a leading 0
                sheet.write_number(y, c, float(cell))
            else:
                sheet.write_string(y, c, cell)                                        # never a formula
    sheet.freeze_panes(1, 0)
    book.close()
    return out.getvalue()
