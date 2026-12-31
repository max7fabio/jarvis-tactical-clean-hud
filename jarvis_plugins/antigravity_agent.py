"""
Antigravity-style Autonomous Local Task Agent for JARVIS (JARVIS Tactical).
Runs 100% locally against Ollama (127.0.0.1:11434/v1) using qwen2.5-coder:14b / qwen3:14b.
Capable of multi-step planning, reading/writing/editing files, running PowerShell commands,
verifying outputs, fixing errors automatically, or delegating to Qwen Code / OpenCode CLI.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any

OLLAMA_CHAT_URL = "http://127.0.0.1:11434/v1/chat/completions"
DEFAULT_AGENT_MODEL = "qwen3:14b"
DEFAULT_CODER_MODEL = "qwen2.5-coder:14b"
from jarvis_core import config as _jcfg
DEFAULT_WORKSPACE = str(_jcfg.get_workspace_dir())
MAX_AGENT_STEPS = 12

PLUGIN = {
    "name": "antigravity_agent",
    "tier": "core",
    "brief": (
        "Cérebro Pro Antigravity em segundo plano (com barra ao vivo + voz + STOP): "
        "CAD 3D/2D, Pesquisas, Tarefas Locais, Serviços Gerais, Edição de Vídeo e Código."
    ),
    "description": (
        "Passa o controle do cérebro para o Antigravity (agy.EXE real) em SEGUNDO PLANO com barra de progresso ao vivo e voz! "
        "action='start' inicia e retorna imediatamente (~0.2s) enviando atualizações de progresso e resumo final por voz. "
        "action='stop' PARA imediatamente a tarefa em andamento (e no SolidCraft preserva o modelo e oculta esboços). "
        "action='status' consulta o progresso atual. Domínios: solidcraft, cadcraft, catia, autocad, blender, video_edit, research, local_tasks, general, code."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["start", "status", "stop"],
                "description": "start (inicia em segundo plano sem bloquear a voz), status (progresso atual), stop (para imediatamente e preserva o modelo).",
            },
            "task": {
                "type": "STRING",
                "description": "Descrição completa do projeto, pesquisa, tarefa local, serviço geral, vídeo ou código (obrigatório em action='start').",
            },
            "domain": {
                "type": "STRING",
                "enum": ["auto", "solidcraft", "cadcraft", "catia", "autocad", "blender", "video_edit", "research", "local_tasks", "general", "code"],
                "description": "Domínio técnico em que o Antigravity assume o cérebro (padrão: auto).",
            },
            "project_name": {
                "type": "STRING",
                "description": "Nome opcional do projeto (ex: mesa_redonda_vidro, galley_aeronave_ata25).",
            },
            "workspace": {
                "type": "STRING",
                "description": "Diretório de trabalho (padrão: G:\\Ollama Local).",
            },
            "engine": {
                "type": "STRING",
                "description": "agy (padrão: Antigravity CLI streaming) | auto | gemini | ollama | qwen_code | opencode",
            },
            "replace": {
                "type": "BOOLEAN",
                "description": "Use true SOMENTE quando o usuário pedir um projeto NOVO e DIFERENTE enquanto outro trabalho ainda estiver rodando (substitui o anterior). Padrão: false.",
            },
        },
        "required": [],
    },
}

_AGENT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "run_shell",
            "description": "Execute a PowerShell command on Windows 11 and return exit code, stdout, and stderr.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "PowerShell command to execute."},
                    "cwd": {"type": "string", "description": "Working directory (optional)."},
                    "timeout": {"type": "integer", "description": "Timeout in seconds (default 60)."},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read the contents of a text file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute or workspace-relative file path."},
                    "max_chars": {"type": "integer", "description": "Max characters to read (default 12000)."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a file with given text content (auto-creates parent dirs).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute or workspace-relative file path."},
                    "content": {"type": "string", "description": "Full file content to write."},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Replace an exact target text snippet in an existing file with replacement text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path to modify."},
                    "target": {"type": "string", "description": "Exact existing text to replace."},
                    "replacement": {"type": "string", "description": "Replacement text."},
                },
                "required": ["path", "target", "replacement"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files and folders inside a directory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Directory path (optional, defaults to workspace)."},
                },
            },
        },
    },
]


def _resolve_path(raw: str, workspace: Path) -> Path:
    p = Path(raw)
    return p if p.is_absolute() else (workspace / p)


def _exec_tool(name: str, args: dict[str, Any], workspace: Path) -> str:
    try:
        if name == "run_shell":
            cmd = str(args.get("command") or "").strip()
            if not cmd:
                return "Error: empty command"
            cwd = _resolve_path(str(args.get("cwd") or ""), workspace) if args.get("cwd") else workspace
            if not cwd.exists():
                cwd = workspace
            timeout = max(5, min(300, int(args.get("timeout") or 60)))
            res = subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd],
                cwd=str(cwd),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
            out = (res.stdout or "").strip()
            err = (res.stderr or "").strip()
            combined = f"EXIT_CODE: {res.returncode}"
            if out:
                combined += f"\nSTDOUT:\n{out[:6000]}"
            if err:
                combined += f"\nSTDERR:\n{err[:3000]}"
            return combined

        if name == "read_file":
            fp = _resolve_path(str(args.get("path") or ""), workspace)
            if not fp.is_file():
                return f"Error: file not found: {fp}"
            max_chars = int(args.get("max_chars") or 12000)
            txt = fp.read_text(encoding="utf-8", errors="replace")
            if len(txt) > max_chars:
                return txt[:max_chars] + f"\n... [truncated {len(txt) - max_chars} chars]"
            return txt

        if name == "write_file":
            fp = _resolve_path(str(args.get("path") or ""), workspace)
            content = str(args.get("content") or "")
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(content, encoding="utf-8")
            return f"OK: wrote {len(content)} chars to {fp}"

        if name == "edit_file":
            fp = _resolve_path(str(args.get("path") or ""), workspace)
            if not fp.is_file():
                return f"Error: file not found: {fp}"
            target = str(args.get("target") or "")
            replacement = str(args.get("replacement") or "")
            txt = fp.read_text(encoding="utf-8", errors="replace")
            if target not in txt:
                return f"Error: target snippet not found in {fp}"
            new_txt = txt.replace(target, replacement)
            fp.write_text(new_txt, encoding="utf-8")
            return f"OK: updated {fp}"

        if name == "list_dir":
            dp = _resolve_path(str(args.get("path") or ""), workspace) if args.get("path") else workspace
            if not dp.is_dir():
                return f"Error: directory not found: {dp}"
            entries = sorted(dp.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
            lines = [f"{'[DIR] ' if e.is_dir() else '[FILE]'} {e.name}" for e in entries[:150]]
            return "\n".join(lines) if lines else "(empty directory)"

        return f"Error: unknown tool '{name}'"
    except subprocess.TimeoutExpired:
        return "Error: command timed out"
    except Exception as exc:
        return f"Error executing {name}: {exc}"


def _pick_local_model() -> str:
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=3) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        names = [m.get("name", "") for m in data.get("models", [])]
        for preferred in (DEFAULT_AGENT_MODEL, DEFAULT_CODER_MODEL, "gemma4:12b"):
            if preferred in names:
                return preferred
        if names:
            return names[0]
    except Exception:
        pass
    return DEFAULT_AGENT_MODEL


def _parse_json_tool_call(text: str) -> list[dict[str, Any]]:
    """Fallback parser for models that emit tool calls as JSON text in content."""
    s = (text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\r?\n?", "", s)
        s = re.sub(r"\r?\n?```\s*$", "", s).strip()
    if not (s.startswith("{") and s.endswith("}")):
        return []
    try:
        obj = json.loads(s)
        if isinstance(obj, dict) and obj.get("name") in {"run_shell", "read_file", "write_file", "edit_file", "list_dir"}:
            return [
                {
                    "id": "call_fallback_1",
                    "type": "function",
                    "function": {
                        "name": obj["name"],
                        "arguments": json.dumps(obj.get("arguments") or {}),
                    },
                }
            ]
    except Exception:
        pass
    return []


def _call_gemini_step(messages: list[dict]) -> dict[str, Any]:
    """Run one ReAct agent step via Gemini (when user selects Gemini/Antigravity mode)."""
    from jarvis_core import gemini_client as _gemini

    tool_guide = (
        "You have these tools. To call a tool, reply ONLY with a single JSON object (no markdown):\n"
        '{"name": "run_shell", "arguments": {"command": "...", "cwd": "..."}}\n'
        '{"name": "read_file", "arguments": {"path": "..."}}\n'
        '{"name": "write_file", "arguments": {"path": "...", "content": "..."}}\n'
        '{"name": "edit_file", "arguments": {"path": "...", "target": "...", "replacement": "..."}}\n'
        '{"name": "list_dir", "arguments": {"path": "..."}}\n'
        "When the task is complete and verified, reply in plain Portuguese text (NOT JSON)."
    )
    transcript = [tool_guide]
    for m in messages:
        role = m.get("role", "user").upper()
        content = m.get("content") or ""
        if m.get("tool_calls"):
            content = json.dumps(m["tool_calls"], ensure_ascii=False)
        transcript.append(f"[{role}]\n{content}")

    reply = _gemini.text("\n\n".join(transcript), tier=_gemini.SMART, timeout_ms=60000)
    if not reply:
        raise RuntimeError("Gemini não retornou resposta")
    return {"choices": [{"message": {"content": reply}}]}


def _call_ollama(model: str, messages: list[dict], tools: list[dict]) -> dict[str, Any]:
    payload = {
        "model": model,
        "messages": messages,
        "tools": tools,
        "tool_choice": "auto",
        "temperature": 0.15,
        "stream": False,
        "keep_alive": "15m",
    }
    req = urllib.request.Request(
        OLLAMA_CHAT_URL,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer ollama"},
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _strip_think(text: str) -> str:
    return re.sub(r"<think>[\s\S]*?</think>", "", text or "", flags=re.IGNORECASE).strip()


def _find_agy_cli() -> str | None:
    """Locate Antigravity CLI (agy.EXE) across PATH and standard Windows install paths."""
    for name in ("agy", "agy.exe", "agy.cmd", "antigravity.cmd"):
        found = shutil.which(name)
        if found:
            return found
    for cand in (
        os.path.expandvars(r"%LOCALAPPDATA%\agy\bin\agy.EXE"),
        os.path.expandvars(r"%LOCALAPPDATA%\agy\bin\agy.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Antigravity\bin\agy.cmd"),
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Antigravity\bin\antigravity.cmd"),
    ):
        if cand and os.path.isfile(cand):
            return cand
    return None


def _infer_domain(task: str, explicit_domain: str = "") -> str:
    d = (explicit_domain or "").strip().lower()
    if d and d != "auto":
        return d
    low = (task or "").lower()
    if any(k in low for k in ("catia", "catpart", "catproduct", "catscript", "gsd")):
        return "catia"
    if any(k in low for k in ("cadcraft", "7979", "anatomy 3d")):
        return "cadcraft"
    if any(k in low for k in ("autocad", "ezdxf", "prancha iso", "iso a3")):
        return "autocad"
    if any(k in low for k in ("blender", "bpy")):
        return "blender"
    if any(k in low for k in ("vídeo", "video", "ffmpeg", "legenda", "shorts", "reels", "davinci", "premiere", "capcut", "mp4")):
        return "video_edit"
    if any(k in low for k in ("solidcraft", "7878", "mesa", "cadeira", "galpão", "galpao", "galley", "chapa", "superfície", "superficie", "tubo", "treliça", "trelica", "flange", "eixo", "engrenagem", "gabinete", "skate", "3d", "step", "stl")):
        return "solidcraft"
    if any(k in low for k in ("pesquis", "investig", "comparativo", "relatório", "relatorio", "estudo", "tendências", "tendencias", "benchmark", "mercado", "preços", "precos", "melhores", "especificação", "especificacao", "norma")):
        return "research"
    if any(k in low for k in ("pasta", "arquivo", "organizar", "renomear", "backup", "limpar", "powershell", "serviço", "servico", "processo", "instalar", "configurar", "planilha", "excel", "pdf", "word", "zip", "converter", "no pc")):
        return "local_tasks"
    if any(k in low for k in ("código", "codigo", "python", "script", "bug", "erro", "refator", "api", "html", "javascript", "typescript", "rust", "git", "servidor")):
        return "code"
    return "general"


def _build_takeover_brief(task: str, domain: str, project_name: str, workspace: Path) -> str:
    live_lines: list[str] = []
    try:
        from jarvis_plugins import _solidcraft_engine as _sceng
        lp = _sceng.detect_live_port()
        live_lines.append(f"- SolidCraft live MCP port: {lp if lp else 'STANDBY (headless only)'}")
    except Exception:
        pass
    try:
        from jarvis_plugins import _cadcraft_engine as _cceng
        live_lines.append(f"- CADCraft live port 7979: {'ONLINE' if _cceng.is_cadcraft_live(7979) else 'OFFLINE'}")
    except Exception:
        pass

    ctx_blk = ""
    try:
        from jarvis_core import cad_context
        ctx_blk = cad_context.build_active_prompt_block(max_chars=1800) or ""
    except Exception:
        pass

    domain_guides = {
        "solidcraft": (
            "PROIBIDO ler solidcraft.py, _solidcraft_engine.py ou app.ron, e PROIBIDO chamar HTTP http://127.0.0.1:7878/api/command!\n"
            "Use EXCLUSIVAMENTE o helper ultrarrápido `jarvis_core/solidcraft_quick.py` em 3 passos:\n"
            "  1) Inspecionar cena aberta e últimos arquivos .sc:\n"
            "     python \"jarvis_core/solidcraft_quick.py\" inspect\n"
            "     (Se o usuário referenciar um projeto salvo e a cena aberta estiver vazia, abra com: "
            "python \"jarvis_core/solidcraft_quick.py\" open \"<caminho.sc>\")\n"
            "  2) Escrever 1 ÚNICO script TypeScript em `G:\\Ollama Local\\SolidCraft_Projects\\_tmp_<slug>.ts` (SEM `import`/`export`!).\n"
            "     CONSTRUÇÃO AO VIVO POR ETAPAS (OBRIGATÓRIO em modo ao vivo :7878): NÃO divida em várias chamadas lentas! "
            "Coloque TODAS as constantes, dimensões e funções auxiliares no topo (ANTES da Etapa 1) e separe a modelagem em 3 a 6 etapas visuais "
            "com comentários exatos no início da linha:\n"
            "       // @etapa 1: Base e estrutura inicial\n"
            "       // @etapa 2: Pilares e corpo principal\n"
            "       // @etapa 3: Detalhes, furos e travamentos\n"
            "       // @etapa 4: Pintura, acabamento e grupos\n"
            "     Cada etapa NÃO deve depender de `const`/`let` declarados dentro de outra etapa (declare variáveis compartilhadas no topo!). "
            "O `solidcraft_quick.py run` executa automaticamente cada etapa ao vivo na tela do SolidCraft com enquadramento `view.home`, "
            "pausa visual de 0.85s, progresso no HUD e narração por voz — com apenas 1 check de interferência e 1 exportação no final! "
            "Você também pode chamar `liveFrame(true)` dentro do script se desejar enquadrar manualmente.\n"
            "  3) Executar, validar interferências B-Rep, ocultar esboços e exportar em 1 comando:\n"
            "     python \"jarvis_core/solidcraft_quick.py\" run \"G:\\Ollama Local\\SolidCraft_Projects\\_tmp_<slug>.ts\" --slug <slug> [--keep] [--headless]\n"
            "     (Use --keep ao adicionar peças à cena aberta. Para ocultar/enquadrar manualmente: `solidcraft_quick.py hide [--slug <slug>]`.)\n\n"
            "CHEAT SHEET DO TOOLKIT TS (já pré-injetado pelo solidcraft_quick.py — NÃO importe!):\n"
            "- boxAt([cx,cy,cz], L, W, H, name, op='new', target?)\n"
            "- cylAt([x,y,zBase], 'Z'|'X'|'Y'|[dx,dy,dz], diam, H, name, op='new', target?)\n"
            "- tube([x1,y1,z1], [x2,y2,z2], diam, name, op='new', target?)\n"
            "- coneBetween(a, b, d1, d2, name, op='new', target?)\n"
            "- sphereAt([cx,cy,cz], diam, name, op='new', target?)\n"
            "- torusAt([cx,cy,cz], major, minor, 'X'|'Y'|'Z', name)\n"
            "- hollowTube(a, b, outerDiam, wall, name) | hollowRectTube(center, L, W, H, wall, openAxis, name)\n"
            "- miterRectFrame(cx, cy, cz, outerL, outerW, tubeW, tubeH, wall, prefix='Quadro')\n"
            "- structFrame(plane, [{pts:[[x,y],...], closed?}], profile, corner='mitre', anchor='center', skName='SkStruct')\n"
            "- trimAngle(body, originPt, normalVec, end='auto')\n"
            "- addBasePlate(body, nrm, w, h, thick=10, holeD=11, pitchX?, pitchY?, bodyName?, near?)\n"
            "- addGusset(bodyA, nrmA, bodyB, nrmB, leg1, leg2, thick=8, clip=12, bodyName?, nearA?, nearB?)\n"
            "- addEndCap(body, nrm, thick=4, bodyName?, near?)\n"
            "- sheetBaseAndFlanges(ruleName, thick, lenX, widY, defaultH, edgesSpec, bodyName='ChapaBase', kFactor=0.44, bendRadius?)\n"
            "- sheetContourProfile(ruleName, thick, pts2d, dist, bodyName='PerfilChapa', flip=false, kFactor=0.44, bendRadius?)\n"
            "- paint([bodyNames], '#RRGGBB', metallic=0.2, roughness=0.45, opacity=1.0)\n"
            "- safeJoin(target, [tools]) | nestedGroup(groupName, [bodies], parentId?)\n"
            "- Prontos: metalChair(cx,cy,rotDeg,seatW,seatD,seatH,backH,prefix,tubeD,wall,profileKind) | "
            "tableWithChairs(L,W,H,tubeSize,wall,topThick,chairCount,chairProfile,prefix) | "
            "gamingPcCase(L,W,H,caseStyle,includeHardware,fanCount,radiatorSize,glassOpacity,explodedGap,...) | "
            "aircraftGalley(trolleyCount,coffeeMakerCount,ovenCount,galleyStyle,includeSink,pullOutTrolley,openDoor,...)\n"
            "- Nativo SolidCraft: cmd('sketch.create'|'solid.extrude'|'solid.loft'|'solid.fillet', {...})\n\n"
            "REGRAS: CONSTRUA EM 1 ÚNICA PASSAGEM LIMPA (no máx. 1 ajuste cirúrgico se interference_count > 0). "
            "NUNCA apague o modelo existente quando o pedido for adicionar/ajustar peças (--keep). "
            "PROIBIDO FreeCAD. NUNCA deixe processos/servidores em segundo plano abertos. "
            "Saídas salvas automaticamente em G:\\Ollama Local\\SolidCraft_Projects (.sc/.step/.stl)."
        ),
        "cadcraft": (
            "Use .\\plugins\\cadcraft.py / _cadcraft_engine.py (porta :7979 ao vivo ou headless). "
            "Liste entidades antes de editar e preserve geometria existente salvo pedido explícito."
        ),
        "catia": (
            "Use .\\plugins\\catia_bridge.py / _catia_engine.py e consulte macros em "
            "D:\\01_Trabalho\\CATIA\\Macros antes de recriar utilitários. Part Design / GSD / Generative Sheetmetal / Assembly."
        ),
        "autocad": (
            "Use .\\plugins\\autocad_mcp.py (ISO A3, layers separados, cotas ISO 129, QA drawing_critique)."
        ),
        "blender": (
            "Use .\\plugins\\blender_bridge.py para scripts Python bpy e renders verificados."
        ),
        "video_edit": (
            "Você assumiu o modo Edição de Vídeo. Verifique ffmpeg/ffprobe/python disponíveis, nunca sobrescreva o arquivo original "
            "(salve com sufixo _editado/_legendado/_shorts), valide duração/resolução/áudio real do arquivo gerado."
        ),
        "research": (
            "Você assumiu o modo Pesquisa Aprofundada. Faça buscas reais na web, cruze fontes confiáveis e traga números, datas e links verificados. "
            "Se o relatório for extenso, salve em Markdown em G:\\Ollama Local\\Reports\\ e responda em português de forma concisa para voz."
        ),
        "local_tasks": (
            "Você assumiu o modo Tarefas Locais no Windows 11 (PowerShell 5.1). Inspecione pastas/arquivos antes de alterar, "
            "NUNCA toque em pastas pessoais sem relação no Desktop nem em G:\\03 - Projetos, CAD e IA\\solidcraft-main, "
            "evite exclusões irreversíveis sem backup e verifique o resultado real (arquivos/tamanhos/saídas) antes de responder."
        ),
        "general": (
            "Você assumiu o modo Serviços Gerais Híbrido do JARVIS. Atenda o pedido de forma completa e prática "
            "(planejamento, documentos, conversões, análises, automações ou respostas técnicas), verifique qualquer saída real gerada "
            "e responda em português claro e direto para leitura em voz alta."
        ),
        "code": (
            "Inspecione antes de editar, faça mudanças mínimas e verifique com testes/comandos reais antes de responder."
        ),
    }
    guide = domain_guides.get(domain, domain_guides["general"])
    status_txt = "\n".join(live_lines) or "- Sem portas CAD detectadas"
    proj_line = f"Projeto ativo: {project_name}\n" if project_name else ""
    return (
        "VOCÊ É O ANTIGRAVITY ASSUMINDO O CÉREBRO PRO DO JARVIS (Windows 11, PowerShell 5.1).\n"
        f"Domínio ativo: {domain.upper()}\n"
        f"Workspace: {workspace}\n"
        f"{proj_line}"
        "REGRA DE FRONTEIRA ABSOLUTA: NUNCA edite nenhum arquivo dentro de G:\\03 - Projetos, CAD e IA\\solidcraft-main.\n"
        "Nunca toque em pastas pessoais sem relação no Desktop.\n\n"
        f"[STATUS AO VIVO]\n{status_txt}\n\n"
        f"[DIRETRIZ DO DOMÍNIO]\n{guide}\n\n"
        + (f"[CONTEXTO CAD / MEMÓRIA]\n{ctx_blk}\n\n" if ctx_blk else "")
        + f"[PEDIDO DO USUÁRIO]\n{task}\n\n"
        "Execute ponta a ponta com verificação real (sem inventar resultados). "
        "Ao concluir, responda em Português do Brasil de forma curta e clara para ser lida em voz alta pelo JARVIS, "
        "informando números reais (sólidos, colisões, duração ou caminhos salvos)."
    )


def _run_agy_cli_takeover(
    task: str,
    workspace: Path,
    domain: str,
    project_name: str,
    source: str,
    timeout_s: int = 360,
    effort: str = "medium",
) -> tuple[bool, str]:
    agy_bin = _find_agy_cli()
    if not agy_bin:
        return False, "agy.EXE não encontrado no sistema."
    brief = _build_takeover_brief(task, domain, project_name, workspace)
    add_dir = r"G:\Ollama Local" if Path(r"G:\Ollama Local").is_dir() else str(workspace)
    cmd = [
        agy_bin,
        "--print", brief,
        "--mode", "auto",
        "--dangerously-skip-permissions",
        "--output-format", "text",
        "--add-dir", add_dir,
        "--print-timeout", f"{int(timeout_s)}s",
        "--disable-slash-commands",
    ]
    if effort:
        cmd.extend(["--effort", str(effort).strip().lower()])
    t0 = time.perf_counter()
    from jarvis_core import cad_telemetry
    with cad_telemetry.start_trace(
        software=domain,
        action="antigravity_takeover",
        prompt=task,
        params={"domain": domain, "project_name": project_name, "engine": "agy"},
        source=source,
        persist=True,
    ) as tr:
        tr.set_route("antigravity_cli", f"agy:{domain}")
        try:
            res = subprocess.run(
                cmd,
                cwd=str(workspace if workspace.is_dir() else Path(DEFAULT_WORKSPACE)),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=timeout_s + 20,
            )
            dt_ms = (time.perf_counter() - t0) * 1000.0
            out = (res.stdout or "").strip()
            err = (res.stderr or "").strip()
            ok = (res.returncode == 0) and bool(out)
            cad_telemetry.record_llm_call(
                backend="antigravity-agy",
                duration_ms=dt_ms,
                prompt_chars=len(brief),
                code_chars=len(out),
                ok=ok,
                error=("" if ok else (err or f"exit={res.returncode}")[:240]),
            )
            if ok:
                tr.finish(ok=True)
                return True, out[:3500]
            msg = err or out or f"agy.EXE retornou código {res.returncode}"
            tr.finish(ok=False, error_stage="exception", error_message=msg[:400])
            return False, msg[:1200]
        except subprocess.TimeoutExpired:
            tr.finish(ok=False, error_stage="timeout", error_message=f"Antigravity agy timeout >{timeout_s}s")
            return False, f"Antigravity (agy.EXE) atingiu o limite de {timeout_s}s."
        except Exception as exc:
            tr.finish(ok=False, error_stage="exception", error_message=str(exc)[:400])
            return False, f"Erro ao executar agy.EXE: {exc}"


def _delegate_cli(engine: str, task: str, workspace: Path) -> str:
    env = os.environ.copy()
    env["OPENAI_BASE_URL"] = "http://127.0.0.1:11434/v1"
    env["OPENAI_API_KEY"] = "ollama"
    env["OPENAI_MODEL"] = DEFAULT_CODER_MODEL
    if engine == "qwen_code":
        cmd = ["cmd.exe", "/c", "qwen", "-p", task]
    else:
        cmd = ["cmd.exe", "/c", "opencode", "run", task]
    try:
        res = subprocess.run(
            cmd,
            cwd=str(workspace),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=240,
        )
        out = (res.stdout or "").strip()
        err = (res.stderr or "").strip()
        return (out or err or f"{engine} finished with code {res.returncode}")[:3000]
    except Exception as exc:
        return f"Failed to run {engine}: {exc}"


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    act = str(p.get("action") or "start").strip().lower()

    def log(msg: str) -> None:
        print(f"[AntigravityLocal] {msg}")
        if player:
            try:
                player.write_log(f"AGENT: {msg}")
            except Exception:
                pass

    if act == "stop":
        from jarvis_core import antigravity_jobs as jm
        res_s = jm.stop_active_job(save_current_scene=True, reason="voice_or_hud_stop")
        log(res_s.get("message") or "Antigravity parado.")
        return str(res_s.get("message") or "Modelagem parada e modelo preservado.")

    if act == "status":
        from jarvis_core import antigravity_jobs as jm
        st = jm.get_job_status()
        if st.get("status") == "running":
            return (
                f"Antigravity em execução ({st.get('domain', '').upper()}) — "
                f"{st.get('progress_pct', 0)}% ({st.get('elapsed_s', 0):.0f}s): {st.get('stage', '')}"
            )
        if st.get("status") == "done":
            return f"Último trabalho concluído ({st.get('domain', '').upper()}, {st.get('elapsed_s', 0):.0f}s): {st.get('final_summary', '')[:500]}"
        if st.get("status") == "stopped":
            return f"Último trabalho foi parado pelo usuário ({st.get('domain', '').upper()}). Modelo preservado."
        if st.get("status") == "error":
            return f"Último trabalho falhou ({st.get('domain', '').upper()}): {st.get('error', '')[:300]}"
        return "Nenhum trabalho do Antigravity em andamento no momento."

    task = str(p.get("task") or "").strip()
    if not task:
        return "Preciso da descrição da tarefa para executar em modo autônomo."

    raw_ws = str(p.get("workspace") or DEFAULT_WORKSPACE).strip()
    workspace = Path(raw_ws)
    if not workspace.exists():
        workspace = Path(DEFAULT_WORKSPACE)
        workspace.mkdir(parents=True, exist_ok=True)

    engine = str(p.get("engine") or "agy").strip().lower()
    domain = _infer_domain(task, str(p.get("domain") or "auto"))
    project_name = str(p.get("project_name") or "").strip()
    source = str(p.get("_source") or "jarvis_takeover")
    wait_sync = bool(p.get("wait", False))

    if engine in ("qwen_code", "opencode"):
        log(f"Delegando para {engine} em {workspace}...")
        return _delegate_cli(engine, task, workspace)

    # Primary brain takeover via real Antigravity CLI (agy.EXE)
    if engine in ("agy", "antigravity", "auto") and _find_agy_cli():
        req_timeout = int(p.get("timeout_s") or 360)
        req_replace = bool(p.get("replace", False))
        if wait_sync:
            log(f"Antigravity (agy.EXE síncrono) assumiu [{domain.upper()}] em {workspace}...")
            ok_agy, reply_agy = _run_agy_cli_takeover(
                task=task,
                workspace=workspace,
                domain=domain,
                project_name=project_name,
                source=source,
                timeout_s=req_timeout,
                effort="medium",
            )
            if ok_agy:
                log(f"Antigravity [{domain.upper()}] concluiu.")
                return f"[Antigravity assumiu · {domain.upper()}]\n{reply_agy}"
            return f"[Antigravity · {domain.upper()} falhou] {reply_agy[:500]}"

        # Non-blocking streaming background job (keeps JARVIS voice 100% live!)
        from jarvis_core import antigravity_jobs as jm
        agy_bin = _find_agy_cli()
        brief = _build_takeover_brief(task, domain, project_name, workspace)
        say_fn = getattr(player, "request_say", None) if player is not None else None
        started = jm.start_job(
            task=task,
            domain=domain,
            project_name=project_name,
            workspace=workspace,
            brief=brief,
            agy_bin=str(agy_bin),
            source=source,
            say_fn=say_fn,
            log_fn=log,
            timeout_s=req_timeout,
            effort="medium",
            replace=req_replace,
        )
        if started.get("already_running"):
            cur = started.get("job") or {}
            if started.get("different_task"):
                cur_task = str(cur.get("task") or "")[:90]
                return (
                    f"O Antigravity já está rodando OUTRA tarefa em '{cur.get('domain', domain)}' "
                    f"({cur.get('progress_pct', 0)}% · {cur.get('elapsed_s', 0):.0f}s — {cur.get('stage', '')}): "
                    f"\"{cur_task}\". "
                    "Se o usuário quiser trocar imediatamente para este NOVO projeto, chame "
                    "antigravity_agent(action='start', ..., replace=True). Caso contrário, aguarde terminar."
                )
            return (
                f"O Antigravity JÁ está trabalhando em '{cur.get('domain', domain)}' "
                f"({cur.get('progress_pct', 0)}% · {cur.get('elapsed_s', 0):.0f}s — {cur.get('stage', '')}). "
                "NÃO inicie outro trabalho duplicado para não gastar tokens! "
                "Informe o usuário do progresso ou chame antigravity_agent(action='stop') se ele pedir para parar."
            )
        log(f"Antigravity [{domain.upper()}] iniciado em segundo plano (streaming ao vivo).")
        return (
            f"Antigravity assumiu o cérebro em segundo plano para [{domain.upper()}]. "
            "Você continua 100% livre para conversar! "
            "Atualizações de progresso e o resumo final chegarão automaticamente por voz. "
            "Se o usuário disser que ficou bom ou pedir para parar, chame antigravity_agent(action='stop')."
        )

    # Fallback ReAct ONLY when agy.EXE is absent or user explicitly asked engine='gemini'/'ollama'
    use_gemini = engine in ("gemini", "cloud")
    if engine == "auto":
        try:
            from jarvis_core import config as _mcfg
            PROVIDER_MODE_GEMINI = "cloud_free"
            get_provider_mode = lambda: _mcfg.load_config().get("ai_mode", "cloud_free")
            use_gemini = (get_provider_mode() == PROVIDER_MODE_GEMINI)
        except Exception:
            use_gemini = False

    model = "gemini" if use_gemini else _pick_local_model()
    log(f"Iniciando agente autônomo ({model}) em {workspace}")

    system_msg = (
        "You are JARVIS Antigravity Agent running on Windows 11. "
        f"Current workspace: {workspace}. "
        "Work autonomously like an expert software & systems engineer: "
        "inspect first, plan cleanly, create/edit files, run real PowerShell commands to verify your work, "
        "fix any errors you see, and NEVER claim something succeeded unless you verified its output. "
        "Never touch or modify unrelated folders on the user's Desktop (especially the other Desktop J.A.R.V.I.S.). "
        "When finished, summarize concisely in Portuguese (PT-BR) what was executed and verified."
    )

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_msg},
        {"role": "user", "content": task},
    ]

    for step in range(1, MAX_AGENT_STEPS + 1):
        try:
            if use_gemini:
                try:
                    resp = _call_gemini_step(messages)
                except Exception:
                    # Seamless fallback to local Ollama if Gemini is unreachable/quota-exhausted
                    local_m = _pick_local_model()
                    log(f"Gemini indisponível — alternando automaticamente para Ollama ({local_m})")
                    use_gemini = False
                    model = local_m
                    resp = _call_ollama(model, messages, _AGENT_TOOLS)
            else:
                resp = _call_ollama(model, messages, _AGENT_TOOLS)
        except Exception as exc:
            return f"Falha ao contatar motor ({model}): {exc}"

        choices = resp.get("choices") or []
        if not choices:
            return "O modelo local não retornou resposta."

        msg = choices[0].get("message") or {}
        tool_calls = msg.get("tool_calls") or []
        content = _strip_think(msg.get("content") or "")

        if not tool_calls and content:
            tool_calls = _parse_json_tool_call(content)

        if not tool_calls:
            log(f"Tarefa concluída em {step} etapa(s).")
            return content or "Tarefa concluída."

        messages.append(
            {
                "role": "assistant",
                "content": msg.get("content") or "",
                "tool_calls": tool_calls,
            }
        )

        for tc in tool_calls:
            fn = tc.get("function") or {}
            fn_name = fn.get("name", "")
            raw_args = fn.get("arguments", "{}")
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
            except Exception:
                args = {}

            log(f"[Step {step}] {fn_name}({str(args)[:120]})")
            result = _exec_tool(fn_name, args, workspace)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.get("id") or fn_name,
                    "name": fn_name,
                    "content": result[:8000],
                }
            )

    return "Limite de etapas atingido. Verifique os arquivos e logs gerados no workspace."
