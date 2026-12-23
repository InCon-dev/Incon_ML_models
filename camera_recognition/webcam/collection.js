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
const reviewLabels = {pending: "Pending", approved: "Approved", rejected: "Rejected", needs_review: "Needs review"};
const datasetLabels = {alphabet: "Alphabet A–Z", words: "Words and isolated signs", sentences: "Sentences and phrases", gestures: "Gestures and no-sign"};
const statisticsTypes = {alphabet: "Alphabet", words: "Words", sentences: "Sentences", gestures: "Gestures"};
const cam = $("camera");
let batch = new URLSearchParams(location.search).get("batch") || "batch01";
let state = null;
let stream = null;
let starting = false;
let take = null;
let draft = null;
let busy = false;
let reviewOffset = 0;
let reviewRequest = 0;
let reviewing = null;
let reviewURL = "";
let reviewSaving = false;
let access = {role: "locked", shared: false};
let syncing = false;
let chooser = null;
let sessionReady = false;
let workspace = "";
let availableBatches = [];
let batchFormSource = "";
let statisticsRequest = 0;
let statisticsRefreshAt = 0;
let landmarkPreview;
let faceDraft, faceExtraction;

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
const capturePhase = () => state?.signer_phases?.[selectedSigner()] || state?.phase;
const datasetKind = () => state?.config?.dataset_type || "alphabet";
const isTaskBatch = () => datasetKind() !== "alphabet";
const taskName = id => allLetters()[id]?.[0]?.title || id;

const workspaceCopy = {
  overview: ["Batch overview", "Check the collection stage, signer progress and what needs attention."],
  setup: ["Set up your batch", "Choose the people and targets for your Nigerian Sign Language collection."],
  plan: ["Collection plan", "Confirm the reference and practice letters before signers begin."],
  capture: ["Capture alphabet takes", "Follow the assigned letter and camera angle, then check each take before saving."],
  progress: ["Collection progress", "See which letters and angles are complete, and what still needs to be recorded."],
  review: ["Review alphabet takes", "Open a take, check it against its letter, and save your decision."],
  statistics: ["Dataset and training statistics", "Monitor the recorded dataset, review quality and approved main-collection samples available for training preparation."],
  access: ["Manage access", "Give each participant their own private link to this batch."],
  signoff: ["Pilot approvals", "Each signer advances independently when their practice takes are approved."],
  batches: ["Collection batches", "Create a batch for your assigned contributors or open an existing one."],
};

function availableWorkspaces() {
  if (!state || access.role === "locked") return [];
  if (!state.config) return access.role === "coordinator" ? ["setup"] : [];
  if (access.role === "reviewer") return [state.phase === "planning" ? "plan" : "review", "statistics", "batches"];
  if (access.role === "signer") return state.phase === "planning" ? ["plan"] : ["capture", "progress"];
  const sections = state.phase === "planning" ? ["overview", "plan"] : ["overview", "capture", "progress", "review"];
  if (access.shared || access.review_invites) sections.push("access");
  if (state.phase !== "planning") sections.push("signoff");
  sections.push("statistics");
  sections.push("batches");
  return sections;
}

function showWorkspace() {
  const available = availableWorkspaces();
  if (!available.includes(workspace)) workspace = available[0] || "";
  $("workspace-nav").hidden = !workspace;
  $("app-header").hidden = !workspace;
  $("rail-workspace").hidden = !workspace;
  $("workspace-bar").hidden = !workspace;
  for (const section of document.querySelectorAll("[data-workspace-page]")) {
    section.hidden = section.dataset.workspacePage !== workspace;
  }
  for (const button of $("workspace-nav").querySelectorAll("[data-workspace]")) {
    button.hidden = !available.includes(button.dataset.workspace);
    if (button.dataset.workspace === workspace) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  if (!workspace) return;
  $("page-title").textContent = isTaskBatch() && workspace === "capture" ? "Record your assigned tasks" :
    isTaskBatch() && workspace === "review" ? "Review and annotate takes" : workspaceCopy[workspace][0];
  $("page-intro").textContent = isTaskBatch() && workspace === "capture" ? "Follow the recording prompt and save the requested photos and clips." :
    isTaskBatch() && workspace === "review" ? "Check the media, annotate the take, and record a review decision." :
    isTaskBatch() && workspace === "progress" ? "Check photo and video targets for each assigned task." : workspace === "plan" && access.role === "signer"
    ? "Your capture workspace opens after the reviewer confirms the practice plan." : workspaceCopy[workspace][1];
  $("rail-batch").textContent = batch;
  $("rail-phase").textContent = {planning: "Planning", pilot: "Practice round", full: isTaskBatch() ? "Main collection" : "Full A–Z", mixed: "Practice & main"}[state.phase] || "Setup";
  $("app-eyebrow").textContent = access.role === "coordinator" ? "Nigerian Sign Language · " + datasetLabels[datasetKind()] :
    `${batch} · ${access.reviewer_id || access.signer_id} · ${$("rail-phase").textContent}`;
  renderPilotAction();
}

function openWorkspace(next, focus = true) {
  if (next === workspace || !availableWorkspaces().includes(next)) return;
  if (take || draft || busy || starting) {
    report(new Error("Finish or discard this take before leaving Capture."), "capture-status");
    return;
  }
  if (reviewSaving) return;
  if (workspace === "capture") stopCamera();
  if (workspace === "review") {
    reviewRequest += 1;
    closeReview();
  }
  workspace = next;
  showWorkspace();
  if (next === "review") loadReview();
  if (next === "statistics") loadStatistics();
  if (focus) {
    $("page-title").focus({preventScroll: true});
    window.scrollTo(0, 0);
  }
}

function renderOverview() {
  const planning = state.phase === "planning";
  const full = state.phase === "full";
  const progress = Object.entries(state.team_progress || {});
  const approved = progress.reduce((sum, [, signer]) => sum + signer.approved, 0);
  const required = progress.reduce((sum, [, signer]) => sum + signer.required, 0);
  const practiceAction = state.total_saved ? ["Open review queue", "review"] : ["Open capture", "capture"];
  const ready = Object.values(state.pilot_progress || {}).some(person => !person.unlocked && person.approved === person.required);
  const stage = planning ? ["Planning", "Prepare your first captures", "Confirm the alphabet reference and practice letters with an NSL reviewer. You can invite participants while the plan is being reviewed.", "Open collection plan", "plan"] :
    full ? [isTaskBatch() ? "Main collection" : "Full A–Z", "Main collection is open", "Signers can record every assigned task. Open the review queue to check incoming takes.", "Open review queue", "review"] :
    ready ? ["Practice approvals", "A signer is ready to advance", "Signers can unlock their own main collection as soon as their practice takes are approved.", "View pilot approvals", "signoff"] :
    [state.phase === "mixed" ? "Practice & main" : "Practice round", "Collect at each signer’s pace", "Every signer advances after their own required practice takes are approved.", ...practiceAction];
  for (const [id, value] of [["overview-stage-label", stage[0]], ["overview-stage-title", stage[1]], ["overview-stage-copy", stage[2]], ["overview-next", `${stage[3]} →`]]) {
    $(id).textContent = value;
  }
  $("overview-next").dataset.workspace = stage[4];
  $("overview-page").querySelector(".stage-letters").textContent = {alphabet: "A–Z", words: "Words", sentences: "Phrases", gestures: "Gestures"}[datasetKind()];
  $("overview-access").hidden = !availableWorkspaces().includes("access");
  $("overview-progress").hidden = planning;
  $("overview-team-note").textContent = planning ? "Assigned to this batch. Capture opens after the reviewer confirms the plan." :
    "Approved takes count toward each signer’s target for this stage.";
  $("overview-stats").replaceChildren(...[["Signers assigned", progress.length], ["Takes saved in batch", state.total_saved], ["Approved this stage", required ? `${approved} / ${required}` : approved]].map(([label, count]) => {
    const card = elem("div");
    card.className = "overview-stat";
    card.append(elem("span", label), elem("strong", String(count)));
    return card;
  }));
  $("overview-team").replaceChildren(...progress.map(([code, person]) => {
    const row = elem("li");
    const meter = elem("progress");
    meter.max = person.required || 1;
    meter.value = person.approved;
    meter.setAttribute("aria-label", `Approved takes for ${code}`);
    const summary = elem("span", planning ? "Waiting for plan" : `${state.signer_phases[code] === "full" ? "Main" : "Practice"} · ${person.approved}/${person.required} approved`);
    row.append(elem("strong", code), meter, summary);
    return row;
  }));
}

function renderStatistics(data) {
  const {format: number} = new Intl.NumberFormat();
  const cards = (id, values) => $(id).replaceChildren(...values.map(([label, value]) => {
    const card = elem("div");
    card.className = "overview-stat";
    card.append(elem("span", label), elem("strong", String(value)));
    return card;
  }));
  const bars = (id, values) => $(id).replaceChildren(...values.map(([label, value, total, kind]) => {
    const item = elem("li");
    item.dataset.kind = kind;
    const meter = elem("progress");
    meter.max = Math.max(1, total);
    meter.value = value;
    meter.setAttribute("aria-label", `${label}: ${value} of ${total}`);
    item.append(elem("span", label), elem("strong", number(value)), meter);
    return item;
  }));
  const alphabetOnly = data.dataset_types.length === 1 && data.dataset_types[0] === "alphabet";
  cards("statistics-metrics", [["Dataset samples", number(data.total)], ["Approved takes", number(data.statuses.approved)],
    alphabetOnly ? ["Alphabet coverage", `${data.approved_letters}/26`] : ["Approved labels", number(data.approved_labels)],
    ["Contributors with takes", `${data.contributors} / ${data.assigned_signers}`]]);
  bars("statistics-review-breakdown", Object.entries(reviewLabels).map(([key, label]) => [label, data.statuses[key], data.total, key]));
  bars("statistics-media-breakdown", [["Photos", data.media.image, data.total, "photo"], ["Videos", data.media.video, data.total, "video"],
    ["Practice round", data.stages.pilot.total, data.total, "pilot"], ["Main collection", data.stages.full.total, data.total, "full"]]);
  const training = data.training;
  cards("statistics-training", [["Unique candidates", number(training.total)], ["Photo candidates", number(training.photos)],
    ["Video candidates", number(training.videos)], alphabetOnly ? ["Main A–Z coverage", `${training.letters}/26`] : ["Main candidate labels", number(training.labels)]]);
  $("statistics-dedup").textContent = `${number(training.duplicate_copies)} exact duplicate copies and ${number(training.conflicting_groups)} conflicting content groups identified among eligible main-collection takes. Candidate counts use unique, consistently labeled content.`;
  const facial = data.facial;
  cards("statistics-facial", [["Facial review completed", number(facial.reviewed)], ["Facial gestures captioned", number(facial.captioned)],
    ["Takes with face tracking", number(facial.tracked)], ["Main facial training candidates", number(facial.main_candidates)]]);
  const tableRow = values => {
    const row = elem("tr");
    values.forEach((value, index) => {
      const cell = elem(index === 0 ? "th" : "td", String(value));
      if (index === 0) cell.scope = "row";
      row.append(cell);
    });
    return row;
  };
  $("statistics-labels").replaceChildren(...data.labels.map(label => tableRow([label.label, statisticsTypes[label.dataset_type],
    label.approved_photos, label.approved_videos, label.candidate_photos, label.candidate_videos])));
  $("statistics-labels-empty").hidden = Boolean(data.labels.length);
  $("statistics-batches").replaceChildren(...data.batches.map(item => {
    const row = tableRow([item.batch, statisticsTypes[item.dataset_type], item.total, item.approved, item.main_approved]);
    const button = elem("button", item.batch);
    button.type = "button";
    button.className = "text-button";
    button.setAttribute("aria-label", `View statistics for ${item.batch}`);
    button.addEventListener("click", () => {
      $("statistics-scope").value = `batch:${item.batch}`;
      loadStatistics();
    });
    row.firstElementChild.replaceChildren(button);
    return row;
  }));
  $("statistics-content").hidden = false;
}

async function loadStatistics(silent = false) {
  const version = ++statisticsRequest;
  const viewedBatch = batch;
  const selection = $("statistics-scope").value;
  const all = selection === "all";
  const selectedBatch = selection.startsWith("batch:") ? selection.slice("batch:".length) : batch;
  statisticsRefreshAt = Date.now() + 30_000;
  if (!silent) {
    $("statistics-content").hidden = true;
    $("statistics-status").textContent = "Loading dataset statistics…";
  }
  try {
    const result = await request("statistics", {}, {batch: selectedBatch, scope: all ? "all" : "current"});
    if (version !== statisticsRequest || workspace !== "statistics" || batch !== viewedBatch || $("statistics-scope").value !== selection) return;
    renderStatistics(result);
    const updated = new Date().toLocaleTimeString([], {hour: "numeric", minute: "2-digit"});
    const description = all ? `all ${result.batches.length} ${result.batches.length === 1 ? "batch" : "batches"}` : selectedBatch;
    $("statistics-status").textContent = `Showing ${description} · Updated at ${updated}`;
  } catch (error) {
    if (version === statisticsRequest && workspace === "statistics") report(error, "statistics-status");
  }
}
$("statistics-scope").addEventListener("change", () => loadStatistics());
$("statistics-refresh").addEventListener("click", () => loadStatistics());

document.querySelector(".app-shell").addEventListener("click", event => {
  const action = event.target.closest("[data-workspace]");
  if (action) openWorkspace(action.dataset.workspace);
});

function showFullTargets(container, targets) {
  const {letters, photo_views, photos_per_view, videos_per_letter, video_letters} = targets;
  const photosPerLetter = photo_views * photos_per_view;
  container.querySelector("[data-target-photos]").textContent =
    photosPerLetter + " photos per letter across " + photo_views + " angles, with " + photos_per_view +
    " independent takes at each angle. " + letters + " × " + photosPerLetter + " = " +
    (letters * photosPerLetter) + " photos.";
  container.querySelector("[data-target-videos]").textContent =
    (video_letters === letters ? "Recommended video plan" : "Movement letters video plan") + " · " +
    videos_per_letter + (video_letters === letters ? " front-view takes per letter. " : " front-view takes per movement letter. ") +
    video_letters + " × " + videos_per_letter +
    " = " + (video_letters * videos_per_letter) + " videos.";
}

const mediaTarget = (count, type) => `${count} ${type}${count === 1 ? "" : "s"}`;
const taskTargets = target => `${target.tasks} ${target.tasks === 1 ? "task" : "tasks"} · ${mediaTarget(target.photos, "photo")} · ${mediaTarget(target.videos, "video")}`;

function showSetupTargets() {
  if (!state?.full_targets || state.config) return;
  const form = $("setup-form");
  const targets = {...state.full_targets};
  if (form.elements.video_plan.value === "motion") {
    const motionLetters = form.elements.motion_letters.value.toUpperCase().match(/[A-Z]/g) || [];
    targets.video_letters = new Set(motionLetters).size;
  }
  showFullTargets($("setup-targets"), targets);
  if (!targets.video_letters) {
    $("setup-targets").querySelector("[data-target-videos]").textContent =
      "Movement letters video plan · " + targets.videos_per_letter +
      " front-view takes for each movement letter. Enter those letters to see the total.";
  }
}

function buttons() {
  const hold = Boolean(take || draft || busy);
  $("start-camera").disabled = !sessionReady || starting || Boolean(stream);
  $("start-camera").hidden = Boolean(stream);
  $("camera-choice").hidden = Boolean(stream);
  $("stop-camera").hidden = !stream;
  $("capture").hidden = !stream && !take;
  $("batch-id").disabled = hold || starting;
  $("batch-form").querySelector("button").disabled = hold || starting;
  $("participant-batch").disabled = hold || starting || reviewSaving;
  $("participant-batch-form").querySelector("button").disabled = hold || starting || reviewSaving;
  $("capture-fields").disabled = hold;
  $("signer").disabled = access.role === "signer";
  $("hand").disabled = hold;
  $("ready").disabled = hold;
  $("edit-session").disabled = hold || starting;
  $("camera-facing").disabled = starting || Boolean(stream || take || draft);
  $("capture").disabled = take ? take.recorder.state !== "recording" : !sessionReady || !stream || hold || !currentTask();
  $("capture").toggleAttribute("data-recording", Boolean(take));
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
  $("landmark-tools").hidden = cam.hidden;
  updatePreviewAspect();
  landmarkPreview?.sync();
  ["ready", "capture", "check"].forEach((step, index) => {
    const active = !sessionReady ? 0 : draft ? 2 : 1;
    const item = $("step-" + step);
    item.classList.toggle("current", index === active);
    item.classList.toggle("complete", index < active);
    if (index === active) item.setAttribute("aria-current", "step");
    else item.removeAttribute("aria-current");
  });
  renderPilotAction();
}

function renderPilotAction() {
  const signer = access.signer_id || selectedSigner();
  const progress = state?.pilot_progress?.[signer];
  const visible = Boolean(progress && !progress.unlocked && access.role !== "reviewer" &&
    ["capture", "progress"].includes(workspace) && progress.collected >= progress.required);
  $("pilot-unlock-card").hidden = !visible;
  if (!visible) return;
  const ready = progress.approved === progress.required;
  $("pilot-unlock-title").textContent = ready ? "Your practice is approved!" : "Practice submitted";
  $("pilot-unlock-copy").textContent = ready ? "Your main collection is ready. You can continue at your own pace." :
    `${progress.approved}/${progress.required} practice takes approved. Your main collection opens when your own required takes pass review.`;
  $("pilot-unlock").hidden = !ready;
  $("pilot-unlock").disabled = busy || Boolean(take || draft || starting);
  $("pilot-unlock-card").toggleAttribute("data-ready", ready);
}

async function unlockSigner(signer, statusId) {
  if (busy || take || draft || starting || reviewSaving) return;
  const status = $(statusId);
  busy = true;
  buttons();
  status.textContent = "Unlocking main collection…";
  try {
    state = await send("unlock-full", {signer_id: signer});
    stopCamera();
    if (access.role === "signer") {
      workspace = "capture";
      $("page-status").textContent = isTaskBatch() ? "Main collection unlocked. Your assigned tasks are ready." : "Main collection unlocked. You can now record A–Z.";
      window.scrollTo(0, 0);
    } else {
      status.textContent = signer + " can now begin main collection.";
    }
    render("");
  } catch (error) { report(error, statusId); }
  finally { busy = false; buttons(); renderPilotAction(); }
}
$("pilot-unlock").addEventListener("click", () => unlockSigner(access.signer_id || selectedSigner(), "pilot-unlock-status"));

function renderSignoffProgress() {
  const progress = Object.entries(state.pilot_progress || {});
  const unlocked = progress.filter(([, person]) => person.unlocked).length;
  $("signoff-readiness").textContent = `${unlocked}/${progress.length} signers have unlocked main collection.`;
  $("signoff-progress").replaceChildren(...progress.map(([signer, person]) => {
    const item = elem("li");
    const summary = elem("span", `${signer} · ${person.approved}/${person.required} practice approvals`);
    item.append(summary);
    if (person.unlocked) item.append(elem("strong", "Main collection open"));
    else if (person.approved === person.required) {
      const button = elem("button", "Unlock " + signer);
      button.type = "button";
      button.addEventListener("click", () => unlockSigner(signer, "signoff-status"));
      item.append(button);
    } else item.append(elem("small", `${person.required - person.approved} approvals remaining`));
    return item;
  }));
}

function updateBatchChoices(choices, resetStatistics = false) {
  if (!Array.isArray(choices)) return false;
  availableBatches = [...new Set(choices)].sort();
  const selector = $("participant-batch");
  const selected = availableBatches.includes(selector.value) ? selector.value : batch;
  if (Array.from(selector.options, option => option.value).join() !== availableBatches.join()) {
    selector.replaceChildren(...availableBatches.map(id => new Option(id, id)));
  }
  selector.value = availableBatches.includes(selected) ? selected : availableBatches[0] || "";
  const statistics = $("statistics-scope");
  const previousScope = statistics.value;
  const scopes = ["all", ...availableBatches.map(id => `batch:${id}`)];
  const scopesChanged = Array.from(statistics.options, option => option.value).join() !== scopes.join();
  if (scopesChanged || resetStatistics) {
    statistics.replaceChildren(new Option("All assigned batches", "all"), ...availableBatches.map(id =>
      new Option(id === batch ? `${id} (current)` : id, `batch:${id}`)));
  }
  statistics.value = !resetStatistics && scopes.includes(previousScope) ? previousScope :
    availableBatches.includes(batch) ? `batch:${batch}` : "all";
  $("batch-list").replaceChildren(...availableBatches.map(id => {
    const item = elem("li");
    const button = elem("button", id + (id === batch ? " · Current" : " →"));
    button.className = "secondary";
    button.type = "button";
    button.addEventListener("click", () => openBatch(id));
    item.append(button);
    return item;
  }));
  return scopesChanged || statistics.value !== previousScope;
}

function updateTaskMedia(row) {
  const media = row.querySelector('[data-task-field="media"]').value;
  for (const [kind, choice] of [["photos", "photo"], ["videos", "video"]]) {
    const field = row.querySelector(`[data-task-count="${kind}"]`);
    field.hidden = media !== "both" && media !== choice;
    field.querySelector("input").disabled = field.hidden;
  }
}

function addBatchTask(stage, focus = false) {
  const list = $(stage + "-task-list");
  const row = $("batch-task-row").content.firstElementChild.cloneNode(true);
  const renumber = () => Array.from(list.children).forEach((task, index) => {
    task.querySelector("legend").textContent = `Task ${index + 1}`;
    task.querySelector(".task-remove").hidden = list.children.length === 1;
  });
  row.querySelector('[data-task-field="videos"]').value = stage === "practice" ? "1" : "3";
  row.querySelector('[data-task-field="photos"]').value = stage === "practice" ? "1" : "3";
  row.querySelector('[data-task-field="media"]').addEventListener("change", () => updateTaskMedia(row));
  row.querySelector(".task-remove").addEventListener("click", () => { row.remove(); renumber(); });
  list.append(row);
  renumber();
  if (focus) row.querySelector("input").focus();
}

function updateBatchType() {
  const form = $("new-batch-form");
  const alphabet = form.elements.dataset_type.value === "alphabet";
  $("copy-plan-option").hidden = !alphabet || isTaskBatch();
  form.elements.copy_plan.disabled = !alphabet || isTaskBatch();
  $("batch-task-plan").hidden = alphabet;
  $("batch-task-plan").disabled = alphabet;
  if (!alphabet) {
    for (const stage of ["practice", "main"]) if (!$(stage + "-task-list").childElementCount) addBatchTask(stage);
  }
}

function taskPlan(stage) {
  return Array.from($(stage + "-task-list").children, row => {
    const field = name => row.querySelector(`[data-task-field="${name}"]`);
    const count = name => field(name).disabled ? 0 : field(name).valueAsNumber;
    return {title: field("title").value.trim(), prompt: field("prompt").value.trim(), photos: count("photos"), videos: count("videos")};
  });
}

$("batch-dataset-type").addEventListener("change", updateBatchType);
document.querySelectorAll("[data-add-task]").forEach(button => button.addEventListener("click", () => addBatchTask(button.dataset.addTask, true)));

function renderBatchWorkspace() {
  if (!["coordinator", "reviewer"].includes(access.role) || !state.config || batchFormSource === batch) return;
  batchFormSource = batch;
  const form = $("new-batch-form");
  form.reset();
  $("practice-task-list").replaceChildren();
  $("main-task-list").replaceChildren();
  form.elements.signer_ids.value = (state.config.signer_ids || Object.keys(state.grid || {})).join(", ");
  updateBatchType();
  $("new-batch-status").textContent = "";
}
$("new-batch-form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const data = formData(form);
  data.copy_plan = data.copy_plan === "on";
  if (data.dataset_type !== "alphabet") {
    data.practice_tasks = taskPlan("practice");
    data.main_tasks = taskPlan("main");
  }
  const submit = $("create-batch-submit");
  submit.disabled = true;
  $("new-batch-status").textContent = "Creating collection batch…";
  try {
    const created = await send("create-batch", data);
    if (access.role !== "coordinator") access.batches = created.available_batches;
    updateBatchChoices(created.available_batches);
    await openBatch(created.batch);
    $("page-status").textContent = `Batch ${created.batch} created and shared with its assigned signers.`;
  } catch (error) { report(error, "new-batch-status"); }
  finally { submit.disabled = false; }
});

function render(activeLetter = selectedLetter()) {
  if (access.role === "locked") return;
  const coordinator = access.role === "coordinator";
  const reviewer = access.role === "reviewer";
  const configured = Boolean(state.config);
  const planning = state.phase === "planning";
  const typed = isTaskBatch();
  document.body.dataset.collectionKind = datasetKind();
  $("setup").hidden = configured || !coordinator;
  $("work").hidden = !configured;
  $("sheet").hidden = !configured || !coordinator;
  $("capture-and-progress").hidden = reviewer || planning;
  $("review-panel").hidden = planning || (!coordinator && !reviewer);
  $("plan-panel").hidden = !planning;
  $("invite-panel").hidden = !configured || !access.shared || !coordinator;
  $("review-invite-panel").hidden = !configured || !coordinator || !(access.review_invites || access.shared);
  $("add-signers-form").hidden = !coordinator || Boolean(state.config?.full_unlocked_at);
  $("sheet").href = api("labels.csv");
  $("phase").textContent = !configured ? "Setup needed" : planning ? "Awaiting reviewer confirmation" :
    state.phase === "pilot" ? "Practice round" : state.phase === "mixed" ? "Practice & main collection" : typed ? "Main collection" : "Full collection · A–Z";
  showWorkspace();
  renderBatchWorkspace();
  if (configured && coordinator) renderOverview();
  if (!configured) {
    showSetupTargets();
    buttons();
    return;
  }
  if (coordinator) {
    const assigned = Object.keys(state.grid);
    if (assigned.join() !== Array.from($("invite-signer").options, option => option.value).join()) {
      const inviteTarget = $("invite-signer").value;
      $("invite-signer").replaceChildren(...assigned.map((id) => new Option(id, id)));
      $("invite-signer").value = assigned.includes(inviteTarget) ? inviteTarget : assigned[0];
    }
  }
  if (planning) {
    $("plan-title").textContent = reviewer ? "Confirm the A–Z collection plan" : "Waiting for the NSL reviewer";
    $("plan-message").textContent = reviewer ? "Choose the agreed Nigerian Sign Language alphabet reference, the practice letters, and all movement-dependent letters before signers begin." :
      coordinator ? "The batch is ready for invitations. A reviewer can sign in and confirm the reference and practice letters. Capture will open automatically after confirmation." :
      "Your place in the batch is saved. The reviewer will confirm the signs and open the practice round. Return using your personal link to begin.";
    $("plan-form").hidden = !coordinator && !reviewer;
    $("plan-reviewer-field").hidden = reviewer;
    $("plan-form").elements.reviewer_id.disabled = reviewer;
    $("plan-form").elements.reviewer_id.required = !reviewer;
    if (state.full_targets) showFullTargets($("plan-targets"), state.full_targets);
    return;
  }
  $("signoff").hidden = !coordinator;
  if (coordinator) renderSignoffProgress();
  $("review-reference").textContent = typed ? datasetLabels[datasetKind()] : state.config.reference ? "Alphabet reference: " + state.config.reference : "";
  const reviewerInput = $("review-form").elements.reviewer_id;
  $("reviewer-field").hidden = reviewer;
  reviewerInput.required = !reviewer;
  reviewerInput.disabled = reviewer;
  if (reviewer) return;
  const assigned = Object.keys(state.grid);
  const lastSigner = selectedSigner();
  for (const id of ["signer", "progress-signer"]) {
    if (assigned.join() !== Array.from($(id).options, option => option.value).join()) {
      $(id).replaceChildren(...assigned.map((code) => new Option(code, code)));
    }
  }
  $("signer").value = assigned.includes(lastSigner) ? lastSigner : assigned[0];
  $("progress-signer").value = $("signer").value;
  const practice = capturePhase() === "pilot";
  $("participant-banner").textContent = (practice ? "Practice collection" : typed ? "Main collection" : "Full alphabet collection") + " · " + batch;
  $("progress-signer-field").hidden = !coordinator;
  $("team-progress").replaceChildren(...Object.entries(state.team_progress || {}).map(([signer, result]) => {
    const badge = elem("li", signer + " · " + result.collected + "/" + result.required + " saved · " + result.approved + " approved · " +
      (state.signer_phases[signer] === "full" ? "Main" : "Practice"));
    badge.toggleAttribute("data-current", signer === selectedSigner());
    return badge;
  }));
  $("sync-state").textContent = "Up to date";
  delete $("sync-state").dataset.state;
  const alphabet = allLetters();
  const letters = Object.keys(alphabet);
  const firstLeft = letters.find((letter) => alphabet[letter].some((task) => !done(task)));
  const selected = letters.includes(activeLetter) ? activeLetter : firstLeft || letters[0];
  $("letter").replaceChildren(...letters.map((letter) => new Option(
    taskName(letter) + (alphabet[letter].every(done) ? " · captured" : ""), letter,
  )));
  $("letter").value = selected;
  const tasks = alphabet[selected];
  const full = state.full_targets;
  $("progress-targets-title").textContent = typed ? "Main targets per signer" : "Full A–Z targets per signer";
  if (typed) {
    $("progress-targets").querySelector("[data-target-photos]").textContent = taskTargets(full.full);
    $("progress-targets").querySelector("[data-target-videos]").textContent = "";
  } else showFullTargets($("progress-targets"), full);
  $("full-target-note").textContent = practice ? "The table below shows your practice-round progress." : "";
  $("practice-notice").hidden = !practice;
  if (practice && typed) {
    $("practice-instructions").textContent = taskTargets(full.pilot);
    $("practice-full-targets").textContent = "After your practice is approved, unlock main collection to start your main tasks.";
  } else if (practice) {
    const fullPhotos = full.photos_per_view * full.photo_views;
    const videoCoverage = full.video_letters === full.letters ? "per letter" : "per movement letter";
    $("practice-instructions").textContent =
      "Save 1 photo at each angle and 1 front-view video for every practice letter.";
    $("practice-full-targets").textContent =
      "After your practice is approved and you unlock main collection, the full round asks for " + full.photos_per_view + " photos per angle (" +
      fullPhotos + " per letter) and " + full.videos_per_letter + " front-view videos " + videoCoverage + ".";
  }
  $("capture-choice-title").textContent = typed ? "Choose a recording task" : "Jump to another letter";
  $("progress-title").textContent = typed ? "Task checklist" : "Letter and angle checklist";
  $("progress-help").textContent = typed ? "Select a task to open it in Capture." : "Each cell shows saved takes toward the target. Select a letter to open it in Capture.";
  $("session-reference-tip").textContent = typed ? "Check the recording instructions on each task before capturing." : "Use your team’s NSL alphabet reference for the handshape and movement.";
  $("quality-prompt").textContent = typed ? "The take matches the assigned task" : "Correct sign and camera position";
  $("quality-video").textContent = typed ? "For video: the whole prompt is visible from start to finish" : "For video: the whole sign, from neutral to neutral";
  const neutralHand = $("hand").querySelector('[value="NONE"]');
  neutralHand.hidden = neutralHand.disabled = datasetKind() !== "gestures";
  if (neutralHand.disabled && $("hand").value === "NONE") $("hand").value = "";
  $("angle-list-title").textContent = typed ? "Targets for this task" : (practice ? "Practice checklist for " : "Full collection checklist for ") + selected;
  const photoGoal = tasks.filter(task => task.media_type === "image").reduce((total, task) => total + task.required, 0);
  const videoGoal = tasks.find(task => task.media_type === "video")?.required || 0;
  $("letter-targets").textContent = typed ? [photoGoal && mediaTarget(photoGoal, "photo"), videoGoal && mediaTarget(videoGoal, "video")].filter(Boolean).join(" · ") : photoGoal + " photos" +
    (videoGoal ? " and " + videoGoal + (videoGoal === 1 ? " front-view video" : " front-view videos") : "") +
    ". Perform the sign again for each take.";
  const current = currentTask();
  $("letter-mark").textContent = typed ? "▸" : selected;
  $("angle-title").textContent = current ? typed ? "Front camera position" : names(current) : "Capture targets met";
  $("angle-help").hidden = typed;
  $("angle-explain").textContent = current ? views[current.view][1] : `Choose another unfinished ${typed ? "task" : "letter"} to continue.`;
  document.querySelectorAll("#angle-map [data-angle]").forEach((node) =>
    node.classList.toggle("active", node.getAttribute("data-angle") === current?.view));
  const target = $("target");
  target.replaceChildren();
  if (current) {
    target.append(elem("strong", typed ? taskName(selected) : selected + " · " + names(current)));
    const type = current.media_type === "video" ? "Video take " : "Photo take ";
    const counter = (practice ? "Practice " + type.toLowerCase() : type) +
      (current.collected + 1) + " of " + current.required + (typed ? ". " : " at this angle. ");
    const instruction = typed ? current.prompt || "Capture the complete assigned prompt." : current.media_type === "video"
      ? "Start neutral, perform one complete sign, then return to neutral."
      : views[current.view][1] + " Keep your sign natural.";
    target.append(elem("p", counter + instruction));
  } else {
    target.append(elem("strong", taskName(selected) + " · Capture targets met"), elem("p", `Choose another ${typed ? "task" : "letter"} or check your progress.`));
  }
  $("angle-checklist").replaceChildren(...tasks.map((task) => {
    const item = elem("li");
    item.toggleAttribute("data-current", task === current);
    item.toggleAttribute("data-done", done(task));
    const saved = Math.min(task.collected, task.required);
    const count = practice ? saved + " of " + task.required : saved + "/" + task.required;
    item.append(elem("span", typed ? (task.media_type === "video" ? "Videos" : "Photos") : names(task)),
      elem("span", count + " saved · " + task.approved + " approved"));
    return item;
  }));
  const complete = letters.filter((letter) => alphabet[letter].every(done)).length;
  const totals = (kind) => Object.values(alphabet).flat().filter((task) => task.media_type === kind)
    .reduce(([count, required], task) => [count + Math.min(task.collected, task.required), required + task.required], [0, 0]);
  const photo = totals("image"), video = totals("video");
  $("signer-progress").textContent = selectedSigner() + ": " + complete + "/" + letters.length + (typed ? " tasks · " : " letters · ") +
    photo[0] + "/" + photo[1] + " photos · " + video[0] + "/" + video[1] + " videos";
  const totalGoal = photo[1] + video[1];
  const totalDone = photo[0] + video[0];
  $("capture-progress").max = totalGoal || 1;
  $("capture-progress").value = totalDone;
  $("capture-percent").textContent = (totalGoal ? Math.round((totalDone / totalGoal) * 100) : 0) + "%";
  $("batch-totals").textContent = state.total_saved + " in sheet · " + state.flags + " flagged or rejected";
  $("alphabet-progress-head").hidden = typed;
  $("task-progress-head").hidden = !typed;
  $("matrix").replaceChildren(...letters.map((letter) => {
    const row = elem("tr");
    row.toggleAttribute("data-current", letter === selected);
    const th = elem("th");
    th.scope = "row";
    const button = elem("button", taskName(letter));
    button.type = "button";
    button.setAttribute("aria-label", "Open capture for " + (typed ? taskName(letter) : "letter " + letter));
    button.disabled = Boolean(take || draft || busy);
    button.addEventListener("click", () => {
      if (!take && !draft && !busy) {
        render(letter);
        openWorkspace("capture");
      }
    });
    th.append(button);
    row.append(th);
    const tasks = alphabet[letter];
    const cells = typed ? [tasks.find(task => task.media_type === "image"), tasks.find(task => task.media_type === "video")] : tasks;
    cells.forEach((task) => {
      const cell = elem("td", task ? Math.min(task.collected, task.required) + "/" + task.required : "—");
      if (task) cell.className = done(task) ? "done" : "missing";
      row.append(cell);
    });
    if (!typed && tasks.length === 6) row.append(elem("td", "Not required"));
    return row;
  }));
  buttons();
  renderPilotAction();
}

function report(error, where = "page-status") {
  $(where).textContent = error.message || "Something went wrong. Try again.";
  if (where === "capture-status") $(where).dataset.tone = "error";
}

async function openBatch(requested) {
  if (take || draft || busy || starting || reviewSaving) return;
  const allowed = access.batches || (access.batch ? [access.batch] : []);
  const next = requested || (access.role === "coordinator" ? $("batch-id").value.trim() : allowed.includes(batch) ? batch : allowed[0]);
  if (typeof next !== "string" || !coded.test(next)) return report(new Error("Enter a coded batch ID, such as batch01."));
  const previous = batch;
  const previousWorkspace = workspace;
  try {
    batch = next;
    const nextState = await request("state");
    sessionReady = false;
    closeReview();
    stopCamera();
    $("review-list").replaceChildren();
    $("review-more").hidden = true;
    $("review-status").textContent = "";
    $("signoff-status").textContent = "";
    $("invite-result").hidden = true;
    $("invite-link").value = "";
    $("invite-status").textContent = "";
    $("active-signers").textContent = "";
    $("review-invite-result").hidden = true;
    $("review-invite-link").value = "";
    $("review-invite-status").textContent = "";
    $("active-reviewers").textContent = "";
    $("consent").value = "";
    $("hand").value = "";
    state = nextState;
    batchFormSource = "";
    workspace = previousWorkspace === "statistics" ? "statistics" : "";
    $("batch-id").value = batch;
    updateBatchChoices(nextState.available_batches || allowed, true);
    $("participant-batch").value = batch;
    if (access.role !== "coordinator") access.batches = availableBatches;
    const url = new URL(location.href);
    url.searchParams.set("batch", batch);
    history.replaceState(null, "", url);
    $("page-status").textContent = "";
    render("");
    if (access.role === "coordinator" && state.config) refreshActiveInvitations();
    if (workspace === "review") {
      $("review-filter").value = "pending";
      $("review-stage").value = "all";
      await loadReview();
    } else if (workspace === "statistics") await loadStatistics();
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
$("participant-batch-form").addEventListener("submit", event => {
  event.preventDefault();
  openBatch($("participant-batch").value);
});
$("setup-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const data = formData(event.currentTarget);
  data.motion_confirmed = data.motion_confirmed === "on";
  data.defer_review = event.submitter?.id === "create-draft";
  try {
    state = await send("setup", data);
    $("page-status").textContent = data.defer_review ? "Batch created. Invite your signers and reviewers." :
      "Practice round created.";
    render("");
    if (data.defer_review) openWorkspace("access");
    refreshActiveInvitations();
  } catch (error) { report(error); }
});
$("plan-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const data = formData(form);
  data.motion_confirmed = data.motion_confirmed === "on";
  const submit = form.querySelector("button");
  submit.disabled = true;
  try {
    state = await send("confirm-plan", data);
    form.reset();
    $("page-status").textContent = "Plan confirmed. Signers can now begin the practice round.";
    render("");
    if (workspace === "review") await loadReview();
  } catch (error) { report(error, "plan-status"); }
  finally { submit.disabled = false; }
});
$("setup-form").elements.video_plan.addEventListener("change", showSetupTargets);
$("setup-form").elements.motion_letters.addEventListener("input", showSetupTargets);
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
function updateSelectedSigner() {
  sessionReady = false;
  $("consent").value = "";
  $("hand").value = "";
  $("variant").value = "";
  render("");
}
$("signer").addEventListener("change", updateSelectedSigner);
$("progress-signer").addEventListener("change", event => {
  $("signer").value = event.target.value;
  updateSelectedSigner();
});
$("letter").addEventListener("change", () => render());

function updatePreviewAspect() {
  const media = draft ? $(draft.media_type === "video" ? "video-review" : "photo-review") : stream ? cam : null;
  const width = media?.videoWidth || media?.naturalWidth;
  const height = media?.videoHeight || media?.naturalHeight;
  $("capture-view").style.aspectRatio = width && height ? `${width} / ${height}` : "";
}

cam.addEventListener("loadedmetadata", updatePreviewAspect);
cam.addEventListener("resize", updatePreviewAspect);
$("photo-review").addEventListener("load", updatePreviewAspect);
$("video-review").addEventListener("loadedmetadata", updatePreviewAspect);

$("show-landmarks").addEventListener("change", async event => {
  const control = event.currentTarget;
  const status = $("landmark-status");
  if (!control.checked || landmarkPreview) {
    landmarkPreview?.sync();
    return;
  }
  status.textContent = "Loading tracking…";
  try {
    const {LandmarkPreview} = await import("/landmark-preview.mjs");
    landmarkPreview ||= new LandmarkPreview(cam, $("landmark-overlay"), control, status, $("hand"));
    landmarkPreview.sync();
  } catch {
    control.checked = false;
    status.textContent = "Tracking unavailable. You can still capture.";
  }
});

document.addEventListener("visibilitychange", () => landmarkPreview?.sync());

$("start-camera").addEventListener("click", async () => {
  if (stream || starting) return;
  starting = true;
  $("camera-state").textContent = "Requesting camera…";
  buttons();
  try {
    const phone = matchMedia("(max-width: 720px), (pointer: coarse)").matches;
    const portrait = phone && matchMedia("(orientation: portrait)").matches;
    stream = await navigator.mediaDevices.getUserMedia({
      video: {width: {ideal: portrait ? 1080 : 1920}, height: {ideal: portrait ? 1440 : 1080},
        ...(phone ? {resizeMode: {ideal: "none"}} : {}), frameRate: {ideal: 30}, facingMode: $("camera-facing").value},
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
    $("camera-state").dataset.state = "live";
  } catch (error) {
    stopCamera();
    $("camera-state").textContent = "Camera unavailable";
    $("camera-state").dataset.state = "error";
    $("capture-status").textContent = error.name === "NotAllowedError"
      ? "Allow camera access for this local page, then try again."
      : "Open in Chrome and check that the camera is connected.";
    $("capture-status").dataset.tone = "error";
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
  delete $("camera-state").dataset.state;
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
  return {signer_id: selectedSigner(), session_id, consent_ref, variant_id, mirrored: String($("mirrored").checked)};
}

function captureMetadata(task) {
  const details = sessionDetails();
  const hand = $("hand");
  if (!details || !hand.reportValidity()) return null;
  return {...details, signing_hand: hand.value, sample_id: crypto.randomUUID(),
    label: selectedLetter(), view: task.view, phase: capturePhase()};
}

function showDraft(blob, meta, type) {
  draft = {blob, meta, media_type: type, url: URL.createObjectURL(blob)};
  $(type === "image" ? "photo-review" : "video-review").src = draft.url;
  $("capture-notes").value = "";
  $("capture-status").textContent = "Review this " + (type === "image" ? "photo" : "video") + " for " +
    taskName(meta.label) + " at " + views[meta.view][0] + ". It has not been saved.";
  $("capture-status").dataset.tone = "review";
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
        $("capture-status").dataset.tone = "error";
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
    $("capture-status").textContent = isTaskBatch() ? "Recording. Complete the assigned prompt before stopping." : "Recording one sign. Start and finish in neutral.";
    $("capture-status").dataset.tone = "recording";
    buttons();
  } catch {
    report(new Error("This browser could not start recording. Use your device’s camera or choose a saved clip."), "capture-status");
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
  if (!item || !pending || draft || take || pending.meta.phase !== capturePhase() ||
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
    let payload = draft.blob;
    const chunkBytes = state.upload_chunk_bytes;
    if (chunkBytes && payload.size > chunkBytes) {
      const parts = Math.ceil(payload.size / chunkBytes);
      for (let part = 0; part < parts; part++) {
        $("capture-status").textContent = `Uploading part ${part + 1} of ${parts}…`;
        const fields = {signer_id: meta.signer_id, sample_id: meta.sample_id, part, parts};
        await request("chunk", {method: "POST", headers: {"Content-Type": "application/octet-stream",
          "X-NSL-Capture": encodeURIComponent(JSON.stringify(fields))}, body: payload.slice(part * chunkBytes, (part + 1) * chunkBytes)});
      }
      meta.parts = parts;
      payload = new Blob([], {type: media});
    }
    $("capture-status").textContent = "Saving your capture and label…";
    const headers = {"Content-Type": media};
    if (chunkBytes) headers["X-NSL-Capture"] = encodeURIComponent(JSON.stringify(meta));
    const result = await request("take", {method: "POST", headers, body: payload}, chunkBytes ? {} : meta);
    state = result.state;
    clearDraft();
    const alphabet = allLetters();
    const remaining = alphabet[meta.label]?.some((task) => !done(task)) ? meta.label
      : Object.keys(alphabet).find((label) => label > meta.label && alphabet[label].some((task) => !done(task)))
        || Object.keys(alphabet).find((label) => alphabet[label].some((task) => !done(task))) || meta.label;
    $("capture-status").textContent = confirmed
      ? "Saved ✓ " + (result.take.task_title || result.take.label) + " · " + names(result.take) + " · " + result.take.take +
        (isTaskBatch() ? ". Continue to your next take." : ". Relax your hands, then make the next sign again.")
      : "Saved as needs review. This take has not filled the required count.";
    $("capture-status").dataset.tone = confirmed ? "saved" : "review";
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
  delete $("capture-status").dataset.tone;
});

function closeReview() {
  faceExtraction?.abort();
  faceExtraction = null;
  faceDraft = null;
  $("face-form").hidden = true;
  reviewing = null;
  if (reviewURL) URL.revokeObjectURL(reviewURL);
  reviewURL = "";
  $("review-media").replaceChildren();
  $("review-workspace").removeAttribute("data-selected");
  $("review-empty").hidden = false;
  $("review-detail").hidden = true;
  $("review-form").hidden = true;
  $("review-history").hidden = true;
  $("saved-annotation").hidden = true;
  $("review-action-status").textContent = "";
  delete $("review-action-status").dataset.error;
  document.querySelectorAll("#review-list button[aria-current]").forEach(button => button.removeAttribute("aria-current"));
}

const reviewMedia = () => $("review-media").querySelector("video, img");
function faceDuration() {
  return Number(reviewing?.duration_seconds) || (Number.isFinite(reviewMedia()?.duration) ? reviewMedia().duration : 0);
}

function addFaceEvent(values = {}) {
  const item = $("face-event-template").content.firstElementChild.cloneNode(true);
  const field = name => item.querySelector(`[data-face-field="${name}"]`);
  for (const [name, value] of Object.entries(values)) if (field(name)) field(name).value = value;
  const video = reviewing?.media_type === "video";
  item.querySelector("[data-face-time]").hidden = !video;
  if (video) {
    field("start").value = values.start ?? 0;
    field("end").value = values.end ?? (faceDuration() || "");
    for (const button of item.querySelectorAll("[data-face-mark]")) button.addEventListener("click", () => {
      const media = reviewMedia();
      if (media instanceof HTMLVideoElement && Number.isFinite(media.currentTime)) {
        field(button.dataset.faceMark).value = Math.round(media.currentTime * 1000) / 1000;
        faceDraft.dirty = true;
      }
    });
  }
  item.querySelector("[data-face-remove]").addEventListener("click", () => { item.remove(); faceDraft.dirty = true; });
  $("face-events").append(item);
}

function faceStatusChanged() {
  const show = ["present", "uncertain"].includes($("face-status").value);
  $("face-event-section").hidden = !show;
  if (show && !$("face-events").childElementCount && $("face-status").value === "present") addFaceEvent();
}

function openFaceAnnotation(item) {
  faceDraft = {dirty: false, tracking: null};
  $("face-form").hidden = false;
  $("face-events").replaceChildren();
  $("face-status").value = item.face_status || "unreviewed";
  $("auto-face-track").checked = true;
  $("face-reviewer-field").hidden = access.role !== "coordinator";
  $("face-reviewer-code").value = item.face_reviewer_id || $("review-form").elements.reviewer_id.value || "";
  try { for (const event of JSON.parse(item.face_events || "[]")) addFaceEvent(event); } catch { /* Older records have no facial events. */ }
  faceStatusChanged();
  $("face-tracking-status").textContent = item.face_tracking_frames ? `${item.face_detected_frames}/${item.face_tracking_frames} sampled frames contain a detected face.` : "No tracking data generated.";
  $("face-save-status").textContent = item.face_reviewed_at_utc ? `Saved by ${item.face_reviewer_id}.` : "";
  $("extract-face").disabled = false;
  $("cancel-face").hidden = true;
  $("face-save").disabled = false;
}

$("face-form").addEventListener("input", () => { if (faceDraft) faceDraft.dirty = true; });
$("face-status").addEventListener("change", () => { faceStatusChanged(); if (faceDraft) faceDraft.dirty = true; });
$("add-face-event").addEventListener("click", () => {
  if ($("face-events").childElementCount >= 30) return;
  addFaceEvent();
  faceDraft.dirty = true;
});

async function generateFaceTrack() {
  if (!reviewing || !faceDraft || faceExtraction) return;
  const media = reviewMedia();
  if (!media) return;
  const draft = faceDraft;
  const controller = new AbortController();
  faceExtraction = controller;
  $("extract-face").disabled = true;
  $("cancel-face").hidden = false;
  $("face-save").disabled = true;
  $("face-tracking-status").textContent = "Loading facial tracking model…";
  try {
    const {extractFaceTrack} = await import("/face-extract.mjs");
    const tracking = await extractFaceTrack(media, Number(reviewing?.duration_seconds), controller.signal, (completed, total) => {
      if (faceDraft === draft) $("face-tracking-status").textContent = `Extracting face tracking · ${completed}/${total} frames`;
    });
    if (faceDraft !== draft) return;
    draft.tracking = tracking;
    draft.dirty = true;
    const detected = tracking.frames.filter(frame => frame.landmarks).length;
    $("face-tracking-status").textContent = `${detected}/${tracking.frames.length} frames contain a detected face. Ready to save with the annotation.`;
  } catch (error) {
    if (faceDraft === draft) $("face-tracking-status").textContent = error.message || "Facial tracking unavailable. You can still add a caption.";
  } finally {
    if (faceExtraction === controller) {
      faceExtraction = null;
      $("extract-face").disabled = reviewSaving;
      $("cancel-face").hidden = true;
      $("face-save").disabled = reviewSaving;
    }
  }
}
$("extract-face").addEventListener("click", () => { if (!reviewSaving) generateFaceTrack(); });
$("cancel-face").addEventListener("click", () => faceExtraction?.abort());

async function saveFaceAnnotation() {
  const status = $("face-status").value;
  const events = [];
  const video = reviewing.media_type === "video";
  const line = text => text.replace(/[\r\n\t]+/g, " ").trim();
  if (["present", "uncertain"].includes(status)) {
    for (const row of $("face-events").children) {
      const value = name => row.querySelector(`[data-face-field="${name}"]`).value;
      const event = {region: value("region"), gesture: line(value("gesture")), meaning: line(value("meaning"))};
      if (video) {
        if (!value("start") || !value("end")) throw new Error("Enter both facial gesture timestamps.");
        event.start = Number(value("start"));
        event.end = Number(value("end"));
      }
      events.push(event);
    }
  }
  if (status === "present" && !events.length) throw new Error("Add at least one facial gesture.");
  if (events.some(event => !event.gesture || (video && !(event.start >= 0 && event.end > event.start)))) {
    throw new Error("Describe each facial gesture and enter a valid video time range.");
  }
  const reviewer = access.role === "coordinator" ? $("face-reviewer-code").value.trim() || $("review-form").elements.reviewer_id.value.trim() : access.reviewer_id;
  if ($("auto-face-track").checked && status !== "unreviewed" && !faceDraft.tracking && !reviewing.face_tracking_frames) {
    await generateFaceTrack();
  }
  const result = await send("face", {sample_id: reviewing.sample_id, reviewer_id: reviewer, face_status: status,
    face_events: events, ...(faceDraft.tracking ? {tracking: faceDraft.tracking} : {})});
  state = result.state;
  Object.assign(reviewing, result.face);
  faceDraft.dirty = false;
  faceDraft.tracking = null;
  $("face-save-status").textContent = "Facial annotation saved to dataset.";
  if (result.face.face_tracking_frames) $("face-tracking-status").textContent = `${result.face.face_detected_frames}/${result.face.face_tracking_frames} tracked frames saved.`;
}

function lockFaceInputs(locked) {
  for (const control of $("face-form").querySelectorAll("input, select, textarea, button:not(#cancel-face)")) control.disabled = locked;
}

$("face-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (!reviewing || !faceDraft || faceExtraction || reviewSaving) return;
  reviewSaving = true;
  lockFaceInputs(true);
  $("face-save-status").textContent = "Saving facial annotation…";
  try { await saveFaceAnnotation(); } catch (error) { report(error, "face-save-status"); }
  finally { reviewSaving = false; lockFaceInputs(false); }
});

function showAnnotation(item) {
  const form = $("review-form");
  const typed = Boolean(item.dataset_type && item.dataset_type !== "alphabet");
  const video = typed && item.media_type === "video";
  const fieldset = $("annotation-fields");
  fieldset.hidden = fieldset.disabled = !typed;
  $("annotation-time").hidden = $("annotation-time").disabled = !video;
  if (!typed) return;
  $("translation-title").textContent = item.dataset_type === "sentences" ? "Written translation" : "Translation (optional)";
  form.elements.annotation_label.value = item.annotation_label || item.task_title || "";
  form.elements.translation.value = item.translation || "";
  form.elements.translation_language.value = item.translation_language || "en";
  if (video) {
    const duration = Number(item.duration_seconds);
    form.elements.start_seconds.max = form.elements.end_seconds.max = duration;
    form.elements.start_seconds.value = item.start_seconds || "0";
    form.elements.end_seconds.value = item.end_seconds || item.duration_seconds;
    $("annotation-duration").textContent = `Clip duration ${duration.toFixed(3).replace(/\.?0+$/, "")} seconds. Pause the video to mark each boundary.`;
  }
  const saved = [["Label", item.annotation_label], ["Translation", item.translation], ["Language", item.translation_language],
    ["Time range", item.end_seconds ? `${item.start_seconds}–${item.end_seconds} seconds` : ""]].filter(([, value]) => value);
  $("saved-annotation").hidden = !saved.length;
  $("saved-annotation-details").replaceChildren(...saved.flatMap(([label, value]) => [elem("dt", label), elem("dd", value)]));
}

document.querySelectorAll("[data-mark-time]").forEach(button => button.addEventListener("click", () => {
  const video = $("review-media").querySelector("video");
  if (!video || video.readyState < 1 || !reviewing) return;
  const time = Math.min(video.currentTime, Number(reviewing.duration_seconds));
  $("review-form").elements[button.dataset.markTime].value = String(Math.round(time * 1000) / 1000);
}));

async function chooseReview(item) {
  if (reviewSaving) return;
  closeReview();
  reviewing = item;
  $("review-workspace").setAttribute("data-selected", "");
  $("review-empty").hidden = true;
  $("review-detail").hidden = false;
  document.querySelectorAll("#review-list button[data-sample]").forEach(button => {
    if (button.dataset.sample === item.sample_id) button.setAttribute("aria-current", "true");
  });
  $("review-name").textContent = [item.task_title || "Letter " + item.label, item.media_type === "image" ? "Photo · " + names(item) : names(item),
    item.signer_id, item.take].join(" · ");
  $("review-current-status").textContent = reviewLabels[item.review_status] || item.review_status;
  $("review-current-status").dataset.status = item.review_status;
  const hand = {L: "Left", R: "Right", BOTH: "Both", NONE: "None"}[item.signing_hand];
  const details = ["Signing hand: " + hand, "Mirrored: " + (item.mirrored === "true" ? "Yes" : "No")];
  if (item.requires_motion) details.push("Motion required: " + (item.requires_motion === "true" ? "Yes" : "No"));
  if (item.task_prompt) details.push("Recording prompt: " + item.task_prompt);
  if (item.variant_id) details.push("Variant: " + item.variant_id);
  if (item.notes) details.push("Capture note: " + item.notes);
  $("review-context").textContent = details.join(" · ");
  $("review-history").hidden = !item.reviewer_id && !item.review_notes;
  $("review-history-note").textContent = [item.reviewer_id, item.review_notes || "No note added"].filter(Boolean).join(" · ");
  $("review-media").replaceChildren(elem("p", "Opening " + (item.media_type === "video" ? "video" : "photo") + "…"));
  if (matchMedia("(max-width: 720px)").matches) {
    $("review-detail").scrollIntoView({block: "start"});
    $("review-back").focus({preventScroll: true});
  }
  try {
    const reply = await fetch(api("media", {sample: item.sample_id}));
    if (!reply.ok) throw new Error("The media file could not be opened.");
    const first = await reply.blob();
    const count = Number(reply.headers.get("X-NSL-Media-Parts") || 1);
    const parts = [first];
    for (let part = 1; part < count; part++) {
      if (reviewing !== item) return;
      const next = await fetch(api("media", {sample: item.sample_id, part}));
      if (!next.ok) throw new Error("The media file could not be opened.");
      parts.push(await next.blob());
    }
    const blob = new Blob(parts, {type: first.type});
    if (reviewing !== item) return;
    reviewURL = URL.createObjectURL(blob);
    const media = elem(item.media_type === "video" ? "video" : "img");
    media.src = reviewURL;
    if (item.media_type === "video") {
      media.controls = true;
      media.playsInline = true;
      media.preload = "metadata";
    }
    else media.alt = "Capture for " + (item.task_title || "letter " + item.label);
    $("review-media").replaceChildren(media);
    const readOnly = (item.collection_stage === "pilot" && state.signer_phases?.[item.signer_id] === "full") ||
      (access.role === "reviewer" && !["pending", "needs_review"].includes(item.review_status));
    const form = $("review-form");
    $("review-form").hidden = readOnly;
    const previousDecision = access.role === "reviewer" || item.review_status === "pending" ? "" : item.review_status;
    for (const option of form.elements.review_status) option.checked = option.value === previousDecision;
    form.elements.review_notes.value = item.review_notes || "";
    if (access.role === "coordinator" && !form.elements.reviewer_id.value) {
      form.elements.reviewer_id.value = state.config.motion_reviewer_id || "";
    }
    showAnnotation(item);
    openFaceAnnotation(item);
    updateReviewDecision();
  } catch (error) {
    if (reviewing === item) $("review-media").replaceChildren(elem("p", error.message || "Could not open this capture."));
  }
}

async function loadReview(append = false) {
  if (reviewSaving) return;
  const version = ++reviewRequest;
  const batchAtRequest = batch;
  const filter = $("review-filter").value;
  const stage = $("review-stage").value;
  $("review-queue-title").textContent = filter === "needs_review" ? "Takes needing review" : reviewLabels[filter] + " takes";
  document.querySelectorAll("[data-review-filter]").forEach(button =>
    button.setAttribute("aria-pressed", String(button.dataset.reviewFilter === filter)));
  if (!append) {
    reviewOffset = 0;
    closeReview();
    $("review-list").replaceChildren();
    $("review-status").textContent = "Loading takes…";
    $("review-more").hidden = true;
  }
  const offset = reviewOffset;
  try {
    const result = await request("review", {}, {status: filter, phase: stage, offset});
    if (version !== reviewRequest || batch !== batchAtRequest || $("review-filter").value !== filter || $("review-stage").value !== stage || access.role === "locked") return;
    result.items.forEach((item) => {
      const row = elem("li");
      const button = elem("button");
      button.type = "button";
      button.className = "review-card";
      button.dataset.sample = item.sample_id;
      const letter = elem("span", item.label);
      letter.className = "review-card-letter";
      const copy = elem("span");
      copy.className = "review-card-copy";
      copy.append(elem("strong", item.task_title || (item.media_type === "image" ? "Photo · " + names(item) : names(item))),
        elem("small", [item.task_title ? (item.media_type === "image" ? "Photo" : "Video") : "", item.signer_id, item.take,
          item.collection_stage === "full" ? "Main" : "Practice"].filter(Boolean).join(" · ")));
      const arrow = elem("span", "›");
      arrow.className = "review-card-arrow";
      arrow.setAttribute("aria-hidden", "true");
      button.append(letter, copy, arrow);
      button.addEventListener("click", () => chooseReview(item));
      row.append(button);
      $("review-list").append(row);
    });
    reviewOffset = offset + result.items.length;
    $("review-more").hidden = reviewOffset >= result.total;
    $("review-status").textContent = result.total ? reviewOffset + " of " + result.total + " items in this queue." : "No items in this queue.";
  } catch (error) { if (version === reviewRequest) report(error, "review-status"); }
}

$("review-filters").addEventListener("submit", (event) => {
  event.preventDefault();
  loadReview();
});
$("review-stage").addEventListener("change", () => loadReview());
document.querySelectorAll("[data-review-filter]").forEach(button => button.addEventListener("click", () => {
  if (reviewSaving) return;
  $("review-filter").value = button.dataset.reviewFilter;
  loadReview();
}));
$("review-back").addEventListener("click", () => {
  if (reviewSaving) return;
  const selected = $("review-list").querySelector('[aria-current="true"]');
  closeReview();
  selected?.focus();
});
$("review-more").addEventListener("click", () => loadReview(true));

function updateReviewDecision() {
  const form = $("review-form");
  const decision = form.elements.review_status.value;
  const requiresNote = decision === "rejected" || decision === "needs_review";
  form.elements.review_notes.required = requiresNote;
  $("review-note-requirement").textContent = requiresNote ? "Required" : "Optional for approval";
  $("review-submit").textContent = {approved: "Save approval", rejected: "Save rejection", needs_review: "Save for further review"}[decision] || "Save decision";
  $("review-action-status").textContent = "";
  delete $("review-action-status").dataset.error;
}
$("decision-options").addEventListener("change", updateReviewDecision);

$("review-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = $("review-submit");
  const status = $("review-action-status");
  if (!reviewing || form.hidden || reviewSaving) return;
  if (faceExtraction) return report(new Error("Finish or cancel facial tracking before saving this decision."), "review-action-status");
  const decision = formData(form);
  decision.review_notes = decision.review_notes.replace(/\r?\n/g, " ").trim();
  if (decision.translation !== undefined) decision.translation = decision.translation.replace(/[\r\n\t]+/g, " ").trim();
  let message = "";
  if (access.role === "coordinator" && !coded.test(decision.reviewer_id.trim())) message = "Enter your reviewer code, such as REV01.";
  else if (!["approved", "rejected", "needs_review"].includes(decision.review_status)) message = "Choose Approve, Reject or Needs review.";
  else if (decision.review_status !== "approved" && !decision.review_notes) message = "Add a short reason below your decision before saving.";
  if (message) {
    status.textContent = message;
    status.dataset.error = "true";
    if (decision.review_status && !decision.review_notes && decision.review_status !== "approved") form.elements.review_notes.focus();
    return;
  }
  if (decision.reviewer_id) decision.reviewer_id = decision.reviewer_id.trim();
  reviewSaving = true;
  lockFaceInputs(true);
  submit.disabled = true;
  $("decision-options").disabled = true;
  $("annotation-fields").disabled = true;
  form.elements.review_notes.disabled = true;
  status.textContent = "Saving your decision…";
  delete status.dataset.error;
  try {
    if (faceDraft?.dirty) await saveFaceAnnotation();
    state = await send("review", {...decision, sample_id: reviewing.sample_id});
    render();
    reviewSaving = false;
    await loadReview();
    $("review-status").textContent = "Decision saved. " + $("review-status").textContent;
    if (matchMedia("(max-width: 720px)").matches) $("review-queue-title").scrollIntoView({block: "nearest"});
  } catch (error) {
    report(error, "review-action-status");
    status.dataset.error = "true";
  } finally {
    reviewSaving = false;
    lockFaceInputs(false);
    submit.disabled = false;
    $("decision-options").disabled = false;
    $("annotation-fields").disabled = $("annotation-fields").hidden;
    form.elements.review_notes.disabled = false;
  }
});
window.addEventListener("pagehide", () => {
  if (take) take.discarded = true;
  stopCamera();
  clearDraft();
  closeReview();
});

function showAccess() {
  document.body.dataset.role = access.role;
  const locked = access.role === "locked";
  $("access-panel").hidden = !locked;
  $("local-nav").hidden = access.shared || locked;
  $("sign-out").hidden = locked || !access.shared;
  $("batch-form").hidden = access.role !== "coordinator";
  $("participant-batch-form").hidden = locked || access.role === "coordinator";
  $("rail-account").hidden = locked;
  $("account-name").textContent = access.reviewer_id || access.signer_id || "InCon team";
  $("account-role").textContent = {reviewer: "Reviewer", signer: "Signer", coordinator: "Coordinator"}[access.role] || "";
  $("account-icon").textContent = {reviewer: "R", signer: "S", coordinator: "C"}[access.role] || "";
  if (locked) {
    $("setup").hidden = true;
    $("work").hidden = true;
    showWorkspace();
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
  if (reviewSaving) return report(new Error("Wait for your review decision to finish saving."), "review-action-status");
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
    showActiveInvitations("active-signers", result.active);
    $("invite-result").hidden = !result.link;
    $("invite-link").value = result.link || "";
    $("invite-status").textContent = (action === "generate" ? signer_id + " link ready. Copy it now; the raw link is not stored." :
      signer_id + " access revoked.") + (result.active.length ? " Active: " + result.active.join(", ") + "." : "");
  } catch (error) { report(error, "invite-status"); }
}

function showActiveInvitations(id, active) {
  $(id).textContent = active.length ? "Active links: " + active.join(", ") + "." : "No active links yet.";
}

async function refreshActiveInvitations() {
  const requestedBatch = batch;
  const update = async (endpoint, id) => {
    try {
      const result = await phone(endpoint, undefined, {batch: requestedBatch});
      if (requestedBatch === batch && access.role === "coordinator") showActiveInvitations(id, result.active);
    } catch (error) {
      if (requestedBatch === batch && access.role === "coordinator") report(error, id);
    }
  };
  if (access.shared) await update("invites", "active-signers");
  if (access.review_invites || access.shared) await update("reviewer-invites", "active-reviewers");
}

$("add-signers-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  try {
    state = await send("add-signers", formData(form));
    form.reset();
    render();
    $("invite-status").textContent = "Signer roster updated. Choose a signer to create their link.";
  } catch (error) { report(error, "invite-status"); }
});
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

async function manageReviewerInvite(action) {
  const id = $("invite-reviewer").value.trim();
  if (!coded.test(id)) return report(new Error("Enter a reviewer code such as REV01."), "review-invite-status");
  $("review-invite-result").hidden = true;
  $("review-invite-link").value = "";
  try {
    const result = await phone("reviewer-invites", {batch, reviewer_id: id, action});
    showActiveInvitations("active-reviewers", result.active);
    $("review-invite-result").hidden = !result.link;
    $("review-invite-link").value = result.link || "";
    $("review-invite-status").textContent = action === "generate"
      ? "Link ready for " + id + ". Copy it now and share it privately."
      : "Revoked the link for " + id + ".";
  } catch (error) { report(error, "review-invite-status"); }
}

$("review-invite-form").addEventListener("submit", (event) => {
  event.preventDefault();
  manageReviewerInvite("generate");
});
$("revoke-review-invite").addEventListener("click", () => manageReviewerInvite("revoke"));
$("copy-review-invite").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText($("review-invite-link").value);
    $("review-invite-status").textContent = "Reviewer link copied.";
  } catch {
    $("review-invite-link").select();
    $("review-invite-status").textContent = "Copy the selected link to share it privately.";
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
    let assignmentsChanged = false;
    if (latest.available_batches) {
      assignmentsChanged = updateBatchChoices(latest.available_batches);
      if (access.role !== "coordinator") access.batches = availableBatches;
    }
    if (!latest.unchanged) {
      state = latest;
      render();
      if (workspace === "review" && !reviewing) loadReview();
    }
    $("sync-state").textContent = "Up to date";
    delete $("sync-state").dataset.state;
    if (workspace === "statistics" && (assignmentsChanged || !latest.unchanged || Date.now() >= statisticsRefreshAt)) await loadStatistics(!assignmentsChanged);
  } catch (error) {
    if (batch !== batchId || state !== previous || take || draft || busy) return;
    if (error.status === 401) {
      stopCamera();
      closeReview();
      access = {role: "locked", shared: true};
      showAccess();
      report(error);
    } else {
      $("sync-state").textContent = "Offline · retrying";
      $("sync-state").dataset.state = "offline";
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
    else $("page-status").textContent = "";
  } catch (error) { report(error); }
}

document.addEventListener("visibilitychange", synchronise);
function scheduleSync() {
  setTimeout(async () => {
    await synchronise();
    scheduleSync();
  }, state?.upload_chunk_bytes ? 8000 : 3500);
}
scheduleSync();
boot();
