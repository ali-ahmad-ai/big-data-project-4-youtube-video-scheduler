// Small helpers. The website also works without them, except for the live progress.
const csrf = document.body.dataset.csrf;

document.addEventListener("click", e => {
  const b = e.target.closest("[data-ask]");
  if (b && !confirm(b.dataset.ask)) e.preventDefault();
});
document.querySelectorAll("[data-send]").forEach(s => s.onchange = () => s.form.submit());

// Suggest the time zone of this device on the sign-up page.
const zone = document.querySelector("[data-zone]");
if (zone) {
  const here = Intl.DateTimeFormat().resolvedOptions().timeZone;
  if ([...zone.options].some(o => o.value === here)) zone.value = here;
}

// Video upload with progress.
const form = document.getElementById("upload");
if (form) form.onsubmit = e => {
  e.preventDefault();
  const bar = form.querySelector("progress"), text = form.querySelector("[role=status]"), button = form.querySelector("button");
  const x = new XMLHttpRequest();
  const stop = t => { text.textContent = t; button.disabled = false; bar.hidden = true; };
  x.open("POST", form.action);
  x.setRequestHeader("X-CSRF", csrf);
  x.responseType = "json";
  x.upload.onprogress = p => { bar.value = 100 * p.loaded / p.total; text.textContent = p.loaded < p.total ? Math.round(bar.value) + "%" : "Saving in Cloudflare R2"; };
  x.onload = () => x.status === 200 && x.response ? location.href = x.response.next : stop((x.response && x.response.error) || "The upload failed.");
  x.onerror = () => stop("The connection was lost. Try again.");
  bar.hidden = false; button.disabled = true;
  x.send(new FormData(form));
};

// Copy the text for the video tool.
document.querySelectorAll("[data-copy]").forEach(b => b.onclick = async () => {
  await navigator.clipboard.writeText(document.getElementById(b.dataset.copy).textContent);
  b.textContent = "Copied";
});

// Title and description: count the characters and show them in the YouTube preview.
document.querySelectorAll("[data-count]").forEach(out => {
  const box = out.closest("form").querySelector(`[name=${out.dataset.count}]`), shown = document.querySelector(`[data-show=${out.dataset.count}]`);
  const show = () => {
    const n = out.dataset.count === "title" ? box.value.length : new TextEncoder().encode(box.value).length;
    out.textContent = `${n} of ${out.dataset.max}`;
    if (shown) shown.textContent = box.value;
  };
  box.addEventListener("input", show);
  show();
});

// Time left until the next video.
setInterval(() => document.querySelectorAll("[data-at]").forEach(c => {
  const s = Math.max(0, c.dataset.at - Date.now() / 1000), d = Math.floor(s / 86400), two = x => String(Math.floor(x)).padStart(2, "0");
  c.textContent = s < 1 ? "Starting" : (d ? d + (d > 1 ? " days " : " day ") : "") + two(s % 86400 / 3600) + ":" + two(s % 3600 / 60) + ":" + two(s % 60);
}), 1000);

// Calendar: drag a scheduled video to another day.
let moving = null;
document.addEventListener("dragstart", e => { const s = e.target.closest("[data-id]"); if (s) { moving = s; s.classList.add("moving"); e.dataTransfer.setData("text/plain", s.dataset.id); } });
document.addEventListener("dragend", () => { if (moving) moving.classList.remove("moving"); moving = null; document.querySelectorAll(".over").forEach(d => d.classList.remove("over")); });
document.addEventListener("dragover", e => {
  const day = moving && e.target.closest("[data-day]");
  document.querySelectorAll(".over").forEach(d => d !== day && d.classList.remove("over"));
  if (day) { e.preventDefault(); day.classList.add("over"); }
});
document.addEventListener("drop", async e => {
  const day = moving && e.target.closest("[data-day]");
  if (!day) return;
  e.preventDefault();
  const note = document.getElementById("moved"), body = new FormData();
  body.append("day", day.dataset.day);
  const r = await fetch(`/posts/${moving.dataset.id}/move`, { method: "POST", headers: { "X-CSRF": csrf }, body });
  if (r.ok) return location.reload();
  note.textContent = (await r.json()).error; note.hidden = false;
});

// Dashboard, calendar and status page: look for changes and replace only that part of the page.
const live = document.getElementById("live");
if (live) setInterval(async () => {
  if (document.hidden || moving) return;
  try {
    const d = await (await fetch("/api/status")).json(), one = live.dataset.one;
    const p = one && d.posts.find(q => q.id == one);
    const now = one ? (p ? p.id + p.status + p.progress + (p.views || "") : "") : d.stamp;
    if (now === live.dataset.stamp) return;
    const page = new DOMParser().parseFromString(await (await fetch(location.href)).text(), "text/html"), part = page.getElementById("live");
    if (!part || (one && p.status !== "scheduled" && document.querySelector("[name=at]"))) return location.reload();
    live.innerHTML = part.innerHTML;
    live.dataset.stamp = part.dataset.stamp;
  } catch (e) { /* try again next time */ }
}, 3000);
