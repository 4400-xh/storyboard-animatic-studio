const state = {
  project: null,
  validation: null,
  shots: [],
  boundaries: [],
  total: 0,
  index: -1,
  time: 0,
  playing: false,
  activeMusic: 0,
  masterVolume: 0.85,
  musicElements: [],
  layerElements: [],
  startedAt: 0,
  startedFrom: 0,
  animationFrame: 0,
  imageCache: new Map(),
  activeJob: null,
  muted: true,
  bundle: Boolean(window.__ANIMATIC_PROJECT_DATA__?.bundle),
  offsetSaveTimers: new Map(),
  musicDrag: null,
};

const cameraNames = {
  none: "固定",
  push_in: "缓推",
  pull_out: "缓拉",
  pan_left: "左摇",
  pan_right: "右摇",
  tilt_up: "上摇",
  tilt_down: "下摇",
  handheld: "手持",
  drift_left: "左漂移",
  drift_right: "右漂移",
};

const $ = (selector) => document.querySelector(selector);

function formatTime(seconds) {
  const safe = Math.max(0, Number(seconds) || 0);
  const minutes = Math.floor(safe / 60);
  const remainder = safe - minutes * 60;
  return `${String(minutes).padStart(2, "0")}:${remainder.toFixed(3).padStart(6, "0")}`;
}

function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

function showToast(message) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.hidden = false;
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => {
    toast.hidden = true;
  }, 3600);
}

async function request(url, options = {}) {
  const response = await fetch(url, options);
  const type = response.headers.get("content-type") || "";
  const payload = type.includes("application/json") ? await response.json() : null;
  if (!response.ok) {
    throw new Error(payload?.error || `请求失败：${response.status}`);
  }
  return payload;
}

function buildTimeline(shots) {
  const boundaries = [];
  let cursor = 0;
  for (const shot of shots) {
    boundaries.push({
      start: cursor,
      end: cursor + Number(shot.duration || 0),
    });
    cursor += Number(shot.duration || 0);
  }
  return { boundaries, total: cursor };
}

function shotAt(time) {
  if (!state.shots.length) return 0;
  const bounded = clamp(time, 0, Math.max(state.total - 0.000001, 0));
  const index = state.boundaries.findIndex((boundary) => bounded < boundary.end);
  return index === -1 ? state.shots.length - 1 : index;
}

function preloadImages() {
  for (const shot of state.shots) {
    if (!state.imageCache.has(shot.media_url)) {
      const image = new Image();
      image.src = shot.media_url;
      state.imageCache.set(shot.media_url, image);
    }
  }
}

function makeMusicElements() {
  for (const audio of state.musicElements) audio.pause();
  state.musicElements = state.project.payload.music.map((track) => {
    const audio = new Audio(track.media_url);
    audio.preload = "auto";
    audio.loop = Boolean(track.loop ?? true);
    audio.volume = 0;
    audio.addEventListener("loadedmetadata", renderMusicTimeline);
    return audio;
  });
}

function makeLayerElements() {
  for (const audio of state.layerElements) audio.pause();
  state.layerElements = state.project.payload.audio_layers.map((layer) => {
    const audio = new Audio(layer.media_url);
    audio.preload = "auto";
    audio.loop = Boolean(layer.loop ?? false);
    audio.volume = 0;
    audio.dataset.start = String(Number(layer.start || 0));
    audio.dataset.gain = String(Number(layer.gain_db || 0));
    return audio;
  });
}

function gainToVolume(gainDb) {
  return clamp(Math.pow(10, Number(gainDb || 0) / 20), 0, 1);
}

function activeMusicIndex() {
  return state.activeMusic > 0 ? state.activeMusic - 1 : -1;
}

function syncAudio(force = false) {
  const musicIndex = activeMusicIndex();
  state.musicElements.forEach((audio, index) => {
    const track = state.project.payload.music[index];
    const knownDuration = Number.isFinite(audio.duration) ? audio.duration : Infinity;
    const inPoint = Math.max(0, Number(track.in_point_seconds || 0));
    const sourceTime = inPoint + state.time;
    const withinTrack = Boolean(track.loop ?? true) || sourceTime < knownDuration;
    const selected = index === musicIndex && !state.muted && withinTrack;
    const targetVolume = selected ? gainToVolume(track.gain_db) * state.masterVolume : 0;
    audio.volume = targetVolume;
    if (!selected) {
      if (!audio.paused) audio.pause();
      return;
    }
    if (!state.playing) {
      if (!audio.paused) audio.pause();
      return;
    }
    const targetTime =
      Boolean(track.loop ?? true) && Number.isFinite(audio.duration)
        ? sourceTime % audio.duration
        : Math.min(sourceTime, Math.max(audio.duration - 0.02, 0));
    if (
      force ||
      audio.paused ||
      Math.abs(audio.currentTime - targetTime) > 0.16
    ) {
      try {
        audio.currentTime = targetTime;
      } catch {
        audio.currentTime = 0;
      }
    }
    if (state.playing && audio.paused) audio.play().catch(() => {});
  });

  state.layerElements.forEach((audio, index) => {
    const layer = state.project.payload.audio_layers[index];
    if (!layer) return;
    const start = Number(layer.start || 0);
    const localTime = state.time - start;
    const knownDuration = Number.isFinite(audio.duration) ? audio.duration : Infinity;
    const withinLayer = Boolean(layer.loop) || localTime < knownDuration;
    const selected = localTime >= 0 && withinLayer && !state.muted;
    audio.volume = selected ? gainToVolume(layer.gain_db) * state.masterVolume : 0;
    if (!selected) {
      if (!audio.paused) audio.pause();
      return;
    }
    if (!state.playing) {
      if (!audio.paused) audio.pause();
      return;
    }
    if (
      force ||
      audio.paused ||
      Math.abs(audio.currentTime - localTime) > 0.16
    ) {
      try {
        const targetTime =
          Boolean(layer.loop) && Number.isFinite(audio.duration)
            ? localTime % audio.duration
            : Math.min(localTime, Math.max((audio.duration || localTime + 1) - 0.02, 0));
        audio.currentTime = targetTime;
      } catch {
        audio.currentTime = 0;
      }
    }
    if (state.playing && audio.paused) audio.play().catch(() => {});
  });
}

function cameraTransform(shot, progress) {
  const amount = Number(shot.camera_amount || 0.035);
  const eased = clamp(progress, 0, 1);
  const base = 1.0 + amount + 0.06;
  const normalized = String(shot.camera || "none");
  if (normalized === "push_in") {
    return `scale(${1 + amount * eased})`;
  }
  if (normalized === "pull_out") {
    return `scale(${1 + amount * (1 - eased)})`;
  }
  if (normalized === "pan_left") {
    return `scale(${1 + amount}) translateX(${(eased - 0.5) * 1.4 * amount * 100}%)`;
  }
  if (normalized === "pan_right") {
    return `scale(${1 + amount}) translateX(${(0.5 - eased) * 1.4 * amount * 100}%)`;
  }
  if (normalized === "tilt_up") {
    return `scale(${1 + amount}) translateY(${(eased - 0.5) * 1.2 * amount * 100}%)`;
  }
  if (normalized === "tilt_down") {
    return `scale(${1 + amount}) translateY(${(0.5 - eased) * 1.2 * amount * 100}%)`;
  }
  if (normalized === "handheld") {
    const wobbleX = Math.sin(eased * 32) * 0.13;
    const wobbleY = Math.cos(eased * 24) * 0.09;
    return `scale(${Math.max(1 + amount, 1.018)}) translate(${wobbleX}%, ${wobbleY}%)`;
  }
  if (normalized === "drift_left") {
    return `scale(${1 + amount}) translateX(${(0.5 - eased) * amount * 100}%)`;
  }
  if (normalized === "drift_right") {
    return `scale(${1 + amount}) translateX(${(eased - 0.5) * amount * 100}%)`;
  }
  return "scale(1)";
}

function renderFrame() {
  const index = shotAt(state.time);
  if (index !== state.index) {
    state.index = index;
    const shot = state.shots[index];
    const image = $("#current-frame");
    image.src = shot.media_url;
    image.alt = `分镜 ${index + 1}`;
    renderActiveShot();
  }
  const shot = state.shots[state.index];
  if (!shot) return;
  const boundary = state.boundaries[state.index];
  const progress = clamp((state.time - boundary.start) / Math.max(boundary.end - boundary.start, 0.001), 0, 1);
  $("#current-frame").style.transform = cameraTransform(shot, progress);
  $("#frame-camera").textContent = cameraNames[shot.camera] || shot.camera || "固定";
  $("#timecode").textContent = `${formatTime(state.time)} / ${formatTime(state.total)}`;
  $("#scrubber").value = state.total ? String(state.time / state.total) : "0";
  updateMusicTimelinePlayhead();
  if (!$("#shot-debug").hidden) {
    $("#shot-debug").textContent = JSON.stringify(
      {
        index: state.index + 1,
        id: shot.id,
        start: Number(boundary.start.toFixed(3)),
        end: Number(boundary.end.toFixed(3)),
        duration: shot.duration,
        camera: shot.camera,
        camera_amount: shot.camera_amount,
        source: shot.source || "",
        notes: shot.notes || "",
      },
      null,
      2,
    );
  }
}

function tick(now) {
  if (!state.playing) return;
  const elapsed = (now - state.startedAt) / 1000;
  state.time = state.startedFrom + elapsed;
  if (state.time >= state.total) {
    state.time = state.total;
    pause();
    renderFrame();
    return;
  }
  renderFrame();
  if (Math.floor(elapsed * 4) !== Math.floor((elapsed - 0.016) * 4)) {
    syncAudio(false);
  }
  state.animationFrame = requestAnimationFrame(tick);
}

function play() {
  if (!state.total) return;
  if (state.time >= state.total - 0.001) state.time = 0;
  state.playing = true;
  state.startedAt = performance.now();
  state.startedFrom = state.time;
  $("#play-icon").textContent = "❚❚";
  $("#play-button").setAttribute("aria-label", "暂停");
  syncAudio(true);
  state.animationFrame = requestAnimationFrame(tick);
}

function pause() {
  state.playing = false;
  cancelAnimationFrame(state.animationFrame);
  for (const audio of state.musicElements) audio.pause();
  for (const audio of state.layerElements) audio.pause();
  $("#play-icon").textContent = "▶";
  $("#play-button").setAttribute("aria-label", "播放");
  syncAudio(false);
}

function togglePlay() {
  state.playing ? pause() : play();
}

function seek(time, resume = state.playing) {
  pause();
  state.time = clamp(Number(time) || 0, 0, state.total);
  renderFrame();
  syncAudio(true);
  if (resume) play();
}

function selectMusic(index) {
  if (index === state.activeMusic && !state.muted) return;
  const wasPlaying = state.playing;
  if (wasPlaying) pause();
  state.activeMusic = index;
  state.muted = index === 0;
  renderMusicList();
  renderMusicTimeline();
  syncAudio(true);
  if (wasPlaying) play();
}

function cycleMusic() {
  const count = state.project.payload.music.length;
  if (!count) {
    showToast("还没有添加备选音乐。");
    return;
  }
  selectMusic((state.activeMusic + 1) % (count + 1));
}

function jumpShot(direction) {
  const index = shotAt(state.time);
  let target = index + direction;
  if (direction < 0 && state.time - state.boundaries[index].start > 0.35) target = index;
  target = clamp(target, 0, state.shots.length - 1);
  seek(state.boundaries[target].start, state.playing);
}

function renderActiveShot() {
  document.querySelectorAll(".shot-item").forEach((item, index) => {
    item.classList.toggle("active", index === state.index);
  });
  const shot = state.shots[state.index];
  if (!shot) return;
  $("#shot-kicker").textContent = `SHOT ${String(state.index + 1).padStart(2, "0")} / ${String(state.shots.length).padStart(2, "0")}`;
  $("#shot-title").textContent = shot.label || shot.id || `分镜 ${state.index + 1}`;
  $("#frame-duration").textContent = `${Number(shot.duration).toFixed(1)}s`;
  $("#frame-camera").textContent = cameraNames[shot.camera] || shot.camera || "固定";
}

function renderShotList() {
  const list = $("#shot-list");
  list.innerHTML = "";
  state.shots.forEach((shot, index) => {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "shot-item";
    button.dataset.index = String(index);
    button.innerHTML = `
      <span class="shot-index">${String(index + 1).padStart(2, "0")}</span>
      <img class="shot-thumb" src="${shot.media_url}" alt="" />
      <span class="shot-copy">
        <strong>${escapeHtml(shot.label || shot.id || `分镜 ${index + 1}`)}</strong>
        <small>${Number(shot.duration).toFixed(2)}s · <span class="camera-tag">${escapeHtml(cameraNames[shot.camera] || shot.camera || "固定")}</span></small>
      </span>
    `;
    button.addEventListener("click", () => seek(state.boundaries[index].start, false));
    item.append(button);
    list.append(item);
  });
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function renderMusicList() {
  const list = $("#music-list");
  list.innerHTML = "";
  state.project.payload.music.forEach((track, index) => {
    const card = document.createElement("div");
    card.className = `music-card${state.activeMusic === index + 1 ? " active" : ""}`;
    card.innerHTML = `
      <button class="music-select" type="button">
        <span class="music-number">${index + 1}</span>
        <span class="music-copy">
          <strong>${escapeHtml(track.label || track.id)}</strong>
          <small>${Number(track.gain_db || 0).toFixed(1)} dB · 入点 <span class="music-offset-summary">${formatMusicOffset(musicInPoint(track))}</span></small>
        </span>
      </button>
    `;
    card.querySelector(".music-select").addEventListener("click", () => selectMusic(index + 1));
    list.append(card);
  });
  if (!state.project.payload.music.length) {
    const empty = document.createElement("p");
    empty.className = "panel-note";
    empty.textContent = "把 3 首候选音乐添加到 assets/music，或点右上角＋上传。";
    list.append(empty);
  }
  $("#silent-button").classList.toggle("active", state.activeMusic === 0);
  renderMusicTimeline();
}

function musicInPoint(track) {
  return Math.max(0, Number(track.in_point_seconds || 0));
}

function musicMaximumInPoint(index) {
  const audio = state.musicElements[index];
  if (!audio || !Number.isFinite(audio.duration)) return 0;
  return Math.max(0, Math.floor((audio.duration - state.total) * 10) / 10);
}

function formatMusicOffset(seconds) {
  const safe = Math.max(0, Number(seconds) || 0);
  const minutes = Math.floor(safe / 60);
  const remainder = safe - minutes * 60;
  return `${String(minutes).padStart(2, "0")}:${remainder.toFixed(1).padStart(4, "0")}`;
}

function renderMusicTimeline() {
  const section = document.querySelector("#music-timeline");
  const index = state.activeMusic - 1;
  const track = state.project?.payload?.music?.[index];
  const audio = state.musicElements[index];
  if (!section || !track || index < 0) {
    if (section) section.hidden = true;
    return;
  }
  section.hidden = false;
  const sourceDuration = Number.isFinite(audio?.duration) ? audio.duration : 0;
  const maximum = musicMaximumInPoint(index);
  const current = Math.min(musicInPoint(track), maximum);
  if (sourceDuration > 0) track.in_point_seconds = current;
  const lane = document.querySelector("#music-source-track");
  const selection = document.querySelector("#music-source-selection");
  const label = document.querySelector("#music-selection-label");
  const readout = document.querySelector("#music-timeline-readout");
  const durationLabel = document.querySelector("#music-source-duration");
  const title = document.querySelector("#music-timeline-title");
  if (title) title.textContent = track.label || track.id || "当前音乐";
  if (readout) {
    readout.textContent =
      sourceDuration > 0
        ? `入点 ${formatMusicOffset(current)} → ${formatMusicOffset(current + state.total)} · 可拖动至 ${formatMusicOffset(maximum)}`
        : "载入整首音乐时间线…";
  }
  if (durationLabel) {
    durationLabel.textContent =
      sourceDuration > 0 ? `整首 ${formatMusicOffset(sourceDuration)}` : "整首音乐";
  }
  if (selection && lane) {
    const left = sourceDuration > 0 ? (current / sourceDuration) * 100 : 0;
    const width = sourceDuration > 0 ? (state.total / sourceDuration) * 100 : 0;
    selection.style.left = `${left}%`;
    selection.style.width = `${width}%`;
    selection.classList.toggle("disabled", sourceDuration <= 0 || maximum <= 0);
  }
  if (label) label.textContent = `${state.total.toFixed(1)}s 选段`;
  if (lane) {
    lane.setAttribute("aria-valuemin", "0");
    lane.setAttribute("aria-valuemax", String(maximum));
    lane.setAttribute("aria-valuenow", String(current));
    lane.setAttribute("aria-valuetext", `音乐入点 ${formatMusicOffset(current)}`);
    lane.classList.toggle("disabled", sourceDuration <= 0);
  }
  const summary = document.querySelectorAll("#music-list .music-offset-summary")[index];
  if (summary) summary.textContent = formatMusicOffset(current);
  drawMusicWaveform();
  updateMusicTimelinePlayhead();
}

function drawMusicWaveform() {
  const canvas = document.querySelector("#music-source-waveform");
  const lane = document.querySelector("#music-source-track");
  const index = state.activeMusic - 1;
  const track = state.project?.payload?.music?.[index];
  const audio = state.musicElements[index];
  if (!canvas || !lane || !track || !audio || !Number.isFinite(audio.duration)) return;
  const width = lane.clientWidth;
  const height = lane.clientHeight;
  if (width <= 0 || height <= 0) return;
  const ratio = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const context = canvas.getContext("2d");
  if (!context) return;
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  context.clearRect(0, 0, width, height);

  const peaks = Array.isArray(track.waveform_peaks) ? track.waveform_peaks : [];
  if (!peaks.length || audio.duration <= 0) return;
  const center = height / 2;
  const maxHalfHeight = height * 0.38;
  const startRatio = musicInPoint(track) / audio.duration;
  const endRatio = Math.min(1, (musicInPoint(track) + state.total) / audio.duration);
  const barStep = width / peaks.length;
  const barWidth = Math.max(0.7, barStep * 0.62);

  context.strokeStyle = "rgba(205, 199, 187, 0.2)";
  context.lineWidth = 1;
  context.beginPath();
  context.moveTo(0, center + 0.5);
  context.lineTo(width, center + 0.5);
  context.stroke();

  peaks.forEach((peak, peakIndex) => {
    const position = peakIndex / Math.max(peaks.length - 1, 1);
    const selected = position >= startRatio && position <= endRatio;
    const halfHeight = Math.max(0.8, Math.min(peak, 1) * maxHalfHeight);
    context.fillStyle = selected
      ? "rgba(255, 238, 229, 0.88)"
      : "rgba(204, 198, 186, 0.52)";
    context.fillRect(
      peakIndex * barStep,
      center - halfHeight,
      barWidth,
      halfHeight * 2,
    );
  });
}

function updateMusicTimelinePlayhead() {
  const index = state.activeMusic - 1;
  const track = state.project?.payload?.music?.[index];
  const audio = state.musicElements[index];
  const playhead = document.querySelector("#music-source-playhead");
  if (!track || !audio || !playhead || !Number.isFinite(audio.duration) || audio.duration <= 0) {
    if (playhead) playhead.style.opacity = "0";
    return;
  }
  const sourceTime = Math.min(musicInPoint(track) + state.time, audio.duration);
  playhead.style.opacity = "1";
  playhead.style.left = `${(sourceTime / audio.duration) * 100}%`;
}

function applyMusicInPoint(index, value, persist) {
  const track = state.project.payload.music[index];
  if (!track) return;
  const maximum = musicMaximumInPoint(index);
  track.in_point_seconds = clamp(Number(value) || 0, 0, maximum);
  renderMusicTimeline();
  if (state.activeMusic === index + 1) {
    const audio = state.musicElements[index];
    const sourceTime = track.in_point_seconds + state.time;
    if (audio && Number.isFinite(audio.duration)) {
      audio.currentTime = sourceTime % audio.duration;
    }
  }
  if (persist && !state.bundle) {
    clearTimeout(state.offsetSaveTimers.get(track.id));
    state.offsetSaveTimers.set(
      track.id,
      setTimeout(async () => {
        try {
          await request("/api/music-offset", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              id: track.id,
              in_point_seconds: track.in_point_seconds,
            }),
          });
        } catch (error) {
          showToast(`音乐入点未保存：${error.message}`);
        }
      }, 350),
    );
  }
}

function bindMusicTimelineControls() {
  const lane = document.querySelector("#music-source-track");
  if (!lane) return;
  lane.addEventListener("pointerdown", (event) => {
    const index = state.activeMusic - 1;
    const track = state.project?.payload?.music?.[index];
    const audio = state.musicElements[index];
    if (!track || !audio || !Number.isFinite(audio.duration) || audio.duration <= 0) return;
    const rect = lane.getBoundingClientRect();
    const selection = document.querySelector("#music-source-selection");
    if (selection && !selection.contains(event.target)) {
      const ratio = clamp((event.clientX - rect.left) / Math.max(rect.width, 1), 0, 1);
      applyMusicInPoint(index, ratio * audio.duration - state.total / 2, false);
    }
    state.musicDrag = {
      index,
      startX: event.clientX,
      startInPoint: musicInPoint(track),
      width: Math.max(rect.width, 1),
      duration: audio.duration,
      pointerId: event.pointerId,
    };
    lane.setPointerCapture(event.pointerId);
    document.body.classList.add("dragging-music");
    event.preventDefault();
  });
  lane.addEventListener("pointermove", (event) => {
    if (!state.musicDrag || event.pointerId !== state.musicDrag.pointerId) return;
    const drag = state.musicDrag;
    const delta = ((event.clientX - drag.startX) / drag.width) * drag.duration;
    applyMusicInPoint(drag.index, drag.startInPoint + delta, false);
    event.preventDefault();
  });
  const finishDrag = (event) => {
    if (!state.musicDrag || event.pointerId !== state.musicDrag.pointerId) return;
    const drag = state.musicDrag;
    const track = state.project.payload.music[drag.index];
    applyMusicInPoint(drag.index, musicInPoint(track), true);
    state.musicDrag = null;
    document.body.classList.remove("dragging-music");
    if (lane.hasPointerCapture(event.pointerId)) lane.releasePointerCapture(event.pointerId);
  };
  lane.addEventListener("pointerup", finishDrag);
  lane.addEventListener("pointercancel", finishDrag);
  lane.addEventListener("keydown", (event) => {
    const index = state.activeMusic - 1;
    const track = state.project?.payload?.music?.[index];
    if (!track || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    const maximum = musicMaximumInPoint(index);
    const current = musicInPoint(track);
    const step = event.shiftKey ? 1.0 : 0.1;
    let next = current;
    if (event.key === "ArrowLeft") next = current - step;
    if (event.key === "ArrowRight") next = current + step;
    if (event.key === "Home") next = 0;
    if (event.key === "End") next = maximum;
    applyMusicInPoint(index, next, true);
    event.preventDefault();
    event.stopPropagation();
  });
}

function renderAudioLayers() {
  const list = $("#audio-layer-list");
  list.innerHTML = "";
  const layers = state.project.payload.audio_layers || [];
  if (!layers.length) {
    list.innerHTML = '<p class="panel-note">没有固定人声或音效轨。</p>';
    return;
  }
  layers.forEach((layer) => {
    const row = document.createElement("div");
    row.className = "layer-row";
    row.innerHTML = `
      <span>${escapeHtml(layer.label || layer.id || "Audio")}</span>
      <span>${Number(layer.start || 0).toFixed(2)}s · ${Number(layer.gain_db || 0).toFixed(1)} dB</span>
    `;
    list.append(row);
  });
}

function renderRhythmWarning() {
  const report = state.validation?.rhythm;
  const box = $("#rhythm-warning");
  const warnings = (report?.warnings || []).filter((warning) => warning.code !== "no_music");
  if (!warnings.length) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  box.textContent = warnings.map((warning) => warning.message).join(" ");
}

function renderScrubMarkers() {
  const markers = $("#scrub-markers");
  markers.innerHTML = "";
  state.boundaries.forEach((boundary, index) => {
    const mark = document.createElement("span");
    mark.className = `scrub-mark${index % 5 === 0 ? " major" : ""}`;
    mark.style.left = `${state.total ? (boundary.start / state.total) * 100 : 0}%`;
    markers.append(mark);
  });
}

function renderHeader() {
  const payload = state.project.payload;
  const aspect = payload.width / payload.height;
  const stage = $("#stage");
  stage.style.aspectRatio = String(aspect);
  $("#project-title").textContent = payload.title || "Storyboard Animatic Studio";
  $("#format-label").textContent = `${payload.width}×${payload.height}`;
  $("#duration-label").textContent = `${state.total.toFixed(2)}s`;
  $("#shot-count-label").textContent = `${state.shots.length} SHOTS`;
}

function bindControls() {
  if (state.bundle) {
    $("#share-mode-label").hidden = false;
    $("#upload-button").hidden = true;
    $("#refresh-button").hidden = true;
    $(".export-block").hidden = true;
  }
  bindMusicTimelineControls();
  window.addEventListener("resize", drawMusicWaveform);
  $("#play-button").addEventListener("click", togglePlay);
  $("#jump-back").addEventListener("click", () => jumpShot(-1));
  $("#jump-forward").addEventListener("click", () => jumpShot(1));
  $("#scrubber").addEventListener("input", (event) => {
    seek(Number(event.target.value) * state.total, false);
  });
  $("#master-volume").addEventListener("input", (event) => {
    state.masterVolume = Number(event.target.value) / 100;
    syncAudio(false);
  });
  $("#silent-button").addEventListener("click", () => selectMusic(0));
  $("#refresh-button").addEventListener("click", () => loadProject());
  $("#toggle-debug").addEventListener("click", () => {
    const debug = $("#shot-debug");
    debug.hidden = !debug.hidden;
    renderFrame();
  });
  $("#upload-button").addEventListener("click", () => $("#music-file-input").click());
  $("#music-file-input").addEventListener("change", uploadMusicFiles);
  $("#export-current").addEventListener("click", () => startRender(false));
  $("#export-all").addEventListener("click", () => startRender(true));
  document.addEventListener("keydown", (event) => {
    if (event.target instanceof HTMLInputElement) return;
    if (event.code === "Space") {
      event.preventDefault();
      togglePlay();
    } else if (event.key.toLowerCase() === "m") {
      cycleMusic();
    } else if (/^[0-9]$/.test(event.key)) {
      const index = Number(event.key);
      if (index <= state.project.payload.music.length) selectMusic(index);
    } else if (event.key === "ArrowLeft") {
      jumpShot(-1);
    } else if (event.key === "ArrowRight") {
      jumpShot(1);
    }
  });
}

async function uploadMusicFiles(event) {
  const files = [...event.target.files];
  if (!files.length) return;
  for (const file of files) {
    showToast(`正在添加 ${file.name}…`);
    try {
      await request(`/api/music?name=${encodeURIComponent(file.name)}`, {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: file,
      });
    } catch (error) {
      showToast(error.message);
      return;
    }
  }
  event.target.value = "";
  await loadProject();
  showToast(`已添加 ${files.length} 首候选音乐。`);
}

async function startRender(allTracks) {
  if (!state.project?.validation?.ok) {
    showToast("项目校验未通过，请查看镜头列表中的警告。");
    return;
  }
  let music = "all";
  if (!allTracks) {
    if (state.activeMusic === 0) {
      music = "all";
      showToast("当前为静音预览；将导出全部有音乐版本和静音版。");
    } else {
      music = state.project.payload.music[state.activeMusic - 1].id;
    }
  }
  $("#job-status").hidden = false;
  $("#job-title").textContent = "正在导出";
  $("#job-message").textContent = "准备渲染…";
  $("#job-progress").style.width = "1%";
  $("#job-outputs").innerHTML = "";
  try {
    const result = await request("/api/render", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        music,
        draft: $("#draft-render").checked,
        allow_uniform: false,
      }),
    });
    state.activeJob = result.job_id;
    pollJob(result.job_id);
  } catch (error) {
    $("#job-title").textContent = "导出失败";
    $("#job-message").textContent = error.message;
    showToast(error.message);
  }
}

async function pollJob(jobId) {
  try {
    const job = await request(`/api/jobs/${jobId}`);
    $("#job-progress").style.width = `${Math.max(1, job.progress * 100)}%`;
    $("#job-message").textContent = job.message;
    if (job.status === "complete") {
      $("#job-title").textContent = "导出完成";
      $("#job-outputs").innerHTML = "";
      for (const output of job.result.outputs) {
        const link = document.createElement("a");
        link.href = `/media?path=${encodeURIComponent(relativeRenderPath(output.path))}`;
        link.target = "_blank";
        link.textContent = `${output.music_label || "Silent"} · ${output.probe?.format?.duration ? `${Number(output.probe.format.duration).toFixed(2)}s` : "MP4"}`;
        $("#job-outputs").append(link);
      }
      showToast("视频导出完成。");
      return;
    }
    if (job.status === "failed") {
      $("#job-title").textContent = "导出失败";
      $("#job-message").textContent = job.error || "未知错误";
      showToast(job.error || "导出失败。");
      return;
    }
    setTimeout(() => pollJob(jobId), 700);
  } catch (error) {
    $("#job-title").textContent = "状态读取失败";
    $("#job-message").textContent = error.message;
  }
}

function relativeRenderPath(absolutePath) {
  const projectPath = state.project.project_dir.replace(/\/+$/, "");
  return String(absolutePath).startsWith(`${projectPath}/`)
    ? String(absolutePath).slice(projectPath.length + 1)
    : absolutePath;
}

async function loadProject() {
  pause();
  try {
    const response =
      window.__ANIMATIC_PROJECT_DATA__ || (await request("/api/project"));
    state.project = response;
    state.validation = response.validation;
    state.shots = response.payload.shots || [];
    const timeline = buildTimeline(state.shots);
    state.boundaries = timeline.boundaries;
    state.total = timeline.total;
    state.index = -1;
    state.time = 0;
    state.activeMusic = Math.min(state.activeMusic, state.shots.length ? state.activeMusic : 0);
    if (state.activeMusic > state.project.payload.music.length) state.activeMusic = 0;
    state.muted = state.activeMusic === 0;
    preloadImages();
    makeMusicElements();
    makeLayerElements();
    renderHeader();
    renderShotList();
    renderMusicList();
    renderAudioLayers();
    renderRhythmWarning();
    renderScrubMarkers();
    renderFrame();
    if (!response.validation.ok) {
      showToast("项目存在配置错误，请检查 manifest。");
    }
  } catch (error) {
    $("#project-title").textContent = "项目载入失败";
    showToast(error.message);
  }
}

bindControls();
loadProject();
