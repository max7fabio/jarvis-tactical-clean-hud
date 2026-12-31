r"""
CATIA V5 Senior Automation Engine for JARVIS Local
(.\plugins\_catia_engine.py)

Capabilities:
- Connects live to CATIA V5 via COM (`CATIA.Application` using pywin32).
- Reads `ActiveDocument.Selection`, `Part.Bodies`, `Part.HybridBodies` (Geometrical Sets),
  `Part.Parameters` and `Product.Products` (assemblies) for SURGICAL edits without rebuilding.
- Scans user macros in `D:\01_Trabalho\CATIA\Macros` (incl. `CATIA_Painel_Hub`,
  `CATIA_Wire_Exporter`, `Macros_Catia_Testar`).
- Generates executable `.CATScript` and VBA `.bas` macros for:
  * Part Design (solids, multi-axis holes via `AddNewHoleFromPoint` + reference face)
  * Generative Shape Design (GSD surfaces in HybridBodies + `AddNewThickSurface`)
  * Generative Sheetmetal Design (walls, flanges, bends, unfold)
  * Assembly Design (CATProduct, constraints, subassemblies)
  * Drafting 2D (views, dimensions, PartList)
- Executes macros live via `CATIA.SystemService.ExecuteScript(...)` when connected,
  or saves ready-to-run files in `D:\01_Trabalho\CATIA\Macros\JARVIS_Generated`
  (fallback `G:\Ollama Local\CATIA_Projects`).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from jarvis_core import config as _jcfg

_env_catia = os.environ.get("JARVIS_CATIA_MACROS_DIR", "").strip()
CATIA_MACROS_ROOT = Path(_env_catia) if _env_catia else Path(r"D:\01_Trabalho\CATIA\Macros")
_PRIMARY_OUT = CATIA_MACROS_ROOT / "JARVIS_Generated"
_LEGACY_FALLBACK = Path(r"G:\Ollama Local\CATIA_Projects")
_FALLBACK_OUT = _LEGACY_FALLBACK if _LEGACY_FALLBACK.parent.is_dir() else (_jcfg.USER_DATA_DIR / "projects" / "CATIA_Projects")
OLLAMA_BASE = "http://127.0.0.1:11434"
_API_KEYS_PATH = Path(__file__).resolve().parent.parent / "config" / "api_keys.json"


def get_output_dir() -> Path:
    try:
        if CATIA_MACROS_ROOT.parent.exists():
            _PRIMARY_OUT.mkdir(parents=True, exist_ok=True)
            return _PRIMARY_OUT
    except Exception:
        pass
    _FALLBACK_OUT.mkdir(parents=True, exist_ok=True)
    return _FALLBACK_OUT


def safe_slug(name: str, default: str = "catia_macro") -> str:
    s = re.sub(r"[^A-Za-z0-9_\-]+", "_", (name or "").strip()).strip("_")
    return s[:54] or default


def _co_init():
    try:
        import pythoncom
        pythoncom.CoInitialize()
    except Exception:
        pass


def connect_catia(try_dispatch: bool = False) -> tuple[Any | None, dict[str, Any]]:
    """Attempts COM connection to running CATIA V5 (never blocks if CATIA is absent)."""
    _co_init()
    try:
        import win32com.client
    except Exception as exc:
        return None, {"connected": False, "error": f"pywin32 indisponível: {exc}"}

    app = None
    try:
        app = win32com.client.GetActiveObject("CATIA.Application")
    except Exception as exc_active:
        if not try_dispatch:
            return None, {"connected": False, "error": f"CATIA V5 não está aberto em sessão COM ativa ({exc_active})."}
        try:
            app = win32com.client.Dispatch("CATIA.Application")
            app.Visible = True
        except Exception as exc_disp:
            return None, {"connected": False, "error": f"CATIA V5 COM não registrado/disponível: {exc_disp}"}

    info: dict[str, Any] = {
        "connected": True,
        "active_workbench": "",
        "active_doc_name": "",
        "active_doc_type": "",
        "active_doc_path": "",
        "doc_count": 0,
    }
    try:
        info["active_workbench"] = str(app.GetWorkbenchId() or "")
    except Exception:
        pass
    try:
        info["doc_count"] = int(app.Documents.Count)
        if info["doc_count"] > 0:
            doc = app.ActiveDocument
            info["active_doc_name"] = str(getattr(doc, "Name", "") or "")
            info["active_doc_path"] = str(getattr(doc, "FullName", "") or "")
            cls_name = type(doc).__name__
            if hasattr(doc, "Part"):
                info["active_doc_type"] = "PartDocument"
            elif hasattr(doc, "Product"):
                info["active_doc_type"] = "ProductDocument"
            elif hasattr(doc, "Sheets"):
                info["active_doc_type"] = "DrawingDocument"
            else:
                info["active_doc_type"] = cls_name
    except Exception:
        pass
    return app, info


def launch_or_connect() -> dict[str, Any]:
    app, info = connect_catia(try_dispatch=False)
    if app is not None:
        return {"ok": True, "connected": True, "message": f"Conectado ao CATIA V5 aberto (Doc: {info.get('active_doc_name') or 'nenhum'})."}
    # Try launching CNEXT if registered via COM Dispatch
    app2, info2 = connect_catia(try_dispatch=True)
    if app2 is not None:
        return {"ok": True, "connected": True, "message": "CATIA V5 iniciado e conectado via COM."}
    # Fallback: open macros folder if CATIA binary is not installed on this OS image
    out_dir = get_output_dir()
    return {
        "ok": True,
        "connected": False,
        "message": (
            f"CATIA V5 não está aberto/registrado nesta máquina ({info2.get('error', '')}). "
            f"Modo offline ativo: macros .CATScript/.bas serão salvas em {out_dir} (prontas para executar no CATIA V5)."
        ),
    }


def scan_user_macros(limit: int = 60) -> list[dict[str, str]]:
    """Scans D:\\01_Trabalho\\CATIA\\Macros for user macros (.CATScript, .catvbs, .catvba, .bas, .cls)."""
    out: list[dict[str, str]] = []
    if not CATIA_MACROS_ROOT.is_dir():
        return out
    valid_exts = {".catscript", ".catvbs", ".catvba", ".bas"}
    seen: set[str] = set()
    try:
        for p in sorted(CATIA_MACROS_ROOT.rglob("*")):
            if not p.is_file():
                continue
            ext = p.suffix.lower()
            if ext not in valid_exts:
                continue
            key = str(p).lower()
            if key in seen:
                continue
            seen.add(key)
            rel_folder = str(p.parent.relative_to(CATIA_MACROS_ROOT)) if p.parent != CATIA_MACROS_ROOT else "."
            out.append({
                "name": p.name,
                "ext": p.suffix,
                "folder": rel_folder,
                "path": str(p),
            })
            if len(out) >= limit:
                break
    except Exception:
        pass
    return out


def get_status() -> dict[str, Any]:
    _, info = connect_catia(try_dispatch=False)
    macros = scan_user_macros(limit=80)
    out_dir = get_output_dir()
    generated = []
    try:
        generated = [f.name for f in sorted(out_dir.glob("*.*"), key=lambda x: x.stat().st_mtime, reverse=True)[:10]]
    except Exception:
        pass
    return {
        "ok": True,
        "connected": bool(info.get("connected")),
        "active_workbench": info.get("active_workbench", ""),
        "active_doc_name": info.get("active_doc_name", ""),
        "active_doc_type": info.get("active_doc_type", ""),
        "active_doc_path": info.get("active_doc_path", ""),
        "macros_root": str(CATIA_MACROS_ROOT),
        "macros_count": len(macros),
        "has_painel_hub": (CATIA_MACROS_ROOT / "CATIA_Painel_Hub" / "modMain.bas").is_file(),
        "output_dir": str(out_dir),
        "recent_generated": generated,
        "com_note": info.get("error", ""),
    }


def get_live_selection() -> dict[str, Any]:
    app, info = connect_catia(try_dispatch=False)
    if app is None:
        return {
            "ok": True,
            "live": False,
            "count": 0,
            "items": [],
            "bodies": [],
            "message": info.get("error") or "CATIA V5 não conectado.",
        }
    try:
        doc = app.ActiveDocument
        sel = doc.Selection
        cnt = int(sel.Count)
        items: list[dict[str, Any]] = []
        names: list[str] = []
        for i in range(1, min(cnt, 50) + 1):
            it = sel.Item(i)
            val = it.Value
            nm = str(getattr(val, "Name", "") or "")
            tp = str(getattr(it, "Type", "") or type(val).__name__)
            items.append({"index": i, "name": nm, "type": tp})
            if nm and nm not in names:
                names.append(nm)
        return {
            "ok": True,
            "live": True,
            "doc_name": info.get("active_doc_name", ""),
            "count": cnt,
            "items": items,
            "bodies": names,
        }
    except Exception as exc:
        return {"ok": False, "live": True, "count": 0, "items": [], "bodies": [], "error": str(exc)}


def inspect_tree() -> dict[str, Any]:
    app, info = connect_catia(try_dispatch=False)
    if app is None:
        return {"ok": False, "connected": False, "error": info.get("error") or "CATIA V5 não conectado."}
    try:
        doc = app.ActiveDocument
        out: dict[str, Any] = {
            "ok": True,
            "connected": True,
            "doc_name": info.get("active_doc_name", ""),
            "doc_type": info.get("active_doc_type", ""),
            "workbench": info.get("active_workbench", ""),
            "bodies": [],
            "hybrid_bodies": [],
            "parameters": [],
            "products": [],
        }
        if hasattr(doc, "Part"):
            part = doc.Part
            for i in range(1, min(int(part.Bodies.Count), 40) + 1):
                b = part.Bodies.Item(i)
                shapes = []
                try:
                    for j in range(1, min(int(b.Shapes.Count), 20) + 1):
                        shapes.append(str(b.Shapes.Item(j).Name))
                except Exception:
                    pass
                out["bodies"].append({"name": str(b.Name), "shapes": shapes})
            for i in range(1, min(int(part.HybridBodies.Count), 40) + 1):
                hb = part.HybridBodies.Item(i)
                out["hybrid_bodies"].append({"name": str(hb.Name)})
            for i in range(1, min(int(part.Parameters.Count), 80) + 1):
                pr = part.Parameters.Item(i)
                try:
                    val = str(pr.ValueAsString())
                except Exception:
                    val = str(getattr(pr, "Value", ""))
                out["parameters"].append({"name": str(pr.Name), "value": val})
        elif hasattr(doc, "Product"):
            prod = doc.Product
            for i in range(1, min(int(prod.Products.Count), 60) + 1):
                cp = prod.Products.Item(i)
                out["products"].append({"name": str(cp.Name), "part_number": str(getattr(cp, "PartNumber", ""))})
        return out
    except Exception as exc:
        return {"ok": False, "connected": True, "error": str(exc)}


def edit_parameter_live(param_name: str, new_value: str) -> dict[str, Any]:
    """Surgically updates a single CATIA Parameter and runs Part.Update() without rebuilding."""
    app, info = connect_catia(try_dispatch=False)
    if app is None:
        return {"ok": False, "connected": False, "error": info.get("error") or "CATIA V5 não conectado."}
    try:
        doc = app.ActiveDocument
        if not hasattr(doc, "Part"):
            return {"ok": False, "error": "O documento ativo não é um CATPart."}
        part = doc.Part
        target = None
        needle = param_name.strip().lower()
        for i in range(1, int(part.Parameters.Count) + 1):
            pr = part.Parameters.Item(i)
            pnm = str(pr.Name)
            if pnm.lower() == needle or pnm.lower().endswith("\\" + needle):
                target = pr
                break
        if target is None:
            return {"ok": False, "error": f"Parâmetro '{param_name}' não encontrado em {doc.Name}."}
        old_val = ""
        try:
            old_val = str(target.ValueAsString())
        except Exception:
            old_val = str(getattr(target, "Value", ""))
        try:
            target.ValuateFromString(str(new_value))
        except Exception:
            target.Value = float(str(new_value).replace(",", "."))
        part.Update()
        return {
            "ok": True,
            "param_name": str(target.Name),
            "old_value": old_val,
            "new_value": str(new_value),
            "message": f"Parâmetro '{target.Name}' alterado cirurgicamente ({old_val} -> {new_value}) e Part.Update() executado!",
        }
    except Exception as exc:
        return {"ok": False, "error": f"Erro ao editar parâmetro no CATIA: {exc}"}


def execute_or_generate_catscript(
    script_code: str,
    project_name: str = "jarvis_catia_macro",
    run_live: bool = True,
) -> dict[str, Any]:
    """Saves both .CATScript and VBA .bas files; runs live via COM if CATIA V5 is open."""
    out_dir = get_output_dir()
    slug = safe_slug(project_name)
    catscript_path = out_dir / f"{slug}.CATScript"
    bas_path = out_dir / f"{slug}.bas"

    clean_code = (script_code or "").strip()
    if "Sub CATMain" not in clean_code:
        clean_code = "Sub CATMain()\n" + clean_code + "\nEnd Sub\n"

    catscript_path.write_text(clean_code, encoding="utf-8")
    bas_header = f'Attribute VB_Name = "{slug[:31]}"\nOption Explicit\n\n'
    bas_code = clean_code if clean_code.lstrip().startswith("Attribute VB_Name") else bas_header + clean_code
    bas_path.write_text(bas_code, encoding="utf-8")

    executed_live = False
    exec_msg = ""
    app, info = connect_catia(try_dispatch=False)
    if run_live and app is not None:
        try:
            # catScriptLibraryTypeDirectory = 1
            app.SystemService.ExecuteScript(str(out_dir), 1, catscript_path.name, "CATMain", ())
            executed_live = True
            exec_msg = f"Macro '{catscript_path.name}' executada AO VIVO no CATIA V5!"
        except Exception as exc:
            exec_msg = f"Macro salva, mas ExecuteScript retornou erro: {exc}"
    else:
        exec_msg = f"CATIA V5 em standby offline — macro pronta para uso salva em {catscript_path}."

    return {
        "ok": True,
        "slug": slug,
        "connected": app is not None,
        "executed_live": executed_live,
        "message": exec_msg,
        "files": {
            "catscript": str(catscript_path),
            "bas": str(bas_path),
        },
    }


def _call_llm_for_catscript(sys_msg: str, user_msg: str) -> tuple[str | None, str]:
    order = ("ollama", "gemini")
    try:
        if _API_KEYS_PATH.is_file():
            cfg = json.loads(_API_KEYS_PATH.read_text(encoding="utf-8"))
            if str((cfg.get("providers") or {}).get("mode") or "").lower() == "gemini" and (cfg.get("gemini_api_key") or "").strip():
                order = ("gemini", "ollama")
    except Exception:
        pass

    last_err = ""
    for backend in order:
        if backend == "gemini":
            try:
                from jarvis_core import gemini_client as gemini
                raw = gemini.text(f"{sys_msg}\n\n{user_msg}", tier=gemini.SMART, timeout_ms=32_000) or ""
                if raw.strip():
                    m_blk = re.search(r"```(?:vb|vba|vbscript|catscript|basic)?\s*([\s\S]*?)```", raw, flags=re.I)
                    return (m_blk.group(1) if m_blk else raw).strip(), "gemini"
            except Exception as exc:
                last_err = f"gemini: {exc}"
        if backend == "ollama":
            try:
                with urllib.request.urlopen(f"{OLLAMA_BASE}/api/tags", timeout=1.5) as r:
                    tags = [m.get("name", "") for m in json.loads(r.read().decode("utf-8")).get("models", [])]
                model = next(
                    (m for m in ("qwen2.5-coder:14b", "qwen3.5:9b", "qwen3:14b", "gemma4:12b", "qwen2.5:3b") if m in tags),
                    None,
                )
                if model:
                    is_q3 = "qwen3" in model.lower()
                    payload: dict[str, Any] = {
                        "model": model,
                        "stream": False,
                        "keep_alive": "10m",
                        "options": {"num_ctx": 16384, "temperature": 0.16},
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
                    raw = re.sub(r"<think>[\s\S]*?</think>", "", raw, flags=re.I).strip()
                    m_blk = re.search(r"```(?:vb|vba|vbscript|catscript|basic)?\s*([\s\S]*?)```", raw, flags=re.I)
                    return (m_blk.group(1) if m_blk else raw).strip(), f"ollama:{model}"
            except Exception as exc:
                last_err = f"ollama: {exc}"
    return None, last_err


def _load_catia_skill_text(max_chars: int = 1600) -> str:
    env_sk = os.environ.get("JARVIS_ECC_SKILLS_DIR", "").strip()
    roots = [Path(env_sk)] if env_sk else []
    roots.extend([Path(r"G:\Ollama Local\ECC_Curated\skills"), _jcfg.USER_DATA_DIR / "skills"])
    sk = next((r / "catia-v5-senior-modeling" / "SKILL.md" for r in roots if (r / "catia-v5-senior-modeling" / "SKILL.md").is_file()), None)
    if not sk:
        return ""
    try:
        txt = sk.read_text(encoding="utf-8", errors="replace")
        txt = re.sub(r"\A---[\s\S]*?---\s*", "", txt).strip()
        return txt[:max_chars]
    except Exception:
        return ""


def synthesize_catia_macro(
    prompt: str,
    workbench: str = "auto",
    selection_ctx: dict[str, Any] | None = None,
    tree_ctx: dict[str, Any] | None = None,
    web_ref: str = "",
    surgical: bool = False,
    target_group: str = "",
) -> tuple[str | None, str]:
    sel_txt = json.dumps(selection_ctx or {}, ensure_ascii=False)[:1400] if selection_ctx else "nenhuma seleção ao vivo"
    tree_txt = json.dumps(tree_ctx or {}, ensure_ascii=False)[:1600] if tree_ctx else "documento offline/standby"
    skill_txt = _load_catia_skill_text()
    cad_ctx = ""
    try:
        from jarvis_core import cad_context
        cad_ctx = cad_context.build_active_prompt_block(max_chars=1200)
    except Exception:
        pass

    sys_msg = (
        "Você é um Engenheiro Projetista Sênior especialista em CATIA V5 (Automation COM / CATScript / VBA).\n"
        "Retorne APENAS código CATScript/VBA puro contendo `Sub CATMain() ... End Sub` (sem explicações fora do código).\n"
        "REGRAS OBRIGATÓRIAS:\n"
        + (
            "1. EDIÇÃO CIRÚRGICA: NUNCA use `CATIA.Documents.Add(\"Part\")`! Leia `CATIA.ActiveDocument`, acesse `Selection` / `Part.Parameters` / `Part.Bodies` / `Part.HybridBodies`, modifique SOMENTE o item/grupo alvo e finalize com `oPart.Update`.\n"
            if surgical
            else "1. Se houver documento aberto (`CATIA.Documents.Count > 0`), trabalhe nele preservando bodies existentes; só crie novo CATPart se nenhum documento estiver aberto.\n"
        )
        + "2. Part Design (Sólidos): use `ShapeFactory.AddNewPad`, `AddNewPocket`, `AddNewShaft`, `AddNewRib`, `AddNewConstRadEdgeFillet`, `AddNewChamfer`, `AddNewShell`.\n"
        "3. Furos Multi-Eixo (aba horizontal E aba vertical): use `ShapeFactory.AddNewHoleFromPoint(x, y, z, refFace, depth)` criando a referência exata da face planar alvo.\n"
        "4. GSD Superfícies: crie um `HybridBody` (`oPart.HybridBodies.Add()`), use `HybridShapeFactory` (`AddNewExtrude`, `AddNewRevolve`, `AddNewLoft`, `AddNewJoin`, `AddNewOffset`, `AddNewSplit`) e engrosse com `ShapeFactory.AddNewThickSurface`.\n"
        "5. Generative Sheetmetal: configure `SheetMetalParameters` (`Thickness`, `BendRadius`) e use `SheetMetalFactory` (`AddNewWall`, `AddNewWallOnEdge`, `AddNewFlange`, `AddNewBend`, `AddNewUnfold`).\n"
        "6. Assembly Design: manipule `Product.Products` e `Constraints` sem apagar o conjunto inteiro.\n"
        "7. Inclua comentários claros em PT-BR e tratamento de erro seguro.\n"
        f"\nWorkbench alvo: {workbench}\n"
        + (f"Grupo/alvo específico: {target_group}\n" if target_group else "")
        + f"\n[SELEÇÃO AO VIVO]: {sel_txt}\n[ÁRVORE DO DOCUMENTO]: {tree_txt}\n"
        + (f"\n[REFERÊNCIA TÉCNICA DA WEB]:\n{web_ref}\n" if web_ref else "")
        + (f"\n[CONTEXTO ATIVO]:\n{cad_ctx}\n" if cad_ctx else "")
        + (f"\n[SKILL CATIA V5]:\n{skill_txt}\n" if skill_txt else "")
    )
    user_msg = f"{'EDIÇÃO CIRÚRGICA' if surgical else 'PROJETO/MODELAGEM'} CATIA V5 ({workbench}): {prompt}"
    return _call_llm_for_catscript(sys_msg, user_msg)


def run_existing_macro(macro_name: str) -> dict[str, Any]:
    macros = scan_user_macros(limit=200)
    needle = (macro_name or "").strip().lower()
    hit = next((m for m in macros if m["name"].lower() == needle or needle in m["name"].lower()), None)
    if not hit:
        return {"ok": False, "error": f"Macro '{macro_name}' não encontrada em {CATIA_MACROS_ROOT}."}
    fp = Path(hit["path"])
    app, _ = connect_catia(try_dispatch=False)
    if app is None:
        return {"ok": False, "connected": False, "macro": hit, "error": f"CATIA V5 não conectado. Arquivo localizado em: {fp}"}
    try:
        lib_dir = str(fp.parent)
        app.SystemService.ExecuteScript(lib_dir, 1, fp.name, "CATMain", ())
        return {"ok": True, "connected": True, "macro": hit, "message": f"Macro '{fp.name}' executada no CATIA V5!"}
    except Exception as exc:
        return {"ok": False, "connected": True, "macro": hit, "error": f"Erro ao executar '{fp.name}': {exc}"}
