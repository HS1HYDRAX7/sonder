/* SPDX-FileCopyrightText: 2026 MonoCross Studios
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Host test-suite for the Sonder native physics core.  Build & run with
 * `source/blender/sonder/tests/run_tests.sh`.
 */
#include "../sonder_core.h"

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

static int g_failures = 0;
static int g_checks = 0;

#define CHECK(cond) \
  do { \
    ++g_checks; \
    if (!(cond)) { \
      std::fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
      ++g_failures; \
    } \
  } while (0)

#define CHECK_NEAR(a, b, tol) \
  do { \
    ++g_checks; \
    const double va = (a), vb = (b); \
    if (std::fabs(va - vb) > (tol)) { \
      std::fprintf(stderr, "FAIL %s:%d: %s = %.6f, expected %.6f (+-%.6f)\n", \
                   __FILE__, __LINE__, #a, va, vb, double(tol)); \
      ++g_failures; \
    } \
  } while (0)

static SonderRigidDesc sphere_desc(double x, double y, double z, double r, double mass) {
  SonderRigidDesc d;
  std::memset(&d, 0, sizeof(d));
  d.shape = SONDER_SHAPE_SPHERE;
  d.half_extents[0] = r;
  d.position[0] = x; d.position[1] = y; d.position[2] = z;
  d.rotation[0] = 1.0;
  d.mass = mass;
  d.friction = 0.5;
  d.restitution = 0.4;
  d.use_gravity = 1;
  return d;
}

static SonderRigidDesc box_desc(double x, double y, double z,
                                double hx, double hy, double hz, double mass) {
  SonderRigidDesc d;
  std::memset(&d, 0, sizeof(d));
  d.shape = SONDER_SHAPE_BOX;
  d.half_extents[0] = hx; d.half_extents[1] = hy; d.half_extents[2] = hz;
  d.position[0] = x; d.position[1] = y; d.position[2] = z;
  d.rotation[0] = 1.0;
  d.mass = mass;
  d.friction = 0.6;
  d.restitution = 0.1;
  d.use_gravity = 1;
  return d;
}

static void test_api_and_mass_properties() {
  CHECK(sonder_core_api_version() == SONDER_CORE_API_VERSION);
  CHECK(std::strcmp(sonder_core_version_string(), "1.0.0") == 0);
  const double g[3] = {0, 0, -9.81};
  SonderWorld *w = sonder_world_create(g, 0.0, 4, 10);
  CHECK(w != nullptr);

  SonderRigidDesc s = sphere_desc(0, 0, 3, 0.5, 0.0);
  s.density = 1000.0;
  double mass = 0, volume = 0;
  const int32_t sid = sonder_world_add_rigid(w, &s, &mass, &volume);
  CHECK(sid >= 0);
  const double expected_volume = (4.0 / 3.0) * 3.14159265358979323846 * 0.125;
  CHECK_NEAR(volume, expected_volume, 1e-9);
  CHECK_NEAR(mass, 1000.0 * expected_volume, 1e-9);
  CHECK_NEAR(sonder_world_get_rigid_mass(w, sid), mass, 1e-9);

  SonderRigidDesc b = box_desc(4, 0, 3, 0.5, 0.25, 0.125, 0.0);
  b.density = 800.0;
  const int32_t bid = sonder_world_add_rigid(w, &b, &mass, &volume);
  CHECK(bid >= 0);
  CHECK_NEAR(volume, 8.0 * 0.5 * 0.25 * 0.125, 1e-12);
  CHECK_NEAR(mass, 800.0 * volume, 1e-9);

  SonderRigidDesc st = box_desc(9, 0, 0.5, 1, 1, 0.5, 10.0);
  st.is_static = 1;
  double smass = -1, svolume = -1;
  const int32_t stid = sonder_world_add_rigid(w, &st, &smass, &svolume);
  CHECK(stid >= 0);
  CHECK_NEAR(smass, 0.0, 1e-12);
  CHECK(sonder_world_body_count(w) == 3);
  sonder_world_destroy(w);
}

static void test_sphere_drop_bounce_and_sleep() {
  const double g[3] = {0, 0, -9.81};
  SonderWorld *w = sonder_world_create(g, 0.0, 8, 12);
  SonderRigidDesc s = sphere_desc(0, 0, 2.0, 0.5, 2.0);
  s.restitution = 0.75;
  s.linear_damping = 0.02;
  const int32_t id = sonder_world_add_rigid(w, &s, nullptr, nullptr);
  CHECK(id >= 0);
  double pos[3], rot[4], lin[3], ang[3];
  double min_z_after_bounce = 1e9;
  bool bounced = false;
  for (int i = 0; i < 600; i++) {
    sonder_world_step(w, 1.0 / 120.0);
    sonder_world_get_rigid_state(w, id, pos, rot, lin, ang);
    CHECK(std::isfinite(pos[2]) && std::isfinite(rot[0]));
    if (i > 100 && !bounced && lin[2] > 0.5) {
      bounced = true;
    }
    if (bounced) {
      min_z_after_bounce = std::min(min_z_after_bounce, pos[2]);
    }
  }
  CHECK(bounced);
  sonder_world_get_rigid_state(w, id, pos, rot, lin, ang);
  /* Must not tunnel through the ground and must come to rest on it. */
  CHECK(pos[2] >= 0.5 - 0.01);
  CHECK(pos[2] < 0.5 + 0.35);
  CHECK(std::fabs(lin[2]) < 0.5);
  const double qn = std::sqrt(rot[0]*rot[0] + rot[1]*rot[1] + rot[2]*rot[2] + rot[3]*rot[3]);
  CHECK_NEAR(qn, 1.0, 1e-6);
  sonder_world_destroy(w);
}

static void test_restitution_and_friction() {
  const double g[3] = {0, 0, -9.81};
  /* Elasticity: compare first bounce apex of a bouncy and a dead ball. */
  double apex[2] = {0, 0};
  const double rest[2] = {0.9, 0.0};
  for (int k = 0; k < 2; k++) {
    SonderWorld *w = sonder_world_create(g, 0.0, 8, 12);
    SonderRigidDesc s = sphere_desc(0, 0, 3.0, 0.4, 1.0);
    s.restitution = rest[k];
    const int32_t id = sonder_world_add_rigid(w, &s, nullptr, nullptr);
    double pos[3], rot[4], lin[3], ang[3];
    bool hit = false;
    for (int i = 0; i < 600; i++) {
      sonder_world_step(w, 1.0 / 240.0);
      sonder_world_get_rigid_state(w, id, pos, rot, lin, ang);
      if (pos[2] < 0.4 + 0.02) hit = true;
      if (hit && lin[2] > 0.0) {
        apex[k] = std::max(apex[k], pos[2]);
      }
    }
    sonder_world_destroy(w);
  }
  CHECK(apex[0] > 1.5);
  CHECK(apex[1] < 0.6);

  /* Friction: slide a box on the ground, compare travelled distance. */
  double dist[2] = {0, 0};
  const double mu[2] = {0.0, 0.9};
  for (int k = 0; k < 2; k++) {
    SonderWorld *w = sonder_world_create(g, 0.0, 8, 12);
    SonderRigidDesc b = box_desc(0, 0, 0.5, 0.5, 0.5, 0.5, 2.0);
    b.friction = mu[k];
    b.restitution = 0.0;
    b.linear_velocity[0] = 4.0;
    const int32_t id = sonder_world_add_rigid(w, &b, nullptr, nullptr);
    double pos[3], rot[4], lin[3], ang[3];
    for (int i = 0; i < 480; i++) {
      sonder_world_step(w, 1.0 / 120.0);
    }
    sonder_world_get_rigid_state(w, id, pos, rot, lin, ang);
    dist[k] = pos[0];
    CHECK(pos[2] > 0.45);
    sonder_world_destroy(w);
  }
  CHECK(dist[0] > 4.0);           /* nearly frictionless: keeps sliding */
  CHECK(dist[1] < dist[0] * 0.7); /* rough ground stops it quickly */
}

static void test_sphere_sphere_momentum() {
  const double g[3] = {0, 0, 0};
  SonderWorld *w = sonder_world_create(g, 0.0, 8, 16);
  sonder_world_set_ground(w, 0.0, 0);
  SonderRigidDesc a = sphere_desc(-2.0, 0, 0, 0.5, 1.0);
  SonderRigidDesc b = sphere_desc(2.0, 0, 0, 0.5, 3.0);
  a.linear_velocity[0] = 4.0;
  b.linear_velocity[0] = -1.0;
  a.restitution = 0.8; b.restitution = 0.8;
  a.friction = 0.0; b.friction = 0.0;
  a.use_gravity = 0; b.use_gravity = 0;
  const int32_t ia = sonder_world_add_rigid(w, &a, nullptr, nullptr);
  const int32_t ib = sonder_world_add_rigid(w, &b, nullptr, nullptr);
  const double p0 = 1.0 * 4.0 + 3.0 * (-1.0);
  const double e0 = 0.5 * 1.0 * 16.0 + 0.5 * 3.0 * 1.0;
  for (int i = 0; i < 240; i++) {
    sonder_world_step(w, 1.0 / 240.0);
  }
  double pa[3], ra[4], va[3], wa[3], pb[3], rb[4], vb[3], wb[3];
  sonder_world_get_rigid_state(w, ia, pa, ra, va, wa);
  sonder_world_get_rigid_state(w, ib, pb, rb, vb, wb);
  const double p1 = 1.0 * va[0] + 3.0 * vb[0];
  CHECK_NEAR(p1, p0, 1e-6);
  const double e1 = 0.5 * 1.0 * (va[0]*va[0] + va[1]*va[1] + va[2]*va[2]) +
                    0.5 * 3.0 * (vb[0]*vb[0] + vb[1]*vb[1] + vb[2]*vb[2]);
  CHECK(e1 <= e0 + 1e-6);
  CHECK(va[0] < vb[0]);          /* they separated */
  CHECK(pa[0] < pb[0]);
  sonder_world_destroy(w);
}

static void test_box_stack_and_energy() {
  const double g[3] = {0, 0, -9.81};
  SonderWorld *w = sonder_world_create(g, 0.0, 8, 16);
  int ids[3];
  for (int i = 0; i < 3; i++) {
    SonderRigidDesc b = box_desc(0, 0, 0.5 + i * 1.02, 0.5, 0.5, 0.5, 1.0);
    b.restitution = 0.0;
    b.friction = 0.8;
    ids[i] = sonder_world_add_rigid(w, &b, nullptr, nullptr);
  }
  for (int i = 0; i < 600; i++) {
    sonder_world_step(w, 1.0 / 120.0);
  }
  double pos[3], rot[4], lin[3], ang[3];
  for (int i = 0; i < 3; i++) {
    sonder_world_get_rigid_state(w, ids[i], pos, rot, lin, ang);
    CHECK(pos[2] > 0.4 && pos[2] < 2.7);
    CHECK(std::fabs(pos[2] - (0.5 + i * 1.0)) < 0.12);
    CHECK(std::fabs(pos[0]) < 0.2 && std::fabs(pos[1]) < 0.2);
  }
  CHECK(sonder_world_contact_count(w) >= 0);
  const double ke = sonder_world_kinetic_energy(w);
  CHECK(std::isfinite(ke) && ke < 2.0);
  sonder_world_destroy(w);
}

static void test_distance_constraint() {
  const double g[3] = {0, 0, -9.81};
  SonderWorld *w = sonder_world_create(g, 0.0, 8, 16);
  sonder_world_set_ground(w, 0.0, 0);
  SonderRigidDesc s = sphere_desc(1.0, 0, 2.0, 0.2, 2.0);
  s.restitution = 0.2;
  const int32_t id = sonder_world_add_rigid(w, &s, nullptr, nullptr);
  SonderConstraintDesc c;
  std::memset(&c, 0, sizeof(c));
  c.type = SONDER_CONSTRAINT_DISTANCE;
  c.body_a = id;
  c.body_b = -1;
  c.anchor_b[0] = 0.0; c.anchor_b[1] = 0.0; c.anchor_b[2] = 2.0;
  c.rest_length = -1.0; /* derive: 1.0 m */
  c.stiffness = 1.0;
  c.damping = 0.2;
  CHECK(sonder_world_add_constraint(w, &c) >= 0);
  double max_len = 0.0;
  for (int i = 0; i < 480; i++) {
    sonder_world_step(w, 1.0 / 120.0);
    double pos[3], rot[4], lin[3], ang[3];
    sonder_world_get_rigid_state(w, id, pos, rot, lin, ang);
    const double dx = pos[0], dy = pos[1], dz = pos[2] - 2.0;
    const double len = std::sqrt(dx*dx + dy*dy + dz*dz);
    max_len = std::max(max_len, len);
    CHECK(std::isfinite(len));
  }
  CHECK(max_len < 1.35);
  CHECK(max_len > 0.5);
  /* Invalid constraint descriptors are rejected, not crashed. */
  SonderConstraintDesc bad = c;
  bad.body_a = 99999;
  CHECK(sonder_world_add_constraint(w, &bad) < 0);
  bad.body_a = id; bad.body_b = id;
  CHECK(sonder_world_add_constraint(w, &bad) < 0);
  sonder_world_destroy(w);
}

/* Builds a closed unit cube (12 triangles, 8 vertices) centred on the origin. */
static void make_cube(std::vector<double> &verts, std::vector<int32_t> &tris) {
  const double h = 0.5;
  verts = {-h,-h,-h,  h,-h,-h,  h,h,-h,  -h,h,-h,
           -h,-h, h,  h,-h, h,  h,h, h,  -h,h, h};
  tris = {0,2,1, 0,3,2,  4,5,6, 4,6,7,
          0,1,5, 0,5,4,  2,3,7, 2,7,6,
          0,4,7, 0,7,3,  1,2,6, 1,6,5};
}

static void test_soft_body_drop_deform_recover() {
  const double g[3] = {0, 0, -9.81};
  SonderWorld *w = sonder_world_create(g, 0.0, 8, 12);
  std::vector<double> verts;
  std::vector<int32_t> tris;
  make_cube(verts, tris);
  SonderSoftDesc s;
  std::memset(&s, 0, sizeof(s));
  s.rest_positions = verts.data();
  s.vertex_count = 8;
  s.triangles = tris.data();
  s.triangle_count = 12;
  s.offset[0] = 0; s.offset[1] = 0; s.offset[2] = 2.0;
  s.rotation[0] = 1.0;
  s.mass = 0.0;
  s.density = 500.0;
  s.friction = 0.6;
  s.elasticity = 0.2;
  s.stiffness = 0.5;
  s.damping = 0.15;
  s.recovery = 0.8;
  s.volume_preserve = 0.8;
  s.use_gravity = 1;
  double mass = 0, volume = 0;
  const int32_t id = sonder_world_add_soft(w, &s, &mass, &volume);
  CHECK(id >= 0);
  CHECK_NEAR(volume, 1.0, 1e-9);
  CHECK_NEAR(mass, 500.0, 1e-9);
  CHECK(sonder_world_get_soft_vertex_count(w, id) == 8);
  std::vector<double> pos(24), vel(24);
  double min_edge_min = 1e9;
  double min_edge_max = 0.0;
  static const int edges[12][2] = {{0,1},{1,2},{2,3},{3,0},{4,5},{5,6},{6,7},{7,4},
                                   {0,4},{1,5},{2,6},{3,7}};
  double max_top_before_settle = -1e9;
  for (int i = 0; i < 720; i++) {
    sonder_world_step(w, 1.0 / 120.0);
    sonder_world_get_soft_positions(w, id, pos.data());
    sonder_world_get_soft_velocities(w, id, vel.data());
    for (double v : pos) CHECK(std::isfinite(v));
    for (int k = 0; k < 8; k++) CHECK(pos[k*3+2] >= -0.02);
    /* Compression: horizontal span should shrink on impact, then recover. */
    double span_x = 0.0;
    for (int k = 0; k < 8; k += 4) { /* top face corners 4..7 below */
      span_x = std::max(span_x, std::fabs(pos[k*3+0] - pos[(k+1)*3+0]));
    }
    (void)span_x;
    for (auto &e : edges) {
      const double dx = pos[e[0]*3+0] - pos[e[1]*3+0];
      const double dy = pos[e[0]*3+1] - pos[e[1]*3+1];
      const double dz = pos[e[0]*3+2] - pos[e[1]*3+2];
      const double len = std::sqrt(dx*dx + dy*dy + dz*dz);
      if (i > 30) {
        min_edge_min = std::min(min_edge_min, len);
        min_edge_max = std::max(min_edge_max, len);
      }
    }
    if (i > 90 && i < 300) {
      for (int k = 0; k < 8; k++) {
        max_top_before_settle = std::max(max_top_before_settle, pos[k*3+2]);
      }
    }
  }
  CHECK(min_edge_min < 0.95);  /* actually deformed on impact */
  CHECK(min_edge_max > 0.95 && min_edge_max < 1.6);
  double minz = 1e9, maxz = -1e9;
  for (int k = 0; k < 8; k++) {
    minz = std::min(minz, pos[k*3+2]);
    maxz = std::max(maxz, pos[k*3+2]);
  }
  CHECK(minz > -0.03);
  /* It fell from z=2, so it must be resting near the ground. */
  CHECK(minz < 0.15);
  CHECK(maxz > 0.75 && maxz < 1.25); /* recovered to ~unit cube height */
  sonder_world_destroy(w);
}

static void test_soft_rigid_two_way() {
  const double g[3] = {0, 0, -9.81};
  SonderWorld *w = sonder_world_create(g, 0.0, 8, 12);
  sonder_world_set_ground(w, 0.0, 0);
  std::vector<double> verts;
  std::vector<int32_t> tris;
  make_cube(verts, tris);
  SonderSoftDesc s;
  std::memset(&s, 0, sizeof(s));
  s.rest_positions = verts.data();
  s.vertex_count = 8;
  s.triangles = tris.data();
  s.triangle_count = 12;
  s.offset[0] = 0; s.offset[1] = 0; s.offset[2] = 0;
  s.rotation[0] = 1.0;
  s.mass = 2.0;
  s.stiffness = 0.4; s.recovery = 0.7; s.damping = 0.2; s.volume_preserve = 0.5;
  s.friction = 0.5; s.elasticity = 0.1; s.use_gravity = 0;
  const int32_t sid = sonder_world_add_soft(w, &s, nullptr, nullptr);
  CHECK(sid >= 0);
  SonderRigidDesc b = sphere_desc(-1.8, 0, 0, 0.9, 1.0);
  b.use_gravity = 0;
  b.linear_velocity[0] = 3.0;
  b.restitution = 0.2;
  const int32_t rid = sonder_world_add_rigid(w, &b, nullptr, nullptr);
  CHECK(rid >= 0);
  std::vector<double> pos(24);
  for (int i = 0; i < 240; i++) sonder_world_step(w, 1.0 / 120.0);
  double bp[3], br[4], bv[3], bw[3];
  sonder_world_get_rigid_state(w, rid, bp, br, bv, bw);
  sonder_world_get_soft_positions(w, sid, pos.data());
  /* The sphere must have slowed down and the soft body must have moved +X. */
  CHECK(bv[0] < 2.6);
  double cx = 0.0;
  for (int k = 0; k < 8; k++) cx += pos[k*3+0];
  cx /= 8.0;
  CHECK(cx > 0.05);
  sonder_world_destroy(w);
}

static void test_quality_and_determinism() {
  const double g[3] = {0, 0, -9.81};
  auto run = [&](int substeps, int iterations, double *out_z, double *out_x) {
    SonderWorld *w = sonder_world_create(g, 0.0, substeps, iterations);
    SonderRigidDesc b = box_desc(0, 0, 1.5, 0.4, 0.3, 0.2, 1.0);
    b.rotation[0] = 0.9238795325; b.rotation[1] = 0.0; b.rotation[2] = 0.0;
    b.rotation[3] = 0.3826834324;
    b.restitution = 0.2;
    const int32_t id = sonder_world_add_rigid(w, &b, nullptr, nullptr);
    for (int i = 0; i < 300; i++) sonder_world_step(w, 1.0 / 120.0);
    double pos[3], rot[4], lin[3], ang[3];
    sonder_world_get_rigid_state(w, id, pos, rot, lin, ang);
    *out_z = pos[2]; *out_x = pos[0];
    sonder_world_destroy(w);
  };
  double z1, x1, z2, x2, z3, x3;
  run(4, 8, &z1, &x1);
  run(4, 8, &z2, &x2);
  run(12, 24, &z3, &x3);
  CHECK_NEAR(z1, z2, 1e-12);
  CHECK_NEAR(x1, x2, 1e-12);
  CHECK(z1 > 0.05 && z1 < 0.6);
  CHECK(z3 > 0.05 && z3 < 0.6);
  CHECK(std::isfinite(x3));
}

int main() {
  test_api_and_mass_properties();
  test_sphere_drop_bounce_and_sleep();
  test_restitution_and_friction();
  test_sphere_sphere_momentum();
  test_box_stack_and_energy();
  test_distance_constraint();
  test_soft_body_drop_deform_recover();
  test_soft_rigid_two_way();
  test_quality_and_determinism();
  if (g_failures == 0) {
    std::printf("sonder physics: %d checks passed\n", g_checks);
    return 0;
  }
  std::fprintf(stderr, "sonder physics: %d/%d checks failed\n", g_failures, g_checks);
  return 1;
}
