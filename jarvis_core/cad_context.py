r"""
Unified CAD Software Context & Project Memory Manager for JARVIS Local & HUD
(.\core\cad_context.py)

Responsibilities:
- Maintains full catalog of modeling softwares (SolidCraft, CATIA V5, AutoCAD MCP,
  CADCraft, Orquestrador CAD/CAM Sênior, Blender) with ALL workbenches, real MCP/COM
  commands, installed WASM plugins / user macros, and ECC skills.
- Tracks active CAD software & current project in:
    .\config\active_software_context.json
- Stores persistent per-project memory (bodies, groups, dimensions, rules, edits) in:
    .\memory\cad_projects\<slug>.json
- Injects a compact, high-signal prompt block into JARVIS (`main.py`), HUD chat
  (`server.py`), `solidcraft.py`, and `catia_bridge.py` whenever a software is opened
  or activated.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from jarvis_core import config as _jcfg
BASE_DIR = _jcfg.USER_DATA_DIR
CONFIG_DIR = _jcfg.CONFIG_DIR
MEMORY_DIR = _jcfg.DATA_DIR
PROJECTS_MEM_DIR = MEMORY_DIR / "cad_projects"
ACTIVE_CTX_PATH = CONFIG_DIR / "active_software_context.json"
BRAIN_ROUTING_PATH = CONFIG_DIR / "brain_routing.json"


def _resolve_optional_dir(env_key: str, candidate: str, fallback: Path) -> Path:
    env_val = os.environ.get(env_key, "").strip()
    if env_val:
        return Path(env_val)
    cand = Path(candidate)
    if cand.is_dir():
        return cand
    return fallback


ECC_SKILLS_DIR = _resolve_optional_dir(
    "JARVIS_ECC_SKILLS_DIR",
    r"G:\Ollama Local\ECC_Curated\skills",
    BASE_DIR / "skills",
)
CATIA_MACROS_ROOT = _resolve_optional_dir(
    "JARVIS_CATIA_MACROS_DIR",
    r"D:\01_Trabalho\CATIA\Macros",
    BASE_DIR / "catia_macros",
)

CONFIG_DIR.mkdir(parents=True, exist_ok=True)
PROJECTS_MEM_DIR.mkdir(parents=True, exist_ok=True)


def _slug(name: str, default: str = "projeto_ativo") -> str:
    s = re.sub(r"[^A-Za-z0-9_\-]+", "_", (name or "").strip()).strip("_").lower()
    return s[:64] or default


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


SOFTWARE_CATALOG: dict[str, dict[str, Any]] = {
    "solidcraft": {
        "id": "solidcraft",
        "name": "SolidCraft 3D",
        "icon": "🧊",
        "badge": "0.73.0 · MCP :7878",
        "tagline": "CAD 3D B-Rep Paramétrico · Sólidos · Superfícies · Chapa Metálica · Soldagem · 15 WASM",
        "plugin": "solidcraft",
        "workbenches": [
            {
                "id": "model",
                "name": "Modelo (Sólidos)",
                "icon": "🧱",
                "commands": ["solid.box", "solid.cylinder", "solid.cone", "solid.sphere", "solid.torus", "solid.extrude", "solid.revolve", "solid.sweep", "solid.loft", "solid.hole", "solid.fillet", "solid.chamfer", "solid.shell", "solid.combine", "solid.split_body", "solid.move", "solid.remove", "solid.thread"],
                "prompt_hint": "Criar sólido paramétrico no SolidCraft mantendo o modelo existente e com furos orientados pela face (horizontal/vertical).",
            },
            {
                "id": "surface",
                "name": "Superfície",
                "icon": "🌊",
                "commands": ["surface.extrude", "surface.revolve", "surface.loft", "surface.blend", "surface.fair", "surface.match", "surface.ruled", "surface.offset", "surface.patch", "surface.stitch", "surface.trim", "surface.thicken"],
                "prompt_hint": "Modelar superfície no SolidCraft (surface.extrude/loft/revolve/patch/stitch) e engrossar com surface.thicken se precisar de sólido.",
            },
            {
                "id": "sheet_metal",
                "name": "Chapa Metálica",
                "icon": "📄",
                "commands": ["sheet.manage_rules", "sheet.flange", "sheet.hem", "sheet.bead", "sheet.jog", "sheet.corner_join", "sheet.convert", "sheet.recognize", "sheet.unfold", "sheet.refold", "sheet.flat_pattern", "sheet.export_dxf", "sheet.export_bend_table"],
                "prompt_hint": "Criar chapa dobrada no SolidCraft (sheet.flange base/edge/contour em 30/45/60/90°) e exportar DXF planificado + tabela de dobras CSV.",
            },
            {
                "id": "weldment",
                "name": "Soldagem & Perfis",
                "icon": "🔥",
                "commands": ["frame.member", "frame.trim", "frame.gusset", "frame.plate", "frame.end_cap", "weld.create", "weld.edit", "weld.delete", "weld.sequence", "weld.status"],
                "prompt_hint": "Modelar estrutura soldada com frame.member (mitre/butt), corte angular exato frame.trim, mão-francesa frame.gusset e cordão de solda ISO 4063 weld.create.",
            },
            {
                "id": "assembly",
                "name": "Montar (Componentes & Juntas)",
                "icon": "🧩",
                "commands": ["component.create", "component.rename", "component.activate", "component.move_features", "joint.create", "joint.edit", "joint.limits", "joint.sweep", "browser.group"],
                "prompt_hint": "Organizar peças em grupos/componentes (browser.group, component.create) e definir juntas mecânicas sem colisão.",
            },
            {
                "id": "insert",
                "name": "Inserir & Plugins WASM",
                "icon": "🔌",
                "commands": ["plugin.list", "plugin.run", "gear.insert", "parts.hole_size"],
                "prompt_hint": "Inserir componente via plugin WASM (MetalCraft, Woodwork, Gears, Gridfinity, Lattice, Honeycomb, Mold, TechSquid).",
            },
            {
                "id": "inspect",
                "name": "Inspecionar & Seleção",
                "icon": "🔍",
                "commands": ["selection.get", "select.set", "select.all", "inspect.interference", "inspect.holes", "model.faces", "model.edges", "measure", "inspect_design"],
                "prompt_hint": "Inspecionar itens selecionados (selection.get), furos por eixo (inspect.holes), faces/normais e interferências B-Rep (anti-clash).",
            },
            {
                "id": "annotate",
                "name": "Anotar & Detalhamento",
                "icon": "📏",
                "commands": ["annotation.frame.add", "annotation.frame.edit", "drawing.sheet.add", "drawing.hole_callout", "drawing.gdt.frame.add"],
                "prompt_hint": "Adicionar anotações GD&T, chamadas de furo ou gerar prancha técnica ISO.",
            },
            {
                "id": "manage",
                "name": "Gerenciar (Parâmetros & Histórico)",
                "icon": "⚙️",
                "commands": ["parameters.list", "parameters.add", "parameters.change", "timeline.inspect", "timeline.edit", "timeline.suppress", "timeline.roll_to", "edit.checkpoint", "edit.restore_checkpoint", "edit.undo", "edit.redo"],
                "prompt_hint": "Editar somente o parâmetro/feature alvo via parameters.change ou timeline.edit com edit.checkpoint (NUNCA apagar o modelo inteiro).",
            },
            {
                "id": "view",
                "name": "Vista & Exportação",
                "icon": "👁️",
                "commands": ["view.home", "view.history_layout", "file.save", "file.export", "doc.open", "doc.info"],
                "prompt_hint": "Enquadrar câmera (view.home), salvar .sc e exportar STEP/STL/3MF/DXF.",
            },
        ],
        "rules": [
            "EDIÇÃO CIRÚRGICA OBRIGATÓRIA: ao corrigir tubo, corte angular, furo, face, grupo ou itens selecionados, NUNCA chame file.new nem refaça tudo do zero — use edit_selected / edit_group com edit.checkpoint + edit.restore_checkpoint.",
            "SELEÇÃO AO VIVO: leia sempre selection.get + model.faces + inspect.holes antes de alterar peças selecionadas.",
            "FUROS MULTI-EIXO: use holeOnFace() / endHolesOnFlange() passando direction=[-nx,-ny,-nz] em abas verticais e horizontais (ex.: suporte em L com 2 furos em Z + 2 em X).",
            "TUBOS & CORTES: use hollowTube/hollowRectTube para vazados, frame.trim/trimTubeToFace para encostar/cortar em ângulo (30°/45°/60°) e replaceTubeInPlace para trocar 1 tubo sem tocar nos demais.",
            "SUPERFÍCIE & CHAPA: passe curves explicitamente em surface.extrude para perfis abertos; feche com surface.thicken; use sheet.flange / sheet.convert / sheet.unfold para chapas dobradas.",
            "ESCOLHA DO MÓDULO ADEQUADO (LIVRE PARA COMBINAR): use sempre o workbench correto no mesmo projeto — Chapa Metálica (sheet.*) para chapas dobradas/calhas/rufos/gabinetes, Superfície (surface.*) para capôs de carro/para-lamas/carenagens orgânicas, Soldagem & Perfis (frame.member + weld.create) para terças U/vigas/tubos/galpões, Sólidos/NURBS/Loft para peças usinadas e móveis escultóricos, Montar (browser.group/component/joint) e Plugins WASM.",
            "GRUPOS: use browser.group para agrupar subconjuntos (ex.: Mesa, Cadeira_1..4, Fixadores) e transformGroup para mover/editar em grupo.",
            "ANTI-CLASH: sempre valide com inspect.interference após criação ou edição.",
        ],
        "skill_prefixes": ["solidcraft-surgical-and-workbenches", "solidcraft-aerospace-galley", "solidcraft-hexcel-sandwich-panels", "solidcraft-sheetmetal-enclosures", "solidcraft-surface-automotive", "solidcraft-steel-structures", "solidcraft-furniture-sculptural", "solidcraft-editing", "solidcraft-modeling", "solidcraft-sheet-metal", "solidcraft-assemblies", "solidcraft-hole-fastener-rules"],
    },
    "catia": {
        "id": "catia",
        "name": "CATIA V5",
        "icon": "✈️",
        "badge": "COM / VBA / Macros",
        "tagline": "Part Design · GSD Superfícies · Generative Sheetmetal · Assembly · Drafting · Painel Hub",
        "plugin": "catia_bridge",
        "workbenches": [
            {
                "id": "part_design",
                "name": "Part Design (Sólidos)",
                "icon": "🧱",
                "commands": ["ShapeFactory.AddNewPad", "ShapeFactory.AddNewPocket", "ShapeFactory.AddNewHoleFromPoint", "ShapeFactory.AddNewShaft", "ShapeFactory.AddNewGroove", "ShapeFactory.AddNewRib", "ShapeFactory.AddNewSlot", "ShapeFactory.AddNewConstRadEdgeFillet", "ShapeFactory.AddNewChamfer", "ShapeFactory.AddNewShell"],
                "prompt_hint": "Gerar/editar sólido CATIA V5 no Part Design preservando o PartBody e usando AddNewHoleFromPoint com face de referência em abas verticais/horizontais.",
            },
            {
                "id": "gsd_surface",
                "name": "GSD (Superfícies)",
                "icon": "🌊",
                "commands": ["HybridShapeFactory.AddNewExtrude", "HybridShapeFactory.AddNewRevolve", "HybridShapeFactory.AddNewLoft", "HybridShapeFactory.AddNewSweepExplicit", "HybridShapeFactory.AddNewFill", "HybridShapeFactory.AddNewJoin", "HybridShapeFactory.AddNewSplit", "HybridShapeFactory.AddNewTrim", "HybridShapeFactory.AddNewOffset", "ShapeFactory.AddNewThickSurface"],
                "prompt_hint": "Modelar superfície CATIA V5 no Geometrical Set (HybridBodies) com HybridShapeFactory e espessar com AddNewThickSurface.",
            },
            {
                "id": "sheetmetal",
                "name": "Generative Sheetmetal",
                "icon": "📄",
                "commands": ["SheetMetalFactory.AddNewWall", "SheetMetalFactory.AddNewWallOnEdge", "SheetMetalFactory.AddNewFlange", "SheetMetalFactory.AddNewBend", "SheetMetalFactory.AddNewBead", "SheetMetalFactory.AddNewCutout", "SheetMetalFactory.AddNewLouver", "SheetMetalFactory.AddNewCornerRelief", "SheetMetalFactory.AddNewUnfold", "SheetMetalFactory.AddNewFold", "SheetMetalParameters"],
                "prompt_hint": "Criar chapa dobrada no Generative Sheetmetal Design definindo K-Factor, raio de dobra e planificação.",
            },
            {
                "id": "assembly",
                "name": "Assembly Design",
                "icon": "🧩",
                "commands": ["Product.Products.AddComponentsFromFiles", "Product.Connections", "Constraint.Type=catCstTypeCstCoincidence", "Constraint.Type=catCstTypeOffset", "Product.Update"],
                "prompt_hint": "Montar subconjuntos CATProduct com Constraints (Coincidence/Contact/Offset) e editar instâncias sem recriar o produto.",
            },
            {
                "id": "drafting",
                "name": "Drafting 2D",
                "icon": "📐",
                "commands": ["DrawingDocument.Sheets", "DrawingView.GenerativeBehavior", "DrawingViews.Add", "DrawingDimensions", "DrawingTables"],
                "prompt_hint": "Gerar vistas 2D, cotas, PartList e exportação DWG/PDF no CATDrawing.",
            },
            {
                "id": "harness",
                "name": "Electrical Harness",
                "icon": "⚡",
                "commands": ["EhiBundleSegment", "Branchable", "modMedir3D", "modMedir2D", "CATIA_Wire_Exporter"],
                "prompt_hint": "Medir chicotes/mangueiras 3D e 2D usando rotinas equivalentes ao CATIA_Painel_Hub.",
            },
            {
                "id": "macros_hub",
                "name": "Painel Hub & Macros",
                "icon": "🧰",
                "commands": ["modMain.CATMain", "modMedir3D", "modMedir2D", "modPartList2D", "BoundingBox.CATScript", "MIRROR_V0.CATScript", "SYMMETRY_V0.CATScript", "SAVE-AS-DWG-E-PDF.catvbs"],
                "prompt_hint": "Executar ou adaptar uma macro existente de D:\\01_Trabalho\\CATIA\\Macros.",
            },
        ],
        "rules": [
            "EDIÇÃO CIRÚRGICA NO CATIA V5: ao editar peça, grupo ou seleção (ActiveDocument.Selection), NUNCA recrie o PartDocument/PartBody do zero — altere apenas os Parameters, features selecionadas ou adicione no Body/Geometrical Set alvo e execute Part.Update().",
            "FUROS MULTI-EIXO: use AddNewHoleFromPoint(x, y, z, refFace, depth) apontando exatamente para a referência planar da aba vertical ou horizontal.",
            "SUPERFÍCIES (GSD): coloque sempre superfícies em HybridBodies (Geometrical Sets), não no PartBody sólido; junte com AddNewJoin e engrosse com AddNewThickSurface.",
            "REAPROVEITE MACROS: consulte D:\\01_Trabalho\\CATIA\\Macros (CATIA_Painel_Hub, CATIA_Wire_Exporter, Macros_Catia_Testar) antes de reescrever utilitários.",
            "CHAPA METÁLICA: defina Thickness e BendRadius em SheetMetalParameters antes de criar Walls/Flanges.",
        ],
        "skill_prefixes": ["catia-v5-senior-modeling", "solidcraft-hexcel-sandwich-panels"],
    },
    "autocad_mcp": {
        "id": "autocad_mcp",
        "name": "AutoCAD MCP Pro",
        "icon": "📏",
        "badge": "v1.8.1 · 258 Tools",
        "tagline": "Detalhamento 2D ISO A3 · Layers · Cotas ISO 129 · Blocos · QA drawing_critique (ezdxf/COM)",
        "plugin": "autocad_mcp",
        "workbenches": [
            {"id": "drafting_2d", "name": "Desenho 2D", "icon": "✏️", "commands": ["entity_create", "polyline_create", "circle_create", "hatch_create", "layer_manage"], "prompt_hint": "Desenhar geometria 2D em layers separados no AutoCAD MCP."},
            {"id": "dimensioning", "name": "Cotas & ISO 129", "icon": "📐", "commands": ["dim_linear", "dim_aligned", "dim_radial", "dim_angular", "leader_create", "drawing_critique"], "prompt_hint": "Cotar desenho conforme ISO 129/286 e auditar com drawing_critique."},
            {"id": "blocks_bom", "name": "Blocos, Prancha & BOM", "icon": "📋", "commands": ["block_insert", "titleblock_iso_a3", "bom_table", "export_pdf", "export_dxf"], "prompt_hint": "Montar prancha ISO A3 com bloco de título e lista BOM."},
        ],
        "rules": [
            "Sempre separar camadas por componente (FRAME, SHEET, CENTERLINES, DIMENSIONS, SECTION_AA, TITLEBLOCK, BOM).",
            "Executar inspect_dxf / drawing_critique ao final para garantir 0 issues.",
        ],
        "skill_prefixes": ["autocad-mcp-premium"],
    },
    "cadcraft": {
        "id": "cadcraft",
        "name": "CADCraft + Anatomy",
        "icon": "📐",
        "badge": "0.21.0 · :7979",
        "tagline": "2D/3D Ao Vivo · 22 Presets · Vista Isométrica 3D Anatomy · DXF/STL/CATScript",
        "plugin": "cadcraft",
        "workbenches": [
            {"id": "live_2d", "name": "Desenho 2D Ao Vivo", "icon": "✏️", "commands": ["ai_design", "modify", "list", "cmdline", "script"], "prompt_hint": "Desenhar ou editar entidades no CADCraft 0.21.0 ao vivo (:7979) mantendo o desenho atual."},
            {"id": "anatomy_3d", "name": "Vista 3D Anatomy", "icon": "🎨", "commands": ["render_anatomy_3d", "render_blueprint_2d", "export_catscript"], "prompt_hint": "Gerar ilustração isométrica 3D Anatomy e exportar DXF/STL/CATScript."},
        ],
        "rules": [
            "Sempre chamar list antes de modify; usar keep_existing=True ao adicionar peças ao desenho atual.",
            "Para peças 3D B-Rep reais, tubos vazados com corte angular ou furos multi-eixo, prefira SolidCraft 3D ou CATIA V5.",
        ],
        "skill_prefixes": [],
    },
    "cad_senior": {
        "id": "cad_senior",
        "name": "Orquestrador CAD/CAM",
        "icon": "🏭",
        "badge": "Multi-Software · Anti-Clash",
        "tagline": "Decomposição Sênior -> 3D (SolidCraft ou CATIA) -> Anti-Clash -> Prancha ISO A3 + BOM XLSX",
        "plugin": "cad_senior_orchestrator",
        "workbenches": [
            {"id": "decompose", "name": "Decomposição & Planos", "icon": "🗂️", "commands": ["plan"], "prompt_hint": "Planejar subconjuntos, grupos, planos de referência, interfaces e folgas antes de modelar."},
            {"id": "build_3d", "name": "Modelagem 3D + Anti-Clash", "icon": "🧊", "commands": ["build_3d"], "prompt_hint": "Modelar conjunto completo 3D (SolidCraft ou CATIA) e validar 0 interferências."},
            {"id": "detail_2d", "name": "Detalhamento ISO A3 + BOM", "icon": "📋", "commands": ["detail_2d", "build_full"], "prompt_hint": "Gerar prancha ISO A3, corte A-A, cotas ISO 129 e BOM .xlsx."},
        ],
        "rules": [
            "Suportar target_software = solidcraft | catia | both e output_mode = both | 3d | 2d.",
            "Pesquisar referências reais/normas antes de inventar medidas de conjuntos complexos.",
        ],
        "skill_prefixes": ["solidcraft-assemblies", "solidcraft-dfm-review"],
    },
    "blender": {
        "id": "blender",
        "name": "Blender 3D",
        "icon": "🟠",
        "badge": "Scripts Python",
        "tagline": "Renderização, malhas orgânicas e animações via Python bpy",
        "plugin": "blender_bridge",
        "workbenches": [
            {"id": "mesh_render", "name": "Malha & Render", "icon": "🎬", "commands": ["generate_script", "render"], "prompt_hint": "Criar cena/render em Python bpy no Blender."},
        ],
        "rules": ["Use Blender para render visual/orgânico; use SolidCraft/CATIA para precisão mecânica B-Rep."],
        "skill_prefixes": [],
    },
    "video_edit": {
        "id": "video_edit",
        "name": "Edição de Vídeo",
        "icon": "🎬",
        "badge": "Antigravity · FFmpeg / Studio",
        "tagline": "Cortes · Legendas · Áudio · Render MP4/Shorts · Automação de Vídeo via Antigravity",
        "plugin": "antigravity_agent",
        "workbenches": [
            {"id": "cut_timeline", "name": "Corte & Timeline", "icon": "✂️", "commands": ["ffmpeg_trim", "ffmpeg_concat", "scene_split"], "prompt_hint": "Cortar, juntar ou acelerar clipes de vídeo via FFmpeg mantendo áudio sincronizado."},
            {"id": "subtitles", "name": "Legendas & Transcrição", "icon": "💬", "commands": ["whisper_transcribe", "srt_burn", "captions_shorts"], "prompt_hint": "Transcrever áudio com Whisper e queimar legendas estilizadas no vídeo."},
            {"id": "audio_mix", "name": "Áudio & Mixagem", "icon": "🎚️", "commands": ["loudnorm", "extract_audio", "noise_reduce", "bgm_mix"], "prompt_hint": "Normalizar volume, remover ruído ou mixar trilha sonora no vídeo."},
            {"id": "color_render", "name": "Cor, Filtros & Render", "icon": "🎞️", "commands": ["scale_1080p", "shorts_9x16", "export_mp4_h264"], "prompt_hint": "Aplicar filtros de cor, reenquadrar 9:16 para Shorts/Reels e exportar MP4 otimizado."},
        ],
        "rules": [
            "ANTIGRAVITY CÉREBRO DE VÍDEO: execute pipelines completos via FFmpeg/Python verificando duração, resolução, codec e áudio real no arquivo final.",
            "Nunca sobrescreva o vídeo original sem pedido explícito — salve saída com sufixo (_editado, _shorts, _legendado).",
        ],
        "skill_prefixes": [],
    },
}


BRAIN_MODE_PRESETS: dict[str, dict[str, Any]] = {
    "jarvis": {
        "label": "Cérebro Direto: JARVIS Plugins",
        "badge": "DIRETO",
        "description": "Plugins do JARVIS executam tudo diretamente (sem delegar ao agy.EXE)",
        "antigravity_takeover": False,
        "antigravity_domains": [],
        "jarvis_domains": [
            "conversation", "web_search", "research", "local_tasks", "general",
            "video_edit", "cad", "youtube", "whatsapp", "email", "reminders", "pc_simple",
        ],
    },
    "antigravity_cad": {
        "label": "Cérebro CAD: Antigravity (Só CAD 3D/2D)",
        "badge": "AGY CAD",
        "description": "Antigravity: Só CAD 3D/2D | JARVIS: Voz · Pesquisas · PC · Vídeo · Apps",
        "antigravity_takeover": True,
        "antigravity_domains": [
            "solidcraft", "cadcraft", "catia", "autocad_mcp", "cad_senior", "blender",
        ],
        "jarvis_domains": [
            "conversation", "web_search", "research", "local_tasks", "general",
            "video_edit", "youtube", "whatsapp", "email", "reminders", "pc_simple",
        ],
    },
    "antigravity_total": {
        "label": "Cérebro Total Híbrido: Antigravity + JARVIS",
        "badge": "AGY FULL",
        "description": "Híbrido Total: Antigravity (Pesquisas · PC · Serviços · Vídeo · CAD) + JARVIS Voz/Plugins",
        "antigravity_takeover": True,
        "antigravity_domains": [
            "solidcraft", "cadcraft", "catia", "autocad_mcp", "cad_senior", "blender",
            "video_edit", "research", "local_tasks", "general", "code",
        ],
        "jarvis_domains": [
            "conversation", "youtube", "whatsapp", "email", "reminders", "pc_simple",
        ],
    },
}


_DEFAULT_BRAIN_ROUTING: dict[str, Any] = {
    "brain_mode": "antigravity_total",
    **BRAIN_MODE_PRESETS["antigravity_total"],
}


def _normalize_brain_mode(
    val: Any,
    fallback_takeover: bool | None = None,
    fallback_domains: list[str] | None = None,
) -> str:
    raw = str(val or "").strip().lower()
    if raw in ("jarvis", "direct", "direto", "plugins"):
        return "jarvis"
    if raw in ("antigravity_cad", "cad", "cad_only", "agy_cad", "so_cad"):
        return "antigravity_cad"
    if raw in ("antigravity_total", "total", "hybrid", "hibrido", "full", "agy_total", "agy_full"):
        return "antigravity_total"
    doms = set(str(x).strip().lower() for x in (fallback_domains or []) if str(x).strip())
    if raw == "antigravity":
        if doms & {"research", "local_tasks", "general", "video_edit"}:
            return "antigravity_total"
        return "antigravity_cad"
    if fallback_takeover is False:
        return "jarvis"
    if fallback_takeover is True:
        if doms & {"research", "local_tasks", "general", "video_edit"}:
            return "antigravity_total"
        return "antigravity_cad"
    # Video Edit (Antigravity FFmpeg / Timeline)
    st["video_edit"] = {
        "online": True,
        "installed": True,
        "detail": "Antigravity · FFmpeg / Timeline / Legendas",
        "extras": [],
        "extras_label": "Pipelines de Vídeo",
    }

    return str(_DEFAULT_BRAIN_ROUTING["brain_mode"])


def _is_en(lang: str = "") -> bool:
    raw = str(lang or _jcfg.load_config().get("language") or "pt-BR").strip().lower()
    return raw.startswith("en")


_BRAIN_MODE_PRESETS_EN: dict[str, dict[str, str]] = {
    "jarvis": {
        "label": "Direct Brain: JARVIS Plugins",
        "badge": "DIRECT",
        "description": "Direct native JARVIS plugins for chat, web, PC, and CAD.",
    },
    "antigravity_cad": {
        "label": "CAD Brain: Antigravity (3D/2D Only)",
        "badge": "AGY CAD",
        "description": "Antigravity handles 3D/2D CAD only; JARVIS handles chat, web, and PC.",
    },
    "antigravity_total": {
        "label": "Full Hybrid Brain: Antigravity + JARVIS",
        "badge": "AGY FULL",
        "description": "Full Hybrid: Antigravity (Research · PC · Services · Video · CAD) + JARVIS Voice.",
    },
}


def _apply_brain_preset(mode: str, updated_at: str = "", lang: str = "") -> dict[str, Any]:
    norm_mode = mode if mode in BRAIN_MODE_PRESETS else "antigravity_total"
    preset = BRAIN_MODE_PRESETS[norm_mode]
    en_ov = _BRAIN_MODE_PRESETS_EN.get(norm_mode) if _is_en(lang) else None
    return {
        "brain_mode": norm_mode,
        "label": en_ov["label"] if en_ov else preset["label"],
        "badge": en_ov["badge"] if en_ov else preset["badge"],
        "description": en_ov["description"] if en_ov else preset["description"],
        "antigravity_takeover": bool(preset["antigravity_takeover"]),
        "antigravity_domains": list(preset["antigravity_domains"]),
        "jarvis_domains": list(preset["jarvis_domains"]),
        "updated_at": updated_at,
    }


def load_brain_routing(lang: str = "") -> dict[str, Any]:
    out = _apply_brain_preset(str(_DEFAULT_BRAIN_ROUTING["brain_mode"]), updated_at="", lang=lang)
    if BRAIN_ROUTING_PATH.is_file():
        try:
            raw = json.loads(BRAIN_ROUTING_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw_doms = raw.get("antigravity_domains") if isinstance(raw.get("antigravity_domains"), list) else None
                raw_takeover = bool(raw["antigravity_takeover"]) if "antigravity_takeover" in raw else None
                mode = _normalize_brain_mode(raw.get("brain_mode"), fallback_takeover=raw_takeover, fallback_domains=raw_doms)
                out = _apply_brain_preset(mode, updated_at=str(raw.get("updated_at") or ""), lang=lang)
                # Preserve explicit custom domain overrides only when brain_mode wasn't changed
                if "brain_mode" in raw and isinstance(raw.get("antigravity_domains"), list) and mode != "jarvis":
                    cleaned = [str(x).strip() for x in raw["antigravity_domains"] if str(x).strip()]
                    if cleaned:
                        out["antigravity_domains"] = cleaned
                if "brain_mode" in raw and isinstance(raw.get("jarvis_domains"), list):
                    cleaned_j = [str(x).strip() for x in raw["jarvis_domains"] if str(x).strip()]
                    if cleaned_j:
                        out["jarvis_domains"] = cleaned_j
        except Exception:
            pass
    return out


def save_brain_routing(updates: dict[str, Any]) -> dict[str, Any]:
    cur = load_brain_routing()
    if isinstance(updates, dict):
        if "brain_mode" in updates and updates.get("brain_mode"):
            mode = _normalize_brain_mode(updates.get("brain_mode"))
            cur = _apply_brain_preset(mode)
        elif "antigravity_takeover" in updates:
            takeover = bool(updates["antigravity_takeover"])
            mode = "jarvis" if not takeover else _normalize_brain_mode(
                updates.get("antigravity_mode") or "antigravity_cad",
                fallback_takeover=True,
                fallback_domains=updates.get("antigravity_domains") if isinstance(updates.get("antigravity_domains"), list) else None,
            )
            cur = _apply_brain_preset(mode)
        if isinstance(updates.get("antigravity_domains"), list):
            cur["antigravity_domains"] = [str(x).strip() for x in updates["antigravity_domains"] if str(x).strip()]
        if isinstance(updates.get("jarvis_domains"), list):
            cur["jarvis_domains"] = [str(x).strip() for x in updates["jarvis_domains"] if str(x).strip()]
    cur["updated_at"] = _now_iso()
    BRAIN_ROUTING_PATH.write_text(json.dumps(cur, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return cur


def build_brain_routing_prompt_block(lang: str = "") -> str:
    br = load_brain_routing(lang=lang)
    mode = br.get("brain_mode", "antigravity_total")
    if _is_en(lang):
        if mode == "jarvis":
            return (
                "[ACTIVE BRAIN MODE: 1 · JARVIS PLUGINS (DIRECT)]\n"
                "Execute everything directly using native JARVIS plugins (chat, web search, local tasks, YouTube, WhatsApp, email, CAD). "
                "Do NOT delegate automatically to antigravity_agent unless explicitly requested by the user."
            )
        if mode == "antigravity_cad":
            return (
                "[ACTIVE BRAIN MODE: 2 · ANTIGRAVITY (3D/2D CAD ONLY)]\n"
                "Call antigravity_agent(action='start', ..., engine='agy') ONLY for 3D/2D CAD projects/edits "
                "(solidcraft, cadcraft, catia, autocad, blender). "
                "Handle everything else (research, local tasks, general services, video, YouTube, WhatsApp, email, chat) "
                "directly via JARVIS plugins."
            )
        return (
            "[ACTIVE BRAIN MODE: 3 · FULL HYBRID ANTIGRAVITY + JARVIS]\n"
            "Keep JARVIS responsive for fast voice chat and everyday controls (YouTube, WhatsApp, email, reminders, simple volume/apps). "
            "Call antigravity_agent(action='start', domain=<'research'|'local_tasks'|'general'|'video_edit'|'code'|'solidcraft'|'catia'|'autocad'|'cadcraft'|'blender'>, engine='agy') "
            "for deep research, local PC automation, general services, video editing, code, and all 3D/2D CAD. "
            "Progress (%), stages, and completion stream live to the HUD bar and voice."
        )
    if mode == "jarvis":
        return (
            "[MODO DE CÉREBRO ATIVO: 1 · JARVIS PLUGINS (DIRETO)]\n"
            "Execute tudo diretamente com os plugins nativos do JARVIS (conversa, pesquisa web, tarefas locais, YouTube, WhatsApp, email, CAD). "
            "NÃO delegue automaticamente para antigravity_agent salvo pedido explícito do usuário."
        )
    if mode == "antigravity_cad":
        return (
            "[MODO DE CÉREBRO ATIVO: 2 · ANTIGRAVITY (SÓ CAD 3D/2D)]\n"
            "Chame antigravity_agent(action='start', ..., engine='agy') SOMENTE para projetos/edições CAD 3D/2D "
            "(solidcraft, cadcraft, catia, autocad, blender). "
            "Todo o restante (pesquisas, tarefas locais, serviços gerais, vídeo, YouTube, WhatsApp, email, conversa) "
            "deve ser atendido diretamente pelos plugins do JARVIS."
        )
    return (
        "[MODO DE CÉREBRO ATIVO: 3 · ANTIGRAVITY TOTAL HÍBRIDO + JARVIS]\n"
        "Mantenha o JARVIS livre para conversa rápida por voz e controles do dia-a-dia (YouTube, WhatsApp, email, lembretes, volume/apps simples). "
        "Chame antigravity_agent(action='start', domain=<'research'|'local_tasks'|'general'|'video_edit'|'code'|'solidcraft'|'catia'|'autocad'|'cadcraft'|'blender'>, engine='agy') "
        "para pesquisas aprofundadas, tarefas locais/automação no PC, serviços gerais, edição de vídeo, código e todo CAD 3D/2D. "
        "O progresso (%), etapas e conclusão chegam ao vivo pela barra do HUD e por voz."
    )


def load_active_context() -> dict[str, Any]:
    if not ACTIVE_CTX_PATH.is_file():
        return {}
    try:
        data = json.loads(ACTIVE_CTX_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_active_context(ctx: dict[str, Any]) -> None:
    ACTIVE_CTX_PATH.write_text(json.dumps(ctx, indent=2, ensure_ascii=False), encoding="utf-8")


def _project_mem_path(project_name: str) -> Path:
    return PROJECTS_MEM_DIR / f"{_slug(project_name, 'projeto_geral')}.json"


def load_project_memory(project_name: str) -> dict[str, Any]:
    p = _project_mem_path(project_name)
    if not p.is_file():
        return {
            "project_name": project_name or "projeto_geral",
            "slug": _slug(project_name, "projeto_geral"),
            "software": "",
            "created_at": _now_iso(),
            "updated_at": _now_iso(),
            "rules": [],
            "bodies_and_groups": [],
            "events": [],
        }
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {"project_name": project_name, "slug": _slug(project_name), "rules": [], "bodies_and_groups": [], "events": []}


def record_project_event(
    software_id: str,
    project_name: str,
    action: str,
    summary: str,
    bodies: list[str] | None = None,
    rules: list[str] | None = None,
) -> dict[str, Any]:
    pname = (project_name or "").strip()
    if not pname:
        pname = str(load_active_context().get("project_name") or "projeto_geral")
    mem = load_project_memory(pname)
    mem["project_name"] = pname
    mem["software"] = software_id or mem.get("software") or "solidcraft"
    mem["updated_at"] = _now_iso()
    if bodies:
        existing = list(mem.get("bodies_and_groups") or [])
        for b in bodies:
            bs = str(b).strip()
            if bs and bs not in existing:
                existing.append(bs)
        mem["bodies_and_groups"] = existing[-120:]
    if rules:
        existing_r = list(mem.get("rules") or [])
        for r in rules:
            rs = str(r).strip()
            if rs and rs not in existing_r:
                existing_r.append(rs)
        mem["rules"] = existing_r[-30:]
    ev = list(mem.get("events") or [])
    now_str = _now_iso()
    deduped = False
    if str(action or "event") == "activate" and ev:
        last_ev = ev[-1]
        if (
            isinstance(last_ev, dict)
            and last_ev.get("action") == "activate"
            and last_ev.get("software") == software_id
        ):
            try:
                prev_dt = datetime.strptime(str(last_ev.get("ts") or ""), "%Y-%m-%d %H:%M:%S")
                if (datetime.strptime(now_str, "%Y-%m-%d %H:%M:%S") - prev_dt).total_seconds() < 60:
                    last_ev["ts"] = now_str
                    deduped = True
            except Exception:
                pass
    if not deduped:
        ev.append({
            "ts": now_str,
            "software": software_id,
            "action": str(action or "event"),
            "summary": str(summary or "")[:360],
        })
    mem["events"] = ev[-40:]
    out = _project_mem_path(pname)
    out.write_text(json.dumps(mem, indent=2, ensure_ascii=False), encoding="utf-8")
    return mem


def _load_skill_titles(prefixes: list[str]) -> list[str]:
    if not ECC_SKILLS_DIR.is_dir():
        return []
    found: list[str] = []
    for pref in prefixes:
        d = ECC_SKILLS_DIR / pref
        if d.is_dir() and (d / "SKILL.md").is_file():
            found.append(pref)
    if not found and "solidcraft" in " ".join(prefixes):
        for d in sorted(ECC_SKILLS_DIR.glob("solidcraft-*")):
            if d.is_dir() and (d / "SKILL.md").is_file():
                found.append(d.name)
    return found


def _load_user_cad_prefs() -> list[str]:
    lt_path = MEMORY_DIR / "long_term.json"
    if not lt_path.is_file():
        return []
    try:
        data = json.loads(lt_path.read_text(encoding="utf-8"))
        prefs = data.get("preferences") or {}
        out: list[str] = []
        for k in ("cad_drawing_rules", "cad_keep_history_rule", "favorite_cad_software"):
            v = (prefs.get(k) or {}).get("value")
            if v:
                out.append(f"{k}: {v}")
        return out
    except Exception:
        return []


def _get_live_statuses() -> dict[str, dict[str, Any]]:
    st: dict[str, dict[str, Any]] = {}
    # SolidCraft
    try:
        from jarvis_plugins import _solidcraft_engine as sceng
        sc = sceng.get_status()
        st["solidcraft"] = {
            "online": bool(sc.get("live_running")),
            "installed": bool(sc.get("installed")),
            "version": sc.get("version", ""),
            "port": sc.get("live_port"),
            "detail": f"v{sc.get('version')} · {'AO VIVO :' + str(sc.get('live_port')) if sc.get('live_running') else 'Headless pronto'} · {sc.get('wasm_plugin_count', 0)} WASM · {sc.get('skills_count', 0)} Skills",
            "extras": [
                {"id": p["id"], "name": p.get("name", p["id"]), "version": p.get("version", ""), "entries": p.get("entries", [])[:10]}
                for p in (sc.get("wasm_plugins") or [])
            ],
            "extras_label": "Plugins WASM Instalados",
        }
    except Exception as exc:
        st["solidcraft"] = {"online": False, "installed": False, "detail": f"Erro: {exc}", "extras": [], "extras_label": "Plugins WASM"}

    # CATIA V5
    try:
        from jarvis_plugins import _catia_engine as ceng
        cs = ceng.get_status()
        macros = ceng.scan_user_macros(limit=40)
        st["catia"] = {
            "online": bool(cs.get("connected")),
            "installed": bool(cs.get("macros_count", 0) > 0 or cs.get("connected")),
            "version": cs.get("active_workbench", "COM/VBA"),
            "port": None,
            "detail": (
                f"CONECTADO · Doc: {cs.get('active_doc_name') or 'nenhum'} · {cs.get('macros_count', 0)} macros"
                if cs.get("connected")
                else f"Standby COM/VBA · {cs.get('macros_count', 0)} macros em D:\\01_Trabalho\\CATIA\\Macros"
            ),
            "extras": [{"id": m["name"], "name": m["name"], "version": m["ext"], "entries": [m["folder"]]} for m in macros[:25]],
            "extras_label": "Macros CATIA Descobertas",
        }
    except Exception:
        macros = []
        if CATIA_MACROS_ROOT.is_dir():
            for ext in ("*.CATScript", "*.catvbs", "*.catvba", "*.bas"):
                for fp in list(CATIA_MACROS_ROOT.rglob(ext))[:10]:
                    macros.append({"id": fp.name, "name": fp.name, "version": fp.suffix, "entries": [fp.parent.name]})
        st["catia"] = {
            "online": False,
            "installed": bool(macros),
            "detail": f"Standby COM/VBA · {len(macros)} macros",
            "extras": macros[:20],
            "extras_label": "Macros CATIA Descobertas",
        }

    # AutoCAD MCP
    try:
        from jarvis_plugins import autocad_mcp as amcp
        ac = amcp._status_info() if hasattr(amcp, "_status_info") else {}
        st["autocad_mcp"] = {
            "online": bool(ac.get("installed", True)),
            "installed": bool(ac.get("installed", True)),
            "detail": f"v{ac.get('version', '1.8.1')} · {ac.get('tools_registered', 258)} tools · {ac.get('dxf_count', 0)} DXFs",
            "extras": [{"id": "dxf", "name": f, "version": "DXF", "entries": ["CADCraft_Projects"]} for f in (ac.get("recent_dxf") or [])[:12]],
            "extras_label": "DXFs Recentes",
        }
    except Exception:
        st["autocad_mcp"] = {"online": True, "installed": True, "detail": "v1.8.1 · 258 tools headless ezdxf", "extras": [], "extras_label": "DXFs Recentes"}

    # CADCraft
    try:
        from jarvis_plugins import _cadcraft_engine as cceng
        live = cceng.is_cadcraft_live() if hasattr(cceng, "is_cadcraft_live") else False
        st["cadcraft"] = {
            "online": bool(live),
            "installed": True,
            "port": 7979 if live else None,
            "detail": f"{'AO VIVO :7979' if live else 'Standby :7979'} · 22 Presets + 3D Anatomy",
            "extras": [],
            "extras_label": "Presets CADCraft (22)",
        }
    except Exception:
        st["cadcraft"] = {"online": False, "installed": True, "detail": "Standby :7979 · 22 Presets", "extras": [], "extras_label": "Presets"}

    # Senior Orchestrator
    st["cad_senior"] = {
        "online": True,
        "installed": True,
        "detail": "SolidCraft + CATIA V5 + AutoCAD MCP + BOM XLSX",
        "extras": [],
        "extras_label": "Pipeline Multi-Software",
    }

    # Blender
    try:
        from jarvis_plugins import blender_bridge as bbr
        found = bbr._find_blender() if hasattr(bbr, "_find_blender") else None
        st["blender"] = {
            "online": False,
            "installed": bool(found),
            "detail": f"Instalado ({Path(found).name})" if found else "Scripts Python bpy (Blender não detectado no PATH)",
            "extras": [],
            "extras_label": "Templates bpy",
        }
    except Exception:
        st["blender"] = {"online": False, "installed": False, "detail": "Scripts Python bpy", "extras": [], "extras_label": "Templates"}

    # Video Edit (Antigravity FFmpeg / Timeline)
    st["video_edit"] = {
        "online": True,
        "installed": True,
        "detail": "Antigravity · FFmpeg / Timeline / Legendas",
        "extras": [],
        "extras_label": "Pipelines de Vídeo",
    }

    return st


_SW_NAME_EN: dict[str, str] = {
    "solidcraft": "SolidCraft 3D",
    "catia": "CATIA V5",
    "autocad_mcp": "AutoCAD MCP Pro",
    "cadcraft": "CADCraft + Anatomy",
    "cad_senior": "CAD/CAM Orchestrator",
    "blender": "Blender 3D",
    "video_edit": "Video Editing",
}
_SW_TAGLINE_EN: dict[str, str] = {
    "solidcraft": "Parametric B-Rep 3D CAD · Solids · Surfaces · Sheet Metal · Weldments · 15 WASM",
    "catia": "Part Design · GSD Surfaces · Generative Sheetmetal · Assembly · Drafting · Hub Panel",
    "autocad_mcp": "2D Technical Drafting · Layers · ISO 129 Dimensions · Blocks · QA drawing_critique (ezdxf/COM)",
    "cadcraft": "Live 2D/3D · 22 Presets · Isometric 3D Anatomy View · DXF/STL/CATScript",
    "cad_senior": "Senior Decomposition -> 3D (SolidCraft or CATIA) -> Anti-Clash -> ISO A3 Drawing + BOM XLSX",
    "blender": "Rendering, organic meshes, and animations via Python bpy",
    "video_edit": "Cuts · Subtitles · Audio · MP4/Shorts Render · Video Automation via Antigravity",
}
_WB_NAME_EN: dict[str, str] = {
    "Modelo (Sólidos)": "Model (Solids)",
    "Superfície": "Surface",
    "Chapa Metálica": "Sheet Metal",
    "Soldagem & Perfis": "Weldments & Frames",
    "Montar (Componentes & Juntas)": "Assembly (Components & Joints)",
    "Inserir & Plugins WASM": "Insert & WASM Plugins",
    "Inspecionar & Seleção": "Inspect & Selection",
    "Anotar & Detalhamento": "Annotate & Detailing",
    "Gerenciar (Parâmetros & Histórico)": "Manage (Parameters & History)",
    "Vista & Exportação": "View & Export",
    "Part Design (Sólidos)": "Part Design (Solids)",
    "GSD (Superfícies)": "GSD (Surfaces)",
    "Generative Sheetmetal": "Generative Sheet Metal",
    "Assembly Design": "Assembly Design",
    "Drafting 2D": "2D Drafting",
    "Electrical Harness": "Electrical Harness",
    "Painel Hub & Macros": "Hub Panel & Macros",
    "Chapa Metálica (Sheetmetal)": "Sheet Metal",
    "Montagem (Assembly)": "Assembly",
    "Detalhamento (Drafting)": "Drafting",
    "Desenho 2D": "2D Drafting",
    "Cotas & ISO 129": "Dimensions & ISO 129",
    "Blocos, Prancha & BOM": "Blocks, Sheet & BOM",
    "Desenho 2D Ao Vivo": "Live 2D Drafting",
    "Vista 3D Anatomy": "3D Anatomy View",
    "Decomposição & Planos": "Decomposition & Planes",
    "Modelagem 3D + Anti-Clash": "3D Modeling + Anti-Clash",
    "Detalhamento ISO A3 + BOM": "ISO A3 Detailing + BOM",
    "Malha & Render": "Mesh & Render",
    "Corte & Timeline": "Cut & Timeline",
    "Legendas & Transcrição": "Subtitles & Transcription",
    "Áudio & Mixagem": "Audio & Mixing",
    "Cor, Filtros & Render": "Color, Filters & Render",
    "Anotações & Cotas": "Annotations & Dimensions",
    "Modelagem 3D": "3D Modeling",
    "Cenas & Render": "Scenes & Render",
    "Edição & Timeline": "Editing & Timeline",
    "Legendas & Áudio": "Subtitles & Audio",
}


def get_full_catalog(lang: str = "") -> dict[str, Any]:
    is_en = _is_en(lang)
    live = _get_live_statuses()
    active = load_active_context()
    items: list[dict[str, Any]] = []
    for sid, meta in SOFTWARE_CATALOG.items():
        lst = live.get(sid) or {}
        entry = {
            **meta,
            "status": lst,
            "skills_available": _load_skill_titles(meta.get("skill_prefixes") or []),
            "is_active": active.get("software_id") == sid,
        }
        if is_en:
            if sid in _SW_NAME_EN:
                entry["name"] = _SW_NAME_EN[sid]
            if sid in _SW_TAGLINE_EN:
                entry["tagline"] = _SW_TAGLINE_EN[sid]
            entry["workbenches"] = [
                {**wb, "name": _WB_NAME_EN.get(str(wb.get("name") or ""), str(wb.get("name") or ""))}
                for wb in (meta.get("workbenches") or [])
            ]
        items.append(entry)
    projects = []
    for p in sorted(PROJECTS_MEM_DIR.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:15]:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            projects.append({
                "slug": d.get("slug", p.stem),
                "project_name": d.get("project_name", p.stem),
                "software": d.get("software", ""),
                "updated_at": d.get("updated_at", ""),
                "events_count": len(d.get("events") or []),
            })
        except Exception:
            continue
    return {
        "ok": True,
        "softwares": items,
        "active_context": active,
        "recent_projects": projects,
    }


get_software_catalog = get_full_catalog


def activate_software(
    software_id: str,
    project_name: str = "",
    notes: str = "",
    launch: bool = False,
) -> dict[str, Any]:
    sid = (software_id or "solidcraft").strip().lower()
    if sid not in SOFTWARE_CATALOG:
        return {"ok": False, "error": f"Software CAD desconhecido: '{software_id}'."}

    meta = SOFTWARE_CATALOG[sid]
    launch_msg = ""
    if launch:
        try:
            if sid == "solidcraft":
                from jarvis_plugins import _solidcraft_engine as sceng
                launch_msg = sceng.launch_app(7878)
            elif sid == "cadcraft":
                from jarvis_plugins import _cadcraft_engine as cceng
                ok_cc, msg_cc = cceng.ensure_cadcraft_live(7979, wait_seconds=10.0)
                launch_msg = msg_cc if ok_cc else f"CADCraft: {msg_cc}"
            elif sid == "catia":
                from jarvis_plugins import _catia_engine as ceng
                res_c = ceng.launch_or_connect()
                launch_msg = res_c.get("message") or str(res_c)
            elif sid == "blender":
                launch_msg = "Blender selecionado — Antigravity assume scripts bpy."
            elif sid == "video_edit":
                launch_msg = "Modo Edição de Vídeo ativado — Antigravity assume o cérebro (FFmpeg/Python/Timeline)."
            else:
                launch_msg = f"{meta['name']} ativado em modo headless/MCP."
        except Exception as exc:
            launch_msg = f"Aviso ao abrir {meta['name']}: {exc}"

    prev = load_active_context()
    pname = (project_name or "").strip() or (
        prev.get("project_name") if prev.get("software_id") == sid else f"{sid}_projeto_ativo"
    )
    proj_mem = load_project_memory(pname)
    proj_mem["software"] = sid
    if notes.strip():
        record_project_event(sid, pname, "context_note", notes.strip(), rules=[notes.strip()])
        proj_mem = load_project_memory(pname)
    else:
        record_project_event(sid, pname, "activate", f"Software {meta['name']} ativado no JARVIS.")
        proj_mem = load_project_memory(pname)

    # Obsidian recent lessons
    obs_lessons: list[str] = []
    try:
        from jarvis_plugins import obsidian_bridge
        topic = "catia" if sid == "catia" else "solidcraft"
        obs_lessons = obsidian_bridge.obsidian_get_recent_lessons(topic, limit=6)
    except Exception:
        pass

    skills = _load_skill_titles(meta.get("skill_prefixes") or [])
    user_prefs = _load_user_cad_prefs()

    ctx = {
        "software_id": sid,
        "software_name": meta["name"],
        "project_name": pname,
        "project_slug": _slug(pname),
        "notes": notes.strip(),
        "plugin": meta["plugin"],
        "workbenches": [w["name"] for w in meta["workbenches"]],
        "rules": meta["rules"],
        "skills": skills,
        "user_cad_prefs": user_prefs,
        "obsidian_lessons": obs_lessons,
        "activated_at": _now_iso(),
        "launch_message": launch_msg,
    }
    _save_active_context(ctx)

    # Sync with JARVIS long_term.json
    try:
        from jarvis_core import memory_store as memory_manager
        memory_manager.remember("active_cad_software", f"{meta['name']} ({sid})", category="projects")
        memory_manager.remember("active_cad_project", f"{pname} [{sid}]", category="projects")
    except Exception:
        pass

    msg = f"{meta['name']} ativado — projeto '{pname}' com {len(meta['workbenches'])} workbenches, {len(skills)} skills e memória carregada no JARVIS."
    if launch_msg:
        msg = f"{launch_msg} | {msg}"
    return {
        "ok": True,
        "message": msg,
        "active_context": ctx,
        "project_memory": proj_mem,
    }


def build_active_prompt_block(max_chars: int = 2400) -> str:
    ctx = load_active_context()
    if not ctx or not ctx.get("software_id"):
        return ""
    sid = str(ctx["software_id"])
    meta = SOFTWARE_CATALOG.get(sid) or {}
    pname = str(ctx.get("project_name") or "projeto_geral")
    proj_mem = load_project_memory(pname)

    lines = [
        f"[SOFTWARE CAD ATIVO & MEMÓRIA DO PROJETO: {ctx.get('software_name', sid)} | Projeto: {pname}]",
        f"Plugin principal: {ctx.get('plugin', sid)} | Ativado em: {ctx.get('activated_at', '')}",
        "Workbenches disponíveis: " + ", ".join(ctx.get("workbenches") or []),
    ]
    if meta.get("rules"):
        lines.append("Regras obrigatórias de engenharia:")
        for r in meta["rules"][:7]:
            lines.append(f"- {r}")
    if ctx.get("user_cad_prefs"):
        lines.append("Preferências salvas do usuário: " + " | ".join(ctx["user_cad_prefs"][:4]))
    if ctx.get("skills"):
        lines.append("Skills carregadas: " + ", ".join(ctx["skills"][:12]))
    if proj_mem.get("bodies_and_groups"):
        lines.append("Corpos/grupos do projeto: " + ", ".join(proj_mem["bodies_and_groups"][-20:]))
    if proj_mem.get("rules"):
        lines.append("Regras específicas deste projeto:")
        for pr in proj_mem["rules"][-5:]:
            lines.append(f"- {pr}")
    if proj_mem.get("events"):
        lines.append("Últimos eventos do projeto:")
        for ev in proj_mem["events"][-4:]:
            lines.append(f"- [{ev.get('action')}] {ev.get('summary', '')[:120]}")
    if ctx.get("obsidian_lessons"):
        lines.append("Lições recentes do Obsidian:")
        for ls in ctx["obsidian_lessons"][:4]:
            lines.append(f"- {ls[:140]}")

    block = "\n".join(lines)
    if len(block) > max_chars:
        block = block[: max_chars - 3] + "..."
    return block
