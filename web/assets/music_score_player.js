/* JARVIS Tactical Clean HUD — Clean-Room Live Score & Multi-Format Audio Player
 * Supports BOTH:
 *   - Parsed .gp3 / .gp4 / .gp5 / .zip & built-in scores (Web Audio polyphonic synth
 *     + 60fps scrolling Tablature / Piano-Roll canvas with jumping playhead dot)
 *   - Direct local audio files (.mp3 / .wav / .ogg / .flac / .m4a / .aac / .opus / .webm)
 *     via HTMLAudioElement + Web Audio AnalyserNode 60fps spectrum & waveform visualizer
 * Real-time speed (0.25x–2.0x), volume, seeking, track filter, and background mini-player.
 * 100% original MIT-licensed code (zero copyrighted audio or third-party engines).
 */
(function (global) {
  "use strict";

  const NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
  const TRACK_COLORS = ["#00E5FF", "#00FF88", "#F59E0B", "#A78BFA", "#F472B6", "#38BDF8"];

  function midiToFreq(m) {
    return 440 * Math.pow(2, (m - 69) / 12);
  }
  function midiToName(m) {
    return NOTE_NAMES[((m % 12) + 12) % 12] + (Math.floor(m / 12) - 1);
  }

  let audioCtx = null;
  let masterGain = null;
  let score = null;
  let playing = false;
  let paused = false;
  let currentBeat = 0;
  let lastTickMs = 0;
  let nextNoteIdx = 0;
  let schedTimer = null;
  let rafId = null;
  let volume = Number(localStorage.getItem("jt_music_vol") || "0.42");
  let speed = Number(localStorage.getItem("jt_music_spd") || "1.0");
  let viewMode = localStorage.getItem("jt_music_view") || "tab"; // "tab" | "notes"
  let selectedTrack = "all"; // "all" | track index
  let lastActiveNote = null;
  let activePulses = []; // [{t, s, f, m, color, born}]
  let onStateChange = null;
  let onTrackEnd = null;
  let noiseBuf = null;

  function ensureAudio() {
    if (!audioCtx) {
      const AC = global.AudioContext || global.webkitAudioContext;
      if (!AC) return null;
      audioCtx = new AC();
      masterGain = audioCtx.createGain();
      const comp = audioCtx.createDynamicsCompressor();
      comp.threshold.value = -14;
      comp.ratio.value = 4;
      masterGain.gain.value = Math.max(0, Math.min(1, volume));
      masterGain.connect(comp);
      comp.connect(audioCtx.destination);
      // Pre-build short noise buffer for percussion hits
      const len = Math.floor(audioCtx.sampleRate * 0.12);
      noiseBuf = audioCtx.createBuffer(1, len, audioCtx.sampleRate);
      const data = noiseBuf.getChannelData(0);
      for (let i = 0; i < len; i++) data[i] = Math.random() * 2 - 1;
    }
    if (audioCtx.state === "suspended") {
      audioCtx.resume().catch(() => {});
    }
    return audioCtx;
  }

  function playPerc(when, midi, velGain) {
    const ctx = audioCtx;
    if (!ctx || !masterGain || !noiseBuf) return;
    if (midi === 35 || midi === 36) {
      // Kick
      const osc = ctx.createOscillator();
      const g = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(140, when);
      osc.frequency.exponentialRampToValueAtTime(42, when + 0.11);
      g.gain.setValueAtTime(velGain * 0.55, when);
      g.gain.exponentialRampToValueAtTime(0.0001, when + 0.13);
      osc.connect(g);
      g.connect(masterGain);
      osc.start(when);
      osc.stop(when + 0.14);
    } else {
      // Snare / Hi-hat
      const src = ctx.createBufferSource();
      src.buffer = noiseBuf;
      const flt = ctx.createBiquadFilter();
      flt.type = midi === 38 || midi === 40 ? "bandpass" : "highpass";
      flt.frequency.value = midi === 38 || midi === 40 ? 1800 : 6200;
      const g = ctx.createGain();
      const dur = midi === 38 || midi === 40 ? 0.11 : 0.055;
      g.gain.setValueAtTime(velGain * (midi === 38 || midi === 40 ? 0.24 : 0.11), when);
      g.gain.exponentialRampToValueAtTime(0.0001, when + dur);
      src.connect(flt);
      flt.connect(g);
      g.connect(masterGain);
      src.start(when);
      src.stop(when + dur + 0.01);
    }
  }

  function playNote(when, note, trk) {
    const ctx = audioCtx;
    if (!ctx || !masterGain) return;
    const vel = Math.max(0.15, Math.min(1.0, (note.v || 95) / 127));
    if (trk && trk.is_percussion) {
      playPerc(when, note.m, vel);
      return;
    }
    const freq = midiToFreq(note.m);
    const bpm = (score && score.bpm ? score.bpm : 120) * speed;
    const durSec = Math.max(0.11, Math.min(2.6, (note.d * 60) / Math.max(20, bpm) * 1.15));
    const isBass = freq < 145 || (trk && trk.strings <= 4 && (trk.name || "").toLowerCase().includes("bass"));

    const osc1 = ctx.createOscillator();
    const osc2 = ctx.createOscillator();
    const flt = ctx.createBiquadFilter();
    const g = ctx.createGain();

    osc1.type = isBass ? "triangle" : "sawtooth";
    osc2.type = "triangle";
    osc1.frequency.setValueAtTime(freq, when);
    osc2.frequency.setValueAtTime(freq * (isBass ? 1.0 : 1.002), when);

    flt.type = "lowpass";
    flt.frequency.setValueAtTime(isBass ? 780 : Math.min(5400, freq * 7.5), when);
    flt.frequency.exponentialRampToValueAtTime(isBass ? 240 : Math.max(380, freq * 1.8), when + durSec * 0.8);
    flt.Q.value = isBass ? 1.1 : 1.8;

    const peak = vel * (isBass ? 0.24 : 0.14);
    g.gain.setValueAtTime(0.0001, when);
    g.gain.linearRampToValueAtTime(peak, when + 0.008);
    g.gain.exponentialRampToValueAtTime(peak * 0.42, when + 0.075);
    g.gain.exponentialRampToValueAtTime(0.0001, when + durSec);

    osc1.connect(flt);
    osc2.connect(flt);
    flt.connect(g);
    g.connect(masterGain);

    osc1.start(when);
    osc2.start(when);
    osc1.stop(when + durSec + 0.02);
    osc2.stop(when + durSec + 0.02);
  }

  function noteMatchesTrack(n) {
    return selectedTrack === "all" || Number(selectedTrack) === Number(n.tr);
  }

  let mode = "score"; // "score" | "audio"
  let audioEl = null;
  let audioSrcNode = null;
  let audioAnalyser = null;
  let audioFreqBuf = null;
  let audioWaveBuf = null;
  let audioMeta = null;
  let audioPollTimer = null;
  let usingWebAudioGain = false;

  function fmtTime(sec) {
    const s = Math.max(0, Math.floor(Number(sec) || 0));
    const mm = Math.floor(s / 60);
    const ss = s % 60;
    return `${String(mm).padStart(2, "0")}:${String(ss).padStart(2, "0")}`;
  }

  function ensureAudioElement() {
    if (audioEl) return audioEl;
    audioEl = new Audio();
    audioEl.preload = "auto";
    audioEl.crossOrigin = "anonymous";
    audioEl.addEventListener("ended", () => {
      if (mode !== "audio") return;
      stop();
      if (typeof onTrackEnd === "function") onTrackEnd();
    });
    audioEl.addEventListener("loadedmetadata", () => {
      if (mode === "audio") emitState();
    });
    audioEl.addEventListener("error", () => {
      if (mode === "audio") {
        playing = false;
        paused = false;
        drawScoreCanvas();
        emitState();
      }
    });
    return audioEl;
  }

  function wireAudioElementGraph() {
    const ctx = ensureAudio();
    const el = ensureAudioElement();
    if (!ctx || !el || !masterGain || audioSrcNode) return;
    try {
      audioSrcNode = ctx.createMediaElementSource(el);
      audioAnalyser = ctx.createAnalyser();
      audioAnalyser.fftSize = 128;
      audioAnalyser.smoothingTimeConstant = 0.78;
      audioFreqBuf = new Uint8Array(audioAnalyser.frequencyBinCount);
      audioWaveBuf = new Uint8Array(audioAnalyser.fftSize);
      audioSrcNode.connect(audioAnalyser);
      audioAnalyser.connect(masterGain);
      usingWebAudioGain = true;
      el.volume = 1.0;
    } catch (_) {
      usingWebAudioGain = false;
      el.volume = Math.max(0, Math.min(1, volume));
    }
  }

  function emitState() {
    if (typeof onStateChange === "function") {
      try {
        const isAudio = mode === "audio" && !!audioMeta;
        const curSec = isAudio && audioEl ? (audioEl.currentTime || 0) : 0;
        const durSec = isAudio && audioEl && isFinite(audioEl.duration) ? (audioEl.duration || 0) : 0;
        onStateChange({
          mode,
          playing,
          paused,
          title: isAudio ? audioMeta.title : (score ? score.title : ""),
          artist: isAudio ? (audioMeta.genre || audioMeta.format || "") : (score ? score.artist : ""),
          format: isAudio ? (audioMeta.format || "AUDIO") : (score ? (score.format || "SCORE") : ""),
          bpm: score ? score.bpm : 120,
          currentBeat: isAudio ? curSec : currentBeat,
          totalBeats: isAudio ? durSec : (score ? score.total_beats : 0),
          currentTime: curSec,
          duration: durSec,
          volume,
          speed,
          viewMode,
          selectedTrack,
          activeNote: lastActiveNote,
          hasScore: isAudio ? true : !!score,
        });
      } catch (_) {}
    }
  }

  function schedulerTick() {
    if (!playing || paused || !score || !audioCtx) return;
    const nowMs = performance.now();
    const dtSec = Math.min(0.12, Math.max(0, (nowMs - lastTickMs) / 1000));
    lastTickMs = nowMs;

    const effBpm = Math.max(20, (score.bpm || 120) * speed);
    const beatsPerSec = effBpm / 60;
    currentBeat += dtSec * beatsPerSec;

    const lookAheadBeats = 0.16 * beatsPerSec;
    const notes = score.notes || [];
    const ctxNow = audioCtx.currentTime;

    while (nextNoteIdx < notes.length && notes[nextNoteIdx].t <= currentBeat + lookAheadBeats) {
      const n = notes[nextNoteIdx];
      nextNoteIdx++;
      if (n.t < currentBeat - 0.15) continue;
      if (!noteMatchesTrack(n)) continue;
      const trk = (score.tracks || [])[n.tr] || null;
      const deltaSec = Math.max(0, (n.t - currentBeat) / beatsPerSec);
      playNote(ctxNow + deltaSec, n, trk);
      lastActiveNote = n;
      activePulses.push({
        t: n.t,
        s: n.s,
        f: n.f,
        m: n.m,
        tr: n.tr,
        color: TRACK_COLORS[n.tr % TRACK_COLORS.length],
        born: nowMs,
      });
      if (activePulses.length > 36) activePulses.shift();
    }

    if (currentBeat >= (score.total_beats || 4) + 1.0) {
      stop();
      if (typeof onTrackEnd === "function") onTrackEnd();
      return;
    }
    emitState();
  }

  function drawAudioSpectrumCanvas(ctx, w, h) {
    const cs = getComputedStyle(document.documentElement);
    const cAccent = (cs.getPropertyValue("--cyan") || "#00E5FF").trim();
    const cEm = (cs.getPropertyValue("--emerald") || "#00FF88").trim();
    const cMuted = (cs.getPropertyValue("--muted") || "#84A0BC").trim();

    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = "rgba(4, 8, 16, 0.90)";
    ctx.fillRect(0, 0, w, h);

    // Subtle horizontal grid
    for (let i = 1; i <= 3; i++) {
      const gy = Math.round((h - 28) * (i / 4)) + 8;
      ctx.strokeStyle = "rgba(255,255,255,0.06)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(0, gy);
      ctx.lineTo(w, gy);
      ctx.stroke();
    }

    const barAreaH = h - 42;
    const barAreaTop = 18;
    const bars = 36;
    const gap = 2;
    const bw = Math.max(2, (w - 16 - gap * (bars - 1)) / bars);

    let hasLive = false;
    if (audioAnalyser && audioFreqBuf && playing && !paused) {
      audioAnalyser.getByteFrequencyData(audioFreqBuf);
      hasLive = true;
    }

    for (let i = 0; i < bars; i++) {
      let norm = 0.06;
      if (hasLive) {
        const idx = Math.min(audioFreqBuf.length - 1, Math.floor((i / bars) * (audioFreqBuf.length * 0.85)));
        norm = Math.max(0.05, audioFreqBuf[idx] / 255);
      } else if (playing && !paused) {
        norm = 0.16 + 0.25 * Math.abs(Math.sin(performance.now() / 220 + i * 0.45));
      }
      const bh = Math.round(norm * barAreaH);
      const x = 8 + i * (bw + gap);
      const y = barAreaTop + (barAreaH - bh);
      const grad = ctx.createLinearGradient(0, y + bh, 0, y);
      grad.addColorStop(0, cAccent);
      grad.addColorStop(1, cEm);
      ctx.fillStyle = grad;
      ctx.fillRect(x, y, bw, bh);
    }

    // Glowing waveform ribbon
    if (audioAnalyser && audioWaveBuf && playing && !paused) {
      audioAnalyser.getByteTimeDomainData(audioWaveBuf);
      ctx.strokeStyle = "rgba(255,255,255,0.72)";
      ctx.lineWidth = 1.3;
      ctx.beginPath();
      for (let i = 0; i < audioWaveBuf.length; i++) {
        const x = (i / (audioWaveBuf.length - 1)) * w;
        const v = (audioWaveBuf[i] - 128) / 128;
        const y = barAreaTop + barAreaH * 0.5 + v * (barAreaH * 0.38);
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();
    }

    const curSec = audioEl ? (audioEl.currentTime || 0) : 0;
    const durSec = audioEl && isFinite(audioEl.duration) ? (audioEl.duration || 0) : 0;
    const codec = audioMeta ? (audioMeta.format || "AUDIO") : "AUDIO";
    ctx.fillStyle = cAccent;
    ctx.font = "10px monospace";
    ctx.fillText(`🎧 ${codec} · ${fmtTime(curSec)} / ${durSec ? fmtTime(durSec) : "--:--"}`, 6, h - 6);
    ctx.textAlign = "right";
    ctx.fillStyle = cMuted;
    ctx.fillText(`${speed.toFixed(2)}x`, w - 6, h - 6);
    ctx.textAlign = "left";
  }

  function drawScoreCanvas() {
    const canvas = document.getElementById("music-score-canvas");
    if (!canvas) {
      if (playing && !paused) rafId = requestAnimationFrame(drawScoreCanvas);
      return;
    }
    const dpr = Math.min(global.devicePixelRatio || 1, 2);
    const w = canvas.clientWidth || 244;
    const h = canvas.clientHeight || 160;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    if (mode === "audio") {
      drawAudioSpectrumCanvas(ctx, w, h);
      if (playing && !paused) rafId = requestAnimationFrame(drawScoreCanvas);
      return;
    }

    // Subtle dark glass background using active skin variables
    const cs = getComputedStyle(document.documentElement);
    const cAccent = (cs.getPropertyValue("--cyan") || "#00E5FF").trim();
    const cEm = (cs.getPropertyValue("--emerald") || "#00FF88").trim();
    const cMuted = (cs.getPropertyValue("--muted") || "#84A0BC").trim();
    const cBorder = (cs.getPropertyValue("--border") || "#1E3148").trim();

    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = "rgba(4, 8, 16, 0.88)";
    ctx.fillRect(0, 0, w, h);

    if (!score || !(score.notes || []).length) {
      ctx.fillStyle = cMuted;
      ctx.font = "11px Segoe UI";
      ctx.textAlign = "center";
      ctx.fillText("Escolha um gênero e uma música acima", w / 2, h / 2 - 4);
      ctx.fillStyle = cAccent;
      ctx.fillText("Partitura / Tablatura ao vivo", w / 2, h / 2 + 14);
      ctx.textAlign = "left";
      return;
    }

    const playX = Math.round(w * 0.24);
    const pxPerBeat = 42;
    const visStart = currentBeat - playX / pxPerBeat - 0.5;
    const visEnd = currentBeat + (w - playX) / pxPerBeat + 0.5;
    const padTop = 24;
    const padBot = 22;
    const areaH = h - padTop - padBot;

    // Staff / 6-string lines
    if (viewMode === "tab") {
      for (let s = 1; s <= 6; s++) {
        const y = padTop + ((s - 1) / 5) * areaH;
        ctx.strokeStyle = cBorder;
        ctx.lineWidth = s >= 4 ? 1.3 : 0.9;
        ctx.beginPath();
        ctx.moveTo(0, y);
        ctx.lineTo(w, y);
        ctx.stroke();
        ctx.fillStyle = cMuted;
        ctx.font = "9px monospace";
        ctx.fillText(["e", "B", "G", "D", "A", "E"][s - 1], 4, y - 3);
      }
    } else {
      // Piano-roll pitch grid
      for (let i = 0; i <= 4; i++) {
        const y = padTop + (i / 4) * areaH;
        ctx.strokeStyle = "rgba(255,255,255,0.06)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(0, y);
        ctx.lineTo(w, y);
        ctx.stroke();
      }
    }

    // Measure bars
    const measures = score.measures || [];
    for (let i = 0; i < measures.length; i++) {
      const mb = measures[i].start_beat;
      if (mb < visStart || mb > visEnd) continue;
      const x = playX + (mb - currentBeat) * pxPerBeat;
      ctx.strokeStyle = "rgba(255,255,255,0.14)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x, padTop - 4);
      ctx.lineTo(x, h - padBot + 4);
      ctx.stroke();
      ctx.fillStyle = cMuted;
      ctx.font = "9px monospace";
      ctx.fillText(String(i + 1), x + 3, padTop - 8);
    }

    // Compute visible note pitch range for piano-roll
    const minM = 36;
    const maxM = 84;
    const notes = score.notes || [];
    let activeDotX = playX;
    let activeDotY = padTop + areaH * 0.5;
    let hasActiveDot = false;

    for (let i = 0; i < notes.length; i++) {
      const n = notes[i];
      if (n.t + n.d < visStart) continue;
      if (n.t > visEnd) break;
      if (!noteMatchesTrack(n)) continue;
      const x = playX + (n.t - currentBeat) * pxPerBeat;
      const nw = Math.max(12, n.d * pxPerBeat - 2);
      const y =
        viewMode === "tab"
          ? padTop + ((Math.max(1, Math.min(6, n.s)) - 1) / 5) * areaH
          : padTop + (1 - Math.max(0, Math.min(1, (n.m - minM) / (maxM - minM)))) * areaH;
      const isActive = currentBeat >= n.t - 0.04 && currentBeat <= n.t + Math.max(0.18, n.d * 0.85);
      const col = TRACK_COLORS[n.tr % TRACK_COLORS.length];

      if (isActive) {
        activeDotX = playX;
        activeDotY = y;
        hasActiveDot = true;
      }

      if (viewMode === "tab") {
        // Duration ribbon
        ctx.fillStyle = isActive ? cEm : "rgba(0, 229, 255, 0.16)";
        ctx.fillRect(x, y - 6, nw, 12);
        // Fret pill
        ctx.beginPath();
        ctx.arc(x + 7, y, isActive ? 8.5 : 7, 0, Math.PI * 2);
        ctx.fillStyle = isActive ? cEm : "#0C182B";
        ctx.fill();
        ctx.lineWidth = isActive ? 2 : 1.1;
        ctx.strokeStyle = isActive ? "#FFFFFF" : col;
        ctx.stroke();
        ctx.fillStyle = isActive ? "#05080F" : "#ECF6FF";
        ctx.font = "bold 9px monospace";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(String(n.f), x + 7, y + 0.5);
      } else {
        ctx.fillStyle = isActive ? cEm : col;
        ctx.globalAlpha = isActive ? 1 : 0.72;
        ctx.fillRect(x, y - 4, nw, 8);
        ctx.globalAlpha = 1;
      }
    }
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";

    // Playhead laser line
    ctx.strokeStyle = cEm;
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    ctx.moveTo(playX, padTop - 6);
    ctx.lineTo(playX, h - padBot + 6);
    ctx.stroke();

    // Jumping live cursor orb that hops to active notes!
    if (hasActiveDot) {
      const glow = ctx.createRadialGradient(activeDotX, activeDotY, 1, activeDotX, activeDotY, 14);
      glow.addColorStop(0, "rgba(255,255,255,0.95)");
      glow.addColorStop(0.45, cEm);
      glow.addColorStop(1, "rgba(0,255,136,0)");
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(activeDotX, activeDotY, 14, 0, Math.PI * 2);
      ctx.fill();
    }

    // Bottom status line (live note name + BPM)
    const noteLabel = lastActiveNote ? `${midiToName(lastActiveNote.m)} · C${lastActiveNote.s} T${lastActiveNote.f}` : "—";
    ctx.fillStyle = cAccent;
    ctx.font = "10px monospace";
    ctx.fillText(`♪ ${noteLabel}`, 6, h - 6);
    ctx.textAlign = "right";
    ctx.fillStyle = cMuted;
    const effBpm = Math.round((score.bpm || 120) * speed);
    ctx.fillText(`${effBpm} BPM (${speed.toFixed(2)}x)`, w - 6, h - 6);
    ctx.textAlign = "left";

    if (playing && !paused) {
      rafId = requestAnimationFrame(drawScoreCanvas);
    }
  }

  function startLoop() {
    if (schedTimer) clearInterval(schedTimer);
    schedTimer = setInterval(schedulerTick, 25);
    if (rafId) cancelAnimationFrame(rafId);
    rafId = requestAnimationFrame(drawScoreCanvas);
  }

  function loadScore(scoreData, autoPlay) {
    stop();
    mode = "score";
    audioMeta = null;
    score = scoreData && scoreData.ok ? scoreData : null;
    currentBeat = 0;
    nextNoteIdx = 0;
    lastActiveNote = null;
    activePulses = [];
    selectedTrack = "all";
    drawScoreCanvas();
    emitState();
    if (autoPlay && score) play();
  }

  function loadAudio(meta, autoPlay) {
    stop();
    mode = "audio";
    score = null;
    audioMeta = meta && meta.ok && meta.audio_url ? meta : null;
    if (!audioMeta) {
      drawScoreCanvas();
      emitState();
      return;
    }
    const el = ensureAudioElement();
    wireAudioElementGraph();
    el.src = audioMeta.audio_url;
    el.playbackRate = speed;
    if (!usingWebAudioGain) {
      el.volume = Math.max(0, Math.min(1, volume));
    } else if (masterGain && audioCtx) {
      masterGain.gain.setTargetAtTime(volume, audioCtx.currentTime, 0.02);
    }
    drawScoreCanvas();
    emitState();
    if (autoPlay) play();
  }

  function startAudioPoll() {
    if (audioPollTimer) clearInterval(audioPollTimer);
    audioPollTimer = setInterval(() => {
      if (mode === "audio" && playing && !paused) emitState();
    }, 150);
  }

  function play() {
    if (mode === "audio") {
      if (!audioMeta) return;
      const el = ensureAudioElement();
      wireAudioElementGraph();
      el.playbackRate = speed;
      playing = true;
      paused = false;
      el.play().catch(() => {});
      startAudioPoll();
      if (rafId) cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(drawScoreCanvas);
      emitState();
      return;
    }
    if (!score) return;
    ensureAudio();
    if (paused) {
      paused = false;
      playing = true;
      lastTickMs = performance.now();
      startLoop();
      emitState();
      return;
    }
    playing = true;
    paused = false;
    lastTickMs = performance.now();
    // Rewind nextNoteIdx to currentBeat
    const notes = score.notes || [];
    nextNoteIdx = 0;
    while (nextNoteIdx < notes.length && notes[nextNoteIdx].t < currentBeat) nextNoteIdx++;
    startLoop();
    emitState();
  }

  function pause() {
    if (!playing) return;
    paused = true;
    if (mode === "audio" && audioEl) {
      try { audioEl.pause(); } catch (_) {}
    }
    if (schedTimer) { clearInterval(schedTimer); schedTimer = null; }
    if (audioPollTimer) { clearInterval(audioPollTimer); audioPollTimer = null; }
    if (rafId) { cancelAnimationFrame(rafId); rafId = null; }
    drawScoreCanvas();
    emitState();
  }

  function togglePlayPause() {
    if (playing && !paused) pause();
    else play();
  }

  function stop() {
    playing = false;
    paused = false;
    currentBeat = 0;
    nextNoteIdx = 0;
    lastActiveNote = null;
    if (audioEl) {
      try { audioEl.pause(); audioEl.currentTime = 0; } catch (_) {}
    }
    if (schedTimer) { clearInterval(schedTimer); schedTimer = null; }
    if (audioPollTimer) { clearInterval(audioPollTimer); audioPollTimer = null; }
    if (rafId) { cancelAnimationFrame(rafId); rafId = null; }
    drawScoreCanvas();
    emitState();
  }

  function seekRatio(ratio) {
    const r = Math.max(0, Math.min(1, Number(ratio) || 0));
    if (mode === "audio" && audioEl && isFinite(audioEl.duration) && audioEl.duration > 0) {
      audioEl.currentTime = r * audioEl.duration;
      drawScoreCanvas();
      emitState();
      return;
    }
    if (!score) return;
    currentBeat = r * (score.total_beats || 4);
    const notes = score.notes || [];
    nextNoteIdx = 0;
    while (nextNoteIdx < notes.length && notes[nextNoteIdx].t < currentBeat) nextNoteIdx++;
    drawScoreCanvas();
    emitState();
  }

  function setVolume(v) {
    volume = Math.max(0, Math.min(1, Number(v)));
    try { localStorage.setItem("jt_music_vol", String(volume)); } catch (_) {}
    if (masterGain && audioCtx) masterGain.gain.setTargetAtTime(volume, audioCtx.currentTime, 0.02);
    if (audioEl && !usingWebAudioGain) audioEl.volume = volume;
    emitState();
  }

  function setSpeed(s) {
    speed = Math.max(0.25, Math.min(2.0, Number(s) || 1.0));
    try { localStorage.setItem("jt_music_spd", String(speed)); } catch (_) {}
    if (audioEl) audioEl.playbackRate = speed;
    drawScoreCanvas();
    emitState();
  }

  function setViewMode(m) {
    viewMode = m === "notes" ? "notes" : "tab";
    try { localStorage.setItem("jt_music_view", viewMode); } catch (_) {}
    drawScoreCanvas();
    emitState();
  }

  function setTrack(tr) {
    selectedTrack = tr === "all" ? "all" : Number(tr);
    drawScoreCanvas();
    emitState();
  }

  global.JarvisMusicPlayer = {
    loadScore,
    loadAudio,
    play,
    pause,
    togglePlayPause,
    stop,
    seekRatio,
    setVolume,
    setSpeed,
    setViewMode,
    setTrack,
    redraw: drawScoreCanvas,
    setCallbacks(cbs) {
      if (cbs && cbs.onStateChange) onStateChange = cbs.onStateChange;
      if (cbs && cbs.onTrackEnd) onTrackEnd = cbs.onTrackEnd;
    },
    getState() {
      const isAudio = mode === "audio" && !!audioMeta;
      return {
        mode,
        playing,
        paused,
        volume,
        speed,
        viewMode,
        selectedTrack,
        currentBeat: isAudio && audioEl ? (audioEl.currentTime || 0) : currentBeat,
        totalBeats: isAudio && audioEl && isFinite(audioEl.duration) ? (audioEl.duration || 0) : (score ? score.total_beats : 0),
        title: isAudio ? audioMeta.title : (score ? score.title : ""),
        tracks: score ? score.tracks : [],
      };
    },
  };
})(window);
