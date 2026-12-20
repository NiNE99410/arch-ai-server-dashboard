#!/usr/bin/env python3
"""Logic/unit tests for URL normalization, sharded GGUF, and PLE/MTP pairing."""
from __future__ import annotations

import importlib.util
import os
import struct
import sys
import tempfile
import threading
import time
import unittest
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
