r"""
CATIA V5 Senior Automation Bridge Plugin for JARVIS Local (#58)
(.\plugins\catia_bridge.py)
- Replicates SolidCraft senior CAD capabilities for CATIA V5 via COM / CATScript / VBA:
  Part Design (solids & multi-axis holes), GSD (surfaces), Generative Sheetmetal,
  Assembly Design, Drafting 2D, surgical edits of selection/parameters/groups,
  web engineering references, and integration with D:\01_Trabalho\CATIA\Macros.
"""
from __future__ import annotations

from typing import Any
from jarvis_plugins import _catia_engine as eng

PLUGIN = {
    "name": "catia_bridge",
    "brief": (
        "CATIA V5 Sênior (COM/CATScript/VBA): Part Design (sólidos e furos multi-eixo), GSD (superfícies), "
        "Generative Sheetmetal, Assembly, Drafting, edição cirúrgica de seleção/parâmetros/grupos e macros "
        "de D:\\01_Trabalho\\CATIA\\Macros (incl. CATIA_Painel_Hub)."
    ),
    "tier": "core",
    "description": (
        "Controla e gera automações sênior para CATIA V5 via COM/CATScript/VBA. "
        "Suporta edição cirúrgica sem recriar o PartBody (edit_selected, edit_group, edit_parameter), "
        "leitura de árvore/seleção ao vivo, modelagem em Part Design, GSD Superfícies, Generative Sheetmetal, "
        "Assembly Design e execução das macros em D:\\01_Trabalho\\CATIA\\Macros. "
        "Se o CATIA não estiver aberto, gera arquivos .CATScript e .bas prontos para execução."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": [
                    "status",
                    "connect",
                    "get_selection",
                    "inspect_tree",
                    "ai_model",
                    "research_and_design",
                    "edit_selected",
                    "edit_group",
                    "edit_parameter",
                    "generate_macro",
                    "list_macros",
                    "run_macro",
                ],
                "description": (
                    "Ação CATIA V5: status, connect, get_selection, inspect_tree, ai_model, research_and_design, "
                    "edit_selected (edita SOMENTE seleção/itens sem recriar o modelo), edit_group (edita grupo/Body/Geometrical Set), "
                    "edit_parameter (altera parâmetro existente + Update), generate_macro, list_macros, run_macro."
                ),
            },
            "prompt": {
                "type": "STRING",
                "description": "Descrição técnica da peça, superfície, chapa ou edição cirúrgica no CATIA V5.",
            },
            "workbench": {
                "type": "STRING",
                "enum": ["auto", "part_design", "gsd_surface", "sheetmetal", "assembly", "drafting"],
                "description": "Workbench alvo no CATIA V5.",
            },
            "project_name": {
                "type": "STRING",
                "description": "Nome do projeto/macro gerada.",
            },
            "param_name": {
                "type": "STRING",
                "description": "Nome do parâmetro para action='edit_parameter'.",
            },
            "param_value": {
                "type": "STRING",
                "description": "Novo valor (ex: '25mm', '45deg', '12.5') para action='edit_parameter'.",
            },
            "macro_name": {
                "type": "STRING",
                "description": "Nome da macro existente para action='run_macro'.",
            },
            "target_group": {
                "type": "STRING",
                "description": "Nome do Body, Geometrical Set ou grupo alvo para edit_group.",
            },
            "use_web_reference": {
                "type": "BOOLEAN",
                "description": "Se true, busca dimensões/normas reais na web antes de gerar a macro CATIA.",
            },
        },
        "required": ["action"],
    },
}


def _fetch_web_ref(prompt: str) -> str:
    try:
        from jarvis_plugins.deep_research import _ddg_search
        hits = _ddg_search(f"{prompt[:110]} CAD dimensions mm standard", max_results=3) or []
        return "\n".join(f"[{i}] {h.get('title','')}: {str(h.get('body',''))[:240]}" for i, h in enumerate(hits, 1))
    except Exception:
        return ""


def _infer_workbench(prompt: str, requested: str) -> str:
    if requested and requested != "auto":
        return requested
    low = (prompt or "").lower()
    if any(k in low for k in ("superf", "surface", "gsd", "loft", "sweep", "fill", "join", "hybridshape")):
        return "gsd_surface"
    if any(k in low for k in ("chapa", "sheetmetal", "dobra", "bend", "flange", "planific", "unfold")):
        return "sheetmetal"
    if any(k in low for k in ("montag", "assembly", "catproduct", "constraint", "subconjunto")):
        return "assembly"
    if any(k in low for k in ("2d", "drawing", "catdrawing", "prancha", "partlist", "cota")):
        return "drafting"
    return "part_design"


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    act = str(p.get("action") or "status").strip().lower()
    prompt = str(p.get("prompt") or "").strip()
    wb = _infer_workbench(prompt, str(p.get("workbench") or "auto").strip().lower())
    proj_name = str(p.get("project_name") or "").strip() or eng.safe_slug(prompt[:32] or "catia_macro")
    use_web = bool(p.get("use_web_reference", False)) or act == "research_and_design"

    if act == "status":
        st = eng.get_status()
        conn_txt = "CONECTADO AO VIVO (COM)" if st["connected"] else "STANDBY OFFLINE (geração .CATScript/.bas pronta)"
        out = (
            f"CATIA V5 Bridge — {conn_txt}\n"
            f"Documento ativo: {st['active_doc_name'] or 'nenhum'} ({st['active_doc_type'] or '—'}) | Workbench: {st['active_workbench'] or '—'}\n"
            f"CATIA_Painel_Hub: {'OK' if st['has_painel_hub'] else 'não encontrado'} | Macros encontradas: {st['macros_count']} em {st['macros_root']}\n"
            f"Saída de macros JARVIS: {st['output_dir']}\n"
            f"Gerados recentes: {', '.join(st['recent_generated'][:6]) or 'nenhum ainda'}"
        )
        if st.get("com_note") and not st["connected"]:
            out += f"\nNota COM: {st['com_note'][:220]}"
        if player:
            try:
                player.show_content("✈️ CATIA V5 BRIDGE", out)
            except Exception:
                pass
        return out

    if act == "connect":
        res = eng.launch_or_connect()
        try:
            from jarvis_core import cad_context
            cad_context.activate_software("catia", project_name=proj_name, launch=False)
        except Exception:
            pass
        return res.get("message") or str(res)

    if act == "list_macros":
        macros = eng.scan_user_macros(limit=50)
        if not macros:
            return f"Nenhuma macro encontrada em {eng.CATIA_MACROS_ROOT}."
        lines = [f"- {m['name']} ({m['folder']})" for m in macros[:35]]
        extra = f"\n... (+{len(macros) - 35} macros)" if len(macros) > 35 else ""
        return f"Macros CATIA V5 encontradas ({len(macros)}):\n" + "\n".join(lines) + extra

    if act == "run_macro":
        res = eng.run_existing_macro(str(p.get("macro_name") or prompt))
        return res.get("message") or res.get("error") or str(res)

    if act == "get_selection":
        sel = eng.get_live_selection()
        if not sel.get("live"):
            return sel.get("message") or "CATIA V5 não conectado."
        if not sel.get("items"):
            return f"Seleção no CATIA V5 ({sel.get('doc_name')}): 0 itens selecionados."
        lines = [f"- [{it['index']}] {it['name']} ({it['type']})" for it in sel["items"]]
        return f"Seleção ao vivo no CATIA V5 ({sel.get('count')} item(ns)):\n" + "\n".join(lines)

    if act == "inspect_tree":
        tr = eng.inspect_tree()
        if not tr.get("ok"):
            return f"CATIA V5 Árvore indisponível: {tr.get('error')}"
        lines = [f"Documento: {tr.get('doc_name')} ({tr.get('doc_type')}) | WB: {tr.get('workbench')}"]
        if tr.get("bodies"):
            lines.append("Bodies: " + ", ".join(b["name"] for b in tr["bodies"][:20]))
        if tr.get("hybrid_bodies"):
            lines.append("Geometrical Sets: " + ", ".join(h["name"] for h in tr["hybrid_bodies"][:20]))
        if tr.get("products"):
            lines.append("Products: " + ", ".join(pr["name"] for pr in tr["products"][:20]))
        if tr.get("parameters"):
            lines.append(f"Parâmetros ({len(tr['parameters'])}): " + ", ".join(f"{x['name']}={x['value']}" for x in tr["parameters"][:15]))
        return "\n".join(lines)

    if act == "edit_parameter":
        pn = str(p.get("param_name") or "").strip()
        pv = str(p.get("param_value") or "").strip()
        if not pn or not pv:
            return "Informe 'param_name' e 'param_value' para editar um parâmetro cirurgicamente no CATIA V5."
        res = eng.edit_parameter_live(pn, pv)
        return res.get("message") or res.get("error") or str(res)

    if act in ("ai_model", "research_and_design", "edit_selected", "edit_group", "generate_macro"):
        if not prompt:
            return "Descreva a peça, superfície, chapa dobrada ou edição cirúrgica desejada no CATIA V5."
        surgical = act in ("edit_selected", "edit_group")
        sel_ctx = eng.get_live_selection()
        tree_ctx = eng.inspect_tree() if sel_ctx.get("live") else {}
        web_ref = _fetch_web_ref(prompt) if use_web else ""
        code, engine_used = eng.synthesize_catia_macro(
            prompt=prompt,
            workbench=wb,
            selection_ctx=sel_ctx,
            tree_ctx=tree_ctx,
            web_ref=web_ref,
            surgical=surgical,
            target_group=str(p.get("target_group") or ""),
        )
        if not code:
            # Offline deterministic fallback template so user always gets a valid ready-to-edit script!
            code = (
                f"' Macro gerada offline (sem LLM ativo: {engine_used})\n"
                f"' Objetivo ({wb}): {prompt}\n"
                "Sub CATMain()\n"
                "    Dim oDoc As Document\n"
                "    If CATIA.Documents.Count > 0 Then\n"
                "        Set oDoc = CATIA.ActiveDocument\n"
                "    Else\n"
                "        Set oDoc = CATIA.Documents.Add(\"Part\")\n"
                "    End If\n"
                "    Dim oSel As Selection\n"
                "    Set oSel = oDoc.Selection\n"
                "    MsgBox \"Macro base pronta para edição: \" & oDoc.Name & \" (itens selecionados: \" & oSel.Count & \")\"\n"
                "End Sub\n"
            )
            engine_used = "template_offline"

        exec_res = eng.execute_or_generate_catscript(code, project_name=proj_name, run_live=True)
        try:
            from jarvis_core import cad_context
            cad_context.record_project_event(
                "catia",
                proj_name,
                act,
                f"[{wb}] {prompt[:180]} | engine={engine_used} | live={exec_res.get('executed_live')}",
            )
        except Exception:
            pass
        out = (
            f"CATIA V5 [{wb.upper()} · {engine_used}] — {exec_res['message']}\n"
            f"CATScript: {exec_res['files']['catscript']}\n"
            f"VBA (.bas): {exec_res['files']['bas']}"
        )
        if player:
            try:
                player.show_content("✈️ CATIA V5 — MACRO PRONTA", out)
            except Exception:
                pass
        return out

    return f"Ação CATIA V5 desconhecida: {act}"
