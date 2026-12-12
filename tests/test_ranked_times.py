"""Version 3 Results ZIP round-trip and legacy default checks."""

from dataclasses import asdict, replace
import gzip
from hashlib import sha256
from io import BytesIO
import json

import pandas as pd
import pytest

from data_loader import EXPORT_MANIFEST_FILENAME
from ic_heatmaps import screen_run_peak_data
from validation import RankedTimes, RANK_TIME_COLUMNS
from test_data_loader import (
    _sustained_bundle_project,
    _sustained_rows,
    _valid_results_zip_files,
    _with_sustained_companion,
)


def v3_files(times: RankedTimes, *, companion_ms: float | None = None):
    files = _valid_results_zip_files()
    for name in ("LGp.csv", "LLp.csv"):
        source = pd.read_csv(BytesIO(files[name]))
        files[name] = pd.concat([
            source.assign(**{"Time (s)": point})
            for point in sorted({times.sfo_actual_s, times.tov_actual_s})
        ]).to_csv(index=False).encode()
    peaks_name = "RunEnvelopePeaks.csv.gz"
    peaks = pd.read_csv(BytesIO(gzip.decompress(files[peaks_name])))
    for column, value in zip(RANK_TIME_COLUMNS, (
        times.sfo_actual_s, times.tov_actual_s, times.sfo_requested_s, times.tov_requested_s,
    )):
        peaks[column] = value
    files[peaks_name] = gzip.compress(peaks.to_csv(index=False).encode())
    if companion_ms is not None:
        rows = [list(row) for case, run, mm in peaks[["Case", "Run", "MM_ID"]].itertuples(index=False, name=None)
                for row in _sustained_rows(case, run, mm)]
        for row in rows:
            row[8] = companion_ms
            if row[5] == "actual":
                row[13] = 0.040
        files = _with_sustained_companion(files, rows)
    manifest = json.loads(files[EXPORT_MANIFEST_FILENAME])
    manifest.update(schema_version=3, ranked_times=asdict(times))
    for entry in manifest["files"].values():
        entry["sha256"] = sha256(files[entry["name"]]).hexdigest()
    files[EXPORT_MANIFEST_FILENAME] = json.dumps(manifest).encode()
    return files


@pytest.mark.parametrize("times", [
    RankedTimes(),
    RankedTimes(sfo_requested_s=0.002, sfo_actual_s=0.002, tov_requested_s=0.030, tov_actual_s=0.030),
    RankedTimes(sfo_requested_s=0.003, sfo_actual_s=0.002, tov_requested_s=0.031, tov_actual_s=0.030),
    RankedTimes(sfo_requested_s=0.020, sfo_actual_s=0.020),
])
def test_v3_ranked_data_and_sustained_round_trip(times):
    project = _sustained_bundle_project(v3_files(times, companion_ms=times.tov_requested_s * 1000))
    assert project.run_peaks_accepted, project.issues
    assert project.ranked_times == times
    assert project.sustained_sdpf is not None, project.sustained_sdpf_message
    for limits, expected in [("SIWL", times.sfo_actual_s), ("SDPF", times.tov_actual_s)]:
        screened = screen_run_peak_data(project.run_peaks, project.mm_blocks, "LG", limits, ranked_times=times)
        assert not screened.eligible.empty
        assert screened.eligible["Envelope index (s)"].eq(expected).all()
    assert project.sustained_sdpf["Minimum_duration_ms"].eq(times.tov_requested_s * 1000).all()


def test_legacy_rank_defaults_and_independent_sustained_duration():
    project = _sustained_bundle_project(_valid_results_zip_files())
    assert project.run_peaks_accepted
    assert project.ranked_times == RankedTimes()
    rows = [list(row) for row in _sustained_rows("C1_F01", 1, "MM_A")]
    for row in rows:
        row[8] = 21
    project = _sustained_bundle_project(_with_sustained_companion(_valid_results_zip_files(), rows))
    assert project.run_peaks_accepted
    assert project.ranked_times == RankedTimes()
    assert project.sustained_sdpf is not None
    assert project.sustained_sdpf["Minimum_duration_ms"].eq(21).all()


@pytest.mark.parametrize(("key", "value"), [
    ("step_s", 0.001), ("sfo_actual_s", 0.003), ("tov_actual_s", 0.022),
    ("tov_requested_s", "0.02"), ("tov_requested_s", 0), ("tov_requested_s", float("inf")),
    ("sfo_requested_s", None), ("sfo_requested_s", True),
])
def test_v3_rejects_malformed_manifest_without_legacy_fallback(key, value):
    files = v3_files(RankedTimes())
    manifest = json.loads(files[EXPORT_MANIFEST_FILENAME])
    manifest["ranked_times"][key] = value
    files[EXPORT_MANIFEST_FILENAME] = json.dumps(manifest).encode()
    with pytest.raises(ValueError, match="invalid ranked_times"):
        _sustained_bundle_project(files)


def test_v3_metadata_must_match_member_even_when_all_digests_match():
    files = v3_files(RankedTimes())
    manifest = json.loads(files[EXPORT_MANIFEST_FILENAME])
    manifest["ranked_times"]["tov_requested_s"] = 0.021
    files[EXPORT_MANIFEST_FILENAME] = json.dumps(manifest).encode()
    project = _sustained_bundle_project(files)
    assert not project.run_peaks_accepted and project.lg is None
    assert "TOV_requested_s disagrees" in project.peak_match_result.message


def test_incompatible_v3_companion_falls_back_only_to_verified_ranked_points():
    times = replace(RankedTimes(), tov_requested_s=0.031, tov_actual_s=0.030)
    project = _sustained_bundle_project(v3_files(times, companion_ms=30))
    assert project.run_peaks_accepted and project.ranked_times.tov_actual_s == 0.030
    assert project.sustained_sdpf is None
    assert "requested TOV rank (31 ms)" in project.sustained_sdpf_message


def test_v3_apptest_shows_saved_sfo_tov_grid_points_and_requested_duration():
    from test_app_ui import _run_app_with_uploads
    from test_data_loader import _minimal_mm_workbook, _results_zip

    times = RankedTimes(sfo_requested_s=0.002, sfo_actual_s=0.002, tov_requested_s=0.031, tov_actual_s=0.030)
    inputs = [
        ("results.zip", _results_zip(v3_files(times, companion_ms=31)), "application/zip"),
        ("Input_Data_PSCAD_Python_v11.xlsx", _minimal_mm_workbook(),
         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ]
    at = _run_app_with_uploads(inputs, timeout=30)
    at.session_state["primary_tabs"] = "IC Heatmaps"
    at.run(timeout=30)
    assert not at.exception
    assert any("Analyser minimum duration: 31 ms" in item.value for item in at.caption)
    at.session_state["ic_heatmap_assessment"] = "Ranked-envelope screening"
    at.run(timeout=30)
    assert not at.exception
    assert any("Ranked point: 30 ms (TOV); requested 31 ms" in item.value for item in at.caption)
    at.session_state["ic_heatmap_withstand"] = "SIWL"
    at.run(timeout=30)
    assert not at.exception
    assert any("Ranked point: 2 ms (SFO)" in item.value for item in at.caption)

