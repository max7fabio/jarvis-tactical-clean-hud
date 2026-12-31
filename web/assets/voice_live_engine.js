/* ============================================================================
   JARVIS TACTICAL CLEAN HUD v3.4.0 // UNIFIED AUDIO & GEMINI LIVE ENGINE
   100% original MIT-licensed Web Audio + WebSocket controller:
   - Single AudioContext + AnalyserNode graph for real 60fps mic/output levels
   - Bidirectional Gemini Live WebSocket client (/api/live) with 16kHz PCM mic
     capture, gapless 24kHz PCM playback, live transcripts & instant barge-in
   - Sentence-by-sentence pipelined REST TTS (/api/tts) for local mode & fallback
   - Epoch + AbortController cancellation: strictly ZERO overlapping voices
   ============================================================================ */
(function (global) {
  "use strict";

  let audioCtx = null;
  let daniBodyFilter = null;
  let daniWarmFilter = null;
  let masterGain = null;
  let currentPlaybackRate = 1.0;
  let outputAnalyser = null;
  let micAnalyser = null;
  let outTimeData = null;
  let micTimeData = null;

  let speechEpoch = 0;
  const activeControllers = new Set();
  const activeSources = new Set();
  let activeLegacyAudio = null;
  let activeLegacyUrl = null;
  let nextPlayTime = 0;

  let inputSmooth = 0;
  let outputSmooth = 0;
  let currentMode = "idle"; // idle | listening | thinking | speaking
  let thinkingFlag = false;
  let liveTurnSpeaking = false;
  let liveTurnComplete = true;
  let lastSpokenText = "";
  let lastSpokenEndedAt = 0;
  let voiceReplyEnabled = true;
  const PAGE_MUTED = typeof global.location !== "undefined" && /[?&]mute=1\b/i.test(String(global.location.search || ""));

  // Gemini Live WS state
  let liveWs = null;
  let liveConnected = false;
  let liveConnectingPromise = null;
  let liveVoice = "";
  let liveVoiceKey = "";
  let liveStyle = "";
  let livePingTimer = 0;
  let liveWatchdogTimer = 0;
  let lastLiveActivityAt = 0;
  let liveThinkingSince = 0;
  let liveGoAwayPending = false;
  let liveGoAwayTimer = 0;
  let liveCallbacks = {};

  // Microphone capture state
  let micStream = null;
  let micSourceNode = null;
  let micWorkletNode = null;
  let micScriptNode = null;
  let liveMicActive = false;
  let localMicActive = false;
  let workletBlobUrl = null;
  let workletLoaded = false;

  // Active state callback
  let stateListener = null;

  // Persisted audio device & output volume settings
  let outputVolume = (() => {
    try {
      const raw = localStorage.getItem("jt_out_vol");
      if (raw === null || raw === "") return 0.90;
      const v = Number(raw);
      return Number.isFinite(v) && v > 0 && v <= 1 ? v : 0.90;
    } catch (_) {
      return 0.90;
    }
  })();
  let selectedInputId = (() => {
    try { return localStorage.getItem("jt_audio_in") || ""; } catch (_) { return ""; }
  })();
  let selectedOutputId = (() => {
    try { return localStorage.getItem("jt_audio_out") || ""; } catch (_) { return ""; }
  })();

  function applySinkIfSupported(target) {
    if (!target || typeof target.setSinkId !== "function" || !selectedOutputId) return Promise.resolve();
    return target.setSinkId(selectedOutputId).catch(() => {});
  }

  function applyVoiceToneProfile(vkey) {
    const isDani = String(vkey || "").toLowerCase() === "gemini_dani";
    currentPlaybackRate = isDani ? 1.035 : 1.0;
    if (daniBodyFilter && daniWarmFilter && audioCtx) {
      const now = audioCtx.currentTime;
      try {
        daniBodyFilter.gain.setTargetAtTime(isDani ? 1.8 : 0.0, now, 0.02);
        daniWarmFilter.gain.setTargetAtTime(isDani ? 2.0 : 0.0, now, 0.02);
      } catch (_) {
        daniBodyFilter.gain.value = isDani ? 1.8 : 0.0;
        daniWarmFilter.gain.value = isDani ? 2.0 : 0.0;
      }
    }
  }

  function ensureAudioGraph() {
    if (!audioCtx) {
      const AC = global.AudioContext || global.webkitAudioContext;
      if (!AC) return null;
      audioCtx = new AC();
      daniBodyFilter = audioCtx.createBiquadFilter();
      daniBodyFilter.type = "peaking";
      daniBodyFilter.frequency.value = 225;
      daniBodyFilter.Q.value = 1.2;
      daniBodyFilter.gain.value = 0;
      daniWarmFilter = audioCtx.createBiquadFilter();
      daniWarmFilter.type = "peaking";
      daniWarmFilter.frequency.value = 2600;
      daniWarmFilter.Q.value = 1.0;
      daniWarmFilter.gain.value = 0;
      masterGain = audioCtx.createGain();
      masterGain.gain.value = outputVolume;
      outputAnalyser = audioCtx.createAnalyser();
      outputAnalyser.fftSize = 256;
      outputAnalyser.smoothingTimeConstant = 0.72;
      outTimeData = new Uint8Array(outputAnalyser.fftSize);
      daniBodyFilter.connect(daniWarmFilter);
      daniWarmFilter.connect(masterGain);
      masterGain.connect(outputAnalyser);
      outputAnalyser.connect(audioCtx.destination);
      applySinkIfSupported(audioCtx);
    }
    if (audioCtx.state === "suspended") {
      audioCtx.resume().catch(() => {});
    }
    return audioCtx;
  }

  function computeRmsLevel(analyser, buf) {
    if (!analyser || !buf) return 0;
    analyser.getByteTimeDomainData(buf);
    let sum = 0;
    for (let i = 0; i < buf.length; i++) {
      const v = (buf[i] - 128) / 128;
      sum += v * v;
    }
    const rms = Math.sqrt(sum / buf.length);
    if (rms < 0.012) return 0;
    return Math.min(1, (rms - 0.012) / 0.24);
  }

  function recomputeMode() {
    let next = "idle";
    if (activeSources.size > 0 || activeLegacyAudio || liveTurnSpeaking) {
      next = "speaking";
    } else if (thinkingFlag) {
      next = "thinking";
    } else if (liveMicActive || localMicActive) {
      next = "listening";
    }
    if (next !== currentMode) {
      currentMode = next;
      if (typeof stateListener === "function") {
        try { stateListener(currentMode); } catch (_) {}
      }
    }
    return currentMode;
  }

  function setThinking(flag) {
    thinkingFlag = !!flag;
    recomputeMode();
  }

  function setLocalMicActive(flag) {
    localMicActive = !!flag;
    recomputeMode();
  }

  function setStateListener(fn) {
    stateListener = typeof fn === "function" ? fn : null;
  }

  function stopSourcesFast(fadeMs) {
    const ctx = audioCtx;
    const ms = Math.max(0, Number(fadeMs) || 0);
    if (activeLegacyAudio) {
      try { activeLegacyAudio.pause(); } catch (_) {}
      activeLegacyAudio = null;
    }
    if (activeLegacyUrl) {
      try { URL.revokeObjectURL(activeLegacyUrl); } catch (_) {}
      activeLegacyUrl = null;
    }
    if (ctx && masterGain && activeSources.size > 0 && ms > 0) {
      const now = ctx.currentTime;
      try {
        masterGain.gain.cancelScheduledValues(now);
        masterGain.gain.setValueAtTime(masterGain.gain.value, now);
        masterGain.gain.linearRampToValueAtTime(0.0, now + ms / 1000);
      } catch (_) {}
    }
    const toStop = Array.from(activeSources);
    activeSources.clear();
    for (const src of toStop) {
      try { src.onended = null; src.stop(0); } catch (_) {}
      try { src.disconnect(); } catch (_) {}
    }
    if (ctx && masterGain) {
      const now = ctx.currentTime;
      try {
        masterGain.gain.cancelScheduledValues(now);
        masterGain.gain.setValueAtTime(outputVolume, now + (ms > 0 ? Math.min(0.03, ms / 1000) : 0));
      } catch (_) {}
    }
    nextPlayTime = 0;
  }

  function stopLivePlaybackOnly() {
    liveTurnSpeaking = false;
    liveTurnComplete = true;
    stopSourcesFast(18);
    recomputeMode();
  }

  function stopAllSpeech(fadeMs = 20) {
    speechEpoch += 1;
    for (const ctrl of Array.from(activeControllers)) {
      try { ctrl.abort(); } catch (_) {}
    }
    activeControllers.clear();
    liveTurnSpeaking = false;
    liveTurnComplete = true;
    stopSourcesFast(fadeMs);
    try { global.speechSynthesis?.cancel(); } catch (_) {}
    recomputeMode();
    return speechEpoch;
  }

  function base64ToInt16(b64) {
    const bin = atob(b64);
    const len = bin.length - (bin.length % 2);
    const bytes = new Uint8Array(len);
    for (let i = 0; i < len; i++) {
      bytes[i] = bin.charCodeAt(i);
    }
    return new Int16Array(bytes.buffer, 0, len / 2);
  }

  function int16ToBase64(int16) {
    const bytes = new Uint8Array(int16.buffer, int16.byteOffset, int16.byteLength);
    let bin = "";
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
    }
    return btoa(bin);
  }

  function schedulePcm24k(b64, mimeType, epochGuard) {
    if (epochGuard !== speechEpoch) return;
    if (PAGE_MUTED || !voiceReplyEnabled) {
      thinkingFlag = false;
      lastLiveActivityAt = Date.now();
      return;
    }
    const ctx = ensureAudioGraph();
    if (!ctx || !masterGain) return;
    const srMatch = /rate=(\d+)/i.exec(String(mimeType || ""));
    const sampleRate = srMatch ? Math.max(8000, Math.min(48000, Number(srMatch[1]) || 24000)) : 24000;
    const pcm16 = base64ToInt16(b64);
    if (!pcm16.length) return;

    const buffer = ctx.createBuffer(1, pcm16.length, sampleRate);
    const ch = buffer.getChannelData(0);
    for (let i = 0; i < pcm16.length; i++) {
      ch[i] = pcm16[i] / 32768.0;
    }

    if (liveGoAwayTimer) {
      clearTimeout(liveGoAwayTimer);
      liveGoAwayTimer = 0;
    }
    const src = ctx.createBufferSource();
    src.buffer = buffer;
    src.playbackRate.value = currentPlaybackRate;
    src.connect(daniBodyFilter || masterGain);

    const startAt = Math.max(ctx.currentTime + 0.025, nextPlayTime || 0);
    nextPlayTime = startAt + buffer.duration / Math.max(0.5, currentPlaybackRate);
    activeSources.add(src);
    liveTurnSpeaking = true;
    thinkingFlag = false;
    liveThinkingSince = 0;
    lastLiveActivityAt = Date.now();
    startLiveWatchdog();
    recomputeMode();

    src.onended = () => {
      activeSources.delete(src);
      try { src.disconnect(); } catch (_) {}
      lastLiveActivityAt = Date.now();
      if (activeSources.size === 0 && liveTurnComplete) {
        liveTurnSpeaking = false;
        nextPlayTime = 0;
        const hadGoAway = liveGoAwayPending;
        liveGoAwayPending = false;
        recomputeMode();
        if (typeof liveCallbacks.onTurnEnd === "function") {
          try { liveCallbacks.onTurnEnd({ goAway: hadGoAway }); } catch (_) {}
        }
      }
    };
    try {
      src.start(startAt);
    } catch (_) {
      activeSources.delete(src);
    }
  }

  function playDecodedBuffer(buffer, epoch, forcePlay = false) {
    return new Promise((resolve) => {
      if (epoch !== speechEpoch) return resolve(false);
      if (PAGE_MUTED || (!voiceReplyEnabled && !forcePlay)) {
        thinkingFlag = false;
        lastSpokenEndedAt = Date.now();
        recomputeMode();
        return resolve(true);
      }
      const ctx = ensureAudioGraph();
      if (!ctx || !masterGain) return resolve(false);

      const src = ctx.createBufferSource();
      src.buffer = buffer;
      src.playbackRate.value = currentPlaybackRate;
      src.connect(daniBodyFilter || masterGain);
      const startAt = Math.max(ctx.currentTime + 0.015, nextPlayTime || 0);
      nextPlayTime = startAt + buffer.duration / Math.max(0.5, currentPlaybackRate);
      activeSources.add(src);
      thinkingFlag = false;
      recomputeMode();

      src.onended = () => {
        activeSources.delete(src);
        try { src.disconnect(); } catch (_) {}
        if (activeSources.size === 0) {
          nextPlayTime = 0;
          lastSpokenEndedAt = Date.now();
          recomputeMode();
        }
        resolve(epoch === speechEpoch);
      };
      try {
        src.start(startAt);
      } catch (_) {
        activeSources.delete(src);
        resolve(false);
      }
    });
  }

  function playBlobLegacy(blob, epoch, forcePlay = false) {
    return new Promise((resolve) => {
      if (epoch !== speechEpoch) return resolve(false);
      if (PAGE_MUTED || (!voiceReplyEnabled && !forcePlay)) {
        thinkingFlag = false;
        lastSpokenEndedAt = Date.now();
        recomputeMode();
        return resolve(true);
      }
      const url = URL.createObjectURL(blob);
      const a = new Audio(url);
      a.volume = outputVolume;
      applySinkIfSupported(a);
      activeLegacyAudio = a;
      activeLegacyUrl = url;
      thinkingFlag = false;
      recomputeMode();
      const finish = (ok) => {
        if (activeLegacyAudio === a) {
          activeLegacyAudio = null;
          try { URL.revokeObjectURL(url); } catch (_) {}
          activeLegacyUrl = null;
        }
        recomputeMode();
        resolve(ok);
      };
      a.onended = () => finish(epoch === speechEpoch);
      a.onerror = () => finish(false);
      a.play().catch(() => finish(false));
    });
  }

  // ── Sentence Splitter for Pipelined Streaming TTS ──────────────────────────
  function extractReadySentences(buf, forceFlush, isFirstChunk) {
    const out = [];
    let rest = String(buf || "");
    const minLen = isFirstChunk ? 12 : 14;
    while (rest.length > 0) {
      // Early split on the VERY first clause so cloned/online voice starts speaking faster!
      if (isFirstChunk && out.length === 0 && rest.length >= 26) {
        const em = /([.!?,;:]\s+|\n+)/.exec(rest.slice(18));
        if (em) {
          const cut = 18 + em.index + em[0].length;
          const firstCand = rest.slice(0, cut).trim();
          if (firstCand.length >= 18) {
            out.push(firstCand);
            rest = rest.slice(cut);
            isFirstChunk = false;
            continue;
          }
        }
      }
      const m = /([.!?]\s+|\n+)/.exec(rest);
      if (m) {
        const cut = m.index + m[0].length;
        const candidate = rest.slice(0, cut).trim();
        // Avoid splitting decimals like "3.4"
        if (/\d\.\s*$/.test(candidate) && rest.length > cut && /^\d/.test(rest.slice(cut))) {
          const nextM = /([.!?]\s+|\n+)/.exec(rest.slice(cut));
          if (!nextM) break;
        }
        if (candidate.length >= minLen) {
          out.push(candidate);
          rest = rest.slice(cut);
          continue;
        }
        break;
      }
      if (rest.length >= 115) {
        const sm = /([;:]\s+)/.exec(rest.slice(55));
        if (sm) {
          const cut = 55 + sm.index + sm[0].length;
          out.push(rest.slice(0, cut).trim());
          rest = rest.slice(cut);
          continue;
        }
      }
      if (rest.length >= 145) {
        const cm = /(,\s+)/.exec(rest.slice(80));
        if (cm) {
          const cut = 80 + cm.index + cm[0].length;
          out.push(rest.slice(0, cut).trim());
          rest = rest.slice(cut);
          continue;
        }
      }
      break;
    }
    if (forceFlush && rest.trim()) {
      out.push(rest.trim());
      rest = "";
    }
    return { ready: out, rest };
  }

  function makeSilentSpeaker(onEnd) {
    return {
      epoch: speechEpoch,
      pushDelta() {},
      finish() {
        if (typeof onEnd === "function") {
          try { onEnd(); } catch (_) {}
        }
      },
      cancel() {},
    };
  }

  function setVoiceReplyEnabled(enabled) {
    voiceReplyEnabled = !!enabled;
    if (!voiceReplyEnabled) {
      stopAllSpeech(18);
    }
    return voiceReplyEnabled;
  }

  function isVoiceReplyEnabled() {
    return voiceReplyEnabled;
  }

  function createStreamSpeaker(opts = {}) {
    const forcePlay = !!opts.forcePlay;
    const onEnd = typeof opts.onEnd === "function" ? opts.onEnd : null;
    if (PAGE_MUTED || (!voiceReplyEnabled && !forcePlay)) {
      return makeSilentSpeaker(onEnd);
    }
    const epoch = stopAllSpeech(16);
    const voiceKey = opts.voiceKey || "gemini_charon";
    applyVoiceToneProfile(voiceKey);
    const aiMode = opts.aiMode || "cloud_free";
    const onMeta = typeof opts.onMeta === "function" ? opts.onMeta : null;

    let textBuf = "";
    let finished = false;
    const queue = []; // { promise, text }
    let playing = false;
    let firstMetaSent = false;
    let sentAnyChunk = false;

    async function fetchTtsDecoded(sentence) {
      if (epoch !== speechEpoch) return null;
      if (PAGE_MUTED || (!voiceReplyEnabled && !forcePlay)) return null;
      const ctrl = new AbortController();
      activeControllers.add(ctrl);
      try {
        const r = await fetch("/api/tts", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text: sentence, voice: voiceKey, ai_mode: aiMode }),
          signal: ctrl.signal,
        });
        if (!r.ok || epoch !== speechEpoch) {
          if (!r.ok && onMeta && !firstMetaSent) {
            firstMetaSent = true;
            const errTxt = await r.text().catch(() => "");
            onMeta({ ok: false, status: r.status, error: errTxt.slice(0, 120) });
          }
          return null;
        }
        const used = r.headers.get("X-Voice-Used") || voiceKey;
        const fb = r.headers.get("X-Voice-Fallback") === "1";
        const reason = r.headers.get("X-Voice-Reason") || "";
        // Do NOT EQ or speed-shift authentic cloned audio from VoiceStudio Vulkan
        if (reason.includes("voicestudio") || String(used).toLowerCase().includes("clonada")) {
          applyVoiceToneProfile("raw_clone");
        } else {
          applyVoiceToneProfile(voiceKey);
        }
        if (onMeta && !firstMetaSent) {
          firstMetaSent = true;
          onMeta({ ok: true, used, fallback: fb, reason });
        }
        const ab = await r.arrayBuffer();
        if (epoch !== speechEpoch) return null;
        const ctx = ensureAudioGraph();
        if (ctx) {
          try {
            const decoded = await ctx.decodeAudioData(ab.slice(0));
            return { kind: "buffer", data: decoded };
          } catch (_) {
            // Fall through to legacy <audio>
          }
        }
        const mime = r.headers.get("Content-Type") || "audio/wav";
        return { kind: "blob", data: new Blob([ab], { type: mime }) };
      } catch (err) {
        if (err?.name !== "AbortError" && onMeta && !firstMetaSent) {
          firstMetaSent = true;
          onMeta({ ok: false, error: err?.message || String(err) });
        }
        return null;
      } finally {
        activeControllers.delete(ctrl);
      }
    }

    const pendingSentences = [];

    function pumpPrefetch() {
      while (pendingSentences.length > 0 && queue.length < 2 && epoch === speechEpoch) {
        const s = pendingSentences.shift();
        queue.push({ promise: fetchTtsDecoded(s), text: s });
      }
    }

    async function drainLoop() {
      if (playing) return;
      playing = true;
      try {
        while (epoch === speechEpoch) {
          pumpPrefetch();
          if (queue.length === 0) {
            if (finished) break;
            break;
          }
          const item = queue.shift();
          pumpPrefetch();
          const res = await item.promise;
          if (epoch !== speechEpoch) break;
          if (!res) continue;
          if (res.kind === "buffer") {
            await playDecodedBuffer(res.data, epoch, forcePlay);
          } else {
            await playBlobLegacy(res.data, epoch, forcePlay);
          }
        }
      } finally {
        playing = false;
        if (epoch === speechEpoch && finished && queue.length === 0 && pendingSentences.length === 0) {
          recomputeMode();
          if (onEnd) {
            try { onEnd(); } catch (_) {}
          }
        }
      }
    }

    function enqueueSentence(s) {
      const clean = String(s || "").trim();
      if (!clean || epoch !== speechEpoch) return;
      sentAnyChunk = true;
      lastSpokenText = (lastSpokenText + " " + clean).trim().slice(-400);
      pendingSentences.push(clean);
      pumpPrefetch();
      drainLoop();
    }

    return {
      epoch,
      pushDelta(delta) {
        if (epoch !== speechEpoch || !delta) return;
        textBuf += delta;
        const { ready, rest } = extractReadySentences(textBuf, false, !sentAnyChunk);
        textBuf = rest;
        for (const s of ready) enqueueSentence(s);
      },
      finish() {
        if (epoch !== speechEpoch) return;
        finished = true;
        const { ready, rest } = extractReadySentences(textBuf, true, !sentAnyChunk);
        textBuf = rest;
        for (const s of ready) enqueueSentence(s);
        if (queue.length === 0 && pendingSentences.length === 0 && !playing) {
          recomputeMode();
          if (onEnd) {
            try { onEnd(); } catch (_) {}
          }
        } else {
          drainLoop();
        }
      },
      cancel() {
        if (epoch === speechEpoch) stopAllSpeech(16);
      },
    };
  }

  function speakTextPipelined(fullText, opts = {}) {
    if (PAGE_MUTED || (!voiceReplyEnabled && !opts.forcePlay)) {
      return makeSilentSpeaker(opts.onEnd);
    }
    const speaker = createStreamSpeaker(opts);
    speaker.pushDelta(String(fullText || ""));
    speaker.finish();
    return speaker;
  }

  // ── Gemini Live WebSocket Client ───────────────────────────────────────────
  function clearLivePing() {
    if (livePingTimer) {
      clearInterval(livePingTimer);
      livePingTimer = 0;
    }
  }

  function clearLiveWatchdog() {
    if (liveWatchdogTimer) {
      clearInterval(liveWatchdogTimer);
      liveWatchdogTimer = 0;
    }
  }

  function startLiveWatchdog() {
    if (liveWatchdogTimer) return;
    liveWatchdogTimer = setInterval(() => {
      if (!liveConnected && !thinkingFlag && !liveTurnSpeaking) {
        clearLiveWatchdog();
        return;
      }
      const now = Date.now();
      // 1) Recover if speaking stream ended without turnComplete
      if (liveTurnSpeaking && !liveTurnComplete && activeSources.size === 0 && lastLiveActivityAt > 0 && (now - lastLiveActivityAt) > 4500) {
        liveTurnComplete = true;
        liveTurnSpeaking = false;
        thinkingFlag = false;
        liveThinkingSince = 0;
        nextPlayTime = 0;
        const hadGoAway = liveGoAwayPending;
        liveGoAwayPending = false;
        recomputeMode();
        if (typeof liveCallbacks.onTurnEnd === "function") {
          try { liveCallbacks.onTurnEnd({ goAway: hadGoAway, recovered: true }); } catch (_) {}
        }
        return;
      }
      // 2) Recover if stuck in PROCESSANDO without any response
      if (liveConnected && thinkingFlag && !liveTurnSpeaking && activeSources.size === 0 && liveThinkingSince > 0 && (now - liveThinkingSince) > 20000) {
        thinkingFlag = false;
        liveTurnComplete = true;
        liveThinkingSince = 0;
        recomputeMode();
        if (typeof liveCallbacks.onStall === "function") {
          try { liveCallbacks.onStall("timeout_thinking"); } catch (_) {}
        }
      }
    }, 800);
  }

  function disconnectLive() {
    clearLivePing();
    clearLiveWatchdog();
    if (liveGoAwayTimer) {
      clearTimeout(liveGoAwayTimer);
      liveGoAwayTimer = 0;
    }
    stopLiveMic();
    stopSourcesFast(18);
    liveConnected = false;
    liveConnectingPromise = null;
    thinkingFlag = false;
    liveTurnSpeaking = false;
    liveTurnComplete = true;
    liveGoAwayPending = false;
    liveThinkingSince = 0;
    if (liveWs) {
      const ws = liveWs;
      liveWs = null;
      try {
        ws.onopen = null;
        ws.onmessage = null;
        ws.onerror = null;
        ws.onclose = null;
        ws.close();
      } catch (_) {}
    }
    recomputeMode();
  }

  function setLiveCallbacks(cbs) {
    liveCallbacks = Object.assign({}, liveCallbacks, cbs || {});
  }

  async function ensureLiveConnected(opts = {}) {
    const wantVoice = opts.voiceKey || "gemini_charon";
    const wantStyle = opts.style || "tactical";
    if (opts.callbacks) setLiveCallbacks(opts.callbacks);

    if (liveConnected && liveWs && liveWs.readyState === WebSocket.OPEN) {
      if (liveVoiceKey === wantVoice && liveStyle === wantStyle) {
        return true;
      }
      disconnectLive();
    }
    if (liveConnectingPromise) {
      return liveConnectingPromise;
    }

    ensureAudioGraph();
    const proto = global.location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${proto}//${global.location.host}/api/live?voice=${encodeURIComponent(wantVoice)}&style=${encodeURIComponent(wantStyle)}`;

    liveConnectingPromise = new Promise((resolve) => {
      let settled = false;
      const done = (ok) => {
        if (!settled) {
          settled = true;
          liveConnectingPromise = null;
          resolve(ok);
        }
      };

      let ws;
      try {
        ws = new WebSocket(url);
      } catch (err) {
        if (typeof liveCallbacks.onError === "function") liveCallbacks.onError(err?.message || String(err));
        return done(false);
      }
      liveWs = ws;
      const connectTimer = setTimeout(() => {
        if (!liveConnected) {
          if (typeof liveCallbacks.onError === "function") liveCallbacks.onError("Timeout ao conectar Gemini Live.");
          disconnectLive();
          done(false);
        }
      }, 14000);

      ws.onmessage = (ev) => {
        if (typeof ev.data !== "string") return;
        let obj;
        try { obj = JSON.parse(ev.data); } catch (_) { return; }

        if (obj.jarvis_pong) return;

        if (obj.jarvis_go_away) {
          liveGoAwayPending = true;
          if (typeof liveCallbacks.onGoAway === "function") {
            try { liveCallbacks.onGoAway(obj); } catch (_) {}
          }
          if (activeSources.size === 0 && !liveTurnSpeaking) {
            if (liveGoAwayTimer) clearTimeout(liveGoAwayTimer);
            liveGoAwayTimer = setTimeout(() => {
              liveGoAwayTimer = 0;
              if (liveGoAwayPending && activeSources.size === 0 && !liveTurnSpeaking) {
                liveGoAwayPending = false;
                if (typeof liveCallbacks.onTurnEnd === "function") {
                  try { liveCallbacks.onTurnEnd({ goAway: true }); } catch (_) {}
                }
              }
            }, 1200);
          }
          return;
        }

        if (obj.jarvis_tool_event) {
          lastLiveActivityAt = Date.now();
          if (typeof liveCallbacks.onToolEvent === "function") {
            try { liveCallbacks.onToolEvent(obj.jarvis_tool_event); } catch (_) {}
          }
          return;
        }

        if (obj.jarvis_ready) {
          clearTimeout(connectTimer);
          liveConnected = true;
          liveVoice = obj.voice || "";
          liveVoiceKey = obj.voice_key || wantVoice;
          applyVoiceToneProfile(liveVoiceKey);
          liveStyle = obj.style || wantStyle;
          lastLiveActivityAt = Date.now();
          liveGoAwayPending = false;
          clearLivePing();
          livePingTimer = setInterval(() => {
            if (liveWs && liveWs.readyState === WebSocket.OPEN) {
              try { liveWs.send(JSON.stringify({ jarvis_ping: Date.now() })); } catch (_) {}
            }
          }, 20000);
          startLiveWatchdog();
          if (typeof liveCallbacks.onReady === "function") {
            try { liveCallbacks.onReady(obj); } catch (_) {}
          }
          recomputeMode();
          done(true);
          return;
        }

        if (obj.jarvis_error) {
          clearTimeout(connectTimer);
          if (typeof liveCallbacks.onError === "function") {
            try { liveCallbacks.onError(obj.message || obj.jarvis_error); } catch (_) {}
          }
          disconnectLive();
          done(false);
          return;
        }

        if (obj.jarvis_closed) {
          const hadMic = liveMicActive;
          disconnectLive();
          if (typeof liveCallbacks.onClose === "function") {
            try { liveCallbacks.onClose(Object.assign({}, obj, { unexpected: true, hadMic })); } catch (_) {}
          }
          done(false);
          return;
        }

        const sc = obj.serverContent;
        if (!sc) return;

        if (sc.interrupted) {
          lastLiveActivityAt = Date.now();
          liveThinkingSince = 0;
          stopLivePlaybackOnly();
          if (typeof liveCallbacks.onInterrupted === "function") {
            try { liveCallbacks.onInterrupted(); } catch (_) {}
          }
        }

        if (sc.inputTranscription && sc.inputTranscription.text) {
          lastLiveActivityAt = Date.now();
          if (typeof liveCallbacks.onUserTranscript === "function") {
            try { liveCallbacks.onUserTranscript(sc.inputTranscription.text, false); } catch (_) {}
          }
        }

        if (sc.outputTranscription && sc.outputTranscription.text) {
          lastLiveActivityAt = Date.now();
          thinkingFlag = false;
          liveThinkingSince = 0;
          liveTurnComplete = false;
          if (typeof liveCallbacks.onAssistantTranscript === "function") {
            try { liveCallbacks.onAssistantTranscript(sc.outputTranscription.text, false); } catch (_) {}
          }
        }

        const parts = (sc.modelTurn && sc.modelTurn.parts) || [];
        for (const p of parts) {
          const inl = p && (p.inlineData || p.inline_data);
          if (inl && inl.data) {
            lastLiveActivityAt = Date.now();
            liveTurnComplete = false;
            schedulePcm24k(inl.data, inl.mimeType || inl.mime_type || "audio/pcm;rate=24000", speechEpoch);
          }
        }

        if (sc.turnComplete) {
          lastLiveActivityAt = Date.now();
          liveTurnComplete = true;
          thinkingFlag = false;
          liveThinkingSince = 0;
          if (typeof liveCallbacks.onAssistantTranscript === "function") {
            try { liveCallbacks.onAssistantTranscript("", true); } catch (_) {}
          }
          if (typeof liveCallbacks.onUserTranscript === "function") {
            try { liveCallbacks.onUserTranscript("", true); } catch (_) {}
          }
          if (activeSources.size === 0) {
            liveTurnSpeaking = false;
            nextPlayTime = 0;
            const hadGoAway = liveGoAwayPending;
            liveGoAwayPending = false;
            recomputeMode();
            if (typeof liveCallbacks.onTurnEnd === "function") {
              try { liveCallbacks.onTurnEnd({ goAway: hadGoAway }); } catch (_) {}
            }
          }
        }
      };

      ws.onerror = () => {
        clearTimeout(connectTimer);
        if (!liveConnected) {
          if (typeof liveCallbacks.onError === "function") liveCallbacks.onError("Erro de conexão WebSocket /api/live.");
          disconnectLive();
          done(false);
        }
      };

      ws.onclose = (ev) => {
        clearTimeout(connectTimer);
        const wasConnected = liveConnected;
        const hadMic = liveMicActive;
        clearLivePing();
        clearLiveWatchdog();
        stopLiveMic();
        stopSourcesFast(18);
        liveConnected = false;
        liveWs = null;
        thinkingFlag = false;
        liveTurnSpeaking = false;
        liveTurnComplete = true;
        liveGoAwayPending = false;
        liveThinkingSince = 0;
        recomputeMode();
        if (wasConnected && typeof liveCallbacks.onClose === "function") {
          try {
            liveCallbacks.onClose({
              code: (ev && ev.code) || 1000,
              reason: (ev && ev.reason) || "closed",
              unexpected: true,
              hadMic,
            });
          } catch (_) {}
        }
        done(false);
      };
    });

    return liveConnectingPromise;
  }

  function sendLiveText(text) {
    if (!liveConnected || !liveWs || liveWs.readyState !== WebSocket.OPEN) return false;
    stopAllSpeech(14);
    liveTurnComplete = false;
    thinkingFlag = true;
    liveThinkingSince = Date.now();
    lastLiveActivityAt = Date.now();
    startLiveWatchdog();
    recomputeMode();
    try {
      liveWs.send(JSON.stringify({
        clientContent: {
          turns: [{ role: "user", parts: [{ text: String(text || "") }] }],
          turnComplete: true,
        },
      }));
      return true;
    } catch (_) {
      thinkingFlag = false;
      recomputeMode();
      return false;
    }
  }

  function sendLivePcmChunk(int16Chunk) {
    if (!liveConnected || !liveWs || liveWs.readyState !== WebSocket.OPEN) return;
    if (!int16Chunk || !int16Chunk.length) return;
    try {
      liveWs.send(JSON.stringify({
        realtimeInput: {
          audio: {
            mimeType: "audio/pcm;rate=16000",
            data: int16ToBase64(int16Chunk),
          },
        },
      }));
    } catch (_) {}
  }

  // ── 16kHz PCM Mic Capture (AudioWorklet + ScriptProcessor fallback) ───────
  function downsampleTo16k(float32, srcRate) {
    const dstRate = 16000;
    if (srcRate === dstRate) {
      const out = new Int16Array(float32.length);
      for (let i = 0; i < float32.length; i++) {
        const s = Math.max(-1, Math.min(1, float32[i]));
        out[i] = s < 0 ? s * 32768 : s * 32767;
      }
      return out;
    }
    const ratio = srcRate / dstRate;
    const outLen = Math.max(1, Math.floor(float32.length / ratio));
    const out = new Int16Array(outLen);
    for (let i = 0; i < outLen; i++) {
      const start = Math.floor(i * ratio);
      const end = Math.min(float32.length, Math.floor((i + 1) * ratio));
      let sum = 0;
      let cnt = 0;
      for (let j = start; j < end; j++) {
        sum += float32[j];
        cnt++;
      }
      const val = cnt > 0 ? sum / cnt : float32[Math.min(float32.length - 1, start)];
      const s = Math.max(-1, Math.min(1, val));
      out[i] = s < 0 ? s * 32768 : s * 32767;
    }
    return out;
  }

  async function ensureMicStream() {
    if (micStream) return micStream;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error("Microfone não disponível neste navegador.");
    }
    const ctx = ensureAudioGraph();
    if (!ctx) throw new Error("Web Audio API indisponível.");
    const baseAudio = {
      channelCount: 1,
      echoCancellation: true,
      noiseSuppression: true,
      autoGainControl: true,
    };
    try {
      micStream = await navigator.mediaDevices.getUserMedia({
        audio: selectedInputId ? Object.assign({}, baseAudio, { deviceId: { exact: selectedInputId } }) : baseAudio,
      });
    } catch (_) {
      micStream = await navigator.mediaDevices.getUserMedia({ audio: baseAudio });
    }
    micSourceNode = ctx.createMediaStreamSource(micStream);
    micAnalyser = ctx.createAnalyser();
    micAnalyser.fftSize = 256;
    micAnalyser.smoothingTimeConstant = 0.65;
    micTimeData = new Uint8Array(micAnalyser.fftSize);
    micSourceNode.connect(micAnalyser);
    return micStream;
  }

  function releaseMicStream() {
    if (micWorkletNode) {
      try { micWorkletNode.port.onmessage = null; micWorkletNode.disconnect(); } catch (_) {}
      micWorkletNode = null;
    }
    if (micScriptNode) {
      try { micScriptNode.onaudioprocess = null; micScriptNode.disconnect(); } catch (_) {}
      micScriptNode = null;
    }
    if (micSourceNode) {
      try { micSourceNode.disconnect(); } catch (_) {}
      micSourceNode = null;
    }
    if (micAnalyser) {
      try { micAnalyser.disconnect(); } catch (_) {}
      micAnalyser = null;
      micTimeData = null;
    }
    if (micStream) {
      try { micStream.getTracks().forEach((t) => t.stop()); } catch (_) {}
      micStream = null;
    }
  }

  async function startMicMeterOnly() {
    try {
      await ensureMicStream();
      localMicActive = true;
      recomputeMode();
      return true;
    } catch (_) {
      return false;
    }
  }

  function stopMicMeterOnly() {
    localMicActive = false;
    if (!liveMicActive) releaseMicStream();
    recomputeMode();
  }

  async function startLiveMic() {
    if (liveMicActive) return true;
    const ctx = ensureAudioGraph();
    await ensureMicStream();

    let sendBuf = [];
    let sendLen = 0;
    const pushSamples = (pcm16) => {
      for (let i = 0; i < pcm16.length; i++) sendBuf.push(pcm16[i]);
      sendLen = sendBuf.length;
      while (sendLen >= 1024) {
        const chunk = new Int16Array(sendBuf.splice(0, 1024));
        sendLen = sendBuf.length;
        sendLivePcmChunk(chunk);
      }
    };

    let usedWorklet = false;
    if (ctx.audioWorklet && typeof AudioWorkletNode === "function") {
      try {
        if (!workletBlobUrl) {
          const code = `
            class JarvisPcmCapture extends AudioWorkletProcessor {
              process(inputs) {
                const inp = inputs[0];
                if (inp && inp[0] && inp[0].length) {
                  this.port.postMessage(inp[0].slice(0));
                }
                return true;
              }
            }
            registerProcessor("jarvis-pcm-capture", JarvisPcmCapture);
          `;
          workletBlobUrl = URL.createObjectURL(new Blob([code], { type: "application/javascript" }));
        }
        if (!workletLoaded) {
          await ctx.audioWorklet.addModule(workletBlobUrl);
          workletLoaded = true;
        }
        micWorkletNode = new AudioWorkletNode(ctx, "jarvis-pcm-capture");
        micWorkletNode.port.onmessage = (ev) => {
          if (!liveMicActive) return;
          pushSamples(downsampleTo16k(ev.data, ctx.sampleRate));
        };
        micSourceNode.connect(micWorkletNode);
        usedWorklet = true;
      } catch (_) {
        usedWorklet = false;
      }
    }

    if (!usedWorklet) {
      const sp = ctx.createScriptProcessor(2048, 1, 1);
      const silentGain = ctx.createGain();
      silentGain.gain.value = 0;
      sp.onaudioprocess = (ev) => {
        if (!liveMicActive) return;
        const data = ev.inputBuffer.getChannelData(0);
        pushSamples(downsampleTo16k(data, ctx.sampleRate));
      };
      micSourceNode.connect(sp);
      sp.connect(silentGain);
      silentGain.connect(ctx.destination);
      micScriptNode = sp;
    }

    liveMicActive = true;
    recomputeMode();
    return true;
  }

  function stopLiveMic() {
    liveMicActive = false;
    if (!localMicActive) releaseMicStream();
    recomputeMode();
  }

  function getVisualMetrics() {
    const rawOut = outputAnalyser ? computeRmsLevel(outputAnalyser, outTimeData) : 0;
    const rawIn = micAnalyser ? computeRmsLevel(micAnalyser, micTimeData) : 0;
    const outRate = rawOut > outputSmooth ? 0.36 : 0.12;
    const inRate = rawIn > inputSmooth ? 0.36 : 0.12;
    outputSmooth += (rawOut - outputSmooth) * outRate;
    inputSmooth += (rawIn - inputSmooth) * inRate;

    const st = recomputeMode();
    const activeLevel = st === "speaking" ? outputSmooth : (st === "listening" ? inputSmooth : 0);
    return {
      state: st,
      inputLevel: inputSmooth,
      outputLevel: outputSmooth,
      activeLevel,
      liveConnected,
      liveMicActive,
      localMicActive,
      liveVoice,
      liveVoiceKey,
      mode: liveConnected ? "live" : "rest",
    };
  }

  async function listAudioDevices() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) {
      return { inputs: [], outputs: [] };
    }
    try {
      const devs = await navigator.mediaDevices.enumerateDevices();
      const inputs = devs
        .filter((d) => d.kind === "audioinput")
        .map((d, i) => ({ deviceId: d.deviceId, label: d.label || `Microfone ${i + 1}` }));
      const outputs = devs
        .filter((d) => d.kind === "audiooutput")
        .map((d, i) => ({ deviceId: d.deviceId, label: d.label || `Alto-falante ${i + 1}` }));
      return { inputs, outputs };
    } catch (_) {
      return { inputs: [], outputs: [] };
    }
  }

  function getOutputVolume() {
    return outputVolume;
  }

  function setOutputVolume(val) {
    const num = Number(val);
    if (!Number.isFinite(num)) return outputVolume;
    const v = Math.max(0, Math.min(1, num));
    outputVolume = v;
    try { localStorage.setItem("jt_out_vol", String(outputVolume)); } catch (_) {}
    if (masterGain && audioCtx) {
      try {
        masterGain.gain.cancelScheduledValues(audioCtx.currentTime);
        masterGain.gain.setValueAtTime(outputVolume, audioCtx.currentTime);
      } catch (_) {
        masterGain.gain.value = outputVolume;
      }
    }
    if (activeLegacyAudio) {
      try { activeLegacyAudio.volume = outputVolume; } catch (_) {}
    }
    return outputVolume;
  }

  async function setAudioDevices(opts = {}) {
    if (opts.volume !== undefined) setOutputVolume(opts.volume);
    if (opts.inputId !== undefined) {
      const nextIn = String(opts.inputId || "");
      const changed = nextIn !== selectedInputId;
      selectedInputId = nextIn;
      try { localStorage.setItem("jt_audio_in", selectedInputId); } catch (_) {}
      if (changed && micStream) {
        const wasLive = liveMicActive;
        const wasLocal = localMicActive;
        releaseMicStream();
        if (wasLive) await startLiveMic().catch(() => {});
        else if (wasLocal) await startMicMeterOnly().catch(() => {});
      }
    }
    if (opts.outputId !== undefined) {
      selectedOutputId = String(opts.outputId || "");
      try { localStorage.setItem("jt_audio_out", selectedOutputId); } catch (_) {}
      if (audioCtx) await applySinkIfSupported(audioCtx);
      if (activeLegacyAudio) await applySinkIfSupported(activeLegacyAudio);
    }
    return {
      inputId: selectedInputId,
      outputId: selectedOutputId,
      volume: outputVolume,
    };
  }

  function testSpeakerChime() {
    if (PAGE_MUTED) return true;
    const ctx = ensureAudioGraph();
    if (!ctx || !masterGain) return false;
    const now = ctx.currentTime;
    const freqs = [523.25, 659.25, 783.99];
    freqs.forEach((f, idx) => {
      const osc = ctx.createOscillator();
      const g = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(f, now + idx * 0.085);
      g.gain.setValueAtTime(0.0001, now + idx * 0.085);
      g.gain.exponentialRampToValueAtTime(0.24, now + idx * 0.085 + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.085 + 0.24);
      osc.connect(g);
      g.connect(masterGain);
      osc.start(now + idx * 0.085);
      osc.stop(now + idx * 0.085 + 0.26);
    });
    return true;
  }

  async function testMicLevel(durationMs = 2000, onLevel = null) {
    const startedHere = !micStream;
    let peak = 0;
    try {
      await ensureMicStream();
      const end = Date.now() + Math.max(400, Number(durationMs) || 2000);
      await new Promise((resolve) => {
        const tick = () => {
          const lvl = micAnalyser ? computeRmsLevel(micAnalyser, micTimeData) : 0;
          if (lvl > peak) peak = lvl;
          if (typeof onLevel === "function") {
            try { onLevel(lvl, peak); } catch (_) {}
          }
          if (Date.now() >= end) return resolve();
          requestAnimationFrame(tick);
        };
        requestAnimationFrame(tick);
      });
    } finally {
      if (startedHere && !liveMicActive && !localMicActive) {
        releaseMicStream();
      }
    }
    return peak;
  }

  if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden && audioCtx && audioCtx.state === "suspended") {
        audioCtx.resume().catch(() => {});
      }
    });
  }

  global.JarvisAudio = {
    setStateListener,
    setLiveCallbacks,
    setThinking,
    setLocalMicActive,
    ensureLiveConnected,
    disconnectLive,
    sendLiveText,
    startLiveMic,
    stopLiveMic,
    startMicMeterOnly,
    stopMicMeterOnly,
    stopAllSpeech,
    stopLivePlaybackOnly,
    setVoiceReplyEnabled,
    isVoiceReplyEnabled,
    createStreamSpeaker,
    speakTextPipelined,
    getVisualMetrics,
    listAudioDevices,
    setOutputVolume,
    getOutputVolume,
    setAudioDevices,
    testSpeakerChime,
    testMicLevel,
    isPageMuted: () => PAGE_MUTED,
    getLastSpokenState: () => ({
      speaking: activeSources.size > 0 || !!activeLegacyAudio || liveTurnSpeaking,
      text: lastSpokenText,
      endedAt: lastSpokenEndedAt,
    }),
    isLiveConnected: () => liveConnected,
    isLiveMicActive: () => liveMicActive,
    getLiveVoiceKey: () => liveVoiceKey,
    getSelectedInputId: () => selectedInputId,
    getSelectedOutputId: () => selectedOutputId,
  };
})(window);
