# SPDX-FileCopyrightText: 2026 MonoCross Studios
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Registered RNA properties for Sonder's scene, physics and object settings."""

from __future__ import annotations

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)
from bpy.types import PropertyGroup

QUALITY_ITEMS = [
    ("AUTO", "Auto", "Detect the device tier and let Sonder choose quality"),
    ("LOW", "Low", "Battery / memory saving: fewer samples and physics sub-steps"),
    ("BALANCED", "Balanced", "Default mobile profile"),
    ("HIGH", "High", "More samples, shadows and physics accuracy"),
    ("ULTRA", "Ultra", "Maximum quality for flagship devices and desktops"),
]


class SonderConstraintItem(PropertyGroup):
    """One distance constraint between two rigid bodies or a body and world."""

    enabled: BoolProperty(name="Enabled", default=True)
    name: StringProperty(name="Name", default="Constraint")
    kind: EnumProperty(
        name="Type",
        items=[("DISTANCE", "Distance", "Keep two anchors at a fixed distance")],
        default="DISTANCE",
    )
    body_a: PointerProperty(
        name="Body A",
        description="Rigid or static Sonder body",
        type=bpy.types.Object,
    )
    body_b: PointerProperty(
        name="Body B",
        description="Second rigid body; leave empty to pin Body A to a world point",
        type=bpy.types.Object,
    )
    anchor_a: FloatVectorProperty(
        name="Anchor A",
        description="Anchor in Body A local space",
        size=3,
        default=(0.0, 0.0, 0.0),
        subtype="TRANSLATION",
    )
    anchor_b: FloatVectorProperty(
        name="Anchor B / World",
        description="Anchor in Body B local space, or the world point when Body B is empty",
        size=3,
        default=(0.0, 0.0, 1.0),
        subtype="TRANSLATION",
    )
    rest_length: FloatProperty(
        name="Rest Length",
        description="Target distance; negative derives it from the initial pose",
        default=-1.0,
        soft_min=-1.0,
        unit="LENGTH",
    )
    stiffness: FloatProperty(name="Stiffness", default=1.0, min=0.0, max=1.0, subtype="FACTOR")
    damping: FloatProperty(name="Damping", default=0.2, min=0.0, max=1.0, subtype="FACTOR")


class SonderWorldSettings(PropertyGroup):
    gravity: FloatVectorProperty(
        name="Gravity",
        description="World gravity in m/s² (+Z is up)",
        size=3,
        default=(0.0, 0.0, -9.81),
        unit="ACCELERATION",
    )
    ground_enabled: BoolProperty(name="Ground Plane", default=True)
    ground_height: FloatProperty(name="Ground Height", default=0.0, unit="LENGTH")
    substeps: IntProperty(name="Sub-steps", description="Physics sub-steps per frame", default=4, min=1, max=32)
    iterations: IntProperty(name="Solver Iterations", default=8, min=1, max=64)
    simulation_speed: FloatProperty(
        name="Simulation Speed", description="Time scale applied to physics frames", default=1.0, min=0.05, max=4.0
    )
    bake_shape_keys: BoolProperty(
        name="Bake Soft Bodies as Shape Keys",
        description="Create a keyframed shape key for deformable simulation results",
        default=True,
    )
    bake_clear_animation: BoolProperty(
        name="Replace Rigid Animation",
        description="Clear the object's existing animation before baking rigid motion",
        default=True,
    )
    max_soft_keys: IntProperty(
        name="Soft Key Limit",
        description="Maximum shape keys per soft body when baking (more keys use more RAM)",
        default=120,
        min=8,
        max=300,
    )
    quality_preset: EnumProperty(
        name="Quality",
        items=QUALITY_ITEMS,
        default="AUTO",
    )
    applied_tier: StringProperty(name="Applied Tier", default="")
    show_advanced: BoolProperty(name="Advanced", default=False)


class SonderBodySettings(PropertyGroup):
    enabled: BoolProperty(
        name="Sonder Physics",
        description="Simulate this mesh with Sonder's native rigid/soft body solver",
        default=False,
    )
    kind: EnumProperty(
        name="Kind",
        items=[
            ("RIGID", "Rigid Body", "Dynamic rigid body"),
            ("SOFT", "Soft Body", "Deformable shape-matching body"),
            ("STATIC", "Static Collider", "Immovable rigid collider"),
        ],
        default="RIGID",
    )
    shape: EnumProperty(
        name="Collider Shape",
        items=[
            ("AUTO", "Auto", "Sphere for round-ish bounds, box otherwise"),
            ("SPHERE", "Sphere", "Sphere collider using half of the largest extent"),
            ("BOX", "Box", "Oriented box matching the object's bounds"),
        ],
        default="AUTO",
    )
    mass_mode: EnumProperty(
        name="Mass Mode",
        items=[
            ("DENSITY", "Density", "Derive mass from density × volume"),
            ("MASS", "Mass", "Use an explicit mass in kilograms"),
        ],
        default="DENSITY",
    )
    mass: FloatProperty(name="Mass", default=1.0, min=0.0001, unit="MASS")
    density: FloatProperty(name="Density", default=1000.0, min=0.0, description="kg/m³")
    friction: FloatProperty(name="Friction", default=0.5, min=0.0, max=2.0)
    restitution: FloatProperty(name="Bounce", default=0.3, min=0.0, max=1.0, subtype="FACTOR")
    linear_damping: FloatProperty(name="Linear Damping", default=0.01, min=0.0, max=5.0)
    angular_damping: FloatProperty(name="Angular Damping", default=0.02, min=0.0, max=5.0)
    use_gravity: BoolProperty(name="Use Gravity", default=True)
    initial_linear_velocity: FloatVectorProperty(
        name="Initial Velocity", size=3, default=(0.0, 0.0, 0.0), unit="VELOCITY"
    )
    initial_angular_velocity: FloatVectorProperty(
        name="Initial Spin", size=3, default=(0.0, 0.0, 0.0), unit="VELOCITY"
    )

    # Deformable settings
    soft_stiffness: FloatProperty(
        name="Stiffness", description="Shape recovery rate", default=0.5, min=0.0, max=1.0, subtype="FACTOR"
    )
    soft_damping: FloatProperty(
        name="Internal Damping", default=0.2, min=0.0, max=1.0, subtype="FACTOR"
    )
    soft_recovery: FloatProperty(
        name="Recovery", description="How strongly the rest shape is restored", default=0.8, min=0.0, max=1.0, subtype="FACTOR"
    )
    soft_volume_preserve: FloatProperty(
        name="Volume Preservation", default=0.5, min=0.0, max=1.0, subtype="FACTOR"
    )
    soft_elasticity: FloatProperty(name="Bounce", default=0.2, min=0.0, max=1.0, subtype="FACTOR")
    soft_friction: FloatProperty(name="Soft Friction", default=0.6, min=0.0, max=2.0)
    max_soft_vertices: IntProperty(
        name="Vertex Limit",
        description="Skip soft bodies above this vertex count to protect mobile memory",
        default=4000,
        min=8,
        max=20000,
    )


class SonderSceneSettings(PropertyGroup):
    world: PointerProperty(type=SonderWorldSettings)
    constraints: CollectionProperty(type=SonderConstraintItem)
    active_constraint_index: IntProperty(default=0, min=0)
    banner_path: StringProperty(default="")
    banner_present: BoolProperty(default=False)


CLASSES = (
    SonderConstraintItem,
    SonderWorldSettings,
    SonderBodySettings,
    SonderSceneSettings,
)


def register_properties() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.sonder = PointerProperty(type=SonderSceneSettings)
    bpy.types.Object.sonder = PointerProperty(type=SonderBodySettings)


def unregister_properties() -> None:
    if hasattr(bpy.types.Object, "sonder"):
        del bpy.types.Object.sonder
    if hasattr(bpy.types.Scene, "sonder"):
        del bpy.types.Scene.sonder
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
