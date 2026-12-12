"""Input validation for voltage-envelope sources."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_DOWN
from math import isclose

import numpy as np
import pandas as pd


ENVELOPE_COLUMNS = (
    "Time (s)",
    "Max_A",
    "Max_B",
    "Max_C",
    "MM_name_A",
    "MM_name_B",
    "MM_name_C",
    "Max_all",
    "Case",
    "Run",
    "Fault_type",
    "MM_name_all",
)
NUMERIC_ENVELOPE_COLUMNS = ("Time (s)", "Max_A", "Max_B", "Max_C", "Max_all", "Run")
MM_COLUMNS = (
    "Group",
    "Un",
    "Um",
    "SDPF_LG",
    "SDPF_LL",
    "SIWL_LG",
    "SIWL_LL",
    "LIWL",
)
RUN_PEAK_COLUMNS = (
    "Case",
    "Run",
    "Fault_type",
    "MM_ID",
    "LG_SFO_kV_peak",
    "LG_TOV_kV_peak",
    "LL_SFO_kV_peak",
    "LL_TOV_kV_peak",
)
RUN_PEAK_VALUE_COLUMNS = RUN_PEAK_COLUMNS[4:]
RUN_PEAK_RANK_TOLERANCE_KV = 1e-9
RUN_PEAK_EXPORT_DECIMALS = 1
RANK_TIME_COLUMNS = ("SFO_time_s", "TOV_time_s", "SFO_requested_s", "TOV_requested_s")
RANK_TIME_TOLERANCE_S = 1e-12


@dataclass(frozen=True)
class RankedTimes:
    """Requested points and actual samples on the exported representative grid."""

    step_s: float = 0.002
    sfo_requested_s: float = 0.004
    sfo_actual_s: float = 0.004
    tov_requested_s: float = 0.020
    tov_actual_s: float = 0.020

    @classmethod
    def read(cls, payload: object) -> RankedTimes:
        fields = {"step_s", "sfo_requested_s", "sfo_actual_s", "tov_requested_s", "tov_actual_s"}
        if not isinstance(payload, dict) or payload.keys() != fields:
            raise ValueError("ranked_times must state the grid step and both requested and actual points")
        if not all(type(value) in (int, float) and 0 <= value <= 10 for value in payload.values()):
            raise ValueError("ranked_times must contain finite numeric seconds between 0 and 10")
        times = cls(**payload)
        if not isclose(times.step_s, cls.step_s, rel_tol=0, abs_tol=RANK_TIME_TOLERANCE_S):
            raise ValueError("ranked_times grid step must be 0.002 s")
        if times.tov_requested_s <= 0:
            raise ValueError("requested TOV rank must be greater than zero")
        step = Decimal("0.002")
        for label, requested, actual in [
            ("SFO", times.sfo_requested_s, times.sfo_actual_s),
            ("TOV", times.tov_requested_s, times.tov_actual_s),
        ]:
            nearest = (Decimal(str(requested)) / step).to_integral_value(rounding=ROUND_HALF_DOWN) * step
            if not isclose(actual, float(nearest), rel_tol=0, abs_tol=RANK_TIME_TOLERANCE_S):
                raise ValueError(f"{label} actual rank must be the nearest 2 ms grid point (earlier at a tie)")
        return times

    def verify_peak_rows(self, frame: pd.DataFrame) -> None:
        if frame.empty or not set(RANK_TIME_COLUMNS).issubset(frame.columns):
            raise ValueError("all four ranked-time columns are required in RunEnvelopePeaks.csv.gz")
        values = (self.sfo_actual_s, self.tov_actual_s, self.sfo_requested_s, self.tov_requested_s)
        for column, expected in zip(RANK_TIME_COLUMNS, values):
            actual = pd.to_numeric(frame[column], errors="coerce").to_numpy(dtype=float, na_value=np.nan)
            if not np.isclose(actual, expected, rtol=0, atol=RANK_TIME_TOLERANCE_S).all():
                raise ValueError(f"{column} disagrees with the Results ZIP ranked_times metadata")

    def point(self, is_sfo: bool) -> tuple[str, float, float]:
        return ("SFO", self.sfo_requested_s, self.sfo_actual_s) if is_sfo else (
            "TOV", self.tov_requested_s, self.tov_actual_s
        )



@dataclass(frozen=True)
class PeakMatchResult:
    status: str
    message: str
    matched_points: int = 0
    total_points: int = 0
    mismatched_points: int = 0
    missing_points: int = 0
    warning_message: str = ""


def compare_representative_peak_points(
    lg: pd.DataFrame | None,
    ll: pd.DataFrame | None,
    run_peaks: pd.DataFrame,
) -> PeakMatchResult:
    """Match prepared LG/LL rank points against the validated peak lookup."""
    envelope_specs = (
        ("LG", lg, "LG_SFO_kV_peak", "LG_TOV_kV_peak"),
        ("LL", ll, "LL_SFO_kV_peak", "LL_TOV_kV_peak"),
    )
    key_columns = ["Case", "Run", "MM_ID"]
    required_envelope_columns = {"Case", "Run", "MM_name_all", "Time (s)", "Max_all"}
    if lg is None or ll is None:
        return PeakMatchResult(
            "unusable",
            "Peak check unavailable: both valid LG and LL envelopes are required.",
            warning_message="Run peaks could not be checked because valid LG/LL envelopes are unavailable. Run-level heatmaps are off.",
        )
    for measurement, frame, _, _ in envelope_specs:
        if frame is None or not required_envelope_columns.issubset(frame.columns):
            return PeakMatchResult(
                "unusable",
                f"Peak check unavailable: the {measurement} envelope is missing required matching columns.",
                warning_message=f"Run peaks could not be checked because the {measurement} envelope is unusable. Run-level heatmaps are off.",
            )
    if not set(key_columns + list(RUN_PEAK_VALUE_COLUMNS)).issubset(run_peaks.columns):
        return PeakMatchResult(
            "unusable",
            "Peak check unavailable: RunEnvelopePeaks.csv.gz is missing required identity or value columns.",
            warning_message="RunEnvelopePeaks.csv.gz is unusable. Run-level heatmaps are off; see Data & references → Validation.",
        )

    point_frames: list[pd.DataFrame] = []
    group_counts: dict[str, int] = {}
    metric_indices = {column: index for index, column in enumerate(RUN_PEAK_VALUE_COLUMNS)}
    for measurement, frame, sfo_column, tov_column in envelope_specs:
        samples = frame.loc[
            frame["Time (s)"].isin((0.004, 0.020)),
            ["Time (s)", "Case", "Run", "MM_name_all", "Max_all"],
        ].copy()
        samples["Max_all"] = pd.to_numeric(samples["Max_all"], errors="coerce")
        finite = np.isfinite(samples["Max_all"].to_numpy(dtype=float, na_value=np.nan))
        samples = samples.loc[finite].copy()
        samples["Rank_s"] = samples.pop("Time (s)")
        samples["Envelope_kV"] = samples.pop("Max_all")
        samples["Case"] = samples["Case"].astype("string")
        samples["MM_ID"] = samples.pop("MM_name_all").astype("string")
        samples["Measurement"] = measurement
        samples["Peak_index"] = samples["Rank_s"].map(
            {0.004: metric_indices[sfo_column], 0.020: metric_indices[tov_column]}
        )
        for rank_s in (0.004, 0.020):
            group_counts[f"{measurement} {rank_s * 1000:g} ms"] = int(
                samples["Rank_s"].eq(rank_s).sum()
            )
        point_frames.append(samples)

    points = pd.concat(point_frames, ignore_index=True)
    total_points = len(points)
    empty_groups = [group for group, count in group_counts.items() if count == 0]
    if total_points == 0:
        return PeakMatchResult(
            "no_points",
            "Peak check unavailable: no finite LG/LL Max_all samples exist at the 0.004 s and 0.020 s ranked points.",
            warning_message="Run peaks could not be checked: no comparable LG/LL ranked points are available. Run-level heatmaps are off; see Data & references → Validation.",
        )

    run_values = pd.to_numeric(points["Run"], errors="coerce")
    finite_run = np.isfinite(run_values.to_numpy(dtype=float, na_value=np.nan))
    integral_run = finite_run & run_values.mod(1).fillna(0).eq(0).to_numpy()
    valid_identity = (
        points["Case"].notna()
        & points["Case"].str.strip().ne("")
        & points["MM_ID"].notna()
        & points["MM_ID"].str.strip().ne("")
        & integral_run
    ).fillna(False)
    points["Run"] = run_values.where(integral_run).astype("Int64")
    duplicate_point_keys = points.loc[valid_identity].duplicated(
        ["Measurement", "Rank_s", "Case", "Run", "MM_ID"], keep=False
    )
    ambiguous_ids = points.loc[valid_identity].index[duplicate_point_keys]
    valid_identity.loc[ambiguous_ids] = False

    peak_lookup = run_peaks.set_index(key_columns)[list(RUN_PEAK_VALUE_COLUMNS)]
    if not peak_lookup.index.is_unique:
        return PeakMatchResult(
            "no_comparable_points",
            f"Peak check unavailable: no unique finite Case/Run/MM values matched the {total_points:,} required representative points.",
            total_points=total_points,
            missing_points=total_points,
            warning_message="Run peaks have no comparable LG/LL ranked points. Run-level heatmaps are off; see Data & references → Validation.",
        )

    join_points = points.loc[valid_identity].copy()
    query_keys = pd.MultiIndex.from_frame(join_points[key_columns], names=key_columns)
    candidate_values = peak_lookup.reindex(query_keys).to_numpy(dtype=float, na_value=np.nan)
    metric_positions = join_points["Peak_index"].to_numpy(dtype=np.intp)
    peak_values = candidate_values[np.arange(len(join_points)), metric_positions]
    compared = np.isfinite(peak_values)
    rounded_envelope = np.round(
        join_points["Envelope_kV"].to_numpy(dtype=float), RUN_PEAK_EXPORT_DECIMALS
    )
    matches = compared & np.isclose(
        rounded_envelope,
        peak_values,
        rtol=0.0,
        atol=RUN_PEAK_RANK_TOLERANCE_KV,
    )
    matched_points = int(matches.sum())
    compared_points = int(compared.sum())
    mismatched_points = compared_points - matched_points
    missing_points = total_points - compared_points

    if compared_points == 0:
        message = (
            f"Peak check unavailable: no unique finite Case/Run/MM values matched "
            f"the {total_points:,} required representative points."
        )
        if empty_groups:
            message += f" No finite samples were available for {', '.join(empty_groups)}."
        warning = "Run peaks have no comparable LG/LL ranked points. Run-level heatmaps are off; see Data & references → Validation."
        return PeakMatchResult(
            "no_comparable_points", message, 0, total_points, 0, total_points, warning
        )

    if missing_points or empty_groups:
        details = [f"{matched_points:,}/{total_points:,} points match"]
        if missing_points:
            details.append(f"{missing_points:,} keys or values are unavailable")
        if mismatched_points:
            details.append(f"{mismatched_points:,} values differ at 0.1 kV precision")
        if empty_groups:
            details.append(f"no finite points for {', '.join(empty_groups)}")
        message = "Peak check incomplete: " + "; ".join(details) + "."
        reason_parts = []
        if missing_points:
            reason_parts.append(f"{missing_points:,} representative points are missing or ambiguous")
        if empty_groups:
            reason_parts.append(f"no finite points for {', '.join(empty_groups)}")
        warning = (
            f"Run peaks could not be fully matched: {'; '.join(reason_parts)}. "
            "Run-level heatmaps are off."
        )
        return PeakMatchResult(
            "incomplete",
            message,
            matched_points,
            total_points,
            mismatched_points,
            missing_points,
            warning,
        )

    if mismatched_points:
        message = (
            f"Envelope peaks do not match: {mismatched_points:,} of {total_points:,} "
            "representative points differ after 0.1 kV rounding."
        )
        return PeakMatchResult(
            "mismatch",
            message,
            matched_points,
            total_points,
            mismatched_points,
            0,
            "Run peaks don’t match the LG/LL envelopes. Run-level heatmaps are off.",
        )

    return PeakMatchResult(
        "matched",
        f"Envelope peaks match ({matched_points:,}/{total_points:,} representative points at 0.004/0.020 s).",
        matched_points,
        total_points,
    )


def make_issue(
    severity: str,
    area: str,
    code: str,
    message: str,
    identifier: str = "",
    blocking: bool = False,
) -> dict[str, object]:
    return {
        "Severity": severity,
        "Area": area,
        "Code": code,
        "Message": message,
        "Identifier": identifier,
        "Blocking": blocking,
    }


def validate_envelope(frame: pd.DataFrame, name: str) -> list[dict[str, object]]:
    issues: list[dict[str, object]] = []
    missing = [column for column in ENVELOPE_COLUMNS if column not in frame.columns]
    if missing:
        issues.append(
            make_issue(
                "Error",
                name,
                "missing_columns",
                f"Missing required columns: {', '.join(missing)}.",
                blocking=True,
            )
        )
        return issues

    if frame.empty:
        issues.append(make_issue("Error", name, "empty_file", "The CSV contains no rows.", blocking=True))
        return issues

    extras = [column for column in frame.columns if column not in ENVELOPE_COLUMNS]
    if extras:
        issues.append(
            make_issue(
                "Warning",
                name,
                "extra_columns",
                f"Extra columns are retained in memory but not used: {', '.join(map(str, extras[:8]))}.",
            )
        )

    for column in NUMERIC_ENVELOPE_COLUMNS:
        numeric = pd.to_numeric(frame[column], errors="coerce")
        invalid = numeric.isna() | ~np.isfinite(numeric.to_numpy(dtype=float, na_value=np.nan))
        if invalid.any():
            issues.append(
                make_issue(
                    "Error",
                    name,
                    "invalid_numeric",
                    f"{int(invalid.sum())} rows have blank, non-numeric or non-finite {column} values.",
                    blocking=True,
                )
            )

    for column in ("Case", "MM_name_all"):
        blank = frame[column].isna() | frame[column].astype(str).str.strip().eq("")
        if blank.any():
            issues.append(
                make_issue(
                    "Error",
                    name,
                    f"blank_{column.casefold().replace('_', '')}",
                    f"{int(blank.sum())} rows have a blank {column} identity.",
                    blocking=True,
                )
            )

    duplicate_count = int(frame.duplicated(["Case", "MM_name_all", "Time (s)"]).sum())
    if duplicate_count:
        issues.append(
            make_issue(
                "Error",
                name,
                "duplicate_curve_index",
                f"{duplicate_count} duplicate Case/MM/index rows were found.",
                blocking=True,
            )
        )

    sorted_index = frame.groupby(["Case", "MM_name_all"], sort=False)["Time (s)"].apply(
        lambda values: values.is_monotonic_increasing
    )
    if not sorted_index.all():
        issues.append(
            make_issue(
                "Warning",
                name,
                "unordered_index",
                f"{int((~sorted_index).sum())} curves have unsorted indices; plotted curves are sorted before rendering.",
            )
        )

    phase_mm_columns = [f"MM_name_{phase}" for phase in "ABC"]
    phase_mm_mismatch = pd.concat(
        [frame[column].astype(str).ne(frame["MM_name_all"].astype(str)) for column in phase_mm_columns],
        axis=1,
    ).any(axis=1)
    if phase_mm_mismatch.any():
        issues.append(
            make_issue(
                "Warning",
                name,
                "phase_mm_mismatch",
                f"{int(phase_mm_mismatch.sum())} rows have a phase-specific MM identity different from MM_name_all; both identities are shown in hover/export.",
            )
        )

    numeric = frame.loc[:, ["Max_A", "Max_B", "Max_C", "Max_all"]].apply(pd.to_numeric, errors="coerce")
    expected = numeric[["Max_A", "Max_B", "Max_C"]].max(axis=1)
    mismatch = (numeric["Max_all"] - expected).abs().gt(1e-8) & expected.notna()
    if mismatch.any():
        issues.append(
            make_issue(
                "Error",
                name,
                "max_all_mismatch",
                f"Max_all differs from the row-wise maximum of Max_A/Max_B/Max_C in {int(mismatch.sum())} rows.",
                blocking=True,
            )
        )
    return issues


def validate_run_peaks(frame: pd.DataFrame, name: str) -> list[dict[str, object]]:
    """Validate the optional compact per-run SFO/TOV source."""
    issues: list[dict[str, object]] = []
    missing = [column for column in RUN_PEAK_COLUMNS if column not in frame.columns]
    if missing:
        return [
            make_issue(
                "Error",
                name,
                "missing_run_peak_columns",
                f"Missing required columns: {', '.join(missing)}.",
                blocking=True,
            )
        ]
    if frame.empty:
        return [make_issue("Error", name, "empty_file", "The CSV contains no rows.", blocking=True)]

    extras = [column for column in frame.columns if column not in (*RUN_PEAK_COLUMNS, *RANK_TIME_COLUMNS)]
    if extras:
        issues.append(
            make_issue(
                "Warning",
                name,
                "extra_columns",
                f"Extra columns are ignored: {', '.join(map(str, extras[:8]))}.",
            )
        )

    for column in ("Case", "MM_ID"):
        blank = frame[column].isna() | frame[column].astype(str).str.strip().eq("")
        if blank.any():
            issues.append(
                make_issue(
                    "Error",
                    name,
                    f"blank_{column.casefold()}",
                    f"{int(blank.sum())} rows have a blank {column} identity.",
                    blocking=True,
                )
            )

    run_values = pd.to_numeric(frame["Run"], errors="coerce")
    invalid_runs = run_values.isna() | ~np.isfinite(run_values.to_numpy(dtype=float, na_value=np.nan))
    invalid_runs |= run_values.mod(1).fillna(0).ne(0)
    if invalid_runs.any():
        issues.append(
            make_issue(
                "Error",
                name,
                "invalid_run_number",
                f"{int(invalid_runs.sum())} rows have a blank, non-integer or non-finite Run value.",
                blocking=True,
            )
        )

    values = frame.loc[:, RUN_PEAK_VALUE_COLUMNS]
    for column in RUN_PEAK_VALUE_COLUMNS:
        present = values[column].notna() & values[column].astype(str).str.strip().ne("")
        numeric = pd.to_numeric(values[column], errors="coerce")
        invalid = present & (
            numeric.isna()
            | ~np.isfinite(numeric.to_numpy(dtype=float, na_value=np.nan))
            | numeric.lt(0)
        )
        if invalid.any():
            issues.append(
                make_issue(
                    "Error",
                    name,
                    "invalid_peak_value",
                    f"{int(invalid.sum())} rows have a negative, non-numeric or non-finite {column} value.",
                    blocking=True,
                )
            )

    duplicate_keys = frame.duplicated(["Case", "Run", "MM_ID"], keep=False)
    if duplicate_keys.any():
        issues.append(
            make_issue(
                "Error",
                name,
                "duplicate_run_mm",
                f"{int(duplicate_keys.sum())} rows share a Case/Run/MM_ID key; each key must occur once.",
                blocking=True,
            )
        )

    metric_numeric = values.apply(pd.to_numeric, errors="coerce")
    no_values = metric_numeric.isna().all(axis=1)
    if no_values.any():
        issues.append(
            make_issue(
                "Warning",
                name,
                "empty_run_peak_rows",
                f"{int(no_values.sum())} rows have no SFO or TOV values and will not contribute to screening.",
            )
        )

    if "Fault_type" in frame.columns:
        fault_labels = frame["Fault_type"].astype("string").fillna("").str.strip()
        fault_map = pd.DataFrame(
            {"Case": frame["Case"].astype(str), "Run": frame["Run"], "Fault_type": fault_labels}
        )
        fault_map = fault_map.loc[fault_map["Fault_type"].ne("")]
        conflicting = fault_map.groupby(["Case", "Run"], dropna=False)["Fault_type"].nunique()
        conflicting = conflicting[conflicting > 1]
        if not conflicting.empty:
            issues.append(
                make_issue(
                    "Warning",
                    name,
                    "inconsistent_fault_mapping",
                    f"{len(conflicting)} Case/Run pairs have conflicting Fault_type labels; those labels will be treated as unclassified.",
                )
            )
    return issues


def validate_mm_blocks(frame: pd.DataFrame | None) -> list[dict[str, object]]:
    if frame is None:
        return [make_issue("Warning", "MM workbook", "missing_mm_blocks", "IC references are unavailable because no MM_blocks sheet was loaded.")]

    issues: list[dict[str, object]] = []
    missing = [column for column in MM_COLUMNS if column not in frame.columns]
    if missing:
        return [
            make_issue(
                "Error",
                "MM workbook",
                "missing_mm_columns",
                f"MM_blocks is missing required columns: {', '.join(missing)}. IC references are disabled.",
            )
        ]
    duplicate_groups = frame.loc[frame["Group"].duplicated(keep=False), "Group"].dropna().astype(str).unique().tolist()
    if duplicate_groups:
        issues.append(
            make_issue(
                "Error",
                "MM workbook",
                "duplicate_mm_group",
                f"MM_blocks Group values must be unique; duplicates: {', '.join(duplicate_groups[:8])}.",
            )
        )
    required_numeric = [column for column in MM_COLUMNS if column != "Group"]
    for column in required_numeric:
        numeric = pd.to_numeric(frame[column], errors="coerce")
        invalid = numeric.isna() | ~np.isfinite(numeric.to_numpy(dtype=float, na_value=np.nan))
        if invalid.any():
            issues.append(
                make_issue(
                    "Error",
                    "MM workbook",
                    "invalid_mm_numeric",
                    f"{int(invalid.sum())} MM_blocks rows have invalid {column} values; those limits are unavailable.",
                )
            )
    if frame["Group"].isna().any() or frame["Group"].astype(str).str.strip().eq("").any():
        issues.append(make_issue("Error", "MM workbook", "blank_mm_group", "MM_blocks contains a blank Group value."))
    return issues


def validate_cross_sources(
    lg: pd.DataFrame | None,
    ll: pd.DataFrame | None,
    mm_blocks: pd.DataFrame | None,
    input_meta: dict[str, object],
) -> list[dict[str, object]]:
    issues: list[dict[str, object]] = []
    if lg is not None and ll is not None and {"Case", "MM_name_all"}.issubset(lg.columns) and {"Case", "MM_name_all"}.issubset(ll.columns):
        lg_keys = set(map(tuple, lg[["Case", "MM_name_all"]].drop_duplicates().itertuples(index=False, name=None)))
        ll_keys = set(map(tuple, ll[["Case", "MM_name_all"]].drop_duplicates().itertuples(index=False, name=None)))
        if lg_keys != ll_keys:
            missing_ll = sorted(lg_keys - ll_keys)
            missing_lg = sorted(ll_keys - lg_keys)
            examples = [f"LL missing {case}/{mm}" for case, mm in missing_ll[:3]] + [f"LG missing {case}/{mm}" for case, mm in missing_lg[:3]]
            issues.append(
                make_issue(
                    "Warning",
                    "LG/LL coverage",
                    "measurement_coverage_differs",
                    f"LG and LL Case/MM coverage differs ({len(missing_ll)} LG-only, {len(missing_lg)} LL-only combinations).",
                    "; ".join(examples),
                )
            )

    result_frames = [frame for frame in (lg, ll) if frame is not None and "MM_name_all" in frame.columns]
    result_mms = set().union(*(set(frame["MM_name_all"].dropna().astype(str)) for frame in result_frames)) if result_frames else set()
    if mm_blocks is not None and "Group" in mm_blocks.columns:
        configured = set(mm_blocks["Group"].dropna().astype(str))
        absent = sorted(configured - result_mms)
        unmatched = sorted(result_mms - configured)
        if absent:
            issues.append(
                make_issue(
                    "Note",
                    "MM coverage",
                    "configured_mm_without_results",
                    f"{len(absent)} configured MM points are absent from LG/LL results; they remain in the catalogue and no empty curves are created.",
                    ", ".join(absent[:10]),
                )
            )
        if unmatched:
            issues.append(
                make_issue(
                    "Warning",
                    "MM coverage",
                    "result_mm_without_limits",
                    f"{len(unmatched)} result MM points have no exact MM_blocks Group match; IC references are unavailable for those points.",
                    ", ".join(unmatched[:10]),
                )
            )

    if mm_blocks is not None and result_frames:
        all_cases = set().union(*(set(frame["Case"].dropna().astype(str)) for frame in result_frames))
        result_pairs = set().union(
            *(set(map(tuple, frame[["Case", "MM_name_all"]].drop_duplicates().itertuples(index=False, name=None))) for frame in result_frames)
        )
        result_mm_list = sorted(result_mms)
        absent_pairs = sorted((case, mm) for case in all_cases for mm in result_mm_list if (case, mm) not in result_pairs)
        if absent_pairs:
            examples = ", ".join(f"{case}/{mm}" for case, mm in absent_pairs[:10])
            issues.append(
                make_issue(
                    "Note",
                    "Case/MM coverage",
                    "missing_case_mm_combinations",
                    f"{len(absent_pairs)} case/MM combinations have no source curve. They are excluded, not filled with zero.",
                    examples,
                )
            )

    if lg is not None and ll is not None and mm_blocks is not None and "Time (s)" in lg and "Time (s)" in ll:
        configured_duration = input_meta.get("final duration")
        try:
            duration = float(configured_duration)
            index_max = max(float(lg["Time (s)"].max()), float(ll["Time (s)"].max()))
        except (TypeError, ValueError):
            duration = float("nan")
            index_max = float("nan")
        if np.isfinite(duration) and np.isfinite(index_max) and index_max > duration:
            issues.append(
                make_issue(
                    "Note",
                    "Index semantics",
                    "index_beyond_final_duration",
                    f"Input_Data Final duration is {duration:g} s while the representative-envelope index reaches {index_max:g} s. These values describe different quantities and are not treated as a duration error.",
                )
            )

    if mm_blocks is not None and "SDPF_LG" in mm_blocks.columns and "SDPF_LL" in mm_blocks.columns:
        issues.append(
            make_issue(
                "Warning",
                "IC basis",
                "sdpf_unit_assumption",
                "MM_blocks does not declare SDPF units. The display uses the project convention that SDPF is kV RMS and converts it to kV peak once with sqrt(2).",
            )
        )
    return issues


def validation_frame(issues: Iterable[dict[str, object]]) -> pd.DataFrame:
    columns = ["Severity", "Area", "Code", "Message", "Identifier", "Blocking"]
    return pd.DataFrame(list(issues), columns=columns)
