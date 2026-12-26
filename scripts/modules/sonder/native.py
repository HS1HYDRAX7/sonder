# SPDX-FileCopyrightText: 2026 MonoCross Studios
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""ctypes binding for ``libsonder_core.so``.

The C ABI is declared in ``source/blender/sonder/sonder_core.h``.  Layouts here
must match that header exactly; ``tests/test_native.py`` cross-checks struct
sizes and offsets against a compiled C probe.  Nothing in this module imports
``bpy`` so it can be exercised by the host test-suite as well as inside Blender.
"""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import (
    POINTER,
    c_double,
    c_int32,
    c_uint32,
    c_void_p,
    c_char_p,
)
from pathlib import Path

API_VERSION = 1
SHAPE_SPHERE = 0
SHAPE_BOX = 1
SHAPE_NAMES = {SHAPE_SPHERE: "SPHERE", SHAPE_BOX: "BOX"}
SHAPE_VALUES = {v: k for k, v in SHAPE_NAMES.items()}
CONSTRAINT_DISTANCE = 0

LIBRARY_NAME = "libsonder_core.so"


class SonderRigidDesc(ctypes.Structure):
    _fields_ = [
        ("shape", c_int32),
        ("half_extents", c_double * 3),
        ("position", c_double * 3),
        ("rotation", c_double * 4),
        ("linear_velocity", c_double * 3),
        ("angular_velocity", c_double * 3),
        ("mass", c_double),
        ("density", c_double),
        ("friction", c_double),
        ("restitution", c_double),
        ("linear_damping", c_double),
        ("angular_damping", c_double),
        ("is_static", c_int32),
        ("use_gravity", c_int32),
    ]


class SonderSoftDesc(ctypes.Structure):
    _fields_ = [
        ("rest_positions", POINTER(c_double)),
        ("vertex_count", c_int32),
        ("triangles", POINTER(c_int32)),
        ("triangle_count", c_int32),
        ("offset", c_double * 3),
        ("rotation", c_double * 4),
        ("linear_velocity", c_double * 3),
        ("mass", c_double),
        ("density", c_double),
        ("friction", c_double),
        ("elasticity", c_double),
        ("stiffness", c_double),
        ("damping", c_double),
        ("recovery", c_double),
        ("volume_preserve", c_double),
        ("use_gravity", c_int32),
    ]


class SonderConstraintDesc(ctypes.Structure):
    _fields_ = [
        ("type", c_int32),
        ("body_a", c_int32),
        ("body_b", c_int32),
        ("anchor_a", c_double * 3),
        ("anchor_b", c_double * 3),
        ("rest_length", c_double),
        ("stiffness", c_double),
        ("damping", c_double),
    ]


class NativeUnavailable(RuntimeError):
    """Raised when the Sonder native core cannot be loaded."""


def struct_layout() -> dict[str, tuple[int, dict[str, int]]]:
    """Return ``{struct_name: (size, {field: offset})}`` for ABI verification."""
    out = {}
    for cls in (SonderRigidDesc, SonderSoftDesc, SonderConstraintDesc):
        out[cls.__name__] = (ctypes.sizeof(cls), {name: getattr(cls, name).offset for name, _ in cls._fields_})
    return out


def _candidate_paths() -> list[str]:
    candidates: list[str] = []
    explicit = os.environ.get("SONDER_CORE_LIB")
    if explicit:
        candidates.append(explicit)
    lib_dir = os.environ.get("SONDER_NATIVE_LIB_DIR")
    if lib_dir:
        candidates.append(os.path.join(lib_dir, LIBRARY_NAME))
    # Next to libblender.so in the running process (Android app native lib dir
    # is not always on the dynamic linker's default search path for ctypes).
    try:
        with open("/proc/self/maps", "r", encoding="utf-8", errors="replace") as fh:
            seen = set()
            for line in fh:
                parts = line.strip().split(None, 5)
                if len(parts) < 6:
                    continue
                path = parts[5]
                if not path.startswith("/") or path in seen:
                    continue
                seen.add(path)
                base = os.path.basename(path)
                if base == "libblender.so" or base.startswith("libpython3"):
                    sibling = os.path.join(os.path.dirname(path), LIBRARY_NAME)
                    if sibling not in candidates:
                        candidates.append(sibling)
    except OSError:
        pass
    # Source / build tree location for desktop development and host tests.
    repo_guess = Path(__file__).resolve().parents[3]
    for rel in (
        "source/blender/sonder/build/libsonder_core.so",
        "build/sonder-host/libsonder_core.so",
    ):
        p = str(repo_guess / rel)
        if p not in candidates:
            candidates.append(p)
    candidates.append(LIBRARY_NAME)
    return candidates


def _configure(lib: ctypes.CDLL) -> ctypes.CDLL:
    d3 = c_double * 3
    d4 = c_double * 4
    dp = POINTER(c_double)
    c_double_p = POINTER(c_double)

    lib.sonder_core_api_version.argtypes = []
    lib.sonder_core_api_version.restype = c_uint32
    lib.sonder_core_version_string.argtypes = []
    lib.sonder_core_version_string.restype = c_char_p

    lib.sonder_world_create.argtypes = [c_double_p, c_double, c_int32, c_int32]
    lib.sonder_world_create.restype = c_void_p
    lib.sonder_world_destroy.argtypes = [c_void_p]
    lib.sonder_world_destroy.restype = None
    lib.sonder_world_set_gravity.argtypes = [c_void_p, c_double_p]
    lib.sonder_world_set_gravity.restype = None
    lib.sonder_world_set_ground.argtypes = [c_void_p, c_double, c_int32]
    lib.sonder_world_set_ground.restype = None
    lib.sonder_world_set_quality.argtypes = [c_void_p, c_int32, c_int32]
    lib.sonder_world_set_quality.restype = None

    lib.sonder_world_add_rigid.argtypes = [c_void_p, POINTER(SonderRigidDesc), c_double_p, c_double_p]
    lib.sonder_world_add_rigid.restype = c_int32
    lib.sonder_world_add_soft.argtypes = [c_void_p, POINTER(SonderSoftDesc), c_double_p, c_double_p]
    lib.sonder_world_add_soft.restype = c_int32
    lib.sonder_world_add_constraint.argtypes = [c_void_p, POINTER(SonderConstraintDesc)]
    lib.sonder_world_add_constraint.restype = c_int32

    lib.sonder_world_step.argtypes = [c_void_p, c_double]
    lib.sonder_world_step.restype = None

    lib.sonder_world_get_rigid_state.argtypes = [c_void_p, c_int32, d3, d4, d3, d3]
    lib.sonder_world_get_rigid_state.restype = None
    # NULL pointers mean "leave unchanged" in the C API, so optional vector
    # arguments are passed as raw pointers instead of fixed-size arrays.
    lib.sonder_world_set_rigid_state.argtypes = [c_void_p, c_int32, c_void_p, c_void_p, c_void_p, c_void_p]
    lib.sonder_world_set_rigid_state.restype = None
    lib.sonder_world_apply_impulse.argtypes = [c_void_p, c_int32, d3, c_void_p]
    lib.sonder_world_apply_impulse.restype = None

    lib.sonder_world_get_soft_positions.argtypes = [c_void_p, c_int32, POINTER(c_double)]
    lib.sonder_world_get_soft_positions.restype = c_int32
    lib.sonder_world_get_soft_velocities.argtypes = [c_void_p, c_int32, POINTER(c_double)]
    lib.sonder_world_get_soft_velocities.restype = c_int32
    lib.sonder_world_get_soft_vertex_count.argtypes = [c_void_p, c_int32]
    lib.sonder_world_get_soft_vertex_count.restype = c_int32

    lib.sonder_world_get_rigid_mass.argtypes = [c_void_p, c_int32]
    lib.sonder_world_get_rigid_mass.restype = c_double
    lib.sonder_world_get_soft_mass.argtypes = [c_void_p, c_int32]
    lib.sonder_world_get_soft_mass.restype = c_double
    lib.sonder_world_kinetic_energy.argtypes = [c_void_p]
    lib.sonder_world_kinetic_energy.restype = c_double
    lib.sonder_world_contact_count.argtypes = [c_void_p]
    lib.sonder_world_contact_count.restype = c_int32
    lib.sonder_world_body_count.argtypes = [c_void_p]
    lib.sonder_world_body_count.restype = c_int32
    return lib


_LIB = None
_LOAD_ERROR: str | None = None
_LOAD_TRIED = False


def load_core(force: bool = False) -> ctypes.CDLL:
    """Load (and cache) the Sonder native core, raising NativeUnavailable."""
    global _LIB, _LOAD_ERROR, _LOAD_TRIED
    if _LIB is not None and not force:
        return _LIB
    if _LOAD_TRIED and not force and _LIB is None:
        raise NativeUnavailable(_LOAD_ERROR or "libsonder_core.so unavailable")
    _LOAD_TRIED = True
    errors = []
    for candidate in _candidate_paths():
        if candidate is None:
            continue
        if os.path.sep in candidate and not os.path.isfile(candidate):
            errors.append(f"{candidate}: missing")
            continue
        try:
            lib = ctypes.CDLL(candidate)
            lib = _configure(lib)
            version = int(lib.sonder_core_api_version())
            if version != API_VERSION:
                raise NativeUnavailable(
                    f"libsonder_core API {version} does not match expected {API_VERSION}"
                )
            _LIB = lib
            _LOAD_ERROR = None
            return lib
        except NativeUnavailable:
            raise
        except OSError as exc:
            errors.append(f"{candidate}: {exc}")
    _LOAD_ERROR = "cannot load libsonder_core.so (" + "; ".join(errors or ["no candidates"]) + ")"
    raise NativeUnavailable(_LOAD_ERROR)


def available() -> bool:
    try:
        load_core()
        return True
    except NativeUnavailable:
        return False


def unavailable_reason() -> str:
    try:
        load_core()
    except NativeUnavailable as exc:
        return str(exc)
    return ""


def core_version() -> str:
    lib = load_core()
    raw = lib.sonder_core_version_string()
    return raw.decode("utf-8", "replace") if raw else "unknown"


def _d3(values) -> ctypes.Array:
    return (c_double * 3)(float(values[0]), float(values[1]), float(values[2]))


def _d4(values) -> ctypes.Array:
    if values is None:
        return (c_double * 4)(1.0, 0.0, 0.0, 0.0)
    return (c_double * 4)(float(values[0]), float(values[1]), float(values[2]), float(values[3]))


class SonderWorld:
    """High level wrapper around an opaque ``SonderWorld`` handle."""

    def __init__(
        self,
        gravity=(0.0, 0.0, -9.81),
        ground_height: float = 0.0,
        ground_enabled: bool = True,
        substeps: int = 4,
        iterations: int = 8,
    ) -> None:
        self._lib = load_core()
        self._handle = self._lib.sonder_world_create(
            _d3(gravity), float(ground_height), int(substeps), int(iterations)
        )
        if not self._handle:
            raise MemoryError("sonder_world_create returned NULL")
        self._lib.sonder_world_set_ground(self._handle, float(ground_height), 1 if ground_enabled else 0)
        self._rigid_ids: set[int] = set()
        self._soft_ids: set[int] = set()

    # -- lifecycle ---------------------------------------------------------
    def close(self) -> None:
        if getattr(self, "_handle", None):
            self._lib.sonder_world_destroy(self._handle)
            self._handle = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    def _require(self):
        if not getattr(self, "_handle", None):
            raise RuntimeError("SonderWorld is closed")
        return self._handle

    # -- world settings ----------------------------------------------------
    def set_gravity(self, gravity) -> None:
        self._lib.sonder_world_set_gravity(self._require(), _d3(gravity))

    def set_ground(self, ground_height: float, enabled: bool = True) -> None:
        self._lib.sonder_world_set_ground(self._require(), float(ground_height), 1 if enabled else 0)

    def set_quality(self, substeps: int, iterations: int) -> None:
        self._lib.sonder_world_set_quality(self._require(), int(substeps), int(iterations))

    # -- bodies ------------------------------------------------------------
    def add_rigid(
        self,
        shape,
        half_extents,
        position=(0.0, 0.0, 0.0),
        rotation=(1.0, 0.0, 0.0, 0.0),
        linear_velocity=(0.0, 0.0, 0.0),
        angular_velocity=(0.0, 0.0, 0.0),
        mass: float = 0.0,
        density: float = 1000.0,
        friction: float = 0.5,
        restitution: float = 0.3,
        linear_damping: float = 0.01,
        angular_damping: float = 0.02,
        is_static: bool = False,
        use_gravity: bool = True,
    ):
        shape_id = shape if isinstance(shape, int) else SHAPE_VALUES[str(shape).upper()]
        desc = SonderRigidDesc()
        desc.shape = int(shape_id)
        if desc.shape == SHAPE_SPHERE:
            r = float(half_extents[0] if not isinstance(half_extents, (int, float)) else half_extents)
            desc.half_extents[:] = (r, r, r)
        else:
            desc.half_extents[:] = (float(half_extents[0]), float(half_extents[1]), float(half_extents[2]))
        desc.position[:] = (float(position[0]), float(position[1]), float(position[2]))
        rot = rotation if rotation is not None else (1.0, 0.0, 0.0, 0.0)
        desc.rotation[:] = (float(rot[0]), float(rot[1]), float(rot[2]), float(rot[3]))
        desc.linear_velocity[:] = tuple(float(v) for v in linear_velocity)
        desc.angular_velocity[:] = tuple(float(v) for v in angular_velocity)
        desc.mass = float(mass)
        desc.density = float(density)
        desc.friction = float(friction)
        desc.restitution = float(restitution)
        desc.linear_damping = float(linear_damping)
        desc.angular_damping = float(angular_damping)
        desc.is_static = 1 if is_static else 0
        desc.use_gravity = 1 if use_gravity else 0
        out_mass = c_double(0.0)
        out_volume = c_double(0.0)
        body_id = int(
            self._lib.sonder_world_add_rigid(
                self._require(), ctypes.byref(desc), ctypes.byref(out_mass), ctypes.byref(out_volume)
            )
        )
        if body_id < 0:
            raise ValueError("invalid rigid body descriptor")
        self._rigid_ids.add(body_id)
        return body_id, float(out_mass.value), float(out_volume.value)

    def add_soft(
        self,
        rest_positions,
        triangles=None,
        offset=(0.0, 0.0, 0.0),
        rotation=(1.0, 0.0, 0.0, 0.0),
        linear_velocity=(0.0, 0.0, 0.0),
        mass: float = 0.0,
        density: float = 1000.0,
        friction: float = 0.6,
        elasticity: float = 0.3,
        stiffness: float = 0.5,
        damping: float = 0.2,
        recovery: float = 0.8,
        volume_preserve: float = 0.5,
        use_gravity: bool = True,
    ):
        """Add a deformable body.

        ``rest_positions`` is a flat sequence of ``3 * vertex_count`` floats;
        ``triangles`` is an optional flat sequence of triangle indices.
        """
        flat = [float(v) for v in rest_positions]
        if len(flat) % 3 != 0 or not flat:
            raise ValueError("rest_positions must contain 3 * vertex_count finite numbers")
        vertex_count = len(flat) // 3
        rest_arr = (c_double * len(flat))(*flat)
        tri_arr = None
        tri_count = 0
        if triangles:
            tri_flat = [int(v) for v in triangles]
            if len(tri_flat) % 3 != 0:
                raise ValueError("triangles must contain 3 * triangle_count indices")
            tri_count = len(tri_flat) // 3
            tri_arr = (c_int32 * len(tri_flat))(*tri_flat)
        desc = SonderSoftDesc()
        desc.rest_positions = rest_arr
        desc.vertex_count = vertex_count
        desc.triangles = tri_arr if tri_arr is not None else POINTER(c_int32)()
        desc.triangle_count = tri_count
        desc.offset[:] = (float(offset[0]), float(offset[1]), float(offset[2]))
        rot = rotation if rotation is not None else (1.0, 0.0, 0.0, 0.0)
        desc.rotation[:] = (float(rot[0]), float(rot[1]), float(rot[2]), float(rot[3]))
        desc.linear_velocity[:] = tuple(float(v) for v in linear_velocity)
        desc.mass = float(mass)
        desc.density = float(density)
        desc.friction = float(friction)
        desc.elasticity = float(elasticity)
        desc.stiffness = float(stiffness)
        desc.damping = float(damping)
        desc.recovery = float(recovery)
        desc.volume_preserve = float(volume_preserve)
        desc.use_gravity = 1 if use_gravity else 0
        out_mass = c_double(0.0)
        out_volume = c_double(0.0)
        body_id = int(
            self._lib.sonder_world_add_soft(
                self._require(), ctypes.byref(desc), ctypes.byref(out_mass), ctypes.byref(out_volume)
            )
        )
        if body_id < 0:
            raise ValueError("invalid soft body descriptor")
        self._soft_ids.add(body_id)
        return body_id, float(out_mass.value), float(out_volume.value)

    def add_constraint(
        self,
        body_a: int,
        body_b: int | None,
        anchor_a=(0.0, 0.0, 0.0),
        anchor_b=(0.0, 0.0, 0.0),
        rest_length: float = -1.0,
        stiffness: float = 1.0,
        damping: float = 0.2,
        kind: int = CONSTRAINT_DISTANCE,
    ) -> int:
        desc = SonderConstraintDesc()
        desc.type = int(kind)
        desc.body_a = int(body_a)
        desc.body_b = int(body_b) if body_b is not None else -1
        desc.anchor_a[:] = tuple(float(v) for v in anchor_a)
        desc.anchor_b[:] = tuple(float(v) for v in anchor_b)
        desc.rest_length = float(rest_length)
        desc.stiffness = float(stiffness)
        desc.damping = float(damping)
        index = int(self._lib.sonder_world_add_constraint(self._require(), ctypes.byref(desc)))
        if index < 0:
            raise ValueError("invalid constraint descriptor (unknown body id or self-constraint)")
        return index

    # -- simulation --------------------------------------------------------
    def step(self, dt: float) -> None:
        self._lib.sonder_world_step(self._require(), float(dt))

    def get_rigid_state(self, body_id: int):
        pos = (c_double * 3)()
        rot = (c_double * 4)()
        lin = (c_double * 3)()
        ang = (c_double * 3)()
        self._lib.sonder_world_get_rigid_state(
            self._require(), int(body_id), pos, rot, lin, ang
        )
        return (
            (pos[0], pos[1], pos[2]),
            (rot[0], rot[1], rot[2], rot[3]),
            (lin[0], lin[1], lin[2]),
            (ang[0], ang[1], ang[2]),
        )

    def set_rigid_state(self, body_id: int, position=None, rotation=None, linear_velocity=None, angular_velocity=None):
        def opt3(values):
            return ctypes.cast(_d3(values), c_void_p) if values is not None else None

        def opt4(values):
            return ctypes.cast(_d4(values), c_void_p) if values is not None else None

        self._lib.sonder_world_set_rigid_state(
            self._require(),
            int(body_id),
            opt3(position),
            opt4(rotation),
            opt3(linear_velocity),
            opt3(angular_velocity),
        )

    def apply_impulse(self, body_id: int, impulse, world_point=None) -> None:
        point = ctypes.cast(_d3(world_point), c_void_p) if world_point is not None else None
        self._lib.sonder_world_apply_impulse(
            self._require(),
            int(body_id),
            _d3(impulse),
            point,
        )

    def soft_vertex_count(self, body_id: int) -> int:
        return int(self._lib.sonder_world_get_soft_vertex_count(self._require(), int(body_id)))

    def get_soft_positions_flat(self, body_id: int) -> list[float]:
        count = self.soft_vertex_count(body_id)
        if count < 0:
            raise ValueError(f"unknown soft body {body_id}")
        buf = (c_double * (count * 3))()
        got = int(self._lib.sonder_world_get_soft_positions(self._require(), int(body_id), buf))
        if got != count:
            raise RuntimeError("native soft position count mismatch")
        return list(buf)

    def get_soft_velocities_flat(self, body_id: int) -> list[float]:
        count = self.soft_vertex_count(body_id)
        if count < 0:
            raise ValueError(f"unknown soft body {body_id}")
        buf = (c_double * (count * 3))()
        got = int(self._lib.sonder_world_get_soft_velocities(self._require(), int(body_id), buf))
        if got != count:
            raise RuntimeError("native soft velocity count mismatch")
        return list(buf)

    def get_soft_positions(self, body_id: int):
        flat = self.get_soft_positions_flat(body_id)
        return [(flat[i], flat[i + 1], flat[i + 2]) for i in range(0, len(flat), 3)]

    def get_soft_velocities(self, body_id: int):
        flat = self.get_soft_velocities_flat(body_id)
        return [(flat[i], flat[i + 1], flat[i + 2]) for i in range(0, len(flat), 3)]

    def rigid_mass(self, body_id: int) -> float:
        return float(self._lib.sonder_world_get_rigid_mass(self._require(), int(body_id)))

    def soft_mass(self, body_id: int) -> float:
        return float(self._lib.sonder_world_get_soft_mass(self._require(), int(body_id)))

    def kinetic_energy(self) -> float:
        return float(self._lib.sonder_world_kinetic_energy(self._require()))

    def contact_count(self) -> int:
        return int(self._lib.sonder_world_contact_count(self._require()))

    def body_count(self) -> int:
        return int(self._lib.sonder_world_body_count(self._require()))
