"""Read-only discovery and normalisation for voltage-envelope source files."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from hashlib import sha256
from io import BytesIO
import gzip
import json
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

import numpy as np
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
    RankedTimes,
    RANK_TIME_COLUMNS,
    RANK_TIME_TOLERANCE_S,
    compare_representative_peak_points,
    validate_run_peaks,
)


from sustained_sdpf_import import SUSTAINED_FILENAME, validate_sustained_sdpf

SOURCE_ROLES = ("lg", "ll", "mm", "sa", "run_peaks", "sustained_sdpf", "manifest")
EXPORT_MANIFEST_FILENAME = "EnvelopeExportManifest.json"
EXPORT_MANIFEST_NAMES = {
    "lg": "LGp.csv",
    "ll": "LLp.csv",
    "run_peaks": "RunEnvelopePeaks.csv.gz",
}
RESULTS_ZIP_ROLES = ("lg", "ll", "run_peaks", "manifest")
RESULTS_ZIP_MEMBER_NAMES = {**EXPORT_MANIFEST_NAMES, "manifest": EXPORT_MANIFEST_FILENAME, "sustained_sdpf": SUSTAINED_FILENAME}
# The actual 07_Test_data result members expand to about 45.4 MiB in total.
# These limits allow modest growth while bounding in-memory ZIP and nested-gzip reads.
RESULTS_ZIP_MAX_ENTRIES = 16
RESULTS_ZIP_MAX_ARCHIVE_BYTES = 96 * 1024 * 1024
RESULTS_ZIP_MAX_TOTAL_BYTES = 96 * 1024 * 1024
RESULTS_ZIP_MAX_MEMBER_BYTES = {
    "lg": 64 * 1024 * 1024,
    "ll": 64 * 1024 * 1024,
    "run_peaks": 16 * 1024 * 1024,
    "manifest": 1 * 1024 * 1024,
    "sustained_sdpf": 16 * 1024 * 1024,
}
RESULTS_ZIP_MAX_PEAKS_EXPANDED_BYTES = 64 * 1024 * 1024
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
SKIP_ARCHIVE_DIRS = {".git", ".venv", "__pycache__", "__macosx", "graphify-out", "templates", "tests", "docs", "exports", "uploads", "output"}


@dataclass(frozen=True)
class SourceCandidate:
    role: str
    filename: str
    origin: str
    path: Path | None = None
    data: bytes | None = None
    requires_exact_manifest: bool = False
    max_uncompressed_bytes: int | None = None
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
    sustained_sdpf: pd.DataFrame | None = None
    sustained_sdpf_message: str = ""
    ranked_times: RankedTimes = field(default_factory=RankedTimes)


@dataclass(frozen=True)
class ManifestValidationResult:
    status: str
    message: str
    run_peaks_verified: bool = False
    may_compare_run_peaks: bool = False
    sustained_sdpf_verified: bool = False
    sustained_sdpf_message: str = ""
    ranked_times: RankedTimes | None = None


class _BoundedReader:
    """Limit bytes returned from a streaming reader without materialising it."""

    def __init__(self, source, limit: int, label: str) -> None:
        self._source = source
        self._limit = limit
        self._label = label
        self._read = 0

    def read(self, size: int = -1) -> bytes:
        # Read at most one byte beyond the limit so overflow is detected while
        # keeping the overshoot bounded, even when the parser asks for all data.
        remaining = self._limit - self._read
        requested = remaining + 1 if size is None or size < 0 else min(size, remaining + 1)
        chunk = self._source.read(requested)
        self._read += len(chunk)
        if self._read > self._limit:
            raise ValueError(
                f"{self._label} expands beyond the {self._limit:,}-byte decompression limit."
            )
        return chunk

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return False

    def close(self) -> None:
        self._source.close()

    @property
    def closed(self) -> bool:
        return self._source.closed


def classify_filename(filename: str) -> str | None:
    name = Path(filename).name.casefold()
    if name == EXPORT_MANIFEST_FILENAME.casefold():
        return "manifest"
    if name == SUSTAINED_FILENAME.casefold():
        return "sustained_sdpf"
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


def _visible_zip_members(
    archive: ZipFile,
    *,
    results_bundle: bool = False,
) -> list[tuple[object, str, str | None]]:
    """Return non-metadata members as (ZipInfo, basename, classified role)."""
    visible: list[tuple[object, str, str | None]] = []
    skipped_directories = {"__macosx"} if results_bundle else SKIP_ARCHIVE_DIRS
    for member in archive.infolist():
        normalized = member.filename.replace("\\", "/")
        parts = Path(normalized).parts
        if (
            member.is_dir()
            or normalized.startswith("~$")
            or not parts
            or parts[-1].startswith(".")
            or any(part.casefold() in skipped_directories or part.startswith(".") for part in parts[:-1])
        ):
            continue
        name = parts[-1]
        visible.append((member, name, classify_filename(name)))
    return visible


def _read_bounded_zip_member(archive: ZipFile, member: object, role: str) -> bytes:
    """Read one results member without allocating beyond its role-specific limit."""
    limit = RESULTS_ZIP_MAX_MEMBER_BYTES[role]
    member_name = member.filename.replace("\\", "/").rsplit("/", 1)[-1]
    output = BytesIO()
    total = 0
    try:
        with archive.open(member, "r") as source:
            while True:
                chunk = source.read(min(1024 * 1024, limit - total + 1))
                if not chunk:
                    break
                total += len(chunk)
                if total > limit:
                    raise ValueError(
                        f"Results ZIP member {member_name} "
                        f"expands beyond the {limit:,}-byte limit."
                    )
                output.write(chunk)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Could not read results ZIP member {member.filename}: {exc}") from exc
    if total != member.file_size:
        raise ValueError(
            f"Results ZIP member {member.filename} has an inconsistent declared and actual size."
        )
    return output.getvalue()


def _discover_results_zip(
    archive: ZipFile,
    archive_name: str,
    members: list[tuple[object, str, str | None]],
    archive_size: int,
) -> dict[str, SourceCandidate]:
    """Validate the four core members and the optional sustained companion."""
    if archive_size > RESULTS_ZIP_MAX_ARCHIVE_BYTES:
        raise ValueError(
            f"Results ZIP is {archive_size:,} bytes; the compressed archive limit is "
            f"{RESULTS_ZIP_MAX_ARCHIVE_BYTES:,} bytes."
        )
    if len(archive.infolist()) > RESULTS_ZIP_MAX_ENTRIES:
        raise ValueError(
            f"Results ZIP contains {len(archive.infolist())} entries; "
            f"the limit is {RESULTS_ZIP_MAX_ENTRIES}."
        )

    by_role: dict[str, list[tuple[object, str]]] = {role: [] for role in RESULTS_ZIP_MEMBER_NAMES}
    unexpected: list[str] = []
    for member, name, role in members:
        if role in by_role:
            by_role[role].append((member, name))
        else:
            unexpected.append(name)

    missing = [role for role in RESULTS_ZIP_ROLES if not by_role[role]]
    duplicate = [role for role in by_role if len(by_role[role]) > 1]
    if missing or duplicate:
        details = []
        if missing:
            details.append("missing " + ", ".join(RESULTS_ZIP_MEMBER_NAMES[role] for role in missing))
        if duplicate:
            details.append("duplicate " + ", ".join(RESULTS_ZIP_MEMBER_NAMES[role] for role in duplicate))
        raise ValueError(
            "Results ZIP is incomplete or ambiguous (" + "; ".join(details) + "). "
            "It must contain exactly one LGp.csv, LLp.csv, RunEnvelopePeaks.csv.gz, "
            "and EnvelopeExportManifest.json."
        )
    if unexpected:
        raise ValueError(
            "Results ZIP contains unexpected file(s): " + ", ".join(sorted(unexpected)) + ". "
            "Keep only LGp.csv, LLp.csv, RunEnvelopePeaks.csv.gz, EnvelopeExportManifest.json, "
            "and optional SustainedSDPF.csv.gz in it."
        )

    included_roles = (*RESULTS_ZIP_ROLES, "sustained_sdpf") if by_role["sustained_sdpf"] else RESULTS_ZIP_ROLES
    selected_members: dict[str, object] = {}
    declared_total = 0
    for role in included_roles:
        member, name = by_role[role][0]
        expected_name = RESULTS_ZIP_MEMBER_NAMES[role]
        if name.casefold() != expected_name.casefold():
            raise ValueError(
                f"Results ZIP must use the canonical member name {expected_name}; found {name}."
            )
        limit = RESULTS_ZIP_MAX_MEMBER_BYTES[role]
        if member.file_size > limit:
            raise ValueError(
                f"Results ZIP member {expected_name} is {member.file_size:,} bytes; "
                f"the limit is {limit:,} bytes."
            )
        declared_total += member.file_size
        selected_members[role] = member

    if declared_total > RESULTS_ZIP_MAX_TOTAL_BYTES:
        raise ValueError(
            f"Results ZIP expands to {declared_total:,} bytes; "
            f"the total uncompressed limit is {RESULTS_ZIP_MAX_TOTAL_BYTES:,} bytes."
        )

    candidates: dict[str, SourceCandidate] = {}
    for role in included_roles:
        member = selected_members[role]
        name = RESULTS_ZIP_MEMBER_NAMES[role]
        try:
            content = _read_bounded_zip_member(archive, member, role)
        except ValueError as exc:
            if role != "sustained_sdpf" or exc.__cause__ is None:
                raise
            # Empty content fails the optional digest without blocking verified core files.
            content = b""
        candidates[role] = SourceCandidate(
            role,
            name,
            "Results ZIP",
            data=content,
            requires_exact_manifest=True,
            max_uncompressed_bytes=(
                RESULTS_ZIP_MAX_PEAKS_EXPANDED_BYTES if role in {"run_peaks", "sustained_sdpf"} else None
            ),
        )

    selected = {role: candidates.get(role) for role in SOURCE_ROLES}
    manifest_result = _manifest_validation(selected, 1)
    if manifest_result.status != "verified" or not manifest_result.run_peaks_verified:
        raise ValueError(
            f"{archive_name} was not accepted as a results ZIP because exact manifest verification failed: "
            f"{manifest_result.message}"
        )
    return candidates


def discover_sources(
    uploads: list[tuple[str, bytes]] | None = None,
) -> dict[str, list[SourceCandidate]]:
    """Discover a legacy source set or a verified results ZIP with loose workbooks."""
    candidates: dict[str, list[SourceCandidate]] = {role: [] for role in SOURCE_ROLES}
    uploaded_files = list(uploads or [])
    zip_files = [(filename, data) for filename, data in uploaded_files if Path(filename).suffix.casefold() == ".zip"]
    if len(zip_files) > 1:
        raise ValueError("Upload only one ZIP archive at a time.")

    if zip_files:
        filename, data = zip_files[0]
        loose_files = [
            (loose_name, loose_data, classify_filename(loose_name))
            for loose_name, loose_data in uploaded_files
            if Path(loose_name).suffix.casefold() != ".zip"
        ]
        try:
            with ZipFile(BytesIO(data)) as archive:
                members = _visible_zip_members(archive)
                results_members = _visible_zip_members(archive, results_bundle=True)
                role_counts = {role: 0 for role in SOURCE_ROLES}
                for _, _, role in members:
                    if role in role_counts:
                        role_counts[role] += 1

                has_mm_workbook = role_counts["mm"] > 0
                has_result_members = any(
                    role in RESULTS_ZIP_ROLES for _, _, role in results_members
                )
                if not has_mm_workbook and has_result_members:
                    loose_result_roles = [
                        loose_name
                        for loose_name, _, role in loose_files
                        if role in RESULTS_ZIP_MEMBER_NAMES
                    ]
                    if loose_result_roles:
                        raise ValueError(
                            "A Results ZIP already contains the LG, LL, run-peaks and manifest files. "
                            "Remove loose result files; upload only the PSCAD input workbook and optional SA workbook with it."
                        )
                    unsupported_loose_roles = [
                        loose_name
                        for loose_name, _, role in loose_files
                        if role not in {"mm", "sa"}
                    ]
                    if unsupported_loose_roles:
                        raise ValueError(
                            "A Results ZIP can be combined only with one PSCAD input workbook and optional SA workbook; "
                            "remove: " + ", ".join(unsupported_loose_roles) + "."
                        )
                    if sum(role == "mm" for _, _, role in loose_files) > 1:
                        raise ValueError("Upload one PSCAD input workbook with a Results ZIP.")
                    if sum(role == "sa" for _, _, role in loose_files) > 1:
                        raise ValueError("Upload at most one SA workbook with a Results ZIP.")

                    result_candidates = _discover_results_zip(archive, filename, results_members, len(data))
                    for role, candidate in result_candidates.items():
                        candidates[role].append(candidate)
                    for loose_name, loose_data, role in loose_files:
                        if role in {"mm", "sa"}:
                            candidates[role].append(
                                SourceCandidate(role, Path(loose_name).name, "Uploaded", data=bytes(loose_data))
                            )
                else:
                    if loose_files:
                        raise ValueError(
                            "Upload either one complete project ZIP or individual CSV/XLSX files, not both. "
                            "A complete project ZIP cannot be mixed with loose workbooks."
                        )
                    for member, member_name, role in members:
                        if role:
                            candidates[role].append(
                                SourceCandidate(role, member_name, "Project ZIP", data=archive.read(member))
                            )
        except BadZipFile as exc:
            raise ValueError(f"{filename} is not a valid ZIP archive or contains a corrupt member.") from exc
        for role in candidates:
            candidates[role].sort(key=lambda candidate: (candidate.filename.casefold(), candidate.origin))
        return candidates

    for filename, data in uploaded_files:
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

    if not isinstance(document, dict):
        return ManifestValidationResult("invalid", "Envelope export manifest must be a JSON object.")
    version = document.get("schema_version")
    if type(version) is not int or version not in {1, 2, 3}:
        return ManifestValidationResult(
            "invalid", "Envelope export manifest schema version is unsupported; no bundle is certified."
        )
    expected_keys = {"schema_version", "files", "ranked_times"} if version == 3 else {"schema_version", "files"}
    if document.keys() != expected_keys:
        return ManifestValidationResult(
            "invalid", "Results manifest has unexpected fields or is missing required ranked_times."
        )
    try:
        ranked_times = RankedTimes.read(document["ranked_times"]) if version == 3 else None
    except ValueError as exc:
        return ManifestValidationResult("invalid", f"Results manifest has invalid ranked_times: {exc}.")
    files = document.get("files")
    supported_roles = set(EXPORT_MANIFEST_NAMES)
    if version >= 2:
        supported_roles.add("sustained_sdpf")
    required_roles = set(EXPORT_MANIFEST_NAMES) if version == 3 else {"lg", "ll"}
    if not isinstance(files, dict) or not required_roles.issubset(files) or not set(files).issubset(supported_roles):
        return ManifestValidationResult(
            "invalid", "Envelope export manifest must map LG and LL, with optional run_peaks; no bundle is certified."
        )

    sustained = selected.get("sustained_sdpf")
    sustained_verified = False
    sustained_message = ""
    if version == 2 or sustained is not None or "sustained_sdpf" in files:
        entry = files.get("sustained_sdpf")
        if (version < 2 or not isinstance(entry, dict) or set(entry) != {"name", "sha256"}
                or entry.get("name") != SUSTAINED_FILENAME
                or not isinstance(entry.get("sha256"), str) or not _SHA256_PATTERN.fullmatch(entry["sha256"])):
            sustained_message = "Sustained SDPF is not certified by a valid version 2 or 3 manifest entry."
        elif sustained is None:
            sustained_message = "The manifest lists SustainedSDPF.csv.gz, but it was not supplied."
        else:
            try:
                sustained_verified = _candidate_sha256(sustained) == entry["sha256"]
            except OSError:
                sustained_verified = False
            if not sustained_verified:
                sustained_message = "SustainedSDPF.csv.gz does not match the export manifest digest."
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
    if ranked_times is not None and peaks_digest != entries["run_peaks"]["sha256"]:
        return ManifestValidationResult("invalid", "Version 3 run peaks do not match the manifest digest.")
    if peaks_digest == entries["run_peaks"]["sha256"]:
        return ManifestValidationResult(
            "verified",
            "The selected LG/LL and run-peaks bytes match the export manifest.",
            run_peaks_verified=True,
            sustained_sdpf_verified=sustained_verified,
            sustained_sdpf_message=sustained_message,
            ranked_times=ranked_times,
        )
    return ManifestValidationResult(
        "partial",
        "LG/LL bytes match the manifest; the selected run-peaks gzip does not match its digest and needs ranked-point matching.",
        may_compare_run_peaks=True,
    )


def _read_csv(candidate: SourceCandidate, **options) -> pd.DataFrame:
    compression = "gzip" if candidate.filename.casefold().endswith(".gz") else "infer"
    if candidate.path is not None:
        return pd.read_csv(candidate.path, compression=compression, **options)
    if candidate.max_uncompressed_bytes is not None:
        source = BytesIO(candidate.data or b"")
        try:
            with gzip.GzipFile(fileobj=source, mode="rb") as compressed:
                bounded = _BoundedReader(
                    compressed,
                    candidate.max_uncompressed_bytes,
                    candidate.filename,
                )
                try:
                    return pd.read_csv(bounded, compression=None, **options)
                finally:
                    bounded.close()
        except (OSError, EOFError, gzip.BadGzipFile) as exc:
            raise ValueError(f"Could not decompress {candidate.filename}: {exc}") from exc
    return pd.read_csv(BytesIO(candidate.data or b""), compression=compression, **options)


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

    strict_results = [
        candidate
        for role in RESULTS_ZIP_ROLES
        if (candidate := selected.get(role)) is not None and candidate.requires_exact_manifest
    ]
    if strict_results:
        strict_origin = strict_results[0].origin
        complete_locked_set = all(
            selected.get(role) is not None
            and selected[role].requires_exact_manifest
            and selected[role].origin == strict_origin
            for role in RESULTS_ZIP_ROLES
        )
        if (
            not complete_locked_set
            or manifest_candidate_count != 1
            or manifest_result.status != "verified"
            or not manifest_result.run_peaks_verified
        ):
            message = (
                "The Results ZIP was not accepted because its four result members and exact export manifest "
                "are not all selected and verified. Re-upload the original ZIP; run-level heatmaps and "
                f"representative results from this bundle are blocked. {manifest_result.message}"
            )
            data.export_provenance_status = "invalid"
            data.export_provenance_message = message
            data.run_peaks_rejected_by_manifest = True
            data.issues.append(
                make_issue("Error", "Results ZIP", "results_zip_not_verified", message, blocking=True)
            )
            return data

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
            if manifest_result.ranked_times is not None:
                ranks = manifest_result.ranked_times
                ranks.verify_peak_rows(frame)
                for source, prefix in ((data.lg, "LG"), (data.ll, "LL")):
                    if source is None or "Time (s)" not in source:
                        raise ValueError(f"{prefix} envelope has no ranked axis")
                    for mode, rank in (("SFO", ranks.sfo_actual_s), ("TOV", ranks.tov_actual_s)):
                        column = f"{prefix}_{mode}_kV_peak"
                        if column in frame and frame[column].notna().any() and not np.isclose(
                            source["Time (s)"].to_numpy(dtype=float), rank,
                            rtol=0, atol=RANK_TIME_TOLERANCE_S,
                        ).any():
                            raise ValueError(f"{prefix} envelope has no sample at its declared {mode} rank ({rank:g} s)")
            elif set(RANK_TIME_COLUMNS).intersection(frame.columns):
                raise ValueError("Ranked-time peak files require their verified version 3 manifest. Upload the original Results ZIP.")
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
        if manifest_result.ranked_times is not None:
            data.ranked_times = manifest_result.ranked_times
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

    sustained_candidate = selected.get("sustained_sdpf")
    if manifest_result.sustained_sdpf_message:
        data.sustained_sdpf_message = manifest_result.sustained_sdpf_message
    elif sustained_candidate is not None:
        if not manifest_result.sustained_sdpf_verified or not data.run_peaks_accepted:
            data.sustained_sdpf_message = "Sustained SDPF needs verified LG/LL, run peaks and sustained results from the same version 2 or 3 export."
        else:
            try:
                if len(sustained_candidate.data or b"") > RESULTS_ZIP_MAX_MEMBER_BYTES["sustained_sdpf"]:
                    raise ValueError("compressed member exceeds its size limit")
                bounded = replace(sustained_candidate, max_uncompressed_bytes=RESULTS_ZIP_MAX_PEAKS_EXPANDED_BYTES)
                sustained_rows = validate_sustained_sdpf(
                    _read_csv(bounded, dtype=str, keep_default_na=False), data.run_peaks
                )
                if manifest_result.ranked_times is not None:
                    durations = sustained_rows["Minimum_duration_ms"].dropna().to_numpy(dtype=float)
                    requested_ms = 1000 * data.ranked_times.tov_requested_s
                    if not np.isclose(durations, requested_ms, rtol=0, atol=1e-9).all():
                        raise ValueError(f"minimum sustained duration does not match the requested TOV rank ({requested_ms:g} ms)")
                data.sustained_sdpf = sustained_rows
            except (ValueError, OSError, EOFError) as exc:
                data.sustained_sdpf_message = f"SustainedSDPF.csv.gz is unusable: {exc}"
    if data.sustained_sdpf_message:
        data.issues.append(make_issue("Warning", "Sustained SDPF", "sustained_unavailable", data.sustained_sdpf_message))

    sa_candidate = selected.get("sa")
    if sa_candidate is not None:
        data.sa = load_sa_workbook(sa_candidate.source() if sa_candidate.path is not None else sa_candidate.data or b"", sa_candidate.filename)
        data.issues.extend(data.sa.issues)
        data.issues.extend(validate_sa_compatibility(data.sa, data.mm_blocks))

    data.issues.extend(validate_cross_sources(data.lg, data.ll, data.mm_blocks, data.input_meta))
    if strict_results and (
        data.run_peaks is None
        or any(
            issue.get("Area") == "Run envelope peaks" and issue.get("Blocking")
            for issue in data.issues
        )
    ):
        peak_problem = next(
            (
                str(issue["Message"])
                for issue in data.issues
                if issue.get("Area") == "Run envelope peaks" and issue.get("Blocking")
            ),
            "The exact gzip member could not be loaded as a valid run-peaks table.",
        )
        message = (
            "The Results ZIP was rejected because its manifest-matched run-peaks member is malformed or invalid. "
            f"No representative-envelope fallback was used. {peak_problem}"
        )
        data.lg = None
        data.ll = None
        data.run_peaks = None
        data.run_peaks_accepted = False
        data.issues.append(
            make_issue("Error", "Results ZIP", "results_zip_peaks_invalid", message, blocking=True)
        )
        data.peak_match_result = PeakMatchResult(
            "unusable",
            message,
            warning_message=message,
        )
    return data
