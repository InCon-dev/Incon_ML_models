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
  async function invite(signer) {
    await owner.ev('document.querySelector("#invite-panel").open=true;document.querySelector("#invite-signer").value=' +
      JSON.stringify(signer) + ';document.querySelector("#invite-form").requestSubmit()');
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
    await tab.ev('document.querySelector("#consent").value="PERM-TEST";document.querySelector("#hand").value="R"');
    await tab.ev('document.querySelector("#session-form").requestSubmit()');
    assert.equal(await tab.ev('document.querySelector("#session-panel").hidden'), true);
  }
  await a.ev('document.querySelector("#start-camera").click()');
  await until(() => a.ev('document.querySelector("#camera-state").textContent.startsWith("Live")'), "Simulated phone camera did not open");
  await a.ev('document.querySelector("#capture").click()');
  await until(() => a.ev('!document.querySelector("#capture-review").hidden'), "Phone photo did not preview");
  await a.ev('document.querySelector("#confirm").click()');
  await until(() => a.ev('document.querySelector("#target").textContent.includes("Left · 45°")'), "Signer A did not advance");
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
  await b.ev('document.querySelector("#phone-file").click()');
  const { root: documentRoot } = await b.call("DOM.getDocument");
  const { nodeId } = await b.call("DOM.querySelector", { nodeId: documentRoot.nodeId, selector: "#capture-file" });
  await b.call("DOM.setFileInputFiles", { files: [fixture], nodeId });
  await until(() => b.ev('!document.querySelector("#capture-review").hidden'), "Phone-file capture did not preview");
  await b.ev('document.querySelector("#confirm").click()');
  await until(() => a.ev('document.querySelector("#team-progress").textContent.includes("S002 · 1/14")'),
    "Signer B's saved photo did not update signer A");
  assert.equal(await a.ev('document.querySelector("#matrix button").disabled'), false);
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
  await a.ev('document.querySelector("#capture").click()');
  await delay(1300);
  await a.ev('document.querySelector("#capture").click()');
  await until(() => a.ev('!document.querySelector("#capture-review").hidden && document.querySelector("#video-review").readyState>=1'),
    "Recorded phone video did not preview");
  assert.match(await a.ev('document.querySelector("#confirm").textContent'), /Use this video/);
  await a.ev('document.querySelector("#confirm").click()');
  await until(() => a.ev('document.querySelector("#target").textContent.includes("B · Front")'),
    "Saved video did not advance to the next letter");
  const sheet = await readFile(join(temp, "data", "smoke", "labels.csv"), "utf8");
  assert.match(sheet, /S001_A_FRONT_R_T01\.jpg,image,A,S001/);
  assert.match(sheet, /S002_A_FRONT_R_T01\.jpg,image,A,S002/);
  assert.match(sheet, /S001_A_FRONT_R_T01\.(mp4|webm),video,A,S001/);
  for (const tab of pages) assert.deepEqual(tab.faults, []);
  console.log("Passed: local HTTPS, coordinator invites, two phone sessions, guided photo/angle/video flow, review + save, shared CSV and automatic progress updates.");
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
