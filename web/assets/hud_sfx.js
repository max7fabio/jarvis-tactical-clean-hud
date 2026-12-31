/* JARVIS Tactical Clean HUD — Procedural Web Audio Tactical SFX Engine
 * 100% original MIT-licensed code (zero external sound files required — exe-ready!).
 */
(function (global) {
  "use strict";

  const STORAGE_KEY = "jt_ui_sfx";
  let enabled = localStorage.getItem(STORAGE_KEY) !== "0";
  let audioCtx = null;
  let lastHoverAt = 0;
  let lastHoverEl = null;

  function ensureCtx() {
    if (!audioCtx) {
      const AC = global.AudioContext || global.webkitAudioContext;
      if (!AC) return null;
      try {
        audioCtx = new AC();
      } catch (_) {
        return null;
      }
    }
    if (audioCtx.state === "suspended") {
      audioCtx.resume().catch(() => {});
    }
    return audioCtx;
  }

  function tone(freqStart, freqEnd, durSec, peakGain, type) {
    if (!enabled) return;
    const ctx = ensureCtx();
    if (!ctx || ctx.state !== "running") return;
    const now = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = type || "triangle";
    osc.frequency.setValueAtTime(freqStart, now);
    if (freqEnd && freqEnd !== freqStart) {
      osc.frequency.exponentialRampToValueAtTime(Math.max(40, freqEnd), now + durSec);
    }
    gain.gain.setValueAtTime(0.0001, now);
    gain.gain.linearRampToValueAtTime(peakGain, now + 0.005);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + durSec);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(now);
    osc.stop(now + durSec + 0.01);
  }

  function playHover() {
    const now = performance.now();
    if (now - lastHoverAt < 52) return;
    lastHoverAt = now;
    tone(1180, 1480, 0.024, 0.026, "sine");
  }

  function playClick() {
    tone(760, 1140, 0.036, 0.042, "triangle");
    setTimeout(() => tone(1520, 1280, 0.025, 0.020, "sine"), 14);
  }

  function playDrawer(open) {
    if (open) {
      tone(520, 920, 0.065, 0.032, "sine");
    } else {
      tone(840, 460, 0.055, 0.025, "sine");
    }
  }

  function setEnabled(flag) {
    enabled = !!flag;
    try {
      localStorage.setItem(STORAGE_KEY, enabled ? "1" : "0");
    } catch (_) {}
  }

  function isEnabled() {
    return enabled;
  }

  const INTERACTIVE_SEL =
    ".rail-btn, .btn, .pill-btn, .pill-sel, .hud-select, .plugin-help-btn, .cm-tab-btn, .skin-swatch, .music-btn, .cm-save-btn, .drawer-close";

  document.addEventListener(
    "pointerdown",
    () => {
      ensureCtx();
    },
    { passive: true }
  );

  document.addEventListener(
    "mouseover",
    (e) => {
      if (!enabled) return;
      const target = e.target && e.target.closest ? e.target.closest(INTERACTIVE_SEL) : null;
      if (!target || target === lastHoverEl) return;
      lastHoverEl = target;
      playHover();
    },
    { passive: true }
  );

  document.addEventListener(
    "mouseout",
    (e) => {
      if (lastHoverEl && e.target === lastHoverEl) {
        lastHoverEl = null;
      }
    },
    { passive: true }
  );

  document.addEventListener(
    "click",
    (e) => {
      if (!enabled) return;
      const target = e.target && e.target.closest ? e.target.closest(INTERACTIVE_SEL) : null;
      if (target) playClick();
    },
    { passive: true }
  );

  global.JarvisSFX = {
    playHover,
    playClick,
    playDrawer,
    setEnabled,
    isEnabled,
  };
})(window);
