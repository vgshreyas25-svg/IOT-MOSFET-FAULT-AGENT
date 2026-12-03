# Day 4 — Capstone Tracks: IoT Fleet, 5G NR Radio, and ECE Literature

Welcome to Day 4 of the **5-Day Value Added Program: Engineering Autonomous Agentic AI Systems with Vector RAG Memory** (Department of ECE, Acharya Institute of Technology).

This branch provides the **working baseline** for all three capstone tracks:
- `capstone_1_iot/` — IoT Fleet fault agent (`read_telemetry`, `query_specs`, `list_dir`, `write_report`)
- `capstone_2_5g/` — 5G NR cell radio triage agent (`read_kpis`, `query_sla`, `list_dir`, `write_report`)
- `capstone_3_research/` — ECE paper benchmark agent (`read_papers`, `query_standards`, `list_dir`, `write_report`)

> **Originality Rule (`0 / 100` Starter Guard):** The files in `day-4` are your **Hour-1 baseline**. Submitting unmodified starter code to `/upload` is automatically detected by AST fingerprinting and scored **`0 / 100` (`FAIL`)**. Spend today building genuine domain extensions in your own public GitHub repository.

---

## Full-Day Hands-On Sprint Schedule (09:30 – 16:45)

| Time | Phase | Required Engineering Deliverables |
| :--- | :--- | :--- |
| **09:30 – 10:30** | **1. Baseline Fork & Walkthrough** | Copy your chosen track (`capstone_*`) + Day 2 RAG (`ingest.py`, `query.py`, `knowledge_base/`) into your personal public GitHub repo. Run baseline `--mock-llm` and live Groq; inspect every line of `trace.jsonl`. |
| **10:30 – 11:00** | **2. Custom Dataset + Spec Doc** | Expand your track's `data/` with **10+ realistic ECE records** (including at least 2 domain edge faults) and add **1 new domain `.md` spec document** indexed idempotently into ChromaDB. |
| **11:30 – 13:00** | **3. Add 2 Original Deterministic Tools** | Design, register inside `TOOL_REGISTRY`, and unit-test **2 original Python tools** beyond the starter 4. Each tool must return structured `{"ok": bool, ...}` dicts with zero uncaught tracebacks. |
| **14:00 – 15:30** | **4. 5-Fault Hardening & Live Memory Tuning** | Harden `tools.py` and `agent.py` against: (1) missing files, (2) string `"NaN"` / `null` / `Inf`, (3) wrong root JSON type (dict instead of list), (4) `../../.env` path traversal, and (5) Groq `400`/`429` handling. Tune AAR distillation so live Run 2 cuts steps vs. Run 1. |
| **15:30 – 16:45** | **5. Clean Push & Day 4 Preliminary `/upload`** | Delete temporary caches (`out/`, `capstone_memory/`, `trace.jsonl`), verify `git status` has zero `.env` or API keys, push to public GitHub, and submit on **`https://agentic-ai-vap.onrender.com/upload`** (`ECE` / `december30`) to inspect your preliminary automated score & deductions. |

---

## Specification-Driven AI Engineering (Prompt-Craft Blueprints)

Just as software engineers no longer hand-write a C compiler to compile source code, modern engineers operate at a higher layer of abstraction: **describing exact system architecture, data contracts, failure boundaries, and verification assertions** so an AI coding assistant synthesizes reliable code. A sharper specification always produces a stronger system.

Do **not** ask for vague fixes or copy-paste generic prompts. Author your own prompts using the **4-Part `C-S-F-V` Engineering Blueprint**:

1. **`C` — Context & File Scope**: Name the exact file(s) to modify, existing imports/helpers to reuse, and files that must remain untouched.
2. **`S` — Schema & Contract**: Define exact function name, typed parameters, engineering units (V, A, °C, dB, ms), and exact return dictionary keys (`{"ok": True, ...}` vs `{"ok": False, "error": ..., "detail": ...}`).
3. **`F` — Failure Boundaries**: List the concrete bad inputs the code must survive safely (negative values, string `"NaN"`, `None`, missing keys, path traversal `../`, malformed JSON).
4. **`V` — Verification Criterion**: State the exact `pytest` assertion or terminal output that proves the implementation is correct.

### Guided Day 4 Prompt-Design Cards *(Fill in Your Own Track Details)*

- **Card A — Designing a New Custom Tool**:
  > *Context*: Target file `<your_track>/tools.py` + `TOOL_REGISTRY`.  
  > *Schema*: Define `<your_tool_name>(workdir: Path, <typed_params_with_units>) -> dict`.  
  > *Failure Boundaries*: Specify what happens when `<invalid_input_1>` or `<invalid_input_2>` occurs.  
  > *Verification*: Add a unit test in `<your_track>/test_tools.py` asserting exact output values for 1 nominal case and 1 invalid-input case.

- **Card B — Diagnosing & Hardening the ReAct Loop**:
  > *Context*: Inspect Step `<N>` in `trace.jsonl` where `<tool_name>` produced `<unexpected_observation>`.  
  > *Schema*: Keep all 7 required `trace.jsonl` keys unchanged.  
  > *Failure Boundaries*: Explain why the current logic failed and what structured hint or guardrail is missing.  
  > *Verification*: Re-run `uv run python <your_track>/agent.py --mock-llm` and verify status transitions from `error` → `recovered` cleanly.

- **Card C — Tuning Episodic Memory Speedup**:
  > *Context*: Compare `Run 1` (`<S1>` steps) vs `Run 2` (`<S2>` steps) in `memory.py` / `agent.py`.  
  > *Schema*: Keep AAR rules to a single actionable directive sentence (no raw log dumps).  
  > *Failure Boundaries*: Ensure rephrased goals still match within `max_distance` without pulling unrelated track rules.  
  > *Verification*: Cold-restart test confirms `Run 2 steps < Run 1 steps` with `recalled >= 1`.

---

## Baseline Verification Commands
```powershell
uv sync
uv run pytest capstone_1_iot/test_tools.py capstone_2_5g/test_tools.py capstone_3_research/test_tools.py -v
```
