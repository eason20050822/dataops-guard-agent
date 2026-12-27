"""A shared directory for the local API and the static, data-only replay."""

from backend.agent.intent import SUPPORTED_METRICS
from backend.models import Metric
from backend.semantic_layer.catalog import all_metrics, retrieve


class PublishedMetric(Metric):
    bindable: bool


def metric_directory(query: str = "") -> list[PublishedMetric]:
    metrics = retrieve(query, k=12) if query.strip() else all_metrics()
    return [
        PublishedMetric(
            **m.model_dump(include=set(Metric.model_fields)),
            bindable=m.id in SUPPORTED_METRICS,
        )
        for m in metrics
    ]
