# SPDX-FileCopyrightText: 2026 MonoCross Studios
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender integration for the native Sonder physics core.

``Simulation`` turns the Sonder settings on Scene/Object datablocks into a
native ``SonderWorld``, advances it, and can either drive a live viewport preview
or bake the result into ordinary Blender animation (object keyframes for rigid
bodies, per-frame shape keys for deformable bodies).
"""

from __future__ import annotations

import array
import math
from dataclasses import dataclass, field
from typing import Callable

import bpy
from mathutils import Matrix, Quaternion, Vector

from .native import (
    SHAPE_BOX,
    SHAPE_SPHERE,
    NativeUnavailable,
    SonderWorld,
    available,
    load_core,
    unavailable_reason,
)

MAX_SOFT_BAKE_KEYS = 300
SOFT_KEY_PREFIX = "Sonder_Frame_"
SOFT_PREVIEW_KEY = "Sonder_Preview"


def _new_float_array(count: int) -> array.array:
    return array.array("f", [0.0]) * count


def _mesh_vertex_coords(mesh) -> array.array:
    n = len(mesh.vertices)
    co = _new_float_array(n * 3)
    if n:
        mesh.vertices.foreach_get("co", co)
    return co


def _bounds_from_coords(co, vertex_count: int):
    if vertex_count <= 0:
        return Vector((0.0, 0.0, 0.0)), Vector((0.5, 0.5, 0.5))
    xs = co[0::3]
    ys = co[1::3]
    zs = co[2::3]
    mn = Vector((min(xs), min(ys), min(zs)))
    mx = Vector((max(xs), max(ys), max(zs)))
    return (mn + mx) * 0.5, (mx - mn) * 0.5


def _looks_spherical(coords, center: Vector, limit: int = 512) -> bool:
    n = len(coords) // 3
    if n < 6:
        return False
    step = max(1, n // limit)
    radii = []
    for i in range(0, n, step):
        dx = coords[i * 3] - center.x
        dy = coords[i * 3 + 1] - center.y
        dz = coords[i * 3 + 2] - center.z
        radii.append(math.sqrt(dx * dx + dy * dy + dz * dz))
    if not radii:
        return False
    rmax = max(radii)
    rmin = min(radii)
    return rmax > 1e-6 and (rmax - rmin) / rmax < 0.08


def _triangles_flat(mesh) -> list[int]:
    try:
        mesh.calc_loop_triangles()
    except Exception:
        return []
    count = len(mesh.loop_triangles)
    if not count:
        return []
    arr = array.array("i", [0]) * (count * 3)
    mesh.loop_triangles.foreach_get("vertices", arr)
    return list(arr)


def _action_fcurves(id_data):
    """Yield F-Curves of an ID's assigned action on Blender 4.4+/5.x and older."""
    adt = getattr(id_data, "animation_data", None)
    action = getattr(adt, "action", None) if adt else None
    if action is None:
        return
    slot = getattr(adt, "action_slot", None)
    try:
        from bpy_extras import anim_utils

        bag = anim_utils.action_get_channelbag_for_slot(action, slot)
        if bag is not None:
            for fc in bag.fcurves:
                yield fc
            return
    except Exception:
        pass
    legacy = getattr(action, "fcurves", None)
    if legacy is not None:
        for fc in legacy:
            yield fc
        return
    for layer in getattr(action, "layers", []):
        for strip in layer.strips:
            for bag in getattr(strip, "channelbags", []):
                if slot is None or bag.slot_handle == slot.handle:
                    for fc in bag.fcurves:
                        yield fc


def _set_constant_interpolation(id_data, path_predicate: Callable[[str], bool] | None = None) -> int:
    changed = 0
    for fc in list(_action_fcurves(id_data) or []):
        if path_predicate is not None and not path_predicate(fc.data_path):
            continue
        for kp in fc.keyframe_points:
            kp.interpolation = "CONSTANT"
            changed += 1
        try:
            fc.update()
        except Exception:
            pass
    return changed


def _remove_soft_bake_keys(obj) -> int:
    keys = obj.data.shape_keys
    if keys is None:
        return 0
    removed = 0
    for kb in list(keys.key_blocks):
        if kb.name.startswith(SOFT_KEY_PREFIX) or kb.name == "Sonder_Sim":
            try:
                obj.shape_key_remove(kb)
                removed += 1
            except Exception:
                pass
    # Removing all relative keys can leave an empty Key datablock attached.
    if obj.data.shape_keys is not None and len(obj.data.shape_keys.key_blocks) <= 1:
        try:
            obj.shape_key_clear()
        except Exception:
            pass
    return removed


@dataclass
class RigidBinding:
    obj: bpy.types.Object
    body_id: int
    is_static: bool
    center_local: Vector
    scale: Vector
    initial_pos: tuple
    initial_rot: tuple
    mass: float
    volume: float
    saved_rotation_mode: str = "XYZ"
    saved_matrix: Matrix | None = None

    def matrix_from_state(self, position, rotation) -> Matrix:
        q = Quaternion((rotation[0], rotation[1], rotation[2], rotation[3]))
        if q.magnitude < 1e-9:
            q = Quaternion((1.0, 0.0, 0.0, 0.0))
        q.normalize()
        return (
            Matrix.Translation(Vector(position))
            @ q.to_matrix().to_4x4()
            @ Matrix.Diagonal((self.scale.x, self.scale.y, self.scale.z, 1.0))
            @ Matrix.Translation(-self.center_local)
        )

    def apply_world_state(self, position, rotation) -> None:
        self.obj.matrix_world = self.matrix_from_state(position, rotation)


@dataclass
class SoftBinding:
    obj: bpy.types.Object
    body_id: int
    center_local: Vector
    scale: Vector
    offset: Vector
    rotation: Quaternion
    rest_local: array.array
    mass: float
    volume: float
    preview_mode: str = "none"  # "none" | "basis" | "key"
    preview_key_name: str = ""
    saved_key_values: list[float] = field(default_factory=list)

    def world_flat_to_local(self, world_flat) -> array.array:
        n = len(world_flat) // 3
        out = _new_float_array(n * 3)
        inv = self.rotation.inverted()
        ox, oy, oz = self.offset.x, self.offset.y, self.offset.z
        cx, cy, cz = self.center_local.x, self.center_local.y, self.center_local.z
        sx = self.scale.x if abs(self.scale.x) > 1e-9 else 1.0
        sy = self.scale.y if abs(self.scale.y) > 1e-9 else 1.0
        sz = self.scale.z if abs(self.scale.z) > 1e-9 else 1.0
        for i in range(n):
            v = Vector((world_flat[i * 3] - ox, world_flat[i * 3 + 1] - oy, world_flat[i * 3 + 2] - oz))
            v = inv @ v
            out[i * 3] = cx + v.x / sx
            out[i * 3 + 1] = cy + v.y / sy
            out[i * 3 + 2] = cz + v.z / sz
        return out

    def write_basis(self, local_coords) -> None:
        mesh = self.obj.data
        if len(mesh.vertices):
            mesh.vertices.foreach_set("co", local_coords)
            mesh.update()

    def begin_preview(self) -> None:
        mesh = self.obj.data
        keys = mesh.shape_keys
        if keys is None:
            self.preview_mode = "basis"
            self.preview_key_name = ""
            return
        # Preserve existing shape key values and display the preview on top.
        self.saved_key_values = [kb.value for kb in keys.key_blocks]
        for kb in keys.key_blocks:
            kb.value = 0.0
        key = self.obj.shape_key_add(name=SOFT_PREVIEW_KEY, from_mix=False)
        key.value = 1.0
        self.preview_key_name = key.name
        self.preview_mode = "key"

    def write_preview(self, local_coords) -> None:
        if self.preview_mode == "basis":
            self.write_basis(local_coords)
            return
        keys = self.obj.data.shape_keys
        key = keys.key_blocks.get(self.preview_key_name) if keys else None
        if key is None:
            self.preview_mode = "basis"
            self.write_basis(local_coords)
            return
        key.data.foreach_set("co", local_coords)
        key.value = 1.0
        self.obj.data.update()

    def end_preview(self) -> None:
        if self.preview_mode == "basis":
            self.write_basis(self.rest_local)
        elif self.preview_mode == "key":
            keys = self.obj.data.shape_keys
            key = keys.key_blocks.get(self.preview_key_name) if keys else None
            if key is not None:
                try:
                    self.obj.shape_key_remove(key)
                except Exception:
                    pass
            keys = self.obj.data.shape_keys
            if keys is not None:
                for kb, value in zip(keys.key_blocks, self.saved_key_values):
                    kb.value = value
        self.preview_mode = "none"
        self.preview_key_name = ""
        self.saved_key_values = []


class Simulation:
    """Builds a native world from Blender data and runs / bakes it."""

    def __init__(self, scene: bpy.types.Scene, warn: Callable[[str], None] | None = None):
        self.scene = scene
        self.warn = warn or (lambda _msg: None)
        settings = scene.sonder
        world = settings.world
        self.gravity = tuple(world.gravity)
        self.ground_enabled = bool(world.ground_enabled)
        self.ground_height = float(world.ground_height)
        self.substeps = int(world.substeps)
        self.iterations = int(world.iterations)
        self.simulation_speed = float(world.simulation_speed)
        self.bake_shape_keys = bool(world.bake_shape_keys)
        self.bake_clear_animation = bool(world.bake_clear_animation)
        self.max_soft_keys = max(8, min(300, int(getattr(world, "max_soft_keys", 120))))
        self.start_frame = int(scene.frame_start)
        self.end_frame = int(scene.frame_end)
        fps = float(scene.render.fps) or 24.0
        fps_base = float(scene.render.fps_base) or 1.0
        self.dt = (fps_base / fps) * self.simulation_speed
        self.rigids: list[RigidBinding] = []
        self.softs: list[SoftBinding] = []
        self.by_object: dict[str, object] = {}
        self.rigid_by_id: dict[int, RigidBinding] = {}
        self.soft_by_id: dict[int, SoftBinding] = {}
        self.world: SonderWorld | None = None
        self.warnings: list[str] = []
        self._preview_active = False
        self._build()

    # -- construction ------------------------------------------------------
    def _emit_warn(self, message: str) -> None:
        self.warnings.append(message)
        self.warn(message)

    def _build(self) -> None:
        try:
            load_core()
        except NativeUnavailable as exc:
            raise NativeUnavailable(unavailable_reason() or str(exc)) from exc
        world = SonderWorld(
            gravity=self.gravity,
            ground_height=self.ground_height,
            ground_enabled=self.ground_enabled,
            substeps=self.substeps,
            iterations=self.iterations,
        )
        self.world = world
        for obj in self.scene.objects:
            body = getattr(obj, "sonder", None)
            if body is None or not body.enabled:
                continue
            if obj.type != "MESH":
                self._emit_warn(f"Skipping '{obj.name}': Sonder physics currently supports mesh objects")
                continue
            try:
                if body.kind == "SOFT":
                    self._add_soft(obj, body)
                else:
                    self._add_rigid(obj, body)
            except Exception as exc:
                self._emit_warn(f"Skipping '{obj.name}': {exc}")
        self._add_constraints()
        if not self.rigids and not self.softs:
            self._emit_warn("No enabled Sonder bodies in this scene")

    def _add_rigid(self, obj, body) -> None:
        mesh = obj.data
        coords = _mesh_vertex_coords(mesh)
        n = len(mesh.vertices)
        center, local_half = _bounds_from_coords(coords, n)
        mw = obj.matrix_world.copy()
        scale = Vector((abs(mw.to_scale().x), abs(mw.to_scale().y), abs(mw.to_scale().z)))
        if scale.x < 1e-6:
            scale.x = 1.0
        if scale.y < 1e-6:
            scale.y = 1.0
        if scale.z < 1e-6:
            scale.z = 1.0
        quat = mw.to_quaternion()
        quat.normalize()
        shape_setting = body.shape
        if shape_setting == "AUTO":
            shape_setting = "SPHERE" if _looks_spherical(coords, center) else "BOX"
        max_r = 0.0
        for i in range(n):
            dx = coords[i * 3] - center.x
            dy = coords[i * 3 + 1] - center.y
            dz = coords[i * 3 + 2] - center.z
            max_r = max(max_r, math.sqrt(dx * dx + dy * dy + dz * dz))
        if shape_setting == "SPHERE":
            radius = max(max_r * max(scale.x, scale.y, scale.z), 1e-4)
            shape_id = SHAPE_SPHERE
            half_extents = (radius, radius, radius)
        else:
            half_extents = (
                max(local_half.x * scale.x, 1e-4),
                max(local_half.y * scale.y, 1e-4),
                max(local_half.z * scale.z, 1e-4),
            )
            shape_id = SHAPE_BOX
        center_world = mw @ center
        pos = (center_world.x, center_world.y, center_world.z)
        rot = (quat.w, quat.x, quat.y, quat.z)
        is_static = body.kind == "STATIC"
        mass_arg = 0.0 if body.mass_mode == "DENSITY" else float(body.mass)
        density_arg = float(body.density) if body.mass_mode == "DENSITY" else 0.0
        velocity = tuple(float(v) for v in (body.initial_linear_velocity if not is_static else (0.0, 0.0, 0.0)))
        angular = tuple(float(v) for v in (body.initial_angular_velocity if not is_static else (0.0, 0.0, 0.0)))
        body_id, mass, volume = self.world.add_rigid(
            shape=shape_id,
            half_extents=half_extents,
            position=pos,
            rotation=rot,
            linear_velocity=velocity,
            angular_velocity=angular,
            mass=mass_arg,
            density=density_arg,
            friction=float(body.friction),
            restitution=float(body.restitution),
            linear_damping=float(body.linear_damping),
            angular_damping=float(body.angular_damping),
            is_static=is_static,
            use_gravity=bool(body.use_gravity),
        )
        binding = RigidBinding(
            obj=obj,
            body_id=body_id,
            is_static=is_static,
            center_local=center.copy(),
            scale=scale.copy(),
            initial_pos=pos,
            initial_rot=rot,
            mass=mass,
            volume=volume,
        )
        self.rigids.append(binding)
        self.by_object[obj.name] = binding
        self.rigid_by_id[body_id] = binding

    def _add_soft(self, obj, body) -> None:
        mesh = obj.data
        n = len(mesh.vertices)
        limit = int(body.max_soft_vertices)
        if n > limit:
            raise ValueError(
                f"soft body has {n} vertices (limit {limit}); raise the Sonder vertex limit or decimate"
            )
        if n == 0:
            raise ValueError("soft body mesh has no vertices")
        coords = _mesh_vertex_coords(mesh)
        center, _half = _bounds_from_coords(coords, n)
        mw = obj.matrix_world.copy()
        scale = Vector((abs(mw.to_scale().x), abs(mw.to_scale().y), abs(mw.to_scale().z)))
        if scale.x < 1e-6:
            scale.x = 1.0
        if scale.y < 1e-6:
            scale.y = 1.0
        if scale.z < 1e-6:
            scale.z = 1.0
        quat = mw.to_quaternion()
        quat.normalize()
        offset = mw @ center
        rest_flat = [0.0] * (n * 3)
        for i in range(n):
            rest_flat[i * 3] = (coords[i * 3] - center.x) * scale.x
            rest_flat[i * 3 + 1] = (coords[i * 3 + 1] - center.y) * scale.y
            rest_flat[i * 3 + 2] = (coords[i * 3 + 2] - center.z) * scale.z
        tris = _triangles_flat(mesh)
        mass_arg = 0.0 if body.mass_mode == "DENSITY" else float(body.mass)
        density_arg = float(body.density) if body.mass_mode == "DENSITY" else 0.0
        body_id, mass, volume = self.world.add_soft(
            rest_positions=rest_flat,
            triangles=tris,
            offset=(offset.x, offset.y, offset.z),
            rotation=(quat.w, quat.x, quat.y, quat.z),
            linear_velocity=tuple(float(v) for v in body.initial_linear_velocity),
            mass=mass_arg,
            density=density_arg,
            friction=float(body.soft_friction),
            elasticity=float(body.soft_elasticity),
            stiffness=float(body.soft_stiffness),
            damping=float(body.soft_damping),
            recovery=float(body.soft_recovery),
            volume_preserve=float(body.soft_volume_preserve),
            use_gravity=bool(body.use_gravity),
        )
        binding = SoftBinding(
            obj=obj,
            body_id=body_id,
            center_local=center.copy(),
            scale=scale.copy(),
            offset=offset.copy(),
            rotation=quat.copy(),
            rest_local=coords,
            mass=mass,
            volume=volume,
        )
        self.softs.append(binding)
        self.by_object[obj.name] = binding
        self.soft_by_id[body_id] = binding

    def _add_constraints(self) -> None:
        settings = self.scene.sonder
        for idx, item in enumerate(settings.constraints):
            if not item.enabled:
                continue
            label = item.name or f"Constraint {idx + 1}"
            a = item.body_a
            if a is None:
                self._emit_warn(f"{label}: Body A is not set")
                continue
            ba = self.by_object.get(a.name)
            if not isinstance(ba, RigidBinding):
                self._emit_warn(f"{label}: Body A '{a.name}' is not an enabled rigid Sonder body")
                continue
            bb = None
            if item.body_b is not None:
                b = item.body_b
                if b == a:
                    self._emit_warn(f"{label}: Body A and Body B are the same object")
                    continue
                bb = self.by_object.get(b.name)
                if not isinstance(bb, RigidBinding):
                    self._emit_warn(f"{label}: Body B '{b.name}' is not an enabled rigid Sonder body")
                    continue
            anchor_a = tuple(float(v) for v in item.anchor_a)
            anchor_b = tuple(float(v) for v in item.anchor_b)
            try:
                self.world.add_constraint(
                    body_a=ba.body_id,
                    body_b=bb.body_id if bb is not None else None,
                    anchor_a=anchor_a,
                    anchor_b=anchor_b,
                    rest_length=float(item.rest_length),
                    stiffness=float(item.stiffness),
                    damping=float(item.damping),
                )
            except Exception as exc:
                self._emit_warn(f"{label}: {exc}")

    # -- preview -----------------------------------------------------------
    def begin_preview(self) -> None:
        for b in self.rigids:
            if b.is_static:
                continue
            b.saved_rotation_mode = b.obj.rotation_mode
            b.saved_matrix = b.obj.matrix_world.copy()
        for s in self.softs:
            s.begin_preview()
        self._preview_active = True

    def _apply_live(self) -> None:
        for b in self.rigids:
            if b.is_static:
                continue
            pos, rot, _lin, _ang = self.world.get_rigid_state(b.body_id)
            b.apply_world_state(pos, rot)
        for s in self.softs:
            world_flat = self.world.get_soft_positions_flat(s.body_id)
            local = s.world_flat_to_local(world_flat)
            s.write_preview(local)
        try:
            bpy.context.view_layer.update()
        except Exception:
            pass

    def preview_step(self) -> bool:
        """Advance one frame, update Blender objects; returns True when finished."""
        if not self._preview_active:
            return True
        self.world.step(self.dt)
        self._apply_live()
        return False

    def end_preview(self) -> None:
        if not self._preview_active:
            return
        for b in self.rigids:
            if b.is_static:
                continue
            try:
                if b.saved_rotation_mode:
                    b.obj.rotation_mode = b.saved_rotation_mode
                if b.saved_matrix is not None:
                    b.obj.matrix_world = b.saved_matrix
            except Exception:
                pass
        for s in self.softs:
            s.end_preview()
        self._preview_active = False
        try:
            bpy.context.view_layer.update()
        except Exception:
            pass

    # -- baking ------------------------------------------------------------
    def bake(self) -> dict:
        """Run from ``start_frame`` to ``end_frame`` and write Blender animation."""
        stats = {
            "frames": 0,
            "rigid_bodies": 0,
            "soft_bodies": 0,
            "soft_keys": 0,
            "warnings": list(self.warnings),
        }
        if not self.rigids and not self.softs:
            raise RuntimeError("No enabled Sonder bodies to bake")
        # Prepare rigid objects.
        for b in self.rigids:
            if b.is_static:
                continue
            obj = b.obj
            if self.bake_clear_animation:
                obj.animation_data_clear()
            obj.rotation_mode = "QUATERNION"
            pos, rot, _lin, _ang = self.world.get_rigid_state(b.body_id)
            b.apply_world_state(pos, rot)
            obj.keyframe_insert(data_path="location", frame=self.start_frame)
            obj.keyframe_insert(data_path="rotation_quaternion", frame=self.start_frame)
            for fc in list(_action_fcurves(obj) or []):
                for kp in fc.keyframe_points:
                    kp.interpolation = "LINEAR"
            stats["rigid_bodies"] += 1

        # Prepare soft bodies: sample per-frame shape keys, capped for mobile RAM.
        soft_specs = []
        total_frames = max(1, self.end_frame - self.start_frame + 1)
        if self.softs and not self.bake_shape_keys:
            self._emit_warn(
                "Soft bodies need shape keys; enable 'Bake Soft Bodies as Shape Keys' to bake them"
            )
            stats["warnings"] = list(self.warnings)
        elif self.softs:
            key_limit = min(MAX_SOFT_BAKE_KEYS, self.max_soft_keys)
            soft_step = max(1, int(math.ceil(total_frames / float(key_limit))))
            if soft_step > 1:
                self._emit_warn(
                    f"Soft body animation is long ({total_frames} frames); baking every {soft_step} frames "
                    f"(limit {key_limit} shape keys) with constant interpolation"
                )
            for s in self.softs:
                _remove_soft_bake_keys(s.obj)
                s.obj.animation_data_create()
                keys = s.obj.data.shape_keys
                if keys is not None and keys.animation_data is not None and keys.animation_data.action is not None:
                    # Keep existing user animations for other keys; removing our
                    # old curves only would be fragile across slotted actions.
                    pass
                for kb in (keys.key_blocks if keys is not None else []):
                    if kb.name == "Basis":
                        kb.value = 0.0
                soft_specs.append({"binding": s, "next_frame": self.start_frame})

        current_frame = self.start_frame
        while True:
            if current_frame > self.start_frame:
                self.world.step(self.dt)
            for b in self.rigids:
                if b.is_static:
                    continue
                pos, rot, _lin, _ang = self.world.get_rigid_state(b.body_id)
                b.apply_world_state(pos, rot)
                if current_frame > self.start_frame:
                    b.obj.keyframe_insert(data_path="location", frame=current_frame)
                    b.obj.keyframe_insert(data_path="rotation_quaternion", frame=current_frame)
            for spec in soft_specs:
                if current_frame < spec["next_frame"]:
                    continue
                s = spec["binding"]
                if current_frame == self.start_frame:
                    local = s.rest_local
                else:
                    world_flat = self.world.get_soft_positions_flat(s.body_id)
                    local = s.world_flat_to_local(world_flat)
                key = s.obj.shape_key_add(name=f"{SOFT_KEY_PREFIX}{current_frame:04d}", from_mix=False)
                key.data.foreach_set("co", local)
                # Hold this sample from its frame until the next sample (or the
                # end of the range) so skipped frames keep the simulated pose
                # instead of snapping back to the rest shape.
                next_frame = min(current_frame + soft_step, self.end_frame + 1)
                key.value = 0.0
                if current_frame > self.start_frame:
                    key.keyframe_insert(data_path="value", frame=current_frame - 1)
                key.value = 1.0
                key.keyframe_insert(data_path="value", frame=current_frame)
                key.value = 0.0
                key.keyframe_insert(data_path="value", frame=next_frame)
                spec["next_frame"] = current_frame + soft_step
                stats["soft_keys"] += 1
            stats["frames"] += 1
            if current_frame >= self.end_frame:
                break
            current_frame += 1

        # Constant interpolation isolates per-frame shapes; final value reset so
        # the viewport at rest shows the basis until the timeline is evaluated.
        for spec in soft_specs:
            s = spec["binding"]
            keys = s.obj.data.shape_keys
            if keys is not None and keys.animation_data is not None:
                _set_constant_interpolation(keys, lambda path: path.endswith(".value"))
            for kb in (keys.key_blocks if keys is not None else []):
                if kb.name.startswith(SOFT_KEY_PREFIX):
                    kb.value = 0.0
            s.obj.data.update()
            stats["soft_bodies"] += 1
        stats["warnings"] = list(self.warnings)
        return stats

    def mass_report(self) -> list[dict]:
        rows = []
        for b in self.rigids:
            rows.append(
                {
                    "object": b.obj.name,
                    "kind": "STATIC" if b.is_static else "RIGID",
                    "mass_kg": b.mass,
                    "volume_m3": b.volume,
                    "body_id": b.body_id,
                }
            )
        for s in self.softs:
            rows.append(
                {
                    "object": s.obj.name,
                    "kind": "SOFT",
                    "mass_kg": s.mass,
                    "volume_m3": s.volume,
                    "body_id": s.body_id,
                }
            )
        return rows

    def close(self, restore_preview: bool = True) -> None:
        if self._preview_active:
            if restore_preview:
                self.end_preview()
            else:
                self._preview_active = False
        if self.world is not None:
            self.world.close()
            self.world = None


# Process-wide preview handle: lets the panel show a Stop button while the
# modal operator owns the timer, and keeps the final pose reversible.
_PREVIEW_STATE: dict = {"sim": None, "running": False}


def preview_active() -> bool:
    return _PREVIEW_STATE.get("sim") is not None


def stop_preview(restore: bool = True) -> None:
    sim = _PREVIEW_STATE.get("sim")
    _PREVIEW_STATE.update({"sim": None, "running": False})
    if sim is None:
        return
    try:
        if restore:
            sim.end_preview()
        else:
            sim._preview_active = False
    except Exception:
        pass
    try:
        sim.close(restore_preview=False)
    except Exception:
        pass


def native_ready() -> bool:
    return available()


def setup_selection(scene, objects, preset: str) -> int:
    """Apply a Sonder physics preset to objects, returning the number changed."""
    count = 0
    for obj in objects:
        if obj.type != "MESH":
            continue
        body = obj.sonder
        body.enabled = True
        if preset == "RIGID_BOX":
            body.kind = "RIGID"
            body.shape = "BOX"
        elif preset == "RIGID_SPHERE":
            body.kind = "RIGID"
            body.shape = "SPHERE"
        elif preset == "STATIC":
            body.kind = "STATIC"
            body.shape = "AUTO"
        elif preset == "SOFT":
            body.kind = "SOFT"
            body.shape = "AUTO"
        elif preset == "BOUNCE":
            body.kind = "RIGID"
            body.shape = "AUTO"
            body.restitution = 0.85
            body.friction = 0.3
        elif preset == "HEAVY":
            body.kind = "RIGID"
            body.shape = "AUTO"
            body.mass_mode = "DENSITY"
            body.density = 7800.0
            body.restitution = 0.1
        elif preset == "DISABLE":
            body.enabled = False
        count += 1
    return count
