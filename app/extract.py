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
from docx.oxml.ns import qn
from pypdf import PdfReader
from pypdf.errors import FileNotDecryptedError

# Far above any real runbook. 1,000,000 characters is about 1,250 chunks, more than a free
# Gemini key can embed in a day.
MAX_TEXT_CHARS = 1_000_000
MAX_READ_SECONDS = 60
MAX_READ_MEMORY = 512 * 1024**2  # normal files need under 150 MB
MAX_TABLE_COLUMNS = 1000  # Word itself allows 63
# Not document text: deleted and moved-away text, formatting, and the second copy Word keeps of a text box.
SKIPPED_XML = {
    qn("w:del"), qn("w:moveFrom"), qn("w:pPr"), qn("w:rPr"),
    "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback",
}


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


def _inside(element, tag: str) -> Iterator:
    """The rows of a table or the cells of a row, also when a content control wraps them."""
    for child in element:
        if child.tag == tag:
            yield child
        elif child.tag not in SKIPPED_XML:
            yield from _inside(child, tag)


def _blocks(element) -> Iterator[str]:
    """Text of the paragraphs and table rows inside an element, in reading order.

    This walks the XML itself, because python-docx's own lists silently leave out content controls,
    tracked insertions, tables inside tables and text boxes.
    """
    for child in element:
        if child.tag == qn("w:p"):
            yield from _paragraph(child)
        elif child.tag == qn("w:tbl"):
            yield from _table(child)
        elif child.tag not in SKIPPED_XML:
            yield from _blocks(child)  # a wrapper, such as a content control


def _paragraph(paragraph) -> Iterator[str]:
    parts: list[str] = []
    text_boxes = []

    def walk(element) -> None:
        for child in element:
            if child.tag == qn("w:t"):
                parts.append(child.text or "")
            elif child.tag in (qn("w:tab"), qn("w:ptab")):
                parts.append("\t")
            elif child.tag in (qn("w:br"), qn("w:cr")):
                parts.append("\n")
            elif child.tag == qn("w:noBreakHyphen"):
                parts.append("-")
            elif child.tag == qn("w:txbxContent"):
                text_boxes.append(child)
            elif child.tag not in SKIPPED_XML:
                walk(child)  # runs, links, fields, tracked insertions, drawings

    walk(paragraph)
    yield "".join(parts)
    for box in text_boxes:
        yield from _blocks(box)


def _table(table) -> Iterator[str]:
    above: dict[int, str] = {}  # by column, the text of the cell a vertically merged cell belongs to
    for row in _inside(table, qn("w:tr")):
        cells = list(_inside(row, qn("w:tc")))
        # A crafted file can claim billions of columns (Windows has no memory limit to catch that).
        if sum(cell.grid_span for cell in cells) > MAX_TABLE_COLUMNS:
            raise TooMuchText
        column, texts = row.grid_before, []
        for cell in cells:
            if cell.vMerge != "continue":
                above[column] = "\n".join(_blocks(cell)).strip()
            texts.append(above.get(column, ""))
            column += cell.grid_span
        if any(texts):
            yield " | ".join(texts)


DOCX_HEADER_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"
DOCX_FOOTER_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"
DOCX_NOTE_TYPES = (
    ("application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml", qn("w:footnote")),
    ("application/vnd.openxmlformats-officedocument.wordprocessingml.endnotes+xml", qn("w:endnote")),
    ("application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml", qn("w:comment")),
)
SKIPPED_NOTE_TYPES = {"separator", "continuationSeparator", "continuationNotice"}


def _docx_parts(document, content_type: str) -> list:
    parts = [part for part in document.part.package.parts if part.content_type == content_type]
    return sorted(parts, key=lambda part: str(part.partname))


def _part_root(part):
    from docx.oxml import parse_xml

    if hasattr(part, "element"):
        return part.element
    return parse_xml(part.blob)


def _unique_section_blocks(parts: list) -> Iterator[str]:
    """Yield non-empty text blocks from headers/footers, skipping duplicate linked copies."""
    seen: set[str] = set()
    for part in parts:
        text = "\n".join(piece for piece in limit_text(_blocks(_part_root(part))) if piece.strip())
        if text and text not in seen:
            seen.add(text)
            yield text


def _note_blocks(document) -> Iterator[str]:
    """Yield text from footnotes, endnotes and comments, skipping Word's separator stubs."""
    for content_type, entry_tag in DOCX_NOTE_TYPES:
        for part in _docx_parts(document, content_type):
            root = _part_root(part)
            for entry in root:
                if entry.tag != entry_tag:
                    continue
                if entry.get(qn("w:type")) in SKIPPED_NOTE_TYPES:
                    continue
                text = "\n".join(piece for piece in limit_text(_blocks(entry)) if piece.strip())
                if text:
                    yield text


def _docx_all_blocks(document) -> Iterator[str]:
    yield from _unique_section_blocks(_docx_parts(document, DOCX_HEADER_TYPE))
    yield from _blocks(document.element.body)
    yield from _unique_section_blocks(_docx_parts(document, DOCX_FOOTER_TYPE))
    yield from _note_blocks(document)


def read_docx(data: bytes) -> str:
    document = DocxDocument(BytesIO(data))
    return "\n".join(limit_text(_docx_all_blocks(document)))


def _limit_memory_windows() -> None:
    """Windows has no setrlimit; a job object is how it caps a process's memory."""
    import ctypes
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):  # JOBOBJECT_BASIC_LIMIT_INFORMATION
        _fields_ = [
            ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER), ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD),
        ]

    class ExtendedLimits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [
            ("BasicLimitInformation", BasicLimits), ("IoInfo", ctypes.c_ulonglong * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    limits = ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    limits.ProcessMemoryLimit = MAX_READ_MEMORY
    job = kernel32.CreateJobObjectW(None, None)  # stays open until this process ends
    if not (job
            and kernel32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            and kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess())):
        raise ctypes.WinError(ctypes.get_last_error())


def limit_memory() -> None:
    """Cap this process's memory, so a crafted file cannot use up the computer's."""
    try:
        if sys.platform == "win32":
            _limit_memory_windows()
        else:
            import resource

            resource.setrlimit(resource.RLIMIT_AS, (MAX_READ_MEMORY, MAX_READ_MEMORY))
    except (ImportError, ValueError, OSError) as error:  # still read the file; the time limit applies
        print(f"No memory limit: {error}", file=sys.stderr)


def main() -> None:
    limit_memory()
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
