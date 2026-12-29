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
local = lambda **d: (datetime.now(ZoneInfo("Asia/Karachi")) + timedelta(**d)).strftime("%Y-%m-%dT%H:%M")   # noqa: E731

with sync_playwright() as pw:
    b = pw.chromium.launch(args=["--host-resolver-rules=MAP localhost 127.0.0.1"])
    ctx = b.new_context(viewport=dict(width=1100, height=800), device_scale_factor=1.5, timezone_id="Asia/Karachi")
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
    for n, (d, title) in enumerate([(dict(days=1, hours=2), "Clay mug: how it is made"), (dict(days=3), "Eid gift idea: clay mug"), (dict(days=5, hours=1), "Clay mug from every angle")]):
        go("/videos/1")
        p.fill("[name=title]", title)
        p.click("text=Save details")
        p.fill("[name=at]", local(**d))
        p.click("button:text-is('Schedule')")
    p.goto(first)
    expect(p.locator("#live .st")).to_have_text("successful", timeout=80000)    # the page changes by itself
    p.wait_for_timeout(500)
    shot("08_published")
    assert google.videos and next(iter(google.videos.values()))["data"] == open(f"{S}/mug_video.webm", "rb").read()

    go("/dashboard")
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
    shot("10_dashboard")

    phone = b.new_context(viewport=dict(width=390, height=800), device_scale_factor=2, storage_state=ctx.storage_state()).new_page()
    for u, n in (("/dashboard", "11_phone"), ("/videos/1", ""), ("/projects/1", ""), ("/accounts", ""), ("/videos", ""), ("/projects", ""), ("/", ""), ("/settings", "")):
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
