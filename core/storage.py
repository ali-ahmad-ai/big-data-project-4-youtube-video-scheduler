"""Cloudflare R2. It speaks the Amazon S3 protocol, so every request carries a Signature Version 4."""
import hashlib
import hmac
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

import requests

REGION = "auto"


class StorageError(Exception):
    pass


def _hmac(key, text):
    return hmac.new(key, text.encode(), hashlib.sha256).digest()


def presign(method, url, key_id, secret, seconds=900, now=None, region=REGION):
    """A temporary link that allows one method on one file, and nothing else."""
    now = now or datetime.now(timezone.utc)
    stamp, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    u, scope = urlsplit(url), f"{day}/{region}/s3/aws4_request"
    q = {"X-Amz-Algorithm": "AWS4-HMAC-SHA256", "X-Amz-Credential": f"{key_id}/{scope}", "X-Amz-Date": stamp,
         "X-Amz-Expires": str(seconds), "X-Amz-SignedHeaders": "host"}
    query = "&".join(f"{quote(k, safe='')}={quote(v, safe='')}" for k, v in sorted(q.items()))
    request = "\n".join([method, u.path, query, f"host:{u.netloc}\n", "host", "UNSIGNED-PAYLOAD"])
    text = "\n".join(["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(request.encode()).hexdigest()])
    k = _hmac(_hmac(_hmac(_hmac(("AWS4" + secret).encode(), day), region), "s3"), "aws4_request")
    return f"{url}?{query}&X-Amz-Signature={hmac.new(k, text.encode(), hashlib.sha256).hexdigest()}"


class R2:
    def __init__(self, cfg):
        self.cfg = cfg

    def link(self, key, method="GET", seconds=900):
        c = self.cfg
        return presign(method, f"{c.r2_url}/{c.bucket}/{quote(key)}", c.r2_key, c.r2_secret, seconds)

    def _call(self, method, key, **kw):
        try:
            r = requests.request(method, self.link(key, method), timeout=(10, 300), **kw)
        except requests.RequestException as e:
            raise StorageError(f"Cloudflare R2 could not be reached ({type(e).__name__}).") from None
        if r.status_code >= 300:
            raise StorageError(f"Cloudflare R2 answered with error {r.status_code}. Check the R2 keys and the bucket name.")
        return r

    def put(self, key, data, mime):
        self._call("PUT", key, data=data, headers={"Content-Type": mime})

    def get(self, key, first=None, last=None):
        return self._call("GET", key, headers={} if first is None else {"Range": f"bytes={first}-{last}"}).content

    def delete(self, key):
        if key:
            self._call("DELETE", key)
