# Optimisation audit — 6 November 2026

## Status and scope

The audit identified source-derived work repeated on tab reruns. Its low-risk follow-up is now implemented: Case/MM catalogs and the static Data & references table model are cached by the project source signature, with three entries per cache. No calculations, inputs, displayed values, or user-facing behavior changed.

The audit follows `Code Simplification and Performance Audit` in the Codex attachment. The prompt also names `docs/CURRENT_CONTEXT.md`, `docs/ANALYSIS_METHODS.md`, and `pyproject.toml`; these files are absent from this app. I used the present `AGENTS.md`, README, app architecture/data/performance/validation/traceability documents, source code, and tests. Where an older record differed from the current code or refreshed test data, the current code and measurements were treated as authoritative.

The 05 test project contains 133,000 rows in each LG/LL CSV, eight cases, 67 result MM points, and 68 configured MM points. At 66 kV, the selected view contains 40 MM points and 80,000 rows per measurement. The parsed LG, LL, and MM DataFrames use 37.08 MiB by `memory_usage(deep=True)`.

## A. Performance baseline

### Method

- `run_checks.bat` ran the full project test suite.
- Streamlit `AppTest` timings include the Python script run and Streamlit element/figure serialization. They exclude the browser's JavaScript, chart painting, network transfer, and hosted latency.
- The AppTest workload used the actual 05 files uploaded individually: 23,235,373 bytes across the v11 workbook, LG CSV, LL CSV, and `SA.xlsx`.
- Direct stage timings used the parsed 05 project and the 66 kV selection. Repeated medians are reported where repeated.
- Cold readiness used three fresh local Streamlit processes on a test port and an HTTP 200 from `/_stcore/health`. The existing server on port 8501 also returned HTTP 200.
- Report and workbook exports were generated in memory; no export file was written to a source folder.

### Measurements

| Workflow | Current measurement | Notes |
|---|---:|---|
| Cold Streamlit server readiness | Median 1.297 s; range 1.247–1.677 s, 3 fresh processes | Health endpoint returned `200 ok`; excludes browser startup and first browser paint. |
| Uncached individual-file upload and Summary | 1.263 s, 1 run | Actual 05 inputs, uploaded separately. |
| Warm Summary rerun | Median 0.431 s; range 0.423–0.464 s, 5 reruns | Same AppTest session and project. |
| Warm All envelopes at 66 kV | Median 1.602 s; range 1.498–1.694 s, 5 reruns | Same session; 361 LG and 360 LL traces. |
| Violation-row selection rerun | Median 1.737 s; range 1.667–1.773 s, 5 reruns | Selection rebuilds the active detailed figures to apply the selected-curve highlight. |
| Data & references render | Median 0.378 s; range 0.334–0.473 s, 5 reruns | ZIP-upload AppTest session; charts are not rendered on this tab. |
| Direct project load and validation | 0.518 s, 1 load | Captured by the then-present `ProjectData.load_seconds` field before its removal in the 25 November cleanup; parsed 266,000 CSV rows plus workbooks. |
| Case/MM option generation | Median 0.219 s; range 0.211–0.298 s, 9 calls | `available_cases()` and `available_mms()` together on the two full result frames. |
| Two-measurement curve filtering | Median 0.054 s; range 0.045–0.061 s, 9 calls | 80,000 selected rows per measurement. |
| Two-measurement IC comparisons | Median 0.213 s; range 0.176–0.225 s, 5 calls | Includes the combined all/SFO/TOV comparison outputs used by the All view. |
| All-view figure construction | Median 0.602 s; range 0.593–0.780 s, 5 calls | Direct Python timing for both figures; excludes AppTest's chart serialization. |
| All-view figure payload | 6.25 MiB JSON; 5.86 MiB pickled | Payload is sent again when Streamlit reruns the active All tab. Browser render time is not measured. |
| Report charts ZIP | Median 4.059 s; range 4.054–4.441 s, 3 exports | 549,387 bytes; two 1800 × 1050 PNGs. This callable runs only when requested. |
| Results workbook export | Median 23.161 s; range 22.910–23.670 s, 3 exports | 160,000 selected data rows, 16 IC-exceedance rows, 640 reference rows, 241 SA points, 68 assignments; output 7,657,137 bytes. This callable runs only when requested. |

The export profile used `cProfile`, which stretched one export from 23.2 s to 61.6 s and is not a valid timing comparison. It identifies the main work as pandas cell writing and OpenPyXL worksheet/XML serialization for approximately 2.25 million cells. The worksheet-width scan is present but is not the dominant profiled path.

### Follow-up: stable source-derived view data

Data & references changes only when the selected project files change; voltage, Case/MM selection and chart controls do not affect its content. Streamlit still runs the app script on a tab change and rebuilds the active tab's UI, but repeated Case/MM catalog scans and the source summary, derived IC rows, SA point counts and validation frame are now reused from `st.cache_data`. Both caches use the existing source-content signature and are bounded to three projects. A changed upload creates a new cache key. Data & references also skips the plot-width sensor because it has no charts.

In a matched warm-rerun AppTest with the current 05 files uploaded as one in-memory ZIP, Data & references decreased from the prior median of 0.378 s (range 0.334–0.473 s) to 0.092 s (range 0.085–0.119 s) across five runs, about 76% lower. The cache test confirms same-signature reuse and refresh on a changed signature. A tab-specific AppTest verifies the width sensor is absent from Data & references. The latest full check reports 67 passed tests and the same five known OpenPyXL Data Validation warnings.

### Applicability of the audit prompt's other workflows

This app consumes already-produced representative-envelope CSVs. It has no `Build envelope data/checks`, `Run analysis`, waveform rendering, plot-batch generation, sustained-SDPF heatmap, or process-pool pipeline. Those audit-prompt items do not apply. Report PNGs and the selected-results workbook are the app's export paths and were measured above.

## B. Prioritised findings

### High — Results workbook generation is slow for the 05 66 kV selection

**Location:** `exports.py:15` and its `DataFrame.to_excel()`/OpenPyXL save path.

**Evidence:** The real 66 kV All selection took a median 23.161 s over three in-memory exports and produced a 7.66 MB workbook with 160,000 selected rows. The profiler attributes most work to writing and serializing roughly 2.25 million spreadsheet cells. The export is correctly deferred until the download is requested, so this does not account for tab-switch time.

**Proposed change:** After approval, benchmark a lower-overhead XLSX writing path in isolation. Keep the current writer unless the alternative produces a material measured improvement on the same 05 selection. Preserve all selected values, seven sheet names/roles, SA source rows, metadata, filters, frozen headers, and supported formatting.

**Expected benefit:** A faster export response; no percentage is claimed before an A/B measurement.

**Risk:** A different writer can change workbook cell types, ordering, styles, filters, freeze panes, or SA content. Workbook semantics must be compared, not just file size.

**Validation:** Same input and selection, at least three timed exports before/after; compare sheet names, headers, row counts, cell values/types for representative fields, SA points/assignments, metadata, filters, frozen panes, and relevant styles. Retain only a change that is materially faster and passes those checks.

### Medium — Tab changes rerun the Streamlit script, but only the active view renders

**Location:** `app.py:main()`, `_render_summary_view()`, `_render_detailed_view()`, `_render_data_references()`, and `plots.py:build_envelope_figure()`.

**Evidence:** The app uses `st.tabs(..., on_change="rerun")`, reads each container's `.open` state, and calls only the active Summary, All, or Data & references renderer. On 05 data, warm All reruns took 1.50–1.69 s; the two All figures themselves took 0.59–0.78 s to construct and serialize to 6.25 MiB of JSON. Data & references emitted no Plotly charts. Returning to a chart tab rebuilds that tab's figures; source-derived Case/MM catalogs and Data & references tables are now cached, reducing the matched Data & references rerun median from 0.378 s to 0.092 s.

**Best-practice check:** This is Streamlit's documented lazy-tab pattern. Removing tab state would cause hidden tab contents to execute too; it would not make the page cheaper. The normal full-script rerun is expected for stateful tab changes.

**Update completed:** Keep the lazy active-tab logic. Reuse the measured static source-derived tables and Case/MM catalogs under the project signature. A separate bounded final-figure cache for All remains an experiment only; no figure cache has been added because memory, full cache-key behavior and browser transfer/render time still need measurement.

**Expected benefit:** Potentially less Python figure construction on repeated identical views. Direct figure construction is 0.60 s for both charts, but cache retrieval, key calculation, serialization, browser transfer, and memory impact have not been measured as a complete cache experiment.

**Risk:** An incomplete cache key could show stale selections, limits, index range, highlighting, or plot width. A full detailed-figure pair occupies about 5.86 MiB pickled before cache overhead, and the browser still receives the plot payload after a hit.

**Validation:** Compare full `to_plotly_json()` output, trace counts/order, hover provenance, limits, selected highlight, legend layout, axis range, and report export. Benchmark identical state before/after with repeated tab switches and selection changes; measure cache hit time and memory. Include source-content signature and every plot-affecting control in the key.

### Medium — Case and MM option lists are reconstructed from full result tables on every rerun

**Location:** `app.py:404–408` and `analysis.py:19–27`.

**Evidence:** On the 05 frames, recomputing the Case and MM catalogs takes a median 0.219 s. `main()` requests these lists on every rerun, including Data & references, where the main Case/MM selector panels are not rendered and the tab content does not use those lists.

**Update completed:** `cached_selection_catalogs()` computes the two catalogs once per source signature. The Data & references view model is cached under the same signature in `cached_reference_display_data()`. Each cache has `max_entries=3`, and the source-replacement regression test checks invalidation. Selection-preservation rules are unchanged.

**Measured result:** The full Data & references warm-rerun median is now 0.092 s versus the prior 0.378 s median on the matched 05 ZIP workflow. Full-script execution remains necessary for tab state; this optimization removes repeated source-derived computation rather than suppressing Streamlit's rerun.

**Risk:** A cache that is not keyed by the selected source content could leave stale cases/MMs after an upload is replaced. Current options combine LG and LL, so both sources must participate in invalidation.

**Validation:** The cache regression test verifies one computation for repeated same-signature calls and updated Case/MM and IC output for a changed signature. The full suite passes 66 tests, including selector, voltage filtering, chip-default and source-signature replacement checks. Matched AppTest timing is recorded above.

### Low — Unused `ProjectData` load telemetry — completed 25 November 2026

**Location:** `data_loader.py:62–63`, `data_loader.py:175`, and `data_loader.py:224`.

**Evidence:** `loaded_at` and `load_seconds` were assigned during load but had no production or test consumers. The timing was needed for the original benchmark only, not the UI or control flow.

**Update completed:** Removed both fields and their `datetime`/`time` bookkeeping from `data_loader.py`. Benchmark timing stays in the audit harness and is not stored on the project snapshot.

**Result:** Less unused state and simpler loading code; no meaningful speed improvement is expected. No data, validation, cache, or UI behavior changed.

**Risk:** External code could have depended on the internal dataclass fields; repository-wide search found no such caller.

**Validation:** Repository-wide search and the full 70-test suite pass; performance measurement remains external to `ProjectData`.

### Low — `pytest` is included in the runtime dependency file

**Location:** `requirements.txt:7`.

**Evidence:** `pytest` is used by `run_checks.bat` and tests, not by the app modules. Streamlit Cloud installs `requirements.txt` for the app.

**Proposed change:** Consider separating test-only dependencies into a development requirements file and update the local test setup documentation.

**Expected benefit:** Slightly smaller/cleaner deployment environment and install set; no dashboard runtime speed benefit is expected.

**Risk:** A local environment installed from only `requirements.txt` would no longer have the test runner.

**Validation:** Verify a clean runtime install starts the app and a development install runs all tests.

### Medium — Custom component behavior is not tested in a real browser

**Location:** `tests/test_app_ui.py:167–179`; custom component JavaScript in `app.py`.

**Evidence:** The component tests assert source strings; AppTest does not execute the component JavaScript. A prior user screenshot reported `setStateValue is not defined`. The current source uses the setter documented for Streamlit Components v2, but the current page could not be checked in the in-app browser: it showed connection refused for localhost while the host-side health endpoint returned 200.

**Proposed change:** Add or maintain a browser smoke check for an empty app and a loaded project: component loads without a runtime error, plot width is measured, selection chips respond to ordinary and Ctrl-click, and switching views does not produce a frontend exception.

**Expected benefit:** Catches frontend failures that AppTest and source-text assertions cannot detect; no direct performance claim.

**Risk:** A new browser-test dependency or brittle browser setup adds maintenance. Prefer a small targeted smoke test over a new end-to-end suite.

**Validation:** Check the actual browser console/UI using the supported local launcher and Chrome. This could not be completed in this audit because the available in-app browser could not reach the host-local address.

## C. Recommended sequence

1. Benchmark an alternate workbook writing path against the 23.2 s baseline. Do not switch engines unless workbook equivalence and measured speed both pass.
2. **Completed:** Cache Case/MM catalogs and source-derived Data & references tables under the loaded source signature; tests verify reuse and invalidation.
3. Run a bounded figure-cache experiment for All envelopes, with a complete cache key and a memory measurement. Keep it only if it improves full AppTest time beyond normal variation and does not increase browser latency.
4. Add the targeted browser smoke check for the custom components and tab interactions.
5. Remove unused load-time fields and consider splitting the test dependency from runtime requirements as separate low-priority cleanup.

Each code change should be isolated and measured against the same 05 inputs before proceeding to the next.

## D. Validation plan

- Baseline is the table above. Preserve the exact 05 source files and 66 kV selection for before/after timing.
- Run `run_checks.bat`; all 66 tests pass after the cache follow-up. Five known OpenPyXL warnings report that Excel Data Validation extensions are not supported while reading the MM workbook; the source workbook is not saved or altered.
- For any figure or catalog cache, verify upload replacement invalidation and exact equality of selections, comparison tables, traces, tooltips, and output values.
- For any workbook writer change, compare workbook meaning and layout, then repeat timing at least three times.
- Measure actual browser paint and interaction latency separately from AppTest. The current browser limitation leaves this measurement open.
- No percentage improvement should be claimed until the same measurement is repeated after a change and variation is reported.

## E. Things to leave alone

- Keep the current `st.tabs` `on_change="rerun"` plus `.open` gating. It is the documented lazy-execution pattern and prevents hidden chart tabs from rendering.
- Keep the source-discovery and parsed-project caches keyed by file content with their current `max_entries=3` until hosted RSS and concurrency are measured. Parsed project data is already cached; tab switches do not re-read and re-parse the original files.
- Keep the Case/MM catalogs and Data & references derived tables keyed by the same source signature and bounded to three entries. These small outputs do not include chart state and can be shared for identical source content.
- Keep the single combined SFO/TOV/all IC comparison path, exact Case/MM/run provenance, and source validation. These are required engineering semantics, not redundant work.
- Keep detailed and Summary renderers separate. Their chart inputs, comparison outputs, selection/highlight behavior, and export metadata differ.
- Do not reduce traces, omit hover fields, downsample points, or combine curves to improve timing; those changes alter trace identity or inspection behavior.
- Do not add parallel workers, another broad cache, or a new dependency without a measured net improvement and a clear invalidation/memory case.
- The OpenPyXL Data Validation warning is expected on this read-only input and does not indicate that the source workbook was changed.

## Final review — 25 November 2026

- Rechecked the current 05-data behavior, performance boundaries, production module imports/functions, requirement-to-test coverage, and accessible descriptions on image/table elements. The full suite passes 70 tests; five known OpenPyXL warnings remain while reading source workbook Data Validation extensions.
- No duplicate top-level function definitions or identical production function bodies were found. The only AST unused-import flags were `from __future__ import annotations`, which is intentionally present across modules. The loader timing state above was the one confirmed production cleanup.
- No additional speed change is justified by the present measurements. All envelopes costs about 1.6 s per warm AppTest rerun and builds 6.25 MiB of figure JSON; a chart cache might reduce Python construction but would retain per-state figures and still resend the payload. Measure cache memory and browser latency before adding it.
- Results workbook export remains slow at about 23 s on the measured 66 kV selection, but it runs only when requested. Benchmarking another XLSX writer is the only clear path to improve it; keep the current writer until workbook equivalence and a repeatable gain are demonstrated.
- Automated tests cover current app logic and the 05 project. AppTest does not execute the custom component JavaScript or measure browser paint/network latency; those remain the boundary of this audit.

## Current code and performance audit — 6 December 2026

### Scope and method

This follow-up audited the current uncommitted dashboard without changing application behavior. It covered upload discovery, source parsing, screeners, aggregation, active-tab reruns, Plotly payloads, 2× PNG/ZIP generation, cache boundaries, duplicate functions and runtime dependencies. The actual `07_Test_data` was used with 16 cases and 40 MM points selected at 66 kV. Streamlit AppTest measured full script runs, direct functions measured stages, and Kaleido rendered the actual report and heatmap exports. AppTest and local export timing do not measure browser painting or hosted runtime/network behavior.

### Findings and proposed next steps

#### Medium — Cache memory needs a real-server measurement before changing its bounds

**Evidence:** The 07 upload bytes total 45.67 MiB; the LG, LL, run-peaks, MM-blocks and SA-curve DataFrames use 79.31 MiB by deep memory measurement. In the same AppTest process, working set increased from 67.6 MiB to 392.2 MiB after upload/Summary and to 460.9 MiB after All envelopes; process peak reached 687.4 MiB. AppTest includes its test harness, so these are not production-server measurements. `app.py` caches discovery, parsed project data, catalogs, screening and reference tables separately with `max_entries=3`. Discovery results retain source candidates backed by uploaded bytes; the parsed-project cache retains DataFrames. The three-entry bound applies to each cache function, not to a process-wide memory budget.

**Smallest safe next step:** Measure working set on the actual `run_app.bat` server with one 07 session, then with multiple sessions and two or three project uploads. Inspect RSS after upload, tab switches, source replacement and session closure. Change cache ownership or retention only if the server measurements show a meaningful limit is being approached.

**Risk:** Reducing cache bounds can cause repeated CSV parsing and peak screening when users move between projects or sessions. Changing `st.cache_data` to shared mutable resources can leak state across sessions or weaken source isolation.

**Regression check:** Verify source replacement invalidates selected-source and screening results, identical source content still reuses cached work, selections remain session-scoped, and RSS falls after cache eviction/session cleanup.

#### Medium — All envelopes is the largest repeated Python-side interaction cost

**Evidence:** On 07 at 66 kV, the first All envelopes AppTest render took 2.155 s; three same-session reruns had a 2.200 s median. The page figures contain 681 and 680 traces and serialize to 6,480,260 and 6,435,374 bytes. The exact page figures exported to a 2× report ZIP in 8.125 s (two 3600 × 2100 PNGs). The 640 Case × MM curves per measurement must remain individually inspectable, and the app already builds only the active tab's figures.

**Smallest safe next step:** Profile one fixed 07 browser session at a fixed viewport to separate Python construction, Streamlit serialization/transfer, and Plotly paint. Prototype a change only for the measured dominant stage. A figure cache is not supported by current evidence: it would retain large per-selection figures while the browser still receives the serialized traces.

**Risk:** Removing/downsampling traces or hover fields changes the Case/MM provenance workflow. An incomplete figure-cache key could show stale index limits, limit overlays, SA curves, highlights or selections.

**Regression check:** Preserve trace count/order, Case/MM hover identity, IC/SA labels, selected-curve highlighting, index-range behavior and report output; compare browser interaction time at the same viewport, not AppTest alone.

#### Medium — First use of run-resolved heatmaps screens rows in Python

**Evidence:** `ic_heatmaps.py:348` (`screen_run_peak_data`) screened 53,300 actual peak rows in a direct median of 1.487 s over three calls. The first 66 kV LL/SDPF AppTest heatmap took 2.026 s; later axis/plot reruns took a median 0.441 s because full screening is cached. The legacy LL representative-envelope screen took a direct median 1.353 s over three calls. On the 40 × 16 run-resolved panel, aggregation and figure construction took medians of 0.110 s and 0.011 s.

**Smallest safe next step:** Prototype a vectorized per-MM limit join and threshold mask for run peaks while retaining the current source-specific record contract and constructing exclusions/fault details from the same validated rows. Keep the existing implementation unless cold-screen runtime materially improves.

**Risk:** Run/MM records have MM-specific limits; missing/invalid peaks, absent Case × MM pairs, unclassified faults, point selection, threshold tolerance, fault-detail rows and ordering must retain their exact meaning. Do not merge this screener with ranked representative curves.

**Regression check:** On 07, compare every eligible, excluded and fault-detail output column/value with the current implementation. Cover limit/tolerance boundaries, missing/invalid values, unknown MM, absent Case × MM, mapped/unmapped fault, SIWL/0.004 s and SDPF/0.020 s; repeat a three-call cold benchmark.

#### Low — The `1e-9` screening tolerance was repeated (implemented 6 December 2026)

**Evidence:** `analysis.py:162` and `ic_heatmaps.py:271–272,418–419` contain the same numeric tolerance in the all-envelope comparison and both heatmap source modes.

**Update completed:** Defined `IC_LIMIT_TOLERANCE_KV = 1e-9` in `limits.py`; `analysis.py` and both source-specific paths in `ic_heatmaps.py` now use it. The merged and run-resolved loops remain separate because their source contracts differ.

**Risk:** Changing comparison order or tolerance changes borderline classifications. Preserve the current strict `>` behavior and numeric threshold exactly.

**Regression check:** `tests/test_analysis.py` and `tests/test_ic_heatmaps.py` assert the exact limit, one tolerance and above-tolerance classifications for All envelopes and both heatmap modes, for both actual and safety thresholds. On the actual 07 data at 66 kV LL/SDPF, the pre-change and post-change eligible, fault-detail, exclusion and crossing-summary outputs have identical row counts and hashes; see [VALIDATION.md](VALIDATION.md). The tolerance cleanup does not claim a speed improvement.

#### Low — `pytest` is installed from runtime requirements

**Evidence:** `requirements.txt` includes `pytest==9.2.0`; app modules do not import it, while `run_checks.bat` and tests use it.

**Smallest safe next step:** If a cleaner deployment dependency set is desired, move pytest to a development requirements file and update local setup instructions.

**Risk:** Fresh local environments currently install one requirements file for both app and tests. Separating it without updating setup would make `run_checks.bat` fail. This is install hygiene, not a runtime-speed fix.

**Regression check:** Start the app from a clean runtime install and run the full suite from a clean development install.

### Results that do not justify changes

- Cold server readiness was 1.188 s median over three local starts. Direct source discovery took 0.011 s and direct project load/validation took 1.056 s; AppTest upload plus Summary took 2.162 s. These do not indicate a startup rewrite is warranted.
- Data & references warm reruns took 0.199 s median on the 47.9 MB 07 upload. The view reuses source-derived tables and emits no chart.
- Actual 07 2× heatmap export took 5.724 s for two pages; the synthetic 36 × 36 matrix took 11.425 s for four pages. Exact 07 All-envelope report figures took 8.125 s for the requested two 3600 × 2100 images. These are explicit-download operations, not tab-switch costs.
- Static AST inspection across 11 production modules found no duplicate top-level function names or byte-identical function bodies. Summary/detailed orchestration and the two screeners remain distinct for meaningful data-contract reasons; all heatmap modes/axes use the shared aggregator and figure path. `ruff` and `pyflakes` are absent.
- The complete suite passed 114 tests with five known OpenPyXL Data Validation-extension warnings at the time of this audit. Browser paint, local-server RSS under multiple sessions, and hosted performance were not measured. The later user-requested browser acceptance checked the 07 MM-on-Y spacing and markers; approximate visual gaps are recorded in [VALIDATION.md](VALIDATION.md) and are not performance measurements.

### Recommended order

1. Measure local-server RSS and concurrent-session behavior before changing cache retention.
2. Profile All envelopes in the actual browser; preserve trace and hover semantics while targeting only the measured dominant stage.
3. If first-use delay remains material, prototype a vectorized run-peaks screener and compare every result with the current implementation.
4. **Completed:** Consolidate the shared tolerance with edge tests. Treat pytest separation as dependency hygiene, not a speedup.

The audit itself did not change application code; the tolerance item was subsequently implemented and checked as recorded above. The remaining items are proposals, not completed changes.
