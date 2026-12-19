"""Tests for the Docling and Crawl4AI adapters.

Both wrap optional dependencies. These tests exercise the adapter logic —
validation, provenance, routing, rate limiting, deduplication — with stubs, and
skip the paths that genuinely need the library. Mocking the libraries' internals
would test the mocks.
"""

import asyncio
import time

import pytest

from src.crawler.adapters import (
    Crawl4AIAdapter,
    Crawl4AINotInstalledError,
    CrawlRouter,
    RateLimiter,
    normalize_url,
)
from src.crawler.adapters.crawl4ai_adapter import CrawlPolicyError, host_of
from src.documents import (
    SUPPORTED_SUFFIXES,
    DoclingAdapter,
    DocumentExtraction,
    DocumentParseError,
    ExtractedTable,
    UnsupportedDocumentError,
    sha256_bytes,
)

# --------------------------------------------------------------------------
# Docling: validation
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    ["a.pdf", "b.docx", "c.xlsx", "d.csv", "e.pptx", "f.html", "g.txt", "h.png"],
)
def test_supported_formats_cover_the_brief(name):
    assert DoclingAdapter.supports(name)


def test_unsupported_format_is_refused_up_front(tmp_path):
    """Refusing early beats failing deep inside the library."""
    adapter = DoclingAdapter()
    with pytest.raises(UnsupportedDocumentError, match="not a supported"):
        adapter.extract_bytes(b"data", filename="archive.zip")


def test_empty_document_is_rejected():
    adapter = DoclingAdapter()
    with pytest.raises(DocumentParseError, match="empty"):
        adapter.extract_bytes(b"", filename="empty.pdf")


def test_oversized_document_is_rejected_before_parsing():
    """Large PDFs can exhaust memory inside the parser."""
    adapter = DoclingAdapter(max_bytes=10)
    with pytest.raises(DocumentParseError, match="above the"):
        adapter.extract_bytes(b"x" * 11, filename="big.pdf")


def test_missing_file_is_reported_clearly(tmp_path):
    adapter = DoclingAdapter()
    with pytest.raises(DocumentParseError, match="does not exist"):
        adapter.extract_path(tmp_path / "nope.pdf")


def test_availability_is_reported_not_raised():
    """Importing the module must never require Docling."""
    assert isinstance(DoclingAdapter.is_available(), bool)


def test_sha256_is_stable_and_content_addressed():
    assert sha256_bytes(b"abc") == sha256_bytes(b"abc")
    assert sha256_bytes(b"abc") != sha256_bytes(b"abd")
    assert len(sha256_bytes(b"abc")) == 64


# --------------------------------------------------------------------------
# Docling: provenance
# --------------------------------------------------------------------------


def _extraction() -> DocumentExtraction:
    return DocumentExtraction(
        source_uri="s3://aerora-docs/audit/fy26.pdf",
        document_sha256="a" * 64,
        suffix=".pdf",
        markdown="# Audit\nPayroll 30000",
        page_texts=("Cover page", "Payroll 30000 for the month", "Appendix"),
        tables=(
            ExtractedTable(
                page_number=2,
                rows=(("Item", "Amount"), ("Payroll", "30000")),
                caption="Monthly costs",
            ),
        ),
    )


def test_page_text_is_one_based():
    extraction = _extraction()
    assert extraction.text_for_page(1) == "Cover page"
    assert "Payroll" in extraction.text_for_page(2)
    assert extraction.text_for_page(99) == ""


def test_evidence_locates_the_page_and_carries_the_digest():
    """This is what lets a figure in an investor update cite its source page."""
    evidence = _extraction().evidence_for("payroll 30000")

    assert len(evidence) == 1
    assert evidence[0]["page_number"] == 2
    assert evidence[0]["document_sha256"] == "a" * 64
    assert evidence[0]["source_uri"].startswith("s3://")


def test_evidence_search_is_case_insensitive_and_safe_when_absent():
    extraction = _extraction()
    assert extraction.evidence_for("PAYROLL 30000")
    assert extraction.evidence_for("not present") == []
    assert extraction.evidence_for("") == []


def test_table_structure_is_preserved():
    table = _extraction().tables[0]
    assert table.shape == (2, 2)
    assert table.rows[1] == ("Payroll", "30000")
    assert table.as_dict()["page_number"] == 2


def test_scanned_document_without_text_reads_as_empty():
    """A scanned PDF yielding no text is not a success."""
    extraction = DocumentExtraction(
        source_uri="scan.pdf",
        document_sha256="b" * 64,
        suffix=".pdf",
        markdown="",
        page_texts=("", ""),
    )

    assert extraction.is_empty is True
    assert extraction.page_count == 2


def test_extraction_serialises_for_storage():
    payload = _extraction().as_dict()
    assert payload["page_count"] == 3
    assert payload["document_sha256"] == "a" * 64
    assert len(payload["tables"]) == 1


# --------------------------------------------------------------------------
# Crawl4AI: URL handling
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("HTTPS://Example.COM/Path/", "https://example.com/Path"),
        ("https://example.com/a#frag", "https://example.com/a"),
        ("https://example.com", "https://example.com/"),
    ],
)
def test_url_normalisation(raw, expected):
    assert normalize_url(raw) == expected


def test_query_string_is_preserved():
    """On funding portals the query usually selects the opportunity."""
    a = normalize_url("https://grants.gov/view?id=1")
    b = normalize_url("https://grants.gov/view?id=2")
    assert a != b


def test_host_extraction():
    assert host_of("https://Sub.Example.com/x") == "sub.example.com"


# --------------------------------------------------------------------------
# Crawl4AI: routing policy
# --------------------------------------------------------------------------


def test_static_pages_route_to_scrapy():
    decision = Crawl4AIAdapter.should_use(
        "https://example.com", scrapy_text_length=5000
    )
    assert decision.engine == "scrapy"


def test_thin_scrapy_result_routes_to_crawl4ai():
    """A near-empty 200 is the clearest sign of client-side rendering."""
    decision = Crawl4AIAdapter.should_use(
        "https://example.com", scrapy_text_length=20
    )
    assert decision.engine == "crawl4ai"
    assert "20 characters" in decision.reason


@pytest.mark.parametrize(
    "markup",
    ['<div id="root"></div>', "<script>window.__NUXT__={}</script>", "<div data-reactroot>"],
)
def test_spa_markers_route_to_crawl4ai(markup):
    decision = Crawl4AIAdapter.should_use("https://example.com", html_sample=markup)
    assert decision.engine == "crawl4ai"


def test_every_decision_carries_a_reason():
    for kwargs in ({"scrapy_text_length": 5000}, {"scrapy_text_length": 10}):
        decision = Crawl4AIAdapter.should_use("https://example.com", **kwargs)
        assert decision.reason


def test_router_decides_once_per_url():
    """The brief forbids both crawlers running on the same page."""
    router = CrawlRouter()

    first = router.route("https://example.com/a", scrapy_text_length=10)
    # A contradictory second signal must not flip an existing decision.
    second = router.route("https://example.com/a", scrapy_text_length=9000)

    assert first.engine == second.engine == "crawl4ai"
    assert router.already_routed("https://example.com/a/")


def test_router_partitions_urls_without_duplicates():
    router = CrawlRouter()

    buckets = router.route_all(
        [
            "https://example.com/a",
            "https://example.com/a/",  # same URL after normalisation
            "https://example.com/b",
        ]
    )

    assert len(buckets["scrapy"]) + len(buckets["crawl4ai"]) == 2
    assert len(router.decisions) == 2


# --------------------------------------------------------------------------
# Crawl4AI: operational controls
# --------------------------------------------------------------------------


async def test_rate_limiter_spaces_requests_per_host():
    # Measured with time.monotonic(), the same clock the limiter sleeps
    # against. The event loop's clock is not guaranteed to be the same source,
    # which made this assertion flake under load.
    limiter = RateLimiter(min_interval_seconds=0.2)

    start = time.monotonic()
    await limiter.acquire("https://a.test/1")
    await limiter.acquire("https://a.test/2")
    elapsed = time.monotonic() - start

    # Allow a small scheduling tolerance; the point is that it waited, not the
    # precise duration.
    assert elapsed >= 0.18


async def test_rate_limiter_does_not_serialise_separate_hosts():
    """Crawling twenty hosts should not queue behind one."""
    limiter = RateLimiter(min_interval_seconds=0.3)

    start = time.monotonic()
    await limiter.acquire("https://a.test/1")
    await limiter.acquire("https://b.test/1")
    elapsed = time.monotonic() - start

    assert elapsed < 0.3


async def test_duplicate_fetch_is_refused_or_reports_missing_dependency():
    """Deduplication is checked before the dependency is needed."""
    adapter = Crawl4AIAdapter()
    adapter._seen.add(normalize_url("https://example.com/a"))

    with pytest.raises(CrawlPolicyError, match="already been fetched"):
        await adapter.fetch("https://example.com/a")


async def test_missing_dependency_raises_a_clear_error():
    if Crawl4AIAdapter.is_available():
        pytest.skip("crawl4ai is installed; the missing-dependency path is moot")

    with pytest.raises(Crawl4AINotInstalledError, match="crawl4ai-setup"):
        await Crawl4AIAdapter().fetch("https://example.com/unique")


def test_robots_compliance_is_on_by_default():
    assert Crawl4AIAdapter().respect_robots is True


def test_cloud_notice_is_suppressed():
    """The upstream banner pollutes production logs."""
    import os

    assert os.environ.get("CRAWL4AI_NO_CLOUD_NOTICE") == "1"


def test_retries_are_bounded_and_at_least_one():
    assert Crawl4AIAdapter(max_retries=0).max_retries == 1
    assert Crawl4AIAdapter(max_retries=5).max_retries == 5


def test_availability_is_reported_not_raised():
    assert isinstance(Crawl4AIAdapter.is_available(), bool)
