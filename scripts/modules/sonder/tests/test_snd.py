# SPDX-FileCopyrightText: 2026 MonoCross Studios
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for the pure-Python .snd codec (no Blender required)."""

from __future__ import annotations

import copy
import io
import json
import os
import tempfile
import unittest
import zipfile

from sonder import snd


def sample_project(name="Demo"):
    project = snd.make_empty_project(name)
    project["scene"]["objects"] = [
        {
            "name": "Cube",
            "type": "MESH",
            "mesh": "Cube",
            "location": [0.0, 0.0, 2.0],
            "rotation_euler": [0.0, 0.0, 0.0],
            "scale": [1.0, 1.0, 1.0],
        }
    ]
    project["scene"]["meshes"] = [
        {
            "name": "Cube",
            "vertices": [-0.5, -0.5, -0.5, 0.5, -0.5, -0.5, 0.5, 0.5, -0.5, -0.5, 0.5, -0.5,
                         -0.5, -0.5, 0.5, 0.5, -0.5, 0.5, 0.5, 0.5, 0.5, -0.5, 0.5, 0.5],
            "edges": [],
            "polygons": {
                "loop_start": [0, 4, 8, 12, 16, 20],
                "loop_total": [4, 4, 4, 4, 4, 4],
                "vertices": [0, 3, 2, 1, 4, 5, 6, 7, 0, 1, 5, 4, 1, 2, 6, 5, 2, 3, 7, 6, 3, 0, 4, 7],
                "material_index": [0, 0, 0, 0, 0, 0],
                "use_smooth": [False] * 6,
            },
            "materials": ["Accent"],
            "uv_layers": [],
        }
    ]
    project["scene"]["materials"] = [
        {
            "name": "Accent",
            "diffuse_color": [1.0, 0.24, 0.03, 1.0],
            "metallic": 0.25,
            "roughness": 0.28,
            "principled": {"base_color": [1.0, 0.24, 0.03, 1.0], "metallic": 0.25, "roughness": 0.28},
            "texture_refs": {"Base Color": "sonder.png"},
        }
    ]
    project["scene"]["images"] = [
        {"name": "sonder.png", "blob_key": "textures/sonder.png", "width": 512, "height": 512, "packed": True}
    ]
    project["scene"]["actions"] = [
        {
            "name": "CubeAction",
            "slots": [
                {
                    "identifier": "OBCube",
                    "name": "Cube",
                    "target_id_type": "OBJECT",
                    "fcurves": [
                        {
                            "data_path": "location",
                            "array_index": 2,
                            "keys": [[1.0, 2.0, "LINEAR"], [24.0, 1.0, "BEZIER"]],
                        }
                    ],
                }
            ],
        }
    ]
    project["physics"]["world"]["gravity"] = [0.0, 0.0, -9.81]
    project["physics"]["bodies"] = [{"object": "Cube", "kind": "RIGID", "density": 400.0, "restitution": 0.32}]
    project["physics"]["constraints"] = [
        {
            "name": "Pin",
            "kind": "DISTANCE",
            "body_a": "Cube",
            "body_b": "",
            "anchor_a": [0.0, 0.0, 0.0],
            "anchor_b": [0.0, 0.0, 3.0],
            "rest_length": -1.0,
            "stiffness": 1.0,
            "damping": 0.2,
        }
    ]
    project["scenes"] = [project["scene"]]
    return project


def build_bytes(project=None, blobs=None, compat=None, name="Demo"):
    doc = snd.SndDocument(
        project=project if project is not None else sample_project(name),
        blobs=blobs if blobs is not None else {"textures/sonder.png": b"\x89PNG\r\n\x1a\nfake-png"},
        compat_blend=compat,
    )
    return doc, doc.to_bytes()


class SndRoundTripTests(unittest.TestCase):
    def test_roundtrip_json_blobs_and_compat(self):
        compat = b"BLENDER-v503\x00" + os.urandom(256)
        doc, raw = build_bytes(compat=compat)
        loaded = snd.SndDocument.from_bytes(raw)
        self.assertEqual(loaded.project["name"], "Demo")
        self.assertEqual(loaded.blobs["textures/sonder.png"], b"\x89PNG\r\n\x1a\nfake-png")
        self.assertEqual(loaded.compat_blend, compat)
        self.assertEqual(loaded.manifest["counts"]["objects"], 1)
        self.assertEqual(loaded.manifest["counts"]["meshes"], 1)
        self.assertEqual(loaded.manifest["counts"]["materials"], 1)
        self.assertEqual(loaded.manifest["counts"]["physics_bodies"], 1)
        self.assertEqual(loaded.manifest["counts"]["physics_constraints"], 1)
        self.assertEqual(loaded.manifest["counts"]["scenes"], 1)
        self.assertEqual(loaded.project["physics"]["bodies"][0]["density"], 400.0)
        self.assertEqual(loaded.project["scene"]["actions"][0]["slots"][0]["fcurves"][0]["keys"][1][0], 24.0)
        self.assertEqual(loaded.project["scene"]["meshes"][0]["vertices"][:3], [-0.5, -0.5, -0.5])
        self.assertEqual(loaded.project["scene"]["materials"][0]["texture_refs"], {"Base Color": "sonder.png"})

    def test_mimetype_is_first_stored_entry(self):
        _doc, raw = build_bytes()
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            infos = zf.infolist()
            self.assertEqual(infos[0].filename, "mimetype")
            self.assertEqual(infos[0].compress_type, zipfile.ZIP_STORED)
            self.assertEqual(zf.read("mimetype"), snd.SND_MIMETYPE.encode())
            self.assertEqual(raw[:2], b"PK")

    def test_atomic_write_and_extension(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc, _raw = build_bytes()
            path = doc.write(os.path.join(tmp, "MyProject"))
            self.assertTrue(path.endswith("MyProject.snd"))
            self.assertTrue(os.path.isfile(path))
            self.assertFalse([n for n in os.listdir(tmp) if n.startswith(".sonder-save-")])
            loaded = snd.SndDocument.read(path)
            self.assertEqual(loaded.project["name"], "Demo")
            summary = snd.project_summary(path)
            self.assertEqual(summary["counts"]["objects"], 1)
            self.assertTrue(summary["has_compat_blend"] is False)
            self.assertEqual(snd.read_manifest(path)["format_version"], 1)
            # Replacing an existing file works atomically too.
            loaded.project["name"] = "Second"
            loaded.write(path)
            self.assertEqual(snd.SndDocument.read(path).project["name"], "Second")

    def test_empty_project_schema(self):
        p = snd.make_empty_project("Blank")
        self.assertEqual(p["format"], snd.SND_FORMAT)
        self.assertEqual(p["format_version"], snd.SND_FORMAT_VERSION)
        for key in ("scene", "physics", "sonder", "metadata"):
            self.assertIn(key, p)
        self.assertEqual(p["physics"]["world"]["gravity"], [0.0, 0.0, -9.81])
        self.assertEqual(p["sonder"]["app"], "Sonder")

    def test_unicode_names_and_multiple_blobs(self):
        project = sample_project("Cena Ação ⚡")
        blobs = {
            "textures/one.png": bytes(range(256)),
            "textures/two.jpg": b"\xff\xd8\xff\xe0" + os.urandom(128),
        }
        _doc, raw = build_bytes(project, blobs)
        loaded = snd.SndDocument.from_bytes(raw)
        self.assertEqual(loaded.project["name"], "Cena Ação ⚡")
        self.assertEqual(loaded.blobs, blobs)

    def test_manifest_counts_multiscene(self):
        project = sample_project()
        other = copy.deepcopy(project["scene"])
        other["name"] = "Scene.001"
        project["scenes"] = [project["scene"], other]
        _doc, raw = build_bytes(project, {})
        manifest = snd.SndDocument.from_bytes(raw).manifest
        self.assertEqual(manifest["counts"]["scenes"], 2)


class SndRejectionTests(unittest.TestCase):
    def _rewrite_zip(self, raw, mutator):
        src = zipfile.ZipFile(io.BytesIO(raw), "r")
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as dst:
            for info in src.infolist():
                data = src.read(info.filename)
                result = mutator(info.filename, data)
                if result is None:
                    continue
                name, payload, compression = result
                if name is None:
                    continue
                dst.writestr(name, payload, compress_type=compression)
        return out.getvalue()

    def test_reject_garbage(self):
        with self.assertRaises(snd.SndCorruptError):
            snd.SndDocument.from_bytes(b"not a zip file")
        with self.assertRaises(snd.SndCorruptError):
            snd.SndDocument.from_bytes(b"")

    def test_reject_wrong_mimetype(self):
        _doc, raw = build_bytes()

        def mutate(name, data):
            if name == "mimetype":
                return name, b"application/zip", zipfile.ZIP_STORED
            return name, data, zipfile.ZIP_DEFLATED

        with self.assertRaises(snd.SndCorruptError):
            snd.SndDocument.from_bytes(self._rewrite_zip(raw, mutate))

    def test_reject_manifest_first_when_mimetype_not_first(self):
        _doc, raw = build_bytes()

        def mutate(name, data):
            return name, data, zipfile.ZIP_DEFLATED

        src = zipfile.ZipFile(io.BytesIO(raw), "r")
        entries = [(i, src.read(i.filename)) for i in src.infolist()]
        order = {name: idx for idx, (name, _d) in enumerate([(i.filename, d) for i, d in entries])}
        entries.sort(key=lambda item: 1 if item[0].filename == "mimetype" else 0)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as dst:
            for info, data in entries:
                dst.writestr(info.filename, data)
        with self.assertRaises(snd.SndCorruptError):
            snd.SndDocument.from_bytes(out.getvalue())

    def test_reject_payload_tampering(self):
        _doc, raw = build_bytes()

        def mutate(name, data):
            if name == "project.json":
                return name, data.replace(b'"Demo"', b'"Evil"'), zipfile.ZIP_DEFLATED
            return name, data, zipfile.ZIP_DEFLATED

        with self.assertRaises(snd.SndCorruptError):
            snd.SndDocument.from_bytes(self._rewrite_zip(raw, mutate))

    def test_reject_blob_tampering(self):
        _doc, raw = build_bytes()

        def mutate(name, data):
            if name == "blobs/textures/sonder.png":
                return name, data + b"X", zipfile.ZIP_DEFLATED
            return name, data, zipfile.ZIP_DEFLATED

        with self.assertRaises(snd.SndCorruptError):
            snd.SndDocument.from_bytes(self._rewrite_zip(raw, mutate))

    def test_reject_newer_format(self):
        project = sample_project()
        project["format_version"] = snd.SND_FORMAT_VERSION + 1
        doc = snd.SndDocument(project=project, blobs={})
        raw = doc.to_bytes()
        # Patch manifest and project versions consistently, recompute payload hash.
        src = zipfile.ZipFile(io.BytesIO(raw), "r")
        manifest = json.loads(src.read("manifest.json"))
        new_project = json.loads(src.read("project.json"))
        new_project["format_version"] = 99
        payload = snd.canonical_json_bytes(new_project)
        manifest["format_version"] = 99
        manifest["min_reader_version"] = 99
        manifest["payload_sha256"] = snd.sha256_hex(payload)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as dst:
            dst.writestr(zipfile.ZipInfo("mimetype", (2026, 1, 1, 0, 0, 0)), snd.SND_MIMETYPE.encode(), compress_type=zipfile.ZIP_STORED)
            dst.writestr("manifest.json", snd.canonical_json_bytes(manifest))
            dst.writestr("project.json", payload)
        with self.assertRaises(snd.SndVersionError):
            snd.SndDocument.from_bytes(out.getvalue())

    def test_reject_unsafe_blob_key(self):
        doc = snd.SndDocument(project=sample_project(), blobs={"../escape.png": b"x"})
        with self.assertRaises(snd.SndCorruptError):
            doc.to_bytes()
        with self.assertRaises(snd.SndCorruptError):
            snd.SndDocument(project=sample_project(), blobs={"/abs.png": b"x"}).to_bytes()

    def test_reject_missing_blob(self):
        doc = snd.SndDocument(project=sample_project(), blobs={"textures/sonder.png": b"data"})
        raw = doc.to_bytes()
        src = zipfile.ZipFile(io.BytesIO(raw), "r")
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as dst:
            for info in src.infolist():
                if info.filename == "blobs/textures/sonder.png":
                    continue
                dst.writestr(info.filename, src.read(info.filename))
        with self.assertRaises(snd.SndCorruptError):
            snd.SndDocument.from_bytes(out.getvalue())

    def test_reject_duplicate_entries(self):
        _doc, raw = build_bytes()
        src = zipfile.ZipFile(io.BytesIO(raw), "r")
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as dst:
            for info in src.infolist():
                dst.writestr(info.filename, src.read(info.filename))
            import warnings

            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                dst.writestr("project.json", src.read("project.json"))
        with self.assertRaises(snd.SndCorruptError):
            snd.SndDocument.from_bytes(out.getvalue())

    def test_reject_unlisted_blob(self):
        _doc, raw = build_bytes()

        def mutate(name, data):
            return name, data, zipfile.ZIP_DEFLATED

        src = zipfile.ZipFile(io.BytesIO(raw), "r")
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as dst:
            for info in src.infolist():
                dst.writestr(info.filename, src.read(info.filename))
            dst.writestr("blobs/textures/junk.bin", b"junk")
        with self.assertRaises(snd.SndCorruptError):
            snd.SndDocument.from_bytes(out.getvalue())

    def test_reject_corrupt_manifest_json(self):
        _doc, raw = build_bytes()

        def mutate(name, data):
            if name == "manifest.json":
                return name, b"{broken", zipfile.ZIP_DEFLATED
            return name, data, zipfile.ZIP_DEFLATED

        with self.assertRaises(snd.SndCorruptError):
            snd.SndDocument.from_bytes(self._rewrite_zip(raw, mutate))

    def test_read_manifest_rejects_missing_file(self):
        with self.assertRaises(snd.SndCorruptError):
            snd.read_manifest("/nonexistent/file.snd")


if __name__ == "__main__":
    unittest.main()
