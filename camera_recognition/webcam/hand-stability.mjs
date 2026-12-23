const RETAIN_MS = 150;
const ASSOCIATION_MS = 350;
const MAX_WRIST_DISTANCE = .22;

const visible = point => point && point.visibility >= .6 && point.x >= 0 && point.x <= 1 && point.y >= 0 && point.y <= 1;

export function handRegions(pose, detected, width, height, choice) {
  if (!pose || !["L", "R", "BOTH"].includes(choice) || detected.length >= 2) return [];
  const distance = (a, b) => Math.hypot((a.x - b.x) * width, (a.y - b.y) * height);
  const shorter = Math.min(width, height);
  const shoulders = visible(pose[11]) && visible(pose[12]) ? distance(pose[11], pose[12]) : 0;
  const targets = [{side: "Left", wrist: pose[15], elbow: pose[13]}, {side: "Right", wrist: pose[16], elbow: pose[14]}];
  return targets.filter(({side, wrist}) => visible(wrist) && (choice === "BOTH" || side.startsWith(choice)) &&
    !detected.some(({points}) => distance(points[0], wrist) < shorter * .075)).map(({side, wrist, elbow}) => {
    const forearm = visible(elbow) ? distance(wrist, elbow) : 0;
    const size = Math.round(Math.min(shorter * .45, Math.max(shorter * .20, shoulders * .7, forearm * 1.15)));
    const offsetX = forearm ? (wrist.x - elbow.x) * width * .23 : 0;
    const offsetY = forearm ? (wrist.y - elbow.y) * height * .23 : 0;
    const left = Math.round(Math.max(0, Math.min(width - size, wrist.x * width + offsetX - size / 2)));
    const top = Math.round(Math.max(0, Math.min(height - size, wrist.y * height + offsetY - size / 2)));
    return {side, wrist, left, top, size};
  });
}

const alpha = (cutoff, seconds) => 1 / (1 + 1 / (2 * Math.PI * cutoff * seconds));
const blend = (previous, next, amount) => previous + (next - previous) * amount;

// One Euro filter, using 2D landmark speed to choose the cutoff for each joint.
function stabilize(points, previous, seconds) {
  const velocityAlpha = alpha(1, seconds);
  return points.map((point, index) => {
    const prior = previous[index];
    const vx = blend(prior.vx, (point.x - prior.rawX) / seconds, velocityAlpha);
    const vy = blend(prior.vy, (point.y - prior.rawY) / seconds, velocityAlpha);
    const amount = alpha(2.2 + 9 * Math.hypot(vx, vy), seconds);
    return {x: blend(prior.x, point.x, amount), y: blend(prior.y, point.y, amount),
      rawX: point.x, rawY: point.y, vx, vy};
  });
}

export class HandStabilizer {
  constructor() { this.reset(); }

  reset() { this.tracks = [null, null]; }

  update(detections, timestamp) {
    const hands = detections.filter(({points}) => points.length === 21).slice(0, 2);
    const cost = (hand, track) => {
      if (!track || timestamp - track.time >= ASSOCIATION_MS) return MAX_WRIST_DISTANCE;
      const distance = Math.hypot(hand.points[0].x - track.points[0].rawX, hand.points[0].y - track.points[0].rawY);
      // Handedness is a tie breaker when hands cross or the detector changes its output order.
      return distance + (hand.side && track.side && hand.side !== track.side ? .06 : 0);
    };
    const [first, second] = this.tracks;
    const swap = hands.length === 2
      ? cost(hands[0], second) + cost(hands[1], first) < cost(hands[0], first) + cost(hands[1], second)
      : hands.length === 1 && cost(hands[0], second) < cost(hands[0], first);
    const slots = swap ? [hands[1], hands[0]] : hands;
    this.tracks = this.tracks.map((track, index) => {
      const hand = slots[index];
      const age = track ? timestamp - track.time : Infinity;
      if (!hand) return age < RETAIN_MS ? track : null;
      const nearby = track && age > 0 && age < ASSOCIATION_MS && cost(hand, track) < MAX_WRIST_DISTANCE;
      const points = nearby ? stabilize(hand.points, track.points, age / 1000) : hand.points.map(({x, y}) =>
        ({x, y, rawX: x, rawY: y, vx: 0, vy: 0}));
      return {points, time: timestamp, side: hand.side || track?.side};
    });
    return this.tracks.filter(Boolean).map(track => ({points: track.points,
      opacity: 1 - .75 * (timestamp - track.time) / RETAIN_MS}));
  }
}
