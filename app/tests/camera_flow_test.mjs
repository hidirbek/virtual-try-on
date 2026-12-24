// End-to-end test of the kiosk's camera path, which a browser without a camera cannot exercise:
// live view -> countdown -> capture -> try-on -> result -> new photo -> end of session.
// When the catalogue has dresses it starts with one (head-to-toe photo, the second model) and
// then puts a top on the same photo, so both models and the swap between them are covered.
// Drives headless Edge/Chrome with a fake camera (a still picture fed as the webcam).
//
// 1. Start the kiosk:      python app/server.py
// 2. Make the camera feed: python app/tests/make_cam_feed.py <person photo> <tmp>/cam.mjpeg --full
// 3. Run:                  node app/tests/camera_flow_test.mjs <msedge.exe> <tmp>/profile <tmp>/cam.mjpeg <tmp>
// It prints one line per step, saves a screenshot of each screen to <tmp>, and exits 1 on failure.
import { spawn, spawnSync } from "node:child_process";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const [, , browserPath, profileRoot, camFile, outDir] = process.argv;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// A new profile for every run: with a reused one, a browser left over from an earlier run
// swallows the launch and the debugging port never opens.
const profileDir = join(profileRoot, `run-${Date.now()}`);

// Port 0 = the browser picks a free debugging port and writes it to DevToolsActivePort.
// Never use a fixed port here: another tool on the machine may drive its own headless
// browser on the same number, and this test would then steer that browser instead.
const child = spawn(
  browserPath,
  [
    "--headless=new",
    "--remote-debugging-port=0",
    `--user-data-dir=${profileDir}`,
    "--use-fake-device-for-media-stream",
    "--use-fake-ui-for-media-stream",
    `--use-file-for-fake-video-capture=${camFile}`,
    "--window-size=1080,1920",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    "about:blank",
  ],
  { stdio: "ignore" },
);

let ws;
let nextId = 1;
const pending = new Map();
const problems = [];

function send(method, params = {}) {
  const id = nextId++;
  ws.send(JSON.stringify({ id, method, params }));
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    setTimeout(() => pending.delete(id) && reject(new Error(`no answer to ${method}`)), 30_000);
  });
}

function stopBrowser() {
  if (process.platform === "win32") {
    spawnSync("taskkill", ["/PID", String(child.pid), "/T", "/F"], { stdio: "ignore" });
  } else {
    child.kill("SIGKILL");
  }
}

async function evaluate(expression) {
  const { result, exceptionDetails } = await send("Runtime.evaluate", {
    expression,
    awaitPromise: true,
    returnByValue: true,
  });
  if (exceptionDetails) throw new Error(`evaluate failed: ${exceptionDetails.text} in ${expression}`);
  return result.value;
}

async function waitFor(expression, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (await evaluate(expression)) return;
    await sleep(250);
  }
  throw new Error(`timed out waiting for: ${label ?? expression}`);
}

async function shot(name) {
  await sleep(300); // let button and switch transitions finish, so the picture shows the settled screen
  const { data } = await send("Page.captureScreenshot", { format: "jpeg", quality: 82 });
  writeFileSync(join(outDir, `${name}.jpg`), Buffer.from(data, "base64"));
  console.log(`SHOT ${name}`);
}

const screen = () => evaluate("document.body.dataset.screen");
const click = (id) => evaluate(`document.getElementById(${JSON.stringify(id)}).click()`);

async function main() {
  const portFile = join(profileDir, "DevToolsActivePort");
  let target;
  for (let i = 0; i < 120 && !target; i++) {
    await sleep(250);
    if (!existsSync(portFile)) continue;
    const port = Number(readFileSync(portFile, "utf8").split("\n")[0]);
    try {
      const list = await (await fetch(`http://127.0.0.1:${port}/json`, { signal: AbortSignal.timeout(1500) })).json();
      target = list.find((t) => t.type === "page");
    } catch {
      /* browser still starting */
    }
  }
  if (!target) throw new Error("browser did not start");

  ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.onopen = resolve;
    ws.onerror = reject;
  });
  ws.onmessage = (event) => {
    const msg = JSON.parse(event.data);
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      msg.error ? reject(new Error(msg.error.message)) : resolve(msg.result);
    } else if (msg.method === "Runtime.consoleAPICalled" && ["warning", "error"].includes(msg.params.type)) {
      problems.push(`console: ${msg.params.args.map((a) => a.value ?? a.description).join(" ")}`);
    } else if (msg.method === "Runtime.exceptionThrown") {
      problems.push(`exception: ${msg.params.exceptionDetails.exception?.description ?? msg.params.exceptionDetails.text}`);
    } else if (msg.method === "Log.entryAdded" && msg.params.entry.level === "error") {
      problems.push(`log: ${msg.params.entry.text} ${msg.params.entry.url ?? ""}`);
    }
  };

  await send("Runtime.enable");
  await send("Log.enable");
  await send("Page.enable");
  await send("Emulation.setDeviceMetricsOverride", { width: 1080, height: 1920, deviceScaleFactor: 1, mobile: false });
  console.log("CONNECTED");
  const nav = await send("Page.navigate", { url: "http://localhost:8000/" });
  if (nav.errorText) throw new Error(`could not open the kiosk: ${nav.errorText}`);
  console.log("OPENED");

  await waitFor("document.getElementById('start') && !document.getElementById('start').disabled", 90_000, "model ready");
  await waitFor("document.querySelector('#showcase .showcase-slide img')?.naturalWidth > 0", 10_000, "a garment in the mirror while the kiosk waits");
  console.log("WELCOME_SHOWS", await evaluate("document.querySelector('#showcase .garment-name').textContent"));
  await shot("0_welcome");
  await click("start");
  await waitFor(
    "document.body.dataset.screen === 'choose' && !document.getElementById('cam').hidden && document.getElementById('cam').videoWidth > 0",
    15_000,
    "live camera in the mirror",
  );
  console.log("CAMERA", await evaluate("document.getElementById('cam').videoWidth + 'x' + document.getElementById('cam').videoHeight"));
  console.log("GO_BEFORE_PICK", await evaluate("document.getElementById('go').textContent + ' disabled=' + document.getElementById('go').disabled"));
  const hasDresses = await evaluate("!document.getElementById('tabs').hidden");
  console.log("TABS", hasDresses ? "shown" : "hidden (the catalogue has one kind of garment)");
  await shot("1_choose_live");

  const goButton = "document.getElementById('go').textContent + ' disabled=' + document.getElementById('go').disabled";
  const pickFirst = (group) =>
    evaluate(`document.querySelector('#tabs button[data-group="${group}"]').click(); document.querySelector('#rail .garment').click(); document.querySelector('#rail .garment[aria-pressed="true"] .garment-name').textContent`);

  // Countdown -> photo -> confirm. Returns once the confirm screen shows the photo.
  async function takePhoto(tag, timeoutMs) {
    await sleep(1300);
    console.log(`${tag}_COUNTDOWN`, await screen(), await evaluate("document.getElementById('count').textContent"),
      "footLine=" + (await evaluate("!document.getElementById('guide').hidden")));
    await shot(`${tag.toLowerCase()}_countdown`);
    await waitFor("document.body.dataset.screen === 'confirm'", timeoutMs, "photo taken");
    console.log(`${tag}_PHOTO`, await evaluate("document.getElementById('shot').naturalWidth + 'x' + document.getElementById('shot').naturalHeight"));
    await shot(`${tag.toLowerCase()}_confirm`);
  }

  // Working screen -> result. Fails if the kiosk shows its problem screen instead.
  async function waitResult(tag, started) {
    await sleep(6_000);
    console.log(`${tag}_WORKING`, await screen(), await evaluate("document.getElementById('percent').textContent"));
    await shot(`${tag.toLowerCase()}_working`);
    await waitFor("['result', 'problem'].includes(document.body.dataset.screen)", 120_000, "result");
    const where = await screen();
    console.log(`${tag}_RESULT`, where, `${((Date.now() - started) / 1000).toFixed(1)}s`,
      await evaluate("document.getElementById('look').naturalWidth + 'x' + document.getElementById('look').naturalHeight"),
      "onCard=" + (await evaluate("fetch('/api/status').then(r => r.json()).then(j => j.on_card)")));
    await sleep(700);
    await shot(`${tag.toLowerCase()}_result`);
    if (where !== "result") throw new Error(`${tag}: ${await evaluate("document.getElementById('problem-text').textContent")}`);
  }

  if (hasDresses) {
    console.log("DRESS_PICKED", await pickFirst("dress"), "|", await evaluate(goButton));
    await shot("dress_choose");
    await click("go");
    await takePhoto("DRESS", 14_000);
    const started = Date.now();
    await click("use-shot");
    await waitResult("DRESS", started);
    console.log("DRESS_NOTE", await evaluate("document.getElementById('result-note').textContent"));

    // A top on the same head-to-toe photo: no new photo, the other model takes the card.
    await click("another");
    console.log("TOP_PICKED", await pickFirst("top"), "|", await evaluate(goButton));
    const again = Date.now();
    await click("go");
    await waitResult("TOP", again);
  } else {
    await evaluate("document.querySelector('#rail .garment').click()");
    console.log("TOP_PICKED", await evaluate(goButton));
    await click("go");
    await takePhoto("TOP", 8_000);
    const started = Date.now();
    await click("use-shot");
    await waitResult("TOP", started);
  }

  // "Yangi surat olish" from the result: back through the countdown to a fresh photo.
  await click("reshoot-result");
  console.log("RESHOOT", await screen());
  await waitFor("document.body.dataset.screen === 'confirm'", 8_000, "second photo taken");
  console.log("RESHOOT_DONE", await screen());

  await click("end");
  await sleep(500);
  console.log("ENDED", await screen(),
    "cameraStopped=" + (await evaluate("document.getElementById('cam').srcObject === null")),
    "photoCleared=" + (await evaluate("document.getElementById('shot').getAttribute('src') === null")),
    "serverResultsLeft=" + (await evaluate("fetch('/api/status').then(r => r.json()).then(j => j.results_in_memory)")));

  console.log("PAGE_PROBLEMS", JSON.stringify(problems));
  await send("Browser.close").catch(() => {});
}

main()
  .catch(async (err) => {
    console.log("FAILED", err.message);
    try {
      console.log("WHERE", await evaluate("JSON.stringify({href: location.href, screen: document.body?.dataset.screen, start: document.getElementById('start')?.textContent, text: document.body?.innerText.slice(0, 200)})"));
      await shot("failed");
    } catch (e) {
      console.log("NO_DIAGNOSTICS", e.message);
    }
    console.log("PAGE_PROBLEMS", JSON.stringify(problems));
    process.exitCode = 1;
  })
  .finally(() => {
    setTimeout(() => {
      stopBrowser();
      process.exit();
    }, 800);
  });
