r"""
Senior CAD/CAM Voice Orchestrator Plugin for JARVIS Local (#55)
(.\plugins\cad_senior_orchestrator.py)
- Orquestra SolidCraft 0.68.0 MCP + AutoCAD MCP Pro v1.8.1 (258 tools) + CADCraft (22 presets) + Office BOM
- Executa pipeline obrigatório: Decomposição -> Validação de folgas -> B-Rep 3D + Anti-Clash (Interference Detection) -> Detalhamento ISO A3 + Corte A-A + Cotas + BOM
"""
from __future__ import annotations

import json
from jarvis_plugins import _cad_senior_engine as eng

PLUGIN = {
    "name": "cad_senior_orchestrator",
    "brief": (
        "Orquestrador CAD/CAM Sênior por voz: decompõe conjuntos mecânicos em peças/planos/mates, "
        "modela em 3D B-Rep no SolidCraft com verificação anti-clash (0 interferências) e gera prancha técnica ISO A3 + BOM no AutoCAD MCP."
    ),
    "tier": "core",
    "description": (
        "Pipeline completo de engenharia CAD/CAM nível sênior por comando de voz. Antes de gerar geometria, "
        "decompõe o pedido em subconjuntos, peças, planos, eixos, folgas e parâmetros nomeados; constrói "
        "montagem paramétrica 3D no SolidCraft 0.68.0 rodando Interference Detection obrigatório (anti-clash) "
        "e exporta STEP/STL + prancha técnica ISO A3 (vistas ortográficas, Corte A-A, cotas ISO 129/286, "
        "bloco de título ISO 7200 e lista BOM em DXF e XLSX). Suporta LOD: draft, mechanical e production."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["plan", "build_3d", "detail_2d", "build_full"],
                "description": (
                    "Ação: plan (decompõe conjunto, planos, mates e seleção MCP sem gerar arquivos), "
                    "build_3d (gera montagem 3D B-Rep no SolidCraft + Interference Detection + STEP/STL), "
                    "detail_2d (gera prancha técnica ISO A3 + Corte A-A + BOM no AutoCAD MCP Pro), "
                    "build_full (executa o pipeline completo: Plano -> 3D Anti-Clash -> Prancha ISO A3 + BOM XLSX)."
                ),
            },
            "prompt": {
                "type": "STRING",
                "description": "Descrição por voz do conjunto mecânico (ex: 'conjunto quadro, tubo de direção, mesa, guidão e eixo de bicicleta').",
            },
            "lod": {
                "type": "STRING",
                "enum": ["draft", "mechanical", "production"],
                "description": "Nível de detalhe (LOD): draft (rascunho), mechanical (mecânico) ou production (produção com ISO A3 + BOM).",
            },
            "output_mode": {
                "type": "STRING",
                "enum": ["both", "3d", "2d"],
                "description": "Escopo de saída: both (2D + 3D completo), 3d (somente sólidos 3D B-Rep SolidCraft + Anti-Clash) ou 2d (somente prancha técnica 2D ISO A3 DXF + BOM).",
            },
            "target_software": {
                "type": "STRING",
                "enum": ["solidcraft", "catia", "both"],
                "description": "Software 3D alvo: solidcraft (padrão), catia (gera/executa CATScript/VBA V5), ou both (replica nos dois!).",
            },
            "params_json": {
                "type": "STRING",
                "description": "Sobrescritas opcionais de parâmetros em JSON (ex: '{\"stem_length_mm\":90,\"handlebar_len_mm\":700}').",
            },
        },
        "required": ["action"],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    act = str(p.get("action") or "plan").strip().lower()
    prompt = str(p.get("prompt") or "Conjunto quadro, tubo de direção, mesa, guidão e eixo de bicicleta").strip()
    lod = str(p.get("lod") or "production").strip().lower()
    output_mode = str(p.get("output_mode") or "").strip().lower()
    if output_mode not in ("both", "3d", "2d"):
        output_mode = "3d" if act == "build_3d" else ("2d" if act == "detail_2d" else "both")
    overrides = {}
    if p.get("params_json"):
        try:
            overrides = json.loads(str(p["params_json"])) if isinstance(p["params_json"], str) else dict(p["params_json"])
        except Exception:
            overrides = {}

    target_sw = str(p.get("target_software") or "solidcraft").strip().lower()
    if target_sw not in ("solidcraft", "catia", "both"):
        target_sw = "solidcraft"
    plan = eng.build_engineering_plan(prompt, lod=lod, overrides=overrides, target_software=target_sw)

    sc_res = None
    dxf_res = None
    catia_txt = ""

    do_3d = act in ("build_3d", "build_full") and output_mode in ("both", "3d")
    do_2d = act in ("detail_2d", "build_full") and output_mode in ("both", "2d")
    if do_3d and target_sw in ("solidcraft", "both"):
        sc_res = eng.build_solidcraft_assembly(plan, force_headless=True)
    if do_3d and target_sw in ("catia", "both"):
        try:
            from jarvis_plugins import catia_bridge
            catia_txt = catia_bridge.run({
                "action": "research_and_design",
                "prompt": prompt,
                "project_name": plan["assembly_id"],
                "use_web_reference": True,
            })
        except Exception as exc:
            catia_txt = f"CATIA V5 erro: {exc}"
    if do_2d:
        dxf_res = eng.build_autocad_detail_sheet(plan)

    mode_labels = {
        "both": "2D + 3D COMPLETO (SolidCraft/CATIA + Prancha ISO A3 DXF + BOM)",
        "3d": "SOMENTE 3D B-REP (SolidCraft/CATIA + Anti-Clash)",
        "2d": "SOMENTE 2D TÉCNICO (AutoCAD MCP Prancha ISO A3 .dxf + BOM)",
    }
    report = f"MODO DE SAÍDA: {mode_labels[output_mode]} | SOFTWARE: {target_sw.upper()}\n" + eng.format_senior_report(plan, sc_res=sc_res, dxf_res=dxf_res)
    if catia_txt:
        report += "\n\n6) REPLICAÇÃO CATIA V5 (COM / CATSCRIPT / VBA):\n" + catia_txt
    if player:
        try:
            player.show_content("🏭 CAD/CAM SÊNIOR", report[:3200])
        except Exception:
            pass
    return report
