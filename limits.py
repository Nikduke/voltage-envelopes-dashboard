"""Project-specific insulation-coordination references."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd


CHANGEOVER_S = 0.020
SAFETY_FACTOR = 1.15
IC_LIMIT_TOLERANCE_KV = 1e-9


def ic_values(
    mm_row: pd.Series | dict[str, object],
    measurement: str,
    safety_factor: float = SAFETY_FACTOR,
) -> dict[str, float]:
    """Return the source and derived LG or LL withstand values in kV peak."""
    if measurement not in {"LG", "LL"}:
        raise ValueError("measurement must be 'LG' or 'LL'")
    if not math.isfinite(float(safety_factor)) or float(safety_factor) <= 0:
        raise ValueError("safety_factor must be finite and positive")
    safety_factor = float(safety_factor)
    siwl = float(mm_row[f"SIWL_{measurement}"])
    sdpf_rms = float(mm_row[f"SDPF_{measurement}"])
    sdpf_peak = sdpf_rms * math.sqrt(2.0)
    return {
        "SIWL_peak": siwl,
        "SIWL_margin_peak": siwl / safety_factor,
        "SDPF_input": sdpf_rms,
        "SDPF_peak": sdpf_peak,
        "SDPF_margin_peak": sdpf_peak / safety_factor,
    }


def ic_screening_limits(
    mm_blocks: pd.DataFrame | None,
    measurement: str,
    withstand: str,
    safety_factor: float = SAFETY_FACTOR,
) -> pd.DataFrame:
    """Return exact-MM withstand and safety thresholds for heatmap screening."""
    if measurement not in {"LG", "LL"}:
        raise ValueError("measurement must be 'LG' or 'LL'")
    if withstand not in {"SDPF", "SIWL"}:
        raise ValueError("withstand must be 'SDPF' or 'SIWL'")

    columns = [
        "MM_ID",
        "Un",
        "Withstand_kV_peak",
        "Safety_threshold_kV_peak",
        "Limit_issue",
    ]
    if mm_blocks is None or not {"Group", "Un"}.issubset(mm_blocks.columns):
        return pd.DataFrame(columns=columns)

    withstand_key = f"{withstand}_peak"
    safety_key = f"{withstand}_margin_peak"
    records: list[dict[str, object]] = []
    for mm_id, group in mm_blocks.groupby("Group", sort=False, dropna=True):
        identity = str(mm_id).strip()
        if not identity:
            continue
        voltage_values = pd.to_numeric(group["Un"], errors="coerce").dropna().unique()
        voltage = float(voltage_values[0]) if len(voltage_values) == 1 else np.nan
        withstand_value = np.nan
        safety_value = np.nan
        issue = ""
        if len(group) != 1:
            issue = "MM_blocks Group is duplicated"
        else:
            try:
                values = ic_values(group.iloc[0], measurement, safety_factor)
                withstand_value = values[withstand_key]
                safety_value = values[safety_key]
            except (KeyError, TypeError, ValueError, OverflowError):
                issue = f"{withstand} {measurement} limit is unavailable"
            if not issue and (
                not np.isfinite(withstand_value)
                or not np.isfinite(safety_value)
                or withstand_value <= 0
                or safety_value <= 0
            ):
                issue = f"{withstand} {measurement} limit is invalid"
        records.append(
            {
                "MM_ID": identity,
                "Un": voltage,
                "Withstand_kV_peak": withstand_value,
                "Safety_threshold_kV_peak": safety_value,
                "Limit_issue": issue,
            }
        )
    return pd.DataFrame(records, columns=columns)


def ic_curve(
    mm_row: pd.Series | dict[str, object], measurement: str, index_s: np.ndarray, reference: str
) -> np.ndarray:
    """Build the 20 ms project reference at supplied ranked indices.

    `reference` is `Withstand` or `Safety margin`. The x values are the CSV's
    representative-envelope index; they are not asserted to be exposure time.
    """
    values = ic_values(mm_row, measurement)
    use_siwl = np.asarray(index_s, dtype=float) < CHANGEOVER_S
    raw = np.where(use_siwl, values["SIWL_peak"], values["SDPF_peak"])
    if reference == "Withstand":
        return raw
    if reference == "Safety margin":
        return raw / SAFETY_FACTOR
    raise ValueError("reference must be 'Withstand' or 'Safety margin'")


def reference_label(reference: str) -> str:
    if reference == "Withstand":
        return "Withstand reference crossing"
    if reference == "Safety margin":
        return "Safety-margin reference crossing"
    return "Reference comparison"
