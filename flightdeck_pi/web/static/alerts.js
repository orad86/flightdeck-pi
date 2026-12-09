/*
 * alerts.js — shared advisory annunciator + aural callouts
 * ========================================================
 * A single banner + voice channel used by the awareness layers (terrain now,
 * TCAS traffic later). Sources push their current state; this module shows the
 * highest-priority one and speaks it once on onset (and re-annunciates a
 * persistent warning).
 *
 *     Alerts.set(source, level, text)
 *       source : "terrain" | "traffic"
 *       level  : "none" | "caution" (amber) | "warning" (red)
 *       text   : banner text, or null to clear that source
 *
 * Aural is offline pre-recorded clips (web/static/audio/*), falling back to a
 * Web-Audio beep if a clip is missing or blocked. Browsers gate audio behind a
 * user gesture, so the first tap/keypress unlocks it; the banner is always shown
 * regardless. Everything here is display-only and advisory (ADR-0018) — it never
 * touches recording or broadcast.
 */

const Alerts = (() => {
  const RANK = { none: 0, caution: 1, warning: 2 };
  // Terrain wins ties (a terrain warning inhibits a co-incident traffic aural,
  // matching real TAWS/TCAS priority).
  const ORDER = ["terrain", "traffic"];
  const REPEAT_MS = 6000; // re-annunciate a standing warning this often

  // Pre-recorded callouts by "source:level" (built by scripts/build-alert-audio.py).
  // Traffic is TA-only (Traffic Advisory) — this app never issues an RA/"warning"
  // for traffic, so there is deliberately no "traffic:warning" clip.
  const CLIP = {
    "terrain:caution": "audio/terrain.wav", // "Caution terrain, caution terrain"
    "terrain:warning": "audio/pullup.wav", // whoop-whoop + "Terrain, terrain, pull up"
    "traffic:caution": "audio/traffic.wav", // "Traffic, traffic" (TA, added in Phase 2)
  };

  const _state = {
    terrain: { level: "none", text: null },
    traffic: { level: "none", text: null },
  };
  let _ctx = null;
  let _unlocked = false;
  let _repeatTimer = null;

  function set(source, level, text) {
    if (!(source in _state)) return;
    const lvl = level in RANK ? level : "none";
    const prev = _state[source];
    const rose = RANK[lvl] > RANK[prev.level];
    _state[source] = { level: lvl, text: text || null };
    render();
    manageRepeat();
    if (rose && lvl !== "none") play(source, lvl);
  }

  /** Show the highest-priority active source (or hide the banner). */
  function render() {
    const el = byId("annunciator");
    if (!el) return;
    let best = null;
    for (const source of ORDER) {
      const st = _state[source];
      if (st.level === "none") continue;
      if (!best || RANK[st.level] > RANK[best.level]) best = { source, ...st };
    }
    el.classList.remove("is-caution", "is-warning");
    if (!best) {
      el.hidden = true;
      el.textContent = "";
      return;
    }
    el.hidden = false;
    el.textContent = best.text || best.source.toUpperCase();
    el.classList.add(best.level === "warning" ? "is-warning" : "is-caution");
  }

  /** Keep a standing warning talking; stop when nothing is at warning level. */
  function manageRepeat() {
    const warn = ORDER.find((source) => _state[source].level === "warning");
    if (warn && !_repeatTimer) {
      _repeatTimer = setInterval(() => {
        const source = ORDER.find((x) => _state[x].level === "warning");
        if (source) play(source, "warning");
      }, REPEAT_MS);
    } else if (!warn && _repeatTimer) {
      clearInterval(_repeatTimer);
      _repeatTimer = null;
    }
  }

  function play(source, level) {
    const src = CLIP[source + ":" + level];
    if (!src) return tone(level);
    try {
      const audio = new Audio(src);
      audio.volume = 1.0;
      const playing = audio.play();
      if (playing && playing.catch) playing.catch(() => tone(level)); // missing/blocked → beep
    } catch {
      tone(level);
    }
  }

  /** Fallback beep when a clip can't play: urgent double for warning, single for caution. */
  function tone(level) {
    if (!_ctx) return;
    const beeps = level === "warning" ? [880, 880] : [520];
    beeps.forEach((freq, i) => {
      const t0 = _ctx.currentTime + i * 0.22;
      const osc = _ctx.createOscillator();
      const gain = _ctx.createGain();
      osc.type = "square";
      osc.frequency.value = freq;
      gain.gain.setValueAtTime(0.0001, t0);
      gain.gain.exponentialRampToValueAtTime(0.25, t0 + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, t0 + 0.18);
      osc.connect(gain).connect(_ctx.destination);
      osc.start(t0);
      osc.stop(t0 + 0.2);
    });
  }

  /** Browsers block audio until a user gesture — arm it on the first one. */
  function unlock() {
    if (_unlocked) return;
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (Ctx) _ctx = new Ctx();
    } catch {
      /* no Web Audio — clips may still work post-gesture */
    }
    _unlocked = true;
    window.removeEventListener("pointerdown", unlock);
    window.removeEventListener("keydown", unlock);
  }

  window.addEventListener("pointerdown", unlock);
  window.addEventListener("keydown", unlock);

  function byId(id) {
    return document.getElementById(id);
  }

  return { set };
})();

window.Alerts = Alerts;
