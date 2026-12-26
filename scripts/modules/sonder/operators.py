# SPDX-FileCopyrightText: 2026 MonoCross Studios
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Operators for Sonder projects, native physics, rendering and diagnostics."""

from __future__ import annotations

import math
import os
import traceback

import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, StringProperty
from bpy.types import Operator
from mathutils import Vector

from . import APP_NAME, __version__
from . import blender_io, branding, render
from .native import NativeUnavailable
from .physics import Simulation, preview_active, stop_preview, setup_selection, _PREVIEW_STATE
from .snd import SndCorruptError, SndError, SndVersionError


def _report_error(op, prefix: str, exc: BaseException) -> None:
    print(f"[Sonder] {prefix}: {exc}")
    traceback.print_exc()
    try:
        op.report({"ERROR"}, f"{prefix}: {exc}")
    except Exception:
        pass


def _push_undo(message: str) -> None:
    try:
        bpy.ops.ed.undo_push(message=message)
    except Exception:
        pass


def _mesh_from_data(name: str, verts, faces, location=(0, 0, 0)):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    return obj


def _make_material(name: str, color, metallic: float = 0.0, roughness: float = 0.5):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*color, 1.0)
    mat.metallic = metallic
    mat.roughness = roughness
    try:
        mat.use_nodes = True
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None:
            bsdf.inputs["Base Color"].default_value = (*color, 1.0)
            bsdf.inputs["Metallic"].default_value = metallic
            bsdf.inputs["Roughness"].default_value = roughness
    except Exception:
        pass
    return mat


_ICO_VERTS = (
    (0.0, 0.0, -1.0),
    (0.0, 0.0, 1.0),
    (0.894427, 0.0, -0.447214),
    (-0.894427, 0.0, -0.447214),
    (0.276393, 0.850651, -0.447214),
    (-0.276393, 0.850651, -0.447214),
    (-0.276393, -0.850651, -0.447214),
    (0.276393, -0.850651, -0.447214),
    (0.723607, 0.525731, 0.447214),
    (-0.723607, 0.525731, 0.447214),
    (-0.723607, -0.525731, 0.447214),
    (0.723607, -0.525731, 0.447214),
)
_ICO_FACES = (
    (0, 2, 4), (0, 4, 5), (0, 5, 3), (0, 3, 6), (0, 6, 7), (0, 7, 2),
    (1, 8, 11), (1, 11, 12), (1, 12, 13), (1, 13, 9), (1, 9, 10), (1, 10, 8),
    (2, 7, 11), (2, 11, 8), (2, 8, 4), (3, 5, 9), (3, 9, 13), (3, 13, 12),
    (3, 12, 6), (4, 8, 1), (5, 4, 1), (6, 12, 10), (6, 10, 7), (7, 10, 9),
    (7, 9, 11), (8, 10, 12), (8, 12, 11), (9, 5, 11), (5, 6, 10), (5, 10, 9),
)
_ICO_FACES_FIXED = (
    (0, 2, 4), (0, 4, 5), (0, 5, 3), (0, 3, 6), (0, 6, 7), (0, 7, 2),
    (1, 8, 11), (1, 11, 12), (1, 12, 13), (1, 13, 9), (1, 9, 10), (1, 10, 8),
    (2, 11, 7), (2, 8, 11), (2, 4, 8), (3, 9, 5), (3, 13, 9), (3, 12, 13),
    (3, 6, 12), (4, 1, 8), (5, 4, 1), (6, 10, 12), (6, 7, 10), (7, 9, 10),
    (7, 11, 9), (8, 10, 12), (8, 12, 11), (9, 11, 5), (5, 10, 6), (5, 9, 10),
)
_CUBE_VERTS = (
    (-0.5, -0.5, -0.5), (0.5, -0.5, -0.5), (0.5, 0.5, -0.5), (-0.5, 0.5, -0.5),
    (-0.5, -0.5, 0.5), (0.5, -0.5, 0.5), (0.5, 0.5, 0.5), (-0.5, 0.5, 0.5),
)
_CUBE_FACES = (
    (0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
    (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7),
)


def _build_starter_scene(scene) -> None:
    """Populate a fresh scene with a small ready-to-simulate Sonder setup."""
    try:
        scene.render.engine = "BLENDER_EEVEE"
    except Exception:
        pass
    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720
    scene.frame_start = 1
    scene.frame_end = 120
    scene.frame_set(1)
    scene.name = "Sonder Scene"

    world = scene.world or bpy.data.worlds.new("Sonder World")
    scene.world = world
    try:
        world.use_nodes = True
        bg = next((n for n in world.node_tree.nodes if n.type == "BACKGROUND"), None)
        if bg is not None:
            bg.inputs["Color"].default_value = (0.012, 0.018, 0.025, 1.0)
            bg.inputs["Strength"].default_value = 0.6
    except Exception:
        pass

    dark = _make_material("Sonder Ground", (0.045, 0.055, 0.07), 0.1, 0.55)
    orange = _make_material("Sonder Accent", (1.0, 0.24, 0.03), 0.25, 0.28)
    teal = _make_material("Sonder Steel", (0.10, 0.42, 0.55), 0.7, 0.25)
    soft_mat = _make_material("Sonder Soft", (0.88, 0.32, 0.16), 0.0, 0.45)

    ground = _mesh_from_data(
        "Ground",
        [(-8, -8, 0), (8, -8, 0), (8, 8, 0), (-8, 8, 0)],
        [(0, 1, 2, 3)],
        (0, 0, 0),
    )
    ground.data.materials.append(dark)
    scene.collection.objects.link(ground)

    cube = _mesh_from_data("Sonder Cube", _CUBE_VERTS, _CUBE_FACES, (0.0, 0.0, 1.5))
    cube.data.materials.append(orange)
    scene.collection.objects.link(cube)
    cube.sonder.enabled = True
    cube.sonder.kind = "RIGID"
    cube.sonder.shape = "BOX"
    cube.sonder.density = 400.0
    cube.sonder.restitution = 0.32
    cube.sonder.friction = 0.55

    sphere_radius = 0.42
    ico_verts = [(x * sphere_radius, y * sphere_radius, z * sphere_radius) for x, y, z in _ICO_VERTS]
    ball = _mesh_from_data("Sonder Ball", ico_verts, _ICO_FACES_FIXED, (1.35, 0.0, 2.9))
    ball.data.materials.append(teal)
    scene.collection.objects.link(ball)
    ball.sonder.enabled = True
    ball.sonder.kind = "RIGID"
    ball.sonder.shape = "SPHERE"
    ball.sonder.density = 550.0
    ball.sonder.restitution = 0.62
    ball.sonder.friction = 0.4

    soft_verts = [(x * 0.55, y * 0.55, z * 0.55) for x, y, z in _ICO_VERTS]
    soft = _mesh_from_data("Sonder Soft Body", soft_verts, _ICO_FACES_FIXED, (-1.25, 0.25, 3.4))
    soft.data.materials.append(soft_mat)
    scene.collection.objects.link(soft)
    soft.sonder.enabled = True
    soft.sonder.kind = "SOFT"
    soft.sonder.density = 350.0
    soft.sonder.soft_stiffness = 0.6
    soft.sonder.soft_damping = 0.25
    soft.sonder.soft_recovery = 0.85
    soft.sonder.soft_volume_preserve = 0.6

    cam_data = bpy.data.cameras.new("Sonder Camera")
    cam_data.lens = 42.0
    cam = bpy.data.objects.new("Sonder Camera", cam_data)
    cam.location = (6.2, -6.8, 4.4)
    direction = Vector((0.0, 0.0, 1.2)) - cam.location
    cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(cam)
    scene.camera = cam

    light_data = bpy.data.lights.new("Sonder Key", "SUN")
    light_data.energy = 3.2
    light_data.color = (1.0, 0.93, 0.85)
    light = bpy.data.objects.new("Sonder Key", light_data)
    light.location = (3.0, -4.0, 7.0)
    light.rotation_euler = (Vector((0, 0, 1.0)) - light.location).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(light)

    try:
        fill_data = bpy.data.lights.new("Sonder Rim", "AREA")
        fill_data.energy = 180.0
        fill_data.color = (0.55, 0.72, 1.0)
        fill_data.size = 4.0
        fill = bpy.data.objects.new("Sonder Rim", fill_data)
        fill.location = (-4.0, 3.5, 4.0)
        fill.rotation_euler = (Vector((0, 0, 1.4)) - fill.location).to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(fill)
    except Exception:
        pass

    try:
        scene.sonder.world.ground_enabled = True
        scene.sonder.world.ground_height = 0.0
        scene.sonder.world.quality_preset = "AUTO"
        scene["sonder_snd_path"] = ""
        render.apply_from_scene(scene)
    except Exception:
        pass


class SONDER_OT_new_project(Operator):
    bl_idname = "sonder.new_project"
    bl_label = "New Sonder Project"
    bl_description = "Start a new .snd project with a ready-to-simulate Sonder starter scene"
    bl_options = {"REGISTER"}

    def execute(self, context):
        try:
            if preview_active():
                stop_preview(restore=True)
            bpy.ops.wm.read_factory_settings(use_empty=True)
            scene = context.scene or (bpy.data.scenes[0] if bpy.data.scenes else bpy.data.scenes.new("Scene"))
            if context.window is not None:
                try:
                    context.window.scene = scene
                except Exception:
                    pass
            _build_starter_scene(scene)
            self.report({"INFO"}, "New Sonder project created — save it as a .snd file")
            return {"FINISHED"}
        except Exception as exc:
            _report_error(self, "Could not create Sonder project", exc)
            return {"CANCELLED"}


class SONDER_OT_open_project(Operator):
    bl_idname = "sonder.open_project"
    bl_label = "Open Sonder Project"
    bl_description = "Open a Sonder .snd project"
    bl_options = {"REGISTER"}

    filepath: StringProperty(name="File Path", subtype="FILE_PATH")
    filter_glob: StringProperty(default="*.snd", options={"HIDDEN"})

    def invoke(self, context, event):
        if preview_active():
            stop_preview(restore=True)
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        if not self.filepath:
            self.report({"ERROR"}, "No project selected")
            return {"CANCELLED"}
        warnings: list[str] = []

        def warn(msg):
            warnings.append(msg)
            print(f"[Sonder] {msg}")

        try:
            result = blender_io.load_project(self.filepath, warn=warn)
        except (SndVersionError, SndCorruptError, SndError, OSError) as exc:
            _report_error(self, "Could not open Sonder project", exc)
            return {"CANCELLED"}
        except Exception as exc:
            _report_error(self, "Unexpected error opening project", exc)
            return {"CANCELLED"}
        how = "native scene" if result.get("native") else "project data"
        self.report({"INFO"}, f"Opened {os.path.basename(result['path'])} ({how})")
        return {"FINISHED"}


class SONDER_OT_save_project(Operator):
    bl_idname = "sonder.save_project"
    bl_label = "Save Sonder Project"
    bl_description = "Save the current scene to its .snd project (Save As if not saved yet)"
    bl_options = {"REGISTER"}

    filepath: StringProperty(name="File Path", subtype="FILE_PATH", options={"HIDDEN"})
    # Accepted so the Ctrl+S keymap entry (which carries this engine option)
    # resolves cleanly against the Sonder save operator.
    show_save_modified_images_dialog: BoolProperty(
        name="Show Save Modified Images Dialog", default=False, options={"HIDDEN"}
    )

    def invoke(self, context, event):
        path = blender_io.current_snd_path()
        if not path:
            return bpy.ops.sonder.save_project_as("INVOKE_DEFAULT")
        self.filepath = path
        return self.execute(context)

    def execute(self, context):
        path = self.filepath or blender_io.current_snd_path()
        if not path:
            self.report({"ERROR"}, "No project path set")
            return {"CANCELLED"}
        project_name = os.path.splitext(os.path.basename(path))[0]
        warnings: list[str] = []

        def warn(msg):
            warnings.append(msg)
            print(f"[Sonder] {msg}")

        try:
            summary = blender_io.save_project(path, project_name=project_name, warn=warn)
        except Exception as exc:
            _report_error(self, "Could not save Sonder project", exc)
            return {"CANCELLED"}
        size_mb = summary["size"] / (1024 * 1024)
        native = " with native scene" if summary.get("has_compat_blend") else ""
        self.report({"INFO"}, f"Saved {os.path.basename(summary['path'])} ({size_mb:.1f} MB{native})")
        return {"FINISHED"}


class SONDER_OT_save_project_as(Operator):
    bl_idname = "sonder.save_project_as"
    bl_label = "Save Sonder Project As"
    bl_description = "Save the current scene as a new .snd project"
    bl_options = {"REGISTER"}

    filepath: StringProperty(name="File Path", subtype="FILE_PATH")
    filter_glob: StringProperty(default="*.snd", options={"HIDDEN"})
    show_save_modified_images_dialog: BoolProperty(
        name="Show Save Modified Images Dialog", default=False, options={"HIDDEN"}
    )

    def invoke(self, context, event):
        current = blender_io.current_snd_path()
        if current and not self.filepath:
            self.filepath = current
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        if not self.filepath:
            self.report({"ERROR"}, "No file path given")
            return {"CANCELLED"}
        path = self.filepath
        if not path.lower().endswith(".snd"):
            path += ".snd"
        project_name = os.path.splitext(os.path.basename(path))[0]
        warnings: list[str] = []

        def warn(msg):
            warnings.append(msg)
            print(f"[Sonder] {msg}")

        try:
            summary = blender_io.save_project(path, project_name=project_name, warn=warn)
        except Exception as exc:
            _report_error(self, "Could not save Sonder project", exc)
            return {"CANCELLED"}
        self.filepath = summary["path"]
        size_mb = summary["size"] / (1024 * 1024)
        self.report({"INFO"}, f"Saved {os.path.basename(summary['path'])} ({size_mb:.1f} MB)")
        return {"FINISHED"}


class SONDER_OT_export_blend(Operator):
    bl_idname = "sonder.export_blend"
    bl_label = "Export .blend Copy"
    bl_description = "Write a standard .blend copy, keeping this project as the active .snd"
    bl_options = {"REGISTER"}

    filepath: StringProperty(name="File Path", subtype="FILE_PATH")
    filter_glob: StringProperty(default="*.blend", options={"HIDDEN"})

    def invoke(self, context, event):
        if not self.filepath:
            path = blender_io.current_snd_path()
            if path and path.lower().endswith(".snd"):
                self.filepath = path[:-4] + ".blend"
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        if not self.filepath:
            self.report({"ERROR"}, "No file path given")
            return {"CANCELLED"}
        try:
            path = blender_io.export_blend_copy(self.filepath)
        except Exception as exc:
            _report_error(self, "Could not export .blend", exc)
            return {"CANCELLED"}
        self.report({"INFO"}, f"Exported {os.path.basename(path)}")
        return {"FINISHED"}


class SONDER_OT_apply_preset(Operator):
    bl_idname = "sonder.apply_preset"
    bl_label = "Apply Physics Preset"
    bl_description = "Configure the selected mesh objects as Sonder rigid/soft bodies"
    bl_options = {"REGISTER", "UNDO"}

    preset: EnumProperty(
        name="Preset",
        items=[
            ("RIGID_BOX", "Rigid Box", "Dynamic rigid body with an oriented box collider"),
            ("RIGID_SPHERE", "Rigid Sphere", "Dynamic rigid body with a sphere collider"),
            ("STATIC", "Static Collider", "Immovable rigid collider"),
            ("SOFT", "Soft Body", "Deformable shape-matching body"),
            ("BOUNCE", "Bouncy", "Low friction, high restitution rigid body"),
            ("HEAVY", "Heavy Metal", "Dense steel-like rigid body (7800 kg/m³)"),
            ("DISABLE", "Disable", "Turn Sonder physics off for the selection"),
        ],
        default="RIGID_BOX",
    )

    def execute(self, context):
        objects = list(context.selected_objects) or ([context.active_object] if context.active_object else [])
        if not objects:
            self.report({"WARNING"}, "Select a mesh object first")
            return {"CANCELLED"}
        count = setup_selection(context.scene, objects, self.preset)
        if not count:
            self.report({"WARNING"}, "No mesh objects in the selection")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Applied {self.preset.replace('_', ' ').title()} to {count} object(s)")
        return {"FINISHED"}


class SONDER_OT_apply_render_profile(Operator):
    bl_idname = "sonder.apply_render_profile"
    bl_label = "Apply Sonder Render Profile"
    bl_description = "Apply the active quality tier to EEVEE, colour management and physics accuracy"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        try:
            report = render.apply_from_scene(context.scene)
        except Exception as exc:
            _report_error(self, "Could not apply render profile", exc)
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            f"Sonder {report['tier']} profile applied ({len(report['applied'])} settings)",
        )
        return {"FINISHED"}


class SONDER_OT_bake_physics(Operator):
    bl_idname = "sonder.bake_physics"
    bl_label = "Bake Sonder Physics"
    bl_description = "Simulate the frame range in libsonder_core and bake keyframes / shape keys"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        if preview_active():
            stop_preview(restore=True)
        scene = context.scene
        warnings: list[str] = []

        def warn(msg):
            warnings.append(msg)
            print(f"[Sonder] {msg}")

        sim = None
        try:
            sim = Simulation(scene, warn=warn)
            _push_undo("Bake Sonder Physics")
            stats = sim.bake()
        except NativeUnavailable as exc:
            _report_error(self, "Sonder native core unavailable", exc)
            return {"CANCELLED"}
        except Exception as exc:
            _report_error(self, "Physics bake failed", exc)
            return {"CANCELLED"}
        finally:
            if sim is not None:
                sim.close()
        try:
            scene.frame_set(scene.frame_current)
            context.view_layer.update()
        except Exception:
            pass
        msg = (
            f"Baked {stats['frames']} frames: {stats['rigid_bodies']} rigid, "
            f"{stats['soft_bodies']} soft ({stats['soft_keys']} shape keys)"
        )
        if warnings:
            msg += f" — {len(warnings)} warning(s), see console"
        self.report({"INFO"}, msg)
        return {"FINISHED"}


class SONDER_OT_physics_preview(Operator):
    bl_idname = "sonder.physics_preview"
    bl_label = "Live Physics Preview"
    bl_description = "Simulate in the viewport without keyframes (stops at the end frame)"
    bl_options = {"REGISTER"}

    _timer = None
    _sim = None
    _frame = 0
    _warnings = None

    def invoke(self, context, event):
        if preview_active():
            stop_preview(restore=True)
            self.report({"INFO"}, "Preview stopped and original pose restored")
            return {"CANCELLED"}
        if context.window is None or context.screen is None:
            self.report({"ERROR"}, "No window available for preview")
            return {"CANCELLED"}
        scene = context.scene
        self._warnings = []

        def warn(msg):
            self._warnings.append(msg)
            print(f"[Sonder] {msg}")

        sim = None
        try:
            sim = Simulation(scene, warn=warn)
            sim.begin_preview()
        except NativeUnavailable as exc:
            if sim is not None:
                sim.close()
            _report_error(self, "Sonder native core unavailable", exc)
            return {"CANCELLED"}
        except Exception as exc:
            if sim is not None:
                try:
                    sim.end_preview()
                    sim.close(restore_preview=False)
                except Exception:
                    pass
            _report_error(self, "Could not start physics preview", exc)
            return {"CANCELLED"}
        if not sim.rigids and not sim.softs:
            sim.close()
            self.report({"WARNING"}, "No enabled Sonder physics bodies in this scene")
            return {"CANCELLED"}
        fps = float(scene.render.fps or 24) / float(scene.render.fps_base or 1.0)
        interval = 1.0 / max(1.0, min(fps, 60.0))
        self._sim = sim
        self._frame = int(scene.frame_start)
        self._timer = context.window_manager.event_timer_add(interval, window=context.window)
        _PREVIEW_STATE.update({"sim": sim, "running": True, "start": self._frame, "end": int(scene.frame_end)})
        context.window_manager.modal_handler_add(self)
        self.report({"INFO"}, "Preview running — press Esc or Stop Preview to restore")
        return {"RUNNING_MODAL"}

    def _tag_redraw(self, context):
        try:
            for area in context.screen.areas:
                area.tag_redraw()
        except Exception:
            pass

    def _finish(self, context, restore: bool):
        if self._timer is not None:
            try:
                context.window_manager.event_timer_remove(self._timer)
            except Exception:
                pass
            self._timer = None
        if restore:
            if self._sim is not None:
                try:
                    self._sim.end_preview()
                    self._sim.close(restore_preview=False)
                except Exception:
                    pass
            self._sim = None
            _PREVIEW_STATE.update({"sim": None, "running": False})
        else:
            # Keep the simulation alive with its final pose visible.  The Stop
            # Preview operator (or starting a new preview / bake) restores it.
            if self._sim is not None:
                _PREVIEW_STATE.update({"sim": self._sim, "running": False})
            self._sim = None
        self._tag_redraw(context)

    def modal(self, context, event):
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            self._finish(context, restore=True)
            self.report({"INFO"}, "Preview cancelled")
            return {"CANCELLED"}
        if event.type == "TIMER":
            sim = self._sim
            if sim is None or sim.world is None:
                self._finish(context, restore=True)
                return {"CANCELLED"}
            try:
                sim.world.step(sim.dt)
                sim._apply_live()
            except Exception as exc:
                self._finish(context, restore=True)
                self.report({"ERROR"}, f"Preview error: {exc}")
                return {"CANCELLED"}
            self._frame += 1
            self._tag_redraw(context)
            if self._frame >= int(_PREVIEW_STATE.get("end", self._frame)):
                self._finish(context, restore=False)
                self.report({"INFO"}, "Preview finished — Bake Physics to keep it, or Stop Preview to restore")
                return {"FINISHED"}
        return {"RUNNING_MODAL"}

    def cancel(self, context):
        self._finish(context, restore=True)


class SONDER_OT_physics_stop_preview(Operator):
    bl_idname = "sonder.physics_stop_preview"
    bl_label = "Stop Preview"
    bl_description = "Restore the original pose and remove the preview simulation"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if not preview_active():
            self.report({"INFO"}, "No active physics preview")
            return {"CANCELLED"}
        stop_preview(restore=True)
        self.report({"INFO"}, "Preview stopped and pose restored")
        return {"FINISHED"}


class SONDER_OT_add_constraint(Operator):
    bl_idname = "sonder.add_constraint"
    bl_label = "Add Distance Constraint"
    bl_description = "Add a distance constraint; Body A is the active object, Body B is optional"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = context.scene
        settings = scene.sonder
        item = settings.constraints.add()
        item.name = f"Constraint {len(settings.constraints):02d}"
        item.enabled = True
        active = context.active_object
        if active is not None and getattr(active, "sonder", None) is not None and active.sonder.enabled:
            item.body_a = active
            item.anchor_a = (0.0, 0.0, 0.0)
            item.anchor_b = (0.0, 0.0, 1.2)
            item.rest_length = -1.0
        settings.active_constraint_index = len(settings.constraints) - 1
        self.report({"INFO"}, f"Added {item.name}")
        return {"FINISHED"}


class SONDER_OT_remove_constraint(Operator):
    bl_idname = "sonder.remove_constraint"
    bl_label = "Remove Constraint"
    bl_description = "Remove a Sonder distance constraint"
    bl_options = {"REGISTER", "UNDO"}

    index: IntProperty(name="Index", default=-1)

    def execute(self, context):
        settings = context.scene.sonder
        idx = self.index if self.index >= 0 else settings.active_constraint_index
        if idx < 0 or idx >= len(settings.constraints):
            self.report({"WARNING"}, "No constraint selected")
            return {"CANCELLED"}
        settings.constraints.remove(idx)
        settings.active_constraint_index = max(0, min(settings.active_constraint_index, len(settings.constraints) - 1))
        return {"FINISHED"}


class SONDER_OT_about(Operator):
    bl_idname = "sonder.about"
    bl_label = "About Sonder"
    bl_description = "Show Sonder version, native core, device tier and banner slot status"

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=640)

    def draw(self, context):
        layout = self.layout
        lines = branding.about_lines()
        for idx, line in enumerate(lines):
            if idx == 0:
                layout.label(text=line, icon="INFO")
            else:
                layout.label(text=line)
        layout.separator()
        layout.label(text="Sonder uses the Blender 5.3.1 engine under the hood for compatibility.")

    def execute(self, context):
        return {"FINISHED"}


_classes = (
    SONDER_OT_new_project,
    SONDER_OT_open_project,
    SONDER_OT_save_project,
    SONDER_OT_save_project_as,
    SONDER_OT_export_blend,
    SONDER_OT_apply_preset,
    SONDER_OT_apply_render_profile,
    SONDER_OT_bake_physics,
    SONDER_OT_physics_preview,
    SONDER_OT_physics_stop_preview,
    SONDER_OT_add_constraint,
    SONDER_OT_remove_constraint,
    SONDER_OT_about,
)
