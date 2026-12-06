"""Fixed-size report chart export helpers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from io import BytesIO
from math import ceil
import re
from textwrap import wrap
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import plotly.graph_objects as go
from PIL import Image, ImageDraw, ImageFont

from ic_heatmaps import (
    HEATMAP_COLOR_ACTUAL_HIGH,
    HEATMAP_COLOR_ACTUAL_LOW,
    HEATMAP_COLOR_GOVERNING,
    HEATMAP_COLOR_LARGEST_EXCESS,
    HEATMAP_COLOR_NO_DATA,
    HEATMAP_COLOR_NO_EXCEEDANCE,
    HEATMAP_COLOR_SAFETY_HIGH,
    HEATMAP_COLOR_SAFETY_LOW,
    HEATMAP_LABEL_HIGHEST_INCIDENCE,
    HEATMAP_LABEL_LARGEST_EXCESS,
    HEATMAP_OUTLINE_WIDTH,
    ICHeatmapPanel,
)
from plots import (
    HEATMAP_BASE_WIDTH,
    HEATMAP_ROW_HEIGHT,
    _heatmap_base_height,
    _heatmap_column_width,
    _legend_column_layout,
    build_ic_heatmap_figure,
)


REPORT_PNG_WIDTH = 1800
REPORT_PNG_HEIGHT = 1050
PNG_EXPORT_SCALE = 2


def _draw_dashed_rectangle(
    draw: ImageDraw.ImageDraw,
    bounds: tuple[int, int, int, int],
    colour: str,
    *,
    scale: int = PNG_EXPORT_SCALE,
) -> None:
    left, top, right, bottom = bounds
    outline_width = HEATMAP_OUTLINE_WIDTH * scale
    dash_length = 4 * scale
    dash_step = 7 * scale
    for start in range(left, right + 1, dash_step):
        end = min(start + dash_length - 1, right)
        draw.rectangle((start, top, end, top + outline_width - 1), fill=colour)
        draw.rectangle((start, bottom - outline_width + 1, end, bottom), fill=colour)
    for start in range(top, bottom + 1, dash_step):
        end = min(start + dash_length - 1, bottom)
        draw.rectangle((left, start, left + outline_width - 1, end), fill=colour)
        draw.rectangle((right - outline_width + 1, start, right, end), fill=colour)
REPORT_LEGEND_ROW_HEIGHT = 36
REPORT_LEGEND_MAX_ROWS = 9
REPORT_LEGEND_TOP_OFFSET = 120
REPORT_LEGEND_BOTTOM_PADDING = 20
REPORT_MARGIN_LEFT = 110
REPORT_MARGIN_RIGHT = 40
REPORT_MARGIN_TOP = 75
HEATMAP_PNG_MAX_WIDTH = 2400
HEATMAP_PNG_MAX_HEIGHT = 2000
HEATMAP_PNG_FOOTER_HEIGHT = 120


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
                scale=PNG_EXPORT_SCALE,
            )
            archive.writestr(f"{filename_prefix}_{measurement}.png", image_bytes)
    return output.getvalue()


def _filename_piece(value: object) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9.-]+", "_", str(value)).strip("_.")
    return cleaned or "none"


def _heatmap_color_rgb(value: str) -> tuple[int, int, int]:
    return tuple(int(value[index : index + 2], 16) for index in (1, 3, 5))


def _draw_heatmap_gradient(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    width: int,
    low: str,
    high: str,
    *,
    scale: int = PNG_EXPORT_SCALE,
) -> None:
    start = _heatmap_color_rgb(low)
    end = _heatmap_color_rgb(high)
    for offset in range(width):
        proportion = offset / max(width - 1, 1)
        colour = tuple(
            round(first + (last - first) * proportion)
            for first, last in zip(start, end)
        )
        draw.line((x + offset, y, x + offset, y + 9 * scale - 1), fill=colour)
    draw.rectangle(
        (x, y, x + width - 1, y + 9 * scale - 1), outline="#D0D5DD"
    )


def _heatmap_footer_note(panel: ICHeatmapPanel) -> str:
    if panel.shows_cell_percentages:
        denominator = panel.observation_label[:1].lower() + panel.observation_label[1:]
        return (
            "Percentages: actual withstand (top), safety threshold including actual (bottom); "
            f"denominator: {denominator}."
        )
    return "Cell colour shows exceedance incidence; outlines mark the highest incidence and largest limit excess."


def _append_heatmap_legend_footer(
    image_bytes: bytes,
    panel: ICHeatmapPanel,
    *,
    left_margin: int,
    right_margin: int,
    scale: int = PNG_EXPORT_SCALE,
) -> bytes:
    """Append a proportionally scaled page legend below a PNG."""
    chart = Image.open(BytesIO(image_bytes)).convert("RGB")
    width, chart_height = chart.size
    footer_height = HEATMAP_PNG_FOOTER_HEIGHT * scale
    result = Image.new(
        "RGB",
        (width, chart_height + footer_height),
        "white",
    )
    result.paste(chart, (0, 0))
    draw = ImageDraw.Draw(result)
    font = ImageFont.load_default(size=14 * scale)
    small_font = ImageFont.load_default(size=12 * scale)
    left = left_margin * scale
    right = width - right_margin * scale
    content_width = max(1, right - left)

    def text_width(text: str, selected_font: ImageFont.ImageFont) -> int:
        bounds = draw.textbbox((0, 0), text, font=selected_font)
        return bounds[2] - bounds[0]

    def draw_status(
        x: int, label: str, colour: str, *, outline: str | None = None
    ) -> int:
        y = chart_height + 12 * scale
        if outline:
            bounds = (x, y, x + 14 * scale - 1, y + 14 * scale - 1)
            if outline == "dash":
                _draw_dashed_rectangle(draw, bounds, colour, scale=scale)
            else:
                draw.rectangle(
                    bounds, outline=colour, width=HEATMAP_OUTLINE_WIDTH * scale
                )
        else:
            draw.rectangle(
                (x, y, x + 13 * scale - 1, y + 13 * scale - 1), fill=colour
            )
        draw.text((x + 19 * scale, y - scale), label, font=font, fill="#344054")
        return x + 19 * scale + text_width(label, font) + 24 * scale

    cursor = left
    cursor = draw_status(cursor, "No exceedance", HEATMAP_COLOR_NO_EXCEEDANCE)
    cursor = draw_status(
        cursor, HEATMAP_LABEL_HIGHEST_INCIDENCE, HEATMAP_COLOR_GOVERNING, outline="solid"
    )
    cursor = draw_status(
        cursor, HEATMAP_LABEL_LARGEST_EXCESS, HEATMAP_COLOR_LARGEST_EXCESS, outline="dash"
    )
    draw_status(cursor, "No eligible data", HEATMAP_COLOR_NO_DATA)

    gradient_y = chart_height + 39 * scale
    group_gap = 18 * scale
    group_width = max(1, (content_width - group_gap) // 2)

    def draw_gradient_group(
        x: int, label: str, low: str, high: str
    ) -> None:
        label_width = text_width(label, small_font)
        zero_width = text_width("0%", small_font)
        full_width = text_width("100%", small_font)
        bar_width = max(
            42 * scale,
            group_width - label_width - zero_width - full_width - 30 * scale,
        )
        draw.text((x, gradient_y - scale), label, font=small_font, fill="#344054")
        cursor_x = x + label_width + 7 * scale
        draw.text((cursor_x, gradient_y - scale), "0%", font=small_font, fill="#344054")
        cursor_x += zero_width + 5 * scale
        _draw_heatmap_gradient(
            draw, cursor_x, gradient_y + 2 * scale, bar_width, low, high, scale=scale
        )
        draw.text(
            (cursor_x + bar_width + 5 * scale, gradient_y - scale),
            "100%",
            font=small_font,
            fill="#344054",
        )

    draw_gradient_group(
        left, "Safety-only incidence", HEATMAP_COLOR_SAFETY_LOW, HEATMAP_COLOR_SAFETY_HIGH
    )
    draw_gradient_group(
        left + group_width + group_gap,
        "Actual withstand incidence",
        HEATMAP_COLOR_ACTUAL_LOW,
        HEATMAP_COLOR_ACTUAL_HIGH,
    )

    note = _heatmap_footer_note(panel)
    note_y = chart_height + 64 * scale
    chars_per_line = max(24, content_width // (7 * scale))
    for line_index, line in enumerate(wrap(note, width=chars_per_line)):
        draw.text(
            (left, note_y + line_index * 17 * scale),
            line,
            font=small_font,
            fill="#667085",
        )

    output = BytesIO()
    result.save(output, format="PNG", optimize=True)
    return output.getvalue()


def _heatmap_continuations(panel: ICHeatmapPanel) -> list[tuple[ICHeatmapPanel, tuple[int, int] | None]]:
    column_width = _heatmap_column_width(panel.column_labels)
    columns_per_page = max(
        1,
        (HEATMAP_PNG_MAX_WIDTH - HEATMAP_BASE_WIDTH) // column_width,
    )
    rows_per_page = max(
        1,
        (
            HEATMAP_PNG_MAX_HEIGHT
            - _heatmap_base_height(panel)
            - HEATMAP_PNG_FOOTER_HEIGHT
        )
        // HEATMAP_ROW_HEIGHT,
    )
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
    provenance_note: str = "",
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
                    continuation=continuation,
                )
                image_bytes = figure.to_image(
                    format="png",
                    width=int(figure.layout.width),
                    height=int(figure.layout.height),
                    scale=PNG_EXPORT_SCALE,
                )
                image_bytes = _append_heatmap_legend_footer(
                    image_bytes,
                    page,
                    left_margin=int(figure.layout.margin.l),
                    right_margin=int(figure.layout.margin.r),
                )
                archive.writestr(f"{filename}.png", image_bytes)
        if provenance_note:
            archive.writestr("ExportProvenance.txt", f"{provenance_note.strip()}\n")
    return output.getvalue()
