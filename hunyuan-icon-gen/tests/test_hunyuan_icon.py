"""Unit tests for hunyuan-icon-gen v2 (frosted_3d lock, repo write guard, Mode-2 Jianying icon track)."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import plan_icons
import remove_bg
import icon_track


class HunyuanIconTests(unittest.TestCase):
    def test_plans_icons_locked_to_frosted_3d_with_v35_protocol(self):
        script = "不是怀上了再补，而是孕前提前三个月吃叶酸，宝宝神经管闭合在四到六周，每天标准量0.4毫克。"
        plan = plan_icons.plan_icons_from_text(script, max_icons=4, base_seed=20261207)
        self.assertEqual(plan["model"], "hy-image-v3.5-preview")
        self.assertEqual(plan["provider"], "cloudbase")
        self.assertEqual(len(plan["icons"]), 4)
        for icon in plan["icons"]:
            self.assertEqual(icon["style_id"], "frosted_3d")
            req = icon["cloudbase_request"]
            self.assertEqual(req["model"], "hy-image-v3.5-preview")
            self.assertEqual(req["size"], "1024x1024")
            self.assertIn("#FFF589", icon["prompt"])
            self.assertIn("磨砂玻璃", icon["prompt"])

    def test_blocks_writing_plan_or_cache_into_repo(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "s.txt"
            src.write_text("叶酸", encoding="utf-8")
            bad_out = Path(__file__).resolve().parents[1] / "should_be_blocked.json"
            with self.assertRaisesRegex(ValueError, "禁止将生成的图标计划数据写入代码仓库目录"):
                plan_icons.main([str(src), str(bad_out)])

    def test_mode2_icon_track_injects_idempotently_and_guards_repo_and_encrypted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            raw_img = root / "folic_raw.png"
            subprocess.run([
                remove_bg.find_ffmpeg(), "-y",
                "-f", "lavfi", "-i", "color=c=black:s=128x128:d=0.1,drawbox=x=32:y=32:w=64:h=64:color=0xFFF589:t=fill",
                "-frames:v", "1", str(raw_img),
            ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

            draft_path = root / "draft_content.json"
            draft_path.write_text(json.dumps({"tracks": [], "materials": {"videos": [], "speeds": []}}), encoding="utf-8")
            cache_dir = root / "icons_cache"
            placements = {
                "items": [
                    {
                        "concept_id": "folic_capsule",
                        "source": str(raw_img),
                        "start_s": 5.32,
                        "duration_s": 3.44,
                        "corner": "top_right",
                    }
                ]
            }

            # Reject cache inside repo
            with self.assertRaisesRegex(ValueError, "严禁将图标缓存写入代码仓库目录"):
                icon_track.inject_icon_track(draft_path, placements, cache_dir=Path(__file__).resolve().parents[1] / "bad_cache")

            # Valid injection + idempotence
            res = icon_track.inject_icon_track(draft_path, placements, cache_dir=cache_dir)
            self.assertEqual(res["count"], 1)
            self.assertEqual(res["render_index"], 11500)
            self.assertTrue((cache_dir / "folic_capsule_alpha.png").is_file())
            d1 = json.loads(draft_path.read_text(encoding="utf-8"))
            self.assertEqual(len(d1["tracks"]), 1)
            self.assertEqual(d1["tracks"][0]["name"], "图标叠加")
            self.assertEqual(len(d1["materials"]["videos"]), 1)

            icon_track.inject_icon_track(draft_path, placements, cache_dir=cache_dir)
            d2 = json.loads(draft_path.read_text(encoding="utf-8"))
            self.assertEqual(len(d2["tracks"]), 1)
            self.assertEqual(len(d2["materials"]["videos"]), 1)

            # Encrypted draft guard
            enc = root / "enc.json"
            enc.write_bytes(b"9ENCRYPTED")
            with self.assertRaisesRegex(ValueError, "已加密"):
                icon_track.inject_icon_track(enc, placements, cache_dir=cache_dir)

    def test_scheme_a_http_trigger_auth_cache_and_auto_inject(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            raw_img = root / "generated_raw.png"
            subprocess.run([
                remove_bg.find_ffmpeg(), "-y",
                "-f", "lavfi", "-i", "color=c=black:s=128x128:d=0.1,drawbox=x=32:y=32:w=64:h=64:color=0xFFF589:t=fill",
                "-frames:v", "1", str(raw_img),
            ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            img_bytes = raw_img.read_bytes()
            calls = []

            class MockCloudBaseHandler(BaseHTTPRequestHandler):
                def log_message(self, format, *args):
                    return

                def do_GET(self):
                    if self.path == "/icon.png":
                        self.send_response(200)
                        self.send_header("Content-Type", "image/png")
                        self.end_headers()
                        self.wfile.write(img_bytes)
                        return
                    self.send_response(404)
                    self.end_headers()

                def do_POST(self):
                    token = self.headers.get("X-Icon-Token", "")
                    if token != "secret-token-xyz":
                        self.send_response(401)
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(json.dumps({"ok": False, "error": "Unauthorized"}).encode())
                        return
                    length = int(self.headers.get("Content-Length", "0"))
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                    calls.append(body)
                    port = self.server.server_address[1]
                    resp = {
                        "ok": True,
                        "conceptId": body["conceptId"],
                        "style": "frosted_3d",
                        "fileID": f"cloud://env/kinetic-icons/frosted_3d/{body['conceptId']}.jpg",
                        "tempFileURL": f"http://127.0.0.1:{port}/icon.png",
                    }
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(resp).encode())

            server = HTTPServer(("127.0.0.1", 0), MockCloudBaseHandler)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                endpoint = f"http://127.0.0.1:{port}/generateImage"
                cache_dir = root / "icons_cache"
                plan = plan_icons.plan_icons_from_text("孕早期补叶酸", max_icons=1, base_seed=20261208)

                # Unauthorized token must fail-closed
                with self.assertRaisesRegex(ValueError, "HTTP 401"):
                    icon_track.generate_icons_via_http(plan, cache_dir=cache_dir, endpoint=endpoint, token="wrong")

                # Valid token generates, downloads, alpha-keys, and caches idempotently
                res1 = icon_track.generate_icons_via_http(plan, cache_dir=cache_dir, endpoint=endpoint, token="secret-token-xyz")
                self.assertEqual(res1["count"], 1)
                self.assertFalse(res1["icons"][0]["cached"])
                self.assertTrue(Path(res1["icons"][0]["alpha_png"]).is_file())
                self.assertEqual(len(calls), 1)

                res2 = icon_track.generate_icons_via_http(plan, cache_dir=cache_dir, endpoint=endpoint, token="secret-token-xyz")
                self.assertTrue(res2["icons"][0]["cached"])
                self.assertEqual(len(calls), 1)

                # Auto-generate + inject from config file
                cfg = root / "hunyuan_icon.json"
                cfg.write_text(json.dumps({"endpoint": endpoint, "token": "secret-token-xyz"}), encoding="utf-8")
                placements_file = root / "placements.json"
                placements_file.write_text(json.dumps({
                    "items": [{
                        "concept_id": "auto_pill",
                        "prompt": "磨砂玻璃胶囊图标",
                        "start_s": 2.0,
                        "duration_s": 3.0,
                        "corner": "top_right",
                    }]
                }), encoding="utf-8")
                draft_path = root / "draft_content.json"
                draft_path.write_text(json.dumps({"tracks": [], "materials": {"videos": [], "speeds": []}}), encoding="utf-8")
                rc = icon_track.main([
                    str(placements_file), "--cache-dir", str(cache_dir), "--draft", str(draft_path),
                    "--auto-generate", "--config", str(cfg),
                ])
                self.assertEqual(rc, 0)
                self.assertEqual(len(calls), 2)
                self.assertTrue((cache_dir / "auto_pill_alpha.png").is_file())
                draft = json.loads(draft_path.read_text(encoding="utf-8"))
                self.assertEqual(draft["tracks"][0]["name"], "图标叠加")
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
