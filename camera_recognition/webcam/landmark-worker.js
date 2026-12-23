"use strict";

// The pinned MediaPipe version loads its WASM shim with importScripts in workers.
const engine = import("/landmark-engine.mjs").then(({createLandmarkEngine}) => createLandmarkEngine({recoverHands: true}));
engine.then(() => postMessage({type: "ready"}), () => postMessage({type: "error"}));

self.onmessage = async ({data: {bitmap, timestamp, reset, choice}}) => {
  try {
    const tracker = await engine;
    postMessage({type: "frame", ...tracker.read(bitmap, timestamp, reset, choice)});
  } catch {
    postMessage({type: "error"});
  } finally {
    bitmap.close();
  }
};
