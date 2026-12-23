import {bodyConnections, createLandmarkEngine, handConnections, upperBody} from "./landmark-engine.mjs";
import {HandStabilizer} from "./hand-stability.mjs";
import {faceConnections, faceIndices, faceMeshConnections} from "./face-engine.mjs";

const facialPoints = new Set(faceIndices);

function workerReply(worker, type, timeout, send) {
  return new Promise((resolve, reject) => {
    function finish(callback, result) {
      clearTimeout(timer);
      worker.removeEventListener("message", message);
      worker.removeEventListener("error", error);
      callback(result);
    }
    function message(event) {
      if (event.data.type === type) finish(resolve, event.data);
      else if (event.data.type === "error") finish(reject, new Error("Landmark worker failed."));
    }
    function error(event) {
      event?.preventDefault();
      finish(reject, new Error("Landmark worker unavailable."));
    }
    const timer = setTimeout(error, timeout);
    worker.addEventListener("message", message);
    worker.addEventListener("error", error);
    try { send?.(); } catch { error(); }
  });
}

async function workerProcessor() {
  const worker = new Worker("/landmark-worker.js");
  try {
    await workerReply(worker, "ready", 45_000);
  } catch (error) {
    worker.terminate();
    throw error;
  }
  return {mode: "worker", close: () => worker.terminate(), async read(video, width, height, timestamp, reset, choice) {
    const bitmap = await createImageBitmap(video, {resizeWidth: width, resizeHeight: height, resizeQuality: "medium"});
    try {
      return await workerReply(worker, "frame", 4000, () => worker.postMessage({bitmap, timestamp, reset, choice}, [bitmap]));
    } finally { bitmap.close(); }
  }};
}

async function localProcessor() {
  const engine = await createLandmarkEngine();
  const frame = document.createElement("canvas");
  const context = frame.getContext("2d");
  return {mode: "local", close() { try { engine.close(); } catch { /* The graph may already be closed. */ } }, read(video, width, height, timestamp, reset) {
    if (frame.width !== width || frame.height !== height) {
      frame.width = width;
      frame.height = height;
    }
    context.drawImage(video, 0, 0, width, height);
    return engine.read(frame, timestamp, reset);
  }};
}

function drawLandmarks(context, points, connections, color, frame, include = () => true, minVisibility = 0, size = 1) {
  const {left, top, width, height} = frame;
  const x = point => left + point.x * width;
  const y = point => top + point.y * height;
  const visible = point => point && (point.visibility ?? 1) >= minVisibility;
  context.beginPath();
  for (const {start, end} of connections) {
    const from = points[start], to = points[end];
    if (!visible(from) || !visible(to)) continue;
    context.moveTo(x(from), y(from));
    context.lineTo(x(to), y(to));
  }
  context.lineCap = "round";
  context.strokeStyle = "#142435";
  context.lineWidth = 4 * size;
  context.stroke();
  context.strokeStyle = color;
  context.lineWidth = 2 * size;
  context.stroke();
  context.fillStyle = color;
  points.forEach((point, index) => {
    if (!include(index) || !visible(point)) return;
    context.beginPath();
    context.arc(x(point), y(point), 2.4 * size, 0, Math.PI * 2);
    context.fill();
  });
}

export class LandmarkPreview {
  constructor(video, overlay, toggle, status, handChoice) {
    this.video = video;
    this.overlay = overlay;
    this.toggle = toggle;
    this.status = status;
    this.handChoice = handChoice;
    this.overlayContext = overlay.getContext("2d");
    this.hands = new HandStabilizer();
    this.useWorker = typeof Worker === "function" && typeof OffscreenCanvas === "function" && typeof createImageBitmap === "function";
    this.nativeFrames = typeof video.requestVideoFrameCallback === "function";
    this.revision = 0;
    this.active = false;
  }

  sync() {
    const enabled = this.toggle.checked && !this.video.hidden && !document.hidden;
    if (enabled && !this.active) this.start();
    else if (!enabled && this.active) {
      this.stop();
      this.status.textContent = "Live preview only";
    }
  }

  async start() {
    if (!this.overlayContext) return this.fail();
    clearTimeout(this.idleTimer);
    const revision = ++this.revision;
    this.active = true;
    this.status.textContent = "Loading tracking…";
    this.nextFrame = 0;
    this.lastVideoTime = -1;
    try {
      this.processor ||= this.loadProcessor().catch(error => {
        this.processor = null;
        throw error;
      });
      const processor = await this.processor;
      if (revision !== this.revision) return;
      this.workMs = processor.mode === "worker" ? 55 : 75;
      this.overlay.hidden = false;
      this.overlay.dataset.trackingMode = processor.mode;
      this.status.textContent = "Tracking hands, body and face…";
      const next = now => {
        if (revision !== this.revision) return;
        this.schedule(next);
        if (!this.pending && now >= this.nextFrame && this.video.readyState >= 2 && this.video.currentTime !== this.lastVideoTime) {
          this.lastVideoTime = this.video.currentTime;
          this.pending = this.processFrame(processor, now, revision).finally(() => { this.pending = null; });
        }
      };
      this.schedule(next);
    } catch {
      if (revision === this.revision) this.fail();
    }
  }

  async loadProcessor() {
    if (this.useWorker) {
      try { return await workerProcessor(); }
      catch { this.useWorker = false; }
    }
    return localProcessor();
  }

  schedule(callback) {
    this.animation = this.nativeFrames ? this.video.requestVideoFrameCallback(callback) : requestAnimationFrame(callback);
  }

  async processFrame(processor, timestamp, revision) {
    const {videoWidth, videoHeight} = this.video;
    if (!videoWidth || !videoHeight) return;
    const frameShape = `${videoWidth}x${videoHeight}`;
    const reset = this.frameShape !== frameShape;
    if (reset) this.clear();
    this.frameShape = frameShape;
    const detail = processor.mode === "worker" ? (this.workMs > 95 ? 576 : this.workMs > 65 ? 704 : 896) : 640;
    const scale = Math.min(1, detail / Math.max(videoWidth, videoHeight));
    const width = Math.max(1, Math.round(videoWidth * scale));
    const height = Math.max(1, Math.round(videoHeight * scale));
    const started = performance.now();
    try {
      const choice = this.handChoice?.value;
      const result = await processor.read(this.video, width, height, timestamp, reset, choice);
      if (revision !== this.revision || this.video.videoWidth !== videoWidth || this.video.videoHeight !== videoHeight) return;
      this.workMs = this.workMs * .8 + Math.max(result.inferenceMs, performance.now() - started) * .2;
      this.nextFrame = timestamp + Math.max(processor.mode === "worker" ? 58 : 115, this.workMs * 1.25);
      if (result.pose !== undefined) this.pose = result.pose;
      if (result.face !== undefined) this.face = result.face;
      this.draw(this.pose, this.hands.update(result.hands, timestamp), this.face);
      const bodyVisible = this.pose?.[11]?.visibility >= .5 && this.pose?.[12]?.visibility >= .5;
      const count = result.hands.length;
      const label = choice === "BOTH" ? `${count}/2 hands` : `${count} ${count === 1 ? "hand" : "hands"}`;
      const feedback = `${label} · ${bodyVisible ? "Body visible" : "Body not detected"} · ${this.face ? "Face visible" : "Face not detected"}`;
      if (this.status.textContent !== feedback && this.feedback === feedback && timestamp - (this.feedbackAt || 0) > 500) {
        this.status.textContent = feedback;
        this.feedbackAt = timestamp;
      }
      this.feedback = feedback;
      clearTimeout(this.staleTimer);
      this.staleTimer = setTimeout(() => {
        this.clear();
        this.status.textContent = "Tracking between frames…";
      }, 450);
    } catch {
      if (revision !== this.revision) return;
      if (processor.mode === "worker") {
        this.stop();
        processor.close();
        this.processor = null;
        this.useWorker = false;
        this.sync();
      } else {
        processor.close();
        this.processor = null;
        this.fail();
      }
    }
  }

  clear() {
    this.hands.reset();
    this.pose = null;
    this.face = null;
    this.overlayContext.save();
    this.overlayContext.resetTransform();
    this.overlayContext.clearRect(0, 0, this.overlay.width, this.overlay.height);
    this.overlayContext.restore();
  }

  stop() {
    if (!this.active) return;
    this.active = false;
    this.revision++;
    if (this.nativeFrames) this.video.cancelVideoFrameCallback(this.animation);
    else cancelAnimationFrame(this.animation);
    clearTimeout(this.staleTimer);
    this.frameShape = null;
    this.clear();
    this.overlay.hidden = true;
    this.idleTimer = setTimeout(() => {
      if (!this.active && this.processor) {
        const idle = this.processor;
        this.processor = null;
        idle.then(processor => processor.close(), () => {});
      }
    }, 20_000);
  }

  fail() {
    this.stop();
    this.toggle.checked = false;
    this.status.textContent = "Tracking unavailable. You can still capture.";
  }

  draw(pose, fingers, face) {
    const {videoWidth, videoHeight} = this.video;
    const width = this.overlay.clientWidth;
    const height = this.overlay.clientHeight;
    if (!width || !height || !videoWidth || !videoHeight) return;

    const pixelRatio = Math.min(devicePixelRatio || 1, 2);
    const canvasWidth = Math.round(width * pixelRatio);
    const canvasHeight = Math.round(height * pixelRatio);
    if (this.overlay.width !== canvasWidth || this.overlay.height !== canvasHeight) {
      this.overlay.width = canvasWidth;
      this.overlay.height = canvasHeight;
    }
    const context = this.overlayContext;
    context.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);
    context.clearRect(0, 0, width, height);

    // Match the exact region occupied by the unmirrored, object-fit: contain preview.
    const fit = Math.min(width / videoWidth, height / videoHeight);
    const frame = {width: videoWidth * fit, height: videoHeight * fit};
    frame.left = (width - frame.width) / 2;
    frame.top = (height - frame.height) / 2;
    context.save();
    context.beginPath();
    context.rect(frame.left, frame.top, frame.width, frame.height);
    context.clip();
    if (pose) drawLandmarks(context, pose, bodyConnections, "#80cdff", frame, index => upperBody.has(index), .5);
    if (face) {
      if (Math.abs(face[234].x - face[454].x) * frame.width > 70) {
        context.beginPath();
        for (const {start, end} of faceMeshConnections) {
          context.moveTo(frame.left + face[start].x * frame.width, frame.top + face[start].y * frame.height);
          context.lineTo(frame.left + face[end].x * frame.width, frame.top + face[end].y * frame.height);
        }
        context.strokeStyle = "#ffd27d66";
        context.lineWidth = .55;
        context.stroke();
      }
      drawLandmarks(context, face, faceConnections, "#ffd27d", frame, index => facialPoints.has(index), 0, .6);
    }
    for (const {points, opacity} of fingers) {
      context.globalAlpha = opacity;
      drawLandmarks(context, points, handConnections, "#80ffc8", frame);
    }
    context.restore();
  }
}
