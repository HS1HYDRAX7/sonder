# SPDX-FileCopyrightText: 2026 MonoCross Studios
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sonder panels and lists for the viewport sidebar and Properties editor."""

from __future__ import annotations

import os

import bpy
from bpy.types import Panel, UIList

from . import APP_NAME, ENGINE_VERSION, WEBSITE, __version__
from . import blender_io, branding, native, render, tiers
from .physics import native_ready, preview_active


def _draw_project_buttons(layout, context):
    col = layout.column(align=True)
    col.operator("sonder.new_project", text="New Sonder Project", icon="FILE_NEW")
    col.operator("sonder.open_project", text="Open .snd Project...", icon="FILE_FOLDER")
    row = col.row(align=True)
    row.operator("sonder.save_project", text="Save .snd", icon="FILE_TICK")
    row.operator("sonder.save_project_as", text="Save As...")
    col.operator("sonder.export_blend", text="Export .blend Copy", icon="EXPORT")
    path = blender_io.current_snd_path()
    if path:
        layout.label(text=f"Project: {os.path.basename(path)}", icon="FILE")
    else:
        layout.label(text="Unsaved .snd project", icon="INFO")


def _draw_offsets(layout, item):
    pass  # marker kept for future compact layout helpers


def _draw_world(layout, settings, context):
    world = settings.world
    if world is None:
        layout.label(text="Sonder world settings unavailable", icon="ERROR")
        return
    col = layout.column(align=True)
    col.prop(world, "gravity")
    row = col.row(align=True)
    row.prop(world, "ground_enabled", text="Ground")
    sub = row.row(align=True)
    sub.enabled = world.ground_enabled
    sub.prop(world, "ground_height", text="Height")
    col.prop(world, "quality_preset", text="Quality")
    if world.quality_preset == "AUTO":
        layout.label(text=f"Auto tier: {tiers.detect_tier()}")
    col.prop(world, "substeps")
    col.prop(world, "iterations")
    col.prop(world, "simulation_speed")
    col.prop(world, "bake_shape_keys")
    if world.bake_shape_keys:
        col.prop(world, "max_soft_keys")
    col.prop(world, "bake_clear_animation")


def _draw_physics_actions(layout, context):
    if not native_ready():
        box = layout.box()
        box.label(text="Native physics core unavailable", icon="ERROR")
        reason = native.unavailable_reason()
        if reason:
            box.label(text=reason[-90:])
        return
    col = layout.column(align=True)
    col.scale_y = 1.25
    if preview_active():
        col.operator("sonder.physics_stop_preview", text="Stop Preview", icon="PAUSE")
    else:
        col.operator("sonder.physics_preview", text="Live Physics Preview", icon="PLAY")
        col.operator("sonder.bake_physics", text="Bake Physics Animation", icon="FILE_REFRESH")
    layout.label(
        text=f"Frames {context.scene.frame_start}–{context.scene.frame_end} @ "
        f"{context.scene.render.fps} fps"
    )


def _draw_constraints(layout, settings):
    row = layout.row()
    row.template_list(
        "SONDER_UL_constraints",
        "",
        settings,
        "constraints",
        settings,
        "active_constraint_index",
        rows=3,
    )
    col = row.column(align=True)
    col.operator("sonder.add_constraint", text="", icon="ADD")
    col.operator("sonder.remove_constraint", text="", icon="REMOVE")
    idx = settings.active_constraint_index
    if 0 <= idx < len(settings.constraints):
        item = settings.constraints[idx]
        col = layout.column(align=True)
        col.prop(item, "name")
        col.prop(item, "enabled")
        col.prop(item, "body_a")
        col.prop(item, "body_b")
        col.prop(item, "anchor_a")
        col.prop(item, "anchor_b")
        col.prop(item, "rest_length")
        col.prop(item, "stiffness")
        col.prop(item, "damping")


def _draw_object_body(layout, context, show_enable=True):
    obj = context.active_object
    if obj is None:
        layout.label(text="Select a mesh object", icon="INFO")
        return
    body = getattr(obj, "sonder", None)
    if body is None or obj.type != "MESH":
        layout.label(text="Sonder physics supports mesh objects", icon="INFO")
        return
    layout.label(text=f"Object: {obj.name}", icon="OBJECT_DATA")
    col = layout.column(align=True)
    if show_enable:
        col.prop(body, "enabled", text="Sonder Physics")
    if not body.enabled:
        layout.label(text="Enable physics or apply a preset", icon="INFO")
    sub = layout.column(align=True)
    sub.active = body.enabled
    sub.prop(body, "kind", text="Kind")
    if body.kind in {"RIGID", "STATIC"}:
        sub.prop(body, "shape", text="Shape")
        sub.prop(body, "mass_mode", text="Mass")
        if body.mass_mode == "DENSITY":
            sub.prop(body, "density", text="Density (kg/m³)")
        else:
            sub.prop(body, "mass", text="Mass (kg)")
        if body.kind == "RIGID":
            sub.prop(body, "friction")
            sub.prop(body, "restitution", text="Bounce")
            sub.prop(body, "linear_damping")
            sub.prop(body, "angular_damping")
            sub.prop(body, "use_gravity")
            sub.prop(body, "initial_linear_velocity", text="Velocity")
            sub.prop(body, "initial_angular_velocity", text="Spin")
    else:
        sub.prop(body, "mass_mode", text="Mass")
        if body.mass_mode == "DENSITY":
            sub.prop(body, "density", text="Density (kg/m³)")
        else:
            sub.prop(body, "mass", text="Mass (kg)")
        sub.prop(body, "soft_stiffness", text="Stiffness")
        sub.prop(body, "soft_damping", text="Internal Damping")
        sub.prop(body, "soft_recovery", text="Shape Recovery")
        sub.prop(body, "soft_volume_preserve", text="Volume Preserve")
        sub.prop(body, "soft_elasticity", text="Bounce")
        sub.prop(body, "soft_friction", text="Friction")
        sub.prop(body, "use_gravity")
        sub.prop(body, "initial_linear_velocity", text="Velocity")
        sub.prop(body, "max_soft_vertices", text="Vertex Limit")
    # Presets are drawn outside the disabled column so they remain clickable.
    layout.separator()
    layout.label(text="Apply Preset to Selection")
    grid = layout.grid_flow(row_major=True, columns=2, even_columns=True, align=True)
    for text, preset in (
        ("Rigid Box", "RIGID_BOX"),
        ("Rigid Sphere", "RIGID_SPHERE"),
        ("Static", "STATIC"),
        ("Soft Body", "SOFT"),
        ("Bouncy", "BOUNCE"),
        ("Heavy Metal", "HEAVY"),
        ("Disable", "DISABLE"),
    ):
        props = grid.operator("sonder.apply_preset", text=text)
        props.preset = preset


def _draw_render(layout, context):
    scene = context.scene
    settings = getattr(scene, "sonder", None)
    world = getattr(settings, "world", None) if settings else None
    if world is not None:
        layout.prop(world, "quality_preset", text="Quality Tier")
        tier = render.resolve_tier(world.quality_preset)
        layout.label(text=f"Active profile: {tier}")
        layout.operator("sonder.apply_render_profile", text="Apply Render Profile", icon="FILE_REFRESH")
    layout.label(text=f"Engine: {getattr(scene.render, 'engine', 'unknown')}")
    layout.label(
        text=f"Output: {scene.render.resolution_x}×{scene.render.resolution_y} @ "
        f"{scene.render.resolution_percentage}%"
    )
    rows = layout.column(align=True)
    rows.operator("render.render", text="Render Frame", icon="RENDER_STILL").animation = False
    rows.operator("render.render", text="Render Animation", icon="RENDER_ANIMATION").animation = True


def _draw_about(layout, context):
    layout.label(text=f"{APP_NAME} {__version__}  ·  engine {ENGINE_VERSION}", icon="INFO")
    if native_ready():
        layout.label(text=f"libsonder_core {native.core_version()} — native physics ready", icon="CHECKMARK")
    else:
        layout.label(text="libsonder_core unavailable", icon="ERROR")
    info = tiers.device_summary()
    ram = f"{info['ram_gb']} GB" if info.get("ram_gb") else "unknown RAM"
    layout.label(text=f"Device tier {info['tier']} · {ram} · {info['cores']} cores")
    banner = branding.banner_slot()
    if banner["present"]:
        layout.label(text=f"Official banner: {os.path.basename(banner['path'])}", icon="IMAGE_DATA")
    else:
        layout.label(text="Official banner slot: empty (banner.png)", icon="IMAGE_DATA")
    layout.operator("sonder.about", text="About Sonder", icon="INFO")
    layout.operator("wm.url_open", text="Sonder Website", icon="URL").url = WEBSITE


class SONDER_UL_constraints(UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.prop(item, "enabled", text="")
        row.prop(item, "name", text="", emboss=False)
        a = item.body_a.name if item.body_a else "(unset)"
        b = item.body_b.name if item.body_b else "World"
        row.label(text=f"{a} ↔ {b}")


# ---------------------------------------------------------------------------
# 3D Viewport sidebar
# ---------------------------------------------------------------------------


class SONDER_PT_project(Panel):
    bl_idname = "SONDER_PT_project"
    bl_label = "Sonder Project"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Sonder"

    def draw(self, context):
        layout = self.layout
        _draw_project_buttons(layout, context)


class SONDER_PT_physics(Panel):
    bl_idname = "SONDER_PT_physics"
    bl_label = "Sonder Physics"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Sonder"

    def draw(self, context):
        layout = self.layout
        settings = context.scene.sonder
        _draw_world(layout, settings, context)
        layout.separator()
        _draw_physics_actions(layout, context)


class SONDER_PT_object(Panel):
    bl_idname = "SONDER_PT_object"
    bl_label = "Sonder Object"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Sonder"

    def draw(self, context):
        _draw_object_body(self.layout, context)


class SONDER_PT_constraints(Panel):
    bl_idname = "SONDER_PT_constraints"
    bl_label = "Sonder Constraints"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Sonder"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        _draw_constraints(self.layout, context.scene.sonder)


class SONDER_PT_render(Panel):
    bl_idname = "SONDER_PT_render"
    bl_label = "Sonder Render"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Sonder"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        _draw_render(self.layout, context)


class SONDER_PT_about(Panel):
    bl_idname = "SONDER_PT_about"
    bl_label = "About Sonder"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Sonder"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        _draw_about(self.layout, context)


# ---------------------------------------------------------------------------
# Properties editor panels
# ---------------------------------------------------------------------------


class SONDER_PT_props_project(Panel):
    bl_idname = "SONDER_PT_props_project"
    bl_label = "Sonder Project"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"

    def draw(self, context):
        _draw_project_buttons(self.layout, context)


class SONDER_PT_props_physics(Panel):
    bl_idname = "SONDER_PT_props_physics"
    bl_label = "Sonder Physics World"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "physics"

    def draw(self, context):
        layout = self.layout
        settings = context.scene.sonder
        _draw_world(layout, settings, context)
        layout.separator()
        _draw_physics_actions(layout, context)
        layout.separator()
        layout.label(text="Distance Constraints")
        _draw_constraints(layout, settings)


class SONDER_PT_props_object(Panel):
    bl_idname = "SONDER_PT_props_object"
    bl_label = "Sonder Physics Object"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "physics"

    def draw(self, context):
        _draw_object_body(self.layout, context, show_enable=True)


class SONDER_PT_props_render(Panel):
    bl_idname = "SONDER_PT_props_render"
    bl_label = "Sonder Render Profile"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "render"

    def draw(self, context):
        _draw_render(self.layout, context)


class SONDER_PT_props_about(Panel):
    bl_idname = "SONDER_PT_props_about"
    bl_label = "About Sonder"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        _draw_about(self.layout, context)


classes = (
    SONDER_UL_constraints,
    SONDER_PT_project,
    SONDER_PT_physics,
    SONDER_PT_object,
    SONDER_PT_constraints,
    SONDER_PT_render,
    SONDER_PT_about,
    SONDER_PT_props_project,
    SONDER_PT_props_physics,
    SONDER_PT_props_object,
    SONDER_PT_props_render,
    SONDER_PT_props_about,
)
