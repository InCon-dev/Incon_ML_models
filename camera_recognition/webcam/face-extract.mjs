import {blendshapeNames, createFaceLandmarker, faceIndices, facialFeatureFrame} from "./face-engine.mjs";

function waitFor(target, event, signal, action, timeout = 15_000) {
  return new Promise((resolve, reject) => {
    const finish = (callback, value) => {
      clearTimeout(timer);
      target.removeEventListener(event, complete);
      target.removeEventListener("error", failed);
      signal.removeEventListener("abort", cancel);
      callback(value);
    };
    const complete = value => finish(resolve, value);
    const failed = () => finish(reject, new Error("Could not read the facial tracking frame."));
    const cancel = () => finish(reject, new Error("Face tracking cancelled."));
    const timer = setTimeout(failed, timeout);
    target.addEventListener(event, complete);
    target.addEventListener("error", failed);
    signal.addEventListener("abort", cancel, {once: true});
    if (signal.aborted) return cancel();
    try { action?.(); } catch { failed(); }
  });
}

function workerFrame(worker, type, signal, send) {
  return new Promise((resolve, reject) => {
    const cleanup = () => {
      clearTimeout(timer);
      worker.removeEventListener("message", message);
      worker.removeEventListener("error", fail);
      signal.removeEventListener("abort", fail);
    };
    const fail = () => { cleanup(); reject(new Error("Face tracking was interrupted.")); };
    const message = ({data}) => {
      if (data.type === "error") return fail();
      if (data.type === type) { cleanup(); resolve(data.frame); }
    };
    const timer = setTimeout(fail, type === "ready" ? 45_000 : 6_000);
    worker.addEventListener("message", message);
    worker.addEventListener("error", fail);
    signal.addEventListener("abort", fail, {once: true});
    if (signal.aborted) return fail();
    try { send?.(); } catch { fail(); }
  });
}

async function processor(signal) {
  if (typeof Worker === "function" && typeof OffscreenCanvas === "function" && typeof createImageBitmap === "function") {
    let worker;
    try {
      worker = new Worker("/face-worker.js");
      await workerFrame(worker, "ready", signal);
      return {close: () => worker.terminate(), async read(canvas, time) {
        const bitmap = await createImageBitmap(canvas);
        try { return await workerFrame(worker, "frame", signal, () => worker.postMessage({bitmap, time}, [bitmap])); }
        finally { bitmap.close(); }
      }};
    } catch (error) {
      worker?.terminate();
      if (signal.aborted) throw error;
    }
  }
  signal.throwIfAborted();
  const model = await createFaceLandmarker(null, true);
  return {close: () => model.close(), read: (canvas, time) => facialFeatureFrame(model.detectForVideo(canvas, time * 1000), time)};
}

export async function extractFaceTrack(media, durationHint, signal, progress) {
  const video = media instanceof HTMLVideoElement;
  const source = video ? document.createElement("video") : media;
  if (video) { source.muted = true; source.playsInline = true; source.preload = "auto"; }
  let task;
  try {
    if (video) await waitFor(source, "loadeddata", signal, () => { source.src = media.src; });
    else if (!media.complete) await waitFor(media, "load", signal);
    const browserDuration = source.duration;
    const duration = video ? (Number.isFinite(durationHint) && durationHint > 0 ? Math.min(durationHint, browserDuration || Infinity) : browserDuration) : 0;
    if (video && (!Number.isFinite(duration) || duration <= 0)) throw new Error("The clip duration is unavailable. You can still add a manual facial caption.");
    const times = video ? Array.from({length: Math.min(300, Math.max(1, Math.ceil(duration * 8)))}, (_, i) => i / 8) : [0];
    task = await processor(signal);
    const canvas = document.createElement("canvas");
    const width = video ? source.videoWidth : source.naturalWidth;
    const height = video ? source.videoHeight : source.naturalHeight;
    if (!width || !height) throw new Error("The take has no readable media dimensions.");
    const resize = Math.min(1, 960 / Math.max(width, height));
    canvas.width = Math.max(1, Math.round(width * resize));
    canvas.height = Math.max(1, Math.round(height * resize));
    const context = canvas.getContext("2d");
    const frames = [];
    for (const time of times) {
      signal.throwIfAborted();
      if (video && Math.abs(source.currentTime - time) > .005) await waitFor(source, "seeked", signal, () => { source.currentTime = time; });
      context.drawImage(source, 0, 0, canvas.width, canvas.height);
      frames.push(await task.read(canvas, time));
      progress(frames.length, times.length);
      await new Promise(resolve => setTimeout(resolve, 0));
    }
    return {version: "mediapipe-face-v1", landmark_indices: faceIndices, blendshape_names: blendshapeNames, frames};
  } finally {
    task?.close();
    if (video) { source.removeAttribute("src"); source.load(); }
  }
}
