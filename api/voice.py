"""The one server function: GET/POST /api/voice?op=...

Runs as a Vercel Python function and inside run_local.py. Standard library only.
The Sarvam key is read from SARVAM_API_KEY here and never leaves the server.
"""
import base64
import collections
import hashlib
import json
import os
import pathlib
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
_SCENE_BYTES = (HERE / "_scene.json").read_bytes()
SCENE = json.loads(_SCENE_BYTES.decode("utf-8"))
VERSION = hashlib.sha1(_SCENE_BYTES).hexdigest()[:10]
LANGS = [code for code, _, _ in SCENE["languages"]]

ARCHIVE_FILM = "https://archive.org/download/RajaHarishchandra1913/raja-harishchandra-1913.mp4"
TRANSLATE_MODEL = "mayura:v1"
CHAT_MODEL = "sarvam-105b-conversations"
STT_MODEL = "saaras:v4"

MAX_CHARS = 200          # longest line a visitor can have voiced
MAX_AUDIO = 1_000_000    # bytes of recorded speech (about 12 seconds from a browser)
MAX_SECONDS = 12
PER_VISITOR = (15, 600)  # paid actions per visitor per 10 minutes
PER_SERVER = (200, 3600)  # paid actions per running server per hour


class Problem(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def api_key():
    return os.environ.get("SARVAM_API_KEY", "").strip()


def custom_on():
    return os.environ.get("CUSTOM_LINES", "on").strip().lower() != "off"


# ---------- rate limits (best effort: each running server keeps its own count) ----------
_hits = collections.defaultdict(collections.deque)
_lock = threading.Lock()


def allow(bucket, limit_window):
    limit, window = limit_window
    now = time.time()
    with _lock:
        q = _hits[bucket]
        while q and q[0] <= now - window:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        if len(_hits) > 5000:
            _hits.clear()
        return True


# ---------- cache, so a line is paid for once ----------
_memory = collections.OrderedDict()


def cache_dir():
    default = "/tmp/silent-cinema-cache" if os.environ.get("VERCEL") else str(ROOT / ".cache")
    return pathlib.Path(os.environ.get("CACHE_DIR") or default)


def cached(parts, make):
    name = hashlib.sha1(json.dumps(parts, ensure_ascii=False).encode("utf-8")).hexdigest()
    if name in _memory:
        return _memory[name]
    path = cache_dir() / (name + ".json")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        value = make()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    _memory[name] = value
    while len(_memory) > 300:
        _memory.popitem(last=False)
    return value


# ---------- Sarvam ----------
def sarvam(path, data, content_type="application/json", tries=3):
    base = os.environ.get("SARVAM_BASE_URL", "https://api.sarvam.ai")
    for attempt in range(tries):
        req = urllib.request.Request(base + path, data=data, method="POST",
                                     headers={"api-subscription-key": api_key(), "Content-Type": content_type})
        try:
            with urllib.request.urlopen(req, timeout=45) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:500]
            print("Sarvam %s returned %s: %s" % (path, e.code, detail))
            if e.code in (429, 500, 502, 503) and attempt < tries - 1:
                time.sleep(1 + 2 * attempt)
                continue
            text = {401: "Sarvam rejected the key.", 402: "The Sarvam account is out of credits.",
                    403: "Sarvam rejected the key.", 429: "Sarvam is rate limiting. Wait a minute and try again."}
            raise Problem(429 if e.code == 429 else 502,
                          text.get(e.code, "Sarvam returned error %s." % e.code)) from Upstream(e.code)
        except (urllib.error.URLError, OSError, ValueError) as e:
            print("Sarvam %s failed: %s" % (path, e))
            if attempt < tries - 1:
                time.sleep(1 + 2 * attempt)
                continue
            hint = " On a Mac, run 'Install Certificates' from your Python folder." if "CERTIFICATE" in str(e) else ""
            raise Problem(502, "Could not reach Sarvam." + hint)


class Upstream(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def post_json(path, body):
    return sarvam(path, json.dumps(body).encode("utf-8"))


def translate(text, lang, gender, source="en-IN"):
    if source == lang:
        return text

    def make():
        body = {"input": text, "source_language_code": source, "target_language_code": lang,
                "model": TRANSLATE_MODEL, "mode": "classic-colloquial", "speaker_gender": gender}
        try:
            return post_json("/translate", body)["translated_text"]
        except Problem as e:
            # A typed line that is already in the chosen language cannot be "translated" into it.
            if source == "auto" and getattr(e.__cause__, "code", 0) in (400, 422):
                return text
            raise

    return cached(["translate", TRANSLATE_MODEL, text, source, lang, gender], make)


def speak(text, lang, who):
    char = SCENE["characters"][who]
    model, speaker = char.get(lang) or char["other"]

    def make():
        res = post_json("/text-to-speech", {"text": text, "language_code": lang, "model": model,
                                           "speaker": speaker, "speech_sample_rate": 22050,
                                           "output_audio_codec": "mp3"})
        return res["audios"][0]

    return cached(["speak", model, speaker, lang, text], make)


def listen(audio, content_type):
    boundary = uuid.uuid4().hex
    kind = content_type.split(";")[0].strip().lower()
    ext = {"audio/webm": "webm", "audio/mp4": "mp4", "audio/ogg": "ogg", "audio/wav": "wav",
           "audio/mpeg": "mp3"}.get(kind)
    if not ext:
        raise Problem(415, "That kind of recording is not supported.")
    parts = []
    for name, value in (("model", STT_MODEL), ("language_code", "unknown"), ("mode", "transcribe")):
        parts.append('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (boundary, name, value))
    head = "".join(parts) + ('--%s\r\nContent-Disposition: form-data; name="file"; filename="line.%s"\r\n'
                             "Content-Type: %s\r\n\r\n" % (boundary, ext, kind))
    body = head.encode("utf-8") + audio + ("\r\n--%s--\r\n" % boundary).encode("utf-8")
    res = sarvam("/speech-to-text", body, "multipart/form-data; boundary=" + boundary, tries=2)
    return (res.get("transcript") or "").strip(), res.get("language_code") or "auto"


KING_PROMPT = (
    "You are King Harishchandra in a scene from an old silent film, standing in your garden with "
    "Queen Taramati and your young son Rohit, about to leave for a hunt. A visitor speaks to you. "
    "Answer in character, in English, in one or two short sentences of at most 25 words in all. "
    "Keep it warm and suitable for children. Never give real-world advice or claim to be a real person."
)


def king_reply(text):
    def make():
        res = post_json("/v2/chat/completions", {
            "model": CHAT_MODEL, "max_tokens": 600, "temperature": 0.7,
            "messages": [{"role": "system", "content": KING_PROMPT}, {"role": "user", "content": text}]})
        reply = (res["choices"][0]["message"].get("content") or "").split("</think>")[-1].strip().strip('"')
        if not reply:
            raise Problem(502, "The king had no answer. Try again.")
        return reply[:MAX_CHARS]

    return cached(["king", CHAT_MODEL, text], make)


# ---------- the operations ----------
def status():
    local = ROOT / "public" / "film.mp4"
    return {
        "live": bool(api_key()), "custom": custom_on(), "version": VERSION,
        "film": os.environ.get("FILM_URL") or ("film.mp4" if local.is_file() else ARCHIVE_FILM),
        "note": SCENE["note"], "end": SCENE["end"], "languages": SCENE["languages"],
        "characters": {k: {"label": v["label"], "pitch": v["pitch"]} for k, v in SCENE["characters"].items()},
        "scenes": SCENE["scenes"],
        "lines": [{k: line[k] for k in ("at", "who", "source", "text")} for line in SCENE["lines"]],
        "limits": {"chars": MAX_CHARS, "seconds": MAX_SECONDS},
    }


def scene_line(index, lang):
    line = SCENE["lines"][index]
    fixed = line.get("texts", {}).get(lang)
    if not api_key():
        return {"demo": True, "text": fixed or line["text"], "translated": bool(fixed) or lang == "en-IN", "audio": None}
    gender = SCENE["characters"][line["who"]]["gender"]
    text = fixed or translate(line["text"], lang, gender)
    return {"demo": False, "text": text, "translated": True, "audio": speak(text, lang, line["who"])}


def clean_line(body):
    text = " ".join(str(body.get("text", "")).split())
    if not text:
        raise Problem(400, "Type or say a line first.")
    if len(text) > MAX_CHARS:
        raise Problem(400, "Keep the line under %d characters." % MAX_CHARS)
    lang = body.get("lang")
    if lang not in LANGS:
        raise Problem(400, "Unknown language.")
    return text, lang


def say(body):
    text, lang = clean_line(body)
    who = body.get("who", "king")
    if who not in SCENE["characters"]:
        raise Problem(400, "Unknown character.")
    source = body.get("source") if body.get("source") in LANGS else "auto"
    if not api_key():
        return {"demo": True, "text": text, "audio": None}
    out = translate(text, lang, SCENE["characters"][who]["gender"], source)
    return {"demo": False, "text": out, "audio": speak(out, lang, who)}


def ask(body):
    text, lang = clean_line(body)
    if not api_key():
        return {"demo": True, "english": "Demo mode: the king's answer appears here with a key.",
                "text": "Demo mode: the king's answer appears here with a key.", "audio": None}
    english = king_reply(text)
    out = translate(english, lang, "Male")
    return {"demo": False, "english": english, "text": out, "audio": speak(out, lang, "king")}


class handler(BaseHTTPRequestHandler):
    server_version = "SilentCinema"
    sys_version = ""

    def visitor(self):
        if os.environ.get("VERCEL"):
            forwarded = self.headers.get("x-real-ip") or self.headers.get("x-forwarded-for", "")
            if forwarded:
                return forwarded.split(",")[0].strip()
        return self.client_address[0]

    def send(self, status_code, body, cache="no-store"):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def query(self):
        return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))

    def discard(self, length):
        """Read and drop a body, up to a cap: closing with it unread resets the connection before the reply arrives."""
        left = min(length, 4 * MAX_AUDIO)
        while left > 0:
            chunk = self.rfile.read(min(65536, left))
            if not chunk:
                return
            left -= len(chunk)

    def paid(self):
        """Count one action that may spend credits."""
        if not allow("visitor:" + self.visitor(), PER_VISITOR) or not allow("server", PER_SERVER):
            raise Problem(429, "Too many lines for now. Wait a few minutes.")

    def run(self, work):
        try:
            work()
        except Problem as e:
            self.send(e.status, {"error": e.message})
        except Exception as e:  # keep details in the server log, not in the reply
            print("Error: %r" % e)
            self.send(500, {"error": "Something went wrong on the server."})

    def do_GET(self):
        self.run(self.get)

    def do_POST(self):
        self.run(self.post)

    def get(self):
        q = self.query()
        op = q.get("op", "status")
        if op == "status":
            return self.send(200, status())
        if op != "line":
            raise Problem(404, "Unknown request.")
        # Only these exact parameters, so nobody can dodge the CDN cache with extra ones.
        if set(q) != {"op", "i", "lang", "v"} or q["v"] != VERSION:
            raise Problem(400, "Reload the page.")
        if not q["i"].isdigit() or int(q["i"]) >= len(SCENE["lines"]) or q["lang"] not in LANGS:
            raise Problem(400, "Unknown line or language.")
        # Scene lines are a fixed, small set: cached, and not counted against the visitor.
        if api_key() and not allow("scene", (600, 3600)):
            raise Problem(429, "Busy. Try again shortly.")
        result = scene_line(int(q["i"]), q["lang"])
        cache = "no-store" if result["demo"] else "public, max-age=3600, s-maxage=2592000"
        self.send(200, result, cache)

    def post(self):
        op = self.query().get("op")
        if op not in ("say", "ask", "listen"):
            raise Problem(404, "Unknown request.")
        origin = self.headers.get("Origin")
        host = self.headers.get("x-forwarded-host") or self.headers.get("Host")
        if origin and urllib.parse.urlsplit(origin).netloc != host:
            raise Problem(403, "Open the app itself to use this.")
        if not custom_on():
            raise Problem(403, "Speaking your own line is switched off on this site.")
        kind = (self.headers.get("Content-Type") or "").lower()
        length = self.headers.get("Content-Length", "")
        limit = MAX_AUDIO if op == "listen" else 4000
        if not length.isdigit() or int(length) == 0:
            raise Problem(400, "Nothing was sent.")
        if int(length) > limit:
            self.discard(int(length))
            raise Problem(413, "That is too long.")
        data = self.rfile.read(int(length))

        if op == "listen":
            if not kind.startswith("audio/"):
                raise Problem(415, "Send a recording.")
            if not api_key():
                return self.send(200, {"demo": True, "text": "", "source": "auto"})
            self.paid()
            text, source = listen(data, kind)
            if not text:
                raise Problem(422, "No words were heard. Try again, closer to the microphone.")
            return self.send(200, {"demo": False, "text": text[:MAX_CHARS], "source": source})

        if not kind.startswith("application/json"):
            raise Problem(415, "Send JSON.")
        try:
            body = json.loads(data.decode("utf-8"))
            assert isinstance(body, dict)
        except (ValueError, AssertionError):
            raise Problem(400, "Send JSON.")
        if api_key():
            self.paid()
        self.send(200, say(body) if op == "say" else ask(body))
