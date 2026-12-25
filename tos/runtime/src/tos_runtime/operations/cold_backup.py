"""One scheduled, config-driven cold-backup run (evidence growth plan §2 A3,"""

from __future__ import annotations

import hashlib
import os
import shutil
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Annotated, Any, Literal, TypeVar

import yaml
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    ValidationError,
)

from tos_runtime._named_tbd import reject_named_tbd
from tos_runtime.custody.ports import CustodyError
from tos_runtime.evidence.store import EvidenceCorruption, KeyProvider
from tos_runtime.operations.backup_archive import (
    DEFAULT_XZ_PRESET,
    BackupArchiveRefused,
    archive_backup_set,
    archive_holds_manifest,
)
from tos_runtime.operations.backup_set import (
    BackupSetManifest,
    BackupSetRefused,
    DurableSetPaths,
    FileBackupEntry,
    backup_set,
    generation_number,
    manifest_path_for,
    next_generation,
)
from tos_runtime.operations.key_rotation import KeyContinuityRefused
from tos_runtime.operations.schema_ledger import SchemaVersionRefused
from tos_runtime.venue._policy_primitives import render_validation_error

__all__ = [
    "COLD_BACKUP_CONFIG_NAME",
    "ColdBackupConfig",
    "ColdBackupFailed",
    "ColdBackupRefused",
    "ColdBackupReport",
    "ColdBackupUnchanged",
    "FilesystemFreeSpace",
    "HostVolumeFloor",
    "cold_backup",
    "load_cold_backup_config",
]

_T = TypeVar("_T")

COLD_BACKUP_CONFIG_NAME = "evidence_cold_backup.yaml"

_REPORT_SUFFIX = ".cold-backup.report.json"

_PARTIAL_SUFFIX = ".partial"

_PATH_KEYS: tuple[str, ...] = ("backup_root", "archive_dir", "verify_root")

_FREE_BYTES_KEY = "minimum_free_bytes"

_XZ_PRESET_KEY = "xz_preset"

_KEEP_UNCOMPRESSED_KEY = "keep_uncompressed_generations"

_HOST_VOLUME_FLOOR_KEY = "host_volume_floor"


class ColdBackupRefused(RuntimeError):
    """Raised by :func:`load_cold_backup_config` and :func:`cold_backup` — the config is"""


class ColdBackupFailed(RuntimeError):
    """The environment broke part-way through a run — **not** a refusal."""

    def __init__(self, stage: str, cause: BaseException) -> None:
        """Wrap ``cause`` as the failure of ``stage`` (``"snapshot"``/``"archive"``/"""
        super().__init__(f"{stage} failed — {type(cause).__name__}: {cause}")
        self.stage = stage

    def __reduce__(
        self,
    ) -> tuple[
        Callable[..., ColdBackupFailed],
        tuple[type[ColdBackupFailed], str, str],
        dict[str, Any],
    ]:
        """Rebuild through :func:`_rebuild_cold_backup_failed` instead of ``cls(*args)``."""
        return (
            _rebuild_cold_backup_failed,
            (type(self), self.args[0], self.stage),
            self.__dict__,
        )


def _rebuild_cold_backup_failed(
    cls: type[ColdBackupFailed], message: str, stage: str
) -> ColdBackupFailed:
    """Reconstruct a :class:`ColdBackupFailed` — or a subclass — from its stored parts."""
    rebuilt = cls.__new__(cls)
    BaseException.__init__(rebuilt, message)
    rebuilt.stage = stage
    return rebuilt


class FilesystemFreeSpace(BaseModel):
    """Free space on one filesystem the run writes to, and which configured roots share it."""

    model_config = ConfigDict(frozen=True)

    roots: tuple[str, ...]
    measured_path: str
    free_bytes: int


def _refuse_relative_or_tilde(value: Path) -> Path:
    """Admit only a path taken verbatim — the loader expands neither ``~`` nor a relative root."""
    if value.parts and value.parts[0].startswith("~"):
        raise ValueError(
            f"starts with {value.parts[0]!r} and this loader performs no tilde expansion, "
            "so the path would be taken literally; write the real absolute path"
        )
    if not value.is_absolute():
        raise ValueError(
            "is not an absolute path, so which volume is measured would depend on the working "
            "directory of whoever happened to run the cron line"
        )
    return value


class HostVolumeFloor(BaseModel):
    """The optional ``host_volume_floor`` block — a floor on a volume this run CONTAINS its"""

    # SAFETY: extra='forbid' — a misspelled key inside this block would leave the floor
    # measuring nothing while the file looked filled in, which is the 2026-12-22 failure.
    model_config = ConfigDict(extra="forbid", frozen=True)

    path: Annotated[Path, AfterValidator(_refuse_relative_or_tilde)]
    # SAFETY: strict, so a quoted number is refused rather than coerced — the same answer
    # minimum_free_bytes gives, or two floors in one file would disagree about '50'.
    minimum_free_bytes: Annotated[int, Field(gt=0, strict=True)]


class ColdBackupConfig(BaseModel):
    """The loaded ``evidence_cold_backup.yaml`` (see that file's example for each key's"""

    model_config = ConfigDict(frozen=True)

    backup_root: Path
    archive_dir: Path
    verify_root: Path
    minimum_free_bytes: int
    xz_preset: int
    # SAFETY: PositiveInt, not int — 0 would make the prune include the newest generation,
    # whose uncompressed copies are the proof an unchanged night is granted on.
    keep_uncompressed_generations: PositiveInt | None = None
    host_volume_floor: HostVolumeFloor | None = None


class ColdBackupReport(BaseModel):
    """One cold-backup run's record — written as JSON into ``archive_dir`` and returned."""

    model_config = ConfigDict(frozen=True)

    generation: int
    manifest_path: str
    archive_path: str
    report_path: str
    source_bytes: int
    archive_bytes: int
    files_verified: tuple[str, ...]
    chain_verified: Literal[True] = True
    free_space_before: tuple[FilesystemFreeSpace, ...]
    free_space_after: tuple[FilesystemFreeSpace, ...]
    minimum_free_bytes: int
    free_bytes_below_minimum_after: bool
    pruned_generations: tuple[int, ...] = ()


class ColdBackupUnchanged(BaseModel):
    """The live durable set is provably byte-identical to ``generation``'s verified cold"""

    model_config = ConfigDict(frozen=True)

    generation: int
    report_path: str
    files_matched: tuple[str, ...]
    pruned_generations: tuple[int, ...] = ()


def _require_mapping(raw: object, path: Path) -> Mapping[str, object]:
    if not isinstance(raw, Mapping):
        raise ColdBackupRefused(
            f"load_cold_backup_config: {path} is not a YAML mapping "
            f"(got {type(raw).__name__}) — refused"
        )
    return raw


def _require_filled(raw: Mapping[str, object], key: str, path: Path) -> object:
    """``raw[key]``, refusing both a missing KEY and a ``null``/named-TBD VALUE."""
    if key not in raw:
        raise ColdBackupRefused(
            f"load_cold_backup_config: {path} is missing the required key {key!r} — refused "
            "(fail-closed; see tos/runtime/config/evidence_cold_backup.example.yaml)"
        )
    value = raw[key]
    if value is None:
        raise ColdBackupRefused(
            f"load_cold_backup_config: {key!r} in {path} is still null (named-TBD) — "
            "operator-fill it before scheduling a cold backup; this loader never invents a "
            "destination or a free-space floor"
        )
    reject_named_tbd(
        value,
        field=key,
        context=f"load_cold_backup_config: {path}",
        error_cls=ColdBackupRefused,
    )
    return value


def _require_absolute_path(raw: Mapping[str, object], key: str, path: Path) -> Path:
    value = _require_filled(raw, key, path)
    if not isinstance(value, str):
        raise ColdBackupRefused(
            f"load_cold_backup_config: {key!r} in {path} must be a string path "
            f"(got {type(value).__name__}) — refused"
        )
    candidate = Path(value)
    if candidate.parts and candidate.parts[0].startswith("~"):
        raise ColdBackupRefused(
            f"load_cold_backup_config: {key!r} in {path} starts with {candidate.parts[0]!r} — "
            "refused. This loader performs no tilde expansion, so the path would be taken "
            "literally; write the real absolute path"
        )
    if not candidate.is_absolute():
        raise ColdBackupRefused(
            f"load_cold_backup_config: {key!r} in {path} is {value!r}, which is not an "
            "absolute path — refused. A relative destination depends on the working directory "
            "of whoever happened to run the cron line"
        )
    return candidate


def _require_free_bytes(raw: Mapping[str, object], path: Path) -> int:
    value = _require_filled(raw, _FREE_BYTES_KEY, path)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ColdBackupRefused(
            f"load_cold_backup_config: {_FREE_BYTES_KEY!r} in {path} must be an integer "
            f"number of bytes (got {type(value).__name__}) — refused"
        )
    if value <= 0:
        raise ColdBackupRefused(
            f"load_cold_backup_config: {_FREE_BYTES_KEY!r} in {path} is {value} — refused. "
            "Zero and negative are not floors: `free < 0` is never true, so the preflight "
            "would never refuse and the alarm would be off while the file looked filled in. "
            "That is the same silent-disable this loader refuses a null for"
        )
    return value


def _resolve_xz_preset(raw: Mapping[str, object], path: Path) -> int:
    """The optional ``xz_preset`` (absent ⇒ :data:`DEFAULT_XZ_PRESET`; see"""
    if _XZ_PRESET_KEY not in raw:
        return DEFAULT_XZ_PRESET
    value = _require_filled(raw, _XZ_PRESET_KEY, path)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ColdBackupRefused(
            f"load_cold_backup_config: {_XZ_PRESET_KEY!r} in {path} must be an integer 0-9 "
            f"(got {type(value).__name__}) — refused"
        )
    if value not in range(10):
        raise ColdBackupRefused(
            f"load_cold_backup_config: {_XZ_PRESET_KEY!r} in {path} is {value}, outside the "
            "0-9 range stdlib lzma accepts — refused"
        )
    return value


def _resolve_keep_uncompressed(raw: Mapping[str, object], path: Path) -> int | None:
    """The optional ``keep_uncompressed_generations`` — absent is ``None``: delete nothing."""
    if _KEEP_UNCOMPRESSED_KEY not in raw:
        return None
    value = _require_filled(raw, _KEEP_UNCOMPRESSED_KEY, path)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ColdBackupRefused(
            f"load_cold_backup_config: {_KEEP_UNCOMPRESSED_KEY!r} in {path} must be an integer "
            f"count of generations to keep (got {type(value).__name__}) — refused"
        )
    if value < 1:
        raise ColdBackupRefused(
            f"load_cold_backup_config: {_KEEP_UNCOMPRESSED_KEY!r} in {path} is {value} — "
            "refused. Keeping fewer than one uncompressed generation includes the NEWEST one, "
            "whose copies are what proves a live set unchanged; without it every night takes a "
            "full generation again, which is the growth this key exists to stop. Omit the key "
            "to delete nothing"
        )
    return value


def _resolve_host_volume_floor(
    raw: Mapping[str, object], path: Path
) -> HostVolumeFloor | None:
    """The optional ``host_volume_floor`` block — absent is ``None``: measure no other volume."""
    if _HOST_VOLUME_FLOOR_KEY not in raw:
        return None
    try:
        return HostVolumeFloor.model_validate(raw[_HOST_VOLUME_FLOOR_KEY])
    except ValidationError as exc:
        raise ColdBackupRefused(
            render_validation_error(exc, path, f"{_HOST_VOLUME_FLOOR_KEY!r}")
        ) from exc


def load_cold_backup_config(path: Path) -> ColdBackupConfig:
    """Load ``evidence_cold_backup.yaml`` fail-closed."""
    if not path.is_file():
        raise ColdBackupRefused(
            f"load_cold_backup_config: {path} does not exist — refused. A cold backup's "
            "destinations are configuration, never flags this module defaults for you "
            "(see tos/runtime/config/evidence_cold_backup.example.yaml)"
        )
    try:
        raw_document = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as exc:
        raise ColdBackupRefused(
            f"load_cold_backup_config: {path} could not be read as YAML ({exc!r}) — refused"
        ) from exc
    raw = _require_mapping(raw_document, path)
    paths = {key: _require_absolute_path(raw, key, path) for key in _PATH_KEYS}
    return ColdBackupConfig(
        backup_root=paths["backup_root"],
        archive_dir=paths["archive_dir"],
        verify_root=paths["verify_root"],
        minimum_free_bytes=_require_free_bytes(raw, path),
        xz_preset=_resolve_xz_preset(raw, path),
        keep_uncompressed_generations=_resolve_keep_uncompressed(raw, path),
        host_volume_floor=_resolve_host_volume_floor(raw, path),
    )


def _enclosing_worktree(path: Path) -> Path | None:
    """The nearest ancestor of ``path`` (itself included) holding a ``.git`` entry, or ``None``."""
    resolved = path.resolve()
    for candidate in (resolved, *resolved.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def _refuse_unsafe_destination(path: Path, *, label: str, data_dir: Path) -> None:
    """Refuse a destination that is not somewhere a cold copy may live."""
    resolved = path.resolve()
    live = data_dir.resolve()
    if resolved.is_relative_to(live):
        raise ColdBackupRefused(
            f"cold_backup: {label} {resolved} is inside the live data directory {live} — "
            "refused. A cold copy that lives in the directory it copies is not a cold copy"
        )
    if live.is_relative_to(resolved):
        raise ColdBackupRefused(
            f"cold_backup: {label} {resolved} CONTAINS the live data directory {live} — "
            "refused. Cold storage grows without bound (archives are never pruned, and the "
            "uncompressed generations only as far as keep_uncompressed_generations allows), "
            "and filling it would take the live runtime's own filesystem subtree with it"
        )
    worktree = _enclosing_worktree(resolved)
    if worktree is not None:
        raise ColdBackupRefused(
            f"cold_backup: {label} {resolved} is inside the git worktree {worktree} — "
            "refused. Evidence archives belong outside the repository; one missing "
            ".gitignore line would commit them"
        )
    if resolved.exists() and not resolved.is_dir():
        raise ColdBackupRefused(
            f"cold_backup: {label} {resolved} exists and is not a directory — refused before "
            "anything is written"
        )


def _refuse_overlapping_destinations(roots: Mapping[str, Path]) -> None:
    """Refuse two roots that are the same directory, or one inside another."""
    resolved = {label: root.resolve() for label, root in roots.items()}
    labels = list(resolved)
    for index, left in enumerate(labels):
        for right in labels[index + 1 :]:
            if resolved[left] == resolved[right]:
                raise ColdBackupRefused(
                    f"cold_backup: {left} and {right} are the same directory "
                    f"({resolved[left]}) — refused"
                )
            for inner, outer in ((left, right), (right, left)):
                if resolved[inner].is_relative_to(resolved[outer]):
                    raise ColdBackupRefused(
                        f"cold_backup: {inner} {resolved[inner]} is inside {outer} "
                        f"{resolved[outer]} — refused. The three trees are kept apart on "
                        "purpose (the cold copy wants a different medium from the warm one, "
                        "and the verify scratch belongs in neither)"
                    )


def _measurable_ancestor(path: Path) -> Path:
    """``path`` itself, or its nearest existing ancestor directory."""
    for candidate in (path, *path.parents):
        if candidate.is_dir():
            return candidate
    raise ColdBackupRefused(
        f"cold_backup: no existing directory found at or above {path} — refused before "
        "anything is written"
    )


def _free_space(roots: Mapping[str, Path]) -> tuple[FilesystemFreeSpace, ...]:
    """Free space on each DISTINCT filesystem ``roots`` lands on, labelled by the config keys"""
    by_device: dict[int, tuple[list[str], Path, int]] = {}
    for label, root in roots.items():
        measured = _measurable_ancestor(root)
        device = measured.stat().st_dev
        existing = by_device.get(device)
        if existing is None:
            by_device[device] = (
                [label],
                measured,
                shutil.disk_usage(measured).free,
            )
            continue
        existing[0].append(label)
    return tuple(
        FilesystemFreeSpace(
            roots=tuple(labels), measured_path=str(measured), free_bytes=free
        )
        for labels, measured, free in by_device.values()
    )


def _below_floor(
    free_space: tuple[FilesystemFreeSpace, ...], minimum_free_bytes: int
) -> tuple[FilesystemFreeSpace, ...]:
    """The measured filesystems below ``minimum_free_bytes`` (empty when all pass)."""
    return tuple(entry for entry in free_space if entry.free_bytes < minimum_free_bytes)


_ARCHIVE_SUFFIX = ".set.tar.xz"


def _cold_artifacts(
    config: ColdBackupConfig, generation: int
) -> tuple[tuple[str, Path], ...]:
    """``(label, path)`` for every generation-scoped artifact outside ``backup_root``."""
    return (
        ("archive", config.archive_dir / f"gen{generation}{_ARCHIVE_SUFFIX}"),
        ("report", config.archive_dir / f"gen{generation}{_REPORT_SUFFIX}"),
        ("verify scratch", config.verify_root / f"gen{generation}.verify"),
    )


def _highest_cold_generation(config: ColdBackupConfig) -> int | None:
    """The highest generation COLD STORAGE already holds, or ``None``."""
    generations: list[int] = []
    for directory, suffixes, want_dir in (
        (config.archive_dir, (_ARCHIVE_SUFFIX, _REPORT_SUFFIX), False),
        (config.verify_root, (".verify",), True),
    ):
        if not directory.is_dir():
            continue
        for child in directory.iterdir():
            if child.is_dir() is not want_dir:
                continue
            for suffix in suffixes:
                found = generation_number(child.name, suffix)
                if found is not None:
                    generations.append(found)
                    break
    return max(generations) if generations else None


def _refuse_existing_artifacts(config: ColdBackupConfig, generation: int) -> None:
    """Refuse before the snapshot if anything for ``generation`` is already on disk."""
    for label, path in _cold_artifacts(config, generation):
        if path.exists():
            raise ColdBackupRefused(
                f"cold_backup: the {label} for generation {generation} already exists at "
                f"{path} — refused before anything is written. Nothing here overwrites a "
                "cold copy or its report; move it aside, or let the next run take a higher "
                "generation"
            )


# SAFETY: exactly the three header fields Connection.backup rewrites (file-change-counter,
# schema-cookie, version-valid-for); widening this would hide a real content change.
_BACKUP_REWRITTEN_HEADER_RANGES: tuple[tuple[int, int], ...] = (
    (24, 28),
    (40, 44),
    (92, 96),
)

_SQLITE_HEADER_BYTES = 100

_DIGEST_CHUNK_BYTES = 1 << 20

_WAL_SIDECAR_SUFFIX = "-wal"


def _source_matches_copy(source: Path, entry: FileBackupEntry) -> bool:
    """``True`` when ``source`` differs from its recorded backup copy only in the header"""
    # SAFETY: resolved like _backup_one_file's own open, or a symlinked store's -wal is
    # looked for beside the link while the backup reads the real file's committed rows.
    source = source.resolve()
    wal = source.with_name(source.name + _WAL_SIDECAR_SUFFIX)
    # SAFETY: committed rows can sit in a non-empty -wal while the main file is unchanged.
    if wal.is_file() and wal.stat().st_size > 0:
        return False
    copy_path = Path(entry.path)
    if copy_path.stat().st_size != source.stat().st_size:
        return False
    with copy_path.open("rb") as copy_handle:
        copy_header = copy_handle.read(_SQLITE_HEADER_BYTES)
    digest = hashlib.sha256()
    with source.open("rb") as source_handle:
        header = bytearray(source_handle.read(_SQLITE_HEADER_BYTES))
        if len(header) < _SQLITE_HEADER_BYTES:
            return False
        for start, end in _BACKUP_REWRITTEN_HEADER_RANGES:
            header[start:end] = copy_header[start:end]
        digest.update(header)
        while chunk := source_handle.read(_DIGEST_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest() == entry.file_digest


def _matched_stores(
    data_dir: Path, manifest: BackupSetManifest
) -> tuple[str, ...] | None:
    """Every store name whose live file still matches ``manifest``, or ``None`` as soon as one"""
    paths = DurableSetPaths.from_data_dir(data_dir)
    matched: list[str] = []
    for name in DurableSetPaths.model_fields:
        source: Path = getattr(paths, name)
        entry = manifest.files.get(name)
        if entry is None and not source.is_file():
            continue
        if entry is None or not source.is_file():
            return None
        if not _source_matches_copy(source, entry):
            return None
        matched.append(name)
    return tuple(matched)


def _unchanged_since_last_generation(
    data_dir: Path, config: ColdBackupConfig
) -> ColdBackupUnchanged | None:
    """The newest generation the live set is provably identical to, or ``None`` when tonight"""
    try:
        generation = max(
            next_generation(config.backup_root) - 1,
            _highest_cold_generation(config) or 0,
        )
        if generation < 1:
            return None
        artifacts = _cold_artifacts(config, generation)
        archive_path, report_path = artifacts[0][1], artifacts[1][1]
        if not archive_path.is_file():
            return None
        report = ColdBackupReport.model_validate_json(report_path.read_text())
        if archive_path.stat().st_size != report.archive_bytes:
            return None
        manifest_path = manifest_path_for(config.backup_root, generation)
        manifest = BackupSetManifest.model_validate_json(manifest_path.read_text())
        matched = _matched_stores(data_dir, manifest)
    except (OSError, ValueError):
        # SAFETY: a read error read as a match would silently skip tonight's backup entirely.
        return None
    if matched is None:
        return None
    # SAFETY: last because it decompresses — and required, or the skip line says a cold archive
    # of the live state exists while that archive holds another manifest (#1455 F2).
    if not archive_holds_manifest(archive_path, manifest_path):
        return None
    return ColdBackupUnchanged(
        generation=generation,
        report_path=str(report_path),
        files_matched=matched,
    )


def _vouched_manifest(
    config: ColdBackupConfig, generation: int
) -> BackupSetManifest | None:
    """``generation``'s manifest, when a verified archive OF THAT MANIFEST stands in for it."""
    artifacts = _cold_artifacts(config, generation)
    archive_path, report_path = artifacts[0][1], artifacts[1][1]
    manifest_path = manifest_path_for(config.backup_root, generation)
    try:
        if not archive_path.is_file():
            return None
        report = ColdBackupReport.model_validate_json(report_path.read_text())
        if (
            report.generation != generation
            or report.archive_bytes != archive_path.stat().st_size
        ):
            return None
        manifest = BackupSetManifest.model_validate_json(manifest_path.read_text())
    except (OSError, ValueError):
        # SAFETY: a read error read as a vouch would delete a night whose archive is unproven.
        return None
    # SAFETY: the report and the archive agreeing on a size says nothing about WHICH manifest
    # the archive was built from, so without this a generation renumbered by hand is deleted
    # on another generation's evidence (#1453 M1).
    if not archive_holds_manifest(archive_path, manifest_path):
        return None
    return manifest


def _is_the_copy_the_manifest_records(
    directory: Path, manifest: BackupSetManifest
) -> bool:
    """``True`` when ``directory`` holds nothing beyond the files ``manifest`` records."""
    recorded = {
        Path(entry.path).name for entry in manifest.files.values() if entry is not None
    }
    # SAFETY: a SUBSET, not equality — a tree a previous run half-deleted must still be
    # finishable, while anything the archive does not carry keeps the whole tree (#1453 L1).
    return {child.name for child in directory.iterdir()} <= recorded


def _holds_a_symlink(directory: Path) -> bool:
    """``True`` when anything in ``directory``'s tree is a symlink — seen, never followed."""
    for entry in directory.iterdir():
        if entry.is_symlink():
            return True
        if entry.is_dir() and _holds_a_symlink(entry):
            return True
    return False


def _generation_trees_in_window(
    config: ColdBackupConfig, newest_prunable: int
) -> list[tuple[int, Path]]:
    """``(M, gen{M}/)`` for every name the prune window covers, in generation order."""
    trees: list[tuple[int, Path]] = []
    for child in config.backup_root.iterdir():
        generation = generation_number(child.name, "")
        if generation is None or generation > newest_prunable:
            continue
        # SAFETY: generation_number reads gen01 as 1 too, and only the canonical name is the
        # tree generation M's manifest and archive describe (#1453 L1).
        if child.name != f"gen{generation}":
            continue
        trees.append((generation, child))
    # SAFETY: sorted, so which trees a run reaches is the generation window, not readdir order.
    return sorted(trees)


def _vouched_for_deletion(
    config: ColdBackupConfig, generation: int, tree: Path
) -> bool:
    """``True`` when a verified archive stands in for ``tree`` — reading it may raise ``OSError``."""
    # SAFETY: a symlink anywhere in it means this tree is not the thing the archive stands
    # in for — kept, because it may be that night's only copy.
    if tree.is_symlink() or not tree.is_dir() or _holds_a_symlink(tree):
        return False
    manifest = _vouched_manifest(config, generation)
    return manifest is not None and _is_the_copy_the_manifest_records(tree, manifest)


def _prune_superseded_generations(
    config: ColdBackupConfig, reference_generation: int
) -> tuple[int, ...]:
    """Delete the uncompressed ``gen{M}/`` trees a verified archive already stands in for."""
    keep = config.keep_uncompressed_generations
    if keep is None or not config.backup_root.is_dir():
        return ()
    pruned: list[int] = []
    undeletable: list[str] = []
    for generation, tree in _generation_trees_in_window(
        config, reference_generation - keep
    ):
        try:
            if not _vouched_for_deletion(config, generation, tree):
                continue
            shutil.rmtree(tree)
        except OSError as exc:
            # SAFETY: a tree whose vouch could not be READ is never deleted, and every other
            # candidate is still tried — one tree whose permissions or mount broke used to stop
            # the whole night's prune (#1457 N1) and kept the rest growing (#1455 F3).
            undeletable.append(f"gen{generation} ({exc!r})")
            continue
        pruned.append(generation)
    if undeletable:
        deleted = (
            ", ".join(f"gen{generation}" for generation in pruned) if pruned else "none"
        )
        raise OSError(
            f"cold_backup: deleted {deleted} under {config.backup_root}, but could not delete "
            f"{', '.join(undeletable)} — the trees that were deleted stay deleted and the rest "
            "are retried on the next run; their archives, reports and manifests are untouched"
        )
    return tuple(pruned)


#: ``PRAGMA user_version`` is not this code's — before a single chain row is read. So it is a
_PASSTHROUGH_REFUSALS: tuple[type[BaseException], ...] = (
    ColdBackupRefused,
    BackupSetRefused,
    BackupArchiveRefused,
    EvidenceCorruption,
    KeyContinuityRefused,
    CustodyError,
    SchemaVersionRefused,
)


def _preflight_destinations(
    config: ColdBackupConfig, data_dir: Path
) -> dict[str, Path]:
    """Check every destination, and return the ``label -> root`` map the rest of the run uses."""
    roots = {
        "archive_dir": config.archive_dir,
        "backup_root": config.backup_root,
        "verify_root": config.verify_root,
    }
    for label, destination in roots.items():
        _refuse_unsafe_destination(destination, label=label, data_dir=data_dir)
    _refuse_overlapping_destinations(roots)
    return roots


def _volume_reading(path: Path) -> tuple[int, int]:
    """``(free bytes, device id)`` of the filesystem holding ``path`` — same call as :func:`_free_space`."""
    return shutil.disk_usage(path).free, path.stat().st_dev


def _refuse_host_volume_below_floor(
    roots: Mapping[str, Path], floor: HostVolumeFloor | None
) -> None:
    """Refuse before any write when the declared containing volume is unmeasurable, is the roots' own filesystem, or is below its floor."""
    if floor is None:
        return
    try:
        free_bytes, floor_device = _volume_reading(floor.path)
        root_devices = {
            label: _measurable_ancestor(root).stat().st_dev
            for label, root in roots.items()
        }
    except OSError as exc:
        # SAFETY: a declared floor that cannot be measured is refused, never read as room — a
        # path that is gone, unreadable or on an unreachable mount would otherwise leave this
        # alarm off while the file looked filled in.
        raise ColdBackupRefused(
            f"cold_backup: {_HOST_VOLUME_FLOOR_KEY} names {floor.path}, which could not be "
            f"measured ({exc!r}) — refused before anything is written. This file declares that "
            "volume, so one that cannot be read is a broken alarm, not free space"
        ) from exc
    shared = sorted(
        label for label, device in root_devices.items() if device == floor_device
    )
    if shared:
        # SAFETY: an unmounted mount point is an ordinary directory, so it measures the
        # filesystem UNDER it — the inner one minimum_free_bytes already watches, which is the
        # wrong device the 2026-12-22 floor measured (#1445).
        raise ColdBackupRefused(
            f"cold_backup: {_HOST_VOLUME_FLOOR_KEY} names {floor.path}, which is on the same "
            f"filesystem as {'+'.join(shared)} — refused before anything is written. That "
            f"filesystem is the one {_FREE_BYTES_KEY} already measures, so this floor would "
            "watch the wrong device; name the CONTAINING volume (on WSL2, where the "
            "ext4.vhdx sits), and check it is mounted"
        )
    if free_bytes < floor.minimum_free_bytes:
        raise ColdBackupRefused(
            f"cold_backup: the volume at {floor.path} has {free_bytes} bytes free, below the "
            f"configured {_HOST_VOLUME_FLOOR_KEY} of {floor.minimum_free_bytes} — refused "
            "before anything is written. This run's writes land inside that volume even though "
            f"it holds none of the three roots {_FREE_BYTES_KEY} measures; free space on it, or "
            "move existing archives to another medium"
        )


def _preflight_free_space(
    roots: Mapping[str, Path], config: ColdBackupConfig
) -> tuple[FilesystemFreeSpace, ...]:
    """Measure every filesystem the run writes to and refuse if any is below the floor."""
    _refuse_host_volume_below_floor(roots, config.host_volume_floor)
    free_before = _free_space(roots)
    below = _below_floor(free_before, config.minimum_free_bytes)
    if below:
        detail = "; ".join(
            f"{'+'.join(entry.roots)} at {entry.measured_path} has {entry.free_bytes} bytes "
            "free"
            for entry in below
        )
        reclaim = (
            "This run would have pruned superseded uncompressed generations AFTER this check, "
            "so nothing was reclaimed either"
            if config.keep_uncompressed_generations is not None
            else "This run deletes nothing: keep_uncompressed_generations is not set"
        )
        raise ColdBackupRefused(
            f"cold_backup: {detail} — below the configured floor of "
            f"{config.minimum_free_bytes}; refused before anything is written. {reclaim}. An "
            "archive, its report and its manifest are never deleted (pruning those is Track B, "
            "ADR-002-016 §17): add storage, or move existing archives to another medium"
        )
    return free_before


def _stage(stage: str, action: Callable[[], _T]) -> _T:
    """Run ``action``, letting :data:`_PASSTHROUGH_REFUSALS` through and wrapping anything"""
    try:
        return action()
    except _PASSTHROUGH_REFUSALS:
        raise
    except (
        Exception
    ) as exc:  # noqa: BLE001 - see ColdBackupFailed: no common base exists
        raise ColdBackupFailed(stage, exc) from exc


def _write_report(report_path: Path, report: ColdBackupReport) -> None:
    """Put ``report`` at ``report_path`` without ever truncating what is already there."""
    partial_path = report_path.with_name(report_path.name + _PARTIAL_SUFFIX)
    # SAFETY: the suffix keeps generation_number from reading this name as either cold artifact,
    # so a leftover partial neither raises the next run's generation nor collides with it.
    partial_path.unlink(missing_ok=True)
    try:
        partial_path.write_text(report.model_dump_json(indent=2))
        os.replace(partial_path, report_path)
    except BaseException:
        partial_path.unlink(missing_ok=True)
        raise


def cold_backup(
    data_dir: Path, config: ColdBackupConfig, *, key_provider: KeyProvider
) -> ColdBackupReport | ColdBackupUnchanged:
    """Take the next generation's durable-set snapshot, archive it, verify it, record it."""
    roots = _preflight_destinations(config, data_dir)
    free_before = _preflight_free_space(roots, config)

    _stage("custody", key_provider.current)

    unchanged = _unchanged_since_last_generation(data_dir, config)
    if unchanged is not None:
        # SAFETY: a leaf that stopped changing never takes another generation, so pruning it
        # here is the only chance to reclaim its superseded copies — and to retry a failed one.
        pruned = _stage(
            "prune",
            lambda: _prune_superseded_generations(config, unchanged.generation),
        )
        return unchanged.model_copy(update={"pruned_generations": pruned})

    generation = max(
        _stage("snapshot", lambda: next_generation(config.backup_root)),
        (_highest_cold_generation(config) or 0) + 1,
    )
    _refuse_existing_artifacts(config, generation)
    paths = DurableSetPaths.from_data_dir(data_dir)
    _stage("snapshot", lambda: backup_set(paths, config.backup_root, generation))
    manifest_path = manifest_path_for(config.backup_root, generation)
    verification = _stage(
        "archive",
        lambda: archive_backup_set(
            manifest_path,
            config.archive_dir,
            _cold_artifacts(config, generation)[2][1],
            key_provider=key_provider,
            preset=config.xz_preset,
        ),
    )

    free_after = _free_space(roots)
    report_path = _cold_artifacts(config, generation)[1][1]
    report = ColdBackupReport(
        generation=generation,
        manifest_path=str(manifest_path),
        archive_path=verification.archive_path,
        report_path=str(report_path),
        source_bytes=verification.source_bytes,
        archive_bytes=verification.archive_bytes,
        files_verified=verification.files_verified,
        free_space_before=free_before,
        free_space_after=free_after,
        minimum_free_bytes=config.minimum_free_bytes,
        free_bytes_below_minimum_after=bool(
            _below_floor(free_after, config.minimum_free_bytes)
        ),
    )
    # SAFETY: the report goes down BEFORE the prune, so a prune that fails leaves this verified
    # generation vouched for — otherwise every following night re-copies the whole set while
    # the prune keeps failing, which is the growth this feature exists to stop (#1453 M2).
    _stage("report", lambda: _write_report(report_path, report))

    pruned = _stage("prune", lambda: _prune_superseded_generations(config, generation))
    if not pruned:
        return report
    reclaimed = _free_space(roots)
    report = report.model_copy(
        update={
            "pruned_generations": pruned,
            "free_space_after": reclaimed,
            "free_bytes_below_minimum_after": bool(
                _below_floor(reclaimed, config.minimum_free_bytes)
            ),
        }
    )
    # SAFETY: the rewrite goes through the same replace, so an ENOSPC here leaves the report
    # written above readable — a truncated one would unvouch a generation nothing re-takes.
    _stage("report", lambda: _write_report(report_path, report))
    return report
