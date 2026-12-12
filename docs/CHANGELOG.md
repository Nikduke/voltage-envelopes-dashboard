# Changelog and deferred work

## 2026-12-12 - retain ranked times from Analyser Results ZIPs

- Verify the [version 3 ranked-time contract](DATA_CONTRACT.md#version-3-ranked-points) and use the exported points in ranked heatmaps and workbook metadata. Legacy ZIP and loose inputs retain 4/20 ms.
- Report the chronological sustained duration separately. Reject ranked metadata disagreements and do not treat malformed new files as legacy exports.
- Checked native ordinary and PNI ZIPs for both 4/20 and 2/30 ms, including LG and LL screening. No hosted deployment.

## 2026-12-12 - sustained assessment consistency checks

- If the same Case/Run has conflicting fault labels, show the conflict and retain the verified ranked results without the inconsistent sustained data.
- Show effective limit differences to 12 significant figures. Reuse repeated successful comparisons within one measurement and MM only. Numerical tolerances and Analyser statuses are unchanged.
- Cover conflicting and missing labels, threshold changes and same-name upload replacement in the loader and Streamlit tests.

## 2026-12-10 - compact IC Heatmap assessment controls

- Place Assessment beside Withstand and Measurement, and default to Sustained SDPF when both methods are available. Preserve an explicit ranked choice while available, and keep ranked-only inputs and SIWL unchanged.

## 2026-12-08 - accept the strict Dashboard Results ZIP

- Add a third input route: one results-only ZIP plus one loose supported PSCAD input workbook and optional SA workbook, accepted in either upload order. Keep loose legacy and complete-project-ZIP behavior, including the existing numerical peak fallback.
- Classify result roles from ZIP member content, lock the four results to one archive, require exactly one canonical LG/LL/peaks gzip/manifest, and reject missing/duplicate/unexpected roles, mixed loose result files, multiple ZIPs and ambiguous workbook inputs. Exact schema-v1 manifest verification is required before the Results ZIP route is accepted; that route never uses legacy numeric fallback.
- Add bounded ZIP-member reads and a single-pass capped stream for nested peaks-gzip parsing. Record limits and unmeasured hosted memory headroom in [DATA_CONTRACT.md](DATA_CONTRACT.md).
- Update the uploader guidance and missing-PSCAD-workbook prompt. Add route, integrity, cap, legacy and real `07_Test_data` parity regressions; results are recorded in [VALIDATION.md](VALIDATION.md).

## 2026-12-06 — simplify representative peak matching

- Normalize and verify Case/Run/MM key uniqueness once at the loader boundary, including collisions exposed by identity normalization.
- Match the fixed LG/LL ranks with one indexed lookup of the validated peak table, avoiding the prior full-table copy and repeated key/value normalization. Remove the unused manifest verification flag.
- Verify the real 07 bundle at 4,264/4,264 points and record an isolated comparison timing plus full-suite results in [VALIDATION.md](VALIDATION.md).

## 2026-12-06 — match run peaks to representative envelopes

- Keep exact manifest verification as the strongest bundle check. If the manifest is absent or verifies LG/LL but not the selected gzip, compare all finite LG/LL `Max_all` points at 0.004 s and 0.020 s with their Case/Run/MM SFO/TOV peaks using the exporter’s 0.1 kV rounding.
- Enable run-resolved heatmaps only when all four measurement/rank groups and every eligible representative point match. A numeric match stays distinct from exact export-manifest provenance; invalid manifests, mismatched base CSVs, incomplete coverage and mismatched values keep representative heatmaps available.
- Put one concise failure warning above the view tabs and the detailed result/count in Data & references → Validation. No gzip keeps the normal CSV-only workflow without a failure banner.
- Record the independent match result in heatmap workbook metadata and the chart-ZIP provenance sidecar. See [VALIDATION.md](VALIDATION.md) for the real 07 bundle result and load overhead.

## 2026-12-06 — verify Envelope export bundles

- Discover optional `EnvelopeExportManifest.json` in ZIP and individual uploads; strictly validate schema v1 and exact SHA-256 bytes for selected LG/LL/optional run-peaks sources.
- When a present manifest is invalid, ambiguous or mismatched, warn and disable companion-derived Run/Fault heatmaps while keeping valid representative-envelope views available. Without a manifest, keep the previous workflow and label provenance unverified.
- Add provenance status to the IC Heatmaps page and results workbook metadata, and include `ExportProvenance.txt` in heatmap chart ZIPs without changing PNG layout or content.
- Add tests for exact ZIP/individual matches, stale and mixed files, malformed/duplicate manifests, duplicate candidates, CSV-only and no-manifest compatibility, and the synthetic LL/SDPF `1/3` versus `0/3` stale-gzip example. See [VALIDATION.md](VALIDATION.md) for results.

## 2026-12-06 — centralize IC threshold tolerance

- Define the existing `1e-9 kV` tolerance once in `limits.py` and use it in All envelopes, merged-envelope heatmaps and run-resolved heatmaps.
- Preserve each comparison's strict `>` operator and operand order. Boundary regressions cover the exact limit, one tolerance and values beyond it for both withstand and safety thresholds.
- Compared the complete 66 kV LL/SDPF screening and All-envelopes outputs on `07_Test_data` before and after; row counts and output digests match exactly. No performance change is claimed.
- Record the completed 07 browser acceptance in [VALIDATION.md](VALIDATION.md): approximate title-to-cell and cell-to-tick gaps, Case-token C and coincident marker were checked. The pixel gaps are visual measurements, not timing results.

## 2026-12-06 — current performance and maintainability audit

- Re-benchmarked the actual 07 project across startup, upload, heatmap and All-envelope reruns, screening, and 2× chart exports; documented the cache-memory boundary and measured risks.
- Recorded proposals for actual-server memory measurement, run-peaks screening, All-envelope browser profiling, the shared threshold tolerance and test-only dependency separation. No application behavior or source code changed for this audit.
- See [PERFORMANCE.md](PERFORMANCE.md), [OPTIMISATION_AUDIT_2026-11-06.md](OPTIMISATION_AUDIT_2026-11-06.md) and [VALIDATION.md](VALIDATION.md).

## 2026-12-06 — render downloaded charts at 2×

- Render Summary and All envelopes PNGs from their existing 1800 × 1050 logical figures at Kaleido scale 2, producing 3600 × 2100 px images without resizing the figure layout.
- Render IC heatmap panels at the same scale, including scaled footer typography, markers, gradients, spacing and wrapped notes. Keep the existing logical pagination and on-page charts unchanged.
- Keep PNG generation on demand and verify dimensions from the downloaded ZIPs.

## 2026-12-06 — restore Case-token Y choices in run-resolved heatmaps

- Offer detected case-name token dimensions on the Y axis in both merged-envelope and run-peaks modes. Run and conditionally available Fault type choices remain available in run-peaks mode.
- Preserve one control per token: if a token already selected on X, Group X by, or Split by is moved to Y, Y takes precedence and the conflicting control resets to its default.
- Keep the existing denominator semantics: eligible Case × MM envelopes in merged mode and eligible run/MM observations in run-peaks mode.
- See [VALIDATION.md](VALIDATION.md) for AppTest results and checked 07-test-data cell counts.

## 2026-12-06 — distinguish incidence and largest-excess heatmap cells

- Keep the deep-blue outline for the highest incidence cell(s), and add a bright-red dashed outline for the largest voltage excess in kV. When actual-limit breaches exist, the dashed marker selects the largest actual-limit excess; otherwise, it selects the largest safety-only excess. It uses the same cell bounds and stroke width as the blue outline and is drawn over it, leaving blue visible through the dash gaps.
- Add both marker keys to the page and downloaded-chart legends. Tests cover separate and coincident markers, shared bounds and stroke width, drawing order, and the safety-only fallback.
- Set the reversed Y range explicitly and disable Plotly auto-ranging to prevent an additional axis reversal/expansion. Later browser acceptance on 07 data checked the on-page spacing and markers; see [VALIDATION.md](VALIDATION.md) for approximate visual measurements and remaining viewport limits.

## 2026-12-06 — restore governing-cell cue and align heatmap margins

- Draw the existing governing-cell selection as a deep-blue outline on the webpage and include its key in both legends. The highest actual-withstand incidence governs; when no actual breach exists, the highest safety-threshold incidence governs. Equally ranked cells remain outlined.
- Use one Plotly layout for both the on-page heatmap and the downloaded PNG. Append the export legend and percentage explanation below the rendered plot instead of increasing the plot's bottom margin; reserve that footer space when splitting large matrices.
- Remove the obsolete figure-context branch and its separate export margins, minimum height, legend traces and annotations.

## 2026-12-06 — unify IC heatmap visual settings and axis spacing

- Audit confirmed that every Y-axis and both heatmap source modes already use one aggregation and figure-building path. The ranked-curve and run-peaks screeners remain separate only to respect their different input contracts.
- Centralize heatmap status colors, incidence scale values and the cell-percentage display rule so the plot and both legends cannot drift independently. Share figure sizing rules with paginated chart exports.
- Keep Case labels horizontal whenever the allocated column width fits; rotate them only when labels exceed the available width. Derive figure height from the row count and shared margins. The previous claim that this alone removed the browser-page blank band was not verified and has been withdrawn; see [VALIDATION.md](VALIDATION.md) for the distinction between serialized Plotly specs, static PNG rendering, and browser verification.
- Rendered the supplied 07 data at 66 kV, LL/SDPF (40 MM rows × 16 Cases): the same fixed gradient visibly differentiated 22%, 34% and 46% safety incidence, and the plotted x-axis labels were horizontal. Actual incidences in this sample are only 2% or 4%, so those red shades are necessarily close on the fixed linear 0–100% scale; the cell text preserves the exact values. See [VALIDATION.md](VALIDATION.md).

## 2026-12-05 — make IC Heatmap hovers concise and traceable

- Show actual-limit and inclusive safety-threshold exceedance counts as fractions of eligible observations.
- For a violating cell, show only the existing same-cell observation with the highest voltage/actual-withstand ratio and compare it to the actual SIWL/SDPF limit or, for safety-only cells, the matching safety threshold. Use named Case/MM/Run/Fault dimensions, retain nonredundant token/group/split scope, and show a recorded fault/run pair together once. Keep `Unclassified` visible without inventing fault detail; show positive excesses below 0.05 kV as `<0.1 kV`.
- Keep zero-cell identity and zero counts, no-data identity, displayed cell values, screening, colours, workbook output and Summary/All envelopes hover behavior unchanged.
- Add synthetic Streamlit AppTest/unit coverage for merged and run-resolved source modes, pooled token, MM, Fault and Run axes, fault availability, zero/no-data cells, small positive excesses and grouped-case ratio selection.

## 2026-12-05 — final run-resolved heatmap audit

- Corrected the run-mode legend denominator to “eligible run/MM observations”; legacy Case-token percentages retain “eligible Case × MM envelopes.” The same distinction is present in heatmap chart-export annotations and workbook metadata.
- Separate excluded run/MM observations from selected Case × MM pairs absent from the run-peaks file. Missing pairs are no longer counted as excluded run records.
- Verified both run-resolved and legacy modes using the supplied 07 test inputs; recorded the actual 66 kV LL chart ZIP, eligible-record counts, and warm rerun timing in [VALIDATION.md](VALIDATION.md) and [PERFORMANCE.md](PERFORMANCE.md).
- Regression suite: 102 passed; five non-blocking OpenPyXL Data Validation warnings while reading the supplied workbook.

## 2026-12-05 — add optional run-resolved IC Heatmaps source

- Add `RunEnvelopePeaks.csv.gz` as an optional IC Heatmaps source. It stores one row per Case/Run/MM with SFO and TOV peak values for LG and LL. SIWL screens the SFO point at ranked index 0.004 s; SDPF screens TOV at 0.020 s. Supplying this file replaces the merged source for IC Heatmaps only; Summary and All envelopes remain unchanged.
- In this mode, heatmap cells calculate incidence over eligible run/MM observations and can use Run or Fault type on Y. Fault type is offered only when labels are present. The standalone exporter reads the established `Statistic*.out` mapping and uses the same fault-code labels as the Results Analysis app; the envelope cache alone does not store the mapping.
- Without the optional file, the established ranked representative-envelope heatmaps remain unchanged. Invalid supplied run-peaks input blocks heatmap screening instead of silently changing interpretation.
- Add source validation, cached screening, AppTest coverage, and update the data contract, app reference, architecture, traceability, performance and validation records.

## 2026-12-05 — use the supplied representative envelopes for IC Heatmaps

- Inspected `07_Test_data`: each LGp/LLp source has one 250-sample ranked curve per Case × MM. Run and fault fields vary by ranked point and identify point provenance; they are not complete per-run curves.
- Withdraw the 4 December per-run source proposal. IC Heatmaps use the existing `LGp.csv` / `LLp.csv` inputs and count each eligible Case × MM representative envelope once.
- Removed the unused `RunEnvelopes.csv.gz` generation path from PSCAD Results Analysis; its optional dashboard-file setting now writes only the two ranked representative CSVs.
- Document that heatmap percentages describe representative-envelope incidence, not run incidence or run probability; source Run/Fault labels identify points above the selected thresholds only.
- Updated regression tests and the current data, architecture, performance and traceability documentation.

## 2026-12-05 — use incidence gradients for IC Heatmaps

- Remove `Fault_type` from the heatmap row choices because it describes ranked-point provenance, not separate fault-specific envelopes.
- Keep MM-by-Case heatmaps free of numbers; use amber/red intensity gradients for safety-only and actual incidence. Individual MM-by-Case cells have one observation and therefore use 0% or 100% gradient endpoints. For Case-token axes such as C-by-F, show pooled actual and safety percentages per cell, including intermediate colors. The workbook retains the detailed metrics.
- Place actual group values such as `C1`, `C3`, and `C4` visibly above their grouped Case columns.
- Update the app reference, data contract, traceability and regression coverage to match these display and interpretation rules.

## 2026-12-04 — tighten heatmap layout and preserve tab selections

- Give the shared on-page heatmap legend a deliberate status row and a responsive two-column incidence row, with visible 0%/100% endpoints and a short cell-text order note.
- Reduce heatmap cell hover to the row/column values and actual/safety exceedance counts, eligible denominators and percentages; remove repeated group/split context and individual observation details.
- Replace the long on-page heatmap captions and per-split panel count with one compact shared legend. It identifies categorical states, separate safety-only and actual-withstand 0–100% gradients, and the order of the two percentages.
- Hide the page figures' Plotly legend and reduce their bottom margin to keep long heatmaps compact. Report-chart ZIP figures retain their existing legend and annotation layout.
- Put split-value All/Clear controls inline before the chips; shorten group headers to values such as `S1` and add a narrow visual separator between groups.
- Add a tab-roundtrip regression check for voltage, Cases, MM points, detailed-envelope settings and heatmap settings, including a visit to Data & references.

## 2026-12-04 — compact selectors and LL heatmap default

- Default IC Heatmaps to LL while keeping LG available.
- Collapse the Cases and MM points selector panels by default under the analysis tabs, with selected/available counts visible while closed.
- Keep the heatmap before its downloads and shorten the interpretation text so the evidence remains the focus.
- Fix split-value chips rendered on the main page and make `run_checks.bat` return pytest's exit status.

## 2026-12-03 — add IC screening heatmaps

- Added **IC Heatmaps** after All envelopes and before Data & references. It reuses the existing Cases/MM selector panels and hides unrelated chart controls without changing their stored settings.
- Screens full, individual Case × MM LG or LL `Max_all` envelopes using the shared IC formula, local changeover, strict threshold counting and explicit exclusions. Added configurable Case-name dimensions, MM/fault rows, grouping, splitting, fixed-severity heatmaps and governing-cell context. Fault-type grouping is unavailable for the 05 dataset because its source `Fault_type` values are blank.
- Extended the existing results workbook with heatmap observations and aggregates. Added an on-demand heatmap panel ZIP with continuation images for large matrices. Existing Summary/All envelope report PNG export behavior is unchanged.
- Cache full screening by uploaded source content and IC-screen settings; matrix axes/groups/splits reuse that cached assessment. Figures are limited to the active tab.
- Added calculation, threshold, aggregation, UI, cache, workbook and ZIP tests. Latest full run: 87 passed, with six known OpenPyXL Data Validation warnings.
- Updated App Reference, Architecture, Data Contract, Traceability, Validation, Performance and this changelog; refreshed Graphify after the documentation update.

## 2026-11-25 — final audit cleanups

- Removed `ProjectData.loaded_at` and `ProjectData.load_seconds`; no app or test consumer used these values. Performance timings remain external audit measurements.
- Added accessible descriptions to the M.P.E. logo and project data/validation tables, with AppTest coverage for the rendered image and blocking/reference tables.

## 2026-11-07 — clarify paired limit selection and SA styling

- Documented that paired mode keeps the voltage-filtered SA multi-select available, defaults to curves mapped to selected MM points, and allows other same-voltage SA curves to be added.
- Recorded the deterministic SA color/dash assignment order and the palette's 36-style repeat boundary.

## 2026-11-06 — add paired IC/SA display and distinguish SA curves

- Added a third sidebar mode, **SA on LGp + IC on LLp**. It clears the two independent toggles, keeps the voltage-filtered SA selector available, and routes overlays to the requested plots on Summary and All envelopes. Clicking either standalone toggle exits paired mode; if the selected voltage has no compatible SA curve, paired mode clears and IC limits return on.
- Assigned each SA curve a stable cool color and distinct line dash, separate from the red Withstand and amber Safety margin IC lines. The same style is used in report PNGs generated from the figures.
- Added AppTest checks for paired state transitions, plot routing on both analysis views, voltage fallback and distinct SA styles.

## 2026-11-06 — make index range control both analysis views

- Show the ranked-index range control on Summary and All envelopes, preserving its selection when switching between the two.
- Apply the selected bounds as explicit Plotly x-axis limits as well as the existing row filter, so the chosen interval is visible and an earlier chart zoom cannot keep stale limits.
- Added AppTest coverage for both figures and the view-switch state.

## 2026-11-06 — reuse stable data across tab reruns

- Cache Case/MM option catalogs and the source-derived Data & references tables under the existing project-content signature, with a three-source-set limit.
- Data & references updates when project files change; analysis selections and chart controls do not affect it. Tab navigation still reruns Streamlit and re-emits the active view, but the cached source-derived work is reused. The chart-width sensor is skipped on this plot-free tab.
- Five warm 05-data Data & references AppTest reruns decreased from the previous 0.378 s median to 0.092 s; upload-signature invalidation, cache reuse and tab-specific sensor behavior are covered by regression tests. See [PERFORMANCE.md](PERFORMANCE.md).

## 2026-11-06 — use the MPE browser icon and prepare Community Cloud deployment

- Reused the exact MPE browser-tab icon from the Load Flow and Harmonics dashboards; the existing sidebar wordmark is unchanged.
- Documented private GitHub and Streamlit Community Cloud deployment using the app root, `master` branch and Python 3.12.
- Added an AppTest assertion that the favicon asset is present.

## 2026-11-05 — fold the SA MM assignments table

- Placed the SA workbook's full MM assignments table inside a collapsed section on Data & references, using the same section for valid and invalid SA sources.
- Deferred blank-template workbook generation until download; creating it directly takes about 15 ms and was unnecessary on every Data & references rerun.
- Removed a duplicated filename-test definition that Python had been silently overriding, and removed redundant outer container scopes around the existing Case/MM selector helper.
- Added AppTest coverage for the collapsed table, its assignment contents, and deferred template generation.

## 2026-11-05 — restore selector panels beneath the main views

- Keep Summary, All envelopes and Data & references as the top-level tabs. Restore Cases and MM points as separate, equal-width chip panels in Summary and All envelopes; neither selector is a tab.
- Hide Cases and MM points on Data & references because those selections do not change its source details or validation.

## 2026-11-05 — remove unused analysis code and share selection helpers

- Reused `available_cases()` and `available_mms()` in the sidebar instead of repeating their Case/MM union logic.
- Removed the uncalled per-curve peak-summary helper and its test, plus an unused SA loader import from the UI module; source parsing remains centralized in `data_loader.py`.
- Shared string conversion for summary and detailed hover arrays and removed a duplicate Max_all hover-template branch.
- Added coverage for Case/MM union results and the Summary curve's governing Run/Fault hover data.
- Full regression suite after cleanup: 64 passed, 5 `openpyxl` warnings.

## 2026-11-05 — hide unavailable SA controls

- Show the SA limits toggle and selector only when a valid curve is mapped to the selected voltage; a valid workbook with curves for another voltage no longer gets an unreadable-workbook message.
- Place the SA All/Clear controls in an equal-width row below their count so the full `Clear` label is visible in the sidebar.
- Keep the existing Cases and MM points selector panels below the Summary / All envelopes / IC Heatmaps / Data & references view tabs.
- Added regression checks against both a voltage without an SA curve and the actual 05 test-data workbook, which has a curve at 66 kV but not at 33 kV.
- Audited reuse and runtime: the app already shares selection, curve aggregation, IC comparison, chart building and cache helpers. Converted detailed-curve hover metadata once per figure rather than once per curve; 05-data warm All envelopes reruns improved from a 2.235 s median to 1.863 s. Plotly trace construction remains the main Python-side cost; no chart or engineering-data reduction was made because it could change behavior.

## 2026-11-05 — keep controls hidden until project data is ready

- On an empty startup or incomplete required upload, leave only the project-file controls and source feedback in the sidebar; show voltage, IC, SA and envelope controls after non-empty LG, LL and MM data are loaded.
- Mount the plot-width sensor only when those required inputs are available. The plot-width sensor declares `setStateValue`; selection chips declare and use `setTriggerValue` for click events.
- Added empty-startup, partial-upload and regression checks for both component setters. Confirmed a fresh browser session shows only the upload interface with no browser errors.
- Updated the 05 test-data SA curve row expectation from 491 to the current workbook's 241 populated points. Full suite: 61 passed, 5 warnings.

## 2026-11-05 — use only the SA mapping and curve

- Made `SA_Curves` and `MM_Assignment` the only required SA sheets. The app no longer validates, filters or plots from `SA_Types`; optional metadata and calculation sheets are ignored.
- Scoped available SA choices to curves assigned to MM points at the selected nominal voltage, using `MM_Assignment.MM_ID` → `MM_blocks.Group` → `Un`. Selected MM assignments are checked by default; users may add other curves mapped to that voltage.
- Removed the old `SAs` conversion workflow and changed the downloadable template to the two required sheets.
- Added parser, export, UI and real `05_Test_data/SA.xlsx` checks for the supplied curve and mapping format.

## 2026-11-05 — correct the on-page Summary legend

- Fixed the Streamlit Summary page so `Maximum envelope` is visible in the curve legend, with IC/SA limits still on their separate row below.
- Reduced the Summary-only gap between the plot and its legend rows; detailed-envelope page spacing is unchanged.
- Restored report PNG legend placement to the earlier approved layout after comparing the prior and changed downloads. The report export layout is independent of this page fix.
- Added regression coverage for the Summary page legend and report PNG placement.

## 2026-11-05 — add A4-ready report chart downloads

- Added one report-chart ZIP action beside the workbook action on each analysis view. It contains separate fixed-size 1800 × 1050 px LG and LL PNGs; at 17 cm wide, both fit on an A4 portrait page with captions.
- Summary exports keep curve and limit labels in one legend below the chart. All envelopes exports keep only the IC/SA limit labels in that legend.
- The Summary export includes the `Maximum envelope` label. Report PNG legend spacing preserves the approved layout.
- Added Kaleido and Chromium deployment dependencies and regression checks for fixed PNG dimensions, ZIP contents and export-only legend behavior.

## 2026-11-05 — keep voltage and channel pills label-sized

- Set the shared Voltage level and Envelope channel pill widgets to content width, so each chip follows its label instead of stretching to fill a row. Reduced horizontal padding on the channel pills so all four choices fit on one row at the standard sidebar width and wrap only when the sidebar is narrower.
- Kept the All envelopes channel options on the shared single-select pill helper and retained the AppTest check for its four options, Max_all default, single-select mode and wrapping.

## 2026-11-05 — optimize the 05 test-data All envelopes workflow

- Group detailed plot rows by Case/MM once, calculate the full/SFO/TOV IC comparisons together per measurement, and reuse the results for the violation tables and workbook.
- Store constant Case/MM hover labels once per Plotly trace while retaining point-level Run/Fault and phase identity.
- On the 05 dataset at 66 kV, the AppTest All envelopes rerun decreased from 11.458 s to 3.262 s, and row-selection rerun from 11.405 s to 3.161 s. The two serialized figures decreased from 19.22 MiB to 12.31 MiB. Browser drawing and network time are unmeasured; see [PERFORMANCE.md](PERFORMANCE.md).
- Added a regression check for the compact hover data and reran the full test suite.

## 2026-11-05 — split IC violations and compact the controls and legend

- Split All envelopes IC results into SFO (`Index_s < 0.020 s`) and TOV (`Index_s >= 0.020 s`) tables below both plots. Both follow the selected Withstand or Safety margin reference; each table ranks only its own segment and keeps grouped `Run (Fault_type)` labels.
- Changed voltage level from a segmented control to wrapping single-select pills, so additional levels flow onto new rows without stretching the last option.
- Bounded native Plotly legend heights and placed the IC/SA legend below the curve legend. Long curve lists scroll within the legend rather than extending the figure to show every label.
- Deferred SA violation calculations until actual exposure-time data is available. SA `Duration_s` values cannot be compared as violations against the envelope's ranked index, and source points are not interpolated.
- Added regression coverage for the exact 20 ms split, both legend-height bounds, wrapping voltage pills across all four 05-project levels, and the deferred SA comparison.

## 2026-11-05 — support both PSCAD workbook versions and repeated exports

- Recognize both `Input_Data_PSCAD_Python_v11*.xlsx` and `Input_Data_PSCAD_Python_0.11*.xlsx` input workbooks.
- Remove exact duplicate CSV rows during load and show a warning; different values sharing the same Case/MM/index still block plotting.
- Added regression coverage for the 05 second-project archive, its four voltage levels, and duplicate cleanup.
- Enable local Streamlit source reruns. `run_app.bat` starts a fresh server on the first free port from 8501 to 8510 and keeps its command window open for logs and Ctrl+C shutdown; it does not reuse an older server process.

## 2026-11-04 — remove redundant project-file actions

- Removed the project-level Reload and Clear buttons. Uploaded content is held in memory, so changed files already get a new content signature and load automatically; Reload only forced the same bytes through parsing again.
- Use the file uploader's X beside selected files to remove them. Case and MM point All/Clear controls remain with their respective selectors.

## 2026-11-04 — audit simplification and performance

- Reused the All envelopes LG/LL selections for manual-axis bounds and figures, avoiding a second filter/sort pass. The same AppTest workload improved from a 0.963 s to a 0.797 s median.
- Applied workbook formatting through the existing `ExcelWriter` workbook and removed the reopen/resave pass. The app-equivalent export improved from a 14.220 s to a 6.487 s median; sheet data and required formatting remain covered by tests.
- Removed the unused nearest-reference-crossing helper and unused imports/temporary figure dictionaries. Refreshed the performance, architecture and validation records and added a workbook-format regression check.
- The adaptive legend was not changed; its actual column layout still needs multi-width browser verification.

## 2026-11-04 — revised sidebar and upload workflow

- Restored both supported hosted input paths: one project ZIP or individual CSV/XLSX files, with mixed uploads rejected.
- Kept Voltage and IC reference in the left sidebar; Cases and MM points use separate bordered, equal-width chip sections on the main page. SA limits remain in the sidebar, are scoped to the selected voltage, and default compatible curves appear on the Summary LG plot.
- Replaced the manual Limits annotation row with native Plotly legend entries. Envelope curves come first; IC/SA limits follow with matching font and alignment. IC Withstand is reddish and Safety margin amber.
- Shortened the plot axis to `Envelope index (s)` and removed extra CSV and chart-image downloads, including Plotly's PNG camera button. Each analysis view has one results-workbook action; zoom and pan remain available.
- Simplified workbook assessment status to `Reference comparison on envelope index`, removing the longer time/compliance explanation from the exported report.
- Added AppTests for empty startup, ZIP and individual uploads, sidebar defaults and chip actions. Updated app reference, source contract, traceability, validation and performance records; refreshed Graphify after these changes.
- Kept SA selection scoped to project and voltage so changing the main-page MM selection does not reset the selected SA limits.
- Moved the All envelopes exceedance table below both plots and replaced its ranked-sample display with a grouped list of violating `Run (Fault_type)` pairs for `Max_all` rows.
- Replaced the guessed fractional legend sizing with a hidden responsive width sensor. Pixel entry widths now use the rendered chart width and the longest label, capped at three columns; IC/SA limits remain aligned on a separate row below all curves.

## 2026-11-04 — initial hosted upload and compact-control layout (superseded)

- Replaced the local server-folder fallback and multi-file uploader with one in-memory project ZIP containing LGp, LLp, the PSCAD input workbook and optional SA.xlsx / SA_*.xlsx.
- Put short Reload and Clear buttons together. Source ZIP discovery and parsed project data remain content-keyed; Reload changes only the active session's project-load key.
- Moved shared Voltage level and IC reference chips into the sidebar. Stacked Cases and MM points in distinct bordered, equal-width checkbox grids, with All/Clear beside each section title.
- Removed curve-peak tables from the app. Added an All envelopes exceedance table ranked by integrated excess above the selected IC reference on the ranked index; row selection highlights the matching plot curve.
- Made case/MM legend labels compact and put IC/SA names in a dedicated Limits row. Removed assignment/comparison qualifiers and source-document filenames from the plot key and tooltip.
- Removed the synthetic SA example download and raw normalized source-point table from the UI. Kept supplied SA points in the results workbook and hid `Source_Document` in the app table.
- Updated app reference, data contract, architecture, traceability, validation and performance documentation; Graphify map refreshed after validation.

## 2026-11-04 — MPE sidebar branding

- Added the MPE wordmark to the top of the left sidebar, matching the Harmonics dashboard.

## 2026-11-04 — first implementation

- Created a standalone Streamlit/Plotly app under `01_App` with read-only source loading, source-aware cache, grouped validation, detailed and independent summary views, MM-specific IC references, explicit SA import/assignment, legacy conversion, and exports.
- Added blank and synthetic SA workbook helpers for development and tests; the synthetic example is not part of the final app UI.
- Added regression tests and documentation for source/index semantics and unknown SDPF/legacy SA basis.
- Deferred: chronological TOV reconstruction/compliance, SA V–I and energy calculations, manufacturer datasheet digitisation, and inferred/extrapolated sub-0.1 s withstand values.

## 2026-11-04 — Summary-first UI and revised SA/IC contract

- Made Summary the default view; moved individual envelopes to a separate tab and source/reference/validation detail to the final tab.
- Replaced voltage, case and MM dropdowns with visible choices; increased chart height and moved phase/index/manual-axis controls into the detailed view.
- Switched the SA parser to the wide `SA_Curves` contract, kept exact IDs and blanks, retained all 14 `SA_Types` fields, and reduced required assignments to exact `MM_ID`/`SA_ID`.
- Removed WLs from source discovery and used only `MM_blocks` for IC. Added upload-set replacement and a clear action.
- Made the results workbook the single primary export and included the supplied SA source values when available; CSV and chart images are in More downloads.
- Added traceability across source evidence, modules, tests and browser acceptance checks.


### Sustained SDPF companion

- Added a distinct, manifest-verified Sustained SDPF heatmap view based on Analyser outcomes, with effective workbook limit checks and separate unassessed counts.
- Existing ranked SIWL/SDPF and v1 upload workflows are unchanged.
