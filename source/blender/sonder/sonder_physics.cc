/* SPDX-FileCopyrightText: 2026 MonoCross Studios
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Sonder native physics core.
 *
 * Rigid bodies:  spheres and oriented boxes, mass from explicit mass or
 *                density * volume, full inertia tensors, sequential-impulse
 *                contacts with Coulomb friction and restitution, distance
 *                constraints (world pin or body-body), fixed sub-stepping.
 * Soft bodies:   particle systems deformed with rotation-aware shape matching
 *                (Müller et al.), volume-aware recovery, internal damping,
 *                ground + rigid-body collisions with two-way impulses.
 * Everything uses double precision and is deterministic for a fixed step.
 */
#include "sonder_core.h"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstring>
#include <limits>
#include <new>
#include <vector>

namespace {

constexpr double kPi = 3.14159265358979323846;
constexpr double kRestThreshold = 0.5; /* m/s below which rigid restitution is ignored */
constexpr double kSoftRestThreshold = 0.15;
constexpr double kPenetrationSlop = 0.0005;
constexpr double kPositionCorrection = 0.6;
constexpr double kGroundFriction = 0.7;

struct Vec3 {
  double x = 0.0, y = 0.0, z = 0.0;
};

inline Vec3 make_vec3(double x, double y, double z)
{
  return Vec3{x, y, z};
}
inline Vec3 operator+(const Vec3 &a, const Vec3 &b)
{
  return {a.x + b.x, a.y + b.y, a.z + b.z};
}
inline Vec3 operator-(const Vec3 &a, const Vec3 &b)
{
  return {a.x - b.x, a.y - b.y, a.z - b.z};
}
inline Vec3 operator-(const Vec3 &a)
{
  return {-a.x, -a.y, -a.z};
}
inline Vec3 operator*(const Vec3 &a, double s)
{
  return {a.x * s, a.y * s, a.z * s};
}
inline Vec3 operator*(double s, const Vec3 &a)
{
  return a * s;
}
inline Vec3 operator/(const Vec3 &a, double s)
{
  return {a.x / s, a.y / s, a.z / s};
}
inline Vec3 &operator+=(Vec3 &a, const Vec3 &b)
{
  a.x += b.x;
  a.y += b.y;
  a.z += b.z;
  return a;
}
inline Vec3 &operator-=(Vec3 &a, const Vec3 &b)
{
  a.x -= b.x;
  a.y -= b.y;
  a.z -= b.z;
  return a;
}
inline Vec3 &operator*=(Vec3 &a, double s)
{
  a.x *= s;
  a.y *= s;
  a.z *= s;
  return a;
}
inline double dot(const Vec3 &a, const Vec3 &b)
{
  return a.x * b.x + a.y * b.y + a.z * b.z;
}
inline Vec3 cross(const Vec3 &a, const Vec3 &b)
{
  return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
inline double length_sq(const Vec3 &a)
{
  return dot(a, a);
}
inline double length(const Vec3 &a)
{
  return std::sqrt(length_sq(a));
}
inline Vec3 normalize(const Vec3 &a)
{
  const double len = length(a);
  return len > 1e-12 ? a / len : Vec3{0.0, 0.0, 1.0};
}
inline double clampd(double v, double lo, double hi)
{
  return v < lo ? lo : (v > hi ? hi : v);
}
inline bool finite_vec(const Vec3 &v)
{
  return std::isfinite(v.x) && std::isfinite(v.y) && std::isfinite(v.z);
}

struct Quat {
  double w = 1.0, x = 0.0, y = 0.0, z = 0.0;
};

inline Quat quat_mul(const Quat &a, const Quat &b)
{
  return {a.w * b.w - a.x * b.x - a.y * b.y - a.z * b.z,
          a.w * b.x + a.x * b.w + a.y * b.z - a.z * b.y,
          a.w * b.y - a.x * b.z + a.y * b.w + a.z * b.x,
          a.w * b.z + a.x * b.y - a.y * b.x + a.z * b.w};
}
inline Quat quat_normalize(const Quat &q)
{
  const double n = std::sqrt(q.w * q.w + q.x * q.x + q.y * q.y + q.z * q.z);
  if (n < 1e-12) {
    return Quat{};
  }
  return {q.w / n, q.x / n, q.y / n, q.z / n};
}
inline Vec3 quat_rotate(const Quat &q, const Vec3 &v)
{
  const Vec3 u{q.x, q.y, q.z};
  const Vec3 t = cross(u, v) * 2.0;
  return v + t * q.w + cross(u, t);
}

/* Row-major 3x3 matrix. */
struct Mat3 {
  double m[3][3] = {{0.0}};
};

inline Mat3 mat_identity()
{
  Mat3 r;
  r.m[0][0] = r.m[1][1] = r.m[2][2] = 1.0;
  return r;
}
inline Mat3 mat_from_quat(const Quat &q)
{
  const double xx = q.x * q.x, yy = q.y * q.y, zz = q.z * q.z;
  const double xy = q.x * q.y, xz = q.x * q.z, yz = q.y * q.z;
  const double wx = q.w * q.x, wy = q.w * q.y, wz = q.w * q.z;
  Mat3 r;
  r.m[0][0] = 1.0 - 2.0 * (yy + zz);
  r.m[0][1] = 2.0 * (xy - wz);
  r.m[0][2] = 2.0 * (xz + wy);
  r.m[1][0] = 2.0 * (xy + wz);
  r.m[1][1] = 1.0 - 2.0 * (xx + zz);
  r.m[1][2] = 2.0 * (yz - wx);
  r.m[2][0] = 2.0 * (xz - wy);
  r.m[2][1] = 2.0 * (yz + wx);
  r.m[2][2] = 1.0 - 2.0 * (xx + yy);
  return r;
}
inline Vec3 mat_mul(const Mat3 &a, const Vec3 &v)
{
  return {a.m[0][0] * v.x + a.m[0][1] * v.y + a.m[0][2] * v.z,
          a.m[1][0] * v.x + a.m[1][1] * v.y + a.m[1][2] * v.z,
          a.m[2][0] * v.x + a.m[2][1] * v.y + a.m[2][2] * v.z};
}
inline Vec3 mat_t_mul(const Mat3 &a, const Vec3 &v)
{
  return {a.m[0][0] * v.x + a.m[1][0] * v.y + a.m[2][0] * v.z,
          a.m[0][1] * v.x + a.m[1][1] * v.y + a.m[2][1] * v.z,
          a.m[0][2] * v.x + a.m[1][2] * v.y + a.m[2][2] * v.z};
}
inline Mat3 mat_mul(const Mat3 &a, const Mat3 &b)
{
  Mat3 r;
  for (int i = 0; i < 3; i++) {
    for (int j = 0; j < 3; j++) {
      r.m[i][j] = a.m[i][0] * b.m[0][j] + a.m[i][1] * b.m[1][j] + a.m[i][2] * b.m[2][j];
    }
  }
  return r;
}
inline Mat3 mat_transpose(const Mat3 &a)
{
  Mat3 r;
  for (int i = 0; i < 3; i++) {
    for (int j = 0; j < 3; j++) {
      r.m[i][j] = a.m[j][i];
    }
  }
  return r;
}
inline double mat_det(const Mat3 &a)
{
  return a.m[0][0] * (a.m[1][1] * a.m[2][2] - a.m[1][2] * a.m[2][1]) -
         a.m[0][1] * (a.m[1][0] * a.m[2][2] - a.m[1][2] * a.m[2][0]) +
         a.m[0][2] * (a.m[1][0] * a.m[2][1] - a.m[1][1] * a.m[2][0]);
}
bool mat_inverse(const Mat3 &a, Mat3 &out)
{
  const double det = mat_det(a);
  if (std::fabs(det) < 1e-15) {
    return false;
  }
  const double inv = 1.0 / det;
  out.m[0][0] = (a.m[1][1] * a.m[2][2] - a.m[1][2] * a.m[2][1]) * inv;
  out.m[0][1] = (a.m[0][2] * a.m[2][1] - a.m[0][1] * a.m[2][2]) * inv;
  out.m[0][2] = (a.m[0][1] * a.m[1][2] - a.m[0][2] * a.m[1][1]) * inv;
  out.m[1][0] = (a.m[1][2] * a.m[2][0] - a.m[1][0] * a.m[2][2]) * inv;
  out.m[1][1] = (a.m[0][0] * a.m[2][2] - a.m[0][2] * a.m[2][0]) * inv;
  out.m[1][2] = (a.m[0][2] * a.m[1][0] - a.m[0][0] * a.m[1][2]) * inv;
  out.m[2][0] = (a.m[1][0] * a.m[2][1] - a.m[1][1] * a.m[2][0]) * inv;
  out.m[2][1] = (a.m[0][1] * a.m[2][0] - a.m[0][0] * a.m[2][1]) * inv;
  out.m[2][2] = (a.m[0][0] * a.m[1][1] - a.m[0][1] * a.m[1][0]) * inv;
  return true;
}
/* Rotation closest to A (polar factor), Newton iteration R <- 0.5 (R + R^-T). */
bool mat_polar_rotation(const Mat3 &a, Mat3 &r_out)
{
  Mat3 r = a;
  for (int iter = 0; iter < 24; iter++) {
    Mat3 inv;
    if (!mat_inverse(r, inv)) {
      return false;
    }
    Mat3 rit = mat_transpose(inv);
    Mat3 next;
    double diff = 0.0;
    for (int i = 0; i < 3; i++) {
      for (int j = 0; j < 3; j++) {
        next.m[i][j] = 0.5 * (r.m[i][j] + rit.m[i][j]);
        const double d = next.m[i][j] - r.m[i][j];
        diff += d * d;
      }
    }
    r = next;
    if (diff < 1e-24) {
      break;
    }
  }
  if (mat_det(r) <= 0.0) {
    return false;
  }
  r_out = r;
  return true;
}

struct RigidBody {
  int32_t id = 0;
  int32_t shape = SONDER_SHAPE_SPHERE;
  Vec3 half{0.5, 0.5, 0.5};
  Vec3 pos{};
  Quat rot{};
  Vec3 linvel{};
  Vec3 angvel{};
  double inv_mass = 0.0;
  double mass = 0.0;
  double volume = 0.0;
  Vec3 inv_inertia_local{};
  Mat3 inv_inertia_world{};
  double friction = 0.5;
  double restitution = 0.3;
  double linear_damping = 0.01;
  double angular_damping = 0.02;
  bool is_static = false;
  bool use_gravity = true;
};

struct SoftBody {
  int32_t id = 0;
  std::vector<Vec3> rest_rel; /* rest world positions relative to rest COM */
  std::vector<Vec3> pos;
  std::vector<Vec3> vel;
  std::vector<Vec3> prev;
  std::vector<Vec3> pred;
  std::vector<int32_t> tris; /* validated triangle indices */
  double mass = 1.0;
  double vertex_mass = 1.0;
  double rest_volume = 0.0;
  double friction = 0.6;
  double elasticity = 0.3;
  double stiffness = 0.5;
  double damping = 0.2;
  double recovery = 0.8;
  double volume_preserve = 0.3;
  bool use_gravity = true;
  Mat3 last_rot{};
  /* SO(3) rotation part only for valid rotations. */
};

struct Constraint {
  int32_t type = SONDER_CONSTRAINT_DISTANCE;
  int32_t body_a = -1;
  int32_t body_b = -1;
  Vec3 anchor_a{};
  Vec3 anchor_b{};
  double rest_length = 0.0;
  double stiffness = 1.0;
  double damping = 0.1;
  bool valid = false;
};

struct Obb {
  Vec3 c{};
  Vec3 axis[3];
  double h[3] = {0.5, 0.5, 0.5};
};

}  // namespace

struct SonderWorld {
  Vec3 gravity{0.0, 0.0, -9.81};
  double ground_height = 0.0;
  bool ground_enabled = true;
  int32_t substeps = 4;
  int32_t iterations = 10;
  int32_t next_id = 1;
  std::vector<RigidBody> rigids;
  std::vector<SoftBody> softs;
  std::vector<Constraint> constraints;
  int32_t contact_count = 0;
  int32_t body_count = 0;
  int32_t total_contacts_last_step = 0;
};

namespace {

struct Contact {
  int32_t a = -1;
  int32_t b = -1; /* -1: static ground plane */
  Vec3 point{};
  Vec3 normal{}; /* from a towards b */
  double penetration = 0.0;
  double friction = 0.5;
  double restitution = 0.0;
  double bounce_target = 0.0;
};

struct SoftContact {
  int32_t particle = 0;
  int32_t rigid = -1; /* -1: ground plane */
  Vec3 normal{};
  Vec3 point{};
};

void update_inertia_world(RigidBody &b)
{
  if (b.is_static) {
    b.inv_inertia_world = Mat3{};
    return;
  }
  const Mat3 r = mat_from_quat(b.rot);
  Mat3 d;
  d.m[0][0] = b.inv_inertia_local.x;
  d.m[1][1] = b.inv_inertia_local.y;
  d.m[2][2] = b.inv_inertia_local.z;
  b.inv_inertia_world = mat_mul(mat_mul(r, d), mat_transpose(r));
}

void apply_impulse(RigidBody &b, const Vec3 &impulse, const Vec3 &r)
{
  if (b.is_static) {
    return;
  }
  b.linvel += impulse * b.inv_mass;
  b.angvel += mat_mul(b.inv_inertia_world, cross(r, impulse));
}

Obb make_obb(const RigidBody &b)
{
  Obb o;
  o.c = b.pos;
  const Mat3 r = mat_from_quat(b.rot);
  o.axis[0] = {r.m[0][0], r.m[1][0], r.m[2][0]};
  o.axis[1] = {r.m[0][1], r.m[1][1], r.m[2][1]};
  o.axis[2] = {r.m[0][2], r.m[1][2], r.m[2][2]};
  if (b.shape == SONDER_SHAPE_SPHERE) {
    o.h[0] = o.h[1] = o.h[2] = b.half.x;
  }
  else {
    o.h[0] = b.half.x;
    o.h[1] = b.half.y;
    o.h[2] = b.half.z;
  }
  return o;
}

Vec3 obb_support(const Obb &o, const Vec3 &dir)
{
  Vec3 p = o.c;
  for (int i = 0; i < 3; i++) {
    const double s = dot(o.axis[i], dir) >= 0.0 ? 1.0 : -1.0;
    p += o.axis[i] * (s * o.h[i]);
  }
  return p;
}

struct SatAxis {
  Vec3 normal{};
  double pen = std::numeric_limits<double>::infinity();
  double score = std::numeric_limits<double>::infinity();
  int type = -1; /* 0 A face, 1 B face, 2 edge */
  int index = -1;
};

bool test_sat_axis(const Obb &a, const Obb &b, Vec3 axis, int type, int index, SatAxis &best)
{
  const double len = length(axis);
  if (len < 1e-8) {
    return true; /* parallel cross product: not a separating axis */
  }
  axis = axis / len;
  double ra = 0.0, rb = 0.0;
  for (int i = 0; i < 3; i++) {
    ra += std::fabs(dot(axis, a.axis[i])) * a.h[i];
    rb += std::fabs(dot(axis, b.axis[i])) * b.h[i];
  }
  const double dist = dot(axis, b.c - a.c);
  const double overlap = ra + rb - std::fabs(dist);
  if (overlap <= 0.0) {
    return false;
  }
  if (dist < 0.0) {
    axis = -axis;
  }
  /* Faces are slightly preferred: edge-edge contacts are noisier. */
  const double score = overlap * (type == 2 ? 1.05 : 1.0);
  if (score < best.score) {
    best.normal = axis;
    best.pen = overlap;
    best.score = score;
    best.type = type;
    best.index = index;
  }
  return true;
}

void clip_polygon(std::vector<Vec3> &poly, const Vec3 &plane_n, double limit, const Vec3 &origin)
{
  if (poly.empty()) {
    return;
  }
  std::vector<Vec3> out;
  out.reserve(poly.size() + 2);
  const size_t n = poly.size();
  for (size_t i = 0; i < n; i++) {
    const Vec3 &p = poly[i];
    const Vec3 &q = poly[(i + 1) % n];
    const double dp = dot(p - origin, plane_n) - limit;
    const double dq = dot(q - origin, plane_n) - limit;
    if (dp <= 0.0) {
      out.push_back(p);
    }
    if ((dp < 0.0 && dq > 0.0) || (dp > 0.0 && dq < 0.0)) {
      const double t = dp / (dp - dq);
      out.push_back(p + (q - p) * t);
    }
  }
  poly.swap(out);
}

void collide_sphere_sphere(const RigidBody &a,
                           int32_t ia,
                           const RigidBody &b,
                           int32_t ib,
                           std::vector<Contact> &out)
{
  Vec3 d = b.pos - a.pos;
  double dist = length(d);
  const double ra = a.half.x, rb = b.half.x;
  Vec3 n = dist > 1e-12 ? d / dist : Vec3{0.0, 0.0, 1.0};
  const double pen = ra + rb - dist;
  if (pen <= 0.0) {
    return;
  }
  Contact c;
  c.a = ia;
  c.b = ib;
  c.normal = n;
  c.point = a.pos + n * (ra - 0.5 * pen);
  c.penetration = pen;
  c.friction = std::sqrt(std::max(0.0, a.friction * b.friction));
  c.restitution = std::max(a.restitution, b.restitution);
  out.push_back(c);
}

/* Normal points from the sphere towards the box. */
void collide_sphere_box(const RigidBody &sphere,
                        int32_t sphere_id,
                        const RigidBody &box,
                        int32_t box_id,
                        std::vector<Contact> &out)
{
  const Mat3 r = mat_from_quat(box.rot);
  const Vec3 rel_world = sphere.pos - box.pos;
  const Vec3 local = mat_t_mul(r, rel_world);
  const Vec3 h = box.half;
  const Vec3 closest{clampd(local.x, -h.x, h.x),
                     clampd(local.y, -h.y, h.y),
                     clampd(local.z, -h.z, h.z)};
  const Vec3 diff = local - closest;
  const double d2 = length_sq(diff);
  const double radius = sphere.half.x;
  const Vec3 closest_world = box.pos + mat_mul(r, closest);
  Contact c;
  c.a = sphere_id;
  c.b = box_id;
  c.friction = std::sqrt(std::max(0.0, sphere.friction * box.friction));
  c.restitution = std::max(sphere.restitution, box.restitution);
  if (d2 > 1e-16) {
    const double d = std::sqrt(d2);
    if (d >= radius) {
      return;
    }
    const Vec3 n_local = diff / d; /* box -> sphere */
    c.normal = mat_mul(r, -n_local); /* sphere -> box */
    c.penetration = radius - d;
    const Vec3 sphere_surface = sphere.pos + c.normal * radius;
    c.point = (sphere_surface + closest_world) * 0.5;
    out.push_back(c);
    return;
  }
  /* Sphere centre is inside the box: exit through the nearest face. */
  const double dx = h.x - std::fabs(local.x);
  const double dy = h.y - std::fabs(local.y);
  const double dz = h.z - std::fabs(local.z);
  int axis = 0;
  double min_dist = dx;
  if (dy < min_dist) {
    axis = 1;
    min_dist = dy;
  }
  if (dz < min_dist) {
    axis = 2;
    min_dist = dz;
  }
  const double sign = (axis == 0 ? local.x : (axis == 1 ? local.y : local.z)) >= 0.0 ? 1.0 : -1.0;
  Vec3 outward_local{0.0, 0.0, 0.0};
  if (axis == 0) {
    outward_local.x = sign;
  }
  else if (axis == 1) {
    outward_local.y = sign;
  }
  else {
    outward_local.z = sign;
  }
  const Vec3 outward = mat_mul(r, outward_local);
  Vec3 face_local = local;
  if (axis == 0) {
    face_local.x = sign * h.x;
  }
  else if (axis == 1) {
    face_local.y = sign * h.y;
  }
  else {
    face_local.z = sign * h.z;
  }
  const Vec3 face_world = box.pos + mat_mul(r, face_local);
  c.normal = -outward; /* sphere -> box (solver pushes the sphere outward) */
  c.penetration = radius + min_dist;
  c.point = (face_world + sphere.pos - outward * radius) * 0.5;
  out.push_back(c);
}

void collide_box_box(const RigidBody &a,
                     int32_t ia,
                     const RigidBody &b,
                     int32_t ib,
                     std::vector<Contact> &out)
{
  const Obb oa = make_obb(a);
  const Obb ob = make_obb(b);
  SatAxis best;
  for (int i = 0; i < 3; i++) {
    if (!test_sat_axis(oa, ob, oa.axis[i], 0, i, best)) {
      return;
    }
  }
  for (int i = 0; i < 3; i++) {
    if (!test_sat_axis(oa, ob, ob.axis[i], 1, i, best)) {
      return;
    }
  }
  int edge_idx = 0;
  for (int i = 0; i < 3; i++) {
    for (int j = 0; j < 3; j++, edge_idx++) {
      if (!test_sat_axis(oa, ob, cross(oa.axis[i], ob.axis[j]), 2, edge_idx, best)) {
        return;
      }
    }
  }
  if (best.type < 0) {
    return;
  }
  const double mu = std::sqrt(std::max(0.0, a.friction * b.friction));
  const double e = std::max(a.restitution, b.restitution);
  std::vector<Contact> generated;
  if (best.type == 0 || best.type == 1) {
    const bool ref_is_a = best.type == 0;
    const Obb &ref = ref_is_a ? oa : ob;
    const Obb &inc = ref_is_a ? ob : oa;
    const int fi = best.index;
    const Vec3 ref_normal = ref_is_a ? best.normal : -best.normal; /* ref -> incident */
    const double rsign = dot(ref.axis[fi], ref_normal) >= 0.0 ? 1.0 : -1.0;
    const Vec3 ref_face_n = ref.axis[fi] * rsign;
    const Vec3 ref_center = ref.c + ref_face_n * ref.h[fi];
    /* Incident face is the one facing the reference face most directly. */
    double best_dot = std::numeric_limits<double>::infinity();
    int ii = 0;
    double isign = 1.0;
    for (int k = 0; k < 3; k++) {
      for (int s = -1; s <= 1; s += 2) {
        const double d = dot(inc.axis[k] * double(s), ref_face_n);
        if (d < best_dot) {
          best_dot = d;
          ii = k;
          isign = double(s);
        }
      }
    }
    const Vec3 inc_face_n = inc.axis[ii] * isign;
    const Vec3 inc_center = inc.c + inc_face_n * inc.h[ii];
    const int i1 = (ii + 1) % 3;
    const int i2 = (ii + 2) % 3;
    const Vec3 u = inc.axis[i1] * inc.h[i1];
    const Vec3 v = inc.axis[i2] * inc.h[i2];
    std::vector<Vec3> poly{inc_center + u + v,
                           inc_center - u + v,
                           inc_center - u - v,
                           inc_center + u - v};
    const int s1 = (fi + 1) % 3;
    const int s2 = (fi + 2) % 3;
    clip_polygon(poly, ref.axis[s1], ref.h[s1], ref.c);
    clip_polygon(poly, -ref.axis[s1], ref.h[s1], ref.c);
    clip_polygon(poly, ref.axis[s2], ref.h[s2], ref.c);
    clip_polygon(poly, -ref.axis[s2], ref.h[s2], ref.c);
    for (const Vec3 &p : poly) {
      const double sep = dot(p - ref_center, ref_face_n);
      if (sep > 1e-9) {
        continue;
      }
      const double pen = -sep;
      if (pen <= 0.0) {
        continue;
      }
      Contact c;
      c.a = ia;
      c.b = ib;
      c.normal = best.normal;
      c.penetration = pen;
      c.point = p - ref_face_n * (0.5 * sep);
      c.friction = mu;
      c.restitution = e;
      generated.push_back(c);
    }
  }
  if (generated.empty()) {
    const Vec3 pa = obb_support(oa, best.normal);
    const Vec3 pb = obb_support(ob, -best.normal);
    Contact c;
    c.a = ia;
    c.b = ib;
    c.normal = best.normal;
    c.penetration = best.pen;
    c.point = (pa + pb) * 0.5;
    c.friction = mu;
    c.restitution = e;
    generated.push_back(c);
  }
  for (Contact &c : generated) {
    out.push_back(c);
  }
}

void init_contact_bounce(const SonderWorld *world, Contact &c)
{
  RigidBody &a = const_cast<RigidBody &>(world->rigids[c.a]);
  const Vec3 rA = c.point - a.pos;
  Vec3 vA = a.linvel + cross(a.angvel, rA);
  Vec3 vB{};
  if (c.b >= 0) {
    const RigidBody &b = world->rigids[c.b];
    const Vec3 rB = c.point - b.pos;
    vB = b.linvel + cross(b.angvel, rB);
  }
  const double vn = dot(vB - vA, c.normal);
  const double threshold = c.b < 0 ? kRestThreshold : kRestThreshold;
  const double e = (vn < -threshold) ? c.restitution : 0.0;
  c.bounce_target = -e * vn;
}

void solve_contact(SonderWorld *world, const Contact &c)
{
  RigidBody &a = world->rigids[c.a];
  RigidBody *b = c.b >= 0 ? &world->rigids[c.b] : nullptr;
  const Vec3 rA = c.point - a.pos;
  const Vec3 rB = b ? c.point - b->pos : Vec3{};
  Vec3 vA = a.linvel + cross(a.angvel, rA);
  Vec3 vB = b ? b->linvel + cross(b->angvel, rB) : Vec3{};
  double vn = dot(vB - vA, c.normal);
  double k = a.inv_mass + (b ? b->inv_mass : 0.0);
  if (!a.is_static) {
    k += dot(c.normal,
             cross(mat_mul(a.inv_inertia_world, cross(rA, c.normal)), rA));
  }
  if (b && !b->is_static) {
    k += dot(c.normal,
             cross(mat_mul(b->inv_inertia_world, cross(rB, c.normal)), rB));
  }
  if (k < 1e-14) {
    return;
  }
  double jn = (c.bounce_target - vn) / k;
  if (jn < 0.0) {
    jn = 0.0;
  }
  if (jn > 0.0) {
    const Vec3 J = c.normal * jn;
    apply_impulse(a, -J, rA);
    if (b) {
      apply_impulse(*b, J, rB);
    }
  }
  /* Friction. */
  vA = a.linvel + cross(a.angvel, rA);
  vB = b ? b->linvel + cross(b->angvel, rB) : Vec3{};
  Vec3 vrel = vB - vA;
  Vec3 tangent = vrel - c.normal * dot(vrel, c.normal);
  const double tan_len = length(tangent);
  if (tan_len > 1e-9) {
    const Vec3 t = tangent / tan_len;
    double kt = a.inv_mass + (b ? b->inv_mass : 0.0);
    if (!a.is_static) {
      kt += dot(t, cross(mat_mul(a.inv_inertia_world, cross(rA, t)), rA));
    }
    if (b && !b->is_static) {
      kt += dot(t, cross(mat_mul(b->inv_inertia_world, cross(rB, t)), rB));
    }
    if (kt > 1e-14) {
      const double max_f = c.friction * jn;
      double jt = clampd(-dot(vrel, t) / kt, -max_f, max_f);
      if (std::fabs(jt) > 1e-14) {
        const Vec3 J = t * jt;
        apply_impulse(a, -J, rA);
        if (b) {
          apply_impulse(*b, J, rB);
        }
      }
    }
  }
}

void solve_constraint_velocity(const SonderWorld *world, const Constraint &c, double dt)
{
  if (!c.valid) {
    return;
  }
  RigidBody &a = const_cast<RigidBody &>(world->rigids[c.body_a]);
  RigidBody *b = c.body_b >= 0 ? &const_cast<RigidBody &>(world->rigids[c.body_b]) : nullptr;
  const Vec3 rA = quat_rotate(a.rot, c.anchor_a);
  const Vec3 pA = a.pos + rA;
  Vec3 rB{};
  Vec3 pB = c.anchor_b;
  if (b) {
    rB = quat_rotate(b->rot, c.anchor_b);
    pB = b->pos + rB;
  }
  const Vec3 d = pB - pA;
  const double len = length(d);
  const Vec3 n = len > 1e-9 ? d / len : Vec3{0.0, 0.0, 1.0};
  const double error = len - c.rest_length;
  const Vec3 vA = a.linvel + cross(a.angvel, rA);
  const Vec3 vB = b ? (b->linvel + cross(b->angvel, rB)) : Vec3{};
  const double vn = dot(vB - vA, n);
  double k = a.inv_mass + (b ? b->inv_mass : 0.0);
  if (!a.is_static) {
    k += dot(n, cross(mat_mul(a.inv_inertia_world, cross(rA, n)), rA));
  }
  if (b && !b->is_static) {
    k += dot(n, cross(mat_mul(b->inv_inertia_world, cross(rB, n)), rB));
  }
  if (k < 1e-14) {
    return;
  }
  (void)error;
  (void)dt;
  /* Drive the relative normal velocity to zero.  Positional drift is removed
   * by correct_constraint_position() after the velocity iterations; keeping
   * the error term out of the iterative velocity solve avoids injecting the
   * same Baumgarte impulse once per iteration (which diverges for stiff
   * constraints). */
  const double rate = clampd(c.stiffness + c.damping * (1.0 - c.stiffness), 0.0, 1.0);
  const double j = (-rate * vn) / k;
  apply_impulse(a, -n * j, rA);
  if (b) {
    apply_impulse(*b, n * j, rB);
  }
}

void correct_constraint_position(SonderWorld *world, const Constraint &c)
{
  if (!c.valid) {
    return;
  }
  RigidBody &a = world->rigids[c.body_a];
  RigidBody *b = c.body_b >= 0 ? &world->rigids[c.body_b] : nullptr;
  const Vec3 pA = a.pos + quat_rotate(a.rot, c.anchor_a);
  const Vec3 pB = b ? (b->pos + quat_rotate(b->rot, c.anchor_b)) : c.anchor_b;
  const Vec3 d = pB - pA;
  const double len = length(d);
  const double error = len - c.rest_length;
  if (std::fabs(error) < 1e-9) {
    return;
  }
  const Vec3 n = len > 1e-9 ? d / len : Vec3{0.0, 0.0, 1.0};
  const double inv_sum = a.inv_mass + (b ? b->inv_mass : 0.0);
  if (inv_sum < 1e-14) {
    return;
  }
  const double corr = 0.8 * c.stiffness * error / inv_sum;
  if (!a.is_static) {
    a.pos += n * (corr * a.inv_mass);
  }
  if (b && !b->is_static) {
    b->pos -= n * (corr * b->inv_mass);
  }
}

double mesh_volume(const std::vector<Vec3> &pts, const std::vector<int32_t> &tris, const Vec3 &origin)
{
  double v6 = 0.0;
  for (size_t i = 0; i + 2 < tris.size(); i += 3) {
    const Vec3 a = pts[static_cast<size_t>(tris[i])] - origin;
    const Vec3 b = pts[static_cast<size_t>(tris[i + 1])] - origin;
    const Vec3 c = pts[static_cast<size_t>(tris[i + 2])] - origin;
    v6 += dot(a, cross(b, c));
  }
  return std::fabs(v6) / 6.0;
}

void step_soft_body(SonderWorld *world, SoftBody &s, double dt, int32_t &soft_contact_count)
{
  const size_t n = s.pos.size();
  if (n == 0) {
    return;
  }
  Vec3 cm{};
  for (size_t i = 0; i < n; i++) {
    if (s.use_gravity) {
      s.vel[i] += world->gravity * dt;
    }
    s.vel[i] *= std::exp(-0.02 * dt);
    s.prev[i] = s.pos[i];
    s.pred[i] = s.pos[i] + s.vel[i] * dt;
    cm += s.pred[i];
  }
  cm = cm / double(n);

  /* Rotation-aware shape matching. */
  Mat3 A;
  for (size_t i = 0; i < n; i++) {
    const Vec3 p = s.pred[i] - cm;
    const Vec3 &q = s.rest_rel[i];
    A.m[0][0] += p.x * q.x;
    A.m[0][1] += p.x * q.y;
    A.m[0][2] += p.x * q.z;
    A.m[1][0] += p.y * q.x;
    A.m[1][1] += p.y * q.y;
    A.m[1][2] += p.y * q.z;
    A.m[2][0] += p.z * q.x;
    A.m[2][1] += p.z * q.y;
    A.m[2][2] += p.z * q.z;
  }
  Mat3 rot;
  if (mat_polar_rotation(A, rot)) {
    s.last_rot = rot;
  }
  else {
    rot = s.last_rot;
  }
  /* Shape-matching stiffness is a time-invariant rate, not a raw per-substep
   * fraction: applying 0.5+ on every 1/1000 s sub-step would make even the
   * softest preset behave like rigid metal. */
  const double beta = 1.0 - std::exp(-clampd(s.stiffness * s.recovery, 0.0, 1.0) * 30.0 * dt);
  double scale = 1.0;
  if (s.volume_preserve > 0.0 && !s.tris.empty()) {
    const double vcur = mesh_volume(s.pred, s.tris, cm);
    if (vcur > 1e-9 && s.rest_volume > 1e-9) {
      /* Correct a fraction of the volume error, converting the volume ratio
       * to a linear scale (cube root).  Raising the raw ratio to a high power
       * is an unstable fixed-point iteration because scaling by k changes the
       * volume by k^3. */
      const double ratio = s.rest_volume / vcur;
      const double corrected = 1.0 + s.volume_preserve * (ratio - 1.0);
      scale = std::cbrt(clampd(corrected, 0.5, 1.5));
    }
  }
  if (beta > 0.0) {
    for (size_t i = 0; i < n; i++) {
      const Vec3 goal = cm + mat_mul(rot, s.rest_rel[i] * scale);
      s.pred[i] = s.pred[i] * (1.0 - beta) + goal * beta;
    }
  }

  /* Collisions. */
  std::vector<SoftContact> contacts;
  contacts.reserve(n);
  const double sphere_radius = 1.0; /* unused: particles are points */
  (void)sphere_radius;
  for (size_t i = 0; i < n; i++) {
    Vec3 &p = s.pred[i];
    if (world->ground_enabled && p.z < world->ground_height) {
      p.z = world->ground_height;
      SoftContact c;
      c.particle = int32_t(i);
      c.rigid = -1;
      c.normal = {0.0, 0.0, 1.0};
      c.point = p;
      contacts.push_back(c);
      soft_contact_count++;
    }
    for (size_t rj = 0; rj < world->rigids.size(); rj++) {
      const RigidBody &rb = world->rigids[rj];
      if (rb.shape == SONDER_SHAPE_SPHERE) {
        Vec3 d = p - rb.pos;
        const double dist = length(d);
        const double radius = rb.half.x;
        if (dist < radius) {
          Vec3 normal = dist > 1e-12 ? d / dist : Vec3{0.0, 0.0, 1.0};
          p = rb.pos + normal * radius;
          SoftContact c;
          c.particle = int32_t(i);
          c.rigid = int32_t(rj);
          c.normal = normal;
          c.point = p;
          contacts.push_back(c);
          soft_contact_count++;
        }
      }
      else {
        const Mat3 r = mat_from_quat(rb.rot);
        const Vec3 local = mat_t_mul(r, p - rb.pos);
        const Vec3 h = rb.half;
        if (std::fabs(local.x) < h.x && std::fabs(local.y) < h.y && std::fabs(local.z) < h.z) {
          const double dx = h.x - std::fabs(local.x);
          const double dy = h.y - std::fabs(local.y);
          const double dz = h.z - std::fabs(local.z);
          int axis = 0;
          double depth = dx;
          if (dy < depth) {
            axis = 1;
            depth = dy;
          }
          if (dz < depth) {
            axis = 2;
            depth = dz;
          }
          Vec3 nl{0.0, 0.0, 0.0};
          const double sgn = axis == 0 ? (local.x >= 0.0 ? 1.0 : -1.0)
                             : axis == 1 ? (local.y >= 0.0 ? 1.0 : -1.0)
                                         : (local.z >= 0.0 ? 1.0 : -1.0);
          if (axis == 0) {
            nl.x = sgn;
          }
          else if (axis == 1) {
            nl.y = sgn;
          }
          else {
            nl.z = sgn;
          }
          const Vec3 n = mat_mul(r, nl);
          p += n * depth;
          SoftContact c;
          c.particle = int32_t(i);
          c.rigid = int32_t(rj);
          c.normal = n;
          c.point = p;
          contacts.push_back(c);
          soft_contact_count++;
        }
      }
    }
  }

  /* Velocities from positions, then restitution/friction and two-way coupling. */
  Vec3 vcm{};
  for (size_t i = 0; i < n; i++) {
    s.vel[i] = (s.pred[i] - s.prev[i]) / dt;
    vcm += s.vel[i];
  }
  vcm = vcm / double(n);
  for (const SoftContact &c : contacts) {
    RigidBody *rb = c.rigid >= 0 ? &world->rigids[static_cast<size_t>(c.rigid)] : nullptr;
    const Vec3 surf_v = rb ? (rb->linvel + cross(rb->angvel, c.point - rb->pos)) : Vec3{};
    Vec3 &v = s.vel[static_cast<size_t>(c.particle)];
    Vec3 vrel = v - surf_v;
    const double vn = dot(vrel, c.normal);
    double jn = 0.0;
    if (vn < 0.0) {
      const double e = (-vn > kSoftRestThreshold) ? s.elasticity : 0.0;
      jn = -(1.0 + e) * vn;
      v += c.normal * jn;
      if (rb) {
        const double mu_s = std::sqrt(std::max(0.0, s.friction * rb->friction));
        const Vec3 impulse = c.normal * (-jn * s.vertex_mass);
        rb->linvel += impulse * rb->inv_mass;
        rb->angvel += mat_mul(rb->inv_inertia_world, cross(c.point - rb->pos, impulse));
        (void)mu_s;
      }
    }
    vrel = v - surf_v;
    Vec3 vt = vrel - c.normal * dot(vrel, c.normal);
    const double vt_len = length(vt);
    if (vt_len > 1e-9) {
      const double friction = rb ? std::sqrt(std::max(0.0, s.friction * rb->friction)) : kGroundFriction * s.friction;
      const double jt = std::min(vt_len, friction * std::max(0.0, jn));
      const Vec3 dv = (vt / vt_len) * jt;
      v -= dv;
      if (rb && jt > 0.0) {
        const Vec3 impulse = dv * s.vertex_mass;
        rb->linvel += impulse * rb->inv_mass;
        rb->angvel += mat_mul(rb->inv_inertia_world, cross(c.point - rb->pos, impulse));
      }
    }
  }
  /* Internal damping: only relative motion, so the whole body keeps its momentum. */
  const double damp_factor = std::exp(-clampd(s.damping, 0.0, 1.0) * 25.0 * dt);
  if (damp_factor < 0.999999) {
    Vec3 vcm_after{};
    for (size_t i = 0; i < n; i++) {
      vcm_after += s.vel[i];
    }
    vcm_after = vcm_after / double(n);
    for (size_t i = 0; i < n; i++) {
      s.vel[i] = vcm_after + (s.vel[i] - vcm_after) * damp_factor;
    }
  }
  for (size_t i = 0; i < n; i++) {
    s.pos[i] = s.pred[i];
  }
  (void)vcm;
}

void ensure_constraint_valid(SonderWorld *world, Constraint &c, const SonderConstraintDesc &d)
{
  (void)world;
  c.type = SONDER_CONSTRAINT_DISTANCE;
  c.body_a = d.body_a;
  c.body_b = d.body_b;
  c.anchor_a = make_vec3(d.anchor_a[0], d.anchor_a[1], d.anchor_a[2]);
  c.anchor_b = make_vec3(d.anchor_b[0], d.anchor_b[1], d.anchor_b[2]);
  c.stiffness = clampd(d.stiffness, 0.0, 1.0);
  c.damping = clampd(d.damping, 0.0, 1.0);
  c.valid = true;
}

}  // namespace

namespace {

RigidBody *find_rigid(SonderWorld *w, int32_t id)
{
  for (RigidBody &b : w->rigids) {
    if (b.id == id) {
      return &b;
    }
  }
  return nullptr;
}
const RigidBody *find_rigid_const(const SonderWorld *w, int32_t id)
{
  for (const RigidBody &b : w->rigids) {
    if (b.id == id) {
      return &b;
    }
  }
  return nullptr;
}
const SoftBody *find_soft_const(const SonderWorld *w, int32_t id)
{
  for (const SoftBody &s : w->softs) {
    if (s.id == id) {
      return &s;
    }
  }
  return nullptr;
}

void substep(SonderWorld *w, double dt)
{
  /* 1. Integrate rigid bodies. */
  for (RigidBody &b : w->rigids) {
    if (b.is_static) {
      continue;
    }
    if (b.use_gravity) {
      b.linvel += w->gravity * dt;
    }
    b.linvel *= std::exp(-b.linear_damping * dt);
    b.angvel *= std::exp(-b.angular_damping * dt);
    b.pos += b.linvel * dt;
    const Quat wq{0.0, b.angvel.x, b.angvel.y, b.angvel.z};
    const Quat dq = quat_mul(wq, b.rot);
    b.rot = quat_normalize(
        Quat{b.rot.w + 0.5 * dt * dq.w,
             b.rot.x + 0.5 * dt * dq.x,
             b.rot.y + 0.5 * dt * dq.y,
             b.rot.z + 0.5 * dt * dq.z});
    update_inertia_world(b);
  }

  /* 2. Collision detection. */
  std::vector<Contact> contacts;
  contacts.reserve(w->rigids.size() * 4 + 8);
  if (w->ground_enabled) {
    for (size_t i = 0; i < w->rigids.size(); i++) {
      const RigidBody &b = w->rigids[i];
      if (b.shape == SONDER_SHAPE_SPHERE) {
        const double bottom = b.pos.z - b.half.x;
        if (bottom < w->ground_height) {
          Contact c;
          c.a = int32_t(i);
          c.b = -1;
          c.normal = {0.0, 0.0, -1.0};
          c.point = {b.pos.x, b.pos.y, w->ground_height};
          c.penetration = w->ground_height - bottom;
          c.friction = std::sqrt(std::max(0.0, b.friction * kGroundFriction));
          c.restitution = b.restitution;
          contacts.push_back(c);
        }
      }
      else {
        const Mat3 r = mat_from_quat(b.rot);
        for (int sx = -1; sx <= 1; sx += 2) {
          for (int sy = -1; sy <= 1; sy += 2) {
            for (int sz = -1; sz <= 1; sz += 2) {
              const Vec3 local{sx * b.half.x, sy * b.half.y, sz * b.half.z};
              const Vec3 corner = b.pos + mat_mul(r, local);
              if (corner.z < w->ground_height) {
                Contact c;
                c.a = int32_t(i);
                c.b = -1;
                c.normal = {0.0, 0.0, -1.0};
                c.point = {corner.x, corner.y, w->ground_height};
                c.penetration = w->ground_height - corner.z;
                c.friction = std::sqrt(std::max(0.0, b.friction * kGroundFriction));
                c.restitution = b.restitution;
                contacts.push_back(c);
              }
            }
          }
        }
      }
    }
  }
  for (size_t i = 0; i < w->rigids.size(); i++) {
    for (size_t j = i + 1; j < w->rigids.size(); j++) {
      const RigidBody &a = w->rigids[i];
      const RigidBody &b = w->rigids[j];
      if (a.is_static && b.is_static) {
        continue;
      }
      const bool a_sph = a.shape == SONDER_SHAPE_SPHERE;
      const bool b_sph = b.shape == SONDER_SHAPE_SPHERE;
      if (a_sph && b_sph) {
        collide_sphere_sphere(a, int32_t(i), b, int32_t(j), contacts);
      }
      else if (a_sph && !b_sph) {
        collide_sphere_box(a, int32_t(i), b, int32_t(j), contacts);
      }
      else if (!a_sph && b_sph) {
        collide_sphere_box(b, int32_t(j), a, int32_t(i), contacts);
      }
      else {
        collide_box_box(a, int32_t(i), b, int32_t(j), contacts);
      }
    }
  }
  for (Contact &c : contacts) {
    init_contact_bounce(w, c);
  }

  /* 3. Sequential impulse solve. */
  for (int32_t iter = 0; iter < w->iterations; iter++) {
    for (const Contact &c : contacts) {
      solve_contact(w, c);
    }
    for (const Constraint &c : w->constraints) {
      solve_constraint_velocity(w, c, dt);
    }
  }

  /* 4. Position correction: once per body pair using the deepest contact. */
  for (size_t i = 0; i < contacts.size(); i++) {
    const Contact &ci = contacts[i];
    bool handled = false;
    for (size_t j = 0; j < i; j++) {
      if (contacts[j].a == ci.a && contacts[j].b == ci.b) {
        handled = true;
        break;
      }
    }
    if (handled) {
      continue;
    }
    double max_pen = ci.penetration;
    size_t best = i;
    for (size_t j = i + 1; j < contacts.size(); j++) {
      if (contacts[j].a == ci.a && contacts[j].b == ci.b && contacts[j].penetration > max_pen) {
        max_pen = contacts[j].penetration;
        best = j;
      }
    }
    const Contact &c = contacts[best];
    const RigidBody &a = w->rigids[c.a];
    const RigidBody *b = c.b >= 0 ? &w->rigids[c.b] : nullptr;
    const double inv_sum = a.inv_mass + (b ? b->inv_mass : 0.0);
    if (inv_sum < 1e-14) {
      continue;
    }
    const double pen = max_pen - kPenetrationSlop;
    if (pen <= 0.0) {
      continue;
    }
    const double corr = kPositionCorrection * pen / inv_sum;
    if (!a.is_static) {
      w->rigids[c.a].pos -= c.normal * (corr * a.inv_mass);
    }
    if (b && !b->is_static) {
      w->rigids[c.b].pos += c.normal * (corr * b->inv_mass);
    }
  }
  for (const Constraint &c : w->constraints) {
    correct_constraint_position(w, c);
  }

  /* 5. Soft bodies. */
  int32_t soft_contacts = 0;
  for (SoftBody &s : w->softs) {
    step_soft_body(w, s, dt, soft_contacts);
  }
  w->contact_count = int32_t(contacts.size());
  w->total_contacts_last_step = int32_t(contacts.size()) + soft_contacts;
}

}  // namespace

extern "C" {

uint32_t sonder_core_api_version(void)
{
  return SONDER_CORE_API_VERSION;
}

const char *sonder_core_version_string(void)
{
  return "1.0.0";
}

SonderWorld *sonder_world_create(const double gravity[3],
                                 double ground_height,
                                 int32_t substeps,
                                 int32_t iterations)
{
  SonderWorld *w = new (std::nothrow) SonderWorld();
  if (!w) {
    return nullptr;
  }
  if (gravity) {
    w->gravity = {gravity[0], gravity[1], gravity[2]};
  }
  w->ground_height = ground_height;
  w->substeps = std::max(1, std::min(32, substeps));
  w->iterations = std::max(1, std::min(64, iterations));
  return w;
}

void sonder_world_destroy(SonderWorld *world)
{
  delete world;
}

void sonder_world_set_gravity(SonderWorld *world, const double gravity[3])
{
  if (world && gravity) {
    world->gravity = {gravity[0], gravity[1], gravity[2]};
  }
}

void sonder_world_set_ground(SonderWorld *world, double ground_height, int32_t enabled)
{
  if (world) {
    world->ground_height = ground_height;
    world->ground_enabled = enabled != 0;
  }
}

void sonder_world_set_quality(SonderWorld *world, int32_t substeps, int32_t iterations)
{
  if (world) {
    world->substeps = std::max(1, std::min(32, substeps));
    world->iterations = std::max(1, std::min(64, iterations));
  }
}

int32_t sonder_world_add_rigid(SonderWorld *world,
                               const SonderRigidDesc *desc,
                               double *out_mass,
                               double *out_volume)
{
  if (!world || !desc) {
    return -1;
  }
  if (desc->shape != SONDER_SHAPE_SPHERE && desc->shape != SONDER_SHAPE_BOX) {
    return -1;
  }
  RigidBody b;
  b.id = world->next_id++;
  b.shape = desc->shape;
  b.pos = make_vec3(desc->position[0], desc->position[1], desc->position[2]);
  const double qn = std::sqrt(desc->rotation[0] * desc->rotation[0] +
                              desc->rotation[1] * desc->rotation[1] +
                              desc->rotation[2] * desc->rotation[2] +
                              desc->rotation[3] * desc->rotation[3]);
  if (qn > 1e-12) {
    b.rot = {desc->rotation[0] / qn,
             desc->rotation[1] / qn,
             desc->rotation[2] / qn,
             desc->rotation[3] / qn};
  }
  b.linvel = make_vec3(desc->linear_velocity[0], desc->linear_velocity[1], desc->linear_velocity[2]);
  b.angvel = make_vec3(desc->angular_velocity[0], desc->angular_velocity[1], desc->angular_velocity[2]);
  b.is_static = desc->is_static != 0;
  b.use_gravity = desc->use_gravity != 0;
  b.friction = clampd(desc->friction, 0.0, 2.0);
  b.restitution = clampd(desc->restitution, 0.0, 1.0);
  b.linear_damping = std::max(0.0, desc->linear_damping);
  b.angular_damping = std::max(0.0, desc->angular_damping);
  if (b.shape == SONDER_SHAPE_SPHERE) {
    const double radius = std::max(1e-4, desc->half_extents[0]);
    b.half = {radius, radius, radius};
    b.volume = (4.0 / 3.0) * kPi * radius * radius * radius;
  }
  else {
    b.half = {std::max(1e-4, desc->half_extents[0]),
              std::max(1e-4, desc->half_extents[1]),
              std::max(1e-4, desc->half_extents[2])};
    b.volume = 8.0 * b.half.x * b.half.y * b.half.z;
  }
  if (b.is_static) {
    b.mass = 0.0;
    b.inv_mass = 0.0;
    b.inv_inertia_local = {};
  }
  else {
    b.mass = desc->mass > 0.0 ? desc->mass : std::max(1e-6, desc->density) * b.volume;
    b.mass = std::max(1e-9, b.mass);
    b.inv_mass = 1.0 / b.mass;
    if (b.shape == SONDER_SHAPE_SPHERE) {
      const double inertia = 0.4 * b.mass * b.half.x * b.half.x;
      const double inv = 1.0 / std::max(1e-12, inertia);
      b.inv_inertia_local = {inv, inv, inv};
    }
    else {
      const double hx = b.half.x, hy = b.half.y, hz = b.half.z;
      const double ix = (b.mass / 3.0) * (hy * hy + hz * hz);
      const double iy = (b.mass / 3.0) * (hx * hx + hz * hz);
      const double iz = (b.mass / 3.0) * (hx * hx + hy * hy);
      b.inv_inertia_local = {1.0 / std::max(1e-12, ix),
                             1.0 / std::max(1e-12, iy),
                             1.0 / std::max(1e-12, iz)};
    }
  }
  update_inertia_world(b);
  if (out_mass) {
    *out_mass = b.mass;
  }
  if (out_volume) {
    *out_volume = b.volume;
  }
  world->rigids.push_back(b);
  world->body_count = int32_t(world->rigids.size() + world->softs.size());
  return b.id;
}

int32_t sonder_world_add_soft(SonderWorld *world,
                              const SonderSoftDesc *desc,
                              double *out_mass,
                              double *out_volume)
{
  if (!world || !desc || desc->vertex_count <= 0 || !desc->rest_positions) {
    return -1;
  }
  SoftBody s;
  s.id = world->next_id++;
  const size_t n = static_cast<size_t>(desc->vertex_count);
  Quat q0{};
  const double qn = std::sqrt(desc->rotation[0] * desc->rotation[0] +
                              desc->rotation[1] * desc->rotation[1] +
                              desc->rotation[2] * desc->rotation[2] +
                              desc->rotation[3] * desc->rotation[3]);
  if (qn > 1e-12) {
    q0 = {desc->rotation[0] / qn,
          desc->rotation[1] / qn,
          desc->rotation[2] / qn,
          desc->rotation[3] / qn};
  }
  const Vec3 offset = make_vec3(desc->offset[0], desc->offset[1], desc->offset[2]);
  std::vector<Vec3> rest_world(n);
  Vec3 c0{};
  for (size_t i = 0; i < n; i++) {
    const Vec3 local = make_vec3(desc->rest_positions[i * 3 + 0],
                                 desc->rest_positions[i * 3 + 1],
                                 desc->rest_positions[i * 3 + 2]);
    rest_world[i] = quat_rotate(q0, local) + offset;
    c0 += rest_world[i];
  }
  c0 = c0 / double(n);
  s.rest_rel.resize(n);
  for (size_t i = 0; i < n; i++) {
    s.rest_rel[i] = rest_world[i] - c0;
  }
  s.tris.clear();
  if (desc->triangles && desc->triangle_count > 0) {
    s.tris.reserve(static_cast<size_t>(desc->triangle_count) * 3);
    for (int32_t t = 0; t < desc->triangle_count; t++) {
      const int32_t a = desc->triangles[t * 3 + 0];
      const int32_t b = desc->triangles[t * 3 + 1];
      const int32_t c = desc->triangles[t * 3 + 2];
      if (a >= 0 && b >= 0 && c >= 0 && a < desc->vertex_count && b < desc->vertex_count &&
          c < desc->vertex_count && a != b && b != c && a != c)
      {
        s.tris.push_back(a);
        s.tris.push_back(b);
        s.tris.push_back(c);
      }
    }
  }
  double volume = 0.0;
  if (!s.tris.empty()) {
    volume = mesh_volume(rest_world, s.tris, c0);
  }
  if (volume < 1e-9) {
    /* Open mesh: fall back to half of its bounding box volume. */
    Vec3 lo = rest_world[0], hi = rest_world[0];
    for (size_t i = 1; i < n; i++) {
      lo.x = std::min(lo.x, rest_world[i].x);
      lo.y = std::min(lo.y, rest_world[i].y);
      lo.z = std::min(lo.z, rest_world[i].z);
      hi.x = std::max(hi.x, rest_world[i].x);
      hi.y = std::max(hi.y, rest_world[i].y);
      hi.z = std::max(hi.z, rest_world[i].z);
    }
    volume = 0.5 * (hi.x - lo.x) * (hi.y - lo.y) * (hi.z - lo.z);
  }
  volume = std::max(1e-9, volume);
  s.rest_volume = volume;
  s.mass = desc->mass > 0.0 ? desc->mass : std::max(1e-6, desc->density) * volume;
  s.mass = std::max(1e-9, s.mass);
  s.vertex_mass = s.mass / double(n);
  s.friction = clampd(desc->friction, 0.0, 2.0);
  s.elasticity = clampd(desc->elasticity, 0.0, 1.0);
  s.stiffness = clampd(desc->stiffness, 0.0, 1.0);
  s.damping = clampd(desc->damping, 0.0, 1.0);
  s.recovery = clampd(desc->recovery, 0.0, 1.0);
  s.volume_preserve = clampd(desc->volume_preserve, 0.0, 1.0);
  s.use_gravity = desc->use_gravity != 0;
  s.pos = rest_world;
  s.vel.resize(n);
  s.prev.resize(n);
  s.pred.resize(n);
  const Vec3 v0 = make_vec3(desc->linear_velocity[0], desc->linear_velocity[1], desc->linear_velocity[2]);
  for (size_t i = 0; i < n; i++) {
    s.vel[i] = v0;
  }
  s.last_rot = mat_from_quat(q0);
  if (out_mass) {
    *out_mass = s.mass;
  }
  if (out_volume) {
    *out_volume = volume;
  }
  world->softs.push_back(std::move(s));
  world->body_count = int32_t(world->rigids.size() + world->softs.size());
  return world->softs.back().id;
}

int32_t sonder_world_add_constraint(SonderWorld *world, const SonderConstraintDesc *desc)
{
  if (!world || !desc || desc->type != SONDER_CONSTRAINT_DISTANCE) {
    return -1;
  }
  const int32_t ia = desc->body_a;
  const int32_t ib = desc->body_b;
  RigidBody *a = find_rigid(world, ia);
  RigidBody *b = ib >= 0 ? find_rigid(world, ib) : nullptr;
  if (!a || (ib >= 0 && (!b || ia == ib))) {
    return -1;
  }
  Constraint c;
  ensure_constraint_valid(world, c, *desc);
  c.body_a = int32_t(a - world->rigids.data());
  c.body_b = b ? int32_t(b - world->rigids.data()) : -1;
  if (desc->rest_length < 0.0) {
    const Vec3 pA = a->pos + quat_rotate(a->rot, c.anchor_a);
    const Vec3 pB = b ? (b->pos + quat_rotate(b->rot, c.anchor_b)) : c.anchor_b;
    c.rest_length = length(pB - pA);
  }
  else {
    c.rest_length = desc->rest_length;
  }
  world->constraints.push_back(c);
  return int32_t(world->constraints.size() - 1);
}

void sonder_world_step(SonderWorld *world, double dt)
{
  if (!world || !(dt > 0.0) || !std::isfinite(dt)) {
    return;
  }
  dt = std::min(dt, 0.25);
  const int32_t steps = std::max(1, world->substeps);
  const double sub_dt = dt / double(steps);
  for (int32_t s = 0; s < steps; s++) {
    substep(world, sub_dt);
  }
}

void sonder_world_get_rigid_state(const SonderWorld *world,
                                  int32_t body_id,
                                  double out_position[3],
                                  double out_rotation[4],
                                  double out_linear_velocity[3],
                                  double out_angular_velocity[3])
{
  const RigidBody *b = find_rigid_const(world, body_id);
  if (!b) {
    return;
  }
  if (out_position) {
    out_position[0] = b->pos.x;
    out_position[1] = b->pos.y;
    out_position[2] = b->pos.z;
  }
  if (out_rotation) {
    out_rotation[0] = b->rot.w;
    out_rotation[1] = b->rot.x;
    out_rotation[2] = b->rot.y;
    out_rotation[3] = b->rot.z;
  }
  if (out_linear_velocity) {
    out_linear_velocity[0] = b->linvel.x;
    out_linear_velocity[1] = b->linvel.y;
    out_linear_velocity[2] = b->linvel.z;
  }
  if (out_angular_velocity) {
    out_angular_velocity[0] = b->angvel.x;
    out_angular_velocity[1] = b->angvel.y;
    out_angular_velocity[2] = b->angvel.z;
  }
}

void sonder_world_set_rigid_state(SonderWorld *world,
                                  int32_t body_id,
                                  const double position[3],
                                  const double rotation[4],
                                  const double linear_velocity[3],
                                  const double angular_velocity[3])
{
  RigidBody *b = find_rigid(world, body_id);
  if (!b) {
    return;
  }
  if (position) {
    b->pos = make_vec3(position[0], position[1], position[2]);
  }
  if (rotation) {
    const double qn = std::sqrt(rotation[0] * rotation[0] + rotation[1] * rotation[1] +
                                rotation[2] * rotation[2] + rotation[3] * rotation[3]);
    if (qn > 1e-12) {
      b->rot = {rotation[0] / qn, rotation[1] / qn, rotation[2] / qn, rotation[3] / qn};
    }
  }
  if (linear_velocity) {
    b->linvel = make_vec3(linear_velocity[0], linear_velocity[1], linear_velocity[2]);
  }
  if (angular_velocity) {
    b->angvel = make_vec3(angular_velocity[0], angular_velocity[1], angular_velocity[2]);
  }
  update_inertia_world(*b);
}

void sonder_world_apply_impulse(SonderWorld *world,
                                int32_t body_id,
                                const double impulse[3],
                                const double world_point[3])
{
  RigidBody *b = find_rigid(world, body_id);
  if (!b || b->is_static || !impulse) {
    return;
  }
  const Vec3 J = make_vec3(impulse[0], impulse[1], impulse[2]);
  Vec3 r{};
  if (world_point) {
    r = make_vec3(world_point[0], world_point[1], world_point[2]) - b->pos;
  }
  apply_impulse(*b, J, r);
}

int32_t sonder_world_get_soft_positions(const SonderWorld *world,
                                        int32_t body_id,
                                        double *out_positions)
{
  const SoftBody *s = find_soft_const(world, body_id);
  if (!s) {
    return -1;
  }
  if (out_positions) {
    for (size_t i = 0; i < s->pos.size(); i++) {
      out_positions[i * 3 + 0] = s->pos[i].x;
      out_positions[i * 3 + 1] = s->pos[i].y;
      out_positions[i * 3 + 2] = s->pos[i].z;
    }
  }
  return int32_t(s->pos.size());
}

int32_t sonder_world_get_soft_velocities(const SonderWorld *world,
                                         int32_t body_id,
                                         double *out_velocities)
{
  const SoftBody *s = find_soft_const(world, body_id);
  if (!s) {
    return -1;
  }
  if (out_velocities) {
    for (size_t i = 0; i < s->vel.size(); i++) {
      out_velocities[i * 3 + 0] = s->vel[i].x;
      out_velocities[i * 3 + 1] = s->vel[i].y;
      out_velocities[i * 3 + 2] = s->vel[i].z;
    }
  }
  return int32_t(s->vel.size());
}

int32_t sonder_world_get_soft_vertex_count(const SonderWorld *world, int32_t body_id)
{
  const SoftBody *s = find_soft_const(world, body_id);
  return s ? int32_t(s->pos.size()) : -1;
}

double sonder_world_get_rigid_mass(const SonderWorld *world, int32_t body_id)
{
  const RigidBody *b = find_rigid_const(world, body_id);
  return b ? b->mass : -1.0;
}

double sonder_world_get_soft_mass(const SonderWorld *world, int32_t body_id)
{
  const SoftBody *s = find_soft_const(world, body_id);
  return s ? s->mass : -1.0;
}

double sonder_world_kinetic_energy(const SonderWorld *world)
{
  if (!world) {
    return 0.0;
  }
  double energy = 0.0;
  for (const RigidBody &b : world->rigids) {
    if (b.is_static) {
      continue;
    }
    energy += 0.5 * b.mass * length_sq(b.linvel);
    const Vec3 w_local = mat_t_mul(mat_from_quat(b.rot), b.angvel);
    energy += 0.5 * (w_local.x * w_local.x / std::max(1e-12, b.inv_inertia_local.x) +
                     w_local.y * w_local.y / std::max(1e-12, b.inv_inertia_local.y) +
                     w_local.z * w_local.z / std::max(1e-12, b.inv_inertia_local.z));
  }
  for (const SoftBody &s : world->softs) {
    for (size_t i = 0; i < s.vel.size(); i++) {
      energy += 0.5 * s.vertex_mass * length_sq(s.vel[i]);
    }
  }
  return energy;
}

int32_t sonder_world_contact_count(const SonderWorld *world)
{
  return world ? world->total_contacts_last_step : 0;
}

int32_t sonder_world_body_count(const SonderWorld *world)
{
  return world ? world->body_count : 0;
}

}  // extern "C"
