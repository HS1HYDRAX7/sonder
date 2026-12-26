# SPDX-FileCopyrightText: 2026 MonoCross Studios
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The ``.snd`` Sonder project container.

A ``.snd`` file is a ZIP archive with a fixed, checksummed layout:

``mimetype``
    Stored (uncompressed) first entry, ``application/vnd.sonder.snd``.
``manifest.json``
    Format identifier, reader/writer versions, counts, timestamps and checksums
    for every other payload entry.
``project.json``
    Structured scene description: geometry, topology, materials, textures,
    animation, physics, render settings and Sonder metadata.  Textures are
    referenced by blob key and stored in ``blobs/``.
``blobs/<key>``
    Packed texture/image bytes.
``compat.blend`` (optional)
    A full-fidelity Blender scene used by Sonder to restore editor state that
    the JSON schema does not model.  Readers that do not have Blender can still
    consume ``project.json`` and ``blobs/``.

This module is deliberately free of ``bpy`` imports: it is the pure codec used
by Blender's import/export layer, by the CLI tools and by the host tests.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping

SND_MIMETYPE = "application/vnd.sonder.snd"
SND_FORMAT = "sonder-project"
SND_FORMAT_VERSION = 1
SND_MIN_READER_VERSION = 1
SND_EXTENSION = ".snd"
SND_APP_VERSION = "1.0.0"
SND_ENGINE_VERSION = "5.3.1"
SND_GENERATOR = "Sonder 1.0.0"

_MIMETYPE_ENTRY = "mimetype"
_MANIFEST_ENTRY = "manifest.json"
_PROJECT_ENTRY = "project.json"
_COMPAT_ENTRY = "compat.blend"
_BLOB_PREFIX = "blobs/"

# Defensive limits so a malformed archive cannot make a phone allocate forever.
_MAX_MANIFEST_BYTES = 4 * 1024 * 1024
_MAX_PROJECT_BYTES = 256 * 1024 * 1024
_MAX_COMPAT_BYTES = 2 * 1024 * 1024 * 1024
_MAX_TOTAL_UNCOMPRESSED = 4 * 1024 * 1024 * 1024


class SndError(Exception):
    """Base class for ``.snd`` errors."""


class SndCorruptError(SndError):
    """The archive is missing data, has bad checksums or malformed JSON."""


class SndVersionError(SndError):
    """The archive requires a newer Sonder format than this reader supports."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def canonical_json_bytes(value: Any) -> bytes:
    """Stable JSON encoding used for hashing and writing project.json."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(
        "utf-8"
    )


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sanitize_blob_key(key: str) -> str:
    if not isinstance(key, str) or not key:
        raise SndCorruptError("blob key must be a non-empty string")
    normalized = key.replace("\\", "/")
    if normalized.startswith("/") or normalized.startswith("../") or "/../" in normalized or normalized in ("..", "."):
        raise SndCorruptError(f"unsafe blob key: {key!r}")
    parts = normalized.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise SndCorruptError(f"unsafe blob key: {key!r}")
    if ":" in parts[0]:
        raise SndCorruptError(f"unsafe blob key: {key!r}")
    return normalized


def _safe_member_name(name: str) -> bool:
    if not name or name.startswith("/") or name.startswith("\\"):
        return False
    norm = name.replace("\\", "/")
    if norm.startswith("../") or "/../" in norm or norm == "..":
        return False
    return True


def _counts(project: Mapping[str, Any]) -> dict[str, int]:
    scene = project.get("scene") if isinstance(project.get("scene"), Mapping) else {}
    physics = project.get("physics") if isinstance(project.get("physics"), Mapping) else {}
    counts = {
        "objects": 0,
        "meshes": 0,
        "materials": 0,
        "images": 0,
        "actions": 0,
        "scenes": 0,
        "physics_bodies": 0,
        "physics_constraints": 0,
    }
    counts["objects"] = len(scene.get("objects", []) or [])
    counts["meshes"] = len(scene.get("meshes", []) or [])
    counts["materials"] = len(scene.get("materials", []) or [])
    counts["images"] = len(scene.get("images", []) or [])
    counts["actions"] = len(scene.get("actions", []) or [])
    counts["scenes"] = len(project.get("scenes", []) or []) or 1
    counts["physics_bodies"] = len(physics.get("bodies", []) or [])
    counts["physics_constraints"] = len(physics.get("constraints", []) or [])
    return counts


@dataclass
class SndDocument:
    """In-memory representation of one ``.snd`` project."""

    project: dict[str, Any] = field(default_factory=dict)
    blobs: dict[str, bytes] = field(default_factory=dict)
    compat_blend: bytes | None = None
    manifest: dict[str, Any] = field(default_factory=dict)

    def build_manifest(self, project_name: str | None = None, created_utc: str | None = None) -> dict[str, Any]:
        previous = self.manifest if isinstance(self.manifest, dict) else {}
        name = project_name or previous.get("project_name") or self.project.get("name") or "Untitled"
        created = created_utc or previous.get("created_utc") or _utc_now()
        blob_meta = {}
        for key in sorted(self.blobs):
            normalized = _sanitize_blob_key(key)
            data = self.blobs[key]
            if not isinstance(data, (bytes, bytearray)):
                raise SndError(f"blob {key!r} is not bytes")
            blob_meta[normalized] = {"sha256": sha256_hex(bytes(data)), "size": len(data)}
        compat_meta = None
        if self.compat_blend is not None:
            compat_meta = {"sha256": sha256_hex(self.compat_blend), "size": len(self.compat_blend)}
        project_bytes = canonical_json_bytes(self.project)
        manifest = {
            "format": SND_FORMAT,
            "format_version": SND_FORMAT_VERSION,
            "min_reader_version": SND_MIN_READER_VERSION,
            "app_version": SND_APP_VERSION,
            "engine_version": SND_ENGINE_VERSION,
            "generator": SND_GENERATOR,
            "project_name": str(name),
            "created_utc": str(created),
            "modified_utc": _utc_now(),
            "counts": _counts(self.project),
            "payload_sha256": sha256_hex(project_bytes),
            "blobs": blob_meta,
            "compat_blend": compat_meta,
        }
        self.manifest = manifest
        return manifest

    def to_bytes(self, compress_level: int = 6) -> bytes:
        manifest = self.build_manifest()
        if manifest.get("compat_blend") is None:
            self.manifest = manifest
        # Rebuild so the manifest hashed by the archive is exactly what is written.
        manifest = self.build_manifest(
            project_name=manifest.get("project_name"), created_utc=manifest.get("created_utc")
        )
        project_bytes = canonical_json_bytes(self.project)
        manifest_bytes = canonical_json_bytes(manifest)
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=compress_level, allowZip64=True) as zf:
            # Stored first so file(1) and content sniffers recognise Sonder projects.
            info = zipfile.ZipInfo(_MIMETYPE_ENTRY, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = 0o644 << 16
            zf.writestr(info, SND_MIMETYPE.encode("ascii"))
            zf.writestr(_MANIFEST_ENTRY, manifest_bytes)
            zf.writestr(_PROJECT_ENTRY, project_bytes)
            for key in sorted(self.blobs):
                normalized = _sanitize_blob_key(key)
                zf.writestr(_BLOB_PREFIX + normalized, bytes(self.blobs[key]))
            if self.compat_blend is not None:
                zf.writestr(_COMPAT_ENTRY, self.compat_blend)
        return bio.getvalue()

    def write(self, path: str | os.PathLike[str]) -> str:
        """Atomically write the document; returns the final path."""
        path = os.fspath(path)
        if not path.lower().endswith(SND_EXTENSION):
            path += SND_EXTENSION
        data = self.to_bytes()
        directory = os.path.dirname(os.path.abspath(path)) or "."
        os.makedirs(directory, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".sonder-save-", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return path

    @classmethod
    def from_bytes(cls, data: bytes) -> "SndDocument":
        return cls._from_file(io.BytesIO(data))

    @classmethod
    def read(cls, path: str | os.PathLike[str]) -> "SndDocument":
        with open(path, "rb") as fh:
            return cls._from_file(fh)

    @classmethod
    def _from_file(cls, fh) -> "SndDocument":
        try:
            zf = zipfile.ZipFile(fh, "r")
        except zipfile.BadZipFile as exc:
            raise SndCorruptError(f"not a Sonder archive (bad ZIP): {exc}") from exc
        with zf:
            infos = zf.infolist()
            names = [info.filename for info in infos]
            if len(names) != len(set(names)):
                raise SndCorruptError("archive contains duplicate entries")
            for info in infos:
                if not _safe_member_name(info.filename):
                    raise SndCorruptError(f"unsafe archive member: {info.filename!r}")
            total = sum(info.file_size for info in infos)
            if total > _MAX_TOTAL_UNCOMPRESSED:
                raise SndCorruptError("archive expands beyond the supported size limit")
            if not infos or infos[0].filename != _MIMETYPE_ENTRY:
                raise SndCorruptError("missing mimetype entry")
            if not names or _MIMETYPE_ENTRY not in names or _MANIFEST_ENTRY not in names or _PROJECT_ENTRY not in names:
                raise SndCorruptError("archive is missing required Sonder entries")
            try:
                mimetype = zf.read(_MIMETYPE_ENTRY).decode("ascii", "strict")
            except Exception as exc:
                raise SndCorruptError(f"invalid mimetype: {exc}") from exc
            if mimetype != SND_MIMETYPE:
                raise SndCorruptError(f"not a Sonder project (mimetype {mimetype!r})")

            manifest_info = zf.getinfo(_MANIFEST_ENTRY)
            if manifest_info.file_size > _MAX_MANIFEST_BYTES:
                raise SndCorruptError("manifest is too large")
            try:
                manifest = json.loads(zf.read(_MANIFEST_ENTRY).decode("utf-8"))
            except Exception as exc:
                raise SndCorruptError(f"manifest is not valid JSON: {exc}") from exc
            if not isinstance(manifest, dict):
                raise SndCorruptError("manifest must be a JSON object")
            if manifest.get("format") != SND_FORMAT:
                raise SndCorruptError(f"unknown project format {manifest.get('format')!r}")
            try:
                version = int(manifest.get("format_version", 0))
                min_reader = int(manifest.get("min_reader_version", 1))
            except (TypeError, ValueError) as exc:
                raise SndCorruptError(f"invalid format version: {exc}") from exc
            if version > SND_FORMAT_VERSION or min_reader > SND_FORMAT_VERSION:
                raise SndVersionError(
                    f"this project uses Sonder format {version} (reader {min_reader}); "
                    f"this build supports up to format {SND_FORMAT_VERSION}. Update Sonder to open it."
                )
            if version < SND_MIN_READER_VERSION:
                raise SndVersionError(f"unsupported legacy Sonder format {version}")

            project_info = zf.getinfo(_PROJECT_ENTRY)
            if project_info.file_size > _MAX_PROJECT_BYTES:
                raise SndCorruptError("project payload is too large")
            project_bytes = zf.read(_PROJECT_ENTRY)
            expected_payload = manifest.get("payload_sha256")
            if not isinstance(expected_payload, str) or sha256_hex(project_bytes) != expected_payload:
                raise SndCorruptError("project payload checksum mismatch")
            try:
                project = json.loads(project_bytes.decode("utf-8"))
            except Exception as exc:
                raise SndCorruptError(f"project payload is not valid JSON: {exc}") from exc
            if not isinstance(project, dict):
                raise SndCorruptError("project payload must be a JSON object")
            project_version = project.get("format_version", version)
            if project_version != version:
                # Tolerate a missing field, reject a contradiction.
                if "format_version" in project:
                    raise SndCorruptError("manifest and project format versions disagree")
            if version < SND_FORMAT_VERSION:
                project = migrate_project(project, version)

            blob_meta = manifest.get("blobs", {})
            if not isinstance(blob_meta, dict):
                raise SndCorruptError("manifest.blobs must be an object")
            blobs: dict[str, bytes] = {}
            for key, meta in blob_meta.items():
                safe_key = _sanitize_blob_key(key)
                if not isinstance(meta, dict):
                    raise SndCorruptError(f"invalid metadata for blob {key!r}")
                entry = _BLOB_PREFIX + safe_key
                if entry not in names:
                    raise SndCorruptError(f"missing blob {safe_key!r}")
                raw = zf.read(entry)
                if not isinstance(meta.get("size"), int) or len(raw) != meta["size"]:
                    raise SndCorruptError(f"size mismatch for blob {safe_key!r}")
                if sha256_hex(raw) != meta.get("sha256"):
                    raise SndCorruptError(f"checksum mismatch for blob {safe_key!r}")
                blobs[safe_key] = raw

            # Reject unreferenced blob entries rather than silently ignoring junk.
            listed = {_BLOB_PREFIX + _sanitize_blob_key(k) for k in blob_meta}
            for info in infos:
                if info.filename.startswith(_BLOB_PREFIX) and info.filename not in listed:
                    raise SndCorruptError(f"unlisted blob entry {info.filename!r}")

            compat_blend = None
            compat_meta = manifest.get("compat_blend")
            if compat_meta is not None:
                if not isinstance(compat_meta, dict):
                    raise SndCorruptError("invalid compat_blend metadata")
                if _COMPAT_ENTRY not in names:
                    raise SndCorruptError("manifest promises compat.blend but the entry is missing")
                if zf.getinfo(_COMPAT_ENTRY).file_size > _MAX_COMPAT_BYTES:
                    raise SndCorruptError("compat.blend is too large")
                compat_blend = zf.read(_COMPAT_ENTRY)
                if len(compat_blend) != compat_meta.get("size") or sha256_hex(compat_blend) != compat_meta.get("sha256"):
                    raise SndCorruptError("compat.blend checksum/size mismatch")
            elif _COMPAT_ENTRY in names:
                raise SndCorruptError("unlisted compat.blend entry")
        return cls(project=project, blobs=blobs, compat_blend=compat_blend, manifest=manifest)


def migrate_project(project: dict[str, Any], from_version: int) -> dict[str, Any]:
    """Upgrade an older project dictionary in place-compatible fashion.

    Format 1 is the first public schema; the hook exists so future readers can
    keep opening archives written by Sonder 1.0 without guessing.
    """
    project = dict(project)
    if from_version < 1:
        raise SndVersionError(f"no migration path from Sonder format {from_version}")
    if from_version == SND_FORMAT_VERSION:
        return project
    raise SndVersionError(f"no migration path from Sonder format {from_version}")


def read_manifest(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Read only the manifest (used by file browsers and diagnostics)."""
    try:
        with zipfile.ZipFile(path, "r") as zf:
            info = zf.getinfo(_MANIFEST_ENTRY)
            if info.file_size > _MAX_MANIFEST_BYTES:
                raise SndCorruptError("manifest is too large")
            return json.loads(zf.read(_MANIFEST_ENTRY).decode("utf-8"))
    except SndError:
        raise
    except Exception as exc:
        raise SndCorruptError(f"cannot read manifest: {exc}") from exc


def project_summary(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Human-friendly summary of a project file for diagnostics and tests."""
    manifest = read_manifest(path)
    return {
        "project_name": manifest.get("project_name"),
        "format_version": manifest.get("format_version"),
        "app_version": manifest.get("app_version"),
        "engine_version": manifest.get("engine_version"),
        "counts": manifest.get("counts", {}),
        "has_compat_blend": manifest.get("compat_blend") is not None,
        "blob_count": len(manifest.get("blobs", {}) or {}),
    }


def make_empty_project(name: str = "Untitled") -> dict[str, Any]:
    """Schema-complete empty project (useful for tests and 'New Sonder project')."""
    return {
        "format": SND_FORMAT,
        "format_version": SND_FORMAT_VERSION,
        "name": name,
        "metadata": {
            "app_version": SND_APP_VERSION,
            "engine_version": SND_ENGINE_VERSION,
            "generator": SND_GENERATOR,
            "created_utc": _utc_now(),
        },
        "scene": {
            "name": "Scene",
            "frame_start": 1,
            "frame_end": 250,
            "frame_current": 1,
            "fps": 24,
            "fps_base": 1.0,
            "unit_system": "METRIC",
            "objects": [],
            "meshes": [],
            "materials": [],
            "images": [],
            "actions": [],
            "collections": [],
            "render": {},
        },
        "scenes": [],
        "physics": {
            "world": {
                "gravity": [0.0, 0.0, -9.81],
                "ground_enabled": True,
                "ground_height": 0.0,
                "substeps": 4,
                "iterations": 8,
                "simulation_speed": 1.0,
                "bake_shape_keys": True,
                "bake_clear_animation": True,
            },
            "bodies": [],
            "constraints": [],
        },
        "sonder": {
            "app": "Sonder",
            "app_version": SND_APP_VERSION,
            "engine_version": SND_ENGINE_VERSION,
            "native_physics_api": 1,
        },
    }
