"""
100% original dynamic plugin loader & runtime registry for JARVIS Tactical Clean HUD.
MIT License.
"""
from __future__ import annotations

import importlib.util
import json
import sys
import threading
from pathlib import Path
from typing import Any

from jarvis_core import config as cfg

_lock = threading.Lock()
_modules: dict[str, Any] = {}
_metadata: dict[str, dict[str, Any]] = {}

_PLUGIN_HELP_OVERRIDES: dict[str, tuple[str, str]] = {
    "antigravity_agent": (
        "Delega projetos pesados como código, HTML, edição de vídeo e CAD 3D ao cérebro Antigravity em segundo plano com barra de progresso ao vivo.",
        "Ex: 'Crie um site HTML moderno do zero'",
    ),
    "autocad_mcp": (
        "Controla o AutoCAD para criar desenhos técnicos 2D, camadas, cotas e arquivos DXF automaticamente.",
        "Ex: 'Desenhe uma planta baixa no AutoCAD'",
    ),
    "blender_bridge": (
        "Conecta o JARVIS ao Blender 3D para inspecionar cenas, modelar objetos e gerar renderizações.",
        "Ex: 'Crie um cenário no Blender'",
    ),
    "browser_bookmarks": (
        "Lê favoritos do Chrome, Edge e Brave, salva novos favoritos locais e abre páginas na mesma aba por padrão.",
        "Ex: 'Meus favoritos' ou 'Abrir favorito Python'",
    ),
    "cad_senior_orchestrator": (
        "Organiza projetos mecânicos complexos em etapas de peças, montagens, tolerâncias e validação CAD.",
        "Ex: 'Planeje um conjunto redutor mecânico'",
    ),
    "cadcraft": (
        "Conecta ao vivo ao CADCraft para modelar e ajustar geometria paramétrica por comando de voz.",
        "Ex: 'Modele uma flange no CADCraft'",
    ),
    "catia_bridge": (
        "Integra com o CATIA V5 para criar sólidos, furos, chapas, superfícies e montagens via automação.",
        "Ex: 'Crie um suporte com furo no CATIA'",
    ),
    "clipboard_tools": (
        "Lê, copia e guarda o histórico dos últimos 30 textos da sua área de transferência.",
        "Ex: 'Histórico da área de transferência'",
    ),
    "contacts_book": (
        "Agenda local de contatos e apelidos, incluindo seu próprio número para mandar mensagens para você mesmo no WhatsApp.",
        "Ex: 'Configura meu whatsapp 5511999999999'",
    ),
    "deep_research": (
        "Executa pesquisas profundas em cinco etapas com cruzamento de fontes e resumo estruturado.",
        "Ex: 'Faça uma pesquisa aprofundada sobre baterias de estado sólido'",
    ),
    "desktop_and_browser_control": (
        "Automação híbrida determinística: usa Playwright MCP para navegar em sites, YouTube e WhatsApp Web pela árvore DOM e Windows-MCP para mouse, teclado, volume e janelas do Windows, com fallback nativo automático.",
        "Ex: 'Maximizar janela', 'Snapshot do navegador' ou 'Status MCP'",
    ),
    "desktop_automation": (
        "Controla o Windows diretamente: rola páginas para baixo e para cima, escreve com acentos no Bloco de Notas, clica em janelas, envia teclas e gera logs de defeitos.",
        "Ex: 'Escreve no bloco de notas teste 123' ou 'Gera um log de defeito'",
    ),
    "document_search": (
        "Procura trechos de texto dentro dos seus arquivos locais TXT, Markdown, CSV, JSON e Word.",
        "Ex: 'Procure engrenagem nos meus documentos'",
    ),
    "file_organizer": (
        "Organiza pastas cheias como Downloads em subpastas por tipo de arquivo, com modo preview seguro e proteção de pastas do sistema.",
        "Ex: 'Organize minha pasta Downloads'",
    ),
    "music_control": (
        "Envia controles nativos de mídia do Windows para pausar, avançar ou voltar faixas no Spotify, YouTube Music ou VLC.",
        "Ex: 'Próxima música' ou 'Pausar música'",
    ),
    "network_tools": (
        "Mostra seu IP local, faz ping seguro, consulta DNS e verifica se uma porta de rede está aberta.",
        "Ex: 'Qual o meu IP?' ou 'Ping google.com'",
    ),
    "obsidian_bridge": (
        "Lê e grava notas nos seus cofres do Obsidian, mantendo sua base de conhecimento sempre sincronizada.",
        "Ex: 'Salve uma nota no Obsidian'",
    ),
    "office_automation": (
        "Pacote Office completo: cria e lê documentos Word, planilhas Excel com fórmulas, gráficos e macros VBA, apresentações PowerPoint e PDFs.",
        "Ex: 'Cria planilha Excel com soma' ou 'Cria apresentação PowerPoint'",
    ),
    "pomodoro_focus": (
        "Inicia ciclos de foco Pomodoro em segundo plano e avisa com notificação Toast do Windows quando o tempo terminar.",
        "Ex: 'Iniciar pomodoro de 25 minutos'",
    ),
    "reminders_notes": (
        "Cria lembretes com alerta visual no Windows e gerencia notas rápidas sincronizadas com a Central Moderna.",
        "Ex: 'Me lembre em 10 minutos de revisar o projeto'",
    ),
    "solidcraft": (
        "Modelagem paramétrica 3D ao vivo no SolidCraft com controle de esboços, sólidos, chapas e exportação.",
        "Ex: 'Modele um eixo escalonado no SolidCraft'",
    ),
    "whatsapp_assistant": (
        "Abre o WhatsApp Desktop ou Web e envia mensagens para contatos ou para você mesmo, com proteção contra foco errado e envio duplicado.",
        "Ex: 'Manda mensagem no WhatsApp para mim mesmo dizendo teste'",
    ),
    "youtube_controller": (
        "Controla a aba do YouTube aberta no navegador: rola a página, abre o primeiro vídeo, ativa tela cheia na primeira tentativa, pausa, avança e pula anúncios.",
        "Ex: 'Rola o YouTube para baixo' ou 'Tela cheia no YouTube'",
    ),
}


_PLUGIN_HELP_OVERRIDES_EN: dict[str, tuple[str, str, str]] = {
    "antigravity_agent": (
        "Delegates heavy tasks such as code, HTML, video editing, and 3D CAD to the Antigravity brain.",
        "Delegates heavy projects such as code, HTML, video editing, and 3D CAD to the Antigravity brain in the background with a live progress bar.",
        "Ex: 'Create a modern HTML website from scratch'",
    ),
    "autocad_mcp": (
        "Controls AutoCAD to create 2D drawings, layers, dimensions, and DXF files.",
        "Controls AutoCAD to automatically generate 2D technical drawings, layers, dimensions, and DXF files.",
        "Ex: 'Draw a floor plan in AutoCAD'",
    ),
    "blender_bridge": (
        "Connects JARVIS to Blender 3D for scene inspection, modeling, and rendering.",
        "Connects JARVIS to Blender 3D to inspect scenes, model objects, and generate renders.",
        "Ex: 'Create a scene in Blender'",
    ),
    "browser_bookmarks": (
        "Reads Chrome, Edge, and Brave bookmarks, saves new ones, and opens pages cleanly.",
        "Reads bookmarks from Chrome, Edge, and Brave, saves local bookmarks, and reuses the same tab by default.",
        "Ex: 'My bookmarks' or 'Open Python bookmark'",
    ),
    "cad_senior_orchestrator": (
        "Plans complex mechanical CAD assemblies, tolerances, and validation stages.",
        "Organizes complex mechanical projects into parts, assemblies, tolerances, and CAD validation steps.",
        "Ex: 'Plan a mechanical gearbox assembly'",
    ),
    "cadcraft": (
        "Connects live to CADCraft for parametric geometry modeling by voice.",
        "Connects live to CADCraft to model and adjust parametric geometry via voice commands.",
        "Ex: 'Model a flange in CADCraft'",
    ),
    "catia_bridge": (
        "Integrates with CATIA V5 for solids, holes, sheet metal, surfaces, and assemblies.",
        "Integrates with CATIA V5 to create solids, holes, sheet metal, surfaces, and assemblies via automation.",
        "Ex: 'Create a bracket with a hole in CATIA'",
    ),
    "clipboard_tools": (
        "Reads, copies, and stores the last 30 clipboard text items.",
        "Reads, copies, and keeps history of the last 30 text entries in your clipboard.",
        "Ex: 'Clipboard history'",
    ),
    "contacts_book": (
        "Local contacts book including your own WhatsApp number for self-messages.",
        "Local address book with nicknames, including your own WhatsApp number for sending messages to yourself.",
        "Ex: 'Set my whatsapp 15551234567'",
    ),
    "deep_research": (
        "Runs 5-stage deep research with cross-referenced sources and structured summary.",
        "Runs five-stage deep research with source cross-checking and a structured summary.",
        "Ex: 'Run deep research on solid-state batteries'",
    ),
    "desktop_and_browser_control": (
        "Hybrid deterministic automation across browser DOM (Playwright) and Windows UIA.",
        "Deterministic hybrid automation: uses Playwright MCP for web, YouTube, and WhatsApp Web DOM control, and Windows-MCP for mouse, keyboard, volume, and native windows with automatic fallback.",
        "Ex: 'Maximize window', 'Browser snapshot', or 'MCP status'",
    ),
    "desktop_automation": (
        "Controls Windows directly: scroll, type in Notepad, click windows, and press keys.",
        "Controls Windows directly: scrolls pages up and down, types in Notepad, clicks windows, sends hotkeys, and generates defect logs.",
        "Ex: 'Type test 123 in Notepad' or 'Create a defect log'",
    ),
    "document_search": (
        "Searches text snippets inside local TXT, Markdown, CSV, JSON, and Word files.",
        "Searches text inside your local TXT, Markdown, CSV, JSON, and Word documents.",
        "Ex: 'Search for gear in my documents'",
    ),
    "file_organizer": (
        "Organizes folders like Downloads by file type with safe preview mode.",
        "Organizes cluttered folders like Downloads into subfolders by file type, with safe preview mode and system folder protection.",
        "Ex: 'Organize my Downloads folder'",
    ),
    "music_control": (
        "Sends native Windows media keys to play/pause or skip tracks.",
        "Sends native Windows media controls to pause, skip forward, or go back in Spotify, YouTube Music, or VLC.",
        "Ex: 'Next track' or 'Pause music'",
    ),
    "network_tools": (
        "Shows local IP, runs safe ping, DNS lookup, and checks open network ports.",
        "Displays your local IP, performs safe ping, DNS lookups, and checks whether a network port is open.",
        "Ex: 'What is my IP?' or 'Ping google.com'",
    ),
    "obsidian_bridge": (
        "Reads and writes notes in your Obsidian vaults to keep knowledge synced.",
        "Reads and writes notes in your Obsidian vaults, keeping your knowledge base always synchronized.",
        "Ex: 'Save a note to Obsidian'",
    ),
    "office_automation": (
        "Full Office suite: creates and reads Word, Excel, PowerPoint, and PDF files.",
        "Complete Office suite: creates and reads Word documents, Excel spreadsheets with formulas, charts and VBA macros, PowerPoint decks, and PDFs.",
        "Ex: 'Create Excel spreadsheet with sum' or 'Create PowerPoint deck'",
    ),
    "pomodoro_focus": (
        "Starts background Pomodoro focus timers with native Windows Toast alerts.",
        "Starts Pomodoro focus cycles in the background and alerts you with a Windows Toast notification when done.",
        "Ex: 'Start a 25-minute pomodoro'",
    ),
    "reminders_notes": (
        "Creates reminders with Windows alerts and syncs quick notes with Modern Center.",
        "Creates reminders with visual Windows alerts and manages quick notes synced with Modern Center.",
        "Ex: 'Remind me in 10 minutes to review the project'",
    ),
    "solidcraft": (
        "Live parametric 3D modeling in SolidCraft with sketches, solids, and export.",
        "Live parametric 3D modeling in SolidCraft with control over sketches, solids, sheet metal, and export.",
        "Ex: 'Model a stepped shaft in SolidCraft'",
    ),
    "whatsapp_assistant": (
        "Opens WhatsApp Desktop or Web and sends messages with anti-duplicate protection.",
        "Opens WhatsApp Desktop or Web and sends messages to contacts or yourself, with wrong-focus and duplicate-send protection.",
        "Ex: 'Send a WhatsApp message to myself saying test'",
    ),
    "youtube_controller": (
        "Controls open YouTube tabs: scroll, play video, fullscreen, pause, and skip ads.",
        "Controls the active YouTube tab in your browser: scrolls, opens videos, toggles fullscreen, pauses, seeks, and skips ads.",
        "Ex: 'Scroll YouTube down' or 'Fullscreen on YouTube'",
    ),
}


def _load_state() -> dict[str, bool]:
    if not cfg.PLUGINS_STATE_FILE.is_file():
        return {}
    try:
        raw = json.loads(cfg.PLUGINS_STATE_FILE.read_text(encoding="utf-8"))
        return {str(k): bool(v) for k, v in raw.items()} if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _save_state(state: dict[str, bool]) -> None:
    cfg.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = cfg.PLUGINS_STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(cfg.PLUGINS_STATE_FILE)


def discover_plugins(force: bool = False) -> list[dict[str, Any]]:
    with _lock:
        if _metadata and not force:
            state = _load_state()
            return [{**m, "enabled": state.get(name, True)} for name, m in sorted(_metadata.items())]
        _modules.clear()
        _metadata.clear()
        state = _load_state()
        pdir = cfg.PLUGINS_DIR
        if not pdir.is_dir():
            return []
        for py in sorted(pdir.glob("*.py")):
            if py.name.startswith("_"):
                continue
            mod_name = f"jarvis_plugins.{py.stem}"
            try:
                spec = importlib.util.spec_from_file_location(mod_name, py)
                if spec is None or spec.loader is None:
                    continue
                mod = importlib.util.module_from_spec(spec)
                sys.modules[mod_name] = mod
                spec.loader.exec_module(mod)
                meta = getattr(mod, "PLUGIN", None)
                run_fn = getattr(mod, "run", None)
                if isinstance(meta, dict) and callable(run_fn):
                    pname = str(meta.get("name") or py.stem)
                    brief_txt = str(meta.get("brief") or meta.get("description") or "")[:180]
                    desc_txt = str(meta.get("description") or brief_txt)[:400]
                    ov = _PLUGIN_HELP_OVERRIDES.get(pname)
                    help_speech = str(meta.get("help_speech") or (ov[0] if ov else desc_txt))
                    help_example = str(meta.get("help_example") or (ov[1] if ov else ""))
                    _modules[pname] = mod
                    _metadata[pname] = {
                        "name": pname,
                        "file": py.name,
                        "tier": str(meta.get("tier") or "standard"),
                        "brief": brief_txt,
                        "description": desc_txt,
                        "help_speech": help_speech,
                        "help_example": help_example,
                    }
            except Exception as exc:
                _metadata[py.stem] = {
                    "name": py.stem,
                    "file": py.name,
                    "tier": "error",
                    "brief": f"Erro ao carregar: {exc}",
                    "description": str(exc),
                    "help_speech": f"O plugin {py.stem} apresentou erro ao carregar: {exc}",
                    "help_example": "",
                }
        return [{**m, "enabled": state.get(name, True)} for name, m in sorted(_metadata.items())]


def list_plugins(lang: str = "") -> list[dict[str, Any]]:
    raw = discover_plugins(force=False)
    is_en = str(lang or cfg.load_config().get("language") or "pt-BR").strip().lower().startswith("en")
    if not is_en:
        return raw
    localized: list[dict[str, Any]] = []
    for m in raw:
        ov = _PLUGIN_HELP_OVERRIDES_EN.get(str(m.get("name") or ""))
        if ov:
            localized.append({
                **m,
                "brief": ov[0],
                "description": ov[1],
                "help_speech": ov[1],
                "help_example": ov[2],
            })
        else:
            localized.append(m)
    return localized


def toggle_plugin(name: str, enabled: bool) -> dict[str, Any]:
    state = _load_state()
    state[str(name)] = bool(enabled)
    _save_state(state)
    return {"ok": True, "name": name, "enabled": bool(enabled), "plugins": list_plugins()}


def run_plugin(name: str, params: dict[str, Any] | None = None, **kwargs: Any) -> str:
    discover_plugins(force=False)
    state = _load_state()
    if not state.get(name, True):
        return f"Plugin '{name}' está desativado no momento."
    mod = _modules.get(name)
    if mod is None or not callable(getattr(mod, "run", None)):
        return f"Plugin '{name}' não encontrado."
    return str(mod.run(dict(params or {}), **kwargs))
