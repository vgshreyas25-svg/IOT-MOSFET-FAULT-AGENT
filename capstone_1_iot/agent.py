"""Capstone 1 (IoT Fleet): Hardened ReAct loop with dynamic tools and AAR memory."""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path
import requests
from dotenv import load_dotenv

try:
    from .ingest import ingest_domain_kb
    from .memory import EpisodicMemory
    from .tools import TOOL_REGISTRY
except ImportError:
    from ingest import ingest_domain_kb
    from memory import EpisodicMemory
    from tools import TOOL_REGISTRY

DEFAULT_GROQ_MODEL = "qwen/qwen3.8-27b"

TOOL_SIGNATURES = {
    "list_dir": "list_dir(directory)",
    "read_telemetry": "read_telemetry(filepath)",
    "query_specs": "query_specs(query_text)",
    "write_report": "write_report(filepath, content)",
    "calculate_thermal_derating": "calculate_thermal_derating(temp_c)",
    "classify_fleet_severity": "classify_fleet_severity(filepath)",
    "audit_quarantine_reasons": "audit_quarantine_reasons(filepath)",
}


def _compact_trace(trace: list[dict]) -> list[dict]:
    """Summarize large telemetry record lists before sending trace to the LLM."""
    compacted: list[dict] = []
    for entry in trace[-5:]:
        obs = entry.get("observation", {})
        if isinstance(obs, dict) and isinstance(obs.get("records"), list) and len(obs["records"]) > 6:
            obs = {
                **obs,
                "records_count": len(obs["records"]),
                "records": obs["records"][:3],
                "records_truncated": True,
            }
        compacted.append({**entry, "observation": obs})
    return compacted


def _llm_decide(goal: str, trace: list[dict], precedents: list[dict]) -> dict:
    load_dotenv()
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key or key == "gsk_replace_with_your_real_key":
        raise RuntimeError("Missing GROQ_API_KEY; use --mock-llm offline.")
    model = os.environ.get("GROQ_MODEL", DEFAULT_GROQ_MODEL).strip() or DEFAULT_GROQ_MODEL

    tool_names = "|".join([*TOOL_REGISTRY.keys(), "FINAL_ANSWER"])
    tool_docs = ", ".join(TOOL_SIGNATURES.get(name, f"{name}(...)") for name in TOOL_REGISTRY)

    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Output ONLY a single raw JSON object starting with '{' and ending with '}'. "
                    "Never write text outside JSON. "
                    f'Schema: {{"thought": "...", "tool": "{tool_names}", "args": {{...}}}}. '
                    f"Tools: {tool_docs}, FINAL_ANSWER(). "
                    "Use relative workspace paths (e.g. 'data', 'out/iot_report.md') and keep report concise (~350 words max)."
                ),
            },
            {
                "role": "user",
                "content": json.dumps({"goal": goal, "precedents": precedents, "trace": _compact_trace(trace)}),
            },
        ],
        "temperature": 0.1,
        "max_tokens": 1100,
        "response_format": {"type": "json_object"},
    }
    if "qwen" in model.lower():
        payload["reasoning_effort"] = "none"

    last_exc: Exception | None = None
    for attempt in range(4):
        req_body = dict(payload)
        if attempt >= 1:
            req_body["messages"] = payload["messages"] + [
                {"role": "user", "content": "Return ONLY a valid JSON object starting with '{'. No prose."}
            ]
            req_body["max_tokens"] = 1200

        try:
            resp = requests.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json=req_body,
                timeout=30,
            )
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < 3:
                time.sleep(2.0 * (attempt + 1))
                continue
            raise

        if resp.status_code == 429 and attempt < 3:
            wait_s = min(float(resp.headers.get("Retry-After", 4 * (attempt + 1))), 25.0)
            time.sleep(wait_s)
            continue
        if resp.status_code == 400 and attempt < 3:
            time.sleep(1.0)
            continue

        resp.raise_for_status()
        try:
            raw = resp.json()["choices"][0]["message"]["content"].strip()
            start, end = raw.find("{"), raw.rfind("}")
            return json.loads(raw[start : end + 1] if start != -1 and end > start else raw)
        except (KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError) as exc:
            last_exc = exc
            if attempt < 3:
                time.sleep(1.0)
                continue
    raise RuntimeError(f"Failed to parse valid JSON from LLM after retries: {last_exc}")


def _mock_decide(
    step: int,
    trace: list[dict],
    precedents: list[dict],
    telemetry_rel: str,
    max_steps: int = 12,
) -> dict:
    warm = any("fleet_telemetry" in p["lesson"] or "data/" in p["lesson"] for p in precedents)
    last_obs = trace[-1]["observation"] if trace else {}

    if warm and step == 1:
        return {
            "thought": "Recalled AAR precedent: read data telemetry directly.",
            "tool": "read_telemetry",
            "args": {"filepath": telemetry_rel},
        }
    if not warm:
        if step == 1:
            return {
                "thought": "Try default telemetry filename.",
                "tool": "read_telemetry",
                "args": {"filepath": "missing_fleet.json"},
            }
        if step == 2 and not last_obs.get("ok"):
            return {
                "thought": "Recover from FileNotFoundError by listing data/.",
                "tool": "list_dir",
                "args": {"directory": "data"},
            }
        if step == 3:
            entries = [e for e in last_obs.get("entries", []) if e.endswith(".json")]
            preferred = Path(telemetry_rel).name
            target = telemetry_rel if preferred in entries else (f"data/{entries[0]}" if entries else telemetry_rel)
            return {
                "thought": f"Inspect discovered file {target}.",
                "tool": "read_telemetry",
                "args": {"filepath": target},
            }

    called = {r["tool"] for r in trace}
    telemetry_step = next(
        (r["observation"] for r in reversed(trace) if r["tool"] == "read_telemetry" and r["observation"].get("ok")),
        {},
    )
    records = telemetry_step.get("records", [])

    if "query_specs" not in called and step < max_steps:
        return {
            "thought": "Check IRF540N Vds & thermal limits from Chroma specs.",
            "tool": "query_specs",
            "args": {"query_text": "MOSFET max Vds and enclosure temperature derating"},
        }
    if step < max_steps - 1 and "audit_quarantine_reasons" not in called:
        return {
            "thought": "Audit quarantined rows by defect bucket.",
            "tool": "audit_quarantine_reasons",
            "args": {"filepath": telemetry_rel},
        }
    if step < max_steps - 1 and "classify_fleet_severity" not in called:
        return {
            "thought": "Classify valid fleet nodes by severity tier.",
            "tool": "classify_fleet_severity",
            "args": {"filepath": telemetry_rel},
        }
    if step < max_steps and "calculate_thermal_derating" not in called and records:
        hottest = max(float(r.get("temp_c", 25.0)) for r in records)
        return {
            "thought": "Compute MOSFET thermal derating for hottest node.",
            "tool": "calculate_thermal_derating",
            "args": {"temp_c": hottest},
        }

    sev_obs = next((r["observation"] for r in trace if r["tool"] == "classify_fleet_severity" and r["observation"].get("ok")), {})
    quar_obs = next((r["observation"] for r in trace if r["tool"] == "audit_quarantine_reasons" and r["observation"].get("ok")), {})
    derate_obs = next((r["observation"] for r in trace if r["tool"] == "calculate_thermal_derating" and r["observation"].get("ok")), {})

    tiers = sev_obs.get("tiers", {})
    faults = (
        [*tiers.get("CRITICAL", []), *tiers.get("FAULT", [])]
        if sev_obs
        else [
            r["node_id"]
            for r in records
            if float(r.get("vds_peak_v", 0)) > 100.0 or float(r.get("temp_c", 0)) > 85.0 or float(r.get("bus_v", 24)) < 18.0
        ]
    )
    quar_count = (
        quar_obs.get("quarantined_count")
        if quar_obs
        else len(telemetry_step.get("quarantined", []))
    )
    report = (
        "# IoT Fleet Fault Diagnosis Report\n\n"
        f"- **Valid Nodes Analyzed**: {len(records)}\n"
        f"- **Quarantined Corrupt Rows**: {quar_count}\n"
        f"- **Fault Nodes Detected**: {', '.join(faults) if faults else 'None'}\n"
        f"- **Severity Breakdown**: CRITICAL={tiers.get('CRITICAL', [])}, FAULT={tiers.get('FAULT', [])}, WARNING={tiers.get('WARNING', [])}\n"
        f"- **Peak Thermal Derating**: {derate_obs.get('temp_c', 'N/A')} C -> {derate_obs.get('derated_current_a', 'N/A')} A ({derate_obs.get('status', 'N/A')})\n"
    )
    return {
        "thought": "Generate final IoT diagnostic Markdown report.",
        "tool": "write_report",
        "args": {"filepath": "out/iot_report.md", "content": report},
    }


def _build_aar_lesson(telemetry_rel: str, trace: list[dict]) -> str:
    recovered = any(e.get("status") == "recovered" for e in trace)
    if recovered:
        return f"Recovered missing path via list_dir; inspect '{telemetry_rel}' directly in data/ first."
    return f"Inspect '{telemetry_rel}' directly in data/ and run quarantine, severity, and derating tools."


def run_agent(
    goal: str,
    workdir: Path | None = None,
    db_dir: Path | None = None,
    telemetry_rel: str = "data/fleet_telemetry.json",
    max_steps: int = 12,
    mock_llm: bool = False,
) -> dict:
    workdir = workdir or Path(__file__).resolve().parent
    db_dir = db_dir or (workdir / "capstone_memory")
    ingest_domain_kb(workdir / "data", db_dir)
    mem = EpisodicMemory(db_dir)
    precedents = mem.recall(goal)

    trace: list[dict] = []
    for step in range(1, max_steps + 1):
        t0 = time.perf_counter()
        decision = (
            _mock_decide(step, trace, precedents, telemetry_rel, max_steps=max_steps)
            if mock_llm
            else _llm_decide(goal, trace, precedents)
        )
        tool = decision.get("tool")
        args = decision.get("args", {})
        if tool == "FINAL_ANSWER":
            break
        fn = TOOL_REGISTRY.get(tool) if isinstance(tool, str) else None
        if fn is None:
            obs = {"ok": False, "error": "UnknownTool", "error_type": "UnknownTool"}
        elif not isinstance(args, dict):
            obs = {"ok": False, "error": "TypeError", "error_type": "TypeError", "detail": "Tool args must be a dict."}
        else:
            try:
                obs = fn(workdir, **args)
            except Exception as exc:
                obs = {"ok": False, "error": type(exc).__name__, "error_type": type(exc).__name__, "detail": str(exc)}
        status = "ok" if obs.get("ok") else "error"
        if status == "ok" and any(e["status"] == "error" for e in trace):
            status = "recovered"
        trace.append({
            "step": step,
            "thought": decision.get("thought", ""),
            "tool": tool,
            "args": args,
            "status": status,
            "observation": obs,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
        })
        if tool == "write_report" and obs.get("ok"):
            break

    trace_path = workdir / "trace.jsonl"
    trace_path.write_text("\n".join(json.dumps(r) for r in trace) + "\n", encoding="utf-8")
    lesson = _build_aar_lesson(telemetry_rel, trace)
    mem.store_aar(goal, lesson, len(trace))
    return {"goal": goal, "steps": len(trace), "recalled": len(precedents), "trace_path": str(trace_path)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("goal", nargs="?", default="Diagnose IoT fleet overvoltage and thermal anomalies.")
    ap.add_argument("--telemetry", default="data/fleet_telemetry.json")
    ap.add_argument("--db-dir", default=None)
    ap.add_argument("--mock-llm", action="store_true")
    args = ap.parse_args()
    db_path = Path(args.db_dir) if args.db_dir else None
    print(json.dumps(run_agent(args.goal, db_dir=db_path, telemetry_rel=args.telemetry, mock_llm=args.mock_llm), indent=2))
