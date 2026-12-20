"""The clinician pages (services/web/src/features/clinical) against this service: they call only the agreed API and
offer only the catalog metrics."""

import json
import re
from pathlib import Path

from .test_ui import API

PAGES = Path(__file__).parents[3] / "web" / "src" / "features" / "clinical"


def test_pages_only_call_the_agreed_api():
    client = (PAGES / "api.ts").read_text(encoding="utf-8")
    calls = re.findall(r"request<[^>]*>\(\s*'(chat|scheduler)',\s*[`']([^`'?]*)", client)

    assert calls
    unknown = [(api, path) for api, path in calls if not any(re.fullmatch(a, path) for a in API[api])]
    assert unknown == []


def test_the_metrics_the_pages_offer_are_the_catalog_metrics():
    from llm_worker.vitals.catalog import catalog

    listed = json.loads((PAGES / "metrics.json").read_text(encoding="utf-8"))

    assert listed == [{"metric": name, "label": m.label, "unit": m.unit} for name, m in catalog().metrics.items()]
