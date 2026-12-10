"""Plotly builders for detailed and pointwise maximum envelope views."""

from __future__ import annotations

import math
from hashlib import sha256
from html import escape

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.express as px

from limits import CHANGEOVER_S, ic_curve
from sa_data import SAData
from ic_heatmaps import (
    HEATMAP_COLOR_ACTUAL_HIGH,
    HEATMAP_COLOR_ACTUAL_LOW,
    HEATMAP_COLOR_GOVERNING,
    HEATMAP_COLOR_LARGEST_EXCESS,
    HEATMAP_COLOR_NO_DATA,
    HEATMAP_COLOR_NO_EXCEEDANCE,
    HEATMAP_COLOR_SAFETY_HIGH,
    HEATMAP_COLOR_SAFETY_LOW,
    HEATMAP_OUTLINE_WIDTH,
    HEATMAP_VALUE_ACTUAL_BASE,
    HEATMAP_VALUE_MAX,
    HEATMAP_VALUE_NO_DATA,
    HEATMAP_VALUE_NO_EXCEEDANCE,
    HEATMAP_VALUE_SAFETY_BASE,
    ICHeatmapPanel,
)


CASE_COLOURS = px.colors.qualitative.Safe
LINE_DASHES = ("solid", "dash", "dot", "dashdot", "longdash", "longdashdot")
SA_LINE_COLOURS = ("#0072B2", "#009E73", "#5E3C99", "#00A6A6", "#56B4E9", "#6A8E00")
SA_LINE_DASHES = ("dash", "dot", "dashdot", "longdash", "longdashdot", "solid")
LEGEND_REFERENCE_WIDTH = 1400
LEGEND_HORIZONTAL_MARGINS = 100
LEGEND_AVAILABLE_WIDTH = LEGEND_REFERENCE_WIDTH - LEGEND_HORIZONTAL_MARGINS
LEGEND_MAX_COLUMNS = 3
LEGEND_ITEM_GAP = 50
LEGEND_ROW_HEIGHT = 20
LEGEND_MAX_VISIBLE_ROWS = 9
LEGEND_MAX_HEIGHT = LEGEND_ROW_HEIGHT * LEGEND_MAX_VISIBLE_ROWS
LEGEND_LIMIT_MAX_HEIGHT = 80
LEGEND_TOP_OFFSET = 78
SUMMARY_LEGEND_TOP_OFFSET = 48
LEGEND_GAP = 18
LEGEND_BOTTOM_PADDING = 24
HEATMAP_BASE_WIDTH = 240
HEATMAP_ROW_HEIGHT = 48
HEATMAP_MIN_COLUMN_WIDTH = 80
HEATMAP_MAX_COLUMN_WIDTH = 190
HEATMAP_COLUMN_WIDTH_PER_CHARACTER = 8
HEATMAP_MIN_FIGURE_WIDTH = 900
HEATMAP_MIN_FIGURE_HEIGHT = 520
HEATMAP_TOP_MARGIN = 90
HEATMAP_GROUPED_TOP_MARGIN = 145
HEATMAP_PAGE_BOTTOM_MARGIN = 88
HEATMAP_COLOR_TRANSITION_EPSILON = 1e-6


def _mm_row_lookup(mm_blocks: pd.DataFrame | None) -> dict[str, pd.Series]:
    if mm_blocks is None or "Group" not in mm_blocks:
        return {}
    rows = mm_blocks.drop_duplicates("Group", keep="first")
    return {str(row["Group"]): row for _, row in rows.iterrows()}


def build_envelope_figure(
    data: pd.DataFrame,
    measurement: str,
    channel: str,
    mode: str,
    mm_blocks: pd.DataFrame | None,
    reference: str,
    show_ic: bool = True,
    sa_data: SAData | None = None,
    sa_by_mm: dict[str, list[str]] | None = None,
    uirevision: str = "",
    reference_mms: list[str] | None = None,
    envelope_source: str = "",
    mm_source: str = "",
    highlight_curve: tuple[str, str] | None = None,
    plot_container_width: int | None = None,
    show_sa: bool = True,
    x_range: tuple[float, float] | None = None,
) -> go.Figure:
    """Build one measurement figure. `data` is already filtered by the UI."""
    figure = go.Figure()
    is_summary = mode == "summary"
    if x_range is not None:
        x_range = tuple(sorted(map(float, x_range)))
    if data.empty:
        figure.update_layout(
            title=f"{measurement} representative envelope — no selected rows",
            xaxis_title="Envelope index (s)",
            yaxis_title="Voltage (kV peak)",
        )
        return _style_figure(figure, measurement, uirevision, plot_container_width, is_summary, x_range)

    mm_lookup = _mm_row_lookup(mm_blocks)
    all_x = np.sort(pd.to_numeric(data["Index_s"], errors="coerce").dropna().unique())
    if len(all_x) == 0:
        return _style_figure(figure, measurement, uirevision, plot_container_width, is_summary, x_range)

    if is_summary:
        custom = _customdata(data, channel, include_identity=True)
        figure.add_trace(
            go.Scatter(
                x=data["Index_s"],
                y=data["Voltage_kV_peak"],
                mode="lines",
                name="Maximum envelope",
                line={"color": "#17365D", "width": 2.7},
                legend="legend",
                showlegend=True,
                legendrank=10,
                customdata=custom,
                hovertemplate=_hover_template(channel, summary=True, source=envelope_source),
                legendgroup="summary",
            )
        )
    else:
        cases = data["Case"].astype(str)
        mms = data["MM_ID"].astype(str)
        case_values = sorted(cases.unique())
        mm_values = sorted(mms.unique())
        case_colours = {
            case: CASE_COLOURS[int(sha256(case.encode("utf-8")).hexdigest()[:8], 16) % len(CASE_COLOURS)]
            for case in case_values
        }
        mm_indices = {mm_id: index for index, mm_id in enumerate(mm_values)}
        phase_identity = f"MM_name_{channel[-1]}" if channel in {"Max_A", "Max_B", "Max_C"} else None
        curve_customdata = _curve_customdata(data, channel, phase_identity=phase_identity)
        groups = data.groupby([cases, mms], sort=True)
        for (case, mm_id), positions in groups.indices.items():
            group = data.iloc[positions]
            custom = curve_customdata[positions]
            is_highlighted = highlight_curve == (case, mm_id)
            figure.add_trace(
                go.Scatter(
                    x=group["Index_s"],
                    y=group["Voltage_kV_peak"],
                    mode="lines",
                    name=f"{case} · {mm_id}",
                    line={
                        "color": case_colours[case],
                        "width": 3.6 if is_highlighted else (1.8 if highlight_curve is None else 1.1),
                        "dash": LINE_DASHES[mm_indices[mm_id] % len(LINE_DASHES)],
                    },
                    opacity=1 if is_highlighted or highlight_curve is None else 0.2,
                    legendrank=10,
                    customdata=custom,
                    meta=[case, mm_id],
                    hovertemplate=_curve_hover_template(
                        channel, phase_identity, source=envelope_source
                    ),
                    legendgroup=f"{case}|{mm_id}",
                )
            )

    data_mms = sorted(data["MM_ID"].astype(str).unique()) if "MM_ID" in data else []
    selected_mms = sorted(reference_mms) if reference_mms is not None else data_mms
    if show_ic and mm_lookup:
        ic_colour = "#C2413B" if reference == "Withstand" else "#D28B00"
        ic_legend_added = False
        if is_summary:
            # The summary takes the IC reference from the MM that governs each
            # envelope point, so different MMs retain their independent limits.
            governing_mms = data.set_index("Index_s")["MM_ID"].astype(str)
            y = np.full(len(all_x), np.nan, dtype=float)
            for mm_id in governing_mms.unique():
                row = mm_lookup.get(mm_id)
                positions = np.flatnonzero(governing_mms.reindex(all_x).to_numpy() == mm_id)
                if row is None or not len(positions):
                    continue
                try:
                    y[positions] = ic_curve(row, measurement, all_x[positions], reference)
                except (KeyError, TypeError, ValueError):
                    continue
            figure.add_trace(
                go.Scatter(
                    x=all_x,
                    y=y,
                    mode="lines",
                    name=f"IC {reference}",
                    legend="legend2",
                    line={"color": ic_colour, "width": 1.8, "dash": "dash" if reference == "Safety margin" else "dot"},
                    legendrank=1000,
                    hovertemplate=(
                        f"IC {reference}<br>Index: %{{x:.4f}} s<br>Voltage: %{{y:.2f}} kV peak<br>"
                        "Reference follows the MM governing the envelope at this index.<br>"
                        f"Input workbook: {mm_source}<br>SDPF RMS → peak: ×√2; safety factor: 1.15<extra></extra>"
                    ),
                    legendgroup="ic|summary",
                )
            )
        else:
            xs = np.unique(np.r_[all_x, CHANGEOVER_S])
            xs = xs[(xs >= all_x.min()) & (xs <= all_x.max())]
            for mm_id in selected_mms:
                row = mm_lookup.get(mm_id)
                if row is None:
                    continue
                try:
                    y = ic_curve(row, measurement, xs, reference)
                except (KeyError, TypeError, ValueError):
                    continue
                un = row.get("Un", np.nan)
                figure.add_trace(
                    go.Scatter(
                        x=xs,
                        y=y,
                        mode="lines",
                        name=f"IC {reference}",
                        legend="legend2",
                        line={"color": ic_colour, "width": 1.8, "dash": "dash" if reference == "Safety margin" else "dot"},
                        showlegend=not ic_legend_added,
                        legendrank=1000,
                        hovertemplate=(
                            f"MM: {mm_id}<br>IC {reference}<br>Index: %{{x:.4f}} s<br>"
                            f"Voltage: %{{y:.2f}} kV peak<br>Un: {un} kV<br>Input workbook: {mm_source}<br>"
                            "SDPF RMS → peak: ×√2; safety factor: 1.15<extra></extra>"
                        ),
                        legendgroup=f"ic|{mm_id}",
                    )
                )
                ic_legend_added = True

    if show_sa and measurement == "LG" and sa_data is not None and sa_data.kind == "new" and sa_by_mm:
        curve_frame = sa_data.curves
        available_sa_ids = sorted(curve_frame["SA_ID"].dropna().astype(str).unique())
        sa_styles = {
            sa_id: (
                SA_LINE_COLOURS[index % len(SA_LINE_COLOURS)],
                SA_LINE_DASHES[(index + index // len(SA_LINE_COLOURS)) % len(SA_LINE_DASHES)],
            )
            for index, sa_id in enumerate(available_sa_ids)
        }
        curves_to_plot: set[str] = set()
        for mm_id, selected_sa_ids in sa_by_mm.items():
            if mm_id not in selected_mms:
                continue
            for sa_id in selected_sa_ids:
                curves_to_plot.add(str(sa_id))
        for sa_id in sorted(curves_to_plot):
            points = curve_frame.loc[curve_frame["SA_ID"].astype(str).eq(sa_id)].copy()
            if points.empty or not points["Voltage_kV_peak"].notna().any():
                continue
            points = points.sort_values("Duration_s", kind="stable")
            colour, dash = sa_styles[sa_id]
            figure.add_trace(
                go.Scatter(
                    x=points["Duration_s"],
                    y=points["Voltage_kV_peak"],
                    mode="lines",
                    connectgaps=False,
                    name=sa_id,
                    legend="legend2",
                    line={"color": colour, "width": 1.8, "dash": dash},
                    showlegend=True,
                    legendrank=2000,
                    hovertemplate=(
                        f"SA ID: {sa_id}<br>Source duration: %{{x:.3f}} s<br>"
                        "Source voltage: %{y:.2f} kV peak<extra></extra>"
                    ),
                    legendgroup=f"sa|{sa_id}",
                )
            )

    title = f"{measurement} representative envelope — {channel}"
    if is_summary:
        title = f"Maximum selected {measurement} representative envelope"
    figure.update_layout(
        title={"text": title, "x": 0.01, "xanchor": "left"},
        xaxis_title="Envelope index (s)",
        yaxis_title="Voltage (kV peak)",
        hovermode="closest",
        uirevision=uirevision,
    )
    return _style_figure(figure, measurement, uirevision, plot_container_width, is_summary, x_range)


def _hover_text(value: object, decimals: int | None = None) -> str:
    if pd.isna(value):
        return "—"
    if decimals is not None:
        return f"{float(value):.{decimals}f}"
    return str(value)


def _heatmap_hover_value(value: object) -> str | None:
    if value is None or pd.isna(value):
        return None
    return escape(str(value), quote=False)


def _heatmap_hover_number(value: object) -> str:
    number = float(value)
    return f"{number:.1f}".rstrip("0").rstrip(".")


def _heatmap_column_width(labels: tuple[str, ...]) -> int:
    max_label_length = max((len(label) for label in labels), default=8)
    return max(
        HEATMAP_MIN_COLUMN_WIDTH,
        min(
            HEATMAP_MAX_COLUMN_WIDTH,
            max_label_length * HEATMAP_COLUMN_WIDTH_PER_CHARACTER,
        ),
    )


def _heatmap_color_position(value: float) -> float:
    return (
        (value - HEATMAP_VALUE_NO_DATA)
        / (HEATMAP_VALUE_MAX - HEATMAP_VALUE_NO_DATA)
    )


def _heatmap_margins(panel: ICHeatmapPanel) -> tuple[int, int]:
    top = HEATMAP_GROUPED_TOP_MARGIN if panel.group_x_by else HEATMAP_TOP_MARGIN
    return top, HEATMAP_PAGE_BOTTOM_MARGIN


def _heatmap_cell_outline(
    row_index: int,
    column_index: int,
    *,
    name: str,
    colour: str,
    dash: str,
) -> dict[str, object]:
    return {
        "type": "rect",
        "name": name,
        "xref": "x",
        "yref": "y",
        "x0": column_index - 0.5,
        "x1": column_index + 0.5,
        "y0": row_index - 0.5,
        "y1": row_index + 0.5,
        "line": {"color": colour, "width": HEATMAP_OUTLINE_WIDTH, "dash": dash},
        "fillcolor": "rgba(0,0,0,0)",
        "layer": "above",
    }


def _heatmap_base_height(panel: ICHeatmapPanel) -> int:
    top, bottom = _heatmap_margins(panel)
    return top + bottom


def _heatmap_axis_identity(
    panel: ICHeatmapPanel, cell: dict[str, object]
) -> list[tuple[str, object, str | None]]:
    if panel.x_axis == "Case":
        axes = [("Case", cell.get("X"), "Case")]
    else:
        axes = [(f"Case token {panel.x_axis}", cell.get("X"), None)]
    if panel.y_axis is not None:
        if panel.y_axis == "MM element":
            axes.append(("MM element", cell.get("Y"), "MM_ID"))
        elif panel.y_axis == "Recorded fault type":
            axes.append(("Fault type", cell.get("Y"), "Recorded fault type"))
        elif panel.y_axis == "Run":
            axes.append(("Run", cell.get("Y"), "Run"))
        else:
            axes.append((f"Case token {panel.y_axis}", cell.get("Y"), None))
    if panel.group_x_by:
        axes.append((f"Group {panel.group_x_by}", cell.get("Group X"), None))
    if panel.split_by and panel.split_value is not None:
        axes.append((f"Split {panel.split_by}", panel.split_value, None))
    return axes


def _heatmap_cell_identity(
    panel: ICHeatmapPanel,
    cell: dict[str, object],
    *,
    breached: bool,
) -> list[str]:
    lines = []
    for label, raw_value, record_field in _heatmap_axis_identity(panel, cell):
        value = _heatmap_hover_value(raw_value)
        if value is None:
            continue
        if record_field:
            exact_record_identity = _heatmap_hover_value(cell.get(record_field)) == value
            if record_field == "Recorded fault type" and value.casefold() == "unclassified":
                exact_record_identity = False
        else:
            exact_record_identity = False
        if breached and exact_record_identity:
            continue
        lines.append(f"{escape(label, quote=False)}: {value}")
    return lines


def _heatmap_excess_number(value: float) -> str:
    if 0 < value < 0.05:
        return "&lt;0.1"
    return _heatmap_hover_number(value)


def _heatmap_cell_hover(
    panel: ICHeatmapPanel,
    cell: dict[str, object],
    *,
    denominator: int,
    actual_count: int,
    safety_count: int,
    withstand: str,
) -> str:
    breached = actual_count > 0 or safety_count > 0
    identity = _heatmap_cell_identity(
        panel,
        cell,
        breached=breached,
    )
    if denominator == 0:
        wording = "No assessed observations" if panel.assessment == "sustained" else "No eligible data"
        return "<br>".join([*identity, wording])

    lines = identity

    lines.append(
        f"Actual limit: {actual_count}/{denominator} · "
        f"Safety threshold: {safety_count}/{denominator}"
    )
    if not breached:
        return "<br>".join(lines)

    case = _heatmap_hover_value(cell.get("Case"))
    mm_id = _heatmap_hover_value(cell.get("MM_ID"))
    worst = []
    if case is not None:
        worst.append(f"Case {case}")
    if mm_id is not None:
        worst.append(mm_id)
    fault = _heatmap_hover_value(cell.get("Recorded fault type"))
    run = _heatmap_hover_value(cell.get("Run"))
    recorded_fault = fault is not None and fault.casefold() != "unclassified"
    if recorded_fault and run is not None:
        worst.append(f"Fault: {fault} (Run {run})")
    elif recorded_fault:
        worst.append(f"Fault: {fault}")
    elif run is not None:
        worst.append(f"Run {run}")
    if worst:
        lines.append("Worst: " + " · ".join(worst))

    voltage = float(cell["Envelope voltage (kV peak)"])
    if actual_count:
        limit = float(cell["Withstand reference (kV peak)"])
        limit_name = f"{withstand} limit"
    else:
        limit = float(cell["Safety threshold (kV peak)"])
        limit_name = f"{withstand} safety threshold"
    excess = voltage - limit
    lines.append(
        f"{_heatmap_hover_number(voltage)} kV peak · "
        f"{_heatmap_excess_number(excess)} kV above the {limit_name} "
        f"({_heatmap_hover_number(limit)} kV peak)"
    )
    if panel.assessment == "sustained":
        phase = _heatmap_hover_value(cell.get("Sustained phase"))
        start = cell.get("Episode start (s)")
        duration = cell.get("Episode duration (s)")
        lines.append(f"Episode: {phase} · {float(duration) * 1000:.3g} ms from {float(start):.6g} s")
    return "<br>".join(lines)


def build_ic_heatmap_figure(
    panel: ICHeatmapPanel,
    *,
    voltage: float,
    measurement: str,
    withstand: str,
    continuation: tuple[int, int] | None = None,
) -> go.Figure:
    """Build the shared interactive/report plot for one IC screening panel."""
    grid = panel.cells.sort_values(["row_index", "column_index"], kind="stable")
    row_count, column_count = len(panel.row_labels), len(panel.column_labels)
    denominator = grid[panel.observation_label].to_numpy(dtype=int)
    actual_count = grid["Actual withstand exceedances"].to_numpy(dtype=int)
    safety_count = grid["Safety-threshold exceedances"].to_numpy(dtype=int)
    heatmap_values = grid["Heatmap value"].to_numpy(dtype=float).reshape(
        row_count, column_count
    )
    x_values = list(range(column_count))
    y_values = list(range(row_count))
    custom = np.empty((row_count, column_count, 1), dtype=object)
    row_indexes = grid["row_index"].to_numpy(dtype=int)
    column_indexes = grid["column_index"].to_numpy(dtype=int)
    hover_columns = (
        "X", "Y", "Group X", "Case", "MM_ID", "Run", "Recorded fault type",
        "Envelope voltage (kV peak)", "Withstand reference (kV peak)",
        "Safety threshold (kV peak)", "Sustained phase", "Episode start (s)", "Episode duration (s)",
    )
    for position, (values, eligible_count, actual_exceedances, safety_exceedances) in enumerate(
        zip(
            grid.reindex(columns=hover_columns).itertuples(index=False, name=None),
            denominator,
            actual_count,
            safety_count,
        )
    ):
        custom[row_indexes[position], column_indexes[position], 0] = _heatmap_cell_hover(
            panel,
            dict(zip(hover_columns, values)),
            denominator=int(eligible_count),
            actual_count=int(actual_exceedances),
            safety_count=int(safety_exceedances),
            withstand=withstand,
        )
    max_label_length = max((len(label) for label in panel.column_labels), default=8)
    column_width = _heatmap_column_width(panel.column_labels)
    figure_width = max(
        HEATMAP_MIN_FIGURE_WIDTH,
        HEATMAP_BASE_WIDTH + column_count * column_width,
    )
    top_margin, bottom_margin = _heatmap_margins(panel)
    figure_height = max(
        HEATMAP_MIN_FIGURE_HEIGHT,
        top_margin + bottom_margin + row_count * HEATMAP_ROW_HEIGHT,
    )
    title = f"{voltage:g} kV · {withstand} · {measurement} · IC screening"
    if panel.assessment == "sustained":
        title = title.replace("IC screening", "Sustained SDPF (Analyser)")
    if panel.split_value is not None:
        title += f" · {panel.split_by} = {panel.split_value}"
    if continuation is not None:
        title += f" · Part {continuation[0]} of {continuation[1]}"

    figure = go.Figure(
        go.Heatmap(
            x=x_values,
            y=y_values,
            z=heatmap_values,
            customdata=custom,
            zmin=HEATMAP_VALUE_NO_DATA,
            zmax=HEATMAP_VALUE_MAX,
            colorscale=[
                [0.0, HEATMAP_COLOR_NO_DATA],
                [_heatmap_color_position(HEATMAP_VALUE_NO_EXCEEDANCE), HEATMAP_COLOR_NO_EXCEEDANCE],
                [_heatmap_color_position(HEATMAP_VALUE_SAFETY_BASE), HEATMAP_COLOR_NO_EXCEEDANCE],
                [
                    _heatmap_color_position(HEATMAP_VALUE_SAFETY_BASE)
                    + HEATMAP_COLOR_TRANSITION_EPSILON,
                    HEATMAP_COLOR_SAFETY_LOW,
                ],
                [_heatmap_color_position(HEATMAP_VALUE_ACTUAL_BASE), HEATMAP_COLOR_SAFETY_HIGH],
                [
                    _heatmap_color_position(HEATMAP_VALUE_ACTUAL_BASE)
                    + HEATMAP_COLOR_TRANSITION_EPSILON,
                    HEATMAP_COLOR_ACTUAL_LOW,
                ],
                [1.0, HEATMAP_COLOR_ACTUAL_HIGH],
            ],
            showscale=False,
            xgap=2,
            ygap=2,
            hovertemplate="%{customdata[0]}<extra></extra>",
        )
    )
    if panel.shows_cell_percentages:
        cell_text = grid["Cell text"].fillna("—").to_numpy(dtype=str).reshape(
            row_count, column_count
        )
        for actual_exceedance, colour in ((False, "#1F2937"), (True, "#FFFFFF")):
            selected_cells = np.argwhere(
                heatmap_values >= HEATMAP_VALUE_ACTUAL_BASE
                if actual_exceedance
                else heatmap_values < HEATMAP_VALUE_ACTUAL_BASE
            )
            if not len(selected_cells):
                continue
            figure.add_trace(
                go.Scatter(
                    x=selected_cells[:, 1],
                    y=selected_cells[:, 0],
                    mode="text",
                    text=[cell_text[row, column] for row, column in selected_cells],
                    textposition="middle center",
                    textfont={"size": 11, "color": colour},
                    showlegend=False,
                    hoverinfo="skip",
                )
            )
    group_annotations = []
    group_gaps = []
    group_boundaries = []
    if panel.group_x_by and panel.column_groups:
        start = 0
        while start < column_count:
            group_value = panel.column_groups[start]
            end = start + 1
            while end < column_count and panel.column_groups[end] == group_value:
                end += 1
            group_annotations.append(
                {
                    "x": (start + end - 1) / 2,
                    "y": 1.015,
                    "xref": "x",
                    "yref": "paper",
                    "text": str(group_value),
                    "xanchor": "center",
                    "yanchor": "bottom",
                    "showarrow": False,
                    "font": {"size": 13, "color": "#344054"},
                }
            )
            if end < column_count:
                boundary = end - 0.5
                group_gaps.append(
                    {
                        "type": "rect",
                        "xref": "x",
                        "yref": "y",
                        "x0": boundary - 0.06,
                        "x1": boundary + 0.06,
                        "y0": -0.5,
                        "y1": row_count - 0.5,
                        "line": {"width": 0},
                        "fillcolor": "white",
                        "layer": "above",
                    }
                )
                group_boundaries.append(
                    {
                        "type": "line",
                        "xref": "x",
                        "yref": "y",
                        "x0": boundary,
                        "x1": boundary,
                        "y0": -0.5,
                        "y1": row_count - 0.5,
                        "line": {"color": "#98A2B3", "width": 1, "dash": "dot"},
                    }
                )
            start = end

    governing_grid = grid["Governing cell"].fillna(False).to_numpy(dtype=bool).reshape(
        row_count, column_count
    )
    governing_outlines = [
        _heatmap_cell_outline(
            row_index,
            column_index,
            name="governing-cell",
            colour=HEATMAP_COLOR_GOVERNING,
            dash="solid",
        )
        for row_index, column_index in np.argwhere(governing_grid)
    ]
    largest_excess_grid = grid["Largest limit excess cell"].fillna(False).to_numpy(dtype=bool).reshape(
        row_count, column_count
    )
    largest_excess_outlines = [
        _heatmap_cell_outline(
            row_index,
            column_index,
            name="largest-limit-excess-cell",
            colour=HEATMAP_COLOR_LARGEST_EXCESS,
            dash="dash",
        )
        for row_index, column_index in np.argwhere(largest_excess_grid)
    ]

    split_text = f" · {panel.split_by} = {panel.split_value}" if panel.split_value is not None else ""
    left_margin = min(260, max(130, max((len(label) for label in panel.row_labels), default=0) * 7))
    figure.update_layout(
        title={"text": title, "x": 0.02, "xanchor": "left"},
        width=figure_width,
        height=figure_height,
        margin={
            "l": left_margin,
            "r": 30,
            "t": top_margin,
            "b": bottom_margin,
        },
        font={"family": "Arial, sans-serif", "size": 13, "color": "#1F2937"},
        plot_bgcolor="white",
        paper_bgcolor="white",
        showlegend=False,
        shapes=[*group_gaps, *group_boundaries, *governing_outlines, *largest_excess_outlines],
        annotations=group_annotations,
        uirevision=f"ic-heatmap|{voltage}|{withstand}|{measurement}{split_text}",
    )
    figure.update_xaxes(
        tickmode="array",
        tickvals=x_values,
        ticktext=list(panel.column_labels),
        tickangle=(
            0
            if max_label_length * HEATMAP_COLUMN_WIDTH_PER_CHARACTER <= column_width
            else -35
        ),
        title_text="Case" if panel.x_axis == "Case" else panel.x_axis,
        showgrid=False,
        zeroline=False,
        range=[-0.5, column_count - 0.5],
    )
    figure.update_yaxes(
        tickmode="array",
        tickvals=y_values,
        ticktext=list(panel.row_labels),
        autorange=False,
        title_text=panel.y_axis or "",
        showgrid=False,
        zeroline=False,
        range=[row_count - 0.5, -0.5],
    )
    return figure


def _customdata(
    frame: pd.DataFrame,
    channel: str,
    phase_identity: str | None = None,
    include_identity: bool = False,
) -> np.ndarray:
    columns: list[str] = []
    if "Case" in frame:
        columns.append("Case")
    if "MM_ID" in frame:
        columns.append("MM_ID")
    if phase_identity and phase_identity in frame:
        columns.append(phase_identity)
    if channel == "Max_all":
        columns.extend(column for column in ("Run", "Fault_type") if column in frame)
    if include_identity:
        columns.extend(column for column in ("Run", "Fault_type") if column in frame and column not in columns)
    return _string_customdata(frame, columns)


def _curve_customdata(
    frame: pd.DataFrame,
    channel: str,
    phase_identity: str | None = None,
) -> np.ndarray:
    """Keep only point-varying hover fields; case and MM are trace metadata."""
    columns = [phase_identity] if phase_identity and phase_identity in frame else []
    if channel == "Max_all":
        columns.extend(column for column in ("Run", "Fault_type") if column in frame)
    return _string_customdata(frame, columns)


def _string_customdata(frame: pd.DataFrame, columns: list[str]) -> np.ndarray:
    return frame[columns].astype(str).to_numpy() if columns else np.empty((len(frame), 0), dtype=str)


def _hover_template(channel: str, phase_identity: str | None = None, summary: bool = False, source: str = "") -> str:
    template = "Index: %{x:.4f} s<br>Voltage: %{y:.2f} kV peak"
    if summary:
        template = "Index: %{x:.4f} s<br>Selected maximum: %{y:.2f} kV peak"
    template += "<br>Case: %{customdata[0]}<br>MM: %{customdata[1]}" if not summary else "<br>Governing case: %{customdata[0]}<br>Governing MM: %{customdata[1]}"
    offset = 2
    if phase_identity:
        template += f"<br>{phase_identity}: %{{customdata[{offset}]}}"
        offset += 1
    if channel == "Max_all":
        template += f"<br>Governing Run: %{{customdata[{offset}]}}<br>Fault type: %{{customdata[{offset + 1}]}}"
    template += f"<br>Source: {source or 'selected envelope CSV'}<extra></extra>"
    return template


def _curve_hover_template(channel: str, phase_identity: str | None = None, source: str = "") -> str:
    template = (
        "Index: %{x:.4f} s<br>Voltage: %{y:.2f} kV peak"
        "<br>Case: %{meta[0]}<br>MM: %{meta[1]}"
    )
    offset = 0
    if phase_identity:
        template += f"<br>{phase_identity}: %{{customdata[{offset}]}}"
        offset += 1
    if channel == "Max_all":
        template += f"<br>Governing Run: %{{customdata[{offset}]}}<br>Fault type: %{{customdata[{offset + 1}]}}"
    template += f"<br>Source: {source or 'selected envelope CSV'}<extra></extra>"
    return template


def _legend_column_layout(
    labels: list[str], available_width: int = LEGEND_AVAILABLE_WIDTH
) -> tuple[int, float]:
    if not labels:
        return 1, max(0.0, available_width - LEGEND_ITEM_GAP)
    longest = max(map(len, labels))
    item_width = max(180.0, 45.0 + 7.0 * longest)
    columns = max(1, min(LEGEND_MAX_COLUMNS, len(labels), int(available_width // item_width)))
    entry_width = max(0.0, available_width / columns - LEGEND_ITEM_GAP)
    return columns, entry_width


def _style_figure(
    figure: go.Figure,
    measurement: str,
    uirevision: str,
    plot_container_width: int | None = None,
    is_summary: bool = False,
    x_range: tuple[float, float] | None = None,
) -> go.Figure:
    curve_labels = [trace.name for trace in figure.data if trace.showlegend is not False and trace.legendrank < 1000]
    limit_labels = [trace.name for trace in figure.data if trace.showlegend is not False and trace.legendrank >= 1000]
    all_labels = curve_labels + limit_labels
    container_width = plot_container_width or LEGEND_REFERENCE_WIDTH
    available_width = max(1, container_width - LEGEND_HORIZONTAL_MARGINS)
    columns, entry_width = _legend_column_layout(all_labels, available_width)
    curve_rows = math.ceil(len(curve_labels) / columns) if curve_labels else 0
    limit_rows = math.ceil(len(limit_labels) / columns) if limit_labels else 0
    plot_area_height = 460
    legend_top_offset = SUMMARY_LEGEND_TOP_OFFSET if is_summary else LEGEND_TOP_OFFSET
    curve_legend_height = min(LEGEND_MAX_HEIGHT, max(40, curve_rows * LEGEND_ROW_HEIGHT)) if curve_labels else 0
    limit_legend_height = min(LEGEND_LIMIT_MAX_HEIGHT, max(40, limit_rows * LEGEND_ROW_HEIGHT)) if limit_labels else 0
    bottom_margin = (
        legend_top_offset
        + curve_legend_height
        + (LEGEND_GAP + limit_legend_height if limit_labels else 0)
        + LEGEND_BOTTOM_PADDING
    )
    height = max(620, 66 + plot_area_height + bottom_margin)
    legend_style = {
        "orientation": "h",
        "x": 0,
        "xanchor": "left",
        "yanchor": "top",
        "font": {"size": 12},
        "groupclick": "togglegroup",
        "tracegroupgap": 0,
        "entrywidth": entry_width,
        "entrywidthmode": "pixels",
        "maxheight": max(40, curve_legend_height),
    }
    legend = {**legend_style, "y": -legend_top_offset / plot_area_height}
    legend2 = (
        {
            **legend_style,
            "maxheight": limit_legend_height,
            "y": -(legend_top_offset + curve_legend_height + LEGEND_GAP) / plot_area_height,
        }
        if limit_labels
        else None
    )
    figure.update_layout(
        template="plotly_white",
        width=container_width,
        height=height,
        margin={"l": 72, "r": 28, "t": 66, "b": bottom_margin},
        font={"family": "Arial, sans-serif", "size": 12, "color": "#1F2937"},
        paper_bgcolor="#FFFFFF",
        plot_bgcolor="#FFFFFF",
        legend=legend,
        legend2=legend2,
        uirevision=uirevision,
    )
    figure.update_xaxes(
        showgrid=True,
        gridcolor="#E5E7EB",
        zeroline=False,
        linecolor="#374151",
        tickfont={"color": "#1F2937"},
        title_font={"color": "#1F2937"},
    )
    if x_range is not None:
        figure.update_xaxes(uirevision=f"{uirevision}|xrange:{x_range[0]:.12g}:{x_range[1]:.12g}")
    if x_range is not None and x_range[0] < x_range[1]:
        figure.update_xaxes(range=list(x_range), autorange=False)
    figure.update_yaxes(
        showgrid=True,
        gridcolor="#E5E7EB",
        zeroline=False,
        linecolor="#374151",
        tickfont={"color": "#1F2937"},
        title_font={"color": "#1F2937"},
    )
    return figure
