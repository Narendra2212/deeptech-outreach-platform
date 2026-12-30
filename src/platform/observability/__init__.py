"""Platform observability: low-cardinality Prometheus RED & resilience metrics."""

from src.platform.observability.metrics import (
    CIRCUIT_BREAKER_STATE,
    DISPATCH_RESULTS_TOTAL,
    HTTP_REQUEST_DURATION,
    HTTP_REQUESTS_TOTAL,
    install_observability,
)

__all__ = [
    "CIRCUIT_BREAKER_STATE",
    "DISPATCH_RESULTS_TOTAL",
    "HTTP_REQUEST_DURATION",
    "HTTP_REQUESTS_TOTAL",
    "install_observability",
]
