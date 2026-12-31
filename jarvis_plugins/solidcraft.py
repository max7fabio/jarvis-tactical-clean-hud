r"""
SolidCraft 3D Parametric CAD Plugin for JARVIS Local (.\plugins\solidcraft.py)
- Automação TOTAL por voz/texto com SolidCraft 0.68.0 (MCP nativo ao vivo na porta 7878 ou headless instantâneo)
- Cria peças mecânicas paramétricas com medidas exatas (eixo escalonado com rosca 3D ISO real, engrenagem 3D,
  parafuso, flange, chapa furada, caixa, bucha/cilindro, suporte em L) E montagens 3D complexas (bicicleta completa,
  roda raiada com eixo, drone quadricóptero)
- Para QUALQUER outro objeto 3D complexo/livre (carro, foguete, robô, avião, motor, cadeira, etc.), sintetiza
  código TypeScript usando o SolidCraft 3D Geometry Toolkit com loop de auto-correção de até 3 tentativas
  (ZERO fallback falso para chapa/bucha!)
"""
from __future__ import annotations

import json
import re
import time
import urllib.request
from pathlib import Path
from typing import Any

from jarvis_core import cad_telemetry
from jarvis_plugins import _solidcraft_engine as eng

OLLAMA_BASE = "http://127.0.0.1:11434"
_API_KEYS_PATH = Path(__file__).resolve().parent.parent / "config" / "api_keys.json"

PLUGIN = {
    "name": "solidcraft",
    "brief": (
        "CAD 3D paramétrico SolidCraft 0.73.0 via MCP (porta 7878 ou headless): 15 plugins WASM nativos, "
        "modelagem IA TypeScript, edição cirúrgica, telemetria e comandos diretos. NUNCA chame para abrir navegador/GitHub/YouTube."
    ),
    "tier": "core",
    "description": (
        "Controla o SolidCraft 0.73.0 (CAD 3D paramétrico B-Rep) via MCP — ao vivo (porta 7878) ou headless. "
        "Use action='ai_model' para criar qualquer modelo 3D novo (NUNCA build_part plate_holes para mesas/treliças e NUNCA batch com strings CLI!). "
        "Use action='edit_selected'/'edit_group' para editar peças existentes sem apagar a cena. "
        "Em run_plugin passe apenas o entry simples (ex: 'frame-rect', NUNCA 'metalcraft:frame-rect'). "
        "Para enquadrar/Fit All use command(command_id='view.home'). Para fechar use action='close' (NUNCA computer_control). "
        "Para diagnosticar falhas use action='telemetry'. NUNCA use para abrir sites ou pesquisas web."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": [
                    "status",
                    "launch",
                    "close",
                    "clear",
                    "build_part",
                    "ai_model",
                    "research_and_design",
                    "modify",
                    "get_selection",
                    "edit_selected",
                    "edit_group",
                    "list_plugins",
                    "run_plugin",
                    "search_catalog",
                    "open_showcase",
                    "benchmark",
                    "command",
                    "batch",
                    "run_script",
                    "array",
                    "export",
                    "inspect",
                    "find_commands",
                    "ui_fallback",
                    "telemetry",
                ],
                "description": (
                    "Ação: status, launch, close, clear, build_part, ai_model, research_and_design (busca normas/medidas na web antes de modelar), "
                    "modify, get_selection (lê itens selecionados na cena viva), edit_selected (edita SOMENTE os itens selecionados sem apagar o modelo!), "
                    "edit_group (edita um grupo/prefixo de corpos sem apagar o modelo!), list_plugins (15 WASM), "
                    "run_plugin (entry simples sem prefixo do plugin), search_catalog (Modeling-Agent + Blum/Häfele/ABI), "
                    "open_showcase, benchmark, command (use view.home p/ Fit All), batch (objetos {id, params}), run_script, array, export, inspect, find_commands, ui_fallback, telemetry (diagnóstico das últimas tentativas CAD)."
                ),
            },
            "plugin_id": {
                "type": "STRING",
                "description": (
                    "ID do plugin WASM para run_plugin: 'metalcraft', 'gridfinity', 'gridfinity-generator', 'solidcraft-gears', 'woodwork', "
                    "'lattice', 'solidcraft-honeycomb', 'mould-maker', 'solidcraft-mold', 'techsquid-bearings', "
                    "'techsquid-extrusions', 'techsquid-inserts', 'techsquid-nuts', 'techsquid-screws', 'techsquid-v-wheels'."
                ),
            },
            "entry": {
                "type": "STRING",
                "description": (
                    "Entry do plugin WASM (ex: metalcraft: 'frame-rect'/'angled-brace'/'cut-member'/'sheet-bend'/'sheet-profile'/"
                    "'baseplate-gussets'/'weld-seam'; 'bin'/'baseplate'/'drawer', 'make-gear', 'cabinet'/'drawers'/'worktop'/'cutlist', "
                    "'gyroid'/'struts'/'honeycomb', 'generate'/'perforate-plate', 'round-mould'/'box-mould'/'silicone-mould', "
                    "'casting-mold'/'injection-mold'/'silicone-box', 'make-bearing', 'make-extrusion'/'make-t-nut', "
                    "'make-insert', 'make-nut', 'make-screw', 'make-v-wheel')."
                ),
            },
            "template": {
                "type": "STRING",
                "description": (
                    "Template para build_part: bicycle (bicicleta 3D completa), wheel (roda raiada com eixo), "
                    "drone (quadricóptero 3D), shaft (eixo escalonado com rosca 3D), gear (engrenagem 3D), "
                    "bolt (parafuso com rosca 3D), flange, plate_holes (chapa furada), enclosure (caixa), "
                    "cylinder_bore (bucha/cilindro), bracket (suporte L)."
                ),
            },
            "project_name": {
                "type": "STRING",
                "description": "Nome do projeto/arquivo (salvo em G:\\Ollama Local\\SolidCraft_Projects).",
            },
            "prompt": {
                "type": "STRING",
                "description": "Descrição natural completa do objeto ou peça 3D (ai_model / modify) ou busca (find_commands).",
            },
            "command_id": {
                "type": "STRING",
                "description": "ID do comando SolidCraft para action='command' (ex: 'solid.box', 'solid.cylinder', 'solid.thread', 'gear.insert').",
            },
            "params_json": {
                "type": "STRING",
                "description": "Parâmetros em JSON (ex: '{\"diameter\":30,\"length\":300,\"thread\":true,\"details\":true}').",
            },
            "arguments_json": {
                "type": "STRING",
                "description": "Alias de params_json aceito por compatibilidade.",
            },
            "script_code": {
                "type": "STRING",
                "description": "Código TypeScript para action='run_script'.",
            },
            "export_formats": {
                "type": "STRING",
                "description": "Formatos separados por vírgula (padrão: 'step,stl'; opções: step, stl, 3mf, dxf, obj, gltf, svg, png, pdf).",
            },
            "file_path": {
                "type": "STRING",
                "description": "Caminho do arquivo .sc de entrada para action='export' ou 'inspect'.",
            },
            "headless": {
                "type": "BOOLEAN",
                "description": "Se true, força modo headless sem janela mesmo com o SolidCraft aberto.",
            },
            "keep_existing": {
                "type": "BOOLEAN",
                "description": "Se true, mantém os sólidos existentes na cena ao vivo (para adicionar novas peças ao conjunto).",
            },
            "ui_target": {
                "type": "STRING",
                "description": "Nome do botão/menu para action='ui_fallback' (ULTRON UI Automation).",
            },
            "target_bodies": {
                "type": "STRING",
                "description": "Nomes de corpos/prefixos separados por vírgula para edit_selected / edit_group (ex: 'Mesa_Pe_TE,Mesa_Pe_TD').",
            },
            "group_name": {
                "type": "STRING",
                "description": "Nome do grupo de corpos para action='edit_group' (ex: 'Cadeira_1', 'Mesa_Quadro').",
            },
            "use_web_reference": {
                "type": "BOOLEAN",
                "description": "Se true, pesquisa normas/dimensões reais na internet antes de modelar.",
            },
        },
        "required": ["action"],
    },
}


def _parse_json(raw: Any, fallback: Any) -> Any:
    if raw is None or raw == "":
        return fallback
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(str(raw))
    except Exception:
        return fallback


def _to_mm(val_str: str, unit: str | None) -> float:
    val = float(val_str.replace(",", "."))
    u = (unit or "mm").strip().lower()
    if u in ("cm", "centimetro", "centimetros", "centímetro", "centímetros"):
        return round(val * 10.0, 3)
    if u in ("m", "metro", "metros", "meter", "meters"):
        return round(val * 1000.0, 3)
    return round(val, 3)


def _extract_color_hex(low: str) -> str | None:
    cmap = {
        "vermelh": "#D62828",
        "azul": "#1D6FD8",
        "verde": "#1EA85B",
        "amarel": "#EAB308",
        "laranj": "#F97316",
        "pret": "#1F242D",
        "branc": "#E5E7EB",
        "cinz": "#64748B",
        "prata": "#C8D1DC",
        "dourad": "#D4A017",
        "rox": "#7C3AED",
        "ciano": "#06B6D4",
    }
    for k, hx in cmap.items():
        if re.search(rf"\b{k}\w*\b", low):
            return hx
    return None


def _extract_named_dims(prompt: str) -> dict[str, Any]:
    """Extrai dimensões nomeadas com suporte completo a unidades coladas (30mm, 300mm, 30 cm, Ø30, M20, aro 29)."""
    low = (prompt or "").lower()
    dims: dict[str, Any] = {}

    col = _extract_color_hex(low)
    if col:
        dims["color"] = col

    # Aro de bicicleta em polegadas (ex: aro 29 -> 736mm, aro 26 -> 660mm, aro 20 -> 508mm)
    m_aro = re.search(r"\baro\s*(\d{2})\b", low)
    if m_aro:
        dims["wheel_diameter"] = round(int(m_aro.group(1)) * 25.4, 1)

    m_raios = re.search(r"(\d+)\s*raios?", low)
    if m_raios:
        dims["spokes"] = int(m_raios.group(1))

    # 1) Diâmetro externo / nominal
    m_od = re.search(
        r"(?:di[aâ]metro\s*(?:externo|nominal|total)?(?:\s+de)?|(?<![a-z])[ø∅])\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*(mm|cm|m(?:etros?|eters?)?\b)?",
        low,
    )
    if m_od:
        dims["outer_diameter"] = _to_mm(m_od.group(1), m_od.group(2))
    else:
        m_r = re.search(r"\braio\s*(?:de)?\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*(mm|cm|m(?:etros?|eters?)?\b)?", low)
        if m_r:
            dims["outer_diameter"] = round(_to_mm(m_r.group(1), m_r.group(2)) * 2.0, 3)

    # 2) Diâmetro interno / furo central
    m_id = re.search(
        r"(?:di[aâ]metro\s+interno|furo\s*(?:central|interno|passante)?(?:\s+de)?|bore)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*(mm|cm|m(?:etros?|eters?)?\b)?",
        low,
    )
    if m_id:
        dims["bore_diameter"] = _to_mm(m_id.group(1), m_id.group(2))

    # 3) Comprimento
    m_len = re.search(
        r"(?:comprimento|length|extens[aã]o)\s*(?:total|de)?\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*(mm|cm|m(?:etros?|eters?)?\b)?",
        low,
    )
    if m_len:
        dims["length"] = _to_mm(m_len.group(1), m_len.group(2))

    # 4) Largura
    m_w = re.search(
        r"(?:largura|width)\s*(?:de)?\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*(mm|cm|m(?:etros?|eters?)?\b)?",
        low,
    )
    if m_w:
        dims["width"] = _to_mm(m_w.group(1), m_w.group(2))

    # 5) Profundidade
    m_d = re.search(
        r"(?:profundidade|depth)\s*(?:de)?\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*(mm|cm|m(?:etros?|eters?)?\b)?",
        low,
    )
    if m_d:
        dims["depth"] = _to_mm(m_d.group(1), m_d.group(2))

    # 6) Altura / Espessura
    m_h = re.search(
        r"(?:altura|height)\s*(?:de)?\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*(mm|cm|m(?:etros?|eters?)?\b)?",
        low,
    )
    if m_h:
        dims["height"] = _to_mm(m_h.group(1), m_h.group(2))

    m_th = re.search(
        r"(?:espessura|thickness|parede|wall)\s*(?:de)?\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*(mm|cm|m(?:etros?|eters?)?\b)?",
        low,
    )
    if m_th:
        th_val = _to_mm(m_th.group(1), m_th.group(2))
        dims["thickness"] = th_val
        dims.setdefault("height", th_val)

    # 7) Engrenagem: módulo e dentes
    m_mod = re.search(r"m[oó]dulo\s*(?:de)?\s*[:=]?\s*(\d+(?:[.,]\d+)?)", low)
    if m_mod:
        dims["module"] = float(m_mod.group(1).replace(",", "."))
    m_z = re.search(r"(\d+)\s*dentes?", low)
    if m_z:
        dims["teeth"] = int(m_z.group(1))
    m_hel = re.search(r"h[eé]lice\s*(?:de)?\s*[:=]?\s*(-?\d+(?:[.,]\d+)?)", low)
    if m_hel:
        dims["helix_angle"] = float(m_hel.group(1).replace(",", "."))

    # 8) Quantidade de furos / parafusos
    m_bolts = re.search(r"(\d+)\s*(?:furos?|parafusos?|bolts?)", low)
    if m_bolts:
        dims["bolts"] = int(m_bolts.group(1))

    # 9) Rosca explícita
    if re.search(r"\bsem\s+rosca\b", low):
        dims["thread"] = False
    elif re.search(r"\b(rosca|roscad\w*|thread\w*)\b", low):
        dims["thread"] = True
    m_iso = re.search(r"(?:rosca\s*)?\bm(\d{1,2})\b", low)
    if m_iso:
        dims["thread"] = True
        dims["thread_diameter"] = float(m_iso.group(1))

    # 10) Detalhes
    if re.search(r"\b(sem\s+detalhes|simples|liso)\b", low):
        dims["details"] = False
    elif re.search(r"\b(detalhes?|escalonad\w*|mancal|ressalto|chanfro)\b", low):
        dims["details"] = True

    # 11) Padrão "AxBxC", "30x300" ou "2 metros por 1 metro" / "2 by 1 meters"
    m_triple = re.search(r"(\d+(?:[.,]\d+)?)\s*[x×]\s*(\d+(?:[.,]\d+)?)\s*[x×]\s*(\d+(?:[.,]\d+)?)\s*(mm|cm|m(?:etros?|eters?)?\b)?", low)
    if m_triple:
        u = m_triple.group(4)
        dims.setdefault("length", _to_mm(m_triple.group(1), u))
        dims.setdefault("width", _to_mm(m_triple.group(2), u))
        dims.setdefault("depth", _to_mm(m_triple.group(2), u))
        dims.setdefault("height", _to_mm(m_triple.group(3), u))
    else:
        m_pair = re.search(r"(\d+(?:[.,]\d+)?)\s*(mm|cm|m(?:etros?|eters?)?\b)?\s*[x×]\s*(\d+(?:[.,]\d+)?)\s*(mm|cm|m(?:etros?|eters?)?\b)?", low)
        if m_pair:
            u2 = m_pair.group(4)
            u1 = m_pair.group(2) or u2
            dims.setdefault("_pair_a", _to_mm(m_pair.group(1), u1))
            dims.setdefault("_pair_b", _to_mm(m_pair.group(3), u2))
        else:
            m_por = re.search(
                r"(\d+(?:[.,]\d+)?)\s*(mm|cm|m(?:etros?|eters?)?\b)?\s+(?:por|by)\s+(\d+(?:[.,]\d+)?)\s*(mm|cm|m(?:etros?|eters?)?\b)?",
                low,
            )
            if m_por and (m_por.group(2) or m_por.group(4)):
                u2 = m_por.group(4) or m_por.group(2)
                u1 = m_por.group(2) or u2
                dims.setdefault("_pair_a", _to_mm(m_por.group(1), u1))
                dims.setdefault("_pair_b", _to_mm(m_por.group(3), u2))

    return dims


def _extract_positional_nums(prompt: str) -> list[float]:
    low = (prompt or "").lower()
    out: list[float] = []
    for m in re.finditer(r"(?<![a-zA-Z0-9_])(\d+(?:[.,]\d+)?)\s*(mm|cm|m(?:etros?|eters?)?\b)?", low):
        end_pos = m.end()
        if end_pos < len(low) and low[end_pos:end_pos + 1] == "d" and not m.group(2):
            continue
        out.append(_to_mm(m.group(1), m.group(2)))
    return out


def _infer_part_from_prompt(prompt: str, keep_existing: bool = False) -> tuple[str | None, dict[str, Any]]:
    """
    Classifica o pedido em português/inglês para:
    - Montagens 3D complexas prontas ('bicycle', 'wheel', 'drone')
    - Peças mecânicas paramétricas exatas ('shaft', 'gear', 'bolt', 'flange', 'plate_holes', 'enclosure', 'cylinder_bore', 'bracket')
    - None -> Motor TypeScript IA auto-corretivo (para QUALQUER desenho complexo/livre ou adição incremental!)
    """
    low = (prompt or "").lower()
    dims = _extract_named_dims(prompt)
    nums = _extract_positional_nums(prompt)
    pa = dims.pop("_pair_a", None)
    pb = dims.pop("_pair_b", None)

    # A0b/A0c/A0d) Galpão Metálico / Tesoura & Treliça (9 topologias) / Pilar Treliçado
    if not keep_existing:
        def _parse_truss_style(text_low: str) -> str:
            if re.search(r"\buma\s+[aá]gua\b|\b1\s+[aá]gua\b|\bmono[\s-]*pitch\b", text_low):
                return "uma_agua_howe" if "howe" in text_low else "uma_agua_pratt"
            if re.search(r"\bplan[ao]\b|\bparalel[ao]\b|\bret[ao]\b", text_low):
                return "plana_warren" if "warren" in text_low else "plana_pratt"
            if re.search(r"\btriangular\b", text_low):
                return "duas_aguas_triangular_howe" if "howe" in text_low else "duas_aguas_triangular_pratt"
            if re.search(r"\bduas\s+[aá]guas\b|\b2\s+[aá]guas\b|\bpratt\b|\bhowe\b", text_low) and "quebrad" not in text_low:
                return "duas_aguas_howe_beiral" if "howe" in text_low else "duas_aguas_pratt_beiral"
            return "tesoura_quebrada"

        def _parse_steel_color(text_low: str) -> str:
            if re.search(r"\b(galvanizad\w*|cinza)\b", text_low):
                return "galvanizado"
            if re.search(r"\b(azul|pintad\w*)\b", text_low):
                return "pintado"
            return "engenharia"

        def _auto_mm(v: float, max_m: float = 120.0) -> float:
            return v * 1000.0 if 0 < v <= max_m else v

        if re.search(r"\b(galp[aã]o|barrac[aã]o|hangar|warehouse|steel\s+shed|cobertura\s+met[aá]lic\w*)\b", low):
            naves = 1
            if re.search(r"\b(2\s*naves|duas\s+naves|geminad\w*|2\s*x\s*\()", low):
                naves = 2
            elif re.search(r"\b(3\s*naves|tr[eê]s\s+naves)\b", low):
                naves = 3
            dims["naves"] = naves
            m_pair = re.search(r"(\d+(?:[.,]\d+)?)\s*[x×]\s*(\d+(?:[.,]\d+)?)\s*(?:m|metros|mm)?", low)
            if m_pair:
                a_v = float(m_pair.group(1).replace(",", "."))
                b_v = float(m_pair.group(2).replace(",", "."))
                raw_span = _auto_mm(min(a_v, b_v), 120.0)
                raw_len = _auto_mm(max(a_v, b_v), 200.0)
                if naves > 1 and not re.search(r"\d\s*x\s*\(", low) and raw_span >= 18000.0:
                    dims["span"] = round(raw_span / naves, 1)
                else:
                    dims["span"] = round(raw_span, 1)
                dims["length"] = round(raw_len, 1)
            m_pd = re.search(r"(?:p[eé][\s-]*direito|altura\s+(?:de\s+)?(?:pilar|beiral))\s*(?:de\s*)?(\d+(?:[.,]\d+)?)", low)
            if m_pd:
                dims["eave_height"] = round(_auto_mm(float(m_pd.group(1).replace(",", ".")), 30.0), 1)
            m_vao = re.search(r"\b(\d+)\s*(?:v[aã]os?|m[oó]dulos?)\b", low)
            m_por = re.search(r"\b(\d+)\s*p[oó]rticos?\b", low)
            if m_vao:
                dims["bay_count"] = max(1, int(m_vao.group(1)))
            elif m_por:
                dims["bay_count"] = max(1, int(m_por.group(1)) - 1)
            dims["truss_style"] = _parse_truss_style(low)
            dims["gable_flat_truss"] = bool("oit" in low or naves >= 2)
            dims["color_mode"] = _parse_steel_color(low)
            dims["include_foundations"] = not bool(re.search(r"\bsem\s+(?:funda[çc][aã]o|baldrame|concreto|bloco)", low))
            dims["include_gutters"] = not bool(re.search(r"\bsem\s+calha", low))
            return "warehouse", dims

        if not re.search(r"\b(galp[aã]o|mesa|cadeira|suporte|m[aã]o[\s-]*francesa)\b", low) and re.search(
            r"\b(tesoura\s+met[aá]lic\w*|meia\s+tesoura|1/2\s*tesoura|oit[aã]o|"
            r"treli[çc]a\s+(?:pratt|howe|warren|plana|triangular|uma\s+[aá]gua|duas\s+[aá]guas|met[aá]lic\w*)|"
            r"steel\s+truss)\b",
            low,
        ):
            # Custom profiles (I-beam, square tubes) are NOT supported by steelTruss template -> AI TS engine!
            if re.search(r"\b(i[\s-]*beams?|viga\s*i|perfil\s*[iw]\b|tubos?\s+quadrados?)\b", low):
                return None, dims
            m_sp = re.search(r"\b(?:de|v[aã]o|comprimento|span)?\s*(\d+(?:[.,]\d+)?)\s*(?:m(?:etros?|eters?)?|mm)\b", low)
            if m_sp:
                raw_val = m_sp.group(1)
                raw_unit = "mm" if m_sp.group(0).strip().lower().endswith("mm") else "m"
                dims["span"] = round(_to_mm(raw_val, raw_unit), 1)
            elif nums:
                dims["span"] = round(_auto_mm(max(nums), 80.0), 1)
            m_hi = re.search(r"(?:altura\s+inicial|initial\s+height)\s*(?:of|de)?\s*(\d+(?:[.,]\d+)?)\s*(mm|cm|m(?:etros?|eters?)?\b)?", low)
            m_hf = re.search(r"(?:altura\s+final|final\s+height)\s*(?:of|de)?\s*(\d+(?:[.,]\d+)?)\s*(mm|cm|m(?:etros?|eters?)?\b)?", low)
            if m_hi and m_hf:
                h1 = _to_mm(m_hi.group(1), m_hi.group(2) or "m")
                h2 = _to_mm(m_hf.group(1), m_hf.group(2) or "m")
                dims["h_eave"] = round(min(h1, h2), 1)
                if abs(h2 - h1) > 10.0:
                    dims["rise_h"] = round(abs(h2 - h1), 1)
                    dims["truss_style"] = "uma_agua_pratt"
                else:
                    dims["truss_style"] = _parse_truss_style(low)
            else:
                dims["truss_style"] = _parse_truss_style(low)
            dims["color_mode"] = _parse_steel_color(low)
            return "truss", dims

        if not re.search(r"\b(galp[aã]o|mesa|cadeira)\b", low) and re.search(
            r"\b(pilar\s+(?:met[aá]lico\s+)?treli[çc]ad\w*|coluna\s+treli[çc]ad\w*|lattice\s+column)\b",
            low,
        ):
            m_h = re.search(r"\b(?:de|altura)?\s*(\d+(?:[.,]\d+)?)\s*(?:m|metros|mm)\b", low)
            if m_h:
                dims["height"] = round(_auto_mm(float(m_h.group(1).replace(",", ".")), 30.0), 1)
            elif nums:
                dims["height"] = round(_auto_mm(max(nums), 30.0), 1)
            dims["color_mode"] = _parse_steel_color(low)
            return "lattice_column", dims

        # A0e) 4x4 Clássico / Scout 800A / Jipe (Superfície Classe-A + Chapa + Frame + Sólidos)
        is_single_car_part = bool(re.search(
            r"\b(apenas|somente|s[oó])\s+(?:um|uma|o|a)?\s*(cap[oô]|roda|parachoque|farol|grade|banco|volante|pneu)\b|"
            r"\b(cap[oô]|roda|parachoque|farol|grade|banco|volante|pneu)\s+(?:de|do|para)\s+(?:um\s+)?(?:carro|jipe|jeep|scout|4x4)\b",
            low,
        ))
        if not is_single_car_part and re.search(
            r"\b(scout|jipe|jeep|off[\s-]*road\s*4x4|carro\s+off[\s-]*road|suv\s+cl[aá]ssic\w*|"
            r"4x4\s+(?:cl[aá]ssic\w*|aberto|moab|turquesa|convers[ií]vel))\b",
            low,
        ):
            if re.search(r"\b(capota|fechad\w*|teto\s+r[ií]gid\w*|hardtop|traveltop)\b", low):
                dims["roof_style"] = "capota_rigida"
            elif re.search(r"\b(santo[\s-]*ant[oô]nio|roll[\s-]*bar|gaiola)\b", low):
                dims["roof_style"] = "santo_antonio"
            else:
                dims["roof_style"] = "aberto"
            m_lift = re.search(r"\blift\s*(?:de\s*)?(\d+(?:[.,]\d+)?)", low)
            if m_lift:
                dims["lift_mm"] = float(m_lift.group(1).replace(",", "."))
            m_pneu = re.search(r"\bpneu\w*\s*(?:de\s*)?(\d+(?:[.,]\d+)?)", low)
            if m_pneu:
                dims["tire_diameter"] = float(m_pneu.group(1).replace(",", "."))
            if re.search(r"\b(turquesa|ciano|aqua)\b", low):
                dims["body_color"] = "#0E95A8"
            elif re.search(r"\bvermelh\w*\b", low):
                dims["body_color"] = "#B91C1C"
            elif re.search(r"\bverde\b", low):
                dims["body_color"] = "#2D5A3D"
            elif re.search(r"\b(areia|bege)\b", low):
                dims["body_color"] = "#C8B08A"
            elif re.search(r"\bamarel\w*\b", low):
                dims["body_color"] = "#D99B1E"
            elif re.search(r"\bazul\b", low):
                dims["body_color"] = "#1D4ED8"
            elif re.search(r"\bpret\w*\b", low) and "interior" not in low:
                dims["body_color"] = "#181C22"
            elif re.search(r"\bbranc\w*\b", low):
                dims["body_color"] = "#ECEAE4"
            if re.search(r"\b(interior\s+pret\w*|couro\s+pret\w*|banco\w*\s+pret\w*)\b", low):
                dims["interior_color"] = "#1E2229"
            elif re.search(r"\b(interior\s+bege|couro\s+bege|caramelo\s+claro|tan)\b", low):
                dims["interior_color"] = "#C9B79C"
            elif re.search(r"\b(interior\s+vermelh\w*|couro\s+vermelh\w*)\b", low):
                dims["interior_color"] = "#7F1D1D"
            elif re.search(r"\b(marrom|caramelo)\b", low):
                dims["interior_color"] = "#6B3E26"
            if pa is not None and pb is not None and max(pa, pb) >= 2500:
                dims["length"] = max(pa, pb)
                dims["width"] = min(pa, pb)
            return "offroad_4x4", dims

        # A0f) Gabinete Gamer Aquário / Torre ATX / Mini Cubo (Chapa Metálica real + Vidro transparente + Sweep AIO + Hardware)
        is_wood_cabinet = bool(re.search(r"\b(madeira|mdf|banheiro|cozinha|pia|marcenaria|arm[aá]rio)\b", low))
        is_gaming_case = (not is_wood_cabinet) and bool(
            re.search(
                r"\b(gabinete\s*(?:gamer|pc|aqu[aá]rio|atx|mini[\s-]*cubo|de\s+computador|vidro|chapa|torre|rgb|explodid\w*)|"
                r"pc\s*case|aqu[aá]rio\s+gamer|torre\s+gamer|case\s+gamer|gabinete\s+com\s+vidro)\b",
                low,
            )
            or (
                "gabinete" in low
                and re.search(r"\b(gamer|vidro|aqu[aá]rio|atx|fans?|water\s*cooler|aio|gpu|rtx|rgb|chapa|pc|explodid\w*|cubo)\b", low)
            )
        )
        if is_gaming_case:
            if re.search(r"\b(mini|cubo|micro[\s-]*atx|m[\s-]*atx|compacto)\b", low):
                dims["case_style"] = "mini_cubo"
            elif re.search(r"\b(mesh|grade\s+frontal|torre\s+cl[aá]ssic\w*|torre\s+atx|airflow)\b", low):
                dims["case_style"] = "torre_atx"
            else:
                dims["case_style"] = "aquario"

            if re.search(r"\b(explodid\w*|desmontad\w*)\b", low):
                m_ex = re.search(r"(?:explodid\w*|gap|afastamento)\s*(?:de\s*)?(\d+(?:[.,]\d+)?)\s*mm", low)
                dims["exploded_gap"] = float(m_ex.group(1).replace(",", ".")) if m_ex else 110.0
            else:
                dims["exploded_gap"] = 0.0

            if re.search(r"\b(vazio|sem\s+hardware|sem\s+pe[cç]as|s[oó]\s+(?:o\s+)?(?:chassi|gabinete|chapa)|somente\s+(?:o\s+)?(?:chassi|chapa))\b", low):
                dims["include_hardware"] = False
            else:
                dims["include_hardware"] = True

            if re.search(r"\bsem\s+(?:water|aio|radiador)\b", low):
                dims["radiator_size"] = 0
            elif re.search(r"\b240\s*mm?\b", low):
                dims["radiator_size"] = 240
            elif re.search(r"\b360\s*mm?\b", low):
                dims["radiator_size"] = 360
            else:
                dims["radiator_size"] = 240 if dims["case_style"] == "mini_cubo" else 360

            m_fans = re.search(r"\b(\d+)\s*(?:fans?|ventoinhas?|coolers?)\b", low)
            if m_fans:
                dims["fan_count"] = max(0, min(10, int(m_fans.group(1))))

            if re.search(r"\b(branc\w*|snow|white)\b", low) and "rgb branco" not in low:
                dims["body_color"] = "#ECEEF2"
                dims["interior_color"] = "#DFE4EC"
            elif re.search(r"\b(cinza|prata|titan\w*|grafite)\b", low):
                dims["body_color"] = "#9BA4B0"
                dims["interior_color"] = "#454D59"
            elif re.search(r"\b(pret\w*|black|dark)\b", low):
                dims["body_color"] = "#171A21"
                dims["interior_color"] = "#1D212A"

            if re.search(r"\b(vermelh\w*|red)\b", low):
                dims["accent_color"] = "#FF2A4B"
                dims["rgb_color"] = "#FF2A4B"
            elif re.search(r"\b(rox\w*|purple|violeta)\b", low):
                dims["accent_color"] = "#A855F7"
                dims["rgb_color"] = "#A855F7"
            elif re.search(r"\b(verde|green)\b", low):
                dims["accent_color"] = "#22C55E"
                dims["rgb_color"] = "#22C55E"
            elif re.search(r"\b(laranja|orange|amber)\b", low):
                dims["accent_color"] = "#FF6B00"
                dims["rgb_color"] = "#FF6B00"
            elif re.search(r"\b(rosa|pink|magenta)\b", low):
                dims["accent_color"] = "#EC4899"
                dims["rgb_color"] = "#EC4899"
            elif re.search(r"\b(rgb\s+branco|led\s+branco)\b", low):
                dims["accent_color"] = "#E2F4FF"
                dims["rgb_color"] = "#E2F4FF"
            elif re.search(r"\b(ciano|cyan|aqua|azul)\b", low):
                dims["accent_color"] = "#00E5FF"
                dims["rgb_color"] = "#00F0FF"

            # Normalize explicit AxBxC dimensions (e.g. "275x357x360" -> W=275, L=357, H=360)
            if "length" in dims and "width" in dims and "height" in dims:
                d_a = float(dims["length"])
                d_b = float(dims["width"])
                d_c = float(dims["height"])
                if d_a < d_b and d_a <= 360 and d_b >= 330:
                    dims["width"], dims["length"], dims["height"] = d_a, d_b, d_c
            return "gaming_case", dims

        # A0g) Galley Aeronáutica ATA-25 (ATLAS Trolleys 2..5, ARINC Coffee Makers 2..4, Fornos 0..2, Árvore aninhada!)
        if re.search(
            r"\b(galley|bordk[uü]che|cozinha\s+(?:de\s+)?(?:avi[aã]o|aeronave|a[eé]rea)|"
            r"m[oó]dulo\s+galley|trolley\s+atlas|ata[\s-]*25)\b",
            low,
        ):
            m_tr = re.search(r"\b(\d)\s*(?:trolleys?|trolleis|carrinhos?)\b", low)
            dims["trolley_count"] = max(2, min(5, int(m_tr.group(1)))) if m_tr else 4
            m_cf = re.search(r"\b(\d)\s*(?:coffee\s*makers?|coffemakers?|cafeteiras?)\b", low)
            dims["coffee_maker_count"] = max(2, min(4, int(m_cf.group(1)))) if m_cf else 3
            if re.search(r"\bsem\s+forno\b", low):
                dims["oven_count"] = 0
            else:
                m_ov = re.search(r"\b(\d)\s*(?:fornos?|ovens?)\b", low)
                dims["oven_count"] = max(0, min(2, int(m_ov.group(1)))) if m_ov else 1

            if re.search(r"\b(fuselagem|curv\w*|a320|737|lateral\s+curv\w*)\b", low):
                dims["galley_style"] = "fuselagem_curva"
            elif re.search(r"\b(abert\w*|manuten[cç][aã]o|vazi[oa]|sem\s+trolleys?)\b", low):
                dims["galley_style"] = "aberto_manutencao"
            else:
                dims["galley_style"] = "reto"

            if re.search(r"\b(fechad[oa]s?|estacionad[oa]s?|encaixad[oa]s?)\b", low) or dims["galley_style"] in ("aberto_manutencao", "fuselagem_curva"):
                dims["pull_out_trolley"] = 0
            else:
                dims["pull_out_trolley"] = dims["trolley_count"]

            dims["open_door"] = not bool(re.search(r"\bportas?\s+fechadas?\b", low)) and dims["galley_style"] != "fuselagem_curva"
            dims["include_sink"] = not bool(re.search(r"\bsem\s+pia\b", low))

            if re.search(r"\b(branc\w*|white)\b", low):
                dims["panel_color"] = "#E8ECF0"
            elif re.search(r"\b(cinza|prata|titan\w*)\b", low):
                dims["panel_color"] = "#7D8794"
            elif re.search(r"\b(azul|blue)\b", low):
                dims["panel_color"] = "#2B4C7E"
            else:
                dims["panel_color"] = "#D69A24"
            return "aircraft_galley", dims

    # A0) Mesa escultural de jantar / cadeira estofada com gomos (antes do desvio tubular/livre!)
    if not keep_existing and not re.search(
        r"\b(metalon|tubo|tubular|esquadria|meia[\s-]*esquadria|(?:30|45|60)\s*(?:graus|°|deg)|"
        r"square\s+tubes?|round\s+tubes?|solda\w*|frame|quadro|serralheria|caldeiraria|"
        r"chapa\s+dobrad\w*|sheet\s*metal|superf[ií]cie\w*|surface|loft|sweep|gridfinity|"
        r"woodwork|arm[aá]rio|estante|supino|escrit[oó]rio|bancada|centro)\b",
        low,
    ):
        def _extract_furniture_colors(text_low: str, out: dict[str, Any], is_set: bool) -> None:
            if re.search(r"\b(nogueira|imbuia)\b", text_low):
                out["wood_color"] = "#6E472B"
            elif re.search(r"\b(madeira\s+escur\w*|[eé]bano|tabaco)\b", text_low):
                out["wood_color"] = "#2E241E"
            elif re.search(r"\b(madeira\s+clar\w*|pinus|tauari|amendoeira)\b", text_low):
                out["wood_color"] = "#D2A36C"
            elif re.search(r"\b(freij[oó]|carvalho|mel)\b", text_low):
                out["wood_color"] = "#B47036"

            if re.search(r"\b(cinza|grafite)\b", text_low):
                out["fabric_color"] = "#6E747D"
            elif re.search(r"\b(chumbo|estofad\w*\s+pret\w*|tecido\s+pret\w*)\b", text_low):
                out["fabric_color"] = "#2E323A"
            elif re.search(r"\b(caramelo|couro)\b", text_low):
                out["fabric_color"] = "#A4663F"
            elif re.search(r"\b(verde)\b", text_low):
                out["fabric_color"] = "#5B7062"
            elif re.search(r"\b(azul)\b", text_low):
                out["fabric_color"] = "#495E78"
            elif re.search(r"\b(tecido\s+branc\w*|estofad\w*\s+branc\w*|off[\s-]*white\s+linho)\b", text_low):
                out["fabric_color"] = "#EAE4DC"
            elif re.search(r"\b(bege|linho|creme)\b", text_low):
                out["fabric_color"] = "#DDD4C7"

            if is_set:
                if re.search(r"\b(tampo\s+pret\w*|vidro\s+pret\w*)\b", text_low):
                    out["top_color"] = "#1E2128"
                    out["glass_color"] = "#16191F"
                elif re.search(r"\b(tampo\s+branc\w*|vidro\s+branc\w*)\b", text_low):
                    out["top_color"] = "#F4F3F0"
                    out["glass_color"] = "#FAF9F6"
                elif re.search(r"\b(m[aá]rmore)\b", text_low):
                    out["top_color"] = "#E8E6E1"
                    out["glass_color"] = "#F2F0EC"

        is_custom_table_shape_or_mat = bool(
            re.search(r"\b(redond\w*|circular|oval|quadrad\w*|cromad\w*|inox|cadeiras?\s+tradiciona\w*)\b", low)
            or (
                "base central" in low
                and not re.search(r"\b(curv\w*|madeira|freij[oó]|nogueira|off[\s-]*white)\b", low)
            )
        )
        is_sculptural_set = (not is_custom_table_shape_or_mat) and bool(
            re.search(
                r"\b(mesa\s+(?:de\s+jantar|escultural|curva|off[\s-]*white|base\s+curva|com\s+\d+\s+cadeira|com\s+cadeiras\s+estofad\w*)|"
                r"conjunto\s+(?:de\s+)?(?:mesa|jantar)|dining\s+set|sculptural\s+(?:dining\s+)?table)\b",
                low,
            )
            or (
                "mesa" in low
                and re.search(
                    r"\b(escultural|base\s+curva|off[\s-]*white|freij[oó]|carvalho|nogueira|vidro|chanfrad\w*|estofad\w*|gomos?|jantar|lugares?)\b",
                    low,
                )
            )
        )
        if is_sculptural_set:
            if re.search(r"\b(sem\s+cadeiras?|apenas\s+a\s+mesa|s[oó]\s+a\s+mesa|table\s+only)\b", low):
                dims["chair_count"] = 0
            else:
                m_ch = re.search(r"\b(\d+)\s*(?:cadeiras?|lugares?|chairs?|seats?)\b", low)
                if m_ch:
                    dims["chair_count"] = int(m_ch.group(1))
                elif re.search(r"\b(conjunto|cadeiras?|lugares?|dining\s+set|estofad\w*|gomos?)\b", low):
                    dims["chair_count"] = 6
                else:
                    dims["chair_count"] = 0
            m_rib = re.search(r"\b(\d+)\s*(?:gomos?|canais?|frisos?|ribs?)\b", low)
            if m_rib:
                dims["rib_count"] = int(m_rib.group(1))
            if re.search(r"\b(base\s+dupla|duas\s+bases|pedestal\s+duplo|curva\s+dupla)\b", low):
                dims["base_style"] = "curva_dupla"
            elif re.search(r"\b(trap[eé]zio|facetad\w*|angular|em\s+v)\b", low):
                dims["base_style"] = "trapezio"
            else:
                dims["base_style"] = "curva"
            if pa is not None and pb is not None and "length" not in dims and max(pa, pb) >= 900:
                dims["length"] = max(pa, pb)
                dims["width"] = min(pa, pb)
            _extract_furniture_colors(low, dims, is_set=True)
            return "dining_set", dims

        if not re.search(r"\b(mesa|table)\b", low) and re.search(
            r"\b(cadeira\s+(?:estofad\w*|de\s+jantar|com\s+gomos?|gomos?|puxador|capiton\w*|escultural)|"
            r"upholstered\s+chair|fluted\s+chair)\b",
            low,
        ):
            m_rib = re.search(r"\b(\d+)\s*(?:gomos?|canais?|frisos?|ribs?)\b", low)
            if m_rib:
                dims["rib_count"] = int(m_rib.group(1))
            _extract_furniture_colors(low, dims, is_set=False)
            return "dining_chair", dims

    # Se for adição incremental, quadro/frame/esquadria 45°, metalon, superfície, chapa dobrada, montagem, mesa/cadeira (PT ou EN!) ou plugins -> nunca deixar 'bracket'/'plate_holes' sequestrarem!
    if keep_existing or re.search(
        r"\b(mantendo|adicionar|adicione|acrescent\w*|frame|quadro|estrutura|metalon|esquadria|"
        r"meia[\s-]*esquadria|(?:30|45|60)\s*(?:graus|°|deg)|tubo\s+quadrado|tubo\s+retangular|"
        r"square\s+tubes?|round\s+tubes?|support\s+structures?|assembly|montagem|"
        r"table|chair|chairs|tabletop|backrest\w*|seat\w*|dining|"
        r"superf[ií]cie\w*|surface|loft|sweep|patch|stitch|thicken|chapa\s+dobrad\w*|sheet\s*metal|"
        r"metalcraft|caldeiraria|serralheria|m[aã]o[\s-]*francesa|treli[çc]a|p[oó]rtico|"
        r"perfil\s+dobrad\w*|placa\s+(?:de\s+)?base|solda\w*\s+na\s+face|"
        r"cord[aã]o\s+de\s+solda|solda\s+3d|cadeir\w*|mesa\w*|tubos\b|"
        r"gridfinity|woodwork|arm[aá]rio|gabinete\s+de\s+madeira|gaveteiro|estante\s+de\s+madeira|"
        r"techsquid|rolamento|bearing|v[\s-]*slot|extrus[aã]o|perfil\s+de\s+alum[ií]nio|"
        r"inserto\s+t[eé]rmico|heat[\s-]*set|v[\s-]*wheel|roldana|moldcraft|mould|"
        r"molde\s+de|gyroid|giroide|lattice|honeycomb|colmeia|rover|selene)\b",
        low,
    ):
        return None, dims

    # ── A) MONTAGENS 3D COMPLEXAS (verificar ANTES de palavras genéricas como 'tubo', 'base', 'caixa'!) ──
    # A1) Bicicleta completa (exceto quando pede APENAS uma subpeça isolada como "eixo de bicicleta" ou "roda de bicicleta")
    if re.search(r"\b(bicicleta|bike|mountain\s*bike|mtb|speed|ciclo)\b", low):
        single_part_only = bool(re.search(
            r"^(?:desenh\w*|model\w*|cri\w*|fa[çc]\w*|ger\w*)?\s*(?:um|uma|o|a)?\s*(eixo|parafuso|porca|bucha|engrenagem|coroa|pedal|garfo|guid[aã]o|selim|roda|pneu)\b",
            low.strip(),
        ))
        if not single_part_only:
            return "bicycle", dims

    # A2) Roda raiada (com eixo, aro, pneu, raios)
    if re.search(r"\b(roda\s+de\s+bicicleta|roda\s+raiad|roda\s+com\s+raios|spoked\s+wheel)\b", low) or (
        "roda" in low and any(k in low for k in ("pneu", "aro", "raio", "cubo", "bicicleta"))
    ):
        return "wheel", dims

    # A3) Drone / Quadricóptero
    if re.search(r"\b(drone|quadric[oó]ptero|quadcopter|vante|uav)\b", low):
        return "drone", dims

    # A3b) Skate Street / Skateboard / Longboard completo (exceto subpeça isolada como "roda de skate" ou "truck de skate")
    if re.search(r"\b(skate|skateboard|longboard)\b", low):
        single_skate_part = bool(
            re.search(
                r"^(?:desenh\w*|model\w*|cri\w*|fa[çc]\w*|ger\w*)?\s*(?:apenas|somente|s[oó])?\s*(?:um|uma|o|a)?\s*(roda|truck|rolamento|parafuso|shape|bucha|lixa|eixo)\b",
                low.strip(),
            )
            or re.search(
                r"\b(roda|truck|rolamento|parafuso|shape|bucha|lixa|eixo)\s+(?:de|do|para|pro)\s+(?:um\s+)?(?:skate|skateboard|longboard)\b",
                low,
            )
        )
        if not single_skate_part:
            return "skateboard", dims

    # A4) Objetos complexos / livres (NUNCA deixar palavras como 'tubo', 'base' ou 'caixa' sequestrarem!)
    if re.search(
        r"\b(carro|autom[oó]vel|ve[ií]culo|moto|motocicleta|caminh[aã]o|avi[aã]o|jato|helic[oó]ptero|"
        r"foguete|nave|sat[eé]lite|rob[oô]|bra[çc]o\s+rob[oó]tico|turbina|motor|pist[aã]o|virabrequim|"
        r"biela|mesa|cadeira|estante|arm[aá]rio|casa|pr[eé]dio|ponte|torre|guindaste|caneca|copo|"
        r"garrafa|vaso|espada|capacete|armadura|arma|canh[aã]o|tanque|navio|barco|submarino|guitarra|"
        r"quadro\s+da\s+bicicleta|guid[aã]o|garfo|selim|bagageiro|farol|amortecedor|suspens[aã]o|"
        r"mola|helicoidal|h[eé]lice|ventilador|bomba|v[aá]lvula|redutor|morsa|torno)\b",
        low,
    ):
        return None, dims

    # ── B) PEÇAS MECÂNICAS PARAMÉTRICAS DE PRECISÃO ──
    # B1) Engrenagem
    if any(k in low for k in ("engrenagem", "engrenagens", "gear", "pinhão", "pinhao")):
        if "teeth" not in dims and len(nums) >= 1:
            big = [n for n in nums if n >= 6]
            if big:
                dims["teeth"] = int(round(big[0]))
        return "gear", dims

    # B2) Eixo / Axle / Shaft
    if any(k in low for k in ("eixo", "shaft", "axle", "árvore", "arvore", "spindle")):
        if "outer_diameter" not in dims:
            if pa is not None:
                dims["outer_diameter"] = min(pa, pb) if pb is not None else pa
            elif len(nums) >= 1:
                dims["outer_diameter"] = nums[0]
        if "length" not in dims:
            if pb is not None and pa is not None:
                dims["length"] = max(pa, pb)
            elif "height" in dims:
                dims["length"] = dims["height"]
            elif len(nums) >= 2:
                dims["length"] = nums[1]
        if "vazado" in low or "oco" in low:
            dims.setdefault("bore_diameter", round(dims.get("outer_diameter", 30.0) * 0.4, 1))
        return "shaft", dims

    # B3) Parafuso / Bolt
    if any(k in low for k in ("parafuso", "bolt", "prisioneiro", "screw")):
        if "outer_diameter" not in dims and "thread_diameter" in dims:
            dims["outer_diameter"] = dims["thread_diameter"]
        if "length" not in dims:
            if pb is not None:
                dims["length"] = max(pa, pb)
            elif len(nums) >= 2:
                dims["length"] = nums[1]
        return "bolt", dims

    # B4) Flange / Disco / Polia
    if any(k in low for k in ("flange", "disco", "polia")):
        if "outer_diameter" not in dims:
            if pa is not None:
                dims["outer_diameter"] = pa
            elif len(nums) >= 1:
                dims["outer_diameter"] = nums[0]
        if "bore_diameter" not in dims and len(nums) >= 2 and "height" not in dims:
            if nums[1] != dims.get("bolts"):
                dims["bore_diameter"] = nums[1]
        if "height" not in dims and len(nums) >= 3 and nums[2] != dims.get("bolts"):
            dims["height"] = nums[2]
        return "flange", dims

    # B5) Caixa / Gabinete / Enclosure
    if re.search(r"\b(caixa|enclosure|gabinete|case|carca[çc]a)\b", low):
        if "length" not in dims and pa is not None:
            dims["length"] = pa
            dims["width"] = pb
        elif "length" not in dims and len(nums) >= 3:
            dims.update({"length": nums[0], "width": nums[1], "height": nums[2]})
        elif "length" not in dims and len(nums) == 2:
            dims.update({"length": nums[0], "width": nums[1], "height": 40.0})
        return "enclosure", dims

    # B6) Suporte em L / Cantoneira / Bracket
    if re.search(r"\b(suporte\s+em\s+l|cantoneira|bracket|m[aã]o\s+francesa)\b", low):
        if "length" not in dims and len(nums) >= 3:
            dims.update({"length": nums[0], "width": nums[1], "height": nums[2]})
        elif "length" not in dims and pa is not None:
            dims.update({"length": pa, "width": pb})
        return "bracket", dims

    # B7) Bucha / Cilindro / Tubo isolado
    if re.search(r"\b(bucha|cilindro|tubo|anel|luva)\b", low) and "tubos" not in low:
        if "outer_diameter" not in dims:
            if pa is not None:
                dims["outer_diameter"] = pa
            elif len(nums) >= 1:
                dims["outer_diameter"] = nums[0]
        if "height" not in dims and "length" not in dims:
            if pb is not None:
                dims["height"] = pb
            elif len(nums) >= 2:
                dims["height"] = nums[1]
        if "bore_diameter" not in dims and len(nums) >= 3:
            dims["bore_diameter"] = nums[2]
        tmpl = "cylinder" if ("cilindro" in low and "bucha" not in low and "tubo" not in low and "furo" not in low) else "cylinder_bore"
        return tmpl, dims

    # B8) Chapa / Placa / Bloco / Cubo isolado
    if re.search(r"\b(chapa|placa|plate|bloco|cubo)\b", low):
        if "length" not in dims and pa is not None:
            dims.update({"length": pa, "depth": pb})
        elif "length" not in dims and len(nums) >= 3:
            dims.update({"length": nums[0], "depth": nums[1], "height": nums[2]})
        elif "length" not in dims and len(nums) == 2:
            dims.update({"length": nums[0], "depth": nums[1], "height": 10.0})
        elif "length" not in dims and len(nums) == 1:
            dims.update({"length": nums[0], "depth": nums[0], "height": nums[0]})
        if "bloco" in low or "cubo" in low:
            dims.setdefault("hole_diameter", 0.0)
        return "plate_holes", dims

    # Tudo o mais -> Motor TypeScript IA auto-corretivo!
    return None, dims


def _preferred_llm_order() -> tuple[str, str]:
    """Retorna ('gemini', 'ollama') se JARVIS estiver em modo Gemini, ou ('ollama', 'gemini') em modo local."""
    try:
        if _API_KEYS_PATH.is_file():
            cfg = json.loads(_API_KEYS_PATH.read_text(encoding="utf-8"))
            mode = str((cfg.get("providers") or {}).get("mode") or "pipeline").strip().lower()
            if mode == "gemini" and (cfg.get("gemini_api_key") or "").strip():
                return ("gemini", "ollama")
    except Exception:
        pass
    return ("ollama", "gemini")


def _extract_ts_block(raw: str) -> str:
    txt = (raw or "").strip()
    txt = re.sub(r"<think>[\s\S]*?</think>", "", txt, flags=re.IGNORECASE).strip()
    m_blk = re.search(r"```(?:ts|typescript|js|javascript)?\s*([\s\S]*?)```", txt)
    if m_blk:
        return m_blk.group(1).strip()
    # Strip obvious leading prose lines before first code-like line
    lines = txt.splitlines()
    code_start = 0
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s:
            continue
        if re.match(r"^(//|/\*|const |let |var |function |for\b|if\b|try\b|cmd\(|boxAt\(|cylAt\(|tube\(|hollow|miter|surf|sheet|paint|group|struct|metalChair|tableWithChairs|sculptural)", s):
            code_start = i
            break
    return "\n".join(lines[code_start:]).strip()


def _sanitize_ts_code(code: str, is_surgical: bool = False) -> tuple[str, list[str]]:
    """Sanitizes LLM-generated SolidCraft TS so imports/exports/pow/zoom/delete never break the parser."""
    fixes: list[str] = []
    out = _extract_ts_block(code)

    # Strip ES module imports (SolidCraft scripts disallow import/export)
    new_out, n_imp = re.subn(r"^[ \t]*import\s+[^\n;]+;?[ \t]*$", "// [removido: import não permitido no SolidCraft]", out, flags=re.MULTILINE)
    if n_imp:
        out = new_out
        fixes.append(f"stripped_import({n_imp})")

    new_out, n_req = re.subn(r"^[ \t]*(?:const|let|var)\s+\w+\s*=\s*require\([^)]+\)\s*;?[ \t]*$", "// [removido: require não permitido]", out, flags=re.MULTILINE)
    if n_req:
        out = new_out
        fixes.append(f"stripped_require({n_req})")

    new_out, n_exp = re.subn(r"^[ \t]*export\s+(?:default\s+)?", "", out, flags=re.MULTILINE)
    if n_exp:
        out = new_out
        fixes.append(f"stripped_export({n_exp})")

    new_out, n_pow = re.subn(r"\b([A-Za-z0-9_.\)]+)\s*\*\*\s*([A-Za-z0-9_.]+)\b", r"Math.pow(\1, \2)", out)
    if n_pow:
        out = new_out
        fixes.append(f"replaced_pow({n_pow})")

    new_out, n_zm1 = re.subn(r"(?:viewport\.active\.zoomExtents|view\.zoomExtents|viewport\.fitAll)\s*\(\s*\)\s*;?", 'cmd("view.home", {});', out)
    new_out, n_zm2 = re.subn(r"cmd\s*\(\s*['\"]view\.tool\.zoom['\"][^)]*\)\s*;?", 'cmd("view.home", {});', new_out)
    if n_zm1 or n_zm2:
        out = new_out
        fixes.append(f"replaced_zoom({n_zm1 + n_zm2})")

    new_out, n_del = re.subn(r"cmd\s*\(\s*['\"]solid\.delete['\"]", 'cmd("solid.remove"', out)
    if n_del:
        out = new_out
        fixes.append(f"replaced_solid_delete({n_del})")

    if is_surgical:
        new_out, n_fn = re.subn(r"cmd\s*\(\s*['\"]file\.new['\"][^)]*\)\s*;?", "// bloqueado: edicao cirurgica", out)
        if n_fn:
            out = new_out
            fixes.append(f"blocked_file_new({n_fn})")

    return out.strip(), fixes


def _translate_ts_error_line(err_msg: str) -> tuple[str, int | None]:
    """Maps toolkit-shifted line numbers (e.g. line 6052) back to user-code line numbers (line ~1)."""
    msg = str(err_msg or "")
    m = re.search(r"\b(?:line|linha)\s+(\d+)\b", msg, flags=re.IGNORECASE)
    if not m:
        return msg, None
    raw_ln = int(m.group(1))
    tk_lines = eng.get_toolkit_line_count()
    user_ln = raw_ln - (tk_lines + 1)
    if user_ln > 0:
        return f"{msg} [linha ~{user_ln} do seu código]", user_ln
    return msg, None


def _call_llm_for_script(sys_msg: str, user_msg: str) -> tuple[str | None, str]:
    """Chama Gemini SMART ou Ollama local para sintetizar TS, registrando latência em cad_telemetry."""
    order = _preferred_llm_order()
    last_err = ""
    prompt_chars = len(sys_msg) + len(user_msg)

    for backend in order:
        if backend == "gemini":
            t0 = time.perf_counter()
            try:
                from jarvis_core import gemini_client as gemini
                raw = gemini.text(
                    user_msg,
                    tier=gemini.SMART,
                    config={"system_instruction": sys_msg},
                    timeout_ms=32_000,
                ) or ""
                if not raw.strip():
                    raw = gemini.text(f"{sys_msg}\n\n{user_msg}", tier=gemini.SMART, timeout_ms=32_000) or ""
                dt_ms = (time.perf_counter() - t0) * 1000.0
                if raw.strip():
                    code = _extract_ts_block(raw)
                    if code:
                        cad_telemetry.record_llm_call(
                            backend="gemini",
                            duration_ms=dt_ms,
                            prompt_chars=prompt_chars,
                            code_chars=len(code),
                            ok=True,
                        )
                        return code, "gemini"
                cad_telemetry.record_llm_call(
                    backend="gemini",
                    duration_ms=dt_ms,
                    prompt_chars=prompt_chars,
                    ok=False,
                    error="empty response",
                )
                last_err = "gemini: resposta vazia"
            except Exception as exc:
                dt_ms = (time.perf_counter() - t0) * 1000.0
                cad_telemetry.record_llm_call(
                    backend="gemini",
                    duration_ms=dt_ms,
                    prompt_chars=prompt_chars,
                    ok=False,
                    error=str(exc),
                )
                last_err = f"gemini: {exc}"

        if backend == "ollama":
            t0 = time.perf_counter()
            model_lbl = "ollama"
            try:
                with urllib.request.urlopen(f"{OLLAMA_BASE}/api/tags", timeout=1.5) as r:
                    tags = [m.get("name", "") for m in json.loads(r.read().decode("utf-8")).get("models", [])]
                model = next(
                    (
                        m for m in (
                            "qwen2.5-coder:14b", "qwen3.5:9b", "qwen3:14b",
                            "gemma4:12b", "qwen3.5:4b", "qwen2.5:3b",
                        ) if m in tags
                    ),
                    None,
                )
                if model:
                    model_lbl = f"ollama:{model}"
                    is_q3 = "qwen3" in model.lower()
                    payload: dict[str, Any] = {
                        "model": model,
                        "stream": False,
                        "keep_alive": "10m",
                        "options": {"num_ctx": 16384, "temperature": 0.18},
                        "messages": [
                            {"role": "system", "content": sys_msg + ("\n/no_think" if is_q3 else "")},
                            {"role": "user", "content": user_msg},
                        ],
                    }
                    if is_q3:
                        payload["think"] = False
                    req = urllib.request.Request(
                        f"{OLLAMA_BASE}/api/chat",
                        data=json.dumps(payload).encode("utf-8"),
                        method="POST",
                        headers={"Content-Type": "application/json"},
                    )
                    with urllib.request.urlopen(req, timeout=38.0) as resp:
                        data = json.loads(resp.read().decode("utf-8", errors="replace"))
                    raw = ((data.get("message") or {}).get("content") or "").strip()
                    code = _extract_ts_block(raw)
                    dt_ms = (time.perf_counter() - t0) * 1000.0
                    if code:
                        cad_telemetry.record_llm_call(
                            backend=model_lbl,
                            duration_ms=dt_ms,
                            prompt_chars=prompt_chars,
                            code_chars=len(code),
                            ok=True,
                        )
                        return code, model_lbl
                    cad_telemetry.record_llm_call(
                        backend=model_lbl,
                        duration_ms=dt_ms,
                        prompt_chars=prompt_chars,
                        ok=False,
                        error="empty response",
                    )
                else:
                    dt_ms = (time.perf_counter() - t0) * 1000.0
                    cad_telemetry.record_llm_call(
                        backend=model_lbl,
                        duration_ms=dt_ms,
                        prompt_chars=prompt_chars,
                        ok=False,
                        error="no compatible ollama model",
                    )
            except Exception as exc:
                dt_ms = (time.perf_counter() - t0) * 1000.0
                cad_telemetry.record_llm_call(
                    backend=model_lbl,
                    duration_ms=dt_ms,
                    prompt_chars=prompt_chars,
                    ok=False,
                    error=str(exc),
                )
                last_err = f"ollama: {exc}"

    return None, last_err


_PARAMETRIC_TEMPLATES = {
    "gear", "shaft", "bolt", "plate_holes", "flange", "enclosure",
    "cylinder", "cylinder_bore", "bracket", "bicycle", "wheel", "drone", "skateboard",
    "dining_set", "dining_chair", "warehouse", "truss", "lattice_column", "offroad_4x4",
    "gaming_case", "aircraft_galley",
}


def _extract_user_model_code(full_code: str) -> str:
    marker = "// === USER MODEL ==="
    if marker in (full_code or ""):
        return full_code.split(marker, 1)[1].strip()
    end_tk = "// === END TOOLKIT ==="
    if end_tk in (full_code or ""):
        return full_code.split(end_tk, 1)[1].strip()
    return (full_code or "").strip()


def _load_obsidian_cad_lessons(limit: int = 6) -> list[str]:
    try:
        from jarvis_plugins import obsidian_bridge
        return obsidian_bridge.obsidian_get_recent_lessons("solidcraft", limit=limit)
    except Exception:
        return []


def _log_obsidian_cad_learning(
    title: str,
    summary: str,
    errors: list[str] | None = None,
    solution: str = "",
    rules: list[str] | None = None,
) -> dict[str, Any] | None:
    try:
        from jarvis_plugins import obsidian_bridge
        return obsidian_bridge.obsidian_log_learning(
            topic="solidcraft",
            title=title,
            summary=summary,
            errors=errors,
            solution=solution,
            rules=rules,
            tags=["solidcraft", "anti-clash"],
            source="solidcraft_plugin",
        )
    except Exception:
        return None


def _fetch_engineering_reference(prompt: str, max_results: int = 3) -> str:
    """Consulta rápida na web (timeout 5s) por dimensões reais, ergonomia ou normas (ISO/ABNT/DIN)."""
    try:
        from jarvis_plugins.deep_research import _ddg_search
        q = f"{prompt[:120]} dimensions mm standard specifications"
        hits = _ddg_search(q, max_results=max_results) or []
        lines = []
        for i, h in enumerate(hits[:max_results], 1):
            t = str(h.get("title") or "").strip()[:80]
            b = str(h.get("body") or h.get("snippet") or "").strip()[:260]
            if t or b:
                lines.append(f"[{i}] {t}: {b}")
        return "\n".join(lines)
    except Exception:
        return ""


def _load_relevant_solidcraft_skill(prompt: str, max_chars: int = 900) -> str:
    """Injeta resumo curto da skill cirúrgica + 1 skill SolidCraft mais relevante de ECC_Curated/skills."""
    low = (prompt or "").lower()
    skill_ids: list[str] = ["solidcraft-surgical-and-workbenches"]
    extra = "solidcraft-modeling"
    if any(k in low for k in ("chapa", "dobra", "bend", "flat", "sheet")):
        extra = "solidcraft-sheet-metal"
    elif any(k in low for k in ("impress", "3d print", "fdm", "bambu", "pla", "petg")):
        extra = "solidcraft-3d-print-dfm"
    elif any(k in low for k in ("junta", "joint", "articula", "mecanism", "dobradi", "engren")):
        extra = "solidcraft-mechanisms"
    elif any(k in low for k in ("sweep", "varredura", "loft", "shell", "casca", "superf", "surface")):
        extra = "solidcraft-shell-and-tangent-arcs"
    elif any(k in low for k in ("parafus", "rosca", "furo", "counterbore")):
        extra = "solidcraft-hole-fastener-rules"
    elif any(k in low for k in ("modifiq", "altera", "edit", "ajuste", "corrij", "selecion")):
        extra = "solidcraft-editing"
    elif any(k in low for k in ("montag", "assembly", "conjunto", "grupo")):
        extra = "solidcraft-assemblies"
    skill_ids.append(extra)

    chunks: list[str] = []
    for sid in skill_ids:
        sk_file = eng.ECC_SKILLS_DIR / sid / "SKILL.md"
        if not sk_file.is_file():
            continue
        try:
            txt = sk_file.read_text(encoding="utf-8", errors="replace")
            txt = re.sub(r"\A---[\s\S]*?---\s*", "", txt).strip()
            chunks.append(f"\n[SKILL ATIVA: {sid}]\n{txt[:max_chars]}\n")
        except Exception:
            continue
    return "\n".join(chunks)


def _load_active_cad_context_block() -> str:
    try:
        from jarvis_core import cad_context
        blk = cad_context.build_active_prompt_block(max_chars=1400)
        return f"\n\n{blk}\n" if blk else ""
    except Exception:
        return ""


def _build_surgical_edit_prompt(design_ctx: dict[str, Any], user_prompt: str, web_ref: str = "") -> str:
    sel_bodies = design_ctx.get("selected_bodies") or []
    tgt_bodies = design_ctx.get("target_bodies") or sel_bodies
    all_bodies = design_ctx.get("bodies") or []
    bodies_summary = "\n".join(
        f"- {b.get('name')}: min={(b.get('bbox') or {}).get('min')} max={(b.get('bbox') or {}).get('max')} vol={b.get('volume_mm3')}"
        for b in all_bodies[:36]
    ) or "(nenhum corpo retornado)"
    faces_summary = ""
    fmap = design_ctx.get("faces_map") or {}
    if fmap:
        lines_f = []
        for bn, flist in list(fmap.items())[:6]:
            fl_s = "; ".join(f"{fc.get('name')} n={fc.get('normal')} pt={fc.get('point')}" for fc in flist[:8])
            lines_f.append(f"- {bn}: {fl_s}")
        faces_summary = "\n\n[FACES PLANARES DOS ALVOS]:\n" + "\n".join(lines_f)
    params_list = design_ctx.get("feature_parameters") or []
    p_summary = "\n".join(
        f"- {pr.get('name')} ({pr.get('feature')}.{pr.get('input')}): {pr.get('expression')} = {pr.get('value')}"
        for pr in params_list[:35]
    )
    web_blk = f"\n\n[REFERÊNCIA TÉCNICA DA WEB]:\n{web_ref}\n" if web_ref else ""
    return (
        f"Você é um Engenheiro CAD 3D Sênior realizando EDIÇÃO CIRÚRGICA NO MODELO ABERTO no SolidCraft {eng.get_version()}.\n"
        "PROIBIÇÕES ABSOLUTAS:\n"
        "- PROIBIDO usar import, export ou require — NUNCA importe skills ou módulos; todas as funções do toolkit e cmd() já estão no escopo global!\n"
        "- NUNCA apague tudo! NUNCA recrie a cena inteira (mesa, cadeiras, suporte, etc.)!\n"
        "- NUNCA chame file.new ou solid.remove em corpos que NÃO são o alvo!\n"
        "- Retorne APENAS código TypeScript puro (sem explicações) que altera SOMENTE os itens/grupos alvo.\n\n"
        f"[SELEÇÃO / ALVOS DESTA EDIÇÃO]: {', '.join(tgt_bodies) if tgt_bodies else 'inferir pelo pedido abaixo'}\n"
        f"[CORPOS EXISTENTES NA CENA ({len(all_bodies)})]:\n{bodies_summary}{faces_summary}\n"
        + (f"\n[PARÂMETROS DE FEATURE]:\n{p_summary}\n" if p_summary else "")
        + "\n[FUNÇÕES CIRÚRGICAS DISPONÍVEIS NO TOOLKIT]:\n"
        "- getBodyInfo(bodyName) -> { min, max, size, center, volume, closed }\n"
        "- trimTubeToFace(targetTube, stopBody, stopFaceNormal, gap?, end?) -> encosta/corta tubo exatamente na face externa de stopBody!\n"
        "- cutTubeAtAngle(body, originPt, planeNormal, end?) -> corte angular 30°/45°/60° via frame.trim (fallback split_body)!\n"
        "- replaceTubeInPlace(oldBodyName, 'rect_tube'|'round_tube', dimA, dimB, wall, newName?) -> substitui SOMENTE aquele tubo na exata posição!\n"
        "- holeOnFace(body, faceNormal, offsetU, offsetV, diameter, depth?, nearPt?) -> furo em QUALQUER face (vertical X/Y ou horizontal Z)!\n"
        "- endHolesOnFlange(body, faceNormal, count, diameter, edgeInset, depth?, nearPt?) -> 2 ou 4 furos simétricos nas extremidades da aba!\n"
        "- cmd('parameters.change', { name: 'dN', expression: '...' }) -> altera cota paramétrica mantendo histórico!\n"
        "- cmd('timeline.edit', { feature: 'Nome', set: { ... } }) -> edita feature existente!\n"
        "- transformGroup(bodies, translate?, rotateAxis?, angleDeg?, origin?) -> move/rotaciona grupo inteiro!\n"
        "- groupBodies(groupName, bodies) -> agrupa no navegador!\n"
        "- surfExtrude(plane, pts2d, closed, dist, bodyName) / surfThicken(bodies, thick) / sheetConvert / sheetUnfold / sheet.hem / sheet.bead (depth <= width/3) / sheet.jog / sheet.corner_join / sheet.flat_pattern!\n"
        "- sweepTubeSpline(pathPlane, pts2d, profPlane, radius, bodyName, color?, met?, rough?) -> mangueiras/tubos curvos reais via solid.sweep!\n"
        "- paint(bodies, color, metallic?, roughness?, opacity?) -> para vidro transparente passe opacity<1 (omite pbr!); para PBR opaco roughness>=0.05!\n"
        "- hollowTube(a,b,od,wall,name) / hollowRectTube(center,L,W,H,wall,openAxis,name) / copeTube(filho,[pai])!\n"
        + _load_active_cad_context_block()
        + _load_obsidian_cad_lessons_block()
        + _load_relevant_solidcraft_skill(user_prompt)
        + web_blk
    )


def _load_obsidian_cad_lessons_block() -> str:
    lessons = _load_obsidian_cad_lessons(limit=6)
    if not lessons:
        return ""
    return (
        "\n\n[LIÇÕES APRENDIDAS DO OBSIDIAN — SIGA RIGOROSAMENTE]:\n"
        + "\n".join(f"- {r}" for r in lessons)
        + "\n"
    )


def _build_ai_script_system_prompt(scene_ctx: str = "", user_prompt: str = "", web_ref: str = "") -> str:
    ctx_block = ""
    if scene_ctx:
        ctx_block = (
            "\n\n[SÓLIDOS JÁ EXISTENTES NA CENA — NÃO RECRIE OS EXISTENTES, APENAS ADICIONE/CONECTE NAS COORDENADAS]:\n"
            f"{scene_ctx}\n"
        )
    lessons_block = _load_obsidian_cad_lessons_block()
    cad_ctx_block = _load_active_cad_context_block()
    web_block = f"\n\n[REFERÊNCIA TÉCNICA DA WEB]:\n{web_ref}\n" if web_ref else ""
    skill_block = _load_relevant_solidcraft_skill(user_prompt) if user_prompt else ""
    return (
        f"Você é um Engenheiro CAD 3D Sênior gerando código TypeScript executável para o SolidCraft {eng.get_version()}.\n"
        "PROIBIDO usar import, export ou require — NUNCA importe skills ou módulos; todas as funções do toolkit e cmd() já estão no escopo global!\n"
        "Retorne APENAS código TypeScript puro (sem explicações). O Geometry Toolkit JÁ ESTÁ CARREGADO acima do seu código:\n"
        "- tube(a: [x,y,z], b: [x,y,z], diameter: number, body_name: string) -> cilindro maciço inclinado exato de a até b.\n"
        "- hollowTube(a: [x,y,z], b: [x,y,z], outerDiam: number, wall: number, body_name: string) -> tubo REDONDO OCO real com espessura de parede!\n"
        "- hollowRectTube(center: [x,y,z], length: number, width: number, height: number, wall: number, openAxis: 'X'|'Y'|'Z', body_name: string) -> metalon quadrado/retangular OCO real!\n"
        "- holeOnFace(body, faceNormal, offsetU, offsetV, diameter, depth?, nearPt?) -> furo em QUALQUER face planar (horizontal Z ou vertical X/Y)!\n"
        "- endHolesOnFlange(body, faceNormal, count, diameter, edgeInset, depth?, nearPt?) -> 2 ou 4 furos simétricos nas extremidades de qualquer aba!\n"
        "- trimTubeToFace(targetTube, stopBody, stopFaceNormal, gap?, end?) / cutTubeAtAngle(body, originPt, planeNormal, end?) -> corte angular/encosto exato!\n"
        "- surfExtrude(plane, pts2d, closed, dist, bodyName) / surfRevolve / surfLoft / surfOffset / surfPatch / surfStitch / surfThicken(bodies, thick) -> SUPERFÍCIES!\n"
        "- sheetBaseAndFlanges / sheetContourProfile / sheetConvert / sheetUnfold / sheetRefold -> CHAPA METÁLICA!\n"
        "- groupBodies(groupName, bodies) / createComponent(name) / transformGroup(bodies, translate?, rotateAxis?, angleDeg?, origin?) -> GRUPOS!\n"
        "- metalChair(cx, cy, rotDeg?, seatW?, seatD?, seatH?, backH?, prefix?, tubeD?, wall?, profileKind?) -> cadeira tubular completa 0-clash com encosto em U invertido em corte EXATO de meia-esquadria 45° (Pe_TE + Encosto_Sup + Pe_TD via frame.member corner='mitre'), travessa inferior + 3 varetas verticais rentes; profileKind: 'round_tube' | 'rect_tube'; rotDeg=0 (+Y olhando -Y) e rotDeg=180 (-Y olhando +Y).\n"
        "- tableWithChairs(tableL?, tableW?, tableH?, tubeSize?, wall?, topThick?, chairCount?, chairProfile?, prefix?) -> conjunto completo 0-clash de mesa com quadro em esquadria 45° + 2, 4 ou 6 cadeiras simétricas voltadas para dentro com encosto em meia-esquadria 45°.\n"
        "- structFrame(plane, polylines, profile, corner='mitre'|'butt', anchor='center', skName?) -> frame.member nativo para perfis SHS/RHS/CHS/RSA/RSC/I-Beam.\n"
        "- uprightXZ(y?) -> plano vertical correto ({origin:[0,y,0], x_dir:[1,0,0], y_dir:[0,0,1]}); NUNCA use plane:'XZ' (ele inverte +Y para -Z!).\n"
        "- trimAngle(body, originPt, normalVec, end?) -> corte angular exato 30°/45°/60° via frame.trim.\n"
        "- addGusset(bodyA, nrmA, bodyB, nrmB, leg1, leg2, thick, clip?, bodyName?, nearA?, nearB?) -> mão-francesa soldada via frame.gusset.\n"
        "- addBasePlate(body, nrm, w, h, thick, holeD?, pitchX?, pitchY?, bodyName?, near?) -> placa de base furada via frame.plate.\n"
        "- addEndCap(body, nrm, thick?, bodyName?, near?) -> tampa de perfil via frame.end_cap (chamfer: 0).\n"
        "- addFilletWeld(body, nearPt, legMm?, process?, bothSides?, tol?) -> cordão de solda 3D ISO 4063 via weld.create.\n"
        "- miterTrim(body: string, planes: Array<{origin: [x,y,z], normal: [dx,dy,dz]}>) -> corte exato em esquadria 45° via solid.split_body (NUNCA passe trim_piece.at dentro do oco!).\n"
        "- miterRectFrame(cx, cy, cz, outerL, outerW, tubeW, tubeH, wall, prefix?) -> QUADRO retangular fechado de metalon vazado nas medidas externas EXATAS com 4 cortes 45° e 0 interferência!\n"
        "- miterTubeTable(outerL, outerW, height, tubeSize, wall, addTop?, topThick?, prefix?) -> MESA completa de metalon vazado com quadro em esquadria 45°, 4 pés vazados e tampo opcional (0 interferência)!\n"
        "- copeTube(targetBody: string, cutterBodies: string[], clearance?: number) -> recorte/coping anti-interferência preservando os tubos pais (keep_tools: true)!\n"
        "- coneBetween(a: [x,y,z], b: [x,y,z], d1: number, d2: number, body_name: string) -> cone/tronco inclinado de a até b.\n"
        "- cylAt(base: [x,y,z], axis: 'X'|'Y'|'Z'|[dx,dy,dz], diameter: number, height: number, body_name: string, op?, target?)\n"
        "- boxAt(center: [x,y,z], length: number, width: number, height: number, body_name: string, op?, target?)\n"
        "- sphereAt(center: [x,y,z], diameter: number, body_name: string, op?, target?)\n"
        "- torusAt(center: [x,y,z], major: number, minor: number, axis: 'X'|'Y'|'Z', body_name: string) -> anel/pneu orientado.\n"
        "- spokedWheel(cx, cy, cz, outerR, tireR, hubW, spokeCount, prefix, addRotor)\n"
        "- skateboardComplete(deckL?, deckW?, deckThick?, wheelD?, wheelW?, truckH?, kickAngleDeg?, deckColor?, gripColor?, wheelColor?, bushingColor?, truckColor?, prefix?) -> skate street completo 0-clash usando Interseção B-Rep (Perfil Lateral Curvo ∩ Planta Popsicle), 3 camadas (base gráfica + maple + lixa), 8 furos/parafusos, 2 trucks alumínio c/ pivot cup e buchas vermelhas, 4 rodas revolucionadas c/ 8 rolamentos 608 + grupos!\n"
        "- sculpturalDiningTable(tableL?, tableW?, tableH?, topThick?, baseL?, baseW?, topCornerR?, baseStyle?, woodColor?, topMdfColor?, glassColor?, inlayColor?, prefix?) -> mesa de jantar escultural 0-clash (base escalonada, 2 asas curvas NURBS + revestimento interno off-white ou baseStyle='curva_dupla'|'trapezio', tampo bicamada chanfrado c/ cantos arredondados).\n"
        "- upholsteredFlutedChair(cx?, cy?, yawDeg?, seatW?, seatD?, seatH?, chairH?, backW?, chairD?, ribCount?, reclineDeg?, hasWoodHandle?, woodColor?, fabricColor?, prefix?, groupName?) -> cadeira estofada com 4 pés cônicos inclinados via solid.loft, assento boleado, base em cunha e encosto único NURBS com gomos verticais + puxador maciço!\n"
        "- sculpturalDiningSet(tableL?, tableW?, tableH?, topThick?, chairCount?, baseL?, baseW?, topCornerR?, baseStyle?, ribCount?, chairPullOut?, woodColor?, topMdfColor?, glassColor?, inlayColor?, fabricColor?, prefix?) -> conjunto completo 0-clash de mesa escultural + N cadeiras estofadas agrupadas em Grupo_Mesa e Grupo_Cadeira_1..N!\n"
        "- steelWarehouse(spanX?, lengthY?, eaveH?, bayCount?, naves?, trussStyle?, hEave?, riseH?, colW?, includeFoundations?, includeGutters?, includeBracing?, gableFlatTruss?, colorMode?, prefix?) -> GALPÃO METÁLICO multi-módulo (Chapa Metálica sheet.flange nas calhas, frame.member channel nas terças U, frame.member rect_tube nas vigas de beiral, sólidos multi-loop c/ clipping nas tesouras/pilares, fundações e contraventamentos em X)!\n"
        "- steelTruss(xCenter?, yPos?, spanX?, zBase?, hEave?, riseH?, trussStyle?, panelsPerHalf?, chordH?, chordY?, webW?, webY?, colorMode?, prefix?) -> treliça metálica em 9 topologias ('tesoura_quebrada'|'duas_aguas_pratt_beiral'|'duas_aguas_howe_beiral'|'duas_aguas_triangular_pratt'|'duas_aguas_triangular_howe'|'uma_agua_pratt'|'uma_agua_howe'|'plana_warren'|'plana_pratt').\n"
        "- steelLatticeColumn(xCol?, yCol?, zBot?, zTop?, colW?, chordX?, chordY?, webY?, panelPitch?, colorMode?, prefix?) -> pilar metálico treliçado com chapa de base.\n"
        "- steelGutter(kind='lateral'|'central', xPos, zBot, yStart, yEnd, thick=2, flipX=false, color?, name?) -> calha dobrada REAL via módulo Chapa Metálica (sheet.flange type='contour').\n"
        "- surfaceLoftThicken(sections, thickness, bodyName, hexColor, metallic?, roughness?) -> SUPERFÍCIE CLASSE-A REAL (seções abertas sketch.spline.fit_point -> surface.loft -> surface.thicken -> remove tmp). Para painéis simétricos +Y/-Y, espelhe Y E inverta a ordem das seções no lado -Y!\n"
        "- surfaceRevolveThicken(plane, pts2d, axis, angleDeg, thickness, bodyName, hexColor, metallic?, roughness?) -> calotas/lentes/carenagens de revolução via surface.revolve + surface.thicken!\n"
        "- classicOffroad4x4(carL?, carW?, wheelbase?, tireD?, liftMm?, roofStyle='aberto'|'santo_antonio'|'capota_rigida', bodyColor?, interiorColor?, trimColor?, chromeColor?, prefix?) -> 4x4 clássico (Scout 800A Moab) multi-módulo: carroceria/capô/laterais/lentes/calotas em Superfície Classe-A, parachoques/tampa em Chapa Metálica, chassi escada em frame.member, interior em couro e 4 rodas A/T!\n"
        "- sweepTubeSpline(pathPlane, pts2d, profPlane, radius, bodyName, color?, metallic?, roughness?) -> mangueira/tubo curvo real via sketch.spline.fit_point + sketch.circle.center + solid.sweep!\n"
        "- argbFanUnit(center, axis='X'|'Y'|'Z', size=120, thick=24, frameColor?, ringColor?, bladeColor?, prefix?) -> ventoinha gamer 120/140mm em 3 sólidos fechados (quadro chanfrado c/ 4 furos + anel RGB + rotor 7 pás) 0-clash!\n"
        "- gamingPcCase(caseL=465, caseW=295, caseH=535, caseStyle='aquario'|'mini_cubo'|'torre_atx', includeHardware=true, fanCount=10, radiatorSize=360, glassOpacity=0.22, explodedGap=0, bodyColor?, accentColor?, rgbColor?, interiorColor?, prefix?) -> GABINETE GAMER multi-módulo (Chapa Metálica sheet.flange/bead + recortes I/O/PCIe/grommets/ventilação, Vidro Temperado transparente opacity<1 sem pbr, Water Cooler AIO 360/240 com mangueiras curvas solid.sweep, até 10 fans ARGB, LCD+3 knobs, ATX/mATX, RTX triple-fan, PSU e vista explodida)!\n"
        "- nestedGroup(groupName, bodies, parentId?) -> ÁRVORE HIERÁRQUICA REAL no Navegador (browser.group { parent }, até 8 níveis — crie o pai com items: [] e aninhe subgrupos filhos!).\n"
        "- cmd('parameters.add', { name, expression, unit: ''|'mm', comment, favorite: true }) -> cria parâmetros de usuário vivos em Parâmetros do Navegador!\n"
        "- hexcelSquareCornerExtrusion(cornerPos, uDir, vDir, extrudeLen, pocketU=24.8, pocketV=24.8, wall=3.0, lip=20.0, color?, bodyName?) -> extrusão de canto quadrado duplo-bolsão real Hexcel LTU 018 (p. 6, polígono fechado de 14 vértices).\n"
        "- hexcelHSectionExtrusion(xCenter, y0, y1, zWeb, panelThick=24.8, wall=3.0, pocketDepth=19.0, color?, bodyName?) -> perfil H real Hexcel LTU 018 (p. 5) para emendas estruturais de painéis sanduíche.\n"
        "- hexcelTJointExtrusion(xCenter, y0, y1, zBase, dirZ=1|-1, panelThick=20.8, wall=3.0, flangeW=8.0, pocketH=20.0, color?, bodyName?) -> junta T com abas (_| |_, p. 7) para ancoragem de divisórias.\n"
        "- hexcelUEdgeClosure(origin, uDir, vDir, extrudeLen, panelThick=24.8, wall=2.6, legDepth=18.0, color?, bodyName?) -> fechamento de borda em U (p. 8).\n"
        "- atlasCasterWheelAssembly(wx, wy, wheelD=66, prefix?) -> rodízio giratório ATLAS completo em Z=0.0 (pneu oco, cubo, 2 pernas de garfo furadas Ø11.8, ponte, torre de giro, placa com 4 parafusos, eixo e porcas).\n"
        "- pottedHoneycombInsert(xOuterFace, wy, wz, coreDepth=18, prefix='Ins') -> inserto colado REAL Shur-Lok SL600 / NAS1834 (Ø17.2/Ø10.2 mm) + cavidade Ø28 mm + epóxi EA 9309.2 (Ø26.8/Ø18.0 mm) + furo pele externa Ø18 mm + parafuso escareado MS24693 (Ø9.6 mm) seguindo a regra Hexcel LTU 018 (cisalhamento nas duas peles + folga de fundo >= 1.0 mm).\n"
        "- hexcelVerticalRearTJoint(xCenter, yWallFace, z0, z1, panelThick=20.8, wall=3.0, flangeW=8.0, pocketD=20.0, color?, bodyName?) -> junta T vertical traseira unindo divisórias ao painel de fundo.\n"
        "- interiorCornerLTrim(origin, uDir, vDir, extrudeLen, leg=11.0, wall=2.2, color?, bodyName?) -> cantoneira interna L selando encontros de painéis.\n"
        "- lShapedEndCap(origin, uDir, vDir, thick=2.6, outer=50.8, arm=30.8, color?, bodyName?) -> tampa L fechando cortes vazados das extrusões de canto.\n"
        "- paintBatchStart() / paintBatchFlush() -> agrupa chamadas appearance.assign por material (zero perda geométrica, ~40s mais rápido em montagens com 500+ sólidos!).\n"
        "- aircraftGalley(trolleyCount=4, coffeeMakerCount=3, ovenCount=1, galleyStyle='reto'|'fuselagem_curva'|'aberto_manutencao', includeSink=true, pullOutTrolley=4, openDoor=true, galleyD=860, galleyH=2080, panelColor='#D69A24', frameColor='#D8DEE6', deckColor='#B8C2CC', latchColor='#D62828', prefix='Galley') -> GALLEY AERONÁUTICA ATA-25/38 v6 (794 sólidos fechados, 14 parâmetros vivos!) com alturas funcionais aeronavegáveis (trolleys 1056 mm, cafeteiras ARINC 440 mm, fornos 436 mm), travas primárias 46/48/52 mm com engate positivo (e giradas 90° destravadas no trolley puxado e porta aberta!), 3 trims U frontais, canto quadrado superior traseiro + 4 tampas L + 2 tampas de nicho + emendas/rodapé traseiros + suportes de teto, juntas T verticais traseiras e cantoneiras L internas (zero frestas!), rodízios giratórios completos + freios duplos vermelho/verde, 14 insertos NAS1834 em Nomex 48 mm, dobradiças 3-gomos/2-abas, plumbing real ATA-38 e paint batching!\n"
        "- sheet.* extras SolidCraft 0.72.1: sheet.hem, sheet.bead (depth <= width/3), sheet.jog, sheet.corner_join, sheet.flat_pattern (além de sheet.manage_rules/flange/convert/recognize/unfold/export_dxf/export_bend_table).\n"
        "- MATRIZ DE ESCOLHA DO MÓDULO ADEQUADO (OBRIGATÓRIA — combine livremente quantos módulos do SolidCraft precisar no mesmo projeto!):\n"
        "  * Chapa Metálica (sheet.manage_rules + sheet.flange type='base'|'edge'|'contour', sheet.bead/hem/jog/convert/unfold) -> chapas dobradas, calhas, rufos, gabinetes, suportes em L dobrados, carenagens de chapa.\n"
        "  * Superfície (surface.extrude/revolve/loft/patch/stitch/thicken) -> capôs de carro, para-lamas, fuselagens, cascos, reservatórios e carenagens orgânicas.\n"
        "  * Soldagem & Perfis (frame.member kind='rect_tube'|'round_tube'|'channel'|'angle'|'i_beam' + frame.trim/gusset/plate + weld.create) -> terças U, vigas, pórticos, mesas tubulares 45°, serralheria.\n"
        "  * Modelo / Sólidos (solid.box/extrude/revolve/loft/sweep/fillet/chamfer/hole/gear.insert) -> peças usinadas, eixos, engrenagens, móveis escultóricos, fundações e montagens multi-corpo.\n"
        "  * Montar (browser.group/component.create/joint.create) & Plugins WASM (plugin.run) -> organização em grupos editáveis, juntas e peças normalizadas.\n"
        "- TÉCNICA CURVA COMPOSTA (use para shapes, carenagens, pranchas, apoios): extrude o perfil lateral suave em uprightXZ e intercepte (solid.combine operation='intersect') com a extrusão vertical da planta em XY (ex.: sketch.slot.center_point).\n"
        "- paint(bodies: string[], hexColor: string, metallic?: 0..1, roughness?: 0.05..1, opacity?: 0.05..1) -> ATENÇÃO: para vidro transparente (opacity < 1), OMITA pbr (kernel exige opacity=1 com pbr); para PBR opaco mantenha roughness >= 0.045!\n"
        "- safeJoin(target: string, tools: string[])\n"
        "- Também existem cmd('solid.hole', { body, position:[x,y,z], direction:[dx,dy,dz], diameter, depth? }), cmd('solid.move', { bodies:[name], axis:[x,y,z], angle, origin:[x,y,z], translate?:[dx,dy,dz] }), cmd('gear.insert', { module, teeth, face_width, bore_diameter, name }), cmd('solid.coil', { diameter, turns, height, section_diameter }).\n"
        "REGRAS OBRIGATÓRIAS:\n"
        "1. Sistema de coordenadas: X = frente/comprimento, Y = largura lateral (simétrico em torno de Y=0), Z = altura para cima (chão em Z=0).\n"
        "2. Modele com RIQUEZA DE DETALHES (8 a 40 subpeças nomeadas em português, proporções reais em mm, todas conectadas sem partes flutuando, com cores PBR realistas via paint() e agrupadas com groupBodies()).\n"
        "3. Para QUALQUER quadro/frame/mesa de metalon ou corte 45° (meia-esquadria), USE SEMPRE miterRectFrame(...) ou miterTubeTable(...) — nunca aproxime quinas com barras retas sobrepostas ou com vão!\n"
        "4. Se o usuário pedir tubo oco, vazado, metalon ou espessura de parede (ex: 1.5 mm), USE SEMPRE hollowTube(...) ou hollowRectTube(...) em vez de tube() maciço.\n"
        "5. ANTI-CLASH: ao conectar tubo filho em coluna/travessa pai, termine o tubo filho na face externa (descontando raio/meia-largura) e/ou chame copeTube(filho, [pai]) para zerar interferências B-Rep.\n"
        "6. NUNCA chame cmd('view.tool.zoom', ...) (o enquadramento view.home já é automático) e NUNCA chame cmd('solid.delete', ...) (o comando real é 'solid.remove'!).\n"
        "7. Para mesas com cadeiras, USE tableWithChairs(...) (simétricas para dentro com encosto 45°) ou miterTubeTable(...) + metalChair(cx, cy, rotDeg, ..., profileKind) — rotDeg=0 para lado +Y (olhando -Y) e rotDeg=180 para lado -Y (olhando +Y). NUNCA monte cadeiras parciais ou com tubos de encosto soltos! E para estruturas 30°/45°/60°, use structFrame/uprightXZ/addGusset/addBasePlate/addFilletWeld.\n"
        "8. NUNCA use o operador `**` (use `Math.pow(a, b)`), NUNCA use `Math.random()`, `Date`, `fs` ou `fetch`.\n"
        "9. Prefira corpos separados bem nomeados + paint() em vez de solid.combine arriscado (se combinar, use safeJoin()).\n"
        "10. Cada `body_name` DEVE ser único (sem acentos especiais ou espaços, ex: 'Chassis_Base', 'Roda_DE')."
        + ctx_block
        + cad_ctx_block
        + lessons_block
        + web_block
        + skill_block
    )


def _run_surgical_edit_with_llm(
    prompt: str,
    project_name: str,
    export_formats: list[str],
    target_bodies: list[str] | None = None,
    force_headless: bool = False,
    input_file: Path | None = None,
    use_web_reference: bool = False,
) -> dict[str, Any]:
    """Lê cena/seleção viva, sintetiza APENAS a edição cirúrgica e executa com checkpoint/rollback (ZERO file.new!)."""
    design_ctx = eng.get_live_design_context(
        target_bodies=target_bodies,
        input_file=input_file,
        force_headless=force_headless,
    )
    if design_ctx.get("body_count", 0) == 0:
        return {"ok": False, "slug": project_name, "template": "surgical_edit", "error": "Nenhum sólido aberto no SolidCraft para edição cirúrgica.", "files": {}, "measure": {}}
    web_ref = _fetch_engineering_reference(prompt) if use_web_reference else ""
    sys_msg = _build_surgical_edit_prompt(design_ctx, prompt, web_ref=web_ref)
    user_msg = (
        f"Pedido de edição cirúrgica: {prompt}\n"
        "Altere APENAS o(s) item(ns)/grupo(s) alvo mantendo todo o restante do modelo intacto. "
        "Retorne APENAS o código TypeScript."
    )
    last_res: dict[str, Any] = {"ok": False, "slug": project_name, "template": "surgical_edit", "error": "Nenhum LLM disponível.", "files": {}, "measure": {}}
    last_code = ""
    for attempt in range(1, 4):
        code, engine_used = _call_llm_for_script(sys_msg, user_msg)
        if not code:
            last_res["error"] = f"Falha ao gerar script cirúrgico ({engine_used})."
            break
        code, fixes = _sanitize_ts_code(code, is_surgical=True)
        cad_telemetry.record_sanitizer_fixes(fixes)
        last_code = code
        full_src = eng.SOLIDCRAFT_TS_TOOLKIT + "\n// === SURGICAL EDIT ===\n" + code
        res = eng.run_surgical_edit_script(
            source_code=full_src,
            project_name=project_name,
            export_formats=export_formats,
            also_copy_to_cadcraft=True,
            force_headless=force_headless,
            input_file=input_file,
            original_prompt=prompt,
            check_interference=True,
        )
        res["attempts"] = attempt
        res["engine"] = engine_used
        if not res.get("ok") and res.get("error"):
            tr_err, user_ln = _translate_ts_error_line(str(res.get("error") or ""))
            res["error"] = tr_err
            if user_ln is not None:
                res["user_code_line"] = user_ln
        last_res = res
        inter = res.get("interference") or {}
        if res.get("ok") and (int(inter.get("count") or 0) == 0 or attempt >= 3):
            break
        if attempt < 3:
            if res.get("ok"):
                pairs = ", ".join((inter.get("pairs") or [])[:8])
                user_msg = (
                    f"Sua edição cirúrgica gerou interferência: {pairs}.\nCódigo:\n```ts\n{last_code[:9000]}\n```\n"
                    "Corrija usando trimTubeToFace/copeTube ou deslocamento exato sem apagar outros corpos."
                )
            else:
                user_msg = (
                    f"Sua edição cirúrgica #{attempt} falhou (checkpoint restaurado com segurança): {res.get('error')}\n"
                    f"Código:\n```ts\n{last_code[:9000]}\n```\n"
                    "NÃO use import/export/require nem viewport. Corrija e retorne APENAS o código TypeScript cirúrgico."
                )
    return last_res


def _generate_and_run_ai_script(
    prompt: str,
    project_name: str,
    export_formats: list[str],
    force_headless: bool,
    keep_existing: bool,
    previous_code: str = "",
    previous_prompt: str = "",
    is_modify: bool = False,
    use_web_reference: bool = False,
) -> dict:
    """Gera e executa script 3D com até 2 tentativas rápidas, checagem inspect.interference e auto-aprendizado Obsidian."""
    scene_ctx = eng.get_live_scene_summary() if (keep_existing and not is_modify) else ""
    auto_web = use_web_reference or bool(re.search(r"\b(refer[eê]ncia|norma|iso\s*\d+|abnt|din\s*\d+|ergonom\w*|medidas?\s+reais|padr[aã]o\s+real|pesquis\w*)\b", (prompt or "").lower()))
    web_ref = _fetch_engineering_reference(prompt) if auto_web else ""
    sys_msg = _build_ai_script_system_prompt(scene_ctx=scene_ctx, user_prompt=prompt, web_ref=web_ref)
    if is_modify and previous_code:
        user_msg = (
            f"MODIFIQUE o modelo 3D SolidCraft existente abaixo atendendo ao pedido.\n"
            f"Descrição original: {previous_prompt or project_name}\n"
            f"Modificações solicitadas: {prompt}\n\n"
            f"Código atual:\n```ts\n{previous_code[:12000]}\n```\n\n"
            "Mantenha toda a estrutura boa do modelo, aplique as alterações (use hollowTube/hollowRectTube para tubos ocos "
            "e copeTube/offsets nas faces externas para zerar interferências) e devolva APENAS o código TypeScript completo."
        )
    else:
        user_msg = f"Modele com alta fidelidade 3D no SolidCraft: {prompt}"

    last_code = ""
    last_res: dict[str, Any] = {"ok": False, "error": "Nenhum LLM disponível (Ollama offline e Gemini sem resposta)."}
    best_res: dict[str, Any] | None = None
    errors_seen: list[str] = []
    clashes_seen: list[str] = []

    for attempt in range(1, 4):
        code, engine_used = _call_llm_for_script(sys_msg, user_msg)
        if not code:
            last_res["error"] = f"Falha ao gerar script 3D ({engine_used})."
            errors_seen.append(last_res["error"])
            break
        code, fixes = _sanitize_ts_code(code, is_surgical=False)
        cad_telemetry.record_sanitizer_fixes(fixes)
        last_code = code
        full_src = eng.SOLIDCRAFT_TS_TOOLKIT + "\n// === USER MODEL ===\n" + code
        res = eng.run_script_and_export(
            source_code=full_src,
            project_name=project_name,
            export_formats=export_formats,
            also_copy_to_cadcraft=True,
            force_headless=force_headless,
            keep_existing=keep_existing,
            original_prompt=(f"{previous_prompt} | MOD: {prompt}" if (is_modify and previous_prompt) else prompt),
            template_label=f"ai_script({engine_used})",
            check_interference=True,
        )
        res["attempts"] = attempt
        res["engine"] = engine_used
        inter = res.get("interference") or {}
        clash_count = int(inter.get("count") or 0)
        clash_pairs = list(inter.get("pairs") or [])

        if res.get("ok"):
            best_res = res
            if clash_count == 0 or attempt >= 3:
                break
            clashes_seen.extend(clash_pairs or [f"{clash_count} interferência(s) B-Rep detectada(s)"])
            user_msg = (
                f"O modelo '{project_name}' compilou, mas `inspect.interference` detectou {clash_count} interferência(s) entre tubos/peças:\n"
                + "\n".join(f"- {cp}" for cp in clash_pairs[:10])
                + f"\n\nCódigo atual:\n```ts\n{last_code[:12000]}\n```\n\n"
                "Corrija as colisões ajustando os comprimentos para encerrar nas faces externas e/ou aplicando `copeTube(filho, [pai])`. "
                "Devolva APENAS o código TypeScript completo e funcional."
            )
            continue

        raw_err = str(res.get("error") or res.get("raw_script") or "erro de execução")
        tr_err, user_ln = _translate_ts_error_line(raw_err)
        res["error"] = tr_err
        if user_ln is not None:
            res["user_code_line"] = user_ln
        last_res = res
        errors_seen.append(tr_err[:260])
        if attempt >= 3:
            break
        user_msg = (
            f"Pedido original: {prompt}\n\n"
            f"Sua tentativa #{attempt} falhou no SolidCraft com o erro:\n{tr_err}\n\n"
            f"Código que falhou:\n```ts\n{last_code[:12000]}\n```\n\n"
            "NÃO use import/export/require nem viewport. Corrija o erro e devolva APENAS o código TypeScript completo e funcional usando as funções do toolkit."
        )

    final_res = best_res if best_res is not None else last_res
    final_inter = final_res.get("interference") or {}
    final_clashes = int(final_inter.get("count") or 0)
    should_log = bool(errors_seen or clashes_seen or final_clashes > 0 or (is_modify and final_res.get("ok")))
    if should_log:
        all_errs = list(errors_seen)
        if clashes_seen and not all_errs:
            all_errs.extend(clashes_seen[:6])
        if final_clashes > 0:
            all_errs.extend([f"Interferência residual: {p}" for p in (final_inter.get("pairs") or [f"{final_clashes} par(es)"])[:4]])
        derived_rules: list[str] = []
        if any("view.tool.zoom" in e for e in all_errs):
            derived_rules.append("Nunca use cmd('view.tool.zoom', ...); o engine aplica view.home automaticamente.")
        if clashes_seen or final_clashes > 0:
            derived_rules.append(
                f"No modelo '{final_res.get('slug', project_name)}', aplique copeTube(filho, [pai]) ou encerre tubos nas faces externas para evitar interferências."
            )
        if is_modify and any(k in prompt.lower() for k in ("oco", "vazado", "parede", "metalon", "1.5", "espessura")):
            derived_rules.append("Use hollowTube() ou hollowRectTube() ao modificar estruturas tubulares com espessura de parede definida.")
        sol_txt = (
            f"Modelo '{final_res.get('slug', project_name)}' concluído em {final_res.get('attempts', 1)} tentativa(s) "
            f"com {final_clashes} interferência(s) B-Rep final(is)."
            if final_res.get("ok")
            else f"Falha final após {final_res.get('attempts', 1)} tentativa(s): {str(final_res.get('error', ''))[:200]}"
        )
        obs_res = _log_obsidian_cad_learning(
            title=f"{'Modificação' if is_modify else 'Modelagem'} {final_res.get('slug', project_name)}",
            summary=(prompt or previous_prompt)[:280],
            errors=all_errs[:8],
            solution=sol_txt,
            rules=derived_rules,
        )
        if obs_res and obs_res.get("ok"):
            final_res["obsidian_logged"] = True
            final_res["obsidian_path"] = obs_res.get("path", "")

    if final_res.get("ok"):
        try:
            from jarvis_core import cad_context
            bodies_now = [str(b.get("name") or "") for b in ((final_res.get("measure") or {}).get("bodies") or [])]
            cad_context.record_project_event(
                "solidcraft",
                final_res.get("slug", project_name),
                "modify" if is_modify else "ai_model",
                (prompt or previous_prompt)[:240],
                bodies=bodies_now,
            )
        except Exception:
            pass

    return final_res


def _format_build_result(res: dict) -> str:
    files_str = ", ".join(f"{k.upper()} ({v['bytes']} B)" for k, v in res.get("files", {}).items())
    bodies = res.get("measure", {}).get("bodies", [])
    vol_txt = ""
    if bodies:
        total_vol = sum(float(b.get("volume_mm3") or 0.0) for b in bodies)
        total_faces = sum(int(b.get("faces") or 0) for b in bodies)
        mins = [float("inf")] * 3
        maxs = [float("-inf")] * 3
        for b in bodies:
            bb = b.get("bbox", {})
            bmin, bmax = bb.get("min"), bb.get("max")
            if isinstance(bmin, list) and isinstance(bmax, list) and len(bmin) == 3 and len(bmax) == 3:
                for i in range(3):
                    mins[i] = min(mins[i], float(bmin[i]))
                    maxs[i] = max(maxs[i], float(bmax[i]))
        if mins[0] < float("inf"):
            dx = round(maxs[0] - mins[0], 2)
            dy = round(maxs[1] - mins[1], 2)
            dz = round(maxs[2] - mins[2], 2)
            if len(bodies) == 1:
                b0 = bodies[0]
                vol_txt = f"\nSólido '{b0.get('name', 'Body1')}': {total_vol:.1f} mm³ | {total_faces} faces | Dimensões {dx}×{dy}×{dz} mm"
            else:
                sample = ", ".join(str(b.get("name", "?")) for b in bodies[:8])
                more = f" (+{len(bodies) - 8} peças)" if len(bodies) > 8 else ""
                vol_txt = (
                    f"\nConjunto 3D com {len(bodies)} sólidos ({total_faces} faces | {total_vol:.0f} mm³) "
                    f"| Dimensões totais {dx}×{dy}×{dz} mm\nPeças: {sample}{more}"
                )

    mode = "AO VIVO (porta 7878)" if res.get("live_mode") else "HEADLESS B-Rep"
    inter = res.get("interference") or {}
    inter_txt = ""
    if inter.get("checked"):
        cnt = int(inter.get("count") or 0)
        if cnt == 0:
            inter_txt = "\nInterferências B-Rep: 0 ✅ (sem colisão entre peças)"
        else:
            sample_p = ", ".join((inter.get("pairs") or [])[:4])
            inter_txt = f"\nInterferências B-Rep: ⚠️ {cnt} par(es)" + (f" ({sample_p})" if sample_p else "")
    notes_txt = ""
    if res.get("notes"):
        notes_txt = "\nNotas: " + " | ".join(str(x) for x in res["notes"][:4])
    obs_txt = f"\n🧠 Aprendizado salvo no Obsidian: {res.get('obsidian_path')}" if res.get("obsidian_logged") else ""
    if not res.get("ok"):
        err = res.get("error") or res.get("raw_batch") or res.get("raw_script") or "falha desconhecida"
        return f"SolidCraft 3D [{mode}] — Não foi possível concluir '{res.get('slug', 'modelo')}': {err[:480]}{notes_txt}{obs_txt}"
    return (
        f"SolidCraft 3D [{mode}] — '{res.get('slug')}' ({res.get('template')}) gerado com sucesso!{vol_txt}{inter_txt}{notes_txt}{obs_txt}\n"
        f"Arquivos salvos em {eng.SOLIDCRAFT_PROJECTS}: {files_str or 'nenhum'}"
    )


def _normalize_batch_steps(raw_steps: list[Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Normalizes batch items: accepts {id, params} dicts OR CLI strings like 'solid.cylinder {\"d\":1200}'."""
    norm: list[dict[str, Any]] = []
    errors: list[str] = []
    _plugin_ns = ("woodwork.", "metalcraft.", "gridfinity.", "techsquid", "lattice.", "mould", "solidcraft-")
    for idx, step in enumerate(raw_steps, 1):
        if isinstance(step, dict):
            cid = str(step.get("id") or step.get("command") or "").strip()
            prm = step.get("params") if isinstance(step.get("params"), dict) else {}
            if not cid:
                errors.append(f"Passo {idx}: objeto sem 'id'.")
                continue
            if cid.lower().startswith(_plugin_ns):
                errors.append(f"Passo {idx} ('{cid}'): plugins WASM não rodam em 'batch'; use action='run_plugin' ou 'ai_model'.")
                continue
            norm.append({"id": cid, "params": prm})
            continue
        if isinstance(step, str):
            s = step.strip()
            m = re.match(r"^([A-Za-z0-9_.\-]+)(?:\s+(\{[\s\S]*\}))?$", s)
            if not m:
                errors.append(f"Passo {idx} inválido: '{s[:80]}'. Use objetos {{\"id\": \"solid.box\", \"params\": {{...}}}}.")
                continue
            cid = m.group(1).strip()
            if cid.lower().startswith(_plugin_ns):
                errors.append(f"Passo {idx} ('{cid}'): plugins WASM não rodam em 'batch'; use action='run_plugin' ou 'ai_model'.")
                continue
            prm_raw = json.loads(m.group(2)) if m.group(2) else {}
            if not isinstance(prm_raw, dict):
                prm_raw = {}
            prm = dict(prm_raw)
            if cid == "solid.cylinder":
                if "d" in prm and "diameter" not in prm:
                    prm["diameter"] = prm.pop("d")
                if "h" in prm and "height" not in prm:
                    prm["height"] = prm.pop("h")
                if any(k in prm for k in ("x", "y", "z")) and "base" not in prm:
                    prm["base"] = [float(prm.pop("x", 0.0)), float(prm.pop("y", 0.0)), float(prm.pop("z", 0.0))]
            elif cid == "solid.box":
                if "w" in prm and "length" not in prm:
                    prm["length"] = prm.pop("w")
                if "d" in prm and "width" not in prm:
                    prm["width"] = prm.pop("d")
                if "h" in prm and "height" not in prm:
                    prm["height"] = prm.pop("h")
                if any(k in prm for k in ("x", "y", "z")) and "center" not in prm:
                    cx, cy, cz = float(prm.pop("x", 0.0)), float(prm.pop("y", 0.0)), float(prm.pop("z", 0.0))
                    prm["center"] = [cx, cy, cz]
            norm.append({"id": cid, "params": prm})
            continue
        errors.append(f"Passo {idx}: tipo não suportado ({type(step).__name__}).")
    return norm, errors


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    raw_act = str(p.get("action") or "status").strip().lower()
    if raw_act in ("new_drawing", "create", "draw", "model", "redesign"):
        act = "ai_model" if str(p.get("prompt") or "").strip() else "clear"
    elif raw_act in ("fit_all", "zoom_extents", "home", "reset_view"):
        act = "command"
        p = {**p, "command_id": "view.home"}
    else:
        act = raw_act
    headless = bool(p.get("headless", False))
    keep_existing = bool(p.get("keep_existing", False))
    source = str(p.get("_source") or "jarvis")
    if act == "telemetry":
        lim = max(1, min(50, int(p.get("limit") or 12)))
        out = cad_telemetry.format_telemetry_report(limit=lim)
        if player:
            try:
                player.show_content("📡 SOLIDCRAFT — TELEMETRIA CAD", out)
            except Exception:
                pass
        return out

    with cad_telemetry.start_trace(
        software="solidcraft",
        action=act,
        prompt=str(p.get("prompt") or ""),
        params=p,
        source=source,
        keep_existing=keep_existing,
        persist=True,
    ) as tr:
        tr.set_meta(version=eng.get_version(), live_port=(None if headless else eng.detect_live_port()))
        return _run_traced(p, act, headless, keep_existing, player, session_memory, tr)


def _run_traced(
    p: dict,
    act: str,
    headless: bool,
    keep_existing: bool,
    player,
    session_memory,
    tr: cad_telemetry.CadTrace,
) -> str:
    raw_params = p.get("params_json") if p.get("params_json") not in (None, "") else p.get("arguments_json")

    if act == "status":
        st = eng.get_status()
        live_txt = f"ONLINE (porta {st['live_port']})" if st["live_running"] else "STANDBY (headless pronto)"
        last_txt = f"{st['last_part']} ({st['last_template']})" if st.get("last_part") else "nenhuma"
        plug_names = ", ".join(f"{x['id']} v{x['version']}" for x in st.get("wasm_plugins", [])) or "nenhum"
        addons_st = st["addons"]
        summary = (
            f"SolidCraft v{st['version']} — {'INSTALADO' if st['installed'] else 'NÃO ENCONTRADO'}\n"
            f"Conexão MCP: {live_txt}\n"
            f"Plugins WASM ({st.get('wasm_plugin_count', 0)}): {plug_names}\n"
            f"Skills SolidCraft: {st.get('skills_count', 0)} integradas em ECC_Curated/skills\n"
            f"Addons: perf={'OK' if addons_st['perf'] else '—'} | rover={'OK' if addons_st['rover_showcase'] else '—'} | "
            f"main_ref={'OK' if addons_st['main_ref'] else '—'} | modeling_agent={'OK' if addons_st.get('modeling_agent') else '—'} | "
            f"fusion={'OK' if addons_st.get('fusion_migrator') else '—'} | blum_hafele={'OK' if addons_st.get('cabinet_vendor_cad') else '—'}\n"
            f"Última peça modelada: {last_txt}\n"
            f"Pasta de projetos: {st['projects_dir']}\n"
            f"Arquivos recentes: {', '.join(st['recent_files'][:6]) or 'nenhum ainda'}"
        )
        if player:
            try:
                player.show_content("🧊 SOLIDCRAFT 3D CAD", summary)
            except Exception:
                pass
        tr.finish(ok=True)
        return summary

    if act == "list_plugins":
        # Prefer FS scan when enriching entries with params
        fs_map = {x["id"]: x for x in eng._scan_installed_plugins_fs()}
        plugs = eng.list_installed_plugins(force_headless=headless)
        if not plugs:
            return "Nenhum plugin WASM instalado no SolidCraft."
        lines = []
        for pl in plugs:
            pid = pl.get("id", "?")
            ver = pl.get("version", "")
            fs_info = fs_map.get(pid) or {}
            ep = fs_info.get("entry_params") or {}
            raw_ents = pl.get("entries") or fs_info.get("entries") or []
            ent_parts = []
            for en in raw_ents:
                ps = ep.get(en) or []
                ent_parts.append(f"{en}({', '.join(ps[:5])})" if ps else str(en))
            lines.append(f"- {pid} v{ver} ({pl.get('name', pid)}) -> [{'; '.join(ent_parts)}]")
        out = f"Plugins WASM instalados no SolidCraft ({len(plugs)}):\n" + "\n".join(lines)
        if player:
            try:
                player.show_content("🧩 SOLIDCRAFT PLUGINS WASM", out)
            except Exception:
                pass
        return out

    if act == "search_catalog":
        q = str(p.get("prompt") or p.get("command_id") or "").strip()
        res = eng.search_addons_catalog(q, limit=12)
        parts = [f"Catálogo SolidCraft para '{q or 'todos'}':"]
        if res["modeling_agent_catalog"]:
            parts.append("Modeling-Agent Library:\n" + "\n".join(res["modeling_agent_catalog"]))
        if res["vendor_cad_files"]:
            parts.append("Ferragens Blum/Häfele/ABI (CabinetForSolidcraft):\n" + "\n".join(f"- {x}" for x in res["vendor_cad_files"]))
        if not res["modeling_agent_catalog"] and not res["vendor_cad_files"]:
            parts.append("Nenhum resultado encontrado para este filtro.")
        return "\n\n".join(parts)

    if act == "run_plugin":
        pid = str(p.get("plugin_id") or "").strip()
        ent = str(p.get("entry") or "").strip()
        if not pid:
            installed = ", ".join(x["id"] for x in eng._scan_installed_plugins_fs())
            return f"Informe 'plugin_id' ({installed}) e 'entry' (use action='list_plugins' para ver todos)."
        params = _parse_json(raw_params, {})
        fmts = [x.strip() for x in str(p.get("export_formats") or "step,stl").split(",") if x.strip()]
        res = eng.run_installed_plugin(
            plugin_id=pid,
            entry=ent,
            params=params,
            project_name=p.get("project_name"),
            export_formats=fmts,
            also_copy_to_cadcraft=True,
            force_headless=headless,
            keep_existing=keep_existing,
        )
        tr.set_route("wasm_plugin", f"{pid}.{ent}", params if isinstance(params, dict) else {})
        tr.apply_build_result(res)
        msg = _format_build_result(res)
        if player:
            try:
                player.show_content(f"🧩 SOLIDCRAFT PLUGIN: {pid}.{ent}", msg)
            except Exception:
                pass
        return msg

    if act == "open_showcase":
        target = str(p.get("prompt") or p.get("file_path") or "rover").strip()
        res = eng.open_showcase(target, force_headless=headless)
        if not res.get("ok"):
            return f"Erro ao abrir showcase: {res.get('error')}"
        bodies = (res.get("measure") or {}).get("bodies") or []
        mode = "AO VIVO (porta 7878)" if res.get("live_mode") else "HEADLESS B-Rep"
        return f"Showcase aberto no SolidCraft [{mode}]: {res['file']} ({len(bodies)} sólidos carregados)."

    if act == "benchmark":
        fp = str(p.get("file_path") or "").strip()
        res = eng.benchmark_design(fp)
        if not res.get("ok"):
            return f"Erro no benchmark: {res.get('error') or res.get('stderr', '')[:300]}"
        return f"Benchmark SolidCraft ({Path(res['file']).name}): {res['elapsed_ms']} ms\n{res['stdout'][:900]}"

    if act == "launch":
        msg = eng.launch_app()
        tr.set_meta(live_port=eng.detect_live_port())
        tr.finish(ok=("porta" in msg.lower() or "7878" in msg or "pronto" in msg.lower() or "aberto" in msg.lower()))
        try:
            from jarvis_core import cad_context
            cad_context.activate_software("solidcraft", project_name=str(p.get("project_name") or ""), launch=False)
        except Exception:
            pass
        return msg

    if act == "get_selection":
        sel = eng.get_live_selection(force_headless=headless)
        if not sel.get("live"):
            return sel.get("message") or "SolidCraft não está aberto ao vivo."
        lines = [f"Seleção ao vivo no SolidCraft (porta {sel.get('port')}): {sel.get('count', 0)} item(ns)."]
        if sel.get("bodies"):
            lines.append("Corpos: " + ", ".join(sel["bodies"]))
        if sel.get("faces"):
            lines.append(f"Faces selecionadas: {len(sel['faces'])}")
        if sel.get("edges"):
            lines.append(f"Arestas selecionadas: {len(sel['edges'])}")
        out = "\n".join(lines)
        if player:
            try:
                player.show_content("🎯 SOLIDCRAFT — SELEÇÃO AO VIVO", out)
            except Exception:
                pass
        return out

    if act in ("edit_selected", "edit_group"):
        prompt = str(p.get("prompt") or "").strip()
        if not prompt:
            return "Descreva exatamente qual ajuste cirúrgico deseja fazer no item/grupo selecionado."
        fmts = [x.strip() for x in str(p.get("export_formats") or "step,stl").split(",") if x.strip()]
        raw_tb = str(p.get("target_bodies") or p.get("group_name") or "").strip()
        t_list = [x.strip() for x in raw_tb.split(",") if x.strip()] if raw_tb else None
        in_file = Path(p["file_path"]) if p.get("file_path") else None
        if in_file and not in_file.is_absolute():
            in_file = eng.SOLIDCRAFT_PROJECTS / in_file
        last = eng.load_last_state()
        proj_slug = str(p.get("project_name") or last.get("slug") or (in_file.stem if in_file else "edicao_cirurgica"))
        res = _run_surgical_edit_with_llm(
            prompt=prompt,
            project_name=proj_slug,
            export_formats=fmts,
            target_bodies=t_list,
            force_headless=bool(in_file and in_file.is_file()) or headless,
            input_file=in_file,
            use_web_reference=bool(p.get("use_web_reference", False)),
        )
        tr.set_route("surgical_edit", str(t_list or "selection"))
        tr.apply_build_result(res)
        msg = _format_build_result(res)
        if res.get("diff"):
            d = res["diff"]
            msg += f"\nEdição cirúrgica: {d['kept']} mantido(s), {len(d['added'])} adicionado(s), {len(d['removed'])} removido(s) (sem recriar o modelo)."
        if res.get("rolled_back"):
            msg += "\n↩️ Checkpoint restaurado automaticamente (modelo original preservado intacto)."
        if player:
            try:
                player.show_content("✂️ SOLIDCRAFT — EDIÇÃO CIRÚRGICA", msg)
            except Exception:
                pass
        return msg

    if act == "research_and_design":
        return run({**p, "action": "ai_model", "use_web_reference": True}, player=player, session_memory=session_memory)

    if act == "close":
        msg = eng.close_app()
        tr.finish(ok=True)
        return msg

    if act == "clear":
        if not bool(p.get("force", False)):
            try:
                from jarvis_core import antigravity_jobs as _agy_jm
                _cur_job = _agy_jm.get_job_status()
                if _cur_job.get("status") == "running" and _cur_job.get("domain") == "solidcraft":
                    msg_block = (
                        "O Antigravity está modelando ao vivo no SolidCraft agora — não limpei a cena para não apagar "
                        "a construção em andamento. Chame antigravity_agent(action='stop') primeiro se quiser cancelar."
                    )
                    tr.finish(ok=False, error_stage="command_error", error_message=msg_block)
                    return msg_block
            except Exception:
                pass
        name = str(p.get("project_name") or "NovoProjeto").strip()
        res = eng.run_mcp([("call_command", {"id": "file.new", "params": {"name": name}})], force_headless=headless)
        tr.finish(ok=not bool(res[0].get("is_error")))
        return f"Cena do SolidCraft limpa (novo documento '{name}'). {res[0]['text'][:200]}"

    if act == "ui_fallback":
        target = str(p.get("ui_target") or "").strip()
        msg = eng.ui_automation_fallback(target, action="click" if target else "inspect")
        tr.finish(ok=not msg.startswith(("Fallback UI Automation indisponível", "Erro ao executar")))
        return msg

    if act == "find_commands":
        q = str(p.get("prompt") or p.get("command_id") or "solid").strip()
        res = eng.run_mcp([("find_commands", {"query": q})], force_headless=True)
        out = res[0]["text"][:1600]
        if player:
            try:
                player.show_content(f"🧊 SOLIDCRAFT COMANDOS: {q}", out)
            except Exception:
                pass
        return f"Comandos SolidCraft para '{q}':\n{out}"

    if act == "build_part":
        template = str(p.get("template") or "plate_holes").strip()
        params = _parse_json(raw_params, {})
        fmts = [x.strip() for x in str(p.get("export_formats") or "step,stl").split(",") if x.strip()]
        res = eng.build_and_export(
            template=template,
            params=params,
            project_name=p.get("project_name"),
            export_formats=fmts,
            also_copy_to_cadcraft=True,
            force_headless=headless,
            keep_existing=keep_existing,
            original_prompt=str(p.get("prompt") or ""),
        )
        msg = _format_build_result(res)
        if player:
            try:
                player.show_content("🧊 SOLIDCRAFT — PEÇA 3D", msg)
            except Exception:
                pass
        return msg

    if act == "modify":
        last = eng.load_last_state()
        prompt = str(p.get("prompt") or "").strip()
        fmts = [x.strip() for x in str(p.get("export_formats") or "step,stl").split(",") if x.strip()]
        # PRIORITY 1: If SolidCraft is open LIVE with selection OR bodies in scene + targeted edit phrasing -> SURGICAL EDIT (never wipe the scene!)
        if (not headless) and eng.detect_live_port():
            sel_live = eng.get_live_selection(force_headless=False)
            is_targeted = bool(re.search(
                r"\b(selecionad\w*|esses?\s+dois|essas?\s+duas|somente|apenas|s[oó]\s+(?:esse|essa|o|a)|"
                r"tubo|corte|cortar|encost\w*|[aâ]ngulo|30|45|60|furo\w*\s+(?:na|no|de)\s+(?:horizontal|vertical|extremidad\w*)|"
                r"grupo|perna|p[eé]|encosto|aba|face)\b",
                prompt.lower(),
            ))
            if sel_live.get("count", 0) > 0 or is_targeted:
                return run({**p, "action": "edit_selected"}, player=player, session_memory=session_memory)

        if not last or not last.get("template"):
            return "Ainda não há uma peça anterior registrada no SolidCraft. Crie uma peça primeiro com ai_model ou build_part."
        last_tmpl = str(last.get("template") or "").strip()
        last_tmpl_low = last_tmpl.lower()
        has_script = bool(last.get("script_code"))

        # Surgical edits on existing .sc file when user asks for targeted change even in headless
        last_sc = ((last.get("files") or {}).get("sc") or {}).get("path")
        if last_sc and Path(last_sc).is_file() and re.search(
            r"\b(somente|apenas|s[oó]\s+|selecionad\w*|corte|encost\w*|furo\w*\s+(?:na|no)\s+(?:horizontal|vertical)|grupo|troque?\s+o\s+tubo)\b",
            prompt.lower(),
        ):
            return run({**p, "action": "edit_selected", "file_path": last_sc}, player=player, session_memory=session_memory)

        # ai_script models (e.g., mesa de supino) MUST edit their script_code, never fall back to bloco_80x60x2!
        if last_tmpl_low.startswith("ai_script") or (has_script and last_tmpl_low not in _PARAMETRIC_TEMPLATES):
            prev_user_code = _extract_user_model_code(str(last.get("script_code") or ""))
            if not prev_user_code:
                return "O modelo anterior não possui script_code salvo para edição direta. Recrie usando ai_model."
            proj_slug = str(p.get("project_name") or last.get("slug") or "modelo_modificado")
            res = _generate_and_run_ai_script(
                prompt=prompt or "Refine o modelo e elimine interferências entre peças",
                project_name=proj_slug,
                export_formats=fmts,
                force_headless=headless,
                keep_existing=False,
                previous_code=prev_user_code,
                previous_prompt=str(last.get("prompt") or ""),
                is_modify=True,
                use_web_reference=bool(p.get("use_web_reference", False)),
            )
            msg = _format_build_result(res)
            if player:
                try:
                    player.show_content("🧊 SOLIDCRAFT — MODELO IA MODIFICADO", msg)
                except Exception:
                    pass
            return msg

        updates = _extract_named_dims(prompt) if prompt else {}
        extra = _parse_json(raw_params, {})
        if isinstance(extra, dict):
            updates.update(extra)
        if not updates and prompt:
            nums = _extract_positional_nums(prompt)
            if nums:
                low = prompt.lower()
                if any(k in low for k in ("diâmetr", "diametr", "gross", "larg")):
                    updates["outer_diameter"] = nums[0]
                elif any(k in low for k in ("furo", "interno", "bore")):
                    updates["bore_diameter"] = nums[0]
                elif any(k in low for k in ("dente",)):
                    updates["teeth"] = int(round(nums[0]))
                elif any(k in low for k in ("módul", "modul")):
                    updates["module"] = nums[0]
                else:
                    updates["length"] = nums[0]
                    updates["height"] = nums[0]
        merged = dict(last.get("params") or {})
        merged.update(updates)
        if "length" in updates and last["template"] in ("cylinder", "cylinder_bore", "bucha"):
            merged["height"] = updates["length"]
        res = eng.build_and_export(
            template=last["template"],
            params=merged,
            project_name=p.get("project_name"),
            export_formats=fmts,
            also_copy_to_cadcraft=True,
            force_headless=headless,
            keep_existing=keep_existing,
            original_prompt=prompt or last.get("prompt", ""),
        )
        msg = _format_build_result(res)
        if player:
            try:
                player.show_content("🧊 SOLIDCRAFT — PEÇA MODIFICADA", msg)
            except Exception:
                pass
        return msg

    if act == "ai_model":
        prompt = str(p.get("prompt") or "").strip()
        if not prompt:
            return "Descreva qual objeto ou peça 3D você quer que eu modele no SolidCraft."
        low = prompt.lower()
        # Guard: never hijack browser/GitHub/web navigation commands into 3D CAD modeling!
        if re.search(
            r"\b(abre\s+a\s+p[aá]gina|abrir\s+a\s+p[aá]gina|github|nova\s+guia|navegador|pesquis[ae]\s+no\s+(?:google|youtube)|reposit[oó]rios)\b",
            low,
        ) and not re.search(
            r"\b(desenh\w*|model\w*|crie\s+um|cria\s+um|fa[çc]a\s+um|ger[ea]\s+um|pe[çc]a|mesa|eixo|engrenagem|molde|parafuso|suporte)\b",
            low,
        ):
            return (
                "Este pedido parece ser de navegação web / abertura de página (ex: GitHub), não de modelagem 3D no SolidCraft. "
                "Use a ferramenta 'browser_control' ou 'open_app'."
            )

        if (
            re.search(r"\b(modifiq\w*|altera|altere|muda|mude|aumenta|aumente|diminu\w*|reduz\w*|ajusta|ajuste)\b", low)
            and re.search(r"\b(anterior|[uú]ltim[oa]|essa pe[çc]a|este eixo|esse eixo|o desenho|o modelo|a bicicleta)\b", low)
            and eng.load_last_state().get("template")
        ):
            return run({**p, "action": "modify"}, player=player, session_memory=session_memory)

        fmts_auto = [x.strip() for x in str(p.get("export_formats") or "step,stl").split(",") if x.strip()]

        # Smart voice routing to installed WASM plugins & Rover showcase!
        if re.search(r"\b(gridfinity)\b", low):
            use_pid = "gridfinity-generator" if "generator" in low else "gridfinity"
            ent = "drawer" if ("gaveta" in low or "drawer" in low) else ("baseplate" if ("base" in low or "placa" in low) else "bin")
            nums = _extract_positional_nums(prompt)
            gp = _parse_json(raw_params, {})
            if not gp and len(nums) >= 2:
                gp = {"width": max(1, int(round(nums[0]))), "depth": max(1, int(round(nums[1])))}
                if len(nums) >= 3 and ent == "bin":
                    gp["height"] = max(2, int(round(nums[2])))
            res = eng.run_installed_plugin(use_pid, ent, gp, p.get("project_name"), fmts_auto, True, headless, keep_existing)
            return _format_build_result(res)

        is_full_kitchen = bool(re.search(r"\b(cozinha\s+completa|pia|fog[aã]o|cooktop|torre\s+quente|microondas|forno)\b", low))
        if not is_full_kitchen and re.search(r"\b(woodwork|arm[aá]rio|gabinete\s+de\s+madeira|gaveteiro|estante\s+de\s+madeira)\b", low):
            is_drawers = bool(re.search(r"\b(gaveta|gavetas|drawer|drawers)\b", low))
            is_worktop = bool(re.search(r"\b(bancada|tampo|worktop)\b", low)) and not re.search(r"\b(arm[aá]rio|cabinet)\b", low)
            is_cutlist = bool(re.search(r"\b(lista\s+de\s+corte|plano\s+de\s+corte|cutlist)\b", low))
            if is_cutlist:
                ent, keep_w = "cutlist", True
            elif is_worktop:
                ent, keep_w = "worktop", True
            elif is_drawers and not re.search(r"\b(arm[aá]rio|cabinet|gaveteiro)\b", low):
                ent, keep_w = "drawers", True
            else:
                ent, keep_w = "cabinet", keep_existing
            wp = _parse_json(raw_params, {})
            res = eng.run_installed_plugin("woodwork", ent, wp, p.get("project_name"), fmts_auto, True, headless, keep_w)
            return _format_build_result(res)

        if re.search(r"\b(techsquid|inserto\s+t[eé]rmico|heat[\s-]*set)\b", low):
            res = eng.run_installed_plugin("techsquid-inserts", "make-insert", _parse_json(raw_params, {}), p.get("project_name"), fmts_auto, True, headless, keep_existing)
            return _format_build_result(res)
        if re.search(r"\b(rolamento|bearing)\b", low) and not re.search(r"\b(bicicleta|bike|carro|drone)\b", low):
            res = eng.run_installed_plugin("techsquid-bearings", "make-bearing", _parse_json(raw_params, {}), p.get("project_name"), fmts_auto, True, headless, keep_existing)
            return _format_build_result(res)
        if re.search(r"\b(v[\s-]*slot|perfil\s+de\s+alum[ií]nio|extrusion)\b", low):
            ent = "make-t-nut" if re.search(r"\b(t[\s-]*nut|porca[\s-]*t)\b", low) else "make-extrusion"
            res = eng.run_installed_plugin("techsquid-extrusions", ent, _parse_json(raw_params, {}), p.get("project_name"), fmts_auto, True, headless, keep_existing)
            return _format_build_result(res)
        if re.search(r"\b(v[\s-]*wheel|roldana\s+v)\b", low):
            res = eng.run_installed_plugin("techsquid-v-wheels", "make-v-wheel", _parse_json(raw_params, {}), p.get("project_name"), fmts_auto, True, headless, keep_existing)
            return _format_build_result(res)
        if re.search(r"\b(porca\s+sextavada|hex\s+nut)\b", low):
            res = eng.run_installed_plugin("techsquid-nuts", "make-nut", _parse_json(raw_params, {}), p.get("project_name"), fmts_auto, True, headless, keep_existing)
            return _format_build_result(res)
        if re.search(r"\b(moldcraft|solidcraft[\s-]*mold|molde\s+de\s+inje[çc][aã]o|molde\s+de\s+silicone|molde\s+de\s+fundi[çc][aã]o)\b", low):
            ent = "injection-mold" if "inje" in low else ("silicone-box" if "caixa" in low and "silicone" in low else ("silicone-mold" if "silicone" in low else "casting-mold"))
            res = eng.run_installed_plugin("solidcraft-mold", ent, _parse_json(raw_params, {}), p.get("project_name"), fmts_auto, True, headless, True)
            return _format_build_result(res)
        if re.search(r"\b(mould[\s-]*maker|molde\s+redondo|molde\s+caixa)\b", low):
            ent = "round-mould" if "redond" in low else ("silicone-mould" if "silicone" in low else "box-mould")
            res = eng.run_installed_plugin("mould-maker", ent, _parse_json(raw_params, {}), p.get("project_name"), fmts_auto, True, headless, True)
            return _format_build_result(res)
        if re.search(r"\b(gyroid|giroide|lattice)\b", low):
            ent = "struts" if "strut" in low else ("honeycomb" if "colmeia" in low or "honeycomb" in low else "gyroid")
            res = eng.run_installed_plugin("lattice", ent, _parse_json(raw_params, {}), p.get("project_name"), fmts_auto, True, headless, True)
            return _format_build_result(res)
        if re.search(r"\b(solidcraft[\s-]*honeycomb|chapa\s+colmeia|perfurar\s+colmeia|honeycomb)\b", low):
            ent = "perforate-plate" if ("perfur" in low or "chapa" in low or "placa" in low) else "generate"
            res = eng.run_installed_plugin("solidcraft-honeycomb", ent, _parse_json(raw_params, {}), p.get("project_name"), fmts_auto, True, headless, ent == "perforate-plate" or keep_existing)
            return _format_build_result(res)

        # MetalCraft v1.0.0 smart voice routing (chapas dobradas 30/45/60/90°, estruturas, solda 3D)
        # Keep multi-object furniture (ex: "mesa com 4 cadeiras") on the AI TypeScript engine (miterTubeTable + metalChair)!
        is_multi_furniture = bool(re.search(r"\b(cadeir\w*|banquet\w*|sofa|sof[aá])\b", low))
        if not is_multi_furniture:
            m_ang = re.search(r"\b(15|20|25|30|35|40|45|50|55|60|65|75|90|120|135)\s*(?:graus|°|deg)\b", low)
            det_ang = float(m_ang.group(1)) if m_ang else 45.0
            mp = _parse_json(raw_params, {})
            if re.search(r"\b(aplicar?\s+solda|cord[aã]o\s+de\s+solda|solda\s+3d|soldar\s+(?:pe[çc]as|faces|na\s+face))\b", low) and not re.search(r"\b(mesa|p[oó]rtico|treli[çc]a|coluna|placa|chapa)\b", low):
                res = eng.run_installed_plugin("metalcraft", "weld-seam", mp, p.get("project_name"), fmts_auto, True, headless, True)
                return _format_build_result(res)
            if re.search(r"\b(perfil\s+dobrad\w*|perfil\s+[ulz]\b|calha\s+dobrad\w*|perfil\s+cartola|hat\s+channel)\b", low):
                if "shape" not in mp:
                    if re.search(r"\b(cartola|hat)\b", low):
                        mp["shape"] = "hat"
                    elif re.search(r"\bperfil\s+z\b", low):
                        mp["shape"] = "Z"
                    elif re.search(r"\bperfil\s+l\b", low):
                        mp["shape"] = "L"
                    elif re.search(r"\btrap[eé]zio\b", low) or abs(det_ang - 60) < 1:
                        mp["shape"] = "trapezoid_60"
                    elif abs(det_ang - 45) < 1 and "bandeja" in low:
                        mp["shape"] = "tray_45"
                    else:
                        mp["shape"] = "U"
                mp.setdefault("bend_angle_deg", det_ang if 25 <= det_ang <= 150 else 90.0)
                res = eng.run_installed_plugin("metalcraft", "sheet-profile", mp, p.get("project_name"), fmts_auto, True, headless, keep_existing)
                return _format_build_result(res)
            if re.search(r"\b(chapa\s+dobrad\w*|bandeja\s+dobrad\w*|dobra\s+(?:de\s+)?chapa|flange\s+(?:30|45|60|90))\b", low):
                if m_ang and not any(k in mp for k in ("front_angle", "back_angle", "left_angle", "right_angle")):
                    mp.update({"front_angle": det_ang, "back_angle": det_ang, "right_angle": 90.0})
                res = eng.run_installed_plugin("metalcraft", "sheet-bend", mp, p.get("project_name"), fmts_auto, True, headless, keep_existing)
                return _format_build_result(res)
            if re.search(r"\b(placa\s+(?:de\s+)?base|baseplate)\b", low) and re.search(r"\b(coluna|m[aã]o[\s-]*francesa|gusset|solda\w*)\b", low):
                res = eng.run_installed_plugin("metalcraft", "baseplate-gussets", mp, p.get("project_name"), fmts_auto, True, headless, keep_existing)
                return _format_build_result(res)
            if re.search(r"\b(treli[çc]a|p[oó]rtico|m[aã]o[\s-]*francesa|estrutura\s+angular|metalcraft)\b", low):
                if "layout" not in mp:
                    if "treli" in low or "triang" in low:
                        mp["layout"] = "triangle_truss"
                    elif "suporte" in low or "mão" in low or "mao" in low:
                        mp["layout"] = "bracket_L_brace"
                    else:
                        mp["layout"] = "portal_frame"
                if m_ang and "cut_angle_deg" not in mp:
                    mp["cut_angle_deg"] = max(15.0, min(75.0, det_ang))
                if "mitre" in low or "esquadria" in low or mp["layout"] == "triangle_truss":
                    mp.setdefault("joint_mode", "mitre")
                elif "face" in low or "topo" in low or "butt" in low:
                    mp.setdefault("joint_mode", "butt")
                res = eng.run_installed_plugin("metalcraft", "angled-brace", mp, p.get("project_name"), fmts_auto, True, headless, keep_existing)
                return _format_build_result(res)
            if re.search(r"\b(corte\s+(?:30|45|60)|cortad[oa]\s+em\s+(?:30|45|60)|chanfro\s+(?:30|45|60))\b", low) and re.search(r"\b(perfil|tubo|barra|metalon)\b", low) and not re.search(r"\b(mesa|quadro|frame)\b", low):
                mp.setdefault("start_angle_deg", max(0.0, min(65.0, det_ang)))
                mp.setdefault("end_angle_deg", max(0.0, min(65.0, det_ang)))
                res = eng.run_installed_plugin("metalcraft", "cut-member", mp, p.get("project_name"), fmts_auto, True, headless, keep_existing)
                return _format_build_result(res)

        if re.search(r"\b(rover|selene)\b", low) and not re.search(r"\b(novo|crie\s+um\s+rover\s+diferente)\b", low):
            res = eng.open_showcase("rover", force_headless=headless)
            if res.get("ok"):
                bodies = (res.get("measure") or {}).get("bodies") or []
                return f"Showcase Rover SELENE carregado no SolidCraft ({len(bodies)} sólidos): {res['file']}"
            return f"Erro ao abrir Rover SELENE: {res.get('error')}"

        template, inferred = _infer_part_from_prompt(prompt, keep_existing=keep_existing)
        extra = _parse_json(raw_params, {})
        if isinstance(extra, dict):
            inferred.update(extra)
        fmts = [x.strip() for x in str(p.get("export_formats") or "step,stl").split(",") if x.strip()]

        # Complex / freeform / incremental 3D modeling via Self-Healing TypeScript AI Engine (NEVER fallback to plate_holes!)
        if template is None:
            proj_slug = p.get("project_name") or eng.safe_slug(prompt[:32], "modelo_ia_3d")
            tr.set_route("ai_script", proj_slug, inferred)
            res = _generate_and_run_ai_script(
                prompt=prompt,
                project_name=proj_slug,
                export_formats=fmts,
                force_headless=headless,
                keep_existing=keep_existing,
                use_web_reference=bool(p.get("use_web_reference", False)),
            )
            tr.apply_build_result(res)
            msg = _format_build_result(res)
            if player:
                try:
                    player.show_content("🧊 SOLIDCRAFT — MODELAGEM IA 3D", msg)
                except Exception:
                    pass
            return msg

        tr.set_route("template", template, inferred)
        res = eng.build_and_export(
            template=template,
            params=inferred,
            project_name=p.get("project_name"),
            export_formats=fmts,
            also_copy_to_cadcraft=True,
            force_headless=headless,
            keep_existing=keep_existing,
            original_prompt=prompt,
        )
        tr.apply_build_result(res)
        msg = _format_build_result(res)
        if player:
            try:
                player.show_content("🧊 SOLIDCRAFT — MODELAGEM 3D", msg)
            except Exception:
                pass
        return msg

    if act == "command":
        raw_cid = str(p.get("command_id") or "").strip()
        if not raw_cid:
            tr.finish(ok=False, error_stage="command_error", error_message="command_id vazio")
            return "Informe 'command_id' (ex: 'solid.box', 'solid.cylinder', 'solid.hole', 'solid.thread', 'gear.insert', 'view.home')."
        _cmd_aliases = {
            "solid.zoom_extents": "view.home",
            "view.zoom_extents": "view.home",
            "view.fit_all": "view.home",
            "zoom_extents": "view.home",
            "fit_all": "view.home",
        }
        cid = _cmd_aliases.get(raw_cid.lower(), raw_cid)
        params = _parse_json(raw_params, {})
        in_file = Path(p["file_path"]) if p.get("file_path") else None
        res = eng.run_mcp([("call_command", {"id": cid, "params": params})], force_headless=headless, input_file=in_file)
        is_err = bool(res[0].get("is_error")) or ("unknown command" in str(res[0].get("text") or "").lower())
        tr.set_route("command", cid, params if isinstance(params, dict) else {})
        if is_err:
            tr.finish(ok=False, error_stage="command_error", error_message=str(res[0].get("text") or "")[:300])
            return f"Erro no comando '{cid}': {res[0]['text'][:1000]}"
        tr.finish(ok=True)
        return f"Comando '{cid}' executado:\n{res[0]['text'][:1200]}"

    if act == "batch":
        parsed = _parse_json(raw_params, [])
        raw_steps = parsed if isinstance(parsed, list) else (parsed.get("steps") or parsed.get("commands") or [])
        if not raw_steps:
            tr.finish(ok=False, error_stage="batch_error", error_message="params_json sem passos")
            return "Informe 'params_json' com a lista de passos {id, params} para o batch SolidCraft (ou use action='ai_model')."
        steps, norm_errs = _normalize_batch_steps(raw_steps)
        if norm_errs and not steps:
            msg_err = "Batch inválido:\n- " + "\n- ".join(norm_errs[:6]) + "\nUse action='ai_model' para modelagem completa ou 'run_plugin' para plugins WASM."
            tr.finish(ok=False, error_stage="batch_error", error_message=msg_err[:360])
            return msg_err
        calls: list[tuple[str, dict]] = []
        if (not headless) and eng.detect_live_port() and not keep_existing:
            calls.append(("call_command", {"id": "file.new", "params": {"name": eng.safe_slug(p.get("project_name") or "batch_solidcraft")}}))
        calls.extend([("batch", {"commands": steps, "report": True}), ("measure", {"summary": True})])
        slug = eng.safe_slug(p.get("project_name") or "batch_solidcraft")
        sc_path = eng.SOLIDCRAFT_PROJECTS / f"{slug}.sc"
        calls.append(("call_command", {"id": "file.save", "params": {"path": str(sc_path)}}))
        res = eng.run_mcp(calls, force_headless=headless)
        batch_res = next((r for r in res if r["tool"] == "batch"), res[0])
        meas = next((r for r in res if r["tool"] == "measure"), res[-1])
        meas_j = meas.get("json") or {}
        body_count = int(meas_j.get("body_count") or len(meas_j.get("bodies") or []))
        bj = batch_res.get("json") or {}
        batch_err = ""
        if batch_res.get("is_error"):
            batch_err = str(batch_res.get("text") or "erro no batch")[:400]
        elif isinstance(bj, dict) and (bj.get("error") or bj.get("ok") is False):
            batch_err = str(bj.get("error") or batch_res.get("text") or "falha no batch")[:400]
        tr.set_route("batch", slug, {"steps": len(steps)})
        if batch_err:
            tr.finish(ok=False, error_stage="batch_error", error_message=batch_err, body_count=body_count)
            return f"Batch SolidCraft FALHOU ({len(steps)} passo(s)): {batch_err}\nUse action='ai_model' com prompt natural para modelagem 3D confiável."
        if body_count == 0 and any(str(s.get("id") or "").startswith(("solid.", "sheet.", "frame.")) for s in steps):
            err_zero = f"Batch executou {len(steps)} passo(s) mas gerou 0 sólidos (body_count=0). Detalhe: {batch_res.get('text', '')[:300]}"
            tr.finish(ok=False, error_stage="geometry_empty", error_message=err_zero, body_count=0)
            return err_zero + "\nDica: prefira action='ai_model' para gerar sólidos 3D completos."
        tr.finish(ok=True, body_count=body_count)
        warn_txt = ("\nAvisos: " + " | ".join(norm_errs[:3])) if norm_errs else ""
        return f"Batch SolidCraft concluído ({len(steps)} passos, {body_count} sólido(s)) e salvo em {sc_path}.{warn_txt}\nMedição: {meas['text'][:600]}"

    if act == "run_script":
        code = str(p.get("script_code") or "").strip()
        if not code:
            tr.finish(ok=False, error_stage="ts_compile", error_message="script_code vazio")
            return "Informe 'script_code' com o script TypeScript paramétrico do SolidCraft."
        code, fixes = _sanitize_ts_code(code, is_surgical=False)
        cad_telemetry.record_sanitizer_fixes(fixes)
        # Auto-inject Geometry Toolkit if user/LLM script uses helper functions without defining them
        if any(fn in code for fn in ("tube(", "torusAt(", "boxAt(", "sphereAt(", "cylAt(", "coneBetween(", "spokedWheel(", "paint(")) and "function tube(" not in code:
            code = eng.SOLIDCRAFT_TS_TOOLKIT + "\n" + code
        fmts = [x.strip() for x in str(p.get("export_formats") or "step,stl").split(",") if x.strip()]
        tr.set_route("run_script", str(p.get("project_name") or "script_solidcraft"))
        res = eng.run_script_and_export(
            source_code=code,
            project_name=p.get("project_name") or "script_solidcraft",
            export_formats=fmts,
            also_copy_to_cadcraft=True,
            force_headless=headless,
            keep_existing=keep_existing,
        )
        if not res.get("ok") and res.get("error"):
            tr_err, user_ln = _translate_ts_error_line(str(res.get("error") or ""))
            res["error"] = tr_err
            if user_ln is not None:
                res["user_code_line"] = user_ln
        tr.apply_build_result(res)
        return _format_build_result(res)

    if act == "array":
        params = _parse_json(raw_params, {})
        kind = str(params.get("type") or "rectangular").strip().lower()
        body = str(params.get("body") or "Body1")
        if kind in ("circular", "polar", "radial"):
            cmd_id = "solid.pattern.circular"
            cmd_p = {
                "bodies": [body],
                "axis": params.get("axis", "Z"),
                "count": int(params.get("count", 6)),
                "angle": float(params.get("angle", 360.0)),
            }
        else:
            cmd_id = "solid.pattern.rectangular"
            cmd_p = {
                "bodies": [body],
                "dir1": params.get("dir1", [1, 0, 0]),
                "count1": int(params.get("count", params.get("count1", 3))),
                "spacing1": float(params.get("spacing", params.get("spacing1", 50.0))),
            }
        in_file = Path(p["file_path"]) if p.get("file_path") else None
        res = eng.run_mcp([("call_command", {"id": cmd_id, "params": cmd_p}), ("measure", {"summary": True})], force_headless=headless, input_file=in_file)
        return f"Padrão ({cmd_id}) aplicado:\n{res[0]['text'][:600]}"

    if act == "export":
        in_raw = str(p.get("file_path") or "").strip()
        in_path = Path(in_raw) if in_raw else None
        if in_path and not in_path.is_absolute():
            in_path = eng.SOLIDCRAFT_PROJECTS / in_path
        fmts = [x.strip().lstrip(".") for x in str(p.get("export_formats") or "step,stl").split(",") if x.strip()]
        slug = eng.safe_slug(p.get("project_name") or (in_path.stem if in_path else "export_solidcraft"))
        calls = []
        outs = []
        for ext in fmts:
            out_p = eng.SOLIDCRAFT_PROJECTS / f"{slug}.{ext}"
            outs.append(out_p)
            calls.append(("call_command", {"id": "file.export", "params": {"path": str(out_p)}}))
        eng.run_mcp(calls, force_headless=bool(in_path and in_path.is_file()) or headless, input_file=in_path)
        done = [f"{o.name} ({o.stat().st_size} B)" for o in outs if o.is_file()]
        return f"Exportação SolidCraft concluída: {', '.join(done) if done else 'nenhum arquivo gerado'}."

    if act == "inspect":
        in_raw = str(p.get("file_path") or "").strip()
        in_path = Path(in_raw) if in_raw else None
        if in_path and not in_path.is_absolute():
            in_path = eng.SOLIDCRAFT_PROJECTS / in_path
        res = eng.run_mcp(
            [("inspect_design", {"measure": True, "sketches": False}), ("measure", {"summary": True})],
            force_headless=bool(in_path and in_path.is_file()) or headless,
            input_file=in_path,
        )
        return f"Inspeção SolidCraft:\n{res[0]['text'][:1000]}\nMedição:\n{res[1]['text'][:600]}"

    return f"Ação SolidCraft desconhecida: {act}"
