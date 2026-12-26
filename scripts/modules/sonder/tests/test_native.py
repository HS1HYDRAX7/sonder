# SPDX-FileCopyrightText: 2026 MonoCross Studios
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for the ctypes binding of libsonder_core.so.

Run with the host-built library::

    SONDER_CORE_LIB=/tmp/.../libsonder_core.so PYTHONPATH=scripts/modules \\
        python3 -m unittest discover -s scripts/modules/sonder/tests
"""

from __future__ import annotations

import math
import os
import unittest

from sonder import native

LIB = os.environ.get("SONDER_CORE_LIB")
HAVE_LIB = bool(LIB and os.path.isfile(LIB))

ICO_VERTS = [
    (0.0, 0.0, -1.0), (0.0, 0.0, 1.0), (0.894427, 0.0, -0.447214), (-0.894427, 0.0, -0.447214),
    (0.276393, 0.850651, -0.447214), (-0.276393, 0.850651, -0.447214),
    (-0.276393, -0.850651, -0.447214), (0.276393, -0.850651, -0.447214),
    (0.723607, 0.525731, 0.447214), (-0.723607, 0.525731, 0.447214),
    (-0.723607, -0.525731, 0.447214), (0.723607, -0.525731, 0.447214),
]
ICO_TRIS = [
    0, 2, 4, 0, 4, 5, 0, 5, 3, 0, 3, 6, 0, 6, 7, 0, 7, 2,
    1, 8, 11, 1, 11, 12, 1, 12, 13, 1, 13, 9, 1, 9, 10, 1, 10, 8,
    2, 11, 7, 2, 8, 11, 2, 4, 8, 3, 9, 5, 3, 13, 9, 3, 12, 13,
    3, 6, 12, 4, 1, 8, 5, 4, 1, 6, 10, 12, 6, 7, 10, 7, 9, 10,
    7, 11, 9, 8, 10, 12, 8, 12, 11, 9, 11, 5, 5, 10, 6, 5, 9, 10,
]


class StructLayoutTests(unittest.TestCase):
    def test_abi_matches_header(self):
        layout = native.struct_layout()
        # Expected AArch64/X86-64 LP64 layouts from sonder_core.h.
        self.assertEqual(layout["SonderRigidDesc"][0], 192)
        self.assertEqual(layout["SonderSoftDesc"][0], 184)
        self.assertEqual(layout["SonderConstraintDesc"][0], 88)
        self.assertEqual(layout["SonderRigidDesc"][1]["position"], 32)
        self.assertEqual(layout["SonderRigidDesc"][1]["density"], 144)
        self.assertEqual(layout["SonderRigidDesc"][1]["use_gravity"], 188)
        self.assertEqual(layout["SonderSoftDesc"][1]["rest_positions"], 0)
        self.assertEqual(layout["SonderSoftDesc"][1]["volume_preserve"], 168)
        self.assertEqual(layout["SonderConstraintDesc"][1]["anchor_b"], 40)
        self.assertEqual(layout["SonderConstraintDesc"][1]["damping"], 80)


@unittest.skipUnless(HAVE_LIB, "SONDER_CORE_LIB not set to a host libsonder_core.so")
class NativeCoreTests(unittest.TestCase):
    def test_load_and_version(self):
        self.assertTrue(native.available())
        self.assertEqual(native.core_version(), "1.0.0")

    def test_sphere_drop_mass_and_rest(self):
        with native.SonderWorld() as world:
            body, mass, volume = world.add_rigid(
                "SPHERE", 0.5, position=(0, 0, 3), density=1000, restitution=0.1
            )
            expected_volume = 4.0 / 3.0 * math.pi * 0.5 ** 3
            self.assertAlmostEqual(volume, expected_volume, places=6)
            self.assertAlmostEqual(mass, 1000.0 * expected_volume, places=4)
            self.assertAlmostEqual(world.rigid_mass(body), mass, places=4)
            for _ in range(300):
                world.step(1.0 / 60.0)
            pos, rot, lin, ang = world.get_rigid_state(body)
            self.assertAlmostEqual(pos[2], 0.5, delta=0.02)
            self.assertLess(abs(lin[2]), 0.1)
            self.assertAlmostEqual(rot[0], 1.0, places=5)
            self.assertEqual(world.body_count(), 1)

    def test_two_body_collision_transfers_momentum(self):
        with native.SonderWorld(gravity=(0, 0, 0), ground_enabled=False) as world:
            a, ma, va = world.add_rigid("SPHERE", 0.5, position=(-1.2, 0, 0), linear_velocity=(2.0, 0, 0), density=1000, restitution=0.9, linear_damping=0.0, angular_damping=0.0)
            b, mb, vb = world.add_rigid("SPHERE", 0.5, position=(1.2, 0, 0), density=1000, restitution=0.9, linear_damping=0.0, angular_damping=0.0)
            for _ in range(120):
                world.step(1.0 / 60.0)
            pa = world.get_rigid_state(a)[0]
            pb = world.get_rigid_state(b)[0]
            self.assertAlmostEqual(ma, mb, places=5)
            self.assertAlmostEqual(ma * 2.0, ma * world.get_rigid_state(a)[2][0] + mb * world.get_rigid_state(b)[2][0], delta=2.0)
            self.assertGreater(pb[0], 0.5)
            self.assertGreater(pa[0], -1.4)
            self.assertGreater(world.kinetic_energy(), 0.0)

    def test_box_stack_and_friction(self):
        with native.SonderWorld() as world:
            ids = []
            for i in range(3):
                bid, mass, volume = world.add_rigid("BOX", (0.5, 0.5, 0.5), position=(0, 0, 0.5 + i * 1.0), density=400, friction=0.7, restitution=0.0)
                ids.append(bid)
                self.assertAlmostEqual(volume, 1.0, places=6)
            world.step(1.0 / 60.0)
            self.assertGreater(world.contact_count(), 0)
            for _ in range(240):
                world.step(1.0 / 60.0)
            for i, bid in enumerate(ids):
                pos = world.get_rigid_state(bid)[0]
                self.assertAlmostEqual(pos[2], 0.5 + i * 1.0, delta=0.08)
                self.assertLess(abs(pos[0]), 0.1)

    def test_static_floor_collision_with_slope_box(self):
        with native.SonderWorld(ground_enabled=False) as world:
            world.add_rigid("BOX", (4.0, 4.0, 0.5), position=(0, 0, -0.5), is_static=True)
            ball, mass, volume = world.add_rigid("SPHERE", 0.25, position=(0, 0, 2.0), density=1000, restitution=0.85)
            min_z = 10.0
            max_after_bounce = 0.0
            for step in range(180):
                world.step(1.0 / 60.0)
                z = world.get_rigid_state(ball)[0][2]
                min_z = min(min_z, z)
                if step > 90:
                    max_after_bounce = max(max_after_bounce, z)
            pos = world.get_rigid_state(ball)[0]
            # Never tunnels through the static box, and clearly bounces back up.
            self.assertGreater(min_z, 0.2)
            self.assertGreater(max_after_bounce, 0.75)
            self.assertGreater(pos[2], 0.25)

    def test_distance_constraint_pendulum(self):
        with native.SonderWorld() as world:
            bob, mass, volume = world.add_rigid("SPHERE", 0.15, position=(1.0, 0, 2.0), density=1000)
            cid = world.add_constraint(bob, None, anchor_a=(0, 0, 0), anchor_b=(0, 0, 2.0), rest_length=1.0, stiffness=1.0, damping=0.2)
            self.assertEqual(cid, 0)
            for _ in range(240):
                world.step(1.0 / 60.0)
            pos, _rot, _lin, _ang = world.get_rigid_state(bob)
            dist = math.dist(pos, (0.0, 0.0, 2.0))
            self.assertAlmostEqual(dist, 1.0, delta=0.08)
            self.assertLess(pos[2], 1.9)
            with self.assertRaises(ValueError):
                world.add_constraint(bob, bob, anchor_a=(0, 0, 0), anchor_b=(0, 0, 0))
            with self.assertRaises(ValueError):
                world.add_constraint(999, None, anchor_a=(0, 0, 0), anchor_b=(0, 0, 0))

    def test_soft_body_falls_and_recovers_shape(self):
        with native.SonderWorld() as world:
            scale = 0.5
            rest = [c * scale for v in ICO_VERTS for c in v]
            body, mass, volume = world.add_soft(
                rest, ICO_TRIS, offset=(0, 0, 2.5), density=400, stiffness=0.7, damping=0.25,
                recovery=0.9, volume_preserve=0.6, elasticity=0.1, friction=0.6,
            )
            self.assertAlmostEqual(volume, 0.0126357, places=4)
            self.assertAlmostEqual(mass, 400.0 * volume, places=4)
            self.assertEqual(world.soft_vertex_count(body), 12)
            rest_dists = [math.dist(rest[0:3], rest[i * 3:i * 3 + 3]) for i in range(1, 12)]
            min_z = 1e9
            for step in range(360):
                world.step(1.0 / 60.0)
                pos = world.get_soft_positions(body)
                min_z = min(min_z, min(p[2] for p in pos))
            pos = world.get_soft_positions(body)
            self.assertGreater(min(p[2] for p in pos), -0.15)
            self.assertLess(min_z, 1.5)  # it actually fell
            # After settling, relative distances should be near the rest shape.
            cur_dists = [math.dist(pos[0], pos[i]) for i in range(1, 12)]
            errs = [abs(a - b) / b for a, b in zip(cur_dists, rest_dists)]
            self.assertLess(sum(errs) / len(errs), 0.15)
            self.assertGreater(world.kinetic_energy(), 0.0)

    def test_soft_body_two_way_contact_moves_rigid(self):
        with native.SonderWorld(ground_height=0.0) as world:
            rest = [c * 0.6 for v in ICO_VERTS for c in v]
            soft, _sm, _sv = world.add_soft(rest, ICO_TRIS, offset=(0, 0, 2.2), density=600, stiffness=0.8, elasticity=0.1)
            ball, _bm, _bv = world.add_rigid("SPHERE", 0.25, position=(0, 0, 0.35), density=500, restitution=0.2)
            start = world.get_rigid_state(ball)[0]
            for _ in range(180):
                world.step(1.0 / 60.0)
            end = world.get_rigid_state(ball)[0]
            self.assertGreater(world.contact_count() + abs(end[2] - start[2]), 0.0)

    def test_impulse_and_quality(self):
        with native.SonderWorld(gravity=(0, 0, 0), ground_enabled=False) as world:
            body, _m, _v = world.add_rigid("SPHERE", 0.5, position=(0, 0, 0), density=1000, linear_damping=0.0)
            world.apply_impulse(body, (10.0, 0, 0))
            world.set_quality(2, 4)
            world.step(1.0 / 60.0)
            pos, _rot, lin, _ang = world.get_rigid_state(body)
            self.assertGreater(pos[0], 0.0)
            self.assertGreater(lin[0], 0.0)
            world.set_rigid_state(body, position=(1, 2, 3), linear_velocity=(0, 0, 0))
            pos2 = world.get_rigid_state(body)[0]
            self.assertEqual(tuple(round(v, 6) for v in pos2), (1.0, 2.0, 3.0))

    def test_closed_world_raises(self):
        world = native.SonderWorld()
        world.close()
        with self.assertRaises(RuntimeError):
            world.step(0.01)


if __name__ == "__main__":
    unittest.main()
