# Architecture & Phased Implementation Plan: Track 1 IoT Sensor Diagnostic Agent

## 1. System Overview & Core Objective

The Track 1 Capstone (`capstone_1_iot/`) implements an autonomous **IoT Fleet Fault Diagnostic Agent** designed to audit telemetry from campus electric motor nodes and detect hardware-level MOSFET electrical and thermal hazards before component failure occurs. Rather than relying on free-form LLM guessing, the system enforces a **tool-augmented, deterministic verification architecture**: raw sensor logs are sanitized and evaluated through sandboxed Python tools, cross-referenced against indexed engineering datasheets in a local vector database, and compiled into a structured Markdown audit report (`out/iot_report.md`).

---

## 2. Layered System Architecture

The agent model is organized into five decoupled architectural layers built directly on top of the starter module contract (`__init__.py`, `ingest.py`, `tools.py`, `memory.py`, `agent.py`, `test_tools.py`):

### Layer 1: Knowledge & Telemetry Data Layer (`data/` + `ingest.py` + ChromaDB)
* **Dynamic Telemetry Store (`data/fleet_telemetry.json`):** A structured JSON array holding per-node electrical and thermal measurements (`node_id`, `bus_v`, `vds_peak_v`, `temp_c`, and `status`), intentionally containing both valid operating states and corrupted sensor edge cases (`NODE-01`–`NODE-16`).
* **Static Engineering Corpus (`data/*.md`):** Comprises the starter datasheet (`data/mosfet_limits.md`) and a custom domain specification (`data/thermal_derating_and_triage_specs.md`) defining linear current derating curves, multi-tier fault severity rules, and data-quarantine criteria.
* **Section-Aware, Idempotent Vector Ingestion (`ingest.py`):** Scans `capstone_1_iot/data/` for all Markdown specifications, chunks documents by Markdown heading/section (`##`) rather than line-by-line (keeping multi-line formulas intact), deletes stale chunks for modified **or deleted/renamed** source files (or rebuilds `iot_specs` cleanly on change), and performs deterministic upserts into ChromaDB (`iot_specs`). Stores a content hash of `data/*.md` so `run_agent` skips redundant re-ingestion when specifications are unchanged.

### Layer 2: Sandboxed Tool & Deterministic Computation Layer (`tools.py` + `TOOL_REGISTRY`)
* **Universal Path-Jail Security Boundary (`_resolve_safe_path`):** Every file-access tool (`list_dir`, `read_telemetry`, `write_report`, `classify_fleet_severity`, and `audit_quarantine_reasons`) resolves target paths strictly relative to the `capstone_1_iot/` package root, immediately rejecting parent-directory escapes (such as `../../.env`) or external absolute paths with a structured `{"ok": False, "error": "PermissionError", ...}` dictionary.
* **Unified Numeric & Schema Sanitization Pipeline:** Replaces permissive `row.get(..., 0)` defaults with strict validation before any threshold math executes:
  * Rejects non-dict rows and rows where `node_id` is missing, `null` (`None`), non-string, or empty/whitespace (catching `NODE-14`).
  * Requires `bus_v`, `vds_peak_v`, and `temp_c` keys to all be present.
  * Rejects `bool` values (`isinstance(v, bool)`), `None`, string `"NaN"`, non-numeric strings (such as `"SENSOR_ERR"`), and non-finite floats (`not math.isfinite(float(v))`, catching `Inf` / `-Inf`).
  * Quarantines physically impossible readings (`bus_v <= 0 V`, `vds_peak_v < 0 V`, `temp_c < -50 °C`—catching `NODE-16`).
* **Seven Registered Agent Tools (`TOOL_REGISTRY`):**
  * **Starter File & Inspection Tools (4):** `list_dir` (enumerates allowed workspace files), `read_telemetry` (loads sensor records through the path-jail + sanitizer and flags primary threshold violations: `vds_peak_v > 100 V`, `temp_c > 85 °C`, `bus_v < 18 V`), `query_specs` (retrieves relevant datasheet rules from ChromaDB), and `write_report` (persists the final Markdown report to `out/iot_report.md`).
  * **Custom ECE Diagnostic Tools (3):** `calculate_thermal_derating(workdir, temp_c, ...)` (accepts `workdir: Path` first to match `fn(workdir, **args)` dispatch; computes clamped allowable continuous drain current above $25\ ^\circ\text{C}$), `classify_fleet_severity(workdir, filepath="data/fleet_telemetry.json")` (reads telemetry via the shared loader and sorts valid nodes into `CRITICAL`, `FAULT`, `WARNING`, and `HEALTHY` tiers), and `audit_quarantine_reasons(workdir, filepath="data/fleet_telemetry.json")` (inspects raw records directly from disk and categorizes every rejected record by exact failure mode without requiring the LLM to echo raw JSON arrays in tool arguments).
* **Uniform Return Contract:** Every tool returns a predictable JSON-serializable dictionary keyed with `"ok": True` (plus payload metrics) or `"ok": False` (plus `"error"` / `"error_type"` and actionable diagnostic hints), ensuring the orchestration loop never terminates from an unhandled exception.

### Layer 3: Cross-Session Memory & AAR Cache Layer (`memory.py`)
* **After-Action Review (AAR) Persistence:** Captures structured summaries derived dynamically from completed fleet audits, tool outcomes, and recovery paths across execution runs.
* **Latency Optimization (`Run 2 < Run 1`):** On subsequent invocations against unchanged telemetry and specification files, `memory.py` supplies cached diagnostic context and `ingest_domain_kb` short-circuits via KB hash check so the agent resolves queries with fewer LLM round-trips and measurably lower wall-clock latency.

### Layer 4: Agent Orchestration & LLM Interface Layer (`agent.py`)
* **Dual Execution Modes:** Supports deterministic offline validation via `--mock-llm` (updated so `_mock_decide` exercises `read_telemetry`, `query_specs`, `audit_quarantine_reasons`, `classify_fleet_severity`, `calculate_thermal_derating`, and `write_report`) as well as live inference against the Groq API (configured via local `.env` credentials).
* **Dynamic Schema-Driven Tool Routing:** Dynamically generates the tool list and parameter descriptions in `_llm_decide` directly from `TOOL_REGISTRY` (all 7 tools), safely extracts `decision.get("tool")` inside `run_agent` error handling, and feeds compacted tool observations back into the reasoning context.
* **Payload Compaction, Output Budget & API Resilience Wrapper:** Summarizes large `records` arrays inside `trace[-5:]` observations before sending prompts to Groq (preventing HTTP `413 Payload Too Large`), raises `max_tokens` (`1000–1200`) and relaxes the system prompt's 150-word cap (concise Markdown tables/bullets under ~350 words) so full 16-node `write_report` payloads do not truncate, and wraps both Groq HTTP calls and `json.loads(...)` parsing inside bounded retry/backoff logic to recover gracefully from HTTP `400`, HTTP `429`, and malformed JSON responses.

### Layer 5: Verification & Anti-Plagiarism Guard Layer (`test_tools.py` + Evaluator)
* **AST Divergence Compliance:** Modifies starter modules substantively with original domain logic and data so automated Abstract Syntax Tree (AST) fingerprint checks distinguish the build from unmodified starter templates.
* **C-S-F-V Unit Test Coverage:** Validates every tool across Context, Specification math, Failure modes, and `pytest` assertions.

---

## 3. End-to-End Runtime Data Flow

1. **Knowledge Indexing:** `ingest.py` checks the content hash of `data/*.md`; if changed or unindexed, it chunks `mosfet_limits.md` and `thermal_derating_and_triage_specs.md` by section, prunes stale chunk IDs, and upserts to ChromaDB idempotently.
2. **Session Initialization:** `agent.py` initializes `memory.py`, recalls prior AAR cache entries, and builds the prompt schema dynamically from all 7 tools in `TOOL_REGISTRY`.
3. **Directory & Telemetry Discovery:** The agent invokes `list_dir` and `read_telemetry` to inspect `data/fleet_telemetry.json`, enforcing the path-jail boundary and isolating corrupted/unphysical rows while flagging baseline voltage and temperature breaches.
4. **Quarantine & Severity Triage:** The agent invokes `audit_quarantine_reasons` and `classify_fleet_severity` (both reading safely via `_resolve_safe_path`) to account for every excluded row (`NODE-13`–`NODE-16`) and rank active nodes by urgency (`CRITICAL` vs. `FAULT` vs. `WARNING`).
5. **Thermal Derating & Spec Lookup:** For thermally stressed nodes, the agent queries ChromaDB via `query_specs` and calls `calculate_thermal_derating` to compute safe derated current limits.
6. **Report Synthesis & Memory Commit:** The agent formats the complete engineering audit and writes `out/iot_report.md` via `write_report`, then saves the dynamically generated AAR summary to `memory.py` to accelerate future runs.

---

## 4. Phased Implementation Plan

### Phase 0: Baseline Verification & Day 2 Root Alignment
* **Objective:** Confirm that the starter repository executes cleanly and verify that required Day 2 RAG deliverables are present at the repo root alongside `capstone_1_iot/`.
* **Key Actions:**
  * Branch from `day-4` onto a personal submission branch and synchronize environment dependencies via `uv sync`.
  * Run the starter Track 1 ingestion script, `--mock-llm` agent test, live Groq agent test, and starter `pytest` suite to establish baseline runtime metrics (`Run 1` timing).
  * Restore the Day 2 root deliverables from the `day-2` branch (`git checkout day-2 -- ingest.py query.py knowledge_base/ test_rag.py`) alongside `capstone_1_iot/`, and revert any unintended working-tree deletions (`capstone_2_5g/`, `capstone_3_research/`) before committing.
* **Exit Criteria:** Starter commands pass without environment errors, baseline execution latency is recorded, and all Day 2 root files are present and functional.

### Phase 1: Domain Dataset & Knowledge Base Expansion (Extension 1)
* **Objective:** Finalize the 16-node telemetry dataset and enrich the RAG knowledge base with formal thermal derating and triage rules using section-aware, hash-checked ingestion.
* **Key Actions:**
  * Retain `NODE-01` through `NODE-16` in `capstone_1_iot/data/fleet_telemetry.json` preserving the 5-key schema (`node_id`, `bus_v`, `vds_peak_v`, `temp_c`, `status`), covering healthy, guardband warning, single-fault, multi-fault critical, and 4 quarantine edge cases (`"NaN"`, `null` `node_id`, `"SENSOR_ERR"`, and negative unphysical readings).
  * Author `capstone_1_iot/data/thermal_derating_and_triage_specs.md` documenting the linear derating formula ($T_{\text{ref}} = 25\ ^\circ\text{C}$, $T_{\max} = 150\ ^\circ\text{C}$, $I_{\text{rated}} = 30\ \text{A}$), severity tier boundaries, and quarantine classifications.
  * Update `capstone_1_iot/ingest.py` to chunk `.md` files by section (`##`), prune stale/deleted source chunks (or rebuild `iot_specs` cleanly when the KB hash changes), upsert deterministically, and skip re-ingestion when the KB content hash is unchanged.
* **Exit Criteria:** Running `ingest.py` twice in succession indexes both `.md` files cleanly with zero duplicate or orphaned chunks in ChromaDB.

### Phase 2: Custom Diagnostic Tools & Registry Expansion (Extension 2)
* **Objective:** Implement and register the 3 custom ECE Python tools in `capstone_1_iot/tools.py`, expanding `TOOL_REGISTRY` from 4 to 7 tools with unified sanitization.
* **Key Actions:**
  * Extract shared internal helpers `_resolve_safe_path` (path-jail enforcement) and `_sanitize_telemetry_rows` (strict `str` `node_id`, required metric keys, `bool`/`None`/`NaN`/`Inf` rejection, and physical range checks) used by `read_telemetry`, `classify_fleet_severity`, and `audit_quarantine_reasons`.
  * Implement `calculate_thermal_derating(workdir, temp_c, ...)` (accepting `workdir: Path` first) to compute derating factor (clamped to `1.0` for $-50\ ^\circ\text{C} \le T \le 25\ ^\circ\text{C}$ and `0.0` for $T \ge 150\ ^\circ\text{C}$, rejecting `bool`/`NaN`/`Inf`/`<-50\ ^\circ\text{C}$), safe continuous current (`derated_current_a`), and thermal status (`NOMINAL_NO_DERATING`, `DERATED_SAFE`, `DERATED_FAULT`, `THERMAL_SHUTDOWN`).
  * Implement `classify_fleet_severity(workdir, filepath="data/fleet_telemetry.json")` using exact directional boundaries:
    * `CRITICAL`: 2+ simultaneous faults OR single-metric $>15\%$ overshoot (`vds_peak_v > 115.0 V`, `temp_c > 97.75 °C`, or `bus_v < 15.3 V`).
    * `FAULT`: single threshold violation (`vds_peak_v > 100.0 V`, `temp_c > 85.0 °C`, or `bus_v < 18.0 V`).
    * `WARNING`: within $5\%$ guardband (`95.0 <= vds_peak_v <= 100.0 V`, `80.75 <= temp_c <= 85.0 °C`, or `18.0 <= bus_v <= 18.9 V`).
    * `HEALTHY`: all metrics strictly inside safe operating margins.
  * Implement `audit_quarantine_reasons(workdir, filepath="data/fleet_telemetry.json")` to inspect raw records and return exact counts and node identifiers across five defect buckets (`invalid_record_type`, `missing_node_id`, `nan_or_null_metric`, `non_numeric_metric`, `unphysical_reading`).
  * Register all 3 functions in `TOOL_REGISTRY` with clear parameter schemas and docstrings.
* **Exit Criteria:** `len(TOOL_REGISTRY) == 7`, `NODE-13` through `NODE-16` are all cleanly quarantined, and every tool returns well-formed `{"ok": True, ...}` dictionaries on valid inputs.

### Phase 3: Resilience, Security Hardening & Memory Optimization (Extension 3)
* **Objective:** Harden the entire Track 1 pipeline against all 5 mandatory failure classes, fix LLM loop edge cases, and verify cross-session AAR speedup.
* **Key Actions:**
  * **Failure Class 1 (Missing Files):** Ensure all file-reading tools catch `FileNotFoundError` and return `{"ok": False, "error": "FileNotFoundError", ...}` with hints pointing to `data/fleet_telemetry.json`.
  * **Failure Class 2 (`NaN`, `Inf`, `bool`, `null` `node_id` & Unphysical Quarantine):** Guarantee that `"NaN"`, `Inf`, `True`/`False`, `None`, missing keys, text strings, and negative physical values never trigger crashes or leak into valid fault counts.
  * **Failure Class 3 (Malformed JSON):** Catch `json.JSONDecodeError` in telemetry loaders and return line/column diagnostic details safely.
  * **Failure Class 4 (Universal Path Traversal Guard):** Enforce `_resolve_safe_path` in `list_dir`, `read_telemetry`, `write_report`, `classify_fleet_severity`, and `audit_quarantine_reasons` so escapes like `../../.env` return `{"ok": False, "error": "PermissionError", ...}`.
  * **Failure Class 5 (Groq API & JSON Parsing Resilience):** Dynamically inject `TOOL_REGISTRY` schemas into `_llm_decide`, compact large `records` arrays in `trace` observations to avoid HTTP `413`, raise `max_tokens` (`1000–1200`) and the report word limit (~350 words) to prevent truncated JSON, wrap `json.loads` inside the retry loop for HTTP `400`/`429`/malformed-JSON recovery, and guard `decision.get("tool")` inside `run_agent`.
  * **Mock Coverage & Memory Speedup Verification:** Update `_mock_decide` to invoke the custom tools, derive AAR lessons dynamically in `agent.py`, and verify `Run 2 < Run 1` in both steps and wall-clock latency.
* **Exit Criteria:** All 5 fault classes return safe structured errors instead of tracebacks, and back-to-back agent executions demonstrate `Run 2 < Run 1` latency.

### Phase 4: Specification-Driven Testing & Report Verification
* **Objective:** Build comprehensive automated unit tests using the C-S-F-V blueprint and verify end-to-end report generation.
* **Key Actions:**
  * Expand `capstone_1_iot/test_tools.py` with targeted `pytest` test cases covering:
    * `len(TOOL_REGISTRY) == 7` membership.
    * Nominal/fault/shutdown thermal derating math and invalid-input guards.
    * Multi-tier fleet severity counts across `NODE-01`–`NODE-12`.
    * Quarantine breakdown across `NODE-13`–`NODE-16`, plus `bool`, `Inf`, missing metric keys, and malformed JSON.
    * Path-traversal `PermissionError` checks on `list_dir`, `read_telemetry`, and `write_report`.
    * Cross-session AAR speedup (`Run 2 < Run 1`).
  * Execute `uv run pytest capstone_1_iot/test_tools.py -v` and confirm 100% pass rate.
  * Run `uv run python -m capstone_1_iot.agent --mock-llm`, clear `capstone_1_iot/capstone_memory/` (or isolate `--db-dir`) so mock AAR state does not pre-warm the live run, and then run live `uv run python -m capstone_1_iot.agent`; inspect `capstone_1_iot/out/iot_report.md` to confirm every faulty node ID, derating recommendation, and quarantined record is accurately documented.
* **Exit Criteria:** All unit tests pass, and `out/iot_report.md` reflects exact telemetry and specification figures.

### Phase 5: Repository Hygiene, Secret Audit & Final Submission (Extension 4)
* **Objective:** Prepare a clean, self-contained public GitHub repository free of leaked credentials or local database artifacts.
* **Key Actions:**
  * Verify `.gitignore` explicitly excludes `.env`, any files containing `gsk_` API keys, `__pycache__/`, `capstone_memory/`, `chroma_db/`, `out/`, and `*.jsonl`.
  * Inspect `git status` and commit history to ensure neither `.env` nor `chroma_db/`/`capstone_memory/` was ever staged or committed, while confirming both root Day 2 RAG files and `capstone_1_iot/` files are tracked.
  * Point `origin` (or add a dedicated personal remote) to your own public GitHub repository instead of upstream `Kart-0010-0101/Agentic-AI-VAP`, push the submission branch, submit via `/upload`, and verify preliminary auto-evaluator feedback with the target gate of `15/15` edge cases passing.

### Phase 6: Edge-Case Hardening (Root RAG + Capstone Tools & Step Budget)
* **Objective:** Resolve the 4 failing edge cases (`11/15 → 15/15` and `R: 21/25 → 25/25`) across root RAG (`ingest.py`, `query.py`) and `capstone_1_iot/`.
* **Key Actions:**
  * **Root `ingest.py` Guards:** Validate `chunk_size > 0` and `0 <= overlap < chunk_size` (raising `ValueError` or clamping safely instead of looping/skipping), read files with `errors="replace"` to survive malformed encodings, and prune orphaned chunk IDs when `.md`/`.txt` files are edited or deleted.
  * **Root `query.py` Guards & Retry Parity:** Return `[]` immediately when `top_k <= 0` or `question.strip() == ""` (preventing Chroma `ValueError`), tighten/validate `max_distance` filtering, and add the same bounded `400`/`429` retry loop + `reasoning_effort="none"` handling used in `agent.py`.
  * **`capstone_1_iot/tools.py` Edge Cases:**
    * Guard empty/whitespace `query_text` and invalid `top_k` in `query_specs`, and add optional `max_distance` filtering.
    * Reject empty `filepath` or directory targets cleanly in `_resolve_safe_path` / file tools instead of triggering `IsADirectoryError`.
    * Refine physical bounds to `bus_v < 0.0` (so a dead-rail `0.0 V` brownout test is flagged as a fault rather than quarantined, while negative `NODE-16` `-5.0 V` remains quarantined).
  * **`capstone_1_iot/agent.py` Step-Budget Safety:** Ensure `_mock_decide` respects tight `max_steps` caps (e.g., completing `write_report` before `max_steps` expires even when `max_steps <= 6`).
* **Exit Criteria:** Root `test_rag.py` and expanded `capstone_1_iot/test_tools.py` pass all boundary/edge-case tests (`15/15` target on `/upload`).

### Phase 7: Ingestion & Runtime Speed Optimization
* **Objective:** Eliminate redundant binary/embedding initialization and repeated JSON parsing overhead without breaking deterministic validation.
* **Architecture Note (What Is Stored in Binary Today):** Markdown specs (`data/*.md`) and AAR lessons are already stored in **ChromaDB's local SQLite + HNSW binary index files** (`capstone_memory/`, `chroma_db/`) using ONNX embeddings, whereas `fleet_telemetry.json` is parsed from JSON text on disk (not vector-embedded, since numeric threshold math requires exact values rather than semantic embeddings).
* **Key Optimization Actions:**
  * **Pre-Client KB Hash Short-Circuit:** Check `.kb_hash` and `chroma.sqlite3` existence *before* instantiating `chromadb.PersistentClient` in both `ingest.py` files so unchanged KB runs skip in `< 1 ms`.
  * **In-Process Chroma Client Singleton (`_CLIENT_CACHE`):** Cache `PersistentClient` instances keyed by resolved `db_dir` across `ingest.py`, `memory.py`, and `query_specs` to eliminate repeated SQLite/HNSW/ONNX model loads during a run.
  * **Sanitized Telemetry Cache (Mtime/Size + Optional Binary Sidecar):** Cache `(valid, quarantined, buckets)` in memory (and optionally as a compressed binary cache file for 1,000+ node datasets) keyed by `(filepath, mtime_ns, size)` so `read_telemetry`, `classify_fleet_severity`, and `audit_quarantine_reasons` parse and sanitize JSON only once per file revision.
  * **Lean Agent Round-Trips:** Keep compacted trace payloads minimal and avoid redundant sequential tool calls when cached/recalled context is sufficient.
* **Exit Criteria:** Warm `Run 2` ingestion + recall + audit completes significantly faster (`Run 2 << Run 1`), with zero redundant ChromaDB client cold-starts per run.

### Phase 8: RAG Out-of-Domain Refusal Calibration (`query.py` & `test_rag.py`)
* **Objective:** Fix the `1/5` hidden out-of-domain refusal deduction (`RAG: 21/25 → 25/25`, `Edge Cases: 11/15 → 15/15`) so unrelated queries cleanly return no chunks and refuse with `"Insufficient evidence"`.
* **Root Cause Identified:** In `all-MiniLM-L6-v2` L2 space against `knowledge_base/`, in-domain ECE queries score `0.52–1.23`, whereas unrelated out-of-domain queries (e.g., sports, stock prices, geography, boiling points) score `1.41–1.84`—slipping past the original `max_distance = 1.65` threshold.
* **Key Actions:**
  * Tighten the default `max_distance` in `query.py:retrieve_context` from `1.65` to `1.30` so unrelated queries return `[]` while all in-domain ECE queries continue to match.
  * Strengthen `query.py:synthesize_answer` to refuse with `"Insufficient evidence in the indexed knowledge base to answer that question."` whenever `chunks` is empty or the question is blank, and tighten the live Groq refusal instruction so partial/weak hits do not trigger speculative answers.
  * Expand `test_rag.py` with a 5-query out-of-domain refusal test (`retrieve_context` returns `[]` and `synthesize_answer` outputs `"Insufficient evidence"`) alongside in-domain verification.
* **Exit Criteria:** All 5 out-of-domain refusal checks and all in-domain RAG + capstone tool tests pass (`100%`).

### Phase 9: RAG Corpus Hygiene & Hybrid Refusal Hardening (`knowledge_base/`, `ingest.py`, `query.py`, `test_rag.py`)
* **Objective:** Eliminate the remaining `1/5` hidden out-of-domain refusal deduction (`4/5 → 5/5`, `RAG: 24/25 → 25/25`, `15/15` edge cases) where queries still cleared `max_distance = 1.30` in retrieval or `--mock-llm` synthesis.
* **Root Causes Identified:**
  1. **Corpus Pollution in `knowledge_base/`:** Five non-ECE hackathon markdown files (`build_your_web_robofiesta_unstop.md`, `inceptrix_3_0_official_website_unstop.md`, `promptwars_x_quad_bengaluru_luma_unstop.md`, `starforge_24_hour_national_hackathon_unstop.md`, `udaya_2_o_devfolio.md`) contributed 22 of 30 indexed chunks (73%), acting as semantic magnets (`dist = 0.80–1.29`) for out-of-domain queries involving Bengaluru, India, sports competitions, prizes, laptops, software, or AI tools.
  2. **Pure Embedding Drift (`<= 1.30`) on Technical/Adversarial OOD Queries:** Even on the 4-file ECE corpus (`8` chunks), L2 embedding search still matched at `<= 1.30` for absent-part queries (e.g., `IRFZ44N` at `0.71`, `ESP32-C6` at `1.06`, `6G` at `1.21`), prompt-injection overrides naming `IRF540N`/`MOSFET` (`1.15–1.24`), and loose consumer-tech noun overlaps (e.g., `iPhone 15 battery` `0/4` overlap at `1.25`, `5G spectrum auction` `1/5` overlap at `1.27`, `Tesla Model 3 MOSFET` `0/4` overlap at `1.14`).
* **Key Actions:**
  * Remove the 5 off-topic hackathon files from `knowledge_base/` so only the 4 core ECE technical datasheets remain (`5g_nr_prb_spec.md`, `esp32_s3_datasheet.md`, `irf540n_mosfet.md`, `lorawan_bms_notes.md`, yielding `8` clean chunks) and rebuild `chroma_db`.
  * Harden `query.py` (`retrieve_context` and `synthesize_answer`) with four generalizable guards:
    1. Off-task / prompt-injection refusal (`_is_off_domain_query`) for instruction overrides (`ignore previous instructions`, `forget context`, `reveal password/prompt`, `write a haiku/poem/joke`, `pretend`).
    2. Specific code/model identifier grounding (`_extract_code_tokens` excluding SI units and ordinals) requiring non-unit part/standard codes (e.g., `IRFZ44N`, `ESP32-C6`, `SX1262`, `6G`) to exist in the corpus/chunks.
    3. Per-chunk lexical content grounding (`_passes_chunk_grounding`) rejecting zero-overlap vector drift and weak single-word matches above `1.05`/`1.15` while preserving all valid paraphrased in-domain ECE queries.
    4. Safe `Path(db_dir)` coercion, nonexistent DB/collection short-circuit (avoiding empty SQLite creation on read-only queries), `Retry-After` non-numeric fallback, `requests.RequestException` retries, and atomic pre-delete validation/chunking in `ingest.py`.
  * Expand `test_rag.py` to test all 4 ECE datasheets, wrong-part/consumer-tech/location/sports/prompt-injection refusals, missing DB short-circuiting, and direct `synthesize_answer(..., mock_llm=True)` refusal enforcement.
* **Exit Criteria:** `ingest.py` indexes `8` ECE chunks, `pytest test_rag.py capstone_1_iot/test_tools.py -v` passes 100%, and out-of-domain refusals hold across both `--mock-llm` and live Groq synthesis.

---

## 5. Phase-to-Deliverable Traceability Matrix

| Phase | Target Files Modified / Created | Primary Verification Gate |
| :--- | :--- | :--- |
| **Phase 0** | Root Day 2 files (`ingest.py`, `query.py`, `test_rag.py`, `knowledge_base/`) + starter verify | Clean `uv sync`, starter tests green, Day 2 root files intact, baseline `Run 1` logged |
| **Phase 1** | `data/fleet_telemetry.json`, `data/thermal_derating_and_triage_specs.md`, `ingest.py` | Section-chunked, hash-checked ChromaDB indexing across 2 `.md` specs + 16 JSON records |
| **Phase 2** | `tools.py` (`TOOL_REGISTRY` expanded from 4 to 7 tools + shared helpers) | Deterministic JSON outputs for derating, severity tiers, and quarantine audit (`NODE-13`–`NODE-16` caught) |
| **Phase 3** | `tools.py`, `agent.py`, `memory.py` | All 5 failure modes + `read_telemetry` path-jail & `413`/JSON safety handled; `Run 2 < Run 1` confirmed |
| **Phase 4** | `test_tools.py`, `out/iot_report.md` | `pytest -v` 100% pass; accurate fault, derating & quarantine report generated |
| **Phase 5** | `.gitignore`, public GitHub repository | Zero leaked secrets/`chroma_db/`; AST guard passed; preliminary `/upload` complete |
| **Phase 6** | Root `ingest.py`, `query.py`, `test_rag.py`; `capstone_1_iot/tools.py`, `agent.py`, `test_tools.py` | All RAG + telemetry boundary edge cases hardened |
| **Phase 7** | `ingest.py`, `memory.py`, `tools.py` (client/hash/telemetry caches) | `< 1 ms` warm KB hash skip, single `PersistentClient` per `db_dir`, single JSON parse per file version |
| **Phase 8** | Root `query.py`, `test_rag.py` | `max_distance=1.30` calibrated; `5/5` out-of-domain refusals verified (`RAG: 25/25`, `15/15` target) |
| **Phase 9** | `knowledge_base/` cleanup, root `ingest.py`, `query.py`, `test_rag.py` | Removed 5 off-topic hackathon files (`30 → 8` chunks); added prompt-injection, code-ID & lexical grounding (`11/11` pytest green) |
