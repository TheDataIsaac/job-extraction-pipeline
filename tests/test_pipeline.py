"""Offline tests for api.py, analyze.py, batch.py, extract.py and ask.py."""

import asyncio
import csv
import importlib
import importlib.util
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import openai
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from job_extraction import analyze, ask, batch, cli, extract, prepare
from job_extraction.schema import Evidence, ExperienceLevel, JobExtraction, ProjectType


def _sample_extraction(**overrides) -> JobExtraction:
    data = {
        "project_type": ProjectType.DATA_ANALYSIS,
        "deliverables": ["clean CSV"],
        "tools": ["python"],
        "experience_level": ExperienceLevel.NOT_STATED,
        "timeline_days": None,
        "is_urgent": False,
        "is_ongoing": False,
        "stated_budget": None,
        "red_flags": [],
        "evidence": [],
    }
    data.update(overrides)
    return JobExtraction(**data)


def test_api_imports_without_openai_key_and_maps_upstream_errors_to_502(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)

    import job_extraction.api as api_module

    api_module = importlib.reload(api_module)
    api_module.get_extractor.cache_clear()

    client = TestClient(api_module.app)
    assert client.get("/openapi.json").status_code == 200

    # Happy path with a fake extractor.
    class OkExtractor:
        async def extract(self, title: str, description: str):
            return (
                _sample_extraction(
                    stated_budget="$200",
                    evidence=[Evidence(field="stated_budget", quote="Budget is $200")],
                ),
                42,
            )

    api_module.app.dependency_overrides[api_module.get_extractor] = lambda: OkExtractor()
    try:
        response = client.post(
            "/extract",
            json={
                "title": "Python script",
                "description": "Clean a CSV with Python. Budget is $200 total.",
            },
        )
        assert response.status_code == 200
        body = response.json()
        assert body["problems"] == []
        assert body["data"]["stated_budget"] == "$200"

        # Invalid payload is rejected by Pydantic (description too short).
        bad = client.post("/extract", json={"title": "Short", "description": "too short"})
        assert bad.status_code == 422

        # Upstream OpenAI errors map cleanly to HTTP 502 without leaking raw internals.
        class FailingExtractor:
            async def extract(self, title: str, description: str):
                raise openai.APIConnectionError(
                    message="secret-internal-detail", request=SimpleNamespace()
                )

        api_module.app.dependency_overrides[api_module.get_extractor] = lambda: FailingExtractor()
        failed = client.post(
            "/extract",
            json={
                "title": "Python script",
                "description": "Clean a CSV with Python. Budget is $200 total.",
            },
        )
        assert failed.status_code == 502
        assert "secret-internal-detail" not in failed.text

        # EmptyReply also maps to HTTP 502.
        class EmptyExtractor:
            async def extract(self, title: str, description: str):
                raise extract.EmptyReply

        api_module.app.dependency_overrides[api_module.get_extractor] = lambda: EmptyExtractor()
        empty = client.post(
            "/extract",
            json={
                "title": "Python script",
                "description": "Clean a CSV with Python. Budget is $200 total.",
            },
        )
        assert empty.status_code == 502

        # A Pydantic ValidationError from an out-of-schema model reply maps to HTTP 502.
        class InvalidModelReplyExtractor:
            async def extract(self, title: str, description: str):
                return _sample_extraction(timeline_days=-5), 10

        api_module.app.dependency_overrides[api_module.get_extractor] = lambda: (
            InvalidModelReplyExtractor()
        )
        invalid_reply = client.post(
            "/extract",
            json={
                "title": "Python script",
                "description": "Clean a CSV with Python. Budget is $200 total.",
            },
        )
        assert invalid_reply.status_code == 502
    finally:
        api_module.app.dependency_overrides.clear()


def test_analyze_excludes_failed_rows_deduplicates_ids_and_normalises_tools(tmp_path):
    postings_file = tmp_path / "postings.jsonl"
    extractions_file = tmp_path / "extractions.jsonl"
    out_dir = tmp_path / "reports"

    postings = [
        {"id": "p1", "title": "Clean sales", "description": "Use Python", "country": "US"},
        {"id": "p2", "title": "Build scraper", "description": "Scrape site", "country": "UK"},
    ]
    postings_file.write_text("\n".join(json.dumps(p) for p in postings) + "\n", encoding="utf-8")

    # p1 appears twice (older duplicate should be superseded); tools have case/space variants.
    # p2 has a problem so it must be excluded from market aggregates.
    rows = [
        {
            "id": "p1",
            "problems": [],
            "data": _sample_extraction(tools=["excel"]).model_dump(mode="json"),
        },
        {
            "id": "p1",
            "problems": [],
            "data": _sample_extraction(
                tools=["Python", " python ", "SQL"], stated_budget="$100"
            ).model_dump(mode="json"),
        },
        {
            "id": "p2",
            "problems": ["stated_budget numbers are not in its quote"],
            "data": _sample_extraction(
                project_type=ProjectType.WEB_SCRAPING,
                tools=["scrapy"],
                stated_budget="$999",
            ).model_dump(mode="json"),
        },
    ]
    extractions_file.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    loaded = analyze.load(postings_file, extractions_file)
    assert len(loaded) == 2

    analyze.run(postings_file, extractions_file, out_dir)
    summary = (out_dir / "summary.md").read_text(encoding="utf-8")
    assert "2 postings processed (1 verified" in summary
    assert "50.0% of postings passed" in summary
    assert "100.0% of verified postings" in summary
    # p2's failed web_scraping / scrapy must not enter the verified market tables.
    assert "web_scraping" not in summary
    assert "scrapy" not in summary
    # Old p1 duplicate's "excel" was superseded, and "Python" + " python " counts once.
    assert "excel" not in summary
    assert re.search(r"\|\s*python\s*\|\s*1\s*\|", summary)
    assert re.search(r"\|\s*sql\s*\|\s*1\s*\|", summary)
    assert (out_dir / "project_types.png").exists()
    assert (out_dir / "top_tools.png").exists()


def test_analyze_handles_empty_verified_rows_and_empty_charts(tmp_path):
    postings_file = tmp_path / "postings.jsonl"
    extractions_file = tmp_path / "extractions.jsonl"
    out_dir = tmp_path / "reports"

    postings_file.write_text(
        json.dumps({"id": "p1", "title": "Job", "description": "Desc", "country": "US"}) + "\n",
        encoding="utf-8",
    )
    extractions_file.write_text(
        json.dumps(
            {
                "id": "p1",
                "problems": ["quote for stated_budget is not in the posting"],
                "data": _sample_extraction(tools=[]).model_dump(mode="json"),
            }
        )
        + "\n",
        encoding="utf-8",
    )

    analyze.run(postings_file, extractions_file, out_dir)
    summary = (out_dir / "summary.md").read_text(encoding="utf-8")
    assert "1 postings processed (0 verified" in summary
    assert "_No data._" in summary
    assert not (out_dir / "project_types.png").exists()
    assert not (out_dir / "top_tools.png").exists()


def test_batch_submit_keeps_stale_rows_if_create_fails_and_collect_is_idempotent(
    monkeypatch, tmp_path
):
    postings_file = tmp_path / "postings.jsonl"
    out_file = tmp_path / "extractions.jsonl"
    batch_file = tmp_path / "batch.json"
    requests_file = tmp_path / "batch_requests.jsonl"

    postings = [
        {"id": "p1", "title": "Python task", "description": "Use Python to clean a CSV file."},
        {"id": "p2", "title": "SQL task", "description": "Write a SQL query over sales data."},
    ]
    postings_file.write_text("\n".join(json.dumps(p) for p in postings) + "\n", encoding="utf-8")
    # Save a stale record for p1 (different fingerprint).
    stale_row = {
        "id": "p1",
        "fingerprint": "old-fingerprint",
        "tokens": 10,
        "problems": [],
        "data": _sample_extraction().model_dump(mode="json"),
    }
    out_file.write_text(json.dumps(stale_row) + "\n", encoding="utf-8")

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(batch, "BATCH_FILE", batch_file)
    monkeypatch.setattr(batch, "REQUESTS_FILE", requests_file)

    # 1) If batches.create fails, out_file must remain untouched (drop_stale did not run).
    class FailingBatchClient:
        def __init__(self, api_key: str):
            self.files = SimpleNamespace(create=lambda **kw: SimpleNamespace(id="file-1"))
            self.batches = SimpleNamespace(create=self._fail)

        def _fail(self, **kw):
            raise RuntimeError("upload boom")

    monkeypatch.setattr(batch, "OpenAI", FailingBatchClient)
    with pytest.raises(RuntimeError, match="upload boom"):
        batch.submit(postings_file, out_file, limit=None)

    assert len(out_file.read_text(encoding="utf-8").splitlines()) == 1
    assert not out_file.with_suffix(".old.jsonl").exists()
    assert not batch_file.exists()

    # 2) Once batches.create succeeds, stale p1 moves to .old.jsonl and batch.json is saved.
    result_lines = []
    for pid, tool in [("p1", "python"), ("p2", "sql")]:
        parsed_json = _sample_extraction(tools=[tool]).model_dump_json()
        result_lines.append(
            json.dumps(
                {
                    "custom_id": pid,
                    "response": {
                        "body": {
                            "output": [
                                {
                                    "type": "message",
                                    "content": [{"type": "output_text", "text": parsed_json}],
                                }
                            ],
                            "usage": None,  # exercises missing/None usage guard
                        }
                    },
                }
            )
        )
    batch_output = "\n".join(result_lines)

    class OkBatchClient:
        def __init__(self, api_key: str):
            self.files = SimpleNamespace(
                create=lambda **kw: SimpleNamespace(id="file-2"),
                content=lambda file_id: SimpleNamespace(text=batch_output),
            )
            self.batches = SimpleNamespace(
                create=lambda **kw: SimpleNamespace(id="batch-1"),
                retrieve=lambda batch_id: SimpleNamespace(
                    id=batch_id,
                    status="completed",
                    request_counts=None,  # exercises request_counts is None guard
                    output_file_id="out-1",
                ),
            )

    monkeypatch.setattr(batch, "OpenAI", OkBatchClient)
    batch.submit(postings_file, out_file, limit=None)
    assert out_file.with_suffix(".old.jsonl").exists()
    assert batch_file.exists()

    # Simulate an interrupted previous collect that already wrote p1 to out_file.
    saved_meta = json.loads(batch_file.read_text(encoding="utf-8"))
    preexisting = extract.to_record(
        postings[0], saved_meta["fingerprints"]["p1"], _sample_extraction(tools=["python"]), 0
    )
    out_file.write_text(json.dumps(preexisting) + "\n", encoding="utf-8")

    # Running collect must skip p1 and append only p2, with zero duplicate IDs.
    batch.collect(postings_file, out_file)
    collected = [json.loads(line) for line in out_file.read_text(encoding="utf-8").splitlines()]
    assert [row["id"] for row in collected] == ["p1", "p2"]
    assert collected[1]["tokens"] == 0
    assert not batch_file.exists()


def test_batch_submit_saves_batch_id_before_drop_stale_and_collect_keeps_newer_fingerprint(
    monkeypatch, tmp_path
):
    postings_file = tmp_path / "postings.jsonl"
    out_file = tmp_path / "extractions.jsonl"
    batch_file = tmp_path / "batch.json"
    requests_file = tmp_path / "batch_requests.jsonl"

    posting = {"id": "p1", "title": "Python task", "description": "Use Python to clean a CSV file."}
    postings_file.write_text(json.dumps(posting) + "\n", encoding="utf-8")
    stale_row = {
        "id": "p1",
        "fingerprint": "old-fingerprint",
        "tokens": 10,
        "problems": [],
        "data": _sample_extraction(tools=["excel"]).model_dump(mode="json"),
    }
    out_file.write_text(json.dumps(stale_row) + "\n", encoding="utf-8")

    parsed_json = _sample_extraction(tools=["python"]).model_dump_json()
    batch_output = json.dumps(
        {
            "custom_id": "p1",
            "response": {
                "body": {
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": parsed_json}],
                        }
                    ],
                    "usage": {"total_tokens": 55},
                }
            },
        }
    )

    class PaidBatchClient:
        def __init__(self, api_key: str):
            self.files = SimpleNamespace(
                create=lambda **kw: SimpleNamespace(id="file-paid"),
                content=lambda file_id: SimpleNamespace(text=batch_output),
            )
            self.batches = SimpleNamespace(
                create=lambda **kw: SimpleNamespace(id="batch-paid"),
                retrieve=lambda batch_id: SimpleNamespace(
                    id=batch_id,
                    status="completed",
                    request_counts=SimpleNamespace(completed=1, failed=0),
                    output_file_id="out-paid",
                ),
            )

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(batch, "BATCH_FILE", batch_file)
    monkeypatch.setattr(batch, "REQUESTS_FILE", requests_file)
    monkeypatch.setattr(batch, "OpenAI", PaidBatchClient)

    # Simulate drop_stale failing (e.g. disk full) right after batches.create succeeds.
    real_drop_stale = batch.drop_stale

    def failing_drop_stale(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(batch, "drop_stale", failing_drop_stale)
    with pytest.raises(OSError, match="disk full"):
        batch.submit(postings_file, out_file, limit=None)

    # batch.json MUST already be on disk so the paid batch ID is not lost.
    assert batch_file.exists()
    saved_meta = json.loads(batch_file.read_text(encoding="utf-8"))
    assert saved_meta["batch_id"] == "batch-paid"

    # When collect runs later, even with the old stale row still in out_file, it retires the stale
    # row and saves the newly paid extraction instead of discarding it on ID match alone.
    monkeypatch.setattr(batch, "drop_stale", real_drop_stale)
    batch.collect(postings_file, out_file)

    rows = [json.loads(line) for line in out_file.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert rows[0]["id"] == "p1"
    assert rows[0]["fingerprint"] == saved_meta["fingerprints"]["p1"]
    assert rows[0]["data"]["tools"] == ["python"]
    assert rows[0]["tokens"] == 55
    assert out_file.with_suffix(".old.jsonl").exists()


def test_extractor_handles_none_usage():
    extractor = extract.Extractor(extract.Settings(openai_api_key="sk-test"))
    expected = _sample_extraction()

    async def fake_parse(**kwargs):
        return SimpleNamespace(output_parsed=expected, usage=None)

    extractor.client.responses.parse = fake_parse
    data, tokens = asyncio.run(extractor.extract("Title", "Need a Python script for sales data."))
    assert data == expected
    assert tokens == 0


def test_asker_validates_k_optional_extractions_and_index_alignment(tmp_path):
    postings_file = tmp_path / "postings.jsonl"
    embeddings_file = tmp_path / "embeddings.npy"
    postings = [
        {"id": "p1", "title": "Python job", "description": "Clean data with Python"},
        {"id": "p2", "title": "SQL job", "description": "Build SQL queries"},
    ]
    postings_file.write_text("\n".join(json.dumps(p) for p in postings) + "\n", encoding="utf-8")

    class FakeEmbedClient:
        def __init__(self):
            self.embeddings = SimpleNamespace(create=self._embed)

        def _embed(self, model: str, input):
            if isinstance(input, str):
                return SimpleNamespace(data=[SimpleNamespace(embedding=[0.0, 1.0])])
            return SimpleNamespace(
                data=[
                    SimpleNamespace(embedding=[1.0, 0.0]),
                    SimpleNamespace(embedding=[0.0, 1.0]),
                ]
            )

    client = FakeEmbedClient()
    assert ask.build_index(postings_file, embeddings_file=embeddings_file, client=client) == 2
    assert embeddings_file.with_suffix(".ids.json").exists()

    # Extractions file is optional (missing path does not crash).
    asker = ask.Asker(
        postings_file,
        extractions_file=tmp_path / "missing.jsonl",
        embeddings_file=embeddings_file,
        client=client,
        model="test-model",
    )
    assert asker.facts == {}
    assert [p["id"] for p in asker.retrieve("sql question", k=1)] == ["p2"]

    # k <= 0 raises ValueError instead of slicing the whole corpus.
    for bad_k in (0, -1):
        with pytest.raises(ValueError, match="at least 1"):
            asker.retrieve("sql question", k=bad_k)

    # Reordered postings with the same count are caught via .ids.json.
    reordered_file = tmp_path / "reordered.jsonl"
    reordered_file.write_text(
        "\n".join(json.dumps(p) for p in reversed(postings)) + "\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="posting IDs do not match"):
        ask.Asker(
            reordered_file,
            embeddings_file=embeddings_file,
            client=client,
            model="test-model",
        )

    # Mismatched row count is caught even without .ids.json.
    np.save(embeddings_file, np.array([[1.0, 0.0]], dtype=np.float32))
    embeddings_file.with_suffix(".ids.json").unlink()
    with pytest.raises(ValueError, match="does not match postings count"):
        ask.Asker(
            postings_file,
            embeddings_file=embeddings_file,
            client=client,
            model="test-model",
        )


def test_limit_zero_processes_no_postings_and_negative_limit_is_rejected(monkeypatch, tmp_path):
    postings_file = tmp_path / "postings.jsonl"
    out_file = tmp_path / "extractions.jsonl"
    batch_file = tmp_path / "batch.json"
    requests_file = tmp_path / "batch_requests.jsonl"

    postings = [
        {"id": f"p{i}", "title": f"Task {i}", "description": f"Do work {i} in Python."}
        for i in range(5)
    ]
    postings_file.write_text("\n".join(json.dumps(p) for p in postings) + "\n", encoding="utf-8")

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(batch, "BATCH_FILE", batch_file)
    monkeypatch.setattr(batch, "REQUESTS_FILE", requests_file)

    called: list[str] = []

    class ExplodingExtractor:
        def __init__(self, settings):
            self.model = settings.llm_model

        async def extract(self, title: str, description: str):
            called.append(title)
            raise AssertionError("extract() must not be called when limit=0")

    class ExplodingOpenAI:
        def __init__(self, api_key: str):
            raise AssertionError("OpenAI must not be called when limit=0")

    monkeypatch.setattr(extract, "Extractor", ExplodingExtractor)
    monkeypatch.setattr(batch, "OpenAI", ExplodingOpenAI)

    asyncio.run(extract.run_batch(postings_file, out_file, limit=0))
    assert called == []
    assert not out_file.exists()

    batch.submit(postings_file, out_file, limit=0)
    assert not batch_file.exists()
    assert not requests_file.exists()

    with pytest.raises(ValueError, match="at least 0"):
        asyncio.run(extract.run_batch(postings_file, out_file, limit=-1))
    with pytest.raises(ValueError, match="at least 0"):
        batch.submit(postings_file, out_file, limit=-1)

    monkeypatch.setattr(cli, "POSTINGS", postings_file)
    monkeypatch.setattr(cli, "EXTRACTIONS", out_file)
    runner = CliRunner()
    bad = runner.invoke(cli.app, ["extract", "--limit", "-1"])
    assert bad.exit_code == 2

    zero = runner.invoke(cli.app, ["extract", "--batch", "--limit", "0"])
    assert zero.exit_code == 0
    assert not batch_file.exists()


def test_prepare_keeps_blank_descriptions_and_deduplicates_non_empty_matches(tmp_path):
    raw_csv = tmp_path / "raw.csv"
    out_file = tmp_path / "postings.jsonl"
    rows = [
        {"projectId": "1", "job_title": "Python ETL", "job_description": ""},
        {"projectId": "2", "job_title": "SQL Dashboard", "job_description": "   "},
        {"projectId": "3", "job_title": "", "job_description": ""},
        {"projectId": "4", "job_title": "", "job_description": ""},
        {"projectId": "5", "job_title": "Excel cleanup", "job_description": "Clean my sheet."},
        {
            "projectId": "6",
            "job_title": "Excel cleanup -- 2",
            "job_description": "clean  my sheet.",
        },
        {"projectId": "7", "job_title": "Power BI report", "job_description": "Build a KPI board."},
    ]
    fieldnames = [
        "projectId",
        "job_title",
        "job_description",
        "client_country",
        "currency",
        "rate_type",
    ]
    with raw_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {**row, "client_country": "US", "currency": "USD", "rate_type": "fixed"}
            )

    rows_read, kept = prepare.prepare(raw_csv, out_file)
    saved = [json.loads(line) for line in out_file.read_text(encoding="utf-8").splitlines()]
    assert (rows_read, kept) == (7, 6)
    assert [row["id"] for row in saved] == ["1", "2", "3", "4", "5", "7"]


ZENROWS_DIR = Path(__file__).resolve().parents[1] / "zenrows-example"


def _load_zenrows_module(monkeypatch, name: str, fake_requests=None):
    monkeypatch.syspath_prepend(str(ZENROWS_DIR))
    for stale in ("fetch_pages", "find_postings", "try_crawl", "schema", "verify", "extract"):
        monkeypatch.delitem(sys.modules, stale, raising=False)
    if fake_requests is not None:
        monkeypatch.setitem(sys.modules, "requests", fake_requests)
    spec = importlib.util.spec_from_file_location(name, ZENROWS_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_zenrows_fetch_pages_posting_id_handles_country_tlds_and_queries(monkeypatch):
    fake_requests = SimpleNamespace(RequestException=Exception)
    fetch_pages = _load_zenrows_module(monkeypatch, "fetch_pages", fake_requests=fake_requests)

    # Multi-part country TLDs and fragments without queries.
    assert fetch_pages.posting_id("https://careers.monzo.co.uk/jobs/123#apply") == "monzo-123"
    assert fetch_pages.posting_id("https://jobs.canva.com.au/roles/ml-eng/") == "canva-ml-eng"
    assert fetch_pages.posting_id("https://acme.co.uk/") == "acme"

    # Query strings produce distinct, deterministic, query-character-free IDs.
    jid_1 = fetch_pages.posting_id("https://careers.monzo.co.uk/jobs?gh_jid=1")
    jid_2 = fetch_pages.posting_id("https://careers.monzo.co.uk/jobs?gh_jid=2")
    assert jid_1 != jid_2
    assert jid_1.startswith("monzo-jobs-")
    assert jid_2.startswith("monzo-jobs-")
    assert "?" not in jid_1 and "=" not in jid_1 and "&" not in jid_1

    # Reordered query params and fragments normalize to the same deterministic ID.
    ordered = fetch_pages.posting_id("https://careers.monzo.co.uk/jobs/123?a=1&b=2#top")
    reordered = fetch_pages.posting_id("https://careers.monzo.co.uk/jobs/123?b=2&a=1#bottom")
    assert ordered == reordered
    assert ordered != "monzo-123"

    # Existing evaluation URLs must keep the exact IDs stored in labels.csv.
    with (ZENROWS_DIR / "labels.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            assert fetch_pages.posting_id(row["url"]) == row["id"]


def test_zenrows_try_crawl_checks_http_status_and_bounds_polling(monkeypatch):
    class FakeHTTPError(RuntimeError):
        pass

    class FakeResponse:
        def __init__(self, payload: dict, status_code: int = 200):
            self._payload = payload
            self.status_code = status_code

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise FakeHTTPError(f"HTTP {self.status_code}")

        def json(self) -> dict:
            return self._payload

    fake_requests = SimpleNamespace(RequestException=Exception, post=None, get=None)
    try_crawl = _load_zenrows_module(monkeypatch, "try_crawl", fake_requests=fake_requests)
    monkeypatch.setenv("ZENROWS_API_KEY", "zr-test")
    monkeypatch.setattr(try_crawl.time, "sleep", lambda _: None)

    # 1) HTTP error on start raises instead of KeyError('status').
    fake_requests.post = lambda *a, **kw: FakeResponse({"error": "quota exceeded"}, status_code=402)
    with pytest.raises(FakeHTTPError, match="HTTP 402"):
        try_crawl.main()

    # 2) Crawl stuck in "running" terminates after MAX_POLLS with TimeoutError.
    polls = 0

    def fake_get(*a, **kw):
        nonlocal polls
        polls += 1
        return FakeResponse({"crawl_id": "c-1", "status": "running"})

    fake_requests.post = lambda *a, **kw: FakeResponse({"crawl_id": "c-1", "status": "running"})
    fake_requests.get = fake_get
    monkeypatch.setattr(try_crawl, "MAX_POLLS", 3)
    with pytest.raises(TimeoutError, match="did not finish after 3 polls"):
        try_crawl.main()
    assert polls == 3


def test_zenrows_extract_handles_none_usage_and_reraises_retry_errors(monkeypatch):
    z_extract = _load_zenrows_module(monkeypatch, "extract")
    z_schema = sys.modules["schema"]

    extractor = z_extract.Extractor(z_extract.Settings(openai_api_key="sk-test"))
    expected = z_schema.JobExtraction(
        seniority=z_schema.Seniority.NOT_STATED,
        tools=[],
        remote_scope=z_schema.RemoteScope.ANYWHERE,
        eligible_locations=[],
        required_timezone=None,
        stated_pay=None,
        evidence=[],
    )

    async def fake_parse_none_usage(**kwargs):
        return SimpleNamespace(output_parsed=expected, usage=None)

    extractor.client.responses.parse = fake_parse_none_usage
    data, tokens = asyncio.run(extractor.extract("Role", "Work from anywhere."))
    assert data == expected
    assert tokens == 0

    # Retries must reraise the underlying OpenAI error rather than tenacity.RetryError.
    assert z_extract.Extractor.extract.retry.reraise is True
    monkeypatch.setattr(z_extract.Extractor.extract.retry, "sleep", lambda _: asyncio.sleep(0))

    async def always_timeout(**kwargs):
        raise openai.APITimeoutError(request=SimpleNamespace())

    extractor.client.responses.parse = always_timeout
    with pytest.raises(openai.APITimeoutError):
        asyncio.run(extractor.extract("Role", "Work from anywhere."))
