# Voltage Envelopes Dashboard

Streamlit dashboard for comparing PSCAD representative LG/LL voltage envelopes with MM-specific insulation-coordination (IC) references and selected surge-arrester (SA) curves.

## Run locally

Use the project `.venv` and pinned `requirements.txt`. Double-click `run_app.bat`; it starts a fresh Streamlit server on the first available port from 8501 to 8510, opens the browser, and leaves the command window open with live logs. Press Ctrl+C or close that window to stop the server. Closing the browser tab alone leaves the server running. In local development, Streamlit reruns the app when its source files are saved.

```powershell
.\.venv\Scripts\streamlit.exe run .\app.py
```

`run_app.bat` does not install packages. Run `run_checks.bat` to execute the test suite.

## Deploy to Streamlit Community Cloud

Deploy `app.py` from the public GitHub repository's `main` branch. The existing hosted app is [voltage-envelopes-dashboard.streamlit.app](https://voltage-envelopes-dashboard.streamlit.app/). Choose Python 3.12 to match the local environment. `requirements.txt` installs the pinned Python packages, and `packages.txt` installs Chromium for report PNG exports. The public app has no runtime secrets; users upload their own project files in the sidebar.

If Community Cloud reports an `ImportError` for a helper imported from another project file, use **Manage app** to confirm the repository, `main` branch, and `app.py` entrypoint, then reboot that existing app. Reload the hosted URL and check that the upload interface and four dashboard tabs appear. If the error remains, capture the full traceback and deployed commit before changing code. Do not create a second deployment to work around a stale app process.

## Load project inputs

Choose one of the three supported input routes in the sidebar:

1. **Loose legacy files:** upload `LGp.csv`, `LLp.csv` and one `Input_Data_PSCAD_Python_v11*.xlsx` or `Input_Data_PSCAD_Python_0.11*.xlsx` workbook containing `MM_blocks`. You may also upload `SA.xlsx`/`SA_*.xlsx`, `RunEnvelopePeaks.csv.gz` and `EnvelopeExportManifest.json`. Existing role selection, manifest verification and eligible numeric peak-matching fallback are retained.
2. **Complete project ZIP (legacy):** upload one ZIP in the existing project format. It retains the same legacy loading and peak-validation behavior as loose uploads. Do not add loose workbooks or result files alongside this ZIP.
3. **Results-only ZIP:** upload one ZIP containing exactly one each of `LGp.csv`, `LLp.csv`, `RunEnvelopePeaks.csv.gz` and `EnvelopeExportManifest.json`. A version 2 ZIP can also include `SustainedSDPF.csv.gz`. Upload one supported PSCAD input workbook separately. A loose `SA.xlsx`/`SA_*.xlsx` is optional. The ZIP and workbooks can be uploaded in either order. The four required roles are locked to that ZIP and its manifest must verify the exact result bytes; this route never uses legacy numeric fallback. Unknown files and missing or duplicate required result roles, unexpected visible ZIP file members, loose result files, multiple ZIPs or ambiguous workbooks are rejected. If the ZIP is valid but the PSCAD input workbook is missing, the app asks for it and keeps analysis charts hidden.

All uploads are read in memory and are not extracted to disk. On legacy routes, if more than one candidate matches a role, select the intended source in the sidebar. Use the uploader's X beside a file to remove it; a changed upload set is loaded and validated automatically. There is no local or server-folder input.

For legacy routes, the manifest is the exact byte-level check for LG/LL and, when listed, `RunEnvelopePeaks.csv.gz`. If no manifest is supplied, or a valid manifest verifies LG/LL but not the peaks gzip, the app compares finite LG/LL `Max_all` points at ranked indices 0.004 s and 0.020 s with the corresponding SFO/TOV peaks by Case, Run and MM. It applies the exporter's 0.1 kV rounding. Only a complete match enables run-resolved heatmaps; it does not upgrade provenance to manifest-verified. Malformed or ambiguous manifests and mismatched LG/LL bytes block run-resolved use. A supplied legacy gzip that cannot be matched produces one warning above the tabs and leaves IC Heatmaps in representative-envelope mode; details and counts are under **Data & references → Validation**. The usual legacy CSV-only workflow has no peak-check warning when no gzip is supplied. The new Results-only ZIP route instead requires exact manifest verification and rejects malformed or invalid peaks without falling back.

On **IC Heatmaps**, **Sustained SDPF (Analyser)** is selected by default when verified results and matching limits are available. The Analyser’s duration-qualified results are shown without recomputation. **Ranked-envelope screening** uses the ranked peak at a fixed index, not consecutive time above a limit. Inconsistent fault labels or mismatched limits trigger a warning, not a mixed result. See the [data contract](docs/DATA_CONTRACT.md) for ZIP limits and fallback rules.

If the optional sustained data are rejected, the verified ranked results remain available. Correct the reported mismatch and upload the matching files to enable the sustained assessment.

On a fresh start, the sidebar stays upload-only until non-empty LG, LL and MM data have loaded. Voltage, IC, SA and envelope controls appear after the required project inputs are ready.

An SA workbook needs only `SA_Curves` (`Duration_s` plus one column per SA curve) and `MM_Assignment` (`MM_ID`, `SA_ID`). `SA_Types` and calculation helper sheets are optional and ignored. An SA curve's voltage class comes from joining its MM assignment to `MM_blocks.Group` and reading that row's `Un`. The selector shows curves mapped to the selected voltage; curves mapped to selected MM points are checked by default, and other curves at that voltage can be selected too.
## Dashboard views

- **Summary** is the main view. It plots the pointwise maximum LG and LL envelopes over the selected Cases and MM points.
- **All envelopes** plots individual curves. Below the plots, separate SFO and TOV tables show exceedances for the matching part of the selected IC reference. Each row groups a measurement, Case and MM point; `Max_all` rows list `Run (Fault_type)` labels from the ranked samples above the reference. Select a row to highlight its curve.
- **IC Heatmaps** defaults to LL and keeps the existing LGp/LLp representative-envelope mode unless a supplied `RunEnvelopePeaks.csv.gz` passes exact-manifest verification or the 0.004/0.020 s representative-point match. An accepted file provides one fixed SFO/TOV peak record per Case/Run/MM; Y can then be MM element, Run or Fault type when fault mapping exists. Percentages use eligible records in each displayed cell. Summary and All envelopes continue to use LGp/LLp.
- **Data & references** keeps source details and validation at the bottom, after the analysis views.

The Summary, All envelopes, IC Heatmaps and Data & references tabs appear at the top of the main page. Under each analysis tab, the Cases and MM point panels are inside a collapsed **Cases and MM points** section; the selected/available counts stay visible while it is closed. Expanding it shows the existing bordered, side-by-side chip panels with All and Clear controls. Data & references hides these filters because they do not affect that view. Voltage levels and Envelope channel are label-sized, single-select pills; the four channel options fit on one row at the standard sidebar width and wrap when needed. IC reference remains a two-option segmented control. SA limit chips show curves mapped to the selected voltage. Assignments to selected MM points are checked by default; additional same-voltage curves can be selected for the LG overlay. Envelope controls for index range and channel are near the bottom of the sidebar on All envelopes.

The Plotly legend uses automatic columns (up to three) and a native scroll area with a fixed maximum height. Summary shows `Maximum envelope` in the first legend row; IC and SA references start on a separate row below. All envelopes tables and the legacy IC Heatmap mode compare ranked-index samples using the selected Withstand or Safety margin basis. Run-resolved heatmaps use the [saved SFO and TOV ranks](docs/DATA_CONTRACT.md#version-3-ranked-points) for SIWL and SDPF (0.004/0.020 s for legacy inputs). `Run` and `Fault_type` on the merged LGp/LLp curves remain point provenance; the optional run-peaks file carries the individual run/MM observations. Those heatmap percentages are shares of eligible records in the cell, not simulation probabilities. SA curves remain visual references; no SA violation table is calculated until actual exposure-time data is available.

Summary and All envelopes each have one **results workbook** action and one **report charts (.zip)** action. Their ZIP contains separate fixed-size 1800 × 1050 px LG and LL PNGs, sized to fit together on an A4 portrait page with captions when placed at about 17 cm wide. Summary PNGs retain the `Maximum envelope` curve label and limits in one legend below the x-axis title; All envelopes PNGs retain only the IC/SA limit labels there. Report PNGs preserve their original approved legend placement, independent of on-page Summary spacing. IC Heatmaps extends the same results workbook and has a separate ZIP containing only displayed heatmap panels, with continuation images for large matrices. Kaleido is pinned in `requirements.txt`, and `packages.txt` installs Chromium for Streamlit Community Cloud. The two-sheet SA template is available under Data & references; the legacy conversion workflow has been removed.

## Engineering interpretation

The `Time (s)` in LGp/LLp is an index used to rank representative envelopes; it is not a reconstructed waveform. The app plots the IC convention from `MM_blocks`: SIWL before 0.020 s, SDPF × √2 from 0.020 s, and Safety margin = withstand peak / 1.15. The All envelopes SFO/TOV tables and both IC Heatmap modes are numerical comparisons on ranked indices, not chronological compliance results. In legacy mode the denominator is eligible Case × MM representative envelopes; in run-resolved mode it is eligible run/MM records, grouped by the selected axes. The optional file’s fixed SFO/TOV points do not reconstruct full per-run curves. SA curves use elapsed duration but are not compared to ranked-index samples. The SDPF RMS basis is a project assumption. SA curves are source references; blanks are preserved, and the 0 s source point is not a physical zero-duration withstand value.

See [traceability](docs/TRACEABILITY.md), [app reference and design principles](docs/APP_REFERENCE.md), [data contract](docs/DATA_CONTRACT.md), [architecture](docs/ARCHITECTURE.md), [validation record](docs/VALIDATION.md), [performance record](docs/PERFORMANCE.md) and [changelog](docs/CHANGELOG.md).
