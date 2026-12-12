"""IC screening and aggregation for representative-envelope heatmaps."""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
import pandas as pd

from limits import IC_LIMIT_TOLERANCE_KV, SAFETY_FACTOR, ic_screening_limits
from validation import RankedTimes


UNCLASSIFIED_FAULT = "Unclassified"
MISSING_CASE_PART = "(missing)"
_ALL_SELECTED = "__all_selected__"
_NO_GROUP = "__no_group__"
_NO_SPLIT = "__no_split__"
SFO_RANK_INDEX_SECONDS = RankedTimes.sfo_actual_s
TOV_RANK_INDEX_SECONDS = RankedTimes.tov_actual_s
HEATMAP_VALUE_NO_DATA = -1.0
HEATMAP_VALUE_NO_EXCEEDANCE = 0.0
HEATMAP_VALUE_SAFETY_BASE = 100.0
HEATMAP_VALUE_ACTUAL_BASE = 200.0
HEATMAP_VALUE_MAX = 300.0
HEATMAP_COLOR_NO_DATA = "#E5E7EB"
HEATMAP_COLOR_NO_EXCEEDANCE = "#D9EAD3"
HEATMAP_COLOR_SAFETY_LOW = "#FCE8A8"
HEATMAP_COLOR_SAFETY_HIGH = "#E3A622"
HEATMAP_COLOR_ACTUAL_LOW = "#F2B8B5"
HEATMAP_COLOR_ACTUAL_HIGH = "#C62828"
HEATMAP_COLOR_GOVERNING = "#1D4ED8"
HEATMAP_COLOR_LARGEST_EXCESS = "#FF0000"
HEATMAP_OUTLINE_WIDTH = 3
HEATMAP_LABEL_HIGHEST_INCIDENCE = "Highest incidence"
HEATMAP_LABEL_LARGEST_EXCESS = "Largest limit excess"

SCREENING_COLUMNS = [
    "Measurement", "Withstand type", "Case", "MM_ID", "Un", "Run", "Assessed samples",
    "Actual withstand exceeded", "Safety threshold exceeded", "Actual fault types",
    "Safety fault types", "Fault types seen", "Actual exceedance runs", "Safety exceedance runs",
    "Maximum voltage / withstand (%)", "Envelope voltage (kV peak)",
    "Withstand reference (kV peak)", "Safety threshold (kV peak)", "Envelope index (s)",
    "Recorded fault type",
]
FAULT_DETAIL_COLUMNS = [
    "Case", "MM_ID", "Run", "Fault type", "Assessed samples", "Actual exceeding samples",
    "Safety-threshold exceeding samples", "Actual withstand exceeded", "Safety threshold exceeded",
    "Maximum voltage / withstand (%)",
    "Envelope voltage (kV peak)", "Withstand reference (kV peak)",
    "Safety threshold (kV peak)", "Envelope index (s)", "Recorded fault type",
]
EXCLUSION_COLUMNS = [
    "Measurement", "Withstand type", "Case", "MM_ID", "Run", "Recorded fault type",
    "Un", "Exclusion reason", "Assessed samples", "Fault types seen", "Exclusion scope",
]


@dataclass(frozen=True)
class ICEnvelopeScreening:
    """Screened observations from merged Case × MM curves or run-resolved peaks."""

    eligible: pd.DataFrame
    fault_details: pd.DataFrame
    excluded: pd.DataFrame
    fault_types: tuple[str, ...]
    has_fault_metadata: bool


@dataclass(frozen=True)
class ICHeatmapPanel:
    """One interactive panel for a split value, including empty cells."""

    split_value: str | None
    y_axis: str | None
    x_axis: str
    group_x_by: str | None
    split_by: str | None
    row_labels: tuple[str, ...]
    column_labels: tuple[str, ...]
    column_groups: tuple[str, ...]
    cells: pd.DataFrame
    observation_label: str = "Eligible Case × MM envelopes"
    run_resolved: bool = False
    assessment: str = "ranked"

    @property
    def shows_cell_percentages(self) -> bool:
        return self.run_resolved or self.y_axis not in (None, "MM element")


def natural_sort_key(value: object) -> tuple[tuple[int, object], ...]:
    """Sort identifiers numerically where possible without losing source text."""
    parts = re.split(r"(\d+)", str(value))
    return tuple((0, int(part)) if part.isdigit() else (1, part.casefold()) for part in parts)


def case_name_dimensions(
    cases: list[str] | tuple[str, ...],
) -> tuple[pd.DataFrame, list[str], dict[str, int], str]:
    """Detect varying underscore-token dimensions without project-specific names."""
    case_values = sorted({str(case) for case in cases if pd.notna(case)}, key=natural_sort_key)
    tokens = [case.split("_") for case in case_values]
    max_parts = max((len(parts) for parts in tokens), default=0)
    dimension_values: dict[str, list[str]] = {}
    dimension_positions: dict[str, int] = {}
    used_names = {"case", "none", "mm element", "recorded fault type"}

    for position in range(max_parts):
        values = [
            parts[position].strip() if position < len(parts) and parts[position].strip() else MISSING_CASE_PART
            for parts in tokens
        ]
        if len(set(values)) <= 1:
            continue
        prefixes = [re.match(r"^([A-Za-z]+)", value) for value in values if value != MISSING_CASE_PART]
        prefix_values = [match.group(1) for match in prefixes if match]
        shared_prefix = (
            prefix_values[0]
            if len(prefix_values) == len(values)
            and len({prefix.casefold() for prefix in prefix_values}) == 1
            else None
        )
        name = shared_prefix or f"Part {position + 1}"
        base_name = name
        suffix = 2
        while name.casefold() in used_names:
            name = f"{base_name} ({suffix})"
            suffix += 1
        used_names.add(name.casefold())
        dimension_values[name] = values
        dimension_positions[name] = position

    records = [
        {"Case": case, **{name: values[index] for name, values in dimension_values.items()}}
        for index, case in enumerate(case_values)
    ]
    frame = pd.DataFrame(records, columns=["Case", *dimension_values])
    lengths = {len(parts) for parts in tokens}
    note = ""
    if len(lengths) > 1:
        note = (
            "Case names have different numbers of parts; absent parts are shown as "
            f"“{MISSING_CASE_PART}”."
        )
    return frame, list(dimension_values), dimension_positions, note


def _fault_label(value: object) -> str:
    if pd.isna(value):
        return UNCLASSIFIED_FAULT
    label = str(value).strip()
    if label.casefold() in {"", "nan", "none", "null", "na"}:
        return UNCLASSIFIED_FAULT
    return label


def _ordered_unique(values) -> tuple[str, ...]:
    return tuple(sorted({str(value) for value in values}, key=natural_sort_key))


def _source_run(value: object) -> int | float | str | None:
    if pd.isna(value):
        return None
    numeric = pd.to_numeric(pd.Series([value]), errors="coerce").iloc[0]
    if pd.notna(numeric) and np.isfinite(float(numeric)):
        number = float(numeric)
        return int(number) if number.is_integer() else number
    label = str(value).strip()
    return label or None


def _ordered_runs(values) -> tuple[int | float | str, ...]:
    runs = {_source_run(value) for value in values}
    return tuple(sorted((run for run in runs if run is not None), key=natural_sort_key))


def _limit_issue(limit: dict[str, object] | None) -> str:
    if limit is None:
        return "No MM-specific withstand limit is available"
    issue = str(limit.get("Limit_issue", "") or "").strip()
    return issue


def screen_ic_envelopes(
    normalized: pd.DataFrame,
    mm_blocks: pd.DataFrame | None,
    measurement: str,
    withstand: str,
    changeover_ms: float,
    safety_factor: float = SAFETY_FACTOR,
) -> ICEnvelopeScreening:
    """Screen each Case × MM ranked representative envelope once per threshold."""
    if measurement not in {"LG", "LL"}:
        raise ValueError("measurement must be 'LG' or 'LL'")
    if withstand not in {"SDPF", "SIWL"}:
        raise ValueError("withstand must be 'SDPF' or 'SIWL'")
    try:
        changeover = float(changeover_ms)
    except (TypeError, ValueError) as error:
        raise ValueError("changeover must be a finite positive number of milliseconds") from error
    if not np.isfinite(changeover) or changeover <= 0:
        raise ValueError("changeover must be a finite positive number of milliseconds")

    required = {"Case", "MM_ID", "Time_s", "Voltage_kV_peak"}
    missing = required - set(normalized.columns)
    if missing:
        raise ValueError(f"normalized Max_all data are missing columns: {', '.join(sorted(missing))}")

    limits = ic_screening_limits(mm_blocks, measurement, withstand, safety_factor)
    limit_lookup = {str(row["MM_ID"]): row for row in limits.to_dict("records")}
    frame = normalized.copy()
    frame["Case"] = frame["Case"].astype(str)
    frame["MM_ID"] = frame["MM_ID"].astype(str)
    frame["_screen_time"] = pd.to_numeric(frame["Time_s"], errors="coerce")
    frame["_screen_voltage"] = pd.to_numeric(frame["Voltage_kV_peak"], errors="coerce")
    if "Run" not in frame:
        frame["Run"] = pd.NA
    if "Fault_type" not in frame:
        frame["Fault_type"] = pd.NA
    frame["_fault_label"] = frame["Fault_type"].map(_fault_label)
    fault_types = _ordered_unique(frame["_fault_label"])
    has_fault_metadata = any(value != UNCLASSIFIED_FAULT for value in fault_types)

    changeover_s = changeover / 1000.0
    eligible_records: list[dict[str, object]] = []
    fault_records: list[dict[str, object]] = []
    excluded_records: list[dict[str, object]] = []
    for (case, mm_id), group in frame.groupby(["Case", "MM_ID"], sort=True, dropna=False):
        time_values = group["_screen_time"].to_numpy(dtype=float)
        segment_mask = time_values < changeover_s if withstand == "SIWL" else time_values >= changeover_s
        segment = group.iloc[np.flatnonzero(segment_mask)].copy()
        voltage_values = segment["_screen_voltage"].to_numpy(dtype=float)
        finite_mask = np.isfinite(segment["_screen_time"].to_numpy(dtype=float)) & np.isfinite(voltage_values)
        samples = segment.iloc[np.flatnonzero(finite_mask)].copy()
        fault_types_seen = _ordered_unique(group["_fault_label"])
        limit = limit_lookup.get(str(mm_id))
        issue = _limit_issue(limit)
        reasons: list[str] = []
        if samples.empty:
            reasons.append(f"No valid representative-envelope samples in the {withstand} segment")
        if issue:
            reasons.append(issue)
        if reasons:
            if samples.empty:
                run = None
                fault_type = UNCLASSIFIED_FAULT
            else:
                peak = samples.iloc[int(np.argmax(samples["_screen_voltage"].to_numpy(dtype=float)))]
                run = _source_run(peak["Run"])
                fault_type = _fault_label(peak["_fault_label"])
            excluded_records.append(
                {
                    "Measurement": measurement,
                    "Withstand type": withstand,
                    "Case": case,
                    "MM_ID": mm_id,
                    "Run": run if run is not None else pd.NA,
                    "Recorded fault type": fault_type,
                    "Un": limit.get("Un", np.nan) if limit is not None else np.nan,
                    "Exclusion reason": "; ".join(reasons),
                    "Assessed samples": int(len(samples)),
                    "Fault types seen": fault_types_seen,
                    "Exclusion scope": "Case × MM envelope",
                }
            )
            continue

        withstand_value = float(limit["Withstand_kV_peak"])
        safety_value = float(limit["Safety_threshold_kV_peak"])
        sample_voltages = samples["_screen_voltage"].to_numpy(dtype=float)
        actual_mask = sample_voltages > withstand_value + IC_LIMIT_TOLERANCE_KV
        safety_mask = sample_voltages > safety_value + IC_LIMIT_TOLERANCE_KV
        actual_faults = _ordered_unique(samples.loc[actual_mask, "_fault_label"])
        safety_faults = _ordered_unique(samples.loc[safety_mask, "_fault_label"])
        actual_runs = _ordered_runs(samples.loc[actual_mask, "Run"])
        safety_runs = _ordered_runs(samples.loc[safety_mask, "Run"])
        governing_position = int(np.argmax(sample_voltages))
        governing = samples.iloc[governing_position]
        maximum_voltage = float(sample_voltages[governing_position])
        governing_fault = _fault_label(governing["_fault_label"])
        base = {
            "Case": case,
            "MM_ID": mm_id,
            "Run": _source_run(governing["Run"]),
            "Un": float(limit["Un"]),
            "Assessed samples": int(len(samples)),
            "Withstand reference (kV peak)": withstand_value,
            "Safety threshold (kV peak)": safety_value,
        }
        eligible_records.append(
            {
                "Measurement": measurement,
                "Withstand type": withstand,
                **base,
                "Actual withstand exceeded": bool(actual_mask.any()),
                "Safety threshold exceeded": bool(safety_mask.any()),
                "Actual fault types": actual_faults,
                "Safety fault types": safety_faults,
                "Fault types seen": fault_types_seen,
                "Actual exceedance runs": actual_runs,
                "Safety exceedance runs": safety_runs,
                "Maximum voltage / withstand (%)": maximum_voltage / withstand_value * 100.0,
                "Envelope voltage (kV peak)": maximum_voltage,
                "Envelope index (s)": float(governing["_screen_time"]),
                "Recorded fault type": governing_fault,
            }
        )

        attributed_faults = set(actual_faults) | set(safety_faults)
        for fault_type in sorted(attributed_faults, key=natural_sort_key):
            fault_mask = samples["_fault_label"].eq(fault_type).to_numpy()
            fault_voltages = sample_voltages[fault_mask]
            fault_position = int(np.argmax(fault_voltages))
            fault_samples = samples.iloc[np.flatnonzero(fault_mask)]
            fault_governing = fault_samples.iloc[fault_position]
            fault_actual = actual_mask[fault_mask]
            fault_safety = safety_mask[fault_mask]
            fault_maximum = float(fault_voltages[fault_position])
            fault_records.append(
                {
                    "Case": case,
                    "MM_ID": mm_id,
                    "Run": _source_run(fault_governing["Run"]),
                    "Fault type": fault_type,
                    "Assessed samples": int(len(samples)),
                    "Actual exceeding samples": int(fault_actual.sum()),
                    "Safety-threshold exceeding samples": int(fault_safety.sum()),
                    "Actual withstand exceeded": bool(fault_actual.any()),
                    "Safety threshold exceeded": bool(fault_safety.any()),
                    "Maximum voltage / withstand (%)": fault_maximum / withstand_value * 100.0,
                    "Envelope voltage (kV peak)": fault_maximum,
                    "Withstand reference (kV peak)": withstand_value,
                    "Safety threshold (kV peak)": safety_value,
                    "Envelope index (s)": float(fault_governing["_screen_time"]),
                    "Recorded fault type": fault_type,
                }
            )

    return ICEnvelopeScreening(
        eligible=pd.DataFrame(eligible_records, columns=SCREENING_COLUMNS),
        fault_details=pd.DataFrame(fault_records, columns=FAULT_DETAIL_COLUMNS),
        excluded=pd.DataFrame(excluded_records, columns=EXCLUSION_COLUMNS),
        fault_types=fault_types,
        has_fault_metadata=has_fault_metadata,
    )


def screen_run_peak_data(
    run_peaks: pd.DataFrame,
    mm_blocks: pd.DataFrame | None,
    measurement: str,
    withstand: str,
    safety_factor: float = SAFETY_FACTOR,
    *,
    ranked_times: RankedTimes = RankedTimes(),
) -> ICEnvelopeScreening:
    """Screen the exported SFO or TOV point for each Case × Run × MM record."""
    if measurement not in {"LG", "LL"}:
        raise ValueError("measurement must be 'LG' or 'LL'")
    if withstand not in {"SDPF", "SIWL"}:
        raise ValueError("withstand must be 'SDPF' or 'SIWL'")

    point_name = "SFO" if withstand == "SIWL" else "TOV"
    metric = f"{measurement}_{point_name}_kV_peak"
    _, _, rank_index = ranked_times.point(withstand == "SIWL")
    limits = ic_screening_limits(mm_blocks, measurement, withstand, safety_factor)
    limit_lookup = {str(row["MM_ID"]): row for row in limits.to_dict("records")}
    frame = run_peaks.copy()
    for column in ("Case", "MM_ID"):
        if column not in frame:
            raise ValueError(f"Run-envelope peak data are missing {column}.")
        frame[column] = frame[column].astype(str).str.strip()
    if "Run" not in frame or metric not in frame:
        raise ValueError(f"Run-envelope peak data are missing {metric} or Run.")
    if "Fault_type" not in frame:
        frame["Fault_type"] = pd.NA
    frame["Run"] = frame["Run"].map(_source_run)
    frame["Fault_type"] = frame["Fault_type"].map(_fault_label)
    frame[metric] = pd.to_numeric(frame[metric], errors="coerce")
    fault_types = _ordered_unique(frame["Fault_type"])
    has_fault_metadata = any(value != UNCLASSIFIED_FAULT for value in fault_types)

    eligible_records: list[dict[str, object]] = []
    fault_records: list[dict[str, object]] = []
    excluded_records: list[dict[str, object]] = []
    for row in frame.to_dict("records"):
        case = str(row["Case"])
        mm_id = str(row["MM_ID"])
        run = row["Run"]
        fault_type = str(row["Fault_type"])
        value = row[metric]
        limit = limit_lookup.get(mm_id)
        reasons: list[str] = []
        if value is None or pd.isna(value) or not np.isfinite(float(value)):
            reasons.append(f"No usable {point_name} peak is available")
        issue = _limit_issue(limit)
        if issue:
            reasons.append(issue)
        if reasons:
            excluded_records.append(
                {
                    "Measurement": measurement,
                    "Withstand type": withstand,
                    "Case": case,
                    "MM_ID": mm_id,
                    "Run": run if run is not None else pd.NA,
                    "Recorded fault type": fault_type,
                    "Un": limit.get("Un", np.nan) if limit is not None else np.nan,
                    "Exclusion reason": "; ".join(reasons),
                    "Assessed samples": 0,
                    "Fault types seen": (fault_type,),
                    "Exclusion scope": "Run/MM observation",
                }
            )
            continue

        voltage = float(value)
        withstand_value = float(limit["Withstand_kV_peak"])
        safety_value = float(limit["Safety_threshold_kV_peak"])
        actual = voltage > withstand_value + IC_LIMIT_TOLERANCE_KV
        safety = voltage > safety_value + IC_LIMIT_TOLERANCE_KV
        actual_faults = (fault_type,) if actual else ()
        safety_faults = (fault_type,) if safety else ()
        eligible_records.append(
            {
                "Measurement": measurement,
                "Withstand type": withstand,
                "Case": case,
                "MM_ID": mm_id,
                "Run": run,
                "Un": float(limit["Un"]),
                "Assessed samples": 1,
                "Actual withstand exceeded": actual,
                "Safety threshold exceeded": safety,
                "Actual fault types": actual_faults,
                "Safety fault types": safety_faults,
                "Fault types seen": (fault_type,),
                "Actual exceedance runs": (run,) if actual and run is not None else (),
                "Safety exceedance runs": (run,) if safety and run is not None else (),
                "Maximum voltage / withstand (%)": voltage / withstand_value * 100.0,
                "Envelope voltage (kV peak)": voltage,
                "Withstand reference (kV peak)": withstand_value,
                "Safety threshold (kV peak)": safety_value,
                "Envelope index (s)": rank_index,
                "Recorded fault type": fault_type,
            }
        )
        if has_fault_metadata and fault_type != UNCLASSIFIED_FAULT and (actual or safety):
            fault_records.append(
                {
                    "Case": case,
                    "MM_ID": mm_id,
                    "Run": run,
                    "Fault type": fault_type,
                    "Assessed samples": 1,
                    "Actual exceeding samples": int(actual),
                    "Safety-threshold exceeding samples": int(safety),
                    "Actual withstand exceeded": actual,
                    "Safety threshold exceeded": safety,
                    "Maximum voltage / withstand (%)": voltage / withstand_value * 100.0,
                    "Envelope voltage (kV peak)": voltage,
                    "Withstand reference (kV peak)": withstand_value,
                    "Safety threshold (kV peak)": safety_value,
                    "Envelope index (s)": rank_index,
                    "Recorded fault type": fault_type,
                }
            )

    return ICEnvelopeScreening(
        eligible=pd.DataFrame(eligible_records, columns=SCREENING_COLUMNS),
        fault_details=pd.DataFrame(fault_records, columns=FAULT_DETAIL_COLUMNS),
        excluded=pd.DataFrame(excluded_records, columns=EXCLUSION_COLUMNS),
        fault_types=fault_types,
        has_fault_metadata=has_fault_metadata,
    )


SUSTAINED_DETAIL_COLUMNS = [
    "Sustained phase", "Episode start (s)", "Episode duration (s)", "Minimum duration (ms)", "Frequency (Hz)",
]


def screen_sustained_sdpf(
    results: pd.DataFrame, mm_blocks: pd.DataFrame, cases: list[str], mms: list[str], measurement: str,
) -> ICEnvelopeScreening:
    """Adapt verified Analyser outcomes to the existing run/MM heatmap aggregator."""
    frame = results.loc[
        results["Measurement"].eq(measurement) & results["Case"].isin(cases) & results["MM_ID"].isin(mms)
    ]
    limits = ic_screening_limits(mm_blocks, measurement, "SDPF", SAFETY_FACTOR)
    lookup = {str(row["MM_ID"]): row for row in limits.to_dict("records")}
    eligible, excluded = [], []
    mismatches = {}
    faults = _ordered_unique(frame["Fault_type"].map(_fault_label))
    # Local to this measurement and selection. Recheck any changed pair, even for the same MM.
    verified_limits: dict[str, tuple[float, float]] = {}
    for row in frame.to_dict("records"):
        mm = str(row["MM_ID"])
        fault = _fault_label(row["Fault_type"])
        limit = lookup.get(mm)
        identity = {
            "Measurement": measurement, "Withstand type": "SDPF", "Case": row["Case"],
            "MM_ID": mm, "Run": int(row["Run"]), "Recorded fault type": fault, "Fault types seen": (fault,),
            "Un": limit.get("Un", np.nan) if limit else np.nan,
        }
        if row["Status"] == "not_assessed":
            excluded.append({
                **identity, "Exclusion scope": "Run/MM observation", "Assessed samples": 0,
                "Exclusion reason": "Not assessed by the Analyser",
            })
            continue
        exported = (row["SDPF_kV_peak"], row["Safety_kV_peak"])
        if verified_limits.get(mm) != exported:
            expected = (limit["Withstand_kV_peak"], limit["Safety_threshold_kV_peak"]) if not _limit_issue(limit) else None
            if expected is None or not np.allclose(expected, exported, rtol=1e-9, atol=1e-9):
                workbook = "workbook limit unavailable" if expected is None else f"workbook {expected[0]:.12g}/{expected[1]:.12g}"
                mismatches[mm] = f"{mm} ({measurement}: Analyser {exported[0]:.12g}/{exported[1]:.12g}; {workbook}, kV peak)"
                continue
            verified_limits[mm] = exported
        actual = row["Status"] == "actual"
        safety = actual or row["Status"] == "margin"
        voltage = row["Episode_peak_kV"]
        eligible.append({
            **identity, "Assessed samples": 1, "Actual withstand exceeded": actual,
            "Safety threshold exceeded": safety, "Actual fault types": (fault,) if actual else (),
            "Safety fault types": (fault,) if safety else (),
            "Actual exceedance runs": (identity["Run"],) if actual else (),
            "Safety exceedance runs": (identity["Run"],) if safety else (),
            "Maximum voltage / withstand (%)": voltage / exported[0] * 100.0,
            "Envelope voltage (kV peak)": voltage,
            "Withstand reference (kV peak)": exported[0], "Safety threshold (kV peak)": exported[1],
            "Envelope index (s)": np.nan, "Sustained phase": row["Phase"],
            "Episode start (s)": row["Episode_start_s"], "Episode duration (s)": row["Episode_duration_s"],
            "Minimum duration (ms)": row["Minimum_duration_ms"], "Frequency (Hz)": row["Frequency_Hz"],
        })
    if mismatches:
        raise ValueError("Effective limit mismatch: " + "; ".join(mismatches.values()))
    return ICEnvelopeScreening(
        eligible=pd.DataFrame(eligible, columns=[*SCREENING_COLUMNS, *SUSTAINED_DETAIL_COLUMNS]),
        fault_details=pd.DataFrame(columns=FAULT_DETAIL_COLUMNS),
        excluded=pd.DataFrame(excluded, columns=EXCLUSION_COLUMNS),
        fault_types=faults,
        has_fault_metadata=any(value != UNCLASSIFIED_FAULT for value in faults),
    )


def add_missing_envelope_exclusions(
    eligible: pd.DataFrame,
    excluded: pd.DataFrame,
    cases: list[str] | tuple[str, ...],
    mms: list[str] | tuple[str, ...],
    mm_blocks: pd.DataFrame | None,
    measurement: str,
    withstand: str,
    run_resolved: bool = False,
) -> pd.DataFrame:
    """Report selected Case × MM pairs absent from the active heatmap source."""
    known = set()
    for frame in (eligible, excluded):
        if {"Case", "MM_ID"}.issubset(frame.columns):
            known.update(zip(frame["Case"].astype(str), frame["MM_ID"].astype(str)))
    limits = ic_screening_limits(mm_blocks, measurement, withstand)
    voltage_by_mm = dict(zip(limits["MM_ID"].astype(str), limits["Un"]))
    missing = [
        (str(case), str(mm_id))
        for case in cases
        for mm_id in mms
        if (str(case), str(mm_id)) not in known
    ]
    if not missing:
        return excluded.copy()
    exclusion_reason = (
        "No Case × MM records are present in the run-peaks source"
        if run_resolved
        else f"No Case × MM envelope is present in the {measurement} source"
    )
    records = [
        {
            "Measurement": measurement,
            "Withstand type": withstand,
            "Case": case,
            "MM_ID": mm_id,
            "Run": pd.NA,
            "Recorded fault type": pd.NA,
            "Un": voltage_by_mm.get(mm_id, np.nan),
            "Exclusion reason": exclusion_reason,
            "Assessed samples": 0,
            "Fault types seen": (),
            "Exclusion scope": "Missing Case × MM pair",
        }
        for case, mm_id in missing
    ]
    return pd.concat(
        [excluded, pd.DataFrame(records, columns=EXCLUSION_COLUMNS)],
        ignore_index=True,
    )


def _frame_with_dimensions(frame: pd.DataFrame, dimensions: pd.DataFrame) -> pd.DataFrame:
    result = frame.copy()
    if "Case" not in result:
        return result
    result["Case"] = result["Case"].astype(str)
    if dimensions.empty:
        return result
    return result.merge(dimensions, on="Case", how="left", validate="many_to_one")


def _cell_cases(values) -> str:
    cases = sorted({str(value) for value in values if pd.notna(value)}, key=natural_sort_key)
    shown = cases[:8]
    suffix = f", … (+{len(cases) - len(shown)})" if len(cases) > len(shown) else ""
    return ", ".join(shown) + suffix


def _percent_label(value: object) -> str:
    if pd.isna(value):
        return "—"
    number = float(value)
    if number == 0:
        return "0%"
    if number < 1:
        return "<1%"
    return f"{number:.1f}%".replace(".0%", "%")


def _compact_case_label(case: str, omitted_positions: set[int]) -> str:
    parts = case.split("_")
    compact = "_".join(part for position, part in enumerate(parts) if position not in omitted_positions)
    return compact or case


def _maximum_details(frame: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    detail_columns = [
        *keys, "Maximum voltage / withstand (%)", "Envelope voltage (kV peak)",
        "Withstand reference (kV peak)", "Safety threshold (kV peak)", "Envelope index (s)",
        "Case", "MM_ID", "Run", "Recorded fault type",
    ]
    if frame.empty or "Maximum voltage / withstand (%)" not in frame:
        return pd.DataFrame(columns=detail_columns)
    if "Sustained phase" in frame:
        detail_columns.extend(SUSTAINED_DETAIL_COLUMNS)
        qualified = frame.loc[frame["Actual withstand exceeded"] | frame["Safety threshold exceeded"]]
        return qualified.sort_values(
            ["Actual withstand exceeded", "Maximum voltage / withstand (%)"],
            ascending=False, kind="stable",
        ).loc[:, detail_columns].drop_duplicates(keys)
    positions = frame.groupby(keys, sort=False)["Maximum voltage / withstand (%)"].idxmax()
    return frame.loc[positions, detail_columns].drop_duplicates(keys)


def aggregate_ic_heatmaps(
    eligible: pd.DataFrame,
    excluded: pd.DataFrame,
    dimensions: pd.DataFrame,
    *,
    y_axis: str | None,
    x_axis: str,
    group_x_by: str | None,
    split_by: str | None,
    split_values: list[str] | tuple[str, ...],
    dimension_positions: dict[str, int] | None = None,
    run_axes: tuple[str, ...] = (),
    observation_label: str = "Eligible Case × MM envelopes",
    run_resolved: bool = False,
    assessment: str = "ranked",
) -> list[ICHeatmapPanel]:
    """Pool eligible observations into heatmap panels."""
    eligible_scope = eligible.copy()
    eligible_scope["Eligible"] = True
    excluded_scope = excluded.copy()
    excluded_scope["Eligible"] = False
    scope = pd.concat([eligible_scope, excluded_scope], ignore_index=True, sort=False)
    if scope.empty:
        return []
    scope["Case"] = scope["Case"].astype(str)
    scope["MM_ID"] = scope["MM_ID"].astype(str)
    scope = _frame_with_dimensions(scope, dimensions)

    dimension_names = set(dimensions.columns) - {"Case"}
    for selected in (x_axis, group_x_by, split_by):
        if selected is not None and selected != "Case" and selected not in dimension_names:
            raise ValueError(f"unknown case-name dimension: {selected}")
    if y_axis not in {None, "MM element", *dimension_names, *run_axes}:
        raise ValueError(f"unknown Y-axis grouping: {y_axis}")
    if x_axis != "Case" and x_axis == group_x_by:
        raise ValueError("X-axis and Group X by cannot use the same dimension")
    dimensions_in_use = [
        value
        for value in (y_axis, x_axis if x_axis != "Case" else None, group_x_by, split_by)
        if value in dimension_names
    ]
    if len(dimensions_in_use) != len(set(dimensions_in_use)):
        raise ValueError("a case-name dimension can be used in only one grouping control")

    x_column = "Case" if x_axis == "Case" else x_axis
    group_column = group_x_by
    split_column = split_by
    scope["_group_value"] = (
        scope[group_column].fillna(MISSING_CASE_PART).astype(str) if group_column else _NO_GROUP
    )
    scope["_split_value"] = (
        scope[split_column].fillna(MISSING_CASE_PART).astype(str) if split_column else _NO_SPLIT
    )
    scope["_x_value"] = scope[x_column].fillna(MISSING_CASE_PART).astype(str)
    if y_axis == "MM element":
        scope["_row_value"] = scope["MM_ID"].astype(str)
    elif y_axis in run_axes:
        if y_axis == "Run":
            scope["_row_value"] = scope["Run"].map(
                lambda value: (
                    str(_source_run(value))
                    if _source_run(value) is not None
                    else pd.NA
                )
            )
        else:
            scope["_row_value"] = scope[y_axis].fillna(UNCLASSIFIED_FAULT).astype(str)
    elif y_axis is not None:
        scope["_row_value"] = scope[y_axis].fillna(MISSING_CASE_PART).astype(str)

    if split_column is None:
        displayed_splits: list[str | None] = [None]
    else:
        available_splits = sorted(scope["_split_value"].unique().tolist(), key=natural_sort_key)
        selected_splits = {str(value) for value in split_values}
        displayed_splits = [value for value in available_splits if value in selected_splits]
        if not displayed_splits:
            return []

    omitted_positions = {
        (dimension_positions or {})[dimension]
        for dimension in (y_axis, group_x_by, split_by)
        if dimension in dimension_names and dimension in (dimension_positions or {})
    }
    panels: list[ICHeatmapPanel] = []
    for split_value in displayed_splits:
        panel_scope = scope.loc[
            scope["_split_value"].eq(_NO_SPLIT if split_value is None else split_value)
        ].copy()
        group_values = sorted(panel_scope["_group_value"].unique().tolist(), key=natural_sort_key)
        column_records: list[dict[str, object]] = []
        column_codes: dict[tuple[str, str], int] = {}
        for group_value in group_values:
            group_rows = panel_scope.loc[panel_scope["_group_value"].eq(group_value)]
            x_values = sorted(group_rows["_x_value"].unique().tolist(), key=natural_sort_key)
            for x_value in x_values:
                column_codes[(group_value, x_value)] = len(column_records)
                column_records.append(
                    {
                        "column_index": len(column_records),
                        "group_value": group_value,
                        "x_value": x_value,
                        "original_case": x_value if x_axis == "Case" else "",
                    }
                )
        if not column_records:
            continue

        if y_axis is None:
            row_values = [_ALL_SELECTED]
            row_labels = ["All selected"]
        else:
            row_values = sorted(
                panel_scope["_row_value"].dropna().astype(str).unique().tolist(),
                key=natural_sort_key,
            )
            row_labels = list(row_values)
        if not row_values:
            continue
        row_codes = {value: index for index, value in enumerate(row_values)}
        column_labels = [str(item["x_value"]) for item in column_records]
        if x_axis == "Case":
            column_labels = [
                _compact_case_label(str(item["original_case"]), omitted_positions)
                for item in column_records
            ]
            duplicates: dict[tuple[str, str], int] = {}
            for item, label in zip(column_records, column_labels):
                pair = (str(item["group_value"]), label)
                duplicates[pair] = duplicates.get(pair, 0) + 1
            for index, (item, label) in enumerate(zip(column_records, column_labels)):
                if duplicates[(str(item["group_value"]), label)] > 1:
                    column_labels[index] = str(item["original_case"])

        panel_scope["column_index"] = [
            column_codes[(group_value, x_value)]
            for group_value, x_value in zip(panel_scope["_group_value"], panel_scope["_x_value"])
        ]
        eligible_panel = panel_scope.loc[panel_scope["Eligible"]].copy().reset_index(drop=True)

        grid = pd.MultiIndex.from_product(
            [range(len(row_values)), range(len(column_records))],
            names=["row_index", "column_index"],
        ).to_frame(index=False)
        eligible_column = observation_label
        grid[eligible_column] = 0
        grid["Actual withstand exceedances"] = 0
        grid["Safety-threshold exceedances"] = 0
        grid["_actual_limit_excess_kv"] = np.nan
        grid["_safety_limit_excess_kv"] = np.nan

        if not eligible_panel.empty:
            if y_axis is None:
                eligible_panel["row_index"] = 0
            else:
                eligible_panel["row_index"] = eligible_panel["_row_value"].astype(str).map(row_codes)
            counts = (
                eligible_panel.groupby(["row_index", "column_index"], sort=False)
                .agg(
                    **{
                        eligible_column: ("Case", "size"),
                        "Actual withstand exceedances": ("Actual withstand exceeded", "sum"),
                        "Safety-threshold exceedances": ("Safety threshold exceeded", "sum"),
                    }
                )
                .reset_index()
            )
            grid = grid.drop(
                columns=[
                    eligible_column,
                    "Actual withstand exceedances",
                    "Safety-threshold exceedances",
                    "_actual_limit_excess_kv",
                    "_safety_limit_excess_kv",
                ]
            ).merge(counts, on=["row_index", "column_index"], how="left")
            actual_exceeded = eligible_panel["Actual withstand exceeded"].fillna(False).to_numpy(dtype=bool)
            safety_exceeded = eligible_panel["Safety threshold exceeded"].fillna(False).to_numpy(dtype=bool)
            voltage = eligible_panel["Envelope voltage (kV peak)"].to_numpy(dtype=float)
            eligible_panel["_actual_limit_excess_kv"] = np.where(
                actual_exceeded,
                voltage - eligible_panel["Withstand reference (kV peak)"].to_numpy(dtype=float),
                np.nan,
            )
            eligible_panel["_safety_limit_excess_kv"] = np.where(
                safety_exceeded & ~actual_exceeded,
                voltage - eligible_panel["Safety threshold (kV peak)"].to_numpy(dtype=float),
                np.nan,
            )
            excesses = (
                eligible_panel.groupby(["row_index", "column_index"], sort=False)
                .agg(
                    _actual_limit_excess_kv=("_actual_limit_excess_kv", "max"),
                    _safety_limit_excess_kv=("_safety_limit_excess_kv", "max"),
                )
                .reset_index()
            )
            grid = grid.merge(excesses, on=["row_index", "column_index"], how="left")

        for column in (
            eligible_column,
            "Actual withstand exceedances",
            "Safety-threshold exceedances",
        ):
            grid[column] = grid[column].fillna(0).astype(int)
        denominator = grid[eligible_column].to_numpy(dtype=float)
        grid["Actual withstand (%)"] = np.divide(
            grid["Actual withstand exceedances"].to_numpy(dtype=float) * 100.0,
            denominator,
            out=np.full(len(grid), np.nan),
            where=denominator > 0,
        )
        grid["Safety threshold (%)"] = np.divide(
            grid["Safety-threshold exceedances"].to_numpy(dtype=float) * 100.0,
            denominator,
            out=np.full(len(grid), np.nan),
            where=denominator > 0,
        )
        grid["Safety-only (%)"] = np.divide(
            np.maximum(
                grid["Safety-threshold exceedances"].to_numpy(dtype=float)
                - grid["Actual withstand exceedances"].to_numpy(dtype=float),
                0.0,
            )
            * 100.0,
            denominator,
            out=np.full(len(grid), np.nan),
            where=denominator > 0,
        )
        grid["Y"] = grid["row_index"].map(dict(enumerate(row_labels)))
        grid["X"] = grid["column_index"].map(dict(enumerate(column_labels)))
        grid["Group X"] = grid["column_index"].map(
            dict(enumerate([str(item["group_value"]) for item in column_records]))
        )

        if not eligible_panel.empty:
            keys = ["row_index", "column_index"]
            details = _maximum_details(eligible_panel, keys)
            if not details.empty:
                grid = grid.merge(details, on=keys, how="left")
            else:
                for column in (
                    "Maximum voltage / withstand (%)",
                    "Envelope voltage (kV peak)",
                    "Withstand reference (kV peak)",
                    "Safety threshold (kV peak)",
                    "Envelope index (s)",
                    "Case",
                    "MM_ID",
                    "Run",
                    "Recorded fault type",
                ):
                    grid[column] = pd.NA

            case_groups = eligible_panel.groupby(
                ["row_index", "column_index"], sort=False
            )["Case"].agg(_cell_cases)
            case_table = case_groups.rename("Cases in cell").reset_index()
            grid = grid.merge(case_table, on=keys, how="left")
        else:
            for column in (
                "Maximum voltage / withstand (%)",
                "Envelope voltage (kV peak)",
                "Withstand reference (kV peak)",
                "Safety threshold (kV peak)",
                "Envelope index (s)",
                "Case",
                "MM_ID",
                "Run",
                "Recorded fault type",
                "Cases in cell",
            ):
                grid[column] = pd.NA

        grid["Governing cell"] = False
        grid["Largest limit excess cell"] = False
        denominator = grid[eligible_column].to_numpy(dtype=int)
        actual_count = grid["Actual withstand exceedances"].to_numpy(dtype=int)
        safety_count = grid["Safety-threshold exceedances"].to_numpy(dtype=int)
        actual_pct = grid["Actual withstand (%)"].to_numpy(dtype=float)
        safety_pct = grid["Safety threshold (%)"].to_numpy(dtype=float)
        grid["Heatmap value"] = np.select(
            [denominator == 0, actual_count > 0, safety_count > 0],
            [
                HEATMAP_VALUE_NO_DATA,
                HEATMAP_VALUE_ACTUAL_BASE + np.nan_to_num(actual_pct),
                HEATMAP_VALUE_SAFETY_BASE + np.nan_to_num(safety_pct),
            ],
            default=HEATMAP_VALUE_NO_EXCEEDANCE,
        )
        grid["Cell text"] = [
            "—"
            if denominator[index] == 0
            else (
                f"{_percent_label(actual_pct[index])}"
                f"<br>{_percent_label(safety_pct[index])}"
            )
            for index in range(len(grid))
        ]
        column_groups = tuple(str(item["group_value"]) for item in column_records)
        if group_column is None:
            column_groups = tuple("" for _ in column_groups)
        panels.append(
            ICHeatmapPanel(
                split_value=split_value,
                y_axis=y_axis,
                x_axis=x_axis,
                group_x_by=group_x_by,
                split_by=split_by,
                row_labels=tuple(row_labels),
                column_labels=tuple(column_labels),
                column_groups=column_groups,
                cells=grid,
                observation_label=observation_label,
                run_resolved=run_resolved,
                assessment=assessment,
            )
        )

    all_cells = pd.concat([panel.cells for panel in panels], ignore_index=True) if panels else pd.DataFrame()
    if all_cells.empty:
        return panels
    has_actual = all_cells["Actual withstand exceedances"].gt(0)
    if has_actual.any():
        candidates = all_cells.loc[has_actual, "Actual withstand (%)"]
        governing_value = float(candidates.max())
        governing_mask = has_actual & np.isclose(
            all_cells["Actual withstand (%)"].to_numpy(dtype=float),
            governing_value,
            rtol=0.0,
            atol=1e-12,
            equal_nan=False,
        )
    else:
        has_safety = all_cells["Safety-threshold exceedances"].gt(0)
        if has_safety.any():
            candidates = all_cells.loc[has_safety, "Safety threshold (%)"]
            governing_value = float(candidates.max())
            governing_mask = has_safety & np.isclose(
                all_cells["Safety threshold (%)"].to_numpy(dtype=float),
                governing_value,
                rtol=0.0,
                atol=1e-12,
                equal_nan=False,
            )
        else:
            governing_mask = pd.Series(False, index=all_cells.index)
    actual_excess = all_cells["_actual_limit_excess_kv"]
    if actual_excess.notna().any():
        excess_values = actual_excess.to_numpy(dtype=float)
    else:
        excess_values = all_cells["_safety_limit_excess_kv"].to_numpy(dtype=float)
    has_excess = np.isfinite(excess_values)
    if has_excess.any():
        largest_excess = float(excess_values[has_excess].max())
        largest_excess_mask = has_excess & np.isclose(
            excess_values,
            largest_excess,
            rtol=0.0,
            atol=1e-12,
        )
    else:
        largest_excess_mask = np.zeros(len(all_cells), dtype=bool)
    offset = 0
    for panel in panels:
        end = offset + len(panel.cells)
        panel.cells.loc[:, "Governing cell"] = governing_mask.iloc[offset:end].to_numpy()
        panel.cells.loc[:, "Largest limit excess cell"] = largest_excess_mask[offset:end]
        panel.cells.pop("_actual_limit_excess_kv")
        panel.cells.pop("_safety_limit_excess_kv")
        offset = end
    return panels
