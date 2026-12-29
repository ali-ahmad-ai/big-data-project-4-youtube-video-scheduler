"""Settings. They come from the environment or from the .env file."""
import json
import os
import secrets

from cryptography.fernet import Fernet

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read_env_file(path):
    out = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.split("=", 1)
                    out[k.strip()] = v.strip().strip('"')
    return out


class Config:
    def __init__(self, **given):
        env = {**read_env_file(os.path.join(HERE, ".env")), **os.environ, **given}
        g = lambda k, d="": env.get(k) or d                                   # noqa: E731
        self.practice = str(g("PRACTICE")) == "1"
        self.data_dir = g("DATA_DIR", os.path.join(HERE, "data"))
        os.makedirs(self.data_dir, exist_ok=True)
        self.db = os.path.join(self.data_dir, "app.db")
        self.base_url = g("BASE_URL", "http://localhost:5000").rstrip("/")
        self.google_id, self.google_secret = g("GOOGLE_CLIENT_ID"), g("GOOGLE_CLIENT_SECRET")
        self.auth_url = g("GOOGLE_AUTH_URL", "https://accounts.google.com/o/oauth2/v2/auth")
        self.token_url = g("GOOGLE_TOKEN_URL", "https://oauth2.googleapis.com/token")
        self.revoke_url = g("GOOGLE_REVOKE_URL", "https://oauth2.googleapis.com/revoke")
        self.api_url = g("YOUTUBE_API_URL", "https://www.googleapis.com/youtube/v3")
        self.upload_url = g("YOUTUBE_UPLOAD_URL", "https://www.googleapis.com/upload/youtube/v3")
        self.watch_url = g("WATCH_URL", "https://youtu.be/")
        self.r2_key, self.r2_secret, self.bucket = g("R2_ACCESS_KEY_ID"), g("R2_SECRET_ACCESS_KEY"), g("R2_BUCKET")
        account = g("R2_ACCOUNT_ID")
        self.r2_url = g("R2_ENDPOINT", f"https://{account}.r2.cloudflarestorage.com" if account else "").rstrip("/")
        self.max_video = int(g("MAX_VIDEO_MB", 500)) * 1024 * 1024
        self.tick = float(g("TICK_SECONDS", 10))                              # how often the scheduler looks
        self.chunk = int(g("CHUNK_KB", 8192)) * 1024                          # must be a multiple of 256 KB
        self.waits = [float(x) for x in str(g("RETRY_SECONDS", "60,300,900,3600")).split(",")]
        self.workers = int(g("WORKERS", 3))                                   # videos that can be published at the same time
        self.stats_every = float(g("STATS_SECONDS", 900))                     # how often views and likes are read
        keys = self._keys()
        self.app_secret, self.token_key = g("APP_SECRET", keys["app"]), g("TOKEN_KEY", keys["token"])

    def _keys(self):
        """Random keys, made once and kept outside the repository."""
        path = os.path.join(self.data_dir, "keys.json")
        if not os.path.exists(path):
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"app": secrets.token_hex(32), "token": Fernet.generate_key().decode()}, f)
            os.chmod(path, 0o600)
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    @property
    def missing(self):
        out = []
        if not (self.google_id and self.google_secret):
            out.append("Google (YouTube) keys")
        if not (self.r2_url and self.r2_key and self.r2_secret and self.bucket):
            out.append("Cloudflare R2 keys")
        return out
