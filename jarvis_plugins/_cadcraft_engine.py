r"""
_cadcraft_engine.py — Parametric 2D/3D CAD Kernel + Anatomy Isometric Bridge +
Multi-Format Exporter (DXF / STL / OBJ / SVG / PNG / CATScript) +
UI Automation Live Canvas Driver (core.screenview + core.screenact).

Projects are stored in: G:\Ollama Local\CADCraft_Projects\
Prepared cleanly for future CATIA V5/V6 COM/VBA automation plugins.
"""
from __future__ import annotations

import copy
import html as _html
import json
import math
import os
import re
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

from jarvis_core import config as _jcfg

_LEGACY_PROJECTS = Path(r"G:\Ollama Local\CADCraft_Projects")
PROJECTS_DIR = _LEGACY_PROJECTS if _LEGACY_PROJECTS.parent.is_dir() else (_jcfg.USER_DATA_DIR / "projects" / "CADCraft_Projects")
ANATOMY_RENDERER = Path(__file__).resolve().parent / "_cadcraft_anatomy.mjs"
STATE_FILE = PROJECTS_DIR / "_active_project.json"
CADCRAFT_EXE = Path(r"D:\01_Trabalho\AutoCAD_3D\CADCraft\cadcraft-0.21.0-windows-x64-portable\cadcraft.exe")
CADCRAFT_CLI = Path(r"D:\01_Trabalho\AutoCAD_3D\CADCraft\cadcraft-0.21.0-windows-x64-portable\cadcraft-cli.exe")
CADCRAFT_PORT = 7979


# ── Project Persistence + Undo/Redo History ──────────────────────────────────

def _slug(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "_", (name or "projeto_cad").strip()).strip("_")
    return s[:64] or "projeto_cad"


def project_path(name: str) -> Path:
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    return PROJECTS_DIR / f"{_slug(name)}.cad.json"


def get_active_project_name() -> str:
    try:
        if STATE_FILE.is_file():
            d = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if d.get("active"):
                return str(d["active"])
    except Exception:
        pass
    return "projeto_cad"


def set_active_project_name(name: str) -> None:
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(
        json.dumps({"active": _slug(name), "updated": time.strftime("%Y-%m-%d %H:%M:%S")}, indent=2),
        encoding="utf-8",
    )


def load_doc(name: str | None = None) -> dict[str, Any]:
    pname = _slug(name) if name else get_active_project_name()
    p = project_path(pname)
    if p.is_file():
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            doc.setdefault("entities", [])
            doc.setdefault("history", [])
            doc.setdefault("redo_stack", [])
            doc.setdefault("units", "mm")
            return doc
        except Exception:
            pass
    doc = {
        "name": pname,
        "title": pname.replace("_", " ").upper(),
        "author": "MAXFABIO BAÉRE",
        "units": "mm",
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "revision": 1,
        "entities": [],
        "history": [],
        "redo_stack": [],
    }
    save_doc(doc)
    return doc


def save_doc(doc: dict[str, Any]) -> Path:
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    doc["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    # Cap undo stack to keep files snappy
    if len(doc.get("history", [])) > 35:
        doc["history"] = doc["history"][-35:]
    p = project_path(doc["name"])
    p.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
    set_active_project_name(doc["name"])
    return p


def _push_undo(doc: dict[str, Any]) -> None:
    doc.setdefault("history", []).append(copy.deepcopy(doc.get("entities", [])))
    doc["redo_stack"] = []
    doc["revision"] = int(doc.get("revision", 1)) + 1


def _next_id(doc: dict[str, Any], prefix: str = "E") -> str:
    used = {str(e.get("id", "")) for e in doc.get("entities", [])}
    n = len(used) + 1
    while f"{prefix}{n}" in used:
        n += 1
    return f"{prefix}{n}"


# ── Parametric Engineering Templates ─────────────────────────────────────────

def _gear_polygon(cx: float, cy: float, teeth: int = 16, module: float = 3.0) -> list[list[float]]:
    teeth = max(6, min(60, int(teeth)))
    module = max(0.5, float(module))
    r_pitch = (teeth * module) / 2.0
    r_outer = r_pitch + module
    r_root = max(2.0, r_pitch - 1.25 * module)
    pts: list[list[float]] = []
    step = (2.0 * math.pi) / teeth
    for i in range(teeth):
        a0 = i * step
        angles_r = [
            (a0 + step * 0.00, r_root),
            (a0 + step * 0.16, r_root),
            (a0 + step * 0.28, r_outer),
            (a0 + step * 0.52, r_outer),
            (a0 + step * 0.64, r_root),
        ]
        for ang, rad in angles_r:
            pts.append([round(cx + math.cos(ang) * rad, 3), round(cy + math.sin(ang) * rad, 3)])
    return pts


def template_view_plane(template: str) -> str:
    """Retorna 'xz' para vistas laterais/elevações (bicicleta, carro, foguete, roda) ou 'xy' para planta/topo."""
    t = (template or "").strip().lower()
    if t in ("bicycle", "bicicleta", "bike", "wheel", "roda", "roda_bicicleta", "roda_raiada", "car", "carro", "automovel", "rocket", "foguete"):
        return "xz"
    return "xy"


def _make_spoked_wheel_ents(
    ents: list[dict[str, Any]],
    cx: float, cy: float, cz: float,
    outer_r: float, tire_r: float, hub_w: float,
    spokes: int, prefix: str, add_rotor: bool = True,
) -> None:
    def _add(d: dict[str, Any]) -> None:
        d["id"] = f"E{len(ents) + 1}"
        ents.append(d)

    major_tire = outer_r - tire_r
    rim_tr = max(4.5, tire_r * 0.34)
    major_rim = major_tire - tire_r * 0.72
    hub_r = max(14.0, outer_r * 0.055)
    axle_r = max(6.0, outer_r * 0.022)
    axle_w = hub_w + 44.0

    _add({"name": f"{prefix}_pneu", "type": "wheel", "layer": "RODAS", "cx": cx, "cy": cy, "cz": cz, "radius": round(major_tire, 2), "tube_radius": round(tire_r, 2), "axis": "Y", "color": "#1E293B"})
    _add({"name": f"{prefix}_aro", "type": "wheel", "layer": "RODAS", "cx": cx, "cy": cy, "cz": cz, "radius": round(major_rim, 2), "tube_radius": round(rim_tr, 2), "axis": "Y", "lit": True})
    _add({"name": f"{prefix}_cubo", "type": "tube", "layer": "RODAS", "x1": cx, "y1": round(cy - hub_w / 2, 2), "z1": cz, "x2": cx, "y2": round(cy + hub_w / 2, 2), "z2": cz, "radius": round(hub_r, 2)})
    _add({"name": f"{prefix}_eixo", "type": "tube", "layer": "RODAS", "x1": cx, "y1": round(cy - axle_w / 2, 2), "z1": cz, "x2": cx, "y2": round(cy + axle_w / 2, 2), "z2": cz, "radius": round(axle_r, 2), "lit": True})
    if add_rotor:
        _add({"name": f"{prefix}_disco_freio", "type": "wheel", "layer": "RODAS", "cx": cx, "cy": round(cy - hub_w * 0.42, 2), "cz": cz, "radius": round(outer_r * 0.22, 2), "tube_radius": 3.5, "axis": "Y"})

    r0 = hub_r * 1.1
    r1 = major_rim - rim_tr * 0.4
    for i in range(spokes):
        ang = (2.0 * math.pi * i) / spokes
        side = (-1 if i % 2 == 0 else 1) * (hub_w * 0.28)
        _add({
            "name": f"{prefix}_raio_{i + 1}",
            "type": "line",
            "layer": "RODAS",
            "x1": round(cx + r0 * math.cos(ang), 2),
            "y1": round(cy + side, 2),
            "z1": round(cz + r0 * math.sin(ang), 2),
            "x2": round(cx + r1 * math.cos(ang), 2),
            "y2": cy,
            "z2": round(cz + r1 * math.sin(ang), 2),
            "color": "#7FD4FF",
            "width": 1.1,
        })


def build_template_entities(template: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    t = (template or "").strip().lower()
    p = params or {}

    # ── COMPLEX MULTI-PART 3D + 2D ENGINEERING ASSEMBLIES ──────────────────
    if t in ("bicycle", "bicicleta", "bike"):
        wheel_d = max(350.0, min(850.0, float(p.get("wheel_diameter", p.get("outer_diameter", p.get("diameter", 660))) or 660)))
        s = wheel_d / 660.0
        spokes = max(8, min(24, int(p.get("spokes", 16))))
        r_wh = round(330.0 * s, 2)
        tire_r = round(26.0 * s, 2)
        wb = round(1040.0 * s, 2)
        ents: list[dict[str, Any]] = []

        def _add(d: dict[str, Any]) -> None:
            d["id"] = f"E{len(ents) + 1}"
            ents.append(d)

        # 1) Rodas completas (traseira + dianteira) com pneus, aros, cubos, eixos, discos e raios
        _make_spoked_wheel_ents(ents, 0.0, 0.0, r_wh, r_wh, tire_r, 112.0 * s, spokes, "roda_tras", True)
        _make_spoked_wheel_ents(ents, wb, 0.0, r_wh, r_wh, tire_r, 100.0 * s, spokes, "roda_diant", True)

        # 2) Nós do quadro diamante
        bb = (430.0 * s, 0.0, 290.0 * s)
        st_top = (295.0 * s, 0.0, 745.0 * s)
        ht_bot = (902.0 * s, 0.0, 682.0 * s)
        ht_top = (855.0 * s, 0.0, 825.0 * s)
        fc = (918.0 * s, 0.0, 636.0 * s)

        # 3) Movimento central + eixo pedivela
        _add({"name": "quadro_mov_central", "type": "tube", "layer": "ESTRUTURA", "x1": bb[0], "y1": -38 * s, "z1": bb[2], "x2": bb[0], "y2": 38 * s, "z2": bb[2], "radius": 24 * s, "lit": True})
        _add({"name": "eixo_central", "type": "tube", "layer": "TRANSMISSAO", "x1": bb[0], "y1": -68 * s, "z1": bb[2], "x2": bb[0], "y2": 68 * s, "z2": bb[2], "radius": 10 * s})

        # 4) Tubos do quadro diamante
        _add({"name": "quadro_caixa_direcao", "type": "tube", "layer": "ESTRUTURA", "x1": ht_bot[0], "y1": 0, "z1": ht_bot[2], "x2": ht_top[0], "y2": 0, "z2": ht_top[2], "radius": 22 * s, "lit": True})
        _add({"name": "quadro_tubo_selim", "type": "tube", "layer": "ESTRUTURA", "x1": bb[0], "y1": 0, "z1": bb[2], "x2": st_top[0], "y2": 0, "z2": st_top[2], "radius": 17 * s, "lit": True})
        _add({"name": "quadro_tubo_superior", "type": "tube", "layer": "ESTRUTURA", "x1": st_top[0] + 6 * s, "y1": 0, "z1": st_top[2] - 24 * s, "x2": ht_top[0] + 6 * s, "y2": 0, "z2": ht_top[2] - 20 * s, "radius": 16 * s, "lit": True})
        _add({"name": "quadro_tubo_inferior", "type": "tube", "layer": "ESTRUTURA", "x1": bb[0], "y1": 0, "z1": bb[2], "x2": ht_bot[0] - 8 * s, "y2": 0, "z2": ht_bot[2] + 24 * s, "radius": 20 * s, "lit": True})
        # Triângulo traseiro duplo (chainstays + seatstays)
        _add({"name": "quadro_chainstay_esq", "type": "tube", "layer": "ESTRUTURA", "x1": bb[0], "y1": -22 * s, "z1": bb[2], "x2": 0, "y2": -56 * s, "z2": r_wh, "radius": 10 * s, "lit": True})
        _add({"name": "quadro_chainstay_dir", "type": "tube", "layer": "ESTRUTURA", "x1": bb[0], "y1": 22 * s, "z1": bb[2], "x2": 0, "y2": 56 * s, "z2": r_wh, "radius": 10 * s, "lit": True})
        _add({"name": "quadro_seatstay_esq", "type": "tube", "layer": "ESTRUTURA", "x1": st_top[0], "y1": -15 * s, "z1": st_top[2] - 34 * s, "x2": 0, "y2": -56 * s, "z2": r_wh + 12 * s, "radius": 8.5 * s, "lit": True})
        _add({"name": "quadro_seatstay_dir", "type": "tube", "layer": "ESTRUTURA", "x1": st_top[0], "y1": 15 * s, "z1": st_top[2] - 34 * s, "x2": 0, "y2": 56 * s, "z2": r_wh + 12 * s, "radius": 8.5 * s, "lit": True})

        # 5) Garfo dianteiro duplo + coroa
        _add({"name": "garfo_coroa", "type": "box", "layer": "CONTORNO", "x": fc[0] - 19 * s, "y": -64 * s, "z": fc[2] - 13 * s, "w": 38 * s, "d": 128 * s, "h": 26 * s, "r": 3})
        _add({"name": "garfo_perna_esq", "type": "tube", "layer": "CONTORNO", "x1": fc[0], "y1": -54 * s, "z1": fc[2], "x2": wb, "y2": -54 * s, "z2": r_wh, "radius": 15 * s})
        _add({"name": "garfo_perna_dir", "type": "tube", "layer": "CONTORNO", "x1": fc[0], "y1": 54 * s, "z1": fc[2], "x2": wb, "y2": 54 * s, "z2": r_wh, "radius": 15 * s})

        # 6) Cockpit: Mesa + Guidão elevado + Manoplas
        stem_top = (836 * s, 0.0, 882 * s)
        bar_ctr = (898 * s, 0.0, 904 * s)
        _add({"name": "mesa_espiga", "type": "tube", "layer": "CONTORNO", "x1": ht_top[0], "y1": 0, "z1": ht_top[2], "x2": stem_top[0], "y2": 0, "z2": stem_top[2], "radius": 14.5 * s})
        _add({"name": "mesa_avanco", "type": "tube", "layer": "CONTORNO", "x1": 842 * s, "y1": 0, "z1": 874 * s, "x2": bar_ctr[0], "y2": 0, "z2": bar_ctr[2], "radius": 14.5 * s})
        _add({"name": "guidao_esq", "type": "tube", "layer": "CONTORNO", "x1": bar_ctr[0], "y1": 0, "z1": bar_ctr[2], "x2": 866 * s, "y2": -275 * s, "z2": 926 * s, "radius": 11.5 * s})
        _add({"name": "guidao_dir", "type": "tube", "layer": "CONTORNO", "x1": bar_ctr[0], "y1": 0, "z1": bar_ctr[2], "x2": 866 * s, "y2": 275 * s, "z2": 926 * s, "radius": 11.5 * s})
        _add({"name": "manopla_esq", "type": "tube", "layer": "CONTORNO", "x1": 873 * s, "y1": -225 * s, "z1": 921 * s, "x2": 860 * s, "y2": -325 * s, "z2": 930 * s, "radius": 16 * s, "lit": True})
        _add({"name": "manopla_dir", "type": "tube", "layer": "CONTORNO", "x1": 873 * s, "y1": 225 * s, "z1": 921 * s, "x2": 860 * s, "y2": 325 * s, "z2": 930 * s, "radius": 16 * s, "lit": True})

        # 7) Canote + Selim ergonômico
        seat_top = (246 * s, 0.0, 896 * s)
        _add({"name": "canote_selim", "type": "tube", "layer": "CONTORNO", "x1": st_top[0], "y1": 0, "z1": st_top[2], "x2": seat_top[0], "y2": 0, "z2": seat_top[2], "radius": 13.5 * s})
        _add({"name": "selim_base", "type": "box", "layer": "CONTORNO", "x": seat_top[0] - 110 * s, "y": -70 * s, "z": seat_top[2] + 4 * s, "w": 225 * s, "d": 140 * s, "h": 26 * s, "r": 10})
        _add({"name": "selim_ponta", "type": "cone", "layer": "CONTORNO", "x1": seat_top[0] + 40 * s, "y1": 0, "z1": seat_top[2] + 16 * s, "x2": seat_top[0] + 148 * s, "y2": 0, "z2": seat_top[2] + 15 * s, "r1": 28 * s, "r2": 11 * s})

        # 8) Transmissão: Coroa, pedivelas, pedais, cassete e corrente
        _add({"name": "coroa_dianteira", "type": "wheel", "layer": "TRANSMISSAO", "cx": bb[0], "cy": 45 * s, "cz": bb[2], "radius": 86 * s, "tube_radius": 7 * s, "axis": "Y", "lit": True})
        _add({"name": "cassete_traseiro", "type": "wheel", "layer": "TRANSMISSAO", "cx": 0.0, "cy": 44 * s, "cz": r_wh, "radius": 46 * s, "tube_radius": 6 * s, "axis": "Y", "lit": True})
        ped_r = (bb[0] + 145 * s, 68 * s, bb[2] - 75 * s)
        ped_l = (bb[0] - 145 * s, -68 * s, bb[2] + 75 * s)
        _add({"name": "pedivela_dir", "type": "tube", "layer": "TRANSMISSAO", "x1": bb[0], "y1": 60 * s, "z1": bb[2], "x2": ped_r[0], "y2": ped_r[1], "z2": ped_r[2], "radius": 10 * s})
        _add({"name": "pedal_dir", "type": "box", "layer": "TRANSMISSAO", "x": ped_r[0] - 46 * s, "y": ped_r[1] + 8 * s, "z": ped_r[2] - 9 * s, "w": 92 * s, "d": 74 * s, "h": 18 * s, "r": 2})
        _add({"name": "pedivela_esq", "type": "tube", "layer": "TRANSMISSAO", "x1": bb[0], "y1": -60 * s, "z1": bb[2], "x2": ped_l[0], "y2": ped_l[1], "z2": ped_l[2], "radius": 10 * s})
        _add({"name": "pedal_esq", "type": "box", "layer": "TRANSMISSAO", "x": ped_l[0] - 46 * s, "y": ped_l[1] - 82 * s, "z": ped_l[2] - 9 * s, "w": 92 * s, "d": 74 * s, "h": 18 * s, "r": 2})
        _add({"name": "corrente_superior", "type": "tube", "layer": "TRANSMISSAO", "x1": 0.0, "y1": 45 * s, "z1": r_wh + 44 * s, "x2": bb[0], "y2": 45 * s, "z2": bb[2] + 84 * s, "radius": 4 * s, "lit": True})
        _add({"name": "corrente_inferior", "type": "tube", "layer": "TRANSMISSAO", "x1": 0.0, "y1": 45 * s, "z1": r_wh - 44 * s, "x2": bb[0], "y2": 45 * s, "z2": bb[2] - 84 * s, "radius": 4 * s, "lit": True})

        # 9) Cotas técnicas principais (Entre-eixos e Comprimento total)
        _add({"name": "cota_entre_eixos", "type": "dimension", "layer": "COTAS", "x1": 0, "y1": 0, "z1": -60 * s, "x2": wb, "y2": 0, "z2": -60 * s, "label": f"Entre-eixos {wb:.0f} mm"})
        _add({"name": "cota_comprimento", "type": "dimension", "layer": "COTAS", "x1": -r_wh, "y1": 0, "z1": -125 * s, "x2": wb + r_wh, "y2": 0, "z2": -125 * s, "label": f"Total {wb + 2 * r_wh:.0f} mm"})
        return ents

    if t in ("wheel", "roda", "roda_bicicleta", "roda_raiada"):
        wheel_d = max(120.0, min(900.0, float(p.get("outer_diameter", p.get("diameter", p.get("wheel_diameter", 660))) or 660)))
        r = wheel_d / 2.0
        spokes = max(8, min(32, int(p.get("spokes", 16))))
        ents = []
        _make_spoked_wheel_ents(ents, 0.0, 0.0, r, r, max(10.0, r * 0.08), max(30.0, r * 0.32), spokes, "roda", True)
        ents.append({"id": f"E{len(ents) + 1}", "name": "cota_diametro", "type": "dimension", "layer": "COTAS", "x1": -r, "y1": 0, "z1": -50, "x2": r, "y2": 0, "z2": -50, "label": f"Ø{wheel_d:.0f} mm"})
        return ents

    if t in ("drone", "quadricoptero", "quadcopter"):
        span = max(180.0, min(1200.0, float(p.get("length", p.get("w", p.get("diameter", 420))) or 420)))
        s = span / 420.0
        arm_r = 200.0 * s
        ents = [
            {"id": "E1", "name": "chassis_corpo", "type": "box", "layer": "CONTORNO", "x": -65 * s, "y": -46 * s, "z": 36 * s, "w": 130 * s, "d": 92 * s, "h": 34 * s, "r": 6, "lit": True},
            {"id": "E2", "name": "tampa_superior", "type": "box", "layer": "CONTORNO", "x": -52 * s, "y": -36 * s, "z": 70 * s, "w": 104 * s, "d": 72 * s, "h": 14 * s, "r": 5},
            {"id": "E3", "name": "bateria_lipo", "type": "box", "layer": "ELETRICA", "x": -48 * s, "y": -26 * s, "z": 16 * s, "w": 96 * s, "d": 52 * s, "h": 20 * s, "r": 2, "lit": True},
            {"id": "E4", "name": "camera_gimbal", "type": "box", "layer": "ELETRICA", "x": 64 * s, "y": -16 * s, "z": 28 * s, "w": 26 * s, "d": 32 * s, "h": 26 * s, "r": 3, "lit": True},
            {"id": "E5", "name": "trem_skid_esq", "type": "tube", "layer": "ESTRUTURA", "x1": -90 * s, "y1": -64 * s, "z1": 6 * s, "x2": 90 * s, "y2": -64 * s, "z2": 6 * s, "radius": 6 * s},
            {"id": "E6", "name": "trem_skid_dir", "type": "tube", "layer": "ESTRUTURA", "x1": -90 * s, "y1": 64 * s, "z1": 6 * s, "x2": 90 * s, "y2": 64 * s, "z2": 6 * s, "radius": 6 * s},
            {"id": "E7", "name": "trem_perna_te", "type": "tube", "layer": "ESTRUTURA", "x1": -45 * s, "y1": -52 * s, "z1": 36 * s, "x2": -55 * s, "y2": -64 * s, "z2": 6 * s, "radius": 5 * s},
            {"id": "E8", "name": "trem_perna_de", "type": "tube", "layer": "ESTRUTURA", "x1": 45 * s, "y1": -52 * s, "z1": 36 * s, "x2": 55 * s, "y2": -64 * s, "z2": 6 * s, "radius": 5 * s},
            {"id": "E9", "name": "trem_perna_td", "type": "tube", "layer": "ESTRUTURA", "x1": -45 * s, "y1": 52 * s, "z1": 36 * s, "x2": -55 * s, "y2": 64 * s, "z2": 6 * s, "radius": 5 * s},
            {"id": "E10", "name": "trem_perna_dd", "type": "tube", "layer": "ESTRUTURA", "x1": 45 * s, "y1": 52 * s, "z1": 36 * s, "x2": 55 * s, "y2": 64 * s, "z2": 6 * s, "radius": 5 * s},
        ]
        for i in range(4):
            ang = (math.pi / 4.0) + i * (math.pi / 2.0)
            mx = round(arm_r * math.cos(ang), 2)
            my = round(arm_r * math.sin(ang), 2)
            ents.append({"id": f"E{len(ents)+1}", "name": f"braco_{i+1}", "type": "tube", "layer": "ESTRUTURA", "x1": 0, "y1": 0, "z1": 52 * s, "x2": mx, "y2": my, "z2": 60 * s, "radius": 8 * s})
            ents.append({"id": f"E{len(ents)+1}", "name": f"motor_{i+1}", "type": "cylinder", "layer": "CONTORNO", "cx": mx, "cy": my, "z": 52 * s, "radius": 16 * s, "h": 24 * s, "knurl": True})
            ents.append({"id": f"E{len(ents)+1}", "name": f"helice_aro_{i+1}", "type": "wheel", "layer": "ELETRICA", "cx": mx, "cy": my, "cz": 80 * s, "radius": 78 * s, "tube_radius": 3.5 * s, "axis": "Z", "lit": True})
            ents.append({"id": f"E{len(ents)+1}", "name": f"helice_pa_{i+1}", "type": "tube", "layer": "ELETRICA", "x1": mx - 74 * s, "y1": my, "z1": 80 * s, "x2": mx + 74 * s, "y2": my, "z2": 80 * s, "radius": 5 * s, "lit": True})
        ents.append({"id": f"E{len(ents)+1}", "name": "cota_envergadura", "type": "dimension", "layer": "COTAS", "x1": -arm_r, "y1": arm_r + 80 * s, "z1": 0, "x2": arm_r, "y2": arm_r + 80 * s, "z2": 0, "label": f"Span {span:.0f} mm"})
        return ents

    if t in ("car", "carro", "automovel"):
        L = max(200.0, float(p.get("length", p.get("w", 420)) or 420))
        s = L / 420.0
        r_wh = 34 * s
        ents = [
            {"id": "E1", "name": "chassis_inferior", "type": "box", "layer": "CONTORNO", "x": -210 * s, "y": -90 * s, "z": 26 * s, "w": 420 * s, "d": 180 * s, "h": 54 * s, "r": 8, "lit": True},
            {"id": "E2", "name": "cabine_teto", "type": "box", "layer": "CONTORNO", "x": -95 * s, "y": -76 * s, "z": 80 * s, "w": 205 * s, "d": 152 * s, "h": 52 * s, "r": 10, "lit": True},
            {"id": "E3", "name": "parabrisa_coluna_e", "type": "tube", "layer": "ESTRUTURA", "x1": 110 * s, "y1": -72 * s, "z1": 128 * s, "x2": 155 * s, "y2": -78 * s, "z2": 80 * s, "radius": 6 * s},
            {"id": "E4", "name": "parabrisa_coluna_d", "type": "tube", "layer": "ESTRUTURA", "x1": 110 * s, "y1": 72 * s, "z1": 128 * s, "x2": 155 * s, "y2": 78 * s, "z2": 80 * s, "radius": 6 * s},
            {"id": "E5", "name": "eixo_traseiro", "type": "tube", "layer": "RODAS", "x1": -130 * s, "y1": -102 * s, "z1": r_wh, "x2": -130 * s, "y2": 102 * s, "z2": r_wh, "radius": 7 * s},
            {"id": "E6", "name": "eixo_dianteiro", "type": "tube", "layer": "RODAS", "x1": 130 * s, "y1": -102 * s, "z1": r_wh, "x2": 130 * s, "y2": 102 * s, "z2": r_wh, "radius": 7 * s},
        ]
        for nm, wx, wy in (("roda_te", -130 * s, -94 * s), ("roda_td", -130 * s, 94 * s), ("roda_de", 130 * s, -94 * s), ("roda_dd", 130 * s, 94 * s)):
            ents.append({"id": f"E{len(ents)+1}", "name": f"{nm}_pneu", "type": "wheel", "layer": "RODAS", "cx": wx, "cy": wy, "cz": r_wh, "radius": r_wh * 0.78, "tube_radius": r_wh * 0.24, "axis": "Y"})
            ents.append({"id": f"E{len(ents)+1}", "name": f"{nm}_aro", "type": "wheel", "layer": "RODAS", "cx": wx, "cy": wy, "cz": r_wh, "radius": r_wh * 0.48, "tube_radius": r_wh * 0.10, "axis": "Y", "lit": True})
        ents.append({"id": f"E{len(ents)+1}", "name": "farol_esq", "type": "sphere", "layer": "ELETRICA", "cx": 210 * s, "cy": -62 * s, "cz": 58 * s, "radius": 10 * s, "lit": True})
        ents.append({"id": f"E{len(ents)+1}", "name": "farol_dir", "type": "sphere", "layer": "ELETRICA", "cx": 210 * s, "cy": 62 * s, "cz": 58 * s, "radius": 10 * s, "lit": True})
        ents.append({"id": f"E{len(ents)+1}", "name": "cota_comp", "type": "dimension", "layer": "COTAS", "x1": -210 * s, "y1": 0, "z1": -30 * s, "x2": 210 * s, "y2": 0, "z2": -30 * s, "label": f"{L:.0f} mm"})
        return ents

    if t in ("rocket", "foguete"):
        h_body = max(80.0, float(p.get("height", p.get("length", p.get("h", 260))) or 260))
        rad = max(12.0, float(p.get("radius", float(p.get("outer_diameter", 60) or 60) / 2.0) or 30))
        noz_h = round(rad * 1.15, 2)
        nose_h = round(rad * 2.6, 2)
        ents = [
            {"id": "E1", "name": "bocal_propulsor", "type": "cone", "layer": "ESTRUTURA", "x1": 0, "y1": 0, "z1": 0, "x2": 0, "y2": 0, "z2": noz_h, "r1": rad * 0.88, "r2": rad * 0.45},
            {"id": "E2", "name": "corpo_foguete", "type": "cylinder", "layer": "CONTORNO", "cx": 0, "cy": 0, "z": noz_h, "radius": rad, "h": h_body, "lit": True},
            {"id": "E3", "name": "coifa_conica", "type": "cone", "layer": "CONTORNO", "x1": 0, "y1": 0, "z1": noz_h + h_body, "x2": 0, "y2": 0, "z2": noz_h + h_body + nose_h, "r1": rad, "r2": 0.6, "lit": True},
            {"id": "E4", "name": "escotilha", "type": "wheel", "layer": "ELETRICA", "cx": 0, "cy": -rad, "cz": noz_h + h_body * 0.68, "radius": rad * 0.34, "tube_radius": 3.0, "axis": "Y", "lit": True},
            {"id": "E5", "name": "aleta_leste", "type": "box", "layer": "ESTRUTURA", "x": rad * 0.75, "y": -3, "z": noz_h * 0.6, "w": rad * 1.15, "d": 6, "h": rad * 2.1, "r": 1},
            {"id": "E6", "name": "aleta_oeste", "type": "box", "layer": "ESTRUTURA", "x": -rad * 1.9, "y": -3, "z": noz_h * 0.6, "w": rad * 1.15, "d": 6, "h": rad * 2.1, "r": 1},
            {"id": "E7", "name": "aleta_norte", "type": "box", "layer": "ESTRUTURA", "x": -3, "y": rad * 0.75, "z": noz_h * 0.6, "w": 6, "d": rad * 1.15, "h": rad * 2.1, "r": 1},
            {"id": "E8", "name": "aleta_sul", "type": "box", "layer": "ESTRUTURA", "x": -3, "y": -rad * 1.9, "z": noz_h * 0.6, "w": 6, "d": rad * 1.15, "h": rad * 2.1, "r": 1},
            {"id": "E9", "name": "cota_altura", "type": "dimension", "layer": "COTAS", "x1": rad * 2.4, "y1": 0, "z1": 0, "x2": rad * 2.4, "y2": 0, "z2": noz_h + h_body + nose_h, "label": f"H={noz_h + h_body + nose_h:.0f} mm"},
        ]
        return ents

    if t in ("plate", "plate_holes", "chapa", "chapa_furada"):
        w = float(p.get("w", 120))
        d = float(p.get("d", 80))
        h = float(p.get("h", 10))
        r = float(p.get("r", 6))
        hr = float(p.get("hole_radius", 4))
        ins = float(p.get("inset", 14))
        ents = [
            {"id": "E1", "name": "chapa_base", "type": "box", "layer": "CONTORNO", "x": -w / 2, "y": -d / 2, "z": 0, "w": w, "d": d, "h": h, "r": r},
            {"id": "E2", "name": "furo_se", "type": "hole", "layer": "FUROS", "cx": -w / 2 + ins, "cy": -d / 2 + ins, "z": 0, "h": h, "radius": hr},
            {"id": "E3", "name": "furo_sd", "type": "hole", "layer": "FUROS", "cx": w / 2 - ins, "cy": -d / 2 + ins, "z": 0, "h": h, "radius": hr},
            {"id": "E4", "name": "furo_ie", "type": "hole", "layer": "FUROS", "cx": -w / 2 + ins, "cy": d / 2 - ins, "z": 0, "h": h, "radius": hr},
            {"id": "E5", "name": "furo_id", "type": "hole", "layer": "FUROS", "cx": w / 2 - ins, "cy": d / 2 - ins, "z": 0, "h": h, "radius": hr},
            {"id": "E6", "name": "cota_largura", "type": "dimension", "layer": "COTAS", "x1": -w / 2, "y1": d / 2 + 12, "x2": w / 2, "y2": d / 2 + 12, "z": 0, "label": f"{w:g} mm"},
            {"id": "E7", "name": "cota_profundidade", "type": "dimension", "layer": "COTAS", "x1": w / 2 + 12, "y1": -d / 2, "x2": w / 2 + 12, "y2": d / 2, "z": 0, "label": f"{d:g} mm"},
        ]
        return ents

    if t in ("flange", "flange_circular"):
        r_out = float(p.get("radius", 55))
        r_hub = float(p.get("hub_radius", r_out * 0.48))
        r_bore = float(p.get("bore_radius", r_out * 0.25))
        r_bolt_circle = float(p.get("bolt_circle", r_out * 0.76))
        bolt_count = max(3, min(16, int(p.get("bolts", 6))))
        bolt_r = float(p.get("bolt_radius", 4.5))
        h_base = float(p.get("h", 12))
        h_hub = float(p.get("hub_h", 22))
        ents: list[dict[str, Any]] = [
            {"id": "E1", "name": "disco_flange", "type": "cylinder", "layer": "CONTORNO", "cx": 0, "cy": 0, "z": 0, "radius": r_out, "h": h_base},
            {"id": "E2", "name": "cubo_central", "type": "cylinder", "layer": "CONTORNO", "cx": 0, "cy": 0, "z": h_base, "radius": r_hub, "h": h_hub, "knurl": True},
            {"id": "E3", "name": "furo_central", "type": "hole", "layer": "FUROS", "cx": 0, "cy": 0, "z": 0, "h": h_base + h_hub, "radius": r_bore},
        ]
        for i in range(bolt_count):
            a = (i / bolt_count) * 2.0 * math.pi
            ents.append({
                "id": f"E{4 + i}",
                "name": f"furo_parafuso_{i + 1}",
                "type": "hole",
                "layer": "FUROS",
                "cx": round(math.cos(a) * r_bolt_circle, 2),
                "cy": round(math.sin(a) * r_bolt_circle, 2),
                "z": 0,
                "h": h_base,
                "radius": bolt_r,
            })
        ents.append({"id": f"E{4 + bolt_count}", "name": "cota_diametro", "type": "dimension", "layer": "COTAS", "x1": -r_out, "y1": r_out + 12, "x2": r_out, "y2": r_out + 12, "z": 0, "label": f"Ø{r_out * 2:g} mm"})
        return ents

    if t in ("gear", "engrenagem"):
        teeth = int(p.get("teeth", 16))
        mod = float(p.get("module", 3.5))
        h = float(p.get("h", 16))
        bore = float(p.get("bore_radius", max(6.0, teeth * mod * 0.16)))
        pts = _gear_polygon(0, 0, teeth=teeth, module=mod)
        r_pitch = (teeth * mod) / 2.0
        return [
            {"id": "E1", "name": f"engrenagem_Z{teeth}_M{mod:g}", "type": "polygon", "layer": "CONTORNO", "points": pts, "z": 0, "h": h, "lit": True},
            {"id": "E2", "name": "cubo_engrenagem", "type": "cylinder", "layer": "CONTORNO", "cx": 0, "cy": 0, "z": h, "radius": bore * 1.65, "h": h * 0.45},
            {"id": "E3", "name": "furo_eixo", "type": "hole", "layer": "FUROS", "cx": 0, "cy": 0, "z": 0, "h": h * 1.45, "radius": bore},
            {"id": "E4", "name": "cota_primitivo", "type": "dimension", "layer": "COTAS", "x1": -r_pitch, "y1": r_pitch + 14, "x2": r_pitch, "y2": r_pitch + 14, "z": 0, "label": f"Dp Ø{r_pitch * 2:g} (Z={teeth})"},
        ]

    if t in ("bracket", "suporte", "cantoneira"):
        w = float(p.get("w", 90))
        d = float(p.get("d", 70))
        h_wall = float(p.get("h", 65))
        thk = float(p.get("thickness", 10))
        return [
            {"id": "E1", "name": "aba_base", "type": "box", "layer": "CONTORNO", "x": -w / 2, "y": -d / 2, "z": 0, "w": w, "d": d, "h": thk, "r": 4},
            {"id": "E2", "name": "aba_vertical", "type": "box", "layer": "CONTORNO", "x": -w / 2, "y": -d / 2, "z": thk, "w": w, "d": thk, "h": h_wall - thk, "r": 2},
            {"id": "E3", "name": "nervura_esq", "type": "box", "layer": "CONTORNO", "x": -w / 2 + 8, "y": -d / 2 + thk, "z": thk, "w": 8, "d": d * 0.55, "h": (h_wall - thk) * 0.55, "r": 1, "lit": True},
            {"id": "E4", "name": "nervura_dir", "type": "box", "layer": "CONTORNO", "x": w / 2 - 16, "y": -d / 2 + thk, "z": thk, "w": 8, "d": d * 0.55, "h": (h_wall - thk) * 0.55, "r": 1, "lit": True},
            {"id": "E5", "name": "furo_base_1", "type": "hole", "layer": "FUROS", "cx": -w * 0.25, "cy": d * 0.22, "z": 0, "h": thk, "radius": 4.5},
            {"id": "E6", "name": "furo_base_2", "type": "hole", "layer": "FUROS", "cx": w * 0.25, "cy": d * 0.22, "z": 0, "h": thk, "radius": 4.5},
            {"id": "E7", "name": "cota_largura", "type": "dimension", "layer": "COTAS", "x1": -w / 2, "y1": d / 2 + 12, "x2": w / 2, "y2": d / 2 + 12, "z": 0, "label": f"{w:g} mm"},
        ]

    if t in ("enclosure", "painel", "quadro_eletrico", "caixa"):
        w = float(p.get("w", 160))
        d = float(p.get("d", 110))
        h = float(p.get("h", 55))
        return [
            {"id": "E1", "name": "carcaca_painel", "type": "box", "layer": "CONTORNO", "x": -w / 2, "y": -d / 2, "z": 0, "w": w, "d": d, "h": h, "r": 6},
            {"id": "E2", "name": "trilho_din", "type": "box", "layer": "ELETRICA", "x": -w * 0.42, "y": -10, "z": h, "w": w * 0.84, "d": 20, "h": 6, "r": 1},
            {"id": "E3", "name": "disjuntor_q1", "type": "box", "layer": "ELETRICA", "x": -w * 0.34, "y": -20, "z": h + 6, "w": 26, "d": 40, "h": 24, "r": 2, "lit": True},
            {"id": "E4", "name": "contator_k1", "type": "box", "layer": "ELETRICA", "x": -4, "y": -22, "z": h + 6, "w": 34, "d": 44, "h": 28, "r": 2, "lit": True},
            {"id": "E5", "name": "rele_termico_f1", "type": "box", "layer": "ELETRICA", "x": 38, "y": -18, "z": h + 6, "w": 24, "d": 36, "h": 20, "r": 2},
            {"id": "E6", "name": "prensa_cabo_1", "type": "cylinder", "layer": "CONTORNO", "cx": -30, "cy": d / 2 + 6, "z": 16, "radius": 6, "h": 14, "knurl": True},
            {"id": "E7", "name": "prensa_cabo_2", "type": "cylinder", "layer": "CONTORNO", "cx": 0, "cy": d / 2 + 6, "z": 16, "radius": 6, "h": 14, "knurl": True},
            {"id": "E8", "name": "prensa_cabo_3", "type": "cylinder", "layer": "CONTORNO", "cx": 30, "cy": d / 2 + 6, "z": 16, "radius": 6, "h": 14, "knurl": True},
            {"id": "E9", "name": "cota_painel", "type": "dimension", "layer": "COTAS", "x1": -w / 2, "y1": -d / 2 - 14, "x2": w / 2, "y2": -d / 2 - 14, "z": 0, "label": f"{w:g} × {d:g} mm"},
        ]

    if t in ("shaft", "eixo", "axle"):
        od = float(p.get("outer_diameter", p.get("diameter", p.get("od", 0))) or 0)
        tot_len = float(p.get("length", p.get("height", p.get("h", 0))) or 0)
        if od > 0:
            r1 = round(od / 2.0, 2)
            r2 = round(r1 * 0.85, 2)
            r3 = round(r1 * 0.68, 2)
        else:
            r1 = float(p.get("r1", 26))
            r2 = float(p.get("r2", 18))
            r3 = float(p.get("r3", 12))
        if tot_len > 0:
            h1 = round(tot_len * 0.18, 2)
            h2 = round(tot_len * 0.56, 2)
            h3 = round(tot_len - h1 - h2, 2)
        else:
            h1, h2, h3 = 14.0, 48.0, 28.0
        total_h = round(h1 + h2 + h3, 2)
        ents = [
            {"id": "E1", "name": "base_flange_eixo", "type": "cylinder", "layer": "CONTORNO", "cx": 0, "cy": 0, "z": 0, "radius": r1, "h": h1},
            {"id": "E2", "name": "corpo_intermediario", "type": "cylinder", "layer": "CONTORNO", "cx": 0, "cy": 0, "z": h1, "radius": r2, "h": h2, "lit": True},
            {"id": "E3", "name": "ponta_acoplamento", "type": "cylinder", "layer": "CONTORNO", "cx": 0, "cy": 0, "z": h1 + h2, "radius": r3, "h": h3, "knurl": True},
        ]
        bore_r = float(p.get("bore_radius", float(p.get("bore_diameter", p.get("bore", 0)) or 0) / 2.0) or 0)
        if bore_r > 0:
            ents.append({"id": "E4", "name": "furo_centro", "type": "hole", "layer": "FUROS", "cx": 0, "cy": 0, "z": 0, "h": total_h, "radius": bore_r})
        return ents

    if t in ("floorplan", "planta", "planta_baixa"):
        w = float(p.get("w", 200))
        d = float(p.get("d", 140))
        wh = float(p.get("wall_h", 28))
        th = 4.5
        return [
            {"id": "E1", "name": "piso_laje", "type": "box", "layer": "CONTORNO", "x": -w / 2, "y": -d / 2, "z": 0, "w": w, "d": d, "h": 3, "r": 2},
            {"id": "E2", "name": "parede_norte", "type": "box", "layer": "CONTORNO", "x": -w / 2, "y": -d / 2, "z": 3, "w": w, "d": th, "h": wh},
            {"id": "E3", "name": "parede_oeste", "type": "box", "layer": "CONTORNO", "x": -w / 2, "y": -d / 2, "z": 3, "w": th, "d": d, "h": wh},
            {"id": "E4", "name": "parede_leste", "type": "box", "layer": "CONTORNO", "x": w / 2 - th, "y": -d / 2, "z": 3, "w": th, "d": d, "h": wh},
            {"id": "E5", "name": "parede_sul_esq", "type": "box", "layer": "CONTORNO", "x": -w / 2, "y": d / 2 - th, "z": 3, "w": w * 0.42, "d": th, "h": wh},
            {"id": "E6", "name": "parede_sul_dir", "type": "box", "layer": "CONTORNO", "x": w * 0.08, "y": d / 2 - th, "z": 3, "w": w * 0.42, "d": th, "h": wh},
            {"id": "E7", "name": "divisoria_interna", "type": "box", "layer": "CONTORNO", "x": -10, "y": -d / 2 + th, "z": 3, "w": th, "d": d * 0.65, "h": wh, "lit": True},
            {"id": "E8", "name": "bancada_oficina", "type": "box", "layer": "ELETRICA", "x": 14, "y": -d / 2 + 12, "z": 3, "w": 64, "d": 24, "h": 14, "r": 2, "lit": True},
            {"id": "E9", "name": "cota_frente", "type": "dimension", "layer": "COTAS", "x1": -w / 2, "y1": d / 2 + 14, "x2": w / 2, "y2": d / 2 + 14, "z": 0, "label": f"{w / 20:g} m ({w:g} cm)"},
        ]

    if t in ("circuit", "eletrica", "comando_trifasico"):
        return [
            {"id": "E1", "name": "placa_montagem", "type": "box", "layer": "CONTORNO", "x": -110, "y": -65, "z": 0, "w": 220, "d": 130, "h": 4, "r": 4},
            {"id": "E2", "name": "disjuntor_tripolar_Q1", "type": "box", "layer": "ELETRICA", "x": -92, "y": -25, "z": 4, "w": 36, "d": 50, "h": 22, "r": 2, "lit": True},
            {"id": "E3", "name": "contator_potencia_K1", "type": "box", "layer": "ELETRICA", "x": -34, "y": -28, "z": 4, "w": 42, "d": 56, "h": 26, "r": 2, "lit": True},
            {"id": "E4", "name": "rele_termico_FT1", "type": "box", "layer": "ELETRICA", "x": 28, "y": -24, "z": 4, "w": 34, "d": 48, "h": 20, "r": 2},
            {"id": "E5", "name": "motor_trifasico_M1", "type": "cylinder", "layer": "ELETRICA", "cx": 86, "cy": 0, "z": 4, "radius": 22, "h": 34, "knurl": True, "lit": True},
            {"id": "E6", "name": "barramento_L1", "type": "line", "layer": "ELETRICA", "x1": -92, "y1": -46, "x2": 90, "y2": -46, "z": 8, "color": "#00FF88", "width": 2.4},
            {"id": "E7", "name": "barramento_L2", "type": "line", "layer": "ELETRICA", "x1": -92, "y1": -39, "x2": 90, "y2": -39, "z": 8, "color": "#00E5FF", "width": 2.4},
            {"id": "E8", "name": "barramento_L3", "type": "line", "layer": "ELETRICA", "x1": -92, "y1": -32, "x2": 90, "y2": -32, "z": 8, "color": "#38BDF8", "width": 2.4},
        ]

    if t in ("table", "mesa", "bancada", "escrivaninha"):
        w = float(p.get("w", 140))
        d = float(p.get("d", 80))
        h = float(p.get("h", 75))
        top_thk = float(p.get("top_thickness", 6))
        leg = float(p.get("leg", 7))
        ins = float(p.get("inset", 6))
        leg_h = max(15.0, h - top_thk)
        x0, y0 = -w / 2 + ins, -d / 2 + ins
        x1, y1 = w / 2 - ins - leg, d / 2 - ins - leg
        return [
            {"id": "E1", "name": "pe_tras_esq", "type": "box", "layer": "ESTRUTURA", "x": x0, "y": y0, "z": 0, "w": leg, "d": leg, "h": leg_h, "r": 1},
            {"id": "E2", "name": "pe_tras_dir", "type": "box", "layer": "ESTRUTURA", "x": x1, "y": y0, "z": 0, "w": leg, "d": leg, "h": leg_h, "r": 1},
            {"id": "E3", "name": "pe_frente_esq", "type": "box", "layer": "ESTRUTURA", "x": x0, "y": y1, "z": 0, "w": leg, "d": leg, "h": leg_h, "r": 1},
            {"id": "E4", "name": "pe_frente_dir", "type": "box", "layer": "ESTRUTURA", "x": x1, "y": y1, "z": 0, "w": leg, "d": leg, "h": leg_h, "r": 1},
            {"id": "E5", "name": "travessa_tras", "type": "box", "layer": "ESTRUTURA", "x": x0 + leg, "y": y0 + 1, "z": leg_h - 10, "w": max(10, x1 - x0 - leg), "d": 4, "h": 9, "r": 0.5},
            {"id": "E6", "name": "travessa_frente", "type": "box", "layer": "ESTRUTURA", "x": x0 + leg, "y": y1 + 1, "z": leg_h - 10, "w": max(10, x1 - x0 - leg), "d": 4, "h": 9, "r": 0.5},
            {"id": "E7", "name": "travessa_esq", "type": "box", "layer": "ESTRUTURA", "x": x0 + 1, "y": y0 + leg, "z": leg_h - 10, "w": 4, "d": max(10, y1 - y0 - leg), "h": 9, "r": 0.5},
            {"id": "E8", "name": "travessa_dir", "type": "box", "layer": "ESTRUTURA", "x": x1 + 1, "y": y0 + leg, "z": leg_h - 10, "w": 4, "d": max(10, y1 - y0 - leg), "h": 9, "r": 0.5},
            {"id": "E9", "name": "tampo_mesa", "type": "box", "layer": "CONTORNO", "x": -w / 2, "y": -d / 2, "z": leg_h, "w": w, "d": d, "h": top_thk, "r": 4, "lit": True},
            {"id": "E10", "name": "cota_largura", "type": "dimension", "layer": "COTAS", "x1": -w / 2, "y1": d / 2 + 14, "x2": w / 2, "y2": d / 2 + 14, "z": 0, "label": f"{w:g} cm"},
            {"id": "E11", "name": "cota_profundidade", "type": "dimension", "layer": "COTAS", "x1": w / 2 + 14, "y1": -d / 2, "x2": w / 2 + 14, "y2": d / 2, "z": 0, "label": f"{d:g} cm"},
        ]

    if t in ("chair", "cadeira", "banqueta"):
        w = float(p.get("w", 46))
        d = float(p.get("d", 46))
        seat_z = float(p.get("seat_h", 45))
        back_h = float(p.get("back_h", 44))
        leg = 4.5
        return [
            {"id": "E1", "name": "pe_te", "type": "box", "layer": "ESTRUTURA", "x": -w / 2 + 2, "y": -d / 2 + 2, "z": 0, "w": leg, "d": leg, "h": seat_z, "r": 1},
            {"id": "E2", "name": "pe_td", "type": "box", "layer": "ESTRUTURA", "x": w / 2 - 2 - leg, "y": -d / 2 + 2, "z": 0, "w": leg, "d": leg, "h": seat_z, "r": 1},
            {"id": "E3", "name": "pe_fe", "type": "box", "layer": "ESTRUTURA", "x": -w / 2 + 2, "y": d / 2 - 2 - leg, "z": 0, "w": leg, "d": leg, "h": seat_z, "r": 1},
            {"id": "E4", "name": "pe_fd", "type": "box", "layer": "ESTRUTURA", "x": w / 2 - 2 - leg, "y": d / 2 - 2 - leg, "z": 0, "w": leg, "d": leg, "h": seat_z, "r": 1},
            {"id": "E5", "name": "assento", "type": "box", "layer": "CONTORNO", "x": -w / 2, "y": -d / 2, "z": seat_z, "w": w, "d": d, "h": 4.5, "r": 3, "lit": True},
            {"id": "E6", "name": "encosto", "type": "box", "layer": "CONTORNO", "x": -w / 2, "y": -d / 2, "z": seat_z + 4.5, "w": w, "d": 5, "h": back_h, "r": 2, "lit": True},
            {"id": "E7", "name": "cota_largura", "type": "dimension", "layer": "COTAS", "x1": -w / 2, "y1": d / 2 + 12, "x2": w / 2, "y2": d / 2 + 12, "z": 0, "label": f"{w:g} cm"},
        ]

    if t in ("shelf", "estante", "prateleira", "rack"):
        w = float(p.get("w", 100))
        d = float(p.get("d", 38))
        h = float(p.get("h", 140))
        levels = max(2, min(6, int(p.get("levels", 4))))
        post = 4.5
        ents = [
            {"id": "E1", "name": "montante_te", "type": "box", "layer": "ESTRUTURA", "x": -w / 2, "y": -d / 2, "z": 0, "w": post, "d": post, "h": h, "r": 0.5},
            {"id": "E2", "name": "montante_td", "type": "box", "layer": "ESTRUTURA", "x": w / 2 - post, "y": -d / 2, "z": 0, "w": post, "d": post, "h": h, "r": 0.5},
            {"id": "E3", "name": "montante_fe", "type": "box", "layer": "ESTRUTURA", "x": -w / 2, "y": d / 2 - post, "z": 0, "w": post, "d": post, "h": h, "r": 0.5},
            {"id": "E4", "name": "montante_fd", "type": "box", "layer": "ESTRUTURA", "x": w / 2 - post, "y": d / 2 - post, "z": 0, "w": post, "d": post, "h": h, "r": 0.5},
        ]
        for i in range(levels):
            pz = round(10 + i * ((h - 14) / max(1, levels - 1)), 1)
            ents.append({"id": f"E{5 + i}", "name": f"prateleira_{i + 1}", "type": "box", "layer": "CONTORNO", "x": -w / 2 + 1, "y": -d / 2 + 1, "z": pz, "w": w - 2, "d": d - 2, "h": 3.5, "r": 1, "lit": (i == levels - 1)})
        ents.append({"id": f"E{5 + levels}", "name": "cota_largura", "type": "dimension", "layer": "COTAS", "x1": -w / 2, "y1": d / 2 + 12, "x2": w / 2, "y2": d / 2 + 12, "z": 0, "label": f"{w:g} cm"})
        return ents

    if t in ("motor", "motor_eletrico", "motor_trifasico"):
        r = float(p.get("radius", 34))
        return [
            {"id": "E1", "name": "base_fixacao_motor", "type": "box", "layer": "CONTORNO", "x": -r * 1.15, "y": -r * 1.15, "z": 0, "w": r * 2.3, "d": r * 2.3, "h": 10, "r": 4},
            {"id": "E2", "name": "furo_base_1", "type": "hole", "layer": "FUROS", "cx": -r * 0.9, "cy": -r * 0.9, "z": 0, "h": 10, "radius": 4},
            {"id": "E3", "name": "furo_base_2", "type": "hole", "layer": "FUROS", "cx": r * 0.9, "cy": -r * 0.9, "z": 0, "h": 10, "radius": 4},
            {"id": "E4", "name": "furo_base_3", "type": "hole", "layer": "FUROS", "cx": -r * 0.9, "cy": r * 0.9, "z": 0, "h": 10, "radius": 4},
            {"id": "E5", "name": "furo_base_4", "type": "hole", "layer": "FUROS", "cx": r * 0.9, "cy": r * 0.9, "z": 0, "h": 10, "radius": 4},
            {"id": "E6", "name": "estator_aletado", "type": "cylinder", "layer": "CONTORNO", "cx": 0, "cy": 0, "z": 10, "radius": r, "h": 54, "knurl": True, "lit": True},
            {"id": "E7", "name": "tampa_dianteira", "type": "cylinder", "layer": "CONTORNO", "cx": 0, "cy": 0, "z": 64, "radius": r * 0.72, "h": 10},
            {"id": "E8", "name": "eixo_saida", "type": "cylinder", "layer": "CONTORNO", "cx": 0, "cy": 0, "z": 74, "radius": r * 0.24, "h": 24, "lit": True},
            {"id": "E9", "name": "caixa_ligacao", "type": "box", "layer": "ELETRICA", "x": r * 0.65, "y": -14, "z": 24, "w": 20, "d": 28, "h": 22, "r": 2, "lit": True},
            {"id": "E10", "name": "cota_diametro", "type": "dimension", "layer": "COTAS", "x1": -r * 1.15, "y1": r * 1.15 + 14, "x2": r * 1.15, "y2": r * 1.15 + 14, "z": 0, "label": f"Base {r * 2.3:g} mm"},
        ]

    # Default empty/base precision block
    w = float(p.get("w", 100))
    d = float(p.get("d", 70))
    h = float(p.get("h", 14))
    return [
        {"id": "E1", "name": "bloco_base", "type": "box", "layer": "CONTORNO", "x": -w / 2, "y": -d / 2, "z": 0, "w": w, "d": d, "h": h, "r": 4},
        {"id": "E2", "name": "cota_principal", "type": "dimension", "layer": "COTAS", "x1": -w / 2, "y1": d / 2 + 12, "x2": w / 2, "y2": d / 2 + 12, "z": 0, "label": f"{w:g} mm"},
    ]


# ── Entity Operations (Add / Modify / Array / Delete / Undo / Redo) ──────────

def add_entity(doc: dict[str, Any], entity: dict[str, Any]) -> dict[str, Any]:
    _push_undo(doc)
    ent = copy.deepcopy(entity)
    etype = str(ent.get("type") or "box").strip().lower()
    if etype in ("gear", "engrenagem") and "points" not in ent:
        ent["type"] = "polygon"
        ent["points"] = _gear_polygon(
            float(ent.get("cx", ent.get("x", 0))),
            float(ent.get("cy", ent.get("y", 0))),
            teeth=int(ent.get("teeth", 16)),
            module=float(ent.get("module", 3.0)),
        )
        ent.setdefault("h", 14)
    else:
        ent["type"] = etype
    ent["id"] = str(ent.get("id") or _next_id(doc, "E"))
    ent["name"] = str(ent.get("name") or f"{ent['type']}_{ent['id']}")
    ent.setdefault("layer", "FUROS" if ent["type"] == "hole" else "COTAS" if ent["type"] == "dimension" else "CONTORNO")
    ent.setdefault("z", 0)
    if ent["type"] in ("box", "rect"):
        ent.setdefault("w", 40)
        ent.setdefault("d", 30)
        ent.setdefault("h", 12)
        ent.setdefault("x", -float(ent["w"]) / 2)
        ent.setdefault("y", -float(ent["d"]) / 2)
        ent.setdefault("r", 2)
    elif ent["type"] in ("cylinder", "circle", "hole"):
        ent.setdefault("cx", float(ent.get("x", 0)))
        ent.setdefault("cy", float(ent.get("y", 0)))
        if "diameter" in ent and "radius" not in ent:
            ent["radius"] = round(float(ent["diameter"]) / 2.0, 3)
        ent.setdefault("radius", float(ent.get("r", 8 if ent["type"] == "hole" else 18)))
        ent.setdefault("h", 14)
    elif ent["type"] == "tube":
        if isinstance(ent.get("p1"), (list, tuple)) and len(ent["p1"]) == 3:
            ent["x1"], ent["y1"], ent["z1"] = [float(v) for v in ent["p1"]]
        if isinstance(ent.get("p2"), (list, tuple)) and len(ent["p2"]) == 3:
            ent["x2"], ent["y2"], ent["z2"] = [float(v) for v in ent["p2"]]
        ent.setdefault("x1", 0.0); ent.setdefault("y1", 0.0); ent.setdefault("z1", float(ent.get("z", 0)))
        ent.setdefault("x2", 50.0); ent.setdefault("y2", 0.0); ent.setdefault("z2", float(ent.get("z1", 0)))
        if "diameter" in ent and "radius" not in ent:
            ent["radius"] = round(float(ent["diameter"]) / 2.0, 3)
        ent.setdefault("radius", float(ent.get("r", 8.0)))
    elif ent["type"] in ("wheel", "torus", "ring"):
        ent.setdefault("cx", float(ent.get("x", 0)))
        ent.setdefault("cy", float(ent.get("y", 0)))
        ent.setdefault("cz", float(ent.get("z", 0)))
        if "diameter" in ent and "radius" not in ent:
            ent["radius"] = round(float(ent["diameter"]) / 2.0, 3)
        ent.setdefault("radius", float(ent.get("r", 50.0)))
        ent.setdefault("tube_radius", float(ent.get("minor", max(3.0, float(ent["radius"]) * 0.1))))
        ent.setdefault("axis", "Y")
    elif ent["type"] == "cone":
        if isinstance(ent.get("p1"), (list, tuple)) and len(ent["p1"]) == 3:
            ent["x1"], ent["y1"], ent["z1"] = [float(v) for v in ent["p1"]]
        if isinstance(ent.get("p2"), (list, tuple)) and len(ent["p2"]) == 3:
            ent["x2"], ent["y2"], ent["z2"] = [float(v) for v in ent["p2"]]
        if "x1" not in ent:
            cx, cy, z0 = float(ent.get("cx", ent.get("x", 0))), float(ent.get("cy", ent.get("y", 0))), float(ent.get("z", 0))
            ent["x1"], ent["y1"], ent["z1"] = cx, cy, z0
            ent["x2"], ent["y2"], ent["z2"] = cx, cy, z0 + float(ent.get("h", 40))
        ent.setdefault("r1", float(ent.get("radius", 16.0)))
        ent.setdefault("r2", float(ent.get("top_radius", 0.5)))
    elif ent["type"] == "sphere":
        ent.setdefault("cx", float(ent.get("x", 0)))
        ent.setdefault("cy", float(ent.get("y", 0)))
        ent.setdefault("cz", float(ent.get("z", 0)))
        if "diameter" in ent and "radius" not in ent:
            ent["radius"] = round(float(ent["diameter"]) / 2.0, 3)
        ent.setdefault("radius", float(ent.get("r", 12.0)))
    doc["entities"].append(ent)
    save_doc(doc)
    return ent


_TARGET_ALIASES: dict[str, tuple[str, ...]] = {
    "leg": ("pe_", "perna"),
    "legs": ("pe_", "perna"),
    "perna": ("pe_",),
    "top": ("tampo", "topo", "base"),
    "tampo": ("tampo",),
    "shaft": ("corpo", "eixo", "base_flange"),
    "eixo": ("corpo", "eixo", "base_flange"),
    "body": ("corpo", "base", "chapa", "disco", "carcaca"),
    "corpo": ("corpo", "base", "chapa", "disco", "carcaca"),
    "hole": ("furo",),
    "furo": ("furo",),
    "wall": ("parede",),
    "parede": ("parede",),
    "gear": ("engrenagem",),
    "flange": ("flange", "disco"),
}


def _find_entity(doc: dict[str, Any], target: str) -> dict[str, Any] | None:
    ents = doc.get("entities", [])
    if not ents:
        return None
    t = (target or "").strip().lower()
    if not t or t in ("selected", "active", "current", "all", "principal", "main", str(doc.get("name", "")).lower()):
        solids = [e for e in ents if e.get("type") not in ("dimension", "line", "text")]
        return solids[0] if solids else ents[-1]
    for e in ents:
        if str(e.get("id", "")).lower() == t or str(e.get("name", "")).lower() == t:
            return e
    for e in ents:
        if t in str(e.get("name", "")).lower() or t in str(e.get("type", "")).lower():
            return e
    for alias_key, needles in _TARGET_ALIASES.items():
        if t == alias_key or alias_key in t:
            for needle in needles:
                for e in ents:
                    if needle in str(e.get("name", "")).lower():
                        return e
    return None


def modify_entity(doc: dict[str, Any], target: str, changes: dict[str, Any]) -> dict[str, Any] | None:
    ent = _find_entity(doc, target)
    if not ent:
        return None
    _push_undo(doc)
    ent = _find_entity(doc, target)
    if not ent:
        return None

    ch = dict(changes or {})
    # Normalize common CAD parameter aliases (diameter -> radius, length/height/thickness -> h, width -> w, depth -> d)
    for dkey in ("outer_diameter", "diameter", "od", "diametro"):
        if dkey in ch and ch[dkey] is not None:
            val = float(ch.pop(dkey))
            if ent.get("type") in ("cylinder", "circle", "hole"):
                ch["radius"] = round(val / 2.0, 3)
            else:
                ch.setdefault("w", val)
    for hkey in ("length", "height", "thickness", "comprimento", "altura", "espessura"):
        if hkey in ch and ch[hkey] is not None:
            ch.setdefault("h", float(ch.pop(hkey)))
    for wkey in ("width", "largura"):
        if wkey in ch and ch[wkey] is not None:
            ch.setdefault("w", float(ch.pop(wkey)))
    for depkey in ("depth", "profundidade"):
        if depkey in ch and ch[depkey] is not None:
            ch.setdefault("d", float(ch.pop(depkey)))
    for bkey in ("bore_diameter", "bore"):
        if bkey in ch and ch[bkey] is not None:
            val = float(ch.pop(bkey))
            if ent.get("type") == "hole":
                ch["radius"] = round(val / 2.0, 3)

    dx = float(ch.pop("dx", 0) or 0)
    dy = float(ch.pop("dy", 0) or 0)
    dz = float(ch.pop("dz", 0) or 0)
    scale = ch.pop("scale", None)

    for k, v in ch.items():
        if v is None:
            continue
        if k in ("x", "y", "z", "w", "d", "h", "r", "radius", "cx", "cy", "x1", "y1", "x2", "y2"):
            ent[k] = float(v)
        else:
            ent[k] = v

    if dx or dy or dz:
        if "x" in ent:
            ent["x"] = round(float(ent["x"]) + dx, 3)
        if "y" in ent:
            ent["y"] = round(float(ent["y"]) + dy, 3)
        if "cx" in ent:
            ent["cx"] = round(float(ent["cx"]) + dx, 3)
        if "cy" in ent:
            ent["cy"] = round(float(ent["cy"]) + dy, 3)
        if "x1" in ent:
            ent["x1"] = round(float(ent["x1"]) + dx, 3)
            ent["x2"] = round(float(ent["x2"]) + dx, 3)
        if "y1" in ent:
            ent["y1"] = round(float(ent["y1"]) + dy, 3)
            ent["y2"] = round(float(ent["y2"]) + dy, 3)
        if "points" in ent and isinstance(ent["points"], list):
            ent["points"] = [[round(p[0] + dx, 3), round(p[1] + dy, 3)] for p in ent["points"]]
        ent["z"] = round(float(ent.get("z", 0)) + dz, 3)

    if scale is not None:
        sc = max(0.05, float(scale))
        for k in ("w", "d", "h", "radius", "r"):
            if k in ent and ent[k] is not None:
                ent[k] = round(float(ent[k]) * sc, 3)
        if "points" in ent and isinstance(ent["points"], list):
            ent["points"] = [[round(p[0] * sc, 3), round(p[1] * sc, 3)] for p in ent["points"]]

    save_doc(doc)
    return ent


def create_array(doc: dict[str, Any], target: str, kind: str = "polar", count: int = 4, radius: float = 35.0, dx: float = 25.0, dy: float = 0.0) -> list[dict[str, Any]]:
    base = _find_entity(doc, target)
    if not base:
        return []
    _push_undo(doc)
    base = _find_entity(doc, target)
    assert base is not None
    count = max(2, min(32, int(count)))
    created: list[dict[str, Any]] = []
    if kind == "polar":
        for i in range(1, count):
            ang = (i / count) * 2.0 * math.pi
            clone = copy.deepcopy(base)
            clone["id"] = _next_id(doc, "E")
            clone["name"] = f"{base['name']}_p{i + 1}"
            px = round(math.cos(ang) * float(radius), 2)
            py = round(math.sin(ang) * float(radius), 2)
            if "cx" in clone:
                clone["cx"], clone["cy"] = px, py
            else:
                clone["x"] = round(px - float(clone.get("w", 0)) / 2, 2)
                clone["y"] = round(py - float(clone.get("d", 0)) / 2, 2)
            doc["entities"].append(clone)
            created.append(clone)
    else:
        for i in range(1, count):
            clone = copy.deepcopy(base)
            clone["id"] = _next_id(doc, "E")
            clone["name"] = f"{base['name']}_l{i + 1}"
            if "cx" in clone:
                clone["cx"] = round(float(clone["cx"]) + dx * i, 2)
                clone["cy"] = round(float(clone["cy"]) + dy * i, 2)
            else:
                clone["x"] = round(float(clone.get("x", 0)) + dx * i, 2)
                clone["y"] = round(float(clone.get("y", 0)) + dy * i, 2)
            doc["entities"].append(clone)
            created.append(clone)
    save_doc(doc)
    return created


def delete_entity(doc: dict[str, Any], target: str) -> dict[str, Any] | None:
    ent = _find_entity(doc, target)
    if not ent:
        return None
    _push_undo(doc)
    doc["entities"] = [e for e in doc["entities"] if e.get("id") != ent.get("id")]
    save_doc(doc)
    return ent


def undo_doc(doc: dict[str, Any]) -> bool:
    hist = doc.get("history", [])
    if not hist:
        return False
    doc.setdefault("redo_stack", []).append(copy.deepcopy(doc.get("entities", [])))
    doc["entities"] = hist.pop()
    save_doc(doc)
    return True


def redo_doc(doc: dict[str, Any]) -> bool:
    redos = doc.get("redo_stack", [])
    if not redos:
        return False
    doc.setdefault("history", []).append(copy.deepcopy(doc.get("entities", [])))
    doc["entities"] = redos.pop()
    save_doc(doc)
    return True


# ── Renderers: Anatomy 3D Isometric SVG + 2D Blueprint SVG + Interactive Viewer ──

def render_anatomy_3d(doc: dict[str, Any]) -> Path | None:
    src = save_doc(doc)
    out_svg = PROJECTS_DIR / f"{doc['name']}_anatomy3d.svg"
    if not ANATOMY_RENDERER.is_file():
        return None
    try:
        res = subprocess.run(
            ["node", str(ANATOMY_RENDERER), str(src), str(out_svg)],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        if res.returncode == 0 and out_svg.is_file():
            return out_svg
    except Exception:
        pass
    return None


def _is_xz_view(doc: dict[str, Any]) -> bool:
    return str(doc.get("view_plane") or "xy").strip().lower() == "xz"


def render_blueprint_2d(doc: dict[str, Any]) -> Path:
    """Generate clean 2D Technical Blueprint SVG (Top XY or Side Elevation XZ) with grid, dimensions, and ABNT title block."""
    ents = doc.get("entities", [])
    xz = _is_xz_view(doc)
    us, vs = [], []

    def _pt2(x: float, y: float, z: float) -> tuple[float, float]:
        return (x, z) if xz else (x, y)

    for e in ents:
        t = e.get("type")
        z0 = float(e.get("z", 0))
        h = float(e.get("h", 10))
        if t in ("box", "rect"):
            x, y, w, d = float(e.get("x", 0)), float(e.get("y", 0)), float(e.get("w", 20)), float(e.get("d", 20))
            if xz:
                us.extend([x, x + w]); vs.extend([z0, z0 + h])
            else:
                us.extend([x, x + w]); vs.extend([y, y + d])
        elif t in ("cylinder", "circle", "hole"):
            cx, cy, r = float(e.get("cx", e.get("x", 0))), float(e.get("cy", e.get("y", 0))), float(e.get("radius", e.get("r", 10)))
            if xz:
                us.extend([cx - r, cx + r]); vs.extend([z0, z0 + h])
            else:
                us.extend([cx - r, cx + r]); vs.extend([cy - r, cy + r])
        elif t in ("tube", "cone"):
            r = max(float(e.get("radius", e.get("r1", 8))), float(e.get("r2", 0)))
            u1, v1 = _pt2(float(e.get("x1", 0)), float(e.get("y1", 0)), float(e.get("z1", z0)))
            u2, v2 = _pt2(float(e.get("x2", 0)), float(e.get("y2", 0)), float(e.get("z2", z0)))
            us.extend([u1 - r, u1 + r, u2 - r, u2 + r]); vs.extend([v1 - r, v1 + r, v2 - r, v2 + r])
        elif t in ("wheel", "torus", "ring", "sphere"):
            r = float(e.get("radius", 30)) + float(e.get("tube_radius", 0))
            u, v = _pt2(float(e.get("cx", e.get("x", 0))), float(e.get("cy", e.get("y", 0))), float(e.get("cz", z0)))
            us.extend([u - r, u + r]); vs.extend([v - r, v + r])
        elif t in ("line", "dimension"):
            u1, v1 = _pt2(float(e.get("x1", 0)), float(e.get("y1", 0)), float(e.get("z1", z0)))
            u2, v2 = _pt2(float(e.get("x2", 0)), float(e.get("y2", 0)), float(e.get("z2", z0)))
            us.extend([u1, u2]); vs.extend([v1, v2])
        elif t == "polygon":
            for pt in e.get("points", []):
                u, v = _pt2(float(pt[0]), float(pt[1]), z0)
                us.append(u); vs.append(v)
    if not us:
        us, vs = [-60, 60], [-40, 40]
    span_u = max(1.0, max(us) - min(us))
    span_v = max(1.0, max(vs) - min(vs))
    pad = max(20.0, max(span_u, span_v) * 0.08)
    min_u, max_u = min(us) - pad, max(us) + pad
    min_v, max_v = min(vs) - pad, max(vs) + pad
    W, H = 920, 560
    scale = min((W - 80) / max(1.0, max_u - min_u), (H - 104) / max(1.0, max_v - min_v))
    ou = W / 2 - ((min_u + max_u) / 2) * scale
    ov = (H - 40) / 2 + ((min_v + max_v) / 2) * scale if xz else (H - 40) / 2 - ((min_v + max_v) / 2) * scale
    tu = lambda u: ou + u * scale
    tv = (lambda v: ov - v * scale) if xz else (lambda v: ov + v * scale)

    parts = [
        f'<svg viewBox="0 0 {W} {H}" xmlns="http://www.w3.org/2000/svg" style="background:#050B15;">',
        f'<rect x="10" y="10" width="{W - 20}" height="{H - 20}" fill="none" stroke="#1E3F66" stroke-width="1.4"/>',
    ]
    parts.append(f'<line x1="20" y1="{tv(0):.1f}" x2="{W - 20}" y2="{tv(0):.1f}" stroke="#143252" stroke-dasharray="6 4"/>')
    parts.append(f'<line x1="{tu(0):.1f}" y1="20" x2="{tu(0):.1f}" y2="{H - 56}" stroke="#143252" stroke-dasharray="6 4"/>')

    for e in ents:
        t = e.get("type")
        z0 = float(e.get("z", 0))
        h = float(e.get("h", 10))
        stroke = "#00FF88" if e.get("lit") else "#7FD4FF"
        if t in ("box", "rect"):
            x, y, w, d = float(e.get("x", 0)), float(e.get("y", 0)), float(e.get("w", 20)), float(e.get("d", 20))
            if xz:
                parts.append(f'<rect x="{tu(x):.1f}" y="{tv(z0 + h):.1f}" width="{w * scale:.1f}" height="{h * scale:.1f}" fill="rgba(0,229,255,0.08)" stroke="{stroke}" stroke-width="1.5"/>')
            else:
                rx = float(e.get("r", 0)) * scale
                parts.append(f'<rect x="{tu(x):.1f}" y="{tv(y):.1f}" width="{w * scale:.1f}" height="{d * scale:.1f}" rx="{rx:.1f}" fill="rgba(0,229,255,0.08)" stroke="{stroke}" stroke-width="1.5"/>')
        elif t in ("cylinder", "circle"):
            cx, cy, r = float(e.get("cx", e.get("x", 0))), float(e.get("cy", e.get("y", 0))), float(e.get("radius", e.get("r", 10)))
            if xz:
                parts.append(f'<rect x="{tu(cx - r):.1f}" y="{tv(z0 + h):.1f}" width="{2 * r * scale:.1f}" height="{h * scale:.1f}" fill="rgba(0,229,255,0.08)" stroke="{stroke}" stroke-width="1.5"/>')
            else:
                parts.append(f'<circle cx="{tu(cx):.1f}" cy="{tv(cy):.1f}" r="{r * scale:.1f}" fill="rgba(0,229,255,0.08)" stroke="{stroke}" stroke-width="1.5"/>')
        elif t in ("wheel", "torus", "ring"):
            cx, cy, cz = float(e.get("cx", 0)), float(e.get("cy", 0)), float(e.get("cz", z0))
            R = float(e.get("radius", 30))
            tr = float(e.get("tube_radius", max(2.0, R * 0.1)))
            ax = str(e.get("axis", "Y")).upper()
            u, v = _pt2(cx, cy, cz)
            if (xz and ax == "Y") or ((not xz) and ax == "Z"):
                parts.append(f'<circle cx="{tu(u):.1f}" cy="{tv(v):.1f}" r="{(R + tr) * scale:.1f}" fill="none" stroke="{stroke}" stroke-width="1.6"/>')
                if R - tr > 1:
                    parts.append(f'<circle cx="{tu(u):.1f}" cy="{tv(v):.1f}" r="{(R - tr) * scale:.1f}" fill="none" stroke="{stroke}" stroke-width="1.2" opacity="0.85"/>')
            else:
                parts.append(f'<rect x="{tu(u - R - tr):.1f}" y="{tv(v + tr if xz else v - tr):.1f}" width="{2 * (R + tr) * scale:.1f}" height="{2 * tr * scale:.1f}" fill="rgba(0,229,255,0.08)" stroke="{stroke}" stroke-width="1.4"/>')
        elif t in ("tube", "cone"):
            u1, v1 = _pt2(float(e.get("x1", 0)), float(e.get("y1", 0)), float(e.get("z1", z0)))
            u2, v2 = _pt2(float(e.get("x2", 0)), float(e.get("y2", 0)), float(e.get("z2", z0)))
            r1 = float(e.get("r1", e.get("radius", 6)))
            r2 = float(e.get("r2", r1)) if t == "cone" else r1
            du, dv = u2 - u1, v2 - v1
            ln = math.hypot(du, dv)
            if ln < 0.5:
                parts.append(f'<circle cx="{tu(u1):.1f}" cy="{tv(v1):.1f}" r="{max(r1, r2) * scale:.1f}" fill="rgba(0,229,255,0.12)" stroke="{stroke}" stroke-width="1.4"/>')
            else:
                nu, nv = -dv / ln, du / ln
                pts_q = [
                    (tu(u1 + nu * r1), tv(v1 + nv * r1)),
                    (tu(u2 + nu * r2), tv(v2 + nv * r2)),
                    (tu(u2 - nu * r2), tv(v2 - nv * r2)),
                    (tu(u1 - nu * r1), tv(v1 - nv * r1)),
                ]
                pstr = " ".join(f"{px:.1f},{py:.1f}" for px, py in pts_q)
                parts.append(f'<polygon points="{pstr}" fill="rgba(0,229,255,0.10)" stroke="{stroke}" stroke-width="1.4"/>')
        elif t == "sphere":
            u, v = _pt2(float(e.get("cx", 0)), float(e.get("cy", 0)), float(e.get("cz", z0)))
            r = float(e.get("radius", 10))
            parts.append(f'<circle cx="{tu(u):.1f}" cy="{tv(v):.1f}" r="{r * scale:.1f}" fill="rgba(0,255,136,0.12)" stroke="{stroke}" stroke-width="1.5"/>')
        elif t == "hole":
            cx, cy, r = float(e.get("cx", e.get("x", 0))), float(e.get("cy", e.get("y", 0))), float(e.get("radius", e.get("r", 4)))
            su, sv, sr = tu(cx), tv(z0 if xz else cy), r * scale
            parts.append(f'<circle cx="{su:.1f}" cy="{sv:.1f}" r="{sr:.1f}" fill="#040912" stroke="#00FF88" stroke-width="1.4"/>')
            parts.append(f'<line x1="{su - sr * 1.4:.1f}" y1="{sv:.1f}" x2="{su + sr * 1.4:.1f}" y2="{sv:.1f}" stroke="#38BDF8" stroke-width="0.8"/>')
            parts.append(f'<line x1="{su:.1f}" y1="{sv - sr * 1.4:.1f}" x2="{su:.1f}" y2="{sv + sr * 1.4:.1f}" stroke="#38BDF8" stroke-width="0.8"/>')
        elif t == "polygon" and e.get("points"):
            pts_str = " ".join(f"{tu(float(pt[0])):.1f},{tv(float(pt[1])):.1f}" for pt in e["points"])
            parts.append(f'<polygon points="{pts_str}" fill="rgba(0,255,136,0.10)" stroke="#00FF88" stroke-width="1.6"/>')
        elif t == "line":
            u1, v1 = _pt2(float(e.get("x1", 0)), float(e.get("y1", 0)), float(e.get("z1", z0)))
            u2, v2 = _pt2(float(e.get("x2", 0)), float(e.get("y2", 0)), float(e.get("z2", z0)))
            parts.append(f'<line x1="{tu(u1):.1f}" y1="{tv(v1):.1f}" x2="{tu(u2):.1f}" y2="{tv(v2):.1f}" stroke="{e.get("color", "#00FF88")}" stroke-width="{float(e.get("width", 1.4)):.1f}"/>')
        elif t == "dimension":
            u1, v1 = _pt2(float(e.get("x1", 0)), float(e.get("y1", 0)), float(e.get("z1", z0)))
            u2, v2 = _pt2(float(e.get("x2", 0)), float(e.get("y2", 0)), float(e.get("z2", z0)))
            x1, y1, x2, y2 = tu(u1), tv(v1), tu(u2), tv(v2)
            lbl = _html.escape(str(e.get("label") or ""))
            parts.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="#00FF88" stroke-width="1.1" stroke-dasharray="4 2"/>')
            parts.append(f'<circle cx="{x1:.1f}" cy="{y1:.1f}" r="2.5" fill="#00FF88"/><circle cx="{x2:.1f}" cy="{y2:.1f}" r="2.5" fill="#00FF88"/>')
            parts.append(f'<text x="{(x1 + x2) / 2:.1f}" y="{(y1 + y2) / 2 - 6:.1f}" text-anchor="middle" fill="#00FF88" font-family="Consolas,monospace" font-size="11" font-weight="700">{lbl}</text>')

    view_lbl = "ELEVAÇÃO XZ" if xz else "PLANTA XY"
    parts.append(f'<rect x="10" y="{H - 46}" width="{W - 20}" height="36" fill="#071120" stroke="#1E3F66"/>')
    parts.append(f'<text x="22" y="{H - 23}" fill="#00FF88" font-family="Consolas,monospace" font-size="12" font-weight="700">CADCRAFT // {_html.escape(doc.get("title", ""))} ({view_lbl})</text>')
    parts.append(f'<text x="{W - 22}" y="{H - 23}" text-anchor="end" fill="#7FD4FF" font-family="Consolas,monospace" font-size="11">PROJETISTA: MAXFABIO BAÉRE · UNID: {doc.get("units", "mm")} · REV {doc.get("revision", 1)} · {len(ents)} ENTIDADES</text>')
    parts.append("</svg>")
    out = PROJECTS_DIR / f"{doc['name']}_blueprint2d.svg"
    out.write_text("\n".join(parts), encoding="utf-8")
    return out


# ── Native Exporters: DXF (CATIA/AutoCAD/CADCraft) · STL (3D) · CATScript ────

def export_dxf(doc: dict[str, Any]) -> Path:
    """Zero-dependency valid ASCII DXF R12 exporter (XY top view or XZ side elevation for vehicles/complex assemblies)."""
    lines = ["0", "SECTION", "2", "HEADER", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
    xz = _is_xz_view(doc)

    def _p2(x: float, y: float, z: float) -> tuple[float, float]:
        return (x, z) if xz else (x, y)

    def add_line(x1, y1, x2, y2, layer="CONTORNO"):
        lines.extend(["0", "LINE", "8", layer, "10", f"{x1:.4f}", "20", f"{y1:.4f}", "30", "0.0", "11", f"{x2:.4f}", "21", f"{y2:.4f}", "31", "0.0"])

    def add_circle(cx, cy, r, layer="CONTORNO"):
        if r > 0.05:
            lines.extend(["0", "CIRCLE", "8", layer, "10", f"{cx:.4f}", "20", f"{cy:.4f}", "30", "0.0", "40", f"{r:.4f}"])

    def add_rect(u0, v0, w, h, layer="CONTORNO"):
        add_line(u0, v0, u0 + w, v0, layer)
        add_line(u0 + w, v0, u0 + w, v0 + h, layer)
        add_line(u0 + w, v0 + h, u0, v0 + h, layer)
        add_line(u0, v0 + h, u0, v0, layer)

    for e in doc.get("entities", []):
        t = e.get("type")
        layer = str(e.get("layer", "CONTORNO"))
        z0 = float(e.get("z", 0))
        h = float(e.get("h", 10))
        if t in ("box", "rect"):
            x, y, w, d = float(e.get("x", 0)), float(e.get("y", 0)), float(e.get("w", 20)), float(e.get("d", 20))
            if xz:
                add_rect(x, z0, w, h, layer)
            else:
                add_rect(x, y, w, d, layer)
        elif t in ("cylinder", "circle", "hole"):
            cx, cy, r = float(e.get("cx", e.get("x", 0))), float(e.get("cy", e.get("y", 0))), float(e.get("radius", e.get("r", 10)))
            if xz:
                add_rect(cx - r, z0, 2 * r, h, layer)
            else:
                add_circle(cx, cy, r, layer)
        elif t in ("wheel", "torus", "ring"):
            cx, cy, cz = float(e.get("cx", 0)), float(e.get("cy", 0)), float(e.get("cz", z0))
            R = float(e.get("radius", 30))
            tr = float(e.get("tube_radius", max(2.0, R * 0.1)))
            ax = str(e.get("axis", "Y")).upper()
            u, v = _p2(cx, cy, cz)
            if (xz and ax == "Y") or ((not xz) and ax == "Z"):
                add_circle(u, v, R + tr, layer)
                if R - tr > 0.5:
                    add_circle(u, v, R - tr, layer)
            else:
                add_rect(u - R - tr, v - tr, 2 * (R + tr), 2 * tr, layer)
        elif t in ("tube", "cone"):
            u1, v1 = _p2(float(e.get("x1", 0)), float(e.get("y1", 0)), float(e.get("z1", z0)))
            u2, v2 = _p2(float(e.get("x2", 0)), float(e.get("y2", 0)), float(e.get("z2", z0)))
            r1 = float(e.get("r1", e.get("radius", 6)))
            r2 = float(e.get("r2", r1)) if t == "cone" else r1
            du, dv = u2 - u1, v2 - v1
            ln = math.hypot(du, dv)
            if ln < 0.5:
                add_circle(u1, v1, max(r1, r2), layer)
            else:
                nu, nv = -dv / ln, du / ln
                p_a = (u1 + nu * r1, v1 + nv * r1)
                p_b = (u2 + nu * r2, v2 + nv * r2)
                p_c = (u2 - nu * r2, v2 - nv * r2)
                p_d = (u1 - nu * r1, v1 - nv * r1)
                add_line(p_a[0], p_a[1], p_b[0], p_b[1], layer)
                add_line(p_b[0], p_b[1], p_c[0], p_c[1], layer)
                add_line(p_c[0], p_c[1], p_d[0], p_d[1], layer)
                add_line(p_d[0], p_d[1], p_a[0], p_a[1], layer)
        elif t == "sphere":
            u, v = _p2(float(e.get("cx", 0)), float(e.get("cy", 0)), float(e.get("cz", z0)))
            add_circle(u, v, float(e.get("radius", 10)), layer)
        elif t in ("line", "dimension"):
            u1, v1 = _p2(float(e.get("x1", 0)), float(e.get("y1", 0)), float(e.get("z1", z0)))
            u2, v2 = _p2(float(e.get("x2", 0)), float(e.get("y2", 0)), float(e.get("z2", z0)))
            add_line(u1, v1, u2, v2, layer)
        elif t == "polygon" and isinstance(e.get("points"), list):
            pts = e["points"]
            for i in range(len(pts)):
                p1, p2 = pts[i], pts[(i + 1) % len(pts)]
                add_line(float(p1[0]), float(p1[1]), float(p2[0]), float(p2[1]), layer)

    lines.extend(["0", "ENDSEC", "0", "EOF"])
    out = PROJECTS_DIR / f"{doc['name']}.dxf"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def _tri_normal(a, b, c):
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    ln = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
    return nx / ln, ny / ln, nz / ln


def _ortho_basis_py(dx: float, dy: float, dz: float):
    ln = math.sqrt(dx * dx + dy * dy + dz * dz) or 1.0
    wx, wy, wz = dx / ln, dy / ln, dz / ln
    up = (0.0, 0.0, 1.0) if abs(wz) < 0.9 else (1.0, 0.0, 0.0)
    ux = up[1] * wz - up[2] * wy
    uy = up[2] * wx - up[0] * wz
    uz = up[0] * wy - up[1] * wx
    ul = math.sqrt(ux * ux + uy * uy + uz * uz) or 1.0
    ux, uy, uz = ux / ul, uy / ul, uz / ul
    vx = wy * uz - wz * uy
    vy = wz * ux - wx * uz
    vz = wx * uy - wy * ux
    return (ux, uy, uz), (vx, vy, vz), (wx, wy, wz)


def _mesh_triangles(doc: dict[str, Any]) -> list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]:
    tris = []

    def add_quad(p0, p1, p2, p3):
        tris.append((p0, p1, p2))
        tris.append((p0, p2, p3))

    def add_frustum(p1, p2, r1, r2, segs=16):
        dx, dy, dz = p2[0] - p1[0], p2[1] - p1[1], p2[2] - p1[2]
        if math.sqrt(dx * dx + dy * dy + dz * dz) < 0.05:
            return
        u, v, _ = _ortho_basis_py(dx, dy, dz)
        ring1, ring2 = [], []
        for i in range(segs):
            a = (i / segs) * 2.0 * math.pi
            ca, sa = math.cos(a), math.sin(a)
            ring1.append((p1[0] + r1 * (ca * u[0] + sa * v[0]), p1[1] + r1 * (ca * u[1] + sa * v[1]), p1[2] + r1 * (ca * u[2] + sa * v[2])))
            ring2.append((p2[0] + r2 * (ca * u[0] + sa * v[0]), p2[1] + r2 * (ca * u[1] + sa * v[1]), p2[2] + r2 * (ca * u[2] + sa * v[2])))
        for i in range(segs):
            j = (i + 1) % segs
            if r1 > 0.2:
                tris.append((p1, ring1[j], ring1[i]))
            if r2 > 0.2:
                tris.append((p2, ring2[i], ring2[j]))
            add_quad(ring1[i], ring1[j], ring2[j], ring2[i])

    for e in doc.get("entities", []):
        t = e.get("type")
        z0 = float(e.get("z", 0))
        z1 = z0 + max(0.5, float(e.get("h", 10)))
        if t in ("box", "rect"):
            x0, y0 = float(e.get("x", 0)), float(e.get("y", 0))
            x1, y1 = x0 + float(e.get("w", 20)), y0 + float(e.get("d", 20))
            b0, b1, b2, b3 = (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0)
            t0, t1, t2, t3 = (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)
            add_quad(b0, b3, b2, b1)
            add_quad(t0, t1, t2, t3)
            add_quad(b0, b1, t1, t0)
            add_quad(b1, b2, t2, t1)
            add_quad(b2, b3, t3, t2)
            add_quad(b3, b0, t0, t3)
        elif t in ("cylinder", "circle"):
            cx, cy, r = float(e.get("cx", e.get("x", 0))), float(e.get("cy", e.get("y", 0))), float(e.get("radius", e.get("r", 10)))
            ax = str(e.get("axis", "Z")).upper()
            h_len = max(0.5, float(e.get("h", 10)))
            if ax == "X":
                add_frustum((cx, cy, z0), (cx + h_len, cy, z0), r, r, 24)
            elif ax == "Y":
                add_frustum((cx, cy, z0), (cx, cy + h_len, z0), r, r, 24)
            else:
                add_frustum((cx, cy, z0), (cx, cy, z1), r, r, 28)
        elif t == "tube":
            p1 = (float(e.get("x1", 0)), float(e.get("y1", 0)), float(e.get("z1", z0)))
            p2 = (float(e.get("x2", 0)), float(e.get("y2", 0)), float(e.get("z2", z0)))
            r = max(0.5, float(e.get("radius", 6)))
            add_frustum(p1, p2, r, r, 14)
        elif t == "cone":
            p1 = (float(e.get("x1", 0)), float(e.get("y1", 0)), float(e.get("z1", z0)))
            p2 = (float(e.get("x2", 0)), float(e.get("y2", 0)), float(e.get("z2", z1)))
            add_frustum(p1, p2, max(0.3, float(e.get("r1", 12))), max(0.2, float(e.get("r2", 0.3))), 20)
        elif t in ("wheel", "torus", "ring"):
            cx, cy, cz = float(e.get("cx", 0)), float(e.get("cy", 0)), float(e.get("cz", z0))
            R = max(2.0, float(e.get("radius", 30)))
            tr = max(1.0, float(e.get("tube_radius", R * 0.1)))
            ax = str(e.get("axis", "Y")).upper()
            av = (1.0, 0.0, 0.0) if ax == "X" else (0.0, 1.0, 0.0) if ax == "Y" else (0.0, 0.0, 1.0)
            u, v, w = _ortho_basis_py(*av)
            n_maj, n_min = 28, 10
            grid = []
            for i in range(n_maj):
                th = (i / n_maj) * 2.0 * math.pi
                ct, st = math.cos(th), math.sin(th)
                rx, ry, rz = ct * u[0] + st * v[0], ct * u[1] + st * v[1], ct * u[2] + st * v[2]
                ring = []
                for j in range(n_min):
                    ph = (j / n_min) * 2.0 * math.pi
                    cp, sp = math.cos(ph), math.sin(ph)
                    rad_tot = R + tr * cp
                    ring.append((cx + rad_tot * rx + tr * sp * w[0], cy + rad_tot * ry + tr * sp * w[1], cz + rad_tot * rz + tr * sp * w[2]))
                grid.append(ring)
            for i in range(n_maj):
                ni = (i + 1) % n_maj
                for j in range(n_min):
                    nj = (j + 1) % n_min
                    add_quad(grid[i][j], grid[ni][j], grid[ni][nj], grid[i][nj])
        elif t == "sphere":
            cx, cy, cz = float(e.get("cx", 0)), float(e.get("cy", 0)), float(e.get("cz", z0))
            r = max(1.0, float(e.get("radius", 10)))
            stacks, slices = 8, 14
            for i in range(stacks):
                lat0 = math.pi * (-0.5 + i / stacks)
                lat1 = math.pi * (-0.5 + (i + 1) / stacks)
                z_a, r_a = r * math.sin(lat0), r * math.cos(lat0)
                z_b, r_b = r * math.sin(lat1), r * math.cos(lat1)
                for j in range(slices):
                    l0 = 2.0 * math.pi * j / slices
                    l1 = 2.0 * math.pi * (j + 1) / slices
                    p00 = (cx + r_a * math.cos(l0), cy + r_a * math.sin(l0), cz + z_a)
                    p10 = (cx + r_a * math.cos(l1), cy + r_a * math.sin(l1), cz + z_a)
                    p11 = (cx + r_b * math.cos(l1), cy + r_b * math.sin(l1), cz + z_b)
                    p01 = (cx + r_b * math.cos(l0), cy + r_b * math.sin(l0), cz + z_b)
                    add_quad(p00, p10, p11, p01)
        elif t == "polygon" and isinstance(e.get("points"), list) and len(e["points"]) >= 3:
            pts = [(float(p[0]), float(p[1])) for p in e["points"]]
            cx = sum(p[0] for p in pts) / len(pts)
            cy = sum(p[1] for p in pts) / len(pts)
            cb, ct = (cx, cy, z0), (cx, cy, z1)
            for i in range(len(pts)):
                j = (i + 1) % len(pts)
                b0, b1 = (pts[i][0], pts[i][1], z0), (pts[j][0], pts[j][1], z0)
                t0, t1 = (pts[i][0], pts[i][1], z1), (pts[j][0], pts[j][1], z1)
                tris.append((cb, b1, b0))
                tris.append((ct, t0, t1))
                add_quad(b0, b1, t1, t0)
    return tris


def export_stl(doc: dict[str, Any]) -> Path:
    tris = _mesh_triangles(doc)
    out_lines = [f"solid {doc['name']}"]
    for a, b, c in tris:
        nx, ny, nz = _tri_normal(a, b, c)
        out_lines.append(f"  facet normal {nx:.5f} {ny:.5f} {nz:.5f}")
        out_lines.append("    outer loop")
        out_lines.append(f"      vertex {a[0]:.4f} {a[1]:.4f} {a[2]:.4f}")
        out_lines.append(f"      vertex {b[0]:.4f} {b[1]:.4f} {b[2]:.4f}")
        out_lines.append(f"      vertex {c[0]:.4f} {c[1]:.4f} {c[2]:.4f}")
        out_lines.append("    endloop")
        out_lines.append("  endfacet")
    out_lines.append(f"endsolid {doc['name']}")
    out = PROJECTS_DIR / f"{doc['name']}.stl"
    out.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return out


def export_catscript(doc: dict[str, Any]) -> Path:
    """Generate a ready-to-run CATIA V5 CATScript macro creating native PartBody Sketches + Pads."""
    lines = [
        "' Generated by JARVIS CADCraft — Ready for CATIA V5/V6 Macro Execution",
        f"' Project: {doc.get('title', '')} | Author: MAXFABIO BAERE",
        "Language=\"VBSCRIPT\"",
        "Sub CATMain()",
        "  Dim partDoc As PartDocument",
        "  Set partDoc = CATIA.Documents.Add(\"Part\")",
        "  Dim part As Part : Set part = partDoc.Part",
        "  Dim bodies As Bodies : Set bodies = part.Bodies",
        "  Dim body As Body : Set body = bodies.Item(\"PartBody\")",
        "  Dim sf As ShapeFactory : Set sf = part.ShapeFactory",
        "  Dim xyPlane As Reference : Set xyPlane = part.OriginElements.PlaneXY",
    ]
    idx = 0
    for e in doc.get("entities", []):
        t = e.get("type")
        h = max(1.0, float(e.get("h", 10)))
        if t in ("box", "rect"):
            idx += 1
            x0, y0 = float(e.get("x", 0)), float(e.get("y", 0))
            x1, y1 = x0 + float(e.get("w", 20)), y0 + float(e.get("d", 20))
            lines.extend([
                f"  ' Entity {e.get('id')}: {e.get('name')}",
                f"  Dim sk{idx} As Sketch : Set sk{idx} = body.Sketches.Add(xyPlane)",
                f"  Dim f2d{idx} As Factory2D : Set f2d{idx} = sk{idx}.OpenEdition()",
                f"  f2d{idx}.CreateLine {x0:.2f}, {y0:.2f}, {x1:.2f}, {y0:.2f}",
                f"  f2d{idx}.CreateLine {x1:.2f}, {y0:.2f}, {x1:.2f}, {y1:.2f}",
                f"  f2d{idx}.CreateLine {x1:.2f}, {y1:.2f}, {x0:.2f}, {y1:.2f}",
                f"  f2d{idx}.CreateLine {x0:.2f}, {y1:.2f}, {x0:.2f}, {y0:.2f}",
                f"  sk{idx}.CloseEdition",
                f"  sf.AddNewPad sk{idx}, {h:.2f}",
            ])
        elif t in ("cylinder", "circle"):
            idx += 1
            cx, cy, r = float(e.get("cx", e.get("x", 0))), float(e.get("cy", e.get("y", 0))), float(e.get("radius", e.get("r", 10)))
            lines.extend([
                f"  ' Entity {e.get('id')}: {e.get('name')}",
                f"  Dim sk{idx} As Sketch : Set sk{idx} = body.Sketches.Add(xyPlane)",
                f"  Dim f2d{idx} As Factory2D : Set f2d{idx} = sk{idx}.OpenEdition()",
                f"  f2d{idx}.CreateClosedCircle {cx:.2f}, {cy:.2f}, {r:.2f}",
                f"  sk{idx}.CloseEdition",
                f"  sf.AddNewPad sk{idx}, {h:.2f}",
            ])
    lines.extend(["  part.Update", "End Sub"])
    out = PROJECTS_DIR / f"{doc['name']}.CATScript"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def render_interactive_viewer(doc: dict[str, Any]) -> dict[str, Path]:
    """Render Anatomy 3D SVG + 2D Blueprint SVG + DXF + STL + Interactive Neon HTML Viewer."""
    svg3d = render_anatomy_3d(doc)
    svg2d = render_blueprint_2d(doc)
    dxf = export_dxf(doc)
    stl = export_stl(doc)
    cat = export_catscript(doc)

    raw3d = svg3d.read_text(encoding="utf-8") if svg3d and svg3d.is_file() else svg2d.read_text(encoding="utf-8")
    raw2d = svg2d.read_text(encoding="utf-8")

    rows = "".join(
        f"<tr><td>{_html.escape(str(e.get('id')))}</td><td><strong>{_html.escape(str(e.get('name')))}</strong></td>"
        f"<td>{_html.escape(str(e.get('type')))}</td><td>{_html.escape(str(e.get('layer','')))}</td>"
        f"<td>w={e.get('w','-')} d={e.get('d','-')} r={e.get('radius', e.get('r','-'))} h={e.get('h','-')} z={e.get('z',0)}</td></tr>"
        for e in doc.get("entities", [])
    )

    viewer_html = f"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="UTF-8"><title>CADCRAFT // {_html.escape(doc.get('title',''))}</title>
<style>
  body {{ margin:0; background:#05080F; color:#ECF6FF; font-family:Bahnschrift,Segoe UI,sans-serif; padding:16px 20px; }}
  .hdr {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:10px; border:1px solid #00E5FF; background:#091322; padding:12px 16px; margin-bottom:12px; }}
  .hdr h1 {{ margin:0; font-size:1.15rem; letter-spacing:2px; color:#FFF; }}
  .hdr h1 span {{ color:#00FF88; }}
  .btns {{ display:flex; gap:8px; flex-wrap:wrap; }}
  .btn {{ padding:7px 12px; background:#0B192C; border:1px solid #00E5FF; color:#ECF6FF; font-family:Consolas,monospace; font-size:0.78rem; font-weight:700; cursor:pointer; text-decoration:none; }}
  .btn.active, .btn:hover {{ background:#00FF88; color:#05080F; border-color:#00FF88; }}
  .stage {{ border:1px solid #1E3A5A; background:#050B15; padding:10px; overflow:auto; text-align:center; }}
  .stage svg {{ max-width:100%; height:auto; max-height:64vh; }}
  table {{ width:100%; border-collapse:collapse; margin-top:14px; font-family:Consolas,monospace; font-size:0.78rem; }}
  th, td {{ border:1px solid #1B324C; padding:6px 9px; text-align:left; }}
  th {{ background:#0B182A; color:#00E5FF; }}
</style></head>
<body>
  <div class="hdr">
    <div>
      <h1>CADCRAFT ANATOMY <span>// {_html.escape(doc.get('title',''))}</span></h1>
      <div style="font-family:Consolas,monospace;font-size:0.75rem;color:#84A0BC;margin-top:3px;">
        Projetista: MAXFABIO BAÉRE · Unid: {doc.get('units','mm')} · Rev {doc.get('revision',1)} · {len(doc.get('entities',[]))} entidades · Pasta: G:\\Ollama Local\\CADCraft_Projects
      </div>
    </div>
    <div class="btns">
      <button id="b3d" class="btn active" onclick="showView('3d')">🧊 ANATOMY 3D ISOMÉTRICO</button>
      <button id="b2d" class="btn" onclick="showView('2d')">📐 PLANTA 2D COTADA</button>
      <a class="btn" href="{dxf.name}" download>⬇ DXF (CATIA/AutoCAD)</a>
      <a class="btn" href="{stl.name}" download>⬇ STL (3D)</a>
      <a class="btn" href="{cat.name}" download>⬇ CATScript (CATIA V5)</a>
    </div>
  </div>
  <div id="v3d" class="stage">{raw3d}</div>
  <div id="v2d" class="stage" style="display:none;">{raw2d}</div>
  <table>
    <thead><tr><th>ID</th><th>Peça / Entidade</th><th>Tipo</th><th>Camada</th><th>Dimensões ({doc.get('units','mm')})</th></tr></thead>
    <tbody>{rows}</tbody>
  </table>
  <script>
    function showView(v) {{
      document.getElementById('v3d').style.display = v === '3d' ? 'block' : 'none';
      document.getElementById('v2d').style.display = v === '2d' ? 'block' : 'none';
      document.getElementById('b3d').classList.toggle('active', v === '3d');
      document.getElementById('b2d').classList.toggle('active', v === '2d');
    }}
  </script>
</body></html>"""
    viewer = PROJECTS_DIR / f"{doc['name']}_viewer.html"
    viewer.write_text(viewer_html, encoding="utf-8")
    return {"viewer": viewer, "svg3d": svg3d or svg2d, "svg2d": svg2d, "dxf": dxf, "stl": stl, "catscript": cat}


# ── UI Automation Bridge (Opção 1: core.screenview + core.screenact) ─────────

def uia_inspect_cad_app() -> dict[str, Any]:
    """Read real Windows Accessibility controls of the active CAD/drawing app via screenview.py."""
    from jarvis_core import ui_probe as screenview
    view = screenview.look()
    controls = []
    canvas_rect = None
    best_area = 0
    for el in (view.elements or []):
        rect = getattr(el, "rect", None)
        if not rect or len(rect) != 4:
            continue
        x1, y1, x2, y2 = rect
        area = max(0, x2 - x1) * max(0, y2 - y1)
        role = str(getattr(el, "role", "") or "")
        name = str(getattr(el, "name", "") or "")
        if role.lower() in ("pane", "document", "custom", "image", "group", "client") and area > best_area and area > 40000:
            best_area = area
            canvas_rect = rect
        if name.strip():
            controls.append({"name": name[:50], "role": role, "rect": rect})
    return {
        "app": getattr(view, "app", "unknown"),
        "source": getattr(view, "source", "uia"),
        "total_elements": len(view.elements or []),
        "canvas_rect": canvas_rect,
        "controls_preview": controls[:24],
    }


def uia_click_tool(tool_name: str) -> str:
    """Find and click a real tool/button in any open CAD/drawing app via screenview + screenact."""
    from jarvis_core import ui_probe as screenview, ui_probe as screenact
    q = (tool_name or "").strip().lower()
    if not q:
        return "Nenhum nome de ferramenta informado."
    view = screenview.look()
    best = None
    best_score = 0
    for el in (view.elements or []):
        name = str(getattr(el, "name", "") or "").lower()
        role = str(getattr(el, "role", "") or "").lower()
        if not name:
            continue
        score = 0
        if q == name:
            score += 10
        elif q in name:
            score += 5
        for tok in q.split():
            if len(tok) >= 2 and tok in name:
                score += 2
        if role in ("button", "menuitem", "tabitem", "radiobutton", "checkbox", "edit"):
            score += 2
        if score > best_score:
            best_score = score
            best = el
    if not best or best_score < 2:
        return f"Não encontrei o controle '{tool_name}' na janela ativa ({getattr(view, 'app', 'desconhecida')})."
    res = screenact.click(best)
    return f"Cliquei em '{getattr(best, 'name', tool_name)}' ({getattr(best, 'role', '')}) em {getattr(view, 'app', '')}: {res}"


def uia_draw_shape_on_canvas(shape: str = "rect", size_px: int = 180, sides: int = 6) -> str:
    """Draw a precise geometric shape inside the active drawing/CAD app's real UIA canvas."""
    from jarvis_core import ui_probe as screenact
    info = uia_inspect_cad_app()
    rect = info.get("canvas_rect")
    if rect:
        cx = int((rect[0] + rect[2]) / 2)
        cy = int((rect[1] + rect[3]) / 2)
    else:
        import pyautogui
        w, h = pyautogui.size()
        cx, cy = w // 2, h // 2

    half = max(30, min(320, int(size_px) // 2))
    sh = (shape or "rect").strip().lower()

    if sh in ("rect", "box", "retangulo", "quadrado"):
        pts = [(cx - half, cy - half), (cx + half, cy - half), (cx + half, cy + half), (cx - half, cy + half), (cx - half, cy - half)]
    elif sh in ("circle", "circulo"):
        segs = 28
        pts = [(int(cx + math.cos(i / segs * 2 * math.pi) * half), int(cy + math.sin(i / segs * 2 * math.pi) * half)) for i in range(segs + 1)]
    elif sh in ("triangle", "triangulo"):
        pts = [(cx, cy - half), (cx + half, cy + half), (cx - half, cy + half), (cx, cy - half)]
    elif sh in ("star", "estrela"):
        pts = []
        for i in range(11):
            a = -math.pi / 2 + i * math.pi / 5
            r = half if i % 2 == 0 else int(half * 0.45)
            pts.append((int(cx + math.cos(a) * r), int(cy + math.sin(a) * r)))
    else:
        n = max(3, min(16, int(sides or 6)))
        pts = [(int(cx + math.cos(i / n * 2 * math.pi) * half), int(cy + math.sin(i / n * 2 * math.pi) * half)) for i in range(n + 1)]

    import pyautogui
    pyautogui.moveTo(pts[0][0], pts[0][1], duration=0.1)
    pyautogui.mouseDown(button="left")
    try:
        for px, py in pts[1:]:
            pyautogui.moveTo(px, py, duration=0.04)
    finally:
        pyautogui.mouseUp(button="left")
    return f"Desenhei '{sh}' ({size_px}px) no canvas real de {info.get('app', 'app ativo')} centrado em ({cx},{cy})."


# ── Live Direct TCP Bridge to CADCraft 0.21.0 (--control 7979, Zero OpenCode!) ──

def _control_token_path(port: int = CADCRAFT_PORT) -> Path:
    local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local_app) / f"cadcraft-control-{port}.token"


def _read_control_token(port: int = CADCRAFT_PORT) -> str:
    tp = _control_token_path(port)
    if tp.is_file():
        return tp.read_text(encoding="utf-8", errors="ignore").strip()
    return ""


def is_cadcraft_live(port: int = CADCRAFT_PORT) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.6):
            return True
    except Exception:
        return False


def ensure_cadcraft_live(port: int = CADCRAFT_PORT, wait_seconds: float = 12.0) -> tuple[bool, str]:
    """Ensure native CADCraft 0.21.0 is open with --control 7979 (without launching OpenCode)."""
    if is_cadcraft_live(port) and _read_control_token(port):
        return True, f"CADCraft 0.21.0 já conectado na porta {port}."
    if not CADCRAFT_EXE.is_file():
        return False, f"Executável CADCraft 0.21.0 não encontrado em {CADCRAFT_EXE}."
    try:
        subprocess.Popen(
            [str(CADCRAFT_EXE), "--control", str(port)],
            cwd=str(CADCRAFT_EXE.parent),
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
        )
    except Exception as exc:
        return False, f"Falha ao abrir CADCraft: {exc}"

    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        if is_cadcraft_live(port) and _read_control_token(port):
            time.sleep(0.35)
            return True, f"CADCraft 0.21.0 iniciado no modo controle ao vivo (porta {port})."
        time.sleep(0.35)
    return False, f"CADCraft abriu, mas a porta de controle {port} não respondeu em {wait_seconds:.0f}s."


def cadcraft_rpc(method: str, params: dict[str, Any] | None = None, port: int = CADCRAFT_PORT, auto_launch: bool = True, timeout: float = 20.0) -> dict[str, Any]:
    """Direct JSON-lines RPC call to CADCraft 0.21.0 on 127.0.0.1:7979 (with automatic session token auth)."""
    if auto_launch:
        ok, msg = ensure_cadcraft_live(port)
        if not ok:
            return {"ok": False, "error": msg}
    elif not is_cadcraft_live(port):
        return {"ok": False, "error": f"CADCraft não está aberto na porta {port}."}

    token = _read_control_token(port)
    if not token:
        return {"ok": False, "error": f"Token de controle não encontrado em {_control_token_path(port)}."}

    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            rfile = sock.makefile("r", encoding="utf-8", newline="\n")

            def _send(req_id: int, meth: str, prm: dict[str, Any] | None) -> dict[str, Any]:
                payload: dict[str, Any] = {"id": req_id, "method": meth, "token": token}
                if prm is not None:
                    payload["params"] = prm
                sock.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
                line = rfile.readline()
                if not line:
                    return {"ok": False, "error": "Conexão encerrada pelo CADCraft"}
                return json.loads(line)

            # Authenticate connection with a tiny ping first (unlocks full 256 MiB line limit!)
            if method != "ping":
                p_res = _send(1, "ping", None)
                if not p_res.get("ok"):
                    return p_res
            return _send(2, method, params)
    except Exception as exc:
        return {"ok": False, "error": f"Erro TCP porta {port}: {exc}"}


def live_open_dxf_in_cadcraft(dxf_path: Path, port: int = CADCRAFT_PORT, focus: bool = True) -> dict[str, Any]:
    """Open a DXF directly inside the live CADCraft 0.21.0 window and zoom to extents."""
    res = cadcraft_rpc("app.open", {"path": str(dxf_path)}, port=port, auto_launch=True)
    if not res.get("ok"):
        # Fallback via engine.execute("open", ...) if app.open signature differs
        res = cadcraft_rpc("engine.execute", {"command": "open", "params": {"path": str(dxf_path)}}, port=port, auto_launch=False)
    if res.get("ok"):
        cadcraft_rpc("cmdline.input", {"text": "zoom e"}, port=port, auto_launch=False)
        if focus:
            cadcraft_rpc("ui.focus", None, port=port, auto_launch=False)
    return res


def live_cmdline(text: str, port: int = CADCRAFT_PORT, focus: bool = True) -> dict[str, Any]:
    res = cadcraft_rpc("cmdline.input", {"text": str(text)}, port=port, auto_launch=True)
    if res.get("ok") and focus:
        cadcraft_rpc("ui.focus", None, port=port, auto_launch=False)
    return res


def live_script(script_text: str, port: int = CADCRAFT_PORT, zoom_fit: bool = True, focus: bool = True) -> dict[str, Any]:
    res = cadcraft_rpc("cmdline.script", {"text": str(script_text)}, port=port, auto_launch=True)
    if res.get("ok"):
        if zoom_fit:
            cadcraft_rpc("cmdline.input", {"text": "zoom e"}, port=port, auto_launch=False)
        if focus:
            cadcraft_rpc("ui.focus", None, port=port, auto_launch=False)
    return res


def live_inspect(port: int = CADCRAFT_PORT) -> dict[str, Any]:
    return cadcraft_rpc("drawing.inspect", {"entities": True, "limit": 50}, port=port, auto_launch=True)


def live_new_metric(port: int = CADCRAFT_PORT) -> dict[str, Any]:
    res = cadcraft_rpc("engine.execute", {"command": "new", "params": {"metric": True}}, port=port, auto_launch=True)
    if res.get("ok"):
        cadcraft_rpc("ui.focus", None, port=port, auto_launch=False)
    return res


def live_save(path: str, port: int = CADCRAFT_PORT) -> dict[str, Any]:
    out = Path(path)
    if not out.is_absolute():
        PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
        out = PROJECTS_DIR / path
    res = cadcraft_rpc("app.save", {"path": str(out)}, port=port, auto_launch=True)
    if not res.get("ok"):
        res = cadcraft_rpc("engine.execute", {"command": "saveas", "params": {"path": str(out)}}, port=port, auto_launch=False)
    return {"path": str(out), **res}
