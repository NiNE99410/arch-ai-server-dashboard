#!/usr/bin/env python3
"""Logic/unit tests for URL normalization, sharded GGUF, and PLE/MTP pairing."""
from __future__ import annotations

import ast
import contextlib
import hashlib
import importlib.util
import json
import os
import shlex
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


sys.path.insert(0, str(ROOT / "dashboard"))
SERVER = _load("dashboard_server_test", ROOT / "dashboard" / "server.py")
SCANNER = _load("llama_swap_scan_test", ROOT / "llama-swap-scan.py")


def make_gguf(path: Path, size: int = 64) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"GGUF" + struct.pack("<I", 3) + struct.pack("<Q", 0) + struct.pack("<Q", 0))
        if size > 24:
            f.write(b"\0" * (size - 24))


def make_gguf_with_metadata(path: Path, kv_items, pad_bytes: int = 0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    def rstr(text):
        raw = str(text).encode("utf-8")
        return struct.pack("<Q", len(raw)) + raw

    type_fmt = {4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}
    out = bytearray(
        b"GGUF"
        + struct.pack("<I", 3)
        + struct.pack("<Q", 0)
        + struct.pack("<Q", len(kv_items))
    )
    for key, typ, value in kv_items:
        out += rstr(key)
        out += struct.pack("<I", typ)
        if typ == 8:
            out += rstr(value)
        else:
            out += struct.pack(type_fmt[typ], value)
    if pad_bytes:
        out += b"\0" * pad_bytes
    path.write_bytes(bytes(out))


class UrlNormalizationTests(unittest.TestCase):
    def test_hf_blob_url_normalized_to_resolve(self):
        self.assertEqual(
            SERVER.normalize_download_url(
                "https://huggingface.co/acme/model/blob/main/model.strata?download=true"
            ),
            "https://huggingface.co/acme/model/resolve/main/model.strata?download=true",
        )
        self.assertEqual(
            SERVER.normalize_download_url(
                "https://hf.co/acme/model/blob/main/model-Q4_K_M.gguf"
            ),
            "https://hf.co/acme/model/resolve/main/model-Q4_K_M.gguf",
        )

    def test_non_hf_url_kept_and_invalid_rejected(self):
        self.assertEqual(
            SERVER.normalize_download_url("https://example.com/a/blob/main/model.gguf"),
            "https://example.com/a/blob/main/model.gguf",
        )
        with self.assertRaises(ValueError):
            SERVER.normalize_download_url("ftp://example.com/model.gguf")


class ShardGroupingTests(unittest.TestCase):
    def test_hf_repo_groups_parts_and_sums_size(self):
        orig_tree, orig_gpu = SERVER._hf_tree_files, SERVER.gpu_info
        SERVER._hf_tree_files = lambda repo, timeout=40.0: [
            {"type": "file", "path": "Q4/model-00002-of-00002.gguf", "size": 3_000_000},
            {"type": "file", "path": "Q4/model-00001-of-00002.gguf", "size": 2_000_000},
            {"type": "file", "path": "model.strata", "size": 2_200_000},
            {"type": "file", "path": "model-PLE-Q4.gguf", "size": 1_500_000},
        ]
        SERVER.gpu_info = lambda: []
        try:
            res = SERVER.hf_repo_files("acme/repo", "model")
            shard = [f for f in res["files"] if f["path"] == "Q4/model-00001-of-00002.gguf"]
            self.assertEqual(len(shard), 1)
            item = shard[0]
            self.assertTrue(item["split"])
            self.assertEqual(item["shard_count"], 2)
            self.assertEqual(item["size"], 5_000_000)
            self.assertTrue(item["shard_complete"])
            self.assertEqual(len(item["shard_parts"]), 2)
            strata = [f for f in res["files"] if f["path"] == "model.strata"]
            self.assertEqual(strata[0]["quant"], "STRATA")
        finally:
            SERVER._hf_tree_files, SERVER.gpu_info = orig_tree, orig_gpu

    def test_hf_repo_reports_missing_shard_parts(self):
        orig_tree, orig_gpu = SERVER._hf_tree_files, SERVER.gpu_info
        SERVER._hf_tree_files = lambda repo, timeout=40.0: [
            {"type": "file", "path": "x/y-Q4-00002-of-00003.gguf", "size": 2_000_000},
        ]
        SERVER.gpu_info = lambda: []
        try:
            res = SERVER.hf_repo_files("acme/repo", "model")
            item = res["files"][0]
            self.assertTrue(item["split"])
            self.assertEqual(item["shard_count"], 3)
            self.assertFalse(item["shard_complete"])
            self.assertEqual(len(item["shard_missing"]), 2)
        finally:
            SERVER._hf_tree_files, SERVER.gpu_info = orig_tree, orig_gpu

    def test_url_shard_discovers_sibling_parts(self):
        orig_probe = SERVER._probe_url
        SERVER._probe_url = lambda url: (True, 1234)
        try:
            parts, sharded = SERVER._url_shard_parts(
                "https://example.com/files/model-Q4-00002-of-00002.gguf"
            )
        finally:
            SERVER._probe_url = orig_probe
        self.assertTrue(sharded)
        self.assertEqual(len(parts), 2)
        self.assertEqual(parts[0]["file"], "model-Q4-00001-of-00002.gguf")
        self.assertTrue(parts[0]["url"].endswith("/files/model-Q4-00001-of-00002.gguf"))

    def test_strata_url_output_and_resume_metadata(self):
        orig_worker = SERVER._start_hf_job_worker
        SERVER._start_hf_job_worker = lambda *a, **k: None
        try:
            job = SERVER.url_start_download(
                "https://huggingface.co/acme/repo/blob/main/model.strata", "model"
            )
        finally:
            SERVER._start_hf_job_worker = orig_worker
        self.assertEqual(job["file"], "model.strata")
        self.assertTrue(job["url"].endswith("/resolve/main/model.strata"))
        self.assertEqual(job["status"], "queued")

    def test_url_sharded_download_writes_all_parts_one_folder(self):
        blobs = {
            "/files/model-Q4-00001-of-00002.gguf": b"A" * 1000,
            "/files/model-Q4-00002-of-00002.gguf": b"B" * 1500,
        }

        class Handler(BaseHTTPRequestHandler):
            def _serve(self, head_only=False):
                data = blobs.get(self.path)
                if data is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                rng = self.headers.get("Range")
                if rng and rng.startswith("bytes="):
                    start = int(rng.split("=", 1)[1].split("-", 1)[0])
                    if start >= len(data):
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{len(data)}")
                        self.end_headers()
                        return
                    chunk = data[start:]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
                else:
                    chunk = data
                    self.send_response(200)
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                if not head_only:
                    self.wfile.write(chunk)

            def do_HEAD(self):
                self._serve(head_only=True)

            def do_GET(self):
                self._serve(head_only=False)

            def log_message(self, *args):
                pass

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        saved = (
            SERVER.MODELS_ROOT,
            SERVER.HF_JOBS_FILE,
            SERVER._resync_after_download,
            SERVER.log_event,
        )
        with tempfile.TemporaryDirectory() as tmp:
            SERVER.MODELS_ROOT = str(Path(tmp) / "models")
            SERVER.HF_JOBS_FILE = str(Path(tmp) / "hf-jobs.json")
            SERVER._resync_after_download = lambda: None
            SERVER.log_event = lambda *a, **k: None
            try:
                url = f"http://127.0.0.1:{port}/files/model-Q4-00002-of-00002.gguf"
                job = SERVER.url_start_download(url, "model")
                self.assertEqual(job["part_count"], 2)
                self.assertTrue(job["sharded"])
                job_id = job["job_id"]
                deadline = time.time() + 8
                current = job
                while time.time() < deadline:
                    current = next(
                        j for j in SERVER.hf_jobs_list() if j["job_id"] == job_id
                    )
                    if current["status"] in ("completed", "failed"):
                        break
                    time.sleep(0.05)
                self.assertEqual(current["status"], "completed", current)
                self.assertEqual(current["completed_parts"], 2)
                self.assertEqual(current["downloaded_bytes"], 2500)
                out_dir = Path(tmp) / "models" / "url" / "downloads"
                p1 = out_dir / "model-Q4-00001-of-00002.gguf"
                p2 = out_dir / "model-Q4-00002-of-00002.gguf"
                self.assertEqual(p1.read_bytes(), b"A" * 1000)
                self.assertEqual(p2.read_bytes(), b"B" * 1500)
            finally:
                SERVER.MODELS_ROOT, SERVER.HF_JOBS_FILE, SERVER._resync_after_download, SERVER.log_event = saved
                with SERVER._hf_jobs_lock:
                    SERVER._hf_jobs.pop(locals().get("job_id", ""), None)
                httpd.shutdown()
                httpd.server_close()


class ScannerPairingTests(unittest.TestCase):
    def _build_fixture(self, tmp: str, runtime_text: str):
        root = Path(tmp) / "models"
        make_gguf(root / "acme/gemma-3n-E2B-it-Q4_K_M-00001-of-00002.gguf", 100)
        make_gguf(root / "acme/gemma-3n-E2B-it-Q4_K_M-00002-of-00002.gguf", 200)
        make_gguf(root / "acme/gemma-3n-E2B-it-PLE-Q4_K_M.gguf", 50)
        make_gguf(root / "acme/gemma-3n-E2B-it-MTP-Q4_K_M.gguf", 60)
        make_gguf(root / "acme/gemma-3n-E1B-it-Q4_K_M.gguf", 70)
        make_gguf(root / "acme/foo-00003-of-00004.gguf", 80)
        make_gguf(root / "acme/gemma-3n-E2B-it-ple.gguf", 40)
        (root / "acme/model.strata").write_bytes(b"strata-data")
        runtime = Path(tmp) / "llama-server"
        runtime.write_text(runtime_text)
        runtime.chmod(0o755)
        return root, runtime

    def test_shards_and_aux_pairing_and_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, runtime = self._build_fixture(
                tmp,
                '#!/bin/sh\necho "  --ple-gguf PATH  PLE companion"\n',
            )
            models, skipped, aux = SCANNER.scan_models(
                str(root), str(runtime), None, return_extra=True
            )
            by_id = {m["id"]: m for m in models}
            self.assertIn("gemma-3n-e2b-it", by_id)
            self.assertIn("gemma-3n-e1b-it", by_id)
            self.assertNotIn("gemma-3n-e2b-it-ple", by_id)
            self.assertEqual(len(aux), 3)  # PLE + ple variant + MTP hidden
            self.assertTrue(all(not a["filename"].startswith("gemma-3n-e2b-it-Q4") for a in aux))

            main = by_id["gemma-3n-e2b-it"]
            self.assertTrue(main["sharded"])
            self.assertEqual(main["shard_count"], 2)
            self.assertEqual(main["size_bytes"], 300)
            self.assertTrue(main["shard_complete"])
            self.assertTrue(main["path"].endswith("gemma-3n-E2B-it-Q4_K_M-00001-of-00002.gguf"))
            self.assertEqual(len(main["auxiliary"]["ple"]), 2)
            self.assertEqual(len(main["auxiliary"]["mtp"]), 1)
            self.assertTrue(main["aux_selected"]["ple"]["enabled"])
            self.assertTrue(main["aux_selected"]["ple"]["auto"])
            self.assertTrue(main["aux_flags_applied"]["ple"]["applied"])
            self.assertIn("--ple-gguf", main["flags"])
            self.assertFalse(main["aux_flags_applied"]["mtp"]["applied"])
            self.assertEqual(main["aux_flags_applied"]["mtp"]["reason"], "flag_unsupported")
            self.assertNotIn("--mtp", main["flags"])

            other = by_id["gemma-3n-e1b-it"]
            self.assertEqual(other["auxiliary"]["ple"], [])
            self.assertEqual(other["auxiliary"]["mtp"], [])

            broken = by_id["foo"]
            self.assertTrue(broken["sharded"])
            self.assertFalse(broken["shard_complete"])
            self.assertEqual(len(broken["shard_missing"]), 3)

            yaml_text = SCANNER.render_yaml(models, str(Path(tmp) / "models.json"), str(root))
            self.assertIn("gemma-3n-E2B-it-Q4_K_M-00001-of-00002.gguf", yaml_text)
            self.assertNotIn("gemma-3n-E2B-it-Q4_K_M-00002-of-00002.gguf", yaml_text)
            self.assertNotIn('"foo":', yaml_text)
            self.assertIn("skipped incomplete shard set", yaml_text)

            strata = SCANNER.scan_strata_files(str(root))
            self.assertEqual(len(strata), 1)
            self.assertEqual(strata[0]["type"], "strata-file")
            self.assertFalse(strata[0]["loadable"])

    def test_aux_override_disables_companion_and_emits_no_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, runtime = self._build_fixture(
                tmp,
                '#!/bin/sh\necho "  --ple-gguf PATH"\necho "  --mtp-gguf PATH"\n',
            )
            overrides = Path(tmp) / "model-configs"
            overrides.mkdir()
            ple_path = str(root / "acme/gemma-3n-E2B-it-PLE-Q4_K_M.gguf")
            (overrides / "gemma-3n-e2b-it.json").write_text(
                '{"aux": {"ple": {"path": "%s", "enabled": false}, "mtp": {"path": "", "enabled": false}}}'
                % ple_path
            )
            models, _skipped, _aux = SCANNER.scan_models(
                str(root), str(runtime), str(overrides), return_extra=True
            )
            main = {m["id"]: m for m in models}["gemma-3n-e2b-it"]
            self.assertFalse(main["aux_selected"]["ple"]["enabled"])
            self.assertFalse(main["aux_selected"]["ple"]["auto"])
            self.assertNotIn("--ple-gguf", main["flags"])
            self.assertNotIn("--mtp-gguf", main["flags"])
            self.assertNotIn("ple", main["aux_flags_applied"])
            self.assertNotIn("mtp", main["aux_flags_applied"])


class AuxConfigAndDeleteTests(unittest.TestCase):
    def test_aux_config_roundtrip_and_validation(self):
        old_dir = SERVER.MODEL_CONFIG_DIR
        with tempfile.TemporaryDirectory() as tmp:
            SERVER.MODEL_CONFIG_DIR = tmp
            try:
                SERVER.write_model_aux_config(
                    "m1", {"ple": {"path": "/tmp/x/foo-PLE-Q4.gguf", "enabled": True}}
                )
                cfg, _ = SERVER.read_model_config("m1")
                self.assertTrue(cfg["aux"]["ple"]["enabled"])
                SERVER.write_model_aux_config("m1", {"ple": {"path": "", "enabled": False}})
                cfg, _ = SERVER.read_model_config("m1")
                self.assertFalse(cfg["aux"]["ple"]["enabled"])
                SERVER.write_model_aux_config("m1", {"ple": None})
                cfg, _ = SERVER.read_model_config("m1")
                self.assertNotIn("aux", cfg)
                with self.assertRaises(ValueError):
                    SERVER._clean_model_aux_payload({"ple": {"path": "x.txt"}})
                with self.assertRaises(ValueError):
                    SERVER._clean_model_aux_payload({"bogus": {"path": "x.gguf"}})
            finally:
                SERVER.MODEL_CONFIG_DIR = old_dir

    def test_delete_sharded_set_removes_all_parts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            p1 = root / "acme/model-00001-of-00002.gguf"
            p2 = root / "acme/model-00002-of-00002.gguf"
            make_gguf(p1, 100)
            make_gguf(p2, 200)
            entry = {
                "id": "model",
                "path": str(p1),
                "link_path": str(p1),
                "sharded": True,
                "shard_parts": [
                    {"part": 1, "name": p1.name, "path": str(p1), "link_path": str(p1), "exists": True},
                    {"part": 2, "name": p2.name, "path": str(p2), "link_path": str(p2), "exists": True},
                ],
            }
            orig_roots = SERVER.MODEL_ROOTS
            orig_registry = SERVER.registry_model
            orig_resync = SERVER.resync_llama_swap
            orig_running = SERVER.llama_running
            SERVER.MODEL_ROOTS = [str(root)]
            SERVER.registry_model = lambda key: entry if key == "model" else None
            SERVER.resync_llama_swap = lambda reason="": {"ok": True, "reason": reason}
            SERVER.llama_running = lambda timeout=5.0: (200, [], {})
            try:
                res = SERVER.delete_model("model")
            finally:
                SERVER.MODEL_ROOTS = orig_roots
                SERVER.registry_model = orig_registry
                SERVER.resync_llama_swap = orig_resync
                SERVER.llama_running = orig_running
            self.assertTrue(res["ok"])
            self.assertEqual(res["freed_bytes"], 300)
            self.assertEqual(res["parts_removed"], 2)
            self.assertFalse(p1.exists())
            self.assertFalse(p2.exists())

    def test_delete_auxiliary_file_only_matches_registered_aux(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            aux_path = root / "acme/model-PLE-Q4.gguf"
            make_gguf(aux_path, 128)
            entry = {
                "type": "ple",
                "path": str(aux_path),
                "link_path": str(aux_path),
                "rel_path": "acme/model-PLE-Q4.gguf",
                "filename": "model-PLE-Q4.gguf",
                "is_symlink": False,
            }
            orig_roots = SERVER.MODEL_ROOTS
            orig_load = SERVER.load_registry
            orig_resync = SERVER.resync_llama_swap
            SERVER.MODEL_ROOTS = [str(root)]
            SERVER.load_registry = lambda force=False: {"auxiliary": [entry], "models": []}
            SERVER.resync_llama_swap = lambda reason="": {"ok": True, "reason": reason}
            try:
                res = SERVER.delete_auxiliary_file({"path": str(aux_path), "confirm": True})
                with self.assertRaises(ValueError):
                    SERVER.delete_auxiliary_file({"path": "/etc/passwd", "confirm": True})
            finally:
                SERVER.MODEL_ROOTS = orig_roots
                SERVER.load_registry = orig_load
                SERVER.resync_llama_swap = orig_resync
            self.assertTrue(res["ok"])
            self.assertEqual(res["freed_bytes"], 128)
            self.assertFalse(aux_path.exists())

            # Duplicate basename in another folder: exact path wins, and a
            # nonexistent path must never fall back to deleting by basename.
            SERVER.MODEL_ROOTS = [str(root)]
            orig_resync2 = SERVER.resync_llama_swap
            SERVER.resync_llama_swap = lambda reason="": {"ok": True, "reason": reason}
            other_dir = root / "other"
            other_aux = other_dir / "model-PLE-Q4.gguf"
            make_gguf(other_aux, 64)
            stale_aux = root / "acme/model-PLE-Q4.gguf"
            entries = [
                {
                    "type": "ple",
                    "path": str(stale_aux),
                    "link_path": str(stale_aux),
                    "rel_path": "acme/model-PLE-Q4.gguf",
                    "filename": "model-PLE-Q4.gguf",
                    "is_symlink": False,
                },
                {
                    "type": "ple",
                    "path": str(other_aux),
                    "link_path": str(other_aux),
                    "rel_path": "other/model-PLE-Q4.gguf",
                    "filename": "model-PLE-Q4.gguf",
                    "is_symlink": False,
                },
            ]
            SERVER.load_registry = lambda force=False: {"auxiliary": entries, "models": []}
            try:
                with self.assertRaises(ValueError):
                    SERVER.delete_auxiliary_file(
                        {"path": str(root / "acme/missing-PLE-Q4.gguf"), "confirm": True}
                    )
                res2 = SERVER.delete_auxiliary_file(
                    {"path": str(other_aux), "confirm": True}
                )
                self.assertTrue(res2["ok"])
                self.assertFalse(other_aux.exists())
            finally:
                SERVER.load_registry = orig_load
                SERVER.MODEL_ROOTS = orig_roots
                SERVER.resync_llama_swap = orig_resync2


class RestartControlsPresenceTests(unittest.TestCase):
    def test_dashboard_restart_controls_and_endpoint_exist(self):
        index = (ROOT / "dashboard" / "static" / "index.html").read_text()
        server = (ROOT / "dashboard" / "server.py").read_text()
        app = (ROOT / "dashboard" / "static" / "app.js").read_text()
        self.assertIn('id="sysOpsRestartDashboardBtn"', index)
        self.assertIn('id="sysOpsRestartDashboard" type="checkbox" checked', index)
        self.assertIn('"/api/system/restart-dashboard"', server)
        self.assertIn("waitForDashboardRestart", app)
        self.assertIn("restartDashboardFromUi", app)


class StrataVisibilityTests(unittest.TestCase):
    def test_merged_strata_files_disk_fallback_and_registry_outside_roots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            strata = (
                root
                / "strata-engine"
                / "Qwen4-35B-A3B-Strata"
                / "Qwen4-35B-A3B-Balanced-v3.strata"
            )
            strata.parent.mkdir(parents=True, exist_ok=True)
            strata.write_bytes(b"x" * 96)
            outside = Path(tmp) / "outside-kept.strata"
            outside.write_bytes(b"y" * 32)
            stale = Path(tmp) / "gone.strata"
            reg = {
                "strata_files": [
                    {
                        "id": "stratafile-outside",
                        "key": "stratafile-outside",
                        "type": "strata-file",
                        "path": str(outside),
                        "link_path": str(outside),
                        "rel_path": "outside/outside-kept.strata",
                        "display_name": "Outside Kept",
                        "publisher": "local",
                        "size_bytes": 32,
                        "is_symlink": False,
                    },
                    {
                        "id": "stratafile-stale",
                        "key": "stratafile-stale",
                        "type": "strata-file",
                        "path": str(stale),
                        "rel_path": "stale/gone.strata",
                    },
                ]
            }
            orig_roots = SERVER.MODEL_ROOTS
            SERVER.MODEL_ROOTS = [str(root)]
            try:
                merged = SERVER._merged_strata_files(reg)
            finally:
                SERVER.MODEL_ROOTS = orig_roots
            by_key = {item["key"]: item for item in merged}
            self.assertEqual(len(merged), 2)
            self.assertIn("stratafile-outside", by_key)
            self.assertEqual(by_key["stratafile-outside"]["display_name"], "Outside Kept")
            self.assertNotIn("stratafile-stale", by_key)
            disk_items = [v for k, v in by_key.items() if k != "stratafile-outside"]
            self.assertEqual(len(disk_items), 1)
            disk_item = disk_items[0]
            self.assertFalse(disk_item["loadable"])
            self.assertEqual(disk_item["type"], "strata-file")
            self.assertEqual(disk_item["size_bytes"], 96)
            self.assertEqual(disk_item["filename"], "Qwen4-35B-A3B-Balanced-v3.strata")
            self.assertEqual(
                disk_item["rel_path"],
                "strata-engine/Qwen4-35B-A3B-Strata/Qwen4-35B-A3B-Balanced-v3.strata",
            )

    def test_delete_disk_only_strata_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            strata = root / "url" / "downloads" / "model.strata"
            strata.parent.mkdir(parents=True, exist_ok=True)
            strata.write_bytes(b"z" * 100)
            saved = (
                SERVER.MODEL_ROOTS,
                SERVER.MODEL_CONFIG_DIR,
                SERVER.registry_model,
                SERVER.load_registry,
                SERVER.resync_llama_swap,
                SERVER.llama_running,
            )
            SERVER.MODEL_ROOTS = [str(root)]
            SERVER.MODEL_CONFIG_DIR = str(Path(tmp) / "model-configs")
            SERVER.registry_model = lambda key: None
            SERVER.load_registry = lambda force=False: {"strata_files": [], "models": []}
            SERVER.resync_llama_swap = lambda reason="": {"ok": True, "reason": reason}
            SERVER.llama_running = lambda timeout=5.0: (200, [], {})
            try:
                entries = SERVER._merged_strata_files({"strata_files": []})
                self.assertEqual(len(entries), 1)
                res = SERVER.delete_model(entries[0]["key"])
            finally:
                (
                    SERVER.MODEL_ROOTS,
                    SERVER.MODEL_CONFIG_DIR,
                    SERVER.registry_model,
                    SERVER.load_registry,
                    SERVER.resync_llama_swap,
                    SERVER.llama_running,
                ) = saved
            self.assertTrue(res["ok"])
            self.assertEqual(res["freed_bytes"], 100)
            self.assertFalse(strata.exists())

    def test_models_page_renders_strata_rows_and_filter(self):
        index = (ROOT / "dashboard" / "static" / "index.html").read_text()
        app = (ROOT / "dashboard" / "static" / "app.js").read_text()
        css = (ROOT / "dashboard" / "static" / "style.css").read_text()
        self.assertIn('<option value="strata">Strata (.strata)</option>', index)
        self.assertIn("state.strataFiles = data.strata_files || []", app)
        self.assertIn("function filteredStrataFiles()", app)
        self.assertIn("function renderStrataFileRow(f)", app)
        self.assertIn("body.appendChild(renderStrataFileRow(f))", app)
        self.assertIn(".pill.strata", css)


class StrataProvisioningTests(unittest.TestCase):
    def _script(self, path: Path, body: str) -> str:
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)
        return str(path)

    def test_scan_passes_no_pictures_and_no_draft_and_falls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "argv.log"
            script = self._script(
                Path(tmp) / "fake-strata",
                f"""
printf '%s\\n' "$*" >> {shlex.quote(str(log))}
case "$2" in
  *fallback*)
    case "$*" in
      *--no-pictures*) echo "unknown option" >&2; exit 2 ;;
    esac
    ;;
esac
printf '%s' '{{"schema_version":1,"ok":true,"builds":[]}}'
""",
            )
            data, err = SERVER._strata_provision_scan(script, str(Path(tmp) / "normal.strata"))
            self.assertIsNone(err)
            self.assertTrue(data["ok"])
            argv1 = log.read_text().splitlines()[0]
            self.assertIn("scan", argv1)
            self.assertIn("--no-pictures", argv1)
            self.assertIn("--no-draft", argv1)
            log.write_text("")
            data2, err2 = SERVER._strata_provision_scan(
                script, str(Path(tmp) / "fallback.strata")
            )
            self.assertIsNone(err2)
            self.assertTrue(data2["ok"])
            lines = log.read_text().splitlines()
            self.assertEqual(len(lines), 2)
            self.assertIn("--no-pictures", lines[0])
            self.assertNotIn("--no-pictures", lines[1])

    def test_discover_finds_strata_and_skips_companions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            folder = root / "strata-engine" / "Qwen4-35B-A3B-Strata"
            folder.mkdir(parents=True)
            main = folder / "Qwen4-35B-A3B-Balanced-v3.strata"
            main.write_bytes(b"main")
            (folder / "Qwen4-35B-A3B-MTP.strata").write_bytes(b"mtp")
            (folder / "Qwen4-35B-A3B-Vision.strata").write_bytes(b"vision")
            orig_roots = SERVER._strata_provision_roots
            SERVER._strata_provision_roots = lambda: [str(root)]
            try:
                found = SERVER._strata_discover_model_files(
                    "qwen4-35b-a3b-balanced", {}, None
                )
            finally:
                SERVER._strata_provision_roots = orig_roots
            self.assertEqual(found, [str(main)])

    def test_accepts_strata_pack_stages_pinned_aliases_and_recipe_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "models" / "strata-engine" / "Qwen4-35B-A3B-Strata"
            tok_dir = folder / "tokenizer"
            tok_dir.mkdir(parents=True)
            model = folder / "Qwen4-35B-A3B-Balanced-v3.strata"
            ple = folder / "PLE-Q4.gguf"
            tok = tok_dir / "tokenizer.json"
            model.write_bytes(b"model")
            ple.write_bytes(b"ple")
            tok.write_text("{}")
            scan_data = {
                "schema_version": 1,
                "ok": True,
                "problems": [],
                "files": [
                    {
                        "path": str(model),
                        "role": "model",
                        "verified": "size",
                        "pinned_name": "Qwen4-35B-A3B-Balanced.strata",
                    },
                    {
                        "path": str(ple),
                        "role": "ple",
                        "verified": "size",
                        "pinned_name": "Qwen4-35B-A3B-PLE-Q4.gguf",
                    },
                ],
                "builds": [
                    {
                        "family": "qwen4-35b-a3b",
                        "model": "Balanced",
                        "custom": False,
                        "state": "complete",
                        "can_start": True,
                        "missing": [
                            {"role": "vision", "optional": True, "bytes": 893190144}
                        ],
                        "optional_missing": [],
                        "download_gb": 0.89,
                        "files": [
                            {
                                "path": str(model),
                                "role": "model",
                                "bytes": 5,
                                "verified": "size",
                            },
                            {
                                "path": str(ple),
                                "role": "ple",
                                "bytes": 3,
                                "verified": "size",
                            },
                        ],
                    }
                ],
            }
            saved = (
                SERVER.STATE_DIR,
                SERVER.HOME,
                SERVER.MODEL_CONFIG_DIR,
                SERVER._strata_provision_roots,
                SERVER._STRATA_QWEN4_TOKENIZER_PINS,
            )
            SERVER.STATE_DIR = str(Path(tmp) / "state")
            SERVER.HOME = str(Path(tmp) / "home")
            SERVER.MODEL_CONFIG_DIR = str(Path(tmp) / "model-configs")
            SERVER._STRATA_QWEN4_TOKENIZER_PINS = {
                "tokenizer.json": (2, hashlib.sha256(b"{}").hexdigest())
            }
            try:
                accepted = SERVER._strata_provision_accept_build(scan_data, model)
                self.assertIsNotNone(accepted)
                self.assertEqual(accepted["family"], "qwen4-35b-a3b")
                self.assertEqual(accepted["model"], "Balanced")
                self.assertEqual(accepted["basename"], model.name)
                self.assertEqual(accepted["source_basename"], model.name)
                self.assertEqual(accepted["download_gb"], 0.0)
                self.assertEqual(accepted["dir_name"], folder.name)
                staging = Path(accepted["gguf_dir"])
                self.assertNotEqual(staging, folder)
                self.assertTrue(str(staging).startswith(SERVER.STATE_DIR))
                alias_model = staging / "Qwen4-35B-A3B-Balanced.strata"
                alias_ple = staging / "Qwen4-35B-A3B-PLE-Q4.gguf"
                alias_tok = staging / "tokenizer" / "tokenizer.json"
                self.assertTrue(alias_model.is_symlink())
                self.assertTrue(alias_ple.is_symlink())
                self.assertTrue(alias_tok.is_symlink())
                self.assertEqual(alias_model.resolve(), model.resolve())
                self.assertEqual(alias_ple.resolve(), ple.resolve())
                self.assertEqual(alias_tok.resolve(), tok.resolve())
                recipe, err = SERVER._strata_provision_recipe_normalize(
                    {
                        "schema_version": 1,
                        "family": "qwen4-35b-a3b",
                        "model": "Balanced",
                        "basename": accepted["basename"],
                        "dir_name": accepted["dir_name"],
                        "run_config": "strata-balanced.json",
                    }
                )
                self.assertIsNone(err)
                self.assertEqual(recipe["basename"], model.name)
                SERVER._strata_provision_save_recipe("qwen4-35b-a3b-balanced", recipe)
                cfg, _path = SERVER.read_model_config("qwen4-35b-a3b-balanced")
                loaded, load_err = SERVER._strata_recipe_from_cfg(cfg)
                self.assertIsNone(load_err)
                self.assertEqual(loaded["basename"], model.name)
                self.assertEqual(loaded["dir_name"], folder.name)
            finally:
                (
                    SERVER.STATE_DIR,
                    SERVER.HOME,
                    SERVER.MODEL_CONFIG_DIR,
                    SERVER._strata_provision_roots,
                    SERVER._STRATA_QWEN4_TOKENIZER_PINS,
                ) = saved

    def test_rejects_strata_pack_with_missing_required_files_or_tokenizer(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "pack"
            folder.mkdir()
            model = folder / "Qwen4-35B-A3B-Balanced-v3.strata"
            ple = folder / "PLE-Q4.gguf"
            model.write_bytes(b"model")
            ple.write_bytes(b"ple")
            scan_data = {
                "schema_version": 1,
                "ok": True,
                "problems": [],
                "files": [
                    {
                        "path": str(model),
                        "role": "model",
                        "verified": "size",
                        "pinned_name": "Qwen4-35B-A3B-Balanced.strata",
                    }
                ],
                "builds": [
                    {
                        "family": "qwen4-35b-a3b",
                        "model": "Balanced",
                        "custom": False,
                        "state": "partial",
                        "can_start": True,
                        "missing": [
                            {
                                "role": "ple",
                                "optional": False,
                                "bytes": 11520226288,
                            }
                        ],
                        "optional_missing": [],
                        "download_gb": 11.52,
                        "files": [
                            {"path": str(model), "role": "model", "verified": "size"}
                        ],
                    }
                ],
            }
            saved = (
                SERVER.STATE_DIR,
                SERVER.HOME,
                SERVER.MODEL_CONFIG_DIR,
                SERVER._strata_provision_roots,
                SERVER._STRATA_QWEN4_TOKENIZER_PINS,
            )
            SERVER.STATE_DIR = str(Path(tmp) / "state")
            SERVER.HOME = str(Path(tmp) / "home")
            SERVER.MODEL_CONFIG_DIR = str(Path(tmp) / "model-configs")
            SERVER._STRATA_QWEN4_TOKENIZER_PINS = {
                "tokenizer.json": (2, hashlib.sha256(b"{}").hexdigest())
            }
            try:
                # No tokenizer.json anywhere -> rejected.
                self.assertIsNone(
                    SERVER._strata_provision_accept_build(scan_data, model)
                )
                tok_dir = folder / "tokenizer"
                tok_dir.mkdir()
                tok_file = tok_dir / "tokenizer.json"
                tok_file.write_text("{}")
                # Required PLE still missing -> rejected even if can_start is true.
                self.assertIsNone(
                    SERVER._strata_provision_accept_build(scan_data, model)
                )
                # Wrong tokenizer content (size/hash mismatch) -> rejected.
                scan_data["builds"][0]["missing"] = []
                scan_data["builds"][0]["can_start"] = True
                scan_data["builds"][0]["files"].append(
                    {"path": str(ple), "role": "ple", "verified": "size"}
                )
                scan_data["files"].append(
                    {
                        "path": str(ple),
                        "role": "ple",
                        "verified": "size",
                        "pinned_name": "Qwen4-35B-A3B-PLE-Q4.gguf",
                    }
                )
                tok_file.write_text("no")
                self.assertIsNone(
                    SERVER._strata_provision_accept_build(scan_data, model)
                )
                tok_file.write_text("{}")
                self.assertIsNotNone(
                    SERVER._strata_provision_accept_build(scan_data, model)
                )
                # Unverified (not pinned) build file -> rejected.
                scan_data["builds"][0]["files"][0]["verified"] = "not_pinned"
                self.assertIsNone(
                    SERVER._strata_provision_accept_build(scan_data, model)
                )
                scan_data["builds"][0]["files"][0]["verified"] = "size"
                # Required PLE declared missing with can_start false -> rejected.
                scan_data["builds"][0]["missing"] = [
                    {"role": "ple", "optional": False, "bytes": 1}
                ]
                scan_data["builds"][0]["can_start"] = False
                self.assertIsNone(
                    SERVER._strata_provision_accept_build(scan_data, model)
                )
            finally:
                (
                    SERVER.STATE_DIR,
                    SERVER.HOME,
                    SERVER.MODEL_CONFIG_DIR,
                    SERVER._strata_provision_roots,
                    SERVER._STRATA_QWEN4_TOKENIZER_PINS,
                ) = saved

    def test_only_one_accept_build_definition_exists(self):
        tree = ast.parse((ROOT / "dashboard" / "server.py").read_text())
        names = [
            node.name
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == "_strata_provision_accept_build"
        ]
        self.assertEqual(names, ["_strata_provision_accept_build"])

    def test_install_uses_staged_dir_and_disables_optional_downloads(self):
        with tempfile.TemporaryDirectory() as tmp:
            install = Path(tmp) / "install"
            install.mkdir()
            staging = Path(tmp) / "staging"
            staging.mkdir()
            log = Path(tmp) / "install-args.log"
            run_cfg = install / "strata-balanced.json"
            script = self._script(
                Path(tmp) / "fake-strata-install",
                f"""
printf '%s\\n' "$@" > {shlex.quote(str(log))}
cat > {shlex.quote(str(run_cfg))} <<'JSON'
{{"exe":"/bin/true","tokenizer":"/tmp/tok","args":["--model","x"]}}
JSON
printf '%s\\n' '{{"event":"done","exit_code":0,"run_config":"{str(run_cfg)}"}}'
""",
            )
            saved = (
                SERVER._strata_provision_target_dir,
                SERVER._strata_provision_install_dirs,
            )
            SERVER._strata_provision_target_dir = lambda: str(install)
            SERVER._strata_provision_install_dirs = lambda: [str(install)]
            try:
                result = SERVER._strata_provision_install(
                    script,
                    {
                        "family": "qwen4-35b-a3b",
                        "model": "Balanced",
                        "gguf_dir": str(staging),
                    },
                )
            finally:
                (
                    SERVER._strata_provision_target_dir,
                    SERVER._strata_provision_install_dirs,
                ) = saved
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["run_config"], str(run_cfg))
            args = log.read_text().splitlines()
            self.assertEqual(args[args.index("--gguf-dir") + 1], str(staging))
            self.assertEqual(args[args.index("--vision") + 1], "no")
            self.assertEqual(args[args.index("--mtp") + 1], "off")
            self.assertEqual(args[args.index("--loop") + 1], "off")
            self.assertIn("--no-start", args)
            self.assertIn("--yes", args)



class StrataPrepareIntegrationTests(unittest.TestCase):
    def test_scanner_emits_prepared_strata_llama_swap_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            source = root / "packs" / "demo" / "demo.strata"
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_bytes(b"strata-pack" * 10)
            install = Path(tmp) / "strata-install"
            install.mkdir()
            run_cfg = install / "strata-demo.json"
            run_cfg.write_text(
                json.dumps(
                    {
                        "exe": "/bin/true",
                        "tokenizer": "/tmp/tokenizer.json",
                        "args": ["--model", str(source)],
                        "context_length": 32768,
                    }
                )
            )
            overrides = Path(tmp) / "model-configs"
            overrides.mkdir()
            (overrides / "strata-demo.json").write_text(
                json.dumps(
                    {
                        "backend": "llama-swap",
                        "strata_file": {
                            "path": str(source),
                            "key": "stratafile-demo",
                            "run_config": "strata-demo.json",
                            "run_config_path": str(run_cfg),
                            "model_key": "strata-demo",
                        },
                        "strata_provision": {
                            "family": "demo",
                            "model": "demo",
                            "run_config": "strata-demo.json",
                        },
                    }
                )
            )
            strata_bin = Path(tmp) / "strata"
            strata_bin.write_text("#!/bin/sh\nexit 0\n")
            strata_bin.chmod(0o755)
            files = SCANNER.scan_strata_files(str(root))
            self.assertEqual(len(files), 1)
            self.assertFalse(files[0].get("prepared"))
            models = SCANNER.scan_strata_prepared(
                files, str(overrides), str(strata_bin), "*"
            )
            self.assertTrue(files[0]["prepared"])
            self.assertTrue(files[0]["ready"])
            self.assertTrue(files[0]["loadable"])
            self.assertEqual(files[0]["model_key"], "strata-demo")
            self.assertEqual(files[0]["run_config"], str(run_cfg))
            self.assertEqual(len(models), 1)
            model = models[0]
            self.assertEqual(model["id"], "strata-demo")
            self.assertEqual(model["source"], "strata-file")
            self.assertTrue(model["strata_file"])
            self.assertEqual(model["max_context_length"], 32768)
            yaml_text = SCANNER.render_yaml(
                models, str(Path(tmp) / "models.json"), str(root)
            )
            self.assertIn("healthCheckTimeout: 300", yaml_text)
            self.assertIn("strata-demo", yaml_text)
            self.assertIn("serve --profile", yaml_text)
            self.assertIn(str(run_cfg), yaml_text)
            self.assertIn("--host 127.0.0.1", yaml_text)
            self.assertIn("'${PORT}'", yaml_text)
            self.assertIn('env: ["STRATA_ALLOWED_HOSTS=*"]', yaml_text)
            self.assertIn("checkEndpoint: /health", yaml_text)
            self.assertIn("ttl: 1800", yaml_text)

    def test_prepared_link_metadata_marks_ready_when_registered(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            source = root / "packs" / "demo.strata"
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_bytes(b"strata-pack")
            run_cfg = Path(tmp) / "strata-demo.json"
            run_cfg.write_text(
                json.dumps(
                    {
                        "exe": "/bin/true",
                        "tokenizer": "/tmp/tok",
                        "args": ["--model", "x"],
                    }
                )
            )
            cfg_dir = Path(tmp) / "model-configs"
            cfg_dir.mkdir()
            (cfg_dir / "strata-demo.json").write_text(
                json.dumps(
                    {
                        "backend": "llama-swap",
                        "strata_file": {
                            "path": str(source),
                            "key": "stratafile-demo",
                            "run_config": "strata-demo.json",
                            "run_config_path": str(run_cfg),
                            "model_key": "strata-demo",
                        },
                    }
                )
            )
            saved = (
                SERVER.MODEL_ROOTS,
                SERVER.MODEL_CONFIG_DIR,
                SERVER._strata_backend_installed,
                SERVER._strata_provision_install_dirs,
            )
            SERVER.MODEL_ROOTS = [str(root)]
            SERVER.MODEL_CONFIG_DIR = str(cfg_dir)
            SERVER._strata_backend_installed = lambda: True
            SERVER._strata_provision_install_dirs = lambda: [str(Path(tmp))]
            try:
                entries = SERVER._merged_strata_files(
                    {
                        "strata_files": [],
                        "models": [{"id": "strata-demo"}],
                    }
                )
            finally:
                (
                    SERVER.MODEL_ROOTS,
                    SERVER.MODEL_CONFIG_DIR,
                    SERVER._strata_backend_installed,
                    SERVER._strata_provision_install_dirs,
                ) = saved
            self.assertEqual(len(entries), 1)
            entry = entries[0]
            self.assertTrue(entry["strata_installed"])
            self.assertTrue(entry["prepared"])
            self.assertTrue(entry["llama_swap_registered"])
            self.assertTrue(entry["ready"])
            self.assertTrue(entry["loadable"])
            self.assertEqual(entry["model_key"], "strata-demo")
            self.assertEqual(entry["run_config"], str(run_cfg))

    def test_frontend_and_scripts_cover_strata_prepare_and_libs(self):
        app = (ROOT / "dashboard" / "static" / "app.js").read_text()
        css = (ROOT / "dashboard" / "static" / "style.css").read_text()
        sync = (ROOT / "llama-swap-sync.sh").read_text()
        install_root = (ROOT / "install-llama-swap-root.sh").read_text()
        server_src = (ROOT / "dashboard" / "server.py").read_text()
        for marker in (
            "state.strataPrepare",
            "function startStrataPrepare",
            "function pollStrataPrepare",
            "/api/strata-files/prepare",
            "ติดตั้ง Strata",
            "Prepare",
            "openLoadModal(linked)",
            "openModelSettings(linked)",
        ):
            self.assertIn(marker, app)
        self.assertIn(".strata-prepare-log", css)
        self.assertIn('elif path == "/api/strata-files/prepare":', server_src)
        self.assertIn("strata_prepare_start(body)", server_src)
        for marker in (
            "strata-lib-path",
            "STRATA_ALLOWED_HOSTS",
            "--strata-bin",
            "arch-ai-strata.conf",
            "10-arch-ai-libs.conf",
        ):
            self.assertIn(marker, sync)
        for marker in ("strata-lib-path", "arch-ai-strata.conf", "STRATA_BIN"):
            self.assertIn(marker, install_root)


class CompanionAndVramTests(unittest.TestCase):
    def _companion_fixture(self, tmp: str):
        root = Path(tmp) / "models"
        make_gguf(root / "acme/Qwen-Model-Q4_K_M-00001-of-00002.gguf", 100)
        make_gguf(root / "acme/Qwen-Model-Q4_K_M-00002-of-00002.gguf", 200)
        make_gguf(root / "acme/draft-Qwen-Model-F32.gguf", 10)
        make_gguf(root / "acme/draft-Qwen-Model-F16.gguf", 11)
        make_gguf(root / "acme/draft-Qwen-Model-BF16.gguf", 12)
        make_gguf(root / "acme/draft-Qwen-Model-Old-BF16.gguf", 13)
        make_gguf(root / "acme/dspark-Qwen-Model-v2-F16.gguf", 14)
        make_gguf(root / "acme/mtp-Qwen-Model-Q4_K_M.gguf", 15)
        make_gguf(root / "acme/mmproj-Qwen-Model-BF16.gguf", 20)
        make_gguf(root / "acme/mmproj-Qwen-Model-Old-BF16.gguf", 21)
        make_gguf(root / "acme/mmproj-Other-F16.gguf", 22)
        make_gguf(root / "acme/eagle-Other-Q4_K_M.gguf", 23)
        runtime = Path(tmp) / "llama-server"
        runtime.write_text("#!/bin/sh\necho \"  -md PATH  --ngld N  --mmproj PATH\"\n")
        runtime.chmod(0o755)
        return root, runtime

    def test_split_name_quant_and_total_size_strip_shard_suffix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, runtime = self._companion_fixture(tmp)
            models, _skipped, _aux = SCANNER.scan_models(
                str(root), str(runtime), None, return_extra=True
            )
            main = {m["id"]: m for m in models}["qwen-model"]
            self.assertEqual(main["quant"], "Q4_K_M")
            self.assertEqual(main["quantization"]["name"], "Q4_K_M")
            self.assertTrue(main["display_name"].startswith("Qwen-Model"))
            self.assertNotIn("00001", main["display_name"])
            self.assertNotIn("of-00002", main["display_name"])
            self.assertNotIn("00001", main["quant"])
            self.assertEqual(main["size_bytes"], 300)
            self.assertTrue(main["sharded"])
            self.assertEqual(main["shard_count"], 2)
            self.assertEqual(
                [p["name"] for p in main["shard_parts"]],
                [
                    "Qwen-Model-Q4_K_M-00001-of-00002.gguf",
                    "Qwen-Model-Q4_K_M-00002-of-00002.gguf",
                ],
            )
            self.assertTrue(all("parts" not in a and not a["is_symlink"] for a in main["shard_parts"]))
            # Only the main model is a standalone card; all companions hidden.
            self.assertEqual([m["id"] for m in models], ["qwen-model"])

    def test_companion_detection_ranking_old_exclusion_and_orphans(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, runtime = self._companion_fixture(tmp)
            models, _skipped, aux = SCANNER.scan_models(
                str(root), str(runtime), None, return_extra=True
            )
            main = {m["id"]: m for m in models}["qwen-model"]
            draft_names = [a["filename"] for a in main["auxiliary"]["draft"]]
            self.assertIn("draft-Qwen-Model-BF16.gguf", draft_names)
            self.assertIn("draft-Qwen-Model-F16.gguf", draft_names)
            self.assertIn("draft-Qwen-Model-F32.gguf", draft_names)
            self.assertIn("dspark-Qwen-Model-v2-F16.gguf", draft_names)
            self.assertIn("draft-Qwen-Model-Old-BF16.gguf", draft_names)
            self.assertNotIn("mtp-Qwen-Model-Q4_K_M.gguf", draft_names)
            mtp_names = [a["filename"] for a in main["auxiliary"]["mtp"]]
            self.assertEqual(mtp_names, ["mtp-Qwen-Model-Q4_K_M.gguf"])
            self.assertEqual(main["aux_selected"]["mtp"]["filename"], "mtp-Qwen-Model-Q4_K_M.gguf")
            self.assertTrue(main["aux_selected"]["mtp"]["enabled"])
            # Runtime in this fixture does not advertise MTP support.
            self.assertFalse(main["aux_flags_applied"]["mtp"]["applied"])
            self.assertEqual(main["aux_flags_applied"]["mtp"]["reason"], "flag_unsupported")
            self.assertNotIn("--spec-type", main["flags"])
            # BF16 > F16 > F32; Old is never the automatic default.
            self.assertEqual(draft_names[0], "draft-Qwen-Model-BF16.gguf")
            self.assertLess(draft_names.index("draft-Qwen-Model-BF16.gguf"), draft_names.index("draft-Qwen-Model-F16.gguf"))
            self.assertLess(draft_names.index("draft-Qwen-Model-F16.gguf"), draft_names.index("draft-Qwen-Model-F32.gguf"))
            self.assertEqual(
                main["aux_selected"]["draft"]["filename"],
                "draft-Qwen-Model-BF16.gguf",
            )
            self.assertTrue(main["aux_selected"]["draft"]["enabled"])
            # Versioned companion is matched to base model via prefix and
            # ranked by newest/most detailed metadata.
            self.assertGreater(
                SCANNER.aux_preference_key(
                    {"filename": "dspark-Qwen-Model-v2-F16.gguf", "mtime": 1}
                ),
                SCANNER.aux_preference_key(
                    {"filename": "draft-Qwen-Model-F16.gguf", "mtime": 1}
                ),
            )
            # Old marker is detected and excluded from the automatic pick.
            self.assertTrue(SCANNER.aux_file_old("draft-Qwen-Model-Old-BF16.gguf"))
            self.assertNotEqual(
                main["aux_selected"]["draft"]["filename"],
                "draft-Qwen-Model-Old-BF16.gguf",
            )
            vision_names = [a["filename"] for a in main["auxiliary"]["vision"]]
            self.assertEqual(vision_names[0], "mmproj-Qwen-Model-BF16.gguf")
            self.assertEqual(
                main["aux_selected"]["vision"]["filename"],
                "mmproj-Qwen-Model-BF16.gguf",
            )
            # Unmatched companions are orphaned and hidden from model cards.
            orphans = {a["filename"] for a in aux if not a.get("model_ids")}
            self.assertIn("mmproj-Other-F16.gguf", orphans)
            self.assertIn("eagle-Other-Q4_K_M.gguf", orphans)
            self.assertTrue(all(a["orphan"] == (not a["model_ids"]) for a in aux))
            # Default flags: first shard only for -m and draft/vision companions.
            self.assertIn("-md ", main["flags"])
            self.assertIn("-ngld 99", main["flags"])
            self.assertIn("--mmproj ", main["flags"])
            self.assertIn(str(root / "acme/draft-Qwen-Model-BF16.gguf"), main["flags"])
            self.assertIn(str(root / "acme/mmproj-Qwen-Model-BF16.gguf"), main["flags"])
            self.assertEqual(main["aux_flags_applied"]["draft"]["flag"], "-md")
            self.assertEqual(main["aux_flags_applied"]["vision"]["flag"], "--mmproj")
            yaml_text = SCANNER.render_yaml(models, str(Path(tmp) / "models.json"), str(root))
            self.assertIn("Qwen-Model-Q4_K_M-00001-of-00002.gguf", yaml_text)
            self.assertIn("-md ", yaml_text)
            self.assertIn("-ngld 99", yaml_text)
            self.assertIn("--mmproj ", yaml_text)

    def test_companion_toggles_remove_flags_and_manual_pair_orphan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, runtime = self._companion_fixture(tmp)
            overrides = Path(tmp) / "model-configs"
            overrides.mkdir()
            cfg = overrides / "qwen-model.json"
            orphan_vision = str(root / "acme/mmproj-Other-F16.gguf")
            cfg.write_text(json.dumps({
                "aux": {
                    "draft": {"path": "", "enabled": False},
                    "vision": {"path": orphan_vision, "enabled": True},
                }
            }))
            models, _skipped, _aux = SCANNER.scan_models(
                str(root), str(runtime), str(overrides), return_extra=True
            )
            main = {m["id"]: m for m in models}["qwen-model"]
            self.assertFalse(main["aux_selected"]["draft"]["enabled"])
            self.assertNotIn("-md ", main["flags"])
            self.assertNotIn("-ngld", main["flags"])
            self.assertTrue(main["aux_selected"]["vision"]["auto"] is False)
            self.assertTrue(main["aux_selected"]["vision"]["enabled"])
            self.assertEqual(main["aux_selected"]["vision"]["path"], orphan_vision)
            self.assertIn(orphan_vision, main["flags"])
            self.assertIn("--mmproj ", main["flags"])

            # Turn draft ON with a specific version; turn vision OFF.
            draft_f16 = str(root / "acme/draft-Qwen-Model-F16.gguf")
            cfg.write_text(json.dumps({
                "aux": {
                    "draft": {"path": draft_f16, "enabled": True},
                    "vision": {"path": "", "enabled": False},
                }
            }))
            models2, _s2, _a2 = SCANNER.scan_models(
                str(root), str(runtime), str(overrides), return_extra=True
            )
            main2 = {m["id"]: m for m in models2}["qwen-model"]
            self.assertIn(draft_f16, main2["flags"])
            self.assertIn("-ngld 99", main2["flags"])
            self.assertNotIn("--mmproj", main2["flags"])

    def test_companion_rules_are_configurable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            make_gguf(root / "acme/Main-Q4_K_M.gguf", 100)
            make_gguf(root / "acme/customspeed-Main-BF16.gguf", 10)
            runtime = Path(tmp) / "llama-server"
            runtime.write_text("#!/bin/sh\necho \"\"\n")
            runtime.chmod(0o755)
            saved = (
                SCANNER.DRAFT_PREFIXES,
                SCANNER.DRAFT_KEYWORDS,
                SCANNER.VISION_KEYWORDS,
                SCANNER.OLD_MARKERS,
            )
            try:
                SCANNER.configure_companion_rules(
                    draft_prefixes="customspeed-", draft_keywords="", vision_keywords=""
                )
                models, _sk, aux = SCANNER.scan_models(
                    str(root), str(runtime), None, return_extra=True
                )
                self.assertEqual([m["id"] for m in models], ["main"])
                self.assertTrue(any(a["filename"].startswith("customspeed-") for a in aux))
                main = models[0]
                self.assertTrue(main["aux_selected"]["draft"]["enabled"])
            finally:
                SCANNER.configure_companion_rules(
                    draft_prefixes=saved[0],
                    draft_keywords=saved[1],
                    vision_keywords=saved[2],
                    old_markers=saved[3],
                )

    def test_dflash_companion_hidden_autopaired_and_orphaned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            make_gguf(root / "acme/Qwen4-35B-A3B-Q4_K_M.gguf", 100)
            make_gguf(root / "acme/Qwen4-35B-A3B-UD-IQ4_XS.gguf", 90)
            dflash = root / "acme/dflash-Qwen4-35B-A3B-Q4_K_M.gguf"
            make_gguf(dflash, 20)
            runtime = Path(tmp) / "llama-server"
            runtime.write_text(
                "#!/bin/sh\necho '  -md PATH  --ngld N  --mmproj PATH  --ple-gguf PATH  --mtp-gguf PATH'\n"
            )
            runtime.chmod(0o755)
            models, _skipped, aux = SCANNER.scan_models(
                str(root), str(runtime), None, return_extra=True
            )
            by_id = {m["id"]: m for m in models}
            self.assertEqual(set(by_id), {"qwen4-35b-a3b", "qwen4-35b-a3b-ud"})
            self.assertFalse(any("dflash" in m["id"] for m in models))
            entry = next(a for a in aux if a["filename"].startswith("dflash-"))
            self.assertEqual(entry["type"], "draft")
            self.assertEqual(entry["model_ids"], ["qwen4-35b-a3b"])
            main = by_id["qwen4-35b-a3b"]
            self.assertIn(
                "dflash-Qwen4-35B-A3B-Q4_K_M.gguf",
                [a["filename"] for a in main["auxiliary"]["draft"]],
            )
            self.assertEqual(
                main["aux_selected"]["draft"]["filename"],
                "dflash-Qwen4-35B-A3B-Q4_K_M.gguf",
            )
            self.assertTrue(main["aux_selected"]["draft"]["enabled"])
            self.assertTrue(main["aux_selected"]["draft"]["auto"])
            self.assertEqual(main["aux_flags_applied"]["draft"]["flag"], "-md")
            self.assertTrue(main["aux_flags_applied"]["draft"]["applied"])
            self.assertIn("-md " + SCANNER.shlex_quote(str(dflash.resolve())), main["flags"])
            self.assertIn("-ngld 99", main["flags"])
            # The exact-family base model owns the draft, not the UD variant.
            self.assertEqual(
                by_id["qwen4-35b-a3b-ud"]["auxiliary"]["draft"], []
            )
            self.assertFalse(by_id["qwen4-35b-a3b-ud"]["aux_selected"]["draft"]["enabled"])
            yaml_text = SCANNER.render_yaml(models, str(Path(tmp) / "models.json"), str(root))
            self.assertIn("-md " + SCANNER.shlex_quote(str(dflash.resolve())), yaml_text)
            self.assertIn("-ngld 99", yaml_text)

        # Prefix-compatible family: dflash-Qwen4-35B-A3B pairs with ...-UD-IQ4_XS.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            make_gguf(root / "acme/Qwen4-35B-A3B-UD-IQ4_XS.gguf", 90)
            dflash = root / "acme/dflash-Qwen4-35B-A3B-Q4_K_M.gguf"
            make_gguf(dflash, 20)
            runtime = Path(tmp) / "llama-server"
            runtime.write_text("#!/bin/sh\necho ''\n")
            runtime.chmod(0o755)
            models, _skipped, aux = SCANNER.scan_models(
                str(root), str(runtime), None, return_extra=True
            )
            self.assertEqual([m["id"] for m in models], ["qwen4-35b-a3b-ud"])
            main = models[0]
            self.assertEqual(main["aux_selected"]["draft"]["filename"], dflash.name)
            self.assertTrue(main["aux_selected"]["draft"]["enabled"])
            self.assertIn("-md " + SCANNER.shlex_quote(str(dflash.resolve())), main["flags"])
            self.assertEqual(aux[0]["model_ids"], ["qwen4-35b-a3b-ud"])

        # An unmatched dflash companion remains an orphan for manual pairing.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            make_gguf(root / "acme/dflash-Other-Q4_K_M.gguf", 20)
            runtime = Path(tmp) / "llama-server"
            runtime.write_text("#!/bin/sh\necho ''\n")
            runtime.chmod(0o755)
            models, _skipped, aux = SCANNER.scan_models(
                str(root), str(runtime), None, return_extra=True
            )
            self.assertEqual(models, [])
            self.assertEqual(len(aux), 1)
            self.assertEqual(aux[0]["type"], "draft")
            self.assertEqual(aux[0]["model_ids"], [])
            self.assertTrue(aux[0]["orphan"])

    @unittest.skipIf(os.geteuid() == 0, "staging sync test runs as non-root")
    def test_dflash_draft_flag_reaches_llama_swap_validate_and_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "models"
            make_gguf(root / "acme/Qwen4-35B-A3B-UD-IQ4_XS.gguf", 90)
            dflash = root / "acme/dflash-Qwen4-35B-A3B-Q4_K_M.gguf"
            make_gguf(dflash, 20)
            runtime = tmp_path / "fake-llama-server"
            runtime.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = \"--help\" ]; then\n"
                "  echo '  -md PATH  --ngld N  --mmproj PATH  --ple-gguf PATH  --mtp-gguf PATH'\n"
                "fi\n"
                "echo 'version: fake'\n"
            )
            runtime.chmod(0o755)
            base = tmp_path / "base"
            (base / "bin").mkdir(parents=True)
            (base / "llama-swap-scan.py").symlink_to(ROOT / "llama-swap-scan.py")
            fake_bin = base / "bin" / "llama-swap"
            fake_bin.write_text(
                "#!/bin/sh\n"
                "printf '%s\\n' \"$*\" >> \"$FAKE_SWAP_LOG\"\n"
                "if [ \"$1\" = \"-config\" ]; then cp \"$2\" \"$FAKE_SWAP_CFG\"; fi\n"
                "exit 0\n"
            )
            fake_bin.chmod(0o755)
            cfg = tmp_path / "config.yaml"
            reg = tmp_path / "models.json"
            log = tmp_path / "validate.log"
            seen_cfg = tmp_path / "validated.yaml"
            env = os.environ.copy()
            env.update(
                {
                    "LLAMA_SWAP_BASE_DIR": str(base),
                    "LLAMA_SWAP_MODELS_DIR": str(root),
                    "LLAMA_SWAP_RUNTIME": str(runtime),
                    "LLAMA_SWAP_CONFIG": str(cfg),
                    "LLAMA_SWAP_REGISTRY": str(reg),
                    "LLAMA_SWAP_OVERRIDES_DIR": str(tmp_path / "overrides"),
                    "FAKE_SWAP_LOG": str(log),
                    "FAKE_SWAP_CFG": str(seen_cfg),
                }
            )
            proc = subprocess.run(
                ["bash", str(ROOT / "llama-swap-sync.sh")],
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            expected_flag = "-md " + SCANNER.shlex_quote(str(dflash))
            for text in (cfg.read_text(), seen_cfg.read_text()):
                self.assertIn("dflash-Qwen4-35B-A3B-Q4_K_M.gguf", text)
                self.assertIn(expected_flag, text)
                self.assertIn("-ngld 99", text)
            self.assertIn("-config", log.read_text())
            self.assertIn("-validate", log.read_text())

    def test_server_treats_dflash_and_other_companions_as_auxiliary(self):
        for name in (
            "dflash-Qwen4-35B-A3B-Q4_K_M.gguf",
            "acme/foo-dflash-v2-Q4_K_M.gguf",
            "dspark-Qwen-Model-v2-F16.gguf",
            "draft-Qwen-Model-BF16.gguf",
            "eagle-Other-Q4_K_M.gguf",
            "mtp-Qwen-Model-Q4_K_M.gguf",
            "mmproj-Qwen-Model-BF16.gguf",
        ):
            self.assertTrue(SERVER.is_auxiliary_filename(name), name)
        for name in (
            "Qwen4-35B-A3B-Q4_K_M.gguf",
            "Qwen4-35B-A3B-UD-IQ4_XS.gguf",
        ):
            self.assertFalse(SERVER.is_auxiliary_filename(name), name)

    def test_memory_planner_uses_total_size_aux_overhead_and_ram_helper(self):
        gib = 1024 ** 3
        small = SCANNER.plan_memory_offload(
            7 * gib, params_b=7, block_count=32, architecture="llama", context=8192
        )
        self.assertEqual(small["gpu_layers"], 99)
        self.assertIsNone(small["n_cpu_moe"])

        dense = SCANNER.plan_memory_offload(
            15 * gib,
            params_b=14,
            block_count=40,
            architecture="llama",
            context=12288,
            aux_overhead_gib=1.2,
        )
        self.assertFalse(dense["moe"])
        self.assertTrue(dense["offloaded"])
        self.assertLess(dense["gpu_layers"], 40)
        self.assertGreaterEqual(dense["gpu_layers"], 0)
        self.assertEqual(dense["aux_overhead_gib"], 1.2)

        dense_no_aux = SCANNER.plan_memory_offload(
            15 * gib,
            params_b=14,
            block_count=40,
            architecture="llama",
            context=12288,
            aux_overhead_gib=0.0,
        )
        self.assertLess(dense["gpu_layers"], dense_no_aux["gpu_layers"])

        moe = SCANNER.plan_memory_offload(
            17 * gib,
            params_b=30,
            block_count=48,
            expert_count=64,
            architecture="qwen3moe",
            context=12288,
            aux_overhead_gib=0.6,
        )
        self.assertTrue(moe["moe"])
        self.assertTrue(moe["offloaded"])
        self.assertEqual(moe["n_cpu_moe"], 48)
        self.assertEqual(moe["mode"], "cpu-moe")
        self.assertEqual(moe["gpu_layers"], 99)

    def test_server_aux_validation_persistence_and_vram_overhead(self):
        old_dir = SERVER.MODEL_CONFIG_DIR
        with tempfile.TemporaryDirectory() as tmp:
            SERVER.MODEL_CONFIG_DIR = tmp
            try:
                SERVER.write_model_aux_config(
                    "m1",
                    {
                        "draft": {"path": "/tmp/d/draft.gguf", "enabled": True},
                        "vision": {"path": "/tmp/v/mmproj.gguf", "enabled": False},
                    },
                )
                cfg, _ = SERVER.read_model_config("m1")
                self.assertTrue(cfg["aux"]["draft"]["enabled"])
                self.assertFalse(cfg["aux"]["vision"]["enabled"])
                with self.assertRaises(ValueError):
                    SERVER._clean_model_aux_payload({"eagle": {"path": "a.gguf"}})
                with self.assertRaises(ValueError):
                    SERVER._clean_model_aux_payload({"vision": {"path": "a.bin"}})
                cleaned = SERVER._clean_model_aux_payload({"vision": "x/mmproj.gguf"})
                self.assertEqual(cleaned["vision"], {"path": "x/mmproj.gguf", "enabled": True})
            finally:
                SERVER.MODEL_CONFIG_DIR = old_dir

        fifo = SERVER.gpu_info
        ram = SERVER._system_ram_gib
        reg = SERVER.registry_model
        SERVER.gpu_info = lambda: [{"mem_total": 12 * 1024, "mem_free": 12 * 1024}]
        SERVER._system_ram_gib = lambda: 16.0
        base = {
            "id": "m",
            "size_bytes": int(15 * (1024 ** 3)),
            "block_count": 40,
            "params_b": 14,
            "params_string": "14B",
            "quantization": {"name": "Q4_K_M"},
            "architecture": "llama",
            "expert_count": 0,
            "max_context_length": 32768,
            "context_length": 12288,
            "default_context_length": 12288,
            "flags": "",
            "aux_selected": {},
        }
        SERVER.registry_model = lambda key: base
        try:
            load = {
                "context_length": 12288,
                "gpu_layers": 99,
                "flash_attention": "on",
                "cache_type_k": "q8_0",
                "cache_type_v": "q8_0",
            }
            none = SERVER.estimate_model_vram("m", 12288, load)
            base["aux_selected"] = {
                "draft": {"enabled": True, "path": "/tmp/draft.gguf"},
                "vision": {"enabled": True, "path": "/tmp/mmproj.gguf"},
            }
            both = SERVER.estimate_model_vram("m", 12288, load)
            self.assertFalse(none["draft_enabled"])
            self.assertEqual(none["aux_overhead_gib"], 0.0)
            self.assertTrue(both["draft_enabled"])
            self.assertTrue(both["vision_enabled"])
            self.assertEqual(both["aux_overhead_gib"], 1.2)
            self.assertAlmostEqual(both["vram_gib"] - none["vram_gib"], 1.2, places=2)
            self.assertEqual(both["vram_budget_gib"], 12.0)
            self.assertEqual(both["ram_budget_gib"], 16.0)
        finally:
            SERVER.gpu_info = fifo
            SERVER._system_ram_gib = ram
            SERVER.registry_model = reg

    def test_delete_single_shard_part_only_removes_that_part(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            p1 = root / "acme/model-00001-of-00002.gguf"
            p2 = root / "acme/model-00002-of-00002.gguf"
            make_gguf(p1, 100)
            make_gguf(p2, 200)
            entry = {
                "id": "model",
                "path": str(p1),
                "link_path": str(p1),
                "sharded": True,
                "shard_parts": [
                    {"part": 1, "name": p1.name, "path": str(p1), "link_path": str(p1), "exists": True},
                    {"part": 2, "name": p2.name, "path": str(p2), "link_path": str(p2), "exists": True},
                ],
            }
            saved = (
                SERVER.MODEL_ROOTS,
                SERVER.registry_model,
                SERVER.resync_llama_swap,
                SERVER.llama_running,
            )
            SERVER.MODEL_ROOTS = [str(root)]
            SERVER.registry_model = lambda key: entry if key == "model" else None
            SERVER.resync_llama_swap = lambda reason="": {"ok": True, "reason": reason}
            SERVER.llama_running = lambda timeout=5.0: (200, [], {})
            try:
                res = SERVER.delete_model("model", part=p2.name)
                with self.assertRaises(ValueError):
                    SERVER.delete_model("model", part="nope.gguf")
            finally:
                (
                    SERVER.MODEL_ROOTS,
                    SERVER.registry_model,
                    SERVER.resync_llama_swap,
                    SERVER.llama_running,
                ) = saved
            self.assertTrue(res["ok"])
            self.assertEqual(res["parts_removed"], 1)
            self.assertEqual(res["freed_bytes"], 200)
            self.assertEqual(res["part"], p2.name)
            self.assertTrue(p1.exists())
            self.assertFalse(p2.exists())


class MtpSupportTests(unittest.TestCase):
    def _runtime(self, tmp: str, name: str, help_text: str):
        runtime = Path(tmp) / name
        body = "#!/bin/sh\n"
        body += 'if [ "$1" = "--help" ]; then\n'
        body += "cat <<'HELP'\n" + help_text + "HELP\nfi\n"
        body += 'echo "version: fake"\n'
        runtime.write_text(body)
        runtime.chmod(0o755)
        return runtime

    def _modern_help(self):
        return (
            "  -md PATH  -ngld N  --mmproj PATH\n"
            "  --spec-type [none|draft-simple|draft-mtp|ngram-cache]\n"
        )

    def test_modern_spec_type_emits_mtp_sidecar_and_legacy_runtime_falls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            make_gguf(root / "acme/gemma-3n-E2B-it-Q4_K_M.gguf", 100)
            mtp = root / "acme/gemma-3n-E2B-it-MTP-Q4_K_M.gguf"
            make_gguf(mtp, 50)

            modern = self._runtime(tmp, "llama-server-modern", self._modern_help())
            models, _skipped, _aux = SCANNER.scan_models(
                str(root), str(modern), None, return_extra=True
            )
            main = {m["id"]: m for m in models}["gemma-3n-e2b-it"]
            self.assertEqual(main["aux_supported"].get("mtp"), "--spec-type draft-mtp")
            self.assertEqual(main["aux_selected"]["mtp"]["filename"], mtp.name)
            self.assertTrue(main["aux_selected"]["mtp"]["enabled"])
            applied = main["aux_flags_applied"]["mtp"]
            self.assertTrue(applied["applied"])
            self.assertEqual(applied["flag"], "--spec-type")
            self.assertEqual(applied["spec_type"], "draft-mtp")
            self.assertFalse(applied["builtin"])
            self.assertEqual(applied["path"], str(mtp))
            expected = (
                "-md " + SCANNER.shlex_quote(str(mtp.resolve()))
                + " -ngld 99 --spec-type draft-mtp"
            )
            self.assertIn(expected, main["flags"])
            self.assertNotIn("--mtp-gguf", main["flags"])
            self.assertAlmostEqual(main["aux_overhead_gib"], 0.2, places=2)
            yaml_text = SCANNER.render_yaml(models, str(Path(tmp) / "models.json"), str(root))
            self.assertIn(expected, yaml_text)
            self.assertNotIn("--mtp-gguf", yaml_text)

            legacy = self._runtime(tmp, "llama-server-legacy", "  --mtp-gguf PATH\n")
            models_l, _s, _a = SCANNER.scan_models(
                str(root), str(legacy), None, return_extra=True
            )
            main_l = {m["id"]: m for m in models_l}["gemma-3n-e2b-it"]
            self.assertEqual(main_l["aux_supported"].get("mtp"), "--mtp-gguf")
            applied_l = main_l["aux_flags_applied"]["mtp"]
            self.assertTrue(applied_l["applied"])
            self.assertEqual(applied_l["flag"], "--mtp-gguf")
            self.assertIn(
                "--mtp-gguf " + SCANNER.shlex_quote(str(mtp.resolve())),
                main_l["flags"],
            )
            self.assertNotIn("--spec-type", main_l["flags"])

    def test_mtp_prefix_sidecar_is_modern_mtp_not_draft(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            make_gguf(root / "acme/Qwen3.5-9B-Q4_K_M.gguf", 100)
            mtp = root / "acme/mtp-Qwen3.5-9B-BF16.gguf"
            make_gguf(mtp, 40)
            runtime = self._runtime(tmp, "llama-server", self._modern_help())
            models, _skipped, aux = SCANNER.scan_models(
                str(root), str(runtime), None, return_extra=True
            )
            main = next(m for m in models if m["id"] == "qwen3.5-9b")
            self.assertEqual(main["auxiliary"]["draft"], [])
            self.assertEqual([a["filename"] for a in main["auxiliary"]["mtp"]], [mtp.name])
            self.assertEqual(aux[0]["type"], "mtp")
            self.assertEqual(aux[0]["model_ids"], [main["id"]])
            self.assertEqual(main["aux_selected"]["mtp"]["filename"], mtp.name)
            self.assertIn(
                "-md " + SCANNER.shlex_quote(str(mtp.resolve()))
                + " -ngld 99 --spec-type draft-mtp",
                main["flags"],
            )

    def test_builtin_mtp_toggle_and_runtime_capability(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            main_path = root / "acme/Qwen3.5-4B-Q4_K_M.gguf"
            make_gguf_with_metadata(
                main_path,
                [
                    ("general.architecture", 8, "qwen35"),
                    ("qwen35.block_count", 4, 32),
                    ("qwen35.nextn_predict_layers", 4, 1),
                ],
                pad_bytes=100,
            )
            modern = self._runtime(tmp, "llama-server-modern", self._modern_help())
            old = self._runtime(tmp, "llama-server-old", "  -md PATH  --mmproj PATH\n")

            models, _skipped, _aux = SCANNER.scan_models(
                str(root), str(modern), None, return_extra=True
            )
            main = models[0]
            self.assertTrue(main["mtp_builtin"])
            self.assertEqual(main["nextn_predict_layers"], 1)
            self.assertTrue(main["aux_selected"]["mtp"]["enabled"])
            self.assertTrue(main["aux_selected"]["mtp"]["auto"])
            self.assertTrue(main["aux_selected"]["mtp"]["builtin"])
            self.assertEqual(main["aux_selected"]["mtp"]["path"], "")
            applied = main["aux_flags_applied"]["mtp"]
            self.assertTrue(applied["applied"])
            self.assertTrue(applied["builtin"])
            self.assertIn("--spec-type draft-mtp", main["flags"])
            self.assertNotIn("-md ", main["flags"])
            self.assertNotIn("--mtp-gguf", main["flags"])

            # Explicit config can disable built-in MTP.
            overrides = Path(tmp) / "overrides"
            overrides.mkdir()
            cfg = overrides / "qwen3.5-4b.json"
            cfg.write_text(json.dumps({"aux": {"mtp": {"path": "", "enabled": False}}}))
            models_off, _s, _a = SCANNER.scan_models(
                str(root), str(modern), str(overrides), return_extra=True
            )
            main_off = models_off[0]
            self.assertFalse(main_off["aux_selected"]["mtp"]["enabled"])
            self.assertFalse(main_off["aux_selected"]["mtp"]["auto"])
            self.assertTrue(main_off["aux_selected"]["mtp"]["builtin"])
            self.assertNotIn("--spec-type", main_off["flags"])
            self.assertNotIn("mtp", main_off["aux_flags_applied"])

            # Explicit config can re-enable built-in MTP.
            cfg.write_text(json.dumps({"aux": {"mtp": {"path": "", "enabled": True}}}))
            models_on, _s, _a = SCANNER.scan_models(
                str(root), str(modern), str(overrides), return_extra=True
            )
            main_on = models_on[0]
            self.assertTrue(main_on["aux_selected"]["mtp"]["enabled"])
            self.assertFalse(main_on["aux_selected"]["mtp"]["auto"])
            self.assertTrue(main_on["aux_flags_applied"]["mtp"]["applied"])
            self.assertIn("--spec-type draft-mtp", main_on["flags"])

            # Old runtime: auto stays off; forced enable reports unsupported.
            models_old, _s, _a = SCANNER.scan_models(
                str(root), str(old), None, return_extra=True
            )
            main_old = models_old[0]
            self.assertTrue(main_old["mtp_builtin"])
            self.assertFalse(main_old["aux_selected"]["mtp"]["enabled"])
            self.assertNotIn("--spec-type", main_old["flags"])
            self.assertNotIn("mtp", main_old["aux_flags_applied"])
            models_forced, _s, _a = SCANNER.scan_models(
                str(root), str(old), str(overrides), return_extra=True
            )
            main_forced = models_forced[0]
            self.assertTrue(main_forced["aux_selected"]["mtp"]["enabled"])
            self.assertFalse(main_forced["aux_flags_applied"]["mtp"]["applied"])
            self.assertEqual(
                main_forced["aux_flags_applied"]["mtp"]["reason"], "flag_unsupported"
            )
            self.assertNotIn("--spec-type", main_forced["flags"])

    def test_builtin_mtp_with_sidecar_prefers_sidecar(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            make_gguf_with_metadata(
                root / "acme/Qwen3.5-4B-Q4_K_M.gguf",
                [
                    ("general.architecture", 8, "qwen35"),
                    ("qwen35.nextn_predict_layers", 4, 1),
                ],
                pad_bytes=100,
            )
            mtp = root / "acme/mtp-Qwen3.5-4B-BF16.gguf"
            make_gguf(mtp, 30)
            modern = self._runtime(tmp, "llama-server-modern", self._modern_help())
            models, _s, _a = SCANNER.scan_models(
                str(root), str(modern), None, return_extra=True
            )
            main = models[0]
            self.assertEqual(main["aux_selected"]["mtp"]["path"], str(mtp))
            self.assertTrue(main["aux_flags_applied"]["mtp"]["applied"])
            self.assertFalse(main["aux_flags_applied"]["mtp"]["builtin"])
            self.assertIn(
                "-md " + SCANNER.shlex_quote(str(mtp.resolve()))
                + " -ngld 99 --spec-type draft-mtp",
                main["flags"],
            )

    def test_server_mtp_companion_overhead_uses_actual_file_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            mtp = Path(tmp) / "mtp-model.gguf"
            make_gguf(mtp, 4096)
            old_reg = SERVER.registry_model
            old_gpu = SERVER.gpu_info
            old_ram = SERVER._system_ram_gib
            old_avail = SERVER._system_ram_available_gib
            base = {
                "id": "mtp-owned",
                "size_bytes": int(4 * (1024 ** 3)),
                "params_b": 7,
                "architecture": "llama",
                "block_count": 32,
                "expert_count": 0,
                "context_length": 8192,
                "aux_selected": {
                    "mtp": {"enabled": True, "path": str(mtp)},
                },
                "quantization": {"name": "Q4_K_M"},
            }
            SERVER.registry_model = lambda key: base
            SERVER.gpu_info = lambda: [{"mem_total": 12288, "mem_free": 12288}]
            SERVER._system_ram_gib = lambda: 16.0
            SERVER._system_ram_available_gib = lambda: 12.0
            try:
                est = SERVER.estimate_model_vram(
                    "mtp-owned",
                    8192,
                    {
                        "context_length": 8192,
                        "gpu_layers": 99,
                        "flash_attention": "on",
                        "cache_type_k": "q8_0",
                        "cache_type_v": "q8_0",
                        "extra_flags": "",
                    },
                )
                self.assertEqual(est["aux_overhead_items"][0]["kind"], "mtp")
                self.assertTrue(est["aux_overhead_items"][0]["exists"])
                self.assertAlmostEqual(est["aux_overhead_gib"], 0.2, places=2)
            finally:
                SERVER.registry_model = old_reg
                SERVER.gpu_info = old_gpu
                SERVER._system_ram_gib = old_ram
                SERVER._system_ram_available_gib = old_avail

    @unittest.skipIf(os.geteuid() == 0, "staging sync test runs as non-root")
    def test_mtp_spec_type_reaches_llama_swap_validate_and_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "models"
            make_gguf(root / "acme/Qwen3.5-9B-Q4_K_M.gguf", 100)
            mtp = root / "acme/mtp-Qwen3.5-9B-BF16.gguf"
            make_gguf(mtp, 20)
            runtime = tmp_path / "fake-llama-server"
            runtime.write_text(
                "#!/bin/sh\n"
                'if [ "$1" = "--help" ]; then\n'
                "  echo '  -md PATH  -ngld N  --mmproj PATH  --spec-type [none|draft-simple|draft-mtp]'\n"
                "fi\n"
                "echo 'version: fake'\n"
            )
            runtime.chmod(0o755)
            base = tmp_path / "base"
            (base / "bin").mkdir(parents=True)
            (base / "llama-swap-scan.py").symlink_to(ROOT / "llama-swap-scan.py")
            fake_bin = base / "bin" / "llama-swap"
            fake_bin.write_text(
                "#!/bin/sh\n"
                "printf '%s\\n' \"$*\" >> \"$FAKE_SWAP_LOG\"\n"
                'if [ "$1" = "-config" ]; then cp "$2" "$FAKE_SWAP_CFG"; fi\n'
                "exit 0\n"
            )
            fake_bin.chmod(0o755)
            cfg = tmp_path / "config.yaml"
            reg = tmp_path / "models.json"
            log = tmp_path / "validate.log"
            seen_cfg = tmp_path / "validated.yaml"
            env = os.environ.copy()
            env.update(
                {
                    "LLAMA_SWAP_BASE_DIR": str(base),
                    "LLAMA_SWAP_MODELS_DIR": str(root),
                    "LLAMA_SWAP_RUNTIME": str(runtime),
                    "LLAMA_SWAP_CONFIG": str(cfg),
                    "LLAMA_SWAP_REGISTRY": str(reg),
                    "LLAMA_SWAP_OVERRIDES_DIR": str(tmp_path / "overrides"),
                    "FAKE_SWAP_LOG": str(log),
                    "FAKE_SWAP_CFG": str(seen_cfg),
                }
            )
            proc = subprocess.run(
                ["bash", str(ROOT / "llama-swap-sync.sh")],
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            expected = (
                "-md " + SCANNER.shlex_quote(str(mtp))
                + " -ngld 99 --spec-type draft-mtp"
            )
            for text in (cfg.read_text(), seen_cfg.read_text()):
                self.assertIn("mtp-Qwen3.5-9B-BF16.gguf", text)
                self.assertIn(expected, text)
            self.assertIn("-config", log.read_text())
            self.assertIn("-validate", log.read_text())



class VramEstimateAccuracyTests(unittest.TestCase):
    def test_estimate_reads_gguf_kv_geometry_and_live_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "models"
            path = root / "Qwen3-8B-Q4_K_M.gguf"
            make_gguf_with_metadata(
                path,
                [
                    ("general.architecture", 8, "llama"),
                    ("llama.block_count", 4, 32),
                    ("llama.embedding_length", 4, 4096),
                    ("llama.attention.head_count", 4, 32),
                    ("llama.attention.head_count_kv", 4, 8),
                    ("llama.attention.key_length", 4, 128),
                    ("llama.attention.value_length", 4, 128),
                    ("llama.expert_count", 4, 0),
                ],
                pad_bytes=1024,
            )
            base = {
                "id": "m",
                "path": str(path),
                "size_bytes": path.stat().st_size,
                "params_b": 8,
                "params_string": "8B",
                "architecture": "llama",
                "block_count": 32,
                "expert_count": 0,
                "max_context_length": 32768,
                "context_length": 16384,
                "default_context_length": 16384,
                "aux_selected": {},
                "quantization": {"name": "Q4_K_M"},
            }
            old_reg = SERVER.registry_model
            old_gpu = SERVER.gpu_info
            old_ram = SERVER._system_ram_gib
            old_avail = SERVER._system_ram_available_gib
            SERVER.registry_model = lambda key: base
            SERVER.gpu_info = lambda: [{"mem_total": 12288, "mem_free": 11264}]
            SERVER._system_ram_gib = lambda: 16.0
            SERVER._system_ram_available_gib = lambda: 12.0
            try:
                load = {
                    "context_length": 12288,
                    "gpu_layers": 99,
                    "flash_attention": "on",
                    "cache_type_k": "q8_0",
                    "cache_type_v": "q8_0",
                    "extra_flags": "",
                }
                est = SERVER.estimate_model_vram("m", 12288, load)
                self.assertEqual(est["kv_source"], "gguf")
                self.assertEqual(est["kv_layers"], 32)
                self.assertEqual(est["kv_heads"], 8)
                self.assertEqual(est["kv_head_dim"], 128)
                self.assertEqual(est["kv_bytes_per_token"], 69632)
                expected_kv = round(69632 * 12288 / (1024 ** 3), 2)
                self.assertAlmostEqual(est["kv_gib"], expected_kv, places=2)
                # The previous flat heuristic was ~1.6 GiB at 12K context.
                self.assertLess(est["kv_gib"], 1.2)
                self.assertEqual(est["gpu_total_gib"], 12.0)
                self.assertEqual(est["gpu_free_gib"], 11.0)
                self.assertAlmostEqual(est["vram_usable_gib"], 10.4, places=2)
                self.assertEqual(est["system_ram_available_gib"], 12.0)
                self.assertAlmostEqual(est["ram_usable_gib"], 11.4, places=2)
                # Older registry entries do not carry the new metadata fields;
                # the estimator should read them live from the GGUF header.
                stripped = {
                    k: v
                    for k, v in base.items()
                    if k not in ("block_count", "expert_count")
                }
                meta = SERVER._estimate_meta_for_reg(stripped)
                self.assertEqual(meta.get("block_count"), 32)
                self.assertEqual(meta.get("head_count_kv"), 8)
                self.assertEqual(meta.get("key_length"), 128)
                est2 = SERVER.estimate_model_vram(
                    "m", 16384, {**load, "context_length": 16384}
                )
                self.assertEqual(est2["kv_source"], "gguf")
                self.assertEqual(est2["kv_layers"], 32)
                raw_meta = SCANNER.read_gguf_metadata(str(path))
                self.assertEqual(raw_meta["llama.attention.head_count_kv"], 8)
                scanned, _skipped, _aux = SCANNER.scan_models(
                    str(root), str(Path(tmp) / "llama-server"), None, return_extra=True
                )
                # LLM model is discovered with the new metadata fields stored.
                self.assertEqual(len(scanned), 1)
                self.assertEqual(scanned[0]["block_count"], 32)
                self.assertEqual(scanned[0]["embedding_length"], 4096)
                self.assertEqual(scanned[0]["head_count"], 32)
                self.assertEqual(scanned[0]["head_count_kv"], 8)
                self.assertEqual(scanned[0]["key_length"], 128)
                self.assertEqual(scanned[0]["value_length"], 128)
            finally:
                SERVER.registry_model = old_reg
                SERVER.gpu_info = old_gpu
                SERVER._system_ram_gib = old_ram
                SERVER._system_ram_available_gib = old_avail

    def test_hardware_free_memory_is_fresh_and_respects_reserve(self):
        old_reg = SERVER.registry_model
        old_gpu = SERVER.gpu_info
        old_ram = SERVER._system_ram_gib
        old_avail = SERVER._system_ram_available_gib
        state = {"free": 11264, "avail": 14.0}
        base = {
            "id": "fresh-model",
            "size_bytes": int(5 * (1024 ** 3)),
            "params_b": 8,
            "params_string": "8B",
            "architecture": "llama",
            "block_count": 32,
            "expert_count": 0,
            "max_context_length": 32768,
            "context_length": 16384,
            "aux_selected": {},
            "quantization": {"name": "Q4_K_M"},
        }
        SERVER.registry_model = lambda key: base
        SERVER.gpu_info = lambda: [
            {"mem_total": 12288, "mem_free": state["free"]}
        ]
        SERVER._system_ram_gib = lambda: 16.0
        SERVER._system_ram_available_gib = lambda: state["avail"]
        try:
            load = {
                "context_length": 8192,
                "gpu_layers": 99,
                "flash_attention": "on",
                "cache_type_k": "q8_0",
                "cache_type_v": "q8_0",
                "extra_flags": "",
            }
            first = SERVER.estimate_model_vram("fresh-model", 8192, load)
            self.assertEqual(first["gpu_free_gib"], 11.0)
            self.assertAlmostEqual(first["vram_usable_gib"], 10.4, places=2)
            self.assertTrue(first["fits_vram"])
            # Same model + same params should reuse cached model math, but
            # hardware free/available memory must be re-read every request.
            state["free"] = 2048
            state["avail"] = 4.0
            second = SERVER.estimate_model_vram("fresh-model", 8192, load)
            self.assertEqual(second["vram_gib"], first["vram_gib"])
            self.assertEqual(second["gpu_free_gib"], 2.0)
            self.assertAlmostEqual(second["vram_usable_gib"], 1.4, places=2)
            self.assertFalse(second["fits_vram"])
            self.assertEqual(second["system_ram_available_gib"], 4.0)
            self.assertAlmostEqual(second["ram_usable_gib"], 3.4, places=2)
            self.assertLess(second["vram_headroom_gib"], 0)
        finally:
            SERVER.registry_model = old_reg
            SERVER.gpu_info = old_gpu
            SERVER._system_ram_gib = old_ram
            SERVER._system_ram_available_gib = old_avail

    def test_moe_cpu_offload_fraction_scales_with_layers(self):
        old_reg = SERVER.registry_model
        old_gpu = SERVER.gpu_info
        old_ram = SERVER._system_ram_gib
        old_avail = SERVER._system_ram_available_gib
        base = {
            "id": "moe-model",
            "size_bytes": int(17 * (1024 ** 3)),
            "params_b": 30,
            "params_string": "30B-A3B",
            "architecture": "qwen3moe",
            "block_count": 48,
            "expert_count": 64,
            "expert_used_count": 8,
            "max_context_length": 32768,
            "context_length": 12288,
            "aux_selected": {},
            "quantization": {"name": "Q4_K_M"},
        }
        SERVER.registry_model = lambda key: base
        SERVER.gpu_info = lambda: [{"mem_total": 12288, "mem_free": 12288}]
        SERVER._system_ram_gib = lambda: 32.0
        SERVER._system_ram_available_gib = lambda: 24.0
        try:
            common = {
                "context_length": 8192,
                "gpu_layers": 99,
                "flash_attention": "on",
                "cache_type_k": "q8_0",
                "cache_type_v": "q8_0",
                "extra_flags": "",
            }
            full = SERVER.estimate_model_vram(
                "moe-model", 8192, {**common, "n_cpu_moe": 48}
            )
            half = SERVER.estimate_model_vram(
                "moe-model", 8192, {**common, "n_cpu_moe": 24}
            )
            self.assertEqual(full["moe_cpu_layers"], 48)
            self.assertAlmostEqual(full["moe_expert_fraction"], 0.8, places=2)
            self.assertEqual(half["moe_cpu_layers"], 24)
            self.assertAlmostEqual(half["moe_expert_fraction"], 0.4, places=2)
            self.assertLess(half["ram_gib"], full["ram_gib"])
            self.assertGreater(half["weights_vram_gib"], full["weights_vram_gib"])
            flag_full = SERVER.estimate_model_vram(
                "moe-model",
                8192,
                {**common, "n_cpu_moe": 0, "extra_flags": "--cpu-moe"},
            )
            self.assertEqual(flag_full["moe_cpu_layers"], 48)
            self.assertAlmostEqual(flag_full["moe_expert_fraction"], 0.8, places=2)
            self.assertEqual(flag_full["moe_offload_reasons"], ["--cpu-moe"])
        finally:
            SERVER.registry_model = old_reg
            SERVER.gpu_info = old_gpu
            SERVER._system_ram_gib = old_ram
            SERVER._system_ram_available_gib = old_avail

    def test_companion_overhead_uses_actual_file_size_when_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            draft = Path(tmp) / "draft-model.gguf"
            make_gguf(draft, 2048)
            old_reg = SERVER.registry_model
            old_gpu = SERVER.gpu_info
            old_ram = SERVER._system_ram_gib
            old_avail = SERVER._system_ram_available_gib
            base = {
                "id": "draft-owned",
                "size_bytes": int(4 * (1024 ** 3)),
                "params_b": 7,
                "architecture": "llama",
                "block_count": 32,
                "expert_count": 0,
                "context_length": 8192,
                "aux_selected": {
                    "draft": {"enabled": True, "path": str(draft)},
                    "vision": {"enabled": False, "path": ""},
                },
                "quantization": {"name": "Q4_K_M"},
            }
            SERVER.registry_model = lambda key: base
            SERVER.gpu_info = lambda: [{"mem_total": 12288, "mem_free": 12288}]
            SERVER._system_ram_gib = lambda: 16.0
            SERVER._system_ram_available_gib = lambda: 12.0
            try:
                est = SERVER.estimate_model_vram(
                    "draft-owned",
                    8192,
                    {
                        "context_length": 8192,
                        "gpu_layers": 99,
                        "flash_attention": "on",
                        "cache_type_k": "q8_0",
                        "cache_type_v": "q8_0",
                        "extra_flags": "",
                    },
                )
                self.assertEqual(est["aux_overhead_items"][0]["kind"], "draft")
                self.assertTrue(est["aux_overhead_items"][0]["exists"])
                self.assertAlmostEqual(est["aux_overhead_gib"], 0.2, places=2)
            finally:
                SERVER.registry_model = old_reg
                SERVER.gpu_info = old_gpu
                SERVER._system_ram_gib = old_ram
                SERVER._system_ram_available_gib = old_avail


class SetupOptional2faTests(unittest.TestCase):
    def _handler(self, body=None):
        handler = object.__new__(SERVER.Handler)
        handler.client_address = ("127.0.0.1", 50000)
        handler._body = body if body is not None else {}
        handler.responses = []
        handler.read_body = lambda: handler._body
        handler.send_json = lambda code, obj, extra_headers=None: handler.responses.append(
            (code, obj, extra_headers or {})
        )
        handler.session_cookie = lambda token, max_age: "lmsd_session=test-token"
        return handler

    @contextlib.contextmanager
    def _auth_state(self, require_2fa=False):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            with mock.patch.object(SERVER, "ADMIN_FILE", str(state / "admin.json")), \
                 mock.patch.object(SERVER, "TOTP_FILE", str(state / "totp.json")), \
                 mock.patch.object(SERVER, "FIRST_RUN", True), \
                 mock.patch.object(SERVER, "SETUP_PENDING", False), \
                 mock.patch.object(SERVER, "ADMIN_USERNAME", "admin"), \
                 mock.patch.object(SERVER, "ADMIN_PW_HASH", ""), \
                 mock.patch.object(SERVER, "DASHBOARD_PASSWORD", ""), \
                 mock.patch.object(SERVER, "SETUP_REQUIRE_2FA", require_2fa), \
                 mock.patch.object(SERVER, "SESSION_DAYS", 30), \
                 mock.patch.object(
                     SERVER,
                     "make_session",
                     return_value=("test-token", time.time() + 3600),
                 ), \
                 mock.patch.object(SERVER, "qr_svg", return_value="<svg>qr</svg>"), \
                 mock.patch.object(SERVER, "login_ok", lambda ip: None):
                yield state

    def test_default_policy_is_optional_and_env_example_matches(self):
        self.assertFalse(SERVER.SETUP_REQUIRE_2FA)
        server_src = (ROOT / "dashboard" / "server.py").read_text()
        env_example = (ROOT / "dashboard" / ".env.example").read_text()
        self.assertIn('SETUP_REQUIRE_2FA = env_bool("SETUP_REQUIRE_2FA", False)', server_src)
        self.assertIn("SETUP_REQUIRE_2FA=false", env_example)

    def test_optional_setup_completes_without_2fa_and_allows_login(self):
        with self._auth_state(False):
            handler = self._handler(
                {
                    "username": "admin",
                    "password": "Password123",
                    "confirm": "Password123",
                    "enable_2fa": False,
                }
            )
            handler.handle_setup_account()
            code, payload, headers = handler.responses[-1]
            self.assertEqual(code, 200)
            self.assertEqual(payload["step"], "done")
            self.assertFalse(payload["totp_enabled"])
            self.assertTrue(payload["totp_skipped"])
            self.assertFalse(payload["require_2fa"])
            self.assertIn("Set-Cookie", headers)

            self.assertFalse(SERVER.SETUP_PENDING)
            self.assertFalse(SERVER.FIRST_RUN)
            self.assertFalse(SERVER.setup_required())
            admin = SERVER.load_admin()
            self.assertFalse(admin["setup_pending"])
            self.assertFalse(admin["totp"]["enabled"])
            totp = SERVER._load_totp()
            self.assertFalse(totp["enabled"])
            self.assertEqual(totp.get("pending_secret"), "")
            self.assertEqual(totp.get("secret"), "")

            status_handler = self._handler()
            status_handler.handle_setup_status()
            _, status_payload, _ = status_handler.responses[-1]
            self.assertEqual(status_payload["step"], "done")
            self.assertFalse(status_payload["required"])
            self.assertFalse(status_payload["require_2fa"])
            self.assertTrue(status_payload["can_skip"])

            login_handler = self._handler({"password": "Password123"})
            login_handler.handle_login()
            login_code, login_payload, login_headers = login_handler.responses[-1]
            self.assertEqual(login_code, 200)
            self.assertTrue(login_payload["ok"])
            self.assertNotIn("totp_required", login_payload)
            self.assertIn("Set-Cookie", login_headers)

    def test_optional_setup_opt_in_returns_qr_and_enables_after_code(self):
        with self._auth_state(False):
            handler = self._handler(
                {
                    "username": "admin",
                    "password": "Password123",
                    "confirm": "Password123",
                    "enable_2fa": True,
                }
            )
            handler.handle_setup_account()
            code, payload, headers = handler.responses[-1]
            self.assertEqual(code, 200)
            self.assertEqual(payload["step"], "totp")
            self.assertTrue(payload["can_skip"])
            self.assertFalse(payload["require_2fa"])
            self.assertTrue(payload["secret"])
            self.assertIn("<svg", payload["qr_svg"])
            self.assertNotIn("Set-Cookie", headers)

            self.assertTrue(SERVER.SETUP_PENDING)
            self.assertTrue(SERVER.setup_required())
            admin = SERVER.load_admin()
            self.assertTrue(admin["setup_pending"])
            totp = SERVER._load_totp()
            self.assertFalse(totp["enabled"])
            self.assertEqual(totp["pending_secret"], payload["secret"])

            verify_handler = self._handler(
                {"code": SERVER._totp_code(payload["secret"]), "enable": True}
            )
            verify_handler.handle_setup_2fa()
            verify_code, verified, verify_headers = verify_handler.responses[-1]
            self.assertEqual(verify_code, 200)
            self.assertEqual(verified["step"], "done")
            self.assertTrue(verified["totp_enabled"])
            self.assertFalse(verified["totp_skipped"])
            self.assertEqual(len(verified["recovery_codes"]), 10)
            self.assertIn("Set-Cookie", verify_headers)
            self.assertFalse(SERVER.SETUP_PENDING)
            self.assertFalse(SERVER.setup_required())
            admin = SERVER.load_admin()
            self.assertFalse(admin["setup_pending"])
            self.assertTrue(admin["totp"]["enabled"])
            totp = SERVER._load_totp()
            self.assertTrue(totp["enabled"])
            self.assertEqual(totp["pending_secret"], "")
            self.assertTrue(totp["secret"])

    def test_optional_setup_can_skip_pending_2fa(self):
        with self._auth_state(False):
            handler = self._handler(
                {
                    "username": "admin",
                    "password": "Password123",
                    "confirm": "Password123",
                    "enable_2fa": True,
                }
            )
            handler.handle_setup_account()
            self.assertTrue(SERVER.SETUP_PENDING)

            skip_handler = self._handler({})
            skip_handler.handle_setup_skip()
            code, payload, headers = skip_handler.responses[-1]
            self.assertEqual(code, 200)
            self.assertEqual(payload["step"], "done")
            self.assertFalse(payload["totp_enabled"])
            self.assertTrue(payload["can_skip"])
            self.assertIn("Set-Cookie", headers)
            self.assertFalse(SERVER.SETUP_PENDING)
            self.assertFalse(SERVER.setup_required())
            admin = SERVER.load_admin()
            self.assertFalse(admin["setup_pending"])
            self.assertFalse(admin["totp"]["enabled"])
            totp = SERVER._load_totp()
            self.assertFalse(totp["enabled"])
            self.assertEqual(totp.get("pending_secret"), "")
            self.assertEqual(totp.get("secret"), "")

    def test_require_2fa_override_still_forces_enrollment(self):
        with self._auth_state(True):
            handler = self._handler(
                {
                    "username": "admin",
                    "password": "Password123",
                    "confirm": "Password123",
                    "enable_2fa": False,
                }
            )
            handler.handle_setup_account()
            code, payload, _ = handler.responses[-1]
            self.assertEqual(code, 200)
            self.assertEqual(payload["step"], "totp")
            self.assertTrue(payload["require_2fa"])
            self.assertFalse(payload["can_skip"])
            self.assertTrue(SERVER.SETUP_PENDING)

            skip_handler = self._handler({})
            skip_handler.handle_setup_skip()
            skip_code, skip_payload, _ = skip_handler.responses[-1]
            self.assertEqual(skip_code, 403)
            self.assertIn("SETUP_REQUIRE_2FA=true", skip_payload["error"])
            self.assertTrue(SERVER.SETUP_PENDING)

            status_handler = self._handler()
            status_handler.handle_setup_status()
            _, status_payload, _ = status_handler.responses[-1]
            self.assertEqual(status_payload["step"], "totp")
            self.assertTrue(status_payload["require_2fa"])
            self.assertFalse(status_payload["can_skip"])

    def test_setup_ui_surfaces_optional_2fa_as_a_choice(self):
        setup = (ROOT / "dashboard" / "static" / "setup.html").read_text()
        app = (ROOT / "dashboard" / "static" / "app.js").read_text()
        i18n = (ROOT / "dashboard" / "static" / "i18n.js").read_text()
        for marker in (
            'id="setupEnable2fa"',
            "enable2faOpt",
            "enable2faOptHint",
            "enable2faRequired",
            "verifyNoEnable",
            "update2faChoiceUi",
            "enable_2fa: enable2fa",
            'id="setupSkip"',
        ):
            self.assertIn(marker, setup)
        for marker in (
            "กำลังตั้งค่า 2FA — สแกน QR หรือข้ามได้",
            "ไม่ได้เปิดใช้ (ไม่บังคับ) — เปิดภายหลังได้ที่หน้าตั้งค่าความปลอดภัย",
            "ไม่บังคับ — จะเปิดตอนสร้างบัญชีหรือภายหลังก็ได้",
        ):
            self.assertIn(marker, app)
        for marker in (
            "2FA ตอนติดตั้ง",
            "กำลังตั้งค่า 2FA — สแกน QR หรือข้ามได้",
            "ไม่ได้เปิดใช้ (ไม่บังคับ) — เปิดภายหลังได้ที่หน้าตั้งค่าความปลอดภัย",
            "ต้องตั้งค่าหลังสร้างบัญชี",
            "ไม่บังคับ — จะเปิดตอนสร้างบัญชีหรือภายหลังก็ได้",
            "ไม่บังคับ (ตัวเลือก)",
        ):
            self.assertIn(marker, i18n)


class ConsolidatedComponentsSettingsUiTests(unittest.TestCase):
    def test_sidebar_components_and_settings_tabs_structure(self):
        index = (ROOT / "dashboard" / "static" / "index.html").read_text()
        app = (ROOT / "dashboard" / "static" / "app.js").read_text()
        css = (ROOT / "dashboard" / "static" / "style.css").read_text()
        i18n = (ROOT / "dashboard" / "static" / "i18n.js").read_text()

        nav_start = index.index('<div class="nav-group nav-secondary">')
        nav_end = index.index("</div>", nav_start)
        nav_secondary = index[nav_start:nav_end]
        self.assertIn('data-tab="settings"', nav_secondary)
        self.assertIn("data-logout", nav_secondary)
        self.assertNotIn("data-open-components", nav_secondary)
        self.assertNotIn("navUnloadAll", nav_secondary)
        self.assertNotIn("navUnloadAll", app)

        setup_start = index.index('<section id="tab-setup"')
        setup_end = index.index("</section>", setup_start)
        setup = index[setup_start:setup_end]
        for marker in (
            'id="setupWizardCard"',
            'id="componentsPanel"',
            'id="componentsGrid"',
            'data-component="llama_swap"',
            'data-component="ollama"',
            'id="componentsCheckUpdatesBtn"',
            'id="componentsRefreshBtn"',
            'id="installCommandsPanel"',
            "installCmdBase",
            "installCmdAll",
        ):
            self.assertIn(marker, setup)
        for removed in (
            "setupSecurityBadge",
            "installSummaryBadge",
            "install-grid",
            "<summary>?</summary>",
        ):
            self.assertNotIn(removed, setup)
        self.assertLess(setup.index('id="componentsPanel"'), setup.index('id="installCommandsPanel"'))

        settings_start = index.index('<section id="tab-settings"')
        settings_end = index.index("</section>", settings_start)
        settings = index[settings_start:settings_end]
        for tab in ("general", "system", "security", "danger"):
            self.assertIn(f'data-settings-tab="{tab}"', settings)
            self.assertIn(f'data-settings-pane="{tab}"', settings)
        self.assertNotIn('id="componentsPanel"', settings)
        self.assertNotIn("Security (Single Admin)", settings)
        self.assertNotIn("ความปลอดภัย (Single Admin)", settings)
        self.assertEqual(settings.count('id="secStatus"'), 1)
        self.assertEqual(settings.count('id="authInfoPre"'), 1)
        self.assertIn('id="backupPanel"', settings)
        self.assertIn("Backup &amp; Restore", settings)
        for backup_id in (
            "backupExport",
            "backupImport",
            "configBackupExport",
            "configBackupImport",
        ):
            self.assertIn(f'id="{backup_id}"', settings)

        general = settings[settings.index('data-settings-pane="general"'):settings.index('data-settings-pane="system"')]
        for marker in ("llama-swap server", "Auto-Unload เมื่อไม่ได้ใช้งาน", 'id="strataPanel"', 'id="rgbPanel"'):
            self.assertIn(marker, general)
        system = settings[settings.index('data-settings-pane="system"'):settings.index('data-settings-pane="security"')]
        for marker in ('id="systemOpsPanel"', 'id="healthPanel"', "System / paths", "Disk &amp; Cache"):
            self.assertIn(marker, system)
        security = settings[settings.index('data-settings-pane="security"'):settings.index('data-settings-pane="danger"')]
        for marker in ('id="secStatus"', 'id="authInfoPre"', 'id="backupPanel"'):
            self.assertIn(marker, security)
        danger = settings[settings.index('data-settings-pane="danger"'):]
        for marker in ('id="rebootShutdownPanel"', 'id="resetAiPanel"', 'id="deleteAiPanel"', 'id="rebootBtn"', 'id="shutdownBtn"'):
            self.assertIn(marker, danger)

        for details_id in ("sysOpsBackupsDetails", "sysOpsHistoryDetails", "healthIncidentsDetails"):
            self.assertIn(f'<details class="adv" id="{details_id}">', settings)

        for marker in (
            'function setSettingsTab(name)',
            'arch-local-ai.settings.tab',
            'setTab("setup");',
            'setSettingsTab("general");',
            'loadSetupStatus();',
            'loadComponents();',
            'loadComponentUpdates(false);',
            'updateBtn.classList.toggle("hidden", !info.installed)',
        ):
            self.assertIn(marker, app)
        self.assertNotIn("loadInstallStatus", app)
        self.assertNotIn("setupSecurityBadge", app)
        for marker in (".settings-pane {", ".settings-pane.active", ".setup-stack {"):
            self.assertIn(marker, css)
        for marker in (
            '"คอมโพเนนต์": "Components"',
            '"ทั่วไป": "General"',
            '"ระบบ & อัปเดต": "System & Updates"',
            '"ความปลอดภัย & สำรองข้อมูล": "Security & Backup"',
            '"โซนอันตราย": "Danger Zone"',
        ):
            self.assertIn(marker, i18n)


class LlamaSwapUpdateTests(unittest.TestCase):
    def test_llama_swap_is_core_component_with_update_source(self):
        self.assertIn("llama_swap", SERVER.COMPONENT_IDS)
        self.assertEqual(
            SERVER._COMPONENT_UPDATE_SOURCES.get("llama_swap"),
            ("github", "mostlygeek/llama-swap"),
        )
        self.assertEqual(
            SERVER._COMPONENT_UPDATE_FLAGS.get("llama_swap"), "UPDATE_LLAMA_SWAP"
        )
        self.assertEqual(SERVER.COMPONENT_LABELS.get("llama_swap"), "llama-swap")
        self.assertTrue((ROOT / "scripts" / "update-llama-swap.sh").is_file())

    def test_llama_swap_detector_reads_version_and_service_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "llama-swap"
            binary.write_text("#!/bin/sh\necho 'llama-swap version v285'\n")
            binary.chmod(0o755)
            with mock.patch.dict(os.environ, {"LLAMA_SWAP_BIN": str(binary)}):
                with mock.patch.object(SERVER, "http_json", return_value=(0, None)):
                    offline = SERVER._component_llama_swap()
            self.assertTrue(offline["installed"])
            self.assertFalse(offline["running"])
            self.assertIn("v285", offline["version"])
            self.assertEqual(offline["path"], str(binary))

        with mock.patch.object(SERVER, "_llama_swap_binary_path", return_value=""), \
             mock.patch.object(
                 SERVER, "http_json", return_value=(200, {"version": "v286"})
             ):
            live = SERVER._component_llama_swap()
        self.assertTrue(live["installed"])
        self.assertTrue(live["running"])
        self.assertEqual(live["version"], "v286")

    def test_llama_swap_update_check_and_job_environment(self):
        fake_status = {
            "components": {
                "llama_swap": {
                    "installed": True,
                    "running": True,
                    "version": "v285",
                    "path": "/usr/local/bin/llama-swap",
                }
            }
        }
        with mock.patch.object(SERVER, "components_status", return_value=fake_status), \
             mock.patch.object(
                 SERVER,
                 "_component_latest_versions",
                 return_value=({"llama_swap": "v286"}, {}, 123.0, False),
             ):
            newer = SERVER.components_updates(refresh=True)["components"]["llama_swap"]
        self.assertTrue(newer["update_available"])
        self.assertEqual(newer["status"], "update_available")
        self.assertEqual(newer["current"], "285")
        self.assertEqual(newer["latest"], "286")
        with mock.patch.object(SERVER, "components_status", return_value=fake_status), \
             mock.patch.object(
                 SERVER,
                 "_component_latest_versions",
                 return_value=({"llama_swap": "v285"}, {}, 123.0, False),
             ):
            same = SERVER.components_updates(refresh=True)["components"]["llama_swap"]
        self.assertFalse(same["update_available"])
        self.assertEqual(same["status"], "up_to_date")

        env = SERVER._component_job_env("llama_swap", False, action="update")
        self.assertEqual(env["UPDATE_LLAMA_SWAP"], "1")
        self.assertEqual(env["UPDATE_OLLAMA"], "0")
        self.assertIn("LLAMA_SWAP_URL", env)
        # llama-swap ships with the installer: only update is supported.
        self.assertEqual(
            SERVER.component_install_start("llama_swap", dry_run=True, action="install")[0],
            400,
        )
        self.assertEqual(
            SERVER.component_install_start("llama_swap", dry_run=True, action="uninstall")[0],
            400,
        )

    def test_llama_swap_update_dry_run_job_uses_dedicated_script(self):
        fake_status = {
            "components": {
                "llama_swap": {
                    "installed": True,
                    "running": True,
                    "version": "v285",
                    "path": "/usr/local/bin/llama-swap",
                }
            }
        }
        with mock.patch.object(SERVER, "components_status", return_value=fake_status):
            code, payload = SERVER.component_install_start(
                "llama_swap", dry_run=True, action="update"
            )
        self.assertEqual(code, 202)
        self.assertTrue(payload.get("ok"))
        job_id = payload["job"]["id"]
        deadline = time.time() + 10
        job = payload["job"]
        while job["status"] in ("queued", "running") and time.time() < deadline:
            _code, status_payload = SERVER.component_install_status(job_id)
            job = status_payload.get("job") or job
            time.sleep(0.05)
        self.assertEqual(job["status"], "done", job.get("output"))
        self.assertEqual(job["action"], "update")
        self.assertEqual(job["component"], "llama_swap")
        output = "\n".join(job.get("output") or [])
        self.assertIn("llama-swap update", output)
        self.assertIn("dry-run", output)

    def test_llama_swap_update_ui_and_script_safety_markers(self):
        app = (ROOT / "dashboard" / "static" / "app.js").read_text()
        html = (ROOT / "dashboard" / "static" / "index.html").read_text()
        server_src = (ROOT / "dashboard" / "server.py").read_text()
        script_src = (ROOT / "scripts" / "update-llama-swap.sh").read_text()
        self.assertIn('data-component="llama_swap"', html)
        self.assertIn('id="componentUpdate-llama_swap"', html)
        self.assertIn('data-component-update="llama_swap"', html)
        self.assertIn('"llama_swap"', app)
        self.assertIn("isLlamaSwap", app)
        for marker in (
            "update-llama-swap.sh",
            "_component_llama_swap",
            "mostlygeek/llama-swap",
            "UPDATE_LLAMA_SWAP",
            "llama-swap เป็นคอมโพเนนต์หลัก",
        ):
            self.assertIn(marker, server_src)
        for marker in (
            "LLAMA_SWAP_RELEASE_API",
            "sha256sum",
            "checksum",
            ".bak",
            "rollback_llama_swap",
            "/health",
            "llama-swap.service",
            "staged repo binary updated",
        ):
            self.assertIn(marker, script_src)


class GpuDetectionTests(unittest.TestCase):
    @contextlib.contextmanager
    def _mock_gpu_tools(self, drm_root, *, check_output=None, run=None, which=None):
        def no_check(*args, **kwargs):
            raise FileNotFoundError("nvidia-smi")

        def no_run(*args, **kwargs):
            raise FileNotFoundError("gpu tool")

        def no_which(name):
            return None

        with contextlib.ExitStack() as stack:
            stack.enter_context(
                mock.patch.object(SERVER, "GPU_SYSFS_DRM_ROOT", str(drm_root))
            )
            stack.enter_context(
                mock.patch.object(
                    SERVER.subprocess,
                    "check_output",
                    side_effect=check_output or no_check,
                )
            )
            stack.enter_context(
                mock.patch.object(SERVER.subprocess, "run", side_effect=run or no_run)
            )
            stack.enter_context(
                mock.patch.object(SERVER.shutil, "which", side_effect=which or no_which)
            )
            yield

    def test_nvidia_gpu_is_detected_through_nvidia_smi(self):
        with tempfile.TemporaryDirectory() as tmp:
            drm = Path(tmp) / "drm"
            drm.mkdir()
            csv = (
                "0, NVIDIA GeForce RTX 3060, 7, 1024, 12288, 11264, "
                "45, 80, 120, 30\n"
            )
            with self._mock_gpu_tools(drm, check_output=lambda *a, **k: csv):
                gpus = SERVER.gpu_info()
        self.assertEqual(len(gpus), 1)
        g = gpus[0]
        self.assertEqual(g["vendor"], "nvidia")
        self.assertEqual(g["source"], "nvidia-smi")
        self.assertEqual(g["name"], "NVIDIA GeForce RTX 3060")
        self.assertEqual(g["util"], 7.0)
        self.assertEqual(g["mem_used"], 1024.0)
        self.assertEqual(g["mem_total"], 12288.0)
        self.assertEqual(g["mem_free"], 11264.0)
        self.assertEqual(g["mem_used_gib"], 1.0)
        self.assertEqual(g["mem_total_gib"], 12.0)
        self.assertEqual(g["temp"], 45.0)
        self.assertEqual(g["power"], 80.0)
        self.assertEqual(g["power_limit"], 120.0)
        self.assertEqual(g["fan"], 30.0)

    def test_amd_gpu_sysfs_telemetry_with_tool_failure_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            drm = Path(tmp) / "drm"
            dev = drm / "card1" / "device"
            hw = dev / "hwmon" / "hwmon0"
            hw.mkdir(parents=True)
            (dev / "vendor").write_text("0x1002\n")
            (dev / "uevent").write_text(
                "DRIVER=amdgpu\nPCI_SLOT_NAME=0000:03:00.0\nPCI_ID=1002:73FF\n"
            )
            (dev / "mem_info_vram_total").write_text(str(8 * 1024 ** 3))
            (dev / "mem_info_vram_used").write_text(str(2 * 1024 ** 3))
            (dev / "gpu_busy_percent").write_text("37\n")
            (hw / "temp1_input").write_text("52000\n")
            (hw / "power1_average").write_text("45000000\n")

            def fake_which(name):
                if name in ("rocm-smi", "lspci"):
                    return "/usr/bin/" + name
                return None

            def fake_run(cmd, **kwargs):
                if str(cmd[0]).endswith("rocm-smi"):
                    raise FileNotFoundError("rocm-smi failed")
                if str(cmd[0]).endswith("lspci"):
                    out = (
                        '0000:03:00.0 "VGA compatible controller" '
                        '"Advanced Micro Devices, Inc. [AMD/ATI]" '
                        '"Navi 23 [Radeon RX 6600]" '
                        '"Advanced Micro Devices, Inc. [AMD/ATI]" "Device 73ff"\n'
                    )
                    return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")
                raise AssertionError(f"unexpected command: {cmd}")

            with self._mock_gpu_tools(drm, run=fake_run, which=fake_which):
                gpus = SERVER.gpu_info()
        self.assertEqual(len(gpus), 1)
        g = gpus[0]
        self.assertEqual(g["vendor"], "amd")
        self.assertEqual(g["source"], "sysfs")
        self.assertEqual(g["name"], "AMD Navi 23 [Radeon RX 6600]")
        self.assertEqual(g["util"], 37.0)
        self.assertEqual(g["mem_total"], 8192.0)
        self.assertEqual(g["mem_used"], 2048.0)
        self.assertEqual(g["mem_free"], 6144.0)
        self.assertEqual(g["mem_used_gib"], 2.0)
        self.assertEqual(g["mem_total_gib"], 8.0)
        self.assertEqual(g["temp"], 52.0)
        self.assertEqual(g["power"], 45.0)

    def test_rocm_smi_json_is_used_before_sysfs(self):
        with tempfile.TemporaryDirectory() as tmp:
            drm = Path(tmp) / "drm"
            drm.mkdir()
            payload = json.dumps(
                {
                    "card0": {
                        "Card series": "Radeon RX 6600",
                        "VRAM Total Memory (B)": str(8 * 1024 ** 3),
                        "VRAM Total Used Memory (B)": str(2 * 1024 ** 3),
                        "GPU use (%)": "21",
                        "Temperature (Sensor edge) (C)": "48.0",
                        "Average Graphics Package Power (W)": "33.5",
                    }
                }
            )

            def fake_which(name):
                return "/usr/bin/rocm-smi" if name == "rocm-smi" else None

            def fake_run(cmd, **kwargs):
                if str(cmd[0]).endswith("rocm-smi"):
                    return subprocess.CompletedProcess(
                        cmd, 0, stdout=payload, stderr=""
                    )
                raise AssertionError(f"unexpected command: {cmd}")

            with self._mock_gpu_tools(drm, run=fake_run, which=fake_which):
                gpus = SERVER.gpu_info()
        self.assertEqual(len(gpus), 1)
        g = gpus[0]
        self.assertEqual(g["vendor"], "amd")
        self.assertEqual(g["source"], "rocm-smi")
        self.assertEqual(g["name"], "Radeon RX 6600")
        self.assertEqual(g["util"], 21.0)
        self.assertEqual(g["mem_total"], 8192.0)
        self.assertEqual(g["mem_used"], 2048.0)
        self.assertEqual(g["temp"], 48.0)
        self.assertEqual(g["power"], 33.5)

    def test_intel_gpu_sysfs_basic_status_without_vram(self):
        with tempfile.TemporaryDirectory() as tmp:
            drm = Path(tmp) / "drm"
            dev = drm / "card0" / "device"
            dev.mkdir(parents=True)
            (dev / "vendor").write_text("0x8086\n")
            (dev / "uevent").write_text(
                "DRIVER=i915\nPCI_SLOT_NAME=0000:00:02.0\nPCI_ID=8086:9A49\n"
            )
            (dev / "gpu_busy_percent").write_text("12\n")

            def fake_which(name):
                return "/usr/bin/lspci" if name == "lspci" else None

            def fake_run(cmd, **kwargs):
                if str(cmd[0]).endswith("lspci"):
                    out = (
                        '0000:00:02.0 "VGA compatible controller" '
                        '"Intel Corporation" '
                        '"Alder Lake-P GT2 [Iris Xe Graphics]" ...\n'
                    )
                    return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")
                raise AssertionError(f"unexpected command: {cmd}")

            with self._mock_gpu_tools(drm, run=fake_run, which=fake_which):
                gpus = SERVER.gpu_info()
        self.assertEqual(len(gpus), 1)
        g = gpus[0]
        self.assertEqual(g["vendor"], "intel")
        self.assertEqual(g["source"], "sysfs")
        self.assertEqual(g["name"], "Intel Alder Lake-P GT2 [Iris Xe Graphics]")
        self.assertEqual(g["util"], 12.0)
        self.assertIsNone(g["mem_total"])
        self.assertIsNone(g["mem_total_gib"])
        self.assertIsNone(g["temp"])

    def test_no_real_gpu_in_virtual_machine_returns_empty_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            drm = Path(tmp) / "drm"
            for idx, vendor in ((0, "0x80ee"), (1, "0x1234"), (2, "0x15ad")):
                dev = drm / f"card{idx}" / "device"
                dev.mkdir(parents=True)
                (dev / "vendor").write_text(vendor + "\n")
            missing_vendor_dev = drm / "card3" / "device"
            missing_vendor_dev.mkdir(parents=True)
            with self._mock_gpu_tools(drm):
                gpus = SERVER.gpu_info()
        self.assertEqual(gpus, [])

    def test_setup_summary_includes_gpu_vendor_and_empty_state(self):
        gpu = {
            "index": 0,
            "vendor": "amd",
            "name": "AMD Radeon RX 6600",
            "mem_used_gib": 1.0,
            "mem_total_gib": 8.0,
            "mem_used": 1024.0,
            "mem_total": 8192.0,
            "util": 10.0,
        }
        strata = {
            "installed": True,
            "running": True,
            "version": "1.0",
            "port": 8080,
            "url": "http://127.0.0.1:8080",
        }
        with mock.patch.object(SERVER, "llama_swap_info", return_value={}), \
                mock.patch.object(SERVER, "_component_strata", return_value=strata), \
                mock.patch.object(SERVER, "gpu_info", return_value=[gpu]):
            data = SERVER.setup_system_summary()
        self.assertTrue(data["ok"])
        self.assertEqual(data["gpu"][0]["vendor"], "amd")
        self.assertEqual(data["gpu"][0]["name"], "AMD Radeon RX 6600")
        self.assertEqual(data["gpu"][0]["mem_total_gib"], 8.0)

        with mock.patch.object(SERVER, "llama_swap_info", return_value={}), \
                mock.patch.object(SERVER, "_component_strata", return_value=strata), \
                mock.patch.object(SERVER, "gpu_info", return_value=[]):
            data = SERVER.setup_system_summary()
        self.assertEqual(data["gpu"], [])

    def test_gpu_ui_and_i18n_support_vendor_statuses(self):
        app = (ROOT / "dashboard" / "static" / "app.js").read_text()
        setup = (ROOT / "dashboard" / "static" / "setup.html").read_text()
        i18n = (ROOT / "dashboard" / "static" / "i18n.js").read_text()
        server_src = (ROOT / "dashboard" / "server.py").read_text()
        for marker in (
            "GPU_VENDOR_LABELS",
            "gpuVendorLabel",
            "gpuShortName",
            "g.vendor",
            "ไม่พบ GPU",
            "ไม่พบ GPU · ใช้ CPU backend ได้",
        ):
            self.assertIn(marker, app)
        for marker in (
            "gpuVendorLabel",
            "NVIDIA",
            "AMD",
            "Intel",
            "ไม่พบ GPU ที่รองรับ",
            "ใช้งาน CPU backend ได้ตามปกติ",
        ):
            self.assertIn(marker, setup)
        self.assertNotIn("No NVIDIA GPU detected", setup)
        self.assertNotIn("ไม่พบ GPU NVIDIA", setup)
        self.assertIn('"ไม่พบ GPU": "No GPU"', i18n)
        self.assertIn(
            '"ไม่พบ GPU · ใช้ CPU backend ได้": "No GPU · CPU backend available"',
            i18n,
        )
        self.assertIn('"vendor": g.get("vendor")', server_src)
        for marker in (
            "rocm-smi",
            "amd-smi",
            "GPU_SYSFS_DRM_ROOT",
            "0x1002",
            "0x8086",
            "0x10de",
            "gpu_busy_percent",
            "mem_info_vram_total",
            "hwmon",
        ):
            self.assertIn(marker, server_src)


class FrontendCompanionUiTests(unittest.TestCase):
    def test_card_badges_details_orphan_pairing_and_part_delete_markers(self):
        app = (ROOT / "dashboard" / "static" / "app.js").read_text()
        html = (ROOT / "dashboard" / "static" / "index.html").read_text()
        css = (ROOT / "dashboard" / "static" / "style.css").read_text()
        server_src = (ROOT / "dashboard" / "server.py").read_text()
        scan_src = (ROOT / "llama-swap-scan.py").read_text()
        for marker in (
            "Draft (ON)",
            "Draft (OFF)",
            "Vision (ON)",
            "Vision (OFF)",
            "model-badges",
            "aux-badge",
            "parts-badge",
            "model-details",
            "shard-parts",
            "deleteModelPart",
            "renderModelAuxControls",
            "orphan-pair-select",
            "saveModelAux",
            "/api/model-settings",
            "auxChoicesFor",
            "aux-flag-note",
            "-ngld 99",
            "expandedCompanions",
            "modelsListSignature",
            "isCompanionUiBusy",
            "forceRender: true",
            "details.open = expandedCompanions.has(modelKey)",
            'addEventListener("toggle"',
            "stopPropagation",
        ):
            self.assertIn(marker, app)
        for marker in (
            ".model-badges",
            ".model-details",
            ".shard-part-row",
            ".aux-badge.on",
            ".orphan-pair-select",
        ):
            self.assertIn(marker, css)
        self.assertIn("ไฟล์เสริมที่ยังไม่จับคู่", html)
        self.assertIn("def delete_auxiliary_file", server_src)
        self.assertIn('"/api/models/delete-part"', server_src)
        self.assertIn("AUX_VRAM_OVERHEAD_GIB = 0.6", server_src)
        self.assertIn("plan_memory_offload", server_src)
        self.assertIn("DRAFT_PREFIXES", scan_src)
        self.assertIn("-ngld 99", scan_src)
        self.assertIn("--mmproj", scan_src)

    def test_companion_dflash_ui_and_english_i18n_markers(self):
        app = (ROOT / "dashboard" / "static" / "app.js").read_text()
        html = (ROOT / "dashboard" / "static" / "index.html").read_text()
        i18n = (ROOT / "dashboard" / "static" / "i18n.js").read_text()
        server_src = (ROOT / "dashboard" / "server.py").read_text()
        scan_src = (ROOT / "llama-swap-scan.py").read_text()
        self.assertIn(
            "Companion files are hidden from the main model list — Draft (dspark-/draft-/eagle-/dflash-), MTP (mtp-/*-MTP-*) and Vision (mmproj)",
            i18n,
        )
        self.assertIn('"MTP: ไม่รองรับ": "MTP: unsupported"', i18n)
        self.assertIn('"PLE: ไม่รองรับ": "PLE: unsupported"', i18n)
        self.assertIn('"MTP ในตัวโมเดล": "built-in MTP"', i18n)
        self.assertIn('"อัตโนมัติ (MTP ในตัวโมเดล)": "Auto (built-in MTP)"', i18n)
        self.assertIn(
            '"ยังไม่จับคู่กับโมเดลใด (missing / orphan)": "Unpaired (missing / orphan)"',
            i18n,
        )
        self.assertIn(
            '[/^(.+?) · ยังไม่จับคู่$/,', i18n
        )
        for marker in (
            "function renderJoinedText(el, parts)",
            "renderJoinedText(sub, [",
            "supBox.appendChild(bit)",
            'warnBits.forEach((bit, idx)',
            'createElement("span")',
            "__builtin__",
            "mtp_builtin",
            "--spec-type draft-mtp",
        ):
            self.assertIn(marker, app)
        for marker in (
            "--spec-type",
            "draft-mtp",
            "mtp_builtin",
            "nextn_predict_layers",
            "_runtime_spec_types_help",
        ):
            self.assertIn(marker, scan_src)
        self.assertIn(
            'DEFAULT_DRAFT_PREFIXES = ("dspark-", "draft-", "eagle-", "dflash-")',
            scan_src,
        )
        self.assertIn(
            'DEFAULT_DRAFT_KEYWORDS = ("dspark", "draft", "eagle", "dflash")',
            scan_src,
        )
        self.assertIn(
            'DRAFT_PREFIXES = ("dspark-", "draft-", "eagle-", "dflash-")',
            server_src,
        )
        self.assertIn('for kind in ("draft", "mtp", "vision")', server_src)
        self.assertIn(
            'DRAFT_TOKEN_RE = re.compile(r"(?:^|[-_.])(?:dspark|draft|eagle|dflash)(?=[-_.]|$)", re.I)',
            server_src,
        )

    def test_estimate_bars_show_usable_memory_breakdown_markers(self):
        app = (ROOT / "dashboard" / "static" / "app.js").read_text()
        html = (ROOT / "dashboard" / "static" / "index.html").read_text()
        css = (ROOT / "dashboard" / "static" / "style.css").read_text()
        server_src = (ROOT / "dashboard" / "server.py").read_text()
        scan_src = (ROOT / "llama-swap-scan.py").read_text()
        for marker in (
            "vramEstimateSpec",
            "ramEstimateSpec",
            "vram_usable_gib",
            "ram_usable_gib",
            "gpu_free_gib",
            "system_ram_available_gib",
            "vram_reserve_gib",
            "aux_overhead_items",
            "kv_source",
            "kv_layers",
            "kv_heads",
            "kv_head_dim",
            "kv_bytes_per_token",
            "vram_headroom_gib",
            "ram_headroom_gib",
        ):
            self.assertIn(marker, app)
        for elem_id in (
            "vramEstimateSpec",
            "ramEstimateSpec",
            "msVramEstimateSpec",
            "msRamEstimateSpec",
        ):
            self.assertIn(f'id="{elem_id}"', html)
        for marker in (".estimate-spec", ".estimate-breakdown"):
            self.assertIn(marker, css)
        for marker in (
            "read_gguf_estimate_metadata",
            "KV_CACHE_BYTES_PER_ELEM",
            "_hardware_mem_snapshot",
            "_aux_overhead_detail",
            "kv_bytes_per_token",
        ):
            self.assertIn(marker, server_src)
        for marker in (
            "estimate_kv_cache_gib",
            ".attention.head_count_kv",
            ".attention.key_length",
            "head_count_kv",
        ):
            self.assertIn(marker, scan_src)


class ModelsDirDefaultTests(unittest.TestCase):
    def test_default_models_dir_is_arch_local_ai_everywhere(self):
        new_path = "~/.local/share/arch-local-ai/models"
        retired_name = "lm" + "studio"
        server_src = (ROOT / "dashboard" / "server.py").read_text()
        backend_src = (ROOT / "dashboard" / "backend_core.py").read_text()
        env_example = (ROOT / "dashboard" / ".env.example").read_text()
        readme = (ROOT / "README.md").read_text()
        app = (ROOT / "dashboard" / "static" / "app.js").read_text()
        i18n = (ROOT / "dashboard" / "static" / "i18n.js").read_text()
        scan_src = (ROOT / "llama-swap-scan.py").read_text()
        sync_src = (ROOT / "llama-swap-sync.sh").read_text()
        root_install = (ROOT / "install-llama-swap-root.sh").read_text()
        install_sh = (ROOT / "install.sh").read_text()
        lib = (ROOT / "scripts" / "lib.sh").read_text()
        preflight = (ROOT / "scripts" / "01_preflight.sh").read_text()
        backends = (ROOT / "scripts" / "03_ai_backends.sh").read_text()
        dashboard_setup = (ROOT / "scripts" / "05_dashboard_setup.sh").read_text()
        uninstall = (ROOT / "scripts" / "uninstall_ai_stack.sh").read_text()

        self.assertEqual(SERVER.MODELS_DIR, SERVER.MODELS_ROOT)
        self.assertIn('env("MODELS_DIR")', server_src)
        self.assertIn('Path.home() / ".local" / "share" / "arch-local-ai" / "models"', server_src)
        self.assertIn("MODELS_DIR=", env_example)
        self.assertNotIn("MODELS_ROOT=", env_example)
        self.assertIn(
            'os.path.join(home, ".local", "share", "arch-local-ai", "models")',
            scan_src,
        )
        for text in (backend_src, readme, app, i18n):
            self.assertIn(new_path, text)
        for text in (sync_src, root_install, lib, uninstall):
            self.assertIn("$TARGET_HOME/.local/share/arch-local-ai/models", text)
        for text in (sync_src, root_install, lib):
            self.assertIn("MODELS_DIR", text)
        self.assertIn("MODELS_DIR", install_sh)
        self.assertIn("env_set MODELS_DIR", dashboard_setup)
        self.assertIn("resolve_models_dir", preflight)
        self.assertIn("resolve_models_dir", backends)
        self.assertIn("resolve_models_dir", lib)
        for text in (
            server_src,
            backend_src,
            env_example,
            readme,
            app,
            i18n,
            sync_src,
            root_install,
            install_sh,
            lib,
            preflight,
            backends,
            dashboard_setup,
            uninstall,
        ):
            self.assertNotIn(retired_name, text.lower())

    def test_dashboard_identifiers_use_project_prefix_and_backend_route(self):
        retired_name = "lm" + "studio"
        server_src = (ROOT / "dashboard" / "server.py").read_text()
        app = (ROOT / "dashboard" / "static" / "app.js").read_text()
        i18n = (ROOT / "dashboard" / "static" / "i18n.js").read_text()
        index = (ROOT / "dashboard" / "static" / "index.html").read_text()
        login = (ROOT / "dashboard" / "static" / "login.html").read_text()
        setup = (ROOT / "dashboard" / "static" / "setup.html").read_text()
        readme = (ROOT / "README.md").read_text()
        uninstall = (ROOT / "scripts" / "uninstall_ai_stack.sh").read_text()

        for text in (app, i18n, index, login, setup):
            self.assertIn("arch-local-ai.", text)
            self.assertNotIn(retired_name, text.lower())
        for suffix in ("theme", "lang", "service", "hf.kind", "hf.hidden", "model", "tab"):
            self.assertIn(f"arch-local-ai.{suffix}", app + index + login + setup + i18n)
        for text in (readme, uninstall):
            self.assertNotIn(retired_name, text.lower())
        self.assertIn('"/api/settings/backend"', server_src)
        self.assertIn('def handle_settings_backend(self, body)', server_src)
        self.assertIn('api("/api/settings/backend")', app)
        self.assertIn('api("/api/settings/backend", {', app)
        self.assertNotIn("/api/settings/" + retired_name, server_src + app)
        self.assertIn('env("LLAMA_SWAP_URL", "http://127.0.0.1:1234")', server_src)
        combined = (server_src + app + uninstall).lower()
        for legacy_key in (
            retired_name + "-headless",
            retired_name + "-dashboard",
            retired_name + "_url",
            retired_name + "_config",
        ):
            self.assertNotIn(legacy_key, combined)

    def test_backend_settings_handler_rejects_manual_edit_and_allows_resync(self):
        handler = object.__new__(SERVER.Handler)
        handler.responses = []
        handler.send_json = lambda code, obj, extra_headers=None: handler.responses.append(
            (code, obj, extra_headers or {})
        )
        info = {
            "backend": "llama-swap",
            "config_path": "/etc/llama-swap/config.yaml",
            "registry_path": "/etc/llama-swap/models.json",
        }
        with mock.patch.object(SERVER, "llama_swap_info", return_value=info):
            handler.handle_settings_backend({})
        code, payload, _ = handler.responses[-1]
        self.assertEqual(code, 400)
        self.assertFalse(payload["ok"])
        self.assertTrue(payload["read_only"])
        self.assertEqual(payload["backend"], "llama-swap")
        self.assertIn("resync", payload["actions"])

        with mock.patch.object(
            SERVER, "resync_llama_swap", return_value={"ok": True, "method": "scan"}
        ) as resync, mock.patch.object(SERVER, "llama_swap_info", return_value=info):
            handler.handle_settings_backend({"action": "resync"})
        code, payload, _ = handler.responses[-1]
        self.assertEqual(code, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["info"], info)
        resync.assert_called_once_with(reason="dashboard-settings")



class ApiKeyEncryptionExportTests(unittest.TestCase):
    def setUp(self):
        import stat  # noqa: F401  (used in assertions below)
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.keys_file = self.root / "api-keys.json"
        self.secret_file = self.root / "api-key-secret"
        self.state = {"api_enabled": True, "require_key": True, "keys": []}
        self._patches = [
            mock.patch.object(SERVER, "STATE_DIR", str(self.root)),
            mock.patch.object(SERVER, "KEYS_FILE", str(self.keys_file)),
            mock.patch.object(SERVER, "API_KEY_SECRET_FILE", str(self.secret_file)),
            mock.patch.object(SERVER, "_gateway_state", self.state),
            mock.patch.object(SERVER, "ENV", {}),
            mock.patch.dict(os.environ, {"DASHBOARD_API_KEY_SECRET": ""}),
            mock.patch.object(SERVER, "API_KEYS_EXPORT_KDF_ITERATIONS", 1000),
        ]
        for patch in self._patches:
            patch.start()

    def tearDown(self):
        for patch in reversed(self._patches):
            patch.stop()
        self._tmp.cleanup()

    def _post(self, path, body):
        handler = object.__new__(SERVER.Handler)
        handler.path = path
        handler.client_address = ("127.0.0.1", 50000)
        handler._body = body
        handler.responses = []
        handler.read_body = lambda: handler._body
        handler.is_authed = lambda: True
        handler.send_json = (
            lambda code, obj, extra_headers=None: handler.responses.append(
                (code, obj, extra_headers or {})
            )
        )
        handler.send_text = handler.send_json
        with mock.patch.object(SERVER, "setup_required", lambda: False):
            handler.do_POST()
        return handler.responses[-1]

    def test_create_key_encrypts_at_rest_reveal_and_copyable(self):
        import stat

        token, info = SERVER.create_api_key("laptop", "chat")
        self.assertTrue(token.startswith("lmsd_"))
        self.assertNotIn("token", info)
        self.assertTrue(info["copyable"])
        self.assertFalse(info["legacy"])

        raw_text = self.keys_file.read_text(encoding="utf-8")
        self.assertNotIn(token, raw_text)
        stored = json.loads(raw_text)
        self.assertIn("token_enc", stored["keys"][0])
        self.assertNotIn("token", stored["keys"][0])

        self.assertTrue(self.secret_file.exists())
        self.assertEqual(stat.S_IMODE(os.stat(self.secret_file).st_mode), 0o600)

        # Reload from disk (new process equivalent) and reveal the full token.
        SERVER._gateway_state["keys"] = []
        SERVER.load_gateway_state()
        kid = SERVER._gateway_state["keys"][0]["id"]
        public = SERVER.public_key(SERVER._gateway_state["keys"][0])
        self.assertNotIn("token", public)
        self.assertTrue(public["copyable"])
        revealed, pub = SERVER.reveal_api_key(kid)
        self.assertEqual(revealed, token)
        self.assertEqual(pub["id"], kid)

        # Reveal endpoint returns the full token only for a valid id.
        code, payload, _ = self._post("/api/keys/reveal", {"id": kid})
        self.assertEqual(code, 200)
        self.assertEqual(payload["token"], token)
        code, payload, _ = self._post("/api/keys/reveal", {"id": "missing"})
        self.assertEqual(code, 404)
        self.assertFalse(payload["ok"])

    def test_legacy_key_without_ciphertext_is_not_crash_and_asks_rotate(self):
        legacy_id = "key_legacy00000001"
        data = {
            "api_enabled": True,
            "require_key": True,
            "keys": [
                {
                    "id": legacy_id,
                    "name": "old-key",
                    "prefix": "lmsd_old…",
                    "hash": hashlib.sha256(b"lmsd_old_token").hexdigest(),
                    "scope": "chat",
                    "created_at": time.time(),
                    "last_used": None,
                    "requests": 0,
                },
                {
                    "id": "key_broken0000001",
                    "name": "broken-enc",
                    "prefix": "lmsd_brk…",
                    "hash": hashlib.sha256(b"lmsd_broken").hexdigest(),
                    "scope": "chat",
                    "created_at": time.time(),
                    "last_used": None,
                    "requests": 0,
                    "token_enc": "v1:not-valid-base64!!!",
                },
            ],
        }
        self.keys_file.write_text(json.dumps(data), encoding="utf-8")
        SERVER.load_gateway_state()
        keys = {k["id"]: k for k in SERVER._gateway_state["keys"]}
        info = SERVER.public_key(keys[legacy_id])
        self.assertFalse(info["copyable"])
        self.assertTrue(info["legacy"])
        with self.assertRaises(LookupError) as ctx:
            SERVER.reveal_api_key(legacy_id)
        self.assertIn("Rotate", str(ctx.exception))
        # Corrupted ciphertext is treated like a legacy key instead of crashing.
        broken = SERVER.public_key(keys["key_broken0000001"])
        self.assertFalse(broken["copyable"])
        code, payload, _ = self._post("/api/keys/reveal", {"id": legacy_id})
        self.assertEqual(code, 404)
        self.assertIn("Rotate", payload["error"])

        # Saving unrelated state must not drop an undecryptable ciphertext:
        # restoring the correct master key can still recover that key later.
        SERVER.save_gateway_state()
        saved = {k["id"]: k for k in json.loads(self.keys_file.read_text())["keys"]}
        self.assertEqual(
            saved["key_broken0000001"].get("token_enc"), "v1:not-valid-base64!!!"
        )
        self.assertNotIn("token", saved["key_broken0000001"])

    def test_export_requires_admin_password_and_non_empty_file_password(self):
        token, info = SERVER.create_api_key("export-me", "full")
        admin_pw = "AdminPass123!"
        admin_hash = SERVER.hash_password(admin_pw, salt=b"0123456789abcdef")
        with mock.patch.object(SERVER, "ADMIN_PW_HASH", admin_hash):
            # Step 1 of the export modal verifies the admin password server-side.
            code, payload, _ = self._post(
                "/api/keys/export/verify", {"password": "wrong-admin"}
            )
            self.assertEqual(code, 403)
            self.assertEqual(payload.get("code"), "bad_admin_password")
            code, payload, _ = self._post(
                "/api/keys/export/verify", {"password": admin_pw}
            )
            self.assertEqual(code, 200)
            self.assertTrue(payload.get("ok"))

            code, payload, _ = self._post(
                "/api/keys/export",
                {"password": "wrong-admin", "file_password": "file-secret"},
            )
            self.assertEqual(code, 403)
            self.assertEqual(payload.get("code"), "bad_admin_password")

            code, payload, _ = self._post(
                "/api/keys/export",
                {"password": admin_pw, "file_password": "   "},
            )
            self.assertEqual(code, 400)
            self.assertEqual(payload.get("code"), "file_password_required")

            code, payload, _ = self._post(
                "/api/keys/export",
                {"password": admin_pw, "file_password": "file-secret"},
            )
            self.assertEqual(code, 200)
            for field in ("version", "kdf", "salt", "nonce", "ciphertext"):
                self.assertIn(field, payload)
            self.assertEqual(payload["kdf"], "pbkdf2-sha256")
            self.assertEqual(payload["version"], 1)
            self.assertNotIn(token, json.dumps(payload))
            self.assertNotIn(token, payload["ciphertext"])

        with self.assertRaises(SERVER.ApiKeysFileError):
            SERVER.export_api_keys("", iterations=1000)
        with self.assertRaises(SERVER.ApiKeysFileError):
            SERVER.export_api_keys("file-secret", iterations=1)
        with self.assertRaises(SERVER.ApiKeysFileError):
            SERVER.export_api_keys("file-secret", iterations=999_999_999)

    def test_import_wrong_password_does_not_touch_existing_then_valid_import_copyable(self):
        original_token, original_info = SERVER.create_api_key("laptop", "chat")
        envelope = SERVER.export_api_keys("file-secret", iterations=1000)

        # Simulate a fresh machine with its own local master key and an existing key.
        self.secret_file = self.root / "api-key-secret-machine-b"
        SERVER.API_KEY_SECRET_FILE = str(self.secret_file)
        self.state["keys"] = []
        SERVER.create_api_key("existing", "chat")
        before_state = json.loads(self.keys_file.read_text(encoding="utf-8"))
        existing_token, _ = SERVER.reveal_api_key(
            next(k["id"] for k in SERVER._gateway_state["keys"] if k["name"] == "existing")
        )

        code, payload, _ = self._post(
            "/api/keys/import",
            {"envelope": envelope, "file_password": "wrong-file-password"},
        )
        self.assertEqual(code, 400)
        self.assertEqual(payload.get("code"), "invalid_file_password")
        after_bad = json.loads(self.keys_file.read_text(encoding="utf-8"))
        self.assertEqual(before_state, after_bad)
        self.assertEqual(len(SERVER._gateway_state["keys"]), 1)
        self.assertEqual(SERVER._gateway_state["keys"][0]["name"], "existing")
        self.assertEqual(
            SERVER.reveal_api_key(SERVER._gateway_state["keys"][0]["id"])[0],
            existing_token,
        )

        code, payload, _ = self._post(
            "/api/keys/import",
            {"envelope": envelope, "file_password": "file-secret"},
        )
        self.assertEqual(code, 200, payload)
        self.assertEqual(payload["imported"], 1)
        self.assertEqual(payload["skipped"], 0)
        self.assertEqual(len(SERVER._gateway_state["keys"]), 2)
        imported = next(
            k for k in SERVER._gateway_state["keys"] if k["name"] == "laptop"
        )
        self.assertTrue(SERVER.public_key(imported)["copyable"])
        self.assertEqual(SERVER.reveal_api_key(imported["id"])[0], original_token)
        code, payload, _ = self._post("/api/keys/reveal", {"id": imported["id"]})
        self.assertEqual(code, 200, payload)
        self.assertEqual(payload.get("token"), original_token)

        # The imported key is re-encrypted with the new machine's key, not plaintext.
        raw_text = self.keys_file.read_text(encoding="utf-8")
        self.assertNotIn(original_token, raw_text)
        stored = json.loads(raw_text)
        imported_disk = next(k for k in stored["keys"] if k["id"] == imported["id"])
        self.assertIn("token_enc", imported_disk)
        self.assertNotIn("token", imported_disk)

        # Importing the same file again skips duplicates with a warning.
        code, payload, _ = self._post(
            "/api/keys/import",
            {"envelope": envelope, "file_password": "file-secret"},
        )
        self.assertEqual(code, 200, payload)
        self.assertEqual(payload["imported"], 0)
        self.assertGreaterEqual(payload["skipped"], 1)
        self.assertTrue(payload["warnings"])
        self.assertEqual(len(SERVER._gateway_state["keys"]), 2)

        # Corrupted/invalid envelope is rejected clearly.
        code, payload, _ = self._post(
            "/api/keys/import",
            {"envelope": {"version": 1, "kdf": "pbkdf2-sha256"}, "file_password": "x"},
        )
        self.assertEqual(code, 400)
        self.assertEqual(payload.get("code"), "invalid_file")
        self.assertEqual(len(SERVER._gateway_state["keys"]), 2)

    def test_import_legacy_hash_only_key_warns_and_stays_non_copyable(self):
        SERVER.create_api_key("legacy-export", "chat")
        SERVER._gateway_state["keys"][0]["token"] = None
        envelope = SERVER.export_api_keys("file-secret", iterations=1000)
        self.secret_file = self.root / "api-key-secret-legacy-target"
        SERVER.API_KEY_SECRET_FILE = str(self.secret_file)
        SERVER._gateway_state["keys"] = []

        code, payload, _ = self._post(
            "/api/keys/import",
            {"envelope": envelope, "file_password": "file-secret"},
        )
        self.assertEqual(code, 200, payload)
        self.assertEqual(payload["imported"], 1)
        self.assertEqual(payload["skipped"], 0)
        self.assertEqual(payload["copyable"], 0)
        self.assertTrue(any("ไม่มี token" in w for w in payload["warnings"]))
        imported = SERVER._gateway_state["keys"][0]
        self.assertFalse(SERVER.public_key(imported)["copyable"])
        self.assertTrue(SERVER.public_key(imported)["legacy"])
        code, rv, _ = self._post("/api/keys/reveal", {"id": imported["id"]})
        self.assertEqual(code, 404)
        self.assertFalse(rv.get("ok"))


class LoggingAndLogFilterTests(unittest.TestCase):
    def test_api_logging_skips_successful_get_polling_and_logs_errors(self):
        calls = []

        def fake_log(category, message, level="INFO"):
            calls.append((category, message, level))

        with mock.patch.object(SERVER, "log_event", fake_log):
            for path in (
                "/api/usage",
                "/api/images/models",
                "/api/service/llama-swap/status",
                "/api/health/status",
                "/api/power/summary",
            ):
                SERVER.api_log_request("GET", path, 200)
            self.assertEqual(calls, [])

            SERVER.api_log_request("GET", "/api/usage", 404)
            SERVER.api_log_request("GET", "/api/service/foo/status", 503)
            SERVER.api_log_request("GET", "/api/health/status", 500)
            SERVER.api_log_request("POST", "/api/keys", 200)
            SERVER.api_log_request("POST", "/api/keys", 400)

        self.assertEqual(len(calls), 5)
        self.assertEqual(calls[0], ("api", "GET /api/usage -> 404", "WARNING"))
        self.assertEqual(calls[1], ("api", "GET /api/service/foo/status -> 503", "ERROR"))
        self.assertEqual(calls[2], ("api", "GET /api/health/status -> 500", "ERROR"))
        self.assertEqual(calls[3], ("api", "POST /api/keys", "INFO"))
        self.assertEqual(calls[4], ("api", "POST /api/keys -> 400", "WARNING"))

        # Handler context finalizes with the response status.
        calls.clear()
        handler = object.__new__(SERVER.Handler)
        with mock.patch.object(SERVER, "log_event", fake_log):
            handler._begin_api_log("GET", "/api/usage")
            handler._finish_api_log(200)
            self.assertEqual(calls, [])
            handler._begin_api_log("GET", "/api/usage")
            handler._finish_api_log(500)
            handler._begin_api_log("GET", "/api/health/status")
            handler._finish_api_log(503)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][2], "ERROR")
        self.assertIn("-> 500", calls[0][1])
        self.assertEqual(calls[1][2], "ERROR")
        self.assertIn("-> 503", calls[1][1])

    def test_hide_polling_filters_old_log_lines_and_query_param(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SERVER.core.LogStore(tmp, 1024 * 1024, 14.0, 3)
            store.log("api", "GET /api/usage", "INFO")
            store.log("api", "GET /api/images/models", "INFO")
            store.log("api", "GET /api/service/llama-swap/status", "INFO")
            store.log("api", "GET /api/usage -> 500", "ERROR")
            store.log("api", "POST /api/keys", "INFO")
            store.log("system", "dashboard started", "INFO")

            all_lines = "\n".join(store.tail("all", 200)["lines"])
            self.assertIn("GET /api/usage", all_lines)
            self.assertIn("GET /api/images/models", all_lines)

            hidden = store.tail("all", 200, hide_polling=True)
            hidden_text = "\n".join(hidden["lines"])
            self.assertTrue(hidden["hide_polling"])
            self.assertNotIn("GET /api/images/models", hidden_text)
            self.assertNotIn("GET /api/service/llama-swap/status", hidden_text)
            self.assertNotIn("GET /api/usage\n", hidden_text)
            self.assertIn("GET /api/usage -> 500", hidden_text)
            self.assertIn("POST /api/keys", hidden_text)
            self.assertIn("dashboard started", hidden_text)

            # Category + search still compose with hide_polling.
            api_hidden = store.tail("api", 200, q="usage", hide_polling=True)
            api_text = "\n".join(api_hidden["lines"])
            self.assertIn("-> 500", api_text)
            self.assertNotIn("GET /api/images/models", api_text)

            self.assertTrue(
                SERVER.core.is_polling_log_line(
                    "2026-01-01T00:00:00+00:00 [INFO] GET /api/usage"
                )
            )
            self.assertTrue(
                SERVER.core.is_polling_log_line(
                    "2026-01-01T00:00:00+00:00 [INFO] GET /healthz"
                )
            )
            self.assertTrue(
                SERVER.core.is_polling_log_line(
                    "2026-01-01T00:00:00+00:00 [INFO] GET /ready?full=1"
                )
            )
            self.assertFalse(
                SERVER.core.is_polling_log_line(
                    "2026-01-01T00:00:00+00:00 [INFO] GET /api/usage -> 500"
                )
            )
            self.assertFalse(
                SERVER.core.is_polling_log_line(
                    "2026-01-01T00:00:00+00:00 [INFO] POST /api/keys"
                )
            )

            with mock.patch.object(SERVER, "LOG_STORE", store):
                query = SERVER.log_store_query(
                    {"category": ["all"], "lines": ["200"], "hide_polling": ["1"]}
                )
                self.assertTrue(query["hide_polling"])
                self.assertNotIn("GET /api/images/models", "\n".join(query["lines"]))
                default_query = SERVER.log_store_query(
                    {"category": ["all"], "lines": ["200"]}
                )
                self.assertFalse(default_query["hide_polling"])


class PowerCostConfigTests(unittest.TestCase):
    def test_power_config_defaults_validation_and_persistence(self):
        from backend_core import PowerStore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = PowerStore(str(root / "power.db"))
            cfg_path = root / "power-config.json"
            with mock.patch.object(SERVER, "POWER_STORE", store), \
                 mock.patch.object(SERVER, "POWER_CONFIG_FILE", str(cfg_path)):
                defaults = SERVER.power_config()
                self.assertEqual(defaults["rate_per_kwh"], 4.5)
                self.assertEqual(defaults["currency"], "THB")
                self.assertEqual(defaults["base_w"], 35.0)
                self.assertEqual(defaults["psu_efficiency"], 100.0)

                saved = SERVER.save_power_config(
                    {
                        "rate_per_kwh": 6.25,
                        "currency": "USD",
                        "base_w": 42.5,
                        "psu_efficiency": 88,
                    }
                )
                self.assertEqual(saved["rate_per_kwh"], 6.25)
                self.assertEqual(saved["currency"], "USD")
                self.assertEqual(saved["base_w"], 42.5)
                self.assertEqual(saved["psu_efficiency"], 88.0)
                self.assertTrue(cfg_path.exists())
                self.assertEqual(json.loads(cfg_path.read_text()), saved)

                # Reset in-memory values then reload from disk.
                store.configure(
                    base_w=35.0,
                    rate_per_kwh=4.5,
                    currency="THB",
                    psu_efficiency=100.0,
                )
                loaded = SERVER.load_power_config()
                self.assertEqual(loaded["rate_per_kwh"], 6.25)
                self.assertEqual(loaded["currency"], "USD")
                self.assertEqual(loaded["psu_efficiency"], 88.0)

                with self.assertRaises(ValueError):
                    SERVER.save_power_config({"currency": "EUR"})
                with self.assertRaises(ValueError):
                    SERVER.save_power_config({"psu_efficiency": 0})
                with self.assertRaises(ValueError):
                    SERVER.save_power_config({"rate_per_kwh": "abc"})

    def test_summary_cost_psu_idle_inference_and_legacy_samples(self):
        import sqlite3
        from backend_core import PowerStore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = PowerStore(str(root / "power.db"), sample_interval=60.0, base_w=35.0)
            now = time.time()
            # idle=100W, inference=200W, unknown util (old sample)=150W
            store.insert(now - 120, 60.0, 5.0, 35.0, gpu_util=0.0)
            store.insert(now - 60, 110.0, 5.0, 35.0, gpu_util=None)
            store.insert(now - 10, 160.0, 5.0, 35.0, gpu_util=80.0)
            store.configure(
                base_w=35.0,
                rate_per_kwh=5.5,
                currency="USD",
                psu_efficiency=80.0,
            )
            res = store.summary("hour")
            stats = res["stats"]
            self.assertEqual(stats["samples"], 3)
            self.assertEqual(stats["inference_samples"], 1)
            self.assertEqual(stats["idle_samples"], 2)  # unknown util counts as idle
            self.assertEqual(stats["unknown_util_samples"], 1)
            # wall kWh = sum(total_w) * 60s / 3.6e6 / 0.8
            expect_energy = 450 * 60 / 3_600_000 / 0.8
            expect_inf = 200 * 60 / 3_600_000 / 0.8
            expect_idle = expect_energy - expect_inf
            self.assertAlmostEqual(stats["energy_kwh"], expect_energy, delta=0.0002)
            self.assertAlmostEqual(stats["inference_kwh"], expect_inf, delta=0.0002)
            self.assertAlmostEqual(stats["idle_kwh"], expect_idle, delta=0.0002)
            self.assertAlmostEqual(
                stats["idle_kwh"] + stats["inference_kwh"],
                stats["energy_kwh"],
                delta=0.0003,
            )
            self.assertAlmostEqual(stats["cost"], expect_energy * 5.5, delta=0.0005)
            self.assertAlmostEqual(
                stats["idle_cost"] + stats["inference_cost"],
                stats["cost"],
                delta=0.0005,
            )
            self.assertAlmostEqual(stats["avg_w"], 150.0, places=2)
            self.assertAlmostEqual(stats["avg_wall_w"], 150.0 / 0.8, places=2)
            self.assertEqual(stats["currency"], "USD")
            self.assertEqual(stats["rate_per_kwh"], 5.5)
            self.assertEqual(stats["psu_efficiency"], 80.0)
            self.assertEqual(res["config"]["currency"], "USD")
            self.assertEqual(res["config"]["rate_per_kwh"], 5.5)
            self.assertEqual(res["config"]["psu_efficiency"], 80.0)
            self.assertEqual(res["config"]["base_w"], 35.0)
            # series entries include idle/inference split and cost.
            self.assertTrue(res["series"])
            for point in res["series"]:
                self.assertIn("idle_kwh", point)
                self.assertIn("inference_kwh", point)
                self.assertIn("cost", point)

            now_res = store.summary("now")
            cur = now_res["current"]
            self.assertEqual(cur["total_w"], 200.0)
            self.assertAlmostEqual(cur["wall_w"], 250.0, places=2)
            self.assertTrue(cur["is_inference"])
            self.assertAlmostEqual(cur["hourly_kwh"], 0.25, places=4)
            self.assertAlmostEqual(cur["cost_per_hour"], 0.25 * 5.5, places=3)
            self.assertEqual(now_res["stats"]["currency"], "USD")

            # Old database with only the legacy columns must not crash summary().
            old_db = root / "old-power.db"
            conn = sqlite3.connect(old_db)
            conn.execute(
                "CREATE TABLE power_samples (ts INTEGER PRIMARY KEY, gpu_w REAL,"
                " cpu_w REAL, base_w REAL, total_w REAL)"
            )
            conn.execute(
                "INSERT INTO power_samples (ts, gpu_w, cpu_w, base_w, total_w)"
                " VALUES (?,?,?,?,?)",
                (int(now * 1000), 60.0, 5.0, 35.0, 100.0),
            )
            conn.commit()
            conn.close()
            old_store = PowerStore(str(old_db), sample_interval=60.0, base_w=35.0)
            old_store.configure(
                base_w=35.0, rate_per_kwh=4.5, currency="THB", psu_efficiency=90.0
            )
            old_res = old_store.summary("day")
            old_stats = old_res["stats"]
            self.assertEqual(old_stats["samples"], 1)
            self.assertEqual(old_stats["unknown_util_samples"], 1)
            self.assertEqual(old_stats["inference_samples"], 0)
            self.assertEqual(old_stats["idle_samples"], 1)
            self.assertGreater(old_stats["energy_kwh"], 0.0)
            self.assertAlmostEqual(
                old_stats["energy_kwh"], old_stats["idle_kwh"], delta=0.0001
            )
            self.assertGreater(old_stats["cost"], 0.0)
            self.assertIsNone(old_res["latest"]["gpu_util"])
            # "now" for a legacy sample with no util must also report idle, not crash.
            old_now = old_store.summary("now")
            self.assertFalse(old_now["current"]["is_inference"])


class DashboardFeatureUiMarkerTests(unittest.TestCase):
    def test_api_keys_copy_export_import_and_responsive_markers(self):
        app = (ROOT / "dashboard" / "static" / "app.js").read_text()
        index = (ROOT / "dashboard" / "static" / "index.html").read_text()
        css = (ROOT / "dashboard" / "static" / "style.css").read_text()
        i18n = (ROOT / "dashboard" / "static" / "i18n.js").read_text()

        self.assertIn("/api/keys/reveal", app)
        self.assertIn("/api/keys/export", app)
        self.assertIn("/api/keys/export/verify", app)
        self.assertIn("/api/keys/import", app)
        self.assertIn("copyApiKey", app)
        self.assertIn("คัดลอกแล้ว", app)
        self.assertIn("key-table-wrap", index)
        self.assertIn("overflow-x: auto", css)
        self.assertIn(".key-table-wrap", css)
        self.assertIn("flex-wrap: wrap", css)
        self.assertIn("keyExportAdminModal", index)
        self.assertIn("keyExportFileModal", index)
        self.assertIn("keyImportModal", index)
        self.assertIn("keyRevealModal", index)
        self.assertIn("keyRevealValue", app)
        self.assertIn("openKeyRevealModal", app)
        self.assertIn("copyRevealedKey", app)
        self.assertNotIn("Copy unavailable", i18n)
        self.assertIn("keyExportAdminPw", app)
        self.assertIn("file_password", app)
        self.assertIn("keysExportBtn", app)
        self.assertIn("keysImportBtn", app)
        self.assertIn(".key-table { min-width:", css)
        self.assertIn('"คัดลอกแล้ว": "Copied!"', i18n)
        for marker in (
            "Hide polling GET",
            "File password",
            "Admin account password",
            "Copied!",
            "Idle / Inference",
            "Estimated cost",
        ):
            self.assertIn(marker, i18n)

    def test_log_hide_polling_toggle_and_power_settings_markers(self):
        app = (ROOT / "dashboard" / "static" / "app.js").read_text()
        index = (ROOT / "dashboard" / "static" / "index.html").read_text()
        i18n = (ROOT / "dashboard" / "static" / "i18n.js").read_text()

        self.assertIn('id="logHidePolling"', index)
        self.assertIn('id="logHidePolling" type="checkbox" checked', index)
        self.assertIn('params.set("hide_polling", "1")', app)
        self.assertIn('$("logHidePolling")?.addEventListener("change", loadLogs)', app)
        self.assertIn("hide_polling", app)
        self.assertIn('"ซ่อน polling GET": "Hide polling GET"', i18n)

        # Power settings UI + estimated cost / Idle-Inference display.
        self.assertIn('id="powerRate"', index)
        self.assertIn('id="powerBaseW"', index)
        self.assertIn('id="powerPsuEff"', index)
        self.assertIn('id="powerCurrency"', index)
        self.assertIn('value="4.5"', index)
        self.assertIn("loadPowerSettings", app)
        self.assertIn("savePowerSettings", app)
        self.assertIn("/api/settings/power", app)
        self.assertIn('id="powerCost"', index)
        self.assertIn('id="powerIdleInference"', index)
        self.assertIn("fmtPowerCost", app)
        self.assertIn("inference_kwh", app)
        self.assertIn("idle_kwh", app)
        for marker in (
            "Electricity rate (per kWh)",
            "PSU Efficiency (%)",
            "Estimated cost",
            "Idle / Inference",
        ):
            self.assertIn(marker, i18n + index)


class RealtimeTokenSpeedTests(unittest.TestCase):
    def test_long_ttft_uses_decode_only_speed_not_total_time(self):
        # 60 tokens decoded in 1.3s after a 29.87s TTFT => ~45.4 tok/s.
        first = 29.87
        end = 31.17
        tps = SERVER.core.final_generation_tps(
            output_tokens=60, first_token_ts=first, end_ts=end
        )
        self.assertIsNotNone(tps)
        self.assertAlmostEqual(tps, 59 / 1.3, places=4)
        self.assertGreater(tps, 45.0)
        # A total-time formula would report ~1.9 tok/s; it must never be used.
        self.assertNotAlmostEqual(tps, 60 / end, places=0)

        tracker = SERVER.core.TokenSpeedTracker()
        tracker.start(0.0)
        for i in range(60):
            tracker.add_tokens(1, first + i * (1.3 / 59))
        final = tracker.finish(end, output_tokens=60)
        self.assertAlmostEqual(final["ttft"], 29.87, places=2)
        self.assertAlmostEqual(final["tps"], 59 / 1.3, places=1)
        self.assertEqual(final["avg_decode_tok_s"], final["tps"])
        self.assertEqual(final["phase"], "idle")

    def test_llama_timings_predicted_per_second_takes_priority(self):
        first = 5.0
        end = 6.3
        timings = {
            "predicted_per_second": 47.25,
            "predicted_n": 60,
            "predicted_ms": 1300,
            "prompt_ms": 5000,
        }
        metrics = SERVER._extract_openai_metrics(
            {"completion_tokens": 60},
            timings,
            first_token_ts=first,
            end_ts=end,
        )
        self.assertEqual(metrics["tps"], 47.25)
        self.assertEqual(metrics["predicted_n"], 60)
        self.assertEqual(metrics["predicted_ms"], 1300)
        tracker = SERVER.core.TokenSpeedTracker()
        tracker.start(0.0)
        for i in range(60):
            tracker.add_tokens(1, first + i * (1.3 / 59))
        final = tracker.finish(
            end,
            output_tokens=60,
            predicted_per_second=timings["predicted_per_second"],
            predicted_n=timings["predicted_n"],
            predicted_ms=timings["predicted_ms"],
            ttft=first,
        )
        self.assertEqual(final["tps"], 47.25)
        # Without predicted_per_second, predicted_n/predicted_ms is next.
        metrics2 = SERVER._extract_openai_metrics(
            {"completion_tokens": 60},
            {"predicted_n": 60, "predicted_ms": 1250},
            first_token_ts=first,
            end_ts=end,
        )
        self.assertAlmostEqual(metrics2["tps"], 48.0, places=4)
        # With no timings at all, fallback is (output - 1) / decode span.
        metrics3 = SERVER._extract_openai_metrics(
            {"completion_tokens": 60}, {}, first_token_ts=first, end_ts=end
        )
        self.assertAlmostEqual(metrics3["tps"], 59 / 1.3, places=4)

    def test_sliding_window_reflects_recent_speed_change(self):
        tracker = SERVER.core.TokenSpeedTracker(window_sec=1.5)
        tracker.start(0.0)
        # Fast phase: ~40 tok/s for 2 seconds.
        for i in range(1, 81):
            tracker.add_tokens(1, i * 0.025)
        fast = tracker.snapshot(2.0)["live_tps"]
        self.assertGreater(fast, 35.0)
        self.assertLess(fast, 45.0)
        # Slow phase: ~4 tok/s; the trailing window must drop quickly.
        for j in range(1, 9):
            tracker.add_tokens(1, 2.0 + j * 0.25)
        slow = tracker.snapshot(4.0)["live_tps"]
        self.assertIsNotNone(slow)
        self.assertLess(slow, 8.0)
        self.assertGreater(slow, 2.0)
        self.assertLess(slow, fast / 3)

    def test_single_token_zero_division_tool_calls_and_reasoning_no_crash(self):
        self.assertIsNone(
            SERVER.core.final_generation_tps(
                output_tokens=1, first_token_ts=10.0, end_ts=11.0
            )
        )
        self.assertIsNone(
            SERVER.core.final_generation_tps(
                output_tokens=10, first_token_ts=10.0, end_ts=10.0
            )
        )
        self.assertIsNone(SERVER.core.final_generation_tps(output_tokens=0))
        tracker = SERVER.core.TokenSpeedTracker()
        tracker.start(10.0)
        self.assertEqual(tracker.snapshot(10.0)["phase"], "prefill")
        self.assertIsNone(tracker.snapshot(10.0)["live_tps"])
        one = tracker.add_tokens(1, 10.0)
        self.assertEqual(one["phase"], "generating")
        self.assertEqual(one["tokens"], 1)
        self.assertIsNone(one["live_tps"])
        self.assertEqual(tracker.add_tokens(0, 10.0)["tokens"], 1)
        # Tool-call / reasoning-only chunks still count as the first token.
        self.assertEqual(
            SERVER._openai_choice_token_parts(
                {"delta": {"tool_calls": [{"id": "c1", "function": {"name": "f"}}]}}
            ),
            1,
        )
        self.assertEqual(
            SERVER._openai_choice_token_parts(
                {"delta": {"reasoning_content": "thinking"}}
            ),
            1,
        )
        self.assertEqual(
            SERVER._openai_choice_token_parts({"delta": {"content": "hi"}}), 1
        )
        self.assertEqual(
            SERVER._openai_choice_token_parts(
                {"delta": {"reasoning_content": "x", "content": "y"}}
            ),
            2,
        )
        self.assertEqual(SERVER._openai_choice_token_parts({"delta": {}}), 0)

    def test_live_registry_phases_and_recent_completion(self):
        reg = SERVER.core.LiveSpeedRegistry(window_sec=1.5)
        reg.begin("s1", model="gemma", source="playground", started=100.0)
        prefill = reg.snapshot(100.4)
        self.assertTrue(prefill["active"])
        self.assertEqual(prefill["phase"], "prefill")
        self.assertIsNone(prefill["tps"])
        self.assertIsNone(prefill["ttft"])
        reg.touch("s1", 1, 100.7)
        gen1 = reg.snapshot(100.75)
        self.assertEqual(gen1["phase"], "generating")
        self.assertIsNone(gen1["tps"])
        reg.touch("s1", 1, 100.8)
        gen2 = reg.snapshot(100.8)
        self.assertEqual(gen2["phase"], "generating")
        self.assertIsNotNone(gen2["tps"])
        done = reg.finish(
            "s1", now=101.0, output_tokens=60, predicted_per_second=47.5, ttft=0.7
        )
        self.assertFalse(done["active"])
        self.assertEqual(done["tps"], 47.5)
        last = reg.snapshot(102.0)
        self.assertFalse(last["active"])
        self.assertEqual(last["phase"], "idle")
        self.assertEqual(last["tps"], 47.5)
        self.assertEqual(last["model"], "gemma")
        reg.reset()
        empty = reg.snapshot(103.0)
        self.assertEqual(empty["phase"], "idle")
        self.assertIsNone(empty["tps"])

    def test_frontend_backend_realtime_speed_markers_and_i18n(self):
        app = (ROOT / "dashboard" / "static" / "app.js").read_text()
        index = (ROOT / "dashboard" / "static" / "index.html").read_text()
        i18n = (ROOT / "dashboard" / "static" / "i18n.js").read_text()
        server_src = (ROOT / "dashboard" / "server.py").read_text()
        self.assertIn('elif path == "/api/live":', server_src)
        self.assertIn("_live_speed.snapshot()", server_src)
        self.assertIn("avg_decode_tok_s", server_src)
        self.assertIn("_openai_choice_token_parts", server_src)
        for marker in (
            "LIVE_SPEED_WINDOW_MS = 1500",
            "LIVE_SPEED_PAINT_MS = 200",
            "chatRecordLiveToken",
            "pollLiveState",
            'api("/api/live")',
            "phase: \"prefill\"",
            "phase: \"generating\"",
            "pollLiveState",
            "}, 250);",
            "(Number(outN) - 1)",
            "avg_decode_tok_s",
        ):
            self.assertIn(marker, app)
        self.assertNotIn("const tps = chat.tokens / span;", app)
        self.assertNotIn("tps = Number(outN) / genSecs;", app)
        self.assertIn("ความเร็ว decode ล่าสุด ไม่รวมเวลา TTFT/prefill", index)
        self.assertIn("ความเร็ว decode เฉพาะช่วงสร้างคำตอบ ไม่รวม TTFT", index)
        self.assertIn(
            '"ความเร็ว decode ล่าสุด ไม่รวมเวลา TTFT/prefill": "Latest decode speed, excluding TTFT/prefill"',
            i18n,
        )
        self.assertIn(
            '"ความเร็ว decode เฉพาะช่วงสร้างคำตอบ ไม่รวม TTFT": "Decode speed during generation only, excluding TTFT"',
            i18n,
        )


class ShellSafetyAndUpdateGuardTests(unittest.TestCase):
    # Shell/Python checks for partial-upgrade, DKMS, pacman lock and Web Terminal guards.

    @staticmethod
    def _write_exec(path: Path, text: str) -> None:
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)

    def _bash(self, script: str, *, env=None, timeout: int = 20):
        full_env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", "/tmp"),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "INSTALL_DIR": str(ROOT),
            "NO_COLOR": "1",
        }
        if env:
            full_env.update({k: str(v) for k, v in env.items()})
        return subprocess.run(
            ["bash", "-c", script],
            cwd=str(ROOT),
            env=full_env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def _pacman_stub(self, bin_dir: Path) -> None:
        self._write_exec(
            bin_dir / "pacman",
            r'''#!/usr/bin/env bash
if [ "$1" = "-Q" ]; then
  case "$2" in
    linux)
      [ -n "${LINUX_VER:-}" ] || exit 1
      echo "linux $LINUX_VER"
      exit 0
      ;;
    linux-headers)
      [ -n "${HEADERS_VER:-}" ] || exit 1
      echo "linux-headers $HEADERS_VER"
      exit 0
      ;;
  esac
  exit 1
fi
if [ "$1" = "-Si" ]; then exit 0; fi
if [ "$1" = "-Syu" ] || [ "$1" = "-S" ]; then
  printf '%s\n' "$*" >> "${PACMAN_LOG:-/dev/null}"
  exit 0
fi
exit 0
''',
        )

    def test_kernel_header_status_detects_mismatch_and_missing_headers(self):
        with tempfile.TemporaryDirectory() as td:
            bin_dir = Path(td) / "bin"
            bin_dir.mkdir()
            self._pacman_stub(bin_dir)
            path = f"{bin_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}"
            script = r'''
source scripts/lib.sh
set +e
out="$(kernel_header_status linux linux-headers)"
rc=$?
printf 'rc=%s out=%s\n' "$rc" "$out"
'''
            mismatch = self._bash(
                script,
                env={"PATH": path, "LINUX_VER": "6.13.1-arch1-1", "HEADERS_VER": "6.12.9-arch1-1"},
            )
            self.assertEqual(mismatch.returncode, 0, mismatch.stderr)
            self.assertIn("rc=2 out=mismatch 6.13.1-arch1-1 6.12.9-arch1-1", mismatch.stdout)

            aligned = self._bash(
                script,
                env={"PATH": path, "LINUX_VER": "6.13.1-arch1-1", "HEADERS_VER": "6.13.1-arch1-1"},
            )
            self.assertIn("rc=0 out=ok 6.13.1-arch1-1", aligned.stdout)

            missing = self._bash(
                script,
                env={"PATH": path, "LINUX_VER": "6.13.1-arch1-1", "HEADERS_VER": ""},
            )
            self.assertIn("rc=1 out=missing_headers 6.13.1-arch1-1", missing.stdout)

    def test_dkms_status_empty_fails_strict_and_suggests_commands(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            log = root / "dkms.log"
            src = root / "src"
            (src / "nvidia-1.0").mkdir(parents=True)
            (src / "nvidia-1.0" / "dkms.conf").write_text(
                'PACKAGE_NAME="nvidia"\nPACKAGE_VERSION="1.0"\n', encoding="utf-8"
            )
            self._write_exec(
                bin_dir / "dkms",
                r'''#!/usr/bin/env bash
printf '%s\n' "$*" >> "$DKMS_LOG"
if [ "$1" = "status" ]; then
  [ -n "${DKMS_STATUS_TEXT:-}" ] && printf '%s\n' "$DKMS_STATUS_TEXT"
  if [ "${DKMS_AFTER_AUTO:-0}" = "1" ] && [ -f "${DKMS_INSTALLED_MARK:-}" ]; then
    printf 'nvidia/1.0, %s, x86_64: installed\n' "${DKMS_KERNEL:-}"
  fi
  exit 0
fi
if [ "$1" = "autoinstall" ] && [ "${DKMS_AUTO_TOUCH:-0}" = "1" ]; then
  touch "${DKMS_INSTALLED_MARK:?}"
fi
exit 0
''',
            )
            path = f"{bin_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}"
            script = r'''
source scripts/lib.sh
set +e
KERNEL_PKGS=(linux)
HEADERS_PKGS=(linux-headers)
ensure_nvidia_dkms_built nvidia-open-dkms 6.12.1-arch1-1
rc=$?
printf '\n__RC__=%s\n' "$rc"
'''
            env = {
                "PATH": path,
                "DRY_RUN": "0",
                "DKMS_LOG": str(log),
                "DKMS_STATUS_TEXT": "",
                "DKMS_SRC_DIR": str(src),
            }
            res = self._bash(script, env=env)
            output = res.stdout + res.stderr
            self.assertEqual(res.returncode, 0, output)
            self.assertIn("__RC__=1", output)
            self.assertIn("ห้ามรีบูต (DO NOT REBOOT)", output)
            self.assertIn("dkms autoinstall -k 6.12.1-arch1-1", output)
            self.assertIn("dkms status ว่าง", output)
            calls = log.read_text(encoding="utf-8")
            self.assertIn("add -m nvidia -v 1.0", calls)
            self.assertIn("autoinstall -k 6.12.1-arch1-1", calls)

    def test_dkms_autoinstall_fallback_succeeds_after_status_becomes_installed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            log = root / "dkms.log"
            mark = root / "installed"
            src = root / "src"
            (src / "nvidia-1.0").mkdir(parents=True)
            (src / "nvidia-1.0" / "dkms.conf").write_text(
                'PACKAGE_NAME="nvidia"\nPACKAGE_VERSION="1.0"\n', encoding="utf-8"
            )
            self._write_exec(
                bin_dir / "dkms",
                r'''#!/usr/bin/env bash
printf '%s\n' "$*" >> "$DKMS_LOG"
if [ "$1" = "status" ]; then
  [ -n "${DKMS_STATUS_TEXT:-}" ] && printf '%s\n' "$DKMS_STATUS_TEXT"
  if [ "${DKMS_AFTER_AUTO:-0}" = "1" ] && [ -f "${DKMS_INSTALLED_MARK:-}" ]; then
    printf 'nvidia/1.0, %s, x86_64: installed\n' "${DKMS_KERNEL:-}"
  fi
  exit 0
fi
if [ "$1" = "autoinstall" ] && [ "${DKMS_AUTO_TOUCH:-0}" = "1" ]; then
  touch "${DKMS_INSTALLED_MARK:?}"
fi
exit 0
''',
            )
            path = f"{bin_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}"
            script = r'''
source scripts/lib.sh
set +e
KERNEL_PKGS=(linux)
HEADERS_PKGS=(linux-headers)
ensure_nvidia_dkms_built nvidia-open-dkms 6.12.1-arch1-1
rc=$?
printf '\n__RC__=%s\n' "$rc"
'''
            res = self._bash(
                script,
                env={
                    "PATH": path,
                    "DRY_RUN": "0",
                    "DKMS_LOG": str(log),
                    "DKMS_STATUS_TEXT": "",
                    "DKMS_SRC_DIR": str(src),
                    "DKMS_AFTER_AUTO": "1",
                    "DKMS_AUTO_TOUCH": "1",
                    "DKMS_INSTALLED_MARK": str(mark),
                    "DKMS_KERNEL": "6.12.1-arch1-1",
                },
            )
            output = res.stdout + res.stderr
            self.assertIn("__RC__=0", output)
            self.assertIn("installed for 6.12.1-arch1-1", output)
            calls = log.read_text(encoding="utf-8")
            self.assertIn("add -m nvidia -v 1.0", calls)
            self.assertIn("autoinstall -k 6.12.1-arch1-1", calls)

    def test_dkms_dry_run_with_empty_status_plans_without_changes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            log = root / "dkms.log"
            src = root / "src"
            (src / "nvidia-1.0").mkdir(parents=True)
            (src / "nvidia-1.0" / "dkms.conf").write_text(
                'PACKAGE_NAME="nvidia"\nPACKAGE_VERSION="1.0"\n', encoding="utf-8"
            )
            self._write_exec(
                bin_dir / "dkms",
                r'''#!/usr/bin/env bash
printf '%s\n' "$*" >> "$DKMS_LOG"
[ "$1" = "status" ] && [ -n "${DKMS_STATUS_TEXT:-}" ] && printf '%s\n' "$DKMS_STATUS_TEXT"
exit 0
''',
            )
            path = f"{bin_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}"
            script = r'''
source scripts/lib.sh
set +e
KERNEL_PKGS=(linux)
HEADERS_PKGS=(linux-headers)
ensure_nvidia_dkms_built nvidia-open-dkms 6.12.1-arch1-1
rc=$?
printf '\n__RC__=%s\n' "$rc"
'''
            res = self._bash(
                script,
                env={
                    "PATH": path,
                    "DRY_RUN": "1",
                    "DKMS_LOG": str(log),
                    "DKMS_STATUS_TEXT": "",
                    "DKMS_SRC_DIR": str(src),
                },
            )
            output = res.stdout + res.stderr
            self.assertIn("__RC__=0", output)
            self.assertIn("[dry-run] would run: dkms add", output)
            self.assertIn("dkms autoinstall -k 6.12.1-arch1-1", output)
            calls = log.read_text(encoding="utf-8")
            self.assertEqual(calls.strip(), "status")

    def test_dkms_status_installed_for_empty_status_and_mkinitcpio_error_detection(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            single = root / "single.log"
            double = root / "double.log"
            clean = root / "clean.log"
            single.write_text("==> ERROR: module not found: 'nvidia'\n", encoding="utf-8")
            double.write_text('==> ERROR: module not found: "nvidia"\n', encoding="utf-8")
            clean.write_text("==> Build complete.\n", encoding="utf-8")
            script = r'''
source scripts/lib.sh
set +e
if dkms_status_installed_for 6.12.1-arch1-1 ""; then echo empty=yes; else echo empty=no; fi
if dkms_status_installed_for 6.12.1-arch1-1 "nvidia/1.0, 6.12.1-arch1-1, x86_64: installed"; then echo inst=yes; else echo inst=no; fi
if mkinitcpio_log_has_missing_nvidia "$1"; then echo single=yes; else echo single=no; fi
if mkinitcpio_log_has_missing_nvidia "$2"; then echo double=yes; else echo double=no; fi
if mkinitcpio_log_has_missing_nvidia "$3"; then echo clean=yes; else echo clean=no; fi
'''
            res = subprocess.run(
                ["bash", "-c", script, "check", str(single), str(double), str(clean)],
                cwd=str(ROOT),
                env={
                    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                    "HOME": os.environ.get("HOME", "/tmp"),
                    "INSTALL_DIR": str(ROOT),
                    "DRY_RUN": "1",
                },
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("empty=no", res.stdout)
            self.assertIn("inst=yes", res.stdout)
            self.assertIn("single=yes", res.stdout)
            self.assertIn("double=yes", res.stdout)
            self.assertIn("clean=no", res.stdout)

    def test_pacman_lock_guard_and_web_terminal_detection(self):
        with tempfile.TemporaryDirectory() as td:
            lock = Path(td) / "db.lck"
            lock.write_text("", encoding="utf-8")
            script = r'''
source scripts/lib.sh
set +e
require_pacman_unlocked
rc=$?
printf '__RC__=%s\n' "$rc"
'''
            blocked = self._bash(
                script, env={"PACMAN_DB_LOCK": str(lock), "DRY_RUN": "0"}
            )
            output = blocked.stdout + blocked.stderr
            self.assertNotEqual(blocked.returncode, 0)
            self.assertIn("db.lck", output)
            self.assertIn("pgrep -a pacman", output)
            self.assertIn("ยกเลิกก่อนเริ่ม", output)

            dry = self._bash(script, env={"PACMAN_DB_LOCK": str(lock), "DRY_RUN": "1"})
            self.assertIn("__RC__=0", dry.stdout + dry.stderr)
            self.assertIn("[dry-run]", dry.stdout + dry.stderr)

            clear = self._bash(
                script, env={"PACMAN_DB_LOCK": str(Path(td) / "none.lck"), "DRY_RUN": "0"}
            )
            self.assertIn("__RC__=0", clear.stdout + clear.stderr)

            term_script = r'''
source scripts/lib.sh
set +e
dashboard_web_terminal_active
a=$?
web_terminal_safety_note
printf '__A__=%s\n' "$a"
'''
            term = self._bash(term_script, env={"ARCH_AI_WEB_TERMINAL": "1"})
            term_out = term.stdout + term.stderr
            self.assertIn("__A__=0", term_out)
            self.assertIn("tmux", term_out)
            self.assertIn("systemd-run", term_out)

            normal = self._bash(term_script, env={"ARCH_AI_WEB_TERMINAL": "0"})
            self.assertIn("__A__=1", normal.stdout + normal.stderr)

    def test_system_ops_update_rejects_pacman_lock(self):
        with tempfile.TemporaryDirectory() as td:
            lock = Path(td) / "db.lck"
            lock.write_text("", encoding="utf-8")
            ops = SERVER.core.SystemOps(
                td,
                os.path.join(td, "state"),
                pacman_lock_path=str(lock),
            )
            self.assertTrue(ops.pacman_lock()["locked"])
            with self.assertRaises(ValueError) as cm:
                ops.update()
            self.assertIn("db.lck", str(cm.exception))
            self.assertIn("pgrep -a pacman", str(cm.exception))
            with mock.patch.dict(os.environ, {"PACMAN_DB_LOCK": str(lock)}):
                info = SERVER.core.pacman_lock_info()
            self.assertTrue(info["locked"])
            self.assertEqual(info["path"], str(lock))

    def test_update_install_scripts_have_partial_upgrade_and_terminal_guards(self):
        lib = (ROOT / "scripts" / "lib.sh").read_text(encoding="utf-8")
        deps = (ROOT / "scripts" / "02_system_deps.sh").read_text(encoding="utf-8")
        stage03 = (ROOT / "scripts" / "03_ai_backends.sh").read_text(encoding="utf-8")
        stage05 = (ROOT / "scripts" / "05_dashboard_setup.sh").read_text(encoding="utf-8")
        update_llama = (ROOT / "scripts" / "update-llama-swap.sh").read_text(encoding="utf-8")
        update_openwebui = (ROOT / "update-openwebui.sh").read_text(encoding="utf-8")
        install = (ROOT / "install.sh").read_text(encoding="utf-8")
        bootstrap = (ROOT / "bootstrap.sh").read_text(encoding="utf-8")
        server_src = (ROOT / "dashboard" / "server.py").read_text(encoding="utf-8")
        core_src = (ROOT / "dashboard" / "backend_core.py").read_text(encoding="utf-8")
        index = (ROOT / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
        i18n = (ROOT / "dashboard" / "static" / "i18n.js").read_text(encoding="utf-8")

        # No partial-upgrade database refresh: -Syu only for package installs.
        for name, text in (
            ("lib.sh", lib),
            ("02_system_deps.sh", deps),
            ("install.sh", install),
            ("bootstrap.sh", bootstrap),
        ):
            self.assertIn("pacman -Syu", text, name)
            self.assertNotIn("pacman -Sy --needed", text, name)
            for line in text.splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                self.assertNotIn("pacman -Sy ", line, f"{name}: {line}")
                self.assertNotIn("pacman -S --needed", line, f"{name}: {line}")

        for marker in (
            "require_pacman_unlocked",
            "kernel_header_status",
            "ensure_nvidia_dkms_built",
            "installed_kernel_versions",
            "mkinitcpio_log_has_missing_nvidia",
            'pacman -Syu --needed --noconfirm "${_nvidia_tx[@]}"',
            'die "NVIDIA DKMS ไม่พร้อม — ห้ามรีบูต',
            'die "mkinitcpio -P ไม่ผ่าน — ห้ามรีบูต"',
            "KERNEL_PKGS",
            "HEADERS_PKGS",
            'die "kernel/headers ไม่พร้อม — ห้ามรีบูต"',
            'die "$_nvidia_pkg ยังไม่ถูกติดตั้งหลัง pacman -Syu',
        ):
            self.assertIn(marker, deps)

        for marker in (
            "PACMAN_DB_LOCK",
            "require_pacman_unlocked",
            "dkms_status_installed_for",
            "dkms add -m",
            "dkms autoinstall -k",
            "ห้ามรีบูต (DO NOT REBOOT)",
            "ARCH_AI_WEB_TERMINAL",
            "dashboard_web_terminal_active",
            "tmux new -s arch-ai-update",
            "systemd-run --user",
            "schedule_dashboard_service_restart",
        ):
            self.assertIn(marker, lib)

        for marker in (
            "check_early_pacman_lock",
            "DEFER_DASHBOARD_RESTART",
            "dashboard_web_terminal_active",
            "DASHBOARD_RESTART_PENDING",
            "schedule_dashboard_service_restart",
            "pacman -Syu --needed --noconfirm",
        ):
            self.assertIn(marker, install)

        self.assertIn("state_set DASHBOARD_RESTART_PENDING 1", stage05)
        self.assertIn("DASHBOARD_RESTART_DEFERRED", stage05)
        self.assertIn("require_pacman_unlocked", stage03)
        self.assertIn("require_pacman_unlocked", update_llama)
        self.assertIn("PACMAN_DB_LOCK", update_openwebui)
        self.assertIn("db.lck", update_openwebui)
        self.assertIn("pacman -Syu --needed --noconfirm git", bootstrap)

        for marker in (
            '"ARCH_AI_WEB_TERMINAL": "1"',
            "core.pacman_lock_info()",
            "core.pacman_lock_error(lock)",
            'res["dashboard_restart"] = schedule_dashboard_restart(',
            "409,",
        ):
            self.assertIn(marker, server_src)

        for marker in (
            "def pacman_lock_info",
            "def pacman_lock_error",
            "update rejected: pacman db lock present",
            "pacman_locked",
        ):
            self.assertIn(marker, core_src)

        hint = "อัปเดตผ่าน Web Terminal ให้รันใน tmux หรือ systemd-run · อัปเดตไม่ได้ขณะมี /var/lib/pacman/db.lck"
        self.assertIn(hint, index)
        self.assertIn(hint, i18n)
        self.assertIn("tmux or systemd-run", i18n)
        self.assertIn("/var/lib/pacman/db.lck exists", i18n)

class CloudflareAndMcpTests(unittest.TestCase):
    def test_cloudflare_component_registration_and_flags(self):
        self.assertIn("cloudflare", SERVER.COMPONENT_IDS)
        self.assertEqual(SERVER.COMPONENT_LABELS.get("cloudflare"), "Cloudflare")
        self.assertEqual(
            SERVER._COMPONENT_INSTALL_FLAGS.get("cloudflare"), "INSTALL_CLOUDFLARE"
        )
        self.assertEqual(
            SERVER._COMPONENT_UPDATE_FLAGS.get("cloudflare"), "UPDATE_CLOUDFLARE"
        )
        self.assertEqual(
            SERVER._COMPONENT_UNINSTALL_FLAGS.get("cloudflare"), "UNINSTALL_CLOUDFLARE"
        )
        self.assertEqual(
            SERVER._COMPONENT_UPDATE_SOURCES.get("cloudflare"),
            ("github", "cloudflare/cloudflared"),
        )
        env = SERVER._component_job_env("cloudflare", False, action="install")
        self.assertEqual(env["INSTALL_CLOUDFLARE"], "1")
        self.assertEqual(env["UPDATE_CLOUDFLARE"], "0")
        self.assertEqual(env["UNINSTALL_CLOUDFLARE"], "0")
        env = SERVER._component_job_env("cloudflare", False, action="update")
        self.assertEqual(env["INSTALL_CLOUDFLARE"], "1")
        self.assertEqual(env["UPDATE_CLOUDFLARE"], "1")
        env = SERVER._component_job_env("cloudflare", False, action="uninstall")
        self.assertEqual(env["INSTALL_CLOUDFLARE"], "0")
        self.assertEqual(env["UNINSTALL_CLOUDFLARE"], "1")

    def test_cloudflare_detector_reads_binary_service_and_config(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            binary = tmp / "cloudflared"
            binary.write_text("#!/bin/sh\necho 'cloudflared version 2026.12.2 (built 2026-12-19)'\n")
            binary.chmod(0o755)
            token_file = tmp / "token"
            token_file.write_text("tunnel-token-value\n")
            config_file = tmp / "config.yml"
            config_file.write_text("tunnel: test\n")

            def fake_cmd(args, timeout=4.0, extra_env=None):
                if "--version" in args:
                    return 0, "cloudflared version 2026.12.2 (built 2026-12-19)"
                if args[:2] == ["systemctl", "is-active"]:
                    return 0, "active"
                if args[:2] == ["systemctl", "is-enabled"]:
                    return 0, "enabled"
                return 1, ""

            with mock.patch.dict(
                os.environ,
                {"CLOUDFLARED_BIN": str(binary)},
                clear=False,
            ), mock.patch.object(SERVER, "CLOUDFLARE_TOKEN_FILE", str(token_file)), \
                 mock.patch.object(SERVER, "CLOUDFLARE_CONFIG_FILE", str(config_file)), \
                 mock.patch.object(SERVER, "_cmd_out", side_effect=fake_cmd):
                info = SERVER._component_cloudflare()
            self.assertTrue(info["installed"])
            self.assertTrue(info["running"])
            self.assertEqual(info["version"], "2026.12.2")
            self.assertEqual(info["path"], str(binary))
            self.assertTrue(info["service_active"])
            self.assertTrue(info["service_enabled"])
            self.assertTrue(info["config_exists"])
            self.assertTrue(info["token_configured"])
            self.assertIsNone(info["error"])

            with mock.patch.object(SERVER, "_cloudflared_bin", return_value=""), \
                 mock.patch.object(SERVER, "CLOUDFLARE_TOKEN_FILE", str(tmp / "missing-token")), \
                 mock.patch.object(SERVER, "CLOUDFLARE_CONFIG_FILE", str(tmp / "missing.yml")):
                missing = SERVER._component_cloudflare()
            self.assertFalse(missing["installed"])
            self.assertFalse(missing["running"])
            self.assertFalse(missing["token_configured"])
            self.assertFalse(missing["config_exists"])

    def test_cloudflare_installer_scripts_and_ui_markers(self):
        install = (ROOT / "install.sh").read_text(encoding="utf-8")
        stage03 = (ROOT / "scripts" / "03_ai_backends.sh").read_text(encoding="utf-8")
        env_example = (ROOT / "dashboard" / ".env.example").read_text(encoding="utf-8")
        index = (ROOT / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
        app = (ROOT / "dashboard" / "static" / "app.js").read_text(encoding="utf-8")
        i18n = (ROOT / "dashboard" / "static" / "i18n.js").read_text(encoding="utf-8")

        for marker in (
            "--with-cloudflare",
            "--without-cloudflare",
            "INSTALL_CLOUDFLARE",
            "CLOUDFLARE_TUNNEL_TOKEN",
            "cloudflare) INSTALL_CLOUDFLARE=1 ;;",
            '"cloudflare" "Cloudflare Tunnel',
            "result=\"ollama openwebui comfyui openrgb strata tailscale cloudflare\"",
            "7) Cloudflare Tunnel",
            "numbers 1-7",
            "- Cloudflare :",
            "CLOUDFLARE_LINE=",
        ):
            self.assertIn(marker, install)
        self.assertIn('"CLOUDFLARE_TUNNEL_TOKEN=${CLOUDFLARE_TUNNEL_TOKEN:-}"', install)

        for marker in (
            'UNINSTALL_CLOUDFLARE="${UNINSTALL_CLOUDFLARE:-0}"',
            'INSTALL_CLOUDFLARE="${INSTALL_CLOUDFLARE:-0}"',
            'UPDATE_CLOUDFLARE="${UPDATE_CLOUDFLARE:-0}"',
            "UNINSTALL_CLOUDFLARE\" = \"1\"",
            "section \"cloudflare (optional)\"",
            "ensure_cloudflare_ready",
            "pacman -Si cloudflared",
            "aur_install cloudflared",
            "CLOUDFLARE_TUNNEL_TOKEN",
            "/etc/cloudflared/token",
            "cloudflared.service",
            "remove_pacman_pkg cloudflared",
            "section \"cloudflare (uninstall)\"",
        ):
            self.assertIn(marker, stage03)

        for marker in (
            "INSTALL_CLOUDFLARE=0",
            "CLOUDFLARE_TUNNEL_TOKEN=",
            "MCP_CONFIG_FILE=",
        ):
            self.assertIn(marker, env_example)

        for marker in (
            'data-component="cloudflare"',
            'id="componentInstall-cloudflare"',
            'id="componentUpdate-cloudflare"',
            'id="componentDelete-cloudflare"',
            'id="installCmdCloudflare"',
            "./install.sh --with-cloudflare",
            "--with-tailscale --with-cloudflare",
        ):
            self.assertIn(marker, index)
        self.assertIn(
            'COMPONENT_IDS = ["llama_swap", "ollama", "openwebui", "comfyui", "openrgb", "strata", "tailscale", "cloudflare"]',
            app,
        )
        for marker in (
            '"ตั้งค่า tunnel แล้ว": "Tunnel configured"',
            '"ยังไม่ได้ตั้งค่า tunnel": "Tunnel not configured"',
            '"tunnel ทำงานอยู่": "Tunnel running"',
            '"tunnel หยุดอยู่": "Tunnel stopped"',
            '"optional — ติดตั้งด้วย --with-cloudflare": "optional — install with --with-cloudflare"',
        ):
            self.assertIn(marker, i18n)

    def test_cloudflare_token_web_ui_and_helper_markers(self):
        server_src = (ROOT / "dashboard" / "server.py").read_text(encoding="utf-8")
        index = (ROOT / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
        app = (ROOT / "dashboard" / "static" / "app.js").read_text(encoding="utf-8")
        i18n = (ROOT / "dashboard" / "static" / "i18n.js").read_text(encoding="utf-8")
        helper = (ROOT / "scripts" / "set-cloudflare-token.sh").read_text(encoding="utf-8")
        lib = (ROOT / "scripts" / "lib.sh").read_text(encoding="utf-8")
        stage03 = (ROOT / "scripts" / "03_ai_backends.sh").read_text(encoding="utf-8")

        for marker in (
            'elif path == "/api/components/cloudflare/token":',
            "def cloudflare_token_update",
            "def _redact_cloudflare_token",
            '"set-cloudflare-token.sh"',
            '"needs_sudo_password": True',
        ):
            self.assertIn(marker, server_src)
        for marker in (
            'id="cloudflareTokenForm"',
            'id="cloudflareTokenInput"',
            'id="cloudflareTokenToggleBtn"',
            'id="cloudflareTokenSaveBtn"',
            'placeholder="วาง tunnel token"',
            'id="cloudflareTokenHint"',
        ):
            self.assertIn(marker, index)
        for marker in (
            "async function saveCloudflareToken",
            '"/api/components/cloudflare/token"',
            "cloudflareTokenBusy",
            "cloudflareTokenVisible",
            "saveCloudflareToken()",
        ):
            self.assertIn(marker, app)
        for marker in (
            '"วาง tunnel token": "Paste tunnel token"',
            '"บันทึก token": "Save token"',
            '"บันทึก Cloudflare tunnel token แล้ว": "Cloudflare tunnel token saved"',
            '"กรุณาวาง Cloudflare tunnel token": "Paste a Cloudflare tunnel token first"',
            '"ระบบจะเขียน /etc/cloudflared/token (0600) และ restart cloudflared.service":',
        ):
            self.assertIn(marker, i18n)
        for marker in (
            "cloudflared_ensure_unit",
            "cloudflared_ensure_unit() {",
            "--token-file",
            "ExecStart=$bin --no-autoupdate tunnel run --token-file $token_file",
        ):
            self.assertIn(marker, lib)
        for marker in (
            "require_root",
            "token input file is missing",
            "chmod 600",
            "mv -f \"$tmp_token\" \"$TOKEN_FILE\"",
            "cloudflared_ensure_unit \"$BIN\" \"$TOKEN_FILE\"",
            "systemctl restart cloudflared.service",
            "systemctl is-active --quiet cloudflared.service",
        ):
            self.assertIn(marker, helper)
        self.assertIn('cloudflared_ensure_unit "$cf_bin" /etc/cloudflared/token', stage03)

    def test_cloudflare_token_update_validation(self):
        bad_bodies = (
            None,
            [],
            {},
            {"token": 123},
            {"token": None},
            {"token": "   "},
            {"token": "short"},
            {"token": "a" * 4097},
            {"token": "valid-token-1234567890 with space"},
            {"token": "valid-token-1234567890\nsecond"},
        )
        with mock.patch.object(SERVER.subprocess, "run") as run_mock:
            for body in bad_bodies:
                code, payload = SERVER.cloudflare_token_update(body)
                self.assertEqual(code, 400, body)
                self.assertFalse(payload["ok"])
        run_mock.assert_not_called()

    def test_cloudflare_token_update_root_save_and_redaction(self):
        token = "eyJhIjoiZXhhbXBsZS10dW5uZWwiLCJzIjoiMTIzNDU2Nzg5MCJ9"
        fake_info = {
            "installed": True,
            "running": True,
            "version": "2026.12.2",
            "token_configured": True,
            "service_active": True,
        }
        seen = {}
        logged = []
        status_calls = []

        def fake_status(refresh=False):
            status_calls.append(refresh)
            return {"components": {"cloudflare": fake_info}}

        def fake_run(argv, **kwargs):
            seen["argv"] = list(argv)
            seen["kwargs"] = dict(kwargs)
            helper_idx = argv.index("bash")
            src = Path(argv[helper_idx + 2])
            seen["token_file_arg"] = argv[helper_idx + 3]
            seen["content"] = src.read_text(encoding="utf-8")
            seen["mode"] = src.stat().st_mode & 0o777
            return subprocess.CompletedProcess(
                argv,
                0,
                stdout=(
                    "Cloudflare tunnel token saved: /etc/cloudflared/token (0600)\n"
                    f"debug echo {token}\ncloudflared.service is active\n"
                ),
                stderr="",
            )

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            (tmp / "scripts").mkdir()
            (tmp / "scripts" / "set-cloudflare-token.sh").write_text(
                "#!/usr/bin/env bash\n", encoding="utf-8"
            )
            state_dir = tmp / "state"
            with mock.patch.object(SERVER, "STATE_DIR", str(state_dir)), \
                 mock.patch.object(SERVER, "INSTALL_ROOT", str(tmp)), \
                 mock.patch.object(SERVER, "CLOUDFLARE_TOKEN_FILE", "/etc/cloudflared/token"), \
                 mock.patch.object(SERVER, "components_status", side_effect=fake_status), \
                 mock.patch.object(
                     SERVER, "log_event", lambda *a, **k: logged.append((a, k))
                 ), \
                 mock.patch.object(SERVER.os, "geteuid", return_value=0), \
                 mock.patch.object(SERVER.subprocess, "run", side_effect=fake_run):
                code, payload = SERVER.cloudflare_token_update({"token": f"  {token}  "})

            self.assertEqual(code, 200)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["component"], fake_info)
            self.assertEqual(status_calls, [True])
            self.assertEqual(seen["content"], token + "\n")
            self.assertEqual(seen["mode"], 0o600)
            self.assertEqual(seen["token_file_arg"], "/etc/cloudflared/token")
            self.assertEqual(seen["argv"][:3], ["bash", str(tmp / "scripts" / "set-cloudflare-token.sh"), seen["argv"][2]])
            self.assertNotIn(token, " ".join(seen["argv"]))
            self.assertEqual(seen["kwargs"].get("stdin"), subprocess.DEVNULL)
            self.assertIn("token saved", payload["output"])
            self.assertNotIn(token, json.dumps(payload))
            self.assertNotIn(token, json.dumps(logged))
            self.assertEqual(len(list(state_dir.glob(".cloudflare-token-*"))), 0)

    def test_cloudflare_token_update_sudo_flow(self):
        token = "eyJhIjoiZXhhbXBsZS10dW5uZWwifQ1234567890"
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            (tmp / "scripts").mkdir()
            (tmp / "scripts" / "set-cloudflare-token.sh").write_text(
                "#!/usr/bin/env bash\n", encoding="utf-8"
            )
            seen = []

            def fake_run(argv, **kwargs):
                seen.append((list(argv), dict(kwargs)))
                return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")

            with mock.patch.object(SERVER, "STATE_DIR", str(tmp / "state")), \
                 mock.patch.object(SERVER, "INSTALL_ROOT", str(tmp)), \
                 mock.patch.object(SERVER, "CLOUDFLARE_TOKEN_FILE", "/etc/cloudflared/token"), \
                 mock.patch.object(
                     SERVER,
                     "components_status",
                     return_value={"components": {"cloudflare": {"installed": True}}},
                 ), \
                 mock.patch.object(SERVER, "log_event", lambda *a, **k: None), \
                 mock.patch.object(SERVER.os, "geteuid", return_value=1000), \
                 mock.patch.object(SERVER, "_cmd_out", return_value=(1, "")), \
                 mock.patch.object(SERVER.subprocess, "run", side_effect=fake_run):
                code, payload = SERVER.cloudflare_token_update({"token": token})
                self.assertEqual(code, 403)
                self.assertTrue(payload["needs_sudo_password"])
                self.assertEqual(seen, [])

                code, payload = SERVER.cloudflare_token_update(
                    {"token": token, "sudo_password": "pw-123"}
                )
                self.assertEqual(code, 200)
                argv, kwargs = seen[-1]
                self.assertEqual(argv[:5], ["sudo", "-S", "-p", "", "bash"])
                self.assertEqual(kwargs.get("input"), "pw-123\n")
                self.assertNotIn("pw-123", argv)
                self.assertNotIn(token, argv)

            with mock.patch.object(SERVER, "STATE_DIR", str(tmp / "state")), \
                 mock.patch.object(SERVER, "INSTALL_ROOT", str(tmp)), \
                 mock.patch.object(SERVER, "CLOUDFLARE_TOKEN_FILE", "/etc/cloudflared/token"), \
                 mock.patch.object(
                     SERVER,
                     "components_status",
                     return_value={"components": {"cloudflare": {"installed": True}}},
                 ), \
                 mock.patch.object(SERVER, "log_event", lambda *a, **k: None), \
                 mock.patch.object(SERVER.os, "geteuid", return_value=1000), \
                 mock.patch.object(SERVER, "_cmd_out", return_value=(0, "")), \
                 mock.patch.object(SERVER.subprocess, "run", side_effect=fake_run):
                code, payload = SERVER.cloudflare_token_update({"token": token})
                self.assertEqual(code, 200)
                argv, kwargs = seen[-1]
                self.assertEqual(argv[:4], ["sudo", "-n", "bash", str(tmp / "scripts" / "set-cloudflare-token.sh")])
                self.assertNotIn("input", kwargs)

    def test_mcp_status_payload_and_config_persistence(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            token_file = tmp / "mcp-token"
            config_file = tmp / "mcp-config.json"
            with mock.patch.object(SERVER, "MCP_TOKEN_FILE", str(token_file)), \
                 mock.patch.object(SERVER, "MCP_CONFIG_FILE", str(config_file)), \
                 mock.patch.object(SERVER, "MCP_TOKEN", ""), \
                 mock.patch.object(SERVER, "MCP_ENABLED", True), \
                 mock.patch.object(SERVER, "MCP_ALLOW_TAILSCALE", True), \
                 mock.patch.object(SERVER, "_MCP_ENABLED_DEFAULT", True), \
                 mock.patch.object(SERVER, "_MCP_ALLOW_TAILSCALE_DEFAULT", True), \
                 mock.patch.object(SERVER, "PORT", 3101):
                cfg = SERVER.load_mcp_config()
                self.assertEqual(cfg, {"enabled": True, "allow_tailscale": True})
                status = SERVER.mcp_status_payload()
                self.assertTrue(status["ok"])
                self.assertTrue(status["enabled"])
                self.assertTrue(status["allow_tailscale"])
                token = status["token"]
                self.assertGreaterEqual(len(token), 16)
                self.assertEqual(token_file.read_text().strip(), token)
                self.assertEqual(token_file.stat().st_mode & 0o777, 0o600)
                self.assertNotEqual(status["token_masked"], token)
                self.assertIn("…", status["token_masked"])
                self.assertEqual(status["token_source"], "file")
                self.assertEqual(status["token_file"], str(token_file))
                self.assertEqual(status["config_file"], str(config_file))
                self.assertEqual(status["dashboard_url"], "http://127.0.0.1:3101")
                self.assertTrue(status["server_script"].endswith("dashboard/mcp_server.py"))
                for path in ("/api/status", "/api/logs/stream", "/api/models"):
                    self.assertIn(path, status["read_paths"])
                self.assertEqual(set(status["tools"]), set(SERVER.MCP_TOOL_NAMES))
                client_cfg = json.loads(status["client_config_json"])
                server = client_cfg["mcpServers"]["arch-ai-dashboard"]
                self.assertEqual(server["args"][0], status["server_script"])
                self.assertEqual(server["env"]["MCP_TOKEN"], token)
                self.assertEqual(server["env"]["MCP_DASHBOARD_URL"], "http://127.0.0.1:3101")

                # Invalid payloads are rejected without changing state.
                code, payload = SERVER.mcp_config_update({"enabled": "no"})
                self.assertEqual(code, 400)
                self.assertFalse(payload["ok"])
                code, payload = SERVER.mcp_config_update({"allow_tailscale": 1})
                self.assertEqual(code, 400)

                logged = []
                with mock.patch.object(
                    SERVER,
                    "log_event",
                    lambda cat, msg, level="INFO": logged.append((cat, msg, level)),
                ):
                    code, payload = SERVER.mcp_config_update(
                        {"enabled": False, "allow_tailscale": False}
                    )
                self.assertEqual(code, 200)
                self.assertFalse(payload["enabled"])
                self.assertFalse(payload["allow_tailscale"])
                self.assertFalse(SERVER.MCP_ENABLED)
                self.assertFalse(SERVER.MCP_ALLOW_TAILSCALE)
                self.assertEqual(config_file.stat().st_mode & 0o777, 0o600)
                saved = json.loads(config_file.read_text())
                self.assertEqual(saved, {"enabled": False, "allow_tailscale": False})
                self.assertEqual(len(logged), 1)
                self.assertIn("enabled=False", logged[0][1])
                self.assertNotIn(token, logged[0][1])

                # load_mcp_config restores persisted values instead of env defaults.
                SERVER.MCP_ENABLED = True
                SERVER.MCP_ALLOW_TAILSCALE = True
                cfg = SERVER.load_mcp_config()
                self.assertEqual(cfg, {"enabled": False, "allow_tailscale": False})

    def test_mcp_status_reports_env_token_source(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            with mock.patch.dict(os.environ, {"MCP_TOKEN": "fixed-env-token-1234567890"}), \
                 mock.patch.object(SERVER, "MCP_TOKEN_FILE", str(tmp / "token")), \
                 mock.patch.object(SERVER, "MCP_CONFIG_FILE", str(tmp / "cfg.json")), \
                 mock.patch.object(SERVER, "MCP_TOKEN", "fixed-env-token-1234567890"), \
                 mock.patch.object(SERVER, "MCP_ENABLED", True), \
                 mock.patch.object(SERVER, "MCP_ALLOW_TAILSCALE", False):
                status = SERVER.mcp_status_payload()
            self.assertEqual(status["token_source"], "env")
            self.assertEqual(status["token"], "fixed-env-token-1234567890")
            self.assertFalse(status["allow_tailscale"])

    def test_mcp_check_uses_runtime_config(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            token_file = tmp / "mcp-token"
            config_file = tmp / "mcp-config.json"
            token_file.write_text("test-mcp-token-1234567890\n")
            handler = object.__new__(SERVER.Handler)
            handler.headers = {"X-MCP-Token": "test-mcp-token-1234567890"}
            seen_ips = []

            def fake_allowed(ip, allow_tailscale=True):
                seen_ips.append((ip, allow_tailscale))
                if ip == "127.0.0.1":
                    return True
                return ip == "100.64.0.5" and bool(allow_tailscale)

            with mock.patch.object(SERVER, "MCP_TOKEN_FILE", str(token_file)), \
                 mock.patch.object(SERVER, "MCP_CONFIG_FILE", str(config_file)), \
                 mock.patch.object(SERVER, "MCP_TOKEN", ""), \
                 mock.patch.object(SERVER, "MCP_ENABLED", True), \
                 mock.patch.object(SERVER, "MCP_ALLOW_TAILSCALE", True), \
                 mock.patch.object(SERVER, "_MCP_ENABLED_DEFAULT", True), \
                 mock.patch.object(SERVER, "_MCP_ALLOW_TAILSCALE_DEFAULT", True), \
                 mock.patch.object(SERVER, "log_event", lambda *a, **k: None), \
                 mock.patch.object(SERVER.core, "mcp_ip_allowed", side_effect=fake_allowed):
                handler.client_address = ("127.0.0.1", 50000)
                ok, code, _ = handler.mcp_check("/api/status")
                self.assertTrue(ok)
                self.assertEqual(code, 200)

                # Runtime config change immediately affects access control.
                SERVER.save_mcp_config(enabled=True, allow_tailscale=False)
                handler.client_address = ("100.64.0.5", 50000)
                ok, code, msg = handler.mcp_check("/api/status")
                self.assertFalse(ok)
                self.assertEqual(code, 403)
                self.assertIn("localhost/Tailscale", msg)
                self.assertEqual(seen_ips[-1], ("100.64.0.5", False))

                SERVER.save_mcp_config(enabled=True, allow_tailscale=True)
                ok, code, _ = handler.mcp_check("/api/status")
                self.assertTrue(ok)
                self.assertEqual(seen_ips[-1], ("100.64.0.5", True))

                # Disabled MCP is rejected even for localhost with a valid token.
                SERVER.save_mcp_config(enabled=False, allow_tailscale=True)
                handler.client_address = ("127.0.0.1", 50000)
                ok, code, msg = handler.mcp_check("/api/status")
                self.assertFalse(ok)
                self.assertEqual(code, 403)
                self.assertIn("disabled", msg)

                # Whitelist and token are enforced when enabled.
                SERVER.save_mcp_config(enabled=True, allow_tailscale=True)
                ok, code, msg = handler.mcp_check("/api/settings")
                self.assertFalse(ok)
                self.assertEqual(code, 403)
                handler.headers = {"X-MCP-Token": "wrong-token"}
                ok, code, msg = handler.mcp_check("/api/status")
                self.assertFalse(ok)
                self.assertEqual(code, 401)

    def test_mcp_routes_ui_and_i18n_markers(self):
        server_src = (ROOT / "dashboard" / "server.py").read_text(encoding="utf-8")
        index = (ROOT / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
        app = (ROOT / "dashboard" / "static" / "app.js").read_text(encoding="utf-8")
        i18n = (ROOT / "dashboard" / "static" / "i18n.js").read_text(encoding="utf-8")

        for marker in (
            'elif path == "/api/mcp/status":',
            'elif path == "/api/mcp/config":',
            '"/api/mcp/status",',
            "load_mcp_config()",
            "def load_mcp_config",
            "def save_mcp_config",
            "def mcp_status_payload",
        ):
            self.assertIn(marker, server_src)

        # Successful GET polling for /api/mcp/status is not logged.
        calls = []
        with mock.patch.object(
            SERVER, "log_event", lambda cat, msg, level="INFO": calls.append((cat, msg, level))
        ):
            SERVER.api_log_request("GET", "/api/mcp/status", 200)
            SERVER.api_log_request("GET", "/api/mcp/status", 500)
        self.assertEqual(calls, [("api", "GET /api/mcp/status -> 500", "ERROR")])

        for marker in (
            'id="i-mcp"',
            'data-tab="mcp"',
            'id="tab-mcp"',
            'id="mcpBadge"',
            'id="mcpMeta"',
            'id="mcpError"',
            'id="mcpEnabledToggle"',
            'id="mcpTailscaleToggle"',
            'id="mcpSaveBtn"',
            'id="mcpRefreshBtn"',
            'id="mcpTokenValue"',
            'id="mcpToggleTokenBtn"',
            'id="mcpCopyTokenBtn"',
            'id="mcpClientConfig"',
            'id="mcpCopyConfigBtn"',
            'id="mcpToolsList"',
            'id="mcpReadPathsList"',
            "MCP token (X-MCP-Token)",
        ):
            self.assertIn(marker, index)

        for marker in (
            "mcp: { loaded: false, busy: false, saving: false, data: null, error: null, showToken: false }",
            "mcp: \"MCP\",",
            'if (name === "mcp") loadMcpStatus(true);',
            "async function loadMcpStatus",
            "function renderMcpStatus",
            "async function saveMcpConfig",
            'api("/api/mcp/status")',
            'api("/api/mcp/config"',
            'method: "POST"',
            "mcpCopyToken",
            "mcpCopyConfig",
            'loadMcpStatus(true)',
        ):
            self.assertIn(marker, app)
        self.assertNotIn('setHiddenById("tab-mcp"', app)

        for marker in (
            '"กำลังโหลดสถานะ MCP…": "Loading MCP status…"',
            '"เปิดใช้งาน MCP": "Enable MCP"',
            '"อนุญาตคำขอจาก Tailscale": "Allow requests from Tailscale"',
            '"บันทึกการตั้งค่า MCP": "Save MCP settings"',
            '"บันทึกการตั้งค่า MCP แล้ว": "Saved MCP settings"',
            '"อัปเดตสถานะ MCP แล้ว": "MCP status refreshed"',
            '"คัดลอก config": "Copy config"',
            '"ปิดใช้งาน": "Disabled"',
            '"แสดง": "Show"',
        ):
            self.assertIn(marker, i18n)


if __name__ == "__main__":
    unittest.main(verbosity=2)
