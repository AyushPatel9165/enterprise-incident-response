"""Read the text of a PDF or DOCX in a separate process with memory and time limits.

A small crafted file can unpack into gigabytes or keep a parser busy for hours. Here that only ends
this child process: the app stays up and says the file could not be read.

app.ingestion runs it as `python -m app.extract .pdf`: the file on stdin, a JSON result on stdout.
"""
import json
import sys
from collections.abc import Iterable, Iterator
from io import BytesIO

from docx import Document as DocxDocument
from docx.table import Table
from pypdf import PdfReader
from pypdf.errors import FileNotDecryptedError

# Far above any real runbook. 1,000,000 characters is about 1,250 chunks, more than a free
# Gemini key can embed in a day.
MAX_TEXT_CHARS = 1_000_000
MAX_READ_SECONDS = 60
MAX_READ_MEMORY = 512 * 1024**2  # normal files need under 150 MB. Linux only; Windows has just the time limit


class TooMuchText(Exception):
    pass


def limit_text(pieces: Iterable[str]) -> Iterator[str]:
    """Pass text through, stopping as soon as there is more than MAX_TEXT_CHARS."""
    length = 0
    for piece in pieces:
        length += len(piece)
        if length > MAX_TEXT_CHARS:
            raise TooMuchText
        yield piece


def read_pdf(data: bytes) -> str:
    # PDFs that only restrict printing or copying open without a password.
    pages = PdfReader(BytesIO(data)).pages
    return "\n\n".join(limit_text(page.extract_text() or "" for page in pages))


def _docx_lines(data: bytes) -> Iterator[str]:
    for block in DocxDocument(BytesIO(data)).iter_inner_content():
        if isinstance(block, Table):
            yield from (" | ".join(cell.text.strip() for cell in row.cells) for row in block.rows)
        else:
            yield block.text


def read_docx(data: bytes) -> str:
    return "\n".join(limit_text(_docx_lines(data)))


def main() -> None:
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MAX_READ_MEMORY, MAX_READ_MEMORY))
    except (ImportError, ValueError, OSError):
        pass
    read = read_pdf if sys.argv[1] == ".pdf" else read_docx
    try:
        result = {"text": read(sys.stdin.buffer.read())}
    except FileNotDecryptedError:
        result = {"error": "password"}
    except (TooMuchText, MemoryError):
        result = {"error": "too big"}
    except Exception as error:
        result = {"error": type(error).__name__}
    sys.stdout.write(json.dumps(result))


if __name__ == "__main__":
    main()
