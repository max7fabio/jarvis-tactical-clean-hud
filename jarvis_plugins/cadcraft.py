r"""
CADCraft Voice CAD Plugin for JARVIS Local (.\plugins\cadcraft.py)
- Conecta DIRETAMENTE ao aplicativo nativo CADCraft 0.21.0 pela porta 127.0.0.1:7979 (JSON-lines, SEM precisar do OpenCode!)
- Desenha, edita, modifica e executa comandos AutoCAD/scripts AO VIVO na janela do CADCraft 0.21.0 por comando de voz
- Renderiza também em 3D Isométrico ANATOMY (iso-kit.mjs) + Planta 2D Cotada ABNT
- Exporta DXF, DWG, STL, PDF, PNG, SVG e CATScript (pronto para CATIA V5/V6)
- Opera qualquer app CAD/desenho na tela via UI Automation (core.screenview + core.screenact)
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from jarvis_plugins import _cadcraft_engine as eng

PLUGIN = {
    "name": "cadcraft",
    "brief": (
        "CAD por voz conectado AO VIVO ao CADCraft 0.21.0 (porta 7979, sem OpenCode): desenha, edita, "
        "executa comandos AutoCAD/scripts ao vivo na janela do CADCraft, gera 3D Anatomy, DXF/STL/CATScript e opera apps via UI Automation."
    ),
    "tier": "core",
    "description": (
        "Controla diretamente o aplicativo CADCraft 0.21.0 ao vivo pela porta 7979 (sem precisar do OpenCode) "
        "e também cria/modifica projetos paramétricos 2D/3D (flange, engrenagem, chapa furada, suporte, painel elétrico, "
        "planta baixa ou desenho livre por voz), abrindo automaticamente o resultado na janela do CADCraft 0.21.0 + "
        "renderização 3D Isométrica Anatomy + DXF/STL/CATScript para CATIA."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": [
                    "live_cmd",
                    "live_script",
                    "live_new",
                    "live_inspect",
                    "live_save",
                    "new_drawing",
                    "ai_design",
                    "add",
                    "modify",
                    "array",
                    "delete",
                    "undo",
                    "redo",
                    "list",
                    "open_viewer",
                    "export",
                    "launch_cadcraft",
                    "ui_inspect",
                    "ui_click",
                    "ui_draw",
                ],
                "description": (
                    "Ações AO VIVO na janela do CADCraft 0.21.0 (porta 7979, sem OpenCode): "
                    "live_cmd (envia 1 comando estilo AutoCAD ex: 'circle 0,0 50', 'line 0,0 100,0', 'rectang 0,0 120,80', 'undo', 'zoom e'), "
                    "live_script (envia script multi-linha .scr para desenhar direto no CADCraft), "
                    "live_new (cria desenho métrico limpo no CADCraft), live_inspect (lê entidades/camadas do desenho aberto), "
                    "live_save (salva DXF/DWG/SVG/PNG/PDF). "
                    "Ações Paramétricas + 3D Anatomy (sincronizam ao vivo na janela do CADCraft 0.21.0!): "
                    "new_drawing, ai_design, add, modify, array, delete, undo, redo, list, open_viewer, export, launch_cadcraft, "
                    "ui_inspect / ui_click / ui_draw."
                ),
            },
            "command_text": {
                "type": "STRING",
                "description": "Comando de linha (live_cmd) ou script multi-linha AutoCAD (live_script) para executar ao vivo no CADCraft 0.21.0.",
            },
            "save_path": {
                "type": "STRING",
                "description": "Caminho ou nome do arquivo para live_save (ex: 'peca.dxf', 'prancha.pdf', 'vista.png').",
            },
            "project_name": {
                "type": "STRING",
                "description": "Nome do projeto CAD (opcional; se omitido usa o projeto ativo).",
            },
            "template": {
                "type": "STRING",
                "description": (
                    "Template pronto para new_drawing: bicycle (bicicleta completa 2D/3D), wheel (roda raiada), "
                    "drone (quadricóptero 3D), car (carro), rocket (foguete), flange, gear (engrenagem), "
                    "plate_holes (chapa furada), bracket (suporte em L), enclosure (painel elétrico), "
                    "circuit (comando trifásico), shaft (eixo), floorplan (planta baixa), table, chair, shelf, motor ou blank."
                ),
            },
            "prompt": {
                "type": "STRING",
                "description": "Descrição livre completa do desenho técnico ou conjunto complexo 2D/3D desejado (usado em ai_design).",
            },
            "entity_type": {
                "type": "STRING",
                "description": "Tipo da entidade para add: box, cylinder, tube, wheel, cone, sphere, hole, gear, line, dimension.",
            },
            "keep_existing": {
                "type": "BOOLEAN",
                "description": "Se true em ai_design, mantém as entidades já existentes no desenho ativo e adiciona novas peças conectadas.",
            },
            "target": {
                "type": "STRING",
                "description": "ID ou nome da peça/entidade para modify, array, delete ou nome da ferramenta em ui_click.",
            },
            "params_json": {
                "type": "STRING",
                "description": (
                    "Parâmetros geométricos em JSON (ex: '{\"w\":150,\"d\":90,\"h\":12}', '{\"teeth\":20,\"module\":3}', "
                    "'{\"radius\":55,\"bolts\":8}', '{\"dx\":20,\"scale\":1.2}')."
                ),
            },
            "shape": {
                "type": "STRING",
                "description": "Forma para ui_draw na tela: rect, circle, triangle, hexagon, star.",
            },
            "size_px": {
                "type": "INTEGER",
                "description": "Tamanho em pixels para ui_draw (padrão 180).",
            },
            "open_in_cadcraft": {
                "type": "BOOLEAN",
                "description": "Se true (padrão), sincroniza e abre o desenho AO VIVO na janela do CADCraft 0.21.0 (porta 7979).",
            },
            "open_in_browser": {
                "type": "BOOLEAN",
                "description": "Se true, abre também o visualizador interativo Anatomy 3D + 2D no navegador.",
            },
        },
        "required": ["action"],
    },
}


def _parse_params(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        d = json.loads(str(raw))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _open_file_visible(path: Path) -> None:
    try:
        os.startfile(str(path))
    except Exception:
        try:
            subprocess.Popen(["cmd", "/c", "start", "", str(path)])
        except Exception:
            pass


def _parse_dims_from_text(prompt_text: str) -> dict:
    """Extract numeric dimensions including attached units ('30mm', '300mm', 'diâmetro 30', 'comprimento 300', '140x80')."""
    low = (prompt_text or "").lower()
    out: dict = {}

    def _u_mm(val_s: str, unit: str | None) -> float:
        v = float(val_s.replace(",", "."))
        u = (unit or "").strip().lower()
        if u == "cm":
            return round(v * 10.0, 3)
        if u == "m":
            return round(v * 1000.0, 3)
        return round(v, 3)

    m_wd = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:x|×|por)\s*(\d+(?:[.,]\d+)?)\s*(mm|cm|m\b)?", low)
    if m_wd:
        out["w"] = _u_mm(m_wd.group(1), m_wd.group(3))
        out["d"] = _u_mm(m_wd.group(2), m_wd.group(3))
    m_diam = re.search(r"(?:di[aâ]metro\s*(?:externo|de)?|[ø∅])\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*(mm|cm|m\b)?", low)
    if m_diam:
        d_val = _u_mm(m_diam.group(1), m_diam.group(2))
        out["outer_diameter"] = d_val
        out["radius"] = round(d_val / 2.0, 3)
    m_len = re.search(r"(?:comprimento|length)\s*(?:de|=|:)?\s*(\d+(?:[.,]\d+)?)\s*(mm|cm|m\b)?", low)
    if m_len:
        l_val = _u_mm(m_len.group(1), m_len.group(2))
        out["length"] = l_val
        out.setdefault("h", l_val)
    m_h = re.search(r"(?:altura|espessura|h)\s*(?:de|=|:)?\s*(\d+(?:[.,]\d+)?)\s*(mm|cm|m\b)?", low)
    if m_h:
        out["h"] = _u_mm(m_h.group(1), m_h.group(2))
    m_r = re.search(r"(?:raio|radius)\s*(?:de|=|:)?\s*(\d+(?:[.,]\d+)?)\s*(mm|cm|m\b)?", low)
    if m_r:
        out["radius"] = _u_mm(m_r.group(1), m_r.group(2))
    m_mod = re.search(r"m[oó]dulo\s*(?:de|=|:)?\s*(\d+(?:[.,]\d+)?)", low)
    if m_mod:
        out["module"] = float(m_mod.group(1).replace(",", "."))
    m_z = re.search(r"(\d+)\s*dente", low)
    if m_z:
        out["teeth"] = int(m_z.group(1))
    m_f = re.search(r"(\d+)\s*furo", low)
    if m_f:
        out["bolts"] = int(m_f.group(1))
    return out


_API_KEYS_PATH = Path(__file__).resolve().parent.parent / "config" / "api_keys.json"


def _preferred_llm_order() -> tuple[str, str]:
    try:
        if _API_KEYS_PATH.is_file():
            cfg = json.loads(_API_KEYS_PATH.read_text(encoding="utf-8"))
            mode = str((cfg.get("providers") or {}).get("mode") or "pipeline").strip().lower()
            if mode == "gemini" and (cfg.get("gemini_api_key") or "").strip():
                return ("gemini", "ollama")
    except Exception:
        pass
    return ("ollama", "gemini")


def _extract_json_payload(raw_txt: str) -> tuple[list[dict], str | None]:
    """Parse AI JSON array OR {'view_plane': 'xz'|'xy', 'entities': [...]} safely."""
    txt = re.sub(r"<think>[\s\S]*?</think>", "", str(raw_txt or ""), flags=re.I).strip()
    m_blk = re.search(r"```(?:json)?\s*([\s\S]*?)```", txt, flags=re.I)
    if m_blk:
        txt = m_blk.group(1).strip()

    parsed = None
    for pat in (r"\{[\s\S]*\}", r"\[[\s\S]*\]"):
        m = re.search(pat, txt)
        if m:
            try:
                parsed = json.loads(m.group(0))
                break
            except Exception:
                continue

    if isinstance(parsed, dict) and isinstance(parsed.get("entities"), list):
        ents = [e for e in parsed["entities"] if isinstance(e, dict) and e.get("type")]
        vp = str(parsed.get("view_plane") or "").strip().lower()
        return ents, (vp if vp in ("xy", "xz") else None)
    if isinstance(parsed, list):
        ents = [e for e in parsed if isinstance(e, dict) and e.get("type")]
        return ents, None
    return [], None


def _call_cadcraft_llm(schema_hint: str, user_prompt: str) -> tuple[list[dict], str | None, str]:
    """Call Gemini SMART or local Ollama (respecting active mode) to synthesize rich 2D/3D CAD entities."""
    import urllib.request

    order = _preferred_llm_order()
    last_err = ""
    for backend in order:
        if backend == "gemini":
            try:
                from jarvis_core import gemini_client as gemini
                raw = gemini.text(f"{schema_hint}\n\nPEDIDO DO USUÁRIO: {user_prompt}", tier=gemini.SMART, timeout_ms=45_000) or ""
                ents, vp = _extract_json_payload(raw)
                if ents:
                    return ents, vp, "gemini"
                last_err = "Gemini não retornou JSON válido de entidades"
            except Exception as exc:
                last_err = f"gemini: {exc}"

        if backend == "ollama":
            pref_order = ("qwen2.5-coder:14b", "qwen3.5:9b", "qwen3:14b", "gemma4:12b", "qwen3.5:4b", "qwen2.5:3b")
            chosen = None
            try:
                with urllib.request.urlopen("http://127.0.0.1:11434/api/ps", timeout=1.5) as r:
                    names = [m.get("name", "") for m in json.loads(r.read().decode("utf-8")).get("models", [])]
                for pref in pref_order:
                    if pref in names:
                        chosen = pref
                        break
            except Exception:
                chosen = None
            if not chosen:
                try:
                    with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=1.5) as r:
                        tags = [m.get("name", "") for m in json.loads(r.read().decode("utf-8")).get("models", [])]
                    for pref in pref_order:
                        if pref in tags:
                            chosen = pref
                            break
                except Exception:
                    chosen = None
            if chosen:
                try:
                    is_q3 = "qwen3" in chosen.lower()
                    payload = {
                        "model": chosen,
                        "stream": False,
                        "keep_alive": "10m",
                        "options": {"num_ctx": 16384, "temperature": 0.2},
                        "messages": [
                            {"role": "system", "content": schema_hint + ("\n/no_think" if is_q3 else "")},
                            {"role": "user", "content": f"DESENHE ESTE OBJETO EM CAD 2D/3D PARAMÉTRICO: {user_prompt}"},
                        ],
                    }
                    if is_q3:
                        payload["think"] = False
                    req = urllib.request.Request(
                        "http://127.0.0.1:11434/api/chat",
                        data=json.dumps(payload).encode("utf-8"),
                        method="POST",
                        headers={"Content-Type": "application/json"},
                    )
                    with urllib.request.urlopen(req, timeout=75) as r:
                        txt = json.loads(r.read().decode("utf-8")).get("message", {}).get("content", "")
                    ents, vp = _extract_json_payload(txt)
                    if ents:
                        return ents, vp, f"ollama:{chosen}"
                    last_err = f"{chosen} não retornou JSON válido"
                except Exception as exc:
                    last_err = f"ollama({chosen}): {exc}"

    return [], None, last_err


def _infer_view_plane(ents: list[dict], explicit_vp: str | None) -> str:
    if explicit_vp in ("xy", "xz"):
        return explicit_vp
    for e in ents:
        if e.get("type") in ("wheel", "torus", "ring") and str(e.get("axis", "")).upper() == "Y":
            return "xz"
    # Check vertical vs horizontal spread
    zs = []
    ys = []
    for e in ents:
        for zk in ("z", "z1", "z2", "cz"):
            if zk in e and e[zk] is not None:
                zs.append(float(e[zk]))
        for yk in ("y", "y1", "y2", "cy"):
            if yk in e and e[yk] is not None:
                ys.append(float(e[yk]))
    if zs and ys and (max(zs) - min(zs)) > max(60.0, (max(ys) - min(ys)) * 1.4):
        return "xz"
    return "xy"


def _generate_entities_with_ai(
    prompt_text: str,
    keep_existing: bool = False,
    existing_doc: dict | None = None,
) -> tuple[list[dict], str, str]:
    """
    Turn any simple or complex CAD description into real 2D/3D parametric entities.
    Returns: (entities, view_plane, source_label)
    """
    low = (prompt_text or "").lower()
    dims = _parse_dims_from_text(prompt_text)

    m_aro = re.search(r"\baro\s*(\d{2})\b", low)
    if m_aro:
        dims["wheel_diameter"] = round(int(m_aro.group(1)) * 25.4, 1)
    m_raios = re.search(r"(\d+)\s*raios?", low)
    if m_raios:
        dims["spokes"] = int(m_raios.group(1))

    is_incremental = keep_existing or bool(re.search(r"\b(mantendo|adicionar|adicione|acrescent\w*)\b", low))

    if not is_incremental:
        # 1) Complex multi-part assemblies FIRST (never let 'tubo'/'eixo'/'base' hijack a bicycle or car!)
        if re.search(r"\b(bicicleta|bike|mountain\s*bike|mtb|speed|ciclo)\b", low):
            single_part_only = bool(re.search(
                r"^(?:desenh\w*|model\w*|cri\w*|fa[çc]\w*|ger\w*)?\s*(?:um|uma|o|a)?\s*(eixo|parafuso|porca|bucha|engrenagem|coroa|pedal|garfo|guid[aã]o|selim|roda|pneu)\b",
                low.strip(),
            ))
            if not single_part_only:
                return eng.build_template_entities("bicycle", dims), "xz", "template:bicycle"

        if re.search(r"\b(roda\s+de\s+bicicleta|roda\s+raiad|roda\s+com\s+raios|spoked\s+wheel)\b", low) or (
            "roda" in low and any(k in low for k in ("pneu", "aro", "raio", "cubo", "bicicleta"))
        ):
            return eng.build_template_entities("wheel", dims), "xz", "template:wheel"

        if re.search(r"\b(drone|quadric[oó]ptero|quadcopter|vante|uav)\b", low):
            return eng.build_template_entities("drone", dims), "xy", "template:drone"

        if re.search(r"\b(carro|autom[oó]vel|ve[ií]culo\s+esportivo|sedan|coupe)\b", low):
            return eng.build_template_entities("car", dims), "xz", "template:car"

        if re.search(r"\b(foguete|rocket|nave\s+espacial)\b", low):
            return eng.build_template_entities("rocket", dims), "xz", "template:rocket"

        # 2) Direct classic engineering templates (skip if prompt describes a novel complex object!)
        is_freeform_complex = bool(re.search(
            r"\b(rob[oô]|bra[çc]o\s+rob[oó]tico|avi[aã]o|jato|helic[oó]ptero|guindaste|ponte|torre|"
            r"turbina|pist[aã]o|virabrequim|biela|navio|barco|submarino|tanque|moto|motocicleta|"
            r"caminh[aã]o|trem|locomotiva|guitarra|capacete|caneca|garrafa|redutor|bomba|v[aá]lvula|"
            r"morsa|torno|quadro\s+da\s+bicicleta|guid[aã]o|garfo|selim|farol|bagageiro)\b",
            low,
        ))
        direct_templates = [
            (("mesa", "table", "escrivaninha", "bancada"), "table"),
            (("cadeira", "chair", "banqueta"), "chair"),
            (("estante", "prateleira", "shelf", "rack"), "shelf"),
            (("motor elétric", "motor eletric", "motor trifás", "motor trifas"), "motor"),
            (("engrenag", "gear"), "gear"),
            (("flange",), "flange"),
            (("painel elétric", "painel eletric", "quadro elétric", "quadro eletric"), "enclosure"),
            (("comando trifás", "comando trifas", "trifás", "trifas"), "circuit"),
            (("suporte em l", "cantoneira", "bracket"), "bracket"),
            (("planta baixa", "planta de", "galpão", "galpao"), "floorplan"),
            (("eixo escalonado", "eixo de bicicleta", "shaft"), "shaft"),
            (("chapa furada", "placa furada"), "plate_holes"),
        ]
        if not is_freeform_complex:
            for keys, tpl in direct_templates:
                if any(k in low for k in keys):
                    if len(low.split()) <= 16:
                        return eng.build_template_entities(tpl, dims), eng.template_view_plane(tpl), f"template:{tpl}"

    # 3) Universal Rich 2D/3D Complex Object AI Generator (with 2-pass self-repair!)
    existing_ctx = ""
    if is_incremental and existing_doc and existing_doc.get("entities"):
        preview = "\n".join(
            f"- {e.get('name')} ({e.get('type')}): " + ", ".join(
                f"{k}={e[k]}" for k in ("x", "y", "z", "x1", "y1", "z1", "x2", "y2", "z2", "cx", "cy", "cz", "w", "d", "h", "radius") if k in e
            )
            for e in existing_doc["entities"][:24]
        )
        existing_ctx = f"\n\n[ENTIDADES JÁ EXISTENTES NO DESENHO — APENAS ADICIONE AS NOVAS CONECTADAS NAS COORDENADAS]:\n{preview}\n"

    schema_hint = (
        "Você é um Engenheiro CAD 2D/3D Sênior projetando no CADCraft (gera DXF 2D + Anatomy 3D Isométrico + STL 3D).\n"
        "Retorne APENAS um objeto JSON válido (sem markdown nem explicações) no formato:\n"
        '{"view_plane": "xz" ou "xy", "entities": [ ... ]}\n'
        "Use view_plane='xz' para objetos vistos de lado (veículos, máquinas verticais, pontes, torres, foguetes, robôs, guindastes, aviões) "
        "e view_plane='xy' para plantas baixas, chapas, flanges, móveis e drones.\n"
        "Sistema de coordenadas em mm: X = comprimento/frente, Y = largura lateral (simétrico em torno de Y=0), Z = altura (chão em Z=0).\n"
        "Tipos de entidades 3D suportados:\n"
        '- {"name":"chassis","type":"box","x":-100,"y":-40,"z":20,"w":200,"d":80,"h":30,"r":4,"lit":true,"layer":"CONTORNO"}\n'
        '- {"name":"cilindro","type":"cylinder","cx":0,"cy":0,"z":0,"radius":25,"h":80,"axis":"Z","lit":true,"layer":"CONTORNO"}\n'
        '- {"name":"barra_inclinada","type":"tube","x1":0,"y1":0,"z1":20,"x2":120,"y2":0,"z2":140,"radius":8,"lit":true,"layer":"ESTRUTURA"}\n'
        '- {"name":"roda_1","type":"wheel","cx":0,"cy":-50,"cz":40,"radius":32,"tube_radius":8,"axis":"Y","layer":"RODAS"}\n'
        '- {"name":"cone_topo","type":"cone","x1":0,"y1":0,"z1":100,"x2":0,"y2":0,"z2":180,"r1":25,"r2":1,"lit":true,"layer":"CONTORNO"}\n'
        '- {"name":"junta","type":"sphere","cx":0,"cy":0,"cz":50,"radius":14,"lit":true,"layer":"CONTORNO"}\n'
        '- {"name":"furo_1","type":"hole","cx":0,"cy":0,"z":0,"radius":6,"h":12,"layer":"FUROS"}\n'
        '- {"name":"engrenagem","type":"gear","cx":0,"cy":0,"z":0,"teeth":18,"module":3,"h":14}\n'
        '- {"name":"cabo","type":"line","x1":0,"y1":0,"z1":10,"x2":100,"y2":0,"z2":100,"color":"#00FF88","width":1.5,"layer":"ESTRUTURA"}\n'
        '- {"name":"cota_total","type":"dimension","x1":-100,"y1":0,"z1":-30,"x2":100,"y2":0,"z2":-30,"label":"200 mm","layer":"COTAS"}\n'
        "Regras obrigatórias:\n"
        "1. Para objetos complexos use entre 10 e 45 entidades bem nomeadas, conectadas e proporcionais em mm.\n"
        "2. Inclua pelo menos 1 ou 2 entidades 'dimension' com medidas coerentes.\n"
        "3. Retorne SOMENTE JSON puro e válido."
        + existing_ctx
    )

    user_req = prompt_text
    last_err = ""
    for attempt in range(1, 3):
        ents, vp, src = _call_cadcraft_llm(schema_hint, user_req)
        if len(ents) >= (1 if is_incremental else 3):
            return ents, _infer_view_plane(ents, vp), f"ai:{src}"
        last_err = src
        user_req = (
            f"Pedido original: {prompt_text}\n"
            f"Tentativa {attempt} falhou ({src}). Retorne APENAS JSON puro no formato "
            '{"view_plane":"xz","entities":[...]} com pelo menos 8 entidades 3D válidas e conectadas.'
        )

    # Only fall back to known basic templates if the prompt explicitly asked for one of them
    if any(k in low for k in ("suporte",)):
        return eng.build_template_entities("bracket", dims), "xy", "template:bracket"
    if any(k in low for k in ("painel", "quadro", "disjuntor", "contator")):
        return eng.build_template_entities("enclosure", dims), "xy", "template:enclosure"
    if any(k in low for k in ("planta", "oficina", "sala", "quarto")):
        return eng.build_template_entities("floorplan", dims), "xy", "template:floorplan"
    if any(k in low for k in ("eixo", "pino")):
        return eng.build_template_entities("shaft", dims), "xy", "template:shaft"
    if any(k in low for k in ("chapa", "placa", "bloco", "cubo")):
        return eng.build_template_entities("plate_holes", dims), "xy", "template:plate_holes"

    raise RuntimeError(f"Não consegui gerar o desenho complexo via IA ({last_err}). Verifique se Ollama ou Gemini está disponível.")


def _summarize_doc(doc: dict) -> str:
    ents = doc.get("entities", [])
    vp = str(doc.get("view_plane") or "xy").upper()
    lines = [f"PROJETO: {doc.get('title')} (Rev {doc.get('revision', 1)} · {doc.get('units', 'mm')} · Vista {vp} · {len(ents)} entidades)"]
    for e in ents[:18]:
        dims = []
        for k in ("w", "d", "h", "radius", "r", "r1", "z", "z1"):
            if k in e and e[k] is not None:
                dims.append(f"{k}={e[k]}")
        lines.append(f"  [{e.get('id')}] {e.get('name')} ({e.get('type')}) — {', '.join(dims)}")
    if len(ents) > 18:
        lines.append(f"  ... (+{len(ents) - 18} entidades)")
    return "\n".join(lines)


def _sync_live_or_viewer(arts: dict, open_in_cadcraft: bool, open_in_browser: bool) -> str:
    """Push generated DXF live into CADCraft 0.21.0 (port 7979) and/or open Anatomy 3D viewer."""
    synced_live = False
    if open_in_cadcraft:
        res = eng.live_open_dxf_in_cadcraft(arts["dxf"], focus=True)
        synced_live = bool(res.get("ok"))
    if open_in_browser or (not synced_live and open_in_cadcraft):
        _open_file_visible(arts["viewer"])
    if synced_live and open_in_browser:
        return "atualizado AO VIVO na janela do CADCraft 0.21.0 e aberto no visualizador 3D Anatomy"
    if synced_live:
        return "atualizado AO VIVO na janela do CADCraft 0.21.0 (porta 7979) — 3D Anatomy, STL e CATScript salvos"
    return "aberto no visualizador 3D Anatomy (DXF, STL e CATScript salvos)"


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "list").strip().lower()
    proj = p.get("project_name")
    extra = _parse_params(p.get("params_json"))
    open_cad = bool(p.get("open_in_cadcraft", True))
    open_view = bool(p.get("open_in_browser", False))

    try:
        # ── LIVE DIRECT TCP PORT 7979 ACTIONS (CADCraft 0.21.0 — ZERO OPENCODE!) ──
        if action == "launch_cadcraft":
            ok, msg = eng.ensure_cadcraft_live()
            if ok and proj:
                doc = eng.load_doc(proj)
                if doc.get("entities"):
                    eng.live_open_dxf_in_cadcraft(eng.export_dxf(doc), focus=True)
            return msg

        if action == "live_cmd":
            cmd_txt = str(p.get("command_text") or p.get("prompt") or "").strip()
            if not cmd_txt:
                return "Me diga qual comando quer executar na linha de comando do CADCraft (ex: circle 0,0 50)."
            res = eng.live_cmdline(cmd_txt, focus=True)
            if not res.get("ok"):
                return f"Erro ao enviar comando ao CADCraft: {res.get('error')}"
            out_lines = (res.get("result") or {}).get("output") or []
            tail = " | ".join(str(x) for x in out_lines[-3:]) if out_lines else "executado"
            return f"Comando '{cmd_txt}' executado AO VIVO no CADCraft 0.21.0 ({tail})."

        if action == "live_script":
            scr = str(p.get("command_text") or p.get("prompt") or "").strip()
            if not scr:
                return "Me informe o script ou instruções de desenho para rodar no CADCraft."
            res = eng.live_script(scr, zoom_fit=True, focus=True)
            if not res.get("ok"):
                return f"Erro ao executar script no CADCraft: {res.get('error')}"
            return "Script desenhado AO VIVO na janela do CADCraft 0.21.0 com zoom ajustado!"

        if action == "live_new":
            res = eng.live_new_metric()
            if not res.get("ok"):
                return f"Erro ao criar novo desenho no CADCraft: {res.get('error')}"
            return "Novo desenho métrico (mm) criado AO VIVO na janela do CADCraft 0.21.0!"

        if action == "live_inspect":
            res = eng.live_inspect()
            if not res.get("ok"):
                return f"Não consegui inspecionar o CADCraft: {res.get('error')}"
            r = res.get("result") or {}
            summary = json.dumps(r, indent=2, ensure_ascii=False)[:3500]
            if player:
                player.show_content("CADCRAFT 0.21.0 — AO VIVO (PORTA 7979)", summary)
            ent_cnt = len(r.get("entities") or []) if isinstance(r.get("entities"), list) else r.get("entityCount", r.get("counts", ""))
            return f"Inspecionei o desenho aberto no CADCraft 0.21.0 ao vivo ({ent_cnt} entidades). Detalhes na tela!"

        if action == "live_save":
            sp = str(p.get("save_path") or f"cadcraft_{int(os.getpid()) % 999}.dxf").strip()
            res = eng.live_save(sp)
            if not res.get("ok"):
                return f"Erro ao salvar no CADCraft: {res.get('error')}"
            return f"Desenho do CADCraft salvo com sucesso em {res.get('path')}!"

        # ── UI AUTOMATION ACTIONS (Opção 1: screenview.py + screenact.py) ──
        if action == "ui_inspect":
            info = eng.uia_inspect_cad_app()
            ctrls = ", ".join(c["name"] for c in info.get("controls_preview", [])[:12]) or "nenhum rótulo visível"
            if player:
                player.show_content(
                    f"CADCRAFT UIA — {info['app']}",
                    f"App: {info['app']} (fonte: {info['source']})\n"
                    f"Elementos: {info['total_elements']}\n"
                    f"Canvas detectado: {info['canvas_rect']}\n\nControles:\n" +
                    "\n".join(f"- [{c['role']}] {c['name']}" for c in info.get("controls_preview", [])),
                )
            return f"Inspecionei {info['app']} via UI Automation: encontrei {info['total_elements']} controles, incluindo {ctrls}."

        if action == "ui_click":
            return eng.uia_click_tool(str(p.get("target") or ""))

        if action == "ui_draw":
            return eng.uia_draw_shape_on_canvas(
                shape=str(p.get("shape") or "rect"),
                size_px=int(p.get("size_px") or 180),
                sides=int(extra.get("sides") or 6),
            )

        # ── PARAMETRIC CAD + ANATOMY 3D + LIVE SYNC TO CADCRAFT 0.21.0 ────
        if action == "new_drawing":
            template = str(p.get("template") or "plate_holes").strip().lower()
            name = proj or f"{template}_{int(os.getpid()) % 900 + 100}"
            doc = eng.load_doc(name)
            doc["entities"] = eng.build_template_entities(template, extra)
            doc["view_plane"] = eng.template_view_plane(template)
            doc["title"] = f"{name.replace('_', ' ').upper()} ({template.upper()})"
            doc["history"] = []
            doc["redo_stack"] = []
            doc["revision"] = 1
            eng.save_doc(doc)
            arts = eng.render_interactive_viewer(doc)
            where = _sync_live_or_viewer(arts, open_cad, open_view)
            if player:
                player.show_content(f"CADCRAFT: {doc['title']}", _summarize_doc(doc))
            return f"Desenho '{doc['name']}' criado com template {template} ({len(doc['entities'])} entidades · vista {doc['view_plane'].upper()}) e {where}!"

        if action == "ai_design":
            prompt_txt = str(p.get("prompt") or "").strip()
            if not prompt_txt:
                return "Me descreva o desenho técnico ou peça que você quer criar."
            keep_existing = bool(p.get("keep_existing", False))
            if keep_existing:
                doc = eng.load_doc(proj)
            else:
                name = proj or re.sub(r"[^a-zA-Z0-9]+", "_", prompt_txt[:28]).strip("_") or "desenho_ia"
                doc = eng.load_doc(name)
            raw_ents, vp, src_lbl = _generate_entities_with_ai(
                prompt_txt,
                keep_existing=keep_existing,
                existing_doc=doc if keep_existing else None,
            )
            if not keep_existing:
                doc["entities"] = []
                doc["title"] = prompt_txt[:48].upper()
                doc["view_plane"] = vp
                eng.save_doc(doc)
            for re_ent in raw_ents:
                eng.add_entity(doc, re_ent)
            arts = eng.render_interactive_viewer(doc)
            where = _sync_live_or_viewer(arts, open_cad, open_view)
            if player:
                player.show_content(f"CADCRAFT IA: {doc['title']}", _summarize_doc(doc))
            return (
                f"Desenho '{doc['name']}' ({src_lbl}, vista {doc.get('view_plane', 'xy').upper()}) "
                f"gerado com {len(doc['entities'])} entidades e {where}!"
            )

        doc = eng.load_doc(proj)

        if action == "add":
            ent_data = dict(extra)
            if p.get("entity_type"):
                ent_data["type"] = str(p["entity_type"])
            if p.get("target"):
                ent_data.setdefault("name", str(p["target"]))
            ent = eng.add_entity(doc, ent_data)
            arts = eng.render_interactive_viewer(doc)
            where = _sync_live_or_viewer(arts, open_cad, open_view)
            if player:
                player.show_content(f"CADCRAFT: {doc['title']}", _summarize_doc(doc))
            return f"Adicionei '{ent['name']}' ({ent['type']}) em '{doc['name']}' — {where}!"

        if action == "modify":
            target = str(p.get("target") or "")
            ent = eng.modify_entity(doc, target, extra)
            if not ent:
                avail = ", ".join(f"{e.get('id')}:{e.get('name')}" for e in doc.get("entities", [])[:12])
                return (
                    f"Não encontrei a peça '{target}' no desenho '{doc['name']}'. "
                    f"Entidades disponíveis: {avail or 'nenhuma'}."
                )
            arts = eng.render_interactive_viewer(doc)
            where = _sync_live_or_viewer(arts, open_cad, open_view)
            if player:
                player.show_content(f"CADCRAFT: {doc['title']}", _summarize_doc(doc))
            return f"Modifiquei '{ent['name']}' em '{doc['name']}' (Rev {doc['revision']}) — {where}!"

        if action == "array":
            target = str(p.get("target") or "")
            kind = str(extra.get("kind") or "polar").lower()
            count = int(extra.get("count") or 6)
            radius = float(extra.get("radius") or 38.0)
            dx = float(extra.get("dx") or 25.0)
            dy = float(extra.get("dy") or 0.0)
            created = eng.create_array(doc, target, kind=kind, count=count, radius=radius, dx=dx, dy=dy)
            if not created:
                return f"Não encontrei a entidade '{target}' para criar a matriz."
            arts = eng.render_interactive_viewer(doc)
            where = _sync_live_or_viewer(arts, open_cad, open_view)
            return f"Criei matriz {kind} com {len(created) + 1} cópias de '{target}' — {where}!"

        if action == "delete":
            target = str(p.get("target") or "")
            removed = eng.delete_entity(doc, target)
            if not removed:
                return f"Não encontrei '{target}' para remover."
            arts = eng.render_interactive_viewer(doc)
            where = _sync_live_or_viewer(arts, open_cad, open_view)
            return f"Removi '{removed['name']}' de '{doc['name']}' — {where}!"

        if action == "undo":
            if eng.is_cadcraft_live() and not doc.get("history"):
                eng.live_cmdline("undo", focus=True)
                return "Enviei UNDO ao vivo para o CADCraft 0.21.0!"
            if not eng.undo_doc(doc):
                return "Não há mais ações para desfazer neste desenho."
            arts = eng.render_interactive_viewer(doc)
            where = _sync_live_or_viewer(arts, open_cad, open_view)
            return f"Desfiz a última alteração em '{doc['name']}' ({len(doc['entities'])} entidades) — {where}."

        if action == "redo":
            if not eng.redo_doc(doc):
                return "Não há mais ações para refazer."
            arts = eng.render_interactive_viewer(doc)
            where = _sync_live_or_viewer(arts, open_cad, open_view)
            return f"Refiz a alteração em '{doc['name']}' — {where}."

        if action == "list":
            summary = _summarize_doc(doc)
            projects = sorted(pp.stem.replace(".cad", "") for pp in eng.PROJECTS_DIR.glob("*.cad.json"))
            live_st = "CONECTADO (porta 7979)" if eng.is_cadcraft_live() else "fechado (abre automático ao desenhar)"
            full = f"CADCraft 0.21.0: {live_st}\n\n" + summary + ("\n\nPROJETOS SALVOS: " + ", ".join(projects) if projects else "")
            if player:
                player.show_content(f"CADCRAFT: {doc['title']}", full)
            return full

        if action in ("open_viewer", "export"):
            # If user passed template or prompt together with export, create it first instead of exporting a stale project
            if action == "export" and (p.get("template") or p.get("prompt")):
                if p.get("template"):
                    tmpl = str(p["template"]).strip().lower()
                    name = proj or f"{tmpl}_{int(os.getpid()) % 900 + 100}"
                    doc = eng.load_doc(name)
                    doc["entities"] = eng.build_template_entities(tmpl, extra)
                    doc["title"] = f"{name.replace('_', ' ').upper()} ({tmpl.upper()})"
                    eng.save_doc(doc)
                elif p.get("prompt"):
                    prompt_txt = str(p["prompt"]).strip()
                    name = proj or re.sub(r"[^a-zA-Z0-9]+", "_", prompt_txt[:28]).strip("_") or "desenho_ia"
                    doc = eng.load_doc(name)
                    raw_ents, vp, _src = _generate_entities_with_ai(prompt_txt)
                    doc["entities"] = []
                    doc["title"] = prompt_txt[:48].upper()
                    doc["view_plane"] = vp
                    eng.save_doc(doc)
                    for re_ent in raw_ents:
                        eng.add_entity(doc, re_ent)
            arts = eng.render_interactive_viewer(doc)
            if action == "open_viewer":
                _open_file_visible(arts["viewer"])
            elif open_cad and eng.is_cadcraft_live():
                eng.live_open_dxf_in_cadcraft(arts["dxf"], focus=True)
            return (
                f"Projeto '{doc['name']}' exportado em G:\\Ollama Local\\CADCraft_Projects: "
                f"Anatomy 3D SVG, Planta 2D, {arts['dxf'].name} (CATIA/AutoCAD/CADCraft), {arts['stl'].name} (3D) e {arts['catscript'].name} (macro CATIA V5)."
            )

        return f"Ação '{action}' não reconhecida no CADCraft."
    except Exception as exc:
        return f"Erro no CADCraft: {exc}"
