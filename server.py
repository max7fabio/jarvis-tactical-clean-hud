"""
JARVIS // Tactical Clean HUD v3.4.0 — Standalone Local HTTP Server
100% original MIT-licensed Python stdlib server (ThreadingHTTPServer).
100% original standalone server — zero mandatory external frameworks.
Port default: 11440.
"""
from __future__ import annotations

import argparse
import base64
import ctypes
import json
import mimetypes
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator

# Ensure repo root is importable
ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from jarvis_core import antigravity_jobs as agy_jm  # noqa: E402
from jarvis_core import browser_control as bctrl  # noqa: E402
from jarvis_core import cad_context as ccm  # noqa: E402
from jarvis_core import cad_telemetry as ctel  # noqa: E402
from jarvis_core import central_executor as cexec  # noqa: E402
from jarvis_core import config as cfg  # noqa: E402
from jarvis_core import gemini_client as gclient  # noqa: E402
from jarvis_core import gemini_live_bridge as glive  # noqa: E402
from jarvis_core import gp_music_engine as gmusic  # noqa: E402
from jarvis_core import hardware_autonomy as hw_auto  # noqa: E402
from jarvis_core import long_term_memory as ltmem  # noqa: E402
from jarvis_core import mcp_client  # noqa: E402
from jarvis_core import memory_store as mstore  # noqa: E402
from jarvis_core import morning_brief as mbrief  # noqa: E402
from jarvis_core import permissions as perms_mod  # noqa: E402
from jarvis_core import plugin_runtime as prun  # noqa: E402
from jarvis_core import remote_access as remote_acc  # noqa: E402
from jarvis_core import runtime_log as rlog  # noqa: E402
from jarvis_core import voice_engine as v_eng  # noqa: E402
from jarvis_core import windows_integration as win_int  # noqa: E402

VOICE_PROSE_PROMPT = (
    "Responda de forma direta, calorosa e natural, como em uma conversa falada real em português do Brasil. "
    "NUNCA use formatação Markdown (asteriscos, hashtags, crases, traços ou listas numeradas), emojis ou links crus na fala. "
    "Use frases curtas e pontuação natural para dar fluidez e respiração à voz."
)

VOICE_PROSE_PROMPT_EN = (
    "Respond directly, warmly, and naturally, as in a real spoken conversation in English. "
    "NEVER use Markdown formatting (asterisks, hashtags, backticks, dashes, or numbered lists), emojis, or raw URLs in speech. "
    "Use short sentences and natural punctuation for smooth voice pacing."
)

SYSTEM_PROMPTS: dict[str, str] = {
    "tactical": (
        "Você é JARVIS, assistente tático inteligente em Português do Brasil. "
        + VOICE_PROSE_PROMPT
    ),
    "research": (
        "Você é JARVIS em modo Pesquisa & Análise. Estruture a resposta com fatos concretos, "
        "comparações claras, prós/contras e próximos passos objetivos em Português do Brasil."
    ),
    "code": (
        "Você é JARVIS em modo Engenharia de Software. Forneça código limpo, completo, seguro, "
        "testável e comentários objetivos em Português do Brasil."
    ),
    "cad_senior": (
        "Você é JARVIS em modo Projetista CAD Sênior (SolidCraft, CATIA V5, AutoCAD, CADCraft, Blender). "
        "Priorize geometria B-Rep exata, folgas/tolerâncias ISO, módulos adequados (sólidos/superfície/chapa/solda) "
        "e edições cirúrgicas sem apagar o modelo existente."
    ),
}

SYSTEM_PROMPTS_EN: dict[str, str] = {
    "tactical": (
        "You are JARVIS, an intelligent tactical personal assistant speaking English. "
        + VOICE_PROSE_PROMPT_EN
    ),
    "research": (
        "You are JARVIS in Research & Analysis mode. Structure your answer with concrete facts, "
        "clear comparisons, pros/cons, and actionable next steps in English."
    ),
    "code": (
        "You are JARVIS in Software Engineering mode. Deliver clean, complete, safe, testable code "
        "with concise comments in English."
    ),
    "cad_senior": (
        "You are JARVIS in Senior CAD Designer mode (SolidCraft, CATIA V5, AutoCAD, CADCraft, Blender). "
        "Prioritize exact B-Rep geometry, ISO clearances/tolerances, and surgical edits without deleting existing models."
    ),
}

_SITE_SHORTCUTS: dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "whatsapp": "https://web.whatsapp.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "google ai studio": "https://aistudio.google.com/apikey",
}

_APP_SHORTCUTS: dict[str, str] = {
    "bloco de notas": "notepad.exe",
    "notepad": "notepad.exe",
    "calculadora": "calc.exe",
    "explorador": "explorer.exe",
    "paint": "mspaint.exe",
    "terminal": "wt.exe",
}

_CODE_RE = re.compile(
    r"\b(c[oó]digo|python|javascript|typescript|html|css|rust|sql|json|bug|erro|script|macro|api|regex|func[aã]o|classe)\b",
    re.I,
)


def _effective_ai_mode(app_cfg: dict[str, Any], ol: dict[str, Any]) -> tuple[str, bool]:
    local_ready = hw_auto.is_local_ai_ready(app_cfg, ol)
    raw_mode = str(app_cfg.get("ai_mode") or "cloud_free").strip().lower()
    if raw_mode in ("local", "hybrid_light", "workstation_pro") and local_ready:
        return raw_mode, True
    return "cloud_free", local_ready


def _cpu_ram_metrics() -> dict[str, Any]:
    cpu_pct = 0.0
    ram_total, ram_avail = hw_auto._ram_info_gb()
    ram_used = round(max(0.0, ram_total - ram_avail), 1)
    ram_pct = round((ram_used / ram_total) * 100.0, 1) if ram_total > 0 else 0.0
    try:
        import psutil  # type: ignore
        cpu_pct = round(float(psutil.cpu_percent(interval=None)), 1)
    except Exception:
        cpu_pct = 0.0
    return {
        "cpu_pct": cpu_pct,
        "ram_total_gb": ram_total,
        "ram_used_gb": ram_used,
        "ram_pct": ram_pct,
    }


def resolve_chat_style_mode(mode: str, user_message: str) -> str:
    m = (mode or "auto").strip().lower()
    if m and m != "auto":
        return m
    msg = (user_message or "").strip()
    low = msg.lower()
    if re.search(
        r"\b(solidcraft|catia|cadcraft|autocad|sheet\s*metal|chapa|superf[ií]cie|flange|"
        r"engrenag\w*|parafuso|tubo|galley|treli[çc]a|b[\s-]*rep|step|stl|dxf|iso\s*129|modelar|desenhar)\b",
        low,
    ):
        return "cad_senior"
    if _CODE_RE.search(msg):
        return "code"
    if len(msg) > 25 and re.search(
        r"\b(pesquis\w*|compar\w*|analis\w*|relat[oó]rio|dossi[eê]|tend[eê]ncias|benchmark|mercado|estudo|melhores\s+op[cç]\w*)\b",
        low,
    ):
        return "research"
    return "tactical"


def _build_system_prompt(eff_style: str, app_cfg: dict[str, Any], user_query: str = "", model_id: str = "") -> str:
    is_en = str(app_cfg.get("language") or "pt-BR").strip().lower().startswith("en")
    prompts = SYSTEM_PROMPTS_EN if is_en else SYSTEM_PROMPTS
    sys_prompt = prompts.get(eff_style, prompts["tactical"])
    if model_id:
        if is_en:
            sys_prompt += f"\n\nYour underlying model is {model_id}. If asked which model or brain you are, say that exact name and never invent another."
        else:
            sys_prompt += f"\n\nSeu modelo subjacente atual é {model_id}. Se perguntarem qual modelo ou cérebro você é, diga exatamente esse nome sem inventar outro."
    cmd_name = str(app_cfg.get("commander_name") or "").strip()
    if cmd_name:
        if is_en:
            sys_prompt += f"\n\nCurrent commander using the HUD: {cmd_name}. Address them naturally by first name when appropriate."
        else:
            sys_prompt += f"\n\nComandante atual no comando do HUD: {cmd_name}. Trate-o pelo primeiro nome com naturalidade quando apropriado."
    lang_code = "en" if is_en else "pt-BR"
    br_blk = ccm.build_brain_routing_prompt_block(lang=lang_code)
    if br_blk:
        sys_prompt += "\n\n" + br_blk
    cad_blk = ccm.build_active_prompt_block(max_chars=1200)
    if cad_blk and eff_style == "cad_senior":
        sys_prompt += "\n\n" + cad_blk
    perm_blk = perms_mod.build_permissions_prompt_block(lang=lang_code)
    if perm_blk:
        sys_prompt += "\n\n" + perm_blk
    mem_blk = ltmem.build_memory_prompt_block(max_items=24, query=user_query, lang=lang_code)
    if mem_blk:
        sys_prompt += "\n\n" + mem_blk
    if str(app_cfg.get("voice_engine") or "").strip().lower() == "gemini_dani":
        if is_en:
            sys_prompt += (
                "\n\n[CUSTOM VOICE PROFILE — FLUID CONVERSATION]\n"
                "Speak in English with a warm, natural, calm tone using short, direct sentences (no markdown or long lists) for fast voice responses."
            )
        else:
            sys_prompt += (
                "\n\n[PERFIL VOCAL DANI — CONVERSA FLUIDA]\n"
                "Fale em português do Brasil com tom suave, natural, acolhedor e próximo, "
                "usando frases curtas e diretas (sem markdown nem listas longas) para resposta por voz rápida e fluida."
            )
    if is_en:
        sys_prompt += (
            "\n\n[LANGUAGE RULE — STRICT]\n"
            "Always think, respond, narrate tool results, and speak strictly in natural English. "
            "Never reply in Portuguese unless explicitly asked to translate."
            "\n\n[DETERMINISTIC MCP ROUTING — BROWSER VS WINDOWS]\n"
            "- Websites and browser (YouTube, new tab, fullscreen player, WhatsApp Web, clicking inputs and reading DOM): "
            "prioritize the `playwright` MCP server (or `use_dom=True` via `desktop_and_browser_control`).\n"
            "- Windows OS (volume, open/minimize/maximize native windows, Ctrl+T/F/Space/Win+D shortcuts, mouse and desktop apps): "
            "use the `windows-mcp` server (via `desktop_and_browser_control`).\n"
            "- Destructive actions (deleting files, Windows Registry, critical PowerShell) and sending real messages require explicit human confirmation."
            "\n\n[OPTIONAL SEMANTIC ROUTING]\n"
            "If the user's speech contains a transcription error but clearly asks for an action (watch video, listen to raw audio, learn screen task, learn from video, run lesson, or play YouTube video), respond ONLY with one tag: [CMD:watch_video|latest], [CMD:listen_audio|], [CMD:learn_live|], [CMD:learn_video|], [CMD:run_lesson|latest], or [CMD:youtube_play|TITLE]."
        )
    else:
        sys_prompt += (
            "\n\n[ROTEAMENTO DETERMINÍSTICO MCP — NAVEGADOR VS WINDOWS]\n"
            "- Sites e navegador (YouTube, abrir nova guia, maximizar player, WhatsApp Web, clicar em caixas de texto e ler DOM): "
            "priorize o servidor MCP `playwright` (ou `use_dom=True` via `desktop_and_browser_control`).\n"
            "- Sistema operacional Windows (volume, abrir/minimizar/maximizar janelas nativas, atalhos Ctrl+T/F/Space/Win+D, mouse e apps desktop): "
            "use o servidor MCP `windows-mcp` (via `desktop_and_browser_control`).\n"
            "- Ações destrutivas (exclusão de arquivos, Registro do Windows, PowerShell crítico) e envio real de mensagens exigem confirmação humana explícita."
        )
        sys_prompt += "\n\n[ROTEAMENTO SEMÂNTICO OPCIONAL]\nSe a fala do usuário vier com erro de transcrição mas pedir claramente uma ação (assistir vídeo, ouvir áudio bruto, aprender tarefa na tela, aprender de vídeo, rodar lição ou tocar vídeo no YouTube), responda SOMENTE uma tag: [CMD:watch_video|latest], [CMD:listen_audio|], [CMD:learn_live|], [CMD:learn_video|], [CMD:run_lesson|latest] ou [CMD:youtube_play|TITULO]."
    return sys_prompt


def _ollama_chat_iter(model: str, messages: list[dict[str, Any]], base_url: str) -> Iterator[str]:
    url = f"{base_url.rstrip('/')}/api/chat"
    payload = {"model": model, "messages": messages, "stream": True}
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        for raw_line in resp:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            chunk = str(((obj.get("message") or {}).get("content")) or "")
            if chunk:
                yield chunk
            if obj.get("done"):
                return


def _ollama_chat_stream(model: str, messages: list[dict[str, Any]], base_url: str) -> tuple[bool, str, str]:
    try:
        parts = list(_ollama_chat_iter(model, messages, base_url))
        txt = "".join(parts).strip()
        if txt:
            return True, txt, ""
        return False, "", "Ollama retornou resposta vazia."
    except Exception as exc:
        return False, "", str(exc)[:220]


def _pick_local_model(style_mode: str, app_cfg: dict[str, Any], available: list[str]) -> str:
    if not available:
        return ""
    wanted = (
        app_cfg.get("coder_local_model") if style_mode == "code"
        else app_cfg.get("preferred_local_model") if style_mode in ("research", "cad_senior")
        else app_cfg.get("fast_local_model")
    )
    if wanted and wanted in available:
        return str(wanted)
    for cand in ("qwen2.5:3b", "qwen3:14b", "qwen2.5-coder:14b", "gemma4:12b"):
        if cand in available:
            return cand
    return available[0]


def _try_direct_action(user_message: str, cwd: str, ai_mode: str = "") -> dict[str, Any] | None:
    msg = (user_message or "").strip()
    low = msg.lower()
    if not msg:
        return None

    # 1) Unified Central Moderna execution (works in ALL 3 Brains — 100% independent of Antigravity!)
    direct = cexec.try_match_and_execute(msg, cwd=cwd, ai_mode=ai_mode)
    if direct and direct.get("handled"):
        return direct

    # 2) 3-Brain routing to Antigravity (heavy engineering tasks ONLY: CAD 3D, code/HTML/app, video, deep research)
    br = ccm.load_brain_routing()
    agy_bin = hw_auto.find_agy_cli()
    agy_ready = bool(br.get("antigravity_takeover")) and bool(agy_bin)
    agy_doms = set(br.get("antigravity_domains") or [])
    bmode = str(br.get("brain_mode") or "antigravity_total")

    if agy_ready:
        has_draw = bool(re.search(r"\b(desenh\w*|model\w*|cria|crie|criar|construa|refaz\w*|corrij\w*|edita|edite|editar)\b", low))
        dom = ""
        badge = ""
        if "catia" in low and "catia" in agy_doms and has_draw:
            dom, badge = "catia", "[🚀 ANTIGRAVITY · CATIA V5]"
        elif "solidcraft" in low and "solidcraft" in agy_doms and has_draw:
            dom, badge = "solidcraft", "[🚀 ANTIGRAVITY · SOLIDCRAFT]"
        elif "solidworks" in low and "solidcraft" in agy_doms and has_draw:
            dom, badge = "solidcraft", "[🚀 ANTIGRAVITY · CAD 3D]"
        elif "autocad" in low and "autocad_mcp" in agy_doms and has_draw:
            dom, badge = "autocad", "[🚀 ANTIGRAVITY · AUTOCAD]"
        elif "cadcraft" in low and "cadcraft" in agy_doms and has_draw:
            dom, badge = "cadcraft", "[🚀 ANTIGRAVITY · CADCRAFT]"
        elif "blender" in low and "blender" in agy_doms and (has_draw or "render" in low):
            dom, badge = "blender", "[🚀 ANTIGRAVITY · BLENDER]"
        elif bmode == "antigravity_total" and len(msg) > 22:
            is_small_talk = bool(re.match(r"^(?:oi|ol[aá]|bom\s+dia|boa\s+tarde|boa\s+noite|tudo\s+bem|obrigad\w*|valeu|ok)\b", low)) and len(msg) < 42
            if not is_small_talk:
                if "video_edit" in agy_doms and re.search(r"\b(editar?\s+v[ií]deo|edi[cç][aã]o\s+de\s+v[ií]deo|ffmpeg|legendar?\s+v[ií]deo|cortar?\s+v[ií]deo|shorts?|mp4)\b", low):
                    dom, badge = "video_edit", "[🚀 ANTIGRAVITY TOTAL · VÍDEO]"
                elif "research" in agy_doms and re.search(r"\b(pesquis\w*|investig\w*|compar\w*|relat[oó]rio|dossi[eê]|levantamento|melhores\s+op[cç]\w*)\b", low):
                    dom, badge = "research", "[🚀 ANTIGRAVITY TOTAL · PESQUISA]"
                elif "local_tasks" in agy_doms and re.search(r"\b(organiz\w*\s+(?:arquivos?|pastas?|downloads?|desktop)|backup|renome\w*|powershell|servi[cç]o\s+local|execute\s+no\s+pc|crie\s+uma\s+pasta|planilha|excel)\b", low):
                    dom, badge = "local_tasks", "[🚀 ANTIGRAVITY TOTAL · PC LOCAL]"
                elif "general" in agy_doms and re.search(r"\b(cri[ae]r?\s+(?:um\s+|uma\s+)?(?:app|site|html|p[aá]gina|sistema|programa|c[oó]digo|bot|proposta|or[cç]amento|documento)|desenvolv\w*|servi[cç]o\s+geral)\b", low):
                    is_c = bool(_CODE_RE.search(msg)) or bool(re.search(r"\b(app|site|html|sistema|programa|bot)\b", low))
                    dom = "code" if (is_c and "code" in agy_doms) else "general"
                    badge = "[🚀 ANTIGRAVITY TOTAL · CÓDIGO]" if dom == "code" else "[🚀 ANTIGRAVITY TOTAL · SERVIÇO GERAL]"
        if dom:
            out = prun.run_plugin(
                "antigravity_agent",
                {"action": "start", "task": msg, "domain": dom, "workspace": cwd, "engine": "agy", "_source": "tactical_hud"},
            )
            return {"handled": True, "badge": badge, "model": "antigravity-agy", "reply": out}
    return None


class TacticalHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return  # quiet clean console

    def _send_json(self, code: int, payload: Any) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        try:
            obj = json.loads(self.rfile.read(length).decode("utf-8", errors="replace"))
            return obj if isinstance(obj, dict) else {}
        except Exception:
            return {}

    def _serve_static(self, rel_path: str) -> None:
        clean = urllib.parse.unquote(rel_path).lstrip("/")
        if not clean:
            clean = "index.html"
        target = (cfg.WEB_DIR / clean).resolve()
        if not str(target).startswith(str(cfg.WEB_DIR.resolve())) or not target.is_file():
            self._send_json(404, {"error": f"Arquivo não encontrado: {clean}"})
            return
        mime, _ = mimetypes.guess_type(str(target))
        if target.suffix.lower() == ".js":
            mime = "application/javascript; charset=utf-8"
        elif target.suffix.lower() == ".css":
            mime = "text/css; charset=utf-8"
        elif target.suffix.lower() == ".html":
            mime = "text/html; charset=utf-8"
        elif target.suffix.lower() == ".glb":
            mime = "model/gltf-binary"
        elif target.suffix.lower() == ".gltf":
            mime = "model/gltf+json; charset=utf-8"
        elif not mime:
            mime = "application/octet-stream"
        data = target.read_bytes()
        has_custom_avatar = (cfg.WEB_DIR / "assets" / "avatars" / "dani_avatar.glb").is_file()
        if not has_custom_avatar and clean == "index.html":
            txt = data.decode("utf-8", errors="replace")
            txt = txt.replace('<script type="module" src="/assets/avatars/dani_avatar.js"></script>', "")
            txt = txt.replace("◉ Dani 3D", "◉ Rosto Neural")
            txt = txt.replace('Wake-Word ("Dani" / "Jarvis")', 'Wake-Word ("Jarvis")')
            txt = txt.replace("(?:jarvis|dani)", "(?:jarvis)")
            txt = txt.replace("CENTRAL DE VOZES (13)", "CENTRAL DE VOZES (12)")
            txt = txt.replace("Abrir Central de Vozes (13)", "Abrir Central de Vozes (12)")
            txt = txt.replace("<strong>13 vozes</strong>", "<strong>12 vozes</strong>")
            txt = txt.replace("Cadência da Dani salva em", "Cadência da voz clonada salva em")
            txt = txt.replace("Cadência Dani (WSOLA):", "Cadência Voz Clonada (WSOLA):")
            data = txt.encode("utf-8")
        elif not has_custom_avatar and clean.replace("\\", "/") == "assets/visuais/rosto.js":
            txt = data.decode("utf-8", errors="replace")
            txt = txt.replace("Dani 3D (Avatar)", "Rosto Neural")
            txt = txt.replace("Avatar 3D da Dani (textura 4K, animação sutil e blendshapes).", "Rosto holográfico procedural reativo à voz.")
            txt = txt.replace("DANI · FALANDO", "ROSTO NEURAL · FALANDO")
            txt = txt.replace("Carregando Dani 3D...", "ROSTO NEURAL · PRONTO")
            data = txt.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        try:
            self._handle_get()
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            return
        except Exception as exc:
            rlog.log_exception("http_get", self.path, exc)
            try:
                self._send_json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                return

    def _handle_get(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        client_ip = str(self.client_address[0] if self.client_address else "127.0.0.1")

        # LAN Remote Access pairing gate (localhost always bypasses)
        if not remote_acc.is_localhost_ip(client_ip):
            pair_q = str((qs.get("pair") or [""])[0]).strip()
            cookie_hdr = str(self.headers.get("Cookie") or "")
            auth_ok, new_tok = remote_acc.is_authorized(client_ip, cookie_hdr=cookie_hdr, query_pair=pair_q)
            if new_tok:
                self.send_response(302)
                self.send_header("Set-Cookie", f"jarvis_pair={new_tok}; HttpOnly; SameSite=Lax; Path=/; Max-Age=43200")
                self.send_header("Location", "/")
                self.end_headers()
                return
            if path == "/remote-login":
                html_b = remote_acc.render_login_html()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html_b)))
                self.end_headers()
                self.wfile.write(html_b)
                return
            if not auth_ok:
                if path.startswith("/api/"):
                    self._send_json(401, {"ok": False, "error": "Pareamento remoto necessário."})
                else:
                    html_b = remote_acc.render_login_html()
                    self.send_response(401)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(html_b)))
                    self.end_headers()
                    self.wfile.write(html_b)
                return

        if path == "/remote-login":
            html_b = remote_acc.render_login_html()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html_b)))
            self.end_headers()
            self.wfile.write(html_b)
            return

        if path == "/api/ping":
            app_cfg = cfg.load_config()
            self._send_json(200, {
                "ok": True,
                "app": app_cfg["app_name"],
                "version": app_cfg["version"],
                "data_dir": str(cfg.USER_DATA_DIR.resolve()),
                "has_custom_avatar": (cfg.WEB_DIR / "assets" / "avatars" / "dani_avatar.glb").is_file(),
            })
            return

        if path == "/api/live":
            app_cfg = cfg.load_config()
            req_voice = str((qs.get("voice") or [app_cfg.get("voice_engine") or "gemini_charon"])[0]).strip()
            req_style = str((qs.get("style") or [app_cfg.get("chat_style") or "tactical"])[0]).strip().lower()
            if req_style == "auto" or req_style not in SYSTEM_PROMPTS:
                req_style = "tactical"
            is_en_live = str(app_cfg.get("language") or "pt-BR").strip().lower().startswith("en")
            if is_en_live:
                live_rules = (
                    "\n\n[CRITICAL ANTI-ACCIDENTAL-TRIGGER RULE]\n"
                    "NEVER call app-opening or focus tools (manage_apps, desktop_and_browser_control(focus_app), "
                    "whatsapp_control, desktop_control(generate_defect_log|type_in_app), web_navigate_and_search) during "
                    "casual chat, comments about the avatar, or diagnostic questions ('who opened VS Code?'). "
                    "Only execute a PC action on a DIRECT, EXPLICIT user order; when in doubt, ask first.\n\n"
                    "[MANDATORY TOOL USAGE]\n"
                    "You HAVE real tools connected to the user's Windows PC. "
                    "NEVER use inspect_screen to scroll, click, type in Notepad, or control windows — inspect_screen is ONLY to describe the screen. "
                    "Use desktop_control for scrolling (scroll), typing in Notepad (type_in_app), clicking (click_window), hotkeys (press_keys), and defect logs (generate_defect_log — only on explicit request). "
                    "Use youtube_control for the active YouTube tab: play_video(query=..., index=...), next/switch_video, previous, fullscreen, play/pause/resume, scroll_down/scroll_up, captions, skip_ad, "
                    "and youtube_volume_up/youtube_volume_down/youtube_mute/youtube_volume_set for YouTube/browser audio only. "
                    "SEPARATE VOLUME: 'system/PC/Windows volume' -> desktop_and_browser_control(action='system_volume_up|system_volume_down|system_volume_mute|system_volume_set', percent=...). "
                    "'YouTube/browser/video volume' -> desktop_and_browser_control(action='youtube_volume_up|youtube_volume_down|youtube_mute|browser_volume_up|browser_volume_down|browser_volume_set', percent=...). "
                    "If the user only says 'turn up/down the volume' ambiguously while YouTube is open, quickly ask whether they mean the system or YouTube/browser. "
                    "Use desktop_and_browser_control for deterministic MCP automation, office_suite for Word/Excel/PowerPoint, "
                    "search_memory(query=...) whenever asked about past projects, conversations, or saved memories, save_memory when asked to remember something, "
                    "whatsapp_control only on explicit request, web_navigate_and_search for websites, notes_reminders_office_sound, productivity_plugins, list_drives, manage_files, prepare_email, switch_voice, and delegate_antigravity for heavy projects."
                )
            else:
                live_rules = (
                    "\n\n[REGRA CRÍTICA ANTI-DISPARO ACIDENTAL]\n"
                    "NUNCA chame ferramentas de abrir/focar programas (manage_apps, desktop_and_browser_control(focus_app), "
                    "whatsapp_control, desktop_control(generate_defect_log|type_in_app), web_navigate_and_search) durante "
                    "conversa casual, críticas/comentários sobre o avatar ou perguntas de diagnóstico ('quem abriu o VS Code?', "
                    "'o WhatsApp abriu sozinho'). Só execute uma ação no PC diante de uma ORDEM DIRETA E EXPLÍCITA do usuário; "
                    "em caso de dúvida, pergunte antes de agir.\n\n"
                    "[USO OBRIGATÓRIO DE FERRAMENTAS]\n"
                    "Você TEM ferramentas reais conectadas ao PC Windows do usuário. "
                    "NUNCA use inspect_screen para tentar rolar páginas, clicar, escrever no Bloco de Notas ou controlar janelas — "
                    "inspect_screen serve APENAS para ver/descrever a tela. "
                    "Use desktop_control para rolar páginas (scroll), escrever diretamente no Bloco de Notas (type_in_app), clicar (click_window), "
                    "enviar teclas (press_keys) e gerar relatórios de defeitos (generate_defect_log — abre no Bloco de Notas, SOMENTE se o usuário pedir relatório/log). "
                    "Use youtube_control para controlar a aba aberta do YouTube: play_video(query=..., index=...) para escolher e dar play em um vídeo visível na tela "
                    "(ex: 'dá play no vídeo de motor gravitacional' ou 'abre o segundo vídeo'), next/switch_video para trocar de vídeo, "
                    "previous para voltar, fullscreen para tela cheia, play/pause/resume, scroll_down/scroll_up, captions, skip_ad, "
                    "e youtube_volume_up/youtube_volume_down/youtube_mute/youtube_volume_set para ajustar APENAS o YouTube/navegador (sem mexer no Windows). "
                    "VOLUME SEPARADO: 'volume/som do sistema/PC/Windows' -> desktop_and_browser_control(action='system_volume_up|system_volume_down|system_volume_mute|system_volume_set', percent=...). "
                    "'volume/som do YouTube/navegador/vídeo' -> desktop_and_browser_control(action='youtube_volume_up|youtube_volume_down|youtube_mute|browser_volume_up|browser_volume_down|browser_volume_set', percent=...). "
                    "Se o usuário pedir apenas 'aumenta/abaixa o som' de forma ambígua enquanto o YouTube estiver aberto, pergunte rapidamente se quer ajustar o sistema ou o YouTube/navegador. "
                    "Use desktop_and_browser_control para automação determinística via MCP: ações browser_*/youtube_*/whatsapp_* priorizam a aba real/Playwright MCP, "
                    "enquanto ações system_volume_*/browser_volume_*/maximize_window/minimize_window/show_desktop/focus_app/desktop_state/shortcut usam WASAPI/Windows-MCP (UIA nativo). "
                    "Use office_suite para criar/ler Word (.docx), Excel (.xlsx com fórmulas/gráficos/macros VBA) e PowerPoint (.pptx). "
                    "Use search_memory(query=...) SEMPRE que o usuário perguntar sobre projetos passados, conversas anteriores, teorias, finanças ou memórias importadas (ex: 'motor gravitacional', 'malha espaço-tempo', etc.) — NUNCA diga que não lembra sem chamar search_memory primeiro, e NUNCA use manage_files para ler arquivos JSON brutos de memória. "
                    "Use save_memory quando o usuário pedir para lembrar ou memorizar algo. "
                    "Use whatsapp_control para abrir o WhatsApp ou enviar mensagens SOMENTE com pedido explícito, "
                    "web_navigate_and_search para sites (usa autoplay=true quando pedir 'toca X no youtube'; não sobrescreve abas de outro site), "
                    "notes_reminders_office_sound, productivity_plugins, list_drives, manage_files, prepare_email e switch_voice. "
                    "Para projetos pesados (HTML/código do zero, CAD 3D ou vídeo), chame delegate_antigravity."
                )
            sys_prompt = _build_system_prompt(req_style, app_cfg) + live_rules
            if req_voice.lower() == "gemini_dani":
                if is_en_live:
                    sys_prompt += (
                        "\n\n[CUSTOM VOICE PROFILE]\n"
                        "Speak in English with a warm, calm, natural tone, like a fluid everyday conversation."
                    )
                else:
                    sys_prompt += (
                        "\n\n[PERFIL VOCAL DANI]\n"
                        "Fale em português do Brasil com tom suave, acolhedor, natural, calmo e próximo "
                        "(como uma conversa fluida do dia a dia), sem formalidade robótica."
                    )
            glive.handle_websocket_client(
                self,
                voice_key=req_voice,
                style=req_style,
                system_instruction=sys_prompt,
                cwd=str(cfg.get_workspace_dir(app_cfg)),
            )
            return

        if path == "/api/status":
            app_cfg = cfg.load_config()
            sys_m = _cpu_ram_metrics()
            ol = hw_auto._ollama_status_cached(str(app_cfg.get("ollama_url") or "http://127.0.0.1:11434"))
            gpus = hw_auto._detect_gpus_cached()
            cur_lang = str(app_cfg.get("language") or "pt-BR")
            pg = gpus[0] if gpus else {"name": "Integrated" if cur_lang.lower().startswith("en") else "Integrada", "vram_gb": 0.0, "dedicated": False}
            vram_tot = float(pg.get("vram_gb") or 0.0)
            vram_used = float(ol.get("vram_used_gb") or 0.0)
            vram_pct = round((vram_used / vram_tot) * 100.0, 1) if vram_tot > 0 else 0.0
            hw_lite = {
                "ram_total_gb": sys_m["ram_total_gb"],
                "gpu_primary": pg,
                "ollama": ol,
            }
            rec = hw_auto.recommend_ai_profile(hw_lite, lang=cur_lang)
            eff_mode, local_ready = _effective_ai_mode(app_cfg, ol)
            has_gem = cfg.has_gemini_api_key()
            self._send_json(200, {
                "ok": True,
                "app": app_cfg["app_name"],
                "version": app_cfg["version"],
                "config": app_cfg,
                "effective_ai_mode": eff_mode,
                "local_ai_ready": local_ready,
                "gemini_configured": has_gem,
                "live_voice_available": has_gem,
                "current_voice": str(app_cfg.get("voice_engine") or "gemini_charon"),
                "gemini_key_mask": cfg.get_gemini_key_mask(),
                "local_models_catalog": hw_auto.get_selectable_local_models(hw_lite, lang=cur_lang),
                "executors": hw_auto.detect_executors(),
                "system": sys_m,
                "gpu": {
                    "name": pg.get("name"),
                    "vram_total_gb": vram_tot,
                    "vram_used_gb": vram_used,
                    "vram_pct": vram_pct,
                    "dedicated": bool(pg.get("dedicated")),
                    "state": "ARMED_VRAM_LOADED" if ol.get("loaded_models") else ("PURGED_GAMING_READY" if not ol.get("running") or vram_used == 0 else "STANDBY"),
                },
                "ollama": ol,
                "recommendation": rec,
                "brain_routing": {**ccm.load_brain_routing(lang=cur_lang), "agy_cli": bool(hw_auto.find_agy_cli())},
                "antigravity_job": agy_jm.get_job_status(),
                "cad_telemetry": ctel.summarize_telemetry(limit=25),
                "install_status": hw_auto.get_local_ai_install_status(),
                "permissions": perms_mod.load_permissions(),
            })
            return

        if path == "/api/hardware/profile":
            self._send_json(200, {"ok": True, **hw_auto.detect_hardware()})
            return

        if path == "/api/setup/status":
            self._send_json(200, {"ok": True, **hw_auto.get_local_ai_install_status()})
            return

        if path == "/api/brain/routing":
            self._send_json(200, {"ok": True, **ccm.load_brain_routing(), "agy_cli": bool(hw_auto.find_agy_cli())})
            return

        if path == "/api/antigravity/job":
            self._send_json(200, {"ok": True, "job": agy_jm.get_job_status()})
            return

        if path == "/api/cad/telemetry":
            self._send_json(200, {"ok": True, **ctel.summarize_telemetry(limit=30)})
            return

        if path == "/api/software/catalog":
            cur_lang = str((qs.get("lang") or [cfg.load_config().get("language") or "pt-BR"])[0]).strip()
            cat = ccm.get_full_catalog(lang=cur_lang)
            import shutil as _sh
            sw_installed_map = {
                "solidcraft": bool(_sh.which("solidcraft") or _sh.which("solidcraft.exe")),
                "catia": bool(_sh.which("CNEXT.exe") or Path(r"C:\Program Files\Dassault Systemes").is_dir()),
                "autocad_mcp": bool(_sh.which("acad.exe") or Path(r"C:\Program Files\Autodesk").is_dir()),
                "cadcraft": bool(_sh.which("cadcraft") or _sh.which("cadcraft.exe")),
                "blender": bool(_sh.which("blender.exe") or Path(r"C:\Program Files\Blender Foundation").is_dir()),
                "video_edit": bool(_sh.which("ffmpeg")),
            }
            enriched = []
            for sw in cat.get("softwares") or []:
                sid = str(sw.get("id") or "")
                enriched.append({**sw, "installed": bool(sw_installed_map.get(sid, False))})
            cat["softwares"] = enriched
            self._send_json(200, cat)
            return

        if path == "/api/software/selection":
            sw = str((qs.get("software") or ["solidcraft"])[0])
            if sw == "solidcraft":
                try:
                    from jarvis_plugins import _solidcraft_engine as sceng
                    if sceng.detect_live_port():
                        ctx = sceng.get_live_design_context(force_headless=False)
                        self._send_json(200, {"ok": True, "live": True, "count": len(ctx.get("selected_bodies") or []), "bodies": ctx.get("selected_bodies") or []})
                        return
                except Exception as exc:
                    self._send_json(200, {"ok": False, "live": False, "message": str(exc)})
                    return
            self._send_json(200, {"ok": True, "live": False, "count": 0, "message": f"{sw.upper()} em standby."})
            return

        if path == "/api/plugins":
            cur_lang = str((qs.get("lang") or [cfg.load_config().get("language") or "pt-BR"])[0]).strip()
            self._send_json(200, {"ok": True, "plugins": prun.list_plugins(lang=cur_lang)})
            return

        if path == "/api/memory/graph":
            req_vault = str((qs.get("vault") or [""])[0]).strip()
            try:
                req_max = int((qs.get("max_nodes") or ["800"])[0])
            except ValueError:
                req_max = 800
            req_max = max(50, min(2000, req_max))
            self._send_json(200, mstore.build_memory_graph(max_nodes=req_max, vault_id=req_vault))
            return

        if path == "/api/central/permissions":
            self._send_json(200, {
                "ok": True,
                "permissions": perms_mod.load_permissions(),
                "immutable_protection": True,
            })
            return

        if path == "/api/logs/runtime":
            self._send_json(200, {
                "ok": True,
                "entries": rlog.get_recent_logs(120),
                "file_tail": rlog.read_log_tail(80),
                "log_file": str(rlog.get_log_path()),
            })
            return

        if path == "/api/browsers":
            app_cfg = cfg.load_config()
            self._send_json(200, {
                "ok": True,
                "browsers": bctrl.detect_installed_browsers(),
                "preferred_browser": bctrl.normalize_browser_id(str(app_cfg.get("preferred_browser") or "default")),
                "browser_reuse_tab": bool(app_cfg.get("browser_reuse_tab", True)),
            })
            return

        if path == "/api/mcp/status":
            self._send_json(200, mcp_client.get_mcp_status())
            return

        if path == "/api/central/self_contact":
            from jarvis_plugins import contacts_book as cbook
            self._send_json(200, {"ok": True, "self_contact": cbook.get_self_profile()})
            return

        if path == "/api/music/genres":
            src = str((qs.get("source") or ["builtin"])[0])
            self._send_json(200, gmusic.list_genres(source=src))
            return

        if path == "/api/music/tracks":
            src = str((qs.get("source") or ["builtin"])[0])
            genre = str((qs.get("genre") or [""])[0])
            letter = str((qs.get("letter") or [""])[0])
            q = str((qs.get("q") or [""])[0])
            try:
                offset = int((qs.get("offset") or ["0"])[0])
            except ValueError:
                offset = 0
            try:
                limit = int((qs.get("limit") or ["180"])[0])
            except ValueError:
                limit = 180
            self._send_json(200, gmusic.query_tracks(genre=genre, letter=letter, q=q, offset=offset, limit=limit, source=src))
            return

        if path == "/api/music/score":
            tid = str((qs.get("id") or [""])[0]).strip()
            res_sc = gmusic.load_score_by_id(tid)
            self._send_json(200 if res_sc.get("ok") else 404, res_sc)
            return

        if path == "/api/music/audio":
            tid = str((qs.get("id") or [""])[0]).strip()
            resolved = gmusic.resolve_audio_file(tid)
            if not resolved:
                self._send_json(404, {"ok": False, "error": f"Áudio '{tid}' não encontrado."})
                return
            fp, mime, _entry = resolved
            file_size = fp.stat().st_size
            range_hdr = str(self.headers.get("Range") or "").strip()
            start, end = 0, max(0, file_size - 1)
            status = 200
            if range_hdr.lower().startswith("bytes=") and file_size > 0:
                rng = range_hdr[6:].split(",", 1)[0].strip()
                if "-" in rng:
                    s_part, e_part = rng.split("-", 1)
                    try:
                        if s_part.strip() == "":
                            suffix_len = int(e_part.strip())
                            start = max(0, file_size - suffix_len)
                            end = file_size - 1
                        else:
                            start = int(s_part.strip())
                            end = int(e_part.strip()) if e_part.strip() else file_size - 1
                        end = min(end, file_size - 1)
                        if start < 0 or start > end or start >= file_size:
                            self.send_response(416)
                            self.send_header("Content-Range", f"bytes */{file_size}")
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return
                        status = 206
                    except ValueError:
                        start, end = 0, file_size - 1
                        status = 200
            length = max(0, end - start + 1) if file_size > 0 else 0
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-cache")
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
            self.send_header("Content-Length", str(length))
            self.end_headers()
            if length > 0:
                with fp.open("rb") as fh:
                    fh.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk = fh.read(min(65536, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
            return

        if path == "/api/central/notes":
            from jarvis_plugins import reminders_notes as rn
            rn._ensure_scheduler()
            data = rn.load_store()
            self._send_json(200, {
                "ok": True,
                "notes": data.get("notes") or [],
                "reminders": data.get("reminders") or [],
            })
            return

        if path == "/api/memory/facts":
            q_mem = str((qs.get("q") or [""])[0])
            cat_mem = str((qs.get("category") or [""])[0])
            facts = ltmem.list_facts(query=q_mem, category=cat_mem, limit=250)
            mem_dir = str(cfg.load_config().get("gemini_memory_dir") or "")
            stats = ltmem.get_archive_stats()
            self._send_json(200, {
                "ok": True,
                "facts": facts,
                "count": len(facts),
                "archive_conversations_count": stats["conversations_count"],
                "gemini_memory_dir": mem_dir,
            })
            return

        if path == "/api/memory/search":
            q_s = str((qs.get("q") or [""])[0])
            try:
                lim_s = int((qs.get("limit") or ["6"])[0])
            except ValueError:
                lim_s = 6
            self._send_json(200, ltmem.search_memory(q_s, max_results=lim_s))
            return

        if path == "/api/remote/status":
            self._send_json(200, remote_acc.get_status())
            return

        if path == "/api/system/integration":
            self._send_json(200, win_int.get_status())
            return

        if path == "/api/system/check_update":
            app_cfg = cfg.load_config()
            cur_ver = str(app_cfg.get("version") or "3.5.0").strip().lstrip("vV")
            repo = str((qs.get("repo") or [""])[0] or app_cfg.get("github_repo") or "max7fabio/jarvis-tactical-clean-hud").strip()
            if not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", repo):
                self._send_json(400, {"ok": False, "error": "Formato de repositório inválido (use usuario/repositorio)."})
                return

            def _ver_tuple(v_str: str) -> tuple[int, ...]:
                nums = re.findall(r"\d+", str(v_str or "0").lstrip("vV"))
                return tuple(int(n) for n in (nums[:3] + ["0", "0", "0"])[:3])

            api_url = f"https://api.github.com/repos/{repo}/releases/latest"
            fallback_rel = f"https://github.com/{repo}/releases/latest"
            req = urllib.request.Request(
                api_url,
                headers={
                    "Accept": "application/vnd.github+json",
                    "User-Agent": f"JARVIS-Tactical-Clean-HUD/{cur_ver}",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=8) as resp:
                    rel = json.loads(resp.read().decode("utf-8", errors="replace"))
                latest_tag = str(rel.get("tag_name") or "").strip().lstrip("vV")
                release_url = str(rel.get("html_url") or fallback_rel).strip()
                assets = rel.get("assets") or []
                exe_assets = [a for a in assets if isinstance(a, dict) and str(a.get("name") or "").lower().endswith(".exe")]
                setup_assets = [a for a in exe_assets if "setup" in str(a.get("name") or "").lower()]
                chosen = setup_assets[0] if setup_assets else (exe_assets[0] if exe_assets else None)
                installer_url = str(chosen.get("browser_download_url") or release_url) if chosen else release_url
                has_update = bool(latest_tag) and _ver_tuple(latest_tag) > _ver_tuple(cur_ver)
                msg = (
                    f"Nova versão disponível: v{latest_tag} (você está na v{cur_ver})."
                    if has_update
                    else f"Você já está na versão mais recente (v{cur_ver})."
                )
                self._send_json(200, {
                    "ok": True,
                    "repo": repo,
                    "current_version": cur_ver,
                    "latest_version": latest_tag or cur_ver,
                    "has_update": has_update,
                    "release_url": release_url,
                    "installer_url": installer_url,
                    "asset_name": str(chosen.get("name") or "") if chosen else "",
                    "message": msg,
                })
            except urllib.error.HTTPError as he:
                if he.code == 404:
                    self._send_json(200, {
                        "ok": True,
                        "repo": repo,
                        "current_version": cur_ver,
                        "latest_version": cur_ver,
                        "has_update": False,
                        "release_url": fallback_rel,
                        "installer_url": "",
                        "message": "Nenhuma release publicada ainda neste repositório GitHub.",
                    })
                else:
                    self._send_json(200, {
                        "ok": True,
                        "repo": repo,
                        "current_version": cur_ver,
                        "latest_version": cur_ver,
                        "has_update": False,
                        "release_url": fallback_rel,
                        "installer_url": "",
                        "message": f"GitHub respondeu HTTP {he.code}. Tente novamente mais tarde.",
                    })
            except Exception as exc:
                self._send_json(200, {
                    "ok": True,
                    "repo": repo,
                    "current_version": cur_ver,
                    "latest_version": cur_ver,
                    "has_update": False,
                    "release_url": fallback_rel,
                    "installer_url": "",
                    "message": f"Sem conexão com o GitHub no momento ({type(exc).__name__}).",
                })
            return

        if path == "/api/voices":
            app_cfg = cfg.load_config()
            ol = hw_auto._ollama_status_cached(str(app_cfg.get("ollama_url") or "http://127.0.0.1:11434"))
            eff_mode, local_ready = _effective_ai_mode(app_cfg, ol)
            cur_lang = str((qs.get("lang") or [app_cfg.get("language") or "pt-BR"])[0]).strip()
            self._send_json(200, {
                "ok": True,
                "voices": v_eng.list_voices(lang=cur_lang),
                "ai_mode": eff_mode,
                "local_ai_ready": local_ready,
                "gemini_configured": cfg.has_gemini_api_key(),
                "current_voice": str(app_cfg.get("voice_engine") or "gemini_charon"),
            })
            return

        if path == "/api/voices/sample":
            try:
                vk = str((qs.get("voice") or ["gemini_charon"])[0]).strip()
                sample_lang = str((qs.get("lang") or [cfg.load_config().get("language") or "pt-BR"])[0]).strip()
                audio, mime, used_k = v_eng.get_or_create_voice_sample(vk, lang=sample_lang)
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(audio)))
                self.send_header("Cache-Control", "public, max-age=3600")
                self.send_header("X-Voice-Sample", used_k)
                self.end_headers()
                self.wfile.write(audio)
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            return

        if path == "/api/voices/clone/status":
            from jarvis_core import voicestudio_clone as vs_clone
            app_cfg = cfg.load_config()
            sec = cfg.load_secrets()
            src_dir = str(app_cfg.get("voice_clone_source_dir") or "").strip()
            audio_exts = {".wav", ".m4a", ".mp3", ".ogg", ".opus", ".flac"}
            src_count = 0
            if src_dir and Path(src_dir).is_dir():
                src_count = sum(1 for p in Path(src_dir).iterdir() if p.is_file() and p.suffix.lower() in audio_exts)
            self._send_json(200, {
                "ok": True,
                "local_gpu": vs_clone.get_status("dani"),
                "dani_tempo": float(app_cfg.get("dani_voice_tempo") or 1.14),
                "cloud_provider": str(app_cfg.get("cloud_clone_provider") or ""),
                "cloud_voice_id": str(app_cfg.get("cloud_clone_voice_id") or ""),
                "cloud_key_configured": bool(str(sec.get("cloud_clone_api_key") or "").strip()),
                "source_dir": src_dir,
                "source_audio_count": src_count,
            })
            return

        if path == "/api/media/stream":
            from jarvis_core import media_senses as msenses
            mname = str((qs.get("name") or [""])[0]).strip()
            fp = msenses.safe_media_path(mname)
            if not fp:
                self._send_json(404, {"ok": False, "error": "Mídia não encontrada."})
                return
            mime = mimetypes.guess_type(str(fp))[0] or "video/mp4"
            total_sz = fp.stat().st_size
            rng = str(self.headers.get("Range") or "").strip()
            start_b, end_b, status_c = 0, total_sz - 1, 200
            if rng.startswith("bytes="):
                spec = rng[6:].split(",", 1)[0].strip()
                parts = spec.split("-", 1)
                try:
                    if parts[0]:
                        start_b = max(0, min(total_sz - 1, int(parts[0])))
                    if len(parts) > 1 and parts[1]:
                        end_b = max(start_b, min(total_sz - 1, int(parts[1])))
                    status_c = 206
                except ValueError:
                    start_b, end_b, status_c = 0, total_sz - 1, 200
            length_b = end_b - start_b + 1
            self.send_response(status_c)
            self.send_header("Content-Type", mime)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length_b))
            if status_c == 206:
                self.send_header("Content-Range", f"bytes {start_b}-{end_b}/{total_sz}")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            with fp.open("rb") as fh:
                fh.seek(start_b)
                rem = length_b
                while rem > 0:
                    ch = fh.read(min(65536, rem))
                    if not ch:
                        break
                    self.wfile.write(ch)
                    rem -= len(ch)
            return

        if path == "/api/lessons":
            from jarvis_core import lesson_engine as leng
            self._send_json(200, {"ok": True, "lessons": leng.list_lessons(), "runner": leng.get_runner_status()})
            return

        if path == "/api/lessons/status":
            from jarvis_core import lesson_engine as leng
            self._send_json(200, {"ok": True, **leng.get_runner_status()})
            return

        self._serve_static(path)

    def do_POST(self) -> None:
        try:
            self._handle_post()
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            return
        except Exception as exc:
            rlog.log_exception("http_post", self.path, exc)
            try:
                self._send_json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                return

    def _handle_post(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        body = self._read_json()
        client_ip = str(self.client_address[0] if self.client_address else "127.0.0.1")

        # LAN Remote Access pairing auth (always allowed) + gate for other POST APIs
        if path == "/api/remote/auth":
            tok = remote_acc.validate_and_create_session(str(body.get("key") or ""))
            if not tok:
                self._send_json(401, {"ok": False, "error": "Chave inválida ou expirada."})
                return
            raw = json.dumps({"ok": True}, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Set-Cookie", f"jarvis_pair={tok}; HttpOnly; SameSite=Lax; Path=/; Max-Age=43200")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if not remote_acc.is_localhost_ip(client_ip):
            auth_ok, _ = remote_acc.is_authorized(client_ip, cookie_hdr=str(self.headers.get("Cookie") or ""))
            if not auth_ok:
                self._send_json(401, {"ok": False, "error": "Pareamento remoto necessário."})
                return

        if path in ("/api/setup/cloud", "/api/setup/gemini_key"):
            raw_key = str(body.get("gemini_api_key") or body.get("key") or "")
            res = hw_auto.configure_free_cloud(raw_key, test_live=bool(body.get("test_live", True)))
            self._send_json(200 if res.get("ok") else 400, res)
            return

        if path == "/api/setup/cloud/remove":
            cfg.save_secret("gemini_api_key", "")
            self._send_json(200, {"ok": True, "message": "Chave Gemini removida.", "gemini_key_mask": ""})
            return

        if path == "/api/setup/install_local_ai":
            sel_models = body.get("models") if isinstance(body.get("models"), list) else None
            res = hw_auto.start_local_ai_install(str(body.get("tier") or "auto"), selected_models=sel_models)
            self._send_json(200, {"ok": True, **res})
            return

        if path == "/api/setup/prefs":
            req_ai = str(body.get("ai_mode") or "").strip().lower()
            if req_ai in ("local", "hybrid_light", "workstation_pro"):
                cur_cfg = cfg.load_config()
                if not hw_auto.is_local_ai_ready(cur_cfg):
                    self._send_json(400, {
                        "ok": False,
                        "error": "Instale a IA Local em IA/PC antes de ativar o modo Local.",
                    })
                    return
            saved = cfg.save_config(body)
            if "language" in body:
                v_eng.clear_tts_cache()
            if "ai_mode" in body or "ollama_url" in body:
                hw_auto.invalidate_ollama_cache()
            if str(body.get("voice_engine") or saved.get("voice_engine") or "").strip().lower() == "gemini_dani":
                try:
                    from jarvis_core import voicestudio_clone as vs_clone
                    if vs_clone.is_available("dani"):
                        vs_clone.warmup_async("dani")
                except Exception:
                    pass
            self._send_json(200, {"ok": True, "config": saved})
            return

        if path == "/api/brain/routing":
            saved = ccm.save_brain_routing(body)
            cfg.save_config({"brain_mode": saved["brain_mode"]})
            self._send_json(200, {"ok": True, **saved, "agy_cli": bool(hw_auto.find_agy_cli())})
            return

        if path == "/api/antigravity/stop":
            res_s = agy_jm.stop_active_job(save_current_scene=bool(body.get("save", True)), reason="hud_stop")
            self._send_json(200, res_s)
            return

        if path == "/api/software/activate":
            res_a = ccm.activate_software(
                str(body.get("software_id") or "solidcraft"),
                project_name=str(body.get("project_name") or ""),
                launch=bool(body.get("launch", False)),
            )
            self._send_json(200 if res_a.get("ok") else 400, res_a)
            return

        if path == "/api/solidcraft/hide_sketches":
            try:
                from jarvis_plugins import _solidcraft_engine as sceng
                res_h = sceng.hide_live_sketches_and_frame(save_slug=str(body.get("slug") or ""))
                self._send_json(200, res_h)
            except Exception as exc:
                self._send_json(200, {"ok": False, "message": str(exc)})
            return

        if path == "/api/plugins/toggle":
            res_p = prun.toggle_plugin(str(body.get("name") or ""), bool(body.get("enabled", True)))
            self._send_json(200, res_p)
            return

        if path == "/api/central/permissions":
            raw_p = body.get("permissions") if isinstance(body.get("permissions"), dict) else body
            saved_p = perms_mod.save_permissions(raw_p)
            self._send_json(200, {
                "ok": True,
                "permissions": saved_p,
                "message": "Permissões salvas e sincronizadas!",
            })
            return

        if path == "/api/central/self_contact":
            from jarvis_plugins import contacts_book as cbook
            prof = cbook.set_self_profile(
                name=str(body.get("name") or ""),
                phone=str(body.get("phone") or ""),
                email=str(body.get("email") or ""),
            )
            rlog.log_event("contacts", f"self_contact updated name={prof['name']} has_phone={bool(prof['phone'])}")
            self._send_json(200, {"ok": True, "self_contact": prof, "message": "Meu WhatsApp salvo com sucesso!"})
            return

        if path == "/api/music/pick_folder":
            if not remote_acc.is_localhost_ip(client_ip):
                self._send_json(403, {"ok": False, "error": "Seletor de pasta disponível apenas no PC local."})
                return
            res_pf = win_int.pick_folder_dialog(title="Selecionar pasta de músicas MP3 / WAV / FLAC / Partituras")
            if not res_pf.get("ok") or not res_pf.get("path"):
                self._send_json(200, res_pf)
                return
            chosen_dir = str(res_pf["path"]).strip()
            cfg.save_config({"music_library_dir": chosen_dir})
            idx = gmusic.scan_library(force=True)
            self._send_json(200, {
                "ok": True,
                "library_dir": idx.get("library_dir") or chosen_dir,
                "total_tracks": int(idx.get("total_tracks") or 0),
                "genres": list(idx.get("genres") or []),
            })
            return

        if path == "/api/music/config":
            new_dir = str(body.get("music_library_dir") or "").strip()
            cfg.save_config({"music_library_dir": new_dir})
            idx = gmusic.scan_library(force=True)
            self._send_json(200, {
                "ok": True,
                "library_dir": idx.get("library_dir") or "",
                "total_tracks": int(idx.get("total_tracks") or 0),
                "genres": list(idx.get("genres") or []),
            })
            return

        if path == "/api/central/notes":
            from jarvis_plugins import reminders_notes as rn
            act = str(body.get("action") or "list_notes").strip().lower()
            if act in ("add_note", "add_reminder", "notify_windows") and not perms_mod.is_allowed("dia_a_dia"):
                self._send_json(403, {
                    "ok": False,
                    "error": "Permissão 'Lembretes, notas, Office e som' está desativada na Central Moderna.",
                })
                return
            msg = rn.run(body)
            data = rn.load_store()
            self._send_json(200, {
                "ok": True,
                "message": msg,
                "notes": data.get("notes") or [],
                "reminders": data.get("reminders") or [],
            })
            return

        if path == "/api/memory/note":
            if not perms_mod.is_allowed("arquivos_write"):
                self._send_json(403, {
                    "ok": False,
                    "error": "Nível de acesso a arquivos bloqueia gravação (ajuste em Permissões Granulares).",
                })
                return
            res_n = mstore.add_note(
                str(body.get("title") or "Nota"),
                str(body.get("content") or ""),
                str(body.get("folder") or ""),
                vault_id=str(body.get("vault") or ""),
            )
            self._send_json(200, res_n)
            return

        if path == "/api/memory/facts":
            try:
                fact = ltmem.add_fact(
                    str(body.get("key") or ""),
                    str(body.get("value") or ""),
                    category=str(body.get("category") or "fact"),
                )
                self._send_json(200, {"ok": True, "fact": fact, "facts": ltmem.list_facts(limit=250)})
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            return

        if path == "/api/memory/facts/delete":
            if body.get("clear"):
                cnt = ltmem.clear_facts()
                self._send_json(200, {"ok": True, "cleared": cnt, "facts": []})
                return
            ok_d = ltmem.delete_fact(str(body.get("id") or ""))
            self._send_json(200, {"ok": ok_d, "facts": ltmem.list_facts(limit=250)})
            return

        if path == "/api/memory/import_folder":
            folder = str(body.get("folder_path") or body.get("path") or "").strip()
            if not folder:
                folder = str(cfg.load_config().get("gemini_memory_dir") or "").strip()
            res_imp = ltmem.import_memory_folder(folder)
            self._send_json(200 if res_imp.get("ok") else 400, res_imp)
            return

        if path == "/api/system/pick_folder":
            if not remote_acc.is_localhost_ip(client_ip):
                self._send_json(403, {"ok": False, "error": "Seletor de pasta disponível apenas no PC local."})
                return
            dlg_title = str(body.get("title") or "Selecionar pasta de memória do Gemini").strip()
            res_pf = win_int.pick_folder_dialog(title=dlg_title)
            if res_pf.get("ok") and res_pf.get("path"):
                skey = str(body.get("save_key") or "").strip()
                if skey in ("gemini_memory_dir", "music_library_dir", "voice_clone_source_dir"):
                    cfg.save_config({skey: res_pf["path"]})
            self._send_json(200 if res_pf.get("ok") else 400, res_pf)
            return

        if path == "/api/remote/enable":
            if not remote_acc.is_localhost_ip(client_ip):
                self._send_json(403, {"ok": False, "error": "Ative o Acesso Remoto apenas pelo PC local."})
                return
            base_port = int(self.server.server_address[1]) if hasattr(self, "server") else 11440
            self._send_json(200, remote_acc.enable(TacticalHandler, base_port=base_port))
            return

        if path == "/api/remote/rotate":
            if not remote_acc.is_localhost_ip(client_ip):
                self._send_json(403, {"ok": False, "error": "Apenas pelo PC local."})
                return
            self._send_json(200, remote_acc.rotate_key())
            return

        if path == "/api/remote/disable":
            if not remote_acc.is_localhost_ip(client_ip):
                self._send_json(403, {"ok": False, "error": "Apenas pelo PC local."})
                return
            self._send_json(200, remote_acc.disable())
            return

        if path == "/api/system/shortcut":
            if not remote_acc.is_localhost_ip(client_ip):
                self._send_json(403, {"ok": False, "error": "Apenas pelo PC local."})
                return
            res_sc = win_int.create_desktop_shortcut()
            self._send_json(200 if res_sc.get("ok") else 400, res_sc)
            return

        if path == "/api/system/autostart":
            if not remote_acc.is_localhost_ip(client_ip):
                self._send_json(403, {"ok": False, "error": "Apenas pelo PC local."})
                return
            res_as = win_int.set_autostart(bool(body.get("enabled", False)))
            self._send_json(200 if res_as.get("ok") else 400, res_as)
            return

        if path == "/api/brief/morning":
            res_mb = mbrief.build_morning_brief(mark_shown=bool(body.get("mark_shown", True)))
            self._send_json(200, res_mb)
            return

        if path == "/api/chat/upload":
            import base64 as _b64
            raw_name = str(body.get("filename") or "arquivo.bin")
            safe_name = re.sub(r"[^A-Za-z0-9._\-]+", "_", Path(raw_name).name)[:96] or "arquivo.bin"
            data_b64 = str(body.get("data_b64") or "").strip()
            if "," in data_b64 and data_b64.startswith("data:"):
                data_b64 = data_b64.split(",", 1)[1]
            if not data_b64:
                self._send_json(400, {"ok": False, "error": "Arquivo vazio."})
                return
            try:
                blob = _b64.b64decode(data_b64, validate=False)
            except Exception:
                self._send_json(400, {"ok": False, "error": "Codificação base64 inválida."})
                return
            if len(blob) > 15 * 1024 * 1024:
                self._send_json(413, {"ok": False, "error": "Arquivo acima do limite de 15 MB."})
                return
            up_dir = cfg.DATA_DIR / "uploads"
            up_dir.mkdir(parents=True, exist_ok=True)
            fp = up_dir / safe_name
            fp.write_bytes(blob)
            ext = fp.suffix.lower()
            size_kb = round(len(blob) / 1024.0, 1)
            prompt = str(body.get("prompt") or "").strip()

            # Images: optional immediate vision analysis
            if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"):
                mime_img = str(body.get("mime_type") or f"image/{'jpeg' if ext in ('.jpg', '.jpeg') else ext.lstrip('.')}")
                summary = f"Imagem '{safe_name}' recebida ({size_kb} KB)."
                if cfg.has_gemini_api_key():
                    q_img = prompt or "Descreva de forma objetiva em português do Brasil o que aparece nesta imagem."
                    ok_v, txt_v, mod_v = gclient.analyze_image(blob, q_img, mime_type=mime_img)
                    if ok_v:
                        summary = txt_v
                    rlog.log_event("upload", f"image={safe_name} vision_ok={ok_v} model={mod_v}")
                self._send_json(200, {"ok": True, "kind": "image", "filename": safe_name, "size_kb": size_kb, "summary": summary, "path": str(fp)})
                return

            # Documents / Code / Data: clean text extraction
            text_exts = {".txt", ".md", ".py", ".js", ".ts", ".json", ".csv", ".html", ".css", ".xml", ".yaml", ".yml", ".log", ".sql", ".ini", ".bat", ".ps1"}
            extracted = ""
            if ext in text_exts:
                extracted = blob.decode("utf-8", errors="replace")[:6000]
            elif ext == ".docx":
                try:
                    import docx as _docx  # type: ignore
                    d = _docx.Document(str(fp))
                    extracted = "\n".join(par.text for par in d.paragraphs)[:6000]
                except Exception:
                    extracted = ""
            elif ext == ".xlsx":
                try:
                    import openpyxl as _opx  # type: ignore
                    wb = _opx.load_workbook(str(fp), data_only=True)
                    ws = wb.active
                    rows = [" | ".join("" if v is None else str(v) for v in row) for row in ws.iter_rows(values_only=True, max_row=40)]
                    extracted = "\n".join(rows)[:6000]
                except Exception:
                    extracted = ""
            elif ext == ".pptx":
                try:
                    from pptx import Presentation as _Prs  # type: ignore
                    prs = _Prs(str(fp))
                    parts = [sh.text.strip() for sl in prs.slides for sh in sl.shapes if getattr(sh, "has_text_frame", False) and sh.text.strip()]
                    extracted = "\n".join(parts)[:6000]
                except Exception:
                    extracted = ""
            if extracted:
                self._send_json(200, {
                    "ok": True,
                    "kind": "document",
                    "filename": safe_name,
                    "size_kb": size_kb,
                    "summary": f"Arquivo '{safe_name}' carregado ({size_kb} KB, {len(extracted)} caracteres lidos).",
                    "extracted_text": extracted,
                    "path": str(fp),
                })
                return

            self._send_json(200, {
                "ok": True,
                "kind": "media" if ext in (".mp3", ".wav", ".ogg", ".flac", ".m4a", ".mp4", ".mov", ".webm", ".mkv") else "file",
                "filename": safe_name,
                "size_kb": size_kb,
                "format": ext.lstrip(".").upper() or "FILE",
                "summary": f"Arquivo '{safe_name}' salvo ({size_kb} KB).",
                "path": str(fp),
            })
            return

        if path == "/api/gpu/purge":
            app_cfg = cfg.load_config()
            ol_url = str(app_cfg.get("ollama_url") or "http://127.0.0.1:11434").rstrip("/")
            ol = hw_auto._ollama_status(ol_url)
            unloaded = []
            for m in ol.get("loaded_models") or []:
                mname = m.get("name")
                if not mname:
                    continue
                try:
                    req = urllib.request.Request(
                        f"{ol_url}/api/generate",
                        data=json.dumps({"model": mname, "keep_alive": 0, "prompt": ""}).encode("utf-8"),
                        method="POST", headers={"Content-Type": "application/json"},
                    )
                    urllib.request.urlopen(req, timeout=8).read()
                    unloaded.append(mname)
                except Exception:
                    pass
            hw_auto.invalidate_ollama_cache()
            self._send_json(200, {"ok": True, "unloaded": unloaded, "message": f"VRAM liberada! Modelos descarregados: {len(unloaded)}."})
            return

        if path == "/api/gpu/ignition":
            app_cfg = cfg.load_config()
            ol_url = str(app_cfg.get("ollama_url") or "http://127.0.0.1:11434").rstrip("/")
            ol = hw_auto._ollama_status(ol_url)
            if not ol["installed"]:
                self._send_json(400, {"ok": False, "error": "Ollama ainda não está instalado. Use o painel IA/PC para instalar com 1 clique ou use a Nuvem Gratuita (Gemini)."})
                return
            if not ol["running"]:
                subprocess.Popen(
                    [ol["binary"] or "ollama", "serve"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0),
                )
                import time
                for _ in range(3):
                    time.sleep(0.5)
                    ol = hw_auto._ollama_status(ol_url)
                    if ol["running"]:
                        break
            if ol["running"] and (ol.get("models") or []):
                cfg.save_config({"local_ai_installed": True})
            hw_auto.invalidate_ollama_cache()
            self._send_json(200, {"ok": True, "message": "Ollama local iniciado (ou já em execução)."})
            return

        if path == "/api/tts":
            try:
                app_cfg = cfg.load_config()
                req_ai = str(body.get("ai_mode") or "").strip().lower()
                if req_ai in ("cloud_free", "online"):
                    ai_m = "cloud_free"
                else:
                    ol = hw_auto._ollama_status_cached(str(app_cfg.get("ollama_url") or "http://127.0.0.1:11434"))
                    eff_mode, local_ready = _effective_ai_mode(app_cfg, ol)
                    if req_ai in ("local", "hybrid_light", "workstation_pro") and local_ready:
                        ai_m = req_ai
                    else:
                        ai_m = eff_mode
                req_v = str(body.get("voice") or "").strip()
                vkey = req_v if req_v in v_eng.VOICE_CATALOG else str(app_cfg.get("voice_engine") or "gemini_charon")
                audio, mime, voice_used, fb, reason = v_eng.synthesize_with_info(str(body.get("text") or ""), vkey, ai_mode=ai_m)
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(audio)))
                self.send_header("X-Voice-Used", voice_used)
                self.send_header("X-Voice-Fallback", "1" if fb else "0")
                self.send_header("X-Voice-Reason", str(reason or ""))
                self.end_headers()
                self.wfile.write(audio)
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            return

        if path == "/api/voices/clone/tempo":
            try:
                tempo = max(1.00, min(1.30, float(body.get("tempo") or 1.14)))
            except (TypeError, ValueError):
                tempo = 1.14
            cfg.save_config({"dani_voice_tempo": round(tempo, 2)})
            v_eng.clear_tts_cache()
            # Invalidate cached sample so next preview reflects the new cadence
            (cfg.DATA_DIR / "voice_samples" / "gemini_dani.wav").unlink(missing_ok=True)
            self._send_json(200, {"ok": True, "dani_voice_tempo": round(tempo, 2)})
            return

        if path == "/api/voices/clone/warmup":
            from jarvis_core import voicestudio_clone as vs_clone
            ok_w = vs_clone.warmup_async("dani")
            self._send_json(200, {"ok": ok_w, "status": vs_clone.get_status("dani")})
            return

        if path == "/api/voices/clone/folder":
            if not remote_acc.is_localhost_ip(client_ip):
                self._send_json(403, {"ok": False, "error": "Disponível apenas no PC local."})
                return
            folder_val = str(body.get("folder_path") or "").strip()
            if body.get("pick") or not folder_val:
                res_pf = win_int.pick_folder_dialog(title="Selecionar pasta com áudios da voz clonada")
                if not res_pf.get("ok") or not res_pf.get("path"):
                    self._send_json(200, res_pf)
                    return
                folder_val = str(res_pf["path"]).strip()
            fp = Path(folder_val).expanduser()
            if not fp.is_dir():
                self._send_json(400, {"ok": False, "error": f"Pasta não encontrada: {folder_val}"})
                return
            audio_exts = {".wav", ".m4a", ".mp3", ".ogg", ".opus", ".flac"}
            audio_files = sorted(p.name for p in fp.iterdir() if p.is_file() and p.suffix.lower() in audio_exts)
            cfg.save_config({"voice_clone_source_dir": str(fp.resolve())})
            self._send_json(200, {
                "ok": True,
                "folder_path": str(fp.resolve()),
                "audio_files": audio_files[:50],
                "audio_count": len(audio_files),
                "message": (
                    f"Pasta salva! {len(audio_files)} arquivo(s) de áudio encontrados."
                    if audio_files
                    else "Pasta salva! (Adicione arquivos .wav, .m4a, .mp3 ou .ogg nessa pasta.)"
                ),
            })
            return

        if path == "/api/voices/clone/cloud":
            if not remote_acc.is_localhost_ip(client_ip):
                self._send_json(403, {"ok": False, "error": "Disponível apenas no PC local."})
                return
            prov = str(body.get("provider") or "").strip().lower()
            vid = str(body.get("voice_id") or "").strip()
            akey = str(body.get("api_key") or "").strip()
            if prov == "clear":
                cfg.save_config({"cloud_clone_provider": "", "cloud_clone_voice_id": ""})
                cfg.save_secrets({"cloud_clone_api_key": ""})
                self._send_json(200, {"ok": True, "cleared": True})
                return
            cfg.save_config({"cloud_clone_provider": prov, "cloud_clone_voice_id": vid})
            if akey:
                cfg.save_secrets({"cloud_clone_api_key": akey})
            self._send_json(200, {"ok": True, "cloud_provider": prov, "cloud_voice_id": vid, "cloud_key_configured": bool(akey or cfg.load_secrets().get("cloud_clone_api_key"))})
            return

        if path == "/api/senses/video":
            from jarvis_core import media_senses as msenses
            src = str(body.get("source") or body.get("path") or "latest").strip()
            q = str(body.get("question") or "").strip()
            b64 = str(body.get("data_base64") or "").strip()
            if b64:
                raw_name = os.path.basename(str(body.get("filename") or "upload.mp4"))
                ext = Path(raw_name).suffix.lower()
                if ext not in msenses.VIDEO_EXTS:
                    self._send_json(400, {"ok": False, "error": f"Formato de vídeo não suportado: {ext}"})
                    return
                msenses.MEDIA_DIR.mkdir(parents=True, exist_ok=True)
                fp = msenses.MEDIA_DIR / f"up_{int(time.time())}{ext}"
                fp.write_bytes(base64.b64decode(b64))
                src = str(fp)
            res_v = msenses.analyze_video(src, question=q)
            self._send_json(200 if res_v.get("ok") else 400, res_v)
            return

        if path == "/api/senses/video/ask":
            from jarvis_core import media_senses as msenses
            res_a = msenses.ask_about_video(str(body.get("media_name") or ""), str(body.get("question") or ""))
            self._send_json(200 if res_a.get("ok") else 400, res_a)
            return

        if path == "/api/senses/audio":
            from jarvis_core import media_senses as msenses
            b64 = str(body.get("data_base64") or "").strip()
            q = str(body.get("question") or "").strip()
            mime = str(body.get("mime_type") or "audio/webm").strip()
            if b64:
                ext = ".webm" if "webm" in mime else (".wav" if "wav" in mime else (".m4a" if "m4a" in mime or "mp4" in mime else ".mp3"))
                msenses.MEDIA_DIR.mkdir(parents=True, exist_ok=True)
                fp = msenses.MEDIA_DIR / f"tmp_aud_{int(time.time())}{ext}"
                fp.write_bytes(base64.b64decode(b64))
            else:
                found = msenses.find_latest_media("audio")
                if not found:
                    self._send_json(400, {"ok": False, "error": "Nenhum áudio encontrado ou enviado."})
                    return
                fp = found
                mime = mimetypes.guess_type(str(fp))[0] or mime
            res_au = msenses.analyze_raw_audio(fp, question=q, mime_type=mime)
            self._send_json(200 if res_au.get("ok") else 400, res_au)
            return

        if path == "/api/lessons/learn_video":
            from jarvis_core import lesson_engine as leng, media_senses as msenses
            b64 = str(body.get("data_base64") or "").strip()
            is_live = bool(body.get("is_live_recording", True))
            hint = str(body.get("hint") or "").strip()
            if b64:
                raw_name = os.path.basename(str(body.get("filename") or "lesson.webm"))
                ext = Path(raw_name).suffix.lower()
                if ext not in msenses.VIDEO_EXTS:
                    ext = ".webm"
                msenses.MEDIA_DIR.mkdir(parents=True, exist_ok=True)
                fp = msenses.MEDIA_DIR / f"tmp_lesson_{int(time.time())}{ext}"
                fp.write_bytes(base64.b64decode(b64))
            else:
                src_p = str(body.get("path") or "latest").strip()
                if src_p == "latest":
                    found = msenses.find_latest_media("video")
                    if not found:
                        self._send_json(400, {"ok": False, "error": "Nenhum vídeo recente encontrado."})
                        return
                    fp = found
                else:
                    fp = Path(src_p)
            res_l = leng.learn_lesson_from_video(fp, is_live_recording=is_live, hint=hint)
            self._send_json(200 if res_l.get("ok") else 400, res_l)
            return

        if path == "/api/lessons/delete":
            from jarvis_core import lesson_engine as leng
            ok_d = leng.delete_lesson(str(body.get("id") or body.get("name") or ""))
            self._send_json(200 if ok_d else 404, {"ok": ok_d})
            return

        if path == "/api/lessons/run":
            from jarvis_core import lesson_engine as leng
            res_r = leng.start_lesson_run(str(body.get("id") or body.get("name") or "latest"), override_input=str(body.get("override_input") or ""))
            self._send_json(200 if res_r.get("ok") else 400, res_r)
            return

        if path == "/api/lessons/stop":
            from jarvis_core import lesson_engine as leng
            self._send_json(200, leng.stop_active_run())
            return

        if path == "/api/chat":
            self._handle_chat(body)
            return

        self._send_json(404, {"error": f"Endpoint desconhecido: {path}"})

    def _handle_chat(self, body: dict[str, Any]) -> None:
        app_cfg = cfg.load_config()
        messages = list(body.get("messages") or [])
        last_user = next((str(m.get("content") or "") for m in reversed(messages) if m.get("role") == "user"), "")
        req_style = str(body.get("mode") or app_cfg.get("chat_style") or "auto").strip().lower()
        cwd = str(body.get("cwd") or cfg.get_workspace_dir(app_cfg))
        ol_url = str(app_cfg.get("ollama_url") or "http://127.0.0.1:11434")
        req_ai = str(body.get("ai_mode") or "").strip().lower()
        ol: dict[str, Any] | None = None
        if req_ai in ("cloud_free", "online"):
            ai_mode, local_ready = "cloud_free", False
        else:
            ol = hw_auto._ollama_status_cached(ol_url)
            eff_mode, local_ready = _effective_ai_mode(app_cfg, ol)
            if req_ai in ("local", "hybrid_light", "workstation_pro") and local_ready:
                ai_mode = req_ai
            else:
                ai_mode = eff_mode

        # Direct actions / Voice switch / 3-Brain Antigravity streaming delegation
        act = _try_direct_action(last_user, cwd=cwd, ai_mode=ai_mode)
        if act and act.get("handled"):
            rlog.log_event("chat_action", f"model={act.get('model')} badge={act.get('badge')} msg={last_user[:120]}")
            routing: dict[str, Any] = {"tier": "fast", "model": act["model"], "badge": act["badge"]}
            if act.get("set_voice"):
                routing["set_voice"] = act["set_voice"]
            self._send_ndjson([
                {"routing": routing},
                {"message": {"role": "assistant", "content": act["reply"]}, "done": True},
            ])
            return

        eff_style = resolve_chat_style_mode(req_style, last_user)
        sys_prompt = _build_system_prompt(eff_style, app_cfg, user_query=last_user)
        if eff_style == "research" and last_user and perms_mod.is_allowed("internet"):
            web_ctx = cexec.quick_web_context(last_user, max_results=4)
            if web_ctx:
                sys_prompt += "\n\n" + web_ctx
        has_gem = cfg.has_gemini_api_key()
        local_only = local_ready and ai_mode in ("local", "hybrid_light", "workstation_pro")
        prefer_cloud = not local_only

        def _get_ol() -> dict[str, Any]:
            nonlocal ol
            if ol is None:
                ol = hw_auto._ollama_status_cached(ol_url)
            return ol

        # 1) Cloud-first TRUE SSE token streaming (+ memory_refs for 3D Galaxy fly-to + [CMD:...] tag hand-off)
        if prefer_cloud and has_gem:
            mem_refs = []
            try:
                sr_m = ltmem.search_memory(last_user, max_results=6)
                for h in (sr_m.get("results") or []):
                    mem_refs.append({"id": str(h.get("id") or ""), "title": str(h.get("title") or "")[:80]})
            except Exception:
                pass
            emitted_cloud = False
            full_reply_buf = ""
            try:
                for delta, mod in gclient.stream_chat(messages[-16:], system_instruction=sys_prompt):
                    full_reply_buf += delta
                    # Hold initial `[CMD:` prefix so structured tags are never spoken aloud!
                    if not emitted_cloud and full_reply_buf.lstrip().startswith("[CMD"):
                        continue
                    if not emitted_cloud:
                        emitted_cloud = True
                        self._begin_ndjson_stream()
                        routing_ev: dict[str, Any] = {
                            "tier": "cloud",
                            "model": mod,
                            "badge": f"[☁ GEMINI ONLINE FREE · {eff_style.upper()}]",
                            "style": eff_style,
                        }
                        if mem_refs:
                            routing_ev["memory_refs"] = mem_refs
                        if not self._write_ndjson_event({"routing": routing_ev}):
                            return
                        if not self._write_ndjson_event({"message": {"role": "assistant", "content": full_reply_buf}}):
                            return
                        continue
                    if not self._write_ndjson_event({"message": {"role": "assistant", "content": delta}}):
                        return
                if not emitted_cloud and full_reply_buf.strip():
                    cmd_res = cexec.handle_semantic_cmd_tag(full_reply_buf)
                    if cmd_res:
                        self._send_ndjson([
                            {"routing": {"tier": "fast", "model": cmd_res["model"], "badge": cmd_res["badge"]}},
                            {"message": {"role": "assistant", "content": cmd_res["reply"]}, "done": True},
                        ])
                        return
                    self._send_ndjson([
                        {"routing": {"tier": "cloud", "model": "gemini", "badge": f"[☁ GEMINI ONLINE FREE · {eff_style.upper()}]", "memory_refs": mem_refs}},
                        {"message": {"role": "assistant", "content": full_reply_buf}, "done": True},
                    ])
                    return
                if emitted_cloud:
                    self._write_ndjson_event({"message": {"role": "assistant", "content": ""}, "done": True})
                    return
            except Exception:
                if emitted_cloud:
                    self._write_ndjson_event({"message": {"role": "assistant", "content": ""}, "done": True})
                    return

        ol_info = _get_ol()
        # 2) Local mode standby guard
        if local_only and not (ol_info["running"] and ol_info["models"]):
            self._send_ndjson([
                {"routing": {"tier": "local", "model": "local_offline", "badge": "[⚡ IA LOCAL · STANDBY]", "style": eff_style}},
                {"message": {"role": "assistant", "content": (
                    "Modo IA Local ativo, mas o Ollama está parado ou sem modelos baixados. "
                    "Clique em GPU e IGNITION ou instale um modelo em IA e PC."
                )}, "done": True},
            ])
            return

        # 3) Local Ollama TRUE token streaming
        if ol_info["running"] and ol_info["models"]:
            lm = _pick_local_model(eff_style, app_cfg, ol_info["models"])
            badge_l = f"[FALLBACK LOCAL · {lm}]" if (prefer_cloud and has_gem) else f"[⚡ LOCAL · {lm}]"
            emitted_local = False
            err_l = ""
            try:
                for delta in _ollama_chat_iter(lm, [{"role": "system", "content": sys_prompt}] + messages[-12:], ol_url):
                    if not emitted_local:
                        emitted_local = True
                        self._begin_ndjson_stream()
                        if not self._write_ndjson_event({
                            "routing": {"tier": "local", "model": lm, "badge": badge_l, "style": eff_style}
                        }):
                            return
                    if not self._write_ndjson_event({"message": {"role": "assistant", "content": delta}}):
                        return
                if emitted_local:
                    self._write_ndjson_event({"message": {"role": "assistant", "content": ""}, "done": True})
                    return
                err_l = "Ollama retornou resposta vazia."
            except Exception as exc:
                if emitted_local:
                    self._write_ndjson_event({"message": {"role": "assistant", "content": ""}, "done": True})
                    return
                err_l = str(exc)[:220]

            if not prefer_cloud and has_gem:
                ok, txt, mod, _ = gclient.generate_chat(messages[-16:], system_instruction=sys_prompt)
                if ok:
                    self._send_ndjson([
                        {"routing": {"tier": "cloud", "model": mod, "badge": f"[FALLBACK NUVEM · {mod}]", "style": eff_style}},
                        {"message": {"role": "assistant", "content": txt}, "done": True},
                    ])
                    return
            self._send_ndjson([
                {"routing": {"tier": "local", "model": "none", "badge": "[ERRO]", "style": eff_style}},
                {"message": {"role": "assistant", "content": f"Erro no Ollama: {err_l}"}, "done": True},
            ])
            return

        # 4) Cloud error or onboarding
        if has_gem:
            reply = "Não foi possível contatar o Gemini Online agora. Verifique sua chave gratuita no ícone IA e PC."
            used_model, badge, tier = "none", "[SEM PROVEDOR]", "cloud"
        else:
            reply = (
                "Bem-vindo ao JARVIS Tactical Clean HUD versão 3.4. "
                "Para começar a conversar com voz online ultra-fluida, clique no ícone IA e PC na barra lateral esquerda "
                "e ative sua chave gratuita da API Gemini (ou instale a IA local no Ollama se o seu PC tiver GPU dedicada)."
            )
            used_model, badge, tier = "onboarding", "[CONFIGURAÇÃO INICIAL]", "cloud"

        self._send_ndjson([
            {"routing": {"tier": tier, "model": used_model, "badge": badge, "style": eff_style}},
            {"message": {"role": "assistant", "content": reply}, "done": True},
        ])

    def _begin_ndjson_stream(self) -> None:
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()

    def _write_ndjson_event(self, event: dict[str, Any]) -> bool:
        raw = (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            self.wfile.write(raw)
            self.wfile.flush()
            return True
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError, OSError):
            return False

    def _send_ndjson(self, events: list[dict[str, Any]]) -> None:
        raw = ("\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n").encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)


def main(argv: list[str] | None = None) -> int:
    app_cfg = cfg.load_config()
    p = argparse.ArgumentParser(description="JARVIS Tactical Clean HUD Server")
    p.add_argument("--host", default=str(app_cfg.get("host") or "127.0.0.1"))
    p.add_argument("--port", type=int, default=int(app_cfg.get("port") or 11440))
    args = p.parse_args(argv)

    # Pre-discover plugins safely
    loaded = prun.discover_plugins(force=True)
    if str(app_cfg.get("voice_engine") or "").strip().lower() == "gemini_dani":
        try:
            from jarvis_core import voicestudio_clone as vs_clone
            if vs_clone.is_available("dani"):
                vs_clone.warmup_async("dani")
                rlog.log_event("voicestudio", "pre-warming cloned Dani voice on GPU at startup")
        except Exception:
            pass
    rlog.log_event("server", f"starting JARVIS Tactical Clean v3.4.0 on http://{args.host}:{args.port} ({len(loaded)} plugins)")
    server = ThreadingHTTPServer((args.host, args.port), TacticalHandler)
    print(f"[JARVIS Tactical Clean v3.4.0] Listening on http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
