"use strict";

const $ = (id) => document.getElementById(id);
const views = {
  FRONT: ["Front · 0°", "Place the camera directly in front of the signer."],
  LEFT45: ["Left · 45°", "Place the camera 45° to the signer’s left."],
  RIGHT45: ["Right · 45°", "Place the camera 45° to the signer’s right."],
  LEFT90: ["Left · 90°", "Place the camera at the signer’s left side."],
  RIGHT90: ["Right · 90°", "Place the camera at the signer’s right side."],
  ELEVATED: ["Elevated", "Place the camera slightly above the signer, looking down. Keep the face and both hands in frame."],
};
const coded = /^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$/;
const cam = $("camera");
let batch = new URLSearchParams(location.search).get("batch") || "batch01";
let state = null;
let stream = null;
let starting = false;
let take = null;
let draft = null;
let busy = false;
let reviewOffset = 0;
let reviewing = null;
let reviewURL = "";
let access = {role: "locked", shared: false};
let syncing = false;
let chooser = null;
let sessionReady = false;

function elem(tag, text) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
}

function api(endpoint, query = {}) {
  return "/api/collection/" + endpoint + "?" + new URLSearchParams({batch, ...query});
}

async function request(endpoint, options = {}, query = {}) {
  const response = await fetch(api(endpoint, query), options);
  const value = await response.json();
  if (!response.ok) throw Object.assign(new Error(value.error || "The collection service did not respond."), {status: response.status});
  return value;
}

async function phone(endpoint, data, query = {}) {
  const suffix = new URLSearchParams(query);
  const reply = await fetch("/api/phone/" + endpoint + (suffix.size ? "?" + suffix : ""), data === undefined ? {}
    : {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(data)});
  const result = await reply.json();
  if (!reply.ok) throw new Error(result.error || "Phone access could not be updated.");
  return result;
}

function send(endpoint, data) {
  return request(endpoint, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(data)});
}

const formData = (form) => Object.fromEntries(new FormData(form));
const done = (task) => task.collected >= task.required;
const names = (task) => task.media_type === "video" ? "Front video" : views[task.view][0];
const selectedSigner = () => $("signer").value;
const allLetters = () => state?.grid?.[selectedSigner()] || {};
const selectedLetter = () => $("letter").value;
const currentTask = () => (allLetters()[selectedLetter()] || []).find((task) => !done(task));

function buttons() {
  const hold = Boolean(take || draft || busy);
  $("start-camera").disabled = !sessionReady || starting || Boolean(stream);
  $("stop-camera").disabled = !stream;
  $("batch-id").disabled = hold || starting;
  $("batch-form").querySelector("button").disabled = hold || starting;
  $("capture-fields").disabled = hold;
  $("signer").disabled = access.role === "signer";
  $("ready").disabled = hold;
  $("edit-session").disabled = hold || starting;
  $("camera-facing").disabled = starting || Boolean(stream || take || draft);
  $("capture").disabled = take ? take.recorder.state !== "recording" : !sessionReady || !stream || hold || !currentTask();
  $("phone-file").disabled = !sessionReady || hold || !currentTask();
  $("capture").textContent = take ? "Stop recording" : currentTask()?.media_type === "video" ? "Record video" : "Take photo";
  $("clock").hidden = !take;
  $("capture-review").hidden = !draft;
  $("capture-actions").hidden = Boolean(draft);
  $("camera-alternative").hidden = Boolean(draft || take);
  $("session-panel").hidden = sessionReady;
  $("capture-work").hidden = !sessionReady;
  $("confirm").textContent = draft?.media_type === "video" ? "Use this video ✓" : "Use this photo ✓";
  $("confirm").disabled = busy;
  $("flag").disabled = busy;
  $("discard").disabled = busy;
  $("capture-notes").disabled = busy;
  document.querySelectorAll("#matrix button").forEach((button) => { button.disabled = hold; });
  cam.hidden = !stream || Boolean(draft);
  $("empty-view").hidden = Boolean(stream || draft);
  $("photo-review").hidden = draft?.media_type !== "image";
  $("video-review").hidden = draft?.media_type !== "video";
  ["ready", "capture", "check"].forEach((step, index) => {
    const active = !sessionReady ? 0 : draft ? 2 : 1;
    const item = $("step-" + step);
    item.classList.toggle("current", index === active);
    item.classList.toggle("complete", index < active);
    if (index === active) item.setAttribute("aria-current", "step");
    else item.removeAttribute("aria-current");
  });
}

function render(activeLetter = selectedLetter()) {
  if (access.role === "locked") return;
  const coordinator = access.role === "coordinator";
  const configured = Boolean(state.config);
  $("setup").hidden = configured || !coordinator;
  $("work").hidden = !configured;
  $("sheet").hidden = !configured || !coordinator;
  $("review-panel").hidden = !coordinator;
  $("invite-panel").hidden = !configured || !access.shared || !coordinator;
  $("sheet").href = api("labels.csv");
  $("phase").textContent = !configured ? "Setup needed" : state.phase === "pilot" ? "Pilot · full stage locked" : "Full collection · A–Z";
  if (!configured) {
    buttons();
    return;
  }
  $("signoff").hidden = state.phase !== "pilot" || !coordinator;
  $("participant-banner").textContent = (state.phase === "pilot" ? "Practice collection" : "Full alphabet collection") + " · " + batch;
  const assigned = Object.keys(state.grid);
  const lastSigner = selectedSigner();
  if (assigned.join() !== Array.from($("signer").options, option => option.value).join()) {
    $("signer").replaceChildren(...assigned.map((id) => new Option(id, id)));
  }
  $("signer").value = assigned.includes(lastSigner) ? lastSigner : assigned[0];
  if (coordinator && assigned.join() !== Array.from($("invite-signer").options, option => option.value).join()) {
    const inviteTarget = $("invite-signer").value;
    $("invite-signer").replaceChildren(...assigned.map((id) => new Option(id, id)));
    $("invite-signer").value = assigned.includes(inviteTarget) ? inviteTarget : assigned[0];
  }
  $("team-progress").replaceChildren(...Object.entries(state.team_progress || {}).map(([signer, result]) => {
    const badge = elem("li", signer + " · " + result.collected + "/" + result.required + " saved · " + result.approved + " approved");
    badge.toggleAttribute("data-current", signer === selectedSigner());
    return badge;
  }));
  $("sync-state").textContent = "Up to date";
  const alphabet = allLetters();
  const letters = Object.keys(alphabet);
  const firstLeft = letters.find((letter) => alphabet[letter].some((task) => !done(task)));
  const selected = letters.includes(activeLetter) ? activeLetter : firstLeft || letters[0];
  $("letter").replaceChildren(...letters.map((letter) => new Option(
    letter + (alphabet[letter].every(done) ? " · captured" : ""), letter,
  )));
  $("letter").value = selected;
  const tasks = alphabet[selected];
  const current = currentTask();
  $("letter-mark").textContent = selected;
  $("angle-title").textContent = current ? names(current) : "All views captured";
  $("angle-explain").textContent = current ? views[current.view][1] : "Choose another unfinished letter to continue.";
  document.querySelectorAll("#angle-map [data-angle]").forEach((node) =>
    node.classList.toggle("active", node.getAttribute("data-angle") === current?.view));
  const target = $("target");
  target.replaceChildren();
  if (current) {
    target.append(elem("strong", selected + " · " + names(current)));
    const type = current.media_type === "video" ? "Video take " : "Photo take ";
    const counter = type + (current.collected + 1) + " of " + current.required + " at this angle. ";
    const instruction = current.media_type === "video"
      ? "Start neutral, perform one complete sign, then return to neutral."
      : views[current.view][1] + " Keep your sign natural.";
    target.append(elem("p", counter + instruction));
  } else {
    target.append(elem("strong", selected + " · Capture targets met"), elem("p", "You can choose another letter or open the review queue."));
  }
  $("angle-checklist").replaceChildren(...tasks.map((task) => {
    const item = elem("li");
    item.toggleAttribute("data-current", task === current);
    item.toggleAttribute("data-done", done(task));
    item.append(elem("span", names(task)), elem("span", Math.min(task.collected, task.required) + "/" +
      task.required + " saved · " + task.approved + " approved"));
    return item;
  }));
  const complete = letters.filter((letter) => alphabet[letter].every(done)).length;
  const totals = (kind) => Object.values(alphabet).flat().filter((task) => task.media_type === kind)
    .reduce(([count, required], task) => [count + Math.min(task.collected, task.required), required + task.required], [0, 0]);
  const photo = totals("image"), video = totals("video");
  $("signer-progress").textContent = selectedSigner() + ": " + complete + "/" + letters.length + " letters · " +
    photo[0] + "/" + photo[1] + " photos · " + video[0] + "/" + video[1] + " videos";
  $("capture-progress").max = photo[1] + video[1];
  $("capture-progress").value = photo[0] + video[0];
  $("batch-totals").textContent = state.total_saved + " in sheet · " + state.flags + " flagged or rejected";
  $("matrix").replaceChildren(...letters.map((letter) => {
    const row = elem("tr");
    row.toggleAttribute("data-current", letter === selected);
    const th = elem("th");
    th.scope = "row";
    const button = elem("button", letter);
    button.type = "button";
    button.disabled = Boolean(take || draft || busy);
    button.addEventListener("click", () => {
      if (!take && !draft && !busy) render(letter);
    });
    th.append(button);
    row.append(th);
    const tasks = alphabet[letter];
    tasks.forEach((task) => {
      const cell = elem("td", Math.min(task.collected, task.required) + "/" + task.required);
      cell.className = done(task) ? "done" : "missing";
      row.append(cell);
    });
    if (tasks.length === 6) row.append(elem("td", "Not required"));
    return row;
  }));
  buttons();
}

function report(error, where = "page-status") {
  $(where).textContent = error.message || "Something went wrong. Try again.";
}

async function openBatch() {
  if (take || draft || busy || starting) return;
  const next = access.role === "signer" ? access.batch : $("batch-id").value.trim();
  if (!coded.test(next)) return report(new Error("Enter a coded batch ID, such as batch01."));
  const previous = batch;
  try {
    batch = next;
    const nextState = await request("state");
    sessionReady = false;
    closeReview();
    stopCamera();
    $("review-list").replaceChildren();
    $("review-more").hidden = true;
    $("review-status").textContent = "";
    $("invite-result").hidden = true;
    $("invite-link").value = "";
    $("invite-status").textContent = "";
    $("consent").value = "";
    state = nextState;
    const url = new URL(location.href);
    url.searchParams.set("batch", batch);
    history.replaceState(null, "", url);
    $("page-status").textContent = "Batch " + batch + (access.role === "signer" ? " · " + access.signer_id : access.shared ? " · shared securely" : " · local to this Mac");
    render("");
  } catch (error) {
    batch = previous;
    report(error);
  }
}

$("batch-id").value = batch;
$("batch-form").addEventListener("submit", (event) => {
  event.preventDefault();
  openBatch();
});
$("setup-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const data = formData(event.currentTarget);
  data.motion_confirmed = data.motion_confirmed === "on";
  try {
    state = await send("setup", data);
    $("page-status").textContent = "Practice round created. Check your session details to begin.";
    render("");
  } catch (error) { report(error); }
});
$("session-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!sessionDetails()) return;
  sessionReady = true;
  buttons();
  $("capture-work").scrollIntoView({block: "start"});
});
$("edit-session").addEventListener("click", () => {
  if (take || draft || busy || starting) return;
  sessionReady = false;
  stopCamera();
  buttons();
  $("session-panel").scrollIntoView({block: "start"});
});
$("signer").addEventListener("change", () => {
  sessionReady = false;
  $("consent").value = "";
  $("hand").value = "";
  $("variant").value = "";
  const badge = $("team-progress").children;
  Array.from(badge).forEach((item) => item.toggleAttribute("data-current", item.textContent.startsWith(selectedSigner() + " ·")));
  render("");
});
$("letter").addEventListener("change", () => render());

$("start-camera").addEventListener("click", async () => {
  if (stream || starting) return;
  starting = true;
  $("camera-state").textContent = "Requesting camera…";
  buttons();
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      video: {width: {ideal: 1920}, height: {ideal: 1080}, frameRate: {ideal: 30}, facingMode: $("camera-facing").value},
      audio: false,
    });
    const active = stream;
    active.getVideoTracks().forEach((track) => track.addEventListener("ended", () => {
      if (stream === active) stopCamera();
    }));
    cam.srcObject = active;
    buttons();
    await cam.play();
    if (stream !== active) return;
    $("camera-state").textContent = "Live · " + cam.videoWidth + " × " + cam.videoHeight;
  } catch (error) {
    stopCamera();
    $("camera-state").textContent = "Camera unavailable";
    $("capture-status").textContent = error.name === "NotAllowedError"
      ? "Allow camera access for this local page, then try again."
      : "Open in Chrome and check that the camera is connected.";
  } finally {
    starting = false;
    buttons();
  }
});

function stopCamera() {
  endTake();
  const active = stream;
  stream = null;
  if (active) active.getTracks().forEach((track) => track.stop());
  cam.srcObject = null;
  $("camera-state").textContent = "Camera off";
  buttons();
}
$("stop-camera").addEventListener("click", stopCamera);

function sessionDetails() {
  if (!$("session-form").reportValidity()) return null;
  const session_id = $("session").value.trim();
  const consent_ref = $("consent").value.trim();
  const variant_id = $("variant").value.trim();
  if (!coded.test(session_id) || !coded.test(consent_ref) || (variant_id && !coded.test(variant_id))) {
    const error = new Error("Use letters, numbers, dashes or underscores for your codes, such as session01 or CONSENT-S001.");
    report(error);
    return null;
  }
  return {signer_id: selectedSigner(), session_id, consent_ref, variant_id,
    signing_hand: $("hand").value, mirrored: String($("mirrored").checked)};
}

function captureMetadata(task) {
  const details = sessionDetails();
  if (!details) return null;
  return {...details, sample_id: crypto.randomUUID(), label: selectedLetter(), view: task.view, phase: state.phase};
}

function showDraft(blob, meta, type) {
  draft = {blob, meta, media_type: type, url: URL.createObjectURL(blob)};
  $(type === "image" ? "photo-review" : "video-review").src = draft.url;
  $("capture-notes").value = "";
  $("capture-status").textContent = "Review this " + (type === "image" ? "photo" : "video") + " for " +
    meta.label + " at " + views[meta.view][0] + ". It has not been saved.";
  buttons();
}

function clearDraft() {
  if (!draft) return;
  const preview = $(draft.media_type === "image" ? "photo-review" : "video-review");
  preview.removeAttribute("src");
  if (preview instanceof HTMLVideoElement) preview.load();
  URL.revokeObjectURL(draft.url);
  draft = null;
  buttons();
}

async function photo(meta) {
  busy = true;
  buttons();
  try {
    const canvas = document.createElement("canvas");
    canvas.width = cam.videoWidth;
    canvas.height = cam.videoHeight;
    if (!canvas.width || !canvas.height) throw new Error("Wait for the camera preview before taking a photo.");
    canvas.getContext("2d").drawImage(cam, 0, 0);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", .96));
    if (!blob) throw new Error("The camera did not return a photo.");
    showDraft(blob, meta, "image");
  } catch (error) {
    report(error, "capture-status");
  } finally {
    busy = false;
    buttons();
  }
}

function endTake() {
  if (!take || take.recorder.state !== "recording") return;
  take.stoppedAt = performance.now();
  clearTimeout(take.limit);
  clearInterval(take.clock);
  take.recorder.stop();
  buttons();
}

function video(meta) {
  try {
    const mimeType = ["video/mp4;codecs=avc1.42001E", "video/webm;codecs=vp8", "video/mp4", "video/webm"]
      .find((mime) => MediaRecorder.isTypeSupported(mime));
    const rec = new MediaRecorder(stream, {...(mimeType ? {mimeType} : {}), videoBitsPerSecond: 6000000});
    const active = {recorder: rec, chunks: [], started: performance.now()};
    rec.addEventListener("dataavailable", (event) => { if (event.data.size) active.chunks.push(event.data); });
    rec.addEventListener("error", () => { active.failed = true; });
    rec.addEventListener("stop", () => {
      clearTimeout(active.limit);
      clearInterval(active.clock);
      if (take !== active) return;
      take = null;
      const blob = new Blob(active.chunks, {type: rec.mimeType || active.chunks[0]?.type});
      if (active.discarded) buttons();
      else if (active.failed || !blob.size || (active.stoppedAt || performance.now()) - active.started < 750) {
        $("capture-status").textContent = "That recording was too short or could not be captured. Try another take.";
        buttons();
      } else showDraft(blob, meta, "video");
    }, {once: true});
    rec.start();
    take = active;
    $("clock").textContent = "0 / " + state.max_seconds + " sec";
    active.limit = setTimeout(endTake, state.max_seconds * 1000);
    active.clock = setInterval(() => {
      $("clock").textContent = Math.floor((performance.now() - active.started) / 1000) + " / " + state.max_seconds + " sec";
    }, 250);
    $("capture-status").textContent = "Recording one sign. Start and finish in neutral.";
    buttons();
  } catch {
    report(new Error("This browser could not start recording. Try the local page in Chrome."), "capture-status");
  }
}

$("capture").addEventListener("click", () => {
  if (take) return endTake();
  const task = currentTask();
  if (!stream || !task || draft || busy) return;
  const meta = captureMetadata(task);
  if (!meta) return;
  if (task.media_type === "image") photo(meta);
  else video(meta);
});

$("phone-file").addEventListener("click", () => {
  const task = currentTask();
  if (!task || draft || take || busy) return;
  const meta = captureMetadata(task);
  if (!meta) return;
  const picker = $("capture-file");
  picker.value = "";
  picker.accept = task.media_type === "image" ? "image/jpeg,.jpg,.jpeg" : "video/mp4,video/quicktime,video/webm,.mp4,.mov,.webm";
  picker.setAttribute("capture", $("camera-facing").value);
  chooser = {meta, type: task.media_type};
  picker.click();
});

$("capture-file").addEventListener("change", () => {
  const item = $("capture-file").files[0];
  const pending = chooser;
  chooser = null;
  if (!item || !pending || draft || take || pending.meta.phase !== state.phase ||
      pending.meta.label !== selectedLetter() || pending.meta.signer_id !== selectedSigner() ||
      pending.meta.view !== currentTask()?.view || pending.type !== currentTask()?.media_type) return;
  const mime = item.type || ({jpg: "image/jpeg", jpeg: "image/jpeg", mp4: "video/mp4", mov: "video/quicktime", webm: "video/webm"})[item.name.split(".").at(-1).toLowerCase()];
  const allowed = pending.type === "image" ? ["image/jpeg"] : ["video/mp4", "video/quicktime", "video/webm"];
  if (!allowed.includes(mime) || item.size > (pending.type === "image" ? 12 : 32) * 1024 * 1024) {
    return report(new Error("Choose a JPEG photo or a short MP4, MOV, or WebM clip. Use the in-page camera if your phone takes HEIC photos."), "capture-status");
  }
  showDraft(item.slice(0, item.size, mime), pending.meta, pending.type);
});

async function saveDraft(confirmed) {
  if (!draft || busy) return;
  const media = draft.blob.type.split(";")[0];
  const notes = $("capture-notes").value.trim();
  if (!confirmed && !notes) return report(new Error("Add a note about the angle, visibility or other problem before flagging."), "capture-status");
  const meta = {...draft.meta, notes, confirmed: String(confirmed)};
  busy = true;
  buttons();
  try {
    const result = await request("take", {method: "POST", headers: {"Content-Type": media}, body: draft.blob}, meta);
    state = result.state;
    clearDraft();
    const alphabet = allLetters();
    const remaining = alphabet[meta.label]?.some((task) => !done(task)) ? meta.label
      : Object.keys(alphabet).find((label) => label > meta.label && alphabet[label].some((task) => !done(task)))
        || Object.keys(alphabet).find((label) => alphabet[label].some((task) => !done(task))) || meta.label;
    $("capture-status").textContent = confirmed
      ? "Saved ✓ " + result.take.label + " · " + names(result.take) + " · " + result.take.take + ". Relax your hands, then make the next sign again."
      : "Saved as needs review. This take has not filled the required count.";
    render(remaining);
  } catch (error) {
    report(error, "capture-status");
  } finally {
    busy = false;
    buttons();
  }
}
$("confirm").addEventListener("click", () => saveDraft(true));
$("flag").addEventListener("click", () => saveDraft(false));
$("discard").addEventListener("click", () => {
  clearDraft();
  $("capture-status").textContent = "Discarded. No file or sheet entry was saved.";
});

function closeReview() {
  reviewing = null;
  if (reviewURL) URL.revokeObjectURL(reviewURL);
  reviewURL = "";
  $("review-media").replaceChildren();
  $("review-detail").hidden = true;
}

async function chooseReview(item) {
  closeReview();
  reviewing = item;
  try {
    const reply = await fetch(api("media", {sample: item.sample_id}));
    if (!reply.ok) throw new Error("The media file could not be opened.");
    const blob = await reply.blob();
    if (reviewing !== item) return;
    reviewURL = URL.createObjectURL(blob);
    const media = elem(item.media_type === "video" ? "video" : "img");
    media.src = reviewURL;
    if (item.media_type === "video") media.controls = true;
    else media.alt = "Capture for letter " + item.label;
    $("review-media").replaceChildren(media);
    $("review-name").textContent = [item.signer_id, item.label, names(item), item.take].join(" · ");
    $("review-context").textContent = "Motion required: " + item.requires_motion + " · Mirrored: " + item.mirrored +
      (item.notes ? " · Capture note: " + item.notes : "");
    $("review-detail").hidden = false;
  } catch (error) { report(error, "review-status"); }
}

async function loadReview(append = false) {
  if (!append) {
    reviewOffset = 0;
    closeReview();
    $("review-list").replaceChildren();
  }
  try {
    const result = await request("review", {}, {status: $("review-filter").value, phase: state.phase, offset: reviewOffset});
    result.items.forEach((item) => {
      const row = elem("li");
      const button = elem("button", [item.signer_id, item.label, names(item), item.take, item.review_status].join(" · "));
      button.type = "button";
      button.addEventListener("click", () => chooseReview(item));
      row.append(button);
      $("review-list").append(row);
    });
    reviewOffset += result.items.length;
    $("review-more").hidden = reviewOffset >= result.total;
    $("review-status").textContent = result.total ? reviewOffset + " of " + result.total + " items in this queue." : "No items in this queue.";
  } catch (error) { report(error, "review-status"); }
}

$("review-filters").addEventListener("submit", (event) => {
  event.preventDefault();
  loadReview();
});
$("review-more").addEventListener("click", () => loadReview(true));
$("review-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!reviewing) return;
  try {
    state = await send("review", {...formData(event.currentTarget), sample_id: reviewing.sample_id});
    render();
    await loadReview();
  } catch (error) { report(error, "review-status"); }
});
$("signoff").addEventListener("submit", async (event) => {
  event.preventDefault();
  const data = formData(event.currentTarget);
  data.confirmed = data.confirmed === "on";
  try {
    state = await send("sign-off", data);
    render("");
    await loadReview();
    $("page-status").textContent = "Pilot approved. Full A–Z collection is open for all assigned signers.";
  } catch (error) { report(error, "review-status"); }
});
window.addEventListener("pagehide", () => {
  if (take) take.discarded = true;
  stopCamera();
  clearDraft();
  closeReview();
});

function showAccess() {
  const locked = access.role === "locked";
  $("access-panel").hidden = !locked;
  $("local-nav").hidden = access.shared;
  $("sign-out").hidden = locked || !access.shared;
  $("batch-form").hidden = access.role !== "coordinator";
  if (locked) {
    $("setup").hidden = true;
    $("work").hidden = true;
  }
}

async function enter(token) {
  if (!/^[A-Za-z0-9_-]{43}$/.test(token)) throw new Error("Paste the full private collection link or access code.");
  access = await phone("login", {token});
  showAccess();
  await openBatch();
}

$("access-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = $("access-code");
  let token = input.value.trim();
  try { token = new URLSearchParams(new URL(token).hash.slice(1)).get("invite") || ""; }
  catch { /* A bare access code was supplied. */ }
  input.value = "";
  try { await enter(token); }
  catch (error) { report(error); }
});

$("sign-out").addEventListener("click", async () => {
  if (take || draft || busy) return report(new Error("Save or discard this take before signing out."));
  try {
    access = await phone("logout", {});
    state = null;
    stopCamera();
    closeReview();
    showAccess();
    $("page-status").textContent = "Signed out.";
  } catch (error) { report(error); }
});

async function manageInvite(action) {
  const signer_id = $("invite-signer").value;
  if (!signer_id) return;
  try {
    const result = await phone("invites", {batch, signer_id, action});
    $("invite-result").hidden = !result.link;
    $("invite-link").value = result.link || "";
    $("invite-status").textContent = (action === "generate" ? signer_id + " link ready. Copy it now; the raw link is not stored." :
      signer_id + " access revoked.") + (result.active.length ? " Active: " + result.active.join(", ") + "." : "");
  } catch (error) { report(error, "invite-status"); }
}

$("invite-form").addEventListener("submit", (event) => { event.preventDefault(); manageInvite("generate"); });
$("revoke-invite").addEventListener("click", () => manageInvite("revoke"));
$("copy-invite").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText($("invite-link").value);
    $("invite-status").textContent = "Copied. Share it privately with this signer.";
  } catch {
    $("invite-link").select();
    $("invite-status").textContent = "Copy the selected link to share it privately.";
  }
});

async function synchronise() {
  if (!state || access.role === "locked" || syncing || document.hidden || take || draft || busy) return;
  syncing = true;
  const previous = state;
  const batchId = batch;
  try {
    const latest = await request("state", {}, {since: previous.revision});
    if (batch !== batchId || state !== previous || take || draft || busy) return;
    if (!latest.unchanged) {
      state = latest;
      render();
      if (access.role === "coordinator" && $("review-panel").open && !reviewing) loadReview();
    }
    $("sync-state").textContent = "Up to date";
  } catch (error) {
    if (batch !== batchId || state !== previous || take || draft || busy) return;
    if (error.status === 401) {
      stopCamera();
      access = {role: "locked", shared: true};
      showAccess();
      report(error);
    } else {
      $("sync-state").textContent = "Offline · retrying";
    }
  } finally { syncing = false; }
}

async function boot() {
  const token = new URLSearchParams(location.hash.slice(1)).get("invite");
  if (token) history.replaceState(null, "", location.pathname + location.search);
  try {
    access = await phone("me");
    showAccess();
    if (token && access.shared) await enter(token);
    else if (access.role !== "locked") await openBatch();
    else $("page-status").textContent = "Waiting for a private access link.";
  } catch (error) { report(error); }
}

document.addEventListener("visibilitychange", synchronise);
setInterval(synchronise, 3500);
boot();
