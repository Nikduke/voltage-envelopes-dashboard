"""Streamlit entry point for the local voltage-envelope dashboard."""

from __future__ import annotations

from contextlib import nullcontext
from functools import partial
from hashlib import sha256
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from analysis import (
    available_cases,
    available_mms,
    crossing_summary,
    crossing_summaries,
    mms_at_voltage,
    nominal_voltages,
    select_curves,
    summary_envelope,
)
from chart_exports import export_ic_heatmap_charts_zip, export_report_charts_zip
from data_loader import (
    RESULTS_ZIP_ROLES,
    SOURCE_ROLES,
    ProjectData,
    SourceCandidate,
    discover_sources,
    load_project_data,
    source_signature,
)
from exports import export_xlsx_bytes
from ic_heatmaps import (
    HEATMAP_COLOR_ACTUAL_HIGH,
    HEATMAP_COLOR_ACTUAL_LOW,
    HEATMAP_COLOR_GOVERNING,
    HEATMAP_COLOR_LARGEST_EXCESS,
    HEATMAP_LABEL_HIGHEST_INCIDENCE,
    HEATMAP_LABEL_LARGEST_EXCESS,
    HEATMAP_COLOR_NO_DATA,
    HEATMAP_COLOR_NO_EXCEEDANCE,
    HEATMAP_COLOR_SAFETY_HIGH,
    HEATMAP_COLOR_SAFETY_LOW,
    HEATMAP_OUTLINE_WIDTH,
    add_missing_envelope_exclusions,
    aggregate_ic_heatmaps,
    case_name_dimensions,
    natural_sort_key,
    screen_ic_envelopes,
    screen_run_peak_data,
    screen_sustained_sdpf,
)
from limits import CHANGEOVER_S, SAFETY_FACTOR, ic_values
from plots import build_envelope_figure, build_ic_heatmap_figure
from sa_data import create_blank_template
from selection_state import selection_after_click
from validation import RankedTimes, validation_frame


APP_ROOT = Path(__file__).resolve().parent
APP_LOGO_PATH = APP_ROOT / "assets" / "mpe_app_wordmark.png"
APP_ICON_PATH = APP_ROOT / "assets" / "mpe_app_icon.png"
st.set_page_config(page_title="Voltage Envelopes", page_icon=str(APP_ICON_PATH), layout="wide", initial_sidebar_state="expanded")
st.html(
    """
<style>
.st-key-detail_channel [role="radio"] {
    padding-inline: 0.4rem !important;
}
</style>
""",
)
PLOT_WIDTH_KEY = "voltage_envelopes_plot_width"
_PLOT_WIDTH_SENSOR = st.components.v2.component(
    "voltage_envelopes_plot_width_sensor",
    html='<div id="plot-width-sensor" aria-hidden="true"></div>',
    css="#plot-width-sensor { width: 100%; height: 0; overflow: hidden; }",
    js="""
const sensors = new WeakMap()

export default function (component) {
  const { data, parentElement, setStateValue } = component
  const host = parentElement.host
  const previous = sensors.get(parentElement)
  if (previous) {
    clearTimeout(previous.timer)
    previous.observer.disconnect()
  }

  const sensor = { observer: null, timer: null }
  let lastWidth = Number(data?.width ?? 0)
  const reportWidth = () => {
    const width = Math.round(host.getBoundingClientRect().width / 8) * 8
    if (width > 0 && width !== lastWidth) {
      lastWidth = width
      setStateValue("width", width)
    }
  }
  const observer = new ResizeObserver(() => {
    clearTimeout(sensor.timer)
    sensor.timer = setTimeout(reportWidth, 120)
  })
  sensor.observer = observer
  sensors.set(parentElement, sensor)
  observer.observe(host)
  reportWidth()

  return () => {
    clearTimeout(sensor.timer)
    observer.disconnect()
    if (sensors.get(parentElement) === sensor) sensors.delete(parentElement)
  }
}
""",
)
_SELECTION_CHIP_GROUP = st.components.v2.component(
    "voltage_envelopes_selection_chip_group",
    html='<div id="selection-chip-group" role="group"></div>',
    css="""
#selection-chip-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px 6px;
}
#selection-chip-group button {
  border: 1px solid var(--st-border-color, #C8D0D8);
  border-radius: 999px;
  background: var(--st-background-color, #FFFFFF);
  color: var(--st-text-color, #1F2937);
  cursor: pointer;
  font: inherit;
  line-height: 1.25;
  padding: 0.34rem 0.72rem;
  white-space: nowrap;
}
#selection-chip-group button[aria-pressed="true"] {
  border-color: var(--st-primary-color, #0B7A75);
  background: color-mix(in srgb, var(--st-primary-color, #0B7A75) 11%, #FFFFFF);
  color: var(--st-primary-color, #0B7A75);
}
#selection-chip-group button:focus-visible {
  outline: 2px solid var(--st-primary-color, #0B7A75);
  outline-offset: 2px;
}
""",
    js="""
export default function (component) {
  const { data, parentElement, setTriggerValue } = component
  const root = parentElement.querySelector("#selection-chip-group")
  if (!root) return

  const options = Array.isArray(data?.options) ? data.options.map(String) : []
  const optionsSignature = JSON.stringify(options)
  if (root.dataset.options !== optionsSignature) {
    root.replaceChildren()
    options.forEach((option, index) => {
      const button = document.createElement("button")
      button.type = "button"
      button.textContent = option
      button.dataset.index = String(index)
      button.setAttribute("aria-label", option)
      button.setAttribute("aria-pressed", "false")
      button.onclick = (event) => {
        setTriggerValue("clicked", {
          option,
          exclusive: Boolean(event.ctrlKey || event.metaKey),
        })
      }
      root.append(button)
    })
    root.dataset.options = optionsSignature
  }

  root.setAttribute("aria-label", String(data?.label ?? "Selectable items"))
  const selected = new Set(Array.isArray(data?.selected) ? data.selected.map(String) : [])
  for (const button of root.querySelectorAll("button")) {
    const option = options[Number(button.dataset.index)]
    button.setAttribute("aria-pressed", selected.has(option) ? "true" : "false")
  }
}
""",
)


def _measure_plot_container_width() -> int | None:
    width_state = st.session_state.get(PLOT_WIDTH_KEY, {})
    width_state = width_state if isinstance(width_state, dict) else {}
    _PLOT_WIDTH_SENSOR(
        key=PLOT_WIDTH_KEY,
        data={"width": width_state.get("width", 0)},
        default={"width": 0},
        on_width_change=lambda: None,
        width="stretch",
        height="content",
    )
    width_state = st.session_state.get(PLOT_WIDTH_KEY, {})
    width_state = width_state if isinstance(width_state, dict) else {}
    width = int(width_state.get("width", 0) or 0)
    return width or None


def _set_selection(key: str, values: list[str]) -> None:
    st.session_state[key] = list(values)


def _apply_chip_click(key: str, component_key: str, options: list[str]) -> None:
    component_state = st.session_state.get(component_key, {})
    if isinstance(component_state, dict):
        click = component_state.get("clicked")
        if isinstance(click, dict):
            st.session_state[key] = selection_after_click(
                options,
                list(st.session_state.get(key, [])),
                str(click.get("option", "")),
                bool(click.get("exclusive", False)),
            )


@st.cache_data(max_entries=3, show_spinner=False)
def cached_project_load(
    _selected: dict[str, SourceCandidate | None],
    signature: str,
    manifest_candidate_count: int,
) -> ProjectData:
    return load_project_data(_selected, manifest_candidate_count)


@st.cache_data(max_entries=3, show_spinner=False)
def cached_selection_catalogs(
    _lg: pd.DataFrame | None,
    _ll: pd.DataFrame | None,
    signature: str,
) -> tuple[list[str], list[str]]:
    """Reuse Case/MM options for an unchanged source set."""
    return available_cases(_lg, _ll), available_mms(_lg, _ll)


@st.cache_data(max_entries=3, show_spinner=False)
def cached_ic_screening(
    _envelopes: pd.DataFrame,
    _mm_blocks: pd.DataFrame,
    signature: str,
    measurement: str,
    withstand: str,
    changeover_ms: float,
    safety_factor: float,
):
    """Screen ranked Case × MM representative envelopes once per source key."""
    selected = _envelopes.loc[
        :, ["Case", "MM_name_all", "Run", "Fault_type", "Time (s)", "Max_all"]
    ].copy()
    normalized = selected.rename(
        columns={
            "MM_name_all": "MM_ID",
            "Time (s)": "Time_s",
            "Max_all": "Voltage_kV_peak",
        }
    )
    return screen_ic_envelopes(
        normalized,
        _mm_blocks,
        measurement,
        withstand,
        changeover_ms,
        safety_factor,
    )


@st.cache_data(max_entries=3, show_spinner=False)
def cached_run_peak_screening(
    _run_peaks: pd.DataFrame,
    _mm_blocks: pd.DataFrame,
    signature: str,
    measurement: str,
    withstand: str,
    safety_factor: float,
    ranked_times: RankedTimes = RankedTimes(),
):
    """Screen the verified per-run SFO/TOV points for this source set."""
    return screen_run_peak_data(
        _run_peaks,
        _mm_blocks,
        measurement,
        withstand,
        safety_factor,
        ranked_times=ranked_times,
    )


@st.cache_data(max_entries=3, show_spinner=False)
def cached_sustained_screening(
    _results: pd.DataFrame, _mm_blocks: pd.DataFrame, signature: str,
    cases: tuple[str, ...], mms: tuple[str, ...], measurement: str,
):
    return screen_sustained_sdpf(_results, _mm_blocks, list(cases), list(mms), measurement)


@st.cache_data(max_entries=3, show_spinner=False)
def cached_reference_display_data(
    _project: ProjectData,
    signature: str,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Reuse source-derived Data & references tables for an unchanged source set."""
    project = _project
    source_rows = pd.DataFrame(
        [
            {
                "Input": label,
                "File": _source_file_label(project, role),
                "Origin": project.source_origins.get(role, "—"),
                "Status": _source_status(project, role),
            }
            for role, label in (
                ("lg", "LG results"),
                ("ll", "LL results"),
                ("mm", "MM_blocks workbook"),
                ("sa", "SA reference"),
                ("run_peaks", "Run-resolved envelope peaks"),
                ("sustained_sdpf", "Sustained SDPF (Analyser)"),
                ("manifest", "Envelope export manifest"),
            )
        ]
    )
    derived_rows: list[dict[str, object]] = []
    if project.mm_blocks is not None:
        for _, source_row in project.mm_blocks.iterrows():
            for measurement in ("LG", "LL"):
                try:
                    values = ic_values(source_row, measurement)
                except (KeyError, TypeError, ValueError):
                    continue
                derived_rows.append(
                    {
                        "MM_ID": source_row["Group"],
                        "Un (kV)": source_row.get("Un"),
                        "Measurement": measurement,
                        "SIWL (kV peak)": values["SIWL_peak"],
                        "SIWL / 1.15": values["SIWL_margin_peak"],
                        "SDPF input (assumed kV RMS)": values["SDPF_input"],
                        "SDPF × √2 (kV peak)": values["SDPF_peak"],
                        "SDPF × √2 / 1.15": values["SDPF_margin_peak"],
                        "LIWL (metadata)": source_row.get("LIWL"),
                    }
                )
    derived_frame = pd.DataFrame(derived_rows)
    if project.sa is None or project.sa.curves.empty:
        sa_point_counts = pd.DataFrame(columns=["SA_ID", "Source_points", "Supplied_values"])
    else:
        sa_point_counts = (
            project.sa.curves.groupby("SA_ID", dropna=False)["Voltage_kV_peak"]
            .agg(Source_points="size", Supplied_values="count")
            .reset_index()
        )
    issues = validation_frame(project.issues)
    return source_rows, derived_frame, sa_point_counts, issues


def _source_status(project: ProjectData, role: str) -> str:
    if role == "manifest":
        if project.export_provenance_status == "verified":
            return "Verified"
        if project.export_provenance_status == "invalid":
            return "Invalid — see validation"
        if project.export_provenance_status == "partial":
            return "LG/LL verified; run peaks unverified"
        return "Not supplied"
    if role == "sustained_sdpf":
        if project.sustained_sdpf_message:
            return "Unavailable - see validation"
        return "Loaded - manifest verified" if project.sustained_sdpf is not None else "Optional"
    if role == "run_peaks":
        if project.run_peaks_rejected_by_manifest:
            return "Rejected — manifest not verified"
        if project.peak_match_result and project.peak_match_result.status not in {
            "matched", "manifest_verified", "not_supplied"
        }:
            return "Rejected — peak check failed"
        if project.run_peaks_accepted and project.peak_match_result:
            if project.peak_match_result.status == "manifest_verified":
                return "Loaded — manifest verified"
            return "Loaded — representative peaks match"
    if project.source_names.get(role):
        if role == "run_peaks":
            return "Loaded — provenance unverified"
        return "Loaded"
    return "Optional" if role in {"sa", "run_peaks", "manifest"} else "Required"


def _export_provenance_summary(project: ProjectData) -> tuple[str, str]:
    if project.export_provenance_status == "verified":
        return "Export manifest verified", project.export_provenance_message
    if project.export_provenance_status == "invalid":
        return "Export provenance unverified", project.export_provenance_message
    return "Export provenance unverified", project.export_provenance_message


def _source_file_label(project: ProjectData, role: str) -> str:
    if role == "manifest" and project.export_manifest_candidate_count > 1:
        return f"EnvelopeExportManifest.json ({project.export_manifest_candidate_count} candidates)"
    return project.source_names.get(role, "Not selected")


@st.cache_data(max_entries=3, show_spinner=False)
def cached_source_discovery(uploads: tuple[tuple[str, bytes], ...]) -> dict[str, list[SourceCandidate]]:
    return discover_sources(list(uploads))


def _selection_pills(
    label: str,
    options: list[str],
    key: str,
    default_all: bool = True,
    default: list[str] | None = None,
    container=st.sidebar,
    controls_below: bool = False,
    controls_inline: bool = False,
) -> list[str]:
    options = list(dict.fromkeys(map(str, options)))
    options_key = f"{key}_options"
    previous_options = st.session_state.get(options_key)
    previous = st.session_state.get(key)
    if previous is None:
        selected = list(default if default is not None else (options if default_all else []))
    elif previous_options != options:
        overlap = [option for option in previous if option in options]
        selected = overlap if overlap or not previous else list(default if default is not None else options)
    else:
        selected = [option for option in previous if option in options]
    st.session_state[key] = selected
    st.session_state[options_key] = options
    component_key = f"{key}_chips"
    chip_container = container

    if controls_inline:
        container.markdown(f"**{label} ({len(selected)}/{len(options)})**")
        all_col, clear_col, chip_container = container.columns([0.7, 0.7, 8], gap="small", vertical_alignment="center")
    elif controls_below:
        container.markdown(f"**{label} ({len(selected)}/{len(options)})**")
        all_col, clear_col = container.columns(2, vertical_alignment="center")
    else:
        title, all_col, clear_col = container.columns([2, 1, 1], vertical_alignment="center")
        title.markdown(f"**{label} ({len(selected)}/{len(options)})**")
    all_col.button(
        "All",
        key=f"{key}_all",
        disabled=not options,
        width="stretch",
        on_click=_set_selection,
        args=(key, options),
    )
    clear_col.button(
        "Clear",
        key=f"{key}_clear",
        disabled=not options,
        width="stretch",
        on_click=_set_selection,
        args=(key, []),
    )
    if not options:
        container.caption(f"No {label.casefold()} available.")
        return []
    with nullcontext() if chip_container is st else chip_container:
        _SELECTION_CHIP_GROUP(
            key=component_key,
            data={"label": label, "options": options, "selected": selected},
            on_clicked_change=partial(_apply_chip_click, key, component_key, options),
            width="stretch",
            height="content",
        )
    return list(st.session_state.get(key, selected))


def _valid_segmented_control(
    label: str,
    options: list,
    key: str,
    format_func=None,
    container=st,
):
    if not options:
        container.caption(f"{label}: no available values")
        return None
    if key in st.session_state and st.session_state[key] not in options:
        st.session_state[key] = options[0]
    arguments = {
        "key": key,
        "format_func": format_func,
        "width": "stretch",
        "persist_state": "session",
    }
    if key not in st.session_state:
        arguments["default"] = options[0]
    return container.segmented_control(label, options, **arguments)


def _valid_single_pill(label: str, options: list, key: str, format_func=None, container=st):
    if not options:
        container.caption(f"{label}: no available values")
        return None
    if key in st.session_state and st.session_state[key] not in options:
        st.session_state[key] = options[0]
    arguments = {
        "selection_mode": "single",
        "key": key,
        "format_func": format_func,
        "label_visibility": "visible",
        "width": "content",
        "wrap": True,
        "persist_state": "session",
    }
    if key not in st.session_state:
        arguments["default"] = options[0]
    return container.pills(label, options, **arguments)


def _remember_violation_selection(
    table_key: str,
    scope: str,
    row_targets: list[tuple[str, str, str]],
) -> None:
    state = st.session_state.get(table_key)
    selection = state.get("selection", {}) if isinstance(state, dict) else getattr(state, "selection", None)
    rows = selection.get("rows", []) if isinstance(selection, dict) else getattr(selection, "rows", [])
    target = row_targets[int(rows[0])] if rows and 0 <= int(rows[0]) < len(row_targets) else None
    st.session_state["selected_violation_curve"] = {"scope": scope, "target": target}


def _index_range(frames: list[pd.DataFrame], key: str, container=st) -> tuple[float, float] | None:
    available = [frame["Time (s)"] for frame in frames if not frame.empty and "Time (s)" in frame]
    if not available:
        return None
    values = pd.concat(available, ignore_index=True).dropna()
    if values.empty:
        return None
    low, high = float(values.min()), float(values.max())
    if np.isclose(low, high):
        return low, high
    options = np.sort(values.unique()).astype(float).tolist()
    return container.select_slider(
        "Index range (s)",
        options=options,
        value=(options[0], options[-1]),
        key=key,
        format_func=lambda value: f"{value:.3f}",
        persist_state="session",
    )


def _source_selector(role: str, label: str, candidates: list[SourceCandidate]) -> SourceCandidate | None:
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    base_labels = [candidate.label for candidate in candidates]
    label_counts = {candidate_label: base_labels.count(candidate_label) for candidate_label in set(base_labels)}
    label_occurrences: dict[str, int] = {}
    labels: list[str] = []
    for candidate_label in base_labels:
        label_occurrences[candidate_label] = label_occurrences.get(candidate_label, 0) + 1
        if label_counts[candidate_label] > 1:
            candidate_label = f"{candidate_label} · candidate {label_occurrences[candidate_label]}"
        labels.append(candidate_label)
    options = ["Select a file…", *labels]
    key = f"source_{role}"
    if st.session_state.get(key) not in options:
        st.session_state[key] = options[0]
    choice = st.sidebar.selectbox(f"{label} — choose source", options, key=key)
    return candidates[labels.index(choice)] if choice in labels else None


def _issue_summary(frame: pd.DataFrame) -> None:
    if frame.empty:
        st.success("No validation findings for the loaded sources.")
        return
    blocking = frame.loc[frame["Blocking"] == True]
    warnings = frame.loc[frame["Severity"].isin(["Warning", "Error"]) & (frame["Blocking"] != True)]
    notes = frame.loc[frame["Severity"].isin(["Note", "Info"])]
    st.markdown("#### Data validation")
    if not blocking.empty:
        st.error(f"{len(blocking)} blocking issue(s). Affected source curves are not plotted.")
        with st.expander("Blocking issues", expanded=True):
            st.dataframe(
                blocking,
                hide_index=True,
                width="stretch",
                alt="Blocking validation issues that prevent affected source curves from being plotted.",
            )
    else:
        st.success("No blocking result-file structure errors.")
    if not warnings.empty:
        with st.expander(f"Warnings and non-blocking errors ({len(warnings)})"):
            st.dataframe(
                warnings,
                hide_index=True,
                width="stretch",
                alt="Warnings and non-blocking errors found in uploaded project sources.",
            )
    if not notes.empty:
        with st.expander(f"Coverage and interpretation notes ({len(notes)})"):
            st.dataframe(
                notes,
                hide_index=True,
                width="stretch",
                alt="Coverage and interpretation notes for the uploaded project data.",
            )


def _source_panel() -> tuple[ProjectData, str]:
    st.sidebar.image(str(APP_LOGO_PATH), width=210, alt="M.P.E. - Moeller & Poeller Engineering")
    st.sidebar.header("Project files")
    uploaded = st.sidebar.file_uploader(
        "Project files",
        type=["zip", "csv", "gz", "xlsx", "xlsm", "json"],
        accept_multiple_files=True,
        key="project_files",
        help=(
            "Upload one complete project ZIP; individual LGp.csv, LLp.csv and the PSCAD input workbook; "
            "or a results-only ZIP containing LGp.csv, LLp.csv, RunEnvelopePeaks.csv.gz and "
            "EnvelopeExportManifest.json, plus the PSCAD input workbook. Add the workbook before or after the ZIP. "
            "SA.xlsx is optional. The Results ZIP requires exact manifest verification."
        ),
    )
    upload_payload = tuple((item.name, item.getvalue()) for item in (uploaded or []))
    try:
        candidates = cached_source_discovery(upload_payload) if upload_payload else {role: [] for role in SOURCE_ROLES}
    except ValueError as exc:
        st.sidebar.error(str(exc))
        candidates = {role: [] for role in SOURCE_ROLES}
    labels = {
        "lg": "LG results CSV",
        "ll": "LL results CSV",
        "mm": "MM_blocks workbook",
        "sa": "SA workbook",
        "run_peaks": "Run envelope peaks CSV.GZ",
        "sustained_sdpf": "Sustained SDPF CSV.GZ",
    }
    selected = {
        role: _source_selector(role, labels[role], candidates[role])
        for role in candidates
        if role != "manifest"
    }
    manifest_candidates = candidates["manifest"]
    selected["manifest"] = manifest_candidates[0] if len(manifest_candidates) == 1 else None
    results_zip_uploaded = any(
        candidate.requires_exact_manifest
        for role in RESULTS_ZIP_ROLES
        for candidate in candidates[role]
    )
    if upload_payload and not any(candidates.values()):
        st.sidebar.warning("No supported project inputs were found in the uploaded files.")
    elif results_zip_uploaded and selected["mm"] is None:
        st.sidebar.warning(
            "Results ZIP verified. Add the PSCAD input workbook to load the limits and enable the dashboard."
        )
    elif upload_payload and any(selected[role] is None for role in ("lg", "ll", "mm")):
        st.sidebar.warning("Upload or select LGp.csv, LLp.csv and the PSCAD input workbook.")
    signature = source_signature(selected, manifest_candidates)
    try:
        with st.spinner("Loading and validating source files…"):
            project = cached_project_load(selected, signature, len(manifest_candidates))
    except Exception as exc:
        project = ProjectData(issues=[{"Severity": "Error", "Area": "Source loading", "Code": "load_error", "Message": str(exc), "Identifier": "", "Blocking": True}])
    return project, signature


def _view_controls(
    project: ProjectData, signature: str, active_heatmaps: bool = False
) -> tuple[float, str, list[str], list[str]]:
    st.sidebar.markdown("#### View")
    cases_available, mms_available = cached_selection_catalogs(project.lg, project.ll, signature)
    voltages = nominal_voltages(project.mm_blocks, mms_available)
    voltage = _valid_single_pill(
        "Voltage level",
        voltages,
        "voltage_level",
        format_func=lambda value: f"{value:g} kV",
        container=st.sidebar,
    )
    if active_heatmaps:
        reference = st.session_state.get("ic_reference_choice", "Safety margin")
    else:
        reference = _valid_segmented_control(
            "IC reference",
            ["Safety margin", "Withstand"],
            "ic_reference_choice",
            container=st.sidebar,
        ) or "Safety margin"
    selected_voltage = float(voltage) if voltage is not None else float("nan")
    return selected_voltage, reference, cases_available, mms_available


def _main_selection_controls(
    project: ProjectData,
    voltage: float,
    cases_available: list[str],
    mms_available: list[str],
) -> tuple[list[str], list[str]]:
    mms_at_v = mms_at_voltage(project.mm_blocks, mms_available, voltage)
    cases: list[str] = []
    selected_mms: list[str] = []
    if cases_available or mms_available:
        case_column, mm_column = st.columns(2, gap="medium")
        with case_column:
            case_container = st.container(border=True)
            cases = _selection_pills("Cases", cases_available, "selected_cases", container=case_container)
        with mm_column:
            mm_container = st.container(border=True)
            selected_mms = _selection_pills("MM points", mms_at_v, "selected_mms", container=mm_container)
    return cases, selected_mms


def _sidebar_controls(
    project: ProjectData,
    signature: str,
    active_analysis_view: bool,
    active_all_envelopes: bool,
    active_heatmaps: bool,
    voltage: float,
    cases: list[str],
    selected_mms: list[str],
) -> dict[str, object]:
    if active_heatmaps:
        return {
            "index": None,
            "channel": "Max_all",
            "show_ic_lg": False,
            "show_ic_ll": False,
            "show_sa": False,
            "sa_by_mm": {},
            "selected_curves": {},
        }
    source_frames = [frame for frame in (project.lg, project.ll) if frame is not None and not frame.empty]
    sa_assignments, sa_options = _sa_catalog(project, voltage)
    if not sa_options and st.session_state.get("show_paired_limits", False):
        st.session_state["show_paired_limits"] = False
        st.session_state["show_ic_limits"] = True
        st.session_state["show_sa_limits"] = False
    if "show_ic_limits" not in st.session_state:
        st.session_state["show_ic_limits"] = True
    show_ic = st.sidebar.toggle(
        "IC limits",
        key="show_ic_limits",
        persist_state="session",
        on_change=_leave_paired_limit_mode,
    )

    if sa_options:
        if "show_sa_limits" not in st.session_state:
            st.session_state["show_sa_limits"] = True
        st.session_state.setdefault("show_paired_limits", False)
        show_sa = st.sidebar.toggle(
            "SA limits",
            key="show_sa_limits",
            persist_state="session",
            on_change=_leave_paired_limit_mode,
        )
        show_paired = st.sidebar.toggle(
            "SA on LGp + IC on LLp",
            key="show_paired_limits",
            persist_state="session",
            help="Show selected SA curves on LGp and the selected IC reference on LLp.",
            on_change=_enable_paired_limit_mode,
        )
    else:
        show_sa = False
        show_paired = False
        if project.source_names.get("sa") and (project.sa is None or project.sa.kind != "new"):
            st.sidebar.caption(
                f"{project.source_names['sa']} could not be used as a dashboard reference; see Data & references → Validation."
            )
    sa_by_mm = _sa_controls(sa_assignments, sa_options, selected_mms, voltage, signature)

    index = None
    channel = "Max_all"
    selected_curves: dict[str, pd.DataFrame] = {}
    if active_analysis_view:
        with st.sidebar.expander("Envelope controls", expanded=False) as envelope_controls:
            index = _index_range(source_frames, "detail_index_grid", envelope_controls)
            if active_all_envelopes:
                channel = _valid_single_pill(
                    "Envelope channel",
                    ["Max_all", "Max_A", "Max_B", "Max_C"],
                    "detail_channel",
                    container=envelope_controls,
                ) or "Max_all"
        if active_all_envelopes:
            selected_curves = {
                "LG": select_curves(project.lg, cases, selected_mms, index, channel),
                "LL": select_curves(project.ll, cases, selected_mms, index, channel),
            }

    return {
        "index": index,
        "channel": channel,
        "show_ic_lg": show_ic and not show_paired,
        "show_ic_ll": show_ic or show_paired,
        "show_sa": show_sa or show_paired,
        "sa_by_mm": sa_by_mm,
        "selected_curves": selected_curves,
    }


def _leave_paired_limit_mode() -> None:
    st.session_state["show_paired_limits"] = False


def _enable_paired_limit_mode() -> None:
    if st.session_state.get("show_paired_limits", False):
        st.session_state["show_ic_limits"] = False
        st.session_state["show_sa_limits"] = False


def _sa_catalog(project: ProjectData, voltage: float) -> tuple[pd.DataFrame, list[str]]:
    sa = project.sa
    mm_blocks = project.mm_blocks
    if sa is None or sa.kind != "new" or mm_blocks is None or not {"Group", "Un"}.issubset(mm_blocks.columns):
        return pd.DataFrame(), []
    has_values = set(sa.curves.loc[sa.curves["Voltage_kV_peak"].notna(), "SA_ID"].astype(str))
    mm_voltages = pd.to_numeric(mm_blocks["Un"], errors="coerce")
    at_voltage = np.isclose(
        mm_voltages.to_numpy(dtype=float, na_value=np.nan),
        voltage,
        rtol=0.0,
        atol=1e-6,
    )
    voltage_mms = set(mm_blocks.loc[at_voltage, "Group"].dropna().astype(str))
    assignments = sa.assignments.loc[
        sa.assignments["MM_ID"].astype(str).isin(voltage_mms)
        & sa.assignments["SA_ID"].astype(str).ne("")
    ]
    options = sorted(set(assignments["SA_ID"].astype(str)) & has_values)
    return assignments, options


def _sa_controls(
    assignments: pd.DataFrame,
    options: list[str],
    selected_mms: list[str],
    voltage: float,
    signature: str,
) -> dict[str, list[str]]:
    if not options:
        return {}

    selected_mm_set = set(map(str, selected_mms))
    mapped_defaults = sorted(
        set(assignments.loc[assignments["MM_ID"].astype(str).isin(selected_mm_set), "SA_ID"].astype(str))
        & set(options)
    )
    selection_key = sha256("|".join([signature, str(voltage)]).encode("utf-8")).hexdigest()[:12]
    widget_key = f"sa_limits_{selection_key}"
    mm_signature_key = f"sa_defaults_mm_signature_{selection_key}"
    mm_signature = sha256("|".join(sorted(selected_mm_set)).encode("utf-8")).hexdigest()[:12]
    if st.session_state.get(mm_signature_key) != mm_signature:
        st.session_state[widget_key] = mapped_defaults
        st.session_state[mm_signature_key] = mm_signature
    selected = _selection_pills(
        "SA limits to apply",
        options,
        widget_key,
        default_all=False,
        default=mapped_defaults,
        container=st.sidebar,
        controls_below=True,
    )
    st.sidebar.caption(f"Mapped to {voltage:g} kV MM points; selected MM assignments are checked.")
    return {mm_id: list(selected) for mm_id in selected_mm_set}


def _render_ic_heatmap_legend(
    *,
    show_percentages: bool = False,
    observation_label: str,
) -> None:
    denominator_label = observation_label[:1].lower() + observation_label[1:]
    percentage_note = (
        '<span style="flex-basis:100%;color:#667085">Percentages: actual withstand (top), safety threshold including actual (bottom); denominator: '
        f'{denominator_label}.</span>'
        if show_percentages
        else ""
    )
    st.markdown(
        f"""
<div role="group" aria-label="IC heatmap legend" style="display:flex;flex-wrap:wrap;align-items:center;gap:0.55rem 1.1rem;margin:0.25rem 0 0.4rem;color:#344054;font-size:0.82rem">
    <span style="display:flex;align-items:center;gap:0.35rem;white-space:nowrap"><span aria-hidden="true" style="width:0.8rem;height:0.8rem;background:{HEATMAP_COLOR_NO_EXCEEDANCE};border-radius:2px"></span>No exceedance</span>
    <span style="display:flex;align-items:center;gap:0.35rem;white-space:nowrap">Safety-only incidence <span style="font-size:0.72rem">0%</span><span aria-hidden="true" style="display:inline-block;width:4rem;height:0.65rem;background:linear-gradient(90deg,{HEATMAP_COLOR_SAFETY_LOW} 0%,{HEATMAP_COLOR_SAFETY_HIGH} 100%);border-radius:3px"></span><span style="font-size:0.72rem">100%</span></span>
    <span style="display:flex;align-items:center;gap:0.35rem;white-space:nowrap">Actual withstand incidence <span style="font-size:0.72rem">0%</span><span aria-hidden="true" style="display:inline-block;width:4rem;height:0.65rem;background:linear-gradient(90deg,{HEATMAP_COLOR_ACTUAL_LOW} 0%,{HEATMAP_COLOR_ACTUAL_HIGH} 100%);border-radius:3px"></span><span style="font-size:0.72rem">100%</span></span>
    <span style="display:flex;align-items:center;gap:0.35rem;white-space:nowrap"><span aria-hidden="true" style="width:0.8rem;height:0.8rem;background:{HEATMAP_COLOR_NO_DATA};border-radius:2px"></span>No eligible data</span>
    <span style="display:flex;align-items:center;gap:0.35rem;white-space:nowrap"><span aria-hidden="true" style="width:0.8rem;height:0.8rem;border:{HEATMAP_OUTLINE_WIDTH}px solid {HEATMAP_COLOR_GOVERNING};box-sizing:border-box;border-radius:2px"></span>{HEATMAP_LABEL_HIGHEST_INCIDENCE}</span>
    <span style="display:flex;align-items:center;gap:0.35rem;white-space:nowrap"><span aria-hidden="true" style="width:0.8rem;height:0.8rem;border:{HEATMAP_OUTLINE_WIDTH}px dashed {HEATMAP_COLOR_LARGEST_EXCESS};box-sizing:border-box;border-radius:2px"></span>{HEATMAP_LABEL_LARGEST_EXCESS}</span>
    {percentage_note}
</div>
        """,
        unsafe_allow_html=True,
    )


def _downloads(
    plotted: pd.DataFrame,
    summary: pd.DataFrame,
    references: pd.DataFrame,
    issues: list[dict[str, object]],
    metadata: dict[str, object],
    prefix: str,
    report_figures: dict[str, go.Figure],
) -> None:
    sa_data = metadata.get("_sa_data")
    export_metadata = {key: value for key, value in metadata.items() if not key.startswith("_")}

    def make_xlsx() -> bytes:
        return export_xlsx_bytes(
            plotted,
            summary,
            references,
            validation_frame(issues),
            export_metadata,
            sa_curves=sa_data.curves if sa_data is not None and sa_data.kind == "new" else None,
            sa_assignments=sa_data.assignments if sa_data is not None and sa_data.kind == "new" else None,
        )

    def make_report_charts() -> bytes:
        is_summary = metadata["View"] == "Summary"
        return export_report_charts_zip(
            report_figures,
            include_curve_legend=is_summary,
            filename_prefix="summary" if is_summary else "all_envelopes",
        )

    xlsx_column, charts_column = st.columns(2, gap="small")
    xlsx_column.download_button(
        "Download selected results (.xlsx)",
        make_xlsx,
        f"{prefix}_results.xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key=f"{prefix}_xlsx",
        type="primary",
        width="stretch",
    )
    charts_column.download_button(
        "Download report charts (.zip)",
        make_report_charts,
        f"{prefix}_report_charts.zip",
        "application/zip",
        key=f"{prefix}_report_charts",
        help="Contains separate LG and LL PNG charts at fixed A4 report size. Summary keeps the curve legend; All envelopes keeps only the IC and SA limit legend.",
        width="stretch",
    )
def _blocking_result(project: ProjectData) -> bool:
    return any(
        bool(issue.get("Blocking")) and issue.get("Area") in {"LG CSV", "LL CSV"}
        for issue in project.issues
    )


def _blocking_result_message(project: ProjectData, destination: str) -> str:
    if any(
        issue.get("Code") == "source_not_selected" and issue.get("Area") in {"LG CSV", "LL CSV"}
        for issue in project.issues
    ):
        return f"Upload project inputs in the sidebar to view {destination}."
    return f"Resolve the blocking LG/LL data issues listed in Data & references to view {destination}."


def _render_detailed_view(
    project: ProjectData,
    signature: str,
    voltage: float,
    reference: str,
    cases: list[str],
    mms: list[str],
    index: tuple[float, float] | None,
    channel: str,
    show_ic_lg: bool,
    show_ic_ll: bool,
    show_sa: bool,
    sa_by_mm: dict[str, list[str]],
    chosen: dict[str, pd.DataFrame],
    plot_container_width: int | None,
) -> None:
    st.subheader("All envelopes")
    st.caption("Individual LG and LL envelopes. Select a row in either IC table below the plots to highlight its curve.")
    if not cases or not mms:
        st.info("Select at least one case and one MM point to display the envelopes.")
        return
    plotted: list[pd.DataFrame] = []
    curve_summaries = {
        measurement: crossing_summaries(chosen[measurement], project.mm_blocks, measurement, reference, channel)
        for measurement in ("LG", "LL")
    }
    reference_rows = pd.concat(
        [curve_summaries[m]["all"] for m in ("LG", "LL")],
        ignore_index=True,
    )
    exceedances = reference_rows.loc[reference_rows["Ranked samples above reference"].gt(0)].copy()
    exceedances = exceedances.sort_values(
        ["Over-limit area (kV·ranked-index s)", "Peak excess (kV)", "Measurement", "Case", "MM_ID"],
        ascending=[False, False, True, True, True],
        kind="stable",
    ).reset_index(drop=True)
    selection_key = "|".join(
        [signature, reference, str(voltage), channel, str(index), *cases, *mms]
    )
    part_exceedances = {
        part: pd.concat(
            [curve_summaries[m][part] for m in ("LG", "LL")],
            ignore_index=True,
        )
        for part in ("SFO", "TOV")
    }
    for part, frame in part_exceedances.items():
        part_exceedances[part] = frame.loc[frame["Ranked samples above reference"].gt(0)].sort_values(
            ["Over-limit area (kV·ranked-index s)", "Peak excess (kV)", "Measurement", "Case", "MM_ID"],
            ascending=[False, False, True, True, True],
            kind="stable",
        ).reset_index(drop=True)
    selected_state = st.session_state.get("selected_violation_curve")
    selected_violation = (
        selected_state.get("target")
        if isinstance(selected_state, dict) and selected_state.get("scope") == selection_key
        else None
    )
    if selected_state is None:
        for part in ("SFO", "TOV"):
            table_key = f"limit_exceedances_{part.casefold()}_" + sha256(selection_key.encode("utf-8")).hexdigest()[:16]
            table_state = st.session_state.get(table_key)
            table_selection = table_state.get("selection", {}) if isinstance(table_state, dict) else getattr(table_state, "selection", None)
            rows = table_selection.get("rows", []) if isinstance(table_selection, dict) else getattr(table_selection, "rows", [])
            if rows and 0 <= int(rows[0]) < len(part_exceedances[part]):
                row = part_exceedances[part].iloc[int(rows[0])]
                selected_violation = (str(row["Measurement"]), str(row["Case"]), str(row["MM_ID"]))
                break
    report_figures: dict[str, go.Figure] = {}
    for measurement in ("LG", "LL"):
        selected = chosen[measurement]
        if not selected.empty:
            plotted.append(selected.assign(Measurement=measurement))
        figure = build_envelope_figure(
            selected,
            measurement,
            channel,
            "detailed",
            project.mm_blocks,
            reference,
            show_ic_lg if measurement == "LG" else show_ic_ll,
            project.sa,
            sa_by_mm if measurement == "LG" else {},
            f"{signature}|detail|{measurement}|{','.join(cases)}|{','.join(mms)}|{channel}",
            reference_mms=mms,
            envelope_source=project.source_names.get(measurement.casefold(), ""),
            mm_source=project.source_names.get("mm", ""),
            highlight_curve=(selected_violation[1], selected_violation[2])
            if selected_violation is not None and selected_violation[0] == measurement
            else None,
            plot_container_width=plot_container_width,
            show_sa=show_sa,
            x_range=index,
        )
        report_figures[measurement] = figure
        st.plotly_chart(
            figure,
            width="stretch",
            config={"displaylogo": False, "modeBarButtonsToRemove": ["toImage"]},
            alt=f"{measurement} representative voltage envelopes by case and MM point",
        )
    st.caption("The tables use the selected IC reference. Select a row to highlight its curve.")
    for part, label in (("SFO", "SFO part"), ("TOV", "TOV part")):
        table = part_exceedances[part]
        st.markdown(f"#### {label} violations — {reference}")
        if table.empty:
            st.info(f"No selected LG or LL envelopes exceed the {reference.lower()} reference in this part.")
            continue
        table_columns = ["Measurement", "Case", "MM_ID"]
        if channel == "Max_all":
            table_columns.append("Runs with exceedance")
        table_columns.extend(["Peak excess (kV)", "Over-limit area (kV·ranked-index s)"])
        table_key = f"limit_exceedances_{part.casefold()}_" + sha256(selection_key.encode("utf-8")).hexdigest()[:16]
        row_targets = [
            (str(row.Measurement), str(row.Case), str(row.MM_ID))
            for row in table[["Measurement", "Case", "MM_ID"]].itertuples(index=False)
        ]
        st.dataframe(
            table[table_columns],
            hide_index=True,
            width="stretch",
            height=min(42 + 36 * min(len(table), 8), 330),
            on_select=partial(_remember_violation_selection, table_key, selection_key, row_targets),
            selection_mode="single-row",
            key=table_key,
            alt=f"{label} IC-reference violations grouped by measurement, case and MM point.",
            column_config={
                "Over-limit area (kV·ranked-index s)": st.column_config.NumberColumn(format="%.4f"),
                "Peak excess (kV)": st.column_config.NumberColumn(format="%.2f"),
            },
        )
    plotted_data = pd.concat(plotted, ignore_index=True) if plotted else pd.DataFrame()
    metadata = {
        "View": "All envelopes",
        "Cases": cases,
        "MM points": mms,
        "Nominal voltage (kV)": voltage,
        "Channel": channel,
        "Index range (ranked index s)": index,
        "IC reference": reference,
        "IC changeover (s)": CHANGEOVER_S,
        "Safety factor": SAFETY_FACTOR,
        "LG source": project.source_names.get("lg", ""),
        "LL source": project.source_names.get("ll", ""),
        "MM workbook": project.source_names.get("mm", ""),
        "SA workbook": project.source_names.get("sa", ""),
        "_sa_data": project.sa,
    }
    _downloads(
        plotted_data,
        exceedances,
        reference_rows,
        project.issues,
        metadata,
        "voltage_detailed",
        report_figures,
    )


def _render_summary_view(
    project: ProjectData,
    signature: str,
    voltage: float,
    reference: str,
    cases: list[str],
    mms: list[str],
    index: tuple[float, float] | None,
    show_ic_lg: bool,
    show_ic_ll: bool,
    show_sa: bool,
    sa_by_mm: dict[str, list[str]],
    plot_container_width: int | None,
) -> None:
    st.subheader("Summary")
    st.caption("Highest LG and LL envelopes across the selected cases and MM points.")
    if not cases or not mms:
        st.info("Select at least one case and one MM point to display the summary.")
        return
    selected = {
        "LG": select_curves(project.lg, cases, mms, index, "Max_all"),
        "LL": select_curves(project.ll, cases, mms, index, "Max_all"),
    }
    maxima = {measurement: summary_envelope(frame, "Max_all") for measurement, frame in selected.items()}
    plotted: list[pd.DataFrame] = []
    report_figures: dict[str, go.Figure] = {}
    for measurement in ("LG", "LL"):
        envelope = maxima[measurement]
        if not envelope.empty:
            plotted.append(envelope.assign(Measurement=measurement))
        figure = build_envelope_figure(
            envelope,
            measurement,
            "Max_all",
            "summary",
            project.mm_blocks,
            reference,
            show_ic_lg if measurement == "LG" else show_ic_ll,
            project.sa,
            sa_by_mm if measurement == "LG" else {},
            f"{signature}|summary|{measurement}|{','.join(cases)}|{','.join(mms)}",
            reference_mms=mms,
            envelope_source=project.source_names.get(measurement.casefold(), ""),
            mm_source=project.source_names.get("mm", ""),
            plot_container_width=plot_container_width,
            show_sa=show_sa,
            x_range=index,
        )
        report_figures[measurement] = figure
        st.plotly_chart(
            figure,
            width="stretch",
            config={"displaylogo": False, "modeBarButtonsToRemove": ["toImage"]},
            alt=f"Maximum selected {measurement} representative envelope",
        )
    plotted_data = pd.concat(plotted, ignore_index=True) if plotted else pd.DataFrame()
    references = pd.concat(
        [crossing_summary(selected[m], project.mm_blocks, m, reference, "Max_all") for m in ("LG", "LL")],
        ignore_index=True,
    )
    summary_comparisons = pd.concat(
        [crossing_summary(maxima[m], project.mm_blocks, m, reference, "Max_all") for m in ("LG", "LL")],
        ignore_index=True,
    )
    summary_exceedances = summary_comparisons.loc[summary_comparisons["Ranked samples above reference"].gt(0)].copy()
    metadata = {
        "View": "Summary",
        "Cases": cases,
        "MM points": mms,
        "Nominal voltage (kV)": voltage,
        "Envelope channel": "Max_all",
        "Index range (ranked index s)": index,
        "IC reference": reference,
        "IC changeover (s)": CHANGEOVER_S,
        "Safety factor": SAFETY_FACTOR,
        "LG source": project.source_names.get("lg", ""),
        "LL source": project.source_names.get("ll", ""),
        "MM workbook": project.source_names.get("mm", ""),
        "SA workbook": project.source_names.get("sa", ""),
        "_sa_data": project.sa,
    }
    _downloads(
        plotted_data,
        summary_exceedances,
        references,
        project.issues,
        metadata,
        "voltage_summary",
        report_figures,
    )


def _heatmap_scope(frame: pd.DataFrame, cases: list[str], mms: list[str]) -> pd.DataFrame:
    if frame.empty:
        return frame.copy()
    return frame.loc[
        frame["Case"].astype(str).isin(set(cases))
        & frame["MM_ID"].astype(str).isin(set(mms))
    ].copy()


def _reconcile_heatmap_structure(dimensions: list[str], run_axes: tuple[str, ...] = ()) -> None:
    defaults = {
        "ic_heatmap_y_axis": "None",
        "ic_heatmap_x_axis": "Case",
        "ic_heatmap_group_x": "None",
        "ic_heatmap_split_by": "None",
    }
    used: set[str] = set()
    for key, default in defaults.items():
        selected = st.session_state.get(key, default)
        if selected not in {"None", "Case", "MM element", *dimensions, *run_axes}:
            selected = default
        if selected in dimensions:
            if selected in used:
                selected = default
            else:
                used.add(selected)
        st.session_state[key] = selected


def _excel_safe_frame(frame: pd.DataFrame) -> pd.DataFrame:
    result = frame.copy()
    for column in result.columns:
        if result[column].dtype == object:
            result[column] = result[column].map(
                lambda value: ", ".join(map(str, value))
                if isinstance(value, (tuple, list, set))
                else (None if value is pd.NA else value)
            )
    return result


def _heatmap_export_cells(panels) -> pd.DataFrame:
    exported = []
    for panel in panels:
        cells = panel.cells.copy()
        cells.insert(0, "Split value", panel.split_value or "")
        cells.insert(1, "Split dimension", panel.split_by or "")
        exported.append(cells)
    return pd.concat(exported, ignore_index=True) if exported else pd.DataFrame()


def _render_ic_heatmaps(
    project: ProjectData,
    signature: str,
    voltage: float,
    cases: list[str],
    mms: list[str],
    plot_container_width: int | None,
) -> None:
    run_resolved = project.run_peaks_accepted and project.run_peaks is not None and not project.run_peaks.empty
    provenance_label, provenance_details = _export_provenance_summary(project)

    assessment_row = st.columns([1, 1, 2], gap="small")
    withstand = _valid_segmented_control(
        "Withstand", ["SDPF", "SIWL"], "ic_heatmap_withstand", container=assessment_row[0]
    ) or "SDPF"
    st.session_state.setdefault("ic_heatmap_measurement", "LL")
    measurement = _valid_segmented_control(
        "Measurement", ["LG", "LL"], "ic_heatmap_measurement", container=assessment_row[1]
    ) or "LL"
    sustained_screening = None
    if project.sustained_sdpf_message:
        st.warning(project.sustained_sdpf_message + " Ranked-envelope screening is still available.")
    elif run_resolved and withstand == "SDPF" and project.sustained_sdpf is not None and cases and mms:
        try:
            sustained_screening = cached_sustained_screening(
                project.sustained_sdpf, project.mm_blocks, signature, tuple(cases), tuple(mms), measurement,
            )
        except ValueError as exc:
            st.warning(f"Sustained SDPF unavailable for this selection. {exc}")
    ranked_label, sustained_label = "Ranked-envelope screening", "Sustained SDPF (Analyser)"
    assessment = "ranked"
    if sustained_screening is not None and (
        not sustained_screening.eligible.empty or not sustained_screening.excluded.empty
    ):
        st.session_state.setdefault("ic_heatmap_assessment", sustained_label)
        selected_mode = _valid_segmented_control(
            "Assessment", [ranked_label, sustained_label], "ic_heatmap_assessment",
            container=assessment_row[2],
        )
        if selected_mode == sustained_label:
            assessment = "sustained"
    else:
        st.session_state.pop("ic_heatmap_assessment", None)
    timing_note = ""
    if assessment == "sustained":
        durations = sorted(sustained_screening.eligible["Minimum duration (ms)"].dropna().unique())
        timing = ", ".join(f"{value:g} ms" for value in durations)
        timing_note = f"Analyser minimum duration: {timing}" if timing else "No assessed observations"
        assessment_row[2].caption(timing_note)
        changeover_ms = None
    elif run_resolved:
        rank_name, requested_s, actual_s = project.ranked_times.point(withstand == "SIWL")
        rank_point = f"{actual_s * 1000:g} ms ({rank_name})"
        if abs(requested_s - actual_s) > 1e-12:
            rank_point += f"; requested {requested_s * 1000:g} ms"
        timing_note = f"Ranked point: {rank_point}"
        assessment_row[2].caption(timing_note)
        changeover_ms = None
    else:
        changeover_ms = assessment_row[2].number_input(
            "Changeover (ms)",
            min_value=0.0,
            value=20.0,
            step=1.0,
            key="ic_heatmap_changeover_ms",
            persist_state="session",
            help="Uses the ranked-envelope index: values before the changeover use SIWL; the changeover point and later values use SDPF. The index is not elapsed time.",
        )
        if not np.isfinite(changeover_ms) or changeover_ms <= 0:
            st.error("Changeover must be a finite value greater than 0 ms.")
            return
    if not cases or not mms:
        st.info("Select at least one case and one MM point to screen the envelopes.")
        return

    if assessment == "sustained":
        screening = sustained_screening
    elif run_resolved:
        with st.spinner("Screening per-run envelope peaks…"):
            screening = cached_run_peak_screening(
                project.run_peaks,
                project.mm_blocks,
                signature,
                measurement,
                withstand,
                SAFETY_FACTOR,
                project.ranked_times,
            )
    else:
        envelope_source = project.ll if measurement == "LL" else project.lg
        if envelope_source is None or envelope_source.empty:
            st.info(f"Upload a valid {measurement} results CSV to screen its representative envelopes.")
            return
        with st.spinner("Screening representative envelopes…"):
            screening = cached_ic_screening(
                envelope_source,
                project.mm_blocks,
                signature,
                measurement,
                withstand,
                float(changeover_ms),
                SAFETY_FACTOR,
            )

    eligible = _heatmap_scope(screening.eligible, cases, mms)
    excluded = _heatmap_scope(screening.excluded, cases, mms)
    excluded = add_missing_envelope_exclusions(
        eligible,
        excluded,
        cases,
        mms,
        project.mm_blocks,
        measurement,
        withstand,
        run_resolved=run_resolved,
    )
    fault_details = _heatmap_scope(screening.fault_details, cases, mms)
    dimensions, dimension_names, dimension_positions, dimension_note = case_name_dimensions(
        cached_selection_catalogs(project.lg, project.ll, signature)[0]
    )

    if "ic_heatmap_y_axis" not in st.session_state:
        st.session_state["ic_heatmap_y_axis"] = "None"
    if "ic_heatmap_x_axis" not in st.session_state:
        st.session_state["ic_heatmap_x_axis"] = "Case"
    if "ic_heatmap_group_x" not in st.session_state:
        st.session_state["ic_heatmap_group_x"] = "None"
    if "ic_heatmap_split_by" not in st.session_state:
        st.session_state["ic_heatmap_split_by"] = "None"
    run_axis_options = ("Run", "Fault type") if run_resolved else ()
    _reconcile_heatmap_structure(dimension_names, run_axis_options)

    y_options = ["None", "MM element", *dimension_names]
    if run_resolved:
        y_options.append("Run")
        if screening.has_fault_metadata:
            y_options.append("Fault type")
    if st.session_state["ic_heatmap_y_axis"] not in y_options:
        st.session_state["ic_heatmap_y_axis"] = "None"
    y_selected = st.session_state["ic_heatmap_y_axis"]
    x_options = ["Case", *[
        value for value in dimension_names
        if value not in {y_selected, st.session_state["ic_heatmap_group_x"], st.session_state["ic_heatmap_split_by"]}
    ]]
    x_selected = st.session_state["ic_heatmap_x_axis"]
    group_options = ["None", *[
        value for value in dimension_names
        if value not in {y_selected, x_selected, st.session_state["ic_heatmap_split_by"]}
    ]]
    group_selected = st.session_state["ic_heatmap_group_x"]
    split_options = ["None", *[
        value for value in dimension_names
        if value not in {y_selected, x_selected, group_selected}
    ]]
    if st.session_state["ic_heatmap_x_axis"] not in x_options:
        st.session_state["ic_heatmap_x_axis"] = "Case"
    if st.session_state["ic_heatmap_group_x"] not in group_options:
        st.session_state["ic_heatmap_group_x"] = "None"
    if st.session_state["ic_heatmap_split_by"] not in split_options:
        st.session_state["ic_heatmap_split_by"] = "None"

    structure_row = st.columns([1, 1, 1, 1], gap="small")
    y_axis = structure_row[0].selectbox("Y-axis", y_options, key="ic_heatmap_y_axis", persist_state="session")
    x_axis = structure_row[1].selectbox("X-axis", x_options, key="ic_heatmap_x_axis", persist_state="session")
    group_x_label = structure_row[2].selectbox("Group X by", group_options, key="ic_heatmap_group_x", persist_state="session")
    split_label = structure_row[3].selectbox("Split by", split_options, key="ic_heatmap_split_by", persist_state="session")
    group_x_by = None if group_x_label == "None" else group_x_label
    split_by = None if split_label == "None" else split_label
    if dimension_note:
        st.caption(dimension_note)
    if run_resolved and not screening.has_fault_metadata:
        st.caption("Fault type is unavailable because the run-peak file has no fault mapping.")

    scoped_sources = pd.concat([eligible, excluded], ignore_index=True, sort=False)
    if split_by:
        if split_by in scoped_sources.columns:
            split_source = scoped_sources[split_by]
        else:
            split_lookup = dimensions.set_index("Case")[split_by]
            split_source = scoped_sources["Case"].astype(str).map(split_lookup)
        split_values_available = sorted(
            set(split_source.dropna().astype(str)), key=natural_sort_key
        )
        split_values = _selection_pills(
            f"{split_by} values",
            split_values_available,
            f"ic_heatmap_split_values_{split_by}",
            container=st,
            controls_inline=True,
        )
    else:
        split_values = []

    aggregation_y_axis = "Recorded fault type" if y_axis == "Fault type" else y_axis
    observation_label = ("Assessed run/MM observations" if assessment == "sustained" else "Eligible run/MM observations") if run_resolved else "Eligible Case × MM envelopes"
    panels = aggregate_ic_heatmaps(
        eligible,
        excluded,
        dimensions,
        y_axis=None if aggregation_y_axis == "None" else aggregation_y_axis,
        x_axis=x_axis,
        group_x_by=group_x_by,
        split_by=split_by,
        split_values=split_values,
        dimension_positions=dimension_positions,
        run_axes=("Run", "Recorded fault type") if run_resolved else (),
        observation_label=observation_label,
        run_resolved=run_resolved,
        assessment=assessment,
    )
    figures = [
        build_ic_heatmap_figure(
            panel,
            voltage=voltage,
            measurement=measurement,
            withstand=withstand,
        )
        for panel in panels
    ]
    if split_by and not split_values:
        st.info("Select at least one split value to display heatmaps.")
    elif not panels:
        st.info("No heatmap cells are available for the selected structure and scope.")
    if figures:
        _render_ic_heatmap_legend(
            show_percentages=panels[0].shows_cell_percentages,
            observation_label=observation_label,
        )

    cells_export = _heatmap_export_cells(panels)
    if run_resolved:
        exclusion_scope = excluded.get("Exclusion scope", pd.Series(dtype=str)).fillna("")
        excluded_run_observations = int(exclusion_scope.eq("Run/MM observation").sum())
        missing_case_mm_pairs = int(exclusion_scope.eq("Missing Case × MM pair").sum())
    metadata = {
        "View": "IC Heatmaps",
        "Assessment": sustained_label if assessment == "sustained" else ranked_label,
        "Voltage (kV)": voltage,
        "Measurement": measurement,
        "Withstand": withstand,
        "Safety factor": SAFETY_FACTOR,
        "Y-axis": y_axis,
        "X-axis": x_axis,
        "Group X by": group_x_by or "None",
        "Split by": split_by or "None",
        "Split values displayed": split_values,
        "Cases": cases,
        "MM points": mms,
        observation_label: len(eligible),
        ("Excluded run/MM observations" if run_resolved else "Excluded Case × MM envelopes"): (
            excluded_run_observations if run_resolved else len(excluded)
        ),
        "Interpretation": (
            "Chronological SDPF qualification calculated by the Analyser; only assessed records enter the denominator."
            if assessment == "sustained"
else f"Each eligible Case/Run/MM record is counted once at the ranked point: {rank_point}. "
            "Percentages use eligible records in each cell; they are not simulation-run probabilities or an insulation compliance conclusion."
            if run_resolved
            else "Each eligible Case × MM representative envelope counts once if any ranked-index sample exceeds its threshold. Run and fault fields identify source ranked samples; percentages are not simulation-run probabilities or an insulation compliance conclusion."
        ),
        "LG source": project.source_names.get("lg", ""),
        "LL source": project.source_names.get("ll", ""),
        "MM workbook": project.source_names.get("mm", ""),
        "Export provenance": provenance_label,
        "Export provenance details": provenance_details,
        "Run-peaks check": project.peak_match_result.message if project.peak_match_result else "Not checked",
        "Envelope export manifest": project.source_names.get("manifest", ""),
    }
    if run_resolved:
        metadata["Missing Case × MM pairs"] = missing_case_mm_pairs
        if assessment == "sustained":
            metadata["Sustained SDPF source"] = project.source_names.get("sustained_sdpf", "")
            metadata["Minimum durations (ms)"] = timing
        else:
            metadata["IC peak point"] = rank_point
        metadata["Run-resolved peaks source"] = project.source_names.get("run_peaks", "")
    else:
        metadata["Changeover (ms)"] = float(changeover_ms)
    additional_sheets = {
        "IC screening": _excel_safe_frame(eligible),
        "IC heatmap cells": _excel_safe_frame(cells_export),
        "IC exclusions": _excel_safe_frame(excluded),
        "IC fault attribution": _excel_safe_frame(fault_details),
    }
    if len(figures) == 2 and plot_container_width and plot_container_width >= 1500 and all(
        len(panel.column_labels) <= 5
        and max((len(label) for label in panel.column_labels), default=0) <= 12
        for panel in panels
    ):
        for left, right in zip(st.columns(2, gap="medium"), figures):
            with left:
                st.plotly_chart(
                    right,
                    width="stretch",
                    height=int(right.layout.height),
                    config={"displaylogo": False, "modeBarButtonsToRemove": ["toImage"]},
                    alt=f"IC screening heatmap at {voltage:g} kV, {withstand} {measurement}",
                )
    else:
        for figure in figures:
            if plot_container_width and int(figure.layout.width) > plot_container_width:
                with st.container(horizontal=True, wrap=False):
                    st.plotly_chart(
                        figure,
                        width=int(figure.layout.width),
                        height=int(figure.layout.height),
                        config={"displaylogo": False, "modeBarButtonsToRemove": ["toImage"]},
                        alt=f"IC screening heatmap at {voltage:g} kV, {withstand} {measurement}",
                    )
            else:
                st.plotly_chart(
                    figure,
                    width="stretch",
                    height=int(figure.layout.height),
                    config={"displaylogo": False, "modeBarButtonsToRemove": ["toImage"]},
                    alt=f"IC screening heatmap at {voltage:g} kV, {withstand} {measurement}",
                )

    download_columns = st.columns(2, gap="small")
    download_columns[0].download_button(
        "Download results (.xlsx)",
        lambda: export_xlsx_bytes(
            pd.DataFrame(),
            pd.DataFrame(),
            pd.DataFrame(),
            validation_frame(project.issues),
            metadata,
            additional_sheets=additional_sheets,
        ),
        "ic_screening_results.xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key=f"ic_heatmap_xlsx_{signature[:12]}_{measurement}_{withstand}_{assessment}",
        type="primary",
        width="stretch",
    )
    download_columns[1].download_button(
        "Download charts (.zip)",
        lambda: export_ic_heatmap_charts_zip(
            panels,
            voltage=voltage,
            measurement=measurement,
            withstand=withstand,
            provenance_note=(
                f"Assessment: {sustained_label if assessment == 'sustained' else ranked_label}\n"
                f"{timing_note + chr(10) if timing_note else ''}"
                f"{provenance_label}. {provenance_details}\n"
                f"Run-peaks check: {project.peak_match_result.message if project.peak_match_result else 'Not checked'}"
            ),
        ),
        "ic_screening_heatmaps.zip",
        "application/zip",
        key=f"ic_heatmap_zip_{signature[:12]}_{measurement}_{withstand}_{assessment}",
        disabled=not panels,
        width="stretch",
    )

    if not excluded.empty:
        excluded_title = (
            f"Run/MM exclusions and missing Case/MM pairs ({len(excluded)})"
            if run_resolved
            else f"Excluded Case × MM pairs ({len(excluded)})"
        )
        with st.expander(excluded_title, expanded=False):
            if run_resolved:
                st.caption(
                    f"{excluded_run_observations:,} run/MM observations were excluded; "
                    f"{missing_case_mm_pairs:,} selected Case × MM pairs have no records in the run-peaks file."
                )
            st.dataframe(
                excluded,
                hide_index=True,
                width="stretch",
                alt=(
                    "Case, run and MM observations not assessed by the Analyser."
                    if assessment == "sustained"
                    else "Case, run and MM observations excluded because the selected ranked peak or its IC limit is unavailable."
                    if run_resolved
                    else "Case and MM combinations excluded from IC screening because samples or valid limits are unavailable."
                ),
            )


def _render_data_references(project: ProjectData, signature: str) -> None:
    st.subheader("Data & references")
    st.caption("Source files, project conventions, SA references and validation are collected here.")
    source_rows, derived_rows, sa_point_counts, issues = cached_reference_display_data(project, signature)
    st.dataframe(
        source_rows,
        hide_index=True,
        width="stretch",
        alt="Uploaded project files, their roles, origins, and availability.",
    )
    st.caption("IC references use the MM_blocks sheet. WLs.xlsx is not used.")
    if project.mm_blocks is None:
        st.warning("No workbook with an MM_blocks sheet is loaded.")
    else:
        st.markdown("#### IC convention from MM_blocks")
        st.caption("For LG and LL independently: index < 0.020 s uses SIWL (kV peak); index ≥ 0.020 s uses SDPF assumed kV RMS × √2. Safety-margin reference = withstand peak / 1.15. This is a project plotting convention, not a universal standard or compliance result.")
        with st.expander(f"MM_blocks catalogue ({len(project.mm_blocks)} configured MM points)", expanded=False):
            st.dataframe(
                project.mm_blocks,
                hide_index=True,
                width="stretch",
                alt="Configured measurement points and electrical parameters from MM_blocks.",
            )
        with st.expander("Derived LG and LL IC reference values", expanded=False):
            st.dataframe(
                derived_rows,
                hide_index=True,
                width="stretch",
                alt="Derived LG and LL IC reference values for each configured MM point.",
            )

    st.markdown("#### Surge-arrester references")
    if project.sa is None:
        st.caption("No SA.xlsx or SA_*.xlsx was supplied. IC references remain available.")
    else:
        if project.sa.kind == "new":
            st.caption("SA curve values are plotted in kV peak. Only the exact MM mapping and supplied curve points are used.")
        else:
            st.warning("The selected SA workbook needs a valid SA_Curves sheet and exact MM_Assignment mapping. Check validation below.")
        if not project.sa.assignments.empty:
            with st.expander("MM assignments", expanded=False):
                st.dataframe(
                    project.sa.assignments,
                    hide_index=True,
                    width="stretch",
                    alt="Exact SA_ID-to-MM_ID assignments supplied in the SA workbook.",
                )
        if project.sa.kind == "new":
            st.dataframe(
                sa_point_counts,
                hide_index=True,
                width="stretch",
                alt="Number of supplied source points for each SA curve.",
            )
        elif not project.sa.curves.empty:
            with st.expander("Parsed SA source values", expanded=False):
                st.dataframe(
                    project.sa.curves,
                    hide_index=True,
                    width="stretch",
                    height=360,
                    alt="Parsed SA voltage values by curve and supplied duration; missing points remain blank.",
                )
    with st.expander("SA workbook template", expanded=False):
        st.download_button("Download SA template", create_blank_template, "SA_template.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="sa_template_download")
    st.markdown("#### Validation")
    if project.peak_match_result:
        st.caption(project.peak_match_result.message)
    _issue_summary(issues)


def main() -> None:
    st.title("Voltage Envelopes")
    project, signature = _source_panel()
    top_warning = project.peak_match_result.warning_message if project.peak_match_result else ""
    if not top_warning and project.export_provenance_status == "invalid":
        top_warning = "Export manifest could not be verified. See Data & references → Validation."
    if top_warning:
        st.warning(top_warning)
    tabs = st.tabs(
        ["Summary", "All envelopes", "IC Heatmaps", "Data & references"],
        default="Summary",
        key="primary_tabs",
        on_change="rerun",
    )
    active_tab_index = next((index for index, tab in enumerate(tabs) if tab.open), 0)
    has_dashboard_data = all(
        frame is not None and not frame.empty
        for frame in (project.lg, project.ll, project.mm_blocks)
    )
    if has_dashboard_data:
        plot_container_width = _measure_plot_container_width() if active_tab_index < 3 else None
        voltage, reference, cases_available, mms_available = _view_controls(
            project, signature, active_heatmaps=active_tab_index == 2
        )
    else:
        plot_container_width = None
        voltage, reference = float("nan"), "Safety margin"
        cases, mms = [], []
        controls = {
            "index": None,
            "channel": "Max_all",
            "show_ic_lg": False,
            "show_ic_ll": False,
            "show_sa": False,
            "sa_by_mm": {},
            "selected_curves": {},
        }
    blocking_result = _blocking_result(project)
    if has_dashboard_data:
        if active_tab_index < 3:
            with tabs[active_tab_index]:
                with st.expander("Cases and MM points", expanded=False, key="case_mm_selection"):
                    cases, mms = _main_selection_controls(project, voltage, cases_available, mms_available)
                voltage_mms = mms_at_voltage(project.mm_blocks, mms_available, voltage)
                st.caption(
                    f"Selected: {len(cases)}/{len(cases_available)} cases · "
                    f"{len(mms)}/{len(voltage_mms)} MM points"
                )
        else:
            previous_cases = st.session_state.get("selected_cases", cases_available)
            cases = [case for case in previous_cases if case in cases_available]
            voltage_mms = mms_at_voltage(project.mm_blocks, mms_available, voltage)
            previous_mms = st.session_state.get("selected_mms", voltage_mms)
            mms = [mm for mm in previous_mms if mm in voltage_mms]
        controls = _sidebar_controls(
            project,
            signature,
            active_tab_index < 2,
            active_tab_index == 1,
            active_tab_index == 2,
            voltage,
            cases,
            mms,
        )

    with tabs[active_tab_index]:
        if active_tab_index == 0:
            if blocking_result:
                st.info(_blocking_result_message(project, "the summary"))
            else:
                _render_summary_view(
                    project,
                    signature,
                    voltage,
                    reference,
                    cases,
                    mms,
                    controls["index"],
                    controls["show_ic_lg"],
                    controls["show_ic_ll"],
                    controls["show_sa"],
                    controls["sa_by_mm"],
                    plot_container_width,
                )
        elif active_tab_index == 1:
            if blocking_result:
                st.info(_blocking_result_message(project, "individual envelopes"))
            else:
                _render_detailed_view(
                    project,
                    signature,
                    voltage,
                    reference,
                    cases,
                    mms,
                    controls["index"],
                    controls["channel"],
                    controls["show_ic_lg"],
                    controls["show_ic_ll"],
                    controls["show_sa"],
                    controls["sa_by_mm"],
                    controls["selected_curves"],
                    plot_container_width,
                )
        elif active_tab_index == 2:
            if blocking_result:
                st.info(_blocking_result_message(project, "IC screening heatmaps"))
            else:
                _render_ic_heatmaps(
                    project,
                    signature,
                    voltage,
                    cases,
                    mms,
                    plot_container_width,
                )
        else:
            _render_data_references(project, signature)


if __name__ == "__main__":
    main()
