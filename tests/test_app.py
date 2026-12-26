"""Tests with a stand-in for Sarvam, so they need no key and spend nothing.

    python3 -m unittest discover -s tests
"""
import base64
import json
import os
import pathlib
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "api"))

CALLS = []
FAKE_KEY = "test-key-not-real"
MODE = {"fail": None}


class FakeSarvam(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        data = self.rfile.read(int(self.headers["Content-Length"]))
        CALLS.append((self.path, self.headers.get("api-subscription-key"), self.headers.get("Content-Type"), data))
        if MODE["fail"]:
            return self.reply(MODE["fail"], {"error": {"message": "nope"}})
        if self.path == "/translate":
            body = json.loads(data)
            return self.reply(200, {"translated_text": "<%s> %s" % (body["target_language_code"], body["input"])})
        if self.path == "/text-to-speech":
            return self.reply(200, {"audios": [base64.b64encode(b"ID3fake").decode()]})
        if self.path == "/speech-to-text":
            return self.reply(200, {"transcript": "where are you going", "language_code": "en-IN"})
        if self.path == "/v2/chat/completions":
            return self.reply(200, {"choices": [{"message": {"content": "To the forest, my friend."}}]})
        self.reply(404, {})

    def reply(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def start(cls):
    server = ThreadingHTTPServer(("127.0.0.1", 0), cls)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, "http://127.0.0.1:%d" % server.server_address[1]


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.fake, fake_url = start(FakeSarvam)
        os.environ["SARVAM_BASE_URL"] = fake_url
        os.environ["CACHE_DIR"] = cls.tmp.name
        import run_local
        import voice
        cls.voice = voice

        class Quiet(run_local.Local):
            def log_message(self, *args):
                pass

        cls.app, cls.url = start(Quiet)

    @classmethod
    def tearDownClass(cls):
        cls.app.shutdown()
        cls.app.server_close()
        cls.fake.shutdown()
        cls.fake.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        CALLS.clear()
        MODE["fail"] = None
        self.voice._hits.clear()
        self.voice._memory.clear()
        for f in pathlib.Path(self.tmp.name).glob("*.json"):
            f.unlink()
        os.environ["SARVAM_API_KEY"] = FAKE_KEY
        os.environ["CUSTOM_LINES"] = "on"

    def request(self, path, data=None, headers=None):
        req = urllib.request.Request(self.url + path, data=data, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers

    def api(self, query, body=None, headers=None):
        if isinstance(body, dict):
            body = json.dumps(body).encode()
            headers = dict({"Content-Type": "application/json"}, **(headers or {}))
        code, raw, head = self.request("/api/voice?" + query, body, headers)
        self.assertNotIn(FAKE_KEY.encode(), raw)
        return code, json.loads(raw), head

    def line(self, i, lang):
        return self.api("op=line&i=%d&lang=%s&v=%s" % (i, lang, self.voice.VERSION))


class Scene(Base):
    def test_status(self):
        code, body, _ = self.api("op=status")
        self.assertEqual(code, 200)
        self.assertTrue(body["live"])
        self.assertEqual(len(body["languages"]), 11)

    def test_line_is_translated_spoken_and_paid_for_once(self):
        code, body, head = self.line(2, "ta-IN")
        self.assertEqual(code, 200)
        self.assertTrue(body["text"].startswith("<ta-IN>"))
        self.assertTrue(body["audio"])
        self.assertIn("s-maxage", head["Cache-Control"])
        self.assertEqual([c[0] for c in CALLS], ["/translate", "/text-to-speech"])
        self.assertEqual(CALLS[0][1], FAKE_KEY)
        sent = json.loads(CALLS[1][3])
        self.assertEqual((sent["model"], sent["speaker"], sent["language_code"]), ("bulbul:v3", "kabir", "ta-IN"))
        self.line(2, "ta-IN")
        self.assertEqual(len(CALLS), 2)

    def test_hindi_uses_v4_voice_and_english_is_not_translated(self):
        self.line(2, "hi-IN")
        self.assertEqual(json.loads(CALLS[-1][3])["speaker"], "ashok_hi_news")
        CALLS.clear()
        self.line(2, "en-IN")
        self.assertEqual([c[0] for c in CALLS], ["/text-to-speech"])

    def test_title_card_in_hindi_uses_the_film_text(self):
        code, body, _ = self.line(7, "hi-IN")
        self.assertIn("शिकार", body["text"])
        self.assertEqual([c[0] for c in CALLS], ["/text-to-speech"])

    def test_every_line_has_a_known_character_and_rising_times(self):
        lines = self.voice.SCENE["lines"]
        self.assertEqual([l["at"] for l in lines], sorted(l["at"] for l in lines))
        for l in lines:
            self.assertIn(l["who"], self.voice.SCENE["characters"])

    def test_bad_line_requests(self):
        for query in ("op=line&i=999&lang=ta-IN&v=%s", "op=line&i=0&lang=xx&v=%s", "op=line&i=0&lang=ta-IN&v=%s&x=1"):
            self.assertEqual(self.api(query % self.voice.VERSION)[0], 400)
        self.assertEqual(self.api("op=line&i=0&lang=ta-IN&v=old")[0], 400)
        self.assertEqual(CALLS, [])


class OwnLine(Base):
    def test_say(self):
        code, body, _ = self.api("op=say", {"text": "Hello", "lang": "bn-IN", "who": "queen"})
        self.assertEqual((code, body["text"]), (200, "<bn-IN> Hello"))
        self.assertEqual(json.loads(CALLS[0][3])["source_language_code"], "auto")

    def test_ask_uses_the_chat_model(self):
        code, body, _ = self.api("op=ask", {"text": "Where to?", "lang": "te-IN"})
        self.assertEqual(code, 200)
        self.assertEqual(body["english"], "To the forest, my friend.")
        self.assertEqual([c[0] for c in CALLS], ["/v2/chat/completions", "/translate", "/text-to-speech"])

    def test_listen_sends_a_file_to_saaras(self):
        code, body, _ = self.api("op=listen", b"fake-audio", {"Content-Type": "audio/webm;codecs=opus"})
        self.assertEqual((code, body["text"], body["source"]), (200, "where are you going", "en-IN"))
        sent = CALLS[0]
        self.assertEqual(sent[0], "/speech-to-text")
        self.assertIn("multipart/form-data", sent[2])
        self.assertIn(b"saaras:v4", sent[3])
        self.assertIn(b"Content-Type: audio/webm\r\n", sent[3])

    def test_limits(self):
        self.assertEqual(self.api("op=say", {"text": "x" * 201, "lang": "ta-IN"})[0], 400)
        self.assertEqual(self.api("op=say", {"text": " ", "lang": "ta-IN"})[0], 400)
        self.assertEqual(self.api("op=listen", b"x" * 1_000_001, {"Content-Type": "audio/webm"})[0], 413)
        self.assertEqual(self.api("op=say", b"text=hi", {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(CALLS, [])

    def test_other_sites_are_refused(self):
        code, _, _ = self.api("op=say", {"text": "Hi", "lang": "ta-IN"}, {"Origin": "https://example.com"})
        self.assertEqual(code, 403)
        self.assertEqual(CALLS, [])

    def test_rate_limit(self):
        codes = [self.api("op=say", {"text": "Hi %d" % i, "lang": "ta-IN"})[0] for i in range(17)]
        self.assertEqual(codes.count(200), 15)
        self.assertEqual(codes[-1], 429)

    def test_switch_off(self):
        os.environ["CUSTOM_LINES"] = "off"
        self.assertEqual(self.api("op=say", {"text": "Hi", "lang": "ta-IN"})[0], 403)
        self.assertEqual(self.line(1, "ta-IN")[0], 200)

    def test_out_of_credits_is_explained(self):
        MODE["fail"] = 402
        code, body, _ = self.api("op=say", {"text": "Hi", "lang": "ta-IN"})
        self.assertEqual(code, 502)
        self.assertIn("out of credits", body["error"])


class DemoAndFiles(Base):
    def test_demo_mode_calls_nobody(self):
        os.environ["SARVAM_API_KEY"] = ""
        self.assertFalse(self.api("op=status")[1]["live"])
        code, body, head = self.line(1, "ta-IN")
        self.assertEqual((code, body["demo"], body["audio"]), (200, True, None))
        self.assertEqual(head["Cache-Control"], "no-store")
        self.assertTrue(self.api("op=say", {"text": "Hi", "lang": "ta-IN"})[1]["demo"])
        self.assertTrue(self.api("op=ask", {"text": "Hi", "lang": "ta-IN"})[1]["demo"])
        self.assertTrue(self.api("op=listen", b"x", {"Content-Type": "audio/webm"})[1]["demo"])
        self.assertEqual(CALLS, [])

    def test_only_public_files_are_served(self):
        self.assertEqual(self.request("/")[0], 200)
        self.assertEqual(self.request("/app.js")[0], 200)
        for path in ("/../api/voice.py", "/%2e%2e/run_local.py", "/.env", "/api/_scene.json"):
            self.assertEqual(self.request(path)[0], 404, path)

    def test_byte_ranges(self):
        code, raw, head = self.request("/style.css", headers={"Range": "bytes=0-9"})
        self.assertEqual((code, len(raw)), (206, 10))
        self.assertTrue(head["Content-Range"].startswith("bytes 0-9/"))


if __name__ == "__main__":
    unittest.main()
