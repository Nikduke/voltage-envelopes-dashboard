# Architecture

## Data flow

```text
One session ZIP or individual-file upload
    -> data_loader.py (in-memory discovery and strict role matching for LGp, LLp, MM, optional SA and optional run-peaks sources)
    -> source discovery cache (uploaded file bytes)
    -> project-data cache (selected source content signature)
    -> validation.py (CSV, MM_blocks and cross-source findings)
    -> analysis.py (case/MM/index filtering, pointwise maxima, IC exceedance area)
    -> limits.py (shared project IC convention)
    -> ic_heatmaps.py (merged representative-envelope screening or optional per-run peak screening, then grouped incidence)
    -> sa_data.py (wide SA workbook parsing, gaps, exact assignment validation)
    -> plots.py (Summary and individual LG/LL figures, focused curve, native curve/limit legend)
    -> app.py (Summary / All envelopes / IC Heatmaps / Data & references)
    -> exports.py (results workbook)
    -> chart_exports.py (fixed-size report PNGs; app figures are cloned before export)
```

## Module responsibilities

- `data_loader.py` recognizes `LGp.csv`, `LLp.csv`, both `Input_Data_PSCAD_Python_v11*.xlsx` and `Input_Data_PSCAD_Python_0.11*.xlsx`, new-format `SA.xlsx`/`SA_*.xlsx`, and optional `RunEnvelopePeaks.csv.gz`. It reads ZIP members or individual uploads in memory, removes exact duplicate CSV rows while retaining a validation warning, rejects mixing the two input modes and never scans a local folder. Excel reads use context managers. Uploaded-content digests key source identity.
- `validation.py` reports missing input and source integrity findings. Blocking LG/LL or supplied run-peaks CSV errors suppress the affected chart or heatmap mode. SA source errors disable that SA input without blocking envelope/IC use.
- `analysis.py` filters exact Case/MM/index selections, computes pointwise maxima, and calculates ranked-index exceedances. The All envelopes view calculates the full, SFO (`Index_s < 0.020 s`) and TOV (`Index_s >= 0.020 s`) IC comparisons together for each measurement, including part-specific over-limit areas, then reuses those results for tables and workbook output.
- `limits.py` holds the shared MM_blocks IC formula and project changeover/margin constants. It supports the same formula for All envelopes and individual IC screening settings; LG and LL columns remain independent.
- `ic_heatmaps.py` keeps merged representative-envelope screening as the no-extra-file mode. When the optional run-peaks source is present, it screens one `(Case, Run, MM_ID)` row at the fixed SFO/TOV point selected by SIWL/SDPF, then aggregates eligible run/MM observations by Case, MM, Run or available fault type. This mode can calculate per-cell incidence because the source retains each run/MM peak; it does not alter Summary or All envelopes. Both modes reuse the shared MM-specific IC formula, record exclusions and aggregate threshold counts. Neither mode compares SA curves with ranked-index data.
- `sa_data.py` requires only wide `SA_Curves` and exact two-column `MM_Assignment`, preserves blank curve values as missing long-form rows, and ignores `SA_Types` and helper sheets. `app.py` derives SA voltage availability by joining each MM assignment to `MM_blocks.Group` and reading `Un`; it checks curves assigned to selected MMs by default and allows other curves mapped to that voltage. The old `SAs` conversion path has been removed.
- `plots.py` groups detailed envelope rows by Case/MM once per figure and plots supplied SA source points with gaps disconnected and no interpolation. The Summary IC trace follows the governing MM; All envelopes keeps one IC trace per selected MM. Per-trace Case/MM metadata avoids repeating those constant labels for every hover point. Curves, IC and SA limits share aligned native Plotly legends; columns adapt to chart width and labels, while a maximum legend height adds native scrolling for long curve lists.
- `plots.py` builds all IC heatmap figures through one builder for every Y axis and both input modes. The screeners remain source-specific because ranked merged curves and fixed per-run peak records have different data contracts; their results feed the same aggregation and plot path. Heatmap values, status colors and incidence gradients come from shared constants used by the figure and both legends. On-page heatmaps hide their per-figure legend in favor of one shared status/incidence key; grouped columns show their actual values above the columns with a narrow separator. In merged representative-envelope mode, only Case-token Y views render pooled actual/safety percentages; MM-by-Case remains color-only because each cell has one envelope. In run-resolved mode, all Y choices render percentages over eligible run/MM observations. The page key and PNG footer name the same denominator. The heatmap ZIP uses this same figure builder and margins, then appends the status/incidence key and percentage explanation below the rendered plot. Pagination reserves space for the footer. Case labels rotate only when the allocated column width cannot fit them.
- SA IDs use stable cool colors and different line dashes; the palette avoids the established reddish Withstand and amber Safety margin IC colors.
- `exports.py` carries selected filters, provenance and interpretation metadata into the results workbook. If SA is present, its exact assignments and normalized source points are included. Worksheet formatting is applied before the single workbook save.
- `chart_exports.py` clones Summary and All envelopes Plotly figures for fixed-size 1800 × 1050 px report PNGs, and packages LG/LL images into one ZIP. Report charts use one legend below the plot: Summary keeps curve and limit labels; All envelopes hides Case/MM labels but retains IC/SA limit labels. IC heatmap ZIPs use the shared heatmap layout and append the status/incidence key and percentage explanation below each plot. App legends remain unchanged apart from the governing-cell key.
- `app.py` owns the ZIP or individual-file uploader, content-width wrapping single-select voltage and envelope-channel pills, sidebar controls, main-page Cases/MM chips, four-tab navigation, SFO/TOV table selection and results-workbook/report-chart actions. Widget controls that are rendered only on one tab use session persistence across lazy tab reruns. IC Heatmaps reuses the existing Cases/MM selectors, hides unrelated chart controls, caches source screening by content and assessment settings, and renders only active grouped panels. Run-peaks Y axes are enabled only in the optional per-run mode, and Fault type is offered only when labels exist. SA curves remain visual overlays; no SA violation calculation is made while envelope x values are ranked indices rather than exposure times.
- The paired SA/IC sidebar mode is available only at voltages with compatible SA curves. It routes selected SA curves to LG and IC to LL; clicking either standalone limit toggle exits paired mode.

## Deployment and performance

`.streamlit/config.toml` enables headless hosting and leaves network binding to the host. For local use, `run_app.bat` selects the first available port from 8501–8510, starts a fresh foreground server in the visible command window, and opens the browser. The window shows server logs and owns Ctrl+C shutdown; closing the browser tab does not stop the process. The launcher does not reconnect to or reuse an older server. User uploads remain in Streamlit session state and are not written to the app folder.

Report PNG generation requires Kaleido and Chrome/Chromium. `requirements.txt` pins Kaleido; `packages.txt` installs Chromium on Streamlit Community Cloud. Images are rendered only when the user requests the ZIP download.

ZIP/file discovery and parsed project data are cached for at most three source snapshots. Case/MM option catalogs and the source-derived Data & references tables use the same content signature and three-entry bound, so they are reused across tab reruns and invalidated when any selected project file changes. Data & references does not depend on chart selections and skips the chart-width sensor. Selector changes filter cached frames; the All envelopes selection is shared by its axis controls and figures. IC screening reuses one full source-level result per content/settings signature (bounded to three entries) across its aggregation controls. Figures are built for the open tab. The app is a manual snapshot viewer and does not poll, create a database/API or parallelize the current workload. The 05 test-data workflows and measured before/after timings are recorded in [PERFORMANCE.md](PERFORMANCE.md).

## Traceability

[TRACEABILITY.md](TRACEABILITY.md) connects UX/engineering requirements to modules, data fields, tests and browser checks.
