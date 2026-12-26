/* SPDX-FileCopyrightText: 2026 MonoCross Studios
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Sonder native core: C ABI consumed by the Sonder Python layer through ctypes.
 * All vectors are right-handed with +Z up (the Blender convention).  Quaternions
 * are stored as (w, x, y, z).  Distances are metres, masses kilograms, time
 * seconds.  The library is standalone (no Blender headers) so it can be linked
 * for the host test-suite and cross-compiled for Android from the same source.
 */
#ifndef SONDER_CORE_H
#define SONDER_CORE_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define SONDER_CORE_API_VERSION 1u
#define SONDER_SHAPE_SPHERE 0
#define SONDER_SHAPE_BOX 1
#define SONDER_CONSTRAINT_DISTANCE 0
#define SONDER_SOFT_BODY_CAPABILITY 1

typedef struct SonderWorld SonderWorld;

typedef struct SonderRigidDesc {
  int32_t shape; /* SONDER_SHAPE_SPHERE or SONDER_SHAPE_BOX */
  double half_extents[3]; /* box half extents; sphere uses half_extents[0] as radius */
  double position[3];
  double rotation[4]; /* w, x, y, z; all zero means identity */
  double linear_velocity[3];
  double angular_velocity[3];
  double mass; /* <= 0 derives mass from density * volume */
  double density; /* kg / m^3, only used when mass <= 0 */
  double friction; /* Coulomb coefficient, 0..2 */
  double restitution; /* elasticity / bounciness, 0..1 */
  double linear_damping; /* 1/s, 0 disables */
  double angular_damping; /* 1/s, 0 disables */
  int32_t is_static;
  int32_t use_gravity;
} SonderRigidDesc;

typedef struct SonderSoftDesc {
  const double *rest_positions; /* vertex_count * 3, local rest coordinates */
  int32_t vertex_count;
  const int32_t *triangles; /* triangle_count * 3 indices, optional (volume) */
  int32_t triangle_count;
  double offset[3]; /* initial world translation of the rest shape */
  double rotation[4]; /* initial world rotation (w, x, y, z) */
  double linear_velocity[3]; /* initial uniform vertex velocity */
  double mass; /* <= 0 derives mass from density * volume */
  double density; /* kg / m^3 */
  double friction; /* surface friction 0..2 */
  double elasticity; /* collision restitution 0..1 */
  double stiffness; /* shape recovery per sub-step, 0..1 */
  double damping; /* internal relative velocity damping, 0..1 */
  double recovery; /* gain multiplier for shape recovery, 0..1 */
  double volume_preserve; /* extra volume restoration on compression, 0..1 */
  int32_t use_gravity;
} SonderSoftDesc;

typedef struct SonderConstraintDesc {
  int32_t type; /* SONDER_CONSTRAINT_DISTANCE */
  int32_t body_a;
  int32_t body_b; /* -1 anchors body A to a fixed world point */
  double anchor_a[3]; /* point in body A local space */
  double anchor_b[3]; /* point in body B local space, or world point when body_b == -1 */
  double rest_length; /* < 0 derives from the initial distance */
  double stiffness; /* 0..1 */
  double damping; /* 0..1 */
} SonderConstraintDesc;

uint32_t sonder_core_api_version(void);
const char *sonder_core_version_string(void);

SonderWorld *sonder_world_create(const double gravity[3],
                                 double ground_height,
                                 int32_t substeps,
                                 int32_t iterations);
void sonder_world_destroy(SonderWorld *world);
void sonder_world_set_gravity(SonderWorld *world, const double gravity[3]);
void sonder_world_set_ground(SonderWorld *world, double ground_height, int32_t enabled);
void sonder_world_set_quality(SonderWorld *world, int32_t substeps, int32_t iterations);

int32_t sonder_world_add_rigid(SonderWorld *world,
                               const SonderRigidDesc *desc,
                               double *out_mass,
                               double *out_volume);
int32_t sonder_world_add_soft(SonderWorld *world,
                              const SonderSoftDesc *desc,
                              double *out_mass,
                              double *out_volume);
int32_t sonder_world_add_constraint(SonderWorld *world, const SonderConstraintDesc *desc);

void sonder_world_step(SonderWorld *world, double dt);

void sonder_world_get_rigid_state(const SonderWorld *world,
                                  int32_t body_id,
                                  double out_position[3],
                                  double out_rotation[4],
                                  double out_linear_velocity[3],
                                  double out_angular_velocity[3]);
void sonder_world_set_rigid_state(SonderWorld *world,
                                  int32_t body_id,
                                  const double position[3],
                                  const double rotation[4],
                                  const double linear_velocity[3],
                                  const double angular_velocity[3]);
void sonder_world_apply_impulse(SonderWorld *world,
                                int32_t body_id,
                                const double impulse[3],
                                const double world_point[3]);
int32_t sonder_world_get_soft_positions(const SonderWorld *world,
                                        int32_t body_id,
                                        double *out_positions);
int32_t sonder_world_get_soft_velocities(const SonderWorld *world,
                                         int32_t body_id,
                                         double *out_velocities);
int32_t sonder_world_get_soft_vertex_count(const SonderWorld *world, int32_t body_id);
double sonder_world_get_rigid_mass(const SonderWorld *world, int32_t body_id);
double sonder_world_get_soft_mass(const SonderWorld *world, int32_t body_id);
double sonder_world_kinetic_energy(const SonderWorld *world);
int32_t sonder_world_contact_count(const SonderWorld *world);
int32_t sonder_world_body_count(const SonderWorld *world);

#ifdef __cplusplus
}
#endif

#endif /* SONDER_CORE_H */
