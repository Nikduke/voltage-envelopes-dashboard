from io import BytesIO
from zipfile import ZipFile

import numpy as np
import pandas as pd
import pytest
from PIL import Image

from chart_exports import (
    HEATMAP_PNG_FOOTER_HEIGHT,
    PNG_EXPORT_SCALE,
    _append_heatmap_legend_footer,
    _heatmap_footer_note,
    export_ic_heatmap_charts_zip,
)
from exports import export_xlsx_bytes
from ic_heatmaps import (
    HEATMAP_COLOR_GOVERNING,
    HEATMAP_COLOR_LARGEST_EXCESS,
    HEATMAP_OUTLINE_WIDTH,
    add_missing_envelope_exclusions,
    aggregate_ic_heatmaps,
    case_name_dimensions,
    screen_ic_envelopes,
    screen_run_peak_data,
)
from limits import IC_LIMIT_TOLERANCE_KV, SAFETY_FACTOR, ic_screening_limits
from plots import build_ic_heatmap_figure


def _limits(mm_id="MM_A", *, sdpf_lg=100.0, sdpf_ll=200.0, siwl_lg=250.0, siwl_ll=350.0):
    return pd.DataFrame(
        [
            {
                "Group": mm_id,
                "Un": 66.0,
                "SDPF_LG": sdpf_lg,
                "SDPF_LL": sdpf_ll,
                "SIWL_LG": siwl_lg,
                "SIWL_LL": siwl_ll,
            }
        ]
    )


def _samples(rows):
    return pd.DataFrame(
        [
            {
                "Case": case,
                "MM_ID": mm_id,
                "Time_s": index,
                "Voltage_kV_peak": voltage,
                "Run": run,
                "Fault_type": fault,
            }
            for case, mm_id, index, voltage, run, fault in rows
        ]
    )


def _screened(rows, *, mm_blocks=None, measurement="LG", withstand="SDPF", changeover_ms=20.0):
    return screen_ic_envelopes(
        _samples(rows),
        mm_blocks if mm_blocks is not None else _limits(),
        measurement,
        withstand,
        changeover_ms,
    )


def _aggregate(screening, *, dimensions=None, **kwargs):
    if dimensions is None:
        dimensions = pd.DataFrame(columns=["Case"])
    return aggregate_ic_heatmaps(
        screening.eligible,
        screening.excluded,
        dimensions,
        y_axis=kwargs.pop("y_axis", None),
        x_axis=kwargs.pop("x_axis", "Case"),
        group_x_by=kwargs.pop("group_x_by", None),
        split_by=kwargs.pop("split_by", None),
        split_values=kwargs.pop("split_values", []),
        dimension_positions=kwargs.pop("dimension_positions", {}),
        run_axes=kwargs.pop("run_axes", ()),
        observation_label=kwargs.pop("observation_label", "Eligible Case × MM envelopes"),
        run_resolved=kwargs.pop("run_resolved", False),
    )


def _run_peak_source():
    return pd.DataFrame(
        [
            {"Case": "C1_F01", "Run": 1, "Fault_type": "AG", "MM_ID": "MM_A", "LG_SFO_kV_peak": 260, "LG_TOV_kV_peak": 150, "LL_SFO_kV_peak": 100, "LL_TOV_kV_peak": 300},
            {"Case": "C1_F01", "Run": 1, "Fault_type": "AG", "MM_ID": "MM_B", "LG_SFO_kV_peak": 100, "LG_TOV_kV_peak": 80, "LL_SFO_kV_peak": 100, "LL_TOV_kV_peak": 100},
            {"Case": "C1_F01", "Run": 2, "Fault_type": "AG", "MM_ID": "MM_A", "LG_SFO_kV_peak": 220, "LG_TOV_kV_peak": 130, "LL_SFO_kV_peak": 100, "LL_TOV_kV_peak": 100},
            {"Case": "C1_F01", "Run": 2, "Fault_type": "AG", "MM_ID": "MM_B", "LG_SFO_kV_peak": 260, "LG_TOV_kV_peak": 150, "LL_SFO_kV_peak": 100, "LL_TOV_kV_peak": 100},
            {"Case": "C1_F01", "Run": 3, "Fault_type": "AB", "MM_ID": "MM_A", "LG_SFO_kV_peak": 200, "LG_TOV_kV_peak": 80, "LL_SFO_kV_peak": 100, "LL_TOV_kV_peak": 100},
            {"Case": "C1_F01", "Run": 3, "Fault_type": "AB", "MM_ID": "MM_B", "LG_SFO_kV_peak": 100, "LG_TOV_kV_peak": 80, "LL_SFO_kV_peak": 100, "LL_TOV_kV_peak": 100},
        ]
    )


def test_run_resolved_screening_uses_fixed_rank_points_and_measurement_specific_peaks():
    limits = pd.concat([_limits("MM_A"), _limits("MM_B")], ignore_index=True)
    source = _run_peak_source()

    sdpf = screen_run_peak_data(source, limits, "LG", "SDPF")
    mm_a = sdpf.eligible.loc[sdpf.eligible["MM_ID"].eq("MM_A")]
    assert mm_a["Envelope index (s)"].eq(0.020).all()
    assert mm_a["Actual withstand exceeded"].sum() == 1
    assert mm_a["Safety threshold exceeded"].sum() == 2
    assert sdpf.has_fault_metadata

    siwl = screen_run_peak_data(source, limits, "LG", "SIWL")
    mm_a_siwl = siwl.eligible.loc[siwl.eligible["MM_ID"].eq("MM_A")]
    assert mm_a_siwl["Envelope index (s)"].eq(0.004).all()
    assert mm_a_siwl["Actual withstand exceeded"].sum() == 1
    assert mm_a_siwl["Safety threshold exceeded"].sum() == 2

    ll = screen_run_peak_data(source, limits, "LL", "SDPF")
    assert ll.eligible["Actual withstand exceeded"].sum() == 1
    assert ll.eligible.loc[ll.eligible["Run"].eq(1), "MM_ID"].tolist() == ["MM_A", "MM_B"]
    assert ll.eligible.loc[ll.eligible["Run"].eq(1), "Envelope voltage (kV peak)"].max() == 300


def test_run_heatmap_denominators_are_per_eligible_run_mm_observation():
    limits = pd.concat([_limits("MM_A"), _limits("MM_B")], ignore_index=True)
    screening = screen_run_peak_data(_run_peak_source(), limits, "LG", "SDPF")
    dimensions = pd.DataFrame({"Case": ["C1_F01"]})
    common = {
        "run_axes": ("Run", "Recorded fault type"),
        "observation_label": "Eligible run/MM observations",
        "run_resolved": True,
    }

    mm_panel = _aggregate(
        screening,
        dimensions=dimensions,
        y_axis="MM element",
        **common,
    )[0]
    mm_a = mm_panel.cells.loc[mm_panel.cells["Y"].eq("MM_A")].iloc[0]
    assert mm_a["Eligible run/MM observations"] == 3
    assert mm_a["Actual withstand (%)"] == pytest.approx(100 / 3)
    assert mm_a["Safety threshold (%)"] == pytest.approx(200 / 3)
    assert mm_a["Cell text"] == "33.3%<br>66.7%"

    run_panel = _aggregate(screening, dimensions=dimensions, y_axis="Run", **common)[0]
    run_one = run_panel.cells.loc[run_panel.cells["Y"].eq("1")].iloc[0]
    assert run_one["Eligible run/MM observations"] == 2
    assert run_one["Actual withstand (%)"] == pytest.approx(50)
    assert run_one["Safety threshold (%)"] == pytest.approx(50)

    fault_panel = _aggregate(
        screening,
        dimensions=dimensions,
        y_axis="Recorded fault type",
        **common,
    )[0]
    ag = fault_panel.cells.loc[fault_panel.cells["Y"].eq("AG")].iloc[0]
    assert ag["Eligible run/MM observations"] == 4
    assert ag["Actual withstand (%)"] == pytest.approx(50)
    assert ag["Safety threshold (%)"] == pytest.approx(75)
    assert "denominator: eligible run/MM observations" in _heatmap_footer_note(mm_panel)

    figure = build_ic_heatmap_figure(
        mm_panel,
        voltage=66,
        measurement="LG",
        withstand="SDPF",
    )
    labels = [
        label
        for trace in figure.data
        if trace.type == "scatter" and trace.mode == "text"
        for label in trace.text
    ]
    assert "33.3%<br>66.7%" in labels
    report_figure = build_ic_heatmap_figure(
        mm_panel,
        voltage=66,
        measurement="LG",
        withstand="SDPF",
    )
    assert report_figure.layout.margin == figure.layout.margin
    assert report_figure.layout.height == figure.layout.height

    legacy_screening = _screened(
        [
            ("C1_F01", "MM_A", 0.020, 260.0, 1, "AG"),
            ("C1_F01", "MM_B", 0.020, 100.0, 1, "AG"),
        ],
        mm_blocks=limits,
    )
    legacy_panel = _aggregate(
        legacy_screening,
        dimensions=dimensions,
        y_axis="MM element",
        observation_label="Eligible Case × MM envelopes",
    )[0]
    legacy_figure = build_ic_heatmap_figure(
        legacy_panel,
        voltage=66,
        measurement="LG",
        withstand="SDPF",
    )
    assert legacy_figure.layout.margin == figure.layout.margin
    assert legacy_figure.layout.height == figure.layout.height


def test_run_heatmap_fault_axis_is_unavailable_without_fault_mapping():
    source = _run_peak_source().drop(columns="Fault_type")
    screening = screen_run_peak_data(source, _limits("MM_A"), "LG", "SDPF")
    assert not screening.has_fault_metadata
    assert set(screening.eligible["Recorded fault type"]) == {"Unclassified"}


def test_sdpf_and_siwl_use_independent_segments_and_mm_specific_limits():
    rows = [
        ("C1", "MM_A", 0.019, 500.0, 1, "AG"),
        ("C1", "MM_A", 0.020, 100 * np.sqrt(2), 2, "AB"),
        ("C1", "MM_A", 0.030, 150.0, 3, "AG"),
    ]
    sdpf = _screened(rows)
    sdpf_result = sdpf.eligible.iloc[0]
    assert len(sdpf.eligible) == 1
    assert sdpf_result["Assessed samples"] == 2
    assert sdpf_result["Withstand reference (kV peak)"] == pytest.approx(100 * np.sqrt(2))
    assert sdpf_result["Safety threshold (kV peak)"] == pytest.approx(100 * np.sqrt(2) / SAFETY_FACTOR)
    assert sdpf_result["Actual withstand exceeded"]
    assert sdpf_result["Safety threshold exceeded"]
    assert sdpf_result["Envelope index (s)"] == 0.030
    assert sdpf_result["Run"] == 3
    assert sdpf_result["Recorded fault type"] == "AG"

    siwl = _screened(rows, withstand="SIWL")
    siwl_result = siwl.eligible.iloc[0]
    assert siwl_result["Assessed samples"] == 1
    assert siwl_result["Withstand reference (kV peak)"] == 250.0
    assert siwl_result["Actual withstand exceeded"]

    limits = pd.concat([_limits(), _limits("MM_B", sdpf_lg=150.0)], ignore_index=True)
    exact_mm = _screened(
        [
            ("C1", "MM_A", 0.020, 150.0, 1, "AG"),
            ("C1", "MM_B", 0.020, 150.0, 2, "AG"),
        ],
        mm_blocks=limits,
    ).eligible.set_index("MM_ID")
    assert exact_mm.loc["MM_A", "Actual withstand exceeded"]
    assert not exact_mm.loc["MM_B", "Actual withstand exceeded"]
    assert exact_mm.loc["MM_A", "Withstand reference (kV peak)"] == pytest.approx(100 * np.sqrt(2))
    assert exact_mm.loc["MM_B", "Withstand reference (kV peak)"] == pytest.approx(150 * np.sqrt(2))


def test_measurement_and_changeover_are_assessed_independently():
    rows = [
        ("C1", "MM_A", 0.019, 260.0, 1, "AG"),
        ("C1", "MM_A", 0.020, 300.0, 2, "AB"),
    ]
    lg = _screened(rows, withstand="SIWL")
    ll = _screened(rows, measurement="LL", withstand="SIWL")
    assert lg.eligible.iloc[0]["Actual withstand exceeded"]
    assert not ll.eligible.iloc[0]["Actual withstand exceeded"]

    moved_changeover = _screened(rows, withstand="SIWL", changeover_ms=19.0)
    assert moved_changeover.eligible.empty
    assert moved_changeover.excluded.iloc[0]["Assessed samples"] == 0


def test_threshold_equality_is_not_an_exceedance_and_actual_is_inclusive_safety():
    reference = 100 * np.sqrt(2)
    results = _screened(
        [
            ("C1", "MM_A", 0.020, reference, 1, "AG"),
            ("C1", "MM_A", 0.030, reference + 2e-9, 2, "AG"),
        ]
    ).eligible.iloc[0]
    assert results["Assessed samples"] == 2
    assert results["Actual withstand exceeded"]
    assert results["Safety threshold exceeded"]
    assert results["Actual fault types"] == ("AG",)
    assert results["Safety fault types"] == ("AG",)
    assert results["Actual exceedance runs"] == (2,)


def test_legacy_screening_uses_shared_strict_ic_tolerance_for_both_limits():
    small_limits = _limits(siwl_lg=IC_LIMIT_TOLERANCE_KV)
    limits = ic_screening_limits(small_limits, "LG", "SIWL").iloc[0]
    actual = float(limits["Withstand_kV_peak"])
    safety = float(limits["Safety_threshold_kV_peak"])
    rows = [
        (case, "MM_A", 0.019, threshold + offset, run, "AG")
        for run, (case, threshold, offset) in enumerate(
            (
                ("actual-equal", actual, 0.0),
                ("actual-tolerance", actual, IC_LIMIT_TOLERANCE_KV),
                ("actual-over", actual, 2 * IC_LIMIT_TOLERANCE_KV),
                ("safety-equal", safety, 0.0),
                ("safety-tolerance", safety, IC_LIMIT_TOLERANCE_KV),
                ("safety-over", safety, 2 * IC_LIMIT_TOLERANCE_KV),
            ),
            start=1,
        )
    ]

    results = _screened(rows, mm_blocks=small_limits, withstand="SIWL").eligible.set_index("Case")

    assert results["Actual withstand exceeded"].to_dict() == {
        "actual-equal": False,
        "actual-tolerance": False,
        "actual-over": True,
        "safety-equal": False,
        "safety-tolerance": False,
        "safety-over": True,
    }
    assert results["Safety threshold exceeded"].to_dict() == {
        "actual-equal": False,
        "actual-tolerance": True,
        "actual-over": True,
        "safety-equal": False,
        "safety-tolerance": False,
        "safety-over": True,
    }


def test_run_peak_screening_uses_shared_strict_ic_tolerance_for_both_limits():
    small_limits = _limits(siwl_lg=IC_LIMIT_TOLERANCE_KV)
    limits = ic_screening_limits(small_limits, "LG", "SIWL").iloc[0]
    actual = float(limits["Withstand_kV_peak"])
    safety = float(limits["Safety_threshold_kV_peak"])
    rows = [
        {
            "Case": case,
            "Run": run,
            "Fault_type": "AG",
            "MM_ID": "MM_A",
            "LG_SFO_kV_peak": threshold + offset,
        }
        for run, (case, threshold, offset) in enumerate(
            (
                ("actual-equal", actual, 0.0),
                ("actual-tolerance", actual, IC_LIMIT_TOLERANCE_KV),
                ("actual-over", actual, 2 * IC_LIMIT_TOLERANCE_KV),
                ("safety-equal", safety, 0.0),
                ("safety-tolerance", safety, IC_LIMIT_TOLERANCE_KV),
                ("safety-over", safety, 2 * IC_LIMIT_TOLERANCE_KV),
            ),
            start=1,
        )
    ]

    results = screen_run_peak_data(pd.DataFrame(rows), small_limits, "LG", "SIWL").eligible.set_index("Case")

    assert results["Actual withstand exceeded"].to_dict() == {
        "actual-equal": False,
        "actual-tolerance": False,
        "actual-over": True,
        "safety-equal": False,
        "safety-tolerance": False,
        "safety-over": True,
    }
    assert results["Safety threshold exceeded"].to_dict() == {
        "actual-equal": False,
        "actual-tolerance": True,
        "actual-over": True,
        "safety-equal": False,
        "safety-tolerance": False,
        "safety-over": True,
    }


def test_representative_envelope_counts_once_across_pointwise_run_provenance():
    rows = [
        ("C1", "MM_A", 0.020 + index * 0.002, 150.0 if index < 3 else (130.0 if index < 7 else 100.0), index + 1, "AG")
        for index in range(50)
    ]
    screening = _screened(rows)
    assert len(screening.eligible) == 1
    assert screening.eligible.iloc[0]["Assessed samples"] == 50
    assert screening.eligible.iloc[0]["Actual exceedance runs"] == (1, 2, 3)
    assert screening.eligible.iloc[0]["Safety exceedance runs"] == (1, 2, 3, 4, 5, 6, 7)
    panel = _aggregate(screening)[0]
    cell = panel.cells.iloc[0]
    assert cell["Eligible Case × MM envelopes"] == 1
    assert cell["Actual withstand exceedances"] == 1
    assert cell["Safety-threshold exceedances"] == 1
    assert cell["Actual withstand (%)"] == pytest.approx(100.0)
    assert cell["Safety threshold (%)"] == pytest.approx(100.0)
    assert cell["Cell text"] == "100%<br>100%"

    reference = 100 * np.sqrt(2)
    equality_only = _screened([("C1", "MM_A", 0.020, reference, 1, "AG")]).eligible.iloc[0]
    assert not equality_only["Actual withstand exceeded"]
    assert equality_only["Safety threshold exceeded"]


def test_invalid_limits_and_missing_segments_are_excluded_not_green():
    mm = pd.concat(
        [_limits(), _limits("MM_BAD", sdpf_lg=np.nan)], ignore_index=True
    )
    screening = _screened(
        [
            ("C1", "MM_A", 0.020, 200.0, 1, "AG"),
            ("C1", "MM_BAD", 0.020, 200.0, 2, "AG"),
            ("C2", "MM_A", 0.030, np.nan, 3, "AG"),
        ],
        mm_blocks=mm,
    )
    assert list(screening.eligible["Case"]) == ["C1"]
    assert len(screening.excluded) == 2
    assert screening.excluded["Exclusion reason"].str.contains("No valid representative-envelope samples").any()
    assert screening.excluded["Exclusion reason"].str.contains("invalid").any()


def test_missing_selected_case_mm_pairs_are_reported_as_exclusions():
    screening = _screened([("C1", "MM_A", 0.020, 80.0, 1, "AG")])
    excluded = add_missing_envelope_exclusions(
        screening.eligible,
        screening.excluded,
        ["C1", "C2"],
        ["MM_A", "MM_B"],
        pd.concat([_limits(), _limits("MM_B")], ignore_index=True),
        "LG",
        "SDPF",
    )
    missing = set(zip(excluded["Case"], excluded["MM_ID"]))
    assert missing == {("C1", "MM_B"), ("C2", "MM_A"), ("C2", "MM_B")}
    assert excluded["Exclusion reason"].str.contains("No Case × MM envelope").all()


def test_run_peak_exclusions_distinguish_observations_from_missing_pairs():
    source = _run_peak_source().iloc[[0]].copy()
    source["LL_TOV_kV_peak"] = np.nan
    screening = screen_run_peak_data(source, _limits(), "LL", "SDPF")
    excluded = add_missing_envelope_exclusions(
        screening.eligible,
        screening.excluded,
        ["C1_F01", "C2_F01"],
        ["MM_A"],
        _limits(),
        "LL",
        "SDPF",
        run_resolved=True,
    )

    assert excluded["Exclusion scope"].value_counts().to_dict() == {
        "Run/MM observation": 1,
        "Missing Case × MM pair": 1,
    }
    missing_pair = excluded.loc[excluded["Exclusion scope"].eq("Missing Case × MM pair")].iloc[0]
    assert missing_pair["Case"] == "C2_F01"
    assert "run-peaks source" in missing_pair["Exclusion reason"]


def test_fault_type_is_not_a_supported_heatmap_row():
    screening = _screened([("C1", "MM_A", 0.020, 200.0, 1, "AG")])
    with pytest.raises(ValueError, match="unknown Y-axis grouping"):
        _aggregate(screening, y_axis="Recorded fault type")


def test_percentages_aggregate_counts_and_zero_no_data_cells_are_distinct():
    rows = [
        ("C1_S1", "MM_A", 0.020, 200.0, 1, "AG"),
        ("C2_S1", "MM_A", 0.020, 130.0, 2, "AG"),
        ("C3_S1", "MM_A", 0.020, 50.0, 3, "AG"),
        ("C4_S2", "MM_A", 0.020, 50.0, 4, "AG"),
    ]
    screening = _screened(rows)
    dimensions, names, positions, _ = case_name_dimensions(["C1_S1", "C2_S1", "C3_S1", "C4_S2"])
    s_dimension = next(name for name in names if name.casefold() == "s")
    panel = _aggregate(
        screening,
        dimensions=dimensions,
        x_axis=s_dimension,
        dimension_positions=positions,
    )[0]
    s1_cell = panel.cells.loc[panel.cells["X"].eq("S1")].iloc[0]
    assert s1_cell["Eligible Case × MM envelopes"] == 3
    assert s1_cell["Actual withstand (%)"] == pytest.approx(100 / 3)
    assert s1_cell["Safety threshold (%)"] == pytest.approx(200 / 3)

    excluded = pd.DataFrame(
        [{"Measurement": "LG", "Withstand type": "SDPF", "Case": "C4_S1", "MM_ID": "MM_A", "Un": 66, "Exclusion reason": "bad", "Assessed samples": 0, "Fault types seen": ()}]
    )
    no_data_panel = aggregate_ic_heatmaps(
        pd.DataFrame(columns=screening.eligible.columns),
        excluded,
        dimensions,
        y_axis=None,
        x_axis=s_dimension,
        group_x_by=None,
        split_by=None,
        split_values=[],
        dimension_positions=positions,
    )[0]
    assert no_data_panel.cells.iloc[0]["Heatmap value"] == -1
    assert pd.isna(no_data_panel.cells.iloc[0]["Actual withstand (%)"])
    assert no_data_panel.cells.iloc[0]["Cell text"] == "—"
    no_data_figure = build_ic_heatmap_figure(
        no_data_panel,
        voltage=66,
        measurement="LG",
        withstand="SDPF",
    )
    assert no_data_figure.data[0].customdata[0][0][0].endswith("<br>No eligible data")


def test_case_dimension_group_split_and_compact_labels_are_deterministic():
    cases = ["C10_S2_V1", "C2_S1_V1", "C1_S1_V2"]
    dimensions, names, positions, _ = case_name_dimensions(cases)
    assert dimensions["Case"].tolist() == ["C1_S1_V2", "C2_S1_V1", "C10_S2_V1"]
    c_dimension = next(name for name in names if name.casefold() == "c")
    s_dimension = next(name for name in names if name.casefold() == "s")
    v_dimension = next(name for name in names if name.casefold() == "v")
    assert set((c_dimension, s_dimension, v_dimension)) == set(names)
    screening = _screened(
        [(case, "MM_A", 0.020, 50.0, index + 1, "AG") for index, case in enumerate(cases)]
    )
    panels = _aggregate(
        screening,
        dimensions=dimensions,
        x_axis="Case",
        group_x_by=s_dimension,
        split_by=v_dimension,
        split_values=["V1"],
        dimension_positions=positions,
    )
    assert len(panels) == 1
    assert panels[0].split_value == "V1"
    assert panels[0].column_labels == ("C2", "C10")
    assert panels[0].column_groups == ("S1", "S2")


def test_reused_dimension_in_two_structure_controls_is_rejected():
    dimensions, names, positions, _ = case_name_dimensions(["C1_S1", "C2_S2"])
    s_dimension = next(name for name in names if name.casefold() == "s")
    screening = _screened([("C1_S1", "MM_A", 0.020, 50.0, 1, "AG")])
    with pytest.raises(ValueError, match="only one grouping control"):
        _aggregate(
            screening,
            dimensions=dimensions,
            y_axis=s_dimension,
            x_axis="Case",
            group_x_by=s_dimension,
            dimension_positions=positions,
        )


def test_heatmap_plot_uses_incidence_scale_and_outlines_governing_cell():
    screening = _screened(
        [
            ("C1", "MM_A", 0.020, 200.0, 1, "AG"),
            ("C2", "MM_A", 0.020, 50.0, 2, "AB"),
        ]
    )
    panel = _aggregate(screening)[0]
    figure = build_ic_heatmap_figure(
        panel,
        voltage=66,
        measurement="LG",
        withstand="SDPF",
    )
    assert figure.data[0].type == "heatmap"
    assert figure.data[0].customdata.shape[-1] == 1
    assert figure.data[0].hovertemplate == "%{customdata[0]}<extra></extra>"
    assert figure.data[0].text is None
    assert figure.data[0].texttemplate is None
    governing_outlines = [
        shape for shape in figure.layout.shapes if shape.name == "governing-cell"
    ]
    assert len(governing_outlines) == 1
    assert governing_outlines[0].line.color == HEATMAP_COLOR_GOVERNING
    assert governing_outlines[0].line.width == HEATMAP_OUTLINE_WIDTH
    assert governing_outlines[0].line.dash == "solid"
    largest_outlines = [
        shape for shape in figure.layout.shapes if shape.name == "largest-limit-excess-cell"
    ]
    assert len(largest_outlines) == 1
    assert largest_outlines[0].line.color == HEATMAP_COLOR_LARGEST_EXCESS
    assert largest_outlines[0].line.width == HEATMAP_OUTLINE_WIDTH
    assert largest_outlines[0].line.dash == "dash"
    assert (
        largest_outlines[0].x0,
        largest_outlines[0].x1,
        largest_outlines[0].y0,
        largest_outlines[0].y1,
    ) == (
        governing_outlines[0].x0,
        governing_outlines[0].x1,
        governing_outlines[0].y0,
        governing_outlines[0].y1,
    )
    shape_names = [shape.name for shape in figure.layout.shapes]
    assert shape_names.index("governing-cell") < shape_names.index("largest-limit-excess-cell")
    assert figure.layout.yaxis.autorange is False
    assert figure.layout.yaxis.range == (0.5, -0.5)

    page_figure = build_ic_heatmap_figure(
        panel,
        voltage=66,
        measurement="LG",
        withstand="SDPF",
    )
    assert page_figure.layout.annotations == figure.layout.annotations
    assert page_figure.layout.margin == figure.layout.margin
    assert page_figure.layout.yaxis.autorange is False
    assert page_figure.layout.yaxis.range == figure.layout.yaxis.range
    assert page_figure.layout.margin.b == 88
    assert figure.layout.showlegend is False
    assert page_figure.layout.showlegend is False
    assert max(max(row) for row in figure.data[0].z) == pytest.approx(300.0)
    assert max(max(row) for row in page_figure.data[0].z) == pytest.approx(300.0)
    assert page_figure.layout.xaxis.tickangle == 0
    assert figure.data[0].showscale is False
    assert figure.data[0].zmin == -1
    assert figure.data[0].zmax == 300
    assert list(figure.data[0].z[0]) == [300.0, 0.0]
    assert len(figure.data[0].colorscale) > 4


def test_coincident_heatmap_outlines_render_both_colours_to_png():
    assert HEATMAP_COLOR_LARGEST_EXCESS == "#FF0000"
    panel = _aggregate(
        _screened(
            [
                ("C1", "MM_A", 0.020, 200.0, 1, "AG"),
                ("C2", "MM_A", 0.020, 50.0, 2, "AB"),
            ]
        )
    )[0]
    figure = build_ic_heatmap_figure(panel, voltage=66, measurement="LG", withstand="SDPF")
    image = Image.open(BytesIO(figure.to_image(format="png"))).convert("RGB")
    pixels = np.asarray(image)
    blue = np.frombuffer(bytes.fromhex(HEATMAP_COLOR_GOVERNING[1:]), dtype=np.uint8)
    red = np.frombuffer(bytes.fromhex(HEATMAP_COLOR_LARGEST_EXCESS[1:]), dtype=np.uint8)
    blue_y, blue_x = np.where(np.all(pixels == blue, axis=2))
    red_y, red_x = np.where(np.all(pixels == red, axis=2))
    assert blue_x.size and red_x.size
    assert max(blue_x.min(), red_x.min()) <= min(blue_x.max(), red_x.max())
    assert max(blue_y.min(), red_y.min()) <= min(blue_y.max(), red_y.max())


def test_highest_incidence_and_largest_limit_excess_mark_different_mm_cells():
    limits = pd.concat(
        [_limits("MM_A"), _limits("MM_B")],
        ignore_index=True,
    )
    run_rows = []
    for mm_id, exceedance_runs, peak in (("MM_A", range(1, 6), 142.0), ("MM_B", (1,), 180.0)):
        for run in range(1, 11):
            value = peak if run in exceedance_runs else 50.0
            run_rows.append(
                {
                    "Case": "C1",
                    "Run": run,
                    "Fault_type": "AG",
                    "MM_ID": mm_id,
                    "LG_SFO_kV_peak": value,
                    "LG_TOV_kV_peak": value,
                    "LL_SFO_kV_peak": value,
                    "LL_TOV_kV_peak": value,
                }
            )
    screening = screen_run_peak_data(pd.DataFrame(run_rows), limits, "LG", "SDPF")
    panel = _aggregate(
        screening,
        dimensions=pd.DataFrame({"Case": ["C1"]}),
        y_axis="MM element",
        run_axes=("Run", "Recorded fault type"),
        observation_label="Eligible run/MM observations",
        run_resolved=True,
    )[0]
    cells = panel.cells.set_index("Y")
    assert cells.loc["MM_A", "Actual withstand (%)"] == 50.0
    assert cells.loc["MM_B", "Actual withstand (%)"] == 10.0
    assert cells.loc["MM_A", "Governing cell"]
    assert not cells.loc["MM_A", "Largest limit excess cell"]
    assert cells.loc["MM_B", "Largest limit excess cell"]
    assert not cells.loc["MM_B", "Governing cell"]

    figure = build_ic_heatmap_figure(panel, voltage=66, measurement="LG", withstand="SDPF")
    governing = next(shape for shape in figure.layout.shapes if shape.name == "governing-cell")
    largest = next(shape for shape in figure.layout.shapes if shape.name == "largest-limit-excess-cell")
    assert (governing.x0, governing.y0) == (-0.5, -0.5)
    assert (largest.x0, largest.y0) == (-0.5, 0.5)
    assert governing.x1 - governing.x0 == largest.x1 - largest.x0 == 1
    assert governing.y1 - governing.y0 == largest.y1 - largest.y0 == 1


def test_heatmap_png_footer_uses_solid_blue_and_dashed_red_keys():
    panel = _aggregate(
        _screened([("C1", "MM_A", 0.020, 200.0, 1, "AG")])
    )[0]
    source = BytesIO()
    Image.new("RGB", (800, 80), "white").save(source, format="PNG")
    exported = _append_heatmap_legend_footer(
        source.getvalue(), panel, left_margin=20, right_margin=20
    )
    pixels = np.asarray(Image.open(BytesIO(exported)).convert("RGB"))
    blue = np.frombuffer(bytes.fromhex(HEATMAP_COLOR_GOVERNING[1:]), dtype=np.uint8)
    red = np.frombuffer(bytes.fromhex(HEATMAP_COLOR_LARGEST_EXCESS[1:]), dtype=np.uint8)
    blue_y, blue_x = np.where(np.all(pixels[80:] == blue, axis=2))
    red_y, red_x = np.where(np.all(pixels[80:] == red, axis=2))
    assert blue_x.size and red_x.size
    assert (blue_x.max() - blue_x.min(), blue_y.max() - blue_y.min()) == (
        red_x.max() - red_x.min(),
        red_y.max() - red_y.min(),
    )

    def run_count(indices):
        return 1 + int(np.count_nonzero(np.diff(np.sort(indices)) > 1))

    blue_top = blue_y.min() + 80
    red_top = red_y.min() + 80
    blue_row = np.where(np.all(pixels[blue_top] == blue, axis=1))[0]
    red_row = np.where(np.all(pixels[red_top] == red, axis=1))[0]
    assert run_count(blue_row) == 1
    assert run_count(red_row) > 1


def test_largest_limit_excess_falls_back_to_safety_only_violations():
    limits = pd.concat(
        [_limits("MM_A"), _limits("MM_B")],
        ignore_index=True,
    )
    run_rows = []
    for mm_id, exceedance_runs, peak in (("MM_A", range(1, 6), 130.0), ("MM_B", (1,), 140.0)):
        for run in range(1, 11):
            value = peak if run in exceedance_runs else 50.0
            run_rows.append(
                {
                    "Case": "C1",
                    "Run": run,
                    "Fault_type": "AG",
                    "MM_ID": mm_id,
                    "LG_SFO_kV_peak": value,
                    "LG_TOV_kV_peak": value,
                    "LL_SFO_kV_peak": value,
                    "LL_TOV_kV_peak": value,
                }
            )
    screening = screen_run_peak_data(pd.DataFrame(run_rows), limits, "LG", "SDPF")
    panel = _aggregate(
        screening,
        dimensions=pd.DataFrame({"Case": ["C1"]}),
        y_axis="MM element",
        run_axes=("Run", "Recorded fault type"),
        observation_label="Eligible run/MM observations",
        run_resolved=True,
    )[0]
    cells = panel.cells.set_index("Y")
    assert cells["Actual withstand exceedances"].sum() == 0
    assert cells.loc["MM_A", "Governing cell"]
    assert cells.loc["MM_B", "Largest limit excess cell"]


def test_heatmap_colour_encodes_its_own_incidence_percent():
    limits = pd.concat([_limits(f"MM_{letter}") for letter in "ABCDEF"], ignore_index=True)
    run_rows = []
    safety_run_counts = {
        "MM_A": 21,
        "MM_B": 7,
        "MM_C": 7,
        "MM_D": 21,
        "MM_E": 21,
        "MM_F": 21,
    }
    actual_runs = {
        "MM_A": 1,
        "MM_B": 1,
        "MM_C": 0,
        "MM_D": 0,
        "MM_E": 7,
        "MM_F": 21,
    }
    for mm_id in safety_run_counts:
        for run in range(1, 51):
            if run <= actual_runs[mm_id]:
                value = 150.0
            elif run <= safety_run_counts[mm_id]:
                value = 130.0
            else:
                value = 50.0
            run_rows.append(
                {
                    "Case": "C1",
                    "Run": run,
                    "Fault_type": "AG",
                    "MM_ID": mm_id,
                    "LG_SFO_kV_peak": value,
                    "LG_TOV_kV_peak": value,
                    "LL_SFO_kV_peak": value,
                    "LL_TOV_kV_peak": value,
                }
            )
    screening = screen_run_peak_data(pd.DataFrame(run_rows), limits, "LG", "SDPF")
    panel = _aggregate(
        screening,
        dimensions=pd.DataFrame({"Case": ["C1"]}),
        y_axis="MM element",
        run_axes=("Run", "Recorded fault type"),
        observation_label="Eligible run/MM observations",
        run_resolved=True,
    )[0]
    cells = panel.cells.set_index("Y")
    assert cells.loc["MM_A", "Safety threshold (%)"] == 42.0
    assert cells.loc["MM_B", "Safety threshold (%)"] == 14.0
    assert cells.loc["MM_A", "Heatmap value"] == cells.loc["MM_B", "Heatmap value"] == 202.0
    assert cells.loc["MM_C", "Heatmap value"] == 114.0
    assert cells.loc["MM_D", "Heatmap value"] == 142.0
    assert cells.loc["MM_E", "Actual withstand (%)"] == 14.0
    assert cells.loc["MM_F", "Actual withstand (%)"] == 42.0
    assert cells.loc["MM_E", "Safety threshold (%)"] == cells.loc["MM_F", "Safety threshold (%)"] == 42.0
    assert cells.loc["MM_E", "Heatmap value"] == 214.0
    assert cells.loc["MM_F", "Heatmap value"] == 242.0

    figure = build_ic_heatmap_figure(panel, voltage=66, measurement="LG", withstand="SDPF")
    heatmap = figure.data[0]

    def rgb_at(value):
        position = (value - heatmap.zmin) / (heatmap.zmax - heatmap.zmin)
        scale = list(heatmap.colorscale)
        upper = next(index for index, (stop, _) in enumerate(scale) if stop >= position)
        lower = max(upper - 1, 0)
        lower_stop, lower_colour = scale[lower]
        upper_stop, upper_colour = scale[upper]
        fraction = (position - lower_stop) / (upper_stop - lower_stop)
        lower_rgb = tuple(int(lower_colour[index : index + 2], 16) for index in (1, 3, 5))
        upper_rgb = tuple(int(upper_colour[index : index + 2], 16) for index in (1, 3, 5))
        return tuple(
            round(lower + (upper - lower) * fraction)
            for lower, upper in zip(lower_rgb, upper_rgb)
        )

    safety_14 = rgb_at(114.0)
    safety_42 = rgb_at(142.0)
    actual_14 = rgb_at(214.0)
    actual_42 = rgb_at(242.0)
    assert all(darker < lighter for darker, lighter in zip(safety_42, safety_14))
    assert all(darker < lighter for darker, lighter in zip(actual_42, actual_14))
    assert sum(abs(darker - lighter) for darker, lighter in zip(actual_42, actual_14)) > sum(
        abs(darker - lighter) for darker, lighter in zip(rgb_at(204.0), rgb_at(202.0))
    )


def test_heatmap_hover_omits_unavailable_run_and_fault_and_names_siwl_limit():
    screening = _screened(
        [("C1", "MM_A", 0.004, 260.0, None, None)],
        withstand="SIWL",
    )
    panel = _aggregate(screening)[0]
    figure = build_ic_heatmap_figure(
        panel,
        voltage=66,
        measurement="LG",
        withstand="SIWL",
    )

    tooltip = figure.data[0].customdata[0][0][0]
    assert "Actual limit: 1/1 · Safety threshold: 1/1" in tooltip
    assert "Worst: Case C1 · MM_A" in tooltip
    assert "260 kV peak · 10 kV above the SIWL limit (250 kV peak)" in tooltip
    assert not any(value in tooltip for value in ("Column:", "Row:", "Fault:", "Run", "rank"))


def test_pooled_token_hover_keeps_case_scope_and_uses_actual_axis_labels():
    cases = ["C1_F01", "C1_F02", "C3_F01"]
    dimensions, names, positions, _ = case_name_dimensions(cases)
    c_dimension = next(name for name in names if name.casefold() == "c")
    screening = _screened(
        [(case, mm_id, 0.020, 260.0, 1, "AG") for case in cases for mm_id in ("MM_A", "MM_B")],
        mm_blocks=pd.concat([_limits("MM_A"), _limits("MM_B")], ignore_index=True),
    )
    panel = _aggregate(
        screening,
        dimensions=dimensions,
        y_axis=c_dimension,
        x_axis=next(name for name in names if name.casefold() == "f"),
        group_x_by=None,
        dimension_positions=positions,
    )[0]
    row_index = panel.row_labels.index("C1")
    column_index = panel.column_labels.index("F01")
    assert panel.cells.loc[
        panel.cells["row_index"].eq(row_index) & panel.cells["column_index"].eq(column_index),
        "Eligible Case × MM envelopes",
    ].iloc[0] == 2
    figure = build_ic_heatmap_figure(
        panel,
        voltage=66,
        measurement="LG",
        withstand="SDPF",
    )

    tooltip = figure.data[0].customdata[row_index][column_index][0]
    assert "Case token C: C1" in tooltip
    assert "Case token F: F01" in tooltip
    assert "Worst: Case C1_F01 · MM_A · Fault: AG (Run 1)" in tooltip
    assert "Row:" not in tooltip and "Column:" not in tooltip


def test_pooled_fault_and_run_axes_keep_recorded_fault_run_pair_once():
    source = _run_peak_source().copy()
    source["Run"] = source["Run"].map({1: 4, 2: 5, 3: 6})
    screening = screen_run_peak_data(
        source,
        pd.concat([_limits("MM_A"), _limits("MM_B")], ignore_index=True),
        "LG",
        "SDPF",
    )
    dimensions, names, positions, _ = case_name_dimensions(["C1_F01", "C2_F01"])
    c_dimension = next(name for name in names if name.casefold() == "c")

    for y_axis, row_label, denominator in (
        ("Recorded fault type", "AG", 4),
        ("Run", "4", 2),
    ):
        panel = _aggregate(
            screening,
            dimensions=dimensions,
            y_axis=y_axis,
            x_axis="Case",
            group_x_by=c_dimension,
            dimension_positions=positions,
            run_axes=("Run", "Recorded fault type"),
            observation_label="Eligible run/MM observations",
            run_resolved=True,
        )[0]
        row_index = panel.row_labels.index(row_label)
        figure = build_ic_heatmap_figure(
            panel,
            voltage=66,
            measurement="LG",
            withstand="SDPF",
        )

        tooltip = figure.data[0].customdata[row_index][0][0]
        assert f"Actual limit: {2 if y_axis == 'Recorded fault type' else 1}/{denominator}" in tooltip
        assert "Group C: C1" in tooltip
        assert "Worst: Case C1_F01 · MM_A · Fault: AG (Run 4)" in tooltip
        assert tooltip.count("Fault: AG (Run 4)") == 1
        assert "Fault type:" not in tooltip and "Run:" not in tooltip
        assert "Row:" not in tooltip and "Column:" not in tooltip


def test_unclassified_fault_axis_stays_visible_without_inventing_fault_detail():
    source = _run_peak_source().drop(columns="Fault_type")
    screening = screen_run_peak_data(source, _limits(), "LG", "SDPF")
    panel = _aggregate(
        screening,
        y_axis="Recorded fault type",
        run_axes=("Run", "Recorded fault type"),
        observation_label="Eligible run/MM observations",
        run_resolved=True,
    )[0]
    row_index = panel.row_labels.index("Unclassified")
    figure = build_ic_heatmap_figure(
        panel,
        voltage=66,
        measurement="LG",
        withstand="SDPF",
    )

    tooltip = figure.data[0].customdata[row_index][0][0]
    assert "Fault type: Unclassified" in tooltip
    assert "Worst: Case C1_F01 · MM_A · Run 1" in tooltip
    assert "Fault: Unclassified" not in tooltip


def test_small_positive_limit_excess_is_not_rounded_to_zero():
    limits = _limits(sdpf_lg=100.0 / np.sqrt(2))
    source = pd.DataFrame(
        [
            {
                "Case": "C1_F01",
                "Run": 4,
                "Fault_type": "AG",
                "MM_ID": "MM_A",
                "LG_SFO_kV_peak": 80.0,
                "LG_TOV_kV_peak": 100.001,
                "LL_SFO_kV_peak": 80.0,
                "LL_TOV_kV_peak": 80.0,
            }
        ]
    )
    screening = screen_run_peak_data(source, limits, "LG", "SDPF")
    panel = _aggregate(
        screening,
        run_axes=("Run", "Recorded fault type"),
        observation_label="Eligible run/MM observations",
        run_resolved=True,
    )[0]
    figure = build_ic_heatmap_figure(
        panel,
        voltage=66,
        measurement="LG",
        withstand="SDPF",
    )

    tooltip = figure.data[0].customdata[0][0][0]
    assert "100 kV peak · &lt;0.1 kV above the SDPF limit (100 kV peak)" in tooltip
    assert "0 kV above" not in tooltip


def test_grouped_heatmap_shows_c_values_above_columns_and_a_spacer_between_groups():
    cases = ["C1_F01", "C1_F02", "C3_F01", "C4_F01"]
    dimensions, names, positions, _ = case_name_dimensions(cases)
    c_dimension = next(name for name in names if name.casefold() == "c")
    screening = _screened(
        [(case, "MM_A", 0.020, 50.0, index + 1, "AG") for index, case in enumerate(cases)]
    )
    panel = _aggregate(
        screening,
        dimensions=dimensions,
        y_axis="MM element",
        x_axis="Case",
        group_x_by=c_dimension,
        dimension_positions=positions,
    )[0]
    figure = build_ic_heatmap_figure(
        panel,
        voltage=66,
        measurement="LG",
        withstand="SDPF",
    )

    annotations = list(figure.layout.annotations)
    assert [annotation.text for annotation in annotations] == ["C1", "C3", "C4"]
    assert all(annotation.yref == "paper" for annotation in annotations)
    assert all(annotation.yanchor == "bottom" for annotation in annotations)
    assert figure.layout.margin.t >= 145
    assert figure.layout.yaxis.autorange is False
    assert figure.layout.yaxis.range == (len(panel.row_labels) - 0.5, -0.5)
    assert panel.column_groups == ("C1", "C1", "C3", "C4")
    white_gaps = [
        shape for shape in figure.layout.shapes
        if shape.type == "rect" and shape.fillcolor == "white"
    ]
    assert len(white_gaps) == 2
    assert white_gaps[0].yref == "y"
    assert white_gaps[0].x1 - white_gaps[0].x0 == pytest.approx(0.12)


def test_case_token_axes_show_pooled_mm_envelope_percentages():
    cases = ["C1_F01", "C1_F02", "C3_F01"]
    mm_ids = ["MM_A", "MM_B", "MM_C"]
    mm_blocks = pd.concat([_limits(mm_id) for mm_id in mm_ids], ignore_index=True)
    rows = [
        ("C1_F01", "MM_A", 0.020, 200.0, 1, "AG"),
        ("C1_F01", "MM_B", 0.020, 130.0, 1, "AG"),
        ("C1_F01", "MM_C", 0.020, 50.0, 1, "AG"),
        ("C1_F02", "MM_A", 0.020, 130.0, 1, "AG"),
        ("C1_F02", "MM_B", 0.020, 50.0, 1, "AG"),
        ("C1_F02", "MM_C", 0.020, 50.0, 1, "AG"),
        ("C3_F01", "MM_A", 0.020, 50.0, 1, "AG"),
        ("C3_F01", "MM_B", 0.020, 50.0, 1, "AG"),
        ("C3_F01", "MM_C", 0.020, 50.0, 1, "AG"),
    ]
    screening = _screened(rows, mm_blocks=mm_blocks)
    dimensions, names, positions, _ = case_name_dimensions(cases)
    c_dimension = next(name for name in names if name.casefold() == "c")
    f_dimension = next(name for name in names if name.casefold() == "f")
    panel = _aggregate(
        screening,
        dimensions=dimensions,
        y_axis=c_dimension,
        x_axis=f_dimension,
        dimension_positions=positions,
    )[0]
    cell = panel.cells.loc[panel.cells["Y"].eq("C1") & panel.cells["X"].eq("F01")].iloc[0]
    assert cell["Eligible Case × MM envelopes"] == 3
    assert cell["Actual withstand exceedances"] == 1
    assert cell["Safety-threshold exceedances"] == 2
    assert cell["Actual withstand (%)"] == pytest.approx(100 / 3)
    assert cell["Safety threshold (%)"] == pytest.approx(200 / 3)
    assert "denominator: eligible Case × MM envelopes" in _heatmap_footer_note(panel)
    safety_only_cell = panel.cells.loc[
        panel.cells["Y"].eq("C1") & panel.cells["X"].eq("F02")
    ].iloc[0]
    assert safety_only_cell["Actual withstand (%)"] == 0
    assert safety_only_cell["Safety threshold (%)"] == pytest.approx(100 / 3)

    figure = build_ic_heatmap_figure(
        panel,
        voltage=66,
        measurement="LG",
        withstand="SDPF",
    )
    labels = [
        label
        for trace in figure.data
        if trace.type == "scatter" and trace.mode == "text"
        for x, y, label in zip(trace.x, trace.y, trace.text)
        if (x, y) == (0, 0)
    ]
    assert labels == ["33.3%<br>66.7%"]
    assert figure.layout.yaxis.autorange is False
    assert figure.layout.yaxis.range == (len(panel.row_labels) - 0.5, -0.5)
    assert list(figure.data[0].z[0]) == pytest.approx([200 + 100 / 3, 100 + 100 / 3])
    assert figure.data[0].z[1][0] == 0
    assert figure.data[0].z[1][1] == -1
    report_figure = build_ic_heatmap_figure(
        panel,
        voltage=66,
        measurement="LG",
        withstand="SDPF",
    )
    assert report_figure.layout.margin == figure.layout.margin
    assert report_figure.layout.height == figure.layout.height
    assert report_figure.layout.yaxis.range == figure.layout.yaxis.range


def test_heatmap_zip_contains_only_displayed_panels_and_splits_large_matrices(monkeypatch):
    import plotly.graph_objects as go
    from PIL import Image

    rendered_figures = []
    rendered_scales = []

    def fake_to_image(self, **kwargs):
        rendered_figures.append(self)
        scale = kwargs["scale"]
        rendered_scales.append(scale)
        image = Image.new(
            "RGB",
            (kwargs["width"] * scale, kwargs["height"] * scale),
            "white",
        )
        output = BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()

    monkeypatch.setattr(go.Figure, "to_image", fake_to_image)
    rows = [
        (f"C{index}_S{index % 2 + 1}", "MM_A", 0.020, 50.0, index, "AG")
        for index in range(100)
    ]
    screening = _screened(rows)
    dimensions, names, positions, _ = case_name_dimensions([row[0] for row in rows])
    c_dimension = next(name for name in names if name.casefold() == "c")
    s_dimension = next(name for name in names if name.casefold() == "s")
    panels = _aggregate(
        screening,
        dimensions=dimensions,
        x_axis=c_dimension,
        split_by=s_dimension,
        split_values=["S1"],
        dimension_positions=positions,
    )
    page_figure = build_ic_heatmap_figure(
        panels[0], voltage=66, measurement="LG", withstand="SDPF"
    )
    output = export_ic_heatmap_charts_zip(
        panels,
        voltage=66,
        measurement="LG",
        withstand="SDPF",
        provenance_note=(
            "Export provenance unverified.\n"
            "Run-peaks check: Envelope peaks match (4/4 representative points)."
        ),
    )
    with ZipFile(BytesIO(output)) as archive:
        names = archive.namelist()
        image_names = [name for name in names if name.endswith(".png")]
        assert len(image_names) > 1
        assert len(image_names) == len(rendered_figures) == len(rendered_scales)
        assert archive.read("ExportProvenance.txt").decode("utf-8") == (
            "Export provenance unverified.\n"
            "Run-peaks check: Envelope peaks match (4/4 representative points).\n"
        )
        assert rendered_scales == [PNG_EXPORT_SCALE] * len(image_names)
        assert all(name.startswith(f"66kV_SDPF_LG_{s_dimension}_S1_part_") for name in image_names)
        for index, name in enumerate(image_names):
            with Image.open(BytesIO(archive.read(name))) as exported:
                figure = rendered_figures[index]
                assert exported.size == (
                    figure.layout.width * PNG_EXPORT_SCALE,
                    (figure.layout.height + HEATMAP_PNG_FOOTER_HEIGHT)
                    * PNG_EXPORT_SCALE,
                )
        exported = Image.open(BytesIO(archive.read(names[0])))
        governing_rgb = tuple(bytes.fromhex(HEATMAP_COLOR_GOVERNING[1:]))
        largest_rgb = tuple(bytes.fromhex(HEATMAP_COLOR_LARGEST_EXCESS[1:]))
        assert np.any(np.all(np.asarray(exported) == governing_rgb, axis=2))
        assert np.any(np.all(np.asarray(exported) == largest_rgb, axis=2))
    assert rendered_figures
    assert all(
        figure.layout.margin == page_figure.layout.margin
        and figure.layout.height == page_figure.layout.height
        for figure in rendered_figures
    )


def test_existing_workbook_export_accepts_heatmap_result_sheets():
    from openpyxl import load_workbook

    output = export_xlsx_bytes(
        pd.DataFrame(),
        pd.DataFrame(),
        pd.DataFrame(),
        pd.DataFrame(),
        {"View": "IC Heatmaps", "Measurement": "LG"},
        additional_sheets={
            "IC screening": pd.DataFrame([{"Case": "C1", "MM_ID": "MM_A"}]),
            "IC exclusions": pd.DataFrame([{"Exclusion reason": "missing source pair"}]),
        },
    )
    workbook = load_workbook(BytesIO(output), read_only=True, data_only=True)
    try:
        assert {"IC screening", "IC exclusions"}.issubset(workbook.sheetnames)
        assert list(workbook["IC screening"].values)[1] == ("C1", "MM_A")
        assert list(workbook["IC exclusions"].values)[1][0] == "missing source pair"
    finally:
        workbook.close()


def test_fault_metadata_absence_is_explicitly_reported():
    screening = _screened([("C1", "MM_A", 0.020, 50.0, 1, None)])
    assert not screening.has_fault_metadata
    assert screening.eligible.iloc[0]["Fault types seen"] == ("Unclassified",)
