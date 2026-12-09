import io
import re
from dataclasses import dataclass

from pypdf import PdfReader
from pypdf.errors import PdfReadError

SUPPORTED = {
    ".pdf": "application/pdf",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
}


class UnsupportedDocument(Exception):
    pass


@dataclass
class Section:
    """A run of text with its page number (PDFs only)."""

    text: str
    page: int | None = None


def detect_type(filename: str, data: bytes) -> str:
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in SUPPORTED:
        raise UnsupportedDocument("Supported formats: PDF, Markdown (.md), plain text (.txt)")
    mime = SUPPORTED[ext]
    # Trust the content, not the extension.
    if mime == "application/pdf" and not data.startswith(b"%PDF-"):
        raise UnsupportedDocument("This file has a .pdf extension but isn't a PDF")
    if mime != "application/pdf" and b"\x00" in data[:4096]:
        raise UnsupportedDocument("This looks like a binary file, not text")
    return mime


def extract(mime: str, data: bytes) -> list[Section]:
    if mime == "application/pdf":
        return _extract_pdf(data)
    text = data.decode("utf-8", errors="replace")
    return [Section(text=text)]


def _extract_pdf(data: bytes) -> list[Section]:
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise UnsupportedDocument("Password-protected PDFs aren't supported")
        sections = []
        for i, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""
            # Re-join words hyphenated across line breaks.
            text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
            if text.strip():
                sections.append(Section(text=text, page=i))
    except PdfReadError as err:
        raise UnsupportedDocument(f"Couldn't read this PDF: {err}") from err
    if not sections:
        raise UnsupportedDocument("No text found. Scanned PDFs (images of text) aren't supported yet")
    return sections
