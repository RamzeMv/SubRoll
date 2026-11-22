/** Telegram adds its launch parameters to the fragment after the application ID. */
export function parseMediaId(hash) {
  if (typeof hash !== "string") return null;
  const values = new URLSearchParams(hash.startsWith("#") ? hash.slice(1) : hash);
  if (values.getAll("media_id").length !== 1) return null;
  const mediaId = values.get("media_id");
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(mediaId) ? mediaId : null;
}

/** Return the current phrase; segment intervals are [start, end). */
export function cueAt(segments, time) {
  if (!Number.isFinite(time) || time < 0) return "";
  // Sorted segments may overlap slightly: prefer the latest phrase that started.
  let low = 0, high = segments.length;
  while (low < high) {
    const mid = (low + high) >>> 1;
    if (segments[mid].start <= time) low = mid + 1;
    else high = mid;
  }
  const cue = segments[low - 1];
  return cue && time < cue.end ? cue.text : "";
}

/** Keep captions tied to the media clock, never to a wall-clock timer. */
export function createSubtitleController({video, caption, segments, documentRef, telegram, requestFrame, cancelFrame}) {
  let frame = null, playing = false, active = telegram?.isActive !== false;
  const listeners = [];
  const clear = () => { caption.textContent = ""; };
  const canShow = () => playing && active && !documentRef.hidden && !video.paused && !video.ended && !video.seeking;
  function render() { caption.textContent = canShow() ? cueAt(segments, video.currentTime) : ""; }
  function tick() { frame = null; render(); if (canShow()) frame = requestFrame(tick); }
  function stop() {
    playing = false;
    if (frame !== null) cancelFrame(frame);
    frame = null;
    clear();
  }
  function start() {
    stop();
    playing = true;
    tick();
  }
  function listen(target, name, callback) {
    target.addEventListener(name, callback);
    listeners.push(() => target.removeEventListener(name, callback));
  }
  listen(video, "playing", start);
  for (const event of ["pause", "ended", "waiting", "seeking", "error", "emptied"]) listen(video, event, stop);
  listen(video, "seeked", () => { if (!video.paused && !video.ended && video.readyState >= 3) start(); });
  listen(video, "timeupdate", render);
  listen(video, "ratechange", render);
  listen(documentRef, "visibilitychange", () => {
    if (documentRef.hidden) { stop(); video.pause(); }
  });
  const deactivate = () => { active = false; stop(); video.pause(); };
  const activate = () => { active = true; };
  if (telegram?.onEvent) {
    telegram.onEvent("deactivated", deactivate);
    telegram.onEvent("activated", activate);
  }
  clear();
  return {dispose() {
    stop();
    listeners.forEach(remove => remove());
    telegram?.offEvent?.("deactivated", deactivate);
    telegram?.offEvent?.("activated", activate);
  }};
}

function formatTime(seconds) {
  const value = Number.isFinite(seconds) ? Math.max(0, Math.floor(seconds)) : 0;
  return `${Math.floor(value / 60)}:${String(value % 60).padStart(2, "0")}`;
}

async function boot() {
  const $ = id => document.getElementById(id);
  const video = $("video"), caption = $("caption"), status = $("status");
  const play = $("play"), center = $("center-play"), seek = $("seek"), speed = $("speed");
  const tg = window.Telegram?.WebApp;
  function fail(message) { status.textContent = message; status.classList.add("error"); }
  if (!tg?.initData) { fail("Откройте этот плеер кнопкой в чате с ботом Telegram."); return; }
  tg.ready();
  tg.expand();
  const mediaId = parseMediaId(location.hash);
  if (!mediaId) {
    fail("Не найдена запись. Откройте её снова через кнопку бота."); return;
  }
  try {
    const response = await fetch("/api/session", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({init_data: tg.initData, media_id: mediaId}),
      cache: "no-store", credentials: "same-origin"
    });
    if (!response.ok) {
      fail(response.status === 404 || response.status === 410
        ? "Срок хранения записи истёк. Пришлите кружочек боту ещё раз."
        : "Не удалось открыть запись. Вернитесь к боту и нажмите кнопку ещё раз.");
      return;
    }
    const data = await response.json();
    if (typeof data.media_url !== "string" || !data.media_url) throw new Error("Missing media URL");
    const source = new URL(data.media_url, location.origin);
    if (source.origin !== location.origin || !["http:", "https:"].includes(source.protocol) || !Array.isArray(data.segments)) throw new Error("Invalid session");
    const segments = data.segments.filter(cue => Number.isFinite(cue.start) && Number.isFinite(cue.end)
      && cue.start >= 0 && cue.end > cue.start && typeof cue.text === "string")
      .sort((a, b) => a.start - b.start);
    createSubtitleController({video, caption, segments, documentRef: document, telegram: tg,
      requestFrame: callback => requestAnimationFrame(callback), cancelFrame: id => cancelAnimationFrame(id)});
    // Keep listeners alive if the WebView restores this page from its back/forward cache.
    window.addEventListener("pagehide", () => video.pause());
    video.src = source.href;
    const controls = [play, center, seek, speed];
    function updateControls() {
      const playing = !video.paused && !video.ended;
      play.textContent = playing ? "Ⅱ" : "▶";
      play.setAttribute("aria-label", playing ? "Пауза" : "Воспроизвести");
      center.hidden = playing;
      const progress = video.duration > 0 ? 100 * video.currentTime / video.duration : 0;
      seek.value = String(progress);
      seek.setAttribute("aria-valuetext", `${formatTime(video.currentTime)} из ${formatTime(video.duration)}`);
      $("circle").style.setProperty("--progress", `${progress}%`);
      $("time").textContent = `${formatTime(video.currentTime)} / ${formatTime(video.duration)}`;
    }
    async function toggle() {
      if (!video.paused) { video.pause(); return; }
      try { await video.play(); } catch { fail("Не удалось начать просмотр. Нажмите воспроизведение ещё раз."); }
    }
    play.addEventListener("click", toggle);
    center.addEventListener("click", toggle);
    video.addEventListener("click", toggle);
    seek.addEventListener("input", () => {
      if (Number.isFinite(video.duration)) video.currentTime = video.duration * Number(seek.value) / 100;
      updateControls();
    });
    const rates = [1, 1.25, 1.5, 2];
    speed.addEventListener("click", () => {
      video.playbackRate = rates[(rates.indexOf(video.playbackRate) + 1) % rates.length];
      speed.textContent = `${video.playbackRate}×`;
      speed.setAttribute("aria-label", `Скорость воспроизведения ${video.playbackRate}`);
    });
    for (const event of ["timeupdate", "durationchange", "play", "pause", "ended", "seeked"]) video.addEventListener(event, updateControls);
    video.addEventListener("loadedmetadata", () => {
      controls.forEach(control => { control.disabled = false; });
      status.classList.remove("error");
      status.textContent = segments.length ? "Нажмите ▶, чтобы смотреть с субтитрами" : "В этой записи не удалось распознать речь";
      updateControls();
    });
    video.addEventListener("playing", () => { status.classList.remove("error"); status.textContent = ""; });
    video.addEventListener("waiting", () => { status.textContent = "Загружаем видео…"; });
    video.addEventListener("ended", () => { status.textContent = "Посмотреть ещё раз? Нажмите ▶"; });
    video.addEventListener("error", () => {
      caption.textContent = "";
      controls.forEach(control => { control.disabled = true; });
      fail("Не удалось загрузить видео. Откройте запись снова через кнопку бота.");
    });
  } catch { fail("Нет соединения с плеером. Откройте запись снова через кнопку бота."); }
}

if (typeof document !== "undefined") boot();
