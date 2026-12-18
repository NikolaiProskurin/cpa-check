"""Tracing with Future AGI traceAI.

Gemini calls are traced by traceAI's GoogleGenAIInstrumentor; tool and guardrail steps add their own
spans. With FI_API_KEY and FI_SECRET_KEY set, traces go to the Future AGI platform. Without them the
same spans are written to runs/trace.jsonl.
"""
import json
import os
from pathlib import Path

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from traceai_google_genai import GoogleGenAIInstrumentor


class JsonlExporter(SpanExporter):
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def export(self, spans):
        with self.path.open("a") as handle:
            for span in spans:
                handle.write(json.dumps({
                    "name": span.name,
                    "trace_id": format(span.context.trace_id, "032x"),
                    "span_id": format(span.context.span_id, "016x"),
                    "parent_id": format(span.parent.span_id, "016x") if span.parent else None,
                    "start_ns": span.start_time, "end_ns": span.end_time,
                    "attributes": {key: value for key, value in (span.attributes or {}).items()},
                    "status": span.status.status_code.name,
                }, default=str) + "\n")
        return SpanExportResult.SUCCESS


def setup_tracing(project_name, local_path="runs/trace.jsonl"):
    if os.getenv("FI_API_KEY") and os.getenv("FI_SECRET_KEY"):
        from fi_instrumentation import register
        from fi_instrumentation.fi_types import ProjectType
        provider = register(project_name=project_name, project_type=ProjectType.OBSERVE)
    else:
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(JsonlExporter(local_path)))
        trace.set_tracer_provider(provider)
    GoogleGenAIInstrumentor().instrument(tracer_provider=provider)
    return provider

