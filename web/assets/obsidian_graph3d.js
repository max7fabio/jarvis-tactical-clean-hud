/* ============================================================================
   JARVIS TACTICAL CLEAN HUD // OBSIDIAN REAL 3D WEBGL ENGINE (Three.js + OrbitControls)
   - 100% offline via /assets/vendor/three/
   - MODO 1 (NEURAL 3D): Grafo force-directed real em X, Y e Z com arestas 3D
     para hierarquia, [[wikilinks]] e #tags compartilhadas.
   - MODO 2 (ORBITAL 3D): Sistema Solar 3D com Sol central único (raiz do Vault),
     Planetas (pastas L1), Subplanetas (L2..L5) e Luas (arquivos), trilhas
     orbitais 3D visíveis e rotação bem lenta e pausável.
   - Câmera estilo AutoCAD: Esq = Girar 360°, Dir/Meio = Pan, Scroll = Zoom,
     F = Reframe, R = Reset, Backspace = Pai, Space = Pausar/Retomar.
   ============================================================================ */
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

if (typeof window !== "undefined") {
  window.THREE = THREE;
}

const BRANCH_PALETTES = [
  { planet: 0x38bdf8, moon: 0x93c5fd, css: "#38BDF8" },
  { planet: 0x00ff88, moon: 0x86efac, css: "#00FF88" },
  { planet: 0xff5ef5, moon: 0xf9a8d4, css: "#FF5EF5" },
  { planet: 0xfbbf24, moon: 0xfde68a, css: "#FBBF24" },
  { planet: 0x00e5ff, moon: 0xbae6fd, css: "#00E5FF" },
  { planet: 0xa78bfa, moon: 0xddd6fe, css: "#A78BFA" },
  { planet: 0xfb7185, moon: 0xfecdd3, css: "#FB7185" },
  { planet: 0x2dd4bf, moon: 0x99f6e4, css: "#2DD4BF" },
];

const _tmpV = new THREE.Vector3();
const _tmpColor = new THREE.Color();
const _accentColor = new THREE.Color("#00FF88");
const _tagColor = new THREE.Color("#D946EF");
const _orbitDimColor = new THREE.Color("#5CC8FF");
const _orbitHiColor = new THREE.Color("#F0F9FF");

const LIGHT_PRESETS = {
  neon: {
    label: "💡 NEON",
    exposure: 1.35,
    ambient: [0xdbeafe, 0.72],
    hemi: [0x38bdf8, 0x1e1b4b, 0.78],
    sunCore: [0xffd885, 3.6],
    key: [0x67e8f9, 1.05],
    rim: [0xe879f9, 0.95],
    headlamp: [0xbae6fd, 1.15],
    nebula: [0x0ea5e9, 0xa855f7, 0x00ff88],
    nebulaOp: 0.14,
  },
  solar: {
    label: "☀️ SOLAR",
    exposure: 1.45,
    ambient: [0xfffbeb, 0.78],
    hemi: [0xfde68a, 0x1e293b, 0.85],
    sunCore: [0xffb703, 5.2],
    key: [0xffdd99, 1.25],
    rim: [0xf97316, 0.95],
    headlamp: [0xfef3c7, 1.05],
    nebula: [0xf59e0b, 0xea580c, 0x38bdf8],
    nebulaOp: 0.15,
  },
  studio: {
    label: "💎 STUDIO",
    exposure: 1.55,
    ambient: [0xf8fafc, 1.15],
    hemi: [0xffffff, 0x334155, 1.15],
    sunCore: [0xfff1c1, 2.8],
    key: [0xffffff, 1.55],
    rim: [0x7dd3fc, 1.25],
    headlamp: [0xf0f9ff, 1.45],
    nebula: [0x38bdf8, 0x94a3b8, 0xe2e8f0],
    nebulaOp: 0.08,
  },
  cosmos: {
    label: "🌌 COSMOS",
    exposure: 1.40,
    ambient: [0xede9fe, 0.75],
    hemi: [0xc084fc, 0x0c4a6e, 0.88],
    sunCore: [0xfff0a5, 3.8],
    key: [0xa78bfa, 1.15],
    rim: [0x22d3ee, 1.25],
    headlamp: [0xd8b4fe, 1.10],
    nebula: [0x7c3aed, 0x06b6d4, 0xec4899],
    nebulaOp: 0.18,
  },
};
const LIGHT_ORDER = ["neon", "solar", "studio", "cosmos"];

const _starFlareTex = (() => {
  const c = document.createElement("canvas");
  c.width = 256;
  c.height = 256;
  const ctx = c.getContext("2d");
  ctx.translate(128, 128);
  const g = ctx.createRadialGradient(0, 0, 2, 0, 0, 120);
  g.addColorStop(0.0, "rgba(255, 255, 235, 0.95)");
  g.addColorStop(0.18, "rgba(255, 210, 95, 0.45)");
  g.addColorStop(1.0, "rgba(255, 160, 0, 0.0)");
  ctx.fillStyle = g;
  ctx.beginPath(); ctx.arc(0, 0, 120, 0, Math.PI * 2); ctx.fill();
  // 6 soft diffraction spikes
  for (let i = 0; i < 6; i++) {
    ctx.save();
    ctx.rotate((i * Math.PI) / 3);
    const sg = ctx.createLinearGradient(-124, 0, 124, 0);
    sg.addColorStop(0.0, "rgba(255, 230, 140, 0.0)");
    sg.addColorStop(0.5, i % 2 === 0 ? "rgba(255, 248, 210, 0.55)" : "rgba(255, 215, 120, 0.30)");
    sg.addColorStop(1.0, "rgba(255, 230, 140, 0.0)");
    ctx.fillStyle = sg;
    ctx.fillRect(-124, -2.5, 248, 5);
    ctx.restore();
  }
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
})();

const _nebulaTex = (() => {
  const c = document.createElement("canvas");
  c.width = 256;
  c.height = 256;
  const ctx = c.getContext("2d");
  const g = ctx.createRadialGradient(128, 128, 8, 128, 128, 128);
  g.addColorStop(0.0, "rgba(255, 255, 255, 0.65)");
  g.addColorStop(0.42, "rgba(255, 255, 255, 0.22)");
  g.addColorStop(0.75, "rgba(255, 255, 255, 0.06)");
  g.addColorStop(1.0, "rgba(255, 255, 255, 0.0)");
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 256, 256);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
})();
const _sunGlowTex = (() => {
  const c = document.createElement("canvas");
  c.width = 128;
  c.height = 128;
  const ctx = c.getContext("2d");
  const g = ctx.createRadialGradient(64, 64, 4, 64, 64, 64);
  g.addColorStop(0.0, "rgba(255, 248, 200, 1.0)");
  g.addColorStop(0.22, "rgba(255, 196, 61, 0.85)");
  g.addColorStop(0.55, "rgba(255, 130, 0, 0.25)");
  g.addColorStop(1.0, "rgba(255, 100, 0, 0.0)");
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 128, 128);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
})();

const _nodeGlowTex = (() => {
  const c = document.createElement("canvas");
  c.width = 64;
  c.height = 64;
  const ctx = c.getContext("2d");
  const g = ctx.createRadialGradient(32, 32, 2, 32, 32, 32);
  g.addColorStop(0.0, "rgba(255, 255, 255, 0.95)");
  g.addColorStop(0.35, "rgba(180, 230, 255, 0.35)");
  g.addColorStop(1.0, "rgba(0, 0, 0, 0.0)");
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 64, 64);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
})();

function el(id) {
  return document.getElementById(id);
}

function hashAngle(str) {
  let h = 2166136261;
  const s = String(str || "");
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return ((h >>> 0) % 6283) / 1000;
}

function makeCirclePoints(radius, segments) {
  const pts = [];
  for (let i = 0; i < segments; i++) {
    const a = (i / segments) * Math.PI * 2;
    pts.push(new THREE.Vector3(Math.cos(a) * radius, 0, Math.sin(a) * radius));
  }
  return pts;
}

function disposeObject3D(obj) {
  if (!obj) return;
  obj.traverse((child) => {
    if (child.geometry && typeof child.geometry.dispose === "function") {
      child.geometry.dispose();
    }
    if (child.material) {
      if (Array.isArray(child.material)) {
        child.material.forEach((m) => m && typeof m.dispose === "function" && m.dispose());
      } else if (typeof child.material.dispose === "function") {
        child.material.dispose();
      }
    }
  });
}

function createObsidianGraph3D() {
  const s = {
    active: false,
    initialized: false,
    engine: "orbital", // "orbital" | "neural"
    solarLevel: "all", // "suns" | "planets" | "all"
    showWikilinks: true,
    showTags: true,
    orbitalPaused: false,
    autoRotate: true,
    speedMultiplier: 1.0,
    lightPreset: "neon",
    lightIntensity: 1.3,
    showPulses: true,
    graphFilter: "",

    graph: { nodes: [], edges: [], tag_edges: [], solar_nodes: [], solar_edges: [], backlinks: {} },
    bodies: {},
    parentMap: {},
    childrenMap: {},
    wikilinkAdj: {},
    tagAdj: {},
    branchColorMap: {},

    // Scene objects
    renderer: null,
    scene: null,
    camera: null,
    controls: null,
    labelCanvas: null,
    labelCtx: null,
    resizeObserver: null,
    wrapEl: null,
    rootGroup: null,
    orbitalGroup: null,
    neuralGroup: null,
    decorGroup: null,
    neuralAxes: null,
    eclipticGrid: null,

    // Interactive entities per mode
    meshMap: {}, // id -> THREE.Mesh
    pickables: [], // THREE.Mesh[]
    nodeGlowSprites: {}, // id -> Sprite
    orbitData: {}, // id -> { parentId, radius, speed, phase, tiltX, tiltZ, inclMat, localPos, worldPos, ring, isSub }
    orbitLineSegs: null,
    orbitLineEdges: [],
    orbitRings: [],
    neuralPos: {}, // id -> THREE.Vector3
    neuralEdges: [], // { source, target, kind }
    neuralLineSegs: null,
    bounds3D: { xRange: 0, yRange: 0, zRange: 0 },
    neuralRadius: 240,
    orbitalRadius: 260,
    baseFitDist: 420,
    lastZoomReported: -1,

    // Selection / camera animation
    selectedId: null,
    focusedId: null,
    hoveredId: null,
    lastTrackedPos: new THREE.Vector3(),
    hasTrackedPos: false,
    flyAnim: null, // { t0, dur, startPos, endPos, startTgt, endTgt }
    lastTime: 0,
    simTime: 0,
    rafId: 0,

    // Pointer tracking
    downX: 0,
    downY: 0,
    downBtn: -1,
    raycaster: new THREE.Raycaster(),
    pointerNdc: new THREE.Vector2(),
    projectedNodes: [], // for screen-space fallback picking & labels

    callbacks: {
      onSelect: null,
      onFocusChange: null,
      onOpenNote: null,
      onZoomChange: null,
      onOrbitStateChange: null,
      onLightStateChange: null,
    },
    lights: null,
    nebulaSprites: [],
    sunFlareSprite: null,
    sunGlowSprite: null,
    pulsePoints: null,
    pulseMeta: [],
    pulseEdgeList: [],
    clusterHighlightIds: new Set(),
    clusterHighlightUntil: 0,
    birthPulses: [],
    focusLightStrength: 0,
    width: 1280,
    height: 720,
    dpr: 1,
    viewOffsetKey: "",
    styleDirty: true,
  };

  function getAccentCss() {
    const rootStyle = getComputedStyle(document.documentElement);
    const bodyStyle = getComputedStyle(document.body);
    return (
      bodyStyle.getPropertyValue("--active-accent").trim()
      || rootStyle.getPropertyValue("--cyan").trim()
      || rootStyle.getPropertyValue("--emerald").trim()
      || "#00E5FF"
    );
  }

  function refreshAccentColor() {
    try {
      _accentColor.set(getAccentCss());
    } catch (_) {
      _accentColor.set("#00FF88");
    }
  }

  function isInside3DFrame(clientX, clientY) {
    if (document.body.classList.contains("obs-g3d-expanded")) return true;
    if (!s.wrapEl) return false;
    const r = s.wrapEl.getBoundingClientRect();
    return clientX >= r.left && clientX <= r.right && clientY >= r.top && clientY <= r.bottom;
  }

  function initRenderer() {
    if (s.initialized) return true;
    const cv = el("obs-graph-canvas");
    const lcv = el("obs-label-canvas");
    const wrap = el("obs-graph3d-wrap");
    if (!cv || !wrap) return false;

    s.wrapEl = wrap;
    s.labelCanvas = lcv;
    s.labelCtx = lcv ? lcv.getContext("2d") : null;

    const isExp = document.body.classList.contains("obs-g3d-expanded");
    const vw = Math.max(isExp ? 320 : 240, Math.round(wrap.clientWidth || (isExp ? window.innerWidth : 640) || 640));
    const vh = Math.max(isExp ? 240 : 180, Math.round(wrap.clientHeight || (isExp ? window.innerHeight : 320) || 320));
    s.width = vw;
    s.height = vh;
    s.dpr = Math.min(2, window.devicePixelRatio || 1);

    s.renderer = new THREE.WebGLRenderer({
      canvas: cv,
      antialias: true,
      alpha: true,
      powerPreference: "high-performance",
    });
    cv.style.width = "100%";
    cv.style.height = "100%";
    s.renderer.setPixelRatio(s.dpr);
    s.renderer.setSize(vw, vh, false);
    s.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    s.renderer.toneMappingExposure = 1.15;
    s.renderer.setClearColor(0x000000, 0);

    if (s.labelCanvas) {
      s.labelCanvas.width = Math.round(vw * s.dpr);
      s.labelCanvas.height = Math.round(vh * s.dpr);
    }

    s.scene = new THREE.Scene();
    s.camera = new THREE.PerspectiveCamera(48, vw / vh, 0.5, 6500);
    s.camera.position.set(220, 160, 340);
    updateViewportOffset(true);

    // Restrict wheel zoom strictly to #obs-graph3d-wrap (or fullscreen Expanded mode)
    // so scrolling outside the frame freely scrolls the page instead of zooming 3D!
    cv.addEventListener("wheel", (e) => {
      if (!s.active || !isInside3DFrame(e.clientX, e.clientY)) {
        e.stopImmediatePropagation();
      }
    }, { capture: true, passive: true });

    // AutoCAD-style OrbitControls
    s.controls = new OrbitControls(s.camera, s.renderer.domElement);
    s.controls.enableDamping = true;
    s.controls.dampingFactor = 0.08;
    s.controls.enableRotate = true;
    s.controls.enablePan = true;
    s.controls.enableZoom = true;
    s.controls.screenSpacePanning = true;
    s.controls.mouseButtons = {
      LEFT: THREE.MOUSE.ROTATE,
      MIDDLE: THREE.MOUSE.PAN,
      RIGHT: THREE.MOUSE.PAN,
    };
    s.controls.zoomSpeed = 1.25;
    s.controls.panSpeed = 0.95;
    s.controls.rotateSpeed = 0.78;
    s.controls.minDistance = 10;
    s.controls.maxDistance = 3800;
    s.controls.autoRotate = false;
    s.controls.autoRotateSpeed = 1.05 * s.speedMultiplier;

    // Cancel camera fly animation as soon as the user grabs the controls
    s.controls.addEventListener("start", () => {
      s.flyAnim = null;
    });

    // Cinematic 7-Light PBR Rig (real-time presets + headlamp + dynamic focus light)
    const ambient = new THREE.AmbientLight(0xdbeafe, 0.72);
    const hemi = new THREE.HemisphereLight(0x38bdf8, 0x1e1b4b, 0.78);
    const sunCore = new THREE.PointLight(0xffd885, 3.6, 2800, 0.32);
    sunCore.position.set(0, 0, 0);
    const key = new THREE.DirectionalLight(0x67e8f9, 1.05);
    key.position.set(260, 340, 240);
    const rim = new THREE.DirectionalLight(0xe879f9, 0.95);
    rim.position.set(-280, -140, -260);
    const headlamp = new THREE.PointLight(0xbae6fd, 1.15, 2200, 0.35);
    headlamp.position.copy(s.camera.position);
    const focusLight = new THREE.PointLight(0x00ff88, 0.0, 520, 0.45);
    s.lights = { ambient, hemi, sunCore, key, rim, headlamp, focusLight };
    s.scene.add(ambient, hemi, sunCore, key, rim, headlamp, focusLight);

    // 3 deep atmospheric nebula sprites (additive, zero external files)
    const nebPositions = [
      new THREE.Vector3(-420, 160, -680),
      new THREE.Vector3(460, -120, -640),
      new THREE.Vector3(40, 380, -760),
    ];
    s.nebulaSprites = nebPositions.map((np, idx) => {
      const mat = new THREE.SpriteMaterial({
        map: _nebulaTex,
        color: 0x0ea5e9,
        transparent: true,
        opacity: 0.14,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      });
      const sp = new THREE.Sprite(mat);
      sp.position.copy(np);
      sp.scale.set(920 + idx * 140, 620 + idx * 90, 1);
      s.scene.add(sp);
      return sp;
    });

    applyLightPreset();

    // Background stars come from the unified #warp-grid-canvas behind WebGL (all 9 meshes work in 3D!)

    // Reference decor groups
    s.decorGroup = new THREE.Group();
    s.scene.add(s.decorGroup);

    const grid = new THREE.PolarGridHelper(320, 12, 5, 64, 0x1e3a5f, 0x132743);
    grid.position.y = -2;
    grid.material.transparent = true;
    grid.material.opacity = 0.24;
    s.eclipticGrid = grid;
    s.decorGroup.add(grid);

    const axesGroup = new THREE.Group();
    const axisLen = 140;
    const makeAxis = (dir, col) => {
      const geo = new THREE.BufferGeometry().setFromPoints([
        dir.clone().multiplyScalar(-axisLen * 0.4),
        dir.clone().multiplyScalar(axisLen),
      ]);
      return new THREE.Line(geo, new THREE.LineBasicMaterial({ color: col, transparent: true, opacity: 0.28 }));
    };
    axesGroup.add(
      makeAxis(new THREE.Vector3(1, 0, 0), 0xff5577),
      makeAxis(new THREE.Vector3(0, 1, 0), 0x22ff88),
      makeAxis(new THREE.Vector3(0, 0, 1), 0x38bdf8)
    );
    s.neuralAxes = axesGroup;
    s.decorGroup.add(axesGroup);

    s.rootGroup = new THREE.Group();
    s.scene.add(s.rootGroup);

    bindEvents();
    s.resizeObserver = new ResizeObserver(() => resize());
    s.resizeObserver.observe(wrap);
    window.addEventListener("resize", () => resize());
    s.initialized = true;
    updateDecorVisibility();
    return true;
  }

  function updateViewportOffset(force) {
    if (!s.camera || !s.wrapEl) return;
    const key = `fit:${s.width}x${s.height}`;
    if (force || s.viewOffsetKey !== key) {
      s.camera.clearViewOffset();
      s.viewOffsetKey = key;
    }
  }

  function resize() {
    if (!s.renderer || !s.wrapEl || !s.camera) return;
    const isExp = document.body.classList.contains("obs-g3d-expanded");
    const vw = Math.max(isExp ? 320 : 240, Math.round(s.wrapEl.clientWidth || (isExp ? window.innerWidth : 640) || 640));
    const vh = Math.max(isExp ? 240 : 180, Math.round(s.wrapEl.clientHeight || (isExp ? window.innerHeight : 320) || 320));
    if (vw === s.width && vh === s.height) {
      updateViewportOffset(false);
      return;
    }
    s.width = vw;
    s.height = vh;
    s.dpr = Math.min(2, window.devicePixelRatio || 1);
    s.renderer.setPixelRatio(s.dpr);
    s.renderer.setSize(vw, vh, false);
    s.camera.aspect = vw / vh;
    s.viewOffsetKey = "";
    updateViewportOffset(true);
    s.camera.updateProjectionMatrix();
    if (s.labelCanvas) {
      s.labelCanvas.width = Math.round(vw * s.dpr);
      s.labelCanvas.height = Math.round(vh * s.dpr);
    }
  }

  function updateDecorVisibility() {
    if (s.eclipticGrid) s.eclipticGrid.visible = s.engine === "orbital";
    if (s.neuralAxes) s.neuralAxes.visible = s.engine === "neural";
  }

  function computeAdjacency(graph) {
    const bodies = {};
    const parentMap = {};
    const childrenMap = {};
    const wikilinkAdj = {};
    const tagAdj = {};
    const branchColorMap = {};

    const sn = graph.solar_nodes || [];
    let branchIdx = 0;
    sn.forEach((n) => {
      bodies[n.id] = n;
      if (n.parent_id) {
        parentMap[n.id] = n.parent_id;
        (childrenMap[n.parent_id] = childrenMap[n.parent_id] || []).push(n.id);
      }
      if (n.kind === "planet" && n.depth === 1) {
        branchColorMap[n.cluster] = BRANCH_PALETTES[branchIdx % BRANCH_PALETTES.length];
        branchIdx++;
      }
    });

    (graph.edges || []).forEach((e) => {
      (wikilinkAdj[e.source] = wikilinkAdj[e.source] || []).push(e.target);
      (wikilinkAdj[e.target] = wikilinkAdj[e.target] || []).push(e.source);
    });
    (graph.tag_edges || []).forEach((e) => {
      (tagAdj[e.source] = tagAdj[e.source] || []).push(e.target);
      (tagAdj[e.target] = tagAdj[e.target] || []).push(e.source);
    });

    s.bodies = bodies;
    s.parentMap = parentMap;
    s.childrenMap = childrenMap;
    s.wikilinkAdj = wikilinkAdj;
    s.tagAdj = tagAdj;
    s.branchColorMap = branchColorMap;
  }

  function getBranchPalette(b) {
    if (!b) return BRANCH_PALETTES[0];
    if (b.cluster && s.branchColorMap[b.cluster]) return s.branchColorMap[b.cluster];
    return BRANCH_PALETTES[Math.floor(hashAngle(b.cluster || b.label) * 10) % BRANCH_PALETTES.length];
  }

  function isBodyVisible(b) {
    if (!b) return false;
    if (s.solarLevel === "suns") return b.kind === "sun" || (b.kind === "planet" && (b.depth || 1) === 1);
    if (s.solarLevel === "planets") return b.kind === "sun" || b.kind === "planet";
    return true;
  }

  function matchesFilter(b) {
    if (!s.graphFilter) return true;
    const hay = `${b.label || ""} ${b.path || ""} ${b.folder || ""} ${b.cluster || ""} ${(b.tags || []).join(" ")}`.toLowerCase();
    return hay.includes(s.graphFilter);
  }

  function computeHighlightSet(focusId) {
    if (!focusId || !s.bodies[focusId]) return null;
    const set = new Set([focusId]);
    let cur = focusId;
    while (s.parentMap[cur]) {
      cur = s.parentMap[cur];
      set.add(cur);
    }
    const kids = s.childrenMap[focusId] || [];
    kids.forEach((k) => {
      set.add(k);
      (s.childrenMap[k] || []).forEach((gk) => set.add(gk));
    });
    if (s.showWikilinks) {
      (s.wikilinkAdj[focusId] || []).forEach((w) => set.add(w));
    }
    if (s.showTags) {
      (s.tagAdj[focusId] || []).forEach((t) => set.add(t));
    }
    return set;
  }

  function makeNodeMesh(b, forNeural) {
    const pal = getBranchPalette(b);
    let geo, mat, radius;

    if (b.kind === "sun") {
      radius = forNeural ? 12.5 : 15.0;
      geo = new THREE.SphereGeometry(radius, 28, 28);
      mat = new THREE.MeshStandardMaterial({
        color: 0xfff3b0,
        emissive: 0xffa500,
        emissiveIntensity: 2.0,
        roughness: 0.18,
        metalness: 0.08,
      });
    } else if (b.kind === "planet") {
      const depth = b.depth || 1;
      const base = depth === 1 ? 7.2 : Math.max(3.6, 6.2 - depth * 0.9);
      radius = base + Math.min(4.8, Math.sqrt(b.file_count || 1) * 0.55);
      geo = new THREE.SphereGeometry(radius, 20, 20);
      mat = new THREE.MeshStandardMaterial({
        color: pal.planet,
        emissive: pal.planet,
        emissiveIntensity: 0.62,
        roughness: 0.24,
        metalness: 0.32,
      });
    } else {
      const deg = (b.in_degree || 0) + (b.out_degree || 0);
      const ext = String(b.ext || "").toLowerCase();
      radius = b.is_external_file ? 2.5 : Math.min(6.2, 2.2 + Math.sqrt(deg + 0.6) * 0.72);
      let colorHex = pal.moon;
      let emisHex = pal.planet;
      if (b.ext === ".canvas" || [".dxf", ".dwg", ".step", ".stp", ".stl", ".sc"].includes(ext)) {
        geo = new THREE.OctahedronGeometry(radius * 1.15, 0);
        if (b.is_external_file) { colorHex = 0xfbbf24; emisHex = 0xd97706; }
      } else if (b.ext === ".base" || [".docx", ".doc", ".xlsx", ".xls", ".csv", ".pptx"].includes(ext)) {
        geo = new THREE.BoxGeometry(radius * 1.45, radius * 1.45, radius * 1.45);
        if (b.is_external_file) {
          colorHex = [".xlsx", ".xls", ".csv"].includes(ext) ? 0x34d399 : 0x60a5fa;
          emisHex = colorHex;
        }
      } else {
        geo = new THREE.SphereGeometry(radius, 14, 14);
        if (b.is_external_file) {
          if (ext === ".pdf") { colorHex = 0xfb7185; emisHex = 0xe11d48; }
          else if ([".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"].includes(ext)) { colorHex = 0x2dd4bf; emisHex = 0x0d9488; }
          else { colorHex = 0x94a3b8; emisHex = 0x475569; }
        }
      }
      mat = new THREE.MeshStandardMaterial({
        color: colorHex,
        emissive: emisHex,
        emissiveIntensity: b.is_external_file ? 0.36 : 0.45,
        roughness: 0.28,
        metalness: 0.25,
        transparent: true,
        opacity: 0.96,
      });
    }

    const mesh = new THREE.Mesh(geo, mat);
    mesh.userData = { id: b.id, kind: b.kind, baseRadius: radius, baseColor: mat.color.getHex(), baseEmissive: mat.emissive.getHex(), baseEmissiveIntensity: mat.emissiveIntensity };
    if (b.kind === "sun") {
      const spMat = new THREE.SpriteMaterial({
        map: _sunGlowTex,
        transparent: true,
        opacity: 0.95,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      });
      const sp = new THREE.Sprite(spMat);
      sp.scale.set(radius * 6.0, radius * 6.0, 1);
      mesh.add(sp);
      s.sunGlowSprite = sp;
      const flMat = new THREE.SpriteMaterial({
        map: _starFlareTex,
        transparent: true,
        opacity: 0.62,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      });
      const fl = new THREE.Sprite(flMat);
      fl.scale.set(radius * 8.2, radius * 8.2, 1);
      mesh.add(fl);
      s.sunFlareSprite = fl;
    } else if (b.kind === "planet") {
      const spMat = new THREE.SpriteMaterial({
        map: _nodeGlowTex,
        color: pal.planet,
        transparent: true,
        opacity: 0.56,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      });
      const sp = new THREE.Sprite(spMat);
      sp.scale.set(radius * 4.2, radius * 4.2, 1);
      mesh.add(sp);
      s.nodeGlowSprites[b.id] = sp;
      // Luminous tilted planetary ring on major L1 folders
      if ((b.depth || 1) === 1 && (b.file_count || 0) >= 5 && !forNeural) {
        const ringGeo = new THREE.RingGeometry(radius * 1.45, radius * 1.92, 40);
        const ringMat = new THREE.MeshBasicMaterial({
          color: pal.planet,
          side: THREE.DoubleSide,
          transparent: true,
          opacity: 0.24,
          blending: THREE.AdditiveBlending,
          depthWrite: false,
        });
        const pRing = new THREE.Mesh(ringGeo, ringMat);
        pRing.rotation.set(Math.PI * 0.42, 0.25, 0.18);
        mesh.add(pRing);
      }
    } else if (!b.is_external_file && (((b.in_degree || 0) + (b.out_degree || 0)) >= 2 || b.ext === ".canvas" || b.ext === ".base")) {
      const spMat = new THREE.SpriteMaterial({
        map: _nodeGlowTex,
        color: mat.color.getHex(),
        transparent: true,
        opacity: 0.42,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      });
      const sp = new THREE.Sprite(spMat);
      sp.scale.set(radius * 3.8, radius * 3.8, 1);
      mesh.add(sp);
      s.nodeGlowSprites[b.id] = sp;
    }
    return mesh;
  }

  function clearActiveScene() {
    if (s.rootGroup) {
      while (s.rootGroup.children.length > 0) {
        const ch = s.rootGroup.children.pop();
        disposeObject3D(ch);
      }
    }
    s.orbitalGroup = null;
    s.neuralGroup = null;
    s.meshMap = {};
    s.pickables = [];
    s.nodeGlowSprites = {};
    s.orbitData = {};
    s.orbitLineSegs = null;
    s.orbitLineEdges = [];
    s.orbitRings = [];
    s.neuralPos = {};
    s.neuralEdges = [];
    s.neuralLineSegs = null;
    s.sunGlowSprite = null;
    s.sunFlareSprite = null;
    s.pulsePoints = null;
    s.pulseMeta = [];
    s.pulseEdgeList = [];
    s.projectedNodes = [];
    s.hasTrackedPos = false;
  }

  // ── 3D ENERGY PULSES (1 single draw call for both Orbital & Neural!) ───────
  function buildEnergyPulses(grp, edgeList) {
    s.pulsePoints = null;
    s.pulseMeta = [];
    s.pulseEdgeList = edgeList || [];
    if (!edgeList || !edgeList.length) return;
    const count = Math.min(120, Math.max(24, edgeList.length * 2));
    const posArr = new Float32Array(count * 3);
    const colArr = new Float32Array(count * 3);
    refreshAccentColor();
    for (let i = 0; i < count; i++) {
      const ei = (i * 7) % edgeList.length;
      const e = edgeList[ei];
      s.pulseMeta.push({
        edgeIdx: ei,
        t: (i * 0.37) % 1,
        spd: 0.22 + (i % 5) * 0.08,
      });
      if (e.kind === "wikilink") _tmpColor.copy(_accentColor);
      else if (e.kind === "tag") _tmpColor.copy(_tagColor);
      else _tmpColor.copy(_orbitDimColor);
      colArr[i * 3] = Math.min(1, _tmpColor.r * 1.35 + 0.15);
      colArr[i * 3 + 1] = Math.min(1, _tmpColor.g * 1.35 + 0.15);
      colArr[i * 3 + 2] = Math.min(1, _tmpColor.b * 1.35 + 0.15);
    }
    const pGeo = new THREE.BufferGeometry();
    pGeo.setAttribute("position", new THREE.BufferAttribute(posArr, 3));
    pGeo.setAttribute("color", new THREE.BufferAttribute(colArr, 3));
    const pMat = new THREE.PointsMaterial({
      size: 6.2,
      map: _nodeGlowTex,
      sizeAttenuation: true,
      vertexColors: true,
      transparent: true,
      opacity: 0.92,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const pts = new THREE.Points(pGeo, pMat);
    pts.visible = !!s.showPulses;
    pts.frustumCulled = false;
    grp.add(pts);
    s.pulsePoints = pts;
  }

  function updateEnergyPulses(dt) {
    if (!s.pulsePoints || !s.pulseMeta.length) return;
    s.pulsePoints.visible = !!s.showPulses;
    if (!s.showPulses) return;
    const posAttr = s.pulsePoints.geometry.attributes.position;
    const arr = posAttr.array;
    const spdMul = 0.65 + s.speedMultiplier * 0.65;
    s.pulsePoints.material.size = 4.6 + s.lightIntensity * 1.4;
    s.pulsePoints.material.opacity = Math.min(1, 0.52 + s.lightIntensity * 0.30);

    for (let i = 0; i < s.pulseMeta.length; i++) {
      const pm = s.pulseMeta[i];
      pm.t = (pm.t + dt * pm.spd * spdMul) % 1;
      const e = s.pulseEdgeList[pm.edgeIdx];
      if (!e) continue;
      if (e.kind === "wikilink" && !s.showWikilinks) { arr[i * 3] = 99999; continue; }
      if (e.kind === "tag" && !s.showTags) { arr[i * 3] = 99999; continue; }
      const pa = s.engine === "neural" ? s.neuralPos[e.source] : s.orbitData[e.source]?.worldPos;
      const pb = s.engine === "neural" ? s.neuralPos[e.target] : s.orbitData[e.target]?.worldPos;
      if (!pa || !pb) { arr[i * 3] = 99999; continue; }
      const ma = s.meshMap[e.source], mb = s.meshMap[e.target];
      if ((ma && !ma.visible) || (mb && !mb.visible)) { arr[i * 3] = 99999; continue; }
      const t = pm.t;
      arr[i * 3] = pa.x + (pb.x - pa.x) * t;
      arr[i * 3 + 1] = pa.y + (pb.y - pa.y) * t;
      arr[i * 3 + 2] = pa.z + (pb.z - pa.z) * t;
    }
    posAttr.needsUpdate = true;
  }

  function applyLightPreset() {
    if (!s.lights || !s.renderer) return;
    const p = LIGHT_PRESETS[s.lightPreset] || LIGHT_PRESETS.neon;
    const mul = s.lightIntensity;
    s.renderer.toneMappingExposure = p.exposure * (0.72 + mul * 0.28);
    s.lights.ambient.color.setHex(p.ambient[0]);
    s.lights.ambient.intensity = p.ambient[1] * mul;
    s.lights.hemi.color.setHex(p.hemi[0]);
    s.lights.hemi.groundColor.setHex(p.hemi[1]);
    s.lights.hemi.intensity = p.hemi[2] * mul;
    s.lights.sunCore.color.setHex(p.sunCore[0]);
    s.lights.sunCore.intensity = p.sunCore[1] * mul;
    s.lights.key.color.setHex(p.key[0]);
    s.lights.key.intensity = p.key[1] * mul;
    s.lights.rim.color.setHex(p.rim[0]);
    s.lights.rim.intensity = p.rim[1] * mul;
    s.lights.headlamp.color.setHex(p.headlamp[0]);
    s.lights.headlamp.intensity = p.headlamp[1] * mul;
    s.nebulaSprites.forEach((sp, i) => {
      sp.material.color.setHex(p.nebula[i % p.nebula.length]);
      sp.material.opacity = Math.min(0.32, p.nebulaOp * (0.65 + mul * 0.35));
    });
    s.styleDirty = true;
  }

  // ── MODO 1: NEURAL 3D REAL (X, Y, Z) ───────────────────────────────────────
  function buildNeural3DScene() {
    clearActiveScene();
    const grp = new THREE.Group();
    s.neuralGroup = grp;
    s.rootGroup.add(grp);

    const sn = s.graph.solar_nodes || [];
    const pos = {};
    const vel = {};
    const suns = sn.filter((n) => n.kind === "sun");
    const planets = sn.filter((n) => n.kind === "planet");
    const moons = sn.filter((n) => n.kind === "moon");

    suns.forEach((u) => {
      pos[u.id] = new THREE.Vector3(0, 0, 0);
      vel[u.id] = new THREE.Vector3();
    });

    // Fibonacci sphere 3D distribution for planets/folders (guaranteed true X, Y, Z spread!)
    const pCount = Math.max(1, planets.length);
    planets.forEach((p, idx) => {
      const y = 1 - ((idx + 0.5) / pCount) * 2;
      const radAtY = Math.sqrt(Math.max(0, 1 - y * y));
      const theta = idx * 2.399963229728653 + (p.depth || 1) * 0.4;
      const r = 105 + Math.min(3, (p.depth || 1) - 1) * 38 + ((idx % 3) * 14);
      pos[p.id] = new THREE.Vector3(Math.cos(theta) * radAtY * r, y * r * 0.86, Math.sin(theta) * radAtY * r);
      vel[p.id] = new THREE.Vector3();
    });

    // Spherical 3D clouds around parent for moons/notes
    const byPar = {};
    moons.forEach((m) => (byPar[m.parent_id] = byPar[m.parent_id] || []).push(m));
    Object.keys(byPar).forEach((pid) => {
      const base = pos[pid] || new THREE.Vector3(0, 0, 0);
      const list = byPar[pid];
      const n = Math.max(1, list.length);
      list.forEach((m, i) => {
        const yy = 1 - ((i + 0.5) / n) * 2;
        const rr = Math.sqrt(Math.max(0, 1 - yy * yy));
        const th = i * 2.399963229728653 + hashAngle(m.id);
        const dist = 34 + Math.sqrt(i) * 8.5 + (i % 3) * 7;
        pos[m.id] = new THREE.Vector3(
          base.x + Math.cos(th) * rr * dist,
          base.y + yy * dist * 0.9,
          base.z + Math.sin(th) * rr * dist
        );
        vel[m.id] = new THREE.Vector3();
      });
    });

    // Combine all 3D edges
    const edges = [];
    (s.graph.solar_edges || []).forEach((e) => {
      if (pos[e.source] && pos[e.target]) edges.push({ source: e.source, target: e.target, kind: "orbit" });
    });
    (s.graph.edges || []).forEach((e) => {
      if (pos[e.source] && pos[e.target]) edges.push({ source: e.source, target: e.target, kind: "wikilink" });
    });
    (s.graph.tag_edges || []).forEach((e) => {
      if (pos[e.source] && pos[e.target]) edges.push({ source: e.source, target: e.target, kind: "tag" });
    });

    // True 3D Force-Directed relaxation (fast cap for large vaults)
    const ids = Object.keys(pos);
    const iters = ids.length > 220 ? 28 : ids.length > 100 ? 40 : 55;
    const maxCheckDist2 = 160 * 160;
    for (let it = 0; it < iters; it++) {
      for (let i = 0; i < ids.length; i++) {
        const aId = ids[i];
        const pa = pos[aId];
        const va = vel[aId];
        const aSun = s.bodies[aId]?.kind === "sun";
        for (let j = i + 1; j < ids.length; j++) {
          const bId = ids[j];
          const pb = pos[bId];
          const vb = vel[bId];
          const dx = pb.x - pa.x;
          const dy = pb.y - pa.y;
          const dz = pb.z - pa.z;
          const d2 = dx * dx + dy * dy + dz * dz + 12;
          if (d2 > maxCheckDist2) continue;
          const rep = (aSun || s.bodies[bId]?.kind === "sun" ? 2600 : 1200) / d2;
          const fx = dx * rep;
          const fy = dy * rep;
          const fz = dz * rep;
          if (!aSun) { va.x -= fx; va.y -= fy; va.z -= fz; }
          if (s.bodies[bId]?.kind !== "sun") { vb.x += fx; vb.y += fy; vb.z += fz; }
        }
      }
      for (const e of edges) {
        const pa = pos[e.source], pb = pos[e.target];
        const va = vel[e.source], vb = vel[e.target];
        const dx = pb.x - pa.x, dy = pb.y - pa.y, dz = pb.z - pa.z;
        const d = Math.hypot(dx, dy, dz) + 0.01;
        const rest = e.kind === "wikilink" ? 72 : e.kind === "tag" ? 96 : (s.bodies[e.source]?.kind === "sun" ? 115 : 52);
        const k = e.kind === "orbit" ? 0.065 : e.kind === "wikilink" ? 0.045 : 0.018;
        const pull = (d - rest) * k;
        const fx = (dx / d) * pull, fy = (dy / d) * pull, fz = (dz / d) * pull;
        if (s.bodies[e.source]?.kind !== "sun") { va.x += fx; va.y += fy; va.z += fz; }
        if (s.bodies[e.target]?.kind !== "sun") { vb.x -= fx; vb.y -= fy; vb.z -= fz; }
      }
      for (const id of ids) {
        if (s.bodies[id]?.kind === "sun") continue;
        const p = pos[id], v = vel[id];
        // Gentle centering gravity
        v.x -= p.x * 0.008;
        v.y -= p.y * 0.008;
        v.z -= p.z * 0.008;
        v.multiplyScalar(0.68);
        const len = v.length();
        if (len > 14) v.multiplyScalar(14 / len);
        p.add(v);
      }
    }

    // Ensure noticeable 3D depth spread even on very small vaults (e.g. 4 notes)
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity, minZ = Infinity, maxZ = -Infinity;
    ids.forEach((id) => {
      const p = pos[id];
      minX = Math.min(minX, p.x); maxX = Math.max(maxX, p.x);
      minY = Math.min(minY, p.y); maxY = Math.max(maxY, p.y);
      minZ = Math.min(minZ, p.z); maxZ = Math.max(maxZ, p.z);
    });
    if (maxZ - minZ < 45 && ids.length >= 2) {
      ids.forEach((id, i) => {
        if (s.bodies[id]?.kind === "sun") return;
        pos[id].z += Math.sin(i * 1.9 + 0.5) * 48;
        pos[id].y += Math.cos(i * 1.3 + 0.2) * 26;
      });
      minZ = Infinity; maxZ = -Infinity; minY = Infinity; maxY = -Infinity;
      ids.forEach((id) => {
        minY = Math.min(minY, pos[id].y); maxY = Math.max(maxY, pos[id].y);
        minZ = Math.min(minZ, pos[id].z); maxZ = Math.max(maxZ, pos[id].z);
      });
    }

    s.bounds3D = {
      xRange: Math.round(maxX - minX),
      yRange: Math.round(maxY - minY),
      zRange: Math.round(maxZ - minZ),
    };
    let maxR = 90;
    ids.forEach((id) => { maxR = Math.max(maxR, pos[id].length()); });
    s.neuralRadius = Math.max(120, Math.min(900, maxR));
    s.neuralPos = pos;
    s.neuralEdges = edges;

    // Create node meshes
    sn.forEach((b) => {
      if (!pos[b.id]) return;
      const mesh = makeNodeMesh(b, true);
      mesh.position.copy(pos[b.id]);
      grp.add(mesh);
      s.meshMap[b.id] = mesh;
      s.pickables.push(mesh);
    });

    // Create 3D edge LineSegments
    const linePos = new Float32Array(edges.length * 6);
    const lineCol = new Float32Array(edges.length * 6);
    edges.forEach((e, i) => {
      const a = pos[e.source], b = pos[e.target];
      linePos[i * 6] = a.x; linePos[i * 6 + 1] = a.y; linePos[i * 6 + 2] = a.z;
      linePos[i * 6 + 3] = b.x; linePos[i * 6 + 4] = b.y; linePos[i * 6 + 5] = b.z;
    });
    const lineGeo = new THREE.BufferGeometry();
    lineGeo.setAttribute("position", new THREE.BufferAttribute(linePos, 3));
    lineGeo.setAttribute("color", new THREE.BufferAttribute(lineCol, 3));
    const lineMat = new THREE.LineBasicMaterial({
      vertexColors: true,
      transparent: true,
      opacity: 0.88,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    s.neuralLineSegs = new THREE.LineSegments(lineGeo, lineMat);
    grp.add(s.neuralLineSegs);
    buildEnergyPulses(grp, edges);

    s.styleDirty = true;
    applyVisibilityAndColors();
  }

  // ── MODO 2: SISTEMA SOLAR ORBITAL 3D (SOL = RAIZ DO VAULT) ─────────────────
  function buildOrbital3DScene() {
    clearActiveScene();
    const grp = new THREE.Group();
    s.orbitalGroup = grp;
    s.rootGroup.add(grp);

    const sn = s.graph.solar_nodes || [];
    const byId = s.bodies;
    const kids = s.childrenMap;
    const subRadiusCache = {};

    const calcRadius = (id) => {
      if (subRadiusCache[id] !== undefined) return subRadiusCache[id];
      const b = byId[id];
      if (!b || b.kind === "moon") return (subRadiusCache[id] = 4);
      const ch = (kids[id] || []).map((cid) => byId[cid]).filter(Boolean);
      const moons = ch.filter((c) => c.kind === "moon");
      const subs = ch.filter((c) => c.kind === "planet");

      let r = b.kind === "sun" ? 36 : 16;
      if (moons.length) {
        const rings = Math.ceil(moons.length / 10);
        r = Math.max(r, (b.kind === "sun" ? 34 : 18) + (rings - 1) * 11 + 8);
      }
      if (subs.length) {
        const maxSubR = Math.max(...subs.map((p) => calcRadius(p.id)));
        const step = Math.max(24, Math.min(72, maxSubR * 1.15 + 16));
        r = Math.max(r + 22, r + step * Math.min(subs.length, 6) * 0.55);
      }
      subRadiusCache[id] = Math.min(b.kind === "sun" ? 560 : 140, r);
      return subRadiusCache[id];
    };

    const suns = sn.filter((n) => n.kind === "sun");
    s.orbitData = {};
    s.orbitRings = [];
    let maxExtent = 140;

    // Place central Sun
    suns.forEach((u) => {
      const mesh = makeNodeMesh(u, false);
      mesh.position.set(0, 0, 0);
      grp.add(mesh);
      s.meshMap[u.id] = mesh;
      s.pickables.push(mesh);
      s.orbitData[u.id] = {
        parentId: null,
        radius: 0,
        speed: 0,
        phase: 0,
        tiltX: 0,
        tiltZ: 0,
        inclMat: new THREE.Matrix4(),
        worldPos: new THREE.Vector3(0, 0, 0),
        isSub: false,
      };
    });

    const addOrbitRing = (parentId, radius, tiltX, tiltZ, colorHex, opacity, ownerId, isMoonRing) => {
      const pts = makeCirclePoints(radius, radius > 120 ? 96 : 64);
      const geo = new THREE.BufferGeometry().setFromPoints(pts);
      const mat = new THREE.LineBasicMaterial({
        color: colorHex,
        transparent: true,
        opacity,
        depthWrite: false,
      });
      const loop = new THREE.LineLoop(geo, mat);
      const eul = new THREE.Euler(tiltX, 0, tiltZ);
      loop.rotation.copy(eul);
      loop.userData = { parentId, ownerId, isMoonRing, baseOpacity: opacity };
      grp.add(loop);
      s.orbitRings.push(loop);
      return loop;
    };

    // Recursively assign clean, spaced concentric orbits
    const assignChildren = (parentId, depthLevel) => {
      const parentObj = byId[parentId];
      if (!parentObj) return;
      const ch = (kids[parentId] || []).map((cid) => byId[cid]).filter(Boolean);
      const moons = ch.filter((c) => c.kind === "moon");
      const subs = ch.filter((c) => c.kind === "planet");

      // Moons in concentric rings around parent
      const moonRingRadii = new Set();
      let moonMaxR = parentObj.kind === "sun" ? 30 : 12;
      moons.forEach((m, idx) => {
        const ringIdx = Math.floor(idx / 12);
        const slot = idx % 12;
        const ringCount = Math.min(12, moons.length - ringIdx * 12);
        const r = (parentObj.kind === "sun" ? 42 : 20) + ringIdx * 12 + (slot % 2) * 2.5;
        moonMaxR = Math.max(moonMaxR, r);
        const tiltX = ((ringIdx % 2 === 0 ? 1 : -1) * 0.08 + (hashAngle(parentId) % 0.14 - 0.07)) * (parentObj.kind === "sun" ? 0.6 : 1.0);
        const tiltZ = ((ringIdx % 3 - 1) * 0.07);
        const inclMat = new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(tiltX, 0, tiltZ));
        const speed = (ringIdx % 2 === 0 ? 1 : -1) * (0.114 / (1 + ringIdx * 0.25)); // 3x faster (~55s/rev, adjustable)
        const phase = (slot / Math.max(1, ringCount)) * Math.PI * 2 + ringIdx * 0.48 + hashAngle(parentId);
        const mesh = makeNodeMesh(m, false);
        grp.add(mesh);
        s.meshMap[m.id] = mesh;
        s.pickables.push(mesh);
        s.orbitData[m.id] = {
          parentId,
          radius: r,
          speed,
          phase,
          tiltX,
          tiltZ,
          inclMat,
          worldPos: new THREE.Vector3(),
          isSub: false,
        };
        const rKey = Math.round(r / 12);
        if (!moonRingRadii.has(rKey)) {
          moonRingRadii.add(rKey);
          addOrbitRing(parentId, (parentObj.kind === "sun" ? 42 : 20) + ringIdx * 12, tiltX, tiltZ, getBranchPalette(parentObj).moon, 0.22, parentId, true);
        }
      });

      // Planets / Subplanets spaced beyond the parent's moons (compact fan for 8+ L1 folders!)
      const isCrowdedSun = parentObj.kind === "sun" && subs.length >= 8;
      let cursorR = moonMaxR + (isCrowdedSun ? 28 : parentObj.kind === "sun" ? 36 : 20);
      subs.forEach((p, idx) => {
        const subClear = isCrowdedSun
          ? 24
          : Math.min(parentObj.kind === "sun" ? 82 : 34, calcRadius(p.id) * 0.48);
        const r = cursorR + subClear * 0.52;
        cursorR = r + (isCrowdedSun ? 28 : parentObj.kind === "sun" ? 38 : 22) + subClear * 0.52;
        if (parentObj.kind === "sun") maxExtent = Math.max(maxExtent, r + subClear);

        // Gentle authentic 3D solar inclination (-7°..+7°)
        const tiltX = ((idx % 2 === 0 ? 1 : -1) * (0.035 + (idx % 4) * 0.022));
        const tiltZ = ((idx % 3 - 1) * 0.045);
        const inclMat = new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(tiltX, 0, tiltZ));
        const baseSpeed = parentObj.kind === "sun" ? 0.048 : 0.084; // 3x faster (~2.2 min/rev planets, adjustable)
        const speed = baseSpeed / (1 + idx * 0.14);
        const phase = isCrowdedSun
          ? (idx * 2.399963229728653 + depthLevel * 0.9)
          : ((idx / Math.max(1, subs.length)) * Math.PI * 2 + depthLevel * 0.9 + hashAngle(p.id) * 0.35);
        const pal = getBranchPalette(p);

        const mesh = makeNodeMesh(p, false);
        grp.add(mesh);
        s.meshMap[p.id] = mesh;
        s.pickables.push(mesh);
        s.orbitData[p.id] = {
          parentId,
          radius: r,
          speed,
          phase,
          tiltX,
          tiltZ,
          inclMat,
          worldPos: new THREE.Vector3(),
          isSub: depthLevel > 1,
        };
        addOrbitRing(parentId, r, tiltX, tiltZ, pal.planet, parentObj.kind === "sun" ? 0.42 : 0.28, p.id, false);
        assignChildren(p.id, depthLevel + 1);
      });
    };

    suns.forEach((u) => assignChildren(u.id, 1));
    s.orbitalRadius = Math.max(150, Math.min(980, maxExtent));

    // Hierarchy connecting lines + wikilink lines (updated live every frame!)
    const edges = [];
    (s.graph.solar_edges || []).forEach((e) => {
      if (s.orbitData[e.source] && s.orbitData[e.target]) edges.push({ source: e.source, target: e.target, kind: "orbit" });
    });
    (s.graph.edges || []).forEach((e) => {
      if (s.orbitData[e.source] && s.orbitData[e.target]) edges.push({ source: e.source, target: e.target, kind: "wikilink" });
    });
    (s.graph.tag_edges || []).forEach((e) => {
      if (s.orbitData[e.source] && s.orbitData[e.target]) edges.push({ source: e.source, target: e.target, kind: "tag" });
    });
    s.orbitLineEdges = edges;

    const posArr = new Float32Array(edges.length * 6);
    const colArr = new Float32Array(edges.length * 6);
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(posArr, 3));
    geo.setAttribute("color", new THREE.BufferAttribute(colArr, 3));
    const mat = new THREE.LineBasicMaterial({
      vertexColors: true,
      transparent: true,
      opacity: 0.84,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    s.orbitLineSegs = new THREE.LineSegments(geo, mat);
    grp.add(s.orbitLineSegs);
    buildEnergyPulses(grp, edges);

    updateOrbitalPositions(0);
    s.styleDirty = true;
    applyVisibilityAndColors();
  }

  function updateOrbitalPositions(dt) {
    if (!s.orbitalGroup) return;
    // Slow down/freeze motion cleanly when paused OR while hovering a node
    const shouldAdvance = !s.orbitalPaused && !s.hoveredId;
    if (shouldAdvance) s.simTime += dt * s.speedMultiplier;

    // Remember previous focused world position for seamless camera tracking
    let prevX = 0, prevY = 0, prevZ = 0;
    const trackId = s.focusedId && s.orbitData[s.focusedId] ? s.focusedId : null;
    if (trackId && s.hasTrackedPos) {
      prevX = s.lastTrackedPos.x;
      prevY = s.lastTrackedPos.y;
      prevZ = s.lastTrackedPos.z;
    }

    const order = s.graph.solar_nodes || [];
    let minX = 0, maxX = 0, minY = 0, maxY = 0, minZ = 0, maxZ = 0;
    for (let i = 0; i < order.length; i++) {
      const b = order[i];
      const od = s.orbitData[b.id];
      if (!od) continue;
      if (!od.parentId) {
        od.worldPos.set(0, 0, 0);
      } else {
        const pod = s.orbitData[od.parentId];
        const ang = od.phase + s.simTime * od.speed;
        _tmpV.set(Math.cos(ang) * od.radius, 0, Math.sin(ang) * od.radius).applyMatrix4(od.inclMat);
        if (pod) od.worldPos.copy(pod.worldPos).add(_tmpV);
        else od.worldPos.copy(_tmpV);
      }
      const mesh = s.meshMap[b.id];
      if (mesh) mesh.position.copy(od.worldPos);
      minX = Math.min(minX, od.worldPos.x); maxX = Math.max(maxX, od.worldPos.x);
      minY = Math.min(minY, od.worldPos.y); maxY = Math.max(maxY, od.worldPos.y);
      minZ = Math.min(minZ, od.worldPos.z); maxZ = Math.max(maxZ, od.worldPos.z);
    }
    if (s.engine === "orbital") {
      s.bounds3D = {
        xRange: Math.round(maxX - minX),
        yRange: Math.round(maxY - minY),
        zRange: Math.round(maxZ - minZ),
      };
    }

    // Move orbit rings with their parent body
    for (let i = 0; i < s.orbitRings.length; i++) {
      const ring = s.orbitRings[i];
      const pod = s.orbitData[ring.userData.parentId];
      if (pod) ring.position.copy(pod.worldPos);
    }

    // Update live connecting beams
    if (s.orbitLineSegs) {
      const posAttr = s.orbitLineSegs.geometry.attributes.position;
      const arr = posAttr.array;
      for (let i = 0; i < s.orbitLineEdges.length; i++) {
        const e = s.orbitLineEdges[i];
        const pa = s.orbitData[e.source]?.worldPos;
        const pb = s.orbitData[e.target]?.worldPos;
        if (!pa || !pb) continue;
        arr[i * 6] = pa.x; arr[i * 6 + 1] = pa.y; arr[i * 6 + 2] = pa.z;
        arr[i * 6 + 3] = pb.x; arr[i * 6 + 4] = pb.y; arr[i * 6 + 5] = pb.z;
      }
      posAttr.needsUpdate = true;
    }

    // Camera tracking for moving focused node (keeps target dead-center!)
    if (trackId) {
      const cur = s.orbitData[trackId].worldPos;
      if (s.hasTrackedPos) {
        const dx = cur.x - prevX, dy = cur.y - prevY, dz = cur.z - prevZ;
        if (Math.abs(dx) + Math.abs(dy) + Math.abs(dz) > 0.00001) {
          s.controls.target.x += dx; s.controls.target.y += dy; s.controls.target.z += dz;
          s.camera.position.x += dx; s.camera.position.y += dy; s.camera.position.z += dz;
          if (s.flyAnim) {
            s.flyAnim.endTgt.x += dx; s.flyAnim.endTgt.y += dy; s.flyAnim.endTgt.z += dz;
            s.flyAnim.endPos.x += dx; s.flyAnim.endPos.y += dy; s.flyAnim.endPos.z += dz;
          }
        }
      }
      s.lastTrackedPos.copy(cur);
      s.hasTrackedPos = true;
    } else {
      s.hasTrackedPos = false;
    }
  }

  function applyVisibilityAndColors() {
    refreshAccentColor();
    const focusId = s.hoveredId || s.selectedId || s.focusedId;
    const hiSet = computeHighlightSet(focusId);
    const hasFilter = !!s.graphFilter;

    // 1. Node meshes
    Object.keys(s.meshMap).forEach((id) => {
      const mesh = s.meshMap[id];
      const b = s.bodies[id];
      const vis = isBodyVisible(b);
      mesh.visible = vis;
      if (!vis) return;

      const isFocus = id === s.hoveredId || id === s.selectedId || id === s.focusedId;
      const fm = !hasFilter || matchesFilter(b);
      const inHi = !hiSet || hiSet.has(id);
      const dimmed = (!inHi && !isFocus) || (hasFilter && !fm);
      const mat = mesh.material;

      if (isFocus) {
        mat.color.copy(_accentColor);
        mat.emissive.copy(_accentColor);
        mat.emissiveIntensity = 1.35;
        if (mat.transparent) mat.opacity = 1.0;
        mesh.scale.setScalar(1.32);
      } else if (hasFilter && fm) {
        mat.color.copy(_accentColor);
        mat.emissive.copy(_accentColor);
        mat.emissiveIntensity = 0.95;
        if (mat.transparent) mat.opacity = 1.0;
        mesh.scale.setScalar(1.18);
      } else {
        mat.color.setHex(mesh.userData.baseColor);
        mat.emissive.setHex(mesh.userData.baseEmissive);
        mat.emissiveIntensity = dimmed ? 0.16 : mesh.userData.baseEmissiveIntensity;
        if (mat.transparent) mat.opacity = dimmed ? (b.kind === "planet" ? 0.34 : 0.26) : 0.95;
        mesh.scale.setScalar(1.0);
      }
      const sp = s.nodeGlowSprites[id];
      if (sp) sp.material.opacity = dimmed ? 0.14 : isFocus ? 0.85 : 0.38;
    });

    // 2. Orbit rings (Orbital 3D)
    if (s.engine === "orbital") {
      s.orbitRings.forEach((ring) => {
        const owner = s.bodies[ring.userData.ownerId];
        const parent = s.bodies[ring.userData.parentId];
        const vis = (!ring.userData.isMoonRing || s.solarLevel === "all") && isBodyVisible(parent) && (ring.userData.isMoonRing || isBodyVisible(owner));
        ring.visible = vis;
        if (!vis) return;
        const hi = hiSet && (hiSet.has(ring.userData.ownerId) || hiSet.has(ring.userData.parentId));
        ring.material.opacity = hiSet ? (hi ? Math.min(0.85, ring.userData.baseOpacity * 2.0) : 0.06) : ring.userData.baseOpacity;
      });
    }

    // 3. Edges (LineSegments vertex colors)
    const segs = s.engine === "neural" ? s.neuralLineSegs : s.orbitLineSegs;
    const edgeList = s.engine === "neural" ? s.neuralEdges : s.orbitLineEdges;
    if (segs && edgeList.length) {
      const colAttr = segs.geometry.attributes.color;
      const arr = colAttr.array;
      for (let i = 0; i < edgeList.length; i++) {
        const e = edgeList[i];
        const a = s.bodies[e.source], b = s.bodies[e.target];
        let show = isBodyVisible(a) && isBodyVisible(b);
        if (e.kind === "wikilink" && !s.showWikilinks) show = false;
        if (e.kind === "tag" && !s.showTags) show = false;
        if (!show) {
          arr[i * 6] = arr[i * 6 + 1] = arr[i * 6 + 2] = 0;
          arr[i * 6 + 3] = arr[i * 6 + 4] = arr[i * 6 + 5] = 0;
          continue;
        }
        const isHi = hiSet && hiSet.has(e.source) && hiSet.has(e.target);
        const dim = hiSet && !isHi;
        let k = 1.0;
        if (e.kind === "wikilink") {
          _tmpColor.copy(_accentColor);
          k = dim ? 0.07 : isHi ? 1.0 : 0.65;
        } else if (e.kind === "tag") {
          _tmpColor.copy(_tagColor);
          k = dim ? 0.05 : isHi ? 0.95 : 0.44;
        } else {
          _tmpColor.copy(isHi ? _orbitHiColor : _orbitDimColor);
          k = dim ? 0.08 : isHi ? 0.95 : 0.55;
        }
        const r = _tmpColor.r * k, g = _tmpColor.g * k, bl = _tmpColor.b * k;
        arr[i * 6] = r; arr[i * 6 + 1] = g; arr[i * 6 + 2] = bl;
        arr[i * 6 + 3] = r; arr[i * 6 + 4] = g; arr[i * 6 + 5] = bl;
      }
      colAttr.needsUpdate = true;
    }

    s.styleDirty = false;
  }

  // ── BILLBOARDING 3D -> 2D LABELS (ALWAYS LEGIBLE + ANTI-OVERLAP) ───────────
  function renderLabelsOverlay() {
    const ctx = s.labelCtx;
    if (!ctx || !s.labelCanvas || !s.camera) return;
    const w = s.width, h = s.height;
    ctx.setTransform(s.dpr, 0, 0, s.dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    const accent = getAccentCss();
    const focusId = s.hoveredId || s.selectedId || s.focusedId;
    const hiSet = computeHighlightSet(focusId);
    const hasFilter = !!s.graphFilter;
    const camDist = s.camera.position.distanceTo(s.controls.target);

    const items = [];
    Object.keys(s.meshMap).forEach((id) => {
      const mesh = s.meshMap[id];
      if (!mesh.visible) return;
      const b = s.bodies[id];
      const world = mesh.position;
      const distToCam = s.camera.position.distanceTo(world);
      _tmpV.copy(world).project(s.camera);
      if (_tmpV.z < -1 || _tmpV.z > 1) return;
      const sx = (_tmpV.x * 0.5 + 0.5) * w;
      const sy = (-_tmpV.y * 0.5 + 0.5) * h;
      if (sx < -40 || sx > w + 40 || sy < -30 || sy > h + 30) return;
      items.push({ id, b, sx, sy, z: _tmpV.z, dist: distToCam, meshR: mesh.userData.baseRadius });
    });

    // Save for generous picking fallback
    s.projectedNodes = items;

    const prio = (it) => {
      if (it.id === s.hoveredId || it.id === s.selectedId) return 0;
      if (it.id === s.focusedId) return 0.2;
      if (hasFilter && matchesFilter(it.b)) return 0.5;
      if (it.b.kind === "sun") return 1;
      if (it.b.kind === "planet" && (it.b.depth || 1) === 1) return 1.5;
      if (it.b.kind === "planet") return 2 + (it.b.depth || 1) * 0.1;
      if (hiSet && hiSet.has(it.id)) return 2.8;
      return 4;
    };
    items.sort((a, b) => prio(a) - prio(b) || a.dist - b.dist);

    const placed = [];
    const collides = (box) => placed.some((q) => !(box.x2 < q.x1 || box.x1 > q.x2 || box.y2 < q.y1 || box.y1 > q.y2));

    ctx.textAlign = "center";
    ctx.textBaseline = "top";

    const zoomRatio = s.baseFitDist / Math.max(12, camDist);
    for (let i = 0; i < items.length; i++) {
      const it = items[i];
      const b = it.b;
      const isFocus = it.id === s.hoveredId || it.id === s.selectedId || it.id === s.focusedId;
      const fm = hasFilter && matchesFilter(b);
      const inHi = hiSet && hiSet.has(it.id);

      let show = false;
      if (isFocus || fm || inHi) show = true;
      else if (b.kind === "sun") show = true;
      else if (b.kind === "planet" && (b.depth || 1) <= 1) show = true;
      else if (b.kind === "planet" && (it.dist < 680 || zoomRatio >= 1.15 || s.solarLevel === "planets")) show = true;
      else if (b.kind === "moon" && (it.dist < 220 || zoomRatio >= 1.85 || items.length <= 24)) show = true;
      if (!show) continue;

      const maxChars = zoomRatio >= 2.4 ? 36 : 24;
      const prefix = b.kind === "sun" ? "☀ " : b.kind === "planet" ? "" : "";
      const txt = prefix + String(b.label || "").slice(0, maxChars);
      const fs = isFocus ? 12 : b.kind === "sun" ? 12.5 : b.kind === "planet" ? 10.5 : 9.6;
      ctx.font = `${isFocus || b.kind === "sun" || b.kind === "planet" ? "700" : "500"} ${fs}px "Segoe UI", system-ui, sans-serif`;

      const tw = ctx.measureText(txt).width;
      const pxOffset = Math.max(6, Math.min(26, (it.meshR * 220) / Math.max(40, it.dist)));
      const ty = it.sy + pxOffset;
      const box = { x1: it.sx - tw * 0.5 - 4, y1: ty - 1, x2: it.sx + tw * 0.5 + 4, y2: ty + fs + 3 };
      if (!isFocus && !fm && collides(box)) continue;
      placed.push(box);

      let alpha = 0.94;
      if (!isFocus && !fm) {
        if (hiSet && !inHi) alpha = 0.22;
        else if (b.kind === "moon") alpha = Math.max(0.28, Math.min(0.92, 1.35 - it.dist / 360));
        else if (b.kind === "planet" && (b.depth || 1) > 1) alpha = Math.max(0.35, Math.min(0.95, 1.25 - it.dist / 850));
      }

      ctx.globalAlpha = alpha;
      ctx.lineWidth = 3.2;
      ctx.strokeStyle = "rgba(3, 7, 16, 0.92)";
      ctx.strokeText(txt, it.sx, ty);
      ctx.fillStyle = isFocus || fm ? accent : b.kind === "sun" ? "#FFE699" : b.kind === "planet" ? "#FFFFFF" : "#D6E2F0";
      ctx.fillText(txt, it.sx, ty);
    }
    ctx.globalAlpha = 1;
  }

  // ── CAMERA FLY-TO / RESET / REFRAME / PARENT ───────────────────────────────
  function animateCamera(endPos, endTgt, dur = 450) {
    if (!s.camera || !s.controls) return;
    s.flyAnim = {
      t0: performance.now(),
      dur,
      startPos: s.camera.position.clone(),
      endPos: endPos.clone(),
      startTgt: s.controls.target.clone(),
      endTgt: endTgt.clone(),
    };
  }

  function resetView(instant = false) {
    if (!s.camera || !s.controls) return;
    s.focusedId = null;
    s.hasTrackedPos = false;
    const rad = s.engine === "neural" ? s.neuralRadius : s.orbitalRadius;
    const fovRad = THREE.MathUtils.degToRad(s.camera.fov);
    const fitDist = Math.max(120, Math.min(1800, (rad / Math.sin(fovRad * 0.5)) * 1.18));
    s.baseFitDist = fitDist;
    const dir = s.engine === "neural"
      ? new THREE.Vector3(0.55, 0.36, 0.78).normalize()
      : new THREE.Vector3(0.45, 0.52, 0.72).normalize();
    const endTgt = new THREE.Vector3(0, 0, 0);
    const endPos = dir.multiplyScalar(fitDist);
    if (instant) {
      s.flyAnim = null;
      s.camera.position.copy(endPos);
      s.controls.target.copy(endTgt);
      s.controls.update();
    } else {
      animateCamera(endPos, endTgt, 480);
    }
    s.styleDirty = true;
    if (typeof s.callbacks.onFocusChange === "function") s.callbacks.onFocusChange(null);
  }

  function flyToBody(bodyId) {
    const mesh = s.meshMap[bodyId];
    const b = s.bodies[bodyId];
    if (!mesh || !b) return resetView();
    s.focusedId = bodyId;
    s.selectedId = bodyId;
    const tgt = mesh.position.clone();
    s.lastTrackedPos.copy(tgt);
    s.hasTrackedPos = true;

    let dist = 90;
    if (b.kind === "sun") dist = Math.min(s.orbitalRadius * 0.85, 220);
    else if (b.kind === "planet") dist = Math.max(46, Math.min(155, mesh.userData.baseRadius * 11.5));
    else dist = Math.max(26, mesh.userData.baseRadius * 10);

    const curDir = s.camera.position.clone().sub(s.controls.target);
    if (curDir.lengthSq() < 1) curDir.set(0.5, 0.45, 0.75);
    curDir.normalize();
    animateCamera(tgt.clone().addScaledVector(curDir, dist), tgt, 460);

    s.styleDirty = true;
    if (typeof s.callbacks.onSelect === "function") s.callbacks.onSelect(bodyId);
    if (typeof s.callbacks.onFocusChange === "function") s.callbacks.onFocusChange(bodyId);
  }

  function reframeCamera() {
    if (s.selectedId && s.focusedId !== s.selectedId) {
      flyToBody(s.selectedId);
      return s.selectedId;
    }
    if (s.focusedId) {
      resetView();
      return null;
    }
    const camDist = s.camera && s.controls ? s.camera.position.distanceTo(s.controls.target) : 0;
    const tgtOff = s.controls ? s.controls.target.length() : 0;
    if (Math.abs(camDist - s.baseFitDist) > 15 || tgtOff > 5) {
      resetView();
      return null;
    }
    const firstPlanet = (s.graph.solar_nodes || []).find((n) => n.kind === "planet" && (n.depth || 1) === 1 && isBodyVisible(n));
    const fallback = firstPlanet || (s.graph.solar_nodes || []).find((n) => n.kind === "sun");
    if (fallback) {
      flyToBody(fallback.id);
      return fallback.id;
    }
    resetView();
    return null;
  }

  function focusParent() {
    const refId = s.focusedId || s.selectedId;
    if (!refId) { resetView(); return null; }
    const pid = s.parentMap[refId];
    if (pid) { flyToBody(pid); return pid; }
    resetView();
    return null;
  }

  function zoomStep(factor) {
    if (!s.camera || !s.controls) return;
    const offset = s.camera.position.clone().sub(s.controls.target);
    const cur = offset.length();
    const next = Math.max(s.controls.minDistance, Math.min(s.controls.maxDistance, cur / Math.max(0.25, factor)));
    offset.setLength(next);
    animateCamera(s.controls.target.clone().add(offset), s.controls.target.clone(), 180);
  }

  // ── RAYCASTING + INTERACTION ───────────────────────────────────────────────
  function pickBodyAt(clientX, clientY) {
    if (!s.renderer || !s.camera) return null;
    const rect = s.renderer.domElement.getBoundingClientRect();
    const mx = clientX - rect.left;
    const my = clientY - rect.top;
    s.pointerNdc.set((mx / rect.width) * 2 - 1, -(my / rect.height) * 2 + 1);
    s.raycaster.setFromCamera(s.pointerNdc, s.camera);

    const visibleMeshes = s.pickables.filter((m) => m.visible);
    const hits = s.raycaster.intersectObjects(visibleMeshes, false);
    if (hits.length > 0) {
      const id = hits[0].object.userData.id;
      if (id && s.bodies[id]) return s.bodies[id];
    }

    // Generous screen-space fallback for tiny moons/stars
    let best = null, bestD = 14, bestZ = 2;
    for (let i = 0; i < s.projectedNodes.length; i++) {
      const p = s.projectedNodes[i];
      const hitR = p.b.kind === "sun" ? 22 : p.b.kind === "planet" ? 16 : 12;
      const d = Math.hypot(p.sx - mx, p.sy - my);
      if (d <= hitR && (d < bestD || (Math.abs(d - bestD) < 3 && p.z < bestZ))) {
        best = p.b;
        bestD = d;
        bestZ = p.z;
      }
    }
    return best;
  }

  function bindEvents() {
    const dom = s.renderer.domElement;
    if (dom.__obs3dBound) return;
    dom.__obs3dBound = true;

    dom.addEventListener("contextmenu", (e) => e.preventDefault());
    dom.addEventListener("pointerdown", (e) => {
      s.downX = e.clientX;
      s.downY = e.clientY;
      s.downBtn = e.button;
      dom.classList.add("dragging");
    });
    dom.addEventListener("pointermove", (e) => {
      if (!s.active || e.buttons !== 0) return;
      const hit = pickBodyAt(e.clientX, e.clientY);
      const nextH = hit ? hit.id : null;
      if (nextH !== s.hoveredId) {
        s.hoveredId = nextH;
        s.styleDirty = true;
        dom.style.cursor = nextH ? "pointer" : "grab";
      }
    });
    dom.addEventListener("pointerup", (e) => {
      dom.classList.remove("dragging");
      if (!s.active || s.downBtn !== 0) return;
      if (Math.hypot(e.clientX - s.downX, e.clientY - s.downY) > 5) return;
      const hit = pickBodyAt(e.clientX, e.clientY);
      if (hit) {
        s.selectedId = hit.id;
        s.styleDirty = true;
        if (typeof s.callbacks.onSelect === "function") s.callbacks.onSelect(hit.id);
      } else {
        s.selectedId = null;
        s.styleDirty = true;
        if (typeof s.callbacks.onSelect === "function") s.callbacks.onSelect(null);
      }
    });
    dom.addEventListener("dblclick", (e) => {
      if (!s.active) return;
      const hit = pickBodyAt(e.clientX, e.clientY);
      if (!hit) return;
      flyToBody(hit.id);
      if (hit.kind === "moon" && hit.path && typeof s.callbacks.onOpenNote === "function") {
        s.callbacks.onOpenNote(hit.path);
      }
    });

    window.addEventListener("keydown", (e) => {
      if (!s.active) return;
      const tgt = e.target;
      if (tgt && (tgt.tagName === "INPUT" || tgt.tagName === "TEXTAREA" || tgt.tagName === "SELECT" || tgt.isContentEditable)) {
        return;
      }
      const k = e.key.toLowerCase();
      if (k === "f") {
        e.preventDefault();
        reframeCamera();
      } else if (k === "r") {
        e.preventDefault();
        resetView();
      } else if (e.key === "Backspace") {
        e.preventDefault();
        focusParent();
      } else if (e.code === "Space") {
        e.preventDefault();
        toggleMotion();
      } else if (k === "l") {
        e.preventDefault();
        const idx = LIGHT_ORDER.indexOf(s.lightPreset);
        setLightPreset(LIGHT_ORDER[(idx + 1) % LIGHT_ORDER.length]);
      }
    });
  }

  // ── ANIMATION LOOP ─────────────────────────────────────────────────────────
  function startLoop() {
    if (s.rafId) return;
    s.lastTime = performance.now();
    const tick = (now) => {
      if (!s.active) { s.rafId = 0; return; }
      const dt = Math.min(0.05, Math.max(0.001, (now - s.lastTime) / 1000));
      s.lastTime = now;

      if (s.engine === "orbital") updateOrbitalPositions(dt);
      updateEnergyPulses(dt);
      updateClusterAndBirthPulses(now, dt);

      // Keep headlamp riding with camera & dynamic focusLight illuminating hovered/selected node
      if (s.lights) {
        s.lights.headlamp.position.copy(s.camera.position);
        const p = LIGHT_PRESETS[s.lightPreset] || LIGHT_PRESETS.neon;
        s.lights.sunCore.intensity = p.sunCore[1] * s.lightIntensity * (0.94 + Math.sin(now * 0.0022) * 0.06);
        const fId = s.hoveredId || s.selectedId || s.focusedId;
        const fMesh = fId && s.meshMap[fId];
        if (fMesh && fMesh.visible) {
          s.lights.focusLight.position.copy(fMesh.position);
          s.lights.focusLight.color.copy(_accentColor);
          s.focusLightStrength += (3.8 * s.lightIntensity - s.focusLightStrength) * 0.14;
        } else {
          s.focusLightStrength += (0 - s.focusLightStrength) * 0.12;
        }
        s.lights.focusLight.intensity = s.focusLightStrength;
      }
      // Subtle living corona & starflare rotation on the central Sun
      if (s.sunGlowSprite) {
        const bPulse = 1 + Math.sin(now * 0.0028) * 0.06;
        const br = (s.engine === "neural" ? 12.5 : 15.0) * 6.0 * bPulse * (0.86 + s.lightIntensity * 0.14);
        s.sunGlowSprite.scale.set(br, br, 1);
      }
      if (s.sunFlareSprite) {
        s.sunFlareSprite.material.rotation = (s.sunFlareSprite.material.rotation || 0) + dt * 0.14;
        s.sunFlareSprite.material.opacity = Math.min(0.92, 0.36 + s.lightIntensity * 0.25);
      }

      // Smooth Fly-To interpolation
      if (s.flyAnim) {
        const p = Math.min(1, (now - s.flyAnim.t0) / s.flyAnim.dur);
        const ease = 1 - Math.pow(1 - p, 3);
        s.camera.position.lerpVectors(s.flyAnim.startPos, s.flyAnim.endPos, ease);
        s.controls.target.lerpVectors(s.flyAnim.startTgt, s.flyAnim.endTgt, ease);
        if (p >= 1) s.flyAnim = null;
      }

      s.controls.autoRotate = s.engine === "neural" && s.autoRotate && !s.hoveredId;
      s.controls.autoRotateSpeed = 1.05 * s.speedMultiplier;
      s.controls.update();
      updateViewportOffset(false);

      if (s.styleDirty) applyVisibilityAndColors();
      s.renderer.render(s.scene, s.camera);
      renderLabelsOverlay();

      const dist = s.camera.position.distanceTo(s.controls.target);
      const zRatio = Math.round((s.baseFitDist / Math.max(12, dist)) * 10) / 10;
      if (zRatio !== s.lastZoomReported) {
        s.lastZoomReported = zRatio;
        if (typeof s.callbacks.onZoomChange === "function") s.callbacks.onZoomChange(zRatio);
      }

      s.rafId = requestAnimationFrame(tick);
    };
    s.rafId = requestAnimationFrame(tick);
  }

  function stopLoop() {
    if (s.rafId) {
      cancelAnimationFrame(s.rafId);
      s.rafId = 0;
    }
  }

  // ── PUBLIC API ─────────────────────────────────────────────────────────────
  function rebuildCurrentMode(doReset = true) {
    if (!initRenderer()) return;
    updateDecorVisibility();
    if (s.engine === "neural") buildNeural3DScene();
    else buildOrbital3DScene();
    if (doReset) resetView(true);
  }

  function setGraphData(graph, opts) {
    s.graph = graph || { nodes: [], edges: [], tag_edges: [], solar_nodes: [], solar_edges: [], backlinks: {} };
    if (opts && opts.engine) s.engine = opts.engine === "neural" ? "neural" : "orbital";
    if (opts && opts.solarLevel) s.solarLevel = opts.solarLevel;
    if (opts && typeof opts.showWikilinks === "boolean") s.showWikilinks = opts.showWikilinks;
    if (opts && typeof opts.showTags === "boolean") s.showTags = opts.showTags;
    s.selectedId = null;
    s.focusedId = null;
    s.hoveredId = null;
    computeAdjacency(s.graph);
    rebuildCurrentMode(true);
  }

  function setEngine(engine) {
    const next = engine === "neural" ? "neural" : "orbital";
    if (s.engine === next && s.rootGroup?.children.length) return;
    s.engine = next;
    s.selectedId = s.selectedId && s.bodies[s.selectedId] ? s.selectedId : null;
    s.focusedId = null;
    rebuildCurrentMode(true);
    if (typeof s.callbacks.onOrbitStateChange === "function") {
      s.callbacks.onOrbitStateChange({ engine: s.engine, orbitalPaused: s.orbitalPaused, autoRotate: s.autoRotate });
    }
  }

  function setSolarLevel(lvl) {
    s.solarLevel = ["suns", "planets", "all"].includes(lvl) ? lvl : "all";
    s.styleDirty = true;
  }

  function setShowWikilinks(val) {
    s.showWikilinks = !!val;
    s.styleDirty = true;
  }

  function setShowTags(val) {
    s.showTags = !!val;
    s.styleDirty = true;
  }

  function setFilter(q) {
    s.graphFilter = String(q || "").trim().toLowerCase();
    s.styleDirty = true;
  }

  function focusFirstMatch() {
    if (!s.graphFilter) return null;
    const hit = Object.values(s.bodies).find((b) => isBodyVisible(b) && matchesFilter(b));
    if (hit) flyToBody(hit.id);
    return hit || null;
  }

  function updateClusterAndBirthPulses(now, dt) {
    if (s.clusterHighlightIds && s.clusterHighlightIds.size > 0) {
      if (now > s.clusterHighlightUntil) {
        s.clusterHighlightIds.clear();
        s.styleDirty = true;
      } else {
        const pulse = 1.0 + 0.14 * Math.sin(now * 0.008);
        s.clusterHighlightIds.forEach((id) => {
          const m = s.meshMap[id];
          if (m && m.scale) m.scale.setScalar(pulse);
        });
      }
    }
    if (s.birthPulses && s.birthPulses.length > 0) {
      for (let i = s.birthPulses.length - 1; i >= 0; i--) {
        const bp = s.birthPulses[i];
        bp.age += dt;
        const k = Math.min(1, bp.age / bp.dur);
        bp.mesh.scale.setScalar(1.0 + k * 4.5);
        if (bp.mesh.material) bp.mesh.material.opacity = Math.max(0, 0.92 * (1 - k));
        if (bp.anchor && bp.anchor.position) bp.mesh.position.copy(bp.anchor.position);
        if (bp.age >= bp.dur) {
          try {
            if (bp.mesh.parent) bp.mesh.parent.remove(bp.mesh);
            bp.mesh.geometry?.dispose?.();
            bp.mesh.material?.dispose?.();
          } catch (_) {}
          s.birthPulses.splice(i, 1);
        }
      }
    }
  }

  function highlightCluster(refs) {
    const keys = (Array.isArray(refs) ? refs : []).map((x) => String(x || "").trim().toLowerCase()).filter(Boolean);
    if (!keys.length) return 0;
    const matched = [];
    Object.values(s.bodies || {}).forEach((b) => {
      if (!isBodyVisible(b)) return;
      const hay = `${b.id || ""} ${b.label || ""} ${b.title || ""}`.toLowerCase();
      if (keys.some((k) => hay.includes(k))) matched.push(b.id);
    });
    if (!matched.length) return 0;
    if (matched.length < 4) {
      flyToBody(matched[0]);
      return matched.length;
    }
    s.clusterHighlightIds = new Set(matched);
    s.clusterHighlightUntil = performance.now() + 6500;
    s.styleDirty = true;
    return matched.length;
  }

  function birthNodeLive(nodeSpec) {
    if (!s.scene || !nodeSpec) return null;
    const label = String(nodeSpec.label || nodeSpec.title || "Nova Memória").trim().slice(0, 64);
    const id = String(nodeSpec.id || `live_${Date.now()}`);
    if (s.meshMap[id]) {
      flyToBody(id);
      return id;
    }
    const existing = Object.values(s.bodies || {}).filter((b) => s.meshMap[b.id]);
    const relKey = String(nodeSpec.relatedTo || "").toLowerCase();
    const anchor = (relKey && existing.find((b) => `${b.label || ""} ${b.title || ""}`.toLowerCase().includes(relKey))) || existing[0] || null;
    const basePos = anchor && s.meshMap[anchor.id] ? s.meshMap[anchor.id].position.clone() : new THREE.Vector3(0, 0, 0);
    const ang = Math.random() * Math.PI * 2;
    const pos = basePos.add(new THREE.Vector3(Math.cos(ang) * 18, (Math.random() - 0.5) * 10, Math.sin(ang) * 18));

    const geo = new THREE.SphereGeometry(2.6, 18, 18);
    const mat = new THREE.MeshBasicMaterial({ color: 0x00ff88 });
    const mesh = new THREE.Mesh(geo, mat);
    mesh.position.copy(pos);
    s.scene.add(mesh);
    s.meshMap[id] = mesh;
    s.bodies[id] = { id, label, title: label, kind: "note", group: nodeSpec.group || "memory", visible: true };

    if (anchor && s.meshMap[anchor.id]) {
      const lGeo = new THREE.BufferGeometry().setFromPoints([s.meshMap[anchor.id].position.clone(), pos.clone()]);
      const lMat = new THREE.LineBasicMaterial({ color: 0x00ff88, transparent: true, opacity: 0.72 });
      s.scene.add(new THREE.Line(lGeo, lMat));
    }
    const rGeo = new THREE.RingGeometry(2.8, 3.8, 32);
    const rMat = new THREE.MeshBasicMaterial({ color: 0x00e5ff, side: THREE.DoubleSide, transparent: true, opacity: 0.92 });
    const ring = new THREE.Mesh(rGeo, rMat);
    ring.position.copy(pos);
    if (s.camera) ring.lookAt(s.camera.position);
    s.scene.add(ring);
    s.birthPulses.push({ mesh: ring, anchor: mesh, age: 0, dur: 2.6 });

    s.selectedId = id;
    s.styleDirty = true;
    flyToBody(id);
    return id;
  }

  function selectBody(bodyId) {
    s.selectedId = bodyId && s.bodies[bodyId] ? bodyId : null;
    s.styleDirty = true;
  }

  function setSpeedMultiplier(val) {
    const v = Math.max(0.2, Math.min(5.0, Math.round((Number(val) || 1.0) * 10) / 10));
    s.speedMultiplier = v;
    if (s.controls) s.controls.autoRotateSpeed = 1.05 * s.speedMultiplier;
    if (s.engine === "orbital" && s.orbitalPaused) s.orbitalPaused = false;
    else if (s.engine === "neural" && !s.autoRotate) s.autoRotate = true;
    if (typeof s.callbacks.onOrbitStateChange === "function") {
      s.callbacks.onOrbitStateChange({
        engine: s.engine,
        orbitalPaused: s.orbitalPaused,
        autoRotate: s.autoRotate,
        speedMultiplier: s.speedMultiplier,
      });
    }
    return s.speedMultiplier;
  }

  function toggleMotion() {
    if (s.engine === "orbital") {
      s.orbitalPaused = !s.orbitalPaused;
    } else {
      s.autoRotate = !s.autoRotate;
    }
    if (typeof s.callbacks.onOrbitStateChange === "function") {
      s.callbacks.onOrbitStateChange({
        engine: s.engine,
        orbitalPaused: s.orbitalPaused,
        autoRotate: s.autoRotate,
        speedMultiplier: s.speedMultiplier,
      });
    }
    return {
      engine: s.engine,
      orbitalPaused: s.orbitalPaused,
      autoRotate: s.autoRotate,
      speedMultiplier: s.speedMultiplier,
    };
  }

  function setMotionState(opts) {
    if (opts && typeof opts.orbitalPaused === "boolean") s.orbitalPaused = opts.orbitalPaused;
    if (opts && typeof opts.autoRotate === "boolean") s.autoRotate = opts.autoRotate;
    if (opts && Number.isFinite(Number(opts.speedMultiplier))) {
      s.speedMultiplier = Math.max(0.2, Math.min(5.0, Number(opts.speedMultiplier)));
      if (s.controls) s.controls.autoRotateSpeed = 1.05 * s.speedMultiplier;
    }
  }

  function setLightPreset(preset) {
    const p = LIGHT_PRESETS[preset] ? preset : "neon";
    s.lightPreset = p;
    applyLightPreset();
    if (typeof s.callbacks.onLightStateChange === "function") {
      s.callbacks.onLightStateChange({ lightPreset: s.lightPreset, lightIntensity: s.lightIntensity, showPulses: s.showPulses });
    }
    return s.lightPreset;
  }

  function setLightIntensity(val) {
    const v = Math.max(0.4, Math.min(2.5, Math.round((Number(val) || 1.3) * 10) / 10));
    s.lightIntensity = v;
    applyLightPreset();
    if (typeof s.callbacks.onLightStateChange === "function") {
      s.callbacks.onLightStateChange({ lightPreset: s.lightPreset, lightIntensity: s.lightIntensity, showPulses: s.showPulses });
    }
    return s.lightIntensity;
  }

  function setShowPulses(val) {
    s.showPulses = !!val;
    if (s.pulsePoints) s.pulsePoints.visible = s.showPulses;
    if (typeof s.callbacks.onLightStateChange === "function") {
      s.callbacks.onLightStateChange({ lightPreset: s.lightPreset, lightIntensity: s.lightIntensity, showPulses: s.showPulses });
    }
    return s.showPulses;
  }

  function setLightState(opts) {
    if (opts && LIGHT_PRESETS[opts.lightPreset]) s.lightPreset = opts.lightPreset;
    if (opts && Number.isFinite(Number(opts.lightIntensity))) s.lightIntensity = Math.max(0.4, Math.min(2.5, Number(opts.lightIntensity)));
    if (opts && typeof opts.showPulses === "boolean") s.showPulses = opts.showPulses;
    applyLightPreset();
    if (s.pulsePoints) s.pulsePoints.visible = s.showPulses;
  }

  function setCallbacks(cbs) {
    Object.assign(s.callbacks, cbs || {});
  }

  function activate() {
    if (!initRenderer()) return;
    s.active = true;
    resize();
    updateViewportOffset(true);
    if (!s.rootGroup?.children.length && (s.graph.solar_nodes || []).length) {
      rebuildCurrentMode(true);
    }
    s.styleDirty = true;
    startLoop();
  }

  function deactivate() {
    s.active = false;
    stopLoop();
  }

  function getDebugState() {
    const cam = s.camera ? { x: +s.camera.position.x.toFixed(1), y: +s.camera.position.y.toFixed(1), z: +s.camera.position.z.toFixed(1) } : null;
    const tgt = s.controls ? { x: +s.controls.target.x.toFixed(1), y: +s.controls.target.y.toFixed(1), z: +s.controls.target.z.toFixed(1) } : null;
    const dist = s.camera && s.controls ? +s.camera.position.distanceTo(s.controls.target).toFixed(1) : 0;
    const suns = (s.graph.solar_nodes || []).filter((n) => n.kind === "sun");
    return {
      isWebGL: !!(s.renderer && s.renderer.getContext && s.renderer.getContext()),
      hasOrbitControls: !!s.controls,
      fullViewport: true,
      transparentBg: true,
      canvasWidth: s.width,
      canvasHeight: s.height,
      warpPaused: !!(window.MaxFabioWarpMesh && window.MaxFabioWarpMesh.isExternalPaused && window.MaxFabioWarpMesh.isExternalPaused()),
      engine: s.engine,
      active: s.active,
      nodeCount: Object.keys(s.meshMap).length,
      sunCount: suns.length,
      sunPos: suns.length && s.meshMap[suns[0].id] ? {
        x: +s.meshMap[suns[0].id].position.x.toFixed(1),
        y: +s.meshMap[suns[0].id].position.y.toFixed(1),
        z: +s.meshMap[suns[0].id].position.z.toFixed(1),
      } : null,
      edgeCount: s.engine === "neural" ? s.neuralEdges.length : s.orbitLineEdges.length,
      orbitEdgeCount: (s.graph.solar_edges || []).length,
      wikilinkEdgeCount: (s.graph.edges || []).length,
      tagEdgeCount: (s.graph.tag_edges || []).length,
      cameraPos: cam,
      targetPos: tgt,
      distance: dist,
      zoomRatio: +(s.baseFitDist / Math.max(12, dist)).toFixed(2),
      bounds3D: s.bounds3D,
      orbitalPaused: s.orbitalPaused,
      autoRotate: s.autoRotate,
      speedMultiplier: +s.speedMultiplier.toFixed(2),
      effectiveAutoRotateSpeed: +(1.05 * s.speedMultiplier).toFixed(2),
      lightPreset: s.lightPreset,
      lightIntensity: +s.lightIntensity.toFixed(2),
      showPulses: s.showPulses,
      lightCount: s.lights ? Object.keys(s.lights).length : 0,
      pulseParticleCount: s.pulseMeta.length,
      exposure: s.renderer ? +s.renderer.toneMappingExposure.toFixed(2) : 0,
      simTime: +s.simTime.toFixed(3),
      showWikilinks: s.showWikilinks,
      showTags: s.showTags,
      solarLevel: s.solarLevel,
      focusedId: s.focusedId,
      selectedId: s.selectedId,
    };
  }

  return {
    setCallbacks,
    setGraphData,
    setEngine,
    setSolarLevel,
    setShowWikilinks,
    setShowTags,
    setFilter,
    focusFirstMatch,
    highlightCluster,
    birthNodeLive,
    toggleMotion,
    setMotionState,
    setSpeedMultiplier,
    setLightPreset,
    setLightIntensity,
    setShowPulses,
    setLightState,
    selectBody,
    flyToBody,
    reframeCamera,
    resetView,
    focusParent,
    zoomStep,
    activate,
    deactivate,
    resize,
    redraw: () => { s.styleDirty = true; },
    refreshTheme: () => { refreshAccentColor(); s.styleDirty = true; },
    getDebugState,
  };
}

window.ObsidianGraph3D = createObsidianGraph3D();
window.dispatchEvent(new CustomEvent("obsidian-graph3d-ready"));
