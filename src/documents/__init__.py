"""Document intelligence: extraction with page-level provenance."""

from src.documents.docling_adapter import (
    SUPPORTED_SUFFIXES,
    DoclingAdapter,
    DoclingNotInstalledError,
    DocumentExtraction,
    DocumentParseError,
    ExtractedTable,
    UnsupportedDocumentError,
    sha256_bytes,
)

__all__ = [
    "SUPPORTED_SUFFIXES",
    "DoclingAdapter",
    "DoclingNotInstalledError",
    "DocumentExtraction",
    "DocumentParseError",
    "ExtractedTable",
    "UnsupportedDocumentError",
    "sha256_bytes",
]
