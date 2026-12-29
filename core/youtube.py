"""Google sign-in (OAuth 2.0) and the YouTube Data API v3."""
import base64
import hashlib
from datetime import datetime, timedelta
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import requests

SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"
CATEGORY = "22"          # People & Blogs


class Temporary(Exception):
    """Try again later. wait = seconds, or None for the normal waiting time."""
    def __init__(self, text, wait=None):
        super().__init__(text)
        self.wait = wait


class Permanent(Exception):
    """Trying again will not help until the user changes something."""


class Reconnect(Permanent):
    """Google no longer accepts the saved permission."""


class SessionLost(Exception):
    """The upload address has expired, so the upload must start again."""


REASONS = {
    "uploadLimitExceeded": "This channel has reached YouTube's upload limit. Try again tomorrow.",
    "youtubeSignupRequired": "This Google account has no YouTube channel yet.",
    "invalidTitle": "YouTube did not accept the title.", "invalidDescription": "YouTube did not accept the description.",
    "invalidTags": "YouTube did not accept the tags.",
    "accessNotConfigured": "The YouTube Data API is not switched on in the Google Cloud project.",
    "insufficientPermissions": "Permission to upload was not given. Connect the account again and tick every box.",
}


def seconds_to_quota_reset(now=None):
    """The daily limit is reset at midnight Pacific time."""
    now = now or datetime.now(ZoneInfo("America/Los_Angeles"))
    return ((now + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0) - now).total_seconds()


class YouTube:
    def __init__(self, cfg):
        self.cfg = cfg

    @property
    def callback(self):
        return self.cfg.base_url + "/oauth/callback"

    # --- sign-in ---
    def sign_in_link(self, state, verifier):
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        return self.cfg.auth_url + "?" + urlencode(dict(
            client_id=self.cfg.google_id, redirect_uri=self.callback, response_type="code", scope=SCOPES, state=state,
            access_type="offline", prompt="consent", code_challenge=challenge, code_challenge_method="S256"))

    def _token(self, **data):
        r = self._send("POST", self.cfg.token_url, data=dict(client_id=self.cfg.google_id, client_secret=self.cfg.google_secret, **data))
        if r.status_code == 200:
            return r.json()
        if r.status_code >= 500 or r.status_code == 429:
            raise Temporary("Google sign-in is not available right now.")
        code = self._json(r).get("error")
        if code == "invalid_grant":
            raise Reconnect("Google has ended the permission for this channel. Connect it again.")
        raise Permanent(f"Google refused the request ({code or r.status_code}). Check the Google keys.")

    def first_tokens(self, code, verifier):
        return self._token(code=code, code_verifier=verifier, grant_type="authorization_code", redirect_uri=self.callback)

    def new_access(self, refresh):
        return self._token(refresh_token=refresh, grant_type="refresh_token")

    def revoke(self, refresh):
        self._send("POST", self.cfg.revoke_url, data={"token": refresh})

    def channel(self, access):
        r = self._send("GET", self.cfg.api_url + "/channels", access, params={"part": "snippet", "mine": "true"})
        self._check(r)
        items = r.json().get("items") or []
        if not items:
            raise Permanent("This Google account has no YouTube channel yet.")
        return items[0]["id"], items[0]["snippet"]["title"]

    # --- upload in parts, so a broken connection does not lose the work ---
    def start(self, access, post, video):
        body = {"snippet": {"title": post["title"], "description": post["description"], "categoryId": CATEGORY},
                "status": {"privacyStatus": post["visibility"], "selfDeclaredMadeForKids": bool(video["kids"]),
                           "containsSyntheticMedia": bool(video["ai"])}}
        tags = [t.strip() for t in post["tags"].split(",") if t.strip()]
        if tags:
            body["snippet"]["tags"] = tags
        r = self._send("POST", self.cfg.upload_url + "/videos", access, json=body, params={"uploadType": "resumable", "part": "snippet,status"},
                       headers={"X-Upload-Content-Type": video["mime"], "X-Upload-Content-Length": str(video["size"])})
        self._check(r)
        return r.headers["Location"]

    def send_part(self, access, session, data, first, size):
        """data = None only asks how much has arrived. Returns (bytes received, finished video or None)."""
        span = f"bytes */{size}" if data is None else f"bytes {first}-{first + len(data) - 1}/{size}"
        r = self._send("PUT", session, access, data=data or b"", headers={"Content-Range": span}, allow_redirects=False)
        if r.status_code == 308:
            got = r.headers.get("Range")
            return (int(got.rsplit("-", 1)[1]) + 1 if got else 0), None
        if r.status_code in (404, 410):
            raise SessionLost()
        self._check(r)
        return size, r.json()

    def set_thumbnail(self, access, video_id, jpeg):
        self._check(self._send("POST", self.cfg.upload_url + "/thumbnails/set", access, params={"videoId": video_id},
                               data=jpeg, headers={"Content-Type": "image/jpeg"}))

    def numbers(self, access, ids):
        """Views, likes, comments and visibility for up to 50 videos. One request costs one unit."""
        r = self._send("GET", self.cfg.api_url + "/videos", access, params={"part": "statistics,status", "id": ",".join(ids)})
        self._check(r)
        return {v["id"]: v for v in r.json().get("items", [])}

    # --- helpers ---
    def _send(self, method, url, access=None, headers=None, **kw):
        headers = dict(headers or {})
        if access:
            headers["Authorization"] = "Bearer " + access
        try:
            return requests.request(method, url, headers=headers, timeout=(10, 300), **kw)
        except requests.RequestException as e:
            raise Temporary(f"The connection to YouTube failed ({type(e).__name__}).") from None

    @staticmethod
    def _json(r):
        try:
            return r.json()
        except ValueError:
            return {}

    def _check(self, r):
        if r.status_code < 300:
            return
        e = self._json(r).get("error")
        e = e if isinstance(e, dict) else {}
        reason = ((e.get("errors") or [{}])[0]).get("reason", "")
        if reason in ("quotaExceeded", "dailyLimitExceeded"):
            raise Temporary("The daily YouTube API limit is used up. The upload continues after the limit is reset.", seconds_to_quota_reset())
        if r.status_code >= 500 or r.status_code in (408, 429) or reason in ("rateLimitExceeded", "userRateLimitExceeded"):
            raise Temporary(f"YouTube is busy (error {r.status_code}).")
        if r.status_code == 401:
            raise Reconnect("Google no longer accepts the permission for this channel. Connect it again.")
        raise Permanent(REASONS.get(reason) or f"YouTube refused the request: {e.get('message') or r.status_code}")
