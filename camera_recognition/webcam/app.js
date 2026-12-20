"use strict";

const byId = (id) => document.getElementById(id);
const video = byId("video");
const startButton = byId("start");
const stopButton = byId("stop");
const threshold = byId("threshold");
const originalNote = byId("note").textContent;
const canvas = document.createElement("canvas");
const ctx = canvas.getContext("2d", { alpha: false });
let labels = [];
let camera = null;
let session = null;
let timer = null;
let recent = [];
let take = null;
let draft = null;
let saving = false;
let maxSeconds = 12;

const recordButton = byId("record");
const clipForm = byId("clip-form");
const recordStatus = byId("record-status");
const idPattern = /^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$/;

const labelName = (name) => name.replace(/_+/g, " ");
const percent = (score) => Math.round(score * 100) + "%";

function render() {
  const limit = Number(threshold.value);
  byId("threshold-value").textContent = limit + "%";
  if (recent.length === 0) return;
  const top = labels.map((label, index) => ({
    label,
    score: recent.reduce((sum, frame) => sum + frame[index], 0) / recent.length,
  })).sort((a, b) => b.score - a.score).slice(0, 3);
  const confident = top[0].score >= limit / 100;
  byId("prediction").textContent = confident ? labelName(top[0].label) : "Uncertain";
  byId("prediction").classList.toggle("uncertain", !confident);
  byId("score").textContent = confident ? percent(top[0].score) + " model score" : "No guess met the minimum score.";
  byId("guesses").replaceChildren(...top.map(({label, score}) => {
    const item = document.createElement("li");
    const text = document.createElement("span");
    const number = document.createElement("strong");
    text.textContent = labelName(label);
    number.textContent = percent(score);
    item.append(text, number);
    return item;
  }));
}

function stop(status = "Camera off", note = originalNote) {
  if (session) session.abort();
  session = null;
  clearTimeout(timer);
  finishTake();
  const stream = camera;
  camera = null;
  if (stream) stream.getTracks().forEach((track) => track.stop());
  video.srcObject = null;
  video.hidden = true;
  byId("placeholder").hidden = false;
  recent = [];
  byId("guesses").replaceChildren();
  byId("prediction").textContent = "Waiting for camera";
  byId("prediction").classList.remove("uncertain");
  byId("score").textContent = "Scores will appear when the camera starts.";
  byId("status").textContent = status;
  byId("note").textContent = note;
  startButton.disabled = labels.length === 0;
  stopButton.disabled = true;
  recordControls();
}

async function tick(active) {
  if (session !== active) return;
  const started = performance.now();
  try {
    if (video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA && video.videoWidth > 0) {
      const ratio = Math.min(1, 640 / Math.max(video.videoWidth, video.videoHeight));
      const width = Math.round(video.videoWidth * ratio);
      const height = Math.round(video.videoHeight * ratio);
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width;
        canvas.height = height;
      }
      ctx.drawImage(video, 0, 0, width, height);
      const jpeg = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.78));
      if (session !== active) return;
      if (!jpeg) throw new Error("Could not read the camera frame.");
      const reply = await fetch("/api/predict", { method: "POST", body: jpeg, signal: active.signal });
      if (!reply.ok) throw new Error((await reply.json()).error || "Model not available.");
      const {probabilities} = await reply.json();
      if (session !== active) return;
      recent.push(probabilities);
      if (recent.length > 5) recent.shift();
      render();
    }
    timer = setTimeout(() => tick(active), Math.max(0, 200 - (performance.now() - started)));
  } catch (error) {
    if (session === active) stop("Demo interrupted", error.message);
  }
}

startButton.addEventListener("click", async () => {
  if (session) return;
  if (!navigator.mediaDevices?.getUserMedia) {
    stop("Camera unavailable", "Open the local address directly in Chrome or Safari.");
    return;
  }
  const active = new AbortController();
  session = active;
  startButton.disabled = true;
  stopButton.disabled = false;
  byId("status").textContent = "Requesting camera…";
  byId("note").textContent = originalNote;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      video: {width: {ideal: 640}, height: {ideal: 480}, facingMode: "user"},
      audio: false,
    });
    if (session !== active) {
      stream.getTracks().forEach((track) => track.stop());
      return;
    }
    camera = stream;
    stream.getVideoTracks().forEach((track) => track.addEventListener("ended", () => {
      if (session === active) stop("Camera disconnected", "Reconnect the camera and try again.");
    }));
    video.srcObject = stream;
    await video.play();
    if (session !== active) return;
    byId("placeholder").hidden = true;
    video.hidden = false;
    byId("status").textContent = "Camera live";
    recordControls();
    tick(active);
  } catch (error) {
    if (session !== active) return;
    if (error.name === "NotAllowedError") {
      stop("Camera permission blocked", "Allow camera access for this site in your browser, then try again.");
    } else {
      stop("Camera unavailable", "Check that the camera is connected and available, then try again.");
    }
  }
});

stopButton.addEventListener("click", () => stop());
threshold.addEventListener("input", render);
clipForm.addEventListener("submit", (event) => event.preventDefault());
window.addEventListener("pagehide", () => {
  if (take) take.discarded = true;
  stop();
  clearDraft();
});

function recordControls() {
  recordButton.disabled = take ? take.recorder.state !== "recording" : !camera || Boolean(draft) || saving;
  recordButton.classList.toggle("recording", Boolean(take));
  recordButton.textContent = take ? "Stop recording" : "Record clip";
  byId("clip-fields").disabled = Boolean(take) || saving;
  byId("clip-review").hidden = !draft;
  byId("record-clock").hidden = !take;
  byId("save-clip").disabled = saving;
  byId("discard-clip").disabled = saving;
}

function clipDetails() {
  const signer_id = byId("signer-id").value.trim();
  const session_id = byId("session-id").value.trim();
  if (!clipForm.reportValidity()) return null;
  if (!idPattern.test(signer_id) || !idPattern.test(session_id)) {
    recordStatus.textContent = "Use 1–32 letters, numbers, dashes or underscores for each ID. Start with a letter or number.";
    return null;
  }
  return {label: byId("clip-label").value, signer_id, session_id};
}

function finishTake() {
  if (!take || take.recorder.state !== "recording") return;
  take.stoppedAt = performance.now();
  clearTimeout(take.limit);
  clearInterval(take.clock);
  take.recorder.stop();
  recordStatus.textContent = "Preparing the clip preview…";
  recordControls();
}

function clearDraft() {
  if (!draft) return;
  const preview = byId("clip-playback");
  preview.removeAttribute("src");
  preview.load();
  URL.revokeObjectURL(draft.url);
  draft = null;
  recordControls();
}

function clockText(active) {
  const elapsed = Math.min(maxSeconds, Math.floor((performance.now() - active.startedAt) / 1000));
  byId("record-clock").textContent = elapsed + " / " + maxSeconds + " sec";
}

recordButton.addEventListener("click", () => {
  if (take) return finishTake();
  if (!camera || draft || !clipDetails()) return;
  if (typeof MediaRecorder === "undefined") {
    recordStatus.textContent = "This browser cannot record from the webcam. Try Chrome.";
    return;
  }
  try {
    const supported = ["video/mp4;codecs=avc1.42001E", "video/webm;codecs=vp8", "video/mp4", "video/webm"]
      .find((mime) => MediaRecorder.isTypeSupported(mime));
    const options = supported ? {mimeType: supported, videoBitsPerSecond: 2500000} : {videoBitsPerSecond: 2500000};
    const recorder = new MediaRecorder(camera, options);
    const active = {recorder, chunks: [], startedAt: performance.now(), clip_id: crypto.randomUUID()};
    recorder.addEventListener("dataavailable", (event) => {
      if (event.data.size) active.chunks.push(event.data);
    });
    recorder.addEventListener("error", () => {
      active.failed = true;
      if (take === active) recordStatus.textContent = "Recording failed. Try another take.";
    });
    recorder.addEventListener("stop", () => {
      clearTimeout(active.limit);
      clearInterval(active.clock);
      if (take !== active) return;
      take = null;
      const duration = ((active.stoppedAt || performance.now()) - active.startedAt) / 1000;
      const blob = new Blob(active.chunks, {type: recorder.mimeType || active.chunks[0]?.type});
      if (!active.discarded && !active.failed) {
        if (duration < 0.75 || !blob.size) {
          recordStatus.textContent = "That take was too short. Hold the sign for at least one second.";
        } else {
          draft = {blob, clip_id: active.clip_id, url: URL.createObjectURL(blob)};
          byId("clip-playback").src = draft.url;
          recordStatus.textContent = "Clip ready to review. It has not been saved.";
        }
      }
      recordControls();
    }, {once: true});
    recorder.start();
    take = active;
    active.limit = setTimeout(finishTake, maxSeconds * 1000);
    active.clock = setInterval(() => clockText(active), 200);
    clockText(active);
    recordStatus.textContent = "Recording. Hold one sign steady.";
    recordControls();
  } catch {
    recordStatus.textContent = "Could not start recording. Try Chrome or restart the camera.";
  }
});

byId("discard-clip").addEventListener("click", () => {
  clearDraft();
  recordStatus.textContent = "Clip discarded.";
});

byId("save-clip").addEventListener("click", async () => {
  if (!draft || saving) return;
  const details = clipDetails();
  if (!details) return;
  const mime = draft.blob.type.split(";")[0];
  if (mime !== "video/mp4" && mime !== "video/webm") {
    recordStatus.textContent = "This recording format is not supported. Try Chrome.";
    return;
  }
  saving = true;
  recordControls();
  recordStatus.textContent = "Saving the clip on this Mac…";
  try {
    const query = new URLSearchParams({...details, clip_id: draft.clip_id});
    const reply = await fetch("/api/recordings?" + query, {
      method: "POST", headers: {"Content-Type": mime}, body: draft.blob,
    });
    const result = await reply.json();
    if (!reply.ok) throw new Error(result.error || "Could not save this take.");
    clearDraft();
    const name = result.clip.label === "__no_sign__" ? "No sign" : labelName(result.clip.label);
    recordStatus.textContent = "Saved as " + name + " and added to evaluation.csv.";
  } catch (error) {
    recordStatus.textContent = error.message || "Could not save this take. Try again.";
  } finally {
    saving = false;
    recordControls();
  }
});

async function setup() {
  try {
    const reply = await fetch("/api/status");
    if (!reply.ok) throw new Error("The model could not start.");
    const model = await reply.json();
    labels = model.labels;
    maxSeconds = model.max_recording_seconds;
    byId("model").textContent = labels.length + " signs";
    byId("labels").replaceChildren(...labels.map((label) => {
      const item = document.createElement("li");
      item.textContent = labelName(label);
      return item;
    }));
    const choices = labels.map((label) => new Option(labelName(label), label));
    byId("clip-label").append(new Option("No sign (background movement)", "__no_sign__"), ...choices);
    stop();
  } catch {
    stop("Model unavailable", "Restart the local webcam server, then reload this page.");
  }
}

setup();
