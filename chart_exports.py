"""Fixed-size report chart export helpers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from io import BytesIO
from math import ceil
import re
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import plotly.graph_objects as go

from ic_heatmaps import ICHeatmapPanel
from plots import _legend_column_layout, build_ic_heatmap_figure


REPORT_PNG_WIDTH = 1800
REPORT_PNG_HEIGHT = 1050
REPORT_LEGEND_ROW_HEIGHT = 36
REPORT_LEGEND_MAX_ROWS = 9
REPORT_LEGEND_TOP_OFFSET = 120
REPORT_LEGEND_BOTTOM_PADDING = 20
REPORT_MARGIN_LEFT = 110
REPORT_MARGIN_RIGHT = 40
REPORT_MARGIN_TOP = 75
HEATMAP_PNG_MAX_WIDTH = 2400
HEATMAP_PNG_MAX_HEIGHT = 2000


def prepare_report_figure(figure: go.Figure, include_curve_legend: bool) -> go.Figure:
    """Clone an app figure and fit it to the fixed report layout."""
    report = go.Figure(figure.to_plotly_json())
    for trace in report.data:
        if (trace.legendrank or 0) < 1000 and not include_curve_legend:
            trace.showlegend = False
        elif trace.showlegend is not False:
            # App figures split envelope and limit labels into two legends.
            # Report exports use one legend so it can be placed reliably below
            # the chart at the fixed page size.
            trace.legend = "legend"

    curve_labels = [
        trace.name
        for trace in report.data
        if trace.showlegend is not False and (trace.legendrank or 0) < 1000
    ]
    limit_labels = [
        trace.name
        for trace in report.data
        if trace.showlegend is not False and (trace.legendrank or 0) >= 1000
    ]
    labels = curve_labels + limit_labels
    available_width = REPORT_PNG_WIDTH - REPORT_MARGIN_LEFT - REPORT_MARGIN_RIGHT
    columns, entry_width = _legend_column_layout(labels, available_width)
    legend_rows = ceil(len(labels) / columns) if labels else 0
    legend_height = (
        min(
            REPORT_LEGEND_ROW_HEIGHT * REPORT_LEGEND_MAX_ROWS,
            max(REPORT_LEGEND_ROW_HEIGHT, legend_rows * REPORT_LEGEND_ROW_HEIGHT),
        )
        if labels
        else 0
    )
    bottom_margin = (
        REPORT_LEGEND_TOP_OFFSET + legend_height + REPORT_LEGEND_BOTTOM_PADDING
        if labels
        else 60
    )
    plot_area_height = REPORT_PNG_HEIGHT - REPORT_MARGIN_TOP - bottom_margin
    legend = (
        {
            "orientation": "h",
            "x": 0,
            "xanchor": "left",
            "y": -REPORT_LEGEND_TOP_OFFSET / plot_area_height,
            "yanchor": "top",
            "font": {"size": 20},
            "groupclick": "togglegroup",
            "tracegroupgap": 0,
            "entrywidth": entry_width,
            "entrywidthmode": "pixels",
            "maxheight": max(REPORT_LEGEND_ROW_HEIGHT, legend_height),
        }
        if labels
        else None
    )
    report.update_layout(
        width=REPORT_PNG_WIDTH,
        height=REPORT_PNG_HEIGHT,
        margin={
            "l": REPORT_MARGIN_LEFT,
            "r": REPORT_MARGIN_RIGHT,
            "t": REPORT_MARGIN_TOP,
            "b": bottom_margin,
        },
        font={"family": "Arial, sans-serif", "size": 26, "color": "#1F2937"},
        title_font={"size": 30},
        legend=legend,
        legend2=None,
    )
    report.update_xaxes(tickfont={"size": 22}, title_font={"size": 24})
    report.update_yaxes(tickfont={"size": 22}, title_font={"size": 24})
    return report


def export_report_charts_zip(
    figures: Mapping[str, go.Figure],
    *,
    include_curve_legend: bool,
    filename_prefix: str,
) -> bytes:
    """Export fixed-size LG and LL PNGs in one download archive."""
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_STORED) as archive:
        for measurement in ("LG", "LL"):
            report = prepare_report_figure(figures[measurement], include_curve_legend)
            image_bytes = report.to_image(
                format="png",
                width=REPORT_PNG_WIDTH,
                height=REPORT_PNG_HEIGHT,
            )
            archive.writestr(f"{filename_prefix}_{measurement}.png", image_bytes)
    return output.getvalue()


def _filename_piece(value: object) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9.-]+", "_", str(value)).strip("_.")
    return cleaned or "none"


def _heatmap_continuations(panel: ICHeatmapPanel) -> list[tuple[ICHeatmapPanel, tuple[int, int] | None]]:
    max_label = max((len(label) for label in panel.column_labels), default=8)
    column_width = max(80, min(190, max_label * 8))
    columns_per_page = max(1, (HEATMAP_PNG_MAX_WIDTH - 240) // column_width)
    rows_per_page = max(1, (HEATMAP_PNG_MAX_HEIGHT - 310) // 48)
    row_starts = list(range(0, len(panel.row_labels), rows_per_page))
    column_starts = list(range(0, len(panel.column_labels), columns_per_page))
    page_count = len(row_starts) * len(column_starts)
    pages = []
    page_number = 0
    for row_start in row_starts:
        row_end = min(row_start + rows_per_page, len(panel.row_labels))
        selected_rows = list(range(row_start, row_end))
        for column_start in column_starts:
            column_end = min(column_start + columns_per_page, len(panel.column_labels))
            selected_columns = list(range(column_start, column_end))
            page_number += 1
            cells = panel.cells.loc[
                panel.cells["row_index"].isin(selected_rows)
                & panel.cells["column_index"].isin(selected_columns)
            ].copy()
            cells["row_index"] = cells["row_index"].map(
                {old: new for new, old in enumerate(selected_rows)}
            )
            cells["column_index"] = cells["column_index"].map(
                {old: new for new, old in enumerate(selected_columns)}
            )
            page = replace(
                panel,
                row_labels=tuple(panel.row_labels[index] for index in selected_rows),
                column_labels=tuple(panel.column_labels[index] for index in selected_columns),
                column_groups=tuple(panel.column_groups[index] for index in selected_columns),
                cells=cells,
            )
            continuation = (page_number, page_count) if page_count > 1 else None
            pages.append((page, continuation))
    return pages


def export_ic_heatmap_charts_zip(
    panels: list[ICHeatmapPanel],
    *,
    voltage: float,
    measurement: str,
    withstand: str,
    changeover_ms: float,
    safety_factor: float,
) -> bytes:
    """Render only the displayed IC heatmaps, splitting oversized matrices."""
    output = BytesIO()
    voltage_name = f"{voltage:g}".replace(".", "p")
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for panel in panels:
            stem = f"{voltage_name}kV_{withstand}_{measurement}"
            if panel.split_value is not None:
                stem += f"_{_filename_piece(panel.split_by)}_{_filename_piece(panel.split_value)}"
            parts = _heatmap_continuations(panel)
            for page, continuation in parts:
                filename = stem
                if continuation is not None:
                    filename += f"_part_{continuation[0]:02d}_of_{continuation[1]:02d}"
                figure = build_ic_heatmap_figure(
                    page,
                    voltage=voltage,
                    measurement=measurement,
                    withstand=withstand,
                    changeover_ms=changeover_ms,
                    safety_factor=safety_factor,
                    continuation=continuation,
                )
                image_bytes = figure.to_image(
                    format="png",
                    width=int(figure.layout.width),
                    height=int(figure.layout.height),
                )
                archive.writestr(f"{filename}.png", image_bytes)
    return output.getvalue()
