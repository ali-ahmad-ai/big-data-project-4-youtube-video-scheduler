"""The background scheduler. It looks for videos whose time has come and publishes them.

scheduled -> pending -> successful or failed.  While a video is pending, next_try is a lease:
if the program stops in the middle, the lease runs out and the upload continues where it stopped.
"""
import threading
import time
import traceback

from cryptography.fernet import Fernet

from .db import DB
from .storage import R2, StorageError
from .youtube import Permanent, Reconnect, SessionLost, Temporary, YouTube

LEASE = 900


class LostLease(Exception):
    """Another worker has taken over this video."""


class Scheduler:
    def __init__(self, cfg):
        self.cfg, self.r2, self.yt, self.box = cfg, R2(cfg), YouTube(cfg), Fernet(cfg.token_key)
        self.stop = threading.Event()

    # --- tokens are stored encrypted ---
    def lock(self, text):
        return self.box.encrypt(text.encode()).decode()

    def access(self, db, ch, force=False):
        if not force and ch["expires"] > time.time() + 120:
            return self.box.decrypt(ch["access"].encode()).decode()
        t = self.yt.new_access(self.box.decrypt(ch["refresh"].encode()).decode())
        db.run("UPDATE channels SET access=?, expires=?, ok=1 WHERE id=?", self.lock(t["access_token"]), int(time.time() + t["expires_in"]), ch["id"])
        return t["access_token"]

    # --- choose the next video ---
    def claim(self, db):
        """The change is one SQL statement, so two workers can never take the same video."""
        now = time.time()
        rows = db.all("""UPDATE posts SET status='pending', attempts=attempts+1, next_try=? WHERE id=(
            SELECT id FROM posts WHERE (status='scheduled' AND publish_at<=?) OR (status='pending' AND next_try<=?)
            ORDER BY publish_at LIMIT 1) AND ((status='scheduled' AND publish_at<=?) OR (status='pending' AND next_try<=?)) RETURNING *""",
                      now + LEASE, now, now, now, now)
        return rows[0] if rows else None

    def _set(self, db, post, **v):
        """Only the worker that holds the lease may write."""
        done = db.run(f"UPDATE posts SET {','.join(k + '=?' for k in v)} WHERE id=? AND attempts=? AND status='pending'", *v.values(), post["id"], post["attempts"])
        if not done:
            raise LostLease()

    # --- publish one video ---
    def publish(self, db, post):
        limit = len(self.cfg.waits) + 1
        if post["attempts"] > limit:
            return self._fail(db, post, f"Stopped after {limit} tries.")
        try:
            late = time.time() - post["publish_at"]
            db.note(post["id"], f"Upload started (try {post['attempts']} of {limit})." + (f" It is {late / 60:.0f} minutes late." if post["attempts"] == 1 and late > 120 else ""))
            self._upload(db, post)
        except LostLease:
            pass
        except (Temporary, StorageError) as e:
            wait = getattr(e, "wait", None)
            if post["attempts"] >= limit and wait is None:
                return self._fail(db, post, f"{e} Stopped after {limit} tries.")
            pause = wait or self.cfg.waits[min(post["attempts"], len(self.cfg.waits)) - 1]
            # waiting for a new daily limit does not use up a try
            v = dict(next_try=time.time() + pause, message=str(e))
            if wait:
                v["attempts"] = post["attempts"] - 1
            self._quiet(db, post, **v)
            db.note(post["id"], f"{e} Next try in {pause / 60:.0f} minutes." if pause >= 60 else f"{e} Next try in {pause:.0f} seconds.")
        except Reconnect as e:
            db.run("UPDATE channels SET ok=0 WHERE id=?", post["channel_id"])
            self._fail(db, post, str(e))
        except Permanent as e:
            self._fail(db, post, str(e))
        except Exception:                                                    # never leave a video without a status
            traceback.print_exc()
            self._fail(db, post, "Unexpected error. See the program log.")

    def _quiet(self, db, post, **v):
        try:
            self._set(db, post, **v)
        except LostLease:
            pass

    def _fail(self, db, post, text):
        self._quiet(db, post, status="failed", message=text, finished=int(time.time()))
        db.note(post["id"], "Failed. " + text)

    def _upload(self, db, post):
        video = db.one("SELECT * FROM videos WHERE id=?", post["video_id"])
        ch = db.one("SELECT * FROM channels WHERE id=?", post["channel_id"])
        if ch is None:
            raise Permanent("The YouTube channel is not connected any more. Choose a channel again.")
        access, size, session, done, item = self.access(db, ch), video["size"], post["session"], 0, None
        if post["youtube_id"]:                                               # stopped after the upload but before the end
            return self._finish(db, post, video, access, post["youtube_id"], post["message"])
        if session:                                                          # an earlier try got this far
            try:
                done, item = self.yt.send_part(access, session, None, 0, size)
                db.note(post["id"], "The earlier upload was already complete." if item else f"Continuing at {done / size:.0%}.")
            except SessionLost:
                session, done = "", 0
        if not session:
            try:
                session = self.yt.start(access, post, video)
            except Reconnect:                                                # the short-lived key may have ended early
                access = self.access(db, ch, force=True)
                session = self.yt.start(access, post, video)
            self._set(db, post, session=session, next_try=time.time() + LEASE)
        while item is None:
            part = self.r2.get(video["key"], done, min(done + self.cfg.chunk, size) - 1)
            try:
                done, item = self.yt.send_part(access, session, part, done, size)
            except SessionLost:
                self._set(db, post, session="")
                raise Temporary("YouTube closed the upload.") from None
            self._set(db, post, progress=int(100 * done / size), next_try=time.time() + LEASE)
        real = item.get("status", {}).get("privacyStatus", post["visibility"])
        note = "" if real == post["visibility"] else f"YouTube set the visibility to {real} instead of {post['visibility']}."
        self._set(db, post, youtube_id=item["id"], actual_visibility=real, message=note, progress=100, session="", finished=int(time.time()))
        db.note(post["id"], "The video is on YouTube. " + note)
        self._finish(db, post, video, access, item["id"], note)

    def _finish(self, db, post, video, access, youtube_id, note):
        if video["thumb"]:
            try:
                self.yt.set_thumbnail(access, youtube_id, self.r2.get(video["thumb"]))
                db.note(post["id"], "The thumbnail was added.")
            except (Temporary, Permanent, StorageError) as e:                # the video itself is fine
                if not isinstance(e, Permanent) and post["attempts"] <= len(self.cfg.waits):
                    raise                                                    # only the thumbnail is tried again
                note = (note + f" The thumbnail was not added: {e}").strip()
                db.note(post["id"], f"The thumbnail was not added: {e}")
        self._set(db, post, status="successful", message=note)

    # --- the loop ---
    def run_due(self):
        db, n = DB(self.cfg.db), 0
        try:
            while not self.stop.is_set() and (post := self.claim(db)):
                self.publish(db, post)
                n += 1
        finally:
            db.close()
        return n

    def loop(self, job, pause):
        while not self.stop.wait(pause()):
            try:
                job()
            except Exception:
                traceback.print_exc()

    def start(self):
        """Several workers, so a long upload does not delay the next video."""
        jobs = [(self.run_due, lambda: self.cfg.tick)] * self.cfg.workers + [(self.read_numbers, lambda: self.cfg.stats_every)]
        for job, pause in jobs:
            threading.Thread(target=self.loop, args=(job, pause), daemon=True, name="scheduler").start()
        return self

    # --- results from YouTube ---
    def read_numbers(self, user_id=None):
        """Reads views, likes and comments of the published videos. Returns the number of videos."""
        db, n = DB(self.cfg.db), 0
        try:
            for ch in db.all("SELECT * FROM channels WHERE ok=1 AND (? IS NULL OR user_id=?)", user_id, user_id):
                rows = db.all("SELECT id, youtube_id FROM posts WHERE channel_id=? AND status='successful' ORDER BY id DESC LIMIT 200", ch["id"])
                try:
                    access = self.access(db, ch) if rows else None
                    for i in range(0, len(rows), 50):
                        part = rows[i:i + 50]
                        found = self.yt.numbers(access, [r["youtube_id"] for r in part])
                        for r in part:
                            v = found.get(r["youtube_id"])
                            if v:
                                s = v.get("statistics", {})
                                db.run("UPDATE posts SET views=?, likes=?, comments=?, actual_visibility=? WHERE id=?", *(int(s[k]) if k in s else None for k in ("viewCount", "likeCount", "commentCount")),
                                       v["status"]["privacyStatus"], r["id"])
                                n += 1
                            else:
                                db.run("UPDATE posts SET message='This video is not on YouTube any more.' WHERE id=?", r["id"])
                except Reconnect:
                    db.run("UPDATE channels SET ok=0 WHERE id=?", ch["id"])
                except (Temporary, Permanent):
                    continue                                                 # the next round tries again
        finally:
            db.close()
        return n
