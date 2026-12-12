import base64
import gzip
from hashlib import sha256
import json
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from ic_heatmaps import HEATMAP_COLOR_GOVERNING, HEATMAP_COLOR_LARGEST_EXCESS, HEATMAP_OUTLINE_WIDTH
from selection_state import selection_after_click


def _project_files(mm_id: str = "MM_A", voltage: float = 66.0) -> dict[str, bytes]:
    return _project_files_for_mms([(mm_id, voltage)])


def _project_files_for_mms(mms: list[tuple[str, float]]) -> dict[str, bytes]:
    rows = []
    for mm_id, nominal_voltage in mms:
        rows.extend(
            {
                "Time (s)": index,
                "Max_A": sample_voltage,
                "Max_B": sample_voltage - 2,
                "Max_C": sample_voltage - 4,
                "MM_name_A": mm_id,
                "MM_name_B": mm_id,
                "MM_name_C": mm_id,
                "Max_all": sample_voltage,
                "Case": "Case 1",
                "Run": 1,
                "Fault_type": "Test",
                "MM_name_all": mm_id,
            }
            for index, sample_voltage in ((0.0, 120.0), (0.02, 125.0), (0.04, 110.0))
        )
    mm = pd.DataFrame(
        [
            {
                "Group": mm_id,
                "Un": voltage,
                "Um": voltage * 1.1,
                "SDPF_LG": 70.0,
                "SDPF_LL": 70.0,
                "SIWL_LG": 100.0,
                "SIWL_LL": 100.0,
                "LIWL": 350.0,
            }
            for mm_id, voltage in mms
        ]
    )
    workbook = BytesIO()
    with pd.ExcelWriter(workbook, engine="openpyxl") as writer:
        mm.to_excel(writer, sheet_name="MM_blocks", index=False)
    return {
        "LGp.csv": pd.DataFrame(rows).to_csv(index=False).encode("utf-8"),
        "LLp.csv": pd.DataFrame(rows).to_csv(index=False).encode("utf-8"),
        "Input_Data_PSCAD_Python_v11.xlsx": workbook.getvalue(),
    }


def _project_zip(files: dict[str, bytes] | None = None) -> bytes:
    archive = BytesIO()
    with ZipFile(archive, "w", ZIP_DEFLATED) as project:
        for name, content in (files or _project_files()).items():
            project.writestr(f"Project/{name}", content)
    return archive.getvalue()


def _results_zip(files: dict[str, bytes], *, folder: str = "renamed bundle") -> bytes:
    archive = BytesIO()
    with ZipFile(archive, "w", ZIP_DEFLATED) as results:
        for filename in (
            "LGp.csv",
            "LLp.csv",
            "RunEnvelopePeaks.csv.gz",
            "EnvelopeExportManifest.json",
        ):
            results.writestr(f"{folder}/{filename}", files[filename])
    return archive.getvalue()


def _run_peak_csv(*, fault_mapping: bool = True) -> bytes:
    rows = pd.DataFrame(
        [
            {"Case": "Case 1", "Run": 1, "Fault_type": "AG" if fault_mapping else "", "MM_ID": "MM_A", "LG_SFO_kV_peak": 110, "LG_TOV_kV_peak": 110, "LL_SFO_kV_peak": 100, "LL_TOV_kV_peak": 100},
            {"Case": "Case 1", "Run": 2, "Fault_type": "AG" if fault_mapping else "", "MM_ID": "MM_A", "LG_SFO_kV_peak": 90, "LG_TOV_kV_peak": 90, "LL_SFO_kV_peak": 90, "LL_TOV_kV_peak": 90},
            {"Case": "Case 1", "Run": 3, "Fault_type": "AB" if fault_mapping else "", "MM_ID": "MM_A", "LG_SFO_kV_peak": 80, "LG_TOV_kV_peak": 80, "LL_SFO_kV_peak": 80, "LL_TOV_kV_peak": 80},
        ]
    )
    return gzip.compress(rows.to_csv(index=False).encode("utf-8"))


def _matched_peak_project_files() -> dict[str, bytes]:
    files = _project_files()
    peaks = pd.read_csv(BytesIO(gzip.decompress(_run_peak_csv())))
    governing = peaks.loc[0]
    for filename, sfo_column, tov_column in (
        ("LGp.csv", "LG_SFO_kV_peak", "LG_TOV_kV_peak"),
        ("LLp.csv", "LL_SFO_kV_peak", "LL_TOV_kV_peak"),
    ):
        template = pd.read_csv(BytesIO(files[filename])).iloc[0].to_dict()
        rows = []
        for rank_s, peak_column in ((0.004, sfo_column), (0.020, tov_column)):
            row = dict(template)
            value = float(governing[peak_column])
            row.update(
                {
                    "Time (s)": rank_s,
                    "Max_A": value,
                    "Max_B": value - 2,
                    "Max_C": value - 4,
                    "Max_all": value,
                    "Case": governing["Case"],
                    "Run": int(governing["Run"]),
                    "Fault_type": governing["Fault_type"],
                    "MM_name_all": governing["MM_ID"],
                    "MM_name_A": governing["MM_ID"],
                    "MM_name_B": governing["MM_ID"],
                    "MM_name_C": governing["MM_ID"],
                }
            )
            rows.append(row)
        files[filename] = pd.DataFrame(rows).to_csv(index=False).encode("utf-8")
    files["RunEnvelopePeaks.csv.gz"] = _run_peak_csv()
    return files


def _project_zip_for_cases(cases: list[str]) -> bytes:
    files = _project_files()
    for filename in ("LGp.csv", "LLp.csv"):
        source = pd.read_csv(BytesIO(files[filename]))
        files[filename] = pd.concat(
            [source.assign(Case=case) for case in cases], ignore_index=True
        ).to_csv(index=False).encode("utf-8")
    return _project_zip(files)


def _heatmap_tooltip_project_files(
    *, run_resolved: bool, fault_mapping: bool = False
) -> dict[str, bytes]:
    case_peaks = {
        "C1_F01": {"MM_A": 130.0, "MM_B": 175.0, "MM_C": 50.0},
        "C1_F02": {"MM_A": 95.0, "MM_B": 50.0, "MM_C": 50.0},
        "C2_F01": {"MM_A": 50.0, "MM_B": 50.0, "MM_C": 50.0},
        "C3_F01": {"MM_EMPTY": 50.0},
    }
    limit_peaks = {"MM_A": 100.0, "MM_B": 200.0, "MM_C": 300.0, "MM_EMPTY": None}
    mm_blocks = pd.DataFrame(
        [
            {
                "Group": mm_id,
                "Un": 66.0,
                "Um": 72.6,
                "SDPF_LG": peak / np.sqrt(2) if peak is not None else np.nan,
                "SDPF_LL": peak / np.sqrt(2) if peak is not None else np.nan,
                "SIWL_LG": 250.0,
                "SIWL_LL": 250.0,
                "LIWL": 350.0,
            }
            for mm_id, peak in limit_peaks.items()
        ]
    )
    workbook = BytesIO()
    with pd.ExcelWriter(workbook, engine="openpyxl") as writer:
        mm_blocks.to_excel(writer, sheet_name="MM_blocks", index=False)

    envelope_rows = []
    peak_rows = []
    for case, values_by_mm in case_peaks.items():
        for mm_id, peak in values_by_mm.items():
            if run_resolved:
                representative_peak = peak if peak is not None else 50.0
                samples = ((0.004, representative_peak), (0.020, representative_peak))
            else:
                samples = ((0.0, 40.0), (0.02, peak), (0.04, 30.0))
            for index, voltage in samples:
                envelope_rows.append(
                    {
                        "Time (s)": index,
                        "Max_A": voltage,
                        "Max_B": voltage - 2.0,
                        "Max_C": voltage - 4.0,
                        "MM_name_A": mm_id,
                        "MM_name_B": mm_id,
                        "MM_name_C": mm_id,
                        "Max_all": voltage,
                        "Case": case,
                        "Run": 1,
                        "Fault_type": "",
                        "MM_name_all": mm_id,
                    }
                )
            if run_resolved:
                for run in (1, 2, 3):
                    run_peak = peak if run == 1 else 50.0
                    peak_rows.append(
                        {
                            "Case": case,
                            "Run": run,
                            "Fault_type": (
                                "AG"
                                if fault_mapping and case == "C1_F01" and run == 1
                                else ""
                            ),
                            "MM_ID": mm_id,
                            "LG_SFO_kV_peak": run_peak,
                            "LG_TOV_kV_peak": run_peak,
                            "LL_SFO_kV_peak": run_peak,
                            "LL_TOV_kV_peak": run_peak,
                        }
                    )

    envelope_csv = pd.DataFrame(envelope_rows).to_csv(index=False).encode("utf-8")
    files = {
        "LGp.csv": envelope_csv,
        "LLp.csv": envelope_csv,
        "Input_Data_PSCAD_Python_v11.xlsx": workbook.getvalue(),
    }
    if run_resolved:
        peak_csv = pd.DataFrame(peak_rows).to_csv(index=False).encode("utf-8")
        files["RunEnvelopePeaks.csv.gz"] = gzip.compress(peak_csv)
    return files


def _app_heatmap_tooltips(at: AppTest) -> list[list[str]]:
    figure = json.loads(at.get("plotly_chart")[0].proto.spec)
    heatmap = next(trace for trace in figure["data"] if trace.get("type") == "heatmap")
    return [[cell[0] for cell in row] for row in heatmap["customdata"]]


def _run_app_with_uploads(files: list[tuple[str, bytes, str]], timeout: float = 3) -> AppTest:
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    at = AppTest.from_file(str(app_path)).run(timeout=timeout)
    uploader = at.file_uploader(key="project_files")
    for filename, content, mime_type in files:
        uploader.upload(filename, content, mime_type)
    return at.run(timeout=timeout)


def _export_manifest(files: dict[str, bytes]) -> bytes:
    roles = {
        "lg": "LGp.csv",
        "ll": "LLp.csv",
        "run_peaks": "RunEnvelopePeaks.csv.gz",
    }
    entries = {
        role: {"name": filename, "sha256": sha256(files[filename]).hexdigest()}
        for role, filename in roles.items()
        if filename in files
    }
    return json.dumps({"schema_version": 1, "files": entries}).encode("utf-8")


def test_manifest_verified_run_peaks_are_used_and_verified_status_is_shown():
    files = _project_files()
    files["RunEnvelopePeaks.csv.gz"] = _run_peak_csv()
    files["EnvelopeExportManifest.json"] = _export_manifest(files)
    uploads = [
        (filename, content, "application/json" if filename.endswith(".json") else "application/octet-stream")
        for filename, content in files.items()
    ]

    at = _run_app_with_uploads(uploads, timeout=30)
    at.session_state["primary_tabs"] = "IC Heatmaps"
    at.run(timeout=30)

    assert not at.exception
    assert not at.warning
    assert not at.success
    y_axis = next(item for item in at.get("selectbox") if item.key == "ic_heatmap_y_axis")
    assert "Run" in y_axis.options
    assert "Actual limit: 1/3 · Safety threshold: 2/3" in _app_heatmap_tooltips(at)[0][0]
    at.session_state["primary_tabs"] = "Data & references"
    at.run(timeout=30)
    assert any("Export manifest verified" in item.value for item in at.caption)


def test_standalone_results_zip_prompts_for_pscad_input_and_shows_no_charts():
    files = _matched_peak_project_files()
    files["EnvelopeExportManifest.json"] = _export_manifest(files)
    uploads = [("renamed-results.zip", _results_zip(files), "application/zip")]

    at = _run_app_with_uploads(uploads, timeout=30)

    assert not at.exception
    assert not at.get("plotly_chart")
    assert any(
        "Results ZIP verified. Add the PSCAD input workbook" in item.value
        for item in at.sidebar.warning
    )
    assert not at.sidebar.get("pills")
    assert not any(
        item.key in {"source_lg", "source_ll", "source_mm", "source_run_peaks"}
        for item in at.get("selectbox")
    )


@pytest.mark.parametrize("zip_first", [True, False])
def test_results_zip_plus_loose_input_loads_in_either_upload_order(zip_first: bool):
    files = _matched_peak_project_files()
    files["EnvelopeExportManifest.json"] = _export_manifest(files)
    results_upload = ("renamed-results.zip", _results_zip(files), "application/zip")
    workbook_upload = (
        "Input_Data_PSCAD_Python_v11.xlsx",
        files["Input_Data_PSCAD_Python_v11.xlsx"],
        "application/octet-stream",
    )
    uploads = [results_upload, workbook_upload] if zip_first else [workbook_upload, results_upload]

    at = _run_app_with_uploads(uploads, timeout=30)

    assert not at.exception
    assert not at.sidebar.warning
    assert not at.warning
    assert len(at.get("plotly_chart")) == 2
    at.session_state["primary_tabs"] = "Data & references"
    at.run(timeout=30)
    source_rows = at.get("dataframe")[0].value
    assert source_rows.loc[source_rows["Input"] == "Envelope export manifest", "Status"].iloc[0] == "Verified"
    assert source_rows.loc[source_rows["Input"] == "Run-resolved envelope peaks", "Status"].iloc[0] == "Loaded — manifest verified"


def test_numeric_peak_match_status_is_only_in_validation_and_has_no_success_banner():
    files = _matched_peak_project_files()
    at = _run_app_with_uploads(
        [("matching-project.zip", _project_zip(files), "application/zip")],
        timeout=30,
    )

    assert not at.exception
    assert not at.warning
    assert not at.success
    at.session_state["primary_tabs"] = "Data & references"
    at.run(timeout=30)
    status_lines = [item.value for item in at.caption]
    assert any("Envelope peaks match (4/4 representative points" in line for line in status_lines)
    assert any("Export provenance remains unverified" in line for line in status_lines)
    at.session_state["primary_tabs"] = "IC Heatmaps"
    at.run(timeout=30)
    y_axis = next(item for item in at.get("selectbox") if item.key == "ic_heatmap_y_axis")
    assert "Run" in y_axis.options
    assert not at.warning
    assert not at.success


def test_peak_mismatch_warns_above_tabs_and_falls_back_to_representative_heatmaps():
    files = _matched_peak_project_files()
    stale = pd.read_csv(BytesIO(gzip.decompress(files["RunEnvelopePeaks.csv.gz"])))
    stale.loc[0, "LL_TOV_kV_peak"] = 90.0
    files["RunEnvelopePeaks.csv.gz"] = gzip.compress(stale.to_csv(index=False).encode("utf-8"))
    at = _run_app_with_uploads(
        [("stale-bundle.zip", _project_zip(files), "application/zip")],
        timeout=30,
    )

    assert not at.exception
    assert [item.value for item in at.warning] == [
        "Run peaks don’t match the LG/LL envelopes. Run-level heatmaps are off."
    ]
    assert not at.success
    at.session_state["primary_tabs"] = "IC Heatmaps"
    at.run(timeout=30)

    assert not at.exception
    assert [item.value for item in at.warning] == [
        "Run peaks don’t match the LG/LL envelopes. Run-level heatmaps are off."
    ]
    y_axis = next(item for item in at.get("selectbox") if item.key == "ic_heatmap_y_axis")
    assert "Run" not in y_axis.options
    assert len(at.get("plotly_chart")) == 1
    assert any(item.label == "Changeover (ms)" for item in at.number_input)
    at.session_state["primary_tabs"] = "Data & references"
    at.run(timeout=30)
    assert [item.value for item in at.warning] == [
        "Run peaks don’t match the LG/LL envelopes. Run-level heatmaps are off."
    ]
    assert any("1 of 4 representative points differ" in item.value for item in at.caption)


def test_invalid_manifest_warning_is_global_and_representative_mode_remains_available():
    files = _matched_peak_project_files()
    files["EnvelopeExportManifest.json"] = _export_manifest(files)
    ll = pd.read_csv(BytesIO(files["LLp.csv"]))
    ll.loc[0, "Max_all"] += 1.0
    ll.loc[0, "Max_A"] = ll.loc[0, "Max_all"]
    files["LLp.csv"] = ll.to_csv(index=False).encode("utf-8")
    at = _run_app_with_uploads(
        [("mixed-bundle.zip", _project_zip(files), "application/zip")],
        timeout=30,
    )

    assert not at.exception
    assert len(at.warning) == 1
    assert "export manifest is invalid or ambiguous" in at.warning[0].value.lower()
    at.session_state["primary_tabs"] = "IC Heatmaps"
    at.run(timeout=30)
    assert not at.exception
    assert len(at.warning) == 1
    axis = next(item for item in at.get("selectbox") if item.key == "ic_heatmap_y_axis")
    assert "Run" not in axis.options
    assert any(item.label == "Changeover (ms)" for item in at.number_input)


def test_unusable_supplied_run_peaks_warns_on_initial_and_other_tabs():
    files = _project_files()
    files["RunEnvelopePeaks.csv.gz"] = gzip.compress(b"Case,Run\nCase 1,1\n")
    at = _run_app_with_uploads(
        [("unusable-peaks.zip", _project_zip(files), "application/zip")],
        timeout=30,
    )

    assert not at.exception
    assert len(at.warning) == 1
    warning = at.warning[0].value
    assert "Run peaks are unusable" in warning
    assert "Missing required columns" in warning
    assert "Run-level heatmaps are off" in warning
    assert not at.success

    at.session_state["primary_tabs"] = "IC Heatmaps"
    at.run(timeout=30)
    assert not at.exception
    assert [item.value for item in at.warning] == [warning]
    y_axis = next(item for item in at.get("selectbox") if item.key == "ic_heatmap_y_axis")
    assert "Run" not in y_axis.options
    assert any(item.label == "Changeover (ms)" for item in at.number_input)
    assert not at.success

    at.session_state["primary_tabs"] = "Data & references"
    at.run(timeout=30)
    assert not at.exception
    assert [item.value for item in at.warning] == [warning]
    assert any("Run peaks are unusable: Missing required columns" in item.value for item in at.caption)
    assert not at.success


def test_duplicate_source_candidates_are_distinguishable_and_can_select_manifest_match():
    files = _project_files()
    files["RunEnvelopePeaks.csv.gz"] = _run_peak_csv()
    files["EnvelopeExportManifest.json"] = _export_manifest(files)
    alternate_lg = pd.read_csv(BytesIO(files["LGp.csv"]))
    alternate_lg = alternate_lg.assign(Max_A=121.0, Max_B=120.0, Max_C=119.0, Max_all=121.0)
    archive_bytes = BytesIO()
    with ZipFile(archive_bytes, "w", ZIP_DEFLATED) as project:
        project.writestr("Project/LGp.csv", files["LGp.csv"])
        with pytest.warns(UserWarning, match="Duplicate name"):
            project.writestr("Project/LGp.csv", alternate_lg.to_csv(index=False).encode("utf-8"))
        for filename, content in files.items():
            if filename != "LGp.csv":
                project.writestr(f"Project/{filename}", content)

    at = _run_app_with_uploads(
        [("duplicate-source.zip", archive_bytes.getvalue(), "application/zip")],
        timeout=30,
    )
    source_selector = next(item for item in at.get("selectbox") if item.key == "source_lg")
    matching_choice = next(option for option in source_selector.options if "candidate 1" in option)
    source_selector.select(matching_choice).run(timeout=30)
    at.session_state["primary_tabs"] = "IC Heatmaps"
    at.run(timeout=30)

    assert not at.exception
    assert not at.warning
    assert not at.success
    assert "Actual limit: 1/3 · Safety threshold: 2/3" in _app_heatmap_tooltips(at)[0][0]
    at.session_state["primary_tabs"] = "Data & references"
    at.run(timeout=30)
    assert any("Export manifest verified" in item.value for item in at.caption)


def _sa_selection_key(at: AppTest) -> str:
    return next(
        key for key in at.session_state
        if key.startswith("sa_limits_") and not key.endswith(("_options", "_all", "_clear", "_chips"))
    )


def _descendants(element):
    for child in getattr(element, "children", {}).values():
        yield child
        yield from _descendants(child)


def _assert_dashboard_controls(at: AppTest) -> None:
    assert not at.exception
    assert [tab.label for tab in at.tabs] == ["Summary", "All envelopes", "IC Heatmaps", "Data & references"]
    assert not {"Cases", "MM points"} & {tab.label for tab in at.tabs}
    segmented = {item.label: item for item in at.get("segmented_control")}
    assert set(segmented) == {"IC reference"}
    assert len(at.get("pills")) == 1
    voltage_pills = next(item for item in at.sidebar.get("pills") if item.label == "Voltage level")
    assert voltage_pills._is_single_select
    assert voltage_pills.proto.wrap is True
    assert not at.main.get("pills")
    assert [item.label for item in at.sidebar.get("pills")] == ["Voltage level"]
    assert at.session_state["selected_cases"] == ["Case 1"]
    assert at.session_state["selected_mms"] == ["MM_A"]
    assert at.session_state["selected_cases_options"] == ["Case 1"]
    assert at.session_state["selected_mms_options"] == ["MM_A"]
    assert [(item.label, item.value) for item in at.get("toggle")] == [("IC limits", True)]
    buttons = at.get("button")
    assert "All" in {item.label for item in buttons}
    button_keys = {item.key for item in buttons}
    assert {"selected_cases_all", "selected_cases_clear", "selected_mms_all", "selected_mms_clear"} <= button_keys
    assert not {"reload_project", "clear_project"} & {item.key for item in buttons}
    assert not at.get("checkbox")
    assert not at.get("text_input")
    assert {item.label for item in at.get("download_button")} == {
        "Download selected results (.xlsx)",
        "Download report charts (.zip)",
    }
    markdown = " ".join(item.value for item in at.markdown)
    assert "Cases (1/1)" in markdown
    assert "MM points (1/1)" in markdown


def _trace_x_values(figure: dict, trace_name: str) -> list[float]:
    values = next(trace["x"] for trace in figure["data"] if trace["name"] == trace_name)
    if isinstance(values, dict):
        return np.frombuffer(base64.b64decode(values["bdata"]), dtype=values["dtype"]).tolist()
    return list(values)


def test_empty_app_starts_with_upload_prompt_and_dashboard_tabs():
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    assert (app_path.parent / "assets" / "mpe_app_icon.png").is_file()
    at = AppTest.from_file(str(app_path)).run()

    assert not at.exception
    assert at.file_uploader(key="project_files").label == "Project files"
    assert not {"reload_project", "clear_project"} & {item.key for item in at.get("button")}
    assert len(at.get("image")) == 1
    assert not at.sidebar.get("pills")
    assert not at.sidebar.get("segmented_control")
    assert not at.sidebar.get("toggle")
    assert [tab.label for tab in at.tabs] == ["Summary", "All envelopes", "IC Heatmaps", "Data & references"]
    assert any("Upload project inputs in the sidebar" in item.value for item in at.info)
    assert not at.warning


def test_ic_heatmaps_tab_reuses_case_mm_controls_and_hides_unrelated_sidebar_settings(monkeypatch):
    import plotly.graph_objects as go

    image_calls = []
    monkeypatch.setattr(go.Figure, "to_image", lambda self, **kwargs: image_calls.append("render") or b"png")
    at = _run_app_with_uploads([("project.zip", _project_zip(), "application/zip")])
    at.session_state["primary_tabs"] = "IC Heatmaps"
    at.run(timeout=30)

    assert not at.exception
    assert [tab.label for tab in at.tabs] == [
        "Summary",
        "All envelopes",
        "IC Heatmaps",
        "Data & references",
    ]
    assert at.session_state["selected_cases"] == ["Case 1"]
    assert at.session_state["selected_mms"] == ["MM_A"]
    assert at.session_state["ic_heatmap_measurement"] == "LL"
    assert not at.warning
    assert not at.success
    selectors = next(item for item in at.get("expander") if item.label == "Cases and MM points")
    assert not selectors.proto.expanded
    assert any("Selected: 1/1 cases" in item.value and "1/1 MM points" in item.value for item in at.caption)
    assert {item.label for item in at.get("segmented_control")} == {"Withstand", "Measurement"}
    assert not at.sidebar.get("toggle")
    assert [item.label for item in at.sidebar.get("pills")] == ["Voltage level"]
    assert not at.get("select_slider")
    assert len(at.get("plotly_chart")) == 1
    heatmap = json.loads(at.get("plotly_chart")[0].proto.spec)
    assert any(trace.get("type") == "heatmap" for trace in heatmap["data"])
    assert heatmap["layout"]["yaxis"]["autorange"] is False
    assert heatmap["layout"]["yaxis"]["range"] == [0.5, -0.5]
    assert any(
        shape.get("name") == "governing-cell"
        and shape.get("line", {}).get("color") == HEATMAP_COLOR_GOVERNING
        and shape.get("line", {}).get("width") == HEATMAP_OUTLINE_WIDTH
        and shape.get("line", {}).get("dash") == "solid"
        for shape in heatmap["layout"].get("shapes", [])
    )
    assert any(
        shape.get("name") == "largest-limit-excess-cell"
        and shape.get("line", {}).get("color") == HEATMAP_COLOR_LARGEST_EXCESS
        and shape.get("line", {}).get("width") == HEATMAP_OUTLINE_WIDTH
        and shape.get("line", {}).get("dash") == "dash"
        for shape in heatmap["layout"].get("shapes", [])
    )
    legend = " ".join(item.value for item in at.markdown)
    assert 'aria-label="IC heatmap legend"' in legend
    assert all(label in legend for label in ("No exceedance", "Safety-only incidence", "Actual withstand incidence", "No eligible data", "Highest incidence", "Largest limit excess"))
    assert legend.count(">0%</span>") == 2
    assert legend.count(">100%</span>") == 2
    assert "linear-gradient(90deg,#FCE8A8 0%,#E3A622 100%)" in legend
    assert "linear-gradient(90deg,#F2B8B5 0%,#C62828 100%)" in legend
    assert f"border:{HEATMAP_OUTLINE_WIDTH}px solid {HEATMAP_COLOR_GOVERNING}" in legend
    assert f"border:{HEATMAP_OUTLINE_WIDTH}px dashed {HEATMAP_COLOR_LARGEST_EXCESS}" in legend
    assert "Percentages:" not in legend
    assert not any("Assessment:" in item.value or "Displayed split panels:" in item.value for item in at.caption)
    elements = list(_descendants(at.main))
    heatmap_index = next(index for index, item in enumerate(elements) if item is at.get("plotly_chart")[0])
    results_index = next(
        index for index, item in enumerate(elements) if getattr(item, "label", None) == "Download results (.xlsx)"
    )
    assert heatmap_index < results_index
    assert {item.label for item in at.get("download_button")} == {
        "Download results (.xlsx)",
        "Download charts (.zip)",
    }
    assert image_calls == []
    measurement = next(item for item in at.get("segmented_control") if item.label == "Measurement")
    measurement.set_value("LG").run(timeout=30)
    assert not at.exception
    assert at.session_state["ic_heatmap_measurement"] == "LG"


def test_ic_screening_cache_reuses_full_measurement_source_and_keys_settings(monkeypatch):
    import app

    app.cached_ic_screening.clear()
    calls = []
    original = app.screen_ic_envelopes

    def counted(*args, **kwargs):
        calls.append((args[2], args[3], args[4], args[5]))
        return original(*args, **kwargs)

    monkeypatch.setattr(app, "screen_ic_envelopes", counted)
    source = pd.DataFrame(
        {
            "Case": ["C1"] * 2,
            "MM_name_all": ["MM_A"] * 2,
            "Time (s)": [0.02, 0.03],
            "Max_all": [120.0, 130.0],
            "Run": [1, 2],
            "Fault_type": ["AG", "AB"],
        }
    )
    mm_blocks = pd.DataFrame(
        [{"Group": "MM_A", "Un": 66, "SDPF_LG": 70, "SDPF_LL": 70, "SIWL_LG": 100, "SIWL_LL": 100}]
    )

    first = app.cached_ic_screening(source, mm_blocks, "source-a", "LG", "SDPF", 20, 1.15)
    repeated = app.cached_ic_screening(source, mm_blocks, "source-a", "LG", "SDPF", 20, 1.15)
    assert calls == [("LG", "SDPF", 20, 1.15)]
    assert first.eligible.equals(repeated.eligible)
    app.cached_ic_screening(source, mm_blocks, "source-a", "LL", "SDPF", 20, 1.15)
    app.cached_ic_screening(source, mm_blocks, "source-a", "LL", "SDPF", 19, 1.15)
    app.cached_ic_screening(source, mm_blocks, "source-b", "LL", "SDPF", 19, 1.15)
    app.cached_ic_screening(source, mm_blocks, "source-b", "LL", "SDPF", 19, 1.2)
    assert len(calls) == 5


def test_heatmap_split_values_default_to_all_and_filter_only_displayed_panels():
    at = _run_app_with_uploads(
        [("project.zip", _project_zip_for_cases(["C1_S1_V1", "C2_S2_V2"]), "application/zip")]
    )
    at.session_state["primary_tabs"] = "IC Heatmaps"
    at.run(timeout=30)
    at.session_state["ic_heatmap_split_by"] = "S"
    at.run(timeout=30)

    assert not at.exception
    assert at.session_state["ic_heatmap_split_values_S"] == ["S1", "S2"]
    assert len(at.get("plotly_chart")) == 2
    assert {item.key for item in at.get("button")} >= {
        "ic_heatmap_split_values_S_all",
        "ic_heatmap_split_values_S_clear",
    }

    at.button(key="ic_heatmap_split_values_S_clear").click().run(timeout=30)
    assert at.session_state["ic_heatmap_split_values_S"] == []
    assert not at.get("plotly_chart")
    at.button(key="ic_heatmap_split_values_S_all").click().run(timeout=30)
    assert at.session_state["ic_heatmap_split_values_S"] == ["S1", "S2"]
    assert len(at.get("plotly_chart")) == 2

    at.session_state["ic_heatmap_split_values_S"] = ["S1"]
    at.run(timeout=30)

    assert not at.exception
    assert at.session_state["ic_heatmap_split_values_S"] == ["S1"]
    assert len(at.get("plotly_chart")) == 1


def test_tab_roundtrip_preserves_shared_and_heatmap_selections():
    files = _project_files_for_mms([("MM_A", 66.0), ("MM_B", 230.0)])
    for filename in ("LGp.csv", "LLp.csv"):
        source = pd.read_csv(BytesIO(files[filename]))
        files[filename] = pd.concat(
            [source.assign(Case=case) for case in ("C1_S1_V1", "C2_S2_V2")],
            ignore_index=True,
        ).to_csv(index=False).encode("utf-8")
    at = _run_app_with_uploads([("project.zip", _project_zip(files), "application/zip")], timeout=30)

    at.session_state["voltage_level"] = 230.0
    at.session_state["selected_cases"] = ["C2_S2_V2"]
    at.session_state["selected_mms"] = ["MM_B"]
    at.session_state["primary_tabs"] = "All envelopes"
    at.run(timeout=30)
    at.session_state["detail_channel"] = "Max_B"
    at.session_state["detail_index_grid"] = (0.02, 0.04)
    at.run(timeout=30)

    heatmap_state = {
        "ic_heatmap_y_axis": "MM element",
        "ic_heatmap_x_axis": "Case",
        "ic_heatmap_group_x": "None",
        "ic_heatmap_split_by": "S",
        "ic_heatmap_split_values_S": ["S2"],
        "ic_heatmap_measurement": "LG",
        "ic_heatmap_withstand": "SIWL",
        "ic_heatmap_changeover_ms": 25.0,
    }
    for key, value in heatmap_state.items():
        at.session_state[key] = value
    at.session_state["primary_tabs"] = "IC Heatmaps"
    at.run(timeout=30)

    shared_state = {
        "voltage_level": 230.0,
        "selected_cases": ["C2_S2_V2"],
        "selected_mms": ["MM_B"],
    }
    for tab in ("Summary", "Data & references", "IC Heatmaps"):
        at.session_state["primary_tabs"] = tab
        at.run(timeout=30)
        assert not at.exception
        for key, value in shared_state.items():
            assert at.session_state[key] == value
        for key, value in heatmap_state.items():
            assert at.session_state[key] == value

    at.session_state["primary_tabs"] = "All envelopes"
    at.run(timeout=30)
    assert not at.exception
    assert at.session_state["detail_channel"] == "Max_B"
    assert at.session_state["detail_index_grid"] == (0.02, 0.04)
    for key, value in shared_state.items():
        assert at.session_state[key] == value


def test_sa_template_is_not_built_during_data_reference_render(monkeypatch):
    import sa_data

    calls = []
    monkeypatch.setattr(sa_data, "create_blank_template", lambda: calls.append("built") or b"workbook")
    at = _run_app_with_uploads([("project.zip", _project_zip(), "application/zip")])
    at.session_state["primary_tabs"] = "Data & references"
    at.run()

    assert not at.exception
    assert calls == []
    assert any(item.key == "sa_template_download" for item in at.get("download_button"))


def test_data_references_does_not_mount_the_chart_width_sensor():
    at = _run_app_with_uploads([("project.zip", _project_zip(), "application/zip")])
    assert any(getattr(item, "key", None) == "voltage_envelopes_plot_width" for item in at.main.children.values())

    at.session_state["primary_tabs"] = "Data & references"
    at.run()

    assert not at.exception
    assert not any(getattr(item, "key", None) == "voltage_envelopes_plot_width" for item in at.main.children.values())


def test_source_derived_view_data_cache_reuses_and_invalidates_by_signature(monkeypatch):
    import app

    app.cached_selection_catalogs.clear()
    app.cached_reference_display_data.clear()
    catalog_calls = {"cases": 0, "mms": 0}
    ic_calls = []
    original_cases = app.available_cases
    original_mms = app.available_mms
    original_ic_values = app.ic_values

    def count_cases(lg, ll):
        catalog_calls["cases"] += 1
        return original_cases(lg, ll)

    def count_mms(lg, ll):
        catalog_calls["mms"] += 1
        return original_mms(lg, ll)

    def count_ic_values(row, measurement):
        ic_calls.append(measurement)
        return original_ic_values(row, measurement)

    monkeypatch.setattr(app, "available_cases", count_cases)
    monkeypatch.setattr(app, "available_mms", count_mms)
    monkeypatch.setattr(app, "ic_values", count_ic_values)

    lg_a = pd.DataFrame({"Case": ["Case A"], "MM_name_all": ["MM_A"]})
    ll_a = pd.DataFrame({"Case": ["Case A"], "MM_name_all": ["MM_A"]})
    assert app.cached_selection_catalogs(lg_a, ll_a, "source-a") == (["Case A"], ["MM_A"])
    assert app.cached_selection_catalogs(lg_a, ll_a, "source-a") == (["Case A"], ["MM_A"])
    assert catalog_calls == {"cases": 1, "mms": 1}
    lg_b = pd.DataFrame({"Case": ["Case B"], "MM_name_all": ["MM_B"]})
    ll_b = pd.DataFrame({"Case": ["Case B"], "MM_name_all": ["MM_B"]})
    assert app.cached_selection_catalogs(lg_b, ll_b, "source-b") == (["Case B"], ["MM_B"])
    assert catalog_calls == {"cases": 2, "mms": 2}

    mm_columns = {
        "Un": 66.0,
        "SDPF_LG": 70.0,
        "SDPF_LL": 70.0,
        "SIWL_LG": 100.0,
        "SIWL_LL": 100.0,
        "LIWL": 350.0,
    }
    project_a = app.ProjectData(mm_blocks=pd.DataFrame([{**mm_columns, "Group": "MM_A"}]))
    project_b = app.ProjectData(mm_blocks=pd.DataFrame([{**mm_columns, "Group": "MM_B"}]))
    first = app.cached_reference_display_data(project_a, "source-a")
    repeated = app.cached_reference_display_data(project_a, "source-a")
    updated = app.cached_reference_display_data(project_b, "source-b")

    assert first[1].equals(repeated[1])
    assert ic_calls == ["LG", "LL", "LG", "LL"]
    assert set(updated[1]["MM_ID"]) == {"MM_B"}
    app.cached_selection_catalogs.clear()
    app.cached_reference_display_data.clear()


def test_partial_upload_keeps_dashboard_controls_hidden_until_required_inputs_are_loaded():
    lg_csv = pd.DataFrame(
        {"Time (s)": [0.0], "Max_all": [100.0], "Case": ["Case 1"], "MM_name_all": ["MM_A"]}
    ).to_csv(index=False).encode("utf-8")
    at = _run_app_with_uploads([("LGp.csv", lg_csv, "text/csv")])

    assert not at.exception
    assert not at.sidebar.get("pills")
    assert not at.sidebar.get("segmented_control")
    assert not at.sidebar.get("toggle")
    assert any("Upload or select LGp.csv, LLp.csv and the PSCAD input workbook." in item.value for item in at.warning)


def test_plot_width_component_uses_the_declared_state_setter():
    app_source = (Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")

    assert "const { data, parentElement, setStateValue } = component" in app_source
    assert 'setStateValue("width", width)' in app_source


def test_selection_chip_component_uses_the_declared_trigger_setter():
    app_source = (Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")

    assert "const { data, parentElement, setTriggerValue } = component" in app_source
    assert 'setTriggerValue("clicked", {' in app_source


def test_measured_plot_width_reaches_the_summary_figures():
    at = _run_app_with_uploads([("project.zip", _project_zip(), "application/zip")])
    at.session_state["voltage_envelopes_plot_width"] = {"width": 1212}
    at.run()

    assert not at.exception
    figures = [json.loads(chart.proto.spec) for chart in at.get("plotly_chart")]
    assert len(figures) == 2
    for chart, figure in zip(at.get("plotly_chart"), figures):
        assert figure["layout"]["width"] == 1212
        assert figure["layout"]["legend"]["entrywidthmode"] == "pixels"
        maximum = next(trace for trace in figure["data"] if trace["name"] == "Maximum envelope")
        assert maximum["showlegend"] is True
        assert maximum["legend"] == "legend"
        assert figure["layout"]["legend"]["y"] == -48 / 460
        assert json.loads(chart.proto.config)["modeBarButtonsToRemove"] == ["toImage"]


def test_05_project_zip_renders_current_summary_and_all_views():
    test_data = Path(__file__).resolve().parents[2] / "05_Test_data"
    files = {
        path.name: path.read_bytes()
        for path in test_data.iterdir()
        if path.is_file() and path.suffix.casefold() in {".csv", ".xlsx"}
    }
    at = _run_app_with_uploads([("project.zip", _project_zip(files), "application/zip")], timeout=30)

    assert not at.exception
    assert len(at.get("plotly_chart")) == 2
    assert at.session_state["voltage_level"] == 33.0
    assert not any(item.label == "SA limits" for item in at.get("toggle"))
    assert not any(item.label == "SA on LGp + IC on LLp" for item in at.get("toggle"))
    assert not any(item.label == "SA limits to apply" for item in at.sidebar.get("pills"))
    assert not any("could not be used" in item.value for item in at.sidebar.get("caption"))
    summary_figures = [json.loads(item.proto.spec) for item in at.get("plotly_chart")]
    assert not any(trace.get("name", "").endswith(" SA") for figure in summary_figures for trace in figure["data"])
    voltage_pills = next(item for item in at.sidebar.get("pills") if item.label == "Voltage level")
    assert voltage_pills.options == ["33 kV", "66 kV", "230 kV", "380 kV"]
    assert voltage_pills.proto.wrap is True
    assert not any("Resolve the blocking LG/LL" in item.value for item in at.info)

    at.session_state["voltage_level"] = 66.0
    at.session_state["primary_tabs"] = "All envelopes"
    at.run(timeout=30)

    assert not at.exception
    assert len(at.get("plotly_chart")) == 2
    assert any(item.label == "SA limits" for item in at.get("toggle"))
    assert any(table.key and table.key.startswith("limit_exceedances_") for table in at.get("dataframe"))
    detailed_figures = [json.loads(item.proto.spec) for item in at.get("plotly_chart")]
    assert any(trace.get("name") == "66 WTT SA" for trace in detailed_figures[0]["data"])
    assert not any(trace.get("name") == "66 WTT SA" for trace in detailed_figures[1]["data"])

    at.toggle(key="show_paired_limits").set_value(True).run(timeout=30)
    assert at.session_state["show_paired_limits"] is True
    assert at.session_state["show_ic_limits"] is False
    assert at.session_state["show_sa_limits"] is False
    at.session_state["voltage_level"] = 33.0
    at.run(timeout=30)
    assert not any(item.label == "SA on LGp + IC on LLp" for item in at.get("toggle"))
    assert at.session_state["show_paired_limits"] is False
    assert at.session_state["show_ic_limits"] is True
    fallback_figures = [json.loads(item.proto.spec) for item in at.get("plotly_chart")]
    assert all(any(trace["name"].startswith("IC ") for trace in figure["data"]) for figure in fallback_figures)

    at.session_state["primary_tabs"] = "IC Heatmaps"
    at.run(timeout=30)
    assert not at.exception
    assert len(at.get("plotly_chart")) == 1
    assert not at.sidebar.get("toggle")
    assert {item.label for item in at.get("selectbox")} == {"Y-axis", "X-axis", "Group X by", "Split by"}
    assert not any("RunEnvelopes" in item.value for item in at.info)


def test_fault_type_is_not_offered_as_a_heatmap_axis_and_legacy_state_resets():
    at = _run_app_with_uploads(
        [("project.zip", _project_zip_for_cases(["C1_F01", "C3_F03", "C4_F02"]), "application/zip")],
        timeout=30,
    )
    at.session_state["primary_tabs"] = "IC Heatmaps"
    at.session_state["ic_heatmap_y_axis"] = "Recorded fault type"
    at.run(timeout=30)

    assert not at.exception
    y_options = next(item for item in at.get("selectbox") if item.key == "ic_heatmap_y_axis").options
    assert "Recorded fault type" not in y_options
    assert at.session_state["ic_heatmap_y_axis"] == "None"
    assert len(at.get("plotly_chart")) == 1

    at.session_state["ic_heatmap_y_axis"] = "C"
    at.session_state["ic_heatmap_x_axis"] = "F"
    at.run(timeout=30)
    assert not at.exception
    heatmap = json.loads(at.get("plotly_chart")[0].proto.spec)
    assert any(trace.get("mode") == "text" for trace in heatmap["data"])
    legend = " ".join(item.value for item in at.markdown)
    assert "Percentages: actual withstand (top)" in legend
    assert "denominator: eligible Case × MM envelopes" in legend


def test_run_peak_upload_enables_run_and_fault_axes_and_uses_fixed_rank_point():
    files = _project_files()
    files["RunEnvelopePeaks.csv.gz"] = _run_peak_csv()
    files["EnvelopeExportManifest.json"] = _export_manifest(files)
    at = _run_app_with_uploads([("project.zip", _project_zip(files), "application/zip")])
    at.session_state["primary_tabs"] = "IC Heatmaps"
    at.run(timeout=30)

    assert not at.exception
    assert not any(item.label == "Changeover (ms)" for item in at.number_input)
    assert any("Fixed ranked point: 0.020 s (TOV)" in item.value for item in at.caption)
    y_axis = next(item for item in at.get("selectbox") if item.key == "ic_heatmap_y_axis")
    assert {"Run", "Fault type", "MM element", "None"}.issubset(set(y_axis.options))

    for axis in ("MM element", "Run", "Fault type"):
        at.session_state["ic_heatmap_y_axis"] = axis
        at.run(timeout=30)
        assert not at.exception
        assert at.session_state["ic_heatmap_y_axis"] == axis
        figure = json.loads(at.get("plotly_chart")[0].proto.spec)
        heatmap = next(trace for trace in figure["data"] if trace.get("type") == "heatmap")
        assert figure["layout"]["yaxis"]["autorange"] is False
        assert figure["layout"]["yaxis"]["range"] == [len(heatmap["y"]) - 0.5, -0.5]
        if axis == "Fault type":
            assert any(trace.get("mode") == "text" for trace in figure["data"])
    legend = " ".join(item.value for item in at.markdown)
    assert "denominator: eligible run/MM observations" in legend
    assert "eligible Case × MM envelopes" not in legend


def test_run_peak_fault_axis_is_hidden_without_fault_mapping():
    files = _project_files()
    files["RunEnvelopePeaks.csv.gz"] = _run_peak_csv(fault_mapping=False)
    files["EnvelopeExportManifest.json"] = _export_manifest(files)
    at = _run_app_with_uploads([("project.zip", _project_zip(files), "application/zip")])
    at.session_state["primary_tabs"] = "IC Heatmaps"
    at.run(timeout=30)

    assert not at.exception
    y_axis = next(item for item in at.get("selectbox") if item.key == "ic_heatmap_y_axis")
    assert "Run" in y_axis.options
    assert "Fault type" not in y_axis.options
    assert any("no fault mapping" in item.value for item in at.caption)


def test_ic_heatmap_hover_counts_and_governing_observation_in_both_source_modes():
    for run_resolved, fault_mapping in ((False, False), (True, False), (True, True)):
        files = _heatmap_tooltip_project_files(
            run_resolved=run_resolved,
            fault_mapping=fault_mapping,
        )
        at = _run_app_with_uploads(
            [("hover-fixture.zip", _project_zip(files), "application/zip")],
            timeout=30,
        )
        at.session_state["primary_tabs"] = "IC Heatmaps"
        at.run(timeout=30)
        at.session_state["ic_heatmap_measurement"] = "LG"
        at.session_state["ic_heatmap_y_axis"] = "MM element" if run_resolved else "C"
        at.session_state["ic_heatmap_x_axis"] = "F"
        at.run(timeout=30)

        assert not at.exception
        assert len(at.get("plotly_chart")) == 1
        tooltips = _app_heatmap_tooltips(at)
        actual = tooltips[0][0]
        safety_only = tooltips[0][1]
        zero = tooltips[1][0] if not run_resolved else tooltips[2][0]
        no_data = tooltips[2][0] if not run_resolved else tooltips[3][0]

        expected_actual_count = "1/6 · Safety threshold: 1/6" if run_resolved else "1/3 · Safety threshold: 2/3"
        assert f"Actual limit: {expected_actual_count}" in actual
        expected_worst = (
            "Worst: Case C1_F01 · MM_A · Fault: AG (Run 1)"
            if fault_mapping
            else "Worst: Case C1_F01 · MM_A · Run 1"
        )
        assert expected_worst in actual
        assert "130 kV peak · 30 kV above the SDPF limit (100 kV peak)" in actual
        assert "175 kV peak" not in actual
        assert "Column:" not in actual and "Row:" not in actual
        assert "Case token F: F01" in actual
        if not fault_mapping:
            assert "Fault:" not in actual
        else:
            assert actual.count("Fault: AG (Run 1)") == 1
        if run_resolved:
            assert "MM element: MM_A" not in actual
            assert actual.count("MM_A") == 1
        else:
            assert "Case token C: C1" in actual

        assert "Actual limit: 0/3 · Safety threshold: 1/3" in safety_only
        assert "Worst: Case C1_F02 · MM_A · Run 1" in safety_only
        assert "95 kV peak · 8 kV above the SDPF safety threshold (87 kV peak)" in safety_only
        assert "Column:" not in safety_only and "Row:" not in safety_only
        assert "Fault:" not in safety_only

        zero_denominator = 6 if run_resolved else 3
        assert "Case token F: F01" in zero
        assert f"Actual limit: 0/{zero_denominator} · Safety threshold: 0/{zero_denominator}" in zero
        assert "Worst:" not in zero
        assert "Case token F: F01" in no_data and "No eligible data" in no_data
        assert "Actual limit:" not in no_data and "Safety threshold:" not in no_data


def test_case_name_tokens_can_move_to_y_and_pool_correct_counts_in_both_modes():
    for run_resolved in (False, True):
        files = _heatmap_tooltip_project_files(run_resolved=run_resolved)
        at = _run_app_with_uploads(
            [("case-token-fixture.zip", _project_zip(files), "application/zip")],
            timeout=30,
        )
        at.session_state["primary_tabs"] = "IC Heatmaps"
        at.run(timeout=30)
        y_axis = next(item for item in at.get("selectbox") if item.key == "ic_heatmap_y_axis")
        assert {"C", "F"}.issubset(set(y_axis.options))
        if run_resolved:
            assert "Run" in y_axis.options
            assert "Fault type" not in y_axis.options

        # Moving C from X to Y keeps the one-token-per-control rule: Y wins,
        # and the now-conflicting X selection returns to Case.
        at.session_state["ic_heatmap_x_axis"] = "C"
        at.run(timeout=30)
        assert at.session_state["ic_heatmap_x_axis"] == "C"
        at.session_state["ic_heatmap_y_axis"] = "C"
        at.run(timeout=30)
        assert at.session_state["ic_heatmap_y_axis"] == "C"
        assert at.session_state["ic_heatmap_x_axis"] == "Case"

        at.session_state["ic_heatmap_x_axis"] = "F"
        at.run(timeout=30)
        assert not at.exception
        figure = json.loads(at.get("plotly_chart")[0].proto.spec)
        heatmap = next(trace for trace in figure["data"] if trace.get("type") == "heatmap")
        assert figure["layout"]["yaxis"]["ticktext"] == ["C1", "C2", "C3"]
        assert figure["layout"]["xaxis"]["ticktext"] == ["F01", "F02"]
        cell_tooltip = _app_heatmap_tooltips(at)[0][0]
        denominator = 9 if run_resolved else 3
        assert f"Actual limit: 1/{denominator} · Safety threshold: 2/{denominator}" in cell_tooltip
        assert "Case token C: C1" in cell_tooltip
        assert "Case token F: F01" in cell_tooltip
        assert f"denominator: {'eligible run/MM observations' if run_resolved else 'eligible Case × MM envelopes'}" in " ".join(
            item.value for item in at.markdown
        )


def test_missing_run_peak_case_mm_pair_is_not_counted_as_a_run_observation():
    files = _project_files()
    peaks = pd.read_csv(BytesIO(gzip.decompress(_run_peak_csv())))
    peaks["Case"] = "Other case"
    files["RunEnvelopePeaks.csv.gz"] = gzip.compress(peaks.to_csv(index=False).encode("utf-8"))
    files["EnvelopeExportManifest.json"] = _export_manifest(files)
    at = _run_app_with_uploads([("project.zip", _project_zip(files), "application/zip")])
    at.session_state["primary_tabs"] = "IC Heatmaps"
    at.run(timeout=30)

    assert not at.exception
    assert any(
        "0 run/MM observations were excluded; 1 selected Case × MM pairs have no records"
        in item.value
        for item in at.caption
    )


def test_mm_case_heatmap_shows_group_headers_without_percentages():
    at = _run_app_with_uploads(
        [("project.zip", _project_zip_for_cases(["C1_F01", "C3_F03", "C4_F02"]), "application/zip")],
        timeout=30,
    )
    at.session_state["primary_tabs"] = "IC Heatmaps"
    at.session_state["ic_heatmap_y_axis"] = "MM element"
    at.session_state["ic_heatmap_x_axis"] = "Case"
    at.session_state["ic_heatmap_group_x"] = "C"
    at.run(timeout=30)
    assert not at.exception
    heatmap = json.loads(at.get("plotly_chart")[0].proto.spec)
    plotted_heatmap = next(trace for trace in heatmap["data"] if trace.get("type") == "heatmap")
    assert heatmap["layout"]["yaxis"]["autorange"] is False
    assert heatmap["layout"]["yaxis"]["range"] == [len(plotted_heatmap["y"]) - 0.5, -0.5]
    assert [item["text"] for item in heatmap["layout"]["annotations"]] == ["C1", "C3", "C4"]
    assert not any(trace.get("mode") == "text" for trace in heatmap["data"])


def test_sidebar_controls_and_all_envelopes_exceedance_table_with_zip_upload():
    at = _run_app_with_uploads([("project.zip", _project_zip(), "application/zip")])

    _assert_dashboard_controls(at)

    at.session_state["primary_tabs"] = "All envelopes"
    at.run()
    assert not at.exception
    envelope_controls = next(item for item in at.get("expander") if item.label == "Envelope controls")
    assert len(envelope_controls.children) == 2
    assert not any("Advanced chart axis" in item.label for item in at.get("expander"))
    assert not at.get("checkbox") and not at.get("number_input")
    channel_pills = next(item for item in at.sidebar.get("pills") if item.label == "Envelope channel")
    assert channel_pills.options == ["Max_all", "Max_A", "Max_B", "Max_C"]
    assert channel_pills._is_single_select and channel_pills.proto.wrap is True
    assert channel_pills.value == "Max_all"
    assert {item.label for item in at.sidebar.get("segmented_control")} == {"IC reference"}
    tables = at.get("dataframe")
    sfo_table = next(table for table in tables if table.key and "limit_exceedances_sfo_" in table.key)
    tov_table = next(table for table in tables if table.key and "limit_exceedances_tov_" in table.key)
    for table in (sfo_table, tov_table):
        assert list(table.value["Measurement"]) == ["LG", "LL"]
        assert "Runs with exceedance" in table.value.columns
        assert "Ranked samples above reference" not in table.value.columns
        assert set(table.value["Runs with exceedance"]) == {"1 (Test)"}
        assert table.value["Peak excess (kV)"].iloc[0] > 0
    assert sfo_table.value["Over-limit area (kV·ranked-index s)"].eq(0).all()
    assert tov_table.value["Over-limit area (kV·ranked-index s)"].gt(0).all()
    all_tab = next(tab for tab in at.tabs if tab.label == "All envelopes")
    tab_children = list(all_tab.children.values())
    table_position = next(index for index, child in enumerate(tab_children) if type(child).__name__ == "Dataframe")
    plot_positions = [index for index, child in enumerate(tab_children) if type(child).__name__ == "UnknownElement"]
    assert len(plot_positions) == 2 and max(plot_positions) < table_position
    assert {item.label for item in at.get("download_button")} == {
        "Download selected results (.xlsx)",
        "Download report charts (.zip)",
    }

    at.session_state[sfo_table.key] = {"selection": {"rows": [0], "columns": [], "cells": []}}
    at.run()
    selected_figure = json.loads(at.get("plotly_chart")[0].proto.spec)
    selected_curve = next(trace for trace in selected_figure["data"] if trace["name"] == "Case 1 · MM_A")
    assert selected_curve["line"]["width"] == 3.6

    at.session_state["primary_tabs"] = "Data & references"
    at.run()
    assert not at.exception
    button_keys = {item.key for item in at.get("button")}
    assert not {"selected_cases_all", "selected_cases_clear", "selected_mms_all", "selected_mms_clear"} & button_keys
    assert at.session_state["selected_cases"] == ["Case 1"]
    assert at.session_state["selected_mms"] == ["MM_A"]
    visible_text = " ".join(item.value for item in at.markdown)
    assert "synthetic example" not in visible_text.casefold()
    assert "local server folder" not in visible_text.casefold()


def test_index_range_limits_summary_and_all_envelopes_x_axes():
    at = _run_app_with_uploads([("project.zip", _project_zip(), "application/zip")])

    index_control = next(item for item in at.sidebar.get("select_slider") if item.label == "Index range (s)")
    assert index_control.value == (0.0, 0.04)
    default_figures = [json.loads(item.proto.spec) for item in at.get("plotly_chart")]
    default_axis_revisions = [figure["layout"]["xaxis"]["uirevision"] for figure in default_figures]
    index_control.set_range(0.02, 0.04)
    at.run()
    assert not at.exception

    summary_figures = [json.loads(item.proto.spec) for item in at.get("plotly_chart")]
    for figure, default_figure, default_axis_revision in zip(
        summary_figures,
        default_figures,
        default_axis_revisions,
        strict=True,
    ):
        assert figure["layout"]["xaxis"]["range"] == [0.02, 0.04]
        assert figure["layout"]["xaxis"]["autorange"] is False
        assert figure["layout"]["uirevision"] == default_figure["layout"]["uirevision"]
        assert figure["layout"]["xaxis"]["uirevision"] != default_axis_revision
        assert _trace_x_values(figure, "Maximum envelope") == [0.02, 0.04]

    at.session_state["primary_tabs"] = "All envelopes"
    at.run()
    assert not at.exception
    index_control = next(item for item in at.sidebar.get("select_slider") if item.label == "Index range (s)")
    assert index_control.value == (0.02, 0.04)
    detailed_figures = [json.loads(item.proto.spec) for item in at.get("plotly_chart")]
    for figure in detailed_figures:
        assert figure["layout"]["xaxis"]["range"] == [0.02, 0.04]
        assert figure["layout"]["xaxis"]["autorange"] is False
        assert _trace_x_values(figure, "Case 1 · MM_A") == [0.02, 0.04]

    at.session_state["primary_tabs"] = "Data & references"
    at.run()
    assert not at.exception
    assert not [item for item in at.sidebar.get("select_slider") if item.label == "Index range (s)"]
    assert at.session_state["detail_index_grid"] == (0.02, 0.04)
    at.session_state["primary_tabs"] = "Summary"
    at.run()
    index_control = next(item for item in at.sidebar.get("select_slider") if item.label == "Index range (s)")
    assert index_control.value == (0.02, 0.04)


def test_envelope_channel_uses_wrapping_single_select_pills():
    at = _run_app_with_uploads([("project.zip", _project_zip(), "application/zip")])
    at.session_state["primary_tabs"] = "All envelopes"
    at.run()

    channel_pills = next(item for item in at.sidebar.get("pills") if item.label == "Envelope channel")
    assert channel_pills._is_single_select
    assert channel_pills.proto.wrap is True
    assert channel_pills.options == ["Max_all", "Max_A", "Max_B", "Max_C"]
    assert channel_pills.value == "Max_all"

    at.session_state["detail_channel"] = "Max_B"
    at.run()
    assert not at.exception
    assert at.session_state["detail_channel"] == "Max_B"


def test_sidebar_accepts_individual_csv_and_xlsx_uploads():
    files = _project_files()
    at = _run_app_with_uploads([
        ("LGp.csv", files["LGp.csv"], "text/csv"),
        ("LLp.csv", files["LLp.csv"], "text/csv"),
        ("Input_Data_PSCAD_Python_v11.xlsx", files["Input_Data_PSCAD_Python_v11.xlsx"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ])

    _assert_dashboard_controls(at)
    assert not any("No supported project inputs" in item.value for item in at.warning)


def test_voltage_and_ic_choices_use_sidebar_defaults():
    at = _run_app_with_uploads([("project.zip", _project_zip(), "application/zip")])

    assert at.session_state["voltage_level"] == 66.0
    assert at.session_state["ic_reference_choice"] == "Safety margin"
    voltage_pills = next(item for item in at.sidebar.get("pills") if item.label == "Voltage level")
    assert voltage_pills.options == ["66 kV"]
    assert voltage_pills.value == 66.0
    ic_control = next(item for item in at.get("segmented_control") if item.label == "IC reference")
    assert ic_control.options == ["Safety margin", "Withstand"]
    assert {item.label for item in at.sidebar.get("segmented_control")} == {"IC reference"}


def test_mapped_sa_limits_default_on_in_sidebar_and_summary():
    mm_id = "MM_230_ONS1"
    files = _project_files(mm_id, 230.0)
    sa_path = Path(__file__).resolve().parents[2] / "04_Test_data" / "SA.xlsx"
    files["SA.xlsx"] = sa_path.read_bytes()
    at = _run_app_with_uploads([("project.zip", _project_zip(files), "application/zip")])

    assert not at.exception
    assert len(at.get("pills")) == 1
    assert not at.main.get("pills")
    assert [item.label for item in at.sidebar.get("pills")] == ["Voltage level"]
    sa_key = _sa_selection_key(at)
    assert at.session_state[sa_key] == ["230 OnS SA"]
    buttons = {item.key: item.label for item in at.get("button")}
    assert buttons[f"{sa_key}_all"] == "All"
    assert buttons[f"{sa_key}_clear"] == "Clear"
    summary_figures = [json.loads(item.proto.spec) for item in at.get("plotly_chart")]
    assert {trace["name"] for trace in summary_figures[0]["data"] if trace.get("name", "").endswith(" SA")} == {
        "230 OnS SA"
    }
    assert not any(trace.get("name", "").endswith(" SA") for trace in summary_figures[1]["data"])


def test_sa_choices_are_filtered_by_voltage():
    files = _project_files("MM_66_OFT1", 66.0)
    sa_path = Path(__file__).resolve().parents[2] / "04_Test_data" / "SA.xlsx"
    files["SA.xlsx"] = sa_path.read_bytes()
    at = _run_app_with_uploads([("project.zip", _project_zip(files), "application/zip")])

    assert not at.exception
    assert not any(item.label == "SA limits" for item in at.get("toggle"))
    assert not any(item.label == "SA on LGp + IC on LLp" for item in at.get("toggle"))
    assert not any(item.label == "SA limits to apply" for item in at.sidebar.get("pills"))
    assert not any("could not be used" in item.value for item in at.sidebar.get("caption"))
    summary_figures = [json.loads(item.proto.spec) for item in at.get("plotly_chart")]
    assert not any(trace.get("name", "").endswith(" SA") for figure in summary_figures for trace in figure["data"])


def test_sa_choices_default_from_selected_mm_and_allow_same_voltage_alternatives():
    files = _project_files_for_mms(
        [("MM_230_ONS1", 230.0), ("MM_230_OSS1", 230.0), ("MM_66_OFT1", 66.0)]
    )
    sa_path = Path(__file__).resolve().parents[2] / "04_Test_data" / "SA.xlsx"
    files["SA.xlsx"] = sa_path.read_bytes()
    at = _run_app_with_uploads([("project.zip", _project_zip(files), "application/zip")])
    at.session_state["voltage_level"] = 230.0
    at.run()

    sa_key = _sa_selection_key(at)
    assert set(at.session_state[f"{sa_key}_options"]) == {"230 OnS SA", "230 OSS SA"}
    at.session_state["selected_mms"] = ["MM_230_ONS1"]
    at.run()
    assert at.session_state[sa_key] == ["230 OnS SA"]
    assert set(at.session_state[f"{sa_key}_options"]) == {"230 OnS SA", "230 OSS SA"}

    at.session_state[sa_key] = ["230 OnS SA", "230 OSS SA"]
    at.run()
    summary_figures = [json.loads(item.proto.spec) for item in at.get("plotly_chart")]
    assert {trace["name"] for trace in summary_figures[0]["data"] if trace.get("name", "").endswith(" SA")} == {
        "230 OnS SA",
        "230 OSS SA",
    }

    at.session_state["selected_mms"] = ["MM_230_OSS1"]
    at.run()
    assert at.session_state[sa_key] == ["230 OSS SA"]

    at.session_state["voltage_level"] = 66.0
    at.run()
    assert not any(item.label == "SA limits to apply" for item in at.sidebar.get("pills"))
    summary_figures = [json.loads(item.proto.spec) for item in at.get("plotly_chart")]
    assert not any(trace.get("name", "").endswith(" SA") for figure in summary_figures for trace in figure["data"])


def test_sa_violation_table_is_deferred_without_exposure_time():
    files = _project_files("MM_230_ONS1", 230.0)
    sa_path = Path(__file__).resolve().parents[2] / "04_Test_data" / "SA.xlsx"
    files["SA.xlsx"] = sa_path.read_bytes()
    at = _run_app_with_uploads([("project.zip", _project_zip(files), "application/zip")])
    at.session_state["primary_tabs"] = "All envelopes"
    at.run()

    assert not at.exception
    tables = [table for table in at.get("dataframe") if table.key and table.key.startswith("limit_exceedances_")]
    assert {table.key.split("_")[2] for table in tables} == {"sfo", "tov"}
    lg_figure = json.loads(at.get("plotly_chart")[0].proto.spec)
    assert any(trace.get("name", "").endswith(" SA") for trace in lg_figure["data"])


def test_case_selection_clear_and_all_buttons_update_inline_count():
    at = _run_app_with_uploads([("project.zip", _project_zip(), "application/zip")])

    at.button(key="selected_cases_clear").click().run()
    assert "Cases (0/1)" in " ".join(item.value for item in at.markdown)
    at.button(key="selected_cases_all").click().run()
    assert "Cases (1/1)" in " ".join(item.value for item in at.markdown)


def test_ctrl_click_case_or_mm_chip_selects_only_the_clicked_value():
    for options, clicked in ((["Case 1", "Case 2", "Case 3"], "Case 2"), (["MM_A", "MM_B"], "MM_B")):
        assert selection_after_click(options, options, clicked, exclusive=True) == [clicked]


def test_limit_visibility_toggles_apply_to_summary_and_all_envelopes():
    files = _project_files("MM_230_ONS1", 230.0)
    sa_path = Path(__file__).resolve().parents[2] / "04_Test_data" / "SA.xlsx"
    files["SA.xlsx"] = sa_path.read_bytes()
    at = _run_app_with_uploads([("project.zip", _project_zip(files), "application/zip")])

    assert not at.exception
    assert [(item.label, item.value) for item in at.get("toggle")] == [
        ("IC limits", True),
        ("SA limits", True),
        ("SA on LGp + IC on LLp", False),
    ]
    figures = [json.loads(item.proto.spec) for item in at.get("plotly_chart")]
    assert any(trace["name"].startswith("IC ") for trace in figures[0]["data"])
    assert any(trace["name"].endswith(" SA") for trace in figures[0]["data"])
    assert not any(trace["name"].endswith(" SA") for trace in figures[1]["data"])

    at.toggle(key="show_ic_limits").set_value(False).run()
    figures = [json.loads(item.proto.spec) for item in at.get("plotly_chart")]
    assert all(not any(trace["name"].startswith("IC ") for trace in figure["data"]) for figure in figures)
    assert any(trace["name"].endswith(" SA") for trace in figures[0]["data"])

    at.toggle(key="show_sa_limits").set_value(False).run()
    figures = [json.loads(item.proto.spec) for item in at.get("plotly_chart")]
    assert all(not any(trace["name"].endswith(" SA") for trace in figure["data"]) for figure in figures)

    at.session_state["show_ic_limits"] = True
    at.session_state["primary_tabs"] = "All envelopes"
    at.run()
    figures = [json.loads(item.proto.spec) for item in at.get("plotly_chart")]
    assert any(trace["name"].startswith("IC ") for trace in figures[0]["data"])
    assert not any(trace["name"].endswith(" SA") for trace in figures[0]["data"])


def test_paired_limit_toggle_routes_overlays_and_individual_toggles_exit_pair_mode():
    files = _project_files_for_mms([("MM_230_ONS1", 230.0), ("MM_230_OSS1", 230.0)])
    sa_path = Path(__file__).resolve().parents[2] / "04_Test_data" / "SA.xlsx"
    files["SA.xlsx"] = sa_path.read_bytes()
    at = _run_app_with_uploads([("project.zip", _project_zip(files), "application/zip")])
    sa_key = _sa_selection_key(at)
    assert set(at.session_state[sa_key]) == {"230 OnS SA", "230 OSS SA"}

    at.toggle(key="show_paired_limits").set_value(True).run()
    assert at.session_state["show_ic_limits"] is False
    assert at.session_state["show_sa_limits"] is False
    assert at.session_state["show_paired_limits"] is True
    sidebar_keys = {item.key for item in _descendants(at.sidebar) if getattr(item, "key", None)}
    assert f"{sa_key}_chips" in sidebar_keys
    assert at.session_state[f"{sa_key}_options"] == ["230 OSS SA", "230 OnS SA"]
    summary_figures = [json.loads(item.proto.spec) for item in at.get("plotly_chart")]
    assert not any(trace["name"].startswith("IC ") for trace in summary_figures[0]["data"])
    assert {trace["name"] for trace in summary_figures[0]["data"] if trace["name"].endswith(" SA")} == set(at.session_state[sa_key])
    assert any(trace["name"].startswith("IC ") for trace in summary_figures[1]["data"])
    assert not any(trace["name"].endswith(" SA") for trace in summary_figures[1]["data"])

    at.session_state["primary_tabs"] = "All envelopes"
    at.run()
    detailed_figures = [json.loads(item.proto.spec) for item in at.get("plotly_chart")]
    assert not any(trace["name"].startswith("IC ") for trace in detailed_figures[0]["data"])
    assert {trace["name"] for trace in detailed_figures[0]["data"] if trace["name"].endswith(" SA")} == set(at.session_state[sa_key])
    assert any(trace["name"].startswith("IC ") for trace in detailed_figures[1]["data"])
    assert not any(trace["name"].endswith(" SA") for trace in detailed_figures[1]["data"])

    at.toggle(key="show_paired_limits").set_value(False).run()
    figures = [json.loads(item.proto.spec) for item in at.get("plotly_chart")]
    assert not any(
        trace["name"].startswith("IC ") or trace["name"].endswith(" SA")
        for figure in figures
        for trace in figure["data"]
    )

    at.toggle(key="show_paired_limits").set_value(True).run()
    at.toggle(key="show_ic_limits").set_value(True).run()
    assert at.session_state["show_paired_limits"] is False
    assert at.session_state["show_ic_limits"] is True
    assert at.session_state["show_sa_limits"] is False
    figures = [json.loads(item.proto.spec) for item in at.get("plotly_chart")]
    assert all(any(trace["name"].startswith("IC ") for trace in figure["data"]) for figure in figures)
    assert not any(trace["name"].endswith(" SA") for figure in figures for trace in figure["data"])

    at.toggle(key="show_paired_limits").set_value(True).run()
    at.toggle(key="show_sa_limits").set_value(True).run()
    assert at.session_state["show_paired_limits"] is False
    assert at.session_state["show_ic_limits"] is False
    assert at.session_state["show_sa_limits"] is True
    figures = [json.loads(item.proto.spec) for item in at.get("plotly_chart")]
    assert any(trace["name"].endswith(" SA") for trace in figures[0]["data"])
    assert not any(trace["name"].startswith("IC ") for figure in figures for trace in figure["data"])


def test_05_sa_workbook_is_accepted_and_plotted_through_exact_mm_assignment():
    files = _project_files("MM_66_WTG01", 66.0)
    sa_path = Path(__file__).resolve().parents[2] / "05_Test_data" / "SA.xlsx"
    files["SA.xlsx"] = sa_path.read_bytes()
    at = _run_app_with_uploads([("project.zip", _project_zip(files), "application/zip")])

    assert not at.exception
    assert not any("could not be read" in item.value for item in at.caption)
    assert any(item.label == "SA limits" for item in at.get("toggle"))
    sa_key = _sa_selection_key(at)
    assert at.session_state[sa_key] == ["66 WTT SA"]
    assert at.session_state[f"{sa_key}_options"] == ["66 WTT SA"]
    sidebar_keys = {item.key for item in _descendants(at.sidebar) if getattr(item, "key", None)}
    main_keys = {item.key for item in _descendants(at.main) if getattr(item, "key", None)}
    assert f"{sa_key}_chips" in sidebar_keys
    assert f"{sa_key}_chips" not in main_keys
    summary_figures = [json.loads(item.proto.spec) for item in at.get("plotly_chart")]
    assert any(trace.get("name") == "66 WTT SA" for trace in summary_figures[0]["data"])
    assert not any(trace.get("name") == "66 WTT SA" for trace in summary_figures[1]["data"])

    at.session_state["primary_tabs"] = "Data & references"
    at.run()
    expander_labels = {item.label for item in at.get("expander")}
    assert "SA workbook template" in expander_labels
    assignment_expander = next(item for item in at.get("expander") if item.label == "MM assignments")
    assert assignment_expander.proto.expanded is False
    assignments = assignment_expander.get("dataframe")[0].value
    assert {"MM_ID", "SA_ID"} <= set(assignments.columns)
    assert ((assignments["MM_ID"] == "MM_66_WTG01") & (assignments["SA_ID"] == "66 WTT SA")).any()
    assert not any("legacy" in label.casefold() for label in expander_labels)
    assert any(item.label == "Download SA template" for item in at.get("download_button"))

    assert all(image.alt.strip() for item in at.get("image") for image in item.proto.imgs)
    assert all(table.proto.alt.strip() for table in at.get("dataframe"))


def test_validation_tables_have_accessible_descriptions():
    files = _project_files()
    for filename in ("LGp.csv", "LLp.csv"):
        frame = pd.read_csv(BytesIO(files[filename]))
        conflicting_row = frame.iloc[[0]].copy()
        conflicting_row["Max_all"] += 1
        files[filename] = pd.concat([frame, conflicting_row], ignore_index=True).to_csv(index=False).encode("utf-8")

    at = _run_app_with_uploads([("project.zip", _project_zip(files), "application/zip")])
    at.session_state["primary_tabs"] = "Data & references"
    at.run()

    table_alts = [table.proto.alt for table in at.get("dataframe")]
    assert any("Blocking validation issues" in alt for alt in table_alts)
    assert all(alt.strip() for alt in table_alts)


def test_replacing_conflicting_companion_restores_sustained_assessment_without_stale_data():
    from test_data_loader import (
        _minimal_mm_workbook, _results_zip, _sustained_rows, _valid_results_zip_files, _with_sustained_companion,
    )

    def upload(ll_fault):
        rows = [list(row) for row in _sustained_rows("C1_F01", 1, "MM_A")]
        rows[1][2] = ll_fault
        archive = _results_zip(_with_sustained_companion(_valid_results_zip_files(), rows))
        return [
            ("results.zip", archive, "application/zip"),
            ("Input_Data_PSCAD_Python_v11.xlsx", _minimal_mm_workbook(),
             "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ]

    at = _run_app_with_uploads(upload("ABCG"), timeout=30)
    at.session_state["primary_tabs"] = "IC Heatmaps"
    at.run(timeout=30)
    assert not at.exception
    assert any("conflicting fault types for Case C1_F01, Run 1" in warning.value for warning in at.warning)
    assert not any(item.label == "Assessment" for item in at.get("segmented_control"))
    assert "Actual limit: 1/1" in _app_heatmap_tooltips(at)[0][0]

    uploader = at.file_uploader(key="project_files").clear()
    for name, content, mime in upload("AG"):
        uploader.upload(name, content, mime)
    at.run(timeout=30)
    assert not at.exception
    assert not any("conflicting fault types" in warning.value for warning in at.warning)
    assert at.session_state["ic_heatmap_assessment"] == "Sustained SDPF (Analyser)"
    assert "Actual limit: 0/1" in _app_heatmap_tooltips(at)[0][0]


def test_sustained_heatmap_switches_without_counting_unassessed_or_requalifying_peaks():
    from test_data_loader import _with_sustained_companion

    files = _heatmap_tooltip_project_files(run_resolved=True, fault_mapping=True)
    rows = []
    limits = {"MM_A": 100.0, "MM_B": 200.0, "MM_C": 300.0, "MM_EMPTY": None}
    peaks = pd.read_csv(BytesIO(gzip.decompress(files["RunEnvelopePeaks.csv.gz"]))).fillna("")
    for item in peaks.itertuples(index=False):
        limit = limits[item.MM_ID]
        case, run = item.Case, item.Run
        for measurement in ("LG", "LL"):
            status = "not_assessed" if limit is None or run == 3 else "clear"
            phase, start, duration, peak = "", "", "", ""
            if case == "C1_F01" and run == 1 and item.MM_ID == "MM_B":
                status, phase, start, duration, peak = "actual", "B-C", 1.2, 0.025, 230
            rows.append((
                case, run, item.Fault_type, item.MM_ID, measurement, status,
                limit or "", limit / 1.15 if limit else "", 20, 50,
                "chronological_peak_v1", phase, start, duration, peak,
            ))
    core = _with_sustained_companion(files, rows)
    at = _run_app_with_uploads([("project.zip", _project_zip(core), "application/zip")], timeout=30)
    at.session_state["primary_tabs"] = "IC Heatmaps"
    at.run(timeout=30)
    assert not at.exception
    assert at.session_state["ic_heatmap_assessment"] == "Sustained SDPF (Analyser)"
    assert any(
        [control.label for control in block.get("segmented_control")]
        == ["Withstand", "Measurement", "Assessment"]
        for block in _descendants(at.main)
        if type(block).__name__ == "Block" and getattr(block, "type", None) == "flex_container"
    )
    hover = _app_heatmap_tooltips(at)[0][0]
    assert "Actual limit: 1/6" in hover
    assert "Episode: B-C" in hover and "25 ms" in hover
    assert "MM_B" in hover and "MM_A" not in hover
    assert "No assessed observations" in _app_heatmap_tooltips(at)[0][-1]
    at.session_state["ic_heatmap_assessment"] = "Ranked-envelope screening"
    at.run(timeout=30)
    assert not at.exception
    assert at.session_state["ic_heatmap_assessment"] == "Ranked-envelope screening"
    assert "Actual limit: 1/9" in _app_heatmap_tooltips(at)[0][0]
    at.run(timeout=30)
    assert at.session_state["ic_heatmap_assessment"] == "Ranked-envelope screening"
    at.session_state["ic_heatmap_withstand"] = "SIWL"
    at.run(timeout=30)
    assert not at.exception
    assert not any(item.label == "Assessment" for item in at.get("segmented_control"))
    at.session_state["ic_heatmap_withstand"] = "SDPF"
    at.run(timeout=30)
    assert not at.exception
    assert at.session_state["ic_heatmap_assessment"] == "Sustained SDPF (Analyser)"
