# Product Video Scheduler (Big Data Project 4)

A website that stores product images and videos and publishes the videos to YouTube at the time you choose.

![Dashboard](screenshots/10_dashboard.png)

**[Watch the demo video](https://ali-ahmad-ai.github.io/big-data-project-4-youtube-video-scheduler/)**

## Try it now, without any keys

    pip install -r requirements.txt
    python practice.py

Open http://localhost:5000. In practice mode, YouTube and Cloudflare R2 are imitated on your computer.
Every step works, but nothing is published. Sample pictures and a video are in `samples/`.

## Use it with real YouTube and Cloudflare R2

Follow [SETUP.md](SETUP.md) once to get your own keys. Then run `python run.py`.

## What it does

| Part of the brief | Where in the code |
|---|---|
| 1. Website: accounts, projects, product images | `app.py`, `templates/` |
| 2. YouTube connection with Google OAuth 2.0 | `core/youtube.py` |
| 3. Video upload, preview and storage in Cloudflare R2 | `core/storage.py`, `core/media.py` |
| 4. Background scheduler | `core/scheduler.py` |
| 5. Automatic publishing with title, tags, thumbnail and visibility | `core/youtube.py`, `core/scheduler.py` |
| 6. Dashboard: scheduled, pending, successful, failed | `templates/dashboard.html` |

More than the brief asks for: a calendar with drag and drop, several videos planned in one step, views and likes read from YouTube,
a preview of the YouTube entry, a ready text for outside video tools, and three uploads at the same time.

The program must be running at the chosen time. If it was off, it publishes the video when it starts again.

## Tests

    pip install -r requirements-dev.txt
    python -m pytest tests -v

`Project_Report.pdf` explains the design, the tests and the limits.

Built with the help of an AI assistant (Claude).
