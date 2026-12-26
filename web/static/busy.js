const $ = (id) => document.getElementById(id);
const status = $("status");
const bar = $("bar");
let started = Date.now() - Number(status.dataset.elapsed) * 1000;

function showElapsed() {
  const seconds = Math.max(0, Math.round((Date.now() - started) / 1000));
  const minutes = Math.floor(seconds / 60);
  $("elapsed").textContent = (minutes ? minutes + " min " : "") + (seconds % 60) + " s so far";
}

async function poll() {
  try {
    const reply = await fetch("/jobs/" + status.dataset.job + "/status.json", { cache: "no-store" });
    const state = await reply.json();
    if (!reply.ok || ["done", "error", "missing"].includes(state.status)) {
      location.reload();  // the server renders the guide, the error, or "not found"
      return;
    }
    $("stage").textContent = state.stage || "Working";
    $("detail").textContent = state.detail || "";
    document.title = (state.stage || "Working") + " | Teardown";
    started = Date.now() - state.elapsed_s * 1000;
    if (typeof state.pct === "number") bar.value = state.pct;
    else bar.removeAttribute("value");  // no value: the bar shows activity, not a made-up number
  } catch {
    $("detail").textContent = "Lost contact with the server. Still trying.";
  }
  setTimeout(poll, 2000);
}

showElapsed();
setInterval(showElapsed, 1000);
poll();
