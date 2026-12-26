# SPDX-FileCopyrightText: 2026 MonoCross Studios
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bridge between Blender datablocks and Sonder ``.snd`` projects.

Two layers are written for every project saved inside Blender:

* ``project.json`` + ``blobs/`` -- an editor-independent description of the
  scene: mesh geometry/topology, PBR materials, packed textures, keyframe
  animation, Sonder physics setup, render settings and scene metadata.
* ``compat.blend`` -- a compressed native scene copy for full-fidelity reopen
  inside Sonder, including modifiers, rigs, node trees and workspaces.

This module imports ``bpy``; the pure container codec lives in ``snd.py`` and
can be tested without Blender.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from typing import Any, Callable, Iterable

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

from . import APP_NAME, ENGINE_VERSION, FORMAT_VERSION, __version__
from .snd import (
    SND_APP_VERSION,
    SND_ENGINE_VERSION,
    SND_FORMAT,
    SND_FORMAT_VERSION,
    SND_GENERATOR,
    SndDocument,
    SndError,
    make_empty_project,
)

_SKIP_IMAGE_SOURCES = {"VIEWER", "GENERATED"}
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_PRINCIPLED_SCALARS = (
    ("Metallic", "metallic"),
    ("Roughness", "roughness"),
    ("IOR", "ior"),
    ("Alpha", "alpha"),
    ("Emission Strength", "emission_strength"),
    ("Specular IOR Level", "specular"),
    ("Transmission Weight", "transmission"),
    ("Coat Weight", "coat"),
    ("Sheen Weight", "sheen"),
)


# ---------------------------------------------------------------------------
# small serialization helpers
# ---------------------------------------------------------------------------


def _vec(values, count: int | None = None) -> list[float]:
    out = [float(v) for v in values]
    if count is not None:
        out = out[:count]
        if len(out) != count:
            out.extend([0.0] * (count - len(out)))
    return out


def _sanitize_key(name: str) -> str:
    cleaned = _SAFE_NAME_RE.sub("_", name).strip("._") or "texture"
    return cleaned[:80]


def _sonder_tempdir() -> str:
    """Writable scratch directory; on Android ``/tmp`` does not exist."""
    candidates = []
    try:
        app_temp = bpy.app.tempdir
    except Exception:
        app_temp = ""
    if app_temp:
        candidates.append(app_temp)
    candidates.append(tempfile.gettempdir())
    for base in candidates:
        try:
            os.makedirs(base, exist_ok=True)
            if os.path.isdir(base) and os.access(base, os.W_OK):
                return base
        except OSError:
            continue
    fallback = os.path.join(os.path.expanduser("~"), ".sonder-tmp")
    os.makedirs(fallback, exist_ok=True)
    return fallback


def _matrix4(m: Matrix) -> list[float]:
    return [float(v) for row in m for v in row]


def _is_identity_quat(q) -> bool:
    return abs(abs(q.w) - 1.0) < 1e-6 and abs(q.x) + abs(q.y) + abs(q.z) < 1e-6


def _socket_value(sock):
    try:
        value = sock.default_value
    except Exception:
        return None
    if isinstance(value, (int, float, bool)):
        return float(value)
    try:
        return [_vec(value, len(value))]
    except Exception:
        try:
            return _vec(value)
        except Exception:
            return None


def _find_image_source(sock, depth: int = 0) -> str | None:
    """Walk upstream links from a Principled input to the first image texture."""
    if depth > 5 or not getattr(sock, "is_linked", False):
        return None
    for link in sock.links:
        node = link.from_node
        if node.type == "TEX_IMAGE" and getattr(node, "image", None) is not None:
            return node.image.name
        for upstream in node.inputs:
            found = _find_image_source(upstream, depth + 1)
            if found:
                return found
    return None


# ---------------------------------------------------------------------------
# export: Blender -> project dictionary
# ---------------------------------------------------------------------------


def _export_mesh(mesh, material_names: list[str]) -> dict[str, Any]:
    n_verts = len(mesh.vertices)
    verts = [0.0] * (n_verts * 3)
    if n_verts:
        mesh.vertices.foreach_get("co", verts)
    n_edges = len(mesh.edges)
    edges = [0] * (n_edges * 2)
    if n_edges:
        mesh.edges.foreach_get("vertices", edges)
    n_polys = len(mesh.polygons)
    loop_starts = [0] * n_polys
    loop_totals = [0] * n_polys
    mat_indices = [0] * n_polys
    smooth_flags = [False] * n_polys
    if n_polys:
        mesh.polygons.foreach_get("loop_start", loop_starts)
        mesh.polygons.foreach_get("loop_total", loop_totals)
        mesh.polygons.foreach_get("material_index", mat_indices)
        mesh.polygons.foreach_get("use_smooth", smooth_flags)
    n_loops = len(mesh.loops)
    loop_verts = [0] * n_loops
    if n_loops:
        mesh.loops.foreach_get("vertex_index", loop_verts)

    materials = []
    for slot in mesh.materials:
        if slot is None:
            materials.append("")
        else:
            name = slot.name
            if name not in material_names:
                material_names.append(name)
            materials.append(name)

    uv_layers = []
    try:
        for layer in mesh.uv_layers:
            flat = [0.0] * (n_loops * 2)
            if n_loops:
                layer.data.foreach_get("uv", flat)
            uv_layers.append({"name": layer.name, "uv": [round(v, 6) for v in flat]})
    except Exception:
        uv_layers = []

    return {
        "name": mesh.name,
        "vertices": [round(v, 6) for v in verts],
        "edges": edges,
        "polygons": {
            "loop_start": loop_starts,
            "loop_total": loop_totals,
            "vertices": loop_verts,
            "material_index": mat_indices,
            "use_smooth": smooth_flags,
        },
        "materials": materials,
        "material_slots": materials,
        "uv_layers": uv_layers,
    }


def _export_material(mat) -> dict[str, Any]:
    record: dict[str, Any] = {
        "name": mat.name,
        "diffuse_color": _vec(mat.diffuse_color, 4),
        "metallic": float(getattr(mat, "metallic", 0.0)),
        "roughness": float(getattr(mat, "roughness", 0.5)),
        "use_backface_culling": bool(getattr(mat, "use_backface_culling", False)),
        "blend_method": str(getattr(mat, "surface_render_method", getattr(mat, "blend_method", "DITHERED"))),
        "principled": {},
        "texture_refs": {},
        "textures": [],
    }
    try:
        tree = mat.node_tree
    except Exception:
        tree = None
    if tree is None:
        return record
    bsdf = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is not None:
        for sock_name, key in _PRINCIPLED_SCALARS:
            sock = bsdf.inputs.get(sock_name)
            if sock is not None:
                value = _socket_value(sock)
                if isinstance(value, float):
                    record["principled"][key] = value
        base = bsdf.inputs.get("Base Color")
        if base is not None:
            value = _socket_value(base)
            if isinstance(value, list):
                record["principled"]["base_color"] = value
        emission = bsdf.inputs.get("Emission Color") or bsdf.inputs.get("Emission")
        if emission is not None:
            value = _socket_value(emission)
            if isinstance(value, list):
                record["principled"]["emission_color"] = value
        # Record which image drives each Principled input (if any).
        refs = {}
        for sock in bsdf.inputs:
            image_name = _find_image_source(sock)
            if image_name:
                refs[sock.name] = image_name
        record["texture_refs"] = refs
    for node in tree.nodes:
        if node.type == "TEX_IMAGE" and getattr(node, "image", None) is not None:
            record["textures"].append(
                {
                    "node": node.name,
                    "image": node.image.name,
                    "projection": str(getattr(node, "projection", "FLAT")),
                    "extension": str(getattr(node, "extension", "REPEAT")),
                }
            )
    return record


def _export_image_bytes(img) -> bytes | None:
    try:
        packed = img.packed_file
    except Exception:
        packed = None
    if packed is not None:
        try:
            return bytes(packed.data)
        except Exception:
            pass
    filepath = bpy.path.abspath(img.filepath) if img.filepath else ""
    if filepath and os.path.isfile(filepath):
        try:
            with open(filepath, "rb") as fh:
                return fh.read()
        except OSError:
            pass
    # Unsaved painted/generated images: ask Blender to write a PNG copy.
    try:
        fd, tmp = tempfile.mkstemp(suffix=".png", prefix="sonder-img-", dir=_sonder_tempdir())
        os.close(fd)
        try:
            img.save_render(tmp)
            with open(tmp, "rb") as fh:
                return fh.read()
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    except Exception:
        return None


def _export_images(warn: Callable[[str], None]) -> tuple[list[dict[str, Any]], dict[str, bytes]]:
    images: list[dict[str, Any]] = []
    blobs: dict[str, bytes] = {}
    for img in bpy.data.images:
        if img.source in _SKIP_IMAGE_SOURCES or getattr(img, "type", "") in {"RENDER_RESULT", "COMPOSITING"}:
            continue
        if img.name in {"Render Result", "Viewer Node"}:
            continue
        data = _export_image_bytes(img)
        record: dict[str, Any] = {
            "name": img.name,
            "source": str(img.source),
            "filepath": str(img.filepath),
            "width": int(img.size[0]) if img.size else 0,
            "height": int(img.size[1]) if img.size else 0,
            "colorspace": str(getattr(img, "colorspace_settings", None).name) if getattr(img, "colorspace_settings", None) else "sRGB",
            "alpha_mode": str(getattr(img, "alpha_mode", "STRAIGHT")),
            "packed": bool(getattr(img, "packed_file", None) is not None),
            "blob_key": "",
        }
        if data:
            ext = os.path.splitext(img.filepath)[1].lower() if img.filepath else ".png"
            if ext not in {".png", ".jpg", ".jpeg", ".webp", ".exr", ".hdr", ".tif", ".tiff", ".bmp", ".tga"}:
                ext = ".png"
            digest = hashlib.sha256(data).hexdigest()[:12]
            key = f"textures/{_sanitize_key(os.path.splitext(img.name)[0])}_{digest}{ext}"
            blobs[key] = data
            record["blob_key"] = key
        else:
            warn(f"Image '{img.name}' has no readable pixels and is stored by reference only")
        images.append(record)
    return images, blobs


def _export_fcurve(fc) -> dict[str, Any]:
    keys = []
    for kp in fc.keyframe_points:
        keys.append([float(kp.co[0]), float(kp.co[1]), str(kp.interpolation)])
    return {
        "data_path": fc.data_path,
        "array_index": int(fc.array_index),
        "extrapolation": str(getattr(fc, "extrapolation", "CONSTANT")),
        "keys": keys,
    }


def _export_action(action) -> dict[str, Any]:
    slots = []
    try:
        layers = list(action.layers)
    except Exception:
        layers = []
    seen = set()
    for layer in layers:
        for strip in layer.strips:
            try:
                bags = list(strip.channelbags)
            except Exception:
                continue
            for bag in bags:
                if bag.as_pointer() in seen:
                    continue
                seen.add(bag.as_pointer())
                slot = bag.slot
                slots.append(
                    {
                        "identifier": str(getattr(slot, "identifier", "")),
                        "name": str(getattr(slot, "name_display", getattr(slot, "name", "Slot"))),
                        "target_id_type": str(getattr(slot, "target_id_type", "OBJECT")),
                        "fcurves": [_export_fcurve(fc) for fc in bag.fcurves],
                    }
                )
    if not slots:
        legacy = getattr(action, "fcurves", None)
        if legacy is not None and len(legacy):
            slots.append(
                {
                    "identifier": "Legacy",
                    "name": "Legacy",
                    "target_id_type": "OBJECT",
                    "fcurves": [_export_fcurve(fc) for fc in legacy],
                }
            )
    frame_range = [float(v) for v in getattr(action, "frame_range", (0.0, 0.0))]
    return {"name": action.name, "frame_range": frame_range, "slots": slots}


def _animation_binding(id_data) -> dict[str, str] | None:
    adt = getattr(id_data, "animation_data", None)
    action = getattr(adt, "action", None) if adt else None
    if action is None:
        return None
    slot = getattr(adt, "action_slot", None)
    return {
        "action": action.name,
        "slot": str(getattr(slot, "identifier", "")) if slot else "",
    }


def _export_physics(scene) -> dict[str, Any]:
    settings = getattr(scene, "sonder", None)
    world = getattr(settings, "world", None) if settings else None
    if world is None:
        return make_empty_project()["physics"]
    physics = {
        "world": {
            "gravity": _vec(world.gravity, 3),
            "ground_enabled": bool(world.ground_enabled),
            "ground_height": float(world.ground_height),
            "substeps": int(world.substeps),
            "iterations": int(world.iterations),
            "simulation_speed": float(world.simulation_speed),
            "bake_shape_keys": bool(world.bake_shape_keys),
            "bake_clear_animation": bool(world.bake_clear_animation),
            "max_soft_keys": int(getattr(world, "max_soft_keys", 120)),
            "quality_preset": str(world.quality_preset),
            "applied_tier": str(world.applied_tier),
        },
        "bodies": [],
        "constraints": [],
    }
    for obj in scene.objects:
        body = getattr(obj, "sonder", None)
        if body is None or not body.enabled:
            continue
        physics["bodies"].append(
            {
                "object": obj.name,
                "kind": str(body.kind),
                "shape": str(body.shape),
                "mass_mode": str(body.mass_mode),
                "mass": float(body.mass),
                "density": float(body.density),
                "friction": float(body.friction),
                "restitution": float(body.restitution),
                "linear_damping": float(body.linear_damping),
                "angular_damping": float(body.angular_damping),
                "use_gravity": bool(body.use_gravity),
                "initial_linear_velocity": _vec(body.initial_linear_velocity, 3),
                "initial_angular_velocity": _vec(body.initial_angular_velocity, 3),
                "soft_stiffness": float(body.soft_stiffness),
                "soft_damping": float(body.soft_damping),
                "soft_recovery": float(body.soft_recovery),
                "soft_volume_preserve": float(body.soft_volume_preserve),
                "soft_elasticity": float(body.soft_elasticity),
                "soft_friction": float(body.soft_friction),
                "max_soft_vertices": int(body.max_soft_vertices),
            }
        )
    if settings is not None:
        for item in settings.constraints:
            physics["constraints"].append(
                {
                    "name": str(item.name),
                    "enabled": bool(item.enabled),
                    "kind": str(item.kind),
                    "body_a": item.body_a.name if item.body_a is not None else "",
                    "body_b": item.body_b.name if item.body_b is not None else "",
                    "anchor_a": _vec(item.anchor_a, 3),
                    "anchor_b": _vec(item.anchor_b, 3),
                    "rest_length": float(item.rest_length),
                    "stiffness": float(item.stiffness),
                    "damping": float(item.damping),
                }
            )
    return physics


def _export_render(scene) -> dict[str, Any]:
    render = scene.render
    record: dict[str, Any] = {
        "engine": str(render.engine),
        "resolution_x": int(render.resolution_x),
        "resolution_y": int(render.resolution_y),
        "resolution_percentage": int(render.resolution_percentage),
        "fps": int(render.fps),
        "fps_base": float(render.fps_base),
        "film_transparent": bool(render.film_transparent),
        "file_format": str(getattr(render.image_settings, "file_format", "PNG")),
        "color_mode": str(getattr(render.image_settings, "color_mode", "RGBA")),
        "camera": scene.camera.name if scene.camera is not None else "",
    }
    view = scene.view_settings
    record["view"] = {
        "view_transform": str(getattr(view, "view_transform", "")),
        "look": str(getattr(view, "look", "")),
        "exposure": float(getattr(view, "exposure", 0.0)),
        "gamma": float(getattr(view, "gamma", 1.0)),
    }
    eevee = getattr(scene, "eevee", None)
    if eevee is not None:
        eevee_record = {}
        for key in (
            "taa_samples",
            "taa_render_samples",
            "use_taa_reprojection",
            "use_shadows",
            "shadow_pool_size",
            "shadow_resolution_scale",
            "shadow_ray_count",
            "shadow_step_count",
            "use_raytracing",
            "use_fast_gi",
        ):
            if hasattr(eevee, key):
                try:
                    eevee_record[key] = getattr(eevee, key)
                except Exception:
                    pass
        record["eevee"] = eevee_record
    world = scene.world
    if world is not None:
        record["world"] = {
            "name": world.name,
            "color": _vec(world.color, 3),
            "background": _world_background(world),
        }
    return record


def _world_background(world) -> dict[str, Any]:
    out: dict[str, Any] = {"color": [0.05, 0.05, 0.05], "strength": 1.0}
    try:
        tree = world.node_tree
    except Exception:
        tree = None
    if tree is None:
        return out
    background = next((n for n in tree.nodes if n.type == "BACKGROUND"), None)
    if background is None:
        return out
    color = _socket_value(background.inputs.get("Color"))
    strength = _socket_value(background.inputs.get("Strength"))
    if isinstance(color, list):
        out["color"] = color[:3]
    if isinstance(strength, float):
        out["strength"] = strength
    return out


def _export_object(obj, meshes_out: dict[str, dict[str, Any]], material_names: list[str]) -> dict[str, Any]:
    record: dict[str, Any] = {
        "name": obj.name,
        "type": obj.type,
        "data": obj.data.name if obj.data is not None else "",
        "parent": obj.parent.name if obj.parent is not None else "",
        "location": _vec(obj.location, 3),
        "rotation_mode": str(obj.rotation_mode),
        "rotation_euler": _vec(obj.rotation_euler, 3),
        "rotation_quaternion": _vec(obj.rotation_quaternion, 4),
        "scale": _vec(obj.scale, 3),
        "hide_render": bool(obj.hide_render),
        "hide_viewport": bool(getattr(obj, "hide_viewport", False)),
        "sonder_physics": bool(getattr(getattr(obj, "sonder", None), "enabled", False)),
    }
    if obj.type == "MESH" and obj.data is not None:
        mesh = obj.data
        if mesh.name not in meshes_out:
            meshes_out[mesh.name] = _export_mesh(mesh, material_names)
        record["mesh"] = mesh.name
        record["materials"] = [m.name if m else "" for m in mesh.materials]
        anim = _animation_binding(mesh)
        if anim:
            record["mesh_animation"] = anim
        keys = mesh.shape_keys
        if keys is not None:
            blocks = []
            for kb in keys.key_blocks:
                flat = [0.0] * (len(kb.data) * 3)
                try:
                    kb.data.foreach_get("co", flat)
                except Exception:
                    pass
                blocks.append({"name": kb.name, "value": float(kb.value), "co": [round(v, 6) for v in flat]})
            record["shape_keys"] = {
                "names": [kb.name for kb in keys.key_blocks],
                "values": [float(kb.value) for kb in keys.key_blocks],
                "blocks": blocks,
                "animation": _animation_binding(keys),
            }
    elif obj.type == "CAMERA" and obj.data is not None:
        cam = obj.data
        record["camera"] = {
            "name": cam.name,
            "type": str(cam.type),
            "lens": float(cam.lens),
            "sensor_width": float(cam.sensor_width),
            "sensor_height": float(cam.sensor_height),
            "clip_start": float(cam.clip_start),
            "clip_end": float(cam.clip_end),
            "ortho_scale": float(cam.ortho_scale),
        }
    elif obj.type == "LIGHT" and obj.data is not None:
        light = obj.data
        record["light"] = {
            "name": light.name,
            "type": str(light.type),
            "energy": float(light.energy),
            "color": _vec(light.color, 3),
            "use_shadow": bool(getattr(light, "use_shadow", True)),
            "size": float(getattr(light, "size", 1.0) or 1.0),
        }
    anim = _animation_binding(obj)
    if anim:
        record["animation"] = anim
    return record


def _export_scene(scene, material_names: list[str]) -> dict[str, Any]:
    meshes_out: dict[str, dict[str, Any]] = {}
    objects = [_export_object(obj, meshes_out, material_names) for obj in scene.objects]
    collections = []
    try:
        for coll in bpy.data.collections:
            collections.append({"name": coll.name, "objects": [o.name for o in coll.objects]})
    except Exception:
        collections = []
    render = _export_render(scene)
    return {
        "name": scene.name,
        "frame_start": int(scene.frame_start),
        "frame_end": int(scene.frame_end),
        "frame_current": int(scene.frame_current),
        "fps": int(scene.render.fps),
        "fps_base": float(scene.render.fps_base),
        "unit_system": str(scene.unit_settings.system),
        "unit_scale": float(scene.unit_settings.scale_length),
        "camera": scene.camera.name if scene.camera is not None else "",
        "objects": objects,
        "meshes": list(meshes_out.values()),
        "materials": [],  # filled after materials are gathered
        "images": [],
        "actions": [],
        "collections": collections,
        "render": render,
        "physics": _export_physics(scene),
        "animation_bindings": {
            "objects": [
                {"target": obj.name, **binding}
                for obj in scene.objects
                if (binding := _animation_binding(obj)) is not None
            ],
            "shape_keys": [
                {"target": obj.name, **binding}
                for obj in scene.objects
                if obj.type == "MESH"
                and obj.data is not None
                and obj.data.shape_keys is not None
                and (binding := _animation_binding(obj.data.shape_keys)) is not None
            ],
        },
    }


def build_project(project_name: str | None = None, warn: Callable[[str], None] | None = None) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Gather all scenes, geometry, materials, images, animation and physics."""
    warn = warn or (lambda _msg: None)
    context_scene = getattr(bpy.context, "scene", None)
    scenes = list(bpy.data.scenes)
    if context_scene is not None and context_scene in scenes:
        current = context_scene
    elif scenes:
        current = scenes[0]
    else:
        raise SndError("There is no scene to save")
    if project_name is None:
        if current.name and current.name != "Scene":
            project_name = current.name
        else:
            project_name = "Untitled"
    material_names: list[str] = []
    scene_records = [_export_scene(scene, material_names) for scene in scenes]
    materials = [_export_material(bpy.data.materials[name]) for name in material_names if name in bpy.data.materials]
    images, blobs = _export_images(warn)
    actions = [_export_action(action) for action in bpy.data.actions]
    for scene_record in scene_records:
        scene_record["materials"] = materials
        scene_record["images"] = images
        scene_record["actions"] = actions
    current_record = next((r for r in scene_records if r["name"] == current.name), scene_records[0])
    current_record = dict(current_record)
    current_record["frame_current"] = int(current.frame_current)

    project = {
        "format": SND_FORMAT,
        "format_version": SND_FORMAT_VERSION,
        "name": project_name,
        "metadata": {
            "app_version": SND_APP_VERSION,
            "engine_version": SND_ENGINE_VERSION,
            "generator": SND_GENERATOR,
            "created_utc": "",
            "saved_in": "blender",
        },
        "scene": current_record,
        "scenes": scene_records,
        "physics": current_record["physics"],
        "sonder": {
            "app": APP_NAME,
            "app_version": __version__,
            "engine_version": ENGINE_VERSION,
            "format_version": FORMAT_VERSION,
            "native_physics_api": 1,
        },
    }
    return project, blobs


# ---------------------------------------------------------------------------
# saving
# ---------------------------------------------------------------------------


def _temp_compat_blend(warn: Callable[[str], None]) -> bytes | None:
    """Write a compressed copy of the current scene without changing the open file."""
    fd, path = tempfile.mkstemp(prefix="sonder-compat-", suffix=".blend", dir=_sonder_tempdir())
    os.close(fd)
    try:
        result = bpy.ops.wm.save_as_mainfile(
            filepath=path,
            copy=True,
            compress=True,
            check_existing=False,
            relative_remap=False,
        )
        if "FINISHED" not in result:
            warn(f"Native compatibility scene was not written ({result})")
            return None
        if not os.path.isfile(path):
            warn("Native compatibility scene missing after save")
            return None
        with open(path, "rb") as fh:
            return fh.read()
    except Exception as exc:
        warn(f"Native compatibility scene failed: {exc}")
        return None
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def save_project(
    path: str,
    project_name: str | None = None,
    include_compat: bool = True,
    warn: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Save the current Blender state as a ``.snd`` file. Returns a summary."""
    warn = warn or (lambda _msg: None)
    path = os.path.abspath(path if path.lower().endswith(".snd") else path + ".snd")
    project, blobs = build_project(project_name=project_name, warn=warn)
    doc = SndDocument(project=project, blobs=blobs)
    if include_compat:
        doc.compat_blend = _temp_compat_blend(warn)
    written = doc.write(path)
    manifest = doc.manifest
    scene = getattr(bpy.context, "scene", None)
    if scene is not None:
        try:
            scene["sonder_snd_path"] = written
        except Exception:
            pass
    return {
        "path": written,
        "size": os.path.getsize(written),
        "has_compat_blend": manifest.get("compat_blend") is not None,
        "counts": manifest.get("counts", {}),
        "blob_count": len(blobs),
    }


# ---------------------------------------------------------------------------
# loading
# ---------------------------------------------------------------------------


def _cache_dir() -> str:
    base = os.path.join(_sonder_tempdir(), "sonder-cache")
    os.makedirs(base, exist_ok=True)
    return base


def _ensure_settings_defaults(scene) -> None:
    if getattr(scene, "sonder", None) is None:
        from .properties import register_properties

        try:
            register_properties()
        except Exception:
            pass


def _restore_images_from_blobs(doc: SndDocument, warn: Callable[[str], None]) -> None:
    images = doc.project.get("scene", {}).get("images", []) or []
    cache = _cache_dir()
    for record in images:
        if not isinstance(record, dict):
            continue
        blob_key = record.get("blob_key")
        if not blob_key or blob_key not in doc.blobs:
            continue
        name = record.get("name") or os.path.basename(blob_key)
        img = bpy.data.images.get(name)
        needs_reload = False
        if img is None:
            img = bpy.data.images.new(name=name, width=int(record.get("width") or 1), height=int(record.get("height") or 1), alpha=True)
            needs_reload = True
        elif getattr(img, "packed_file", None) is None:
            if not img.filepath or not os.path.isfile(bpy.path.abspath(img.filepath)):
                needs_reload = True
        if not needs_reload:
            if record.get("packed") and getattr(img, "packed_file", None) is None:
                try:
                    img.pack()
                except Exception:
                    pass
            continue
        ext = os.path.splitext(blob_key)[1] or ".png"
        safe = _sanitize_key(os.path.splitext(name)[0]) + ext
        target = os.path.join(cache, "blobs", safe)
        try:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as fh:
                fh.write(doc.blobs[blob_key])
            img.source = "FILE"
            img.filepath = target
            img.reload()
            if record.get("packed"):
                img.pack()
        except Exception as exc:
            warn(f"Could not restore texture '{name}': {exc}")


def _load_compat(doc: SndDocument, warn: Callable[[str], None]) -> bool:
    if not doc.compat_blend:
        return False
    path = os.path.join(_cache_dir(), "compat-open.blend")
    try:
        with open(path, "wb") as fh:
            fh.write(doc.compat_blend)
        try:
            bpy.ops.wm.open_mainfile(filepath=path, load_ui=True, use_scripts=False)
        except TypeError:
            bpy.ops.wm.open_mainfile(filepath=path)
    except Exception as exc:
        warn(f"Native scene could not be restored, rebuilding from project data: {exc}")
        return False
    _restore_images_from_blobs(doc, warn)
    scene = getattr(bpy.context, "scene", None)
    if scene is not None:
        _ensure_settings_defaults(scene)
    return True


# -- raw JSON import (no compat.blend available) ----------------------------


def _material_from_record(record: dict[str, Any], image_objects: dict[str, Any], cache: dict[str, Any]):
    mat = bpy.data.materials.get(record["name"]) or bpy.data.materials.new(record["name"])
    if "diffuse_color" in record:
        try:
            mat.diffuse_color = tuple(record["diffuse_color"])[:4]
        except Exception:
            pass
    mat.metallic = float(record.get("metallic", 0.0))
    mat.roughness = float(record.get("roughness", 0.5))
    mat.use_backface_culling = bool(record.get("use_backface_culling", False))
    try:
        mat.use_nodes = True
        tree = mat.node_tree
    except Exception:
        return mat
    bsdf = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    output = next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL"), None)
    if bsdf is None:
        bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    if output is None:
        output = tree.nodes.new("ShaderNodeOutputMaterial")
    try:
        if not any(link.from_node == bsdf and link.to_node == output for link in tree.links):
            tree.links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    except Exception:
        pass
    principled = record.get("principled") or {}
    for key, value in principled.items():
        if key == "base_color":
            sock = bsdf.inputs.get("Base Color")
        elif key == "emission_color":
            sock = bsdf.inputs.get("Emission Color") or bsdf.inputs.get("Emission")
        else:
            sock = None
            for name, k in _PRINCIPLED_SCALARS:
                if k == key:
                    sock = bsdf.inputs.get(name)
                    break
        if sock is None:
            continue
        try:
            if isinstance(value, list):
                sock.default_value = tuple(value) + (1.0,) if len(value) == 3 else tuple(value)
            else:
                sock.default_value = float(value)
        except Exception:
            pass
    # Reconnect image textures recorded on Principled inputs.
    for sock_name, image_name in (record.get("texture_refs") or {}).items():
        img = image_objects.get(image_name)
        if img is None:
            continue
        sock = bsdf.inputs.get(sock_name)
        if sock is None:
            continue
        try:
            tex = tree.nodes.new("ShaderNodeTexImage")
            tex.image = img
            if sock_name in {"Normal"}:
                nm = tree.nodes.new("ShaderNodeNormalMap")
                tree.links.new(tex.outputs["Color"], nm.inputs["Color"])
                tree.links.new(nm.outputs["Normal"], sock)
            else:
                tree.links.new(tex.outputs["Color"], sock)
        except Exception:
            pass
    return mat


def _image_from_records(doc: SndDocument, images: list[dict[str, Any]], warn: Callable[[str], None]) -> dict[str, Any]:
    out = {}
    cache = _cache_dir()
    for record in images:
        name = record.get("name")
        if not name or name in out:
            continue
        existing = bpy.data.images.get(name)
        if existing is not None:
            out[name] = existing
            continue
        blob_key = record.get("blob_key")
        if not blob_key or blob_key not in doc.blobs:
            continue
        ext = os.path.splitext(blob_key)[1] or ".png"
        target = os.path.join(cache, "blobs", _sanitize_key(os.path.splitext(name)[0]) + ext)
        try:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as fh:
                fh.write(doc.blobs[blob_key])
            img = bpy.data.images.load(target, check_existing=False)
            img.name = name
            img.colorspace_settings.name = record.get("colorspace", "sRGB")
            if record.get("packed"):
                try:
                    img.pack()
                except Exception:
                    pass
            out[name] = img
        except Exception as exc:
            warn(f"Could not load image '{name}': {exc}")
    return out


def _create_mesh(record: dict[str, Any], material_objects: dict[str, Any]):
    name = record["name"]
    old = bpy.data.meshes.get(name)
    if old is not None:
        old.name = name + ".snd-old"
    mesh = bpy.data.meshes.new(name)
    verts_flat = record.get("vertices", [])
    vertex_count = len(verts_flat) // 3
    verts = [(verts_flat[i * 3], verts_flat[i * 3 + 1], verts_flat[i * 3 + 2]) for i in range(vertex_count)]
    edges_flat = record.get("edges", [])
    edges = [(edges_flat[i], edges_flat[i + 1]) for i in range(0, len(edges_flat) - 1, 2)]
    poly = record.get("polygons", {})
    loop_verts = poly.get("vertices", [])
    loop_totals = poly.get("loop_total", [])
    faces = []
    cursor = 0
    for total in loop_totals:
        faces.append(tuple(loop_verts[cursor:cursor + total]))
        cursor += total
    try:
        mesh.from_pydata(verts, edges, faces)
    except Exception:
        # Some meshes carry edges that conflict with faces; geometry is what matters.
        mesh.from_pydata(verts, [], faces)
    mesh.update()
    try:
        mat_indices = poly.get("material_index", [])
        if len(mat_indices) == len(mesh.polygons) and len(mat_indices):
            mesh.polygons.foreach_set("material_index", mat_indices)
        smooth = poly.get("use_smooth", [])
        if len(smooth) == len(mesh.polygons) and len(smooth):
            mesh.polygons.foreach_set("use_smooth", [bool(v) for v in smooth])
    except Exception:
        pass
    for mat_name in record.get("materials", []) or []:
        mesh.materials.append(material_objects.get(mat_name) if mat_name else None)
    for layer_rec in record.get("uv_layers", []) or []:
        try:
            layer = mesh.uv_layers.new(name=layer_rec.get("name", "UVMap"))
            flat = layer_rec.get("uv", [])
            if len(flat) == len(layer.data) * 2:
                layer.data.foreach_set("uv", flat)
        except Exception:
            pass
    mesh.update()
    return mesh


def _apply_actions(records: list[dict[str, Any]], scene_record: dict[str, Any]) -> dict[str, Any]:
    from bpy_extras import anim_utils

    actions: dict[str, Any] = {}
    slots_by_action: dict[str, dict[str, Any]] = {}
    enum_items = {item.identifier: item.value for item in bpy.types.Keyframe.bl_rna.properties["interpolation"].enum_items}
    for record in records:
        existing = bpy.data.actions.get(record["name"])
        if existing is not None and len(existing.slots):
            # Already imported for another scene in the same project.
            actions[record["name"]] = existing
            slots_by_action[record["name"]] = {str(getattr(s, "identifier", "")): s for s in existing.slots}
            continue
        action = existing or bpy.data.actions.new(record["name"])
        actions[record["name"]] = action
        slots_by_action[record["name"]] = {}
        for slot_rec in record.get("slots", []) or []:
            try:
                slot = action.slots.new(slot_rec.get("target_id_type", "OBJECT"), slot_rec.get("name", "Slot"))
                slots_by_action[record["name"]][slot_rec.get("identifier", "")] = slot
                bag = anim_utils.action_ensure_channelbag_for_slot(action, slot)
            except Exception:
                continue
            for fc_rec in slot_rec.get("fcurves", []) or []:
                keys = fc_rec.get("keys", [])
                if not keys:
                    continue
                try:
                    fc = bag.fcurves.new(fc_rec["data_path"], index=int(fc_rec.get("array_index", 0)))
                    fc.keyframe_points.add(len(keys))
                    for idx, key in enumerate(keys):
                        kp = fc.keyframe_points[idx]
                        kp.co = (float(key[0]), float(key[1]))
                        kp.interpolation = key[2] if len(key) > 2 else "LINEAR"
                    try:
                        fc.extrapolation = fc_rec.get("extrapolation", "CONSTANT")
                    except Exception:
                        pass
                    fc.update()
                except Exception:
                    continue
    # Assign bindings.
    bindings = scene_record.get("animation_bindings", {}) or {}
    for binding in bindings.get("objects", []) or []:
        obj = bpy.data.objects.get(binding.get("target", ""))
        action = actions.get(binding.get("action", ""))
        if obj is None or action is None:
            continue
        try:
            obj.animation_data_create()
            obj.animation_data.action = action
            slot = slots_by_action.get(action.name, {}).get(binding.get("slot", ""))
            if slot is None and len(action.slots):
                slot = action.slots[0]
            if slot is not None:
                obj.animation_data.action_slot = slot
        except Exception:
            pass
    for binding in bindings.get("shape_keys", []) or []:
        obj = bpy.data.objects.get(binding.get("target", ""))
        action = actions.get(binding.get("action", ""))
        if obj is None or action is None or obj.type != "MESH" or obj.data is None:
            continue
        keys = obj.data.shape_keys
        if keys is None:
            continue
        try:
            keys.animation_data_create()
            keys.animation_data.action = action
            slot = slots_by_action.get(action.name, {}).get(binding.get("slot", ""))
            if slot is None and len(action.slots):
                slot = action.slots[0]
            if slot is not None:
                keys.animation_data.action_slot = slot
        except Exception:
            pass
    return actions


def _import_physics(scene, physics: dict[str, Any]) -> None:
    settings = getattr(scene, "sonder", None)
    if settings is None:
        return
    world_rec = physics.get("world", {}) or {}
    world = settings.world
    if world is not None:
        try:
            world.gravity = tuple(world_rec.get("gravity", (0.0, 0.0, -9.81)))[:3]
            world.ground_enabled = bool(world_rec.get("ground_enabled", True))
            world.ground_height = float(world_rec.get("ground_height", 0.0))
            world.substeps = int(world_rec.get("substeps", 4))
            world.iterations = int(world_rec.get("iterations", 8))
            world.simulation_speed = float(world_rec.get("simulation_speed", 1.0))
            world.bake_shape_keys = bool(world_rec.get("bake_shape_keys", True))
            world.bake_clear_animation = bool(world_rec.get("bake_clear_animation", True))
            world.max_soft_keys = int(world_rec.get("max_soft_keys", 120))
            world.quality_preset = str(world_rec.get("quality_preset", "AUTO"))
            world.applied_tier = str(world_rec.get("applied_tier", "BALANCED"))
        except Exception:
            pass
    for body_rec in physics.get("bodies", []) or []:
        obj = bpy.data.objects.get(body_rec.get("object", ""))
        body = getattr(obj, "sonder", None) if obj is not None else None
        if body is None:
            continue
        try:
            body.enabled = True
            body.kind = body_rec.get("kind", "RIGID")
            body.shape = body_rec.get("shape", "AUTO")
            body.mass_mode = body_rec.get("mass_mode", "DENSITY")
            body.mass = float(body_rec.get("mass", 1.0))
            body.density = float(body_rec.get("density", 1000.0))
            body.friction = float(body_rec.get("friction", 0.5))
            body.restitution = float(body_rec.get("restitution", 0.3))
            body.linear_damping = float(body_rec.get("linear_damping", 0.01))
            body.angular_damping = float(body_rec.get("angular_damping", 0.02))
            body.use_gravity = bool(body_rec.get("use_gravity", True))
            body.initial_linear_velocity = tuple(body_rec.get("initial_linear_velocity", (0, 0, 0)))[:3]
            body.initial_angular_velocity = tuple(body_rec.get("initial_angular_velocity", (0, 0, 0)))[:3]
            body.soft_stiffness = float(body_rec.get("soft_stiffness", 0.5))
            body.soft_damping = float(body_rec.get("soft_damping", 0.2))
            body.soft_recovery = float(body_rec.get("soft_recovery", 0.8))
            body.soft_volume_preserve = float(body_rec.get("soft_volume_preserve", 0.5))
            body.soft_elasticity = float(body_rec.get("soft_elasticity", 0.2))
            body.soft_friction = float(body_rec.get("soft_friction", 0.6))
            body.max_soft_vertices = int(body_rec.get("max_soft_vertices", 4000))
        except Exception:
            pass
    try:
        settings.constraints.clear()
    except Exception:
        pass
    for item_rec in physics.get("constraints", []) or []:
        try:
            item = settings.constraints.add()
            item.name = item_rec.get("name", "Constraint")
            item.enabled = bool(item_rec.get("enabled", True))
            item.kind = item_rec.get("kind", "DISTANCE")
            obj_a = bpy.data.objects.get(item_rec.get("body_a", ""))
            obj_b = bpy.data.objects.get(item_rec.get("body_b", "")) if item_rec.get("body_b") else None
            if obj_a is not None:
                item.body_a = obj_a
            if obj_b is not None:
                item.body_b = obj_b
            item.anchor_a = tuple(item_rec.get("anchor_a", (0, 0, 0)))[:3]
            item.anchor_b = tuple(item_rec.get("anchor_b", (0, 0, 1)))[:3]
            item.rest_length = float(item_rec.get("rest_length", -1.0))
            item.stiffness = float(item_rec.get("stiffness", 1.0))
            item.damping = float(item_rec.get("damping", 0.2))
        except Exception:
            pass


def _import_scene_record(doc: SndDocument, scene_record: dict[str, Any], warn: Callable[[str], None]):
    scene = bpy.data.scenes.get(scene_record.get("name", "Scene"))
    if scene is None:
        scene = bpy.data.scenes.new(scene_record.get("name", "Scene"))
    scene.frame_start = int(scene_record.get("frame_start", 1))
    scene.frame_end = int(scene_record.get("frame_end", 250))
    scene.frame_current = int(scene_record.get("frame_current", scene.frame_start))
    scene.frame_set(scene.frame_current)
    try:
        scene.unit_settings.system = scene_record.get("unit_system", "METRIC")
        scene.unit_settings.scale_length = float(scene_record.get("unit_scale", 1.0))
    except Exception:
        pass
    render_rec = scene_record.get("render", {}) or {}
    render = scene.render
    for key, attr in (
        ("engine", "engine"),
        ("resolution_x", "resolution_x"),
        ("resolution_y", "resolution_y"),
        ("resolution_percentage", "resolution_percentage"),
        ("fps", "fps"),
        ("fps_base", "fps_base"),
        ("film_transparent", "film_transparent"),
    ):
        if key in render_rec:
            try:
                setattr(render, attr, render_rec[key])
            except Exception:
                pass
    try:
        if render_rec.get("file_format"):
            render.image_settings.file_format = render_rec["file_format"]
        if render_rec.get("color_mode"):
            render.image_settings.color_mode = render_rec["color_mode"]
    except Exception:
        pass
    view_rec = render_rec.get("view", {}) or {}
    try:
        if view_rec.get("view_transform"):
            scene.view_settings.view_transform = view_rec["view_transform"]
        if view_rec.get("look"):
            scene.view_settings.look = view_rec["look"]
        scene.view_settings.exposure = float(view_rec.get("exposure", 0.0))
        scene.view_settings.gamma = float(view_rec.get("gamma", 1.0))
    except Exception:
        pass
    eevee_rec = render_rec.get("eevee", {}) or {}
    eevee = getattr(scene, "eevee", None)
    if eevee is not None:
        for key, value in eevee_rec.items():
            if hasattr(eevee, key):
                try:
                    setattr(eevee, key, value)
                except Exception:
                    pass
    world_rec = render_rec.get("world")
    if isinstance(world_rec, dict):
        world = scene.world or bpy.data.worlds.new(world_rec.get("name", "World"))
        scene.world = world
        try:
            world.color = tuple(world_rec.get("color", (0.05, 0.05, 0.05)))[:3]
            bg = world_rec.get("background") or {}
            world.use_nodes = True
            bg_node = next((n for n in world.node_tree.nodes if n.type == "BACKGROUND"), None)
            if bg_node is not None:
                bg_node.inputs["Color"].default_value = tuple(bg.get("color", (0.05, 0.05, 0.05)))[:3] + (1.0,)
                bg_node.inputs["Strength"].default_value = float(bg.get("strength", 1.0))
        except Exception:
            pass

    # Shared assets across scenes are cached on bpy.data by name.
    images = _image_from_records(doc, scene_record.get("images", []) or [], warn)
    material_objects: dict[str, Any] = {}
    for record in scene_record.get("materials", []) or []:
        try:
            material_objects[record["name"]] = _material_from_record(record, images, {})
        except Exception as exc:
            warn(f"Material '{record.get('name')}' skipped: {exc}")
    _apply_actions(scene_record.get("actions", []) or [], scene_record)

    mesh_objects: dict[str, Any] = {}
    for record in scene_record.get("meshes", []) or []:
        try:
            mesh_objects[record["name"]] = _create_mesh(record, material_objects)
        except Exception as exc:
            warn(f"Mesh '{record.get('name')}' skipped: {exc}")

    # Collections.
    base_collection = scene.collection
    coll_objects = {base_collection.name: base_collection}
    for coll_rec in scene_record.get("collections", []) or []:
        name = coll_rec.get("name", "")
        if not name or name in coll_objects:
            continue
        coll = bpy.data.collections.get(name) or bpy.data.collections.new(name)
        if coll.name not in scene.collection.children:
            try:
                scene.collection.children.link(coll)
            except Exception:
                pass
        coll_objects[name] = coll

    created: dict[str, Any] = {}
    for record in scene_record.get("objects", []) or []:
        name = record.get("name", "Object")
        old = bpy.data.objects.get(name)
        if old is not None:
            old.name = name + ".snd-old"
        obj_type = record.get("type", "EMPTY")
        obj = None
        try:
            if obj_type == "MESH":
                mesh = mesh_objects.get(record.get("mesh", ""))
                if mesh is None:
                    continue
                obj = bpy.data.objects.new(name, mesh)
            elif obj_type == "CAMERA":
                cam_rec = record.get("camera", {}) or {}
                cam = bpy.data.cameras.new(cam_rec.get("name", name))
                cam.type = cam_rec.get("type", "PERSP")
                cam.lens = float(cam_rec.get("lens", 50.0))
                cam.sensor_width = float(cam_rec.get("sensor_width", 36.0))
                cam.sensor_height = float(cam_rec.get("sensor_height", 24.0))
                cam.clip_start = float(cam_rec.get("clip_start", 0.1))
                cam.clip_end = float(cam_rec.get("clip_end", 1000.0))
                cam.ortho_scale = float(cam_rec.get("ortho_scale", 6.0))
                obj = bpy.data.objects.new(name, cam)
            elif obj_type == "LIGHT":
                light_rec = record.get("light", {}) or {}
                light = bpy.data.lights.new(light_rec.get("name", name), light_rec.get("type", "POINT"))
                light.energy = float(light_rec.get("energy", 1000.0))
                light.color = tuple(light_rec.get("color", (1.0, 1.0, 1.0)))[:3]
                if hasattr(light, "use_shadow"):
                    light.use_shadow = bool(light_rec.get("use_shadow", True))
                if hasattr(light, "size"):
                    try:
                        light.size = float(light_rec.get("size", 1.0))
                    except Exception:
                        pass
                obj = bpy.data.objects.new(name, light)
            else:
                obj = bpy.data.objects.new(name, None)
                obj.empty_display_size = 0.25
            base_collection.objects.link(obj)
            created[name] = obj
        except Exception as exc:
            warn(f"Object '{name}' skipped: {exc}")

    # Parents and transforms (second pass so parents always exist).
    for record in scene_record.get("objects", []) or []:
        obj = created.get(record.get("name", ""))
        if obj is None:
            continue
        parent_name = record.get("parent", "")
        if parent_name and parent_name in created and created[parent_name] is not obj:
            obj.parent = created[parent_name]
        obj.location = tuple(record.get("location", (0, 0, 0)))[:3]
        obj.rotation_mode = record.get("rotation_mode", "XYZ")
        try:
            obj.rotation_euler = tuple(record.get("rotation_euler", (0, 0, 0)))[:3]
            obj.rotation_quaternion = tuple(record.get("rotation_quaternion", (1, 0, 0, 0)))[:4]
        except Exception:
            pass
        obj.scale = tuple(record.get("scale", (1, 1, 1)))[:3]
        obj.hide_render = bool(record.get("hide_render", False))
        try:
            obj.hide_viewport = bool(record.get("hide_viewport", False))
        except Exception:
            pass
        # Shape key blocks with coordinates (animation is bound after creation).
        shape_rec = record.get("shape_keys")
        if shape_rec and obj.type == "MESH":
            try:
                blocks = shape_rec.get("blocks", []) or []
                names = shape_rec.get("names", []) or [b.get("name", "") for b in blocks]
                values = shape_rec.get("values", []) or [b.get("value", 0.0) for b in blocks]
                if obj.data.shape_keys is None and (len(blocks) > 1 or len(names) > 1):
                    obj.shape_key_add(name=blocks[0].get("name", "Basis") if blocks else "Basis", from_mix=False)
                    for idx in range(1, max(len(blocks), len(names))):
                        block = blocks[idx] if idx < len(blocks) else {}
                        kb = obj.shape_key_add(name=block.get("name", names[idx] if idx < len(names) else f"Key {idx}"), from_mix=False)
                        co = block.get("co", [])
                        if len(co) == len(kb.data) * 3:
                            kb.data.foreach_set("co", co)
                if obj.data.shape_keys is not None:
                    for idx, kb in enumerate(obj.data.shape_keys.key_blocks):
                        if idx < len(blocks):
                            block = blocks[idx]
                            co = block.get("co", [])
                            if len(co) == len(kb.data) * 3:
                                kb.data.foreach_set("co", co)
                        if idx < len(values):
                            kb.value = float(values[idx])
                    obj.data.update()
            except Exception:
                pass

    # Post-bind actions that may have been created before objects existed.
    # (_apply_actions was run before object creation for actions datablocks; here
    # we only need animation targets, so run a binding-only pass.)
    _bind_animation(scene_record, scene)
    camera_name = scene_record.get("camera", "")
    if camera_name and camera_name in created:
        scene.camera = created[camera_name]
    _import_physics(scene, scene_record.get("physics", {}) or {})
    return scene


def _bind_animation(scene_record: dict[str, Any], scene) -> None:
    bindings = scene_record.get("animation_bindings", {}) or {}
    for binding in bindings.get("objects", []) or []:
        obj = bpy.data.objects.get(binding.get("target", ""))
        action = bpy.data.actions.get(binding.get("action", ""))
        if obj is None or action is None:
            continue
        try:
            obj.animation_data_create()
            obj.animation_data.action = action
            slot = None
            for s in action.slots:
                if getattr(s, "identifier", "") == binding.get("slot", ""):
                    slot = s
                    break
            if slot is None and len(action.slots):
                slot = action.slots[0]
            if slot is not None:
                obj.animation_data.action_slot = slot
        except Exception:
            pass
    for binding in bindings.get("shape_keys", []) or []:
        obj = bpy.data.objects.get(binding.get("target", ""))
        action = bpy.data.actions.get(binding.get("action", ""))
        if obj is None or action is None or obj.type != "MESH" or obj.data is None:
            continue
        keys = obj.data.shape_keys
        if keys is None:
            continue
        try:
            keys.animation_data_create()
            keys.animation_data.action = action
            slot = None
            for s in action.slots:
                if getattr(s, "identifier", "") == binding.get("slot", ""):
                    slot = s
                    break
            if slot is None and len(action.slots):
                slot = action.slots[0]
            if slot is not None:
                keys.animation_data.action_slot = slot
        except Exception:
            pass


def _import_raw(doc: SndDocument, warn: Callable[[str], None]):
    try:
        bpy.ops.wm.read_factory_settings(use_empty=True)
    except Exception as exc:
        warn(f"Could not reset scene before rebuilding project: {exc}")
    scenes_records = [r for r in (doc.project.get("scenes") or []) if isinstance(r, dict)]
    scene_record = doc.project.get("scene")
    if not isinstance(scene_record, dict):
        if scenes_records:
            scene_record = scenes_records[0]
        else:
            raise SndError("Project has no scene data")
    # Import the selected scene first, then any additional scenes.
    ordered = [scene_record] + [r for r in scenes_records if r is not scene_record and r.get("name") != scene_record.get("name")]
    first_scene = None
    for idx, record in enumerate(ordered):
        scene = _import_scene_record(doc, record, warn)
        if idx == 0:
            first_scene = scene
    if first_scene is not None:
        try:
            bpy.context.window.scene = first_scene
        except Exception:
            pass
        try:
            first_scene.frame_set(int(scene_record.get("frame_current", first_scene.frame_start)))
            if (scene_record.get("render", {}) or {}).get("engine"):
                first_scene.render.engine = scene_record["render"]["engine"]
        except Exception:
            pass
        return first_scene
    return None


def load_project(
    path: str,
    warn: Callable[[str], None] | None = None,
    restore_compat: bool = True,
) -> dict[str, Any]:
    """Load a `.snd` project, preferring the full-fidelity native scene copy."""
    warn = warn or (lambda _msg: None)
    path = os.path.abspath(path)
    doc = SndDocument.read(path)
    warnings: list[str] = []
    local_warn = lambda msg: (warnings.append(msg), warn(msg))
    restored_native = False
    scene = None
    if restore_compat and doc.compat_blend:
        restored_native = _load_compat(doc, local_warn)
    if not restored_native:
        scene = _import_raw(doc, local_warn)
    if scene is None:
        scene = getattr(bpy.context, "scene", None)
    if scene is not None:
        _ensure_settings_defaults(scene)
        try:
            scene["sonder_snd_path"] = path
        except Exception:
            pass
    return {
        "path": path,
        "native": restored_native,
        "warnings": warnings,
        "manifest": doc.manifest,
        "counts": doc.manifest.get("counts", {}),
    }


def export_blend_copy(path: str) -> str:
    """Write the current scene as a regular `.blend` copy without leaving Sonder."""
    path = os.path.abspath(path if path.lower().endswith(".blend") else path + ".blend")
    result = bpy.ops.wm.save_as_mainfile(
        filepath=path,
        copy=True,
        compress=True,
        check_existing=False,
        relative_remap=False,
    )
    if "FINISHED" not in result:
        raise SndError(f"Blender did not save the copy ({result})")
    return path


def current_snd_path() -> str:
    scene = getattr(bpy.context, "scene", None)
    if scene is None:
        return ""
    try:
        return str(scene.get("sonder_snd_path", "") or "")
    except Exception:
        return ""
