import {FaceLandmarker, FilesetResolver} from "/landmark-assets/v1/vision_bundle.mjs";

const assets = "/landmark-assets/v1/";
export const faceConnections = [
  ...FaceLandmarker.FACE_LANDMARKS_LIPS, ...FaceLandmarker.FACE_LANDMARKS_LEFT_EYE,
  ...FaceLandmarker.FACE_LANDMARKS_RIGHT_EYE, ...FaceLandmarker.FACE_LANDMARKS_LEFT_EYEBROW,
  ...FaceLandmarker.FACE_LANDMARKS_RIGHT_EYEBROW, ...FaceLandmarker.FACE_LANDMARKS_LEFT_IRIS,
  ...FaceLandmarker.FACE_LANDMARKS_RIGHT_IRIS, ...FaceLandmarker.FACE_LANDMARKS_FACE_OVAL,
];
export const faceMeshConnections = FaceLandmarker.FACE_LANDMARKS_TESSELATION;
export const faceIndices = [...new Set([1, 4, 5, 6, 50, 280, ...faceConnections.flatMap(({start, end}) => [start, end])])].sort((a, b) => a - b);
export const blendshapeNames = ["_neutral", "browDownLeft", "browDownRight", "browInnerUp", "browOuterUpLeft", "browOuterUpRight",
  "cheekPuff", "cheekSquintLeft", "cheekSquintRight", "eyeBlinkLeft", "eyeBlinkRight", "eyeLookDownLeft", "eyeLookDownRight",
  "eyeLookInLeft", "eyeLookInRight", "eyeLookOutLeft", "eyeLookOutRight", "eyeLookUpLeft", "eyeLookUpRight", "eyeSquintLeft",
  "eyeSquintRight", "eyeWideLeft", "eyeWideRight", "jawForward", "jawLeft", "jawOpen", "jawRight", "mouthClose", "mouthDimpleLeft",
  "mouthDimpleRight", "mouthFrownLeft", "mouthFrownRight", "mouthFunnel", "mouthLeft", "mouthLowerDownLeft", "mouthLowerDownRight",
  "mouthPressLeft", "mouthPressRight", "mouthPucker", "mouthRight", "mouthRollLower", "mouthRollUpper", "mouthShrugLower",
  "mouthShrugUpper", "mouthSmileLeft", "mouthSmileRight", "mouthStretchLeft", "mouthStretchRight", "mouthUpperUpLeft",
  "mouthUpperUpRight", "noseSneerLeft", "noseSneerRight"];

export async function createFaceLandmarker(fileset, features = false) {
  fileset ||= await FilesetResolver.forVisionTasks(assets + "wasm");
  const canvas = typeof document === "undefined" ? new OffscreenCanvas(1, 1) : document.createElement("canvas");
  return FaceLandmarker.createFromOptions(fileset, {canvas, runningMode: "VIDEO", numFaces: 1,
    baseOptions: {modelAssetPath: assets + "face_landmarker.task", delegate: "CPU"},
    outputFaceBlendshapes: features, outputFacialTransformationMatrixes: features});
}

const rounded = value => Math.round(value * 10000) / 10000;

export function facialFeatureFrame(result, time) {
  const points = result.faceLandmarks[0];
  const scores = result.faceBlendshapes[0]?.categories;
  const matrix = result.facialTransformationMatrixes[0]?.data;
  if (!points || !scores || !matrix) return {t: rounded(time), landmarks: null};
  const byName = new Map(scores.map(category => [category.categoryName, category.score]));
  if (blendshapeNames.some(name => !byName.has(name))) throw new Error("The facial model returned an unexpected feature vocabulary.");
  return {t: rounded(time), landmarks: faceIndices.flatMap(index => [points[index].x, points[index].y, points[index].z].map(rounded)),
    blendshapes: blendshapeNames.map(name => rounded(byName.get(name))), head_transform: Array.from(matrix, rounded)};
}
