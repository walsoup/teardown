const $ = (id) => document.getElementById(id);
document.documentElement.classList.add("js");

const video = $("video");
const cards = [...$("steps").children];
const rows = [...$("rows").children];
const seeks = cards.map((card) => Number(card.dataset.seek));
const wide = matchMedia("(min-width: 961px)");

// Steps are always known by their teardown index. Reassembly only changes the
// order they are walked in, so ticks and bookmarks stay on the right step.
let order = cards.map((_, index) => index);
let current = 0;

const guideId = $("guide").dataset.base.split("/").pop();
const store = {
  load(kind) {
    try {
      const saved = JSON.parse(localStorage.getItem("td4-" + kind + "-" + guideId));
      return new Set(Array.isArray(saved) ? saved.filter((index) => index in cards) : []);
    } catch {
      return new Set();
    }
  },
  save(kind, set) {
    try {
      localStorage.setItem("td4-" + kind + "-" + guideId, JSON.stringify([...set]));
    } catch {
      // Private window or full storage: ticks last until the page closes.
    }
  },
};
const done = store.load("done");
const kept = store.load("bookmarks");

function paint() {
  const place = order.indexOf(current);
  cards.forEach((card, index) => card.classList.toggle("current", index === current));
  rows.forEach((row) => {
    const index = Number(row.dataset.step);
    row.classList.toggle("is-done", done.has(index));
    row.classList.toggle("is-kept", kept.has(index));
    const button = row.firstElementChild;
    if (index === current) button.setAttribute("aria-current", "step");
    else button.removeAttribute("aria-current");
  });
  $("prev").disabled = place === 0;
  $("next").disabled = place === order.length - 1;
  $("done").setAttribute("aria-pressed", done.has(current));
  $("done-label").textContent = done.has(current) ? "Done" : "Mark done";
  $("keep").setAttribute("aria-pressed", kept.has(current));
  $("tally-bar").value = done.size;
  $("tally").textContent = done.size + " of " + cards.length + " done";
}

function revealRow() {
  const row = rows.find((item) => Number(item.dataset.step) === current);
  const list = $("rows");
  if (row.offsetTop < list.scrollTop || row.offsetTop + row.offsetHeight > list.scrollTop + list.clientHeight) {
    list.scrollTop = row.offsetTop - list.clientHeight / 3;
  }
}

/** Show a step because the reader asked for it. */
function open(index, { seek = true, scroll = true, focus = false } = {}) {
  current = index;
  paint();
  revealRow();
  history.replaceState(null, "", "#step-" + (index + 1));
  if (seek) video.currentTime = seeks[index];
  if (scroll) {
    const card = cards[index];
    if (card.getBoundingClientRect().top < 0 || !wide.matches) card.scrollIntoView({ block: "start" });
  }
  // From the list, take keyboard and screen reader users to the step itself.
  if (focus) cards[index].querySelector("h2").focus({ preventScroll: true });
}

function move(offset) {
  const next = order[order.indexOf(current) + offset];
  if (next !== undefined) open(next);
}

function toggle(set, kind) {
  if (set.has(current)) set.delete(current);
  else set.add(current);
  store.save(kind, set);
  paint();
}

function markDone() {
  toggle(done, "done");
  if (done.has(current)) move(1);
}

$("prev").addEventListener("click", () => move(-1));
$("next").addEventListener("click", () => move(1));
$("done").addEventListener("click", markDone);
$("keep").addEventListener("click", () => toggle(kept, "bookmarks"));
$("rows").addEventListener("click", (event) => {
  const button = event.target.closest("[data-go]");
  if (button) open(Number(button.dataset.go), { focus: true });
});

$("reverse").addEventListener("click", () => {
  order.reverse();
  rows.reverse();
  $("rows").append(...rows);
  const reversed = order[0] !== 0;
  $("reverse").setAttribute("aria-pressed", reversed);
  $("reverse-note").hidden = !reversed;
  open(order[0], { scroll: false });
});

$("find").addEventListener("input", () => {
  const words = $("find").value.toLowerCase().split(/\s+/).filter(Boolean);
  let shown = 0;
  for (const row of rows) {
    const match = words.every((word) => row.dataset.words.includes(word));
    row.hidden = !match;
    shown += match;
  }
  $("no-rows").hidden = shown > 0;
});

// ---- video: while it plays, the page follows it

function stepAt(time) {
  let best = -1;
  seeks.forEach((seek, index) => {
    if (seek <= time + 0.25 && (best < 0 || seek > seeks[best])) best = index;
  });
  return best;
}

video.addEventListener("timeupdate", () => {
  if (video.paused || video.seeking || $("reverse").getAttribute("aria-pressed") === "true") return;
  const index = stepAt(video.currentTime);
  // Steps from one narration window can share a time. Stay on the one the
  // reader is on rather than jumping to another with the same time.
  if (index < 0 || seeks[index] === seeks[current]) return;
  open(index, { seek: false, scroll: false });
});
video.addEventListener("error", () => {
  video.hidden = true;
  $("video-error").hidden = false;
});

// ---- pictures

$("steps").addEventListener("click", (event) => {
  const card = event.target.closest(".step");
  const thumb = event.target.closest(".strip button");
  if (thumb) {
    card.querySelector(".photo img").src = thumb.dataset.src;
    for (const other of thumb.parentElement.children) other.setAttribute("aria-pressed", other === thumb);
  } else if (event.target.closest(".photo")) {
    const image = card.querySelector(".photo img");
    $("zoom-img").src = image.src;
    $("zoom-img").alt = image.alt;
    $("zoom").showModal();
  } else if (event.target.closest("[data-play]")) {
    video.currentTime = seeks[Number(card.dataset.step)];
    video.play().catch(() => {});
    if (!wide.matches) video.scrollIntoView({ block: "start" });
  }
});
for (const first of document.querySelectorAll(".strip button:first-child")) first.setAttribute("aria-pressed", "true");
$("zoom").addEventListener("click", (event) => {
  if (event.target.id !== "zoom-img") $("zoom").close();
});

// ---- keyboard

document.addEventListener("keydown", (event) => {
  if (event.ctrlKey || event.metaKey || event.altKey || $("zoom").open) return;
  if (event.target.closest("input, textarea, video")) return;
  const key = event.key.toLowerCase();
  if (key === "j" || key === "arrowleft") move(-1);
  else if (key === "k" || key === "arrowright") move(1);
  else if (key === "d") markDone();
});

// ---- start, on the step named in the address if there is one

function fromHash() {
  const match = /^#step-(\d+)$/.exec(location.hash);
  const index = match ? Number(match[1]) - 1 : -1;
  return index in cards ? index : -1;
}
addEventListener("hashchange", () => {
  if (fromHash() >= 0) open(fromHash());
});
if (!wide.matches) $("index").open = false;
current = Math.max(0, fromHash());
paint();
if (current) {
  const seek = () => { video.currentTime = seeks[current]; };
  if (video.readyState) seek();
  else video.addEventListener("loadedmetadata", seek, { once: true });
  cards[current].scrollIntoView({ block: "start" });
}
