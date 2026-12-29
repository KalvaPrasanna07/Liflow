from threading import Lock
from typing import Optional

from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, ProcessCollector, generate_latest
from prometheus_client.core import Metric


REGISTRY = CollectorRegistry()

HTTP_REQUESTS = Counter(
    "liflow_http_requests_total",
    "Total HTTP requests handled by Liflow.",
    labelnames=("method", "endpoint", "status_code"),
    registry=REGISTRY,
)
HTTP_REQUEST_DURATION = Histogram(
    "liflow_http_request_duration_seconds",
    "HTTP request processing time in seconds.",
    labelnames=("method", "endpoint", "status_code"),
    registry=REGISTRY,
)
LLM_REQUESTS = Counter(
    "liflow_llm_requests_total",
    "Total requests sent to an LLM provider.",
    labelnames=("model", "status"),
    registry=REGISTRY,
)
LLM_TOKENS = Counter(
    "liflow_llm_tokens_total",
    "Provider-reported LLM token usage.",
    labelnames=("model", "status", "type"),
    registry=REGISTRY,
)
LLM_GENERATION_DURATION = Histogram(
    "liflow_llm_generation_duration_seconds",
    "LLM generation time in seconds.",
    labelnames=("model", "status"),
    registry=REGISTRY,
)
RAG_DURATION_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.075, 0.1, 0.25, 0.5, 0.75, 1, 2.5, 5, 7.5, 10)


class RagMetricsCollector:
    def __init__(self) -> None:
        self._lock = Lock()
        self._retrieval_count = 0
        self._duration_count = 0
        self._duration_sum = 0.0
        self._duration_buckets = [0] * len(RAG_DURATION_BUCKETS)
        self._latest_chunks: Optional[int] = None

    def record(self, duration_seconds: float, chunks_retrieved: int) -> None:
        with self._lock:
            self._retrieval_count += 1
            self._duration_count += 1
            self._duration_sum += duration_seconds
            for index, boundary in enumerate(RAG_DURATION_BUCKETS):
                if duration_seconds <= boundary:
                    self._duration_buckets[index] += 1
            self._latest_chunks = chunks_retrieved

    def collect(self):
        with self._lock:
            retrieval_count = self._retrieval_count
            duration_count = self._duration_count
            duration_sum = self._duration_sum
            duration_buckets = tuple(self._duration_buckets)
            latest_chunks = self._latest_chunks

        if retrieval_count == 0:
            return

        retrievals = Metric(
            "liflow_rag_retrievals_total",
            "Total completed RAG retrieval operations.",
            "counter",
        )
        retrievals.add_sample("liflow_rag_retrievals_total", {}, retrieval_count)
        yield retrievals

        duration = Metric(
            "liflow_rag_retrieval_duration_seconds",
            "RAG retrieval time in seconds.",
            "histogram",
        )
        for boundary, count in zip(RAG_DURATION_BUCKETS, duration_buckets):
            duration.add_sample(
                "liflow_rag_retrieval_duration_seconds_bucket",
                {"le": str(boundary)},
                count,
            )
        duration.add_sample(
            "liflow_rag_retrieval_duration_seconds_bucket",
            {"le": "+Inf"},
            duration_count,
        )
        duration.add_sample("liflow_rag_retrieval_duration_seconds_count", {}, duration_count)
        duration.add_sample("liflow_rag_retrieval_duration_seconds_sum", {}, duration_sum)
        yield duration

        chunks = Metric(
            "liflow_rag_chunks_retrieved",
            "Number of chunks returned by the most recent RAG retrieval.",
            "gauge",
        )
        chunks.add_sample("liflow_rag_chunks_retrieved", {}, latest_chunks)
        yield chunks

# Standard process metrics expose actual CPU time and resident memory on Render's Linux runtime.
ProcessCollector(registry=REGISTRY)
_RAG_METRICS = RagMetricsCollector()
REGISTRY.register(_RAG_METRICS)


def record_http_request(method: str, endpoint: str, status_code: int, duration_seconds: float) -> None:
    labels = (method, endpoint, str(status_code))
    HTTP_REQUESTS.labels(*labels).inc()
    HTTP_REQUEST_DURATION.labels(*labels).observe(duration_seconds)


def record_llm_result(
    model: str,
    status: str,
    duration_seconds: float,
    input_tokens: Optional[int] = None,
    output_tokens: Optional[int] = None,
) -> None:
    LLM_REQUESTS.labels(model=model, status=status).inc()
    LLM_GENERATION_DURATION.labels(model=model, status=status).observe(duration_seconds)
    if input_tokens is not None:
        LLM_TOKENS.labels(model=model, status=status, type="input").inc(input_tokens)
    if output_tokens is not None:
        LLM_TOKENS.labels(model=model, status=status, type="output").inc(output_tokens)


def record_rag_retrieval(duration_seconds: float, chunks_retrieved: int) -> None:
    if duration_seconds < 0:
        raise ValueError("Retrieval duration cannot be negative")
    if chunks_retrieved < 0:
        raise ValueError("Retrieved chunk count cannot be negative")
    _RAG_METRICS.record(duration_seconds, chunks_retrieved)


def render_metrics() -> tuple[bytes, str]:
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST
