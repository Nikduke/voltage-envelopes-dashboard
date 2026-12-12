"""Validate the compact Analyser exchange without recalculating any episodes."""

import numpy as np
import pandas as pd

SUSTAINED_FILENAME = "SustainedSDPF.csv.gz"
SUSTAINED_METHOD = "chronological_peak_v1"
KEY = ["Case", "Run", "MM_ID"]
LIMITS = ["SDPF_kV_peak", "Safety_kV_peak"]
SETTINGS = ["Minimum_duration_ms", "Frequency_Hz"]
EVENT = ["Episode_start_s", "Episode_duration_s", "Episode_peak_kV"]
COLUMNS = [
    "Case", "Run", "Fault_type", "MM_ID", "Measurement", "Status",
    *LIMITS, *SETTINGS, "Method_version", "Phase", *EVENT,
]


def validate_sustained_sdpf(frame: pd.DataFrame, run_peaks: pd.DataFrame) -> pd.DataFrame:
    if list(frame.columns) != COLUMNS or not isinstance(frame.index, pd.RangeIndex) or frame.empty:
        raise ValueError("invalid columns or empty results")
    result = frame.astype("string").apply(lambda column: column.str.strip())
    required = [*KEY, "Measurement", "Status", "Method_version"]
    if result[required].isna().any().any() or result[required].eq("").any().any():
        raise ValueError("missing observation identity, status or method")
    if not result["Method_version"].eq(SUSTAINED_METHOD).all():
        raise ValueError("unsupported sustained assessment method")
    if not result["Measurement"].isin({"LG", "LL"}).all():
        raise ValueError("measurement must be LG or LL")
    statuses = result["Status"]
    if not statuses.isin({"actual", "margin", "clear", "not_assessed"}).all():
        raise ValueError("unsupported observation status")
    runs = pd.to_numeric(result["Run"], errors="coerce")
    if not (runs.notna() & np.isfinite(runs) & runs.ge(0) & runs.mod(1).eq(0) & runs.lt(2**63)).all():
        raise ValueError("invalid run number")
    result["Run"] = runs.astype("int64")
    if result.duplicated([*KEY, "Measurement"]).any():
        raise ValueError("duplicate Case/Run/MM/measurement key")
    coverage = result.groupby(KEY, observed=True)["Measurement"].nunique()
    ranked = pd.MultiIndex.from_frame(run_peaks[KEY])
    if not coverage.eq(2).all() or not ranked.isin(coverage.index).all():
        raise ValueError("expected one LG and LL record for every ranked Case/Run/MM key")

    # Both products use the same Statistic lookup per Case/Run, not per MM or measurement.
    result["Fault_type"] = result["Fault_type"].fillna("").replace("", pd.NA)
    fields = ["Case", "Run", "Fault_type"]
    labels = pd.concat([run_peaks[fields], result[fields]], ignore_index=True).dropna(subset=["Fault_type"])
    labels = labels[labels["Fault_type"].ne("")].drop_duplicates()
    conflicts = labels[labels.duplicated(["Case", "Run"], keep=False)]
    if not conflicts.empty:
        case, run = conflicts.iloc[0][["Case", "Run"]]
        values = conflicts.loc[conflicts["Case"].eq(case) & conflicts["Run"].eq(run), "Fault_type"]
        raise ValueError(f"conflicting fault types for Case {case}, Run {run}: {', '.join(values)}")

    numeric = [*LIMITS, *SETTINGS, *EVENT]
    for col in numeric:
        values = pd.to_numeric(result[col], errors="coerce").astype(float)
        if (result[col].fillna("").ne("") & ~np.isfinite(values)).any():
            raise ValueError(f"invalid numeric value in {col}")
        result[col] = values
    assessed = statuses.ne("not_assessed")
    if not result.loc[assessed, LIMITS + SETTINGS].gt(0.0).all().all():
        raise ValueError("assessed rows require positive effective thresholds, duration and frequency")
    if not result.loc[assessed, LIMITS[0]].gt(result.loc[assessed, LIMITS[1]]).all():
        raise ValueError("safety threshold must be below the SDPF limit")
    qualified = statuses.isin({"actual", "margin"})
    if (result.loc[qualified, "Phase"].fillna("").eq("").any()
            or not result.loc[qualified, EVENT].notna().all().all()
            or not result.loc[qualified, EVENT[1:]].gt(0).all().all()):
        raise ValueError("governing episode details are missing or invalid")
    if result.loc[~qualified, EVENT].notna().any().any() or result.loc[~qualified, "Phase"].fillna("").ne("").any():
        raise ValueError("non-qualifying rows must not contain episode details")
    details = result.loc[qualified]
    # Reject internally inconsistent evidence; the recorded status remains authoritative.
    reference = details[LIMITS[0]].where(details["Status"].eq("actual"), details[LIMITS[1]])
    if (details["Episode_duration_s"].add(1e-9).lt(details[SETTINGS[0]].div(1000)).any()
            or details["Episode_peak_kV"].add(1e-9).lt(reference).any()):
        raise ValueError("governing episode does not support the recorded qualification")
    return result
