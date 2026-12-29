"""Practice mode: try the whole website without Google or Cloudflare keys.   python practice.py

It starts two small servers on this computer. One answers like the YouTube Data API and Google
sign-in, the other like Cloudflare R2. The website runs its normal code against them.
The automated tests use the same servers.
"""
import json
import os
import re
import secrets
import threading
from datetime import datetime, timezone
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

from core.db import DB  # noqa: F401  (used by report/shoot.py)
from core.storage import presign

HERE = os.path.dirname(os.path.abspath(__file__))
KEYS = dict(GOOGLE_CLIENT_ID="practice-id", GOOGLE_CLIENT_SECRET="practice-secret", R2_ACCESS_KEY_ID="practice-key",
            R2_SECRET_ACCESS_KEY="practice-secret-key", R2_BUCKET="practice")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def body(self):
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def answer(self, code, data=b"", mime="application/json", **headers):
        if isinstance(data, (dict, list)):
            data = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        for k, v in headers.items():
            self.send_header(k.replace("_", "-"), v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do(self):
        self.server.handle_call(self, urlsplit(self.path))

    do_GET = do_PUT = do_POST = do_DELETE = do


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, *a):
        """A browser that stops reading a video early is normal."""


class FakeR2(Server):

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.url, self.files, self.down = f"http://127.0.0.1:{self.server_port}", {}, 0

    def handle_call(self, h, u):
        data, q = h.body(), {k: v[0] for k, v in parse_qs(u.query).items()}
        if self.down:
            self.down -= 1
            return h.answer(503)
        # the same check as the real service: the signature must fit the method, the file and the time
        try:
            made = datetime.strptime(q["X-Amz-Date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            good = presign(h.command, self.url + u.path, KEYS["R2_ACCESS_KEY_ID"], KEYS["R2_SECRET_ACCESS_KEY"], int(q["X-Amz-Expires"]), made)
            old = (datetime.now(timezone.utc) - made).total_seconds() > int(q["X-Amz-Expires"])
        except (KeyError, ValueError):
            return h.answer(403)
        if old or not good.endswith(q.get("X-Amz-Signature", "none")):
            return h.answer(403)
        key = unquote(u.path).split("/", 2)[2]
        if h.command == "PUT":
            self.files[key] = (data, h.headers.get("Content-Type"))
            return h.answer(200)
        if h.command == "DELETE":
            self.files.pop(key, None)
            return h.answer(204)
        if key not in self.files:
            return h.answer(404)
        data, mime = self.files[key]
        m = re.fullmatch(r"bytes=(\d+)-(\d*)", h.headers.get("Range") or "")
        if not m:
            return h.answer(200, data, mime, Accept_Ranges="bytes")
        a, b = int(m[1]), min(int(m[2] or len(data) - 1), len(data) - 1)
        return h.answer(206, data[a:b + 1], mime, Accept_Ranges="bytes", Content_Range=f"bytes {a}-{b}/{len(data)}")


class FakeGoogle(Server):

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server_port}"
        self.codes, self.access, self.refresh = {}, set(), set()
        self.uploads, self.videos, self.thumbs = {}, {}, {}
        self.plan, self.lose_answer, self.force_private, self.starts = [], False, False, 0

    def error(self, h, code, reason, message=""):
        return h.answer(code, {"error": {"code": code, "message": message or reason, "errors": [{"reason": reason}]}})

    def handle_call(self, h, u):
        data, q = h.body(), {k: v[0] for k, v in parse_qs(u.query).items()}
        path, f = u.path, {}
        if path.startswith("/watch/") and path[7:] in self.videos:
            v = self.videos[path[7:]]
            page = f"""<!DOCTYPE html><meta charset=utf-8><meta name=viewport content="width=device-width"><title>Practice video page</title>
<body style="font:17px/1.6 system-ui;max-width:760px;margin:30px auto;padding:0 18px"><p><b>Practice video page. This is not YouTube.</b></p>
<video controls style="width:100%" src="/data/{escape(path[7:])}"></video><h1 style="font-size:22px">{escape(v['snippet']['title'])}</h1><p style="white-space:pre-line">{escape(v['snippet']['description'])}</p>"""
            return h.answer(200, page.encode(), "text/html; charset=utf-8")
        if path.startswith("/data/") and path[6:] in self.videos:
            return h.answer(200, self.videos[path[6:]]["data"], "video/webm")
        if path in ("/token", "/revoke"):
            f = {k: v[0] for k, v in parse_qs(data.decode()).items()}
        if path == "/o/oauth2/auth":
            if "ok" not in q:
                yes, no = "?" + urlencode({**q, "ok": 1}), "?" + urlencode({**q, "ok": 0})
                page = f"""<!DOCTYPE html><meta name=viewport content="width=device-width"><title>Practice permission page</title>
<body style="font:17px/1.6 system-ui;max-width:460px;margin:60px auto;padding:0 18px"><h1 style="font-size:24px">Practice permission page</h1>
<p><b>This is not Google.</b> In real use, Google's own sign-in page opens here.</p><p>The website asks for permission to upload videos and to read the channel name.</p>
<p><a id=yes href="{escape(yes)}">Allow</a> &nbsp; <a id=no href="{escape(no)}">Refuse</a></p>"""
                return h.answer(200, page.encode(), "text/html; charset=utf-8")
            if q["ok"] == "0":
                return h.answer(302, Location=q["redirect_uri"] + "?" + urlencode({"state": q["state"], "error": "access_denied"}))
            code = secrets.token_hex(8)
            self.codes[code] = q
            return h.answer(302, Location=q["redirect_uri"] + "?" + urlencode({"state": q["state"], "code": code}))
        if path == "/token":
            return self.token(h, f)
        if path == "/revoke":
            self.refresh.discard(f.get("token"))
            return h.answer(200, {})
        if self.plan:                                                         # errors that a test asked for
            step = self.plan.pop(0)
            if step:
                return self.error(h, *step)
        if (h.headers.get("Authorization") or "").replace("Bearer ", "") not in self.access:
            return self.error(h, 401, "authError")
        if path == "/youtube/v3/channels":
            return h.answer(200, {"items": [{"id": "UCpractice000000000000001", "snippet": {"title": "Practice Channel"}}]})
        if path == "/youtube/v3/videos":
            found = [self.videos[i] for i in q["id"].split(",") if i in self.videos]
            for v in found:                                                   # invented numbers, different for every video
                v.setdefault("views", 40 + sum(map(ord, v["id"])) % 900)
            return h.answer(200, {"items": [{"id": v["id"], "status": {"privacyStatus": v["status"]["privacyStatus"]}, "statistics": {
                "viewCount": str(v["views"]), "likeCount": str(v["views"] // 11), "commentCount": str(v["views"] // 47)}} for v in found]})
        if path == "/upload/youtube/v3/videos" and h.command == "POST":
            self.starts += 1
            i = secrets.token_hex(8)
            self.uploads[i] = dict(meta=json.loads(data), size=int(h.headers["X-Upload-Content-Length"]), data=b"", video=None)
            return h.answer(200, Location=f"{self.url}/session/{i}")
        if path.startswith("/session/"):
            return self.part(h, path.split("/")[-1], data)
        if path == "/upload/youtube/v3/thumbnails/set":
            self.thumbs[q["videoId"]] = data
            return h.answer(200, {})
        return self.error(h, 404, "notFound")

    def token(self, h, f):
        import base64
        import hashlib
        if f.get("client_secret") != KEYS["GOOGLE_CLIENT_SECRET"]:
            return h.answer(401, {"error": "invalid_client"})
        if f.get("grant_type") == "authorization_code":
            q = self.codes.pop(f.get("code"), None)
            proof = base64.urlsafe_b64encode(hashlib.sha256(f.get("code_verifier", "").encode()).digest()).rstrip(b"=").decode()
            if not q or q["code_challenge"] != proof or q["redirect_uri"] != f.get("redirect_uri"):
                return h.answer(400, {"error": "invalid_grant"})
            refresh, scope = "r-" + secrets.token_hex(12), q["scope"]
            self.refresh.add(refresh)
        elif f.get("refresh_token") in self.refresh:
            refresh, scope = None, ""
        else:
            return h.answer(400, {"error": "invalid_grant"})
        a = "a-" + secrets.token_hex(12)
        self.access.add(a)
        return h.answer(200, {"access_token": a, "expires_in": 3600, "scope": scope, "token_type": "Bearer", **({"refresh_token": refresh} if refresh else {})})

    def part(self, h, i, data):
        s = self.uploads.get(i)
        if not s:
            return self.error(h, 404, "notFound")
        span = h.headers["Content-Range"]
        if not span.startswith("bytes *"):
            first, last, size = map(int, re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", span).groups())
            if first != len(s["data"]) or last - first + 1 != len(data) or size != s["size"] or (last + 1 < size and len(data) % 262144):
                return self.error(h, 400, "badRequest", "wrong part")
            s["data"] += data
        if len(s["data"]) < s["size"]:
            return h.answer(308, **({"Range": f"bytes=0-{len(s['data']) - 1}"} if s["data"] else {}))
        if not s["video"]:
            vid = secrets.token_urlsafe(8)[:11]
            if self.force_private:
                s["meta"]["status"]["privacyStatus"] = "private"
            s["video"] = self.videos[vid] = dict(id=vid, data=s["data"], **s["meta"])
        if self.lose_answer:                                                  # the video arrived, but the answer is lost
            self.lose_answer = False
            return self.error(h, 503, "backendError")
        return h.answer(200, {k: v for k, v in s["video"].items() if k != "data"})


def start(data_dir, base_url, **more):
    """Returns (website, fake Google, fake R2)."""
    from app import make_app
    from core.config import Config
    google, r2 = FakeGoogle(), FakeR2()
    for s in (google, r2):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    cfg = Config(PRACTICE="1", DATA_DIR=data_dir, BASE_URL=base_url, R2_ENDPOINT=r2.url, R2_ACCOUNT_ID="", GOOGLE_AUTH_URL=google.url + "/o/oauth2/auth",
                 GOOGLE_TOKEN_URL=google.url + "/token", GOOGLE_REVOKE_URL=google.url + "/revoke", WATCH_URL=google.url + "/watch/", YOUTUBE_API_URL=google.url + "/youtube/v3",
                 YOUTUBE_UPLOAD_URL=google.url + "/upload/youtube/v3", **{**KEYS, **more})
    return make_app(cfg), google, r2


if __name__ == "__main__":
    import shutil

    from run import serve
    folder = os.path.join(HERE, "practice_data")
    shutil.rmtree(folder, ignore_errors=True)                                 # practice always starts empty
    print("Practice mode: YouTube and Cloudflare R2 are imitated. No real video is published.")
    serve(start(folder, "http://localhost:5000", TICK_SECONDS="2", RETRY_SECONDS="5,10,20", CHUNK_KB="256", STATS_SECONDS="20")[0])
