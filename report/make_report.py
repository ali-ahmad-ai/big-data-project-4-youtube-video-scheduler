"""Build Project_Report.docx from the screenshots and the test log."""
import os
import re

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = "https://github.com/ali-ahmad-ai/big-data-project-4-youtube-video-scheduler"
with open(os.path.join(HERE, "report", "tests.txt"), encoding="utf-8") as f:
    passed = int(re.search(r"=+ (\d+) passed in", f.read())[1])             # stops here if a test failed

doc = Document()
s = doc.sections[0]
s.page_width, s.page_height = Inches(8.27), Inches(11.69)
s.left_margin = s.right_margin = s.top_margin = s.bottom_margin = Inches(1)
for style, size in [("Normal", 11), ("Title", 24), ("Heading 1", 15), ("Heading 2", 12)]:
    f = doc.styles[style].font
    f.name, f.size, f.color.rgb = "Calibri", Pt(size), RGBColor(0x14, 0x21, 0x3D)
    rf = doc.styles[style].element.get_or_add_rPr().get_or_add_rFonts()
    for a in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
        rf.attrib.pop(qn("w:" + a), None)
doc.styles["Normal"].paragraph_format.space_after = Pt(8)
FIG = [0]
para, h = doc.add_paragraph, doc.add_heading


def points(*items, style="List Bullet"):
    for t in items:
        para(t, style)


def link(label, url):
    q = para(label)
    q.paragraph_format.space_after = Pt(3)
    a = OxmlElement("w:hyperlink")
    a.set(qn("r:id"), doc.part.relate_to(url, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink", is_external=True))
    run = q.add_run(url)
    run.font.color.rgb, run.underline, run.font.size = RGBColor(0x1F, 0x4F, 0xD8), True, Pt(10)
    a.append(run._r)
    q._p.append(a)


def table(head, rows, widths):
    t = doc.add_table(rows=0, cols=len(head), style="Table Grid")
    t.autofit = False
    for c, w in zip(t.columns, widths):
        c.width = Inches(w)
    for n, row in enumerate([head] + rows):
        cells = t.add_row().cells
        for i, v in enumerate(row):
            cells[i].width = Inches(widths[i])
            q = cells[i].paragraphs[0]
            q.paragraph_format.space_after = q.paragraph_format.space_before = Pt(2)
            q.paragraph_format.keep_with_next = n < min(len(rows), 3)
            run = q.add_run(str(v))
            run.font.size, run.bold = Pt(10), n == 0
            if n == 0:
                sh = OxmlElement("w:shd")
                for k, val in (("val", "clear"), ("color", "auto"), ("fill", "E3EAFD")):
                    sh.set(qn("w:" + k), val)
                cells[i]._tc.get_or_add_tcPr().append(sh)
        pr = t.rows[-1]._tr.get_or_add_trPr()
        pr.append(OxmlElement("w:cantSplit"))
        if n == 0:
            pr.append(OxmlElement("w:tblHeader"))
    para().paragraph_format.space_after = Pt(2)


def picture(name, caption, width=5.4):
    q = para()
    q.paragraph_format.keep_with_next = True
    q.add_run().add_picture(os.path.join(HERE, "screenshots", name + ".png"), width=Inches(width))
    FIG[0] += 1
    r = para(f"Figure {FIG[0]}. {caption}").runs[0]
    r.italic, r.font.size = True, Pt(10)


def pair(a, b, caption, width):
    q = para()
    q.paragraph_format.keep_with_next = True
    for name in (a, b):
        q.add_run().add_picture(os.path.join(HERE, "screenshots", name + ".png"), width=Inches(width))
        q.add_run("   ")
    FIG[0] += 1
    r = para(f"Figure {FIG[0]}. {caption}").runs[0]
    r.italic, r.font.size = True, Pt(10)


para("Product Video Scheduler", "Title")
para("Project 4: Automated Product Video Scheduling and YouTube Publishing Platform")
para("Name: Ali Ahmad     Roll no.: F2023376095     Date: 29 December 2026")
link("Code: ", REPO)
link("Demo video: ", "https://ali-ahmad-ai.github.io/big-data-project-4-youtube-video-scheduler/")

h("1. Summary")
para("Small brands often make product videos but upload each one to YouTube by hand. This project is a website that does the upload for them. A user adds product images, "
     "uploads a finished video, connects a YouTube channel and chooses a date and time, or plans several videos in one step. A background scheduler then publishes the video with its title, description, tags, thumbnail and visibility.")
para(f"All six parts of the brief are built. {passed} automated tests and one complete run in a real browser passed. These checks use practice servers that imitate YouTube and Cloudflare R2, "
     "so no video was published on the real YouTube for this report. Real use needs private keys from Google and Cloudflare, which are entered once as described in SETUP.md.")
h("Requirements checklist", 2)
table(["Requirement in the brief", "How it is done", "Section"], [
    ["1. Website: register, log in, manage projects", "User accounts and one project for each product", "3"],
    ["1. Product images from different angles", "Several images at once, each with an angle such as Front or Top", "3"],
    ["1. Product details, titles, descriptions", "Entered once and used to fill in every new video", "3"],
    ["2. YouTube Data API and Google OAuth 2.0", "Sign-in on Google's own page with permission to upload", "4"],
    ["2. Secure management of tokens", "Tokens are encrypted, renewed automatically and deleted on disconnect", "4"],
    ["3. Videos from outside tools, Cloudflare R2", "MP4, MOV and WebM files in a private R2 bucket", "5"],
    ["3. Preview, manage and organise videos", "Player, search, status filter, edit and delete", "5"],
    ["4. Date and time, background scheduling", "Scheduler checks every 10 seconds in the user's time zone", "6"],
    ["5. Automatic publishing with all details", "Title, description, tags, thumbnail and visibility", "7"],
    ["5. Video link and publishing status", "Shown on the dashboard and on the status page", "7"],
    ["6. Dashboard", "All four statuses, links, edit and delete", "8"]], [2.55, 3.05, 0.65])

h("More than the brief asks for", 2)
points("A calendar in which a scheduled video is dragged to another day.", "A series: several videos planned in one step, for example one every two days.",
       "Views, likes and comments of the published videos, read from YouTube.", "A preview of the YouTube entry, and a ready text for outside AI video tools.",
       "Three uploads at the same time, so a long video does not delay the next one.")

h("2. Design")
picture("00_design", "Parts of the system. The three boxes on the right are outside services.", 6.1)
para("The website and the scheduler are two parts of one Python program. They share a SQLite database. The files themselves are never kept in the database. They are stored in Cloudflare R2.")
table(["Part", "Technology"], [["Website", "Python, Flask, HTML, CSS and JavaScript"], ["Database", "SQLite with seven tables: users, projects, images, videos, channels, posts, history"],
                               ["File storage", "Cloudflare R2 through its S3 interface, signed with AWS Signature Version 4"], ["Publishing", "YouTube Data API v3 with resumable upload"],
                               ["Security", "Hashed passwords, encrypted tokens, protected forms, private file links"]], [1.4, 4.85])

h("3. Website, projects and images")
para("A new user registers with an e-mail address, a password and a time zone. After that, the user creates a project for each product and uploads images of it. The website suggests the angle from the file name, "
     "and the user can change it. All images can be downloaded as one ZIP file, ready for an outside video tool. A ready text for AI video tools can be copied. It is written from the product details and the list of angles.")
picture("05_project", "A project with four product images, before the video upload.", 3.5)

h("4. YouTube connection")
points("The user presses Connect and gives permission on Google's own page. The website never sees the Google password.",
       "Google sends back a one-time code. The website exchanges it for tokens. A state value and PKCE protect this step.",
       "The access token works for about one hour. The scheduler gets a new one from the refresh token without the user.",
       "Both tokens are encrypted before they are saved. Disconnect cancels the permission at Google and deletes the tokens.", style="List Number")
picture("04_channel", "A connected channel in practice mode.", 3.3)

h("5. Video upload and storage")
para("The video is made in any outside tool, as the brief explains. The website checks the first bytes of the file, because a file name can be wrong, and then stores the video in R2. The bucket is private. "
     "For a preview, the website creates a link that stops working after 15 minutes. The title, description, tags and thumbnail are filled in from the product details and the front image. A preview shows how the entry will look on YouTube and changes while the user types.")
picture("06_video", "Preview, schedule, YouTube details and thumbnail of one video.", 4.2)

h("6. Automated scheduling")
para("The user chooses the time in the local time zone. It is stored in universal time (UTC), so it stays correct if the user changes the time zone later. The scheduler runs in the background and looks for due videos. "
     "The user can close the browser, but the program itself must be running. If it was off at the chosen time, it publishes the video when it starts again.")
table(["Status", "Meaning"], [["Scheduled", "Waiting for the chosen time. It can still be edited or deleted."], ["Pending", "The upload is running or waits for the next try."],
                              ["Successful", "The video is on YouTube and the link is shown."], ["Failed", "A person must fix something. The reason is shown."]], [1.4, 4.85])

h("Series and calendar", 2)
para("On the Videos page, the user can choose several videos, a start time and a step such as every day or every two days. Each video keeps its own title and thumbnail. "
     "The step is counted in local time, so 6 PM stays 6 PM even when the clocks change. The calendar shows the whole month. A scheduled video can be dragged to another day, and dates in the past are refused.")
picture("13_series", "Three videos planned in one step, one every two days.", 4.2)
picture("14_calendar", "The calendar after one video was dragged from Wednesday to Thursday.", 4.0)

h("7. Automatic publishing")
para("The scheduler reads the video from R2 in parts of 8 MB and sends each part to YouTube. This keeps the memory use low and makes the upload reliable:")
points("If the connection breaks, the upload continues from the last part that YouTube received.",
       "After a short problem the scheduler tries again after 1, 5, 15 and 60 minutes. It stops after five tries.",
       "If the daily API limit is used up, it waits until the limit is reset at midnight Pacific time.",
       "One database command takes a video from the list, so the three upload workers never publish the same video twice.",
       "If the computer stops in the middle, another run takes over after 15 minutes and asks YouTube how much has arrived.")
picture("08_published", "A video that was published at the chosen time without any click.", 4.1)
picture("09_retry", "History of an upload with a planned error. It continued where it stopped.", 2.5)

h("8. Dashboard")
para("The dashboard counts the videos by status, shows the next seven days and lists every video with its channel, time, status and link. It updates by itself every three seconds. Scheduled videos can be edited, deleted or published now.")
para("It also shows the time left until the next video, the views and likes read from YouTube, and how much of the free limits is used. If a channel has lost its permission, a warning appears before the next video fails. In practice mode, the numbers of views and likes are invented.")
picture("10_dashboard", "Dashboard with scheduled, pending, successful and failed videos.", 5.2)
pair("11_phone", "15_phone_calendar", "The dashboard and the calendar on a phone.", 1.95)

h("9. Testing")
para(f"There are {passed} automated tests. They run the real program against two practice servers. The R2 server checks every signature, and the YouTube server checks the tokens, the upload parts and their order. "
     "The signature code also gives the same result as the example that Amazon publishes. Some of the most important tests:")
table(["Test", "Result"], [["Six workers look for four due videos at the same time", "Four uploads, none twice"], ["An error in the second part of an upload", "Continues, the file arrives complete"],
                           ["YouTube receives the video but its answer is lost", "No second copy is published"], ["The program stops during an upload", "Finished by the next run"],
                           ["Another user opens the project, video or status page", "Page does not exist"], ["The permission at Google has ended", "Failed, with a request to connect again"],
                           ["Three slow uploads are due at the same time", "All three run together"], ["Views and likes, also for a video deleted on YouTube", "Read correctly, a note is shown"], ["Wrong form values, very large numbers, Urdu letters", "A clear message, never a crash"]], [3.9, 2.35])
para("A second check uses the website in a real browser from registration to the published video. It schedules a video for the next minute, waits and compares the published file with the original. They were identical. The same run plans the series and drags a video in the calendar.")
picture("12_tests", "Output of the automated tests.", 3.7)

h("Faults found while testing", 2)
para("After the first version, the website was tested with wrong and unusual input. These faults were found and corrected, and each one now has its own test:")
table(["Fault in the first version", "Correction"], [["Urdu letters in a hidden form value caused a server error", "The request is refused with a clear message"], ["Very large numbers in an address caused a server error", "The page does not exist"],
                                                    ["One long upload delayed every other video", "Three uploads run at the same time"], ["A lost permission was noticed only when a video failed", "The dashboard warns earlier"],
                                                    ["A video already on YouTube could be scheduled again after an error", "Only the missing step can be repeated"]], [3.4, 2.85])

h("10. Limitations")
points("The project was tested with practice servers. The first upload with real keys still has to be done, best with the visibility private.",
       "While the Google app is in testing mode, Google ends the permission after 7 days. SETUP.md explains how to avoid this.",
       "YouTube allows 100 uploads a day for one API project by default. R2 is free up to 10 GB of storage a month.",
       "Custom thumbnails need a YouTube channel with a verified phone number.",
       "The program must run all the time, on a computer that stays on or on a server. The website is not hosted on a public address yet. The demo link shows a recording.",
       "There is no password reset by e-mail.")
h("11. Conclusion")
para("The platform connects video management, cloud storage, scheduling and YouTube publishing in one place. After the user chooses a time, no manual step is left. Possible next steps are public hosting and e-mail messages after publishing.")
h("How to run it", 2)
para("Run pip install -r requirements.txt and then python practice.py to try everything without keys. For real publishing, follow SETUP.md and run python run.py. Then open http://localhost:5000.")
h("AI use", 2)
para("This project was built with the help of an AI assistant (Claude), including the code, the tests, the sample images and this report.")

foot = s.footer.paragraphs[0]
foot.alignment = WD_ALIGN_PARAGRAPH.CENTER
for kind, text in (("begin", None), (None, "PAGE"), ("end", None)):
    el = OxmlElement("w:fldChar" if kind else "w:instrText")
    if kind:
        el.set(qn("w:fldCharType"), kind)
    else:
        el.text = text
    foot.add_run()._r.append(el)
doc.save(os.path.join(HERE, "Project_Report.docx"))
print("Saved Project_Report.docx")
