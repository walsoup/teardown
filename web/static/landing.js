const $ = (id) => document.getElementById(id);
const form = $("build");
const picker = $("video");
const drop = $("drop");
const maxMb = Number(form.dataset.maxMb);
const defaultNote = $("drop-note").textContent;

function showChoice() {
  const file = picker.files[0];
  $("url").setCustomValidity("");
  $("drop-title").textContent = file ? file.name : "Choose a video or drop it here";
  $("drop-note").textContent = file ? (file.size / 1048576).toFixed(1) + " MB. Choose again to replace it." : defaultNote;
  picker.setCustomValidity(file && file.size > maxMb * 1048576 ? "Keep the video under " + maxMb + " MB." : "");
  if (file) {
    $("url").value = "";
    picker.reportValidity();
  }
}

picker.addEventListener("change", showChoice);
$("url").addEventListener("input", () => {
  $("url").setCustomValidity("");
  if ($("url").value && picker.files.length) {
    picker.value = "";
    showChoice();
  }
});

for (const name of ["dragenter", "dragover"]) {
  drop.addEventListener(name, (event) => {
    event.preventDefault();
    drop.classList.add("over");
  });
}
for (const name of ["dragleave", "drop"]) {
  drop.addEventListener(name, (event) => {
    event.preventDefault();
    drop.classList.remove("over");
  });
}
drop.addEventListener("drop", (event) => {
  if (event.dataTransfer.files.length) {
    picker.files = event.dataTransfer.files;
    showChoice();
  }
});

function setUploading(on) {
  $("upload").hidden = !on;
  $("submit").disabled = on;
}

// Files go up as raw bytes so there is real progress to show. A YouTube link
// uses the ordinary form post, and so does everything when scripts are off.
form.addEventListener("submit", (event) => {
  const file = picker.files[0];
  const link = $("url").value.trim();
  $("url").setCustomValidity(file || link ? "" : "Add a video file or a YouTube link.");
  if (!form.reportValidity()) {
    event.preventDefault();
    return;
  }
  if (!file) {
    $("submit").disabled = true;
    return;
  }
  event.preventDefault();
  setUploading(true);
  const request = new XMLHttpRequest();
  request.open("POST", "/jobs");
  request.setRequestHeader("Content-Type", "application/octet-stream");
  request.setRequestHeader("X-TD-CSRF", form.elements.csrf.value);
  request.setRequestHeader("X-TD-Rights", "yes");
  // Header values must be Latin-1; the server decodes this.
  request.setRequestHeader("X-TD-Attribution", encodeURIComponent($("attribution").value));
  request.upload.addEventListener("progress", (progress) => {
    if (!progress.lengthComputable) return;
    const percent = Math.round((100 * progress.loaded) / progress.total);
    $("upload-bar").value = percent;
    $("upload-note").textContent = percent < 100 ? "Uploading, " + percent + "%" : "Upload finished, starting the build";
  });
  // The server answers with a redirect: to the job, or back here with a reason.
  request.addEventListener("load", () => location.assign(request.responseURL || "/?e=failed"));
  request.addEventListener("error", () => location.assign("/?e=cut"));
  request.send(file);
});

// Coming back with the browser's Back button must not leave the form locked.
addEventListener("pageshow", () => {
  setUploading(false);
  showChoice();
});

const building = document.querySelectorAll("[data-job]");
async function refresh() {
  for (const row of building) {
    try {
      const reply = await fetch("/jobs/" + row.dataset.job + "/status.json", { cache: "no-store" });
      const state = await reply.json();
      if (["done", "error", "missing"].includes(state.status)) {
        // Do not throw away a form someone is filling in.
        const idle = !picker.files.length && !$("url").value && $("upload").hidden;
        if (idle) location.reload();
        else row.querySelector("[data-stage]").textContent = state.status === "done" ? "Ready to open" : "Stopped";
        continue;
      }
      row.querySelector("[data-stage]").textContent = state.stage || "Working";
    } catch {
      // Offline for a moment; the next round tries again.
    }
  }
  setTimeout(refresh, 4000);
}
if (building.length) refresh();
