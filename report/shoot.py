"""Use the whole website in a real browser, check each step and take the pictures for the report."""
import logging
import os
import shutil
import sys
import tempfile
import threading
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import practice  # noqa: E402

logging.getLogger("werkzeug").setLevel(logging.ERROR)
OUT, S = os.path.join(HERE, "screenshots"), os.path.join(HERE, "samples")
shutil.rmtree(OUT, ignore_errors=True)
os.makedirs(OUT)
app, google, r2 = practice.start(tempfile.mkdtemp(), "http://localhost:5055", TICK_SECONDS="1", RETRY_SECONDS="4,4,4", CHUNK_KB="256")
threading.Thread(target=make_server("127.0.0.1", 5055, app, threaded=True).serve_forever, daemon=True).start()
app.scheduler.start()
app_db = practice.DB(app.cfg.db)
local = lambda **d: (datetime.now(ZoneInfo("Asia/Karachi")) + timedelta(**d)).strftime("%Y-%m-%dT%H:%M")   # noqa: E731

with sync_playwright() as pw:
    b = pw.chromium.launch(args=["--host-resolver-rules=MAP localhost 127.0.0.1"])
    ctx = b.new_context(viewport=dict(width=1240, height=860), device_scale_factor=1.5, timezone_id="Asia/Karachi")
    p, errors = ctx.new_page(), []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    p.on("dialog", lambda d: d.accept())
    shot = lambda n, full=True: (p.wait_for_load_state("networkidle"), p.screenshot(path=f"{OUT}/{n}.png", full_page=full))   # noqa: E731
    go = lambda u: p.goto("http://localhost:5055" + u)                        # noqa: E731

    go("/")
    shot("01_start", False)
    p.click("text=Create an account")
    p.fill("[name=name]", "Ali Ahmad")
    p.fill("[name=email]", "ali@example.com")
    p.fill("[name=password]", "practice-only-1")
    p.fill("[name=again]", "practice-only-1")
    shot("02_register", False)
    p.click("text=Create account")
    expect(p.locator("h1")).to_have_text("Dashboard")

    go("/accounts")
    p.click("text=Connect a YouTube channel")
    shot("03_permission", False)
    p.click("#yes")
    expect(p.locator(".msg.ok")).to_contain_text("Practice Channel is connected")
    shot("04_channel", False)

    go("/projects")
    for k, v in dict(name="Handmade Clay Mug", brand="Mitti Studio", category="Kitchen", price="Rs. 1,200", link="https://example.com/clay-mug",
                     details="Handmade clay mug with a blue band. It holds 350 ml.").items():
        p.fill(f"[name={k}]", v)
    p.click("text=Create project")
    p.set_input_files("[name=images]", [f"{S}/mug_{a}.jpg" for a in ("front", "left", "right", "top")])
    p.click("text=Upload images")
    expect(p.locator(".shots form")).to_have_count(4)
    p.set_input_files("[name=video]", f"{S}/mug_video.webm")
    shot("05_project")
    p.click("text=Upload video")
    expect(p.locator(".msg.ok")).to_contain_text("stored in Cloudflare R2")
    while p.evaluate("document.querySelector('video').readyState") < 1:         # the preview really plays from storage
        p.wait_for_timeout(100)
    p.evaluate("document.querySelector('video').currentTime = 2.5")
    p.wait_for_timeout(500)
    shot("06_video")

    # a video for the coming minute: nobody touches it again until it is on YouTube
    p.fill("[name=at]", local(minutes=1))
    p.click("button:text-is('Schedule')")
    expect(p.locator(".st").first).to_have_text("scheduled")
    first = p.url
    shot("07_scheduled")
    # three more videos, planned together: one every 2 days at 6 PM
    for title, front in [("Clay mug: how it is made", 2), ("Eid gift idea: clay mug", 3), ("Clay mug from every angle", 4)]:
        go("/projects/1")
        p.set_input_files("[name=video]", f"{S}/mug_video.webm")
        p.click("text=Upload video")
        expect(p.locator(".msg.ok")).to_contain_text("stored in Cloudflare R2")
        p.fill("[name=title]", title)
        expect(p.locator("[data-show=title]")).to_have_text(title)            # the YouTube preview follows the typing
        p.click("text=Save details")
        p.click(f".pick button:nth-child({front})")
    go("/videos?state=new")
    for box in p.locator("[name=video]").all():
        box.check()
    p.fill("[name=at]", (datetime.now(ZoneInfo("Asia/Karachi")) + timedelta(days=1)).strftime("%Y-%m-%dT18:00"))
    p.select_option("[name=step]", "2")
    shot("13_series")
    p.click("text=Schedule chosen videos")
    expect(p.locator(".msg.ok")).to_contain_text("3 videos are planned, every 2 days")

    # drag one video to the next day in the calendar
    video = app_db.one("SELECT * FROM posts WHERE title='Clay mug: how it is made'")
    day = datetime.fromtimestamp(video["publish_at"], ZoneInfo("Asia/Karachi")) + timedelta(days=1)
    go("/calendar?month=" + (day - timedelta(days=1)).strftime("%Y-%m"))
    p.drag_and_drop(f"[data-id='{video['id']}']", f"[data-day='{day:%Y-%m-%d}']")
    p.wait_for_load_state("networkidle")
    expect(p.locator(f"[data-day='{day:%Y-%m-%d}'] [data-id='{video['id']}']")).to_have_count(1)
    assert app_db.one("SELECT publish_at FROM posts WHERE id=?", video["id"])[0] - video["publish_at"] == 86400
    p.goto(first)
    expect(p.locator("#live .st")).to_have_text("successful", timeout=80000)    # the page changes by itself
    p.wait_for_timeout(500)
    shot("08_published")
    assert google.videos and next(iter(google.videos.values()))["data"] == open(f"{S}/mug_video.webm", "rb").read()

    go("/dashboard")
    p.click("text=Update now")
    expect(p.locator(".msg.ok")).to_contain_text("were read from YouTube")
    p.goto(p.locator("text=Watch on YouTube").get_attribute("href"))
    expect(p.locator("h1")).to_have_text("Handmade Clay Mug | Mitti Studio")

    # one upload with problems, to show the automatic retry, and one that needs a person
    go("/videos/1")
    google.plan = [None, None, (503, "backendError")]
    p.click("text=Publish now")
    expect(p.locator("#live .st")).to_have_text("successful", timeout=30000)
    expect(p.locator(".log")).to_contain_text("Continuing at")
    p.locator(".box", has_text="History").screenshot(path=f"{OUT}/09_retry.png")
    go("/videos/1")
    google.plan = [(400, "uploadLimitExceeded")]
    p.click("text=Publish now")
    expect(p.locator("#live .st")).to_have_text("failed", timeout=30000)
    go("/videos/1")
    google.plan = [None] + [(503, "backendError")]
    app.cfg.waits = [600]
    p.click("text=Publish now")
    expect(p.locator("#live .msg")).to_contain_text("busy", timeout=30000)
    go("/dashboard")
    p.click("text=Update now")
    go("/dashboard")
    p.wait_for_timeout(1200)
    p.set_viewport_size(dict(width=1240, height=1010))
    shot("10_dashboard", False)
    go("/calendar")
    shot("14_calendar", False)

    phone = b.new_context(viewport=dict(width=390, height=800), device_scale_factor=2, storage_state=ctx.storage_state()).new_page()
    for u, n in (("/dashboard", "11_phone"), ("/videos/1", ""), ("/projects/1", ""), ("/accounts", ""), ("/videos", ""), ("/projects", ""), ("/", ""), ("/settings", ""), ("/calendar", "15_phone_calendar")):
        phone.goto("http://localhost:5055" + u)
        wide = phone.evaluate("document.documentElement.scrollWidth")
        assert wide <= 390, (u, wide)
        if n:
            phone.screenshot(path=f"{OUT}/{n}.png")
    d = b.new_page(viewport=dict(width=1000, height=430), device_scale_factor=2)
    d.goto("file://" + os.path.join(HERE, "report", "design.svg"))
    d.screenshot(path=f"{OUT}/00_design.png")
    log = os.path.join(HERE, "report", "tests.txt")
    if os.path.exists(log):
        t = b.new_page(viewport=dict(width=900, height=400), device_scale_factor=1.5)
        t.set_content("<pre style='font:13px/1.45 monospace;background:#14213d;color:#e8eefc;padding:16px;margin:0'></pre>")
        t.locator("pre").evaluate("(e, x) => e.textContent = x", "$ python -m pytest tests -v\n" + open(log, encoding="utf-8").read())
        t.locator("pre").screenshot(path=f"{OUT}/12_tests.png")
    b.close()
    assert not errors, errors
print("The full run in the browser worked. Pictures saved.")
