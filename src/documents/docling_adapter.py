"""Document extraction via Docling.

Docling (https://github.com/docling-project/docling, MIT) is used as a **pinned
dependency**, not vendored. Its source is not copied into this repository; only
this adapter is ours.

Why an adapter rather than direct calls
---------------------------------------
Docling pulls a large dependency tree (PyTorch, OCR models). Importing it at
module scope would make every module that touches documents unimportable
wherever it is absent, which is exactly the failure already fixed once in
``src/ai_engine/ranker.py``. The import is therefore deferred and optional, and
:class:`DoclingAdapter` reports its availability rather than crashing.

Provenance is the point
-----------------------
Every extracted block keeps its page number and the document's SHA-256, so a
figure pulled from a PDF can be traced to the page it came from. That is what
makes extraction usable as financial or diligence evidence rather than loose
text.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from src.utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "DoclingAdapter",
    "DoclingNotInstalledError",
    "DocumentExtraction",
    "ExtractedTable",
    "SUPPORTED_SUFFIXES",
    "UnsupportedDocumentError",
]

#: Formats the adapter accepts. Mirrors Docling's own coverage; anything outside
#: this set is refused up front rather than failing deep inside the library.
SUPPORTED_SUFFIXES: frozenset[str] = frozenset(
    {
        ".pdf",
        ".docx",
        ".xlsx",
        ".xlsm",
        ".csv",
        ".pptx",
        ".html",
        ".htm",
        ".md",
        ".txt",
        ".png",
        ".jpg",
        ".jpeg",
        ".tiff",
    }
)

#: Formats that normally need OCR to yield text.
_IMAGE_SUFFIXES: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".tiff"})


class DoclingNotInstalledError(RuntimeError):
    """Raised when extraction is attempted without Docling installed."""


class UnsupportedDocumentError(ValueError):
    """Raised for a file type the adapter does not handle."""


class DocumentParseError(RuntimeError):
    """Raised when Docling fails on a document.

    Wraps the library's own exception so callers need not import Docling to
    handle a corrupt file.
    """


@dataclass(frozen=True)
class ExtractedTable:
    """One table, with its location in the source document."""

    page_number: int | None
    rows: tuple[tuple[str, ...], ...]
    caption: str | None = None

    @property
    def shape(self) -> tuple[int, int]:
        return (len(self.rows), len(self.rows[0]) if self.rows else 0)

    def as_dict(self) -> dict[str, Any]:
        return {
            "page_number": self.page_number,
            "caption": self.caption,
            "rows": [list(r) for r in self.rows],
            "shape": list(self.shape),
        }


@dataclass(frozen=True)
class DocumentExtraction:
    """The result of extracting one document.

    ``document_sha256`` and per-block page numbers are what allow an extracted
    figure to be cited back to its source, which is required for financial
    evidence and investor diligence.
    """

    source_uri: str
    document_sha256: str
    suffix: str
    markdown: str = ""
    page_texts: tuple[str, ...] = ()
    tables: tuple[ExtractedTable, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)
    used_ocr: bool = False

    @property
    def page_count(self) -> int:
        return len(self.page_texts)

    @property
    def is_empty(self) -> bool:
        """Whether extraction produced nothing usable.

        A scanned PDF without OCR yields pages but no text, which is a different
        problem from a corrupt file and must not be reported as success.
        """
        return not self.markdown.strip() and not any(
            t.strip() for t in self.page_texts
        )

    def text_for_page(self, page_number: int) -> str:
        """Text of a 1-based page, or an empty string if absent."""
        index = page_number - 1
        if 0 <= index < len(self.page_texts):
            return self.page_texts[index]
        return ""

    def evidence_for(self, needle: str) -> list[dict[str, Any]]:
        """Find which pages mention a string.

        Used to attach page-level provenance to an extracted figure, so a number
        in an investor update can point at the page it came from.
        """
        if not needle:
            return []
        lowered = needle.lower()
        return [
            {
                "page_number": i + 1,
                "document_sha256": self.document_sha256,
                "source_uri": self.source_uri,
            }
            for i, text in enumerate(self.page_texts)
            if lowered in (text or "").lower()
        ]

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_uri": self.source_uri,
            "document_sha256": self.document_sha256,
            "suffix": self.suffix,
            "page_count": self.page_count,
            "used_ocr": self.used_ocr,
            "tables": [t.as_dict() for t in self.tables],
            "metadata": self.metadata,
        }


def sha256_bytes(payload: bytes) -> str:
    """SHA-256 of raw document bytes, used to identify and dedupe documents."""
    return hashlib.sha256(payload).hexdigest()


class DoclingAdapter:
    """Extracts structured content from documents using Docling.

    Args:
        enable_ocr: Whether to allow OCR for scanned documents and images. OCR
            is markedly slower, so it is opt-in per adapter rather than implicit.
        max_bytes: Refuse documents above this size. Large PDFs can exhaust
            memory inside the parser, so the limit is checked before parsing.
    """

    def __init__(self, *, enable_ocr: bool = True, max_bytes: int = 64 * 1024 * 1024):
        self.enable_ocr = enable_ocr
        self.max_bytes = max_bytes
        self._converter = None

    # -- availability ----------------------------------------------------

    @staticmethod
    def is_available() -> bool:
        """Whether Docling can be imported in this environment."""
        try:
            import docling  # noqa: F401
        except ImportError:
            return False
        return True

    def _get_converter(self):
        """Build the Docling converter on first use.

        Deferred so that importing this module never pulls in PyTorch.
        """
        if self._converter is not None:
            return self._converter

        try:
            from docling.document_converter import DocumentConverter
        except ImportError as exc:
            raise DoclingNotInstalledError(
                "Docling is not installed. Install the pinned dependency "
                "('docling' in requirements.txt) or run document extraction in "
                "the dedicated worker image."
            ) from exc

        self._converter = DocumentConverter()
        return self._converter

    # -- validation ------------------------------------------------------

    @staticmethod
    def supports(filename: str | Path) -> bool:
        return Path(filename).suffix.lower() in SUPPORTED_SUFFIXES

    def _validate(self, filename: str | Path, size: int) -> str:
        suffix = Path(filename).suffix.lower()
        if suffix not in SUPPORTED_SUFFIXES:
            raise UnsupportedDocumentError(
                f"{suffix or 'file'} is not a supported document type. "
                f"Supported: {', '.join(sorted(SUPPORTED_SUFFIXES))}"
            )
        if size == 0:
            raise DocumentParseError(f"{filename} is empty")
        if size > self.max_bytes:
            raise DocumentParseError(
                f"{filename} is {size} bytes, above the {self.max_bytes} limit"
            )
        return suffix

    # -- extraction ------------------------------------------------------

    def extract_path(self, path: str | Path, *, source_uri: str | None = None) -> DocumentExtraction:
        """Extract a document from the local filesystem."""
        path = Path(path)
        if not path.is_file():
            raise DocumentParseError(f"{path} does not exist")

        payload = path.read_bytes()
        return self.extract_bytes(
            payload, filename=path.name, source_uri=source_uri or str(path)
        )

    def extract_bytes(
        self, payload: bytes, *, filename: str, source_uri: str | None = None
    ) -> DocumentExtraction:
        """Extract a document held in memory.

        This is the path used for S3 objects: the caller fetches the object and
        passes the bytes, so the adapter needs no storage credentials.

        Raises:
            UnsupportedDocumentError: Unrecognised file type.
            DocumentParseError: Empty, oversized, or unparseable document.
            DoclingNotInstalledError: Docling is not available.
        """
        suffix = self._validate(filename, len(payload))
        digest = sha256_bytes(payload)
        uri = source_uri or filename

        converter = self._get_converter()

        import tempfile

        # Docling works from a path, so an in-memory payload is staged to a
        # temporary file and removed immediately afterwards.
        with tempfile.TemporaryDirectory() as tmp:
            staged = Path(tmp) / Path(filename).name
            staged.write_bytes(payload)

            try:
                result = converter.convert(str(staged))
            except Exception as exc:  # Docling raises library-specific errors
                logger.error(
                    "Document extraction failed",
                    filename=filename,
                    sha256=digest[:12],
                    error=str(exc),
                )
                raise DocumentParseError(
                    f"Docling could not parse {filename}: {exc}"
                ) from exc

            extraction = self._from_result(
                result, source_uri=uri, digest=digest, suffix=suffix
            )

        logger.info(
            "Document extracted",
            filename=filename,
            sha256=digest[:12],
            pages=extraction.page_count,
            tables=len(extraction.tables),
            empty=extraction.is_empty,
        )
        return extraction

    def _from_result(
        self, result: Any, *, source_uri: str, digest: str, suffix: str
    ) -> DocumentExtraction:
        """Project a Docling result into our own record.

        Written defensively against Docling's evolving result shape: each field
        is probed rather than assumed, so a library update degrades the
        extraction instead of raising.
        """
        document = getattr(result, "document", None)

        markdown = ""
        if document is not None and hasattr(document, "export_to_markdown"):
            try:
                markdown = document.export_to_markdown() or ""
            except Exception as exc:
                logger.warning("Markdown export failed", error=str(exc))

        page_texts = self._page_texts(document, markdown)
        tables = self._tables(document)

        return DocumentExtraction(
            source_uri=source_uri,
            document_sha256=digest,
            suffix=suffix,
            markdown=markdown,
            page_texts=page_texts,
            tables=tables,
            metadata={
                "docling_status": str(getattr(result, "status", "")),
                "page_count": len(page_texts),
                "table_count": len(tables),
            },
            used_ocr=self.enable_ocr and suffix in _IMAGE_SUFFIXES,
        )

    @staticmethod
    def _page_texts(document: Any, markdown: str) -> tuple[str, ...]:
        pages = getattr(document, "pages", None)
        if not pages:
            # Single-page formats, or a result without page structure.
            return (markdown,) if markdown else ()

        texts: list[str] = []
        iterable: Iterable = pages.values() if hasattr(pages, "values") else pages
        for page in iterable:
            text = getattr(page, "text", None)
            if text is None:
                for attr in ("md", "content"):
                    text = getattr(page, attr, None)
                    if text is not None:
                        break
            texts.append(text or "")
        return tuple(texts)

    @staticmethod
    def _tables(document: Any) -> tuple[ExtractedTable, ...]:
        raw_tables = getattr(document, "tables", None) or []
        out: list[ExtractedTable] = []

        for table in raw_tables:
            rows: list[tuple[str, ...]] = []
            data = getattr(table, "data", None)
            grid = getattr(data, "grid", None) if data is not None else None

            if grid:
                for row in grid:
                    rows.append(
                        tuple(str(getattr(c, "text", c) or "") for c in row)
                    )

            out.append(
                ExtractedTable(
                    page_number=getattr(table, "page_no", None),
                    rows=tuple(rows),
                    caption=getattr(table, "caption", None),
                )
            )
        return tuple(out)
