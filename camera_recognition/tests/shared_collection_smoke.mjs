// Local HTTPS and two isolated phone-sized Chrome sessions. Saves only temporary fixtures.
import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import { createHash, createPublicKey, randomBytes } from "node:crypto";
import { once } from "node:events";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { setTimeout as delay } from "node:timers/promises";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const python = resolve(root, "../.venv-camera/bin/python");
execFileSync(python, [join(root, "prepare_landmark_assets.py")], {stdio: "inherit"});
const temp = await mkdtemp(join(tmpdir(), "nsl-shared-phone-"));
const socket = createServer();
socket.listen(0, "127.0.0.1");
await once(socket, "listening");
const port = socket.address().port;
await new Promise((ok) => socket.close(ok));
const origin = "https://127.0.0.1:" + port;
const cert = join(temp, "cert.pem"), key = join(temp, "key.pem"), conf = join(temp, "cert.cnf");
await writeFile(conf, "[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=ext\n[dn]\nCN=127.0.0.1\n[ext]\nsubjectAltName=IP:127.0.0.1\n");
execFileSync("openssl", ["req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
  "-config", conf, "-keyout", key, "-out", cert], { stdio: "ignore" });
const pin = createHash("sha256").update(createPublicKey(await readFile(key)).export({ type: "spki", format: "der" })).digest("base64");
const admin = randomBytes(32).toString("base64url");
const service = spawn(python, ["-u", join(root, "webcam_demo.py"), "--public-origin", origin,
  "--port", String(port), "--tls-cert", cert, "--tls-key", key, "--collection", join(temp, "data")], {
  env: { ...process.env, NSL_ADMIN_TOKEN_SHA256: createHash("sha256").update(admin).digest("hex") },
  stdio: ["ignore", "pipe", "pipe"],
});
let output = "", errors = "", chrome;
service.stdout.on("data", (chunk) => output += chunk);
service.stderr.on("data", (chunk) => errors += chunk);
const connections = [], pages = [];

async function until(fn, description) {
  for (let i = 0; i < 100; i++) {
    const result = await fn();
    if (result) return result;
    await delay(120);
  }
  throw Error(description + "\n" + errors);
}

async function connect(url) {
  const ws = new WebSocket(url);
  connections.push(ws);
  await once(ws, "open");
  let id = 0;
  const pending = new Map(), faults = [];
  ws.addEventListener("message", ({ data }) => {
    const packet = JSON.parse(data);
    if (pending.has(packet.id)) {
      const [ok, fail] = pending.get(packet.id);
      pending.delete(packet.id);
      if (packet.error) fail(Error(packet.error.message)); else ok(packet.result);
    }
    if (packet.method === "Runtime.exceptionThrown") faults.push(packet.params.exceptionDetails.text);
  });
  const call = (method, params = {}) => new Promise((ok, fail) => {
    pending.set(++id, [ok, fail]);
    ws.send(JSON.stringify({ id, method, params }));
  });
  const ev = async (expression) => {
    const result = await call("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (result.exceptionDetails) throw Error(result.exceptionDetails.exception?.description ?? result.exceptionDetails.text);
    return result.result.value;
  };
  return { call, ev, faults };
}

async function stop(process) {
  if (process && process.exitCode === null && process.signalCode === null) {
    process.kill();
    await Promise.race([once(process, "exit"), delay(1500)]);
  }
}

try {
  await until(() => output.includes("shared collection"), "Local HTTPS service did not start");
  const profile = join(temp, "chrome");
  chrome = spawn("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", [
    "--headless", "--disable-background-networking", "--no-first-run", "--disable-search-engine-choice-screen",
    "--remote-debugging-port=0", "--user-data-dir=" + profile, "--use-fake-device-for-media-stream",
    "--use-fake-ui-for-media-stream", "--ignore-certificate-errors-spki-list=" + pin, "about:blank",
  ], { stdio: "ignore" });
  const debugPort = await until(async () => {
    try { return (await readFile(join(profile, "DevToolsActivePort"), "utf8")).split("\n")[0]; }
    catch { return null; }
  }, "Chrome did not start");
  const debug = "http://127.0.0.1:" + debugPort;
  const browser = await connect((await (await fetch(debug + "/json/version")).json()).webSocketDebuggerUrl);
  async function page(mobile) {
    const { browserContextId } = await browser.call("Target.createBrowserContext");
    const { targetId } = await browser.call("Target.createTarget", { url: "about:blank", browserContextId });
    const target = await until(async () => (await (await fetch(debug + "/json/list")).json()).find((x) => x.id === targetId),
      "Test browser context did not open");
    const tab = await connect(target.webSocketDebuggerUrl);
    pages.push(tab);
    await tab.call("Runtime.enable");
    // Each context represents a visible phone screen, not a background browser tab.
    await tab.call("Emulation.setFocusEmulationEnabled", { enabled: true });
    if (mobile) await tab.call("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
    return tab;
  }
  const owner = await page(false);
  await owner.call("Emulation.setDeviceMetricsOverride", {width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false});
  await owner.call("Page.navigate", {url: origin + "/collect"});
  await until(() => owner.ev('document.querySelector("#access-panel")?.hidden === false'), "Private entry did not open");
  if (process.env.NSL_UI_SCREENSHOTS) {
    await mkdir(process.env.NSL_UI_SCREENSHOTS, {recursive: true});
    const shot = await owner.call("Page.captureScreenshot", {format: "png", captureBeyondViewport: false});
    await writeFile(join(process.env.NSL_UI_SCREENSHOTS, "collector-entry.png"), Buffer.from(shot.data, "base64"));
  }
  await owner.call("Page.navigate", { url: origin + "/collect?batch=smoke#invite=" + admin });
  await until(() => owner.ev('document.querySelector("#setup")?.hidden === false'), "Coordinator did not sign in");
  if (process.env.NSL_UI_SCREENSHOTS) {
    await mkdir(process.env.NSL_UI_SCREENSHOTS, {recursive: true});
    const shot = await owner.call("Page.captureScreenshot", {format: "png", captureBeyondViewport: false});
    await writeFile(join(process.env.NSL_UI_SCREENSHOTS, "coordinator-setup.png"), Buffer.from(shot.data, "base64"));
  }
  await owner.ev(`const form=document.querySelector("#setup-form");
    form.elements.reference.value="TESTREF";form.elements.reviewer_id.value="REV01";
    form.elements.pilot_letters.value="A B";form.elements.motion_letters.value="B";
    form.elements.motion_confirmed.checked=true;form.requestSubmit();`);
  await until(() => owner.ev('!document.querySelector("#work").hidden && document.querySelector("#invite-signer").options.length === 2'),
    "Pilot creation did not finish");
  assert.equal(await owner.ev('document.querySelector("#workspace-nav [aria-current=page]").dataset.workspace'), "overview");
  assert.equal(await owner.ev('document.querySelectorAll("#overview-team li").length'), 2);
  if (process.env.NSL_UI_SCREENSHOTS) {
    const shot = await owner.call("Page.captureScreenshot", {format: "png", captureBeyondViewport: false});
    await writeFile(join(process.env.NSL_UI_SCREENSHOTS, "coordinator-overview.png"), Buffer.from(shot.data, "base64"));
  }
  await owner.ev('document.querySelector("#workspace-nav [data-workspace=progress]").click();document.querySelector("#progress-signer").value="S002";document.querySelector("#progress-signer").dispatchEvent(new Event("change"))');
  assert.equal(await owner.ev('document.querySelector("#signer").value'), "S002");
  assert.equal(await owner.ev('document.querySelector("[data-workspace-page=progress]").hidden'), false);
  await owner.ev('document.querySelector("#matrix button").click()');
  assert.equal(await owner.ev('document.querySelector("[data-workspace-page=capture]").hidden'), false);
  async function invite(signer) {
    await owner.ev('document.querySelector("#workspace-nav [data-workspace=access]").click();document.querySelector("#invite-signer").value=' +
      JSON.stringify(signer) + ';document.querySelector("#invite-status").textContent="";document.querySelector("#invite-form").requestSubmit()');
    return until(async () => {
      const status = await owner.ev('document.querySelector("#invite-status").textContent');
      if (status.startsWith(signer + " link ready")) return owner.ev('document.querySelector("#invite-link").value');
      if (status && !status.includes("link ready")) throw Error("Invite form: " + status);
      return null;
    }, "Private invitation was not generated");
  }
  const link1 = await invite("S001"), link2 = await invite("S002");
  const a = await page(true), b = await page(true);
  await Promise.all([a.call("Page.navigate", { url: link1 }), b.call("Page.navigate", { url: link2 })]);
  for (const [tab, signer] of [[a, "S001"], [b, "S002"]]) {
    await until(() => tab.ev('document.querySelector("#work")?.hidden === false'), "Signer did not sign in");
    assert.equal(await tab.ev('document.querySelector("#signer").value'), signer);
    assert.equal(await tab.ev('document.querySelector("#signer").disabled'), true);
    assert.equal(await tab.ev('document.querySelector("#review-panel").hidden'), true);
    assert.equal(await tab.ev('location.hash'), "");
    assert.equal(await tab.ev('document.documentElement.scrollWidth <= innerWidth+1'), true);
    assert.deepEqual(await tab.ev('Array.from(document.querySelectorAll("#workspace-nav button:not([hidden])"), button=>button.dataset.workspace)'), ["capture", "progress"]);
    assert.equal(await tab.ev('document.querySelector("#practice-notice").getBoundingClientRect().height>0'), true);
    await tab.ev('document.querySelector("#consent").value="PERM-TEST"');
    await tab.ev('document.querySelector("#session-form").requestSubmit()');
    assert.equal(await tab.ev('document.querySelector("#session-panel").hidden'), true);
    assert.equal(await tab.ev('document.querySelector("#hand").value'), "");
    assert.equal(await tab.ev('Boolean(document.querySelector("#hand").closest("#capture-work"))'), true);
    assert.match(await tab.ev('document.querySelector("#practice-full-targets").textContent'),
      /5 photos per angle \(30 per letter\) and 3 front-view videos per letter/);
    assert.match(await tab.ev('document.querySelector("#angle-list-title").textContent'), /Practice checklist for A/);
    assert.match(await tab.ev('document.querySelector("#angle-checklist").textContent'), /0 of 1 saved/);
  }
  await a.ev('document.querySelector("#start-camera").click()');
  await until(() => a.ev('document.querySelector("#camera-state").textContent.startsWith("Live")'), "Simulated phone camera did not open");
  assert.equal(await a.ev(`(() => {
    const video = document.querySelector('#camera');
    const preview = document.querySelector('#capture-view');
    return preview.getBoundingClientRect().width >= innerWidth - 2 &&
      preview.style.aspectRatio === video.videoWidth + ' / ' + video.videoHeight && getComputedStyle(video).objectFit === 'contain';
  })()`), true);
  assert.equal(await a.ev('document.querySelector("#landmark-overlay").hidden'), true);
  await a.ev('document.querySelector("#show-landmarks").click()');
  await until(() => a.ev('!document.querySelector("#landmark-overlay").hidden && document.querySelector("#landmark-overlay").width >= innerWidth - 2'),
    "The hand and body models did not initialize in the phone preview");
  assert.equal(await a.ev('document.querySelector("#landmark-overlay").dataset.trackingMode'), "worker");
  assert.equal(await a.ev('document.querySelector("#start-camera").hidden'), true);
  assert.equal(await a.ev('document.querySelector("#stop-camera").disabled'), false);
  await a.ev('document.querySelector("#capture").click()');
  assert.equal(await a.ev('!document.querySelector("#hand").validity.valid && document.querySelector("#capture-review").hidden'), true);
  await a.ev('document.querySelector("#hand").value="R";document.querySelector("#capture").click()');
  await until(() => a.ev('!document.querySelector("#capture-review").hidden'), "Phone photo did not preview");
  assert.equal(await a.ev('document.querySelector("#landmark-overlay").hidden'), true);
  assert.equal(await a.ev('document.querySelector("#hand").disabled'), true);
  await a.ev('document.querySelector("#confirm").click()');
  await until(() => a.ev('document.querySelector("#target").textContent.includes("Left · 45°")'), "Signer A did not advance");
  await until(() => a.ev('!document.querySelector("#landmark-overlay").hidden'), "Tracking did not resume after saving the photo");
  await a.ev('document.querySelector("#show-landmarks").click()');
  assert.equal(await a.ev('document.querySelector("#landmark-overlay").hidden'), true);
  await a.call("Emulation.setTouchEmulationEnabled", {enabled: true, maxTouchPoints: 5});
  await a.call("Emulation.setDeviceMetricsOverride", {width: 844, height: 390, deviceScaleFactor: 1, mobile: true});
  await until(() => a.ev(`(() => {
    const preview = document.querySelector('#capture-view');
    return innerWidth === 844 && preview.getBoundingClientRect().width >= 842 &&
      document.documentElement.scrollWidth <= innerWidth + 1;
  })()`), "Landscape phone preview did not use the full width without overflow");
  await a.call("Emulation.setDeviceMetricsOverride", {width: 390, height: 844, deviceScaleFactor: 1, mobile: true});
  if (process.env.NSL_UI_SCREENSHOTS) {
    await a.ev('document.querySelector("#capture-work").scrollIntoView({block:"start"})');
    const shot = await a.call("Page.captureScreenshot", {format: "png", captureBeyondViewport: false});
    await writeFile(join(process.env.NSL_UI_SCREENSHOTS, "signer-phone.png"), Buffer.from(shot.data, "base64"));
  }
  for (const tab of [owner, b]) await until(() => tab.ev('document.querySelector("#team-progress").textContent.includes("S001 · 1/14")'),
    "A saved photo did not appear on another device");

  const fixture = join(temp, "phone-camera.jpg");
  execFileSync(python, ["-c", "from PIL import Image; import sys; Image.new('RGB',(90,60),'blue').save(sys.argv[1])", fixture]);
  await b.call("Page.enable");
  await b.call("Page.setInterceptFileChooserDialog", { enabled: true });
  await b.ev('document.querySelector("#hand").value="L";document.querySelector("#phone-file").click()');
  const { root: documentRoot } = await b.call("DOM.getDocument");
  const { nodeId } = await b.call("DOM.querySelector", { nodeId: documentRoot.nodeId, selector: "#capture-file" });
  await b.call("DOM.setFileInputFiles", { files: [fixture], nodeId });
  await until(() => b.ev('!document.querySelector("#capture-review").hidden'), "Phone-file capture did not preview");
  await b.ev('document.querySelector("#discard").click()');
  assert.equal(await b.ev('fetch("/api/collection/state?batch=smoke").then(r=>r.json()).then(data=>data.grid.S002.A[0].collected)'), 0);
  await b.ev('document.querySelector("#phone-file").click()');
  await b.call("DOM.setFileInputFiles", { files: [fixture], nodeId });
  await until(() => b.ev('!document.querySelector("#capture-review").hidden'), "Phone-file capture did not preview");
  await b.ev('document.querySelector("#confirm").click()');
  await until(() => a.ev('document.querySelector("#team-progress").textContent.includes("S002 · 1/14")'),
    "Signer B's saved photo did not update signer A");
  assert.equal(await a.ev('document.querySelector("#matrix button").disabled'), false);
  await a.ev('document.querySelector("#hand").value="L"');
  for (const angle of ["Left · 45°", "Right · 45°", "Left · 90°", "Right · 90°", "Elevated"]) {
    assert.ok((await a.ev('document.querySelector("#target").textContent')).includes(angle));
    await delay(160);
    await a.ev('document.querySelector("#capture").click()');
    await until(() => a.ev('!document.querySelector("#capture-review").hidden'), "A photo did not reach the review step");
    assert.equal(await a.ev('document.querySelector("#step-check").getAttribute("aria-current")'), "step");
    await a.ev('document.querySelector("#confirm").click()');
    await until(() => a.ev('document.querySelector("#capture-review").hidden && !document.querySelector("#capture").disabled'),
      "A photo did not finish saving");
  }
  assert.equal(await a.ev('document.querySelector("#capture").textContent'), "Record video");
  await a.ev('document.querySelector("#hand").value="BOTH";document.querySelector("#show-landmarks").click()');
  await until(() => a.ev('!document.querySelector("#landmark-overlay").hidden'), "Tracking did not start before recording");
  await a.ev('document.querySelector("#capture").click()');
  await delay(1300);
  await a.ev('document.querySelector("#capture").click()');
  await until(() => a.ev('!document.querySelector("#capture-review").hidden && document.querySelector("#video-review").readyState>=1'),
    "Recorded phone video did not preview");
  assert.equal(await a.ev('document.querySelector("#landmark-overlay").hidden'), true);
  assert.match(await a.ev('document.querySelector("#confirm").textContent'), /Use this video/);
  await a.ev('document.querySelector("#confirm").click()');
  await until(() => a.ev('document.querySelector("#target").textContent.includes("B · Front")'),
    "Saved video did not advance to the next letter");
  await a.call("Page.reload");
  await until(() => a.ev('!document.querySelector("#work")?.hidden && document.querySelector("#target")?.textContent.includes("B · Front")'),
    "Signer session did not reopen at the first unfinished letter");
  await a.ev('document.querySelector("#consent").value="PERM-TEST";document.querySelector("#session-form").requestSubmit()');
  assert.match(await a.ev('document.querySelector("#target").textContent'), /B · Front/);
  assert.match(await a.ev('document.querySelector("#signer-progress").textContent'), /1\/2 letters/);

  await owner.ev(`document.querySelector("#workspace-nav [data-workspace=access]").click();
    document.querySelector("#invite-reviewer").value="REV-TEST";
    document.querySelector("#review-invite-form").requestSubmit();`);
  const reviewLink = await until(() => owner.ev('document.querySelector("#review-invite-link").value'), "Reviewer invitation was not generated");
  const reviewer = await page(true);
  await reviewer.call("Page.navigate", {url: reviewLink});
  await until(() => reviewer.ev('document.querySelectorAll("#review-list li").length===8'), "Reviewer queue did not load");
  assert.equal(await reviewer.ev('document.querySelector("[data-review-filter=pending]").getAttribute("aria-pressed")'), "true");
  assert.equal(await reviewer.ev('document.documentElement.scrollWidth <= innerWidth+1'), true);
  if (process.env.NSL_UI_SCREENSHOTS) {
    const shot = await reviewer.call("Page.captureScreenshot", {format: "png", captureBeyondViewport: false});
    await writeFile(join(process.env.NSL_UI_SCREENSHOTS, "reviewer-queue-phone.png"), Buffer.from(shot.data, "base64"));
  }
  assert.equal(await reviewer.ev('document.querySelector("#capture-and-progress").hidden'), true);
  assert.equal(await reviewer.ev('document.querySelector("#signoff").hidden'), true);
  assert.equal(await reviewer.ev('document.querySelector("#review-invite-panel").hidden'), true);
  assert.deepEqual(await reviewer.ev('Array.from(document.querySelectorAll("#workspace-nav button:not([hidden])"), button=>button.dataset.workspace)'), ["review", "statistics", "batches"]);
  assert.equal(await reviewer.ev('location.hash'), "");
  const reviewerRole = await reviewer.ev('fetch("/api/phone/me").then(response=>response.json()).then(data=>data.role)');
  assert.equal(reviewerRole, "reviewer");
  for (const [url, method] of [
    ["/api/collection/state?batch=other", "GET"],
    ["/api/collection/statistics?batch=other&scope=all", "GET"],
    ["/api/collection/labels.csv?batch=smoke", "GET"],
    ["/api/collection/take?batch=smoke", "POST"],
    ["/api/collection/setup?batch=smoke", "POST"],
    ["/api/collection/sign-off?batch=smoke", "POST"],
    ["/api/phone/reviewer-invites", "POST"],
    ["/api/phone/invites", "POST"],
  ]) {
    assert.equal(await reviewer.ev(`fetch(${JSON.stringify(url)},{method:${JSON.stringify(method)}}).then(response=>response.status)`), 403, url);
  }
  assert.equal(await a.ev('fetch("/api/collection/review?batch=smoke").then(response=>response.status)'), 403);
  assert.equal(await a.ev('fetch("/api/collection/face?batch=smoke",{method:"POST"}).then(response=>response.status)'), 403);
  assert.equal(await a.ev('fetch("/api/collection/statistics?batch=smoke&scope=all").then(response=>response.status)'), 403);
  const sample = await reviewer.ev(`fetch("/api/collection/review?batch=smoke").then(response=>response.json()).then(data=>{
    if (data.items.some(item=>"consent_ref" in item || "file_path" in item)) throw Error("Reviewer got private batch fields");
    const item = data.items.find(row => row.media_type === "video");
    return item.sample_id;
  })`);
  await reviewer.ev('Array.from(document.querySelectorAll("#review-list button")).find(button=>button.textContent.includes("Front video")).click()');
  await until(() => reviewer.ev('document.querySelector("#review-media video")?.readyState>=1'), "Reviewer could not play the clip");
  assert.match(await reviewer.ev('document.querySelector("#review-context").textContent'), /Signing hand: Both/);
  assert.match(await reviewer.ev('document.querySelector("#review-name").textContent'), /Letter A.*Front video/);
  await reviewer.ev(`{
    const status = document.querySelector('#face-status'); status.value = 'present'; status.dispatchEvent(new Event('change'));
    const first = document.querySelector('#face-events fieldset');
    first.querySelector('[data-face-field=gesture]').value = 'Test eyebrow movement';
    first.querySelector('[data-face-field=meaning]').value = 'Synthetic grammatical marker';
    first.querySelector('[data-face-field=start]').value = '.1';
    first.querySelector('[data-face-field=end]').value = '.65';
    document.querySelector('#add-face-event').click();
    const second = document.querySelector('#face-events fieldset:last-child');
    second.querySelector('[data-face-field=region]').value = 'mouth';
    second.querySelector('[data-face-field=gesture]').value = 'Test mouth movement';
    second.querySelector('[data-face-field=start]').value = '.2';
    second.querySelector('[data-face-field=end]').value = '.8';
    document.querySelector('#extract-face').click();
  }`);
  await until(() => reviewer.ev('document.querySelector("#face-tracking-status").textContent.includes("Ready to save")'), "Facial tracking did not extract from the original clip");
  await reviewer.ev(`const reviewForm=document.querySelector("#review-form");
    document.querySelector("[data-decision=approved]").click();`);
  assert.equal(await reviewer.ev('reviewForm.elements.review_status.value'), "approved");
  assert.equal(await reviewer.ev('reviewForm.elements.review_notes.required'), false);
  assert.match(await reviewer.ev('document.querySelector("#review-submit").textContent'), /Save approval/);
  if (process.env.NSL_UI_SCREENSHOTS) {
    await reviewer.ev('document.querySelector("#decision-options").scrollIntoView({block:"start"})');
    const shot = await reviewer.call("Page.captureScreenshot", {format: "png", captureBeyondViewport: false});
    await writeFile(join(process.env.NSL_UI_SCREENSHOTS, "reviewer-decisions-phone.png"), Buffer.from(shot.data, "base64"));
    await reviewer.call("Emulation.setDeviceMetricsOverride", {width: 1280, height: 900, deviceScaleFactor: 1, mobile: false});
    await reviewer.ev('window.scrollTo(0,0)');
    const desktop = await reviewer.call("Page.captureScreenshot", {format: "png", captureBeyondViewport: false});
    await writeFile(join(process.env.NSL_UI_SCREENSHOTS, "reviewer-desktop.png"), Buffer.from(desktop.data, "base64"));
    await reviewer.call("Emulation.setDeviceMetricsOverride", {width: 390, height: 844, deviceScaleFactor: 1, mobile: true});
  }
  await reviewer.ev('reviewForm.requestSubmit()');
  await until(() => reviewer.ev('document.querySelectorAll("#review-list li").length===7'), "Approval did not clear the pending video");
  const secondDecision = await reviewer.ev(`fetch("/api/collection/review?batch=smoke", {
    method:"POST", headers:{"Content-Type":"application/json"},
    body:JSON.stringify({sample_id:${JSON.stringify(sample)},review_status:"rejected",review_notes:"Second decision"})
  }).then(response=>response.status)`);
  assert.equal(secondDecision, 400);
  const recordedReviewer = await reviewer.ev('fetch("/api/collection/review?batch=smoke&status=approved").then(response=>response.json()).then(data=>data.items[0].reviewer_id)');
  assert.equal(recordedReviewer, "REV-TEST");
  const facial = await reviewer.ev('fetch("/api/collection/review?batch=smoke&status=approved").then(response=>response.json()).then(data=>data.items[0])');
  assert.equal(facial.face_status, "present");
  assert.equal(facial.face_reviewer_id, "REV-TEST");
  assert.deepEqual(JSON.parse(facial.face_events).map(event => [event.region,event.start,event.end]), [["brows",.1,.65],["mouth",.2,.8]]);
  assert.ok(Number(facial.face_tracking_frames) > 0);
  assert.equal("face_tracking_path" in facial, false);
  execFileSync(python, ["-c", `import csv,json,sys
from pathlib import Path
root=Path(sys.argv[1])
row=next(row for row in csv.DictReader(open(root/'labels.csv')) if row['sample_id']==sys.argv[2])
features=json.loads((root/row['face_tracking_path']).read_text())
assert features['media_sha256']==row['sha256'] and features['sample_id']==sys.argv[2]
assert len(features['frames'])==int(row['face_tracking_frames']) and len(features['blendshape_names'])==52
assert features['sample_rate_hz']==8 and features['coordinate_space']=='normalized_image_xyz'`, join(temp,"data","smoke"), sample]);
  await reviewer.ev('document.querySelector("[data-review-filter=approved]").click()');
  await until(() => reviewer.ev('document.querySelectorAll("#review-list button").length===1'), "Approved clip was not visible for facial edits");
  await reviewer.ev('document.querySelector("#review-list button").click()');
  await until(() => reviewer.ev('!document.querySelector("#face-form").hidden'), "Facial editor did not open on approved clip");
  assert.equal(await reviewer.ev('document.querySelector("#review-form").hidden'), true);
  await reviewer.ev('document.querySelector("#face-events [data-face-field=meaning]").value="Updated synthetic caption";document.querySelector("#face-form").requestSubmit()');
  await until(() => reviewer.ev('document.querySelector("#face-save-status").textContent.includes("Facial annotation saved")'), "Approved clip facial caption could not be updated");
  assert.equal(await reviewer.ev('fetch("/api/collection/review?batch=smoke&status=approved").then(r=>r.json()).then(data=>JSON.parse(data.items[0].face_events)[0].meaning)'), "Updated synthetic caption");
  await reviewer.ev('document.querySelector("[data-review-filter=pending]").click()');
  await until(() => reviewer.ev('document.querySelectorAll("#review-list button").length===7'), "Pending queue did not return after facial annotation");
  await reviewer.ev('Array.from(document.querySelectorAll("#review-list button")).find(button=>button.textContent.includes("S002")).click()');
  await until(() => reviewer.ev('document.querySelector("#review-media img")?.naturalWidth>0'), "Reviewer could not open the photo");
  assert.equal(await reviewer.ev('reviewForm.elements.review_status.value'), "");
  await reviewer.ev('document.querySelector("[data-decision=needs_review]").click();reviewForm.requestSubmit()');
  assert.match(await reviewer.ev('document.querySelector("#review-action-status").textContent'), /Add a short reason/);
  assert.equal(await reviewer.ev('reviewForm.elements.review_notes.required'), true);
  await reviewer.ev('reviewForm.elements.review_notes.value="Synthetic flag for another check";reviewForm.requestSubmit()');
  await until(() => reviewer.ev('document.querySelectorAll("#review-list li").length===6'), "Flagged photo did not leave the pending queue");
  await reviewer.ev('document.querySelector("[data-review-filter=needs_review]").click()');
  await until(() => reviewer.ev('document.querySelectorAll("#review-list li").length===1'), "Needs review tab did not show the flagged photo");
  await reviewer.ev('document.querySelector("#review-list button").click()');
  await until(() => reviewer.ev('document.querySelector("#review-media img")?.naturalWidth>0'), "Flagged photo did not open");
  await reviewer.ev(`document.querySelector("[data-decision=rejected]").click();
    reviewForm.elements.review_notes.value="Synthetic test rejection";reviewForm.requestSubmit();`);
  await until(() => reviewer.ev('document.querySelectorAll("#review-list li").length===0'), "Rejected photo did not leave the needs review queue");
  await reviewer.ev('document.querySelector("[data-review-filter=pending]").click()');
  await until(() => reviewer.ev('document.querySelectorAll("#review-list li").length===6'), "Rejection did not clear the pending photo");
  await until(() => b.ev('document.querySelector("#team-progress").textContent.includes("S002 · 0/14")'),
    "Rejected photo did not reopen the signer’s slot");

  assert.equal(await b.ev('fetch("/api/collection/unlock-full?batch=smoke",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({signer_id:"S001"})}).then(r=>r.status)'), 400);
  await owner.ev('document.querySelector("#workspace-nav [data-workspace=signoff]").click()');
  assert.match(await owner.ev('document.querySelector("#signoff-progress").textContent'), /S002.*remaining/);

  // Fill the rest of the practice round with synthetic takes. Leave the final
  // decision for the reviewer to approve through the browser.
  function fillPractice(code) { execFileSync(python, ["-c", `
import io
import os
from pathlib import Path
import uuid

import cv2
import numpy as np
import requests
from PIL import Image

origin = os.environ["NSL_TEST_ORIGIN"]
scratch = Path(os.environ["NSL_TEST_DIR"])
client = requests.Session()
client.trust_env = False
client.verify = str(scratch / "cert.pem")
client.headers.update(Origin=origin, Cookie="__Host-nsl-signer=" + os.environ["NSL_TEST_COORDINATOR"])

def api(action, method="GET", params=None, **options):
    response = client.request(method, origin + "/api/collection/" + action, timeout=5,
                              params={"batch": "smoke", **(params or {})}, **options)
    if not response.ok:
        raise RuntimeError(response.text)
    return response.json()

state = api("state")
number = 0 if os.environ["NSL_TEST_SIGNER"] == "S001" else 24
for signer, letters in state["grid"].items():
    if signer != os.environ["NSL_TEST_SIGNER"]:
        continue
    for label, tasks in letters.items():
        for task in tasks:
            if task["collected"] >= task["required"]:
                continue
            number += 1
            if task["media_type"] == "image":
                buffer = io.BytesIO()
                Image.new("RGB", (96, 64), (number * 5 % 256, 164, 88)).save(buffer, "JPEG")
                payload, mime = buffer.getvalue(), "image/jpeg"
            else:
                path = scratch / "seed.mp4"
                writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 12, (96, 64))
                assert writer.isOpened()
                for frame in range(16):
                    image = np.full((64, 96, 3), (number * 5 % 256, 95, 140), dtype=np.uint8)
                    cv2.circle(image, (14 + frame, 24), 6, (185, 190, 22), -1)
                    writer.write(image)
                writer.release()
                payload, mime = path.read_bytes(), "video/mp4"
            api("take", "POST", {"signer_id": signer, "session_id": "session01", "consent_ref": "PERM-TEST",
                "sample_id": str(uuid.uuid4()), "label": label, "phase": "pilot", "view": task["view"],
                "signing_hand": "R", "confirmed": "true"}, data=payload, headers={"Content-Type": mime})

queue = api("review", params={"status": "pending", "phase": "pilot"})
pending = [item for item in queue["items"] if item["signer_id"] == os.environ["NSL_TEST_SIGNER"]]
assert pending
for item in pending[1:]:
    api("review", "POST", json={"sample_id": item["sample_id"], "review_status": "approved",
                                "reviewer_id": "REV-TEST", "review_notes": "Synthetic fixture"})
`], {env: {...process.env, NSL_TEST_ORIGIN: origin, NSL_TEST_DIR: temp, NSL_TEST_COORDINATOR: admin, NSL_TEST_SIGNER: code}}); }
  fillPractice("S001");
  await reviewer.ev('document.querySelector("#review-filters").requestSubmit()');
  await until(() => reviewer.ev('document.querySelectorAll("#review-list li").length===1'), "Final pilot review did not appear");
  await reviewer.ev('document.querySelector("#review-list button").click()');
  await until(() => reviewer.ev('!document.querySelector("#review-form").hidden'), "Final pilot take did not open");
  await reviewer.ev('document.querySelector("[data-decision=approved]").click();reviewForm.requestSubmit()');
  await until(() => reviewer.ev('document.querySelector("#review-status").textContent.startsWith("Decision saved.")'),
    "Final pilot approval was not saved");
  await until(() => a.ev('!document.querySelector("#pilot-unlock").hidden && !document.querySelector("#pilot-unlock-card").hidden'), "Signer 1 did not receive their independent unlock button");
  assert.equal(await b.ev('document.querySelector("#pilot-unlock-card").hidden'), true);
  await a.ev('document.querySelector("#pilot-unlock").click()');
  await until(() => a.ev('document.querySelector("#practice-notice").hidden && document.querySelectorAll("#matrix tr").length===26'), "Signer 1 did not unlock the full round");
  assert.equal(await b.ev('fetch("/api/collection/state?batch=smoke").then(r=>r.json()).then(data=>data.phase)'), "pilot");
  assert.equal(await owner.ev('fetch("/api/collection/state?batch=smoke").then(r=>r.json()).then(data=>data.phase)'), "mixed");
  assert.match(await a.ev('document.querySelector("#angle-checklist").textContent'), /0\/5 saved.*0\/3 saved/);
  assert.match(await a.ev('document.querySelector("#signer-progress").textContent'), /0\/780 photos · 0\/78 videos/);
  // Reviewer can create a new batch for the current team, through the existing invitations.
  await reviewer.ev(`document.querySelector("#workspace-nav [data-workspace=batches]").click();
    document.querySelector("#new-batch-form").elements.batch_id.value="second-smoke";
    document.querySelector("#new-batch-form").requestSubmit()`);
  await until(() => reviewer.ev('location.search.includes("batch=second-smoke")'), "Reviewer could not create another batch");
  await reviewer.ev('document.querySelector("#workspace-nav [data-workspace=statistics]").click()');
  await until(() => reviewer.ev('document.querySelectorAll("#statistics-batches tr").length===1 && !document.querySelector("#statistics-content").hidden'), "Reviewer did not see current batch totals by default");
  assert.equal(await reviewer.ev('document.querySelector("#statistics-scope").value'), "batch:second-smoke");
  assert.equal(await reviewer.ev('document.querySelectorAll("#statistics-labels tr").length'), 26);
  assert.match(await reviewer.ev('document.querySelector("#statistics-metrics .overview-stat strong").textContent'), /^0$/);
  await reviewer.ev('document.querySelector("#statistics-scope").value="all";document.querySelector("#statistics-scope").dispatchEvent(new Event("change"))');
  await until(() => reviewer.ev('document.querySelectorAll("#statistics-batches tr").length===2 && !document.querySelector("#statistics-content").hidden'), "Combined batch statistics did not load");
  await reviewer.ev('Array.from(document.querySelectorAll("#statistics-batches button")).find(button=>button.textContent==="smoke").click()');
  await until(() => reviewer.ev('document.querySelector("#statistics-scope").value==="batch:smoke" && document.querySelectorAll("#statistics-batches tr").length===1 && !document.querySelector("#statistics-content").hidden'), "Reviewer could not drill into another assigned batch");
  assert.ok(Number(await reviewer.ev('document.querySelector("#statistics-metrics .overview-stat strong").textContent')) > 0);
  assert.match(await reviewer.ev('document.querySelector("#statistics-status").textContent'), /Showing smoke/);
  for (const tab of [a, b]) await until(() => tab.ev('Array.from(document.querySelector("#participant-batch").options,o=>o.value).includes("second-smoke")'), "Signer did not see their assigned new batch");
  await a.ev('document.querySelector("#participant-batch").value="second-smoke";document.querySelector("#participant-batch-form").requestSubmit()');
  await until(() => a.ev('location.search.includes("batch=second-smoke") && !document.querySelector("#practice-notice").hidden'), "Signer could not open their new practice batch");
  assert.equal(await a.ev('fetch("/api/collection/state?batch=second-smoke").then(r=>r.json()).then(data=>data.total_saved)'), 0);
  await reviewer.ev(`document.querySelector("#workspace-nav [data-workspace=batches]").click();
    document.querySelector("#new-batch-form").elements.batch_id.value="solo-smoke";
    document.querySelector("#new-batch-form").elements.signer_ids.value="S001";
    document.querySelector("#new-batch-form").requestSubmit()`);
  await until(() => reviewer.ev('location.search.includes("batch=solo-smoke")'), "Reviewer could not create a third batch");
  await until(() => a.ev('Array.from(document.querySelector("#participant-batch").options,o=>o.value).includes("solo-smoke")'), "Signer did not receive their individual batch");
  assert.equal(await b.ev('fetch("/api/collection/state?batch=solo-smoke").then(r=>r.status)'), 403);
  for (const tab of [a, reviewer]) {
    await tab.ev('document.querySelector("#participant-batch").value="smoke";document.querySelector("#participant-batch-form").requestSubmit()');
    await until(() => tab.ev('location.search.includes("batch=smoke")'), "Participant could not return to the original batch");
  }
  assert.equal(await a.ev('fetch("/api/collection/state?batch=smoke").then(r=>r.json()).then(data=>data.phase)'), "full");
  fillPractice("S002");
  await reviewer.ev('document.querySelector("#review-filters").requestSubmit()');
  await until(() => reviewer.ev('document.querySelectorAll("#review-list li").length===1'), "Signer 2 final review did not appear");
  await reviewer.ev('document.querySelector("#review-list button").click()');
  await until(() => reviewer.ev('!document.querySelector("#review-form").hidden'), "Signer 2 final take did not open");
  await reviewer.ev('document.querySelector("[data-decision=approved]").click();reviewForm.requestSubmit()');
  await until(() => b.ev('!document.querySelector("#pilot-unlock").hidden && !document.querySelector("#pilot-unlock-card").hidden'), "Signer 2 did not receive an independent unlock button");
  await b.ev('document.querySelector("#pilot-unlock").click()');
  await until(() => b.ev('document.querySelector("#practice-notice").hidden && document.querySelectorAll("#matrix tr").length===26'), "Signer 2 could not unlock main collection");
  assert.equal(await owner.ev('fetch("/api/collection/state?batch=smoke").then(r=>r.json()).then(data=>data.phase)'), "full");
  const summary = await reviewer.ev('fetch("/api/collection/statistics?batch=smoke&scope=all").then(r=>r.json())');
  assert.equal(summary.total, 29);
  assert.equal(summary.statuses.approved, 28);
  assert.equal(summary.statuses.rejected, 1);
  assert.equal(summary.training.total, 0);
  assert.deepEqual(summary.batches.map(item => item.batch).sort(), ["second-smoke", "smoke", "solo-smoke"]);

  await reviewer.ev(`{
    document.querySelector('#workspace-nav [data-workspace=batches]').click();
    const form = document.querySelector('#new-batch-form');
    form.elements.batch_id.value = 'sentence-smoke';
    form.elements.dataset_type.value = 'sentences';
    form.elements.dataset_type.dispatchEvent(new Event('change'));
    const set = (stage, name, value) => document.querySelector('#' + stage + '-task-list [data-task-field=' + name + ']').value = value;
    set('practice', 'title', 'Practice greeting');
    set('practice', 'prompt', 'Greet someone who just arrived.');
    set('main', 'title', 'Introduce yourself');
    set('main', 'media', 'both');
    document.querySelector('#main-task-list [data-task-field=media]').dispatchEvent(new Event('change'));
    set('main', 'photos', '2');
    set('main', 'videos', '3');
    form.requestSubmit();
  }`);
  await until(() => reviewer.ev('location.search.includes("batch=sentence-smoke")'), "Reviewer could not assign a sentence task plan");
  for (const tab of [a, b]) await until(() => tab.ev('Array.from(document.querySelector("#participant-batch").options,o=>o.value).includes("sentence-smoke")'), "Signer did not see the sentence batch");
  await a.ev('document.querySelector("#participant-batch").value="sentence-smoke";document.querySelector("#participant-batch-form").requestSubmit()');
  await until(() => a.ev('document.querySelector("#target").textContent.includes("Greet someone who just arrived.")'), "Signer did not see their practice prompt");
  assert.match(await a.ev('document.querySelector("#signer-progress").textContent'), /0\/0 photos · 0\/1 videos/);
  assert.deepEqual(await a.ev('Array.from(document.querySelectorAll("#letter option"),option=>option.textContent)'), ["Practice greeting"]);
  await a.ev('document.querySelector("#consent").value="PERM-TEST";document.querySelector("#session-form").requestSubmit();document.querySelector("#start-camera").click()');
  await until(() => a.ev('document.querySelector("#camera-state").textContent.startsWith("Live")'), "Camera did not open for the sentence batch");
  await a.ev('document.querySelector("#hand").value="BOTH";document.querySelector("#capture").click()');
  await delay(1300);
  await a.ev('document.querySelector("#capture").click()');
  await until(() => a.ev('!document.querySelector("#capture-review").hidden'), "Sentence clip did not preview");
  await a.ev('document.querySelector("#confirm").click()');
  await until(() => a.ev('document.querySelector("#signer-progress").textContent.includes("1/1 videos")'), "Sentence clip did not save");
  await reviewer.ev('document.querySelector("#workspace-nav [data-workspace=review]").click();document.querySelector("#review-filters").requestSubmit()');
  await until(() => reviewer.ev('document.querySelector("#review-list button")?.textContent.includes("Practice greeting")'), "Reviewer did not see the sentence clip");
  await reviewer.ev('document.querySelector("#review-list button").click()');
  await until(() => reviewer.ev('!document.querySelector("#annotation-time").hidden && document.querySelector("#review-media video")?.readyState>=1'), "Timestamp editor did not open for the sentence clip");
  assert.equal(await reviewer.ev('document.documentElement.scrollWidth <= innerWidth+1'), true);
  await reviewer.ev('document.querySelector("[data-decision=approved]").click();reviewForm.requestSubmit()');
  await until(() => reviewer.ev('document.querySelector("#review-action-status").textContent.includes("translation")'), "Sentence approval accepted an empty translation");
  await reviewer.ev(`{reviewForm.elements.annotation_label.value = 'HELLO WELCOME';
    reviewForm.elements.translation.value = 'Hello, welcome.';
    const video = document.querySelector('#review-media video');
    video.currentTime = 0.2;
    document.querySelector('[data-mark-time=start_seconds]').click();
    reviewForm.elements.end_seconds.value = '999';
    reviewForm.requestSubmit();}`);
  await until(() => reviewer.ev('document.querySelector("#review-action-status").textContent.includes("within")'), "Sentence approval accepted an out-of-range timestamp");
  await reviewer.ev('document.querySelector("#face-status").value="none";document.querySelector("#face-status").dispatchEvent(new Event("change"));reviewForm.elements.end_seconds.value="0.85";reviewForm.requestSubmit()');
  await until(() => reviewer.ev('document.querySelector("#review-status").textContent.startsWith("Decision saved.")'), "Annotated sentence was not approved");
  await reviewer.ev('document.querySelector("[data-review-filter=approved]").click()');
  await until(() => reviewer.ev('Boolean(document.querySelector("#review-list button"))'), "Approved sentence did not appear");
  await reviewer.ev('document.querySelector("#review-list button").click()');
  await until(() => reviewer.ev('!document.querySelector("#saved-annotation").hidden'), "Saved sentence annotation was not visible");
  assert.match(await reviewer.ev('document.querySelector("#saved-annotation-details").textContent'), /HELLO WELCOME.*Hello, welcome\..*0\.2–0\.85 seconds/);
  assert.equal(await reviewer.ev('document.querySelector("#face-status").value'), "none");
  assert.match(await reviewer.ev('document.querySelector("#face-tracking-status").textContent'), /sampled frames contain a detected face/);
  await until(() => a.ev('!document.querySelector("#pilot-unlock").hidden'), "Sentence practice did not unlock for the approved signer");
  await a.ev('document.querySelector("#pilot-unlock").click()');
  await until(() => a.ev('document.querySelector("#target").textContent.includes("Introduce yourself")'), "Signer could not open the main tasks");
  assert.match(await a.ev('document.querySelector("#signer-progress").textContent'), /0\/2 photos · 0\/3 videos/);
  assert.equal(await b.ev('fetch("/api/collection/state?batch=sentence-smoke").then(response=>response.json()).then(data=>data.phase)'), "pilot");
  const sentenceSheet = await readFile(join(temp, "data", "sentence-smoke", "labels.csv"), "utf8");
  assert.match(sentenceSheet, /,duration_seconds,annotation_label,translation,translation_language/);
  assert.match(sentenceSheet, /,0\.2,0\.85,,approved,REV-TEST,[^\n]+,sentences,Practice greeting,[^\n]+,HELLO WELCOME,"Hello, welcome\.",en/);

  await reviewer.ev('document.querySelector("#workspace-nav [data-workspace=statistics]").click()');
  await until(() => reviewer.ev('!document.querySelector("#statistics-content").hidden && document.querySelector("#statistics-status").textContent.includes("Showing sentence-smoke")'), "Sentence batch statistics did not open by default");
  assert.equal(await reviewer.ev('document.querySelector("#statistics-scope").value'), "batch:sentence-smoke");
  assert.deepEqual(await reviewer.ev('Array.from(document.querySelectorAll("#statistics-labels tr"),row=>Array.from(row.cells,cell=>cell.textContent))'),
    [["HELLO WELCOME", "Sentences", "0", "1", "0", "0"], ["Introduce yourself", "Sentences", "0", "0", "0", "0"]]);
  await reviewer.ev('document.querySelector("#statistics-scope").value="all";document.querySelector("#statistics-scope").dispatchEvent(new Event("change"))');
  await until(() => reviewer.ev('!document.querySelector("#statistics-content").hidden && document.querySelectorAll("#statistics-batches tr").length===4'), "All batch statistics did not include both dataset types");
  assert.equal(await reviewer.ev('document.querySelectorAll("#statistics-labels tr").length'), 28);
  assert.match(await reviewer.ev('document.querySelector("#statistics-labels").textContent'), /HELLO WELCOME/);
  assert.equal(await reviewer.ev('document.querySelector("#statistics-metrics .overview-stat strong").textContent'), "30");
  assert.equal(await reviewer.ev('document.documentElement.scrollWidth <= innerWidth+1'), true);
  await reviewer.ev('document.querySelector("#statistics-scope").value="batch:second-smoke";document.querySelector("#statistics-scope").dispatchEvent(new Event("change"))');
  await until(() => reviewer.ev('!document.querySelector("#statistics-content").hidden && document.querySelector("#statistics-status").textContent.includes("Showing second-smoke")'), "Individual empty batch did not load");
  assert.equal(await reviewer.ev('document.querySelectorAll("#statistics-labels tr").length'), 26);
  assert.doesNotMatch(await reviewer.ev('document.querySelector("#statistics-labels").textContent'), /HELLO WELCOME/);
  assert.equal(await reviewer.ev('document.querySelector("#statistics-metrics .overview-stat strong").textContent'), "0");
  await reviewer.ev('document.querySelector("#participant-batch").value="smoke";document.querySelector("#participant-batch-form").requestSubmit()');
  await until(() => reviewer.ev('location.search.includes("batch=smoke") && document.querySelector("#statistics-scope").value==="batch:smoke" && !document.querySelector("#statistics-content").hidden && document.querySelector("#statistics-status").textContent.includes("Showing smoke")'), "Opening a batch from statistics did not keep its individual view");
  assert.equal(await reviewer.ev('document.querySelector("#statistics-metrics .overview-stat strong").textContent'), "29");

  await owner.ev('document.querySelector("#workspace-nav [data-workspace=access]").click();document.querySelector("#revoke-review-invite").click()');
  await until(() => reviewer.ev('!document.querySelector("#access-panel").hidden'), "Revocation did not end the reviewer session");
  const sheet = await readFile(join(temp, "data", "smoke", "labels.csv"), "utf8");
  assert.match(sheet, /S001_A_FRONT_R_T01\.jpg,image,A,S001,session01,FRONT,R,/);
  assert.match(sheet, /S001_A_LEFT45_L_T01\.jpg,image,A,S001,session01,LEFT45,L,/);
  assert.match(sheet, /S002_A_FRONT_L_T01\.jpg,image,A,S002,session01,FRONT,L,/);
  assert.match(sheet, /S001_A_FRONT_BOTH_T01\.(mp4|webm),video,A,S001,session01,FRONT,BOTH,/);
  assert.match(sheet, /S001_A_FRONT_BOTH_T01\.(mp4|webm),[^\n]+,approved,REV-TEST,/);
  assert.match(sheet, /S002_A_FRONT_L_T01\.jpg,[^\n]+,rejected,REV-TEST,/);

  await owner.call("Page.navigate", {url: origin + "/collect?batch=planning-smoke"});
  await until(() => owner.ev('document.querySelector("#setup")?.hidden === false'), "Draft setup did not open");
  await owner.ev('document.querySelector("#create-draft").click()');
  await until(() => owner.ev('!document.querySelector("#plan-panel").hidden'), "Invite-first batch was not created");
  assert.equal(await owner.ev('document.querySelector("#capture-and-progress").hidden'), true);
  await owner.ev('document.querySelector("#workspace-nav [data-workspace=access]").click();document.querySelector("#add-signers-form").elements.signer_ids.value="S003";document.querySelector("#add-signers-form").requestSubmit()');
  await until(() => owner.ev('document.querySelector("#invite-signer").options.length === 3'), "Additional signer was not assigned");
  const planningSigner = await page(true);
  await planningSigner.call("Page.navigate", {url: await invite("S003")});
  await until(() => planningSigner.ev('!document.querySelector("#plan-panel").hidden'), "Signer did not see the waiting screen");
  assert.equal(await planningSigner.ev('document.querySelector("#plan-form").hidden'), true);
  assert.equal(await planningSigner.ev('document.querySelector("#capture-and-progress").hidden'), true);
  assert.equal(await planningSigner.ev('fetch("/api/collection/confirm-plan?batch=planning-smoke",{method:"POST"}).then(r=>r.status)'), 403);
  await owner.ev('document.querySelector("#workspace-nav [data-workspace=access]").click();document.querySelector("#invite-reviewer").value="REV-PLANNER";document.querySelector("#review-invite-form").requestSubmit()');
  const plannerLink = await until(() => owner.ev('document.querySelector("#review-invite-link").value'), "Planning reviewer link was not generated");
  const planner = await page(true);
  await planner.call("Page.navigate", {url: plannerLink});
  await until(() => planner.ev('!document.querySelector("#plan-form").hidden && !document.querySelector("#plan-panel").hidden'), "Reviewer did not see the confirmation form");
  assert.equal(await planner.ev('document.querySelector("#plan-reviewer-field").hidden'), true);
  await planner.ev(`{const form=document.querySelector("#plan-form");form.elements.reference.value="SYNTHETIC TEST";
    form.elements.pilot_letters.value="AB";form.elements.motion_letters.value="B";form.elements.motion_confirmed.checked=true;form.requestSubmit();}`);
  await until(() => planner.ev('document.querySelector("#plan-panel").hidden && !document.querySelector("#review-panel").hidden'), "Reviewer did not open the pilot");
  await until(() => planningSigner.ev('document.querySelector("#plan-panel").hidden && !document.querySelector("#capture-and-progress").hidden'), "Signer did not move from waiting to pilot");
  assert.equal(await planningSigner.ev('document.querySelector("#signer").value'), "S003");
  const plan = JSON.parse(await readFile(join(temp, "data", "planning-smoke", "protocol.json"), "utf8"));
  assert.equal(plan.motion_reviewer_id, "REV-PLANNER");
  assert.equal(plan.plan_pending, undefined);
  for (const tab of pages) assert.deepEqual(tab.faults, []);
  console.log("Passed: signer capture and progress, reviewer decisions and clip annotation, independent unlocks, multi-batch access, task media and quotas, individual and combined dataset statistics with label coverage, and invite-first planning.");
} catch (error) {
  for (const [index, page] of pages.entries()) {
    try {
      const debug = await page.ev('JSON.stringify({page:document.querySelector("#page-status")?.textContent,invite:document.querySelector("#invite-status")?.textContent,sync:document.querySelector("#sync-state")?.textContent,capture:document.querySelector("#capture-status")?.textContent})');
      console.error("Page " + index + ": " + debug);
    } catch { /* The browser may already have exited. */ }
  }
  throw error;
} finally {
  for (const ws of connections) ws.close();
  await Promise.all([stop(chrome), stop(service)]);
  await rm(temp, { recursive: true, force: true, maxRetries: 3 });
}
