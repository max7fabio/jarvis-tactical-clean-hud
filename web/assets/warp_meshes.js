/* MAXFABIO BAÉRE // 9-MODE SPACE & LIGHT-SPEED WARP MESH ENGINE
 * Shared between JARVIS Tactical Clean HUD (index.html) and Guia de Plugins (GUIA_PLUGINS_JARVIS.html).
 * Automatically syncs selection across tabs via localStorage and pauses cleanly in Gaming Mode / 3D Mode.
 */
(function (global) {
  const STORAGE_KEY = "maxfabio_warp_mesh_v1";

  const PRESETS = [
    { id: "hyperspace",    icon: "⚡", name: "VELOCIDADE DA LUZ",   desc: "Grade 3D + rastros de hiperspaço", name_en: "LIGHT SPEED",     desc_en: "3D grid + hyperspace light trails" },
    { id: "starfield",     icon: "🌌", name: "VIAGEM ESTELAR 3D",   desc: "Estrelas em dobra espacial", name_en: "STARFIELD WARP 3D", desc_en: "Stars streaking in warp drive" },
    { id: "wormhole",      icon: "🌀", name: "TÚNEL QUÂNTICO",      desc: "Anéis 3D de buraco de minhoca", name_en: "QUANTUM TUNNEL",   desc_en: "3D wormhole rings" },
    { id: "hexwarp",       icon: "⬡",  name: "COLMEIA HEX WARP",    desc: "Túnel hexagonal futurista", name_en: "HEX WARP HIVE",    desc_en: "Futuristic hexagonal tunnel" },
    { id: "tron",          icon: "💠", name: "HORIZONTE TRON",      desc: "Autoestrada cyber + sol neon", name_en: "TRON HORIZON",     desc_en: "Cyber highway + neon sun" },
    { id: "matrix",        icon: "🧬", name: "FLUXO NEURAL",        desc: "Cascata de dados e feixes", name_en: "NEURAL FLOW",      desc_en: "Data cascade and energy beams" },
    { id: "nebula",        icon: "🌠", name: "NEBULOSA CÓSMICA",    desc: "Poeira espacial + paralaxe 3D", name_en: "COSMIC NEBULA",    desc_en: "Space dust + 3D parallax" },
    { id: "radar",         icon: "📡", name: "MALHA ORBITAL",       desc: "Sonar polar 3D + satélites", name_en: "ORBITAL MESH",     desc_en: "3D polar sonar + satellites" },
    { id: "cosmic_neural", icon: "✨", name: "ESPAÇO PROFUNDO",     desc: "Fluxo contínuo de estrelas reais em profundidade cósmica", name_en: "DEEP SPACE",       desc_en: "Continuous real starfield in deep cosmos" },
  ];

  let externalPaused = false;
  function setExternalPause(flag) {
    externalPaused = !!flag;
  }
  function isExternalPaused() {
    return externalPaused;
  }

  let currentPreset = "hyperspace";
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved && PRESETS.some((p) => p.id === saved)) currentPreset = saved;
  } catch (_) {}

  const listeners = new Set();

  function notify() {
    listeners.forEach((fn) => {
      try { fn(currentPreset); } catch (_) {}
    });
  }

  function setPreset(id) {
    if (!PRESETS.some((p) => p.id === id)) return;
    currentPreset = id;
    try { localStorage.setItem(STORAGE_KEY, id); } catch (_) {}
    notify();
  }

  function nextPreset() {
    const idx = PRESETS.findIndex((p) => p.id === currentPreset);
    const next = PRESETS[(idx + 1) % PRESETS.length];
    setPreset(next.id);
    return next;
  }

  function getPresetObj() {
    return PRESETS.find((p) => p.id === currentPreset) || PRESETS[0];
  }

  global.addEventListener("storage", (ev) => {
    if (ev.key === STORAGE_KEY && ev.newValue && PRESETS.some((p) => p.id === ev.newValue)) {
      currentPreset = ev.newValue;
      notify();
    }
  });

  function mount(canvasId, opts) {
    const canvas = typeof canvasId === "string" ? document.getElementById(canvasId) : canvasId;
    if (!canvas) return null;
    const ctx = canvas.getContext("2d");
    const getState = (opts && opts.getState) || (() => ({ speed: 1.0, tint: "cyan", paused: false }));

    let W = 0, H = 0, dpr = 1;
    const resize = () => {
      dpr = Math.min(global.devicePixelRatio || 1, 1.5);
      W = global.innerWidth;
      H = global.innerHeight;
      canvas.width = Math.floor(W * dpr);
      canvas.height = Math.floor(H * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    resize();
    global.addEventListener("resize", resize);

    // ── Shared particle pools ─────────────────────────────────────────────
    const stars = [];
    const resetStar = (s, randZ) => {
      const ang = Math.random() * Math.PI * 2;
      const spread = 0.08 + Math.random() * 1.25;
      s.dx = Math.cos(ang) * spread;
      s.dy = Math.sin(ang) * spread * 0.78;
      s.z = randZ ? (0.06 + Math.random() * 0.94) : (0.82 + Math.random() * 0.22);
      s.spd = 0.012 + Math.random() * 0.022;
      s.hue = Math.random();
      return s;
    };
    for (let i = 0; i < 165; i++) stars.push(resetStar({}, true));

    // Matrix neural streams
    const streams = [];
    for (let i = 0; i < 46; i++) {
      streams.push({
        xFrac: (i + 0.5) / 46,
        y: Math.random(),
        len: 0.12 + Math.random() * 0.24,
        spd: 0.0055 + Math.random() * 0.011,
        green: Math.random() < 0.52,
      });
    }

    // Nebula cloud orbs
    const clouds = [];
    for (let i = 0; i < 9; i++) {
      clouds.push({
        x: Math.random(),
        y: Math.random(),
        r: 180 + Math.random() * 240,
        vx: (Math.random() - 0.5) * 0.00055,
        vy: (Math.random() - 0.5) * 0.00035,
        kind: i % 3,
      });
    }

    // Orbital radar blips
    const blips = [];
    for (let i = 0; i < 28; i++) {
      blips.push({
        ang: Math.random() * Math.PI * 2,
        rad: 0.14 + Math.random() * 0.78,
        spd: (0.002 + Math.random() * 0.006) * (Math.random() < 0.5 ? 1 : -1),
        green: Math.random() < 0.45,
      });
    }

    // Pure deep-space realistic starflow pool (3 parallax depth layers)
    const deepStars = [];
    for (let i = 0; i < 260; i++) {
      const layer = i < 150 ? 0 : (i < 230 ? 1 : 2); // far dust, mid stars, few bright near stars
      deepStars.push({
        x: Math.random(),
        y: Math.random(),
        z: 0.15 + Math.random() * 0.85,
        layer,
        r: layer === 0 ? (0.45 + Math.random() * 0.65) : (layer === 1 ? (0.8 + Math.random() * 0.9) : (1.35 + Math.random() * 1.15)),
        tw: Math.random() * Math.PI * 2,
        twSpd: 0.01 + Math.random() * 0.025,
        drift: layer === 0 ? 0.00018 : (layer === 1 ? 0.00042 : 0.00085),
        temp: i % 10, // realistic stellar color temperatures
      });
    }

    let phase = 0;
    let curSpeed = 1.0;
    const reducedMotion = global.matchMedia && global.matchMedia("(prefers-reduced-motion: reduce)").matches;

    function paletteFor(tint) {
      if (tint === "speaking") {
        return { p: "255, 138, 36", s: "0, 212, 255", g: "255, 178, 56" };
      }
      const palAttr = (document.body && document.body.getAttribute("data-palette")) || "default";
      const skin = (document.body && document.body.getAttribute("data-skin")) || "doom_argent";
      const theme = palAttr !== "default" ? palAttr : skin;
      if (theme === "slayer_inferno") {
        return { p: "255, 106, 0", s: "255, 46, 46", g: "255, 204, 51" };
      }
      if (theme === "stark_lvi") {
        return { p: "0, 229, 255", s: "255, 210, 90", g: "56, 189, 248" };
      }
      if (theme === "cyberpunk") {
        return { p: "255, 46, 245", s: "0, 240, 255", g: "252, 238, 10" };
      }
      if (theme === "matrix_phantom") {
        return { p: "0, 255, 65", s: "57, 255, 20", g: "34, 197, 94" };
      }
      if (theme === "crt_broadcast") {
        return { p: "255, 176, 0", s: "51, 255, 102", g: "255, 231, 179" };
      }
      if (theme === "blueprint_cad") {
        return { p: "125, 211, 252", s: "56, 189, 248", g: "235, 247, 255" };
      }
      if (theme === "orbital_telemetry") {
        return { p: "0, 245, 212", s: "56, 189, 248", g: "255, 178, 63" };
      }
      if (tint === "listening") {
        return { p: "0, 255, 136", s: "0, 229, 255", g: "56, 189, 248" };
      }
      if (tint === "muted") {
        return { p: "56, 189, 248", s: "100, 140, 190", g: "56, 189, 248" };
      }
      return { p: "0, 229, 255", s: "0, 255, 136", g: "56, 189, 248" };
    }

    function drawHyperspace(pal, spd) {
      const vx = W * 0.5, vy = H * 0.48;
      const maxR = Math.hypot(W, H) * 0.65;
      const glow = ctx.createRadialGradient(vx, vy, 8, vx, vy, maxR * 0.6);
      glow.addColorStop(0, `rgba(${pal.p}, 0.14)`);
      glow.addColorStop(0.5, `rgba(${pal.g}, 0.05)`);
      glow.addColorStop(1, "rgba(5, 8, 15, 0)");
      ctx.fillStyle = glow;
      ctx.fillRect(0, 0, W, H);

      const rays = 18;
      ctx.lineWidth = 1;
      for (let i = -rays; i <= rays; i++) {
        const ratio = i / rays;
        const spreadX = vx + ratio * W * 1.48;
        const alpha = Math.max(0.05, 0.24 - Math.abs(ratio) * 0.15);
        ctx.strokeStyle = i % 3 === 0 ? `rgba(${pal.s}, ${(alpha * 0.9).toFixed(3)})` : `rgba(${pal.p}, ${alpha.toFixed(3)})`;
        ctx.beginPath(); ctx.moveTo(vx, vy); ctx.lineTo(spreadX, H + 12); ctx.stroke();
        ctx.strokeStyle = `rgba(${pal.g}, ${(alpha * 0.52).toFixed(3)})`;
        ctx.beginPath(); ctx.moveTo(vx, vy); ctx.lineTo(spreadX, -12); ctx.stroke();
      }

      const depthRows = 15;
      const gOff = (phase * 1.1) % 1;
      for (let r = 0; r < depthRows; r++) {
        const u = (r + gOff) / depthRows;
        const d = Math.pow(u, 2.3);
        const yF = vy + d * (H - vy + 18);
        const yC = vy - d * (vy + 18);
        const a = Math.min(0.45, d * 0.48);
        ctx.lineWidth = 0.75 + d * 1.15;
        ctx.strokeStyle = r % 3 === 0 ? `rgba(${pal.s}, ${(a * 0.9).toFixed(3)})` : `rgba(${pal.p}, ${a.toFixed(3)})`;
        ctx.beginPath(); ctx.moveTo(0, yF); ctx.lineTo(W, yF); ctx.stroke();
        ctx.strokeStyle = `rgba(${pal.g}, ${(a * 0.44).toFixed(3)})`;
        ctx.beginPath(); ctx.moveTo(0, yC); ctx.lineTo(W, yC); ctx.stroke();
      }

      for (let i = 0; i < 92; i++) {
        const s = stars[i];
        const prevZ = s.z;
        s.z -= s.spd * spd * 1.15;
        if (s.z <= 0.04) { resetStar(s, false); continue; }
        const x1 = vx + (s.dx / prevZ) * (W * 0.36);
        const y1 = vy + (s.dy / prevZ) * (H * 0.36);
        const x2 = vx + (s.dx / s.z) * (W * 0.36);
        const y2 = vy + (s.dy / s.z) * (H * 0.36);
        if (x2 < -80 || x2 > W + 80 || y2 < -80 || y2 > H + 80) { resetStar(s, false); continue; }
        const prox = Math.max(0, Math.min(1, 1 - s.z));
        ctx.lineWidth = 0.9 + prox * 2.1;
        ctx.strokeStyle = s.hue < 0.38 ? `rgba(${pal.s}, ${(0.18 + prox * 0.68).toFixed(2)})` : `rgba(${pal.p}, ${(0.18 + prox * 0.68).toFixed(2)})`;
        ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
      }
    }

    function drawStarfield(pal, spd) {
      const vx = W * 0.5, vy = H * 0.48;
      const bg = ctx.createRadialGradient(vx, vy, 12, vx, vy, Math.max(W, H) * 0.62);
      bg.addColorStop(0, `rgba(${pal.g}, 0.13)`);
      bg.addColorStop(0.5, "rgba(6, 18, 42, 0.06)");
      bg.addColorStop(1, "rgba(3, 6, 12, 0)");
      ctx.fillStyle = bg;
      ctx.fillRect(0, 0, W, H);

      for (let i = 0; i < stars.length; i++) {
        const s = stars[i];
        const prevZ = s.z;
        s.z -= s.spd * spd * 1.45;
        if (s.z <= 0.03) { resetStar(s, false); continue; }
        const tailZ = Math.min(1.0, prevZ + s.spd * spd * 2.8);
        const x1 = vx + (s.dx / tailZ) * (W * 0.44);
        const y1 = vy + (s.dy / tailZ) * (H * 0.44);
        const x2 = vx + (s.dx / s.z) * (W * 0.44);
        const y2 = vy + (s.dy / s.z) * (H * 0.44);
        if (x2 < -90 || x2 > W + 90 || y2 < -90 || y2 > H + 90) { resetStar(s, false); continue; }
        const prox = Math.max(0, Math.min(1, 1 - s.z));
        const col = s.hue < 0.25 ? pal.s : s.hue < 0.65 ? pal.p : "226, 245, 255";
        ctx.lineWidth = 0.8 + prox * 2.6;
        ctx.strokeStyle = `rgba(${col}, ${(0.20 + prox * 0.78).toFixed(2)})`;
        ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
        if (prox > 0.55) {
          ctx.fillStyle = `rgba(255, 255, 255, ${(prox * 0.85).toFixed(2)})`;
          ctx.beginPath(); ctx.arc(x2, y2, 1.1 + prox * 1.4, 0, Math.PI * 2); ctx.fill();
        }
      }
    }

    function drawWormhole(pal, spd) {
      const vx = W * 0.5, vy = H * 0.49;
      const maxR = Math.hypot(W, H) * 0.68;
      const rings = 18;
      const tOff = (phase * 1.15) % 1;

      // Radial tunnel ribs
      for (let i = 0; i < 20; i++) {
        const ang = (i / 20) * Math.PI * 2 + phase * 0.16;
        ctx.strokeStyle = i % 2 === 0 ? `rgba(${pal.p}, 0.18)` : `rgba(${pal.s}, 0.14)`;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(vx + Math.cos(ang) * 24, vy + Math.sin(ang) * 24);
        ctx.lineTo(vx + Math.cos(ang) * maxR, vy + Math.sin(ang) * maxR);
        ctx.stroke();
      }

      // Concentric rushing warp rings
      for (let r = 0; r < rings; r++) {
        const u = (r + tOff) / rings;
        const d = Math.pow(u, 2.35);
        const rad = 18 + d * maxR;
        const twist = phase * 0.5 + (1 - u) * 2.2;
        const ox = Math.cos(twist) * (1 - d) * 18;
        const oy = Math.sin(twist) * (1 - d) * 12;
        ctx.lineWidth = 0.8 + d * 2.6;
        ctx.strokeStyle = r % 3 === 0 ? `rgba(${pal.s}, ${(0.12 + d * 0.55).toFixed(2)})` : `rgba(${pal.p}, ${(0.12 + d * 0.58).toFixed(2)})`;
        ctx.beginPath();
        ctx.ellipse(vx + ox, vy + oy, rad * 1.14, rad * 0.86, 0, 0, Math.PI * 2);
        ctx.stroke();
      }
    }

    function drawHexWarp(pal, spd) {
      const vx = W * 0.5, vy = H * 0.49;
      const maxR = Math.hypot(W, H) * 0.72;
      const rings = 15;
      const tOff = (phase * 1.1) % 1;

      for (let r = 0; r < rings; r++) {
        const u = (r + tOff) / rings;
        const d = Math.pow(u, 2.25);
        const rad = 22 + d * maxR;
        const rot = phase * 0.25 + (1 - u) * 0.45;
        ctx.lineWidth = 0.8 + d * 2.4;
        ctx.strokeStyle = r % 2 === 0 ? `rgba(${pal.p}, ${(0.10 + d * 0.55).toFixed(2)})` : `rgba(${pal.s}, ${(0.10 + d * 0.52).toFixed(2)})`;
        ctx.beginPath();
        for (let k = 0; k <= 6; k++) {
          const a = rot + (k / 6) * Math.PI * 2;
          const px = vx + Math.cos(a) * rad * 1.18;
          const py = vy + Math.sin(a) * rad * 0.92;
          if (k === 0) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        }
        ctx.closePath();
        ctx.stroke();
      }
      // Corner connector beams
      for (let k = 0; k < 6; k++) {
        const a = phase * 0.25 + (k / 6) * Math.PI * 2;
        ctx.strokeStyle = `rgba(${pal.g}, 0.22)`;
        ctx.lineWidth = 1.1;
        ctx.beginPath();
        ctx.moveTo(vx + Math.cos(a) * 26, vy + Math.sin(a) * 22);
        ctx.lineTo(vx + Math.cos(a) * maxR * 1.18, vy + Math.sin(a) * maxR * 0.92);
        ctx.stroke();
      }
    }

    function drawTron(pal, spd) {
      const vx = W * 0.5, vy = H * 0.46;
      // Glowing synth horizon band
      const band = ctx.createLinearGradient(0, vy - 70, 0, vy + 90);
      band.addColorStop(0, "rgba(0,0,0,0)");
      band.addColorStop(0.48, `rgba(${pal.p}, 0.22)`);
      band.addColorStop(0.52, `rgba(${pal.s}, 0.26)`);
      band.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = band;
      ctx.fillRect(0, vy - 70, W, 160);

      // Horizon laser line
      ctx.strokeStyle = `rgba(${pal.s}, 0.65)`;
      ctx.lineWidth = 1.6;
      ctx.beginPath(); ctx.moveTo(0, vy); ctx.lineTo(W, vy); ctx.stroke();

      // Dense Tron speed highway
      const cols = 22;
      for (let i = -cols; i <= cols; i++) {
        const ratio = i / cols;
        const xBot = vx + ratio * W * 1.75;
        const a = Math.max(0.06, 0.34 - Math.abs(ratio) * 0.24);
        ctx.lineWidth = Math.abs(i) % 4 === 0 ? 1.5 : 0.9;
        ctx.strokeStyle = Math.abs(i) % 4 === 0 ? `rgba(${pal.s}, ${a.toFixed(2)})` : `rgba(${pal.p}, ${a.toFixed(2)})`;
        ctx.beginPath(); ctx.moveTo(vx + ratio * 120, vy); ctx.lineTo(xBot, H + 10); ctx.stroke();
      }
      const rows = 18;
      const gOff = (phase * 1.65) % 1;
      for (let r = 0; r < rows; r++) {
        const u = (r + gOff) / rows;
        const d = Math.pow(u, 2.5);
        const y = vy + d * (H - vy + 14);
        ctx.lineWidth = 0.8 + d * 1.8;
        ctx.strokeStyle = `rgba(${pal.p}, ${(0.12 + d * 0.58).toFixed(2)})`;
        ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke();
      }
    }

    function drawMatrix(pal, spd) {
      // Subtle cyber background mesh + fast streaming vertical neural data pulses
      ctx.strokeStyle = `rgba(${pal.g}, 0.08)`;
      ctx.lineWidth = 1;
      const step = 48;
      const yShift = (phase * 64) % step;
      for (let x = 0; x < W; x += step) {
        ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke();
      }
      for (let y = yShift; y < H; y += step) {
        ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke();
      }

      for (let i = 0; i < streams.length; i++) {
        const st = streams[i];
        st.y += st.spd * spd;
        if (st.y - st.len > 1.05) { st.y = -0.05; st.len = 0.10 + Math.random() * 0.25; }
        const x = st.xFrac * W;
        const yHead = st.y * H;
        const yTail = (st.y - st.len) * H;
        const col = st.green ? pal.s : pal.p;
        const grad = ctx.createLinearGradient(x, yTail, x, yHead);
        grad.addColorStop(0, `rgba(${col}, 0)`);
        grad.addColorStop(0.75, `rgba(${col}, 0.48)`);
        grad.addColorStop(1, `rgba(235, 255, 248, 0.92)`);
        ctx.strokeStyle = grad;
        ctx.lineWidth = 2.0;
        ctx.beginPath(); ctx.moveTo(x, yTail); ctx.lineTo(x, yHead); ctx.stroke();
        ctx.fillStyle = `rgba(${col}, 0.9)`;
        ctx.beginPath(); ctx.arc(x, yHead, 2.2, 0, Math.PI * 2); ctx.fill();
      }
    }

    function drawNebula(pal, spd) {
      for (let i = 0; i < clouds.length; i++) {
        const c = clouds[i];
        c.x = (c.x + c.vx * spd + 1.2) % 1.2;
        c.y = (c.y + c.vy * spd + 1.2) % 1.2;
        const cx = (c.x - 0.1) * W;
        const cy = (c.y - 0.1) * H;
        const col = c.kind === 0 ? pal.p : c.kind === 1 ? pal.s : pal.g;
        const g = ctx.createRadialGradient(cx, cy, 10, cx, cy, c.r);
        g.addColorStop(0, `rgba(${col}, 0.14)`);
        g.addColorStop(0.55, `rgba(${col}, 0.05)`);
        g.addColorStop(1, "rgba(5, 8, 15, 0)");
        ctx.fillStyle = g;
        ctx.beginPath(); ctx.arc(cx, cy, c.r, 0, Math.PI * 2); ctx.fill();
      }
      // Parallax star drift
      const vx = W * 0.5, vy = H * 0.48;
      for (let i = 0; i < 110; i++) {
        const s = stars[i];
        s.z -= s.spd * spd * 0.65;
        if (s.z <= 0.05) { resetStar(s, false); continue; }
        const x = vx + (s.dx / s.z) * (W * 0.42);
        const y = vy + (s.dy / s.z) * (H * 0.42);
        if (x < -40 || x > W + 40 || y < -40 || y > H + 40) { resetStar(s, false); continue; }
        const prox = Math.max(0, Math.min(1, 1 - s.z));
        ctx.fillStyle = s.hue < 0.35 ? `rgba(${pal.s}, ${(0.25 + prox * 0.7).toFixed(2)})` : `rgba(220, 245, 255, ${(0.22 + prox * 0.72).toFixed(2)})`;
        ctx.beginPath(); ctx.arc(x, y, 0.8 + prox * 2.1, 0, Math.PI * 2); ctx.fill();
      }
    }

    function drawRadar(pal, spd) {
      const cx = W * 0.5, cy = H * 0.49;
      const maxR = Math.hypot(W, H) * 0.58;
      // Polar rings
      for (let r = 1; r <= 7; r++) {
        const rad = (r / 7) * maxR;
        ctx.strokeStyle = r % 2 === 0 ? `rgba(${pal.p}, 0.22)` : `rgba(${pal.g}, 0.14)`;
        ctx.lineWidth = 1;
        ctx.beginPath(); ctx.arc(cx, cy, rad, 0, Math.PI * 2); ctx.stroke();
      }
      // Expanding pulse wave
      const pulseR = ((phase * 0.7) % 1) * maxR;
      ctx.strokeStyle = `rgba(${pal.s}, ${(0.55 * (1 - pulseR / maxR)).toFixed(2)})`;
      ctx.lineWidth = 2.2;
      ctx.beginPath(); ctx.arc(cx, cy, pulseR, 0, Math.PI * 2); ctx.stroke();

      // Rotating sweep wedge
      const sweep = phase * 1.4;
      for (let k = 0; k < 16; k++) {
        const a = sweep - k * 0.032;
        ctx.strokeStyle = `rgba(${pal.s}, ${((1 - k / 16) * 0.26).toFixed(3)})`;
        ctx.lineWidth = 2;
        ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx + Math.cos(a) * maxR, cy + Math.sin(a) * maxR); ctx.stroke();
      }
      // Orbiting satellites
      for (let i = 0; i < blips.length; i++) {
        const b = blips[i];
        b.ang += b.spd * spd;
        const px = cx + Math.cos(b.ang) * b.rad * maxR;
        const py = cy + Math.sin(b.ang) * b.rad * maxR;
        ctx.fillStyle = b.green ? `rgba(${pal.s}, 0.82)` : `rgba(${pal.p}, 0.82)`;
        ctx.beginPath(); ctx.arc(px, py, 2.2, 0, Math.PI * 2); ctx.fill();
      }
    }

    function drawCosmicNeural(pal, spd) {
      // Pure deep-space realistic starflow (no rings, no sun, no neural lines)
      const cx = W * 0.5, cy = H * 0.5;
      const bg = ctx.createRadialGradient(cx, cy, 10, cx, cy, Math.hypot(W, H) * 0.65);
      bg.addColorStop(0, "rgba(7, 11, 20, 0.90)");
      bg.addColorStop(0.55, "rgba(3, 6, 12, 0.95)");
      bg.addColorStop(1, "rgba(1, 2, 6, 0.98)");
      ctx.fillStyle = bg;
      ctx.fillRect(0, 0, W, H);

      for (let i = 0; i < deepStars.length; i++) {
        const st = deepStars[i];
        // Calm forward + subtle lateral drift through deep space
        st.z -= st.drift * spd * 1.65;
        if (st.z <= 0.05) {
          st.z = 0.96 + Math.random() * 0.08;
          st.x = Math.random();
          st.y = Math.random();
        }
        st.tw += st.twSpd * spd;

        const invZ = 1 / Math.max(0.18, st.z);
        const px = cx + (st.x - 0.5) * W * (0.45 + invZ * 0.42);
        const py = cy + (st.y - 0.5) * H * (0.45 + invZ * 0.42);
        if (px < -10 || px > W + 10 || py < -10 || py > H + 10) continue;

        const depthFade = Math.min(1, (1 - st.z) * 1.9 + 0.15);
        const twinkle = 0.72 + 0.28 * Math.sin(st.tw);
        const alpha = Math.min(0.96, depthFade * twinkle * (st.layer === 2 ? 0.98 : st.layer === 1 ? 0.78 : 0.54));
        const rad = st.r * (0.65 + (1 - st.z) * 0.72);

        // Realistic stellar color temperatures
        let rgb = "255, 255, 255";
        if (st.temp <= 2) rgb = "202, 224, 255";      // blue-white
        else if (st.temp <= 6) rgb = "244, 248, 255"; // pure white
        else if (st.temp <= 8) rgb = "255, 244, 224"; // soft cream
        else rgb = "255, 224, 178";                   // pale gold

        // Subtle soft glow + delicate diffraction cross on closest bright stars
        if (st.layer === 2 && rad > 1.7) {
          const glowR = rad * 4.2;
          const g = ctx.createRadialGradient(px, py, 0, px, py, glowR);
          g.addColorStop(0, `rgba(${rgb}, ${(alpha * 0.45).toFixed(3)})`);
          g.addColorStop(1, `rgba(${rgb}, 0)`);
          ctx.fillStyle = g;
          ctx.beginPath(); ctx.arc(px, py, glowR, 0, Math.PI * 2); ctx.fill();

          if (alpha > 0.65) {
            ctx.strokeStyle = `rgba(${rgb}, ${(alpha * 0.28).toFixed(3)})`;
            ctx.lineWidth = 0.7;
            const fl = rad * 4.4;
            ctx.beginPath();
            ctx.moveTo(px - fl, py); ctx.lineTo(px + fl, py);
            ctx.moveTo(px, py - fl); ctx.lineTo(px, py + fl);
            ctx.stroke();
          }
        }

        ctx.fillStyle = `rgba(${rgb}, ${alpha.toFixed(3)})`;
        ctx.beginPath(); ctx.arc(px, py, rad, 0, Math.PI * 2); ctx.fill();
      }
    }

    function frame() {
      const st = getState() || {};
      if (!document.hidden && !st.paused && !externalPaused && !reducedMotion) {
        const target = Math.max(0.4, Number(st.speed || 1.0));
        curSpeed += (target - curSpeed) * 0.07;
        phase += 0.015 * curSpeed;
        ctx.clearRect(0, 0, W, H);
        const pal = paletteFor(st.tint || "cyan");

        if (currentPreset === "starfield") drawStarfield(pal, curSpeed);
        else if (currentPreset === "wormhole") drawWormhole(pal, curSpeed);
        else if (currentPreset === "hexwarp") drawHexWarp(pal, curSpeed);
        else if (currentPreset === "tron") drawTron(pal, curSpeed);
        else if (currentPreset === "matrix") drawMatrix(pal, curSpeed);
        else if (currentPreset === "nebula") drawNebula(pal, curSpeed);
        else if (currentPreset === "radar") drawRadar(pal, curSpeed);
        else if (currentPreset === "cosmic_neural") drawCosmicNeural(pal, curSpeed);
        else drawHyperspace(pal, curSpeed);
      }
      global.requestAnimationFrame(frame);
    }
    global.requestAnimationFrame(frame);

    return {
      onChange(fn) { listeners.add(fn); fn(currentPreset); },
    };
  }

  global.MaxFabioWarpMesh = {
    PRESETS,
    mount,
    setPreset,
    nextPreset,
    getPreset: () => currentPreset,
    getPresetObj,
    setExternalPause,
    isExternalPaused,
    onChange(fn) { listeners.add(fn); fn(currentPreset); },
  };
  global.WarpMeshes = global.MaxFabioWarpMesh;
})(window);
