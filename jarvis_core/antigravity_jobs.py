r"""
Non-blocking Streaming Job Manager for Antigravity Brain Takeover (agy.EXE)
(.\core\antigravity_jobs.py)

Solves three real production issues:
1. Keeps JARVIS voice session LIVE while Antigravity models (returns in ~0.2s).
2. Streams `agy.EXE --output-format stream-json` NDJSON events to:
     config/antigravity_live_job.json
   and pushes throttled Portuguese progress milestones + guaranteed completion
   summaries through JARVIS's active `plugin_say` channel (survives GoAway!).
3. Enforces a single active job (prevents 4x parallel rebuilds wasting tokens)
   and supports instant cross-process STOP via `taskkill /PID <pid> /T /F`,
   preserving whatever is already on screen in SolidCraft with sketches hidden.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from jarvis_core import config as _jcfg
BASE_DIR = _jcfg.USER_DATA_DIR
CONFIG_DIR = _jcfg.CONFIG_DIR
JOB_STATE_PATH = CONFIG_DIR / "antigravity_live_job.json"
SOLIDCRAFT_STAGE_PATH = CONFIG_DIR / "solidcraft_live_stage.json"
CONFIG_DIR.mkdir(parents=True, exist_ok=True)

_lock = threading.Lock()
_active_proc: subprocess.Popen | None = None
_active_job: dict[str, Any] | None = None
_stop_event = threading.Event()
_say_callback: Callable[[str], None] | None = None


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def set_say_callback(fn: Callable[[str], None] | None) -> None:
    """Register JARVISLive.plugin_say so background jobs always reach the active Live session."""
    global _say_callback
    with _lock:
        _say_callback = fn


def _is_pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        try:
            r = subprocess.run(
                ["tasklist", "/FI", f"PID eq {int(pid)}", "/NH"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=3,
            )
            return str(int(pid)) in (r.stdout or "")
        except Exception:
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def _write_state_atomic(data: dict[str, Any]) -> None:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = JOB_STATE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(JOB_STATE_PATH)
    except Exception:
        pass


def _read_state_disk() -> dict[str, Any]:
    if not JOB_STATE_PATH.is_file():
        return {}
    try:
        raw = json.loads(JOB_STATE_PATH.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _empty_status() -> dict[str, Any]:
    return {
        "job_id": "",
        "status": "idle",
        "domain": "",
        "project_name": "",
        "task": "",
        "pid": None,
        "owner_pid": None,
        "started_at": "",
        "started_epoch": 0.0,
        "heartbeat_epoch": 0.0,
        "finished_at": "",
        "elapsed_s": 0.0,
        "progress_pct": 0,
        "stage": "Pronto",
        "step_count": 0,
        "tool_steps_count": 0,
        "conversation_id": "",
        "final_summary": "",
        "error": "",
    }


_STOPWORDS_PT_EN = frozenset({
    "para", "com", "sem", "uma", "uns", "umas", "que", "por", "dos", "das", "nos",
    "nas", "est", "esta", "está", "isso", "esse", "essa", "este", "aqui", "ali",
    "mais", "menos", "como", "sobre", "entre", "ja", "já", "esta", "aberto",
    "aberta", "solidcraft", "cadcraft", "catia", "autocad", "blender", "criar",
    "crie", "fazer", "faca", "faça", "desenhar", "desenhe", "modelar", "modele",
    "projetar", "projete", "continuar", "retomando", "from", "with", "that",
    "this", "into", "the", "and", "for", "are", "you", "your",
})


def _task_tokens(text: str) -> set[str]:
    norm = unicodedata.normalize("NFKD", (text or "").lower()).encode("ascii", "ignore").decode("ascii")
    words = re.findall(r"[a-z0-9]+", norm)
    return {w for w in words if len(w) >= 3 and w not in _STOPWORDS_PT_EN}


def _tasks_are_similar(a: str, b: str) -> bool:
    sa = re.sub(r"\s+", " ", (a or "").strip().lower())
    sb = re.sub(r"\s+", " ", (b or "").strip().lower())
    if not sa or not sb:
        return False
    if sa in sb or sb in sa:
        return True
    ta = _task_tokens(sa)
    tb = _task_tokens(sb)
    if not ta or not tb:
        return sa == sb
    inter = len(ta & tb)
    union = len(ta | tb)
    return (inter / union) >= 0.40 if union else False


def get_job_status() -> dict[str, Any]:
    """Thread-safe + cross-process job status snapshot with race-free stale-PID reconciliation."""
    with _lock:
        in_mem = dict(_active_job) if _active_job else None
        proc = _active_proc
    snap = in_mem if in_mem else (_read_state_disk() or _empty_status())
    if snap.get("status") == "running":
        pid = snap.get("pid")
        alive = (proc is not None and proc.poll() is None) if (in_mem and proc is not None) else _is_pid_alive(pid)
        if not alive:
            if not in_mem:
                owner_pid = snap.get("owner_pid")
                owner_alive = _is_pid_alive(owner_pid) if owner_pid else False
                hb = float(snap.get("heartbeat_epoch") or snap.get("started_epoch") or 0.0)
                age_since_hb = (time.time() - hb) if hb > 0 else 999.0
                # Grace window: owner's _monitor() is finishing teardown & writing real done/error!
                if owner_alive and age_since_hb < 12.0:
                    return snap
                snap["status"] = "error"
                snap["stage"] = "Processo encerrado inesperadamente"
                snap["error"] = "O processo do Antigravity encerrou sem concluir o relatório."
                snap["final_summary"] = snap.get("final_summary") or snap["error"]
                snap["finished_at"] = _now_iso()
                _write_state_atomic(snap)
            else:
                st_ep = float(snap.get("started_epoch") or 0.0)
                if st_ep > 0:
                    snap["elapsed_s"] = round(max(0.0, time.time() - st_ep), 1)
        else:
            st_ep = float(snap.get("started_epoch") or 0.0)
            if st_ep > 0:
                snap["elapsed_s"] = round(max(0.0, time.time() - st_ep), 1)
    return snap


def _infer_stage_from_event(
    tool_steps_count: int,
    step_type: str,
    tool_name: str,
    cmd_hint: str,
    delta_txt: str,
    domain: str,
    fallback_stage: str = "",
) -> tuple[str, int]:
    """Map real stream-json step_update metadata to (Portuguese stage, target progress %)."""
    tname = (tool_name or "").strip().lower()
    # Keep tname OUT of low so "run_command" never falsely matches "run" subcommand!
    low = f"{cmd_hint} {delta_txt}".lower()
    stype = (step_type or "").strip().lower()
    is_cad = domain in ("solidcraft", "cadcraft", "catia", "autocad", "cad_senior", "blender")

    if tname in ("search_web", "web_search", "fetch_url", "read_url"):
        return ("Pesquisando fontes e referências na internet...", min(62, 36 + tool_steps_count * 6))

    if tname == "run_command":
        if re.search(r"solidcraft_quick\.py[\"']?\s+inspect\b", low) or "get_live" in low:
            return ("Inspecionando cena atual no SolidCraft...", 28)
        if re.search(r"solidcraft_quick\.py[\"']?\s+hide\b", low) or "visibility" in low:
            return ("Ocultando esboços e salvando projeto...", 90)
        if re.search(r"solidcraft_quick\.py[\"']?\s+open\b", low):
            return ("Abrindo projeto no SolidCraft...", 38)
        if re.search(r"solidcraft_quick\.py[\"']?\s+run\b", low) or "run_script" in low:
            return ("Executando modelagem 3D ao vivo no SolidCraft...", 68)
        if "interference" in low or "measure" in low:
            return ("Validando interferências B-Rep e medidas...", 82)
        if "export" in low and is_cad:
            return ("Ocultando esboços e salvando projeto...", 90)
        if domain == "video_edit":
            if any(k in low for k in ("ffmpeg", "render", "mp4")):
                return ("Processando e renderizando vídeo...", 68)
            if any(k in low for k in ("whisper", "srt", "legend")):
                return ("Gerando legendas / transcrição...", 48)
        if domain == "research" or any(k in low for k in ("curl", "invoke-webrequest", "duckduckgo", "ddg")):
            return ("Pesquisando fontes e referências na internet...", min(62, 36 + tool_steps_count * 6))
        if domain == "local_tasks":
            return ("Executando tarefa local / automação no PC...", min(82, 56 + tool_steps_count * 5))
        if domain == "general":
            return ("Executando serviço / processamento...", min(82, 58 + tool_steps_count * 5))
        if domain == "code":
            return ("Executando testes e verificação...", min(84, 72 + tool_steps_count * 3))
        return ("Executando comando técnico...", min(84, 22 + tool_steps_count * 10))

    if tname in ("write_file", "edit_file"):
        if is_cad:
            return ("Gerando script paramétrico 3D...", 48)
        if domain == "research":
            return ("Compilando relatório e síntese da pesquisa...", 74)
        if domain == "local_tasks":
            return ("Organizando / atualizando arquivos locais...", 68)
        if domain == "general":
            return ("Preparando entrega / documento do serviço...", 70)
        if domain == "code":
            return ("Editando código / script técnico...", 52)
        return ("Gerando arquivo / script técnico...", 52)

    if tname == "read_file":
        return ("Consultando contexto e arquivos do projeto...", 24)

    if stype == "agent_response":
        if tool_steps_count == 0:
            if is_cad:
                return ("Planejando geometria, dimensões e peças...", 18)
            return ("Analisando pedido e planejando etapas...", 18)
        return (fallback_stage or "Analisando resultado e preparando próximo passo...", min(88, 22 + tool_steps_count * 10))

    if tname:
        return (f"Executando etapa técnica ({tname})...", min(84, 22 + tool_steps_count * 10))

    return (fallback_stage or "Processando etapa...", min(88, 18 + tool_steps_count * 10))


def _kill_pid_tree(pid: int | None, proc: subprocess.Popen | None = None) -> bool:
    killed = False
    if pid and pid > 0 and os.name == "nt":
        try:
            r = subprocess.run(
                ["taskkill", "/PID", str(int(pid)), "/T", "/F"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=8,
            )
            killed = (r.returncode == 0)
        except Exception:
            pass
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
            killed = True
        except Exception:
            try:
                proc.kill()
                killed = True
            except Exception:
                pass
    return killed


def _safe_hide_sketches(save_slug: str = "") -> str:
    try:
        from jarvis_plugins import _solidcraft_engine as sceng
        if not sceng.detect_live_port():
            return ""
        res = sceng.hide_live_sketches_and_frame(save_slug=save_slug)
        return str(res.get("saved_path") or "")
    except Exception:
        return ""


def _emit_say(say_fn: Callable[[str], None] | None, message: str) -> None:
    fn = say_fn
    if fn is None:
        with _lock:
            fn = _say_callback
    if fn is None:
        return
    try:
        fn(message)
    except Exception:
        pass


def start_job(
    *,
    task: str,
    domain: str,
    project_name: str,
    workspace: Path,
    brief: str,
    agy_bin: str,
    source: str = "jarvis_takeover",
    say_fn: Callable[[str], None] | None = None,
    log_fn: Callable[[str], None] | None = None,
    timeout_s: int = 360,
    effort: str = "medium",
    replace: bool = False,
) -> dict[str, Any]:
    """Starts one non-blocking streaming agy.EXE job; refuses duplicates unless replace=True."""
    global _active_proc, _active_job
    current = get_job_status()
    if current.get("status") == "running":
        if replace:
            stop_active_job(save_current_scene=False, reason="replaced_by_new_task")
        else:
            return {
                "started": False,
                "already_running": True,
                "different_task": not _tasks_are_similar(str(current.get("task") or ""), task),
                "job": current,
            }

    _stop_event.clear()
    job_id = uuid.uuid4().hex[:10]
    cmd = [
        agy_bin,
        "--print", brief,
        "--mode", "auto",
        "--dangerously-skip-permissions",
        "--output-format", "stream-json",
        "--add-dir", str(workspace if workspace.is_dir() else _jcfg.get_workspace_dir()),
        "--print-timeout", f"{int(timeout_s)}s",
        "--disable-slash-commands",
    ]
    if effort:
        cmd.extend(["--effort", str(effort).strip().lower()])
    ws_dir = workspace if workspace.is_dir() else _jcfg.get_workspace_dir()
    proc = subprocess.Popen(
        cmd,
        cwd=str(ws_dir),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    now_ep = time.time()
    job_state: dict[str, Any] = {
        "job_id": job_id,
        "status": "running",
        "domain": domain,
        "project_name": project_name,
        "task": (task or "")[:240],
        "pid": proc.pid,
        "owner_pid": os.getpid(),
        "started_at": _now_iso(),
        "started_epoch": now_ep,
        "heartbeat_epoch": now_ep,
        "finished_at": "",
        "elapsed_s": 0.0,
        "progress_pct": 5,
        "stage": "Antigravity iniciando sessão...",
        "step_count": 0,
        "tool_steps_count": 0,
        "conversation_id": "",
        "final_summary": "",
        "error": "",
    }
    with _lock:
        _active_proc = proc
        _active_job = job_state
    _write_state_atomic(job_state)

    def _monitor() -> None:
        global _active_proc
        t0 = time.perf_counter()
        stderr_lines: list[str] = []
        result_text = ""
        result_ok = False
        result_err = ""
        say_state = {"last_ts": time.monotonic(), "last_stage": ""}
        say_state_lock = threading.Lock()
        text_chunks: list[str] = []
        seen_steps: set[int] = set()
        tool_steps: set[int] = set()
        monitor_done = threading.Event()

        def _drain_stderr() -> None:
            try:
                assert proc.stderr is not None
                for ln in proc.stderr:
                    s = ln.strip()
                    if s and len(stderr_lines) < 50:
                        stderr_lines.append(s[:240])
            except Exception:
                pass

        def _heartbeat() -> None:
            last_live_stage_key: tuple[Any, ...] | None = None
            last_spoken_stage_idx: int = -1
            while not monitor_done.wait(1.0):
                if _stop_event.is_set():
                    break
                stage_say_txt = ""
                with _lock:
                    if job_state.get("status") != "running":
                        break
                    now_wall = time.time()
                    job_state["elapsed_s"] = round(max(0.0, now_wall - now_ep), 1)
                    job_state["heartbeat_epoch"] = now_wall
                    if domain == "solidcraft" and SOLIDCRAFT_STAGE_PATH.is_file():
                        try:
                            sc_st = json.loads(SOLIDCRAFT_STAGE_PATH.read_text(encoding="utf-8"))
                            ts_ep = float(sc_st.get("ts_epoch") or 0.0)
                            if ts_ep >= now_ep:
                                s_idx = int(sc_st.get("step_idx") or 0)
                                s_tot = max(1, int(sc_st.get("total_steps") or 1))
                                s_bodies = int(sc_st.get("body_count") or 0)
                                s_txt = str(sc_st.get("stage") or "").strip()
                                key = (s_idx, s_bodies, s_txt)
                                if s_txt and key != last_live_stage_key:
                                    last_live_stage_key = key
                                    stage_pct = min(93, 58 + int((s_idx / s_tot) * 34))
                                    job_state["stage"] = s_txt
                                    job_state["progress_pct"] = max(int(job_state["progress_pct"]), stage_pct)
                                    now_m_st = time.monotonic()
                                    if s_idx > 0 and s_idx != last_spoken_stage_idx:
                                        with say_state_lock:
                                            if (now_m_st - say_state["last_ts"]) >= 9.0 and not _stop_event.is_set():
                                                say_state["last_ts"] = now_m_st
                                                say_state["last_stage"] = s_txt
                                                last_spoken_stage_idx = s_idx
                                                stage_say_txt = s_txt
                        except Exception:
                            pass
                    hb_snap = dict(job_state)
                _write_state_atomic(hb_snap)
                if stage_say_txt:
                    _emit_say(
                        say_fn,
                        f"[ANTIGRAVITY_PROGRESS] Diga em 1 frase bem curta em português (sem ler a tag) "
                        f"o que está aparecendo ao vivo no SolidCraft agora: {stage_say_txt}",
                    )
                    continue
                now_m = time.monotonic()
                should_hb_say = False
                with say_state_lock:
                    if (now_m - say_state["last_ts"]) >= 32.0 and not _stop_event.is_set():
                        say_state["last_ts"] = now_m
                        should_hb_say = True
                if should_hb_say:
                    _emit_say(
                        say_fn,
                        f"[ANTIGRAVITY_PROGRESS] Diga em 1 frase curta e natural em português (sem ler a tag) "
                        f"que o Antigravity continua na etapa '{hb_snap['stage']}' ({hb_snap['progress_pct']}%, {hb_snap['elapsed_s']:.0f}s).",
                    )

        t_err = threading.Thread(target=_drain_stderr, daemon=True, name=f"agy-err-{job_id}")
        t_hb = threading.Thread(target=_heartbeat, daemon=True, name=f"agy-hb-{job_id}")
        t_err.start()
        t_hb.start()

        try:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                if _stop_event.is_set():
                    break
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                etype = str(ev.get("event") or "")
                now_m = time.monotonic()

                if etype == "init":
                    cid = str(ev.get("conversation_id") or "")
                    with _lock:
                        job_state["conversation_id"] = cid
                        job_state["progress_pct"] = max(int(job_state["progress_pct"]), 12)
                        job_state["stage"] = "Antigravity conectado — analisando pedido..."
                        now_wall = time.time()
                        job_state["elapsed_s"] = round(max(0.0, now_wall - now_ep), 1)
                        job_state["heartbeat_epoch"] = now_wall
                        snap = dict(job_state)
                    _write_state_atomic(snap)
                    continue

                if etype == "step_update":
                    su = ev.get("step_update") or {}
                    step_idx = su.get("step_index")
                    step_type = str(su.get("step_type") or "")
                    tool_info = su.get("tool_info") or {}
                    tool_name = str(su.get("tool_name") or tool_info.get("name") or "")
                    tool_params = tool_info.get("parameters") if isinstance(tool_info.get("parameters"), dict) else {}
                    cmd_hint = str(tool_params.get("CommandLine") or tool_params.get("Path") or "")
                    delta = str(su.get("text_delta") or "")
                    if delta and step_type == "agent_response":
                        text_chunks.append(delta)
                    if step_type == "user_input":
                        continue

                    with _lock:
                        if isinstance(step_idx, int) and step_idx not in seen_steps:
                            seen_steps.add(step_idx)
                        if tool_name and isinstance(step_idx, int) and step_idx not in tool_steps:
                            tool_steps.add(step_idx)
                        tsc = len(tool_steps)
                        sc = len(seen_steps) if seen_steps else int(job_state["step_count"])
                        prev_stage = str(job_state.get("stage") or "")
                        stage, target_pct = _infer_stage_from_event(
                            tsc,
                            step_type,
                            tool_name,
                            cmd_hint,
                            delta,
                            domain,
                            fallback_stage=prev_stage,
                        )
                        target_pct = min(94, int(target_pct))
                        job_state["step_count"] = sc
                        job_state["tool_steps_count"] = tsc
                        job_state["progress_pct"] = max(int(job_state["progress_pct"]), target_pct)
                        job_state["stage"] = stage
                        now_wall = time.time()
                        job_state["elapsed_s"] = round(max(0.0, now_wall - now_ep), 1)
                        job_state["heartbeat_epoch"] = now_wall
                        snap = dict(job_state)
                    _write_state_atomic(snap)

                    stage_changed = False
                    should_say = False
                    with say_state_lock:
                        if stage != say_state["last_stage"]:
                            stage_changed = True
                            if (now_m - say_state["last_ts"]) >= 18.0 and not _stop_event.is_set():
                                say_state["last_ts"] = now_m
                                say_state["last_stage"] = stage
                                should_say = True
                    if log_fn and stage_changed and stage != prev_stage:
                        try:
                            log_fn(f"[{domain.upper()} {snap['progress_pct']}%] {stage}")
                        except Exception:
                            pass
                    if should_say:
                        _emit_say(
                            say_fn,
                            f"[ANTIGRAVITY_PROGRESS] Diga em 1 frase curta e natural em português (sem ler a tag) "
                            f"que o Antigravity está em {snap['progress_pct']}% ({snap['elapsed_s']:.0f}s): {stage}",
                        )
                    continue

                if etype == "result":
                    robj = ev.get("result") or {}
                    rstat = str(robj.get("status") or "").upper()
                    rresp = str(robj.get("response") or "").strip()
                    result_text = rresp or "".join(text_chunks).strip()
                    result_ok = (rstat == "SUCCESS") and bool(result_text)
                    if not result_ok:
                        result_err = str(robj.get("error") or rstat or "resultado vazio")[:300]
        except Exception as exc:
            result_err = str(exc)[:300]
        finally:
            monitor_done.set()
            try:
                if proc.stdout:
                    proc.stdout.close()
            except Exception:
                pass
            try:
                proc.wait(timeout=3.0)
            except Exception:
                _kill_pid_tree(proc.pid, proc)
            t_err.join(timeout=1.0)
            t_hb.join(timeout=1.0)

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        elapsed_s = round(elapsed_ms / 1000.0, 1)
        was_stopped = _stop_event.is_set()

        if was_stopped:
            final_status = "stopped"
            final_stage = "Parado pelo usuário (modelo preservado)"
            final_summary = "Modelagem interrompida a seu pedido. O modelo atual foi mantido."
            final_err = ""
        elif result_ok or (proc.returncode == 0 and (result_text or "".join(text_chunks).strip())):
            final_status = "done"
            final_stage = "Concluído — esboços ocultados!" if domain == "solidcraft" else "Concluído!"
            final_summary = (result_text or "".join(text_chunks).strip())[:3200]
            final_err = ""
            if domain == "solidcraft":
                _safe_hide_sketches(save_slug="")
        else:
            final_status = "error"
            tail = " | ".join(stderr_lines[-3:])
            final_err = (result_err or tail or f"agy.EXE retornou código {proc.returncode}")[:400]
            final_stage = "Erro na execução"
            final_summary = final_err

        with _lock:
            if _active_proc is proc:
                _active_proc = None
            job_state["status"] = final_status
            job_state["progress_pct"] = 100
            job_state["stage"] = final_stage
            job_state["finished_at"] = _now_iso()
            job_state["heartbeat_epoch"] = time.time()
            job_state["elapsed_s"] = elapsed_s
            job_state["final_summary"] = final_summary
            job_state["error"] = final_err
            snap = dict(job_state)
        _write_state_atomic(snap)

        # Telemetry & project memory
        try:
            from jarvis_core import cad_telemetry
            err_stage = "none" if final_status in ("done", "stopped") else cad_telemetry.classify_error_stage(final_err)
            with cad_telemetry.start_trace(
                software=domain,
                action="antigravity_takeover",
                prompt=task,
                params={"domain": domain, "project_name": project_name, "engine": "agy-stream", "effort": effort},
                source=source,
                persist=True,
            ) as tr:
                tr.set_route("antigravity_stream", f"agy:{domain}")
                cad_telemetry.record_llm_call(
                    backend="antigravity-agy-stream",
                    duration_ms=elapsed_ms,
                    prompt_chars=len(brief),
                    code_chars=len(final_summary),
                    ok=(final_status in ("done", "stopped")),
                    error=final_err,
                )
                tr.finish(
                    ok=(final_status in ("done", "stopped")),
                    error_stage=err_stage,
                    error_message=final_err,
                    duration_ms=elapsed_ms,
                )
        except Exception:
            pass

        try:
            from jarvis_core import cad_context
            cad_context.record_project_event(
                domain,
                project_name or f"{domain}_projeto_ativo",
                f"antigravity_{final_status}",
                final_summary[:240],
            )
        except Exception:
            pass

        if log_fn:
            try:
                log_fn(f"Antigravity [{domain.upper()}] {final_status.upper()} ({elapsed_s}s): {final_summary[:180]}")
            except Exception:
                pass

        # Always notify active JARVIS voice session on completion (even after GoAway reconnect!)
        if final_status == "done":
            _emit_say(
                say_fn,
                f"[ANTIGRAVITY_DONE] O Antigravity acabou de concluir a tarefa ({domain}, {elapsed_s}s). "
                f"Apresente o resumo abaixo naturalmente em português (sem ler a tag) e pergunte se ficou bom ou quer ajustar alguma peça:\n{final_summary[:900]}",
            )
        elif final_status == "error":
            _emit_say(
                say_fn,
                f"[ANTIGRAVITY_DONE] O Antigravity encontrou um problema ({domain}, {elapsed_s}s). "
                f"Avise o usuário de forma calma e direta em português:\n{final_err[:400]}",
            )

    threading.Thread(target=_monitor, daemon=True, name=f"agy-mon-{job_id}").start()
    return {"started": True, "already_running": False, "job": dict(job_state)}


def stop_active_job(save_current_scene: bool = True, reason: str = "user_requested") -> dict[str, Any]:
    """Stops active agy.EXE process tree (in-memory OR cross-process via PID file) & saves SolidCraft scene."""
    global _active_proc
    _stop_event.set()
    with _lock:
        mem_job = dict(_active_job) if _active_job else None
        proc = _active_proc
    disk_job = _read_state_disk()
    target = mem_job if (mem_job and mem_job.get("status") == "running") else disk_job
    pid = target.get("pid") if isinstance(target, dict) else None
    domain = str((target or {}).get("domain") or "")
    proj_name = str((target or {}).get("project_name") or "")

    was_running = bool(
        (proc is not None and proc.poll() is None)
        or (isinstance(target, dict) and target.get("status") == "running" and _is_pid_alive(pid))
    )
    killed = _kill_pid_tree(pid, proc) if was_running else False

    saved_path = ""
    if save_current_scene and domain in ("", "solidcraft"):
        saved_path = _safe_hide_sketches(save_slug=proj_name or "modelo_salvo_no_stop")

    is_solidcraft = domain in ("", "solidcraft")
    stop_stage = "Parado pelo usuário (modelo preservado)" if is_solidcraft else "Tarefa parada pelo usuário"
    stop_summary = (
        "Interrompido a pedido do usuário. Modelo atual mantido."
        if is_solidcraft
        else "Tarefa do Antigravity interrompida a pedido do usuário."
    )
    with _lock:
        _active_proc = None
        if _active_job is not None:
            _active_job["status"] = "stopped"
            _active_job["progress_pct"] = 100
            _active_job["stage"] = stop_stage
            _active_job["finished_at"] = _now_iso()
            _active_job["final_summary"] = stop_summary
            snap = dict(_active_job)
        else:
            snap = {
                **(disk_job or _empty_status()),
                "status": "stopped",
                "progress_pct": 100,
                "stage": stop_stage,
                "finished_at": _now_iso(),
                "final_summary": stop_summary,
            }
    _write_state_atomic(snap)

    if was_running:
        msg = (
            "Antigravity parado imediatamente — modelo atual preservado e esboços ocultados."
            if is_solidcraft
            else "Tarefa do Antigravity parada imediatamente."
        )
        if saved_path:
            msg += f" Salvo em {saved_path}."
    else:
        msg = "Nenhum trabalho do Antigravity estava em andamento."
        if saved_path:
            msg += f" Esboços ocultados e cena salva em {saved_path}."
    return {
        "ok": True,
        "was_running": was_running,
        "killed": killed,
        "stopped_pid": pid,
        "saved_path": saved_path,
        "reason": reason,
        "message": msg,
        "job": snap,
    }
