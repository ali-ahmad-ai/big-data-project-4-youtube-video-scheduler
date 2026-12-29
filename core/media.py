"""Checks for uploaded files and for the text that goes to YouTube."""
import io
import re

from PIL import Image, ImageOps, UnidentifiedImageError

ANGLES = ["Front", "Back", "Left side", "Right side", "Top", "Bottom", "Detail", "In use"]
VISIBILITY = ["public", "unlisted", "private"]
Image.MAX_IMAGE_PIXELS = 60_000_000


def video_type(head):
    """Look at the first bytes, because a file name can lie."""
    if head[4:8] == b"ftyp":
        return "video/quicktime" if head[8:12] == b"qt  " else "video/mp4"
    if head[:4] == b"\x1aE\xdf\xa3":
        return "video/webm"
    return None


def clean_image(data, thumbnail=False):
    """Open the picture and save it again as JPEG. This also removes hidden data such as GPS."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                back = Image.new("RGBA", im.size, "white")
                im = Image.alpha_composite(back, im)
            im = im.convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return None
    if thumbnail:                                                            # YouTube wants 1280 x 720, under 2 MB
        im = ImageOps.pad(im, (1280, 720), color=im.resize((1, 1)).getpixel((0, 0)))
    else:
        im.thumbnail((2000, 2000))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=88)
    return out.getvalue()


def guess_angle(filename, used):
    name = re.sub(r"[^a-z]+", " ", filename.lower())
    for a in ANGLES:
        if re.search(rf"\b{a.split()[0].lower()}\b", name) and a != "In use":
            return a
    return next((a for a in ANGLES if a not in used), "Detail")


def suggest(p):
    """Title, description and tags made from the product details."""
    title = " | ".join(x for x in (p["name"], p["brand"]) if x)[:100]
    lines = [p["details"], f"Price: {p['price']}" if p["price"] else "", f"Order here: {p['link']}" if p["link"] else ""]
    words = [p["name"], p["brand"], p["category"]] + [w for w in re.findall(r"\w+", p["name"].lower()) if len(w) > 3]
    tags = list(dict.fromkeys(w.strip().replace(",", " ") for w in words if w.strip()))
    return dict(title=re.sub("[<>]", "", title), description=re.sub("[<>]", "", "\n\n".join(x for x in lines if x)), tags=", ".join(tags))


def video_brief(p, angles):
    """A ready text for an outside AI video tool. The user can copy it together with the images."""
    who = f"{p['name']} by {p['brand']}" if p["brand"] else p["name"]
    shots = ", then ".join(a.lower() for a in angles) or "front, then side, then a close detail"
    return "\n".join(x for x in [
        f"Make a 20-second product video for {who}. Use only the attached product images and do not change the product.",
        f"Show these views in order: {shots}. Use slow camera moves and soft daylight on a plain background.",
        f"Facts to show as short text: {p['details']}" if p["details"] else "",
        f"End with the product name{' and the price ' + p['price'] if p['price'] else ''}.", "Format: 16:9, 1080p, MP4."] if x)


def check_text(title, description, tags):
    """YouTube's own limits. Finding a mistake now is better than a failed upload later."""
    if not title.strip():
        return "Write a title."
    if len(title) > 100:
        return "The title can have 100 characters at most."
    if len(description.encode()) > 5000:
        return "The description is too long. The limit is 5,000 bytes."
    if re.search("[<>]", title + description):
        return "YouTube does not allow the signs < and > in the title or description."
    parts = [t.strip() for t in tags.split(",") if t.strip()]
    if sum(len(t) + (2 if " " in t else 0) for t in parts) + max(len(parts) - 1, 0) > 500:
        return "The tags are too long. The limit is 500 characters."
    return None
