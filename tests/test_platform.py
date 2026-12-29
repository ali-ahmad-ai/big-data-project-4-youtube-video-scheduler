"""Automated tests.   python -m pytest tests -v

They use the practice servers, so no key is needed and nothing is published.
"""
import io
import os
import re
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from PIL import Image

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import practice  # noqa: E402
from core import media  # noqa: E402
from core.config import Config  # noqa: E402
from core.db import DB  # noqa: E402
from core.storage import R2, StorageError, presign  # noqa: E402
from core.youtube import seconds_to_quota_reset  # noqa: E402

VIDEO = b"\x00\x00\x00\x18ftypmp42" + os.urandom(700_000)                    # three parts of 256 KB


def picture(size=(900, 1200), color="teal", form="PNG"):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, form)
    return out.getvalue()


class Site:
    """The website with one user, like a person with a browser."""

    def __init__(self, folder):
        self.app, self.google, self.r2 = practice.start(str(folder), "http://localhost:5000", CHUNK_KB="256", RETRY_SECONDS="0,0,0", STATS_SECONDS="0.3")
        self.db, self.c = DB(self.app.cfg.db), self.app.test_client()

    def post(self, url, client=None, **data):
        c = client or self.c
        c.get("/")
        with c.session_transaction() as s:
            data["csrf"] = s["csrf"]
        return c.post(url, data=data, content_type="multipart/form-data", follow_redirects=True)

    def join(self, email="ali@example.com", client=None, zone="Asia/Karachi"):
        return self.post("/register", client, name="Ali", email=email, password="correct horse", again="correct horse", timezone=zone)

    def connect(self):
        r = self.c.post("/accounts/connect", data={"csrf": self.csrf()})
        import requests
        back = requests.get(r.headers["Location"] + "&ok=1", allow_redirects=False).headers["Location"]
        return self.c.get(back.replace("http://localhost:5000", ""), follow_redirects=True)

    def csrf(self):
        with self.c.session_transaction() as s:
            return s["csrf"]

    def video(self):
        self.post("/projects", name="Clay Mug", brand="Mitti", category="Kitchen", price="Rs. 1,200", link="https://example.com/mug", details="Handmade mug.")
        self.post("/projects/1/images", images=[(io.BytesIO(picture()), "mug_front.png"), (io.BytesIO(picture(color="navy")), "mug_back.png")])
        return self.post("/projects/1/videos", video=(io.BytesIO(VIDEO), "mug.mp4"))

    def ready(self):
        self.join()
        self.connect()
        self.video()
        return self

    def schedule(self, minutes=60):
        at = (datetime.now(ZoneInfo("Asia/Karachi")) + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M")
        return self.post("/videos/1/schedule", channel=1, at=at)

    def due(self):
        """Move the planned time into the past, then let the scheduler look once."""
        self.db.run("UPDATE posts SET publish_at=? WHERE status='scheduled'", int(time.time()) - 1)
        return self.app.scheduler.run_due()

    def one(self):
        return self.db.one("SELECT * FROM posts ORDER BY id DESC")


@pytest.fixture
def site(tmp_path):
    return Site(tmp_path)


@pytest.fixture
def ready(site):
    return site.ready()


# 1. Website
def test_register_login_logout(site):
    assert b"Dashboard" in site.join().data
    site.post("/logout")
    assert site.c.get("/dashboard").status_code == 302
    assert b"wrong" in site.post("/login", email="ali@example.com", password="no").data
    assert b"Dashboard" in site.post("/login", email="ALI@example.com", password="correct horse").data


def test_password_is_not_stored_as_text(site):
    site.join()
    assert "correct horse" not in site.db.one("SELECT password FROM users")[0]


def test_five_wrong_passwords_lock_the_login(site):
    site.join()
    site.post("/logout")
    for _ in range(5):
        site.post("/login", email="ali@example.com", password="no")
    assert b"Too many" in site.post("/login", email="ali@example.com", password="correct horse").data


def test_form_without_secret_code_is_refused(site):
    site.join()
    assert site.c.post("/projects", data={"name": "x"}).status_code == 400


def test_other_users_see_nothing(ready):
    ready.schedule()
    other = ready.app.test_client()
    ready.join("eve@example.com", other)
    for url in ("/projects/1", "/projects/1/images.zip", "/videos/1", "/posts/1", "/file/video/1", "/file/image/1", "/file/thumb/1"):
        assert other.get(url).status_code == 404, url
    for url in ("/projects/1/delete", "/videos/1/delete", "/videos/1/schedule", "/posts/1/delete", "/posts/1/now", "/accounts/1/disconnect", "/images/1", "/projects/1/images"):
        assert ready.post(url, other).status_code == 404, url
    assert ready.one()["status"] == "scheduled" and other.get("/api/status").json["posts"] == []


def test_images_from_several_angles(ready):
    rows = ready.db.all("SELECT * FROM images ORDER BY id")
    assert [r["angle"] for r in rows] == ["Front", "Back"] and all(r["key"] in ready.r2.files for r in rows)
    ready.post("/images/2", angle="Detail")
    assert ready.db.one("SELECT angle FROM images WHERE id=2")[0] == "Detail"
    import zipfile
    names = zipfile.ZipFile(io.BytesIO(ready.c.get("/projects/1/images.zip").data)).namelist()
    assert names == ["01_front.jpg", "02_detail.jpg"]


def test_file_that_is_no_image_is_refused(ready):
    assert b"Not a picture" in ready.post("/projects/1/images", images=(io.BytesIO(b"<script>"), "side.png")).data


# 2. YouTube account
def test_connect_channel_and_encrypted_tokens(site):
    site.join()
    assert b"Practice Channel is connected" in site.connect().data
    row = site.db.one("SELECT * FROM channels")
    secret = next(iter(site.google.refresh))
    assert secret not in row["refresh"] and site.app.scheduler.box.decrypt(row["refresh"].encode()).decode() == secret


def test_sign_in_with_wrong_state_is_refused(site):
    site.join()
    site.c.post("/accounts/connect", data={"csrf": site.csrf()})
    assert b"could not be checked" in site.c.get("/oauth/callback?state=wrong&code=x", follow_redirects=True).data
    assert not site.db.one("SELECT 1 FROM channels")


def test_disconnect_deletes_and_revokes(ready):
    ready.post("/accounts/1/disconnect")
    assert not ready.db.one("SELECT 1 FROM channels") and not ready.google.refresh


# 3. Video storage
def test_r2_signature_matches_amazons_example():
    url = presign("GET", "https://examplebucket.s3.amazonaws.com/test.txt", "AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
                  86400, datetime(2013, 5, 24, tzinfo=timezone.utc), "us-east-1")
    assert url.endswith("aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404")


def test_video_is_stored_and_previewed(ready):
    import requests
    v = ready.db.one("SELECT * FROM videos")
    assert ready.r2.files[v["key"]] == (VIDEO, "video/mp4")
    link = ready.c.get("/file/video/1").headers["Location"]
    r = requests.get(link, headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and r.content == VIDEO[:100]
    assert requests.get(link.replace("mp4", "mov")).status_code == 403        # a changed link does not work


def test_text_and_thumbnail_are_filled_in(ready):
    v = ready.db.one("SELECT * FROM videos")
    assert v["title"] == "Clay Mug | Mitti" and "Rs. 1,200" in v["description"] and "Kitchen" in v["tags"]
    assert Image.open(io.BytesIO(ready.r2.files[v["thumb"]][0])).size == (1280, 720)


def test_wrong_video_file_is_refused(ready):
    assert b"not an MP4" in ready.post("/projects/1/videos", video=(io.BytesIO(b"MZ" + b"0" * 99), "virus.mp4")).data


def test_delete_video_also_deletes_it_in_r2(ready):
    key = ready.db.one("SELECT key FROM videos")[0]
    ready.post("/videos/1/delete")
    assert key not in ready.r2.files and not ready.db.one("SELECT 1 FROM videos")


def test_wrong_r2_key_gives_a_clear_error(site):
    site.app.cfg.r2_secret = "wrong"
    with pytest.raises(StorageError, match="Check the R2 keys"):
        R2(site.app.cfg).put("x", b"x", "text/plain")


# 4. Schedule
def test_local_time_is_stored_as_utc(ready):
    ready.post("/videos/1/schedule", channel=1, at="2030-01-15T18:30")
    assert ready.one()["publish_at"] == datetime(2030, 1, 15, 13, 30, tzinfo=timezone.utc).timestamp()     # Pakistan is UTC+5
    assert b"Tue 15 Jan 2030, 6:30 PM" in ready.c.get("/posts/1").data


def test_past_time_is_refused(ready):
    assert b"in the past" in ready.post("/videos/1/schedule", channel=1, at="2020-01-01T10:00").data and not ready.one()


def test_nothing_is_published_before_the_time(ready):
    ready.schedule()
    assert ready.app.scheduler.run_due() == 0 and not ready.google.videos and ready.one()["status"] == "scheduled"


def test_background_loop_publishes_without_a_person(ready):
    ready.schedule()
    ready.db.run("UPDATE posts SET publish_at=?", int(time.time()) + 2)
    ready.app.cfg.tick = 0.2
    ready.app.scheduler.start()
    end = time.time() + 15
    while ready.one()["status"] != "successful" and time.time() < end:
        assert time.time() >= ready.one()["publish_at"] or not ready.google.videos
        time.sleep(0.1)
    ready.app.scheduler.stop.set()
    assert ready.one()["status"] == "successful"


def test_two_workers_never_publish_twice(ready):
    for _ in range(4):
        ready.schedule()
    ready.db.run("UPDATE posts SET publish_at=?", int(time.time()) - 1)
    crew = [threading.Thread(target=ready.app.scheduler.run_due) for _ in range(6)]
    [t.start() for t in crew]
    [t.join() for t in crew]
    assert ready.google.starts == len(ready.google.videos) == 4


# 5. Publishing
def test_video_arrives_with_all_details(ready):
    ready.post("/videos/1", title="Blue mug", description="Line 1\nLine 2", tags="mug, clay pot", visibility="unlisted", ai="on")
    ready.schedule()
    assert ready.due() == 1
    v, p = next(iter(ready.google.videos.values())), ready.one()
    assert v["data"] == VIDEO and v["snippet"]["title"] == "Blue mug" and v["snippet"]["description"] == "Line 1\nLine 2" and v["snippet"]["tags"] == ["mug", "clay pot"]
    assert v["status"] == {"privacyStatus": "unlisted", "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True}
    assert ready.google.thumbs[v["id"]][:2] == b"\xff\xd8"
    assert p["status"] == "successful" and p["youtube_id"] == v["id"] and ("/watch/" + v["id"]).encode() in ready.c.get("/dashboard").data


def test_broken_upload_continues_where_it_stopped(ready):
    ready.schedule()
    ready.google.plan = [None, None, (503, "backendError")]                   # start, part 1, then an error in part 2
    ready.due()
    assert ready.google.starts == 1 and len(ready.google.videos) == 1
    assert next(iter(ready.google.videos.values()))["data"] == VIDEO and ready.one()["attempts"] == 2


def test_lost_answer_does_not_publish_twice(ready):
    ready.schedule()
    ready.google.lose_answer = True
    ready.due()
    assert ready.one()["status"] == "successful" and len(ready.google.videos) == 1


def test_program_stopped_in_the_middle(ready):
    """The computer was switched off after the claim. The lease ends and the upload goes on."""
    ready.schedule()
    ready.db.run("UPDATE posts SET publish_at=1")
    ready.app.scheduler.claim(ready.db)
    assert ready.one()["status"] == "pending" and ready.app.scheduler.run_due() == 0
    ready.db.run("UPDATE posts SET next_try=1")
    ready.app.scheduler.run_due()
    assert ready.one()["status"] == "successful"


def test_stops_after_four_tries_and_can_be_repeated(ready):
    ready.schedule()
    ready.google.plan = [(503, "backendError")] * 4
    ready.due()
    assert ready.one()["status"] == "failed" and "4 tries" in ready.one()["message"]
    ready.post("/posts/1/now")
    ready.app.scheduler.run_due()
    assert ready.one()["status"] == "successful"


def test_r2_problem_is_tried_again(ready):
    ready.schedule()
    ready.r2.down = 1
    ready.due()
    assert ready.one()["status"] == "successful" and ready.one()["attempts"] == 2


def test_daily_limit_waits_for_the_next_day(ready):
    ready.schedule()
    ready.google.plan = [(403, "quotaExceeded")]
    ready.due()
    p = ready.one()
    assert p["status"] == "pending" and p["attempts"] == 0 and 0 < p["next_try"] - time.time() <= 25 * 3600 + 300
    pacific = datetime(2026, 7, 1, 22, 0, tzinfo=ZoneInfo("America/Los_Angeles"))
    assert seconds_to_quota_reset(pacific) == 2 * 3600 + 300


def test_ended_permission_asks_to_connect_again(ready):
    ready.schedule()
    ready.google.refresh.clear()
    ready.db.run("UPDATE channels SET expires=0")
    ready.due()
    assert ready.one()["status"] == "failed" and b"connect again" in ready.c.get("/accounts").data
    ready.connect()
    ready.post("/posts/1/now")
    ready.app.scheduler.run_due()
    assert ready.one()["status"] == "successful"


def test_old_access_token_is_renewed(ready):
    ready.schedule()
    ready.google.access.clear()
    ready.due()
    assert ready.one()["status"] == "successful"


def test_different_visibility_is_reported(ready):
    ready.schedule()
    ready.google.force_private = True
    ready.due()
    assert ready.one()["status"] == "successful" and "private instead of public" in ready.one()["message"]


def test_thumbnail_problem_does_not_fail_the_video(ready):
    ready.schedule()
    ready.google.plan = [None] * 4 + [(403, "forbidden")]
    ready.due()
    assert ready.one()["status"] == "successful" and "thumbnail was not added" in ready.one()["message"]


def test_busy_thumbnail_is_tried_again_without_a_second_video(ready):
    ready.schedule()
    ready.google.plan = [None] * 4 + [(503, "backendError")]
    ready.due()
    assert ready.one()["status"] == "successful" and len(ready.google.videos) == len(ready.google.thumbs) == 1


# 6. Dashboard
def test_edit_and_delete_a_scheduled_video(ready):
    ready.schedule()
    ready.post("/posts/1", title="New title", description="", tags="", visibility="private", channel=1, at="2031-05-01T09:00")
    assert ready.one()["title"] == "New title" and ready.one()["publish_at"] == datetime(2031, 5, 1, 4, tzinfo=timezone.utc).timestamp()
    ready.post("/posts/1/delete")
    assert ready.one() is None


def test_running_upload_cannot_be_changed_or_deleted(ready):
    ready.schedule()
    ready.db.run("UPDATE posts SET status='pending', next_try=9e9")
    assert b"already started" in ready.post("/posts/1", title="x", channel=1, at="2031-05-01T09:00").data
    for url in ("/posts/1/delete", "/videos/1/delete", "/projects/1/delete"):
        ready.post(url)
    assert ready.one()["title"] != "x"


def test_dashboard_counts_every_status(ready):
    for s in ("scheduled", "pending", "successful", "failed"):
        ready.schedule()
        ready.db.run("UPDATE posts SET status=?, next_try=9e9 WHERE id=(SELECT max(id) FROM posts)", s)
    page = ready.c.get("/dashboard").get_data(as_text=True)
    assert [int(x) for x in re.findall(r"<b>(\d+)</b>(?:Scheduled|Pending|Successful|Failed)", page)] == [1, 1, 1, 1]
    assert ready.c.get("/dashboard?status=failed").get_data(as_text=True).count('class="st failed"') == 1


def test_lost_permission_is_shown_before_a_video_fails(ready):
    ready.schedule()
    ready.db.run("UPDATE channels SET ok=0")
    page = ready.c.get("/dashboard").data
    assert b"lost its YouTube permission" in page and b"1 scheduled video cannot" in page


# 7. Calendar, series and results
def test_calendar_shows_the_month_and_moves_a_video(ready):
    ready.post("/videos/1/schedule", channel=1, at="2031-03-10T18:30")
    assert b"March 2031" in ready.c.get("/calendar?month=2031-03").data and b'data-id="1"' in ready.c.get("/calendar?month=2031-03").data
    assert ready.c.post("/posts/1/move", data={"day": "2031-03-20"}, headers={"X-CSRF": ready.csrf()}).status_code == 200
    assert ready.one()["publish_at"] == datetime(2031, 3, 20, 13, 30, tzinfo=timezone.utc).timestamp()
    assert ready.c.post("/posts/1/move", data={"day": "2020-01-01"}, headers={"X-CSRF": ready.csrf()}).status_code == 400
    ready.db.run("UPDATE posts SET status='successful'")
    assert ready.c.post("/posts/1/move", data={"day": "2031-03-25"}, headers={"X-CSRF": ready.csrf()}).status_code == 400
    for month in ("", "abc", "0001-01", "9999-12"):
        assert ready.c.get("/calendar?month=" + month).status_code == 200


def test_series_plans_one_video_every_day_at_the_same_local_time(site):
    site.join(zone="Europe/Berlin")                                           # clocks change on 30 March 2031
    site.connect()
    site.video()
    for _ in range(2):
        site.post("/projects/1/videos", video=(io.BytesIO(VIDEO), "more.mp4"))
    site.post("/videos/series", video=["3", "1", "2", "1"], channel=1, at="2031-03-29T18:00", step="1")
    rows = site.db.all("SELECT * FROM posts ORDER BY publish_at")
    assert len(rows) == 3 and [datetime.fromtimestamp(r["publish_at"], ZoneInfo("Europe/Berlin")).strftime("%d %H:%M") for r in rows] == ["29 18:00", "30 18:00", "31 18:00"]


def test_series_refuses_videos_of_other_users(ready):
    other = ready.app.test_client()
    ready.join("eve@example.com", other)
    assert ready.post("/videos/series", other, video="1", channel=1, at="2031-03-29T18:00", step="1").status_code == 404 and not ready.one()


def test_views_and_likes_come_back_from_youtube(ready):
    ready.schedule()
    ready.due()
    assert b"Views and likes of 1 videos" in ready.post("/results").data
    p = ready.one()
    assert p["views"] == ready.google.videos[p["youtube_id"]]["views"] and p["likes"] is not None
    ready.google.videos.clear()                                               # deleted on YouTube
    ready.app.scheduler.read_numbers()
    assert "not on YouTube any more" in ready.one()["message"]


def test_a_slow_upload_does_not_delay_the_others(ready, monkeypatch):
    for _ in range(3):
        ready.schedule()
    part, busy, most = practice.FakeGoogle.part, [], []

    def slow(self, h, i, data):
        busy.append(i)
        most.append(len(set(busy)))
        time.sleep(0.3)
        try:
            return part(self, h, i, data)
        finally:
            busy.remove(i)
    monkeypatch.setattr(practice.FakeGoogle, "part", slow)
    ready.app.cfg.tick = 0.1
    ready.db.run("UPDATE posts SET publish_at=?", int(time.time()) - 1)
    ready.app.scheduler.start()
    end = time.time() + 20
    while ready.db.one("SELECT count(*) FROM posts WHERE status='successful'")[0] < 3 and time.time() < end:
        time.sleep(0.1)
    ready.app.scheduler.stop.set()
    assert len(ready.google.videos) == 3 and max(most) == 3


def test_a_video_on_youtube_cannot_be_scheduled_a_second_time(ready):
    ready.schedule()
    ready.db.run("UPDATE posts SET status='failed', youtube_id='abc'")        # uploaded, then the permission ended
    page = ready.post("/posts/1", channel=1, at="2031-01-01T10:00", title="New", visibility="public").data
    assert b"already on YouTube" in page and ready.one()["status"] == "failed"


# Text rules and settings
def test_strange_input_never_breaks_a_page(ready):
    bad = "9" * 30
    assert ready.c.post("/projects", data={"csrf": "ڈ", "name": "x"}).status_code == 400
    ready.c.post("/accounts/connect", data={"csrf": ready.csrf()})
    assert ready.c.get("/oauth/callback?state=ڈ&code=x").status_code == 302
    assert ready.post("/videos/1/thumbnail", image="abc").status_code == 404
    for url in ("/videos/", "/posts/", "/projects/", "/file/video/"):
        assert ready.c.get(url + bad).status_code == 404
    for at in ("", "x", "0001-01-01T00:00", "2031-02-30T10:00"):
        assert ready.post("/videos/1/schedule", channel=bad, at=at).status_code == 200 and not ready.one()


def test_change_password(ready):
    assert b"current password is wrong" in ready.post("/settings", old="no", password="new password", again="new password").data
    ready.post("/settings", old="correct horse", password="new password", again="new password")
    ready.post("/logout")
    assert b"Dashboard" in ready.post("/login", email="ali@example.com", password="new password").data


def test_old_database_is_upgraded(tmp_path):
    import sqlite3
    from core.db import SCHEMA
    path = str(tmp_path / "old.db")
    sqlite3.connect(path).executescript(SCHEMA.replace(", views INTEGER, likes INTEGER, comments INTEGER", ""))
    db = DB(path).create()
    assert {"views", "likes", "comments"} <= {r["name"] for r in db.all("PRAGMA table_info(posts)")}


@pytest.mark.parametrize("title,description,tags,good", [("Mug", "", "", True), ("", "", "", False), ("x" * 101, "", "", False), ("a < b", "", "", False),
                                                         ("Mug", "ڈ" * 2501, "", False), ("Mug", "", "ab, " * 200, False)],
                         ids=["good", "no title", "long title", "sign <", "long description", "long tags"])
def test_youtube_text_limits(title, description, tags, good):
    assert (media.check_text(title, description, tags) is None) == good


def test_missing_keys_are_named(tmp_path):
    cfg = Config(DATA_DIR=str(tmp_path), GOOGLE_CLIENT_ID="", GOOGLE_CLIENT_SECRET="", R2_ACCOUNT_ID="", R2_ENDPOINT="")
    assert cfg.missing == ["Google (YouTube) keys", "Cloudflare R2 keys"]
