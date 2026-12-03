"""Capstone 1 (IoT Fleet): Seven sandboxed tools with unified sanitization and path-jail."""

from __future__ import annotations

import json
import math
from pathlib import Path

try:
    from .ingest import get_chroma_client
except ImportError:
    from ingest import get_chroma_client

_TELEMETRY_CACHE: dict[tuple[str, int, int], tuple[list, list[dict], list[dict], dict[str, list]]] = {}

QUARANTINE_BUCKETS = (
    "invalid_record_type",
    "missing_node_id",
    "nan_or_null_metric",
    "non_numeric_metric",
    "unphysical_reading",
)


def _resolve_safe_path(workdir: Path, filepath: str) -> tuple[Path | None, dict | None]:
    """Resolve filepath strictly inside workdir, returning a PermissionError dict on escape."""
    try:
        base = workdir.resolve()
        target = (workdir / filepath).resolve()
        if target != base and base not in target.parents:
            return None, {
                "ok": False,
                "error": "PermissionError",
                "error_type": "PermissionError",
                "detail": f"Path '{filepath}' escapes workspace.",
            }
        return target, None
    except Exception as exc:
        return None, {
            "ok": False,
            "error": type(exc).__name__,
            "error_type": type(exc).__name__,
            "detail": str(exc),
        }


def _classify_metric_defect(val: object) -> str | None:
    """Return defect bucket name if val is invalid/non-finite, else None."""
    if isinstance(val, bool):
        return "non_numeric_metric"
    if val is None:
        return "nan_or_null_metric"
    if isinstance(val, str):
        return "nan_or_null_metric" if val.strip().lower() == "nan" else "non_numeric_metric"
    if not isinstance(val, (int, float)):
        return "non_numeric_metric"
    if not math.isfinite(float(val)):
        return "nan_or_null_metric"
    return None


def _sanitize_telemetry_rows(
    raw: list,
) -> tuple[list[dict], list[dict], dict[str, list]]:
    """Partition raw JSON rows into valid records, quarantined rows, and bucketed defects."""
    valid: list[dict] = []
    quarantined: list[dict] = []
    buckets: dict[str, list] = {bucket: [] for bucket in QUARANTINE_BUCKETS}

    for idx, row in enumerate(raw):
        if not isinstance(row, dict):
            entry = {"index": idx, "node_id": None, "reason": "invalid_record_type"}
            quarantined.append(entry)
            buckets["invalid_record_type"].append(entry)
            continue

        node_id = row.get("node_id")
        if not isinstance(node_id, str) or not node_id.strip():
            entry = {"index": idx, "node_id": node_id, "reason": "missing_node_id"}
            quarantined.append(entry)
            buckets["missing_node_id"].append(entry)
            continue

        required_keys = ("bus_v", "vds_peak_v", "temp_c")
        if any(k not in row for k in required_keys):
            entry = {"index": idx, "node_id": node_id, "reason": "unphysical_reading"}
            quarantined.append(entry)
            buckets["unphysical_reading"].append(entry)
            continue

        defect: str | None = None
        for key in required_keys:
            defect = _classify_metric_defect(row[key])
            if defect is not None:
                break

        if defect is not None:
            entry = {"index": idx, "node_id": node_id, "reason": defect}
            quarantined.append(entry)
            buckets[defect].append(entry)
            continue

        bus_v = float(row["bus_v"])
        vds_peak_v = float(row["vds_peak_v"])
        temp_c = float(row["temp_c"])
        if bus_v < 0.0 or vds_peak_v < 0.0 or temp_c < -50.0:
            entry = {"index": idx, "node_id": node_id, "reason": "unphysical_reading"}
            quarantined.append(entry)
            buckets["unphysical_reading"].append(entry)
            continue

        valid.append(row)

    return valid, quarantined, buckets


def _get_sanitized_telemetry(
    workdir: Path, filepath: str
) -> tuple[list | None, list[dict] | None, list[dict] | None, dict[str, list] | None, dict | None]:
    """Load, sanitize, and cache telemetry keyed by (resolved_path, mtime_ns, size)."""
    target, err = _resolve_safe_path(workdir, filepath)
    if err is not None:
        return None, None, None, None, err
    assert target is not None

    if not target.is_file():
        data_dir = workdir / "data"
        hints = sorted(f"data/{p.name}" for p in data_dir.iterdir()) if data_dir.is_dir() else []
        return None, None, None, None, {
            "ok": False,
            "error": "FileNotFoundError",
            "error_type": "FileNotFoundError",
            "detail": f"Missing '{filepath}'.",
            "hints": hints,
        }

    st = target.stat()
    cache_key = (str(target), st.st_mtime_ns, st.st_size)
    cached = _TELEMETRY_CACHE.get(cache_key)
    if cached is not None:
        raw, valid, quarantined, buckets = cached
        return raw, valid, quarantined, buckets, None

    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except UnicodeDecodeError as exc:
        return None, None, None, None, {
            "ok": False,
            "error": "UnicodeDecodeError",
            "error_type": "UnicodeDecodeError",
            "detail": f"Invalid UTF-8 in '{filepath}': {exc}",
        }
    except json.JSONDecodeError as exc:
        return None, None, None, None, {
            "ok": False,
            "error": "JSONDecodeError",
            "error_type": "JSONDecodeError",
            "detail": f"Malformed JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}",
        }

    if not isinstance(raw, list):
        return None, None, None, None, {
            "ok": False,
            "error": "SchemaError",
            "error_type": "SchemaError",
            "detail": "Expected JSON list of telemetry records.",
        }

    valid, quarantined, buckets = _sanitize_telemetry_rows(raw)
    _TELEMETRY_CACHE[cache_key] = (raw, valid, quarantined, buckets)
    return raw, valid, quarantined, buckets, None


def list_dir(workdir: Path, directory: str = ".") -> dict:
    """List files and subdirectories within a workspace-safe directory."""
    target, err = _resolve_safe_path(workdir, directory)
    if err is not None:
        return err
    assert target is not None
    if not target.is_dir():
        return {
            "ok": False,
            "error": "FileNotFoundError",
            "error_type": "FileNotFoundError",
            "detail": f"Missing directory '{directory}'.",
        }
    return {
        "ok": True,
        "entries": sorted(p.name + ("/" if p.is_dir() else "") for p in target.iterdir()),
    }


def read_telemetry(workdir: Path, filepath: str) -> dict:
    """Read, sanitize, and quarantine IoT telemetry JSON records."""
    _, valid, quarantined, _, err = _get_sanitized_telemetry(workdir, filepath)
    if err is not None:
        return err
    assert valid is not None and quarantined is not None
    return {"ok": True, "filepath": filepath, "records": valid, "quarantined": quarantined}


def query_specs(
    workdir: Path,
    query_text: str,
    top_k: int = 2,
    max_distance: float = 1.65,
) -> dict:
    """Query indexed MOSFET and thermal derating specifications from ChromaDB."""
    if (
        not isinstance(query_text, str)
        or not query_text.strip()
        or isinstance(top_k, bool)
        or not isinstance(top_k, int)
        or top_k <= 0
    ):
        return {"ok": True, "hits": []}
    try:
        client = get_chroma_client(workdir / "capstone_memory")
        col = client.get_or_create_collection("iot_specs")
        if col.count() == 0:
            return {"ok": True, "hits": []}
        res = col.query(
            query_texts=[query_text],
            n_results=min(top_k, col.count()),
            include=["documents", "distances"],
        )
        return {
            "ok": True,
            "hits": [
                {"text": d, "distance": round(float(dist), 4)}
                for d, dist in zip(res["documents"][0], res["distances"][0])
                if float(dist) <= max_distance
            ],
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": type(exc).__name__,
            "error_type": type(exc).__name__,
            "detail": str(exc),
        }


def write_report(workdir: Path, filepath: str, content: str) -> dict:
    """Write a Markdown audit report to a workspace-safe path."""
    if not isinstance(filepath, str) or not filepath.strip():
        return {"ok": False, "error": "ValueError", "error_type": "ValueError", "detail": "filepath must be a non-empty string."}
    if not isinstance(content, str):
        return {"ok": False, "error": "TypeError", "error_type": "TypeError", "detail": "content must be a string."}
    target, err = _resolve_safe_path(workdir, filepath)
    if err is not None:
        return err
    assert target is not None
    if target.is_dir():
        return {"ok": False, "error": "IsADirectoryError", "error_type": "IsADirectoryError", "detail": f"'{filepath}' is a directory."}
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {"ok": True, "filepath": filepath, "bytes_written": len(content.encode("utf-8"))}
    except Exception as exc:
        return {
            "ok": False,
            "error": type(exc).__name__,
            "error_type": type(exc).__name__,
            "detail": str(exc),
        }


def calculate_thermal_derating(
    workdir: Path,
    temp_c: float,
    i_rated_a: float = 30.0,
    t_ref_c: float = 25.0,
    t_max_c: float = 150.0,
) -> dict:
    """Calculate linear MOSFET current derating above 25 C with clamped physical bounds."""
    del workdir  # Unused; kept for uniform TOOL_REGISTRY(workdir, **args) dispatch.
    for param_name, val in (("temp_c", temp_c), ("i_rated_a", i_rated_a), ("t_ref_c", t_ref_c), ("t_max_c", t_max_c)):
        if _classify_metric_defect(val) is not None:
            return {
                "ok": False,
                "error": "ValueError",
                "error_type": "ValueError",
                "detail": f"Invalid {param_name} reading: {val!r}",
            }
    if float(temp_c) < -50.0 or float(i_rated_a) < 0.0 or float(t_max_c) <= float(t_ref_c):
        return {
            "ok": False,
            "error": "ValueError",
            "error_type": "ValueError",
            "detail": f"Out-of-range derating inputs: temp_c={temp_c!r}, i_rated_a={i_rated_a!r}, t_ref_c={t_ref_c!r}, t_max_c={t_max_c!r}",
        }

    t_val = float(temp_c)
    if t_val <= t_ref_c:
        factor = 1.0
        status = "NOMINAL_NO_DERATING"
    elif t_val >= t_max_c:
        factor = 0.0
        status = "THERMAL_SHUTDOWN"
    else:
        factor = (t_max_c - t_val) / (t_max_c - t_ref_c)
        status = "DERATED_FAULT" if t_val > 85.0 else "DERATED_SAFE"

    return {
        "ok": True,
        "temp_c": round(t_val, 2),
        "derating_factor": round(factor, 4),
        "derated_current_a": round(i_rated_a * factor, 2),
        "status": status,
    }


def classify_fleet_severity(
    workdir: Path,
    filepath: str = "data/fleet_telemetry.json",
) -> dict:
    """Classify valid telemetry nodes into CRITICAL, FAULT, WARNING, and HEALTHY tiers."""
    _, valid, quarantined, _, err = _get_sanitized_telemetry(workdir, filepath)
    if err is not None:
        return err
    assert valid is not None and quarantined is not None
    tiers: dict[str, list[str]] = {
        "CRITICAL": [],
        "FAULT": [],
        "WARNING": [],
        "HEALTHY": [],
    }

    for row in valid:
        node_id = row["node_id"]
        vds = float(row["vds_peak_v"])
        temp = float(row["temp_c"])
        bus = float(row["bus_v"])

        fault_count = int(vds > 100.0) + int(temp > 85.0) + int(bus < 18.0)
        overshoot = vds > 115.0 or temp > 97.75 or bus < 15.3
        guardband = (95.0 <= vds <= 100.0) or (80.75 <= temp <= 85.0) or (18.0 <= bus <= 18.9)

        if fault_count >= 2 or overshoot:
            tiers["CRITICAL"].append(node_id)
        elif fault_count == 1:
            tiers["FAULT"].append(node_id)
        elif guardband:
            tiers["WARNING"].append(node_id)
        else:
            tiers["HEALTHY"].append(node_id)

    return {
        "ok": True,
        "filepath": filepath,
        "valid_count": len(valid),
        "quarantined_count": len(quarantined),
        "tiers": tiers,
        "counts": {tier: len(nodes) for tier, nodes in tiers.items()},
    }


def audit_quarantine_reasons(
    workdir: Path,
    filepath: str = "data/fleet_telemetry.json",
) -> dict:
    """Audit raw telemetry records and categorize quarantined rows by defect bucket."""
    raw, valid, quarantined, buckets, err = _get_sanitized_telemetry(workdir, filepath)
    if err is not None:
        return err
    assert raw is not None and valid is not None and quarantined is not None and buckets is not None
    return {
        "ok": True,
        "filepath": filepath,
        "total_rows": len(raw),
        "valid_count": len(valid),
        "quarantined_count": len(quarantined),
        "bucket_counts": {bucket: len(items) for bucket, items in buckets.items()},
        "buckets": buckets,
    }


TOOL_REGISTRY = {
    "list_dir": list_dir,
    "read_telemetry": read_telemetry,
    "query_specs": query_specs,
    "write_report": write_report,
    "calculate_thermal_derating": calculate_thermal_derating,
    "classify_fleet_severity": classify_fleet_severity,
    "audit_quarantine_reasons": audit_quarantine_reasons,
}
