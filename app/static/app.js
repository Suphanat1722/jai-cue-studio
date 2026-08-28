const $ = (s) => document.querySelector(s),
  $$ = (s) => [...document.querySelectorAll(s)];
let currentJob = null,
  selectedProfile = null,
  pollTimer = null,
  profiles = [],
  modelStatus = {};
const labels = {
  draft: "รอเลือกเสียง",
  queued: "อยู่ในคิว",
  running: "กำลังสร้าง",
  waiting_model: "รอโมเดล",
  retrying: "กำลังลองใหม่",
  paused: "หยุดชั่วคราว",
  cancelled: "ยกเลิกแล้ว",
  failed: "ผิดพลาด",
  completed: "สำเร็จ",
  completed_with_warnings: "สำเร็จพร้อมคำเตือน",
  pending: "รอ",
  processing: "กำลังสร้าง",
};
async function api(url, options = {}) {
  const r = await fetch(url, options);
  if (!r.ok) {
    let d;
    try {
      d = (await r.json()).detail;
    } catch {
      d = await r.text();
    }
    throw new Error(d || `HTTP ${r.status}`);
  }
  if (r.status === 204) return null;
  return r.json();
}
function notice(t, error = false) {
  const e = $("#notice");
  e.textContent = t;
  e.className = `notice${error ? " error" : ""}`;
  setTimeout(() => e.classList.add("hidden"), 8000);
}
function go(n) {
  $$(".panel:not(.settings-panel)").forEach((x) =>
    x.classList.remove("active"),
  );
  $$(".step").forEach((x) => x.classList.remove("active"));
  $(`#panel-${["", "upload", "voice", "progress", "output"][n]}`).classList.add(
    "active",
  );
  $(`.step[data-step="${n}"]`).classList.add("active");
  scrollTo({ top: 210, behavior: "smooth" });
}
function esc(v) {
  return String(v).replace(
    /[&<>'"]/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" })[
        c
      ],
  );
}
function ms(v) {
  const s = Math.floor(v / 1000),
    m = Math.floor(s / 60),
    h = Math.floor(m / 60);
  return `${String(h).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}.${String(v % 1000).padStart(3, "0")}`;
}
async function init() {
  await Promise.all([
    refreshModel(),
    loadProfiles(),
    loadJobs(),
    loadSettings(),
  ]);
  setInterval(refreshModel, 3000);
}
async function refreshModel() {
  try {
    modelStatus = await api("/api/model/status");
    const state = modelStatus.state || "unknown";
    const ready = state === "ready";
    $("#health").textContent = ready
      ? `${(modelStatus.device || "").toUpperCase()} พร้อมใช้งาน`
      : {
          downloading: "กำลังดาวน์โหลดโมเดล…",
          loading: "กำลังโหลดโมเดล…",
          error: "โมเดลมีปัญหา",
          not_downloaded: "ยังไม่มีโมเดล",
        }[state] || state;
    $("#health").className =
      `health ${ready ? "ok" : state === "error" ? "bad" : ""}`;
    const problem = esc(modelStatus.error || modelStatus.message || "");
    const hint = modelStatus.hint
      ? `<br><small>${esc(modelStatus.hint)}</small>`
      : "";
    $("#model-detail").innerHTML = ready
      ? `<strong>${esc(modelStatus.gpu || "CPU")}</strong> · ${esc(modelStatus.device)}${modelStatus.vram_mb ? ` · VRAM ${modelStatus.vram_mb} MB` : ""}<br><small>PyTorch ${esc(modelStatus.torch_version || "—")} · CUDA ${esc(modelStatus.cuda_version || "—")} · โมเดล ${modelStatus.source === "local" ? "local" : "Hugging Face"}</small>`
      : `<strong>${esc(state)}</strong><br><span>${problem}</span>${hint}`;
  } catch (e) {
    $("#health").textContent = "เชื่อมต่อไม่ได้";
    $("#health").className = "health bad";
  }
}
async function upload(file) {
  const b = new FormData();
  b.append("file", file);
  notice(`กำลังตรวจ ${file.name}…`);
  try {
    currentJob = await api("/api/jobs", { method: "POST", body: b });
    $("#source-summary").innerHTML =
      `<strong>${esc(currentJob.filename)}</strong> · ${currentJob.total_cues} cue · ${esc(currentJob.encoding)}`;
    go(2);
    await loadJobs();
  } catch (e) {
    notice(e.message, true);
  }
}
async function loadJobs() {
  const jobs = await api("/api/jobs"),
    e = $("#job-list");
  if (!jobs.length) {
    e.textContent = "ยังไม่มีงาน";
    return;
  }
  e.className = "job-list";
  e.innerHTML = jobs
    .slice(0, 8)
    .map(
      (j) =>
        `<div class="job-row" data-id="${j.id}"><div><strong>${esc(j.filename)}</strong><br><small>${j.completed_cues || 0}/${j.total_cues || 0} cue</small></div><small>${esc(j.voice_profile_name || "ยังไม่เลือกเสียง")}</small><span class="badge">${labels[j.status] || j.status}</span><button class="job-delete" data-delete-job="${j.id}" title="ลบโปรเจกต์">ลบ</button></div>`,
    )
    .join("");
  $$(".job-row").forEach(
    (x) =>
      (x.onclick = (event) => {
        if (event.target.closest(".job-delete")) return;
        openJob(x.dataset.id);
      }),
  );
  $$(".job-delete").forEach(
    (button) =>
      (button.onclick = (event) => {
        event.stopPropagation();
        deleteJob(button.dataset.deleteJob);
      }),
  );
}
async function loadProfiles() {
  profiles = await api("/api/voice-profiles");
  renderProfiles();
}
function renderProfiles() {
  const e = $("#profile-grid");
  if (!profiles.length) {
    e.innerHTML =
      '<div class="empty-profile">ยังไม่มีโปรไฟล์เสียง กด “เพิ่มเสียง” เพื่อสร้างรายการแรก</div>';
    return;
  }
  e.innerHTML = profiles
    .map(
      (p) =>
        `<article class="voice profile ${p.id === selectedProfile ? "selected" : ""}" data-id="${p.id}"><strong>${esc(p.name)}</strong><span>${(p.duration_ms / 1000).toFixed(1)} วินาที</span><audio controls preload="none" src="/api/voice-profiles/${p.id}/audio"></audio><small>${esc(p.transcript)}</small><button class="delete-profile" data-delete="${p.id}" title="ลบ">×</button></article>`,
    )
    .join("");
  $$(".profile").forEach(
    (x) =>
      (x.onclick = (e) => {
        if (e.target.closest("audio,.delete-profile")) return;
        selectedProfile = x.dataset.id;
        renderProfiles();
      }),
  );
  $$(".delete-profile").forEach(
    (x) => (x.onclick = () => deleteProfile(x.dataset.delete)),
  );
}
async function saveProfile() {
  const name = $("#profile-name").value.trim(),
    transcript = $("#profile-transcript").value.trim(),
    file = $("#profile-file").files[0];
  if (!name || !transcript || !file) {
    notice("กรอกชื่อ transcript และเลือกไฟล์เสียงให้ครบ", true);
    return;
  }
  const b = new FormData();
  b.append("name", name);
  b.append("transcript", transcript);
  b.append("file", file);
  $("#save-profile").disabled = true;
  try {
    const p = await api("/api/voice-profiles", { method: "POST", body: b });
    selectedProfile = p.id;
    await loadProfiles();
    toggleProfileForm(false);
    notice("สร้างโปรไฟล์เสียงแล้ว");
  } catch (e) {
    notice(e.message, true);
  } finally {
    $("#save-profile").disabled = false;
  }
}
async function deleteProfile(id) {
  if (!confirm("ลบโปรไฟล์เสียงนี้หรือไม่?")) return;
  try {
    await api(`/api/voice-profiles/${id}`, { method: "DELETE" });
    if (selectedProfile === id) selectedProfile = null;
    await loadProfiles();
  } catch (e) {
    notice(e.message, true);
  }
}
function toggleProfileForm(show) {
  $("#profile-form").classList.toggle("hidden", !show);
}
async function openJob(id) {
  resetCuePlayer();
  currentJob = await api(`/api/jobs/${id}`);
  if (["completed", "completed_with_warnings"].includes(currentJob.status))
    showOutput();
  else if (currentJob.status === "draft") {
    selectedProfile = currentJob.voice_profile_id;
    $("#source-summary").innerHTML =
      `<strong>${esc(currentJob.filename)}</strong> · ${currentJob.total_cues} cue`;
    go(2);
    renderProfiles();
  } else {
    go(3);
    renderJob();
    startPolling();
  }
}
async function startJob() {
  if (!selectedProfile) {
    notice("เลือกโปรไฟล์เสียงก่อนเริ่มงาน", true);
    return;
  }
  try {
    currentJob = await api(`/api/jobs/${currentJob.id}/start`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        voice_profile_id: selectedProfile,
        nfe_step: Number($("#nfe").value),
        speed: Number($("#speed").value),
      }),
    });
    go(3);
    renderJob();
    startPolling();
  } catch (e) {
    notice(e.message, true);
  }
}
function renderJob() {
  const j = currentJob,
    total = j.total_cues || 0,
    done = j.completed_cues || 0,
    p = total ? Math.round((done / total) * 100) : 0;
  $("#status-badge").textContent = labels[j.status] || j.status;
  $("#progress-label").textContent = `${done} / ${total} cue`;
  $("#progress-percent").textContent = `${p}%`;
  $("#progress-bar").style.width = `${p}%`;
  $("#wait-reason").textContent =
    j.error || j.wait_reason || "ผลลัพธ์ถูกบันทึกหลังจบแต่ละ cue";
  $("#chosen-profile").textContent = j.voice_profile_name || "—";
  $("#quality").textContent =
    `${j.nfe_step} steps · เลื่อนได้ ${j.max_start_delay_ms ?? 1000} ms`;
  const m = j.model_status || modelStatus;
  $("#device").textContent = (m.device || m.state || "—").toUpperCase();
  $("#pause").classList.toggle(
    "hidden",
    !["queued", "running", "retrying", "waiting_model"].includes(j.status),
  );
  $("#resume").classList.toggle(
    "hidden",
    !["paused", "failed"].includes(j.status),
  );
  $("#cancel").classList.toggle(
    "hidden",
    ["completed", "completed_with_warnings", "cancelled"].includes(j.status),
  );
  $("#delete-job").classList.toggle(
    "hidden",
    ["queued", "running", "retrying", "waiting_model"].includes(j.status),
  );
  $("#cue-table").innerHTML = (j.cues || [])
    .map(
      (c) =>
        `<tr><td>${c.source_index}</td><td>${ms(c.start_ms)} → ${ms(c.end_ms)}</td><td>${esc(c.text)}${c.warnings.length ? `<br><small class="muted">${c.warnings.join(" · ")}</small>` : ""}</td><td><div class="cue-actions"><span class="cue-status ${c.status}">${labels[c.status] || c.status}</span>${c.status === "completed" ? ` <button class="play-cue" data-cue="${c.id}">ฟัง</button>` : ""}${["failed", "completed"].includes(c.status) ? ` <button class="retry" data-cue="${c.id}">${c.status === "completed" ? "สร้างใหม่" : "ลองใหม่"}</button>` : ""}</div></td></tr>`,
    )
    .join("");
  $$(".retry").forEach((b) => (b.onclick = () => retryCue(b.dataset.cue)));
  $$(".play-cue").forEach((b) => (b.onclick = () => playCue(b.dataset.cue)));
}
function resetCuePlayer() {
  const audio = $("#cue-audio");
  audio.pause();
  audio.removeAttribute("src");
  audio.load();
  $("#cue-player").classList.add("hidden");
  $("#cue-player-label").textContent = "—";
}
function playCue(cueId) {
  const cue = (currentJob.cues || []).find(
    (item) => String(item.id) === String(cueId),
  );
  if (!cue) return;
  const audio = $("#cue-audio");
  audio.src = `/api/jobs/${currentJob.id}/cues/${cueId}/audio`;
  $("#cue-player-label").textContent = `Cue ${cue.source_index} · ${cue.text}`;
  $("#cue-player").classList.remove("hidden");
  audio.play().catch(() => notice("กดปุ่มเล่นในตัวเล่นเสียงอีกครั้ง", true));
}
function startPolling() {
  clearInterval(pollTimer);
  pollTimer = setInterval(refreshJob, 1500);
  refreshJob();
}
async function refreshJob() {
  if (!currentJob) return;
  try {
    currentJob = await api(`/api/jobs/${currentJob.id}`);
    renderJob();
    if (["completed", "completed_with_warnings"].includes(currentJob.status)) {
      clearInterval(pollTimer);
      showOutput();
    }
    await loadJobs();
  } catch (e) {
    console.error(e);
  }
}
function showOutput() {
  go(4);
  const id = currentJob.id;
  $("#finish-copy").textContent =
    currentJob.status === "completed_with_warnings"
      ? "สร้างครบแล้ว กรุณาตรวจรายงานช่วงที่ล้นเวลา"
      : "สร้างเสียงครบทุกช่วงแล้ว";
  $("#download-wav").href = `/api/jobs/${id}/outputs/wav`;
  $("#download-mp3").href = `/api/jobs/${id}/outputs/mp3`;
  $("#download-report").href = `/api/jobs/${id}/outputs/json`;
}
async function action(name) {
  try {
    currentJob = await api(`/api/jobs/${currentJob.id}/${name}`, {
      method: "POST",
    });
    renderJob();
    if (name === "resume") startPolling();
  } catch (e) {
    notice(e.message, true);
  }
}
async function retryCue(id) {
  try {
    currentJob = await api(`/api/jobs/${currentJob.id}/cues/${id}/retry`, {
      method: "POST",
    });
    renderJob();
    startPolling();
  } catch (e) {
    notice(e.message, true);
  }
}
async function deleteJob(id) {
  if (!id) return;
  if (
    !confirm(
      "ลบโปรเจกต์นี้พร้อม SRT เสียงราย cue และไฟล์ผลลัพธ์ทั้งหมดหรือไม่?",
    )
  )
    return;
  try {
    await api(`/api/jobs/${id}`, { method: "DELETE" });
    if (currentJob && currentJob.id === id) {
      clearInterval(pollTimer);
      resetCuePlayer();
      currentJob = null;
      $("#srt-file").value = "";
      go(1);
    }
    await loadJobs();
    notice("ลบโปรเจกต์เรียบร้อยแล้ว");
  } catch (e) {
    notice(e.message, true);
  }
}
async function loadSettings() {
  const s = await api("/api/settings/local");
  $("#setting-nfe").value = s.nfe_step;
  $("#setting-speed").value = s.inference_speed;
  $("#setting-max-delay").value = s.max_start_delay_ms;
  $("#allow-cpu").checked = s.allow_cpu;
  $("#nfe").value = s.nfe_step;
  $("#speed").value = s.inference_speed;
}
async function saveSettings() {
  try {
    const s = await api("/api/settings/local", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        nfe_step: Number($("#setting-nfe").value),
        inference_speed: Number($("#setting-speed").value),
        max_start_delay_ms: Number($("#setting-max-delay").value),
        allow_cpu: $("#allow-cpu").checked,
      }),
    });
    $("#nfe").value = s.nfe_step;
    $("#speed").value = s.inference_speed;
    notice("บันทึกการตั้งค่าแล้ว");
  } catch (e) {
    notice(e.message, true);
  }
}
$("#srt-file").onchange = (e) => e.target.files[0] && upload(e.target.files[0]);
$("#dropzone").ondragover = (e) => {
  e.preventDefault();
  e.currentTarget.classList.add("drag");
};
$("#dropzone").ondragleave = (e) => e.currentTarget.classList.remove("drag");
$("#dropzone").ondrop = (e) => {
  e.preventDefault();
  e.currentTarget.classList.remove("drag");
  e.dataTransfer.files[0] && upload(e.dataTransfer.files[0]);
};
$("#show-profile-form").onclick = () => toggleProfileForm(true);
$("#cancel-profile").onclick = () => toggleProfileForm(false);
$("#save-profile").onclick = saveProfile;
$("#start").onclick = startJob;
$("#pause").onclick = () => action("pause");
$("#resume").onclick = () => action("resume");
$("#cancel").onclick = () => action("cancel");
$("#delete-job").onclick = () => deleteJob(currentJob && currentJob.id);
$("#delete-output-job").onclick = () => deleteJob(currentJob && currentJob.id);
$("#new-job").onclick = () => {
  resetCuePlayer();
  currentJob = null;
  $("#srt-file").value = "";
  go(1);
};
$("#save-settings").onclick = saveSettings;
$$("[data-go]").forEach((b) => (b.onclick = () => go(Number(b.dataset.go))));
init();
