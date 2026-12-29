"""Builds small, real PDFs for the tests, so no binary file is checked in."""

# The standard fonts every PDF reader has (no embedding needed), by the short name
# the page content uses.
_FONTS = {"F1": "Helvetica", "F2": "Helvetica-Bold", "F3": "Courier"}
BODY, BOLD, MONO = "F1", "F2", "F3"
_PAGE_HEIGHT = 792


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def pdf(pages: list[list[tuple]], rules: list[list[tuple]] | None = None) -> bytes:
    """A valid PDF. Each page is a list of (font, size, x, y_from_top, text) lines,
    placed exactly there, with no leading spaces written: indentation is position
    only, as in many real PDFs. `rules`, per page, are (x0, top, x1, bottom) lines
    to draw, for a table's borders."""
    rules = rules or [[] for _ in pages]
    font_ids = {name: 3 + 2 * len(pages) + i for i, name in enumerate(_FONTS)}
    font_refs = " ".join(f"/{name} {font_ids[name]} 0 R" for name in _FONTS)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [" + b" ".join(f"{3 + 2 * i} 0 R".encode() for i in range(len(pages)))
        + b"] /Count " + str(len(pages)).encode() + b" >>",
    ]
    for i, lines in enumerate(pages):
        ops = [
            f"BT /{font} {size} Tf 1 0 0 1 {x} {_PAGE_HEIGHT - y} Tm ({_escape(text)}) Tj ET"
            for font, size, x, y, text in lines
        ]
        ops += [f"{x0} {_PAGE_HEIGHT - top} m {x1} {_PAGE_HEIGHT - bottom} l S" for x0, top, x1, bottom in rules[i]]
        content = "\n".join(ops).encode()
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 {_PAGE_HEIGHT}] /Contents {4 + 2 * i} 0 R "
            f"/Resources << /Font << {font_refs} >> >> >>".encode()
        )
        objects.append(b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream")
    for base in _FONTS.values():
        objects.append(f"<< /Type /Font /Subtype /Type1 /BaseFont /{base} >>".encode())

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def text_pdf(pages: list[str]) -> bytes:
    """One line of 12 pt body text per page, below the top margin (an empty string
    gives a page with no text, like a scanned one)."""
    return pdf([[(BODY, 12, 72, 144, text)] if text else [] for text in pages])
