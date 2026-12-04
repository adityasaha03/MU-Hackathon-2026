import hashlib
import json
from pathlib import Path

import pytest
from scripts import fetch_fixtures as fetch


def make_tree(payload: bytes) -> dict:
    reverse = {v: k for k, v in fetch.QUARANTINE.items()}
    return {
        "sha": fetch.TREE,
        "truncated": False,
        "tree": [
            {
                "type": "blob",
                "mode": "100644",
                "path": reverse.get(p, f"fixtures/{p}"),
                "size": len(payload),
                "sha": fetch.git_blob_sha(payload),
            }
            for p in sorted(fetch.required_paths())
        ],
    }


def test_verified_import(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = b'{"synthetic": true}\n'
    tree = make_tree(data)

    def fake_download(url: str, max_bytes: int) -> bytes:
        return json.dumps(tree).encode() if "/git/trees/" in url else data

    monkeypatch.setattr(fetch, "download", fake_download)
    out = tmp_path / "fixtures"
    assert fetch.import_fixtures(out) == 39
    assert (out / "advanced/scenario-Q.json").read_bytes() == data
    assert (out / "agentic/llm-faults.json").read_bytes() == data
    assert hashlib.sha256(data).hexdigest() in (out / "PROVENANCE.md").read_text()
    with pytest.raises(FileExistsError):
        fetch.import_fixtures(out)


def test_missing_required() -> None:
    tree = make_tree(b"{}")
    tree["tree"].pop()
    with pytest.raises(ValueError, match="Missing required"):
        fetch.inventory(tree)


def test_corruption_leaves_no_partial_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree = make_tree(b"{}")

    def fake_download(url: str, max_bytes: int) -> bytes:
        return json.dumps(tree).encode() if "/git/trees/" in url else b"[]"

    monkeypatch.setattr(fetch, "download", fake_download)
    out = tmp_path / "fixtures"
    with pytest.raises(ValueError, match="digest mismatch"):
        fetch.import_fixtures(out)
    assert not out.exists()


@pytest.mark.parametrize("value", ["../escape", "/absolute", "a/../b", "a\\b"])
def test_reject_paths(value: str) -> None:
    with pytest.raises(ValueError):
        fetch.safe_path(value)


@pytest.mark.asyncio
async def test_load_official_scenarios_a_d_i_and_ports() -> None:
    """Verify Scenario A (30,000 / 4,260 errors), D (32,400), I, and fixture port adapters."""
    from datetime import UTC, datetime

    from app.adapters.fixtures import (
        FixtureChangeEvent,
        FixtureLogQuery,
        FixtureMetricsQuery,
        FixtureTraceQuery,
        load_scenario_bundle,
    )

    root = Path(__file__).resolve().parents[2] / "fixtures"
    assert (root / "index.json").is_file()
    assert (root / "PROVENANCE.md").is_file()

    # Scenario A (corrected): 30,000 rows, 4,260 errors, Errata #3 http1MaxPendingRequests 1024->10
    bundle_a = load_scenario_bundle(root / "corrected/scenario-A.compact.json", "run-a")
    assert len(bundle_a.requests) == 30000
    assert sum(1 for r in bundle_a.requests if r.status_code >= 500) == 4260
    assert bundle_a.requests[0].observation_id == "run-a:REQ-00001"
    assert bundle_a.requests[0].timestamp.tzinfo == UTC
    assert any(
        "http1MaxPendingRequests" in str(c) for c in (bundle_a.metadata.get("corrections") or [])
    )

    # Scenario D (corrected): 32,400 attempt rows
    bundle_d = load_scenario_bundle(root / "corrected/scenario-D.compact.json", "run-d")
    assert len(bundle_d.requests) == 32400

    # Advanced Scenario I: 4-source change events + OTLP logs/traces
    bundle_i = load_scenario_bundle(root / "advanced/scenario-I.json", "run-i")
    assert len(bundle_i.revisions) >= 1

    # agentic/llm-faults.json parses as valid JSON
    faults_data = json.loads((root / "agentic/llm-faults.json").read_text(encoding="utf-8"))
    assert isinstance(faults_data, (dict, list))

    # Port adapters against Scenario A
    mq = FixtureMetricsQuery(bundle_a)
    lq = FixtureLogQuery(bundle_a)
    tq = FixtureTraceQuery(bundle_a)
    ce = FixtureChangeEvent(bundle_a)
    m_res = await mq.query("payments-api", bundle_a.window_start, bundle_a.window_end)
    l_res = await lq.query("payments-api", bundle_a.window_start, bundle_a.window_end)
    t_res = await tq.query("payments-api", bundle_a.window_start, bundle_a.window_end)
    c_res = await ce.list_changes()
    assert len(m_res.metrics) >= 1 and m_res.queries[0].backend == "fixture"
    assert len(l_res.logs) >= 1
    assert len(t_res.traces) >= 1
    assert len(c_res.revisions) >= 1
    assert datetime.now(UTC).tzinfo == UTC


def test_unknown_service_preserved_without_coercion(tmp_path: Path) -> None:
    """Unknown service ID in a fixture stays flagged in unknown_identifiers (REQ-011)."""
    from app.adapters.fixtures import load_scenario_bundle

    payload = {
        "scenario": "SYNTH-UNK",
        "window": {"start": "2026-12-03T02:00:00+06:00", "end": "2026-12-03T02:05:00+06:00"},
        "context": {"services": ["payments-api"], "edge_path": ["payments-api"]},
        "request_observations": {
            "columns": ["timestamp", "route", "service", "outcome"],
            "rows": [[0, "/v1/pay", "unregistered-mystery-svc", "error"]],
        },
    }
    p = tmp_path / "unk.json"
    p.write_text(json.dumps(payload), encoding="utf-8")
    bundle = load_scenario_bundle(p, "run-unk")
    assert bundle.requests[0].service == "unregistered-mystery-svc"
    assert "unregistered-mystery-svc" in bundle.unknown_identifiers
