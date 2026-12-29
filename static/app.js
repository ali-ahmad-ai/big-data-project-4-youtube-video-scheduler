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

// Dashboard and status page: look for changes and replace only that part of the page.
const live = document.getElementById("live");
if (live) setInterval(async () => {
  if (document.hidden) return;
  try {
    const d = await (await fetch("/api/status")).json(), one = live.dataset.one;
    const p = one && d.posts.find(q => q.id == one);
    const now = one ? (p ? p.id + p.status + p.progress : "") : d.stamp;
    if (now === live.dataset.stamp) return;
    const page = new DOMParser().parseFromString(await (await fetch(location.href)).text(), "text/html"), part = page.getElementById("live");
    if (!part || (one && p.status !== "scheduled" && document.querySelector("[name=at]"))) return location.reload();
    live.innerHTML = part.innerHTML;
    live.dataset.stamp = part.dataset.stamp;
  } catch (e) { /* try again next time */ }
}, 3000);
