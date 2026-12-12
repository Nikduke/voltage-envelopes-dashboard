# Data contract and interpretation

This file records the source fields the app reads, how it maps them, and which claims it permits. Integration data in `../04_Test_data` and the second-project dataset in `../05_Test_data` are read-only.

## Representative-envelope CSVs

`LGp.csv` and `LLp.csv` each require `Time (s)`, `Max_A`, `Max_B`, `Max_C`, `MM_name_A`, `MM_name_B`, `MM_name_C`, `Max_all`, `Case`, `Run`, `Fault_type` and `MM_name_all`. Exact duplicate rows are removed during load and reported as a warning; distinct rows that collide on `(Case, MM_name_all, Time (s))` remain a blocking structural error. Missing case/MM combinations remain missing; no zero rows are generated.

`Max_all` is the source row's maximum phase value. The Summary view takes the maximum across selected source rows at each ranked index and keeps the winning Case/MM/Run/Fault type for hover and export. Run and fault provenance is shown only for `Max_all`; it is not attached to separate phase selections.

In All envelopes, the exceedance table groups by measurement, Case and MM point. Its `Runs with exceedance` cell lists unique `Run (Fault_type)` pairs from rows above the selected IC reference. The pair values come from the result CSV itself; the app does not infer a separate run-to-fault mapping. This column is shown for `Max_all` only.

`Time (s)` is a representative-envelope ranking/index from the upstream reduction. It is not chronological exposure time or a reconstructed waveform. Reference intersections and sample counts are numerical comparisons only; do not label them compliant/non-compliant or as physical-duration failures.

All envelopes splits the selected IC reference at the project changeover: the SFO table covers `Index_s < 0.020 s`, and the TOV table covers `Index_s >= 0.020 s`. Each table uses the active Withstand or Safety margin basis and calculates its over-limit area only within that segment. The 20 ms point belongs to TOV.

## IC catalogue and formula

The required IC source is either `Input_Data_PSCAD_Python_v11*.xlsx` or `Input_Data_PSCAD_Python_0.11*.xlsx`, worksheet `MM_blocks`, with `Group`, `Un`, `Um`, `SDPF_LG`, `SDPF_LL`, `SIWL_LG`, `SIWL_LL` and `LIWL`. `Group` joins exactly to `MM_name_all`. LG and LL fields stay independent for every MM; equal nominal voltage does not imply equal withstand values. `LIWL` remains catalogue metadata and does not set the plotted transition.

The project plotting convention in [limits.py](../limits.py) is:

- Index `< 0.020 s`: `SIWL_LG` or `SIWL_LL`, treated as kV peak.
- Index `≥ 0.020 s`: `SDPF_LG` or `SDPF_LL`, assumed kV RMS and converted once by `sqrt(2)` to kV peak.
- Safety-margin reference: withstand peak divided by `1.15`.

The 20 ms step and RMS basis are documented project assumptions, not universal IEC declarations. `WLs.xlsx` is not discovered, required, loaded as fallback or used to overwrite `MM_blocks`.


## IC screening heatmaps

IC Heatmaps have two source modes. Summary and All envelopes always continue to use `LGp.csv` and `LLp.csv`.

### Merged representative-envelope mode

When `RunEnvelopePeaks.csv.gz` is absent, the heatmap selects the uploaded `LGp.csv` or `LLp.csv` and screens each eligible `(Case, MM_name_all)` representative curve once. Each curve has ranked samples in `Time (s)`; its `Run` and `Fault_type` fields identify the source of individual ranked points and do not identify complete per-run curves. SIWL uses indices below the 0.020 s changeover; SDPF uses indices at or above it, including the boundary. This is a ranked-index comparison, not elapsed simulation time.

A representative envelope is eligible when its MM has a valid matching limit and the selected segment has a finite sample. It exceeds a threshold once if any sample is strictly above it (`voltage > threshold + 1e-9`). Cell percentages use eligible Case × MM envelopes in that cell. The UI keeps MM-by-Case cells color-only because each has one observation; pooled Case-token views show percentages. The merged source cannot support Run or Fault type as Y axes.

### Run-resolved peak mode

The optional exact filename `RunEnvelopePeaks.csv.gz` is a gzipped CSV with one row per `(Case, Run, MM_ID)` and these columns:

`Case, Run, Fault_type, MM_ID, LG_SFO_kV_peak, LG_TOV_kV_peak, LL_SFO_kV_peak, LL_TOV_kV_peak`.

The legacy columns supply ranks of 0.004 s for SFO and 0.020 s for TOV. Version 3 adds the [saved rank fields](#version-3-ranked-points). SIWL screening uses SFO and SDPF screening uses TOV. Neither rank is an elapsed exposure time. An accepted run-peaks file replaces the merged source for IC Heatmaps only. Summary and All envelopes always continue to use LGp/LLp.

Before enabling run-resolved heatmaps, the app either verifies an exact schema-v1 export manifest for the selected LG/LL/gzip bytes, or—when the manifest is absent or its valid LG/LL entries match but do not certify the selected gzip—checks the parsed representative points. The numeric check covers every finite LG/LL `Max_all` row at exactly 0.004 s and 0.020 s. It joins by `Case`, that row's `Run`, and `MM_name_all` to `MM_ID`, then compares the four corresponding SFO/TOV peak columns after NumPy one-decimal rounding, with only 1e-9 kV floating-point tolerance. All four measurement/rank groups and every eligible representative point must match. Fault labels are not part of the join. Missing/ambiguous identities, absent comparison keys, empty groups, unusable files or non-finite companion values do not count as matches.

The numeric check runs once while the uploaded sources are parsed. A pass enables run-resolved heatmaps but does not establish exact file provenance or prove that non-governing runs match. A failed or incomplete check disables Run/Fault heatmap axes and returns IC Heatmaps to representative-envelope mode. Invalid, ambiguous or unsupported manifests, and manifests whose selected LG/LL bytes differ, block the numeric fallback. An unusable gzip also disables run-resolved heatmaps while leaving valid representative views available. With no gzip, the standard CSV-only workflow remains and no peak-check failure banner is shown.

Y choices are `MM element`, `Run`, and `Fault type` when the file has usable fault labels; `None` pools all selected records. For each cell, the numerator is the number of eligible run/MM records that exceed the selected threshold, and the denominator is the number of eligible run/MM records in that cell. Thus MM rows calculate across available runs, Run rows calculate across eligible MM elements in the run, and Fault type rows calculate across eligible MM/run records carrying that fault label. Missing metric values and invalid limits are excluded, not counted as safe. A selected Case × MM pair absent from the run-peaks source is listed as a missing pair, not as a run/MM observation; the app does not infer how many unrepresented runs should exist. These are percentages of supplied eligible records, not estimates of an unobserved run population or simulation probability.

Fault labels are supplied per `(Case, Run)` by the standalone exporter from PSCAD `Statistic*.out` files. It uses the Results Analysis voltage-envelope labels: `1` → `AG`, `4` → `ABG`, `7` → `ABCG`, `8` → `AB`, `11` → `ABC`, and `0` → `None`. A cache contains envelope arrays but not the Statistics mapping; when labels are absent, Fault type is not offered as an axis. The app does not infer a full fault map from the point-level labels in the merged representative CSVs.

Both modes use the matching MM-specific LG or LL IC limit; SDPF is converted from RMS to peak with `sqrt(2)`, and Safety margin is the selected withstand peak divided by 1.15. Missing, non-finite, non-positive or duplicate MM mappings are not eligible. Grey means no eligible observations; red means at least one actual-withstand exceedance; amber means safety-only exceedance; green means no exceedance. Red takes precedence. Amber and red intensity represent the corresponding incidence on fixed 0–100% scales. The hover reports the selected X/Y values and status. These comparisons are not an insulation-compliance conclusion and do not establish sustained overvoltage or SA performance. SA `Duration_s` values are not compared with ranked indices.

The existing results workbook retains the active source observations, settings, counts, percentages, thresholds and exclusions. It records manifest provenance separately from the representative peak-check result. The report-chart ZIP contains only visible panels, paginates oversized matrices and includes `ExportProvenance.txt` with both statuses. Screening is cached by source-content signature and assessment settings; axis/group/split changes reuse screening results.

### Peak matching implementation

At upload, the loader validates raw columns and values, trims `Case` and `MM_ID`, converts `Run` and the four metrics once, then rejects duplicate `(Case, Run, MM_ID)` keys, including collisions introduced by that normalization. The matcher consumes this canonical table through one indexed lookup; it filters only the two fixed ranks from each parsed LG/LL frame and does not normalize or copy the full peaks table again.

### Envelope export manifest

`EnvelopeExportManifest.json` is an optional UTF-8 file in a project ZIP or an individual upload set. It certifies that selected envelope sources belong to the same export scope by their exact bytes, not by Case/Run/MM identifiers or filenames alone. Its supported shape is:

```json
{
  "schema_version": 1,
  "files": {
    "lg": {"name": "LGp.csv", "sha256": "<64 lowercase hexadecimal characters>"},
    "ll": {"name": "LLp.csv", "sha256": "<64 lowercase hexadecimal characters>"},
    "run_peaks": {"name": "RunEnvelopePeaks.csv.gz", "sha256": "<64 lowercase hexadecimal characters>"}
  }
}
```

The `lg` and `ll` entries are required. `run_peaks` is optional and certifies only the exact gzip file produced in the same export. Its hash is over the compressed file bytes, not the decompressed CSV. The stable `name` values map each role and contain no project path or identifier. Duplicate JSON keys, unknown schema versions or roles, malformed entries, invalid lowercase SHA-256 digests, and duplicate manifest candidates are rejected.

- If the valid manifest certifies the selected LG/LL and gzip bytes exactly, the app labels **Export manifest verified** and enables run-resolved heatmaps.
- If the valid manifest certifies LG/LL but omits the selected gzip, or the gzip digest differs, the app keeps manifest provenance unverified and runs the representative-point check. A passing check enables run-resolved heatmaps, but outputs still identify that the manifest did not certify the gzip.
- With no manifest, a selected gzip also needs to pass the representative-point check before run-resolved heatmaps are enabled. The Validation section reports `Envelope peaks match (N/N points)` separately from export-manifest provenance.
- If a manifest is malformed, ambiguous, unsupported or mismatched against selected LG/LL bytes, the app warns above the view tabs and disables companion-derived results. If the peak check fails, is incomplete or cannot run, one concise warning appears above the tabs; the detailed reason/count is in Data & references → Validation. The app keeps valid representative-envelope views available. With no selected gzip and no invalid manifest, CSV-only use has no failure banner.

The manifest does not alter CSV/gzip schemas, IC thresholds, ranked points or denominators. It verifies byte-level export provenance only; it does not validate the measurements or engineering interpretation.
## Surge-arrester workbook discovery

Only `SA.xlsx` and `SA_*.xlsx` are SA candidates, matched case-insensitively. Excel lock files are skipped. `SAs.xlsx` and `SA analysis CIGRE method.xlsx` are not dashboard candidates. When more than one matching file exists, the source selector requires an explicit choice. If none exists, envelope and IC views continue without SA references.

### `SA_Curves` — wide source layout

The first column is `Duration_s`; each remaining exact, unique, non-empty header is an `SA_ID` and contains supplied voltage values in kV peak. This is the source-unit contract for the dashboard. The parser normalizes the sheet to internal `SA_ID`, `Duration_s`, `Voltage_kV_peak` rows while retaining one row per source duration and curve, including blank cells as `NaN`.

Durations must be finite, unique and strictly increasing in source order. Supplied voltages must be finite and positive. Blank voltage cells are missing points, not zero; the app does not fill, interpolate or extrapolate them. Source points are plotted at their supplied durations with gaps disconnected. The 0 s source point is retained and identified as source data only, never as a physical zero-duration withstand value.

SA `Duration_s` values are elapsed durations, whereas envelope `Time (s)` values are ranked indices. They are not aligned measurement axes. The app therefore keeps SA curves as visual references and does not calculate SA violations from these overlays; that comparison is deferred until actual exposure-time data is available.

### `MM_Assignment` — exact mapping

`MM_ID` and `SA_ID` are the required columns. `MM_ID` must exactly match `MM_blocks.Group`; `SA_ID` must exactly match a non-duration column in `SA_Curves`. Each MM point has at most one SA assignment, and one SA curve may be assigned to multiple MM points. A blank `SA_ID` means there is no assigned curve. The app does not infer assignments from busbar names or from the curve's voltage values.

These two sheets are the only SA inputs the dashboard requires. `SA_Types`, `SA_VI_Calculated` and other helper sheets may remain in the workbook; the dashboard ignores them. The dashboard determines an SA curve's voltage class by joining `MM_Assignment.MM_ID` to `MM_blocks.Group` and reading that MM row's `Un` (nominal voltage). The SA curve's y-values are the limit curve itself; they do not identify the network voltage class. Available SA choices are the curves assigned to any MM point at the selected `Un`. Curves assigned to the selected MM points are checked by default, and the user may select other curves mapped to that same voltage. A selected SA curve is drawn once as an LG reference overlay. No `SA_Types` voltage metadata is required.

The 04 test workbook has four source mappings for its two curves. The 05 test workbook has 40 assignments to `66 WTT SA`; all 40 mapped MM points have `Un = 66`, so this curve is available at 66 kV. Its `SA_Types` and `SA_VI_Calculated` sheets are not needed to determine the voltage class or plot that curve. The sidebar **SA limits to apply** chips list curves mapped to the selected voltage; assignments to selected MM points are checked by default. Multiple same-voltage curves can be selected for the Summary LG overlay. SA references are not applied to LL. The All envelopes exceedance ranking is against the selected IC reference, not against SA curves.

The two-sheet template download contains `SA_Curves` and `MM_Assignment`. The former `SAs`-sheet conversion workflow is removed; that format is not read as a dashboard input.

## Hosting and source replacement

The dashboard supports three input routes:

1. **Loose legacy files:** upload `LGp.csv`, `LLp.csv`, and one supported PSCAD input workbook; optionally add `SA.xlsx`/`SA_*.xlsx`, `RunEnvelopePeaks.csv.gz`, and `EnvelopeExportManifest.json`. The existing numeric representative-point check remains available when the manifest is absent or does not certify the selected peaks gzip.
2. **Complete project ZIP (legacy):** one ZIP containing LG/LL results and the PSCAD input workbook, optionally with SA, peaks and manifest files. Existing manifest and representative-point fallback behavior is retained.
3. **Results-only ZIP:** one ZIP containing exactly one `LGp.csv`, `LLp.csv`, `RunEnvelopePeaks.csv.gz`, and `EnvelopeExportManifest.json`, plus one loose supported PSCAD input workbook and optional loose SA workbook. A version 2 ZIP may also contain `SustainedSDPF.csv.gz` as described below. Upload order does not matter. All four result roles come from that ZIP and are not selectable independently. The exact manifest must verify all three result members before the ZIP is accepted; no numeric fallback is used for this route. Loose result files, unexpected files, duplicate or missing core roles, multiple archives and a complete project ZIP mixed with loose workbooks are rejected. A valid Results ZIP without the PSCAD input workbook is verified but shows no analysis charts until that workbook is added.

Uploads are read in memory and are not extracted to disk. The Results ZIP has documented safety caps selected against the actual `07_Test_data` sample (47,572,014 bytes across its LG/LL CSV and already-compressed peaks member before outer ZIP compression; 3,244,117-byte test archive including its manifest): maximum compressed archive size 96 MiB, 16 ZIP entries, 96 MiB aggregate expanded size across the result members including any optional companion, 64 MiB each for LG and LL CSVs, 16 MiB for the compressed peaks gzip member, 1 MiB for the manifest, and 64 MiB for the nested gzip's decompressed CSV. The app reads ZIP members in bounded chunks and streams the nested gzip through a capped reader; it does not allocate an unbounded decompressed peaks byte string. A core or outer ZIP size violation blocks the Results ZIP. The optional companion has its own checks below. These are safety limits, not a promise that every project under the limits fits every hosted instance: source bytes, parsed DataFrames and Streamlit caches add memory, and Community Cloud peak RSS/headroom has not been measured. Do not raise the caps without testing representative larger projects on the target host.

The user-facing Streamlit upload limit is also constrained by `.streamlit/config.toml` (`server.maxUploadSize`); the Results ZIP's 96 MiB cap is an additional route-specific guard. Use the uploader's X beside files to remove an upload. The content signature changes when a selected source or its bytes change, so the existing discovery and project loader run for the new source set. There is no local-folder or server-folder input.

## Traceability

Requirement IDs, source evidence, implementing modules and regression/browser checks are mapped in [TRACEABILITY.md](TRACEABILITY.md).


### Version 3 ranked points

Version 3 Results ZIPs add `ranked_times` to the manifest. The five numeric fields, in seconds, are `step_s` (0.002), `sfo_requested_s`, `sfo_actual_s`, `tov_requested_s` and `tov_actual_s`. The actual point must be the nearest sample on the 2 ms grid (the earlier sample at a tie). The run-peaks member adds `SFO_time_s`, `TOV_time_s`, `SFO_requested_s` and `TOV_requested_s`, matching the manifest on every row. All core member digests are required. A new run-peaks file without its verified version 3 manifest is not read as default legacy data. Upload the original Results ZIP to restore provenance.

Run-level screening and workbook labels use the saved actual SFO and TOV ranks. If the requested rank differs, both are shown. If the optional `SustainedSDPF.csv.gz` is present, its declared minimum duration must match the requested TOV time in milliseconds, not the snapped point. If it disagrees, only the verified ranked screening remains available. Older version 1/2 packages and legacy loose peaks retain the 4/20 ms ranks. A version 2 companion may record a different sustained duration.

The separate 20 ms plotting/legacy representative-screening changeover and the SA references are unaffected. An older receiver rejects version 3 even at default ranks; verify the receiving app before using new exports.

### Optional Sustained SDPF results (manifest versions 2 and 3)

A results-only ZIP may include the additional, already-gzipped member
`SustainedSDPF.csv.gz`. Version 2 retains the v1 core entries and adds
`files.sustained_sdpf` with the exact filename and SHA-256 digest. The same
manifest can verify the companion in a complete project ZIP or loose uploads.
Version 1 and uploads without the optional file retain ranked screening.
A missing, malformed or mismatched optional companion disables Sustained SDPF
without invalidating otherwise verified core data. Duplicate ZIP entries and
outer ZIP resource-limit violations remain rejected. Exceeding the nested
sustained-gzip limit disables only Sustained SDPF. The companion uses the same
16 MiB compressed and 64 MiB nested decompression limits as the peaks file;
the existing 96 MiB aggregate ZIP limit still applies.

The ordered columns are
`Case,Run,Fault_type,MM_ID,Measurement,Status,SDPF_kV_peak,Safety_kV_peak,Minimum_duration_ms,Frequency_Hz,Method_version,Phase,Episode_start_s,Episode_duration_s,Episode_peak_kV`.
Each unique Case/Run/MM has one record per LG and LL, covering every ranked
identity and any chronological-only identities. Status is `actual`, `margin`,
`clear` or `not_assessed`; method is `chronological_peak_v1`.
All non-empty fault labels must agree for a Case/Run across both measurements,
all MMs and the ranked observations. Missing labels stay missing. A conflict
disables only the optional companion, with a warning identifying the first
conflicting Case/Run and the labels. Positive limits,
frequency and duration are required for assessed records. Phase/pair and
episode values appear only for qualifying records and describe the same
episode. Event time is physical simulation time, not a ranked index.

The dashboard compares each selected assessed row's effective thresholds
with the exact MM's workbook-derived SDPF and safety threshold. A mismatch
disables Sustained for that selection, rather than discarding the affected
observations. The dashboard never changes the Analyser classification or
re-qualifies its episodes. Only assessed records, including `clear`, are counted
in the denominator. `not_assessed` records are shown in the exclusions.
