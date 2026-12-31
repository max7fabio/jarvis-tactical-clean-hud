"""
100% Self-Contained Compact Built-In Music Pack for JARVIS Tactical Clean HUD.
Contains ONLY Public Domain classical compositions (pre-1900 composers & traditional folk)
and 100% original MIT-licensed riffs, grooves, and guitar exercises across 10 genres.
Zero copyrighted tablatures, zero external file dependencies — compiles directly into .exe!
Stored as gzip-compressed JSON at jarvis_core/builtin_scores.json.gz.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import threading
from pathlib import Path
from typing import Any

PACK_PATH = Path(__file__).resolve().parent / "builtin_scores.json.gz"
_LOCK = threading.Lock()
_CACHE: dict[str, Any] | None = None

# Standard guitar tuning (string 1=high E4 -> string 6=low E2)
_STD_TUNING = [64, 59, 55, 50, 45, 40]
_BASS_TUNING = [43, 38, 33, 28]


def _midi_to_tab(midi: int, tuning: list[int] = _STD_TUNING) -> tuple[int, int]:
    """Map MIDI pitch to the most playable (string 1..N, fret 0..20) position."""
    best_s, best_f, best_cost = 1, 0, 999
    for idx, open_m in enumerate(tuning):
        fret = midi - open_m
        if 0 <= fret <= 20:
            cost = abs(fret - 4) + (0 if fret > 0 else -1)
            if cost < best_cost:
                best_s, best_f, best_cost = idx + 1, fret, cost
    if best_cost == 999:
        # Clamp into range
        if midi > tuning[0]:
            return 1, min(20, midi - tuning[0])
        return len(tuning), 0
    return best_s, best_f


def _mk_id(genre: str, title: str) -> str:
    h = hashlib.sha1(f"{genre}|{title}".encode("utf-8")).hexdigest()[:10]
    return f"bi_{h}"


def _build_track(
    genre_id: str,
    genre_label: str,
    title: str,
    artist: str,
    bpm: int,
    lead_events: list[tuple[float, float, int, int]],
    bass_events: list[tuple[float, float, int, int]] | None = None,
    num: int = 4,
    den: int = 4,
    lead_name: str = "Guitarra",
    bass_name: str = "Baixo",
) -> dict[str, Any]:
    """Build a compact structured score compatible with JarvisMusicPlayer."""
    notes: list[dict[str, Any]] = []
    bar_beats = float(num) * (4.0 / float(den))
    for t, d, midi, vel in lead_events:
        s, f = _midi_to_tab(midi, _STD_TUNING)
        notes.append({
            "t": round(t, 4),
            "d": round(max(0.08, d), 4),
            "m": int(midi),
            "s": s,
            "f": f,
            "v": int(vel),
            "tr": 0,
            "ms": int(t // bar_beats),
        })
    tracks = [
        {"index": 0, "name": lead_name, "strings": 6, "tuning": _STD_TUNING, "is_percussion": False, "capo": 0, "program": 24}
    ]
    if bass_events:
        tracks.append(
            {"index": 1, "name": bass_name, "strings": 4, "tuning": _BASS_TUNING, "is_percussion": False, "capo": 0, "program": 33}
        )
        for t, d, midi, vel in bass_events:
            s, f = _midi_to_tab(midi, _BASS_TUNING)
            notes.append({
                "t": round(t, 4),
                "d": round(max(0.12, d), 4),
                "m": int(midi),
                "s": min(6, s + 2),
                "f": f,
                "v": int(vel),
                "tr": 1,
                "ms": int(t // bar_beats),
            })
    notes.sort(key=lambda n: (n["t"], n["tr"], -n["m"]))
    total_beats = max((n["t"] + n["d"] for n in notes), default=bar_beats)
    n_measures = max(1, int((total_beats + bar_beats - 0.01) // bar_beats))
    measures = [
        {"index": i, "num": num, "den": den, "start_beat": round(i * bar_beats, 3), "dur_beats": bar_beats}
        for i in range(n_measures)
    ]
    return {
        "ok": True,
        "id": _mk_id(genre_id, title),
        "format": "JARVIS Built-in Score",
        "title": title,
        "artist": artist,
        "genre": genre_id,
        "genre_label": genre_label,
        "ext": ".jtab",
        "bpm": int(bpm),
        "tracks": tracks,
        "measures": measures,
        "notes": notes,
        "total_beats": round(total_beats, 3),
        "truncated": False,
    }


def _arp(chords: list[tuple[list[int], int]], pattern: list[int], step: float = 0.5, vel: int = 94) -> tuple[list[tuple[float, float, int, int]], list[tuple[float, float, int, int]]]:
    lead: list[tuple[float, float, int, int]] = []
    bass: list[tuple[float, float, int, int]] = []
    t = 0.0
    for pitches, beats in chords:
        bass.append((t, float(beats) * 0.9, pitches[0] - 12 if pitches[0] >= 48 else pitches[0], 88))
        steps = max(1, int(round(beats / step)))
        for i in range(steps):
            idx = pattern[i % len(pattern)] % len(pitches)
            lead.append((t + i * step, step * 0.95, pitches[idx], vel if i % 4 == 0 else max(68, vel - 12)))
        t += beats
    return lead, bass


def _melody(seq: list[tuple[int, float]], vel: int = 96) -> list[tuple[float, float, int, int]]:
    out: list[tuple[float, float, int, int]] = []
    t = 0.0
    for midi, dur in seq:
        if midi > 0:
            out.append((t, dur * 0.92, midi, vel))
        t += dur
    return out


def _bass_prog(roots: list[tuple[int, float]], vel: int = 84) -> list[tuple[float, float, int, int]]:
    out: list[tuple[float, float, int, int]] = []
    t = 0.0
    for midi, dur in roots:
        if midi > 0:
            out.append((t, dur * 0.9, midi, vel))
        t += dur
    return out


def _scale_run(root: int, intervals: list[int], step: float, cycles: int = 2, vel: int = 95) -> tuple[list[tuple[float, float, int, int]], list[tuple[float, float, int, int]]]:
    lead: list[tuple[float, float, int, int]] = []
    bass: list[tuple[float, float, int, int]] = []
    t = 0.0
    for c in range(cycles):
        bar_root = root + (0 if c % 2 == 0 else -5 if root > 45 else 5)
        bass.append((t, len(intervals) * step, max(36, bar_root - 12), 82))
        for iv in intervals:
            lead.append((t, step * 0.9, bar_root + iv, vel))
            t += step
        for iv in reversed(intervals[1:-1]):
            lead.append((t, step * 0.9, bar_root + iv, vel - 8))
            t += step
    return lead, bass


def _generate_all_scores() -> list[dict[str, Any]]:
    s: list[dict[str, Any]] = []

    # 1) Ambient Focus (Original)
    for name, bpm, chords in [
        ("Deep Telemetry", 78, [([52, 59, 64, 67], 4), ([48, 55, 60, 64], 4), ([55, 62, 67, 71], 4), ([50, 57, 62, 66], 4)] * 2),
        ("Orbital Drift", 72, [([50, 57, 62, 65], 4), ([45, 52, 57, 60], 4), ([48, 55, 60, 64], 4), ([53, 60, 65, 69], 4)] * 2),
        ("Starlight Reactor", 84, [([57, 60, 64, 71], 4), ([53, 57, 60, 64], 4), ([55, 59, 62, 67], 4), ([52, 55, 59, 64], 4)] * 2),
    ]:
        l, b = _arp(chords, [0, 1, 2, 3, 2, 1, 3, 2], step=0.5, vel=84)
        s.append(_build_track("Ambient_Focus", "Ambient Focus", name, "JARVIS Original (MIT)", bpm, l, b, lead_name="Synth Guitar"))

    # 2) Blues & Jazz (Original 12-bar / Swing)
    blues_chords = [
        ([57, 61, 64, 67], 4), ([57, 61, 64, 67], 4), ([57, 61, 64, 67], 4), ([57, 61, 64, 67], 4),
        ([50, 54, 57, 60], 4), ([50, 54, 57, 60], 4), ([57, 61, 64, 67], 4), ([57, 61, 64, 67], 4),
        ([52, 56, 59, 62], 4), ([50, 54, 57, 60], 4), ([57, 61, 64, 67], 4), ([52, 56, 59, 62], 4),
    ]
    l, b = _arp(blues_chords, [0, 2, 1, 3, 2, 0, 3, 1], step=0.5, vel=94)
    s.append(_build_track("Blues_Jazz", "Blues & Jazz", "Midnight 12-Bar Blues", "JARVIS Original (MIT)", 104, l, b))
    l, b = _arp([([50, 53, 57, 60], 4), ([55, 59, 62, 65], 4), ([48, 52, 55, 59], 4), ([57, 60, 64, 67], 4)] * 2, [0, 1, 3, 2, 0, 2, 3, 1], step=0.5, vel=90)
    s.append(_build_track("Blues_Jazz", "Blues & Jazz", "Autumn Swing Walking", "JARVIS Original (MIT)", 128, l, b))
    l, b = _scale_run(52, [0, 3, 5, 6, 7, 10, 12], 0.5, cycles=2, vel=96)
    s.append(_build_track("Blues_Jazz", "Blues & Jazz", "Blue Note Bebop", "JARVIS Original (MIT)", 138, l, b))
    l, b = _arp([([52, 55, 59, 62], 4), ([57, 60, 64, 67], 4), ([59, 62, 66, 69], 4), ([52, 55, 59, 64], 4)] * 2, [0, 2, 3, 1], step=0.5, vel=90)
    s.append(_build_track("Blues_Jazz", "Blues & Jazz", "Slow Delta Turnaround", "JARVIS Original (MIT)", 82, l, b))

    # 3) Bossa & Salsa (Original)
    for name, bpm, chords in [
        ("Copacabana Sunset", 122, [([53, 57, 60, 64], 4), ([55, 59, 62, 65], 4), ([52, 55, 59, 62], 4), ([57, 60, 64, 67], 4)] * 2),
        ("Ipanema Breeze", 126, [([53, 57, 60, 64], 4), ([55, 58, 62, 65], 4), ([55, 59, 62, 65], 4), ([53, 57, 60, 64], 4)] * 2),
        ("Montuno Groove", 118, [([57, 60, 64, 67], 4), ([50, 53, 57, 60], 4), ([52, 56, 59, 64], 4), ([57, 60, 64, 69], 4)] * 2),
        ("Rio Fingerpicking", 114, [([48, 52, 55, 59], 4), ([50, 53, 57, 60], 4), ([55, 59, 62, 65], 4), ([48, 52, 55, 59], 4)] * 2),
    ]:
        l, b = _arp(chords, [0, 1, 2, 3, 1, 3, 2, 0], step=0.5, vel=90)
        s.append(_build_track("Bossa_Salsa", "Bossa & Salsa", name, "JARVIS Original (MIT)", bpm, l, b))

    # 4) Classic (100% Public Domain — pre-1900 composers)
    # Beethoven - Fur Elise (main theme, public domain)
    fe_mel = [
        (76, 0.5), (75, 0.5), (76, 0.5), (75, 0.5), (76, 0.5), (71, 0.5), (74, 0.5), (72, 0.5), (69, 1.5),
        (60, 0.5), (64, 0.5), (69, 0.5), (71, 1.5), (64, 0.5), (68, 0.5), (71, 0.5), (72, 1.5),
        (64, 0.5), (76, 0.5), (75, 0.5), (76, 0.5), (75, 0.5), (76, 0.5), (71, 0.5), (74, 0.5), (72, 0.5), (69, 1.5),
        (60, 0.5), (64, 0.5), (69, 0.5), (71, 1.5), (64, 0.5), (72, 0.5), (71, 0.5), (69, 1.5),
    ] * 2
    fe_bass = _bass_prog([(45, 3), (40, 3), (45, 3), (40, 3), (45, 3), (40, 3), (45, 3), (45, 3)] * 2)
    s.append(_build_track("Classic", "Classic", "Beethoven - Fur Elise (PD)", "L. v. Beethoven (Domínio Público)", 118, _melody(fe_mel, 98), fe_bass, num=3, den=4))

    # Bach - Prelude in C (BWV 846, public domain)
    pc_chords = [
        ([48, 52, 55, 60, 64], 4), ([48, 50, 57, 62, 65], 4), ([47, 50, 55, 62, 65], 4), ([48, 52, 55, 60, 64], 4),
        ([48, 52, 57, 64, 69], 4), ([48, 50, 54, 57, 62], 4), ([47, 50, 55, 62, 67], 4), ([47, 48, 52, 55, 60], 4),
    ] * 2
    l, b = _arp(pc_chords, [0, 1, 2, 3, 4, 2, 3, 4], step=0.25, vel=90)
    s.append(_build_track("Classic", "Classic", "Bach - Prelude in C BWV 846 (PD)", "J. S. Bach (Domínio Público)", 80, l, b))

    # Bach - Minuet in G (BWV Anh. 114, public domain)
    mg_mel = [
        (74, 1), (67, 0.5), (69, 0.5), (71, 0.5), (72, 0.5), (74, 1), (67, 1), (67, 1),
        (76, 1), (72, 0.5), (74, 0.5), (76, 0.5), (78, 0.5), (79, 1), (67, 1), (67, 1),
        (72, 1), (74, 0.5), (72, 0.5), (71, 0.5), (69, 0.5), (71, 1), (72, 0.5), (71, 0.5), (69, 0.5), (67, 0.5),
        (69, 1), (71, 0.5), (69, 0.5), (67, 0.5), (66, 0.5), (67, 3),
    ] * 2
    mg_bass = _bass_prog([(43, 3), (43, 3), (48, 3), (43, 3), (48, 3), (43, 3), (45, 3), (43, 3)] * 2)
    s.append(_build_track("Classic", "Classic", "Bach - Minuet in G (PD)", "J. S. Bach (Domínio Público)", 116, _melody(mg_mel, 94), mg_bass, num=3, den=4))

    # Bach - Bourree in Em (BWV 996, public domain)
    be_mel = [
        (64, 0.5), (66, 0.5), (67, 1), (66, 1), (64, 1), (63, 1), (64, 1), (66, 1), (59, 1),
        (60, 0.5), (62, 0.5), (64, 1), (62, 1), (60, 1), (59, 1), (57, 1), (55, 1), (54, 1),
    ] * 2
    be_bass = _bass_prog([(40, 2), (43, 2), (45, 2), (47, 2), (48, 2), (45, 2), (40, 2), (47, 2)] * 2)
    s.append(_build_track("Classic", "Classic", "Bach - Bourree in Em (PD)", "J. S. Bach (Domínio Público)", 128, _melody(be_mel, 96), be_bass))

    # Pachelbel - Canon in D (public domain)
    can_chords = [
        ([50, 57, 62, 66], 2), ([45, 52, 57, 61], 2), ([47, 54, 59, 62], 2), ([42, 49, 54, 57], 2),
        ([43, 50, 55, 59], 2), ([50, 54, 57, 62], 2), ([43, 50, 55, 59], 2), ([45, 52, 57, 61], 2),
    ] * 2
    l, b = _arp(can_chords, [0, 1, 2, 3], step=0.5, vel=92)
    s.append(_build_track("Classic", "Classic", "Pachelbel - Canon in D (PD)", "J. Pachelbel (Domínio Público)", 76, l, b))

    # Traditional - Greensleeves (public domain)
    gs_mel = [
        (69, 1), (72, 2), (74, 1), (76, 1.5), (77, 0.5), (76, 1), (74, 2), (71, 1), (67, 1.5), (69, 0.5), (71, 1),
        (72, 2), (69, 1), (69, 1.5), (68, 0.5), (69, 1), (71, 2), (68, 1), (64, 3),
    ] * 2
    gs_bass = _bass_prog([(45, 3), (48, 3), (43, 3), (45, 3), (40, 3), (45, 3)] * 2)
    s.append(_build_track("Classic", "Classic", "Greensleeves (Tradicional PD)", "Tradicional (Domínio Público)", 110, _melody(gs_mel, 94), gs_bass, num=3, den=4))

    # Traditional - Romance Anonimo (public domain)
    rom_chords = [
        ([52, 59, 64, 76], 3), ([52, 59, 64, 74], 3), ([52, 59, 64, 72], 3), ([52, 59, 64, 71], 3),
        ([45, 52, 60, 72], 3), ([45, 52, 60, 71], 3), ([47, 54, 59, 71], 3), ([52, 59, 64, 64], 3),
    ] * 2
    l, b = _arp(rom_chords, [3, 2, 1, 3, 2, 1], step=0.5, vel=92)
    s.append(_build_track("Classic", "Classic", "Romance Anonimo (PD)", "Tradicional (Domínio Público)", 96, l, b, num=3, den=4))

    # Beethoven - Moonlight Arpeggio (public domain)
    ml_chords = [
        ([49, 56, 61, 64], 4), ([49, 56, 61, 64], 4), ([47, 56, 61, 64], 4), ([45, 57, 61, 64], 4),
        ([45, 54, 57, 62], 4), ([44, 56, 60, 63], 4), ([49, 56, 61, 64], 4), ([49, 56, 61, 64], 4),
    ] * 2
    l, b = _arp(ml_chords, [1, 2, 3], step=0.3333, vel=84)
    s.append(_build_track("Classic", "Classic", "Beethoven - Moonlight Arpeggio (PD)", "L. v. Beethoven (Domínio Público)", 68, l, b))

    # Carcassi - Etude in Am (public domain)
    l, b = _arp([([45, 52, 57, 60], 4), ([50, 57, 62, 65], 4), ([40, 52, 56, 59], 4), ([45, 52, 57, 60], 4)] * 2, [0, 3, 1, 2, 3, 1, 2, 0], step=0.25, vel=90)
    s.append(_build_track("Classic", "Classic", "Carcassi - Etude in Am (PD)", "M. Carcassi (Domínio Público)", 92, l, b))

    # 5) Country & Folk (Original)
    for name, bpm, chords in [
        ("Appalachian Reel", 136, [([55, 59, 62, 67], 4), ([48, 52, 55, 60], 4), ([50, 54, 57, 62], 4), ([55, 59, 62, 67], 4)] * 2),
        ("Campfire Ballad", 96, [([55, 59, 62, 67], 4), ([52, 55, 59, 64], 4), ([48, 52, 55, 60], 4), ([50, 54, 57, 62], 4)] * 2),
        ("Travis Picking Porch", 118, [([48, 52, 55, 60], 4), ([57, 60, 64, 69], 4), ([53, 57, 60, 65], 4), ([55, 59, 62, 67], 4)] * 2),
    ]:
        l, b = _arp(chords, [0, 2, 1, 3, 0, 3, 1, 2], step=0.5, vel=94)
        s.append(_build_track("Country_Folk", "Country & Folk", name, "JARVIS Original (MIT)", bpm, l, b))

    # 6) Exercises (Original guitar technique drills)
    l, b = _scale_run(48, [0, 1, 2, 3, 5, 6, 7, 8], 0.25, cycles=2, vel=95)
    s.append(_build_track("Exercises", "Exercises", "Chromatic Warmup 1-2-3-4", "JARVIS Original (MIT)", 100, l, b))
    l, b = _scale_run(57, [0, 3, 5, 7, 10, 12], 0.25, cycles=3, vel=96)
    s.append(_build_track("Exercises", "Exercises", "Minor Pentatonic Box 1", "JARVIS Original (MIT)", 112, l, b))
    l, b = _scale_run(52, [0, 1, 2, 3, 4, 5, 6, 7], 0.25, cycles=2, vel=92)
    s.append(_build_track("Exercises", "Exercises", "Spider Finger Independence", "JARVIS Original (MIT)", 90, l, b))
    l, b = _arp([([57, 60, 64, 69, 72], 2), ([50, 53, 57, 62, 65], 2), ([52, 56, 59, 64, 68], 2), ([57, 60, 64, 69, 76], 2)] * 2, [0, 1, 2, 3, 4, 3, 2, 1], step=0.25, vel=98)
    s.append(_build_track("Exercises", "Exercises", "Sweep Picking Am Arpeggio", "JARVIS Original (MIT)", 124, l, b))

    # 7) Flamenco (Traditional / Original)
    and_chords = [([57, 60, 64, 69], 4), ([55, 59, 62, 67], 4), ([53, 57, 60, 65], 4), ([52, 56, 59, 64], 4)] * 2
    for name, bpm, pat in [
        ("Andalusian Cadence", 116, [0, 2, 3, 2, 1, 3, 2, 1]),
        ("Malaguena Tradicional", 122, [3, 2, 1, 0, 1, 2, 3, 1]),
        ("Rumba Rasgueado", 132, [0, 1, 2, 3, 2, 1, 3, 0]),
    ]:
        l, b = _arp(and_chords, pat, step=0.25, vel=96)
        s.append(_build_track("Flamenco", "Flamenco", name, "JARVIS Original (MIT)", bpm, l, b))

    # 8) Hard & Heavy (Original riffs)
    for name, bpm, ivs in [
        ("Arena Anthem Chords", 126, [0, 0, 7, 10, 12, 10, 7, 3]),
        ("Drop-D Tactical March", 134, [0, 0, 0, 3, 5, 0, 7, 6]),
        ("Gallop Power Riff Em", 148, [0, 0, 0, 7, 0, 0, 10, 0, 0, 8, 7, 5]),
    ]:
        l, b = _scale_run(40, ivs, 0.25, cycles=2, vel=106)
        s.append(_build_track("Hard_Heavy", "Hard & Heavy", name, "JARVIS Original (MIT)", bpm, l, b, lead_name="Distortion Guitar"))

    # 9) Melodic Metal (Original neo-classical runs)
    for name, bpm, ivs in [
        ("Harmonic Minor Neo-Classical", 142, [0, 2, 3, 5, 7, 8, 11, 12]),
        ("Phrygian Dominant Assault", 150, [0, 1, 4, 5, 7, 8, 10, 12]),
        ("Twin-Lead Arpeggio Run", 146, [0, 3, 7, 12, 15, 12, 7, 3]),
    ]:
        l, b = _scale_run(52, ivs, 0.25, cycles=2, vel=102)
        s.append(_build_track("Melodic_Metal", "Melodic Metal", name, "JARVIS Original (MIT)", bpm, l, b, lead_name="Lead Guitar"))

    # 10) Picking (Original fingerstyle)
    for name, bpm, chords in [
        ("Acoustic Cascade", 112, [([50, 54, 57, 62, 66], 4), ([55, 59, 62, 67, 71], 4), ([45, 52, 57, 61, 64], 4), ([50, 54, 57, 62, 66], 4)] * 2),
        ("Celtic Harp Fingerstyle", 104, [([52, 55, 59, 64, 67], 4), ([50, 54, 57, 62, 66], 4), ([48, 52, 55, 60, 64], 4), ([47, 50, 54, 59, 62], 4)] * 2),
        ("Chet-Style Alternating Bass", 124, [([48, 52, 55, 60, 64], 4), ([53, 57, 60, 65, 69], 4), ([55, 59, 62, 67, 71], 4), ([48, 52, 55, 60, 64], 4)] * 2),
    ]:
        l, b = _arp(chords, [0, 2, 4, 1, 3, 2, 4, 1], step=0.25, vel=94)
        s.append(_build_track("Picking", "Picking", name, "JARVIS Original (MIT)", bpm, l, b))

    s.sort(key=lambda item: item["title"].lower())
    return s


def ensure_builtin_pack(force: bool = False) -> Path:
    """Create jarvis_core/builtin_scores.json.gz deterministically if missing or force=True."""
    if PACK_PATH.is_file() and not force:
        return PACK_PATH
    scores = _generate_all_scores()
    payload = {
        "version": 1,
        "license": "MIT / Public Domain",
        "scores": scores,
    }
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    compressed = gzip.compress(raw, compresslevel=9)
    PACK_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PACK_PATH.with_suffix(".tmp")
    tmp.write_bytes(compressed)
    tmp.replace(PACK_PATH)
    with _LOCK:
        globals()["_CACHE"] = None
    return PACK_PATH


def load_builtin_catalog() -> dict[str, Any]:
    global _CACHE
    with _LOCK:
        if _CACHE is not None:
            return _CACHE
    ensure_builtin_pack(force=False)
    data = json.loads(gzip.decompress(PACK_PATH.read_bytes()).decode("utf-8"))
    scores: list[dict[str, Any]] = list(data.get("scores") or [])
    by_id: dict[str, dict[str, Any]] = {}
    genre_counts: dict[str, tuple[str, int]] = {}
    tracks_meta: list[dict[str, Any]] = []
    for sc in scores:
        tid = sc["id"]
        by_id[tid] = sc
        gid = sc["genre"]
        glbl = sc["genre_label"]
        prev = genre_counts.get(gid, (glbl, 0))
        genre_counts[gid] = (glbl, prev[1] + 1)
        title = sc["title"]
        tracks_meta.append({
            "id": tid,
            "title": title,
            "genre": gid,
            "genre_label": glbl,
            "ext": sc.get("ext") or ".jtab",
            "rel": f"{gid}/{title}",
            "first_letter": (title[0].upper() if title and title[0].isalpha() else "#"),
        })
    tracks_meta.sort(key=lambda t: t["title"].lower())
    genres = [
        {"id": gid, "label": glbl, "count": cnt}
        for gid, (glbl, cnt) in sorted(genre_counts.items(), key=lambda kv: kv[1][0].lower())
    ]
    cat = {
        "total_tracks": len(tracks_meta),
        "genres": genres,
        "tracks": tracks_meta,
        "by_id": by_id,
    }
    with _LOCK:
        _CACHE = cat
    return cat


def get_builtin_score(track_id: str) -> dict[str, Any] | None:
    cat = load_builtin_catalog()
    return cat["by_id"].get(str(track_id or "").strip())
