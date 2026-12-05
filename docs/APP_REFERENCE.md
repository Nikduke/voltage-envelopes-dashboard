# App purpose and UI decisions

## App purpose

The app answers: **for the selected voltage level, Cases, MM points and references, what do the highest selected LG and LL representative envelopes look like, and which observations exceed the IC reference?** Summary is the main dashboard and shows one maximum envelope per measurement. All envelopes is the separate investigation view for individual ranked curves and IC exceedance ranking. IC Heatmaps screens either merged Case × MM envelopes or optional per-run/MM peaks. Data & references is the final tab for source details and validation.

The app is a hosted, upload-and-inspect dashboard. It reads project snapshots in memory; it does not poll or monitor a live system.

## Primary flow

1. **Sidebar:** upload one project ZIP or the individual LGp/LLp CSVs and a PSCAD workbook named `Input_Data_PSCAD_Python_v11*.xlsx` or `Input_Data_PSCAD_Python_0.11*.xlsx`, optionally with `SA.xlsx`. Use the uploader's X beside each file to remove it; changed uploads load automatically.
2. **View controls:** choose voltage from wrapping single-select chips and the IC reference from the two-option segmented control in the sidebar. Below the view tabs, Summary, All envelopes and IC Heatmaps show a collapsed **Cases and MM points** section with current selection counts. Expand it to change the Cases and MM point chips; the selected values are shared across the three analysis views. Data & references omits these selectors because they do not affect source details or validation. The SA toggle and limit chips appear in the sidebar only when a valid curve is mapped to an MM point at the selected voltage. The available curves are mapped through `MM_Assignment.MM_ID` → `MM_blocks.Group` and filtered by `MM_blocks.Un`; assignments to selected MM points are checked by default, and same-voltage alternatives can be added. On All envelopes, the index range and envelope channel are inside Envelope controls.
3. **Summary:** read the full-width LG and LL maximum-envelope plots.
4. **All envelopes:** inspect individual curves and the IC exceedance tables. Selecting a table row highlights the matching Case/MM curve.
5. **IC Heatmaps:** LL is selected by default. Without `RunEnvelopePeaks.csv.gz`, screen the selected LL representative `Max_all` curves; with it, screen fixed SFO/TOV peaks for each available Case/Run/MM record. LG remains selectable. Summary and All envelopes always continue to use the uploaded LGp/LLp source files.
6. **Data & references:** inspect source details, IC/SA conventions and the two-sheet SA template. Validation is last on this page.

The upload contains `LGp.csv`, `LLp.csv`, and `Input_Data_PSCAD_Python_v11*.xlsx` or `Input_Data_PSCAD_Python_0.11*.xlsx`; it may also contain `SA.xlsx` or `SA_*.xlsx`. The app rejects a ZIP mixed with individual files. All sources are read in memory and there is no local-folder control.

On an empty startup, or while required project inputs are incomplete, the sidebar shows only the project upload interface and any source-selection or missing-file feedback. Voltage, IC, SA and envelope controls appear once non-empty LG, LL and MM data are available. The plot-width sensor also mounts only when those dashboard inputs are ready.

Voltage and IC controls are shared across Summary and All envelopes. Moving controls into the sidebar does not change calculation speed: selector changes rerun the Streamlit script, while source discovery and parsed project data are cached by uploaded content identity.

## Selection layout

The Summary / All envelopes / IC Heatmaps / Data & references tabs are at the top of the main page. Under each analysis tab, a collapsed **Cases and MM points** expander keeps the chart area in view on first load; a short caption beneath it shows selected/available counts. Expanding it reveals the existing two bordered selector panels side by side. Chips keep their natural width and wrap in reading order. Headings show counts inline, for example `Cases (6/6)` and `MM points (8/8)`, with All and Clear beside the relevant heading. The selections are shared across Summary, All envelopes and IC Heatmaps; Data & references has no selector because it does not depend on either selection.

IC reference is a two-option segmented control: Safety margin comes first and is selected by default; Withstand is second. Voltage levels and Envelope channel use wrapping, single-select chips sized to their labels, not stretched to fill a row. Envelope channel uses compact horizontal padding so all four choices fit on one row in the standard sidebar; they wrap only when the available sidebar width is narrower. The SA limits toggle and selector appear only when at least one valid SA curve is mapped to an MM point at the selected voltage. If none is available for that voltage, both controls are hidden. The SA All/Clear buttons use an equal-width row below the count so both labels remain fully visible in the sidebar. Available curves are assigned to any MM point whose `Un` matches the selected voltage. Curves assigned to selected MM points are checked by default; users can add other curves mapped to that voltage. Each selected curve is shown once as an LG reference overlay. SA curves remain LG-only. The complete `MM_Assignment` table is inside a collapsed **MM assignments** section on Data & references. The SA workbook template is generated only when its download is requested.

When compatible SA curves exist, **SA on LGp + IC on LLp** is a third sidebar mode. It clears the two standalone toggles, keeps the multi-select SA selector visible, and places the selected SA curves on LGp and the selected IC reference on LLp in Summary and All envelopes. The SA choices remain limited to the selected voltage; curves assigned to the selected MM points are checked by default, and other same-voltage curves can also be selected. Clicking either standalone toggle exits paired mode. If a voltage change leaves no compatible SA curve, paired mode is cleared and IC limits return on.

Envelope controls is a collapsed sidebar section shown on Summary and All envelopes. Its index range is shared by both views; selected bounds filter the plotted ranked-index samples and explicitly set the LG and LL x-axis limits. The Envelope channel chips appear only on All envelopes. Data & references has no envelope controls. There is no advanced chart-axis panel because the app uses automatic voltage bounds.


## IC screening heatmaps

IC Heatmaps is a separate main-page tab after All envelopes and before Data & references. It reuses the Cases and MM points selectors below the view tabs; they are collapsed by default and do not move into the sidebar. The tab hides chart-only controls that do not apply. Its defaults are SDPF withstand and LL; LG remains available as an explicit choice. It supports two input modes. Without `RunEnvelopePeaks.csv.gz`, it screens the supplied `LLp.csv` or `LGp.csv` representative curves with the existing 20 ms ranked-index changeover. If the optional run-peaks file is supplied, it replaces the merged curves for IC Heatmaps only and the app screens one record per Case/Run/MM at a fixed ranked point: 0.004 s for SIWL or 0.020 s for SDPF. Summary and All envelopes always continue to use the ranked LGp/LLp files.

In run-resolved mode, the Y choices include `MM element` and `Run`, plus `Fault type` only when the file contains usable fault labels. Each cell percentage is the number of eligible run/MM records exceeding the selected threshold divided by eligible records in that cell. This denominator applies to every Y choice in this mode, including MM rows. Missing/invalid peak records and absent Case × MM pairs are excluded; absent pairs are listed separately and are not counted as run/MM observations. A run-peaks file with invalid structure or values blocks heatmap screening; it does not silently fall back to merged-envelope mode. Fault labels are read by the standalone exporter from the project `Statistic*.out` files using the same PSCAD mapping as the Results Analysis voltage-envelope path (`1` → `AG`, `4` → `ABG`, `7` → `ABCG`, `8` → `AB`, `11` → `ABC`, and `0` → `None`). The Analysis app cache itself does not contain this mapping, so fault grouping is unavailable if no Statistics files can be read.

The following ranked-curve rules describe merged-envelope mode, which remains active when no run-peaks file is supplied.

Each eligible Case × MM representative envelope is assessed once. The app checks its finite ranked-index samples in the selected segment (`Index_s < 0.020 s` for SIWL, `Index_s ≥ 0.020 s` for SDPF) against the matching MM-specific IC reference. A curve exceeds a threshold if any sample in that segment is strictly above it (with the existing numerical tolerance). Actual withstand exceedance is included in the safety-threshold exceedance count. The selected withstand peak is the threshold; Safety margin is that peak divided by 1.15. SDPF references are converted from RMS to kV peak using the existing project convention. The index split is not elapsed simulation time.

The CSVs contain one rank-merged curve per Case × MM, not a separate complete curve for each Run. `Run` and `Fault_type` on each ranked row identify the source of that particular point. A curve may contain points attributed to several Runs or fault types. Those fields can show which sources contributed points above a threshold, but they do not recover all run-level curves or support a simulation-run percentage. Heatmap incidence is the number of violating Case × MM envelopes divided by eligible Case × MM envelopes.

In merged-envelope mode, the default matrix has one column per Case and one row for all selected MMs. Optional structure controls can put an auto-detected Case-name dimension on an axis, group columns, or split the view into panels. `MM element` is available as a row choice; `Fault_type` is deliberately omitted because it identifies the source of an individual ranked point, not a complete fault-specific curve. Split values default to all available values; compact All/Clear actions sit at the start of the split-value chip row. Group headers show the actual group values (for example `C1`, `C3`, `C4`) above the columns, with a narrow separator between adjacent groups. Labels omit dimensions already represented by the axes while keeping distinct cases distinguishable.

Cells use status colours: green means no exceedance, amber means safety-threshold-only, red means actual withstand exceeded, and grey means no eligible observations. Actual withstand takes precedence over safety-only. Amber intensity maps safety-only incidence from 0–100%; red intensity maps actual-withstand incidence from 0–100%. In merged-envelope mode, `MM element` (or `None`) on Y has no numeric labels; a single Case × MM cell naturally has only the 0% or 100% endpoint. With a Case-name token such as `C` on Y, each cell also shows actual-withstand exceedance percentage on top and safety-threshold exceedance percentage below. Those percentages divide violating Case × MM representative envelopes by eligible Case × MM representative envelopes in the cell; the bottom safety-threshold percentage includes actual withstand exceedances. In run-resolved mode, percentages appear for all Y choices and use eligible run/MM observations in the cell. There is no governing-cell outline. Missing Case × MM curves/pairs, invalid limits and segments/peaks without usable values are reported as exclusions, not shown as safe cells.

Hovering a cell shows its actual scope—Case, MM element, Run, Fault type, or the selected case-token/group/split values—and actual-limit and safety-threshold exceedance counts as fractions of eligible observations. It uses these dimension labels instead of generic row/column labels. The safety-threshold count includes actual-limit breaches. A cell with breaches shows one governing observation: the eligible record with the largest voltage-to-actual-withstand ratio in that cell. Exact Case/MM/Run/Fault identity already present in that governing observation is omitted from the scope line, so it appears once; nonredundant case-token, group and split scope remains visible. A recorded fault and run stay together, for example `Fault: AG (Run 4)`. `Unclassified` remains visible as the axis value without inventing a fault detail. The final line compares an actual breach with the selected SIWL/SDPF limit, or a safety-only breach with the matching safety threshold; positive excesses below 0.05 kV display as `<0.1 kV`. A valid zero cell shows its full identity and zero counts; a cell without eligible observations shows its identity and `No eligible data`. Ranked indices and detailed result lists remain in the workbook.

These are representative-envelope screening incidences, not simulation-run probabilities or an insulation-compliance conclusion. They do not establish sustained overvoltage or SA performance. SA overlays are not part of IC screening.

The page uses one compact shared legend with green/grey status swatches and amber/red 0–100% incidence gradients. It explains displayed cell percentages and names the active denominator: eligible Case × MM envelopes in merged mode or eligible run/MM observations in run-resolved mode. Plotly's page legend is hidden to keep long heatmaps compact. Split controls omit the redundant panel count and explanatory paragraphs. Cases, MM points, voltage and per-view settings persist when switching tabs, including Data & references. Heatmap panels appear before their download actions. The results workbook retains screening settings, eligible source observations (Case × MM envelopes or Case/Run/MM records), thresholds, counts, percentages and separately classified exclusions. The report-chart ZIP contains only panels currently displayed in the app, keeps its separate chart legend and interpretation key, and paginates large matrices. PNG rendering occurs only after requesting the ZIP; normal tab navigation uses the bounded source-content/settings screening cache and builds figures only for the active tab.
## Exceedances and legend

All envelopes places the LG and LL plots above two IC tables: **SFO part violations** for `Index_s < 0.020 s` and **TOV part violations** for `Index_s >= 0.020 s`. Both use the selected Withstand or Safety margin basis, and the 20 ms point belongs to TOV. Each table keeps one row per measurement, Case and MM point, even when several runs exceed the reference. For `Max_all`, **Runs with exceedance** lists the unique `Run (Fault_type)` pairs from samples above that part of the IC reference, such as `1 (AG), 12 (ABG)`. The labels come directly from the result CSV; no separate fault-code lookup is inferred. Run/fault labels are omitted for phase-specific channels, consistent with the source contract. Rows are ordered by descending part-specific integrated positive excess, then peak excess. Selecting a row highlights its Case/MM curve in the matching plot. Summary has no curve-peak table.

SA curves remain visual references only. Their `Duration_s` axis is elapsed time, while the envelope x-axis is a ranked index; the app does not report SA violations until actual exposure-time data is available.

Each plot presents one visually aligned key using native Plotly legend rows: envelope curves first, then a limits row for IC and SA traces. The Summary curve row explicitly includes `Maximum envelope`; its legend rows sit closer to the chart than the detailed-view legend rows. A small hidden width sensor reads the main chart container width; the Plotly figure width and pixel entry widths are recalculated from that measurement and the longest visible label, with up to three columns. Each legend has a maximum height and uses Plotly's native scroll when its entries exceed that space, so the chart does not grow to fit every curve label. Both rows start at the same left edge and use the same columns and font. IC Withstand is reddish; IC Safety margin is amber. Clicking a legend item toggles the corresponding trace.

SA references receive deterministic color/dash styles in sorted `SA_ID` order from the loaded workbook. The six-color cool palette and six dash patterns distinguish SA references from each other and from the reddish Withstand and amber Safety margin IC limits; the 36 color/dash combinations repeat for additional IDs. The same styles are used in report PNGs because export starts from the on-page figures.

The x-axis is labelled `Envelope index (s)`. The underlying source index is not a waveform timeline; that interpretation is documented here and in the data contract rather than in the plot label.

## Report chart downloads

Each analysis view has one **Download report charts (.zip)** action beside the results workbook. The ZIP contains separate LG and LL PNGs at a fixed 1800 × 1050 px size, independent of the browser window. At 17 cm wide each image is about 9.9 cm high, so the pair fits an A4 portrait page with a caption under each. Summary exports retain the `Maximum envelope` curve label and limit labels in one legend below the x-axis title. All envelopes exports keep the IC and SA limit labels in that legend and omit the many Case/MM curve labels. Export layout is prepared on cloned figures and keeps the original approved report-legend placement; on-page Summary spacing is controlled separately.

Static PNG generation uses Kaleido and Chromium. `requirements.txt` pins Kaleido, and `packages.txt` installs Chromium for Streamlit Community Cloud.

## Dashboard principles reused

The implementation selectively reuses layout and interaction patterns observed in the local Harmonics, Load Flow and FS Sweep dashboards. Those projects were inspected read-only on 4 November 2026; their files were not changed.

The browser tab uses the same MPE icon asset as the Load Flow and Harmonics dashboards; the larger MPE wordmark remains in the left sidebar.

| Principle | Reference observed | Applied here |
|---|---|---|
| Put the main analysis first | Harmonics tabs and Load Flow plot-first page hierarchy | Summary opens first and presents two large charts before reference details. |
| Keep controls near the analysis | Load Flow visible equipment selection | Voltage, IC and SA choices are in the left sidebar; Cases and MM chips sit above the views on the main page. |
| Make every choice visible and equal | Load Flow equipment selector | Voltage and Envelope channel use label-sized single-select wrapping chips; channel chip padding keeps four options on one standard-width row. Cases/MM use visible chips and inline counts; no dropdown hides the choices. |
| Keep less-used controls out of the main canvas | Local dashboard control patterns | Additional envelope and axis controls are collapsed at the bottom of the sidebar. |
| Use a responsive native legend | Load Flow automatic sizing, adapted with live chart width measurement | Plotly uses measured chart width and label length to set pixel-width entries, caps legend height with native scrolling, and keeps limits after curves. |
| Keep hosted sources separate from development folders | Harmonics uploader treatment | One ZIP or individual files are uploaded; no server-folder control appears. |
| Keep validation available after analysis | Harmonics grouped validation | Validation stays at the bottom of Data & references. |
| Cache source parsing, not every view state | Harmonics and Load Flow source-cache patterns | Upload discovery and parsed sources are cached; selections and figures are derived from cached frames. |
| Match interactions to data freshness | Dashboard monitoring-vs-analysis principle | No polling is added because project inputs are uploaded snapshots. |
| Keep MPE branding consistent | Harmonics dashboard wordmark | The MPE logo appears above Project files in the left sidebar. |

### Reference files inspected

- Load Flow dashboard controls and legend: `C:\Users\AndreyNikishin\MY_Code\Dashboards\LF_dash_app\Murakami\01_App\equipment_pills.py`, `plotting.py`, and `docs\APP_REFERENCE.md`.
- Harmonics dashboard MPE sidebar wordmark and source/validation treatment: `C:\Users\AndreyNikishin\MY_Code\Dashboards\Harmonics_dash_app\Murakami\01_App\app.py` and `assets\mpe_app_wordmark.png`.
- FS Sweep legend and plot sizing: `C:\Users\AndreyNikishin\MY_Code\Dashboards\FS_Sweep_Visualizer\fs_sweep_app_spline.py`.

These examples informed layout and interaction only. Their calculations, selection semantics and project-specific data handling were not copied.

## Summary meaning

At each source index, Summary takes the highest selected value independently and retains the winning Case/MM/Run/Fault type for hover and export. The IC trace follows the MM governing that point. Selected SA reference curves appear only on LG. The All envelopes tab focuses on individual curves that exceed the selected IC reference.

In paired limit mode, IC appears only on LL and the selected SA reference curves remain on LG.

## Export hierarchy

Each analysis tab has one results workbook download with selected data, exceedances, reference comparisons, validation, metadata, supplied SA assignments and curve points. The main views do not offer separate CSV, PNG or SVG downloads, and Plotly's PNG camera button is hidden while zoom and pan remain available. The two-sheet SA template is available under Data & references; the legacy conversion workflow has been removed.

The app does not expose a synthetic SA example download or the normalized source-point table as a separate view.
