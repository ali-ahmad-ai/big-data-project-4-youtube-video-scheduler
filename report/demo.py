"""Record a short film of the whole website for docs/index.html. It runs in practice mode, and every page says so."""
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import practice  # noqa: E402

logging.getLogger("werkzeug").setLevel(logging.ERROR)
S, ZONE, SIZE = os.path.join(HERE, "samples"), ZoneInfo("Asia/Karachi"), dict(width=1280, height=720)
app, google, r2 = practice.start(tempfile.mkdtemp(), "http://localhost:5056", TICK_SECONDS="1", CHUNK_KB="256")
threading.Thread(target=make_server("127.0.0.1", 5056, app, threaded=True).serve_forever, daemon=True).start()
app.scheduler.start()
BAR = """text => { let b = document.getElementById("caption") || document.body.appendChild(Object.assign(document.createElement("div"), {id: "caption"}));
Object.assign(b.style, {position: "fixed", left: "50%", bottom: "22px", transform: "translateX(-50%)", background: "#0d1420", color: "#fff", padding: "12px 24px",
borderRadius: "10px", font: "600 21px system-ui, sans-serif", zIndex: 99, width: "max-content", maxWidth: "88%", textAlign: "center"}); b.textContent = text; }"""

with sync_playwright() as pw:
    b = pw.chromium.launch(args=["--host-resolver-rules=MAP localhost 127.0.0.1"])
    folder = tempfile.mkdtemp()
    ctx = b.new_context(viewport=SIZE, record_video_dir=folder, record_video_size=SIZE, timezone_id="Asia/Karachi")
    p, born, idle = ctx.new_page(), time.time(), []                           # idle: waiting times that are cut from the film
    p.on("dialog", lambda d: d.accept())
    go = lambda u: p.goto("http://localhost:5056" + u)                        # noqa: E731

    def say(text, seconds=3.0):
        p.evaluate(BAR, text)
        p.wait_for_timeout(seconds * 1000)

    def show(selector):
        p.locator(selector).first.evaluate("e => e.scrollIntoView({behavior: 'smooth', block: 'center'})")
        p.wait_for_timeout(700)

    go("/")
    say("Product Video Scheduler: a short tour in practice mode")
    p.click("text=Create an account")
    for k, v in dict(name="Ali Ahmad", email="ali@example.com", password="practice-only-1", again="practice-only-1").items():
        p.fill(f"[name={k}]", v)
    say("1. Create an account and choose the time zone")
    p.click("text=Create account")
    go("/accounts")
    say("2. Connect a YouTube channel with Google OAuth 2.0", 2.5)
    p.click("text=Connect a YouTube channel")
    say("The practice page stands in for Google's permission page")
    p.click("#yes")
    say("The channel is connected. Its tokens are stored encrypted")
    go("/projects")
    for k, v in dict(name="Handmade Clay Mug", brand="Mitti Studio", category="Kitchen", price="Rs. 1,200", details="Handmade clay mug with a blue band. It holds 350 ml.").items():
        p.fill(f"[name={k}]", v)
    say("3. Create a project for the product")
    p.click("text=Create project")
    p.set_input_files("[name=images]", [f"{S}/mug_{a}.jpg" for a in ("front", "left", "right", "top")])
    p.click("text=Upload images")
    expect(p.locator(".shots form")).to_have_count(4)
    say("4. Product images from different angles")
    show("details")
    p.click("summary")
    say("Images and a ready text for any outside video tool")
    for n, title in enumerate(["Handmade Clay Mug | Mitti Studio", "Clay mug: how it is made", "Eid gift idea: clay mug", "Clay mug from every angle"]):
        go("/projects/1")
        p.set_input_files("[name=video]", f"{S}/mug_video.webm")
        p.click("text=Upload video")
        expect(p.locator(".msg.ok")).to_contain_text("stored in Cloudflare R2")
        if n == 0:
            say("5. The finished video goes to R2 storage. Details are filled in")
            p.evaluate("document.querySelector('video').muted = true; document.querySelector('video').play()")
            say("Preview the video and see how it will look on YouTube", 4)
            idle.append([time.time()])
            while datetime.now().second > 25:                                 # the rest of the tour needs about 30 seconds
                p.wait_for_timeout(300)
            idle[-1].append(time.time())
            p.fill("[name=at]", (datetime.now(ZONE) + timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M"))
            show("[name=at]")
            say("6. Choose the date and time: the next minute", 2.5)
            p.click("button:text-is('Schedule')")
            expect(p.locator("#live .st")).to_have_text("scheduled")
            first = p.url
            say("From now on, the scheduler does the work", 2.5)
        else:
            p.fill("[name=title]", title)
            p.click("text=Save details")
            p.click(f".pick button:nth-child({n + 1})")
    go("/videos?state=new")
    for box in p.locator("[name=video]").all():
        box.check()
        p.wait_for_timeout(300)
    p.select_option("[name=step]", "2")
    show(".series")
    say("7. Or plan several videos at once: one every 2 days")
    p.click("text=Schedule chosen videos")
    p.wait_for_load_state("networkidle")
    item = p.locator("[data-id]", has_text="how it is made")
    item.scroll_into_view_if_needed()
    say("8. Drag a video to another day in the calendar", 2)
    day = datetime.strptime(item.evaluate("e => e.closest('[data-day]').dataset.day"), "%Y-%m-%d") + timedelta(days=1)
    item.drag_to(p.locator(f"[data-day='{day:%Y-%m-%d}']"))
    p.wait_for_load_state("networkidle")
    say("Moved. The time of day stays the same", 2.5)
    p.goto(first)
    say("9. Waiting for the chosen time. Nobody clicks anything (wait shortened)", 3)
    idle.append([time.time()])
    end = time.time() + 90
    while p.locator("#live .st").inner_text() != "successful" and time.time() < end:
        p.wait_for_timeout(300)
    idle[-1].append(max(idle[-1][0], time.time() - 1.5))
    expect(p.locator("#live .st")).to_have_text("successful")
    p.evaluate(BAR, "Published automatically, with title, tags, thumbnail and link")
    p.wait_for_timeout(4000)
    go("/dashboard")
    p.click("text=Update now")
    say("10. The dashboard: status, next video, views and likes", 4)
    show(".total")
    say("In practice mode, these numbers are invented", 3)
    show("table")
    say("Practice mode uses the same program code as real publishing", 4)
    ctx.close()
    b.close()
cut = "select='not(" + "+".join(f"between(t,{a - born - 0.5:.2f},{z - born - 0.5:.2f})" for a, z in idle) + ")',setpts=N/FRAME_RATE/TB"
raw = os.path.join(folder, os.listdir(folder)[0])
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "0.5", "-i", raw, "-vf", cut, "-c:v", "libx264", "-crf", "24", "-pix_fmt", "yuv420p", "-movflags", "+faststart", os.path.join(HERE, "docs", "demo.mp4")], check=True)
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-sseof", "-13", "-i", os.path.join(HERE, "docs", "demo.mp4"), "-frames:v", "1", os.path.join(HERE, "docs", "poster.jpg")], check=True)
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", os.path.join(HERE, "docs", "demo.mp4"), "-vf",
                "fps=4,scale=960:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=96[p];[b][p]paletteuse=dither=none:diff_mode=rectangle", os.path.join(HERE, "docs", "demo.gif")], check=True)
print("Saved docs/demo.mp4 and docs/demo.gif")
