"""Read-only discovery and normalisation for voltage-envelope source files."""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

import pandas as pd

from sa_data import SAData, load_sa_workbook, validate_sa_compatibility
from validation import (
    make_issue,
    validate_cross_sources,
    validate_envelope,
    validate_mm_blocks,
    RUN_PEAK_COLUMNS,
    RUN_PEAK_VALUE_COLUMNS,
    PeakMatchResult,
    compare_representative_peak_points,
    validate_run_peaks,
)


SOURCE_ROLES = ("lg", "ll", "mm", "sa", "run_peaks", "manifest")
EXPORT_MANIFEST_FILENAME = "EnvelopeExportManifest.json"
EXPORT_MANIFEST_NAMES = {
    "lg": "LGp.csv",
    "ll": "LLp.csv",
    "run_peaks": "RunEnvelopePeaks.csv.gz",
}
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
SKIP_ARCHIVE_DIRS = {".git", ".venv", "__pycache__", "__macosx", "graphify-out", "templates", "tests", "docs", "exports", "uploads", "output"}


@dataclass(frozen=True)
class SourceCandidate:
    role: str
    filename: str
    origin: str
    path: Path | None = None
    data: bytes | None = None
    content_digest: str = field(init=False, repr=False)

    def __post_init__(self) -> None:
        digest = sha256(self.data or b"").hexdigest() if self.path is None else ""
        object.__setattr__(self, "content_digest", digest)

    @property
    def label(self) -> str:
        return f"{self.filename} · {self.origin}"

    @property
    def identity(self) -> str:
        if self.path is not None:
            return f"{self.role}|{self.origin}|{self.path.resolve()}"
        return f"{self.role}|{self.origin}|{self.filename}|{self.content_digest}"

    def source(self) -> Path | BytesIO:
        if self.path is not None:
            return self.path
        return BytesIO(self.data or b"")


@dataclass
class ProjectData:
    lg: pd.DataFrame | None = None
    ll: pd.DataFrame | None = None
    run_peaks: pd.DataFrame | None = None
    mm_blocks: pd.DataFrame | None = None
    input_meta: dict[str, object] = field(default_factory=dict)
    sa: SAData | None = None
    source_names: dict[str, str] = field(default_factory=dict)
    source_origins: dict[str, str] = field(default_factory=dict)
    issues: list[dict[str, object]] = field(default_factory=list)
    export_provenance_status: str = "absent"
    export_provenance_message: str = ""
    export_manifest_candidate_count: int = 0
    run_peaks_rejected_by_manifest: bool = False
    run_peaks_accepted: bool = False
    peak_match_result: PeakMatchResult | None = None


@dataclass(frozen=True)
class ManifestValidationResult:
    status: str
    message: str
    run_peaks_verified: bool = False
    may_compare_run_peaks: bool = False


def classify_filename(filename: str) -> str | None:
    name = Path(filename).name.casefold()
    if name == EXPORT_MANIFEST_FILENAME.casefold():
        return "manifest"
    if name == "runenvelopepeaks.csv.gz":
        return "run_peaks"
    stem = Path(name).stem
    suffix = Path(name).suffix.casefold()
    if suffix == ".csv":
        if "lgp" in stem:
            return "lg"
        if "llp" in stem:
            return "ll"
    if suffix in {".xlsx", ".xlsm"}:
        if stem.startswith(("input_data_pscad_python_v11", "input_data_pscad_python_0.11")) or "mm_blocks" in stem:
            return "mm"
        if suffix == ".xlsx" and (stem == "sa" or stem.startswith("sa_")):
            return "sa"
    return None


def discover_sources(
    uploads: list[tuple[str, bytes]] | None = None,
) -> dict[str, list[SourceCandidate]]:
    """Find supported inputs from one ZIP or a set of separately uploaded files."""
    candidates: dict[str, list[SourceCandidate]] = {role: [] for role in SOURCE_ROLES}
    uploaded_files = list(uploads or [])
    zip_files = [(filename, data) for filename, data in uploaded_files if Path(filename).suffix.casefold() == ".zip"]
    if len(zip_files) > 1 or (zip_files and len(uploaded_files) > 1):
        raise ValueError("Upload either one project ZIP or the individual CSV/XLSX files, not both.")

    for filename, data in uploaded_files:
        if Path(filename).suffix.casefold() == ".zip":
            try:
                with ZipFile(BytesIO(data)) as archive:
                    for member in archive.infolist():
                        parts = Path(member.filename.replace("\\", "/")).parts
                        if (
                            member.is_dir()
                            or member.filename.startswith("~$")
                            or any(part.casefold() in SKIP_ARCHIVE_DIRS or part.startswith(".") for part in parts[:-1])
                        ):
                            continue
                        member_name = Path(member.filename).name
                        role = classify_filename(member_name)
                        if role:
                            candidates[role].append(
                                SourceCandidate(role, member_name, "Project ZIP", data=archive.read(member))
                            )
            except BadZipFile as exc:
                raise ValueError(f"{filename} is not a valid ZIP archive.") from exc
            continue
        role = classify_filename(filename)
        if role:
            candidates[role].append(SourceCandidate(role, Path(filename).name, "Uploaded", data=bytes(data)))
    for role in candidates:
        candidates[role].sort(key=lambda candidate: (candidate.filename.casefold(), candidate.origin))
    return candidates


def _candidate_sha256(candidate: SourceCandidate) -> str:
    """Hash the exact source bytes, including compression for uploaded gzip files."""
    if candidate.path is None:
        return candidate.content_digest
    digest = sha256()
    with candidate.path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def source_signature(
    selected: dict[str, SourceCandidate | None],
    manifest_candidates: list[SourceCandidate] | None = None,
) -> str:
    """Key cached data to selected source bytes and all manifest candidates."""
    parts: list[str] = []
    for role in SOURCE_ROLES:
        candidate = selected.get(role)
        if candidate is None:
            parts.append(f"{role}=missing")
        else:
            try:
                parts.append(f"{candidate.identity}|{_candidate_sha256(candidate)}")
            except OSError as exc:
                parts.append(f"{candidate.identity}|{exc}")
    selected_manifest = selected.get("manifest")
    for candidate in sorted(manifest_candidates or [], key=lambda item: (item.identity, item.filename)):
        if candidate is selected_manifest:
            continue
        try:
            parts.append(f"manifest-candidate|{candidate.identity}|{_candidate_sha256(candidate)}")
        except OSError as exc:
            parts.append(f"manifest-candidate|{candidate.identity}|{exc}")
    return sha256("\n".join(parts).encode("utf-8")).hexdigest()


def _reject_duplicate_json_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _manifest_validation(
    selected: dict[str, SourceCandidate | None],
    manifest_candidate_count: int,
) -> ManifestValidationResult:
    """Verify exact manifest bytes and identify when ranked-point matching may be used."""
    manifest = selected.get("manifest")
    if manifest_candidate_count == 0:
        return ManifestValidationResult(
            "absent",
            "No EnvelopeExportManifest.json was supplied; selected files are not byte-certified as one bundle.",
            may_compare_run_peaks=True,
        )
    if manifest_candidate_count != 1 or manifest is None:
        return ManifestValidationResult(
            "invalid",
            "Multiple or unresolved EnvelopeExportManifest.json files were supplied; no bundle is certified.",
        )

    try:
        raw_manifest = manifest.data if manifest.path is None else manifest.path.read_bytes()
        document = json.loads(
            (raw_manifest or b"").decode("utf-8"),
            object_pairs_hook=_reject_duplicate_json_keys,
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        return ManifestValidationResult(
            "invalid", f"Envelope export manifest is malformed; no bundle is certified ({exc})."
        )

    if not isinstance(document, dict) or set(document) != {"schema_version", "files"}:
        return ManifestValidationResult(
            "invalid", "Envelope export manifest has an unsupported structure; no bundle is certified."
        )
    version = document.get("schema_version")
    if type(version) is not int or version != 1:
        return ManifestValidationResult(
            "invalid", "Envelope export manifest schema version is unsupported; no bundle is certified."
        )
    files = document.get("files")
    if not isinstance(files, dict) or not {"lg", "ll"}.issubset(files) or not set(files).issubset(EXPORT_MANIFEST_NAMES):
        return ManifestValidationResult(
            "invalid", "Envelope export manifest must map LG and LL, with optional run_peaks; no bundle is certified."
        )

    entries: dict[str, dict[str, str]] = {}
    for role in ("lg", "ll", "run_peaks"):
        if role not in files:
            continue
        entry = files[role]
        if not isinstance(entry, dict) or set(entry) != {"name", "sha256"}:
            return ManifestValidationResult(
                "invalid", f"Envelope export manifest has an invalid {role} file entry; no bundle is certified."
            )
        if entry.get("name") != EXPORT_MANIFEST_NAMES[role]:
            return ManifestValidationResult(
                "invalid", f"Envelope export manifest uses an unsupported {role} filename; no bundle is certified."
            )
        expected_digest = entry.get("sha256")
        if not isinstance(expected_digest, str) or not _SHA256_PATTERN.fullmatch(expected_digest):
            return ManifestValidationResult(
                "invalid", f"Envelope export manifest has an invalid {role} SHA-256 digest; no bundle is certified."
            )
        entries[role] = entry

    for role in ("lg", "ll"):
        candidate = selected.get(role)
        if candidate is None:
            return ManifestValidationResult(
                "invalid", f"The selected bundle is missing the manifest's {role} file; no bundle is certified."
            )
        try:
            actual_digest = _candidate_sha256(candidate)
        except OSError as exc:
            return ManifestValidationResult(
                "invalid", f"Could not hash the selected {role} file; no bundle is certified ({exc})."
            )
        if actual_digest != entries[role]["sha256"]:
            return ManifestValidationResult(
                "invalid", f"The selected {role} file does not match the manifest digest; run-level screening is disabled."
            )

    peaks_candidate = selected.get("run_peaks")
    if "run_peaks" not in entries:
        if peaks_candidate is not None:
            return ManifestValidationResult(
                "partial",
                "LG/LL bytes match the manifest; the selected run-peaks file is not listed and needs ranked-point matching.",
                may_compare_run_peaks=True,
            )
        return ManifestValidationResult(
            "verified",
            "The selected LG/LL source bytes match the export manifest.",
        )

    if peaks_candidate is None:
        return ManifestValidationResult(
            "partial",
            "LG/LL bytes match the manifest; its listed run-peaks file was not supplied.",
        )
    try:
        peaks_digest = _candidate_sha256(peaks_candidate)
    except OSError as exc:
        return ManifestValidationResult(
            "partial",
            f"LG/LL bytes match the manifest, but the selected run-peaks file could not be hashed ({exc}).",
            may_compare_run_peaks=True,
        )
    if peaks_digest == entries["run_peaks"]["sha256"]:
        return ManifestValidationResult(
            "verified",
            "The selected LG/LL and run-peaks bytes match the export manifest.",
            run_peaks_verified=True,
        )
    return ManifestValidationResult(
        "partial",
        "LG/LL bytes match the manifest; the selected run-peaks gzip does not match its digest and needs ranked-point matching.",
        may_compare_run_peaks=True,
    )


def _read_csv(candidate: SourceCandidate) -> pd.DataFrame:
    compression = "gzip" if candidate.filename.casefold().endswith(".gz") else "infer"
    if candidate.path is not None:
        return pd.read_csv(candidate.path, compression=compression)
    return pd.read_csv(BytesIO(candidate.data or b""), compression=compression)


def _excel_file(candidate: SourceCandidate) -> pd.ExcelFile:
    return pd.ExcelFile(candidate.source(), engine="openpyxl")


def _read_mm_workbook(candidate: SourceCandidate) -> tuple[pd.DataFrame, dict[str, object]]:
    with _excel_file(candidate) as workbook:
        if "MM_blocks" not in workbook.sheet_names:
            raise ValueError("The input workbook has no MM_blocks worksheet.")
        mm = pd.read_excel(workbook, sheet_name="MM_blocks")
        input_meta: dict[str, object] = {}
        if "Input_Data" in workbook.sheet_names:
            raw = pd.read_excel(workbook, sheet_name="Input_Data", header=None)
            for _, row in raw.iloc[:, :2].iterrows():
                if len(row) < 2 or pd.isna(row.iloc[0]) or pd.isna(row.iloc[1]):
                    continue
                key = str(row.iloc[0]).strip().casefold()
                if key and key not in {"parameter", "study type", "input parameters pre snapshot", "input parameters post snapshot"}:
                    input_meta[key] = row.iloc[1]
    mm.columns = [str(column).strip() for column in mm.columns]
    for column in mm.columns:
        if column != "Group":
            mm[column] = pd.to_numeric(mm[column], errors="coerce")
    return mm, input_meta


def load_project_data(
    selected: dict[str, SourceCandidate | None],
    manifest_candidate_count: int | None = None,
) -> ProjectData:
    """Read selected inputs, validate them and return a detached snapshot."""
    data = ProjectData()
    for role, candidate in selected.items():
        if candidate is not None:
            data.source_names[role] = candidate.filename
            data.source_origins[role] = candidate.origin

    if manifest_candidate_count is None:
        manifest_candidate_count = int(selected.get("manifest") is not None)
    data.export_manifest_candidate_count = manifest_candidate_count
    manifest_result = _manifest_validation(selected, manifest_candidate_count)
    data.export_provenance_status = manifest_result.status
    data.export_provenance_message = manifest_result.message
    if data.export_provenance_status == "invalid":
        data.run_peaks_rejected_by_manifest = selected.get("run_peaks") is not None
        data.issues.append(
            make_issue(
                "Warning",
                "Export bundle",
                "manifest_not_verified",
                data.export_provenance_message,
            )
        )

    for role, label in (("lg", "LG CSV"), ("ll", "LL CSV")):
        candidate = selected.get(role)
        if candidate is None:
            data.issues.append(make_issue("Error", label, "source_not_selected", f"Select a {label} file.", blocking=True))
            continue
        try:
            frame = _read_csv(candidate)
            for column in ("Time (s)", "Max_A", "Max_B", "Max_C", "Max_all", "Run"):
                if column in frame.columns:
                    frame[column] = pd.to_numeric(frame[column], errors="coerce")
            duplicate_rows = int(frame.duplicated().sum())
            if duplicate_rows:
                frame = frame.drop_duplicates(keep="first").reset_index(drop=True)
                data.issues.append(
                    make_issue(
                        "Warning",
                        label,
                        "exact_duplicate_rows_removed",
                        f"{duplicate_rows:,} exact duplicate rows were removed; the retained measurements are unchanged.",
                    )
                )
            setattr(data, role, frame)
            data.issues.extend(validate_envelope(frame, label))
        except Exception as exc:
            data.issues.append(make_issue("Error", label, "read_error", f"Could not read {candidate.filename}: {exc}", blocking=True))

    mm_candidate = selected.get("mm")
    if mm_candidate is None:
        data.issues.extend(validate_mm_blocks(None))
    else:
        try:
            data.mm_blocks, data.input_meta = _read_mm_workbook(mm_candidate)
            data.issues.extend(validate_mm_blocks(data.mm_blocks))
        except Exception as exc:
            data.issues.append(make_issue("Error", "MM workbook", "read_error", f"Could not read {mm_candidate.filename}: {exc}"))

    peaks_candidate = None if data.run_peaks_rejected_by_manifest else selected.get("run_peaks")
    if peaks_candidate is not None:
        try:
            frame = _read_csv(peaks_candidate)
            duplicate_rows = int(frame.duplicated().sum())
            if duplicate_rows:
                frame = frame.drop_duplicates(keep="first").reset_index(drop=True)
                data.issues.append(
                    make_issue(
                        "Warning",
                        "Run envelope peaks",
                        "exact_duplicate_rows_removed",
                        f"{duplicate_rows:,} exact duplicate rows were removed; retained values are unchanged.",
                    )
                )
            peak_issues = validate_run_peaks(frame, "Run envelope peaks")
            data.issues.extend(peak_issues)
            if not any(bool(issue.get("Blocking")) for issue in peak_issues):
                frame = frame.loc[:, RUN_PEAK_COLUMNS].copy()
                frame["Case"] = frame["Case"].astype("string").str.strip()
                frame["MM_ID"] = frame["MM_ID"].astype("string").str.strip()
                frame["Fault_type"] = frame["Fault_type"].astype("string").str.strip()
                frame["Fault_type"] = frame["Fault_type"].replace("", pd.NA)
                frame["Run"] = pd.to_numeric(frame["Run"], errors="coerce").astype("Int64")
                for column in RUN_PEAK_VALUE_COLUMNS:
                    frame[column] = pd.to_numeric(frame[column], errors="coerce")

                duplicate_keys = frame.duplicated(["Case", "Run", "MM_ID"], keep=False)
                if duplicate_keys.any():
                    data.issues.append(
                        make_issue(
                            "Error",
                            "Run envelope peaks",
                            "duplicate_normalized_run_mm",
                            f"{int(duplicate_keys.sum())} rows share a Case/Run/MM_ID key after identity normalization; each key must occur once.",
                            blocking=True,
                        )
                    )
                else:
                    fault_map = frame.dropna(subset=["Fault_type"])
                    conflicting = (
                        fault_map.groupby(["Case", "Run"], dropna=False)["Fault_type"]
                        .nunique()
                    )
                    conflicting_keys = set(conflicting[conflicting > 1].index.tolist())
                    if conflicting_keys:
                        conflict_mask = pd.MultiIndex.from_frame(frame[["Case", "Run"]]).isin(conflicting_keys)
                        frame.loc[conflict_mask, "Fault_type"] = pd.NA
                    data.run_peaks = frame
        except Exception as exc:
            data.issues.append(
                make_issue(
                    "Error",
                    "Run envelope peaks",
                    "read_error",
                    f"Could not read {peaks_candidate.filename}: {exc}",
                    blocking=True,
                )
            )

    if data.run_peaks_rejected_by_manifest:
        data.peak_match_result = PeakMatchResult(
            "manifest_blocked",
            "Run peaks were not checked because the export manifest is invalid or ambiguous.",
            warning_message="Run peaks could not be checked because the export manifest is invalid or ambiguous. Run-level heatmaps are off.",
        )
    elif selected.get("run_peaks") is None:
        data.peak_match_result = PeakMatchResult(
            "not_supplied",
            "RunEnvelopePeaks.csv.gz was not supplied; representative-envelope heatmaps remain available.",
        )
    elif data.run_peaks is None:
        peak_problem = next(
            (
                str(issue["Message"])
                for issue in data.issues
                if issue.get("Area") == "Run envelope peaks" and issue.get("Blocking")
            ),
            "The supplied file could not be validated.",
        )
        data.peak_match_result = PeakMatchResult(
            "unusable",
            f"Run peaks are unusable: {peak_problem}",
            warning_message=f"Run peaks are unusable: {peak_problem} Run-level heatmaps are off.",
        )
    elif manifest_result.run_peaks_verified:
        data.run_peaks_accepted = True
        data.peak_match_result = PeakMatchResult(
            "manifest_verified",
            "Export manifest verified: selected LG/LL and run-peaks bytes match; run-level heatmaps are enabled.",
        )
    elif manifest_result.may_compare_run_peaks:
        match_result = compare_representative_peak_points(data.lg, data.ll, data.run_peaks)
        if match_result.status == "matched":
            data.run_peaks_accepted = True
            data.peak_match_result = PeakMatchResult(
                "matched",
                f"{match_result.message} Export provenance remains unverified.",
                match_result.matched_points,
                match_result.total_points,
            )
        else:
            data.run_peaks = None
            data.peak_match_result = match_result
    else:
        data.run_peaks = None
        data.peak_match_result = PeakMatchResult(
            "unverified",
            "Run peaks were not accepted because the selected sources could not be verified.",
            warning_message="Run peaks could not be verified. Run-level heatmaps are off; see Data & references → Validation.",
        )

    sa_candidate = selected.get("sa")
    if sa_candidate is not None:
        data.sa = load_sa_workbook(sa_candidate.source() if sa_candidate.path is not None else sa_candidate.data or b"", sa_candidate.filename)
        data.issues.extend(data.sa.issues)
        data.issues.extend(validate_sa_compatibility(data.sa, data.mm_blocks))

    data.issues.extend(validate_cross_sources(data.lg, data.ll, data.mm_blocks, data.input_meta))
    return data
