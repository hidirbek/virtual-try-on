"use strict";

// DILMUSS oyna - kiosk screen logic.
// Flow: welcome -> choose a garment -> countdown -> confirm the photo -> working -> result.
// The customer's photo lives only in this page's memory and is dropped when the session ends.
//
// The catalogue has two groups. A top works with a photo from the hips up. A dress needs the
// whole figure, so picking one asks for a new, full-length photo (with a longer countdown,
// because the customer has to step back from the screen first).

// A shop screen that reaches the kiosk through its public address has typed the access key
// once. If the key has been changed since, every request comes back "401": go to the page
// that asks for it instead of showing a broken kiosk. (On the kiosk's own computer this
// never happens.)
const plainFetch = window.fetch.bind(window);
window.fetch = async (...args) => {
  const answer = await plainFetch(...args);
  if (answer.status === 401) location.replace("/kirish");
  return answer;
};

const IDLE_MS = 90_000; // an untouched kiosk ends the session by itself
const SHOWCASE_MS = 3500; // how long each garment stays in the mirror on the welcome screen
const PHOTO_MAX_HEIGHT = 1296;
const MIRROR_ASPECT = 2 / 3;
const COUNTDOWN = { upper: 3, full: 7 }; // seconds

const TEXT = {
  ready: "Boshlash",
  loadFailed: "Ishga tushmadi",
  loadFailedNote: "Dastur to‘liq yuklanmadi. Uni yopib, qayta oching.",
  takePhoto: "Suratga tushish",
  takeFullPhoto: "To‘liq bo‘y bilan tushish",
  tryOn: "Kiyib ko‘rish",
  poseUpper: "To‘g‘ri turing va qo‘llaringizni yon tomonga biroz oching. Yelkangiz va qo‘llaringiz to‘liq ko‘rinsin.",
  poseFull: "Oynadan 2–3 qadam orqaga turing: boshingizdan oyog‘ingizgacha ko‘rinsin. Qo‘llaringizni yon tomonga biroz oching.",
  checkUpper: "Yelkangiz va qo‘llaringiz to‘liq ko‘rinib tursa, kiyim aniqroq tushadi.",
  checkFull: "Boshingizdan oyog‘ingizgacha ko‘rinib tursa, ko‘ylak to‘liq tushadi.",
  noteTop: "Bu taxminiy ko‘rinish. O‘lcham va mato haqida sotuvchidan so‘rang.",
  noteDress: "Bu taxminiy ko‘rinish: rangi va uzunligi haqiqiy ko‘ylakda biroz boshqacha bo‘lishi mumkin. Asl surati yuqorida, o‘lcham haqida sotuvchidan so‘rang.",
  emptyCatalog: "Katalogda kiyim yo‘q. Sotuvchiga ayting.",
  failed: "Kiyimni kiydirib bo‘lmadi. Yelkangiz va qo‘llaringiz to‘liq ko‘rinadigan surat bilan qayta urinib ko‘ring.",
  offline: "Dastur javob bermayapti. Sotuvchiga ayting.",
  badPhoto: "Bu faylni surat sifatida ochib bo‘lmadi. Boshqa surat tanlang.",
};

// Why the camera did not start, by the browser's error name.
const CAMERA_PROBLEM = {
  NotAllowedError: "Brauzerda kameraga ruxsat berilmagan. Manzil satridagi kamera belgisini bosib ruxsat bering yoki tayyor suratni yuklang.",
  NotFoundError: "Kamera topilmadi. Kamerani ulang yoki tayyor suratni yuklang.",
  NotReadableError: "Kamerani boshqa dastur band qilgan. Uni yoping yoki tayyor suratni yuklang.",
  other: "Kamera ulanmadi. Sahifani yangilab ko‘ring yoki tayyor suratni yuklang.",
};

const $ = (id) => document.getElementById(id);

const ui = {
  mirror: $("mirror"),
  showcase: $("showcase"),
  cam: $("cam"),
  cameraWhy: $("camera-why"),
  shot: $("shot"),
  look: $("look"),
  guide: $("guide"),
  count: $("count"),
  cameraOff: $("camera-off"),
  upload: $("upload"),
  fill: $("frame-fill"),
  compare: $("compare"),
  seeLook: $("see-look"),
  seeShot: $("see-shot"),
  end: $("end"),
  start: $("start"),
  welcomeNote: $("welcome-note"),
  tabs: $("tabs"),
  rail: $("rail"),
  go: $("go"),
  reshoot: $("reshoot"),
  poseLead: $("pose-lead"),
  checkLead: $("check-lead"),
  useShot: $("use-shot"),
  retake: $("retake"),
  percent: $("percent"),
  pickedWorking: $("picked-working"),
  pickedResult: $("picked-result"),
  resultNote: $("result-note"),
  another: $("another"),
  reshootResult: $("reshoot-result"),
  problemText: $("problem-text"),
  tryAgain: $("try-again"),
};

const state = {
  token: 0, // bumps when a session ends, so late answers from the server are ignored
  session: "", // names this customer's session to the server, so ending it forgets only their results
  catalog: [],
  group: "top", // which part of the catalogue is open: "top" or "dress"
  picked: null,
  shot: null,
  shotFull: false, // the photo was taken full-length, so a dress can go on it
  shotNarrow: false, // the photo is narrower than the mirror (an uploaded full-length one)
  shotUrl: "",
  lookUrl: "",
  showLook: true,
  stream: null,
  cameraPending: false,
  countTimer: 0,
  idleTimer: 0,
  showcaseTimer: 0,
  showcaseAt: 0, // which garment the welcome screen shows next
};

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// ---------- screens ----------

function screen() {
  return document.body.dataset.screen;
}

function show(name) {
  document.body.dataset.screen = name;
  if (name !== "working" && name !== "result") setProgress(0);
  if (name === "choose") refreshChoose();
  if (name === "countdown") ui.poseLead.textContent = wantsFull() ? TEXT.poseFull : TEXT.poseUpper;
  if (name === "confirm") ui.checkLead.textContent = state.shotFull ? TEXT.checkFull : TEXT.checkUpper;
  runShowcase(name === "welcome");
  paintMirror();
  armIdle();
}

/** The next photo should show the whole figure: a dress is picked, or the dresses are open. */
function wantsFull() {
  return (state.picked?.group ?? state.group) === "dress";
}

/** The photo we have can be used for the picked garment. */
function photoFits() {
  return Boolean(state.shot) && (state.picked?.group !== "dress" || state.shotFull);
}

function paintMirror() {
  const name = screen();
  const live = Boolean(state.stream) && (name === "countdown" || (name === "choose" && !state.shotUrl));
  const look = name === "result" && state.showLook && Boolean(state.lookUrl);
  const shot = !live && !look && Boolean(state.shotUrl) && name !== "welcome";

  ui.cam.hidden = !live;
  ui.look.hidden = !look;
  ui.shot.hidden = !shot;
  ui.guide.hidden = !(live && wantsFull());
  ui.mirror.dataset.fit = state.shotNarrow ? "whole" : "cover";
  ui.count.hidden = name !== "countdown";
  ui.cameraOff.hidden = !(name === "choose" && !state.shotUrl && !state.stream && !state.cameraPending);
  ui.compare.hidden = name !== "result";
  ui.end.hidden = name === "welcome";
  ui.seeLook.setAttribute("aria-pressed", String(state.showLook));
  ui.seeShot.setAttribute("aria-pressed", String(!state.showLook));
}

function setProgress(percent) {
  const value = Math.max(0, Math.min(100, percent));
  ui.fill.style.strokeDashoffset = String(100 - value);
  ui.percent.textContent = `${Math.round(value)}%`;
}

function fail(message) {
  ui.problemText.textContent = message;
  show("problem");
}

function armIdle() {
  clearTimeout(state.idleTimer);
  const name = screen();
  if (name === "welcome" || name === "working") return;
  state.idleTimer = setTimeout(endSession, IDLE_MS);
}

// ---------- catalogue ----------

function formatSom(amount) {
  return String(amount).replace(/\B(?=(\d{3})+(?!\d))/g, "\u00a0");
}

/** The brand typeface has no "ʻ" (U+02BB); "‘" looks the same and is in it. The screen's own
    texts are already written that way, the catalogue's names are not. */
function inBrandType(text) {
  return String(text).replaceAll("\u02BB", "\u2018");
}

function garmentText(item) {
  const box = document.createElement("div");
  box.className = "garment-text";

  const name = document.createElement("p");
  name.className = "garment-name";
  name.textContent = inBrandType(item.name);

  const code = document.createElement("p");
  code.className = "garment-code";
  code.textContent = item.code;

  box.append(name, code);

  if (item.old_price > item.price) {
    const old = document.createElement("p");
    old.className = "price-old";
    const was = document.createElement("s");
    was.textContent = `${formatSom(item.old_price)} so‘m`;
    const off = document.createElement("span");
    off.className = "off";
    off.textContent = `\u2013${Math.round(100 * (1 - item.price / item.old_price))}%`; // en dash: the typeface has no minus sign
    old.append(was, off);
    box.append(old);
  }

  const price = document.createElement("p");
  price.className = "price";
  const unit = document.createElement("small");
  unit.textContent = " so‘m";
  price.append(formatSom(item.price), unit);
  box.append(price);

  return box;
}

function garmentImage(item) {
  const img = new Image();
  img.src = item.image;
  img.alt = "";
  return img;
}

function inGroup(group) {
  return state.catalog.filter((item) => item.group === group);
}

function openGroup(group) {
  state.group = group;
  if (state.picked?.group !== group) state.picked = null;
  renderRail();
  refreshChoose();
  paintMirror();
}

function renderRail() {
  ui.rail.replaceChildren();
  ui.rail.scrollTop = 0;
  ui.tabs.hidden = !(inGroup("top").length && inGroup("dress").length); // one group: nothing to switch
  if (!state.catalog.length) {
    const empty = document.createElement("p");
    empty.className = "lead";
    empty.textContent = TEXT.emptyCatalog;
    ui.rail.append(empty);
    return;
  }
  for (const item of inGroup(state.group)) {
    const card = document.createElement("button");
    card.type = "button";
    card.className = "garment";
    card.dataset.id = item.id;
    card.setAttribute("aria-pressed", "false");
    card.append(garmentImage(item), garmentText(item));
    card.addEventListener("click", () => {
      state.picked = item;
      refreshChoose();
      paintMirror();
    });
    ui.rail.append(card);
  }
}

function showPicked(container) {
  container.replaceChildren(garmentImage(state.picked), garmentText(state.picked));
}

// ---------- shop window ----------
// While the kiosk waits for a customer, the mirror shows the garments one after another,
// a dress and a top in turn, each with its price.

function turnShowcase() {
  const dresses = inGroup("dress");
  const tops = inGroup("top");
  const order = [];
  for (let i = 0; i < Math.max(dresses.length, tops.length); i++) {
    if (dresses[i]) order.push(dresses[i]);
    if (tops[i]) order.push(tops[i]);
  }
  if (!order.length) return;
  const item = order[state.showcaseAt % order.length];
  state.showcaseAt += 1;

  const slide = document.createElement("figure");
  slide.className = "showcase-slide";
  slide.append(garmentImage(item), garmentText(item));
  const before = [...ui.showcase.children];
  ui.showcase.append(slide); // fades in over the one before it
  setTimeout(() => before.forEach((old) => old.remove()), 1000);
}

function runShowcase(on) {
  clearInterval(state.showcaseTimer);
  on = on && state.catalog.length > 0;
  ui.showcase.hidden = !on;
  if (!on) {
    ui.showcase.replaceChildren();
    return;
  }
  if (!ui.showcase.children.length) turnShowcase();
  state.showcaseTimer = setInterval(turnShowcase, SHOWCASE_MS);
}

function refreshChoose() {
  for (const card of ui.rail.querySelectorAll(".garment")) {
    card.setAttribute("aria-pressed", String(Number(card.dataset.id) === state.picked?.id));
  }
  for (const tab of ui.tabs.querySelectorAll("button")) {
    tab.setAttribute("aria-pressed", String(tab.dataset.group === state.group));
  }
  const fits = photoFits();
  ui.go.textContent = fits ? TEXT.tryOn : wantsFull() ? TEXT.takeFullPhoto : TEXT.takePhoto;
  // With a photo that does not fit (hips-up, but a dress is picked) the button takes a new one.
  ui.go.disabled = !state.picked || (!state.shot && !state.stream);
  ui.reshoot.hidden = !fits; // otherwise the main button already takes a new photo
}

// ---------- camera and photo ----------

/** Runs in the background: the browser may be waiting for the camera permission answer. */
async function startCamera() {
  if (state.stream || state.cameraPending) return;
  state.cameraPending = true;
  const token = state.token;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: "user", width: { ideal: 1920 }, height: { ideal: 1080 } },
      audio: false,
    });
    if (token !== state.token) {
      stream.getTracks().forEach((track) => track.stop()); // that session is over
    } else {
      state.stream = stream;
      ui.cam.srcObject = stream;
      await ui.cam.play();
    }
  } catch (err) {
    console.warn("camera:", err?.name, err?.message);
    if (token === state.token) {
      stopCamera(); // the mirror now says why and offers "Surat yuklash"
      ui.cameraWhy.textContent = CAMERA_PROBLEM[err?.name] ?? CAMERA_PROBLEM.other;
    }
  } finally {
    state.cameraPending = false;
    if (token !== state.token && screen() !== "welcome") {
      startCamera(); // a new session began while the old request was pending
    } else {
      if (screen() === "choose") refreshChoose();
      paintMirror();
    }
  }
}

function stopCamera() {
  state.stream?.getTracks().forEach((track) => track.stop());
  state.stream = null;
  ui.cam.srcObject = null;
}

/** The part of a w x h picture that the mirror shows (same rule as object-fit: cover). */
function mirrorCrop(w, h) {
  if (w / h > MIRROR_ASPECT) {
    const cw = h * MIRROR_ASPECT;
    return [(w - cw) / 2, 0, cw, h];
  }
  const ch = w / MIRROR_ASPECT;
  return [0, (h - ch) * 0.12, w, ch];
}

/** The part of a w x h picture to keep. A full-length photo that is narrower than the
    mirror (an uploaded one) is kept whole, so the feet are not cut off. */
function photoCrop(w, h, full) {
  return full && w / h < MIRROR_ASPECT ? [0, 0, w, h] : mirrorCrop(w, h);
}

function toPhoto(source, [sx, sy, sw, sh], mirrored) {
  const scale = Math.min(1, PHOTO_MAX_HEIGHT / sh);
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(sw * scale);
  canvas.height = Math.round(sh * scale);
  const ctx = canvas.getContext("2d");
  if (mirrored) {
    ctx.translate(canvas.width, 0);
    ctx.scale(-1, 1);
  }
  ctx.drawImage(source, sx, sy, sw, sh, 0, 0, canvas.width, canvas.height);
  return new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.92));
}

function setShot(blob, full, crop) {
  clearShot();
  state.shot = blob;
  state.shotFull = full;
  state.shotNarrow = crop[2] / crop[3] < MIRROR_ASPECT - 0.02;
  state.shotUrl = URL.createObjectURL(blob);
  ui.shot.src = state.shotUrl;
}

function clearShot() {
  if (state.shotUrl) URL.revokeObjectURL(state.shotUrl);
  if (state.lookUrl) URL.revokeObjectURL(state.lookUrl);
  state.shot = null;
  state.shotFull = false;
  state.shotNarrow = false;
  state.shotUrl = "";
  state.lookUrl = "";
  state.showLook = true;
  ui.shot.removeAttribute("src");
  ui.look.removeAttribute("src");
}

function newPhoto() {
  if (!state.stream) {
    clearShot();
    show("choose"); // the mirror now offers "Surat yuklash"
    return;
  }
  const full = wantsFull();
  show("countdown");
  let left = full ? COUNTDOWN.full : COUNTDOWN.upper;
  ui.count.textContent = String(left);
  clearInterval(state.countTimer);
  state.countTimer = setInterval(async () => {
    left -= 1;
    if (left > 0) {
      ui.count.textContent = String(left);
      return;
    }
    clearInterval(state.countTimer);
    const token = state.token;
    const crop = photoCrop(ui.cam.videoWidth, ui.cam.videoHeight, full);
    const blob = await toPhoto(ui.cam, crop, true);
    if (token !== state.token || !blob) return;
    setShot(blob, full, crop);
    show("confirm");
  }, 1000);
}

async function onUpload() {
  const file = ui.upload.files[0];
  ui.upload.value = "";
  if (!file) return;
  const token = state.token;
  try {
    const full = wantsFull();
    const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
    const crop = photoCrop(bitmap.width, bitmap.height, full);
    const blob = await toPhoto(bitmap, crop, false);
    bitmap.close();
    if (token !== state.token || !blob) return;
    setShot(blob, full, crop);
    show("confirm");
  } catch {
    fail(TEXT.badPhoto);
  }
}

// ---------- try-on ----------

async function tryOn() {
  if (!state.picked || !photoFits()) {
    show("choose");
    return;
  }
  const token = state.token;
  showPicked(ui.pickedWorking);
  show("working");

  try {
    const form = new FormData();
    form.append("photo", state.shot, "photo.jpg");
    form.append("garment_id", String(state.picked.id));
    form.append("session", state.session);
    const sent = await fetch("/api/tryon", { method: "POST", body: form });
    if (!sent.ok) throw new Error(`tryon ${sent.status}`);
    const { job_id: jobId } = await sent.json();

    for (;;) {
      await sleep(500);
      if (token !== state.token) return;
      const answer = await fetch(`/api/jobs/${jobId}`);
      if (!answer.ok) throw new Error(`job ${answer.status}`);
      const job = await answer.json();
      if (token !== state.token) return;
      if (job.status === "error") {
        fail(TEXT.failed);
        return;
      }
      if (job.status === "done") break;
      setProgress(100 * job.progress); // the server knows which model is working and how far it is
    }

    const picture = await fetch(`/api/jobs/${jobId}/result`);
    if (!picture.ok) throw new Error(`result ${picture.status}`);
    const blob = await picture.blob();
    if (token !== state.token) return;

    if (state.lookUrl) URL.revokeObjectURL(state.lookUrl);
    state.lookUrl = URL.createObjectURL(blob);
    state.showLook = true;
    ui.look.src = state.lookUrl;
    await ui.look.decode().catch(() => {});
    if (token !== state.token) return;

    setProgress(100);
    showPicked(ui.pickedResult);
    ui.resultNote.textContent = state.picked.group === "dress" ? TEXT.noteDress : TEXT.noteTop;
    show("result");
  } catch {
    if (token === state.token) fail(TEXT.offline);
  }
}

// ---------- session ----------

async function fetchCatalog() {
  const answer = await fetch("/api/catalog");
  if (!answer.ok) throw new Error(`catalog ${answer.status}`);
  return answer.json();
}

/** At start-up: get the garments for the welcome screen as soon as the server answers. */
async function fillShowcase() {
  while (!state.catalog.length) {
    try {
      state.catalog = await fetchCatalog();
      break; // an empty catalogue is an answer too
    } catch {
      await sleep(1500); // the server is still starting
    }
  }
  if (screen() === "welcome") runShowcase(true);
}

async function begin() {
  ui.start.disabled = true;
  try {
    state.catalog = await fetchCatalog(); // again, so a garment added today is there
  } catch {
    ui.start.disabled = false;
    fail(TEXT.offline);
    return;
  }
  state.group = inGroup("top").length ? "top" : "dress";
  renderRail();
  ui.start.disabled = false;
  state.session = crypto.randomUUID();
  startCamera();
  show("choose");
}

function endSession() {
  state.token += 1;
  clearInterval(state.countTimer);
  clearTimeout(state.idleTimer);
  if (state.session) {
    fetch(`/api/sessions/${state.session}`, { method: "DELETE" }).catch(() => {});
    state.session = "";
  }
  clearShot();
  state.picked = null;
  stopCamera();
  show("welcome");
}

async function waitForModel() {
  for (;;) {
    try {
      const status = await (await fetch("/api/status")).json();
      if (status.model === "ready") {
        ui.start.textContent = TEXT.ready;
        ui.start.disabled = false;
        return;
      }
      if (status.model === "error") {
        ui.start.textContent = TEXT.loadFailed;
        ui.welcomeNote.textContent = TEXT.loadFailedNote;
        return;
      }
    } catch {
      // the server is still starting
    }
    await sleep(1500);
  }
}

// ---------- wiring ----------

ui.start.addEventListener("click", begin);
ui.end.addEventListener("click", endSession);
ui.go.addEventListener("click", () => (photoFits() ? tryOn() : newPhoto()));
for (const tab of ui.tabs.querySelectorAll("button")) {
  tab.addEventListener("click", () => openGroup(tab.dataset.group));
}
ui.reshoot.addEventListener("click", newPhoto);
ui.reshootResult.addEventListener("click", newPhoto);
ui.retake.addEventListener("click", newPhoto);
ui.useShot.addEventListener("click", tryOn);
ui.another.addEventListener("click", () => show("choose"));
ui.tryAgain.addEventListener("click", () => show(state.catalog.length ? "choose" : "welcome"));
ui.upload.addEventListener("change", onUpload);

ui.seeLook.addEventListener("click", () => {
  state.showLook = true;
  paintMirror();
});
ui.seeShot.addEventListener("click", () => {
  state.showLook = false;
  paintMirror();
});

for (const type of ["pointerdown", "keydown"]) {
  document.addEventListener(type, armIdle, { passive: true });
}

paintMirror();
waitForModel();
fillShowcase();
