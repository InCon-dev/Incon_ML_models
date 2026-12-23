import {FilesetResolver, HandLandmarker, PoseLandmarker} from "/landmark-assets/v1/vision_bundle.mjs";
import {handRegions} from "./hand-stability.mjs";
import {createFaceLandmarker} from "./face-engine.mjs";

const assets = "/landmark-assets/v1/";
export const handConnections = HandLandmarker.HAND_CONNECTIONS;
export const upperBody = new Set([0, 11, 12, 13, 14, 15, 16, 23, 24]);
export const bodyConnections = PoseLandmarker.POSE_CONNECTIONS.filter(({start, end}) => upperBody.has(start) && upperBody.has(end));

function makeCanvas() {
  return typeof document === "undefined" ? new OffscreenCanvas(1, 1) : document.createElement("canvas");
}

export async function createLandmarkEngine({recoverHands = false} = {}) {
  const fileset = await FilesetResolver.forVisionTasks(assets + "wasm");
  const options = file => ({canvas: makeCanvas(), runningMode: "VIDEO",
    baseOptions: {modelAssetPath: assets + file, delegate: "CPU"}});
  const hands = await HandLandmarker.createFromOptions(fileset, {...options("hand_landmarker.task"), numHands: 2});
  try {
    const body = await PoseLandmarker.createFromOptions(fileset, {...options("pose_landmarker_lite.task"), numPoses: 1});
    let face;
    try { face = await createFaceLandmarker(fileset); } catch { /* Hand and body tracking remain available. */ }
    const poseFrame = makeCanvas();
    const poseContext = poseFrame.getContext("2d");
    const handFrame = recoverHands ? makeCanvas() : null;
    const handContext = handFrame?.getContext("2d");
    let lastPose = -Infinity;
    let recovery;
    let recoveryModel;
    let lastRecovery = -Infinity;
    let nextRegion = 0;
    function recover(frame, detected, pose, choice, timestamp) {
      if (!handContext || timestamp - lastRecovery < 225) return;
      const regions = handRegions(pose, detected, frame.width, frame.height, choice);
      if (!regions.length) return;
      if (!recovery) {
        // A separate image-mode task avoids corrupting the full-frame video tracker's state.
        recovery = HandLandmarker.createFromOptions(fileset, {...options("hand_landmarker.task"),
          runningMode: "IMAGE", numHands: 1, minHandDetectionConfidence: .4})
          .then(model => { recoveryModel = model; }).catch(() => {});
      }
      if (!recoveryModel) return;
      const {side, wrist, left, top, size} = regions[nextRegion++ % regions.length];
      lastRecovery = timestamp;
      handFrame.width = handFrame.height = 256;
      handContext.drawImage(frame, left, top, size, size, 0, 0, 256, 256);
      let candidate;
      try { candidate = recoveryModel.detect(handFrame).landmarks[0]; }
      catch { return; }
      if (!candidate) return;
      const points = candidate.map(point => ({...point,
        x: (left + point.x * size) / frame.width, y: (top + point.y * size) / frame.height}));
      const wristDistance = other => Math.hypot((other.x - points[0].x) * frame.width, (other.y - points[0].y) * frame.height);
      if (wristDistance(wrist) > size * .42 || detected.some(hand => wristDistance(hand.points[0]) < size * .28)) return;
      detected.push({points, side, recovered: true});
    }
    return {
      read(frame, timestamp, reset, choice) {
        const started = performance.now();
        const result = hands.detectForVideo(frame, timestamp);
        const handPoints = result.landmarks.map((points, index) => ({points, side: result.handedness?.[index]?.[0]?.categoryName}));
        let pose, facial;
        // Hands receive each inference frame at a higher resolution. The body moves more slowly.
        if (reset || timestamp - lastPose >= 150) {
          const scale = Math.min(1, 480 / Math.max(frame.width, frame.height));
          const width = Math.max(1, Math.round(frame.width * scale));
          const height = Math.max(1, Math.round(frame.height * scale));
          if (poseFrame.width !== width || poseFrame.height !== height) {
            poseFrame.width = width;
            poseFrame.height = height;
          }
          poseContext.drawImage(frame, 0, 0, width, height);
          pose = body.detectForVideo(poseFrame, timestamp).landmarks[0] || null;
          if (face) {
            try { facial = face.detectForVideo(frame, timestamp).faceLandmarks[0] || null; }
            catch { try { face.close(); } catch { /* The face graph is already unavailable. */ } face = null; facial = null; }
          }
          lastPose = timestamp;
        }
        // Use a recent, visible anatomical wrist to try a small crop when a hand was missed.
        if (pose) recover(frame, handPoints, pose, choice, timestamp);
        return {hands: handPoints, pose, face: facial, inferenceMs: performance.now() - started};
      },
      close() { hands.close(); body.close(); face?.close(); recovery?.then(() => recoveryModel?.close()); },
    };
  } catch (error) {
    hands.close();
    throw error;
  }
}
