import assert from "node:assert/strict";
import {HandStabilizer, handRegions} from "../webcam/hand-stability.mjs";

const hand = (x, side = "Left") => ({side, points: Array.from({length: 21}, (_, joint) => ({x, y: .4 + joint * .001}))});

const tracker = new HandStabilizer();
let rawError = 0;
let filteredError = 0;
for (let frame = 0; frame < 60; frame++) {
  const raw = .4 + (frame % 2 ? .01 : -.01);
  const [tracked] = tracker.update([hand(raw)], frame * 65);
  rawError += (raw - .4) ** 2;
  filteredError += (tracked.points[0].x - .4) ** 2;
}
const jitterReduction = 1 - Math.sqrt(filteredError / rawError);
assert.ok(jitterReduction > .4, "Stationary normalized wrist jitter should drop by over 40%");

const moved = tracker.update([hand(.54)], 60 * 65)[0];
const motionFollow = (moved.points[0].x - .4) / .14;
assert.ok(motionFollow > .65, "A fast wrist movement should mostly register on its first sampled frame");

tracker.reset();
tracker.update([hand(.25), hand(.7, "Right")], 0);
const reversed = tracker.update([hand(.69, "Right"), hand(.26)], 65);
assert.ok(reversed[0].points[0].x < .3 && reversed[1].points[0].x > .6, "Track positions should survive reversed detector order");

const brieflyMissing = tracker.update([hand(.28)], 130);
assert.equal(brieflyMissing.length, 2);
assert.ok(brieflyMissing[1].opacity < 1, "A short dropout should fade the last seen hand");
assert.equal(tracker.update([hand(.30)], 216).length, 1, "A missing hand should expire after 150 ms");
tracker.reset();
assert.deepEqual(tracker.update([], 230), []);

const pose = Array.from({length: 33}, () => ({x: .5, y: .5, visibility: 0}));
for (const [index, x, y] of [[11,.4,.35], [12,.6,.35], [13,.3,.5], [14,.7,.5], [15,.05,.3], [16,.9,.3]]) {
  pose[index] = {x, y, visibility: .9};
}
const [left, right] = handRegions(pose, [], 640, 480, "BOTH");
assert.equal(left.side, "Left");
assert.equal(right.side, "Right");
assert.ok(left.left >= 0 && left.top >= 0 && right.left + right.size <= 640 && right.top + right.size <= 480);
assert.deepEqual(handRegions(pose, [{points:[pose[15]]}], 640, 480, "BOTH").map(roi => roi.side), ["Right"]);
assert.deepEqual(handRegions(pose, [], 640, 480, "NONE"), []);
pose[16].visibility = .2;
assert.deepEqual(handRegions(pose, [], 480, 640, "BOTH").map(roi => roi.side), ["Left"]);

console.log(`Passed synthetic hand tracking checks: ${Math.round(jitterReduction * 100)}% less stationary RMS jitter, ${Math.round(motionFollow * 100)}% fast-motion response in one sample, track continuity and dropout expiry.`);
