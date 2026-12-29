"""Product Video Scheduler: the website.   Start it with:  python run.py"""
import functools
import io
import os
import re
import secrets
import time
import zipfile
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, available_timezones

from flask import Flask, abort, flash, g, jsonify, redirect, render_template, request, send_file, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from core import media
from core.config import Config
from core.db import DB
from core.scheduler import Scheduler
from core.storage import StorageError
from core.youtube import Permanent, Temporary

STATUSES = ["scheduled", "pending", "successful", "failed"]
ZONES = sorted(z for z in available_timezones() if "/" in z and not z.startswith(("Etc/", "posix", "right")))
JOINED = """SELECT p.*, v.filename, v.project_id, v.thumb, pr.name AS project, pr.user_id FROM posts p
            JOIN videos v ON v.id=p.video_id JOIN projects pr ON pr.id=v.project_id WHERE pr.user_id=?"""


FREE_STORAGE, DAY_LIMIT = 10 * 10 ** 9, 100                                  # Cloudflare R2 and YouTube Data API
STEPS = {"0": "at the same time", "1": "every day", "2": "every 2 days", "3": "every 3 days", "7": "every week"}


def same(a, b):
    """Compares secrets in constant time. Encoding first, because Urdu letters would stop the comparison."""
    return secrets.compare_digest(a.encode(), b.encode())


def number(text):
    """A row number from a form. Everything else becomes 0, which never exists."""
    return int(text) if re.fullmatch(r"[0-9]{1,15}", text or "") else 0


def make_app(cfg=None):
    cfg = cfg or Config()
    app = Flask(__name__)
    app.secret_key = cfg.app_secret
    app.config.update(MAX_CONTENT_LENGTH=cfg.max_video + 2 ** 20, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      SESSION_COOKIE_SECURE=cfg.base_url.startswith("https"), PERMANENT_SESSION_LIFETIME=timedelta(days=7))
    DB(cfg.db).create().close()
    sch = Scheduler(cfg)
    app.cfg, app.scheduler, r2 = cfg, sch, sch.r2
    misses = {}                                                               # wrong passwords per e-mail address

    # --- every request ---
    @app.before_request
    def prepare():
        g.db, g.user = DB(cfg.db), None
        if session.get("uid"):
            g.user = g.db.one("SELECT * FROM users WHERE id=?", session["uid"])
        session.setdefault("csrf", secrets.token_hex(16))
        if request.method == "POST":
            sent = request.headers.get("X-CSRF") or request.form.get("csrf", "")
            if not same(sent, session["csrf"]):
                abort(400, "This page is too old. Go back, reload it and try again.")

    @app.teardown_request
    def close(_):
        if "db" in g:
            g.db.close()

    @app.after_request
    def headers(r):
        r.headers["Content-Security-Policy"] = (f"default-src 'self'; img-src 'self' data: blob: {cfg.r2_url}; media-src 'self' blob: {cfg.r2_url}; "
                                                "frame-ancestors 'none'; base-uri 'none'; form-action 'self' " + cfg.auth_url.split("/o/")[0])
        r.headers["X-Content-Type-Options"], r.headers["Referrer-Policy"] = "nosniff", "same-origin"
        return r

    @app.context_processor
    def shared():
        return dict(user=g.get("user"), csrf=session.get("csrf"), practice=cfg.practice, missing=cfg.missing, statuses=STATUSES,
                    angles=media.ANGLES, visibility=media.VISIBILITY, youtube_site=cfg.watch_url)

    @app.template_filter("when")
    def when(ts, form="%a %d %b %Y, %I:%M %p"):
        return datetime.fromtimestamp(ts, ZoneInfo(g.user["timezone"])).strftime(form).replace(" 0", " ").removeprefix("0" if "%p" in form else "")

    @app.template_filter("size")
    def size(n):
        return f"{n / 2 ** 20:.1f} MB" if n >= 2 ** 20 else f"{-(-n // 1024)} KB"

    def member(f):
        @functools.wraps(f)
        def inner(*a, **k):
            return f(*a, **k) if g.user else redirect(url_for("login"))
        return inner

    def mine(sql, *a):
        """Returns the row only if it belongs to this user. Otherwise the page does not exist."""
        a = [x if x < 2 ** 62 else 0 for x in a]
        row = g.db.one(sql, *a, g.user["id"])
        return row or abort(404)

    project_of = lambda i: mine("SELECT * FROM projects WHERE id=? AND user_id=?", i)                                      # noqa: E731
    video_of = lambda i: mine("SELECT v.*, p.name AS project FROM videos v JOIN projects p ON p.id=v.project_id WHERE v.id=? AND p.user_id=?", i)  # noqa: E731
    image_of = lambda i: mine("SELECT i.* FROM images i JOIN projects p ON p.id=i.project_id WHERE i.id=? AND p.user_id=?", i)  # noqa: E731
    post_of = lambda i: g.db.one(JOINED + " AND p.id=?", g.user["id"], min(i, 2 ** 62)) or abort(404)                        # noqa: E731
    channel_of = lambda: g.db.one("SELECT * FROM channels WHERE id=? AND user_id=? AND ok=1", number(request.form.get("channel")), g.user["id"])  # noqa: E731
    field = lambda k, n=200: request.form.get(k, "").strip()[:n]                                                            # noqa: E731

    def to_utc(text):
        """The time typed by the user is in the user's own time zone."""
        try:
            return int(datetime.strptime(text, "%Y-%m-%dT%H:%M").replace(tzinfo=ZoneInfo(g.user["timezone"])).timestamp())
        except (ValueError, OverflowError):
            return None

    def fail(text, where):
        flash(text, "bad")
        return redirect(where)

    def remove_files(keys):
        for k in keys:
            try:
                r2.delete(k)
            except StorageError:
                app.logger.warning("could not delete %s", k)

    # --- accounts of the website ---
    @app.route("/")
    def home():
        return redirect(url_for("dashboard")) if g.user else render_template("home.html")

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if request.method == "POST":
            name, email, pw, zone = field("name", 80), field("email"), request.form.get("password", ""), field("timezone")
            problem = ("Write your name." if not name else "Write a correct e-mail address." if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)
                       else "The password needs at least 8 characters." if len(pw) < 8 else "The two passwords are different." if pw != request.form.get("again")
                       else "Choose a time zone." if zone not in ZONES else "This e-mail address already has an account." if g.db.one("SELECT 1 FROM users WHERE email=?", email) else None)
            if not problem:
                uid = g.db.add("users", name=name, email=email, password=generate_password_hash(pw), timezone=zone, created=int(time.time()))
                enter(uid)
                return redirect(url_for("dashboard"))
            flash(problem, "bad")
        return render_template("account.html", new=True, zones=ZONES)

    def enter(uid):
        session.clear()                                                       # a new session after every sign-in
        session.update(uid=uid, csrf=secrets.token_hex(16))
        session.permanent = True

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            email, now = field("email").lower(), time.time()
            misses[email] = [t for t in misses.get(email, []) if now - t < 900]
            if len(misses[email]) >= 5:
                return fail("Too many wrong passwords. Try again in 15 minutes.", url_for("login"))
            u = g.db.one("SELECT * FROM users WHERE email=?", email)
            if u and check_password_hash(u["password"], request.form.get("password", "")):
                misses.pop(email, None)
                enter(u["id"])
                return redirect(url_for("dashboard"))
            misses[email].append(now)
            flash("The e-mail address or password is wrong.", "bad")
        return render_template("account.html", new=False, zones=ZONES)

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("home"))

    # --- dashboard ---
    @app.route("/dashboard")
    @member
    def dashboard():
        chosen = request.args.get("status")
        posts = g.db.all(JOINED + " ORDER BY p.publish_at DESC", g.user["id"])
        count = {s: sum(p["status"] == s for p in posts) for s in STATUSES}
        rows = [p for p in posts if p["status"] == chosen] if chosen in STATUSES else posts
        today = datetime.now(ZoneInfo(g.user["timezone"])).date()
        days = [today + timedelta(days=i) for i in range(7)]
        week = [(d, sorted((p for p in posts if datetime.fromtimestamp(p["publish_at"], ZoneInfo(g.user["timezone"])).date() == d), key=lambda p: p["publish_at"])) for d in days]
        done = lambda t: g.db.one(t, g.user["id"])[0]                         # noqa: E731
        steps = [("Connect a YouTube channel", url_for("accounts"), done("SELECT count(*) FROM channels WHERE user_id=?")),
                 ("Create a project and add product images", url_for("projects"), done("SELECT count(*) FROM images i JOIN projects p ON p.id=i.project_id WHERE p.user_id=?")),
                 ("Upload a product video", url_for("projects"), done("SELECT count(*) FROM videos v JOIN projects p ON p.id=v.project_id WHERE p.user_id=?")),
                 ("Choose a date and time", url_for("videos"), len(posts))]
        now = int(time.time())
        soon = min((p for p in posts if p["status"] == "scheduled"), key=lambda p: p["publish_at"], default=None)
        done_posts = [p for p in posts if p["status"] == "successful"]
        total = {k: sum(p[k] or 0 for p in done_posts) for k in ("views", "likes", "comments")}
        midnight = datetime.now(ZoneInfo("America/Los_Angeles")).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        limits = [("Storage", "GB", done("""SELECT coalesce(sum(size), 0) FROM (SELECT v.size FROM videos v JOIN projects p ON p.id=v.project_id WHERE p.user_id=?1
                   UNION ALL SELECT i.size FROM images i JOIN projects p ON p.id=i.project_id WHERE p.user_id=?1)"""), FREE_STORAGE),
                  ("Uploads today", "", g.db.one("SELECT count(*) FROM posts WHERE youtube_id<>'' AND finished>=?", midnight)[0], DAY_LIMIT)]
        news = g.db.all("""SELECT h.at, h.text, h.post_id, p.title, p.status FROM history h JOIN posts p ON p.id=h.post_id JOIN videos v ON v.id=p.video_id
                        JOIN projects pr ON pr.id=v.project_id WHERE pr.user_id=? ORDER BY h.id DESC LIMIT 5""", g.user["id"])
        lost = g.db.all("SELECT c.title, (SELECT count(*) FROM posts WHERE channel_id=c.id AND status='scheduled') AS n FROM channels c WHERE user_id=? AND ok=0", g.user["id"])
        return render_template("dashboard.html", rows=rows, count=count, chosen=chosen, week=week, steps=steps, stamp=stamp(posts), soon=soon, now=now, total=total, limits=limits, news=news, lost=lost,
                               best=sorted((p for p in done_posts if p["views"]), key=lambda p: -p["views"])[:5])

    def stamp(posts):
        return "|".join(f"{p['id']}{p['status']}{p['progress']}{p['views'] or ''}" for p in posts)

    @app.route("/api/status")
    @member
    def api_status():
        """The dashboard asks here every few seconds, so it changes without a reload by hand."""
        posts = g.db.all(JOINED + " ORDER BY p.publish_at DESC", g.user["id"])
        return jsonify(stamp=stamp(posts), posts=[{k: p[k] for k in ("id", "title", "status", "progress", "publish_at", "youtube_id", "message", "views")} for p in posts])

    # --- projects and product images ---
    @app.route("/projects", methods=["GET", "POST"])
    @member
    def projects():
        if request.method == "POST":
            v = project_form()
            if not v["name"]:
                return fail("Write the product name.", url_for("projects"))
            return redirect(url_for("project", i=g.db.add("projects", user_id=g.user["id"], created=int(time.time()), **v)))
        rows = g.db.all("""SELECT p.*, (SELECT id FROM images WHERE project_id=p.id ORDER BY id LIMIT 1) AS cover, (SELECT count(*) FROM images WHERE project_id=p.id) AS n_images,
                        (SELECT count(*) FROM videos WHERE project_id=p.id) AS n_videos FROM projects p WHERE user_id=? ORDER BY id DESC""", g.user["id"])
        return render_template("projects.html", rows=rows)

    def project_form():
        link = field("link", 300)
        return dict(name=field("name", 90), brand=field("brand", 60), category=field("category", 60), price=field("price", 40),
                    link=link if link.startswith(("http://", "https://")) else "", details=field("details", 3000))

    @app.route("/projects/<int:i>", methods=["GET", "POST"])
    @member
    def project(i):
        p = project_of(i)
        if request.method == "POST":
            v = project_form()
            if not v["name"]:
                return fail("Write the product name.", url_for("project", i=i))
            g.db.run(f"UPDATE projects SET {','.join(k + '=?' for k in v)} WHERE id=?", *v.values(), i)
            flash("The product details were saved.", "ok")
            return redirect(url_for("project", i=i))
        images = sorted(g.db.all("SELECT * FROM images WHERE project_id=?", i), key=lambda m: (media.ANGLES.index(m["angle"]), m["id"]))
        videos_ = g.db.all("SELECT v.*, (SELECT count(*) FROM posts WHERE video_id=v.id) AS n FROM videos v WHERE project_id=? ORDER BY id DESC", i)
        return render_template("project.html", p=p, images=images, videos=videos_, max_mb=cfg.max_video // 2 ** 20,
                               left=[a for a in media.ANGLES if a not in {m["angle"] for m in images}], script=media.video_brief(p, [m["angle"] for m in images]))

    def busy(sql, *a):
        return g.db.one("SELECT 1 FROM posts p JOIN videos v ON v.id=p.video_id WHERE p.status='pending' AND " + sql, *a)

    @app.post("/projects/<int:i>/delete")
    @member
    def project_delete(i):
        project_of(i)
        if busy("v.project_id=?", i):
            return fail("A video of this project is being uploaded to YouTube. Wait until it is finished.", url_for("project", i=i))
        keys = [r["key"] for r in g.db.all("SELECT key FROM images WHERE project_id=?", i)]
        keys += [k for r in g.db.all("SELECT key, thumb FROM videos WHERE project_id=?", i) for k in r]
        g.db.run("DELETE FROM projects WHERE id=?", i)
        remove_files(keys)
        flash("The project was deleted. Videos that are already on YouTube stay there.", "ok")
        return redirect(url_for("projects"))

    @app.post("/projects/<int:i>/images")
    @member
    def image_add(i):
        project_of(i)
        used, bad, n = [r["angle"] for r in g.db.all("SELECT angle FROM images WHERE project_id=?", i)], [], 0
        for f in request.files.getlist("images")[:20]:
            jpeg = media.clean_image(f.read(20 * 2 ** 20)) if f.filename else None
            if jpeg is None:
                bad.append(f.filename or "no file")
                continue
            key, angle = f"u{g.user['id']}/p{i}/{secrets.token_hex(8)}.jpg", media.guess_angle(f.filename, used)
            try:
                r2.put(key, jpeg, "image/jpeg")
            except StorageError as e:
                return fail(str(e), url_for("project", i=i))
            g.db.add("images", project_id=i, angle=angle, key=key, size=len(jpeg))
            used.append(angle)
            n += 1
        if n:
            flash(f"{n} image{'s' if n > 1 else ''} saved. Check the angle under each one.", "ok")
        if bad:
            flash("Not a picture that can be opened: " + ", ".join(bad), "bad")
        return redirect(url_for("project", i=i))

    @app.post("/images/<int:i>")
    @member
    def image_change(i):
        m = image_of(i)
        if request.form.get("do") == "delete":
            g.db.run("DELETE FROM images WHERE id=?", i)
            remove_files([m["key"]])
        elif request.form.get("angle") in media.ANGLES:
            g.db.run("UPDATE images SET angle=? WHERE id=?", request.form["angle"], i)
        return redirect(url_for("project", i=m["project_id"]))

    @app.route("/projects/<int:i>/images.zip")
    @member
    def image_zip(i):
        """All product images in one file, ready for a video tool outside this website."""
        p, box = project_of(i), io.BytesIO()
        try:
            with zipfile.ZipFile(box, "w") as z:
                for n, m in enumerate(g.db.all("SELECT * FROM images WHERE project_id=? ORDER BY id", i), 1):
                    z.writestr(f"{n:02d}_{m['angle'].replace(' ', '_').lower()}.jpg", r2.get(m["key"]))
        except StorageError as e:
            return fail(str(e), url_for("project", i=i))
        box.seek(0)
        return send_file(box, "application/zip", True, re.sub(r"\W+", "_", p["name"]) + "_images.zip")

    @app.route("/file/<kind>/<int:i>")
    @member
    def file(kind, i):
        """Sends the browser to a private R2 link that stops working after 15 minutes."""
        key = {"image": lambda: image_of(i)["key"], "video": lambda: video_of(i)["key"], "thumb": lambda: video_of(i)["thumb"]}.get(kind, lambda: "")()
        r = redirect(r2.link(key)) if key else abort(404)
        r.headers["Cache-Control"] = "private, max-age=600"
        return r

    # --- videos ---
    @app.post("/projects/<int:i>/videos")
    @member
    def video_add(i):
        p, f, back = project_of(i), request.files.get("video"), url_for("project", i=i)
        answer = lambda text: (jsonify(error=text), 400) if request.headers.get("X-CSRF") else fail(text, back)             # noqa: E731
        if not f or not f.filename:
            return answer("Choose a video file.")
        mime = media.video_type(f.stream.read(16))
        size_ = f.stream.seek(0, os.SEEK_END)
        f.stream.seek(0)
        if not mime:
            return answer("This is not an MP4, MOV or WebM video.")
        if size_ > cfg.max_video:
            return answer(f"The video is larger than {cfg.max_video // 2 ** 20} MB.")
        key = f"u{g.user['id']}/p{i}/{secrets.token_hex(8)}.{ {'video/mp4': 'mp4', 'video/webm': 'webm'}.get(mime, 'mov') }"
        try:
            r2.put(key, f.stream, mime)
            thumb, front = "", g.db.one("SELECT key FROM images WHERE project_id=? ORDER BY angle<>'Front', id LIMIT 1", i)
            if front:                                                         # first thumbnail: the front picture
                thumb = key.rsplit(".", 1)[0] + "_thumb.jpg"
                r2.put(thumb, media.clean_image(r2.get(front["key"]), True), "image/jpeg")
        except StorageError as e:
            return answer(str(e))
        vid = g.db.add("videos", project_id=i, filename=os.path.basename(f.filename)[:120], key=key, mime=mime, size=size_, thumb=thumb, created=int(time.time()), **media.suggest(p))
        flash("The video is stored in Cloudflare R2. The title, description, tags and thumbnail were filled in for you.", "ok")
        return jsonify(next=url_for("video", i=vid)) if request.headers.get("X-CSRF") else redirect(url_for("video", i=vid))

    @app.route("/videos")
    @member
    def videos():
        q, state = request.args.get("q", "").strip(), request.args.get("state", "")
        rows = g.db.all("""SELECT v.*, p.name AS project, (SELECT group_concat(DISTINCT status) FROM posts WHERE video_id=v.id) AS states
                        FROM videos v JOIN projects p ON p.id=v.project_id WHERE p.user_id=? AND (v.title || ' ' || p.name || ' ' || v.filename) LIKE ? ORDER BY v.id DESC""", g.user["id"], f"%{q}%")
        if state == "new":
            rows = [v for v in rows if not v["states"]]
        elif state in STATUSES:
            rows = [v for v in rows if state in (v["states"] or "").split(",")]
        soon = datetime.now(ZoneInfo(g.user["timezone"])) + timedelta(days=1)
        return render_template("videos.html", rows=rows, q=q, state=state, steps=STEPS, soon=soon.strftime("%Y-%m-%dT18:00"), channels=g.db.all("SELECT * FROM channels WHERE user_id=? AND ok=1", g.user["id"]))

    @app.route("/videos/<int:i>", methods=["GET", "POST"])
    @member
    def video(i):
        v = video_of(i)
        if request.method == "POST":
            t = text_form()
            problem = media.check_text(t["title"], t["description"], t["tags"])
            if problem:
                return fail(problem, url_for("video", i=i))
            g.db.run("UPDATE videos SET title=?, description=?, tags=?, visibility=?, kids=?, ai=? WHERE id=?", *t.values(), int("kids" in request.form), int("ai" in request.form), i)
            flash("The video details were saved.", "ok")
            return redirect(url_for("video", i=i))
        soon = datetime.now(ZoneInfo(g.user["timezone"])) + timedelta(hours=1)
        return render_template("video.html", v=v, posts=g.db.all("SELECT * FROM posts WHERE video_id=? ORDER BY publish_at DESC", i), soon=soon.strftime("%Y-%m-%dT%H:00"),
                               channels=g.db.all("SELECT * FROM channels WHERE user_id=? AND ok=1", g.user["id"]), images=g.db.all("SELECT * FROM images WHERE project_id=?", v["project_id"]))

    def text_form():
        vis = field("visibility")
        return dict(title=field("title"), description=request.form.get("description", "").strip().replace("\r\n", "\n"), tags=field("tags", 700),
                    visibility=vis if vis in media.VISIBILITY else "private")

    @app.post("/videos/<int:i>/thumbnail")
    @member
    def thumbnail(i):
        v, f = video_of(i), request.files.get("picture")
        try:
            if f and f.filename:
                data = f.read(20 * 2 ** 20)
            else:
                m = image_of(number(request.form.get("image")))
                data = r2.get(m["key"])
            jpeg = media.clean_image(data, True)
            if jpeg is None:
                return fail("This picture cannot be opened.", url_for("video", i=i))
            key = f"{v['key'].rsplit('.', 1)[0]}_thumb_{secrets.token_hex(3)}.jpg"
            r2.put(key, jpeg, "image/jpeg")
        except StorageError as e:
            return fail(str(e), url_for("video", i=i))
        g.db.run("UPDATE videos SET thumb=? WHERE id=?", key, i)
        remove_files([v["thumb"]])
        flash("The thumbnail was changed.", "ok")
        return redirect(url_for("video", i=i))

    @app.post("/videos/<int:i>/delete")
    @member
    def video_delete(i):
        v = video_of(i)
        if busy("v.id=?", i):
            return fail("This video is being uploaded to YouTube. Wait until it is finished.", url_for("video", i=i))
        g.db.run("DELETE FROM videos WHERE id=?", i)
        remove_files([v["key"], v["thumb"]])
        flash("The video and its schedule were deleted here. Copies on YouTube stay there.", "ok")
        return redirect(url_for("project", i=v["project_id"]))

    # --- schedule ---
    def plan(v, ch, at, text=None):
        pid = g.db.add("posts", video_id=v["id"], channel_id=ch["id"], channel_title=ch["title"], title=v["title"], description=v["description"], tags=v["tags"], visibility=v["visibility"],
                       publish_at=at, created=int(time.time()))
        g.db.note(pid, text or f"Scheduled for {when(at)}.")
        return pid

    @app.post("/videos/series")
    @member
    def series():
        """Plan several videos in one step, for example one every day at 6 PM."""
        back, ch, step = url_for("videos"), channel_of(), request.form.get("step", "1")
        rows = [video_of(number(x)) for x in dict.fromkeys(request.form.getlist("video"))][:50][::-1]
        first = to_utc(field("at"))
        if not rows or not ch or step not in STEPS or first is None or first <= time.time():
            return fail("Choose at least one video." if not rows else "Choose a YouTube channel." if not ch else "Choose a start time in the future.", back)
        for v in rows:
            problem = media.check_text(v["title"], v["description"], v["tags"])
            if problem:
                return fail(f"{v['title'] or v['filename']}: {problem}", back)
        start = datetime.strptime(field("at"), "%Y-%m-%dT%H:%M")               # days are added to the local time, so 6 PM stays 6 PM
        for n, v in enumerate(rows):
            plan(v, ch, to_utc((start + timedelta(days=n * int(step))).strftime("%Y-%m-%dT%H:%M")))
        flash(f"{len(rows)} videos are planned, {STEPS[step]}, from {when(first)}.", "ok")
        return redirect(url_for("calendar", month=field("at")[:7]))

    @app.route("/calendar")
    @member
    def calendar():
        zone = ZoneInfo(g.user["timezone"])
        today = datetime.now(zone).date()
        try:
            first = datetime.strptime(request.args.get("month", ""), "%Y-%m").date()
            first = first if 2000 <= first.year <= 2200 else today.replace(day=1)
        except ValueError:
            first = today.replace(day=1)
        begin, after = first - timedelta(days=first.weekday()), (first + timedelta(days=32)).replace(day=1)
        days = [begin + timedelta(days=n) for n in range(((after - begin).days + 6) // 7 * 7)]
        posts = g.db.all(JOINED + " ORDER BY p.publish_at", g.user["id"])
        by_day = {}
        for p in posts:
            by_day.setdefault(datetime.fromtimestamp(p["publish_at"], zone).date(), []).append(p)
        return render_template("calendar.html", days=[(d, by_day.get(d, [])) for d in days], first=first, today=today, before=(first - timedelta(days=1)).strftime("%Y-%m"),
                               after=after.strftime("%Y-%m"), stamp=stamp(posts))

    @app.post("/posts/<int:i>/move")
    @member
    def post_move(i):
        """The calendar sends the new day. The time of day stays the same."""
        p = post_of(i)
        at = to_utc(field("day", 10) + "T" + when(p["publish_at"], "%H:%M"))
        if at is None or at <= time.time():
            return jsonify(error="This time is in the past."), 400
        if not g.db.run("UPDATE posts SET publish_at=? WHERE id=? AND status='scheduled'", at, i):
            return jsonify(error="Only scheduled videos can be moved."), 400
        g.db.note(i, f"Moved to {when(at)}.")
        return jsonify(ok=when(at))

    @app.post("/results")
    @member
    def results():
        """Read views and likes now instead of waiting for the next round."""
        if not g.db.one("SELECT 1 FROM posts p JOIN channels c ON c.id=p.channel_id WHERE c.user_id=? AND p.status='successful'", g.user["id"]):
            return fail("There is no published video yet.", url_for("dashboard"))
        n = sch.read_numbers(g.user["id"])
        flash(f"Views and likes of {n} videos were read from YouTube." if n else "YouTube gave no numbers. Try again later.", "ok" if n else "bad")
        return redirect(url_for("dashboard"))

    @app.post("/videos/<int:i>/schedule")
    @member
    def schedule(i):
        v, back = video_of(i), url_for("video", i=i)
        ch = channel_of()
        now = request.form.get("do") == "now"
        at = int(time.time()) if now else to_utc(field("at"))
        problem = ("Connect a YouTube channel first." if not ch else "Choose a date and time." if at is None else "This time is in the past. Choose a later time." if not now and at <= time.time()
                   else media.check_text(v["title"], v["description"], v["tags"]))
        if problem:
            return fail(problem, back)
        pid = plan(v, ch, at, "Publishing was requested for now." if now else None)
        flash("Publishing starts in a few seconds." if now else f"Scheduled for {when(at)}. You can close this website.", "ok")
        return redirect(url_for("post", i=pid))

    @app.route("/posts/<int:i>", methods=["GET", "POST"])
    @member
    def post(i):
        p, back = post_of(i), url_for("post", i=i)
        if request.method == "POST":
            t, at = text_form(), to_utc(field("at"))
            ch = channel_of()
            problem = ("Choose a YouTube channel." if not ch else "Choose a date and time." if at is None else "This time is in the past. Choose a later time." if at <= time.time()
                       else "This video is already on YouTube. Press Try again to finish it." if p["youtube_id"]
                       else media.check_text(t["title"], t["description"], t["tags"]))
            if problem:
                return fail(problem, back)
            # the status is checked again inside the UPDATE, because the scheduler may have started in the meantime
            n = g.db.run("""UPDATE posts SET title=?, description=?, tags=?, visibility=?, channel_id=?, channel_title=?, publish_at=?, status='scheduled', attempts=0, progress=0,
                         session='', message='', finished=NULL WHERE id=? AND youtube_id='' AND status IN ('scheduled','failed')""", *t.values(), ch["id"], ch["title"], at, i)
            if not n:
                return fail("The upload has already started, so it cannot be changed.", back)
            g.db.note(i, f"Changed. Scheduled for {when(at)}.")
            flash(f"Saved. Scheduled for {when(at)}.", "ok")
            return redirect(back)
        soon = max(p["publish_at"], int(time.time()) + 3600)
        return render_template("post.html", p=p, history=g.db.all("SELECT * FROM history WHERE post_id=? ORDER BY id DESC", i), at=when(soon, "%Y-%m-%dT%H:%M"), stamp=stamp([p]),
                               channels=g.db.all("SELECT * FROM channels WHERE user_id=? AND ok=1", g.user["id"]))

    @app.post("/posts/<int:i>/now")
    @member
    def post_now(i):
        """Publish now, or try a failed video again. The saved upload address is kept, so nothing is uploaded twice."""
        post_of(i)
        if g.db.run("UPDATE posts SET status='scheduled', attempts=0, message='', finished=NULL, publish_at=? WHERE id=? AND status IN ('scheduled','failed')", int(time.time()), i):
            g.db.note(i, "Publishing was requested for now.")
        return redirect(url_for("post", i=i))

    @app.post("/posts/<int:i>/delete")
    @member
    def post_delete(i):
        post_of(i)
        if not g.db.run("DELETE FROM posts WHERE id=? AND status<>'pending'", i):
            return fail("The upload is running. Wait until it is finished.", url_for("post", i=i))
        flash("The entry was deleted. A video that is already on YouTube stays there.", "ok")
        return redirect(url_for("dashboard"))

    # --- YouTube accounts ---
    @app.route("/accounts")
    @member
    def accounts():
        return render_template("accounts.html", rows=g.db.all("""SELECT c.*, (SELECT count(*) FROM posts WHERE channel_id=c.id AND status='scheduled') AS n
                               FROM channels c WHERE user_id=?""", g.user["id"]), callback=sch.yt.callback)

    @app.post("/accounts/connect")
    @member
    def connect():
        if not (cfg.google_id and cfg.google_secret):
            return fail("The Google keys are missing. See SETUP.md.", url_for("accounts"))
        session["oauth"] = [secrets.token_urlsafe(24), secrets.token_urlsafe(48)]
        return redirect(sch.yt.sign_in_link(*session["oauth"]))

    @app.route("/oauth/callback")
    @member
    def callback():
        state, verifier = session.pop("oauth", None) or ("", "")
        if not state or not same(state, request.args.get("state", "")):
            return fail("The sign-in could not be checked. Please try again.", url_for("accounts"))
        if request.args.get("error") or not request.args.get("code"):
            return fail("The channel was not connected, because permission was not given.", url_for("accounts"))
        try:
            t = sch.yt.first_tokens(request.args["code"], verifier)
            if "youtube.upload" not in t.get("scope", "") or not t.get("refresh_token"):
                return fail("Permission to upload was not given. Connect again and tick every box.", url_for("accounts"))
            yid, title = sch.yt.channel(t["access_token"])
        except (Temporary, Permanent) as e:
            return fail(str(e), url_for("accounts"))
        v = dict(title=title, refresh=sch.lock(t["refresh_token"]), access=sch.lock(t["access_token"]), expires=int(time.time() + t["expires_in"]), ok=1)
        old = g.db.one("SELECT id FROM channels WHERE user_id=? AND youtube_id=?", g.user["id"], yid)
        if old:
            g.db.run(f"UPDATE channels SET {','.join(k + '=?' for k in v)} WHERE id=?", *v.values(), old["id"])
        else:
            g.db.add("channels", user_id=g.user["id"], youtube_id=yid, **v)
        flash(f"The channel {title} is connected.", "ok")
        return redirect(url_for("accounts"))

    @app.post("/accounts/<int:i>/disconnect")
    @member
    def disconnect(i):
        ch = mine("SELECT * FROM channels WHERE id=? AND user_id=?", i)
        if g.db.one("SELECT 1 FROM posts WHERE channel_id=? AND status='pending'", i):
            return fail("A video is being uploaded to this channel. Wait until it is finished.", url_for("accounts"))
        try:
            sch.yt.revoke(sch.box.decrypt(ch["refresh"].encode()).decode())
        except Temporary:
            flash("Google could not be reached. Remove the access at myaccount.google.com/permissions as well.", "bad")
        g.db.run("DELETE FROM channels WHERE id=?", i)
        flash("The channel was disconnected and its keys were deleted.", "ok")
        return redirect(url_for("accounts"))

    @app.route("/settings", methods=["GET", "POST"])
    @member
    def settings():
        if request.method == "POST":
            if "old" in request.form:
                new = request.form.get("password", "")
                if not check_password_hash(g.user["password"], request.form["old"]):
                    return fail("The current password is wrong.", url_for("settings"))
                if len(new) < 8 or new != request.form.get("again"):
                    return fail("Write the same new password twice, with at least 8 characters.", url_for("settings"))
                g.db.run("UPDATE users SET password=? WHERE id=?", generate_password_hash(new), g.user["id"])
                flash("The password was changed.", "ok")
            elif field("timezone") in ZONES and field("name", 80):
                g.db.run("UPDATE users SET timezone=?, name=? WHERE id=?", field("timezone"), field("name", 80), g.user["id"])
                flash("Saved. Times on the website now use this time zone. Scheduled videos keep their real time.", "ok")
            return redirect(url_for("settings"))
        return render_template("settings.html", zones=ZONES)

    @app.errorhandler(400)
    @app.errorhandler(404)
    @app.errorhandler(413)
    def problem(e):
        text = {404: "This page does not exist.", 413: f"The file is larger than {cfg.max_video // 2 ** 20} MB."}.get(e.code, e.description)
        if request.headers.get("X-CSRF"):
            return jsonify(error=text), e.code
        return render_template("error.html", text=text), e.code

    return app
