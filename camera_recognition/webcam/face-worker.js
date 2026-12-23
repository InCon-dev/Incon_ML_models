"use strict";

const tracker = import("/face-engine.mjs").then(async module => ({model: await module.createFaceLandmarker(null, true), frame: module.facialFeatureFrame}));
tracker.then(() => postMessage({type: "ready"}), () => postMessage({type: "error"}));
self.onmessage = async ({data: {bitmap, time}}) => {
  try {
    const {model, frame} = await tracker;
    postMessage({type: "frame", frame: frame(model.detectForVideo(bitmap, time * 1000), time)});
  } catch {
    postMessage({type: "error"});
  } finally { bitmap.close(); }
};
