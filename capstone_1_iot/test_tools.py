"""Capstone 1 (IoT Fleet): C-S-F-V unit tests for 7 tools, hardening, and AAR speedup."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from capstone_1_iot.agent import run_agent
from capstone_1_iot.tools import (
    TOOL_REGISTRY,
    audit_quarantine_reasons,
    calculate_thermal_derating,
    classify_fleet_severity,
    list_dir,
    read_telemetry,
    write_report,
)


def test_tool_registry_has_seven_tools():
    expected = {
        "list_dir",
        "read_telemetry",
        "query_specs",
        "write_report",
        "calculate_thermal_derating",
        "classify_fleet_severity",
        "audit_quarantine_reasons",
    }
    assert len(TOOL_REGISTRY) == 7
    assert set(TOOL_REGISTRY.keys()) == expected


def test_thermal_derating_math_and_invalid_guards(tmp_path: Path):
    nom = calculate_thermal_derating(tmp_path, 20.0)
    assert nom["ok"] is True and nom["derating_factor"] == 1.0 and nom["derated_current_a"] == 30.0
    assert nom["status"] == "NOMINAL_NO_DERATING"

    safe = calculate_thermal_derating(tmp_path, 75.0)
    assert safe["ok"] is True and safe["status"] == "DERATED_SAFE"

    fault = calculate_thermal_derating(tmp_path, 95.0)
    assert fault["ok"] is True and fault["derating_factor"] == 0.44 and fault["derated_current_a"] == 13.2
    assert fault["status"] == "DERATED_FAULT"

    shut = calculate_thermal_derating(tmp_path, 160.0)
    assert shut["ok"] is True and shut["derating_factor"] == 0.0 and shut["status"] == "THERMAL_SHUTDOWN"

    for bad in (True, "NaN", float("inf"), -60.0):
        res = calculate_thermal_derating(tmp_path, bad)  # type: ignore[arg-type]
        assert res["ok"] is False and res["error"] == "ValueError"


def test_fleet_severity_and_quarantine_on_16_nodes(tmp_path: Path):
    shutil.copytree(Path(__file__).resolve().parent / "data", tmp_path / "data")

    sev = classify_fleet_severity(tmp_path)
    assert sev["ok"] is True
    assert sev["valid_count"] == 12
    assert sev["quarantined_count"] == 4
    assert sev["counts"] == {"CRITICAL": 4, "FAULT": 3, "WARNING": 2, "HEALTHY": 3}

    quar = audit_quarantine_reasons(tmp_path)
    assert quar["ok"] is True
    assert quar["quarantined_count"] == 4
    assert quar["bucket_counts"] == {
        "invalid_record_type": 0,
        "missing_node_id": 1,
        "nan_or_null_metric": 1,
        "non_numeric_metric": 1,
        "unphysical_reading": 1,
    }


def test_iot_tools_handle_missing_corrupt_and_path_escapes(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    bad_rows = [
        "not-a-dict",
        {"node_id": None, "bus_v": 24.0, "vds_peak_v": 50.0, "temp_c": 40.0},
        {"node_id": "N-BOOL", "bus_v": True, "vds_peak_v": 50.0, "temp_c": 40.0},
        {"node_id": "N-INF", "bus_v": 24.0, "vds_peak_v": float("inf"), "temp_c": 40.0},
        {"node_id": "N-MISS", "bus_v": 24.0, "vds_peak_v": 50.0},
    ]
    (data_dir / "bad.json").write_text(json.dumps(bad_rows).replace("Infinity", "null"), encoding="utf-8")
    (data_dir / "broken.json").write_text("{bad json", encoding="utf-8")

    miss = read_telemetry(tmp_path, "nope.json")
    assert miss["ok"] is False and miss["error"] == "FileNotFoundError" and "data/bad.json" in miss["hints"]

    malformed = read_telemetry(tmp_path, "data/broken.json")
    assert malformed["ok"] is False and malformed["error"] == "JSONDecodeError"

    res = read_telemetry(tmp_path, "data/bad.json")
    assert res["ok"] is True and len(res["quarantined"]) == 5 and len(res["records"]) == 0

    for fn_call in (
        list_dir(tmp_path, "../../"),
        read_telemetry(tmp_path, "../../.env"),
        write_report(tmp_path, "../../escape.md", "nope"),
        classify_fleet_severity(tmp_path, "../../.env"),
        audit_quarantine_reasons(tmp_path, "../../.env"),
    ):
        assert fn_call["ok"] is False and fn_call["error"] == "PermissionError"


def test_iot_agent_self_heal_and_recall(tmp_path: Path):
    shutil.copytree(Path(__file__).resolve().parent / "data", tmp_path / "data")
    goal = "Diagnose IoT fleet overvoltage and thermal anomalies."
    r1 = run_agent(goal, workdir=tmp_path, mock_llm=True)
    trace1 = [json.loads(line) for line in (tmp_path / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    assert any(row["status"] == "error" for row in trace1)
    assert any(row["status"] == "recovered" for row in trace1)

    report_path = tmp_path / "out" / "iot_report.md"
    assert report_path.exists()
    report_text = report_path.read_text(encoding="utf-8")
    assert "NODE-02" in report_text and "Quarantined Corrupt Rows" in report_text

    r2 = run_agent(goal, workdir=tmp_path, mock_llm=True)
    assert r2["recalled"] >= 1
    assert r2["steps"] < r1["steps"]


def test_extreme_constraints_and_boundaries(tmp_path: Path):
    from capstone_1_iot.memory import EpisodicMemory
    from capstone_1_iot.tools import query_specs

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    # 0.0 V dead-rail brownout is valid and flagged as CRITICAL, not quarantined
    rows = [
        {"node_id": "N-DEAD", "bus_v": 0.0, "vds_peak_v": 0.0, "temp_c": -50.0},
        {"node_id": "N-NEG", "bus_v": -0.1, "vds_peak_v": 10.0, "temp_c": 25.0},
    ]
    (data_dir / "fleet_telemetry.json").write_text(json.dumps(rows), encoding="utf-8")
    (data_dir / "bad_utf8.json").write_bytes(b"\xff\xfe\x00")

    sev = classify_fleet_severity(tmp_path)
    assert sev["ok"] is True and sev["valid_count"] == 1 and sev["quarantined_count"] == 1
    assert "N-DEAD" in sev["tiers"]["CRITICAL"]

    bad_utf8 = read_telemetry(tmp_path, "data/bad_utf8.json")
    assert bad_utf8["ok"] is False and bad_utf8["error"] == "UnicodeDecodeError"

    # write_report & query_specs extreme inputs
    assert write_report(tmp_path, "", "x")["ok"] is False
    assert write_report(tmp_path, "data", "x")["error"] == "IsADirectoryError"
    assert write_report(tmp_path, "out/x.md", None)["error"] == "TypeError"  # type: ignore[arg-type]
    assert query_specs(tmp_path, "")["hits"] == []
    assert query_specs(tmp_path, "MOSFET", top_k=True)["hits"] == []  # type: ignore[arg-type]

    # calculate_thermal_derating parameter bounds
    assert calculate_thermal_derating(tmp_path, 40.0, i_rated_a=-1.0)["ok"] is False
    assert calculate_thermal_derating(tmp_path, 40.0, t_ref_c=150.0, t_max_c=150.0)["ok"] is False
    assert calculate_thermal_derating(tmp_path, 40.0, i_rated_a="NaN")["ok"] is False  # type: ignore[arg-type]

    # Tight max_steps=5 still writes accurate report with faults & quarantine counts
    tight = run_agent("Audit", workdir=tmp_path, max_steps=5, mock_llm=True)
    assert tight["steps"] == 5
    report = (tmp_path / "out" / "iot_report.md").read_text(encoding="utf-8")
    assert "N-DEAD" in report and "Quarantined Corrupt Rows**: 1" in report

    mem = EpisodicMemory(tmp_path / "capstone_memory")
    assert mem.recall("") == []
    assert mem.recall("Audit", top_k=0) == []
