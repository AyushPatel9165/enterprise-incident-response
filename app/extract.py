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
MAX_READ_MEMORY = 512 * 1024**2  # normal files need under 150 MB
MAX_TABLE_COLUMNS = 1000  # Word itself allows 63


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
        if not isinstance(block, Table):
            yield block.text
            continue
        for row in block.rows:
            # row.cells repeats a merged cell for every column it spans, and a crafted file can
            # claim billions of columns (Windows has no memory limit to catch that).
            if sum(cell.grid_span for cell in row._tr.tc_lst) > MAX_TABLE_COLUMNS:
                raise TooMuchText
            yield " | ".join(cell.text.strip() for cell in row.cells)


def read_docx(data: bytes) -> str:
    return "\n".join(limit_text(_docx_lines(data)))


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
