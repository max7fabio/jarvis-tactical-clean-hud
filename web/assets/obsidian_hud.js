/* ============================================================================
   JARVIS TACTICAL CLEAN HUD // OBSIDIAN 3D WEBGL HUD CONTROLLER + SEPARATE STUDIO MODAL
   - Delega toda renderização 3D WebGL (Three.js + OrbitControls) ao módulo
     /assets/obsidian_graph3d.js (100% offline).
   - 1) 🪐 ORBITAL 3D — Sistema Solar 3D (Sol = Raiz do Vault, Planetas = Pastas,
        Subplanetas = Subpastas, Luas = Arquivos, rotação lenta pausável).
   - 2) 🧠 NEURAL 3D — Grafo force-directed real em X, Y e Z com [[wikilinks]],
        #tags compartilhadas e hierarquia de pastas.
   - 3) #obsidian-studio-modal — Menu separado em z-index 9850 (Lição #16 intacta!).
   ============================================================================ */
(function () {
  "use strict";

  const STATE_KEY = "maxfabio_obsidian_state_v5";

  function loadState() {
    try {
      const d = JSON.parse(localStorage.getItem(STATE_KEY) || "{}");
      if (d && typeof d === "object") return d;
    } catch (_) {}
    return {};
  }
  function saveState(patch) {
    Object.assign(state, patch || {});
    try {
      localStorage.setItem(STATE_KEY, JSON.stringify({
        vaultId: state.vaultId,
        openTabs: state.openTabs,
        activePath: state.activePath,
        editMode: state.editMode,
        viewEngine: state.viewEngine,
        solarLevel: state.solarLevel,
        showWikilinks: state.showWikilinks,
        showTags: state.showTags,
        orbitalPaused: state.orbitalPaused,
        autoRotate: state.autoRotate,
        speedMultiplier: state.speedMultiplier,
        lightPreset: state.lightPreset,
        lightIntensity: state.lightIntensity,
        showPulses: state.showPulses,
      }));
    } catch (_) {}
  }

  const SPEED_PRESETS = [0.5, 1.0, 2.0, 3.0, 5.0];
  const LIGHT_PRESETS = [
    { id: "neon", label: "💡 NEON", toast: "💡 Iluminação: NEON (Ciano + Magenta)" },
    { id: "solar", label: "☀️ SOLAR", toast: "☀️ Iluminação: SOLAR (Ouro + Âmbar)" },
    { id: "studio", label: "💎 STUDIO", toast: "💎 Iluminação: STUDIO (CAD Ultra-Claro)" },
    { id: "cosmos", label: "🌌 COSMOS", toast: "🌌 Iluminação: COSMOS (Violeta + Ciano)" },
  ];
  const saved = loadState();
  const state = {
    vaults: [],
    vaultId: saved.vaultId || "",
    currentVault: null,
    tree: [],
    openTabs: Array.isArray(saved.openTabs) ? saved.openTabs : [],
    activePath: saved.activePath || "",
    note: null,
    editMode: !!saved.editMode,
    searchHits: null,
    skills: [],

    // Shared 3D Graph Controls
    viewEngine: saved.viewEngine === "neural" ? "neural" : "orbital", // "orbital" | "neural"
    solarLevel: ["suns", "planets", "all"].includes(saved.solarLevel) ? saved.solarLevel : "all",
    showWikilinks: saved.showWikilinks !== false,
    showTags: saved.showTags !== false,
    orbitalPaused: !!saved.orbitalPaused,
    autoRotate: saved.autoRotate !== false,
    speedMultiplier: Number.isFinite(Number(saved.speedMultiplier)) ? Math.max(0.2, Math.min(5.0, Number(saved.speedMultiplier))) : 1.0,
    lightPreset: LIGHT_PRESETS.some((p) => p.id === saved.lightPreset) ? saved.lightPreset : "neon",
    lightIntensity: Number.isFinite(Number(saved.lightIntensity)) ? Math.max(0.4, Math.min(2.5, Number(saved.lightIntensity))) : 1.3,
    showPulses: saved.showPulses !== false,
    graphFilter: "",
    expanded: false,
    graph: { nodes: [], edges: [], tag_edges: [], solar_nodes: [], solar_edges: [], clusters: [], backlinks: {} },
    bodies: {},
    parentMap: {},

    focusedBodyId: null,
    selectedId: null,
    stageActive: false,
    initialized: false,
    modalTab: "notes",
    callbacksBound: false,
  };

  function el(id) { return document.getElementById(id); }
  function escHtml(s) {
    return String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function setStatus(msg, isErr) {
    const st = el("obs-status-text");
    if (!st) return;
    st.textContent = msg;
    st.style.color = isErr ? "#FF7878" : "";
  }
  function uiClickSfx() {
    try { if (typeof window.playSfx === "function") window.playSfx("click"); } catch (_) {}
  }
  let _toastTimer = 0;
  function showGraphToast(msg) {
    const t = el("obs-graph-toast");
    if (!t || !msg) return;
    t.textContent = msg;
    t.classList.add("show");
    clearTimeout(_toastTimer);
    _toastTimer = setTimeout(() => t.classList.remove("show"), 1800);
  }

  // ── 1. OBSIDIAN FLAVORED MARKDOWN ──────────────────────────────────────────
  function inlineFmt(s) {
    return s
      .replace(/%%[\s\S]*?%%/g, "")
      .replace(/`([^`\n]+)`/g, "<code>$1</code>")
      .replace(/==([^=\n]+)==/g, '<mark class="obs-hl">$1</mark>')
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*]+)\*/g, "<em>$1</em>")
      .replace(/!\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|([^\]]+))?\]\]/g, (_, t, a) => `<a class="obs-wikilink" data-wikilink="${t.trim()}" onclick="window.ObsidianHUD.openWikilink(this.dataset.wikilink)">📎 ${(a || t).trim()}</a>`)
      .replace(/\[\[([^\]|#]+)(?:#([^\]|]+))?(?:\|([^\]]+))?\]\]/g, (_, t, _s, a) => `<a class="obs-wikilink" data-wikilink="${t.trim()}" onclick="window.ObsidianHUD.openWikilink(this.dataset.wikilink)">${(a || t).trim()}</a>`);
  }
  function renderObsidianMarkdown(md) {
    let text = escHtml(md || "").replace(/%%[\s\S]*?%%/g, "");
    const codeBlocks = [];
    text = text.replace(/```([\w-]*)\n([\s\S]*?)```/g, (_, _l, code) => { codeBlocks.push(`<pre><code>${code}</code></pre>`); return `\u0000CODE_${codeBlocks.length - 1}\u0000`; });
    const out = [];
    let inList = false, inCallout = false, cLines = [], cType = "note", cTitle = "";
    const closeList = () => { if (inList) { out.push("</ul>"); inList = false; } };
    const closeCallout = () => {
      if (!inCallout) return;
      out.push(`<div class="obs-callout type-${escHtml(cType)}"><div class="obs-callout-title">${cTitle || cType}</div><div>${cLines.map(inlineFmt).join("<br/>")}</div></div>`);
      inCallout = false; cLines = [];
    };
    for (const raw of text.split(/\r?\n/)) {
      const line = raw.trim();
      if (inCallout) { if (line.startsWith("&gt;")) { cLines.push(line.replace(/^&gt;\s?/, "")); continue; } closeCallout(); }
      if (!line) { closeList(); continue; }
      const cm = line.match(/^&gt;\s*\[!([a-zA-Z-]+)\][+-]?\s*(.*)$/);
      if (cm) { closeList(); inCallout = true; cType = cm[1].toLowerCase(); cTitle = (cm[2] || cm[1]).trim(); continue; }
      if (/^\u0000CODE_\d+\u0000$/.test(line)) { closeList(); out.push(line); continue; }
      if (line.startsWith("### ")) { closeList(); out.push(`<h3>${inlineFmt(line.slice(4))}</h3>`); continue; }
      if (line.startsWith("## ")) { closeList(); out.push(`<h2>${inlineFmt(line.slice(3))}</h2>`); continue; }
      if (line.startsWith("# ")) { closeList(); out.push(`<h1>${inlineFmt(line.slice(2))}</h1>`); continue; }
      if (line.startsWith("&gt; ")) { closeList(); out.push(`<blockquote>${inlineFmt(line.slice(5))}</blockquote>`); continue; }
      const task = line.match(/^[-*]\s+\[([ xX])\]\s+(.*)$/);
      if (task) { if (!inList) { out.push("<ul>"); inList = true; } out.push(`<li class="obs-task">${task[1].toLowerCase() === "x" ? "☑" : "☐"} ${inlineFmt(task[2])}</li>`); continue; }
      if (/^[-*]\s+/.test(line)) { if (!inList) { out.push("<ul>"); inList = true; } out.push(`<li>${inlineFmt(line.replace(/^[-*]\s+/, ""))}</li>`); continue; }
      closeList(); out.push(`<p>${inlineFmt(line)}</p>`);
    }
    closeCallout(); closeList();
    let html = out.join("\n");
    codeBlocks.forEach((b, i) => { html = html.replace(`\u0000CODE_${i}\u0000`, b); });
    return html || `<p style="color:var(--text-dim);">Nota vazia.</p>`;
  }

  // ── 2. MODAL SEPARADO (#obsidian-studio-modal) ─────────────────────────────
  function ensureStudioModal() {
    if (el("obsidian-studio-modal")) return;
    const wrap = document.createElement("div");
    wrap.innerHTML = `
      <div id="obsidian-studio-modal" class="brs-modal-backdrop" onclick="if(event.target===this) window.ObsidianHUD.closeStudioModal()">
        <div class="brs-modal-card obs-studio-card">
          <div class="brs-modal-head">
            <h3>🔮 OBSIDIAN STUDIO — NOTAS, VAULTS &amp; SKILLS (7)</h3>
            <button class="brs-modal-close" type="button" onclick="window.ObsidianHUD.closeStudioModal()">✕ FECHAR</button>
          </div>
          <div class="obs-studio-body">
            <div class="obs-studio-tabs">
              <button class="obs-st-tab active" data-obstab="notes" type="button" onclick="window.ObsidianHUD.switchStudioTab('notes')">📄 NOTAS &amp; EDITOR</button>
              <button class="obs-st-tab" data-obstab="vaults" type="button" onclick="window.ObsidianHUD.switchStudioTab('vaults')">⚙ VAULTS &amp; CONEXÕES</button>
              <button class="obs-st-tab" data-obstab="skills" type="button" onclick="window.ObsidianHUD.switchStudioTab('skills')">✨ SKILLS &amp; RECURSOS (7)</button>
            </div>
            <div id="obs-st-pane-notes" class="obs-st-pane active">
              <div id="obs-notes-ro-banner" class="obs-ro-banner"></div>
              <div class="obs-notes-grid">
                <div class="obs-col">
                  <div class="obs-col-head"><span>📂 ARQUIVOS</span><div style="display:inline-flex; gap:3px;"><button id="obs-daily-btn" class="obs-mini-btn" type="button" onclick="window.ObsidianHUD.openDailyNote()">📅</button><button id="obs-new-note-btn" class="obs-mini-btn" type="button" onclick="window.ObsidianHUD.createNewNote()">+ NOTA</button></div></div>
                  <div class="obs-vault-box"><select id="obs-modal-vault-select" class="obs-select" onchange="window.ObsidianHUD.selectVault(this.value, true)"></select><span id="obs-modal-mode-badge" class="obs-mode-badge">✎ LEITURA / ESCRITA</span><input id="obs-search-input" class="obs-input" type="search" placeholder="Buscar texto ou #tag..." oninput="window.ObsidianHUD.onSearchInput(this.value)" /></div>
                  <div id="obs-tree-list" class="obs-tree-scroll"></div>
                </div>
                <div class="obs-col">
                  <div id="obs-open-tabs" class="obs-tabs-bar"></div>
                  <div class="obs-note-toolbar"><div class="obs-note-meta"><span id="obs-note-path" class="obs-note-path">Selecione uma nota na árvore</span><div id="obs-fm-tags" class="obs-fm-tags"></div></div><div class="obs-toolbar-btns"><button id="obs-mode-toggle" class="obs-mini-btn" type="button" onclick="window.ObsidianHUD.toggleEditMode()">✏️ EDITAR</button><button id="obs-save-btn" class="obs-mini-btn active" type="button" onclick="window.ObsidianHUD.saveCurrentNote()">💾 SALVAR</button></div></div>
                  <div class="obs-note-body"><div id="obs-md-preview" class="obs-md-preview"></div><textarea id="obs-md-editor" class="obs-md-editor" spellcheck="false" placeholder="Conteúdo Markdown..."></textarea></div>
                  <div class="obs-status-foot"><span id="obs-status-text">Pronto.</span><span>Obsidian Bridge #56</span></div>
                </div>
                <div class="obs-col"><div class="obs-col-head"><span>↩ BACKLINKS</span></div><div id="obs-backlinks-list" class="obs-tree-scroll"></div><div class="obs-col-head"><span>🔗 LINKS DE SAÍDA</span></div><div id="obs-outlinks-list" class="obs-tree-scroll" style="max-height:42%;"></div></div>
              </div>
            </div>
            <div id="obs-st-pane-vaults" class="obs-st-pane">
              <div class="obs-scroll-pane"><div id="obs-vault-cards" class="obs-vault-cards"></div>
                <div class="obs-connect-box"><strong style="font-family:var(--font-mono); font-size:0.74rem; color:var(--active-accent);">➕ CONECTAR NOVA PASTA DE VAULT DO OBSIDIAN</strong>
                  <div class="obs-form-row"><label class="obs-form-lbl">Nome do Vault<input id="obs-cfg-name" class="obs-input" type="text" placeholder="Ex: Meu Segundo Cérebro" /></label><label class="obs-form-lbl">Modo de Proteção<select id="obs-cfg-ro" class="obs-select"><option value="true">🔒 Somente-Leitura (Protegido)</option><option value="false">✎ Leitura e Escrita</option></select></label></div>
                  <label class="obs-form-lbl">Caminho completo da pasta no PC<input id="obs-cfg-path" class="obs-input" type="text" placeholder="Ex: G:\Ollama Local\Obsidian_Vaults\MeuVault" /></label>
                  <div style="display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:8px;"><label class="obs-inline-check"><input id="obs-cfg-create" type="checkbox" checked /> Criar pasta se não existir</label><button class="obs-mini-btn active" type="button" onclick="window.ObsidianHUD.connectVaultSubmit()">💾 CONECTAR VAULT</button></div>
                  <div id="obs-cfg-msg" style="font-family:var(--font-mono); font-size:0.68rem; color:var(--text-dim);"></div>
                </div>
              </div>
            </div>
            <div id="obs-st-pane-skills" class="obs-st-pane">
              <div class="obs-scroll-pane">
                <div id="obs-sk-ro-banner" class="obs-ro-banner"></div>
                <div class="obs-actions-bar"><strong style="width:100%; font-family:var(--font-mono); font-size:0.72rem; color:var(--active-accent);">⚡ AÇÕES RÁPIDAS NO VAULT ATIVO (OBSIDIAN SKILLS)</strong><button id="obs-sk-daily-btn" class="obs-mini-btn active" type="button" onclick="window.ObsidianHUD.openDailyNote()">📅 Abrir / Criar Nota Diária</button><button id="obs-sk-canvas-btn" class="obs-mini-btn" type="button" onclick="window.ObsidianHUD.createCanvasWizard()">🧩 Gerar JSON Canvas (.canvas)</button><button id="obs-sk-base-btn" class="obs-mini-btn" type="button" onclick="window.ObsidianHUD.createBaseWizard()">🗂 Gerar Obsidian Base (.base)</button><button class="obs-mini-btn" type="button" onclick="window.ObsidianHUD.closeStudioModal(); window.setCenterStageView('obsidian');">🪐 Ver Grafo Orbital / Neural</button></div>
                <div id="obs-skill-detail" class="obs-skill-detail"></div>
                <div id="obs-skills-grid" class="obs-skills-grid"></div>
              </div>
            </div>
          </div>
        </div>
      </div>`;
    document.body.appendChild(wrap);
  }
  function openStudioModal(tab) {
    uiClickSfx();
    ensureStudioModal();
    el("obsidian-studio-modal")?.classList.add("open");
    switchStudioTab(tab || state.modalTab || "notes");
    if (!state.initialized) initData().catch((e) => setStatus("Erro: " + e.message, true));
    else { syncVaultSelects(); renderVaultCards(); renderTree(); renderTabs(); renderNoteView(); }
    if (tab === "skills" || !state.skills.length) loadSkills();
  }
  function closeStudioModal() { uiClickSfx(); el("obsidian-studio-modal")?.classList.remove("open"); if (state.stageActive) startGraphLoop(); }
  function switchStudioTab(tab) {
    uiClickSfx();
    state.modalTab = tab || "notes";
    document.querySelectorAll(".obs-st-tab").forEach((b) => b.classList.toggle("active", b.getAttribute("data-obstab") === state.modalTab));
    document.querySelectorAll(".obs-st-pane").forEach((p) => p.classList.toggle("active", p.id === `obs-st-pane-${state.modalTab}`));
    if (state.modalTab === "vaults") renderVaultCards();
    if (state.modalTab === "skills" && !state.skills.length) loadSkills();
    updateVaultModeUI();
  }

  // ── 3. VAULTS & NOTES API ──────────────────────────────────────────────────
  function findFirstWritableVault() {
    return state.vaults.find((v) => !v.read_only) || null;
  }
  function switchToWritableVault() {
    const rw = findFirstWritableVault();
    if (rw) selectVault(rw.id, true);
  }
  function guardWritable(actionLabel) {
    if (!state.currentVault?.read_only) return true;
    uiClickSfx();
    const rw = findFirstWritableVault();
    const vname = state.currentVault?.name || state.vaultId;
    const msg = rw
      ? `Vault '${vname}' está em 🔒 Somente-Leitura — clique em 'Ir p/ ${rw.name}' ou 'Liberar Escrita' acima para ${actionLabel}.`
      : `Vault '${vname}' está em 🔒 Somente-Leitura — clique em 'Liberar Escrita' acima para ${actionLabel}.`;
    setStatus(msg, true);
    showGraphToast(`🔒 Vault '${vname}' protegido (Somente-Leitura)`);
    ["obs-notes-ro-banner", "obs-sk-ro-banner"].forEach((id) => {
      const bn = el(id);
      if (bn) { bn.classList.add("pulse"); setTimeout(() => bn.classList.remove("pulse"), 900); }
    });
    return false;
  }
  function syncVaultSelects() {
    const opts = state.vaults.map((v) => `<option value="${escHtml(v.id)}">${escHtml(v.name)} ${v.read_only ? "🔒 RO" : "✎ RW"} (${v.note_count})</option>`).join("");
    ["obs-graph-vault-select", "obs-modal-vault-select"].forEach((id) => { const s = el(id); if (s) { s.innerHTML = opts; if (state.vaultId) s.value = state.vaultId; } });
    updateVaultModeUI();
  }
  function updateVaultModeUI() {
    const ro = !!(state.currentVault && state.currentVault.read_only);
    const rw = findFirstWritableVault();
    const vname = state.currentVault?.name || state.vaultId || "Vault";
    ["obs-vault-mode-badge", "obs-modal-mode-badge"].forEach((id) => { const b = el(id); if (b) { b.classList.toggle("ro", ro); b.textContent = ro ? "🔒 SOMENTE-LEITURA" : "✎ LEITURA / ESCRITA"; } });
    // Keep action buttons clickable with visual RO cue + explanatory banner instead of dead disabled!
    ["obs-new-note-btn", "obs-daily-btn", "obs-sk-daily-btn", "obs-sk-canvas-btn", "obs-sk-base-btn"].forEach((id) => {
      const b = el(id);
      if (b) {
        b.disabled = false;
        b.classList.toggle("ro-locked", ro);
        b.title = ro ? `Vault '${vname}' está em Somente-Leitura (clique para ver como liberar ou trocar de Vault)` : "";
      }
    });
    const sb = el("obs-save-btn"); if (sb) { sb.disabled = ro || !state.activePath; sb.textContent = ro ? "🔒 BLOQUEADO" : "💾 SALVAR"; }
    const ed = el("obs-md-editor"); if (ed) ed.disabled = ro;
    const bannerHtml = ro
      ? `<span>🔒 Vault <strong>${escHtml(vname)}</strong> está em <strong>Somente-Leitura</strong> (proteção ativa).</span><div class="obs-ro-actions">${rw ? `<button class="obs-mini-btn active" type="button" onclick="window.ObsidianHUD.switchToWritableVault()">✎ Ir p/ ${escHtml(rw.name)} (Escrita)</button>` : ""}<button class="obs-mini-btn" type="button" onclick="window.ObsidianHUD.toggleVaultRO('${escHtml(state.vaultId)}', false)">🔓 Liberar Escrita neste Vault</button></div>`
      : "";
    ["obs-notes-ro-banner", "obs-sk-ro-banner"].forEach((id) => {
      const bn = el(id);
      if (bn) { bn.classList.toggle("show", ro); bn.innerHTML = bannerHtml; }
    });
  }
  async function loadVaults() {
    const res = await fetch("/api/obsidian/vaults", { cache: "no-store" }).then((r) => r.json());
    if (!res || !res.ok) throw new Error((res && res.error) || "Falha ao listar Vaults");
    state.vaults = res.vaults || [];
    if (!state.vaults.some((v) => v.id === state.vaultId)) state.vaultId = (state.vaults.find((v) => v.default) || state.vaults[0] || {}).id || "";
    state.currentVault = state.vaults.find((v) => v.id === state.vaultId) || null;
    syncVaultSelects(); renderVaultCards();
  }
  function renderVaultCards() {
    const host = el("obs-vault-cards"); if (!host) return;
    host.innerHTML = state.vaults.map((v) => {
      const a = v.id === state.vaultId;
      return `<div class="obs-vault-card ${a ? "active" : ""}"><div class="obs-vault-card-head"><strong style="font-size:0.86rem;">🔮 ${escHtml(v.name)}</strong><span class="obs-mode-badge ${v.read_only ? "ro" : ""}">${v.read_only ? "🔒 RO" : "✎ RW"}</span></div><div class="obs-vault-path">${escHtml(v.path)} · <span style="white-space:nowrap;"><strong>${v.note_count}</strong>&nbsp;notas</span></div><div style="display:flex; flex-wrap:wrap; gap:6px;"><button class="obs-mini-btn ${a ? "active" : ""}" type="button" onclick="window.ObsidianHUD.selectVault('${escHtml(v.id)}', true)">${a ? "✓ ATIVO" : "USAR VAULT"}</button><button class="obs-mini-btn" type="button" onclick="window.ObsidianHUD.toggleVaultRO('${escHtml(v.id)}', ${v.read_only ? "false" : "true"})">${v.read_only ? "✎ Liberar Escrita" : "🔒 Proteger (RO)"}</button><button class="obs-mini-btn danger" type="button" onclick="window.ObsidianHUD.disconnectVault('${escHtml(v.id)}')">✕ Desconectar</button></div></div>`;
    }).join("");
  }
  async function selectVault(vaultId, openFirst = true) {
    uiClickSfx();
    state.vaultId = vaultId; state.currentVault = state.vaults.find((v) => v.id === vaultId) || null;
    state.searchHits = null; state.openTabs = []; state.activePath = ""; state.note = null; state.focusedBodyId = null; state.selectedId = null; state.hoveredId = null;
    if (el("obs-search-input")) el("obs-search-input").value = "";
    saveState({ vaultId, openTabs: [], activePath: "" }); syncVaultSelects(); renderVaultCards();
    await Promise.all([loadTree(), loadGraph()]); resetView(true);
    showGraphToast(`🔮 Vault: ${state.currentVault ? state.currentVault.name : vaultId}`);
    if (openFirst) { const first = findFirstNote(state.tree); if (first) await openNote(first.path, false); else renderNoteEmpty(); }
  }
  async function connectVaultSubmit() {
    uiClickSfx();
    const name = (el("obs-cfg-name")?.value || "").trim(), path = (el("obs-cfg-path")?.value || "").trim();
    const readOnly = (el("obs-cfg-ro")?.value || "true") === "true", createIfMissing = !!el("obs-cfg-create")?.checked;
    const msgEl = el("obs-cfg-msg");
    if (!name || !path) { if (msgEl) { msgEl.style.color = "#FF7878"; msgEl.textContent = "Preencha Nome e Caminho."; } return; }
    const res = await fetch("/api/obsidian/vaults", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, path, read_only: readOnly, create_if_missing: createIfMissing }) }).then((r) => r.json());
    if (!res.ok) { if (msgEl) { msgEl.style.color = "#FF7878"; msgEl.textContent = res.error || "Erro"; } return; }
    if (msgEl) { msgEl.style.color = "#00FF88"; msgEl.textContent = `✅ ${res.message}`; }
    await loadVaults(); if (res.vault?.id) await selectVault(res.vault.id, true);
    if (el("obs-cfg-name")) el("obs-cfg-name").value = ""; if (el("obs-cfg-path")) el("obs-cfg-path").value = "";
  }
  async function toggleVaultRO(id, nextRo) {
    uiClickSfx();
    const res = await fetch("/api/obsidian/vaults/action", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action: "toggle_ro", id, read_only: nextRo }) }).then((r) => r.json());
    if (res.ok) { await loadVaults(); setStatus(res.message); showGraphToast(res.message); }
  }
  async function disconnectVault(id) {
    uiClickSfx();
    const res = await fetch("/api/obsidian/vaults/action", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action: "delete", id }) }).then((r) => r.json());
    if (res.ok) { await loadVaults(); await selectVault(state.vaultId, true); setStatus(res.message); }
  }
  function findFirstNote(nodes) { for (const n of nodes || []) { if (n.type !== "folder") return n; const h = findFirstNote(n.children); if (h) return h; } return null; }
  async function loadTree() { const res = await fetch(`/api/obsidian/tree?vault=${encodeURIComponent(state.vaultId)}&depth=5`, { cache: "no-store" }).then((r) => r.json()); if (res?.ok) { state.tree = res.tree || []; renderTree(); } }
  function renderTree() {
    const host = el("obs-tree-list"); if (!host) return;
    if (Array.isArray(state.searchHits)) { host.innerHTML = state.searchHits.map((h) => `<button class="obs-search-hit" type="button" data-path="${escHtml(h.path)}" onclick="window.ObsidianHUD.openNote(this.dataset.path)"><strong>${escHtml(h.title)}</strong><small>${escHtml(h.snippet || h.path)}</small></button>`).join("") || `<div style="padding:8px; font-size:0.72rem; color:var(--text-dim);">Nada encontrado.</div>`; return; }
    const parts = [];
    const walk = (items, d) => { for (const it of items || []) { const p = d * 10; if (it.type === "folder") { parts.push(`<div class="obs-folder-hdr" style="padding-left:${6 + p}px;">📁 ${escHtml(it.name)}</div>`); walk(it.children, d + 1); } else { parts.push(`<button class="obs-note-item ${it.path === state.activePath ? "active" : ""}" style="padding-left:${8 + p}px;" type="button" data-path="${escHtml(it.path)}" onclick="window.ObsidianHUD.openNote(this.dataset.path)">${it.type === "canvas" ? "🧩" : it.type === "base" ? "🗂" : "📄"} ${escHtml(it.title || it.name)}</button>`); } } };
    walk(state.tree, 0); host.innerHTML = parts.join("") || `<div style="padding:8px; font-size:0.72rem; color:var(--text-dim);">Vault vazio.</div>`;
  }
  let searchTimer = 0;
  function onSearchInput(val) {
    clearTimeout(searchTimer); const q = (val || "").trim();
    if (!q) { state.searchHits = null; renderTree(); return; }
    searchTimer = setTimeout(async () => { const res = await fetch(`/api/obsidian/search?vault=${encodeURIComponent(state.vaultId)}&q=${encodeURIComponent(q)}&limit=30`, { cache: "no-store" }).then((r) => r.json()); if (res?.ok) { state.searchHits = res.hits || []; renderTree(); } }, 180);
  }
  async function openNote(relPath, openModal = false) {
    if (!state.vaultId || !relPath) return;
    if (openModal) openStudioModal("notes");
    const res = await fetch(`/api/obsidian/note?vault=${encodeURIComponent(state.vaultId)}&path=${encodeURIComponent(relPath)}`, { cache: "no-store" }).then((r) => r.json());
    if (!res?.ok) return setStatus(res?.error || "Erro ao ler nota", true);
    state.note = res; state.activePath = res.path;
    if (openModal) state.selectedId = res.path;
    if (!state.openTabs.includes(res.path)) { state.openTabs.push(res.path); if (state.openTabs.length > 8) state.openTabs.shift(); }
    saveState({ openTabs: state.openTabs, activePath: state.activePath });
    if (openModal) withGraph3D((g) => g.selectBody && g.selectBody(res.path));
    renderTabs(); renderTree(); renderNoteView(); renderLinksPanel(res.backlinks || [], res.links || []); updateSelectedCard(); updateVaultModeUI();
  }
  async function openWikilink(target) {
    const low = (target || "").trim().toLowerCase();
    const hit = (state.graph.nodes || []).find((n) => !n.missing && n.path && (n.label.toLowerCase() === low || n.path.toLowerCase() === low || n.path.toLowerCase().endsWith("/" + low + ".md") || n.path.toLowerCase() === low + ".md"));
    if (hit?.path) await openNote(hit.path);
  }
  function closeTab(relPath, ev) {
    if (ev) ev.stopPropagation();
    state.openTabs = state.openTabs.filter((p) => p !== relPath);
    if (state.activePath === relPath) { const nx = state.openTabs[state.openTabs.length - 1] || ""; state.activePath = nx; if (nx) openNote(nx); else renderNoteEmpty(); }
    saveState({ openTabs: state.openTabs, activePath: state.activePath }); renderTabs();
  }
  function renderTabs() { const h = el("obs-open-tabs"); if (h) h.innerHTML = state.openTabs.map((p) => `<div class="obs-tab ${p === state.activePath ? "active" : ""}" data-path="${escHtml(p)}" onclick="window.ObsidianHUD.openNote(this.dataset.path)"><span>${escHtml(p.split("/").pop())}</span><span class="obs-tab-close" data-path="${escHtml(p)}" onclick="window.ObsidianHUD.closeTab(this.dataset.path, event)">✕</span></div>`).join("") || `<span style="font-family:var(--font-mono); font-size:0.62rem; color:var(--text-dim);">Nenhuma aba aberta</span>`; }
  function renderNoteEmpty() { if (el("obs-note-path")) el("obs-note-path").textContent = "Selecione uma nota na árvore"; if (el("obs-fm-tags")) el("obs-fm-tags").innerHTML = ""; if (el("obs-md-preview")) el("obs-md-preview").innerHTML = `<p style="color:var(--text-dim);">Nenhuma nota selecionada.</p>`; if (el("obs-md-editor")) el("obs-md-editor").value = ""; renderLinksPanel([], []); updateVaultModeUI(); }
  function renderNoteView() {
    const n = state.note; if (!n) return renderNoteEmpty();
    if (el("obs-note-path")) el("obs-note-path").textContent = `${n.path} · ${n.modified || ""}`;
    if (el("obs-fm-tags")) el("obs-fm-tags").innerHTML = (n.tags || []).map((t) => `<span class="obs-tag-chip">#${escHtml(t)}</span>`).join("");
    const prev = el("obs-md-preview"), ed = el("obs-md-editor");
    if (prev) {
      if (n.ext === ".canvas" && n.parsed_json) prev.innerHTML = `<div class="obs-callout type-info"><div class="obs-callout-title">🧩 JSON CANVAS 1.0</div><div>${(n.parsed_json.nodes || []).length} nós · ${(n.parsed_json.edges || []).length} conexões</div></div><pre><code>${escHtml(JSON.stringify(n.parsed_json, null, 2))}</code></pre>`;
      else if (n.ext === ".base") prev.innerHTML = `<div class="obs-callout type-tip"><div class="obs-callout-title">🗂 OBSIDIAN BASE (.base)</div><div>YAML estruturado.</div></div><pre><code>${escHtml(n.raw || "")}</code></pre>`;
      else prev.innerHTML = renderObsidianMarkdown(n.body || "");
    }
    if (ed) ed.value = n.raw || "";
    const showEdit = state.editMode && !n.read_only;
    if (prev) prev.style.display = showEdit ? "none" : "block";
    if (ed) ed.style.display = showEdit ? "block" : "none";
    const mb = el("obs-mode-toggle"); if (mb) { mb.textContent = showEdit ? "👁 PRÉVIA" : "✏️ EDITAR"; mb.disabled = !!n.read_only; }
  }
  function renderLinksPanel(bl, ol) {
    if (el("obs-backlinks-list")) el("obs-backlinks-list").innerHTML = bl.length ? bl.map((b) => `<button class="obs-note-item" type="button" data-path="${escHtml(b.path)}" onclick="window.ObsidianHUD.openNote(this.dataset.path)">↩ ${escHtml(b.title)}</button>`).join("") : `<div style="padding:6px; font-size:0.68rem; color:var(--text-dim);">Sem backlinks.</div>`;
    if (el("obs-outlinks-list")) el("obs-outlinks-list").innerHTML = ol.length ? ol.map((l) => `<button class="obs-note-item" type="button" data-target="${escHtml(l.target)}" onclick="window.ObsidianHUD.openWikilink(this.dataset.target)">${l.exists ? "🔗" : "◌"} ${escHtml(l.target)}</button>`).join("") : `<div style="padding:6px; font-size:0.68rem; color:var(--text-dim);">Sem links.</div>`;
  }
  function toggleEditMode() {
    if (!guardWritable("editar notas")) return;
    uiClickSfx();
    state.editMode = !state.editMode;
    saveState({ editMode: state.editMode });
    renderNoteView();
  }
  async function saveCurrentNote() {
    if (!guardWritable("salvar alterações")) return;
    if (!state.activePath) return;
    uiClickSfx();
    const res = await fetch("/api/obsidian/note", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ vault: state.vaultId, path: state.activePath, content: el("obs-md-editor")?.value || "", mode: "overwrite", confirm_overwrite: true }) }).then((r) => r.json());
    if (!res.ok) return setStatus(res.error || "Erro", true);
    setStatus(`Salvo: ${res.path}`); await Promise.all([openNote(res.path), loadGraph()]);
  }
  async function createNewNote() {
    if (!guardWritable("criar uma nota")) return;
    uiClickSfx();
    const rel = window.prompt("Caminho da nova nota (.md):", "02 - Ideias/Nova Nota.md"); if (!rel) return;
    const title = rel.split("/").pop().replace(/\.md$/i, "");
    const res = await fetch("/api/obsidian/note", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ vault: state.vaultId, path: rel, content: `---\ntitle: ${title}\ntags: [nota]\n---\n\n# ${title}\n\nConecte com [[Home]].\n`, mode: "create" }) }).then((r) => r.json());
    if (!res.ok) return setStatus(res.error || "Erro", true);
    await loadVaults(); await Promise.all([loadTree(), loadGraph()]); await openNote(res.path, true); state.editMode = true; renderNoteView();
  }
  async function openDailyNote() {
    if (!guardWritable("abrir/criar a Nota Diária")) return;
    uiClickSfx();
    const res = await fetch("/api/obsidian/daily", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ vault: state.vaultId }) }).then((r) => r.json());
    if (!res.ok) return setStatus(res.error || "Erro", true);
    await loadVaults(); await Promise.all([loadTree(), loadGraph()]); await openNote(res.path, true); switchStudioTab("notes");
  }
  async function createCanvasWizard() {
    if (!guardWritable("gerar um JSON Canvas (.canvas)")) return;
    uiClickSfx();
    const title = window.prompt("Título do novo JSON Canvas (.canvas):", "Mapa do Ecossistema"); if (!title) return;
    const res = await fetch("/api/obsidian/canvas", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ vault: state.vaultId, title }) }).then((r) => r.json());
    if (!res.ok) return setStatus(res.error || "Erro", true);
    await loadVaults(); await Promise.all([loadTree(), loadGraph()]); await openNote(res.path, true); switchStudioTab("notes");
  }
  async function createBaseWizard() {
    if (!guardWritable("gerar uma Obsidian Base (.base)")) return;
    uiClickSfx();
    const title = window.prompt("Título da nova Obsidian Base (.base):", "Base de Projetos"); if (!title) return;
    const tag = window.prompt("Filtrar por tag (opcional):", "") || "";
    const res = await fetch("/api/obsidian/base", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ vault: state.vaultId, title, filter_tag: tag, view_type: "table" }) }).then((r) => r.json());
    if (!res.ok) return setStatus(res.error || "Erro", true);
    await loadVaults(); await Promise.all([loadTree(), loadGraph()]); await openNote(res.path, true); switchStudioTab("notes");
  }
  async function loadSkills() {
    try {
      const res = await fetch("/api/obsidian/skills", { cache: "no-store" }).then((r) => r.json());
      if (res?.ok) {
        state.skills = res.skills || [];
        renderSkillsGrid();
      }
    } catch (_) {}
  }
  function renderSkillsGrid() {
    const grid = el("obs-skills-grid");
    if (!grid) return;
    grid.innerHTML = state.skills.map((s) => `
      <div class="obs-skill-card clickable ${state.selectedSkillId === s.id ? "selected" : ""}" role="button" tabindex="0" data-skill="${escHtml(s.id)}" onclick="window.ObsidianHUD.inspectSkill('${escHtml(s.id)}')">
        <div class="obs-skill-card-head">
          <h4>✨ ${escHtml(s.id)} ${s.installed ? "✅" : "⚠️"}</h4>
          <span class="obs-skill-badge">▶ ABRIR / USAR</span>
        </div>
        <p>${escHtml(s.summary_pt || s.description || "")}</p>
      </div>
    `).join("");
  }
  function inspectSkill(skillId) {
    uiClickSfx();
    const sk = state.skills.find((x) => x.id === skillId);
    if (!sk) return;
    state.selectedSkillId = skillId;
    renderSkillsGrid();
    const box = el("obs-skill-detail");
    if (!box) return;
    box.classList.add("show");
    box.innerHTML = `
      <div class="obs-skill-detail-head">
        <div>
          <strong style="font-family:var(--font-mono); font-size:0.82rem; color:var(--active-accent);">✨ ${escHtml(sk.name)} (${escHtml(sk.id)})</strong>
          <div style="font-size:0.74rem; color:var(--text-main); margin-top:2px;">${escHtml(sk.summary_pt || sk.description || "")}</div>
        </div>
        <div style="display:inline-flex; flex-wrap:wrap; gap:6px;">
          <button class="obs-mini-btn active" type="button" onclick="window.ObsidianHUD.runSkillAction('${escHtml(sk.id)}')">${escHtml(sk.action_label || "⚡ Executar")}</button>
          <button class="obs-mini-btn" type="button" onclick="window.ObsidianHUD.copySkillPrompt('${escHtml(sk.id)}')">📋 Copiar Prompt</button>
          <button class="obs-mini-btn" type="button" onclick="document.getElementById('obs-skill-detail').classList.remove('show')">✕</button>
        </div>
      </div>
      <div style="font-family:var(--font-mono); font-size:0.63rem; color:var(--text-dim);">Prompt sugerido: ${escHtml(sk.sample_prompt || sk.description || "")}</div>
      <pre>${escHtml(sk.excerpt || sk.description || "Sem prévia disponível.")}</pre>
    `;
  }
  function runSkillAction(skillId) {
    const sk = state.skills.find((x) => x.id === skillId);
    if (!sk) return;
    if (sk.action_type === "note") return createNewNote();
    if (sk.action_type === "canvas") return createCanvasWizard();
    if (sk.action_type === "base") return createBaseWizard();
    uiClickSfx();
    const inp = el("chat-input");
    if (inp) {
      inp.value = sk.sample_prompt || `Use a skill ${sk.id} no meu Vault Obsidian.`;
      closeStudioModal();
      inp.focus();
      showGraphToast(`⚡ Prompt de '${sk.id}' pronto no chat!`);
    } else {
      copySkillPrompt(skillId);
    }
  }
  function copySkillPrompt(skillId) {
    uiClickSfx();
    const sk = state.skills.find((x) => x.id === skillId);
    if (!sk) return;
    const txt = sk.sample_prompt || sk.description || sk.id;
    try { navigator.clipboard?.writeText(txt); } catch (_) {}
    setStatus(`Prompt copiado: ${sk.id}`);
    showGraphToast(`📋 Prompt copiado: ${sk.id}`);
  }

  // ── 4. PONTE LIMPA PARA O MOTOR THREE.JS WEBGL 3D (obsidian_graph3d.js) ────
  const pendingG3D = [];
  function withGraph3D(fn) {
    if (window.ObsidianGraph3D) fn(window.ObsidianGraph3D);
    else pendingG3D.push(fn);
  }
  function bindGraphCallbacks(g) {
    if (state.callbacksBound || !g) return;
    state.callbacksBound = true;
    g.setCallbacks({
      onSelect(id) { state.selectedId = id; updateSelectedCard(); },
      onFocusChange(id) { state.focusedBodyId = id; updateBreadcrumb(); },
      onOpenNote(relPath) { openNote(relPath, true); },
      onZoomChange(z) { const zl = el("obs-g3d-zoom-lbl"); if (zl) zl.textContent = `${Number(z || 1).toFixed(1)}×`; },
      onOrbitStateChange(st) {
        if (!st) return;
        state.orbitalPaused = !!st.orbitalPaused;
        state.autoRotate = !!st.autoRotate;
        if (Number.isFinite(Number(st.speedMultiplier))) state.speedMultiplier = Number(st.speedMultiplier);
        saveState({ orbitalPaused: state.orbitalPaused, autoRotate: state.autoRotate, speedMultiplier: state.speedMultiplier });
        updateMotionButtonUI();
        updateSpeedUI();
      },
      onLightStateChange(st) {
        if (!st) return;
        if (LIGHT_PRESETS.some((p) => p.id === st.lightPreset)) state.lightPreset = st.lightPreset;
        if (Number.isFinite(Number(st.lightIntensity))) state.lightIntensity = Number(st.lightIntensity);
        if (typeof st.showPulses === "boolean") state.showPulses = st.showPulses;
        saveState({ lightPreset: state.lightPreset, lightIntensity: state.lightIntensity, showPulses: state.showPulses });
        updateLightUI();
      },
    });
  }
  window.addEventListener("obsidian-graph3d-ready", () => {
    const g = window.ObsidianGraph3D;
    if (!g) return;
    bindGraphCallbacks(g);
    while (pendingG3D.length) {
      const fn = pendingG3D.shift();
      try { fn(g); } catch (_) {}
    }
  });

  async function loadGraph() {
    if (!state.vaultId) return;
    const res = await fetch(`/api/obsidian/graph?vault=${encodeURIComponent(state.vaultId)}&max_nodes=450`, { cache: "no-store" }).then((r) => r.json());
    if (!res?.ok) return;
    state.graph = res;
    const bodies = {}, parentMap = {};
    (res.solar_nodes || []).forEach((n) => {
      bodies[n.id] = n;
      if (n.parent_id) parentMap[n.id] = n.parent_id;
    });
    state.bodies = bodies;
    state.parentMap = parentMap;

    withGraph3D((g) => {
      bindGraphCallbacks(g);
      g.setMotionState({ orbitalPaused: state.orbitalPaused, autoRotate: state.autoRotate, speedMultiplier: state.speedMultiplier });
      g.setLightState({ lightPreset: state.lightPreset, lightIntensity: state.lightIntensity, showPulses: state.showPulses });
      g.setGraphData(res, {
        engine: state.viewEngine,
        solarLevel: state.solarLevel,
        showWikilinks: state.showWikilinks,
        showTags: state.showTags,
      });
      if (state.graphFilter) g.setFilter(state.graphFilter);
    });

    updateStatsPill();
    updateEdgeCountButtons();
    updateBreadcrumb();
    updateSelectedCard();
  }

  function updateEdgeCountButtons() {
    const wl = (state.graph.edges || []).length;
    const tg = (state.graph.tag_edges || []).length;
    const lb = el("obs-g3d-links-btn");
    if (lb) {
      lb.textContent = `🔗 ${wl}`;
      lb.classList.toggle("active", state.showWikilinks);
    }
    const tb = el("obs-g3d-tags-btn");
    if (tb) {
      tb.textContent = `#️⃣ ${tg}`;
      tb.classList.toggle("active", state.showTags);
    }
  }

  function updateSpeedUI() {
    const v = Number(state.speedMultiplier || 1.0);
    const pill = el("obs-speed-pill");
    if (pill) pill.textContent = `⚡ ${v.toFixed(1)}×`;
    const sl = el("obs-speed-slider");
    if (sl) sl.value = String(v);
  }

  function setSpeedMultiplier(val, fromPreset = false) {
    const v = Math.max(0.2, Math.min(5.0, Math.round((Number(val) || 1.0) * 10) / 10));
    state.speedMultiplier = v;
    if (state.viewEngine === "orbital" && state.orbitalPaused) state.orbitalPaused = false;
    if (state.viewEngine === "neural" && !state.autoRotate) state.autoRotate = true;
    saveState({ speedMultiplier: v, orbitalPaused: state.orbitalPaused, autoRotate: state.autoRotate });
    updateSpeedUI();
    updateMotionButtonUI();
    withGraph3D((g) => g.setSpeedMultiplier(v));
    if (fromPreset) uiClickSfx();
    showGraphToast(`⚡ Velocidade: ${v.toFixed(1)}×`);
  }

  function cycleSpeedPreset() {
    const cur = Number(state.speedMultiplier || 1.0);
    const idx = SPEED_PRESETS.findIndex((p) => p > cur + 0.05);
    const next = idx >= 0 ? SPEED_PRESETS[idx] : SPEED_PRESETS[0];
    setSpeedMultiplier(next, true);
  }

  function updateLightUI() {
    const meta = LIGHT_PRESETS.find((p) => p.id === state.lightPreset) || LIGHT_PRESETS[0];
    const pb = el("obs-light-preset-btn");
    if (pb) pb.textContent = meta.label;
    const sl = el("obs-light-slider");
    if (sl) sl.value = String(Number(state.lightIntensity || 1.3));
    const pl = el("obs-pulses-btn");
    if (pl) {
      pl.classList.toggle("active", state.showPulses);
      pl.title = state.showPulses ? "Ocultar pulsos luminosos 3D" : "Mostrar pulsos luminosos 3D";
    }
  }

  function setLightPreset(preset, withSfx = true) {
    const meta = LIGHT_PRESETS.find((p) => p.id === preset) || LIGHT_PRESETS[0];
    state.lightPreset = meta.id;
    saveState({ lightPreset: state.lightPreset });
    updateLightUI();
    withGraph3D((g) => g.setLightPreset(state.lightPreset));
    if (withSfx) uiClickSfx();
    showGraphToast(meta.toast);
  }

  function cycleLightPreset() {
    const idx = LIGHT_PRESETS.findIndex((p) => p.id === state.lightPreset);
    const next = LIGHT_PRESETS[(idx + 1) % LIGHT_PRESETS.length];
    setLightPreset(next.id, true);
  }

  function setLightIntensity(val) {
    const v = Math.max(0.4, Math.min(2.5, Math.round((Number(val) || 1.3) * 10) / 10));
    state.lightIntensity = v;
    saveState({ lightIntensity: v });
    updateLightUI();
    withGraph3D((g) => g.setLightIntensity(v));
    showGraphToast(`💡 Intensidade de luz: ${v.toFixed(1)}×`);
  }

  function toggleLightPulses() {
    uiClickSfx();
    state.showPulses = !state.showPulses;
    saveState({ showPulses: state.showPulses });
    updateLightUI();
    withGraph3D((g) => g.setShowPulses(state.showPulses));
    showGraphToast(`✨ Pulsos luminosos 3D: ${state.showPulses ? "ON" : "OFF"}`);
  }

  function updateStatsPill() {
    const sn = state.graph.solar_nodes || [];
    const suns = sn.filter((x) => x.kind === "sun").length;
    const planets = sn.filter((x) => x.kind === "planet").length;
    const moons = sn.filter((x) => x.kind === "moon").length;
    const wl = (state.graph.edges || []).length;
    const tg = (state.graph.tag_edges || []).length;
    const st = el("obs-graph-stats");
    if (st) st.textContent = `☀ ${suns} · 🪐 ${planets} pastas · 🛰 ${moons} arq.${wl ? ` · 🔗 ${wl}` : ""}${tg ? ` · # ${tg}` : ""}`;
  }

  function updateMotionButtonUI() {
    const btn = el("obs-g3d-rot-btn");
    if (!btn) return;
    if (state.viewEngine === "orbital") {
      btn.textContent = state.orbitalPaused ? "▶ ÓRBITA" : "⏸ ÓRBITA";
      btn.classList.toggle("active", !state.orbitalPaused);
      btn.title = state.orbitalPaused ? "Retomar translação orbital (Tecla Space)" : "Pausar translação orbital (Tecla Space)";
    } else {
      btn.textContent = state.autoRotate ? "⏸ GIRO" : "▶ GIRO";
      btn.classList.toggle("active", state.autoRotate);
      btn.title = state.autoRotate ? "Pausar auto-rotação Neural 3D (Tecla Space)" : "Retomar auto-rotação Neural 3D (Tecla Space)";
    }
  }

  function updateEngineUI() {
    const isN = state.viewEngine === "neural";
    el("obs-eng-orbital")?.classList.toggle("active", !isN);
    el("obs-eng-neural")?.classList.toggle("active", isN);
    const hint = el("obs-graph-hint");
    if (hint) hint.textContent = isN
      ? "Esq = Girar 360° · Dir/Meio = Pan · Scroll = Zoom · Space = Pausar · F = Reframe · R = Reset · Backspace = Pai"
      : "Esq = Girar 360° · Dir/Meio = Pan · Scroll = Zoom · Space = Pausar · F = Reframe · R = Reset · Duplo clique = Abrir";
    const tagsBtn = el("obs-g3d-tags-btn");
    if (tagsBtn) tagsBtn.style.display = "";
    updateMotionButtonUI();
    updateSpeedUI();
    updateEdgeCountButtons();
  }

  function setViewEngine(eng) {
    uiClickSfx();
    state.viewEngine = eng === "neural" ? "neural" : "orbital";
    saveState({ viewEngine: state.viewEngine });
    updateEngineUI();
    withGraph3D((g) => g.setEngine(state.viewEngine));
    updateBreadcrumb();
    showGraphToast(state.viewEngine === "neural" ? "🧠 Modo Neural 3D (X, Y, Z)" : "🪐 Modo Sistema Solar Orbital 3D");
  }

  function setSolarLevel(lvl, silent = false) {
    if (!silent) uiClickSfx();
    state.solarLevel = ["suns", "planets", "all"].includes(lvl) ? lvl : "all";
    saveState({ solarLevel: state.solarLevel });
    [["suns", "obs-lvl-suns"], ["planets", "obs-lvl-planets"], ["all", "obs-lvl-all"]].forEach(([k, id]) => el(id)?.classList.toggle("active", state.solarLevel === k));
    withGraph3D((g) => g.setSolarLevel(state.solarLevel));
    if (!silent) {
      const names = { suns: "☀️ Exibindo: Pastas principais", planets: "🪐 Exibindo: Pastas e subpastas", all: "🛰 Exibindo: Todos os arquivos" };
      showGraphToast(names[state.solarLevel]);
    }
  }

  function setGraphFilter(val) {
    state.graphFilter = (val || "").trim().toLowerCase();
    withGraph3D((g) => g.setFilter(state.graphFilter));
  }
  function focusFirstMatch() {
    uiClickSfx();
    withGraph3D((g) => {
      const hit = g.focusFirstMatch();
      if (hit) {
        state.selectedId = hit.id;
        state.focusedBodyId = hit.id;
        updateBreadcrumb();
        updateSelectedCard();
        showGraphToast(`🎯 Foco: ${hit.label}`);
      } else {
        showGraphToast("Nenhum nó encontrado para o filtro.");
      }
    });
  }

  function updateReframeButton() {
    const btn = el("obs-g3d-reframe-btn"); if (!btn) return;
    const active = !!state.focusedBodyId;
    btn.classList.toggle("active", active);
    btn.textContent = active ? "🎯 REFRAME ON" : "🎯 REFRAME";
  }

  function updateBreadcrumb() {
    const host = el("obs-g3d-breadcrumb"); if (!host) return;
    const parts = [`<button class="obs-bc-btn ${!state.focusedBodyId ? "active" : ""}" type="button" onclick="window.ObsidianHUD.resetView()">🌌 Sistema</button>`];
    const fb = state.focusedBodyId ? state.bodies[state.focusedBodyId] : null;
    if (fb) {
      const chain = []; let cur = fb;
      while (cur) { chain.unshift(cur); cur = cur.parent_id ? state.bodies[cur.parent_id] : null; }
      chain.forEach((item, idx) => {
        const ico = item.kind === "sun" ? "☀" : (item.kind === "planet" ? "🪐" : "🛰");
        const isLast = idx === chain.length - 1;
        parts.push(`<span class="obs-bc-sep">›</span><button class="obs-bc-btn ${isLast ? "active" : ""}" type="button" onclick="window.ObsidianHUD.flyToBody('${escHtml(item.id)}')">${ico} ${escHtml(String(item.label || "").slice(0, 18))}</button>`);
      });
    }
    host.innerHTML = parts.join("");
    updateReframeButton();
  }

  function updateSelectedCard() {
    const info = el("obs-g3d-sel-info");
    const openBtn = el("obs-g3d-open-btn");
    const focusBtn = el("obs-g3d-focus-btn");
    const parentBtn = el("obs-g3d-parent-btn");
    const b = state.selectedId ? state.bodies[state.selectedId] : null;
    if (!b) {
      if (info) info.innerHTML = `<span style="color:var(--text-dim);">Clique em um Sol (Vault), Planeta (pasta) ou Lua (arquivo) para inspecionar</span>`;
      if (openBtn) openBtn.disabled = true;
      if (focusBtn) focusBtn.disabled = true;
      if (parentBtn) parentBtn.disabled = true;
      return;
    }
    if (parentBtn) parentBtn.disabled = !b.parent_id;
    if (focusBtn) focusBtn.disabled = false;
    if (b.kind === "sun") {
      if (info) info.innerHTML = `<strong>☀ ${escHtml(b.label)}</strong><span style="color:var(--text-dim);">· Raiz do Vault · ${b.subfolder_count || 0} pastas · ${b.file_count || 0} arquivos</span>`;
      if (openBtn) openBtn.disabled = true;
    } else if (b.kind === "planet") {
      const kindTxt = (b.depth || 1) === 1 ? "Pasta" : "Subpasta";
      if (info) info.innerHTML = `<strong>🪐 ${escHtml(b.label)}</strong><span style="color:var(--text-dim);">· ${kindTxt} (${escHtml(b.folder)}) · ${b.file_count || 0} arquivos</span>`;
      if (openBtn) openBtn.disabled = true;
    } else if (b.is_external_file) {
      const extLbl = (b.ext || "arquivo").toUpperCase();
      if (info) info.innerHTML = `<strong>📄 ${escHtml(b.label)}</strong><span style="color:var(--text-dim);">· ${escHtml(extLbl)} (${escHtml(b.folder || "Raiz")})</span>`;
      if (openBtn) { openBtn.disabled = true; openBtn.textContent = "🔒 Só .md/.canvas/.base"; }
    } else {
      const bl = ((state.graph.backlinks || {})[b.id] || []).length;
      if (info) info.innerHTML = `<strong>🛰 ${escHtml(b.label)}</strong><span style="color:var(--text-dim);">· ${escHtml(b.folder || "Raiz")} · ${bl} backlinks</span>`;
      if (openBtn) { openBtn.disabled = false; openBtn.textContent = "📖 ABRIR NOTA"; }
    }
  }

  function flyToBody(bodyId) {
    uiClickSfx();
    state.selectedId = bodyId;
    state.focusedBodyId = bodyId;
    withGraph3D((g) => g.flyToBody(bodyId));
    updateBreadcrumb();
    updateSelectedCard();
    const b = state.bodies[bodyId];
    if (b) showGraphToast(`🎯 Foco: ${b.label}`);
  }
  function resetView(silent = false) {
    if (!silent) uiClickSfx();
    state.focusedBodyId = null;
    withGraph3D((g) => g.resetView());
    updateBreadcrumb();
    if (!silent) showGraphToast("⟲ Visão geral 3D resetada");
  }
  function reframeCamera() {
    uiClickSfx();
    withGraph3D((g) => {
      const id = g.reframeCamera();
      const b = id ? state.bodies[id] : null;
      showGraphToast(b ? `🎯 Reframe: ${b.label}` : "🎯 Reframe: Visão geral");
    });
  }
  function focusParent() {
    uiClickSfx();
    withGraph3D((g) => {
      const pid = g.focusParent();
      const b = pid ? state.bodies[pid] : null;
      showGraphToast(b ? `⬆ Pasta-mãe: ${b.label}` : "⬆ Raiz do Vault");
    });
  }
  function focusSelectedBody() {
    if (state.selectedId) flyToBody(state.selectedId);
  }
  function zoomStep(factor) {
    uiClickSfx();
    withGraph3D((g) => g.zoomStep(factor));
    showGraphToast(factor >= 1 ? "➕ Zoom In" : "➖ Zoom Out");
  }
  function toggleWikilinks() {
    uiClickSfx();
    state.showWikilinks = !state.showWikilinks;
    saveState({ showWikilinks: state.showWikilinks });
    updateEdgeCountButtons();
    withGraph3D((g) => g.setShowWikilinks(state.showWikilinks));
    const wl = (state.graph.edges || []).length;
    if (state.showWikilinks && state.solarLevel !== "all") {
      showGraphToast(`🔗 Wikilinks ON (${wl}) — use 🛰 ARQUIVOS p/ ver`);
    } else {
      showGraphToast(`🔗 Wikilinks: ${state.showWikilinks ? `ON (${wl})` : "OFF"}`);
    }
  }
  function toggleTags() {
    uiClickSfx();
    state.showTags = !state.showTags;
    saveState({ showTags: state.showTags });
    updateEdgeCountButtons();
    withGraph3D((g) => g.setShowTags(state.showTags));
    const tg = (state.graph.tag_edges || []).length;
    showGraphToast(`#️⃣ Tags 3D: ${state.showTags ? `ON (${tg})` : "OFF"}`);
  }
  function toggleAutoRotate() {
    uiClickSfx();
    withGraph3D((g) => {
      const st = g.toggleMotion();
      state.orbitalPaused = !!st.orbitalPaused;
      state.autoRotate = !!st.autoRotate;
      saveState({ orbitalPaused: state.orbitalPaused, autoRotate: state.autoRotate });
      updateMotionButtonUI();
      if (state.viewEngine === "orbital") {
        showGraphToast(state.orbitalPaused ? "⏸ Órbita pausada" : `▶ Órbita ativa (${Number(state.speedMultiplier).toFixed(1)}×)`);
      } else {
        showGraphToast(state.autoRotate ? `▶ Giro Neural 3D ativo (${Number(state.speedMultiplier).toFixed(1)}×)` : "⏸ Giro Neural 3D pausado");
      }
    });
  }
  function toggleExpand3D(forceVal) {
    uiClickSfx();
    state.expanded = typeof forceVal === "boolean" ? forceVal : !state.expanded;
    el("center-obsidian-view")?.classList.toggle("expanded", state.expanded);
    document.body.classList.toggle("obs-g3d-expanded", state.expanded);
    const btn = el("obs-g3d-expand-btn");
    if (btn) { btn.classList.toggle("active", state.expanded); btn.textContent = state.expanded ? "🗗 RECOLHER" : "⛶ EXPANDIR"; }
    showGraphToast(state.expanded ? "⛶ Tela cheia (ESC recolhe)" : "🗗 Painel restaurado");
    requestAnimationFrame(() => withGraph3D((g) => g.resize()));
  }
  function startGraphLoop() { withGraph3D((g) => { if (state.stageActive) g.activate(); }); }
  function stopGraphLoop() { window.ObsidianGraph3D?.deactivate(); }

  function openSelectedNode() {
    uiClickSfx();
    const b = state.selectedId ? state.bodies[state.selectedId] : null;
    if (b && b.kind === "moon" && b.path) openNote(b.path, true);
  }
  async function initData() {
    state.initialized = true;
    await loadVaults();
    await Promise.all([loadTree(), loadGraph()]);
    if (state.activePath) await openNote(state.activePath, false);
    else { const f = findFirstNote(state.tree); if (f) await openNote(f.path, false); }
  }
  async function onActivate() {
    ensureStudioModal();
    state.stageActive = true;
    document.body.classList.add("obs-3d-active");
    updateEngineUI();
    updateLightUI();
    setSolarLevel(state.solarLevel, true);
    updateEdgeCountButtons();
    withGraph3D((g) => {
      bindGraphCallbacks(g);
      g.setMotionState({ orbitalPaused: state.orbitalPaused, autoRotate: state.autoRotate, speedMultiplier: state.speedMultiplier });
      g.setLightState({ lightPreset: state.lightPreset, lightIntensity: state.lightIntensity, showPulses: state.showPulses });
      g.activate();
    });
    try {
      if (!state.initialized) await initData();
      else { syncVaultSelects(); updateBreadcrumb(); updateSelectedCard(); }
    } catch (e) {
      if (el("obs-g3d-sel-info")) el("obs-g3d-sel-info").innerHTML = `<span style="color:#FF7878;">${escHtml(e.message)}</span>`;
    }
  }
  function onDeactivate() {
    state.stageActive = false;
    if (state.expanded) toggleExpand3D(false);
    document.body.classList.remove("obs-3d-active");
    stopGraphLoop();
  }
  function redrawGraph() { if (state.stageActive) withGraph3D((g) => g.redraw()); }

  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && state.expanded) toggleExpand3D(false);
  });

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", ensureStudioModal);
  else ensureStudioModal();

  window.ObsidianHUD = {
    onActivate, onDeactivate, openStudioModal, closeStudioModal, switchStudioTab,
    selectVault, connectVaultSubmit, toggleVaultRO, disconnectVault,
    onSearchInput, openNote, openWikilink, closeTab, toggleEditMode,
    saveCurrentNote, createNewNote, openDailyNote, createCanvasWizard, createBaseWizard,
    setViewEngine, setSolarLevel, setGraphFilter, focusFirstMatch,
    zoomStep, reframeCamera, resetView, reframeToGalaxy: resetView, focusParent,
    flyToBody, focusSelectedBody, toggleWikilinks, toggleTags, toggleAutoRotate,
    setSpeedMultiplier, cycleSpeedPreset,
    setLightPreset, cycleLightPreset, setLightIntensity, toggleLightPulses,
    toggleExpand3D, recenterGraph: resetView,
    openSelectedNode, refreshGraph: loadGraph, redrawGraph,
    inspectSkill, runSkillAction, copySkillPrompt, switchToWritableVault,
  };
})();
