# IRF540N Thermal Derating & Fleet Triage Specification

## Linear Current Derating Curve
- Reference ambient/case temperature: `T_ref = 25.0 C`
- Maximum junction temperature: `T_max = 150.0 C`
- Rated continuous drain current at `T_ref`: `I_rated = 30.0 A`
- Enclosure continuous temperature limit: `T_enclosure_max = 85.0 C`
- For `-50.0 C <= temp_c <= 25.0 C`: `derating_factor = 1.0`, `derated_current_a = 30.0 A`, status `NOMINAL_NO_DERATING`.
- For `25.0 C < temp_c < 150.0 C`: `derating_factor = (150.0 - temp_c) / (150.0 - 25.0)`, `derated_current_a = 30.0 * derating_factor`.
  - If `temp_c <= 85.0 C`: status `DERATED_SAFE`.
  - If `temp_c > 85.0 C`: status `DERATED_FAULT` (exceeds IP65 enclosure limit).
- For `temp_c >= 150.0 C`: `derating_factor = 0.0`, `derated_current_a = 0.0 A`, status `THERMAL_SHUTDOWN`.

## Fleet Severity Classification Tiers
- `CRITICAL`: 2 or more simultaneous threshold faults, OR single-metric >15% overshoot (`vds_peak_v > 115.0 V`, `temp_c > 97.75 C`, or `bus_v < 15.3 V`).
- `FAULT`: Single threshold violation (`vds_peak_v > 100.0 V`, `temp_c > 85.0 C`, or `bus_v < 18.0 V`).
- `WARNING`: Within 5% guardband (`95.0 <= vds_peak_v <= 100.0 V`, `80.75 <= temp_c <= 85.0 C`, or `18.0 <= bus_v <= 18.9 V`).
- `HEALTHY`: All metrics strictly inside safe operating margins.

## Telemetry Quarantine Rules
- `invalid_record_type`: Non-dictionary JSON row.
- `missing_node_id`: Missing, `null`, non-string, or empty/whitespace `node_id`.
- `nan_or_null_metric`: `null`, `"NaN"`, `NaN`, or `Inf`/`-Inf` in `bus_v`, `vds_peak_v`, or `temp_c`.
- `non_numeric_metric`: Booleans or non-numeric strings (e.g., `"SENSOR_ERR"`).
- `unphysical_reading`: Missing metric keys or values outside physical bounds (`bus_v <= 0 V`, `vds_peak_v < 0 V`, `temp_c < -50.0 C`).
