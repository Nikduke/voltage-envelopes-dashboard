from io import BytesIO
import gzip
import json
import os
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
import pandas as pd

from analysis import available_mms, nominal_voltages
from ic_heatmaps import screen_run_peak_data
from data_loader import (
    EXPORT_MANIFEST_FILENAME,
    RESULTS_ZIP_MAX_MEMBER_BYTES,
    RESULTS_ZIP_ROLES,
    SOURCE_ROLES,
    SourceCandidate,
    classify_filename,
    discover_sources,
    load_project_data,
    source_signature,
    _read_csv,
)
from validation import compare_representative_peak_points


def _zip(files: dict[str, bytes]) -> bytes:
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return output.getvalue()


def _minimal_envelope_csv(value: float) -> bytes:
    return pd.DataFrame(
        [
            {
                "Time (s)": 0.004,
                "Max_A": value,
                "Max_B": value - 1,
                "Max_C": value - 2,
                "MM_name_A": "MM_A",
                "MM_name_B": "MM_A",
                "MM_name_C": "MM_A",
                "Max_all": value,
                "Case": "C1_F01",
                "Run": 1,
                "Fault_type": "AG",
                "MM_name_all": "MM_A",
            }
        ]
    ).to_csv(index=False).encode("utf-8")


def _minimal_run_peaks(value: float) -> bytes:
    rows = pd.DataFrame(
        [
            {
                "Case": "C1_F01",
                "Run": 1,
                "Fault_type": "AG",
                "MM_ID": "MM_A",
                "LG_SFO_kV_peak": value,
                "LG_TOV_kV_peak": value,
                "LL_SFO_kV_peak": value,
                "LL_TOV_kV_peak": value,
            }
        ]
    )
    return gzip.compress(rows.to_csv(index=False).encode("utf-8"))


def _ranked_envelope_csv(
    sfo: float,
    tov: float,
    *,
    case: str = "C1_F01",
    run: int = 1,
    mm_id: str = "MM_A",
) -> bytes:
    return pd.DataFrame(
        [
            {
                "Time (s)": rank_s,
                "Max_A": value,
                "Max_B": value - 1,
                "Max_C": value - 2,
                "MM_name_A": mm_id,
                "MM_name_B": mm_id,
                "MM_name_C": mm_id,
                "Max_all": value,
                "Case": case,
                "Run": run,
                "Fault_type": "AG",
                "MM_name_all": mm_id,
            }
            for rank_s, value in ((0.004, sfo), (0.020, tov))
        ]
    ).to_csv(index=False).encode("utf-8")


def _ranked_run_peaks(
    lg_sfo: float = 100.0,
    lg_tov: float = 100.0,
    ll_sfo: float = 100.0,
    ll_tov: float = 100.0,
    *,
    case: str = "C1_F01",
    run: int = 1,
    mm_id: str = "MM_A",
) -> bytes:
    rows = pd.DataFrame(
        [
            {
                "Case": case,
                "Run": run,
                "Fault_type": "AG",
                "MM_ID": mm_id,
                "LG_SFO_kV_peak": lg_sfo,
                "LG_TOV_kV_peak": lg_tov,
                "LL_SFO_kV_peak": ll_sfo,
                "LL_TOV_kV_peak": ll_tov,
            }
        ]
    )
    return gzip.compress(rows.to_csv(index=False).encode("utf-8"))


def _parsed_ranked_sources(*, run: int = 1):
    lg = pd.read_csv(BytesIO(_ranked_envelope_csv(100.04, 100.06, run=run)))
    ll = pd.read_csv(BytesIO(_ranked_envelope_csv(100.04, 100.06, run=run)))
    peaks = pd.read_csv(BytesIO(gzip.decompress(_ranked_run_peaks(100.0, 100.1, 100.0, 100.1))))
    return lg, ll, peaks


def _manifest_bytes(lg: bytes, ll: bytes, run_peaks: bytes | None = None) -> bytes:
    files = {
        "lg": {"name": "LGp.csv", "sha256": sha256(lg).hexdigest()},
        "ll": {"name": "LLp.csv", "sha256": sha256(ll).hexdigest()},
    }
    if run_peaks is not None:
        files["run_peaks"] = {
            "name": "RunEnvelopePeaks.csv.gz",
            "sha256": sha256(run_peaks).hexdigest(),
        }
    return json.dumps({"schema_version": 1, "files": files}).encode("utf-8")


def _minimal_mm_workbook() -> bytes:
    workbook = BytesIO()
    pd.DataFrame(
        [{
            "Group": "MM_A",
            "Un": 66.0,
            "Um": 72.5,
            "SDPF_LG": 70.0,
            "SDPF_LL": 70.0,
            "SIWL_LG": 100.0,
            "SIWL_LL": 100.0,
            "LIWL": 350.0,
        }]
    ).to_excel(workbook, sheet_name="MM_blocks", index=False)
    return workbook.getvalue()


def _results_zip(files: dict[str, bytes], folder: str = "Exported bundle") -> bytes:
    return _zip({f"{folder}/{name}": content for name, content in files.items()})


def _load_bundle(files: dict[str, bytes], *, selected_lg: int = 0):
    archive_files = {f"Project/{name}": value for name, value in files.items()}
    # Keep this helper on the legacy complete-project-ZIP route. The dedicated
    # results-ZIP tests below exercise the stricter, manifest-locked route.
    if not any(classify_filename(name) == "mm" for name in files):
        archive_files["Project/Input_Data_PSCAD_Python_v11.xlsx"] = _minimal_mm_workbook()
    archive = _zip(archive_files)
    candidates = discover_sources([("project.zip", archive)])
    selected = {
        role: (
            role_candidates[selected_lg]
            if role == "lg" and len(role_candidates) > selected_lg
            else role_candidates[0]
            if len(role_candidates) == 1
            else None
        )
        for role, role_candidates in candidates.items()
    }
    return candidates, load_project_data(selected, len(candidates["manifest"]))


def test_zip_discovery_keeps_multiple_candidates_and_skips_export_directories():
    archive = _zip(
        {
            "Project/LGp.csv": b"case,data",
            "Project/LGp_revised.csv": b"case,data2",
            "Project/LLp.csv": b"case,data",
            "Project/Input_Data_PSCAD_Python_v11.xlsx": b"workbook",
            "Project/SA.xlsx": b"sa",
            "Project/RunEnvelopePeaks.csv.gz": b"gzip",
            "exports/LGp_export.csv": b"export",
        }
    )
    candidates = discover_sources([("project.zip", archive)])
    assert [candidate.filename for candidate in candidates["lg"]] == ["LGp.csv", "LGp_revised.csv"]
    assert [candidate.filename for candidate in candidates["ll"]] == ["LLp.csv"]
    assert candidates["mm"][0].filename == "Input_Data_PSCAD_Python_v11.xlsx"
    assert candidates["sa"][0].filename == "SA.xlsx"
    assert candidates["run_peaks"][0].filename == "RunEnvelopePeaks.csv.gz"
    assert set(candidates) == set(SOURCE_ROLES)


def test_discovery_accepts_individual_uploaded_csv_and_excel_files():
    files = [
        ("LGp.csv", b"Time (s),Max_all\n0,10\n"),
        ("LLp.csv", b"Time (s),Max_all\n0,11\n"),
        ("Input_Data_PSCAD_Python_v11.xlsx", b"workbook"),
        ("SA.xlsx", b"SA workbook"),
        ("RunEnvelopePeaks.csv.gz", b"gzip"),
        (EXPORT_MANIFEST_FILENAME, b"{}"),
    ]

    candidates = discover_sources(files)

    assert candidates["lg"][0].origin == "Uploaded"
    assert candidates["lg"][0].data == files[0][1]
    assert candidates["ll"][0].filename == "LLp.csv"
    assert candidates["mm"][0].filename == "Input_Data_PSCAD_Python_v11.xlsx"
    assert candidates["sa"][0].filename == "SA.xlsx"
    assert candidates["run_peaks"][0].filename == "RunEnvelopePeaks.csv.gz"
    assert candidates["manifest"][0].filename == EXPORT_MANIFEST_FILENAME
    assert set(candidates) == set(SOURCE_ROLES)
    assert classify_filename("RunEnvelopePeaks.csv.gz") == "run_peaks"
    assert classify_filename("RunEnvelopes.csv.gz") is None
    assert classify_filename(EXPORT_MANIFEST_FILENAME) == "manifest"


def test_mm_workbook_filename_accepts_both_011_and_v11_versions():
    assert classify_filename("Input_Data_PSCAD_Python_0.11.xlsx") == "mm"
    assert classify_filename("Input_Data_PSCAD_Python_v11.xlsx") == "mm"


def test_run_peak_gzip_is_loaded_and_conflicting_fault_labels_are_unclassified():
    rows = pd.DataFrame(
        [
            {"Case": "C1_F01", "Run": 1, "Fault_type": "AG", "MM_ID": "MM_66_A", "LG_SFO_kV_peak": 120, "LG_TOV_kV_peak": 130, "LL_SFO_kV_peak": 110, "LL_TOV_kV_peak": 125},
            {"Case": "C1_F01", "Run": 1, "Fault_type": "AB", "MM_ID": "MM_66_B", "LG_SFO_kV_peak": 100, "LG_TOV_kV_peak": 115, "LL_SFO_kV_peak": 90, "LL_TOV_kV_peak": 105},
        ]
    )
    content = gzip.compress(rows.to_csv(index=False).encode("utf-8"))
    envelope_rows = {"LG": [], "LL": []}
    for peak in rows.to_dict("records"):
        for measurement in ("LG", "LL"):
            for rank_s, metric in ((0.004, "SFO"), (0.020, "TOV")):
                value = peak[f"{measurement}_{metric}_kV_peak"]
                envelope_rows[measurement].append(
                    {
                        "Time (s)": rank_s,
                        "Max_A": value,
                        "Max_B": value - 1,
                        "Max_C": value - 2,
                        "MM_name_A": peak["MM_ID"],
                        "MM_name_B": peak["MM_ID"],
                        "MM_name_C": peak["MM_ID"],
                        "Max_all": value,
                        "Case": peak["Case"],
                        "Run": peak["Run"],
                        "Fault_type": peak["Fault_type"],
                        "MM_name_all": peak["MM_ID"],
                    }
                )
    selected = {
        "lg": SourceCandidate("lg", "LGp.csv", "Uploaded", data=pd.DataFrame(envelope_rows["LG"]).to_csv(index=False).encode("utf-8")),
        "ll": SourceCandidate("ll", "LLp.csv", "Uploaded", data=pd.DataFrame(envelope_rows["LL"]).to_csv(index=False).encode("utf-8")),
        "run_peaks": SourceCandidate("run_peaks", "RunEnvelopePeaks.csv.gz", "Uploaded", data=content),
    }
    loaded = load_project_data(selected)

    assert loaded.run_peaks is not None
    assert loaded.run_peaks_accepted
    assert loaded.run_peaks["Run"].astype(int).tolist() == [1, 1]
    assert loaded.run_peaks["Fault_type"].isna().all()
    assert any(issue["Code"] == "inconsistent_fault_mapping" for issue in loaded.issues)
    assert not any(issue["Blocking"] for issue in loaded.issues if issue["Area"] == "Run envelope peaks")


def test_run_peak_duplicate_case_run_mm_key_blocks_run_resolved_source():
    first = "C1,1,AG,MM_A,1,2,3,4"
    conflicting = "C1,1,AG,MM_A,1,2,3,5"
    source = gzip.compress(
        ("Case,Run,Fault_type,MM_ID,LG_SFO_kV_peak,LG_TOV_kV_peak,LL_SFO_kV_peak,LL_TOV_kV_peak\n" + first + "\n" + conflicting + "\n").encode("utf-8")
    )
    loaded = load_project_data(
        {"run_peaks": SourceCandidate("run_peaks", "RunEnvelopePeaks.csv.gz", "Uploaded", data=source)}
    )

    assert loaded.run_peaks is None
    assert any(issue["Code"] == "duplicate_run_mm" and issue["Blocking"] for issue in loaded.issues)


@pytest.mark.parametrize("identity_column", ["Case", "MM_ID"])
def test_run_peak_keys_colliding_after_identity_normalization_are_blocked(identity_column):
    rows = pd.read_csv(BytesIO(gzip.decompress(_ranked_run_peaks())))
    duplicate = rows.iloc[0].copy()
    duplicate[identity_column] = f" {duplicate[identity_column]} "
    rows = pd.concat([rows, duplicate.to_frame().T], ignore_index=True)
    peaks = gzip.compress(rows.to_csv(index=False).encode("utf-8"))
    _, loaded = _load_bundle(
        {
            "LGp.csv": _ranked_envelope_csv(100.0, 100.0),
            "LLp.csv": _ranked_envelope_csv(100.0, 100.0),
            "RunEnvelopePeaks.csv.gz": peaks,
        }
    )

    assert loaded.run_peaks is None
    assert not loaded.run_peaks_accepted
    assert loaded.peak_match_result is not None
    assert loaded.peak_match_result.status == "unusable"
    assert any(
        issue["Code"] == "duplicate_normalized_run_mm" and issue["Blocking"]
        for issue in loaded.issues
    )


def test_discovery_rejects_zip_mixed_with_individual_uploads():
    with pytest.raises(ValueError, match="either one complete project ZIP or individual"):
        discover_sources([("project.zip", _zip({})), ("LGp.csv", b"case,data")])


def test_zip_discovery_requires_production_sa_filename_and_ignores_legacy_wl():
    archive = _zip(
        {
            "Project/SAs(1).xlsx": b"old name",
            "Project/SAs.xlsx": b"legacy",
            "Project/WLs.xlsx": b"legacy",
            "Project/SA_final.xlsx": b"new SA",
        }
    )
    candidates = discover_sources([("project.zip", archive)])
    assert [candidate.filename for candidate in candidates["sa"]] == ["SA_final.xlsx"]
    assert classify_filename("SAs(1).xlsx") is None
    assert classify_filename("SAs.xlsx") is None
    assert classify_filename("WLs.xlsx") is None


def test_zip_discovery_recognises_only_the_supported_run_peak_filename():
    archive = _zip(
        {
            "Project/LGp.csv": b"Time (s),Max_all\n0,10\n",
            "Project/LLp.csv": b"Time (s),Max_all\n0,11\n",
            "Project/RunEnvelopePeaks.csv.gz": b"gzip",
            "Project/Input_Data_PSCAD_Python_v11.xlsx": b"workbook",
        }
    )
    candidates = discover_sources([("project.zip", archive)])
    assert [candidate.filename for candidate in candidates["lg"]] == ["LGp.csv"]
    assert [candidate.filename for candidate in candidates["ll"]] == ["LLp.csv"]
    assert [candidate.filename for candidate in candidates["run_peaks"]] == ["RunEnvelopePeaks.csv.gz"]
    assert set(candidates) == set(SOURCE_ROLES)


def _valid_results_zip_files() -> dict[str, bytes]:
    lg = _minimal_envelope_csv(120.0)
    ll = _minimal_envelope_csv(110.0)
    peaks = _minimal_run_peaks(105.0)
    return {
        "LGp.csv": lg,
        "LLp.csv": ll,
        "RunEnvelopePeaks.csv.gz": peaks,
        EXPORT_MANIFEST_FILENAME: _manifest_bytes(lg, ll, peaks),
    }


@pytest.mark.parametrize("zip_first", [True, False])
def test_results_zip_locks_all_result_candidates_and_accepts_either_upload_order(zip_first: bool):
    files = _valid_results_zip_files()
    archive = _results_zip(files)
    mm = ("Input_Data_PSCAD_Python_0.11.xlsx", _minimal_mm_workbook())
    uploads = [("anything_named.zip", archive), mm] if zip_first else [mm, ("anything_named.zip", archive)]

    candidates = discover_sources(uploads)

    assert all(len(candidates[role]) == 1 for role in RESULTS_ZIP_ROLES)
    assert all(candidates[role][0].requires_exact_manifest for role in RESULTS_ZIP_ROLES)
    assert {candidates[role][0].origin for role in RESULTS_ZIP_ROLES} == {"Results ZIP"}
    assert candidates["mm"][0].origin == "Uploaded"
    assert candidates["sa"] == []
    selected = {role: roles[0] if len(roles) == 1 else None for role, roles in candidates.items()}
    loaded = load_project_data(selected, len(candidates["manifest"]))
    assert loaded.export_provenance_status == "verified"
    assert loaded.run_peaks_accepted
    assert loaded.run_peaks is not None
    assert loaded.mm_blocks is not None


@pytest.mark.parametrize(
    ("members", "message"),
    [
        (("LGp.csv", "RunEnvelopePeaks.csv.gz", EXPORT_MANIFEST_FILENAME), "missing LLp.csv"),
        (("LGp.csv", "LLp.csv", "RunEnvelopePeaks.csv.gz"), "missing EnvelopeExportManifest.json"),
    ],
)
def test_results_zip_rejects_missing_roles(members: tuple[str, ...], message: str):
    files = _valid_results_zip_files()
    partial = {name: files[name] for name in members}
    with pytest.raises(ValueError, match=message):
        discover_sources([("renamed.zip", _results_zip(partial))])


def test_results_zip_rejects_duplicate_roles_and_unexpected_files():
    files = _valid_results_zip_files()
    duplicate = dict(files)
    duplicate["extra/LLp.csv"] = files["LLp.csv"]
    with pytest.raises(ValueError, match="duplicate LLp.csv"):
        discover_sources([("renamed.zip", _results_zip(duplicate))])

    unexpected = dict(files)
    unexpected["notes.txt"] = b"not part of the result contract"
    with pytest.raises(ValueError, match="unexpected file.*notes.txt"):
        discover_sources([("renamed.zip", _results_zip(unexpected))])


def test_results_zip_rejects_mixed_loose_result_files_and_multiple_workbooks():
    files = _valid_results_zip_files()
    archive = _results_zip(files)
    with pytest.raises(ValueError, match="Remove loose result files"):
        discover_sources([("results.zip", archive), ("LGp.csv", files["LGp.csv"])])
    with pytest.raises(ValueError, match="Upload one PSCAD input workbook"):
        discover_sources(
            [
                ("results.zip", archive),
                ("Input_Data_PSCAD_Python_v11.xlsx", _minimal_mm_workbook()),
                ("Input_Data_PSCAD_Python_0.11.xlsx", _minimal_mm_workbook()),
            ]
        )
    with pytest.raises(ValueError, match="only with one PSCAD input workbook and optional SA workbook"):
        discover_sources(
            [
                ("results.zip", archive),
                ("Input_Data_PSCAD_Python_v11.xlsx", _minimal_mm_workbook()),
                ("notes.txt", b"unrecognized upload"),
            ]
        )


def test_results_zip_manifest_mismatch_blocks_all_bundle_results_before_load():
    files = _valid_results_zip_files()
    candidates = discover_sources(
        [
            ("results.zip", _results_zip(files)),
            ("Input_Data_PSCAD_Python_v11.xlsx", _minimal_mm_workbook()),
        ]
    )
    selected = {role: roles[0] if len(roles) == 1 else None for role, roles in candidates.items()}
    selected["ll"] = replace(selected["ll"], data=selected["ll"].data + b"\n")

    loaded = load_project_data(selected, len(candidates["manifest"]))

    assert loaded.lg is None and loaded.ll is None and loaded.run_peaks is None
    assert loaded.export_provenance_status == "invalid"
    assert any(issue["Code"] == "results_zip_not_verified" and issue["Blocking"] for issue in loaded.issues)


@pytest.mark.parametrize("bad_peaks", [b"not gzip", gzip.compress(b"not,a,run,peaks\n1,2,3,4\n")])
def test_exact_manifest_with_malformed_peaks_rejects_results_zip_without_fallback(bad_peaks: bytes):
    files = _valid_results_zip_files()
    files["RunEnvelopePeaks.csv.gz"] = bad_peaks
    files[EXPORT_MANIFEST_FILENAME] = _manifest_bytes(files["LGp.csv"], files["LLp.csv"], bad_peaks)
    candidates = discover_sources(
        [
            ("results.zip", _results_zip(files)),
            ("Input_Data_PSCAD_Python_v11.xlsx", _minimal_mm_workbook()),
        ]
    )
    selected = {role: roles[0] if len(roles) == 1 else None for role, roles in candidates.items()}

    loaded = load_project_data(selected, len(candidates["manifest"]))

    assert loaded.export_provenance_status == "verified"
    assert loaded.lg is None and loaded.ll is None and loaded.run_peaks is None
    assert not loaded.run_peaks_accepted
    assert loaded.peak_match_result is not None
    assert loaded.peak_match_result.status == "unusable"
    assert "No representative-envelope fallback was used" in loaded.peak_match_result.message
    assert any(issue["Code"] == "results_zip_peaks_invalid" and issue["Blocking"] for issue in loaded.issues)


def test_results_zip_oversized_member_is_rejected_before_read(monkeypatch):
    files = _valid_results_zip_files()
    monkeypatch.setitem(RESULTS_ZIP_MAX_MEMBER_BYTES, "lg", 1)
    with pytest.raises(ValueError, match="LGp.csv.*limit is 1 bytes"):
        discover_sources([("results.zip", _results_zip(files))])


def test_results_zip_rejects_nested_peaks_gzip_expansion_over_limit():
    peaks = SourceCandidate(
        "run_peaks",
        "RunEnvelopePeaks.csv.gz",
        "Results ZIP",
        data=gzip.compress(b"column\n" + b"x" * 100),
        requires_exact_manifest=True,
        max_uncompressed_bytes=24,
    )
    with pytest.raises(ValueError, match="decompression limit"):
        _read_csv(peaks)


def test_manifest_verifies_exact_individual_and_zip_source_bytes():
    lg = _minimal_envelope_csv(120.0)
    ll = _minimal_envelope_csv(110.0)
    peaks = _minimal_run_peaks(105.0)
    files = {
        "LGp.csv": lg,
        "LLp.csv": ll,
        "RunEnvelopePeaks.csv.gz": peaks,
        EXPORT_MANIFEST_FILENAME: _manifest_bytes(lg, ll, peaks),
    }

    zip_candidates, zip_project = _load_bundle(files)
    individual_candidates = discover_sources(list(files.items()))
    individual_selected = {
        role: role_candidates[0] if len(role_candidates) == 1 else None
        for role, role_candidates in individual_candidates.items()
    }
    individual_project = load_project_data(individual_selected, len(individual_candidates["manifest"]))

    assert len(zip_candidates["manifest"]) == 1
    assert zip_project.export_provenance_status == individual_project.export_provenance_status == "verified"
    assert zip_project.run_peaks is not None and len(zip_project.run_peaks) == 1
    assert individual_project.run_peaks is not None and len(individual_project.run_peaks) == 1


def test_manifest_rejects_stale_gzip_even_when_case_run_mm_ids_are_unchanged():
    lg = _ranked_envelope_csv(100.0, 100.0)
    ll = _ranked_envelope_csv(100.0, 100.0)
    certified_peaks = _ranked_run_peaks()
    stale_peaks = _ranked_run_peaks(ll_tov=99.0)
    files = {
        "LGp.csv": lg,
        "LLp.csv": ll,
        "RunEnvelopePeaks.csv.gz": stale_peaks,
        EXPORT_MANIFEST_FILENAME: _manifest_bytes(lg, ll, certified_peaks),
    }

    _, project = _load_bundle(files)

    assert project.lg is not None and project.ll is not None
    assert project.export_provenance_status == "partial"
    assert not project.run_peaks_rejected_by_manifest
    assert project.run_peaks is None
    assert project.peak_match_result is not None
    assert project.peak_match_result.status == "mismatch"
    assert project.peak_match_result.mismatched_points == 1
    assert project.peak_match_result.warning_message == "Run peaks don’t match the LG/LL envelopes. Run-level heatmaps are off."


def test_stale_gzip_example_changes_ll_sdpf_actual_count_from_one_of_three_to_zero_of_three():
    rows = pd.DataFrame(
        [
            {"Case": "C1_F01", "Run": run, "Fault_type": "AG", "MM_ID": "MM_A", "LG_SFO_kV_peak": 50.0, "LG_TOV_kV_peak": 50.0, "LL_SFO_kV_peak": 50.0, "LL_TOV_kV_peak": voltage}
            for run, voltage in ((1, 101.0), (2, 95.0), (3, 80.0))
        ]
    )
    certified = gzip.compress(rows.to_csv(index=False).encode("utf-8"))
    stale_rows = rows.copy()
    stale_rows.loc[0, "LL_TOV_kV_peak"] = 95.0
    stale = gzip.compress(stale_rows.to_csv(index=False).encode("utf-8"))
    limits = pd.DataFrame(
        [{"Group": "MM_A", "Un": 66.0, "SDPF_LL": 70.0, "SIWL_LL": 250.0}]
    )
    certified_screen = screen_run_peak_data(pd.read_csv(BytesIO(gzip.decompress(certified))), limits, "LL", "SDPF")
    stale_screen = screen_run_peak_data(pd.read_csv(BytesIO(gzip.decompress(stale))), limits, "LL", "SDPF")
    assert certified_screen.eligible["Actual withstand exceeded"].sum() == 1
    assert len(certified_screen.eligible) == 3
    assert stale_screen.eligible["Actual withstand exceeded"].sum() == 0
    assert len(stale_screen.eligible) == 3


def test_manifest_rejects_mixed_representative_files_but_accepts_selected_matching_duplicate_candidate():
    lg = _minimal_envelope_csv(120.0)
    ll = _minimal_envelope_csv(110.0)
    peaks = _minimal_run_peaks(105.0)
    files = {
        "LGp.csv": _minimal_envelope_csv(100.0),
        "LGp_revised.csv": lg,
        "LLp.csv": ll,
        "RunEnvelopePeaks.csv.gz": peaks,
        EXPORT_MANIFEST_FILENAME: _manifest_bytes(lg, ll, peaks),
    }

    candidates, matching_project = _load_bundle(files, selected_lg=1)
    _, mixed_project = _load_bundle(files, selected_lg=0)

    assert [candidate.filename for candidate in candidates["lg"]] == ["LGp.csv", "LGp_revised.csv"]
    assert matching_project.export_provenance_status == "verified"
    assert matching_project.run_peaks is not None
    assert mixed_project.export_provenance_status == "invalid"
    assert mixed_project.run_peaks is None
    assert mixed_project.lg is not None and mixed_project.ll is not None


@pytest.mark.parametrize(
    "manifest",
    [
        b"{",
        b'{"schema_version":2,"files":{}}',
        b'{"schema_version":1,"schema_version":1,"files":{}}',
        b'{"schema_version":1,"files":{"lg":{"name":"LGp.csv","sha256":"ABC"},"ll":{"name":"LLp.csv","sha256":"0000000000000000000000000000000000000000000000000000000000000000"}}}',
    ],
)
def test_malformed_unsupported_duplicate_key_and_bad_digest_manifests_fail_closed(manifest: bytes):
    lg = _minimal_envelope_csv(120.0)
    ll = _minimal_envelope_csv(110.0)
    peaks = _minimal_run_peaks(105.0)
    _, project = _load_bundle(
        {
            "LGp.csv": lg,
            "LLp.csv": ll,
            "RunEnvelopePeaks.csv.gz": peaks,
            EXPORT_MANIFEST_FILENAME: manifest,
        }
    )

    assert project.export_provenance_status == "invalid"
    assert project.run_peaks_rejected_by_manifest
    assert project.run_peaks is None
    assert project.lg is not None and project.ll is not None


def test_results_zip_duplicate_manifest_is_rejected_during_discovery():
    lg = _minimal_envelope_csv(120.0)
    ll = _minimal_envelope_csv(110.0)
    peaks = _minimal_run_peaks(105.0)
    manifest = _manifest_bytes(lg, ll, peaks)
    archive_bytes = BytesIO()
    with ZipFile(archive_bytes, "w", ZIP_DEFLATED) as archive:
        archive.writestr("Project/LGp.csv", lg)
        archive.writestr("Project/LLp.csv", ll)
        archive.writestr("Project/RunEnvelopePeaks.csv.gz", peaks)
        archive.writestr(f"Project/{EXPORT_MANIFEST_FILENAME}", manifest)
        with pytest.warns(UserWarning, match="Duplicate name"):
            archive.writestr(f"Project/{EXPORT_MANIFEST_FILENAME}", manifest)
    with pytest.raises(ValueError, match="duplicate EnvelopeExportManifest.json"):
        discover_sources([("project.zip", archive_bytes.getvalue())])


def test_missing_manifest_only_accepts_run_peaks_when_representative_points_match():
    _, project = _load_bundle(
        {
            "LGp.csv": _ranked_envelope_csv(105.04, 99.99),
            "LLp.csv": _ranked_envelope_csv(210.06, 80.04),
            "RunEnvelopePeaks.csv.gz": _ranked_run_peaks(
                105.0, 100.0, 210.1, 80.0
            ),
        }
    )

    assert project.export_provenance_status == "absent"
    assert not project.run_peaks_rejected_by_manifest
    assert project.run_peaks_accepted
    assert project.run_peaks is not None
    assert project.peak_match_result is not None
    assert project.peak_match_result.status == "matched"
    assert project.peak_match_result.matched_points == 4
    assert project.peak_match_result.total_points == 4
    assert not project.peak_match_result.warning_message
    assert "Export provenance remains unverified" in project.peak_match_result.message
    assert "No EnvelopeExportManifest.json" in project.export_provenance_message


def test_missing_manifest_changed_peak_with_same_identity_is_rejected():
    _, project = _load_bundle(
        {
            "LGp.csv": _ranked_envelope_csv(100.0, 100.0),
            "LLp.csv": _ranked_envelope_csv(100.0, 100.0),
            "RunEnvelopePeaks.csv.gz": _ranked_run_peaks(ll_tov=100.2),
        }
    )

    assert project.peak_match_result is not None
    assert project.peak_match_result.status == "mismatch"
    assert project.peak_match_result.matched_points == 3
    assert project.peak_match_result.mismatched_points == 1
    assert project.run_peaks is None


def test_representative_peak_match_requires_all_four_measurement_rank_groups():
    lg, ll, peaks = _parsed_ranked_sources()
    ll = ll.loc[ll["Time (s)"].ne(0.020)].copy()

    result = compare_representative_peak_points(lg, ll, peaks)

    assert result.status == "incomplete"
    assert result.matched_points == 3
    assert result.total_points == 3
    assert result.missing_points == 0
    assert "LL 20 ms" in result.message


def test_representative_peak_match_reports_unmatched_identity_as_unavailable_coverage():
    lg, ll, peaks = _parsed_ranked_sources()
    peaks["Run"] = 2

    result = compare_representative_peak_points(lg, ll, peaks)

    assert result.status == "no_comparable_points"
    assert result.matched_points == 0
    assert result.total_points == 4
    assert result.missing_points == 4
    assert "no unique finite Case/Run/MM values matched" in result.message


def test_ambiguous_run_peak_keys_do_not_count_as_matches():
    lg, ll, peaks = _parsed_ranked_sources()
    peaks = pd.concat([peaks, peaks], ignore_index=True)

    result = compare_representative_peak_points(lg, ll, peaks)

    assert result.status == "no_comparable_points"
    assert result.matched_points == 0
    assert result.missing_points == 4


def test_no_finite_representative_points_returns_specific_unavailable_reason():
    lg, ll, peaks = _parsed_ranked_sources()
    lg["Time (s)"] = 0.010
    ll["Time (s)"] = 0.010

    result = compare_representative_peak_points(lg, ll, peaks)

    assert result.status == "no_points"
    assert result.warning_message
    assert "no finite LG/LL Max_all samples" in result.message


def test_run_peak_matching_uses_case_run_and_mm_for_usual_and_pni_rows():
    for case, mm_ids in (
        ("C1_F01", ["MM_66_BUS1"]),
        ("C1_F01", ["MM_66_HKW", "MM_66_STR_A"]),
    ):
        envelope_rows = [
            {
                "Time (s)": rank_s,
                "Max_A": value,
                "Max_B": value - 1,
                "Max_C": value - 2,
                "MM_name_A": mm_id,
                "MM_name_B": mm_id,
                "MM_name_C": mm_id,
                "Max_all": value,
                "Case": case,
                "Run": 1,
                "Fault_type": "AG",
                "MM_name_all": mm_id,
            }
            for mm_id in mm_ids
            for rank_s, value in ((0.004, 100.04), (0.020, 90.06))
        ]
        lg = pd.DataFrame(envelope_rows)
        ll = pd.DataFrame(envelope_rows)
        peak_rows = pd.DataFrame(
            [
                {
                    "Case": case,
                    "Run": 1,
                    "Fault_type": "ABG",
                    "MM_ID": mm_id,
                    "LG_SFO_kV_peak": 100.0,
                    "LG_TOV_kV_peak": 90.1,
                    "LL_SFO_kV_peak": 100.0,
                    "LL_TOV_kV_peak": 90.1,
                }
                for mm_id in mm_ids
            ]
        )

        result = compare_representative_peak_points(lg, ll, peak_rows)

        assert result.status == "matched"
        assert result.matched_points == 4 * len(mm_ids)
        assert result.total_points == 4 * len(mm_ids)


def test_valid_manifest_without_companion_is_representative_only():
    lg = _minimal_envelope_csv(120.0)
    ll = _minimal_envelope_csv(110.0)
    _, project = _load_bundle(
        {
            "LGp.csv": lg,
            "LLp.csv": ll,
            EXPORT_MANIFEST_FILENAME: _manifest_bytes(lg, ll),
        }
    )

    assert project.export_provenance_status == "verified"
    assert project.run_peaks is None
    assert not project.run_peaks_rejected_by_manifest


def test_csv_only_without_manifest_remains_representative_only_and_unverified():
    _, project = _load_bundle(
        {
            "LGp.csv": _minimal_envelope_csv(120.0),
            "LLp.csv": _minimal_envelope_csv(110.0),
        }
    )

    assert project.export_provenance_status == "absent"
    assert project.lg is not None and project.ll is not None
    assert project.run_peaks is None


def test_valid_manifest_without_peak_entry_allows_numeric_match_but_stays_unverified():
    lg = _ranked_envelope_csv(100.0, 100.0)
    ll = _ranked_envelope_csv(100.0, 100.0)
    peaks = _ranked_run_peaks()
    _, project = _load_bundle(
        {
            "LGp.csv": lg,
            "LLp.csv": ll,
            "RunEnvelopePeaks.csv.gz": peaks,
            EXPORT_MANIFEST_FILENAME: _manifest_bytes(lg, ll),
        }
    )

    assert project.export_provenance_status == "partial"
    assert not project.run_peaks_rejected_by_manifest
    assert project.run_peaks_accepted
    assert project.run_peaks is not None
    assert project.peak_match_result is not None
    assert project.peak_match_result.status == "matched"
    assert "Export provenance remains unverified" in project.peak_match_result.message


def test_valid_manifest_with_mismatched_unlisted_peaks_falls_back_to_representative_mode():
    lg = _ranked_envelope_csv(100.0, 100.0)
    ll = _ranked_envelope_csv(100.0, 100.0)
    peaks = _ranked_run_peaks(ll_tov=99.0)
    _, project = _load_bundle(
        {
            "LGp.csv": lg,
            "LLp.csv": ll,
            "RunEnvelopePeaks.csv.gz": peaks,
            EXPORT_MANIFEST_FILENAME: _manifest_bytes(lg, ll),
        }
    )

    assert project.export_provenance_status == "partial"
    assert project.peak_match_result is not None
    assert project.peak_match_result.status == "mismatch"
    assert not project.run_peaks_accepted
    assert project.run_peaks is None


def test_invalid_zip_reports_a_clear_input_error():
    with pytest.raises(ValueError, match="not a valid ZIP archive"):
        discover_sources([("project.zip", b"not a zip")])


def test_load_removes_only_exact_duplicate_rows_and_blocks_conflicting_curve_indexes():
    header = "Time (s),Max_A,Max_B,Max_C,MM_name_A,MM_name_B,MM_name_C,Max_all,Case,Run,Fault_type,MM_name_all"
    source_row = "0,100,90,80,MM_A,MM_A,MM_A,100,Case 1,1,AG,MM_A"
    exact = (header + "\n" + source_row + "\n" + source_row + "\n").encode("utf-8")
    inputs = {
        role: SourceCandidate(role, f"{role.upper()}p.csv", "Uploaded", data=exact)
        for role in ("lg", "ll")
    }

    loaded = load_project_data(inputs)

    assert len(loaded.lg) == len(loaded.ll) == 1
    cleaned = [issue for issue in loaded.issues if issue["Code"] == "exact_duplicate_rows_removed"]
    assert len(cleaned) == 2
    assert all(not issue["Blocking"] for issue in cleaned)
    assert not any(issue["Code"] == "duplicate_curve_index" for issue in loaded.issues)

    conflicting = (header + "\n" + source_row + "\n" + source_row.replace(",100,Case 1", ",101,Case 1") + "\n").encode("utf-8")
    invalid = load_project_data({
        role: SourceCandidate(role, f"{role.upper()}p.csv", "Uploaded", data=conflicting)
        for role in ("lg", "ll")
    })
    assert sum(issue["Code"] == "duplicate_curve_index" and issue["Blocking"] for issue in invalid.issues) == 2


def test_05_project_zip_loads_the_011_workbook_and_current_sa_source():
    root = Path(__file__).resolve().parents[2] / "05_Test_data"
    rewritten = BytesIO()
    with ZipFile(rewritten, "w", ZIP_DEFLATED) as project:
        for path in root.iterdir():
            if not path.is_file() or path.suffix.casefold() not in {".csv", ".xlsx"}:
                continue
            name = path.name.replace(
                "Input_Data_PSCAD_Python_v11.xlsx",
                "Input_Data_PSCAD_Python_0.11.xlsx",
            )
            project.writestr(f"Project/{name}", path.read_bytes())

    candidates = discover_sources([("project.zip", rewritten.getvalue())])
    assert [candidate.filename for candidate in candidates["mm"]] == ["Input_Data_PSCAD_Python_0.11.xlsx"]
    project_data = load_project_data({
        role: files[0] if len(files) == 1 else None
        for role, files in candidates.items()
    })

    assert project_data.lg is not None and len(project_data.lg) == 133_000
    assert project_data.ll is not None and len(project_data.ll) == 133_000
    assert project_data.lg["Case"].nunique() == project_data.ll["Case"].nunique() == 8
    assert project_data.lg["MM_name_all"].nunique() == project_data.ll["MM_name_all"].nunique() == 67
    assert project_data.mm_blocks is not None
    assert len(project_data.mm_blocks) == 68
    assert project_data.sa is not None and project_data.sa.kind == "new"
    assert set(project_data.sa.curves["SA_ID"]) == {"66 WTT SA"}
    assert nominal_voltages(project_data.mm_blocks, available_mms(project_data.lg, project_data.ll)) == [33.0, 66.0, 230.0, 380.0]
    assert not any(issue["Blocking"] and issue["Area"] in {"LG CSV", "LL CSV"} for issue in project_data.issues)
    duplicate_notices = [issue for issue in project_data.issues if issue["Code"] == "exact_duplicate_rows_removed"]
    assert not duplicate_notices


def test_07_fixture_parity_between_legacy_routes_and_verified_results_zip():
    root = Path(__file__).resolve().parents[2] / "07_Test_data"
    fixture = {
        path.name: path.read_bytes()
        for path in root.iterdir()
        if path.is_file() and path.name in {
            "LGp.csv",
            "LLp.csv",
            "RunEnvelopePeaks.csv.gz",
            "Input_Data_PSCAD_Python_0.11.xlsx",
            "SA.xlsx",
        }
    }

    legacy_loose_candidates = discover_sources(list(fixture.items()))
    legacy_loose = load_project_data(
        {role: candidates[0] if len(candidates) == 1 else None for role, candidates in legacy_loose_candidates.items()}
    )
    assert legacy_loose.export_provenance_status == "absent"
    assert legacy_loose.run_peaks_accepted

    project_zip = _zip({f"Project/{name}": content for name, content in fixture.items()})
    legacy_zip_candidates = discover_sources([("complete-project.zip", project_zip)])
    legacy_zip = load_project_data(
        {role: candidates[0] if len(candidates) == 1 else None for role, candidates in legacy_zip_candidates.items()}
    )
    assert legacy_zip.export_provenance_status == "absent"
    assert legacy_zip.run_peaks_accepted
    for role in ("lg", "ll", "run_peaks", "mm_blocks"):
        assert getattr(legacy_loose, role).equals(getattr(legacy_zip, role))
    assert legacy_loose.sa is not None and legacy_zip.sa is not None
    assert legacy_loose.sa.curves.equals(legacy_zip.sa.curves)
    assert legacy_loose.sa.assignments.equals(legacy_zip.sa.assignments)
    del legacy_zip

    results_files = {
        role_name: fixture[role_name]
        for role_name in ("LGp.csv", "LLp.csv", "RunEnvelopePeaks.csv.gz")
    }
    results_files[EXPORT_MANIFEST_FILENAME] = _manifest_bytes(
        results_files["LGp.csv"],
        results_files["LLp.csv"],
        results_files["RunEnvelopePeaks.csv.gz"],
    )
    strict_candidates = discover_sources(
        [
            ("renamed-results-file.zip", _results_zip(results_files)),
            ("Input_Data_PSCAD_Python_0.11.xlsx", fixture["Input_Data_PSCAD_Python_0.11.xlsx"]),
            ("SA.xlsx", fixture["SA.xlsx"]),
        ]
    )
    strict = load_project_data(
        {role: candidates[0] if len(candidates) == 1 else None for role, candidates in strict_candidates.items()}
    )
    assert strict.export_provenance_status == "verified"
    assert strict.run_peaks_accepted

    for role in ("lg", "ll", "run_peaks", "mm_blocks"):
        assert getattr(legacy_loose, role).equals(getattr(strict, role))
    assert legacy_loose.sa is not None and strict.sa is not None
    assert legacy_loose.sa.curves.equals(strict.sa.curves)
    assert legacy_loose.sa.assignments.equals(strict.sa.assignments)


def test_source_signature_changes_for_file_replacement_and_upload_content():
    root = Path(__file__).resolve().parents[1] / ".test-temp"
    root.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=root) as work:
        folder = Path(work)
        path = folder / "LGp.csv"
        path.write_text("first", encoding="utf-8")
        candidate = SourceCandidate("lg", path.name, "Test", path=path)
        first = source_signature({"lg": candidate})
        path.write_text("other", encoding="utf-8")
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
        second = source_signature({"lg": candidate})
        assert first != second
        upload_a = SourceCandidate("lg", "LGp.csv", "Uploaded", data=b"csv-A")
        upload_b = SourceCandidate("lg", "LGp.csv", "Uploaded", data=b"csv-B")
        assert source_signature({"lg": upload_a}) != source_signature({"lg": upload_b})


def test_mm_workbook_can_be_replaced_after_loading():
    root = Path(__file__).resolve().parents[1] / ".test-temp"
    root.mkdir(exist_ok=True)
    source = Path(__file__).resolve().parents[2] / "04_Test_data" / "Input_Data_PSCAD_Python_v11.xlsx"
    assert source.exists()
    with TemporaryDirectory(dir=root) as work:
        folder = Path(work)
        path = folder / source.name
        path.write_bytes(source.read_bytes())
        candidate = SourceCandidate("mm", path.name, "Test", path=path)
        loaded = load_project_data({"mm": candidate})
        assert loaded.mm_blocks is not None and len(loaded.mm_blocks) == 31
        moved = folder / "replaced.xlsx"
        path.replace(moved)
        assert moved.exists() and not path.exists()


def _with_sustained_companion(files, rows, *, wrong_digest=False):
    from sustained_sdpf_import import COLUMNS, SUSTAINED_FILENAME

    files = dict(files)
    payload = gzip.compress(pd.DataFrame(rows, columns=COLUMNS).to_csv(index=False).encode())
    files[SUSTAINED_FILENAME] = payload
    baseline = files.get(EXPORT_MANIFEST_FILENAME) or _manifest_bytes(
        files["LGp.csv"], files["LLp.csv"], files["RunEnvelopePeaks.csv.gz"],
    )
    manifest = json.loads(baseline)
    manifest["schema_version"] = 2
    manifest["files"]["sustained_sdpf"] = {
        "name": SUSTAINED_FILENAME,
        "sha256": "0" * 64 if wrong_digest else sha256(payload).hexdigest(),
    }
    files[EXPORT_MANIFEST_FILENAME] = json.dumps(manifest).encode()
    return files


def _sustained_rows(case, run, mm, peak=70.0 * 2**0.5):
    return [
        (case, run, "AG", mm, "LG", "actual", peak, peak / 1.15, 20, 50,
         "chronological_peak_v1", "A-G", 1.2, 0.023, 110),
        (case, run, "AG", mm, "LL", "clear", peak, peak / 1.15, 20, 50,
         "chronological_peak_v1", "", "", "", ""),
    ]


def _sustained_bundle_project(files):
    candidates = discover_sources([
        ("Results.zip", _results_zip(files)), ("Input_Data_PSCAD_Python_v11.xlsx", _minimal_mm_workbook()),
    ])
    return load_project_data({role: values[0] if values else None for role, values in candidates.items()}, 1)


def test_v2_sustained_zip_uses_chronological_flags_and_disagrees_with_ranked_when_appropriate():
    from ic_heatmaps import screen_sustained_sdpf, screen_run_peak_data

    files = _valid_results_zip_files()
    keys = pd.read_csv(BytesIO(gzip.decompress(files["RunEnvelopePeaks.csv.gz"])))
    rows = [row for case, run, mm in keys[["Case", "Run", "MM_ID"]].itertuples(index=False, name=None)
            for row in _sustained_rows(case, run, mm)]
    project = _sustained_bundle_project(_with_sustained_companion(files, rows))
    assert project.run_peaks_accepted and project.sustained_sdpf is not None, project.sustained_sdpf_message
    selection = (keys["Case"].unique().tolist(), keys["MM_ID"].unique().tolist())
    ranked = screen_run_peak_data(project.run_peaks, project.mm_blocks, "LL", "SDPF")
    sustained = screen_sustained_sdpf(project.sustained_sdpf, project.mm_blocks, *selection, "LL")
    assert ranked.eligible["Actual withstand exceeded"].any()
    assert len(sustained.eligible) == len(keys)
    assert not sustained.eligible["Actual withstand exceeded"].any()
    lg = screen_sustained_sdpf(project.sustained_sdpf, project.mm_blocks, *selection, "LG")
    assert lg.eligible["Actual withstand exceeded"].all()
    assert lg.eligible["Episode duration (s)"].eq(0.023).all()
    with pytest.raises(ValueError, match="Effective limit mismatch: MM_A"):
        changed = project.mm_blocks.assign(SDPF_LL=71.0)
        screen_sustained_sdpf(project.sustained_sdpf, changed, *selection, "LL")


@pytest.mark.parametrize("faults", [("AG", "ABCG"), ("ABCG", "ABCG")])
def test_v2_conflicting_fault_types_disable_only_the_companion(faults):
    rows = [list(row) for row in _sustained_rows("C1_F01", 1, "MM_A")]
    rows[0][2], rows[1][2] = faults
    project = _sustained_bundle_project(_with_sustained_companion(_valid_results_zip_files(), rows))
    assert project.run_peaks_accepted and project.run_peaks["Fault_type"].tolist() == ["AG"]
    assert project.sustained_sdpf is None
    assert "conflicting fault types for Case C1_F01, Run 1: AG, ABCG" in project.sustained_sdpf_message


def test_v2_absent_fault_labels_are_not_inferred_from_ranked_peaks():
    rows = [list(row) for row in _sustained_rows("C1_F01", 1, "MM_A")]
    for row in rows:
        row[2] = ""
    project = _sustained_bundle_project(_with_sustained_companion(_valid_results_zip_files(), rows))
    assert project.sustained_sdpf["Fault_type"].isna().all()


@pytest.mark.parametrize("field", ["SDPF_kV_peak", "Safety_kV_peak"])
def test_sustained_limits_recheck_changed_values_within_mm_and_show_difference(field):
    from ic_heatmaps import screen_sustained_sdpf

    rows = _sustained_rows("C1_F01", 1, "MM_A")
    project = _sustained_bundle_project(_with_sustained_companion(_valid_results_zip_files(), rows))
    first = project.sustained_sdpf
    frame = pd.concat([first, first.assign(Run=2)], ignore_index=True)
    selected = (project.mm_blocks, ["C1_F01"], ["MM_A"])
    initial = frame.loc[3, field]
    frame.loc[3, field] = initial + 1e-9
    assert len(screen_sustained_sdpf(frame, *selected, "LL").eligible) == 2
    changed = initial - 1e-6
    assert f"{changed:g}" == f"{initial:g}"
    frame.loc[3, field] = changed
    with pytest.raises(ValueError, match="Effective limit mismatch: MM_A") as error:
        screen_sustained_sdpf(frame, *selected, "LL")
    assert f"{changed:.12g}" in str(error.value) and f"{initial:.12g}" in str(error.value)
    assert len(screen_sustained_sdpf(frame, *selected, "LG").eligible) == 2


@pytest.mark.parametrize("problem", ["duplicate", "digest", "missing_measurement", "bad_csv"])
def test_v2_optional_companion_failure_does_not_reject_verified_core(problem):
    files = _valid_results_zip_files()
    peaks = pd.read_csv(BytesIO(gzip.decompress(files["RunEnvelopePeaks.csv.gz"])))
    keys = peaks[["Case", "Run", "MM_ID"]].itertuples(index=False, name=None)
    rows = [row for key in keys for row in _sustained_rows(*key)]
    if problem == "duplicate":
        rows += rows[:1]
    if problem == "missing_measurement":
        rows = rows[1:]
    files = _with_sustained_companion(files, rows, wrong_digest=problem == "digest")
    if problem == "bad_csv":
        files["SustainedSDPF.csv.gz"] = b"not gzip"
        manifest = json.loads(files[EXPORT_MANIFEST_FILENAME])
        manifest["files"]["sustained_sdpf"]["sha256"] = sha256(b"not gzip").hexdigest()
        files[EXPORT_MANIFEST_FILENAME] = json.dumps(manifest).encode()
    project = _sustained_bundle_project(files)
    assert project.run_peaks_accepted and project.lg is not None and project.ll is not None
    assert project.sustained_sdpf is None and project.sustained_sdpf_message


def test_v2_sustained_nested_gzip_over_limit_rejects_only_optional_results(monkeypatch):
    import data_loader

    files = _valid_results_zip_files()
    peaks_limit = len(gzip.decompress(files["RunEnvelopePeaks.csv.gz"]))
    rows = _sustained_rows("C1_F01", 1, "MM_A")
    files = _with_sustained_companion(files, rows)
    assert len(gzip.decompress(files["SustainedSDPF.csv.gz"])) > peaks_limit
    monkeypatch.setattr(data_loader, "RESULTS_ZIP_MAX_PEAKS_EXPANDED_BYTES", peaks_limit)
    project = _sustained_bundle_project(files)
    assert project.run_peaks_accepted and project.sustained_sdpf is None
    assert "decompression limit" in project.sustained_sdpf_message


def test_v2_sustained_duplicate_archive_member_keeps_ambiguity_error():
    files = _with_sustained_companion(_valid_results_zip_files(), _sustained_rows("C1_F01", 1, "MM_A"))
    archive = _zip({
        **files,
        "second/SustainedSDPF.csv.gz": files["SustainedSDPF.csv.gz"],
    })
    with pytest.raises(ValueError, match="duplicate SustainedSDPF"):
        discover_sources([("Results.zip", archive)])
