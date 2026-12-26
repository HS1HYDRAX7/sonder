/* SPDX-FileCopyrightText: 2026 MonoCross Studios
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

package studio.monocross.sonder;

/**
 * Sonder's Android entry point.
 *
 * NativeActivity runs as this class.  The implementation lives in
 * org.blender.blender.BlenderActivity so the JNI entry points already exported by
 * the Blender 5.3 engine library (Java_org_blender_blender_BlenderActivity_*)
 * keep resolving without changing the engine's C++ code.  Everything the user
 * sees -- label, icon, splash, package id, file types -- is Sonder.
 */
public class SonderActivity extends org.blender.blender.BlenderActivity {
}
