"""
Clean-room MIT Guitar Pro (.gp3 / .gp4 / .gp5 / .zip) binary score parser & library catalog.
Zero GPL/LGPL dependencies (pure Python stdlib). Zero copyrighted music files bundled:
reads the user's configured local folder at runtime and caches the index in data/.
100% original MIT-licensed code.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import struct
import threading
import zipfile
from pathlib import Path
from typing import Any

from jarvis_core import builtin_music_pack as bpack
from jarvis_core import config as cfg
from jarvis_core import runtime_log as rlog

_DEFAULT_LOCAL_LIB = Path(r"D:\02_Pessoal\Audio_e_Musica\Partituras_GP5")
_CACHE_FILE = cfg.DATA_DIR / "music_library_cache.json"
_LOCK = threading.Lock()
_INDEX: dict[str, Any] | None = None
_BY_ID: dict[str, dict[str, Any]] = {}

_SUPPORTED_SCORE_EXTS = {".gp3", ".gp4", ".gp5"}
_SUPPORTED_ZIP_EXTS = {".zip"}
_SUPPORTED_AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac", ".opus", ".webm"}
_AUDIO_MIME_MAP: dict[str, str] = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".opus": "audio/ogg",
    ".webm": "audio/webm",
}
_CACHE_VER = 2
_MAX_NOTES = 16000
_MAX_MEASURES = 260
_DURATION_BEATS = {
    -2: 4.0,   # whole
    -1: 2.0,   # half
    0: 1.0,    # quarter
    1: 0.5,    # eighth
    2: 0.25,   # sixteenth
    3: 0.125,  # 32nd
    4: 0.0625, # 64th
}
_DEFAULT_GUITAR_TUNING = [64, 59, 55, 50, 45, 40, 35]


def get_library_dir() -> Path | None:
    app_cfg = cfg.load_config()
    raw = str(app_cfg.get("music_library_dir") or "").strip()
    if raw:
        p = Path(raw).expanduser()
        if p.is_dir():
            return p.resolve()
    if _DEFAULT_LOCAL_LIB.is_dir():
        return _DEFAULT_LOCAL_LIB.resolve()
    return None


def _pretty_genre(name: str) -> str:
    return re.sub(r"[_]+", " ", str(name or "").strip()).strip() or "Geral"


def _make_track_id(rel_path: str) -> str:
    return hashlib.sha1(rel_path.encode("utf-8", errors="ignore")).hexdigest()[:12]


def _display_title(fp: Path) -> str:
    stem = fp.stem.replace("_", " ").strip()
    return re.sub(r"\s+", " ", stem)


def scan_library(force: bool = False) -> dict[str, Any]:
    global _INDEX, _BY_ID
    lib = get_library_dir()
    if lib is None:
        return {"library_dir": "", "total_tracks": 0, "genres": [], "tracks": []}
    lib_str = str(lib)

    with _LOCK:
        if not force and _INDEX is not None and _INDEX.get("library_dir") == lib_str:
            return _INDEX
        if not force and _CACHE_FILE.is_file():
            try:
                cached = json.loads(_CACHE_FILE.read_text(encoding="utf-8"))
                if (
                    isinstance(cached, dict)
                    and cached.get("cache_ver") == _CACHE_VER
                    and cached.get("library_dir") == lib_str
                    and isinstance(cached.get("tracks"), list)
                ):
                    _INDEX = cached
                    _BY_ID = {t["id"]: t for t in cached["tracks"]}
                    return _INDEX
            except Exception:
                pass

    tracks: list[dict[str, Any]] = []
    genre_counts: dict[str, int] = {}
    try:
        for fp in lib.rglob("*"):
            if not fp.is_file():
                continue
            ext = fp.suffix.lower()
            if ext in _SUPPORTED_AUDIO_EXTS:
                kind = "audio"
            elif ext in _SUPPORTED_SCORE_EXTS or ext in _SUPPORTED_ZIP_EXTS:
                kind = "score"
            else:
                continue
            try:
                rel = fp.relative_to(lib)
            except ValueError:
                continue
            genre_id = rel.parts[0] if len(rel.parts) > 1 else "Geral"
            genre_counts[genre_id] = genre_counts.get(genre_id, 0) + 1
            title = _display_title(fp)
            rel_s = str(rel).replace("\\", "/")
            tracks.append({
                "id": _make_track_id(rel_s),
                "title": title,
                "genre": genre_id,
                "genre_label": _pretty_genre(genre_id),
                "ext": ext,
                "kind": kind,
                "rel": rel_s,
                "first_letter": (title[0].upper() if title and title[0].isalpha() else "#"),
            })
    except Exception as exc:
        rlog.log_exception("music", f"scan_library failed at {lib_str}", exc)

    tracks.sort(key=lambda t: t["title"].lower())
    genres = [
        {"id": gid, "label": _pretty_genre(gid), "count": cnt}
        for gid, cnt in sorted(genre_counts.items(), key=lambda kv: _pretty_genre(kv[0]).lower())
    ]
    index = {
        "cache_ver": _CACHE_VER,
        "library_dir": lib_str,
        "total_tracks": len(tracks),
        "genres": genres,
        "tracks": tracks,
    }
    try:
        _CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = _CACHE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
        tmp.replace(_CACHE_FILE)
    except Exception:
        pass

    with _LOCK:
        _INDEX = index
        _BY_ID = {t["id"]: t for t in tracks}
    rlog.log_event("music", f"indexed {len(tracks)} scores across {len(genres)} genres from {lib_str}")
    return index


def list_genres(source: str = "builtin") -> dict[str, Any]:
    src = "local" if str(source or "builtin").strip().lower() == "local" else "builtin"
    has_local = get_library_dir() is not None
    if src == "builtin":
        cat = bpack.load_builtin_catalog()
        return {
            "ok": True,
            "source": "builtin",
            "has_local_library": has_local,
            "library_dir": str(get_library_dir() or ""),
            "total_tracks": int(cat.get("total_tracks") or 0),
            "genres": list(cat.get("genres") or []),
        }
    idx = scan_library(force=False)
    return {
        "ok": True,
        "source": "local",
        "has_local_library": has_local,
        "library_dir": idx.get("library_dir") or "",
        "total_tracks": int(idx.get("total_tracks") or 0),
        "genres": list(idx.get("genres") or []),
    }


def query_tracks(
    genre: str = "",
    letter: str = "",
    q: str = "",
    offset: int = 0,
    limit: int = 180,
    source: str = "builtin",
) -> dict[str, Any]:
    src = "local" if str(source or "builtin").strip().lower() == "local" else "builtin"
    if src == "builtin":
        idx = bpack.load_builtin_catalog()
    else:
        idx = scan_library(force=False)
    all_tracks: list[dict[str, Any]] = list(idx.get("tracks") or [])
    g_filter = str(genre or "").strip().lower()
    l_filter = str(letter or "").strip().upper()
    q_filter = str(q or "").strip().lower()

    if g_filter and g_filter != "all":
        all_tracks = [t for t in all_tracks if t["genre"].lower() == g_filter]
    letters = sorted({t["first_letter"] for t in all_tracks})
    if l_filter and l_filter != "ALL":
        all_tracks = [t for t in all_tracks if t["first_letter"] == l_filter]
    if q_filter:
        all_tracks = [t for t in all_tracks if q_filter in t["title"].lower() or q_filter in t["rel"].lower()]

    total = len(all_tracks)
    off = max(0, int(offset or 0))
    lim = max(1, min(500, int(limit or 180)))
    items = all_tracks[off:off + lim]
    return {
        "ok": True,
        "total": total,
        "offset": off,
        "limit": lim,
        "letters": letters,
        "tracks": [
            {
                "id": t["id"],
                "title": t["title"],
                "genre": t["genre"],
                "genre_label": t["genre_label"],
                "ext": t["ext"],
                "kind": t.get("kind", "score"),
            }
            for t in items
        ],
    }


# ── Clean-Room Binary GP3 / GP4 / GP5 Reader ───────────────────────────────

class _BinReader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0
        self.size = len(data)

    def remaining(self) -> int:
        return self.size - self.pos

    def skip(self, n: int) -> None:
        if n < 0 or self.pos + n > self.size:
            raise EOFError("unexpected end of GP stream")
        self.pos += n

    def u8(self) -> int:
        if self.pos + 1 > self.size:
            raise EOFError("eof u8")
        v = self.data[self.pos]
        self.pos += 1
        return v

    def i8(self) -> int:
        if self.pos + 1 > self.size:
            raise EOFError("eof i8")
        v = struct.unpack_from("<b", self.data, self.pos)[0]
        self.pos += 1
        return int(v)

    def i32(self) -> int:
        if self.pos + 4 > self.size:
            raise EOFError("eof i32")
        v = struct.unpack_from("<i", self.data, self.pos)[0]
        self.pos += 4
        return int(v)

    def u32(self) -> int:
        if self.pos + 4 > self.size:
            raise EOFError("eof u32")
        v = struct.unpack_from("<I", self.data, self.pos)[0]
        self.pos += 4
        return int(v)

    def b(self) -> bool:
        return self.u8() != 0

    def bytes(self, n: int) -> bytes:
        if n < 0 or self.pos + n > self.size:
            raise EOFError("eof bytes")
        out = self.data[self.pos:self.pos + n]
        self.pos += n
        return out

    def byte_size_string(self, buf_len: int) -> str:
        str_len = self.u8()
        raw = self.bytes(buf_len)
        take = max(0, min(str_len, buf_len))
        return raw[:take].decode("latin-1", errors="ignore").strip()

    def int_byte_string(self) -> str:
        total = self.i32()
        if total <= 0:
            return ""
        if total > self.remaining():
            raise EOFError("bad int_byte_string len")
        str_len = self.u8()
        body_len = max(0, total - 1)
        raw = self.bytes(body_len)
        take = max(0, min(str_len, body_len))
        return raw[:take].decode("latin-1", errors="ignore").strip()

    def int_string(self) -> str:
        length = self.i32()
        if length <= 0:
            return ""
        if length > self.remaining():
            raise EOFError("bad int_string len")
        return self.bytes(length).decode("latin-1", errors="ignore").strip()

    def color(self) -> None:
        self.skip(4)


def _skip_gp5_page_setup(r: _BinReader) -> None:
    # 7 ints (width, height, margins L/R/T/B, score size proportion) + 2 bytes header/footer flags + 10 strings
    r.skip(30)
    for _ in range(10):
        r.int_byte_string()


def _skip_beat_effects(r: _BinReader, ver: tuple[int, int]) -> None:
    flags1 = r.u8()
    flags2 = r.u8() if ver >= (4, 0) else 0
    if flags1 & 0x20:
        if ver >= (4, 0):
            r.u8()  # tapping/slapping/popping
        else:
            t_val = r.u8()
            if t_val == 0:
                r.skip(4)
    if flags2 & 0x04:
        _skip_bend(r)
    if flags1 & 0x40:
        r.skip(2)  # stroke down/up
    if flags2 & 0x02:
        r.u8()  # pick stroke


def _skip_bend(r: _BinReader) -> None:
    r.skip(5)  # type (1) + value (4)
    n_pts = r.i32()
    if 0 <= n_pts <= 128:
        r.skip(n_pts * 9)  # pos(4) + val(4) + vibrato(1)
    else:
        raise ValueError("invalid bend point count")


def _skip_mix_table_change(r: _BinReader, ver: tuple[int, int]) -> None:
    r.i8()  # instrument
    if ver >= (5, 0):
        r.skip(16)  # RSE instrument block
    vol = r.i8()
    pan = r.i8()
    chorus = r.i8()
    reverb = r.i8()
    phaser = r.i8()
    tremolo = r.i8()
    if ver >= (5, 0):
        r.int_byte_string()  # tempo name
    tempo = r.i32()
    if vol >= 0:
        r.i8()
    if pan >= 0:
        r.i8()
    if chorus >= 0:
        r.i8()
    if reverb >= 0:
        r.i8()
    if phaser >= 0:
        r.i8()
    if tremolo >= 0:
        r.i8()
    if tempo >= 0:
        r.i8()
        if ver >= (5, 1):
            r.u8()  # hide tempo
    if ver >= (4, 0):
        r.u8()  # flags
    if ver >= (5, 0):
        r.u8()  # wah flag
        if ver >= (5, 1):
            r.int_byte_string()
            r.int_byte_string()


def _skip_note_effects(r: _BinReader, ver: tuple[int, int]) -> None:
    flags1 = r.u8()
    flags2 = r.u8() if ver >= (4, 0) else 0
    if flags1 & 0x01:
        _skip_bend(r)
    if flags1 & 0x10:
        # grace note
        if ver >= (5, 0):
            r.skip(5)  # fret(1), dyn(1), trans(1), dur(1), flags(1)
        else:
            r.skip(4)  # fret(1), dyn(1), trans(1), dur(1)
    if flags2 & 0x04:
        r.skip(1)  # tremolo picking duration (1 byte)
    if flags2 & 0x08:
        r.skip(1)  # slide
    if flags2 & 0x10:
        htype = r.i8()
        if ver >= (5, 0):
            if htype == 2:
                r.skip(3)  # artificial harmonic
            elif htype == 3:
                r.skip(1)  # tapped fret
    if flags2 & 0x20:
        r.skip(2)  # trill fret + period


def _parse_version(hdr: str) -> tuple[int, int]:
    m = re.search(r"v(\d+)\.(\d+)", hdr)
    if not m:
        return (4, 0)
    return int(m.group(1)), int(m.group(2))


def parse_gp_bytes(raw: bytes, fallback_title: str = "") -> dict[str, Any]:
    """Parse GP3 / GP4 / GP5 binary bytes into structured tracks & timed notes JSON."""
    r = _BinReader(raw)
    ver_str = r.byte_size_string(30)
    if "GUITAR PRO" not in ver_str.upper():
        raise ValueError(f"Formato não reconhecido: {ver_str[:32]!r}")
    ver = _parse_version(ver_str)

    # Song info
    title = r.int_byte_string() or fallback_title
    subtitle = r.int_byte_string()
    artist = r.int_byte_string()
    album = r.int_byte_string()
    if ver >= (5, 0):
        r.int_byte_string()  # words
        r.int_byte_string()  # music
    else:
        r.int_byte_string()  # author
    r.int_byte_string()  # copyright
    r.int_byte_string()  # tab author
    r.int_byte_string()  # instructional
    notice_count = r.i32()
    if 0 < notice_count <= 200:
        for _ in range(notice_count):
            r.int_byte_string()

    if ver < (5, 0):
        r.u8()  # triplet feel (GP3/4)

    # Lyrics (GP4+)
    if ver >= (4, 0):
        r.i32()  # lyric track
        for _ in range(5):
            r.i32()  # start measure
            r.int_string()

    # RSE master effect (GP5.1+)
    if ver >= (5, 1):
        r.skip(19)

    # Page setup (GP5+)
    if ver >= (5, 0):
        _skip_gp5_page_setup(r)
        r.int_byte_string()  # tempo name

    tempo = r.i32()
    if tempo < 20 or tempo > 400:
        tempo = 120
    if ver >= (5, 1):
        r.u8()  # hide tempo

    if ver >= (4, 0):
        r.i8()  # key signature (1 byte)
        r.skip(4)  # GP4/5: 4 bytes (key extra / octave)
    else:
        r.i32()  # GP3: key signature is 4-byte i32

    # MIDI channels (4 ports * 16 channels * 12 bytes)
    channels: list[dict[str, int]] = []
    for _ in range(64):
        prog = r.i32()
        vol = r.u8()
        bal = r.u8()
        chor = r.u8()
        rev = r.u8()
        phas = r.u8()
        trem = r.u8()
        r.skip(2)
        channels.append({"program": prog, "volume": vol, "balance": bal})

    if ver >= (5, 0):
        r.skip(42)  # musical directions + master reverb

    measure_count = r.i32()
    track_count = r.i32()
    if measure_count <= 0 or measure_count > 5000 or track_count <= 0 or track_count > 64:
        raise ValueError(f"Cabeçalho inválido: measures={measure_count} tracks={track_count}")

    # Measure headers
    measures: list[dict[str, Any]] = []
    cur_num, cur_den = 4, 4
    cur_beat = 0.0
    for m_idx in range(measure_count):
        if m_idx > 0 and ver >= (5, 0):
            r.skip(1)
        flags = r.u8()
        if flags & 0x01:
            cur_num = max(1, min(16, r.u8()))
        if flags & 0x02:
            cur_den = max(1, min(16, r.u8()))
        if flags & 0x08:
            r.u8()  # repeat close count
        if flags & 0x20:
            r.int_byte_string()  # marker title
            r.color()
        if flags & 0x10:
            r.u8()  # alternate ending
        if flags & 0x40:
            r.skip(2)  # key signature
        if flags & 0x03:
            if ver >= (5, 0):
                pass
        if ver >= (5, 0):
            if flags & 0x03:
                r.skip(4)  # beams
            if not (flags & 0x10):
                r.skip(1)
            r.skip(1)  # triplet feel
        dur_beats = float(cur_num) * (4.0 / float(cur_den))
        measures.append({
            "index": m_idx,
            "num": cur_num,
            "den": cur_den,
            "start_beat": cur_beat,
            "dur_beats": dur_beats,
        })
        cur_beat += dur_beats

    # Track headers
    tracks: list[dict[str, Any]] = []
    for t_idx in range(track_count):
        if ver >= (5, 0) and t_idx == 0:
            r.skip(1)
        t_flags = r.u8()
        is_perc = bool(t_flags & 0x01)
        t_name = r.byte_size_string(40) or f"Faixa {t_idx + 1}"
        str_count = max(1, min(7, r.i32()))
        tunings = [r.i32() for _ in range(7)]
        if all(tv <= 0 or tv > 127 for tv in tunings[:str_count]):
            tunings = list(_DEFAULT_GUITAR_TUNING)
        port = r.i32()
        chan = r.i32()
        chan_eff = r.i32()
        frets = r.i32()
        capo = r.i32()
        r.color()
        if ver >= (5, 0):
            # GP5.00 track extras + RSE settings = 44 bytes (GP5.10 adds 4 bytes + 2 strings)
            r.skip(44)
            if ver >= (5, 1):
                r.skip(4)
                r.int_byte_string()
                r.int_byte_string()
                r.skip(1)
        midi_prog = 0
        ch_idx = (max(1, port) - 1) * 16 + (max(1, chan) - 1)
        if 0 <= ch_idx < len(channels):
            midi_prog = int(channels[ch_idx]["program"])
        tracks.append({
            "index": t_idx,
            "name": t_name,
            "strings": str_count,
            "tuning": tunings[:str_count],
            "is_percussion": is_perc or (chan == 10),
            "capo": max(0, min(12, capo)),
            "program": midi_prog,
        })

    if ver >= (5, 0):
        r.skip(1)  # GP5.00/5.10: single byte before measure 1 body

    # Measure/Beat/Note body
    notes: list[dict[str, Any]] = []
    truncated = False
    parse_measures = min(measure_count, _MAX_MEASURES)
    try:
        for m_idx in range(parse_measures):
            m_info = measures[m_idx]
            m_start = float(m_info["start_beat"])
            for t_idx in range(track_count):
                trk = tracks[t_idx]
                voices = 2 if ver >= (5, 0) else 1
                for v_idx in range(voices):
                    beat_count = r.i32()
                    if beat_count < 0 or beat_count > 128:
                        raise ValueError(f"invalid beat_count={beat_count}")
                    beat_cursor = m_start
                    for _ in range(beat_count):
                        b_flags = r.u8()
                        status = 1
                        if b_flags & 0x40:
                            status = r.u8()
                        dur_exp = r.i8()
                        base_dur = _DURATION_BEATS.get(dur_exp, 1.0)
                        if b_flags & 0x01:
                            base_dur *= 1.5  # dotted
                        if b_flags & 0x20:
                            tuplet = r.i32()
                            if tuplet == 3:
                                base_dur *= 2.0 / 3.0
                            elif tuplet == 5:
                                base_dur *= 4.0 / 5.0
                            elif tuplet == 6:
                                base_dur *= 4.0 / 6.0
                            elif tuplet == 7:
                                base_dur *= 4.0 / 7.0
                        if b_flags & 0x02:
                            # Chord diagram — skip safely using GP3/4/5 format
                            _skip_chord(r, ver, trk["strings"])
                        if b_flags & 0x04:
                            r.int_byte_string()  # beat text
                        if b_flags & 0x08:
                            _skip_beat_effects(r, ver)
                        if b_flags & 0x10:
                            _skip_mix_table_change(r, ver)

                        str_bits = r.u8()
                        for s_bit in range(6, -1, -1):
                            if not (str_bits & (1 << s_bit)):
                                continue
                            s_num = 7 - s_bit  # 1 = highest string
                            n_flags = r.u8()
                            note_type = 1
                            if n_flags & 0x20:
                                note_type = r.u8()
                            if ver < (5, 0) and (n_flags & 0x01):
                                r.skip(2)  # GP3/4 time-independent duration
                            vel = 95
                            if n_flags & 0x10:
                                dyn = r.i8()
                                vel = max(25, min(127, dyn * 15 + 15))
                            fret = 0
                            if n_flags & 0x20:
                                fret = r.i8()
                            if n_flags & 0x80:
                                r.skip(2)  # GP3/4/5 fingering (left + right hand)
                            if ver >= (5, 0) and (n_flags & 0x02):
                                r.skip(8)  # duration percent (double)
                            if ver >= (5, 0) and (n_flags & 0x08):
                                r.skip(1)  # swap accidentals
                            if n_flags & 0x08:
                                _skip_note_effects(r, ver)

                            if status != 0 and status != 2 and note_type == 1 and 0 <= fret <= 30 and len(notes) < _MAX_NOTES:
                                t_idx_str = s_num - 1
                                base_midi = (
                                    trk["tuning"][t_idx_str]
                                    if 0 <= t_idx_str < len(trk["tuning"])
                                    else _DEFAULT_GUITAR_TUNING[min(t_idx_str, 6)]
                                )
                                midi_note = max(24, min(108, int(base_midi) + int(fret) + int(trk["capo"])))
                                if v_idx == 0:
                                    notes.append({
                                        "t": round(beat_cursor, 4),
                                        "d": round(max(0.06, base_dur), 4),
                                        "m": midi_note,
                                        "s": min(max(1, s_num), trk["strings"]),
                                        "f": int(fret),
                                        "v": vel,
                                        "tr": t_idx,
                                        "ms": m_idx,
                                    })
                        if ver >= (5, 0):
                            flags2 = r.u8()
                            if flags2 & 0x08:
                                r.skip(1)  # break secondary beam / line break
                        beat_cursor += base_dur
                if ver >= (5, 0):
                    r.skip(1)  # line break
            if len(notes) >= _MAX_NOTES:
                truncated = True
                break
    except (EOFError, ValueError, struct.error) as exc:
        if not notes:
            raise ValueError(f"Não foi possível decodificar notas ({ver_str}): {exc}") from exc
        truncated = True

    total_beats = max((n["t"] + n["d"] for n in notes), default=4.0)
    return {
        "ok": True,
        "format": ver_str,
        "title": title or fallback_title or "Partitura",
        "subtitle": subtitle,
        "artist": artist,
        "album": album,
        "bpm": tempo,
        "tracks": tracks,
        "measures": measures[:parse_measures],
        "notes": notes,
        "total_beats": round(total_beats, 3),
        "truncated": truncated,
    }


def _skip_chord(r: _BinReader, ver: tuple[int, int], _str_count: int) -> None:
    if ver >= (4, 0):
        fmt = r.u8()
        if fmt == 0:
            r.int_byte_string()  # name
            first_fret = r.i32()
            if first_fret != 0:
                for _ in range(6):
                    r.i32()
        else:
            # New GP4/GP5 chord header (106 bytes after fmt byte)
            r.skip(16)  # sharp(1)+blanks(3)+root(1)+type(1)+ext(1)+bass(4)+tonality(4)+add(1)
            r.byte_size_string(20)  # chord name (21 bytes)
            r.skip(5)  # blank(2) + fifth(1) + ninth(1) + eleventh(1)
            r.i32()  # first_fret
            for _ in range(7):
                r.i32()  # frets
            r.skip(1 + 5 + 5 + 5 + 7 + 1 + 7 + 1)  # barres(16) + omissions(7) + blank(1) + fingerings(7) + show(1)
    else:
        fmt = r.u8()
        if fmt == 0:
            r.int_byte_string()
            first_fret = r.i32()
            if first_fret != 0:
                for _ in range(6):
                    r.i32()
        else:
            r.skip(25)
            r.byte_size_string(34)
            first_fret = r.i32()
            for _ in range(6):
                r.i32()
            r.skip(36)


def resolve_audio_file(track_id: str) -> tuple[Path, str, dict[str, Any]] | None:
    """Resolve a local audio track ID safely inside the configured library directory."""
    idx = scan_library(force=False)
    lib_str = str(idx.get("library_dir") or "")
    if not lib_str:
        return None
    lib_root = Path(lib_str).resolve()
    with _LOCK:
        entry = _BY_ID.get(str(track_id or "").strip())
    if not entry or entry.get("kind") != "audio":
        return None
    fp = (lib_root / entry["rel"]).resolve()
    if not fp.is_relative_to(lib_root) or not fp.is_file():
        return None
    ext = fp.suffix.lower()
    mime = _AUDIO_MIME_MAP.get(ext, "application/octet-stream")
    return fp, mime, entry


def load_score_by_id(track_id: str) -> dict[str, Any]:
    tid = str(track_id or "").strip()
    if tid.startswith("bi_"):
        bi = bpack.get_builtin_score(tid)
        if bi:
            out = dict(bi)
            out.setdefault("kind", "score")
            return out
        return {"ok": False, "error": f"Partitura integrada '{tid}' não encontrada."}
    idx = scan_library(force=False)
    lib_str = str(idx.get("library_dir") or "")
    if not lib_str:
        return {"ok": False, "error": "Pasta de músicas/partituras não encontrada."}
    lib_root = Path(lib_str).resolve()
    with _LOCK:
        entry = _BY_ID.get(tid)
    if not entry:
        return {"ok": False, "error": f"Faixa '{track_id}' não encontrada no índice."}
    fp = (lib_root / entry["rel"]).resolve()
    if not fp.is_relative_to(lib_root) or not fp.is_file():
        return {"ok": False, "error": f"Arquivo ausente: {entry['rel']}"}
    if entry.get("kind") == "audio":
        ext = str(entry.get("ext") or fp.suffix).lower()
        return {
            "ok": True,
            "kind": "audio",
            "id": entry["id"],
            "title": entry["title"],
            "genre": entry["genre_label"],
            "ext": ext,
            "format": ext.lstrip(".").upper(),
            "audio_url": f"/api/music/audio?id={entry['id']}",
            "file": entry["rel"],
        }
    try:
        if fp.suffix.lower() == ".zip":
            with zipfile.ZipFile(fp, "r") as zf:
                member = next(
                    (n for n in zf.namelist() if Path(n).suffix.lower() in _SUPPORTED_SCORE_EXTS),
                    None,
                )
                if not member:
                    return {"ok": False, "error": "O arquivo ZIP não contém partitura .gp3/.gp4/.gp5."}
                raw = zf.read(member)
        else:
            raw = fp.read_bytes()
        parsed = parse_gp_bytes(raw, fallback_title=entry["title"])
        parsed["kind"] = "score"
        parsed["id"] = entry["id"]
        parsed["genre"] = entry["genre_label"]
        parsed["file"] = entry["rel"]
        return parsed
    except Exception as exc:
        rlog.log_exception("music", f"failed parsing {entry['rel']}", exc)
        return {"ok": False, "error": f"Não consegui decodificar '{entry['title']}': {exc}"}


def build_synthetic_gp4_sample(title: str = "JARVIS Demo", bpm: int = 120) -> bytes:
    """Build a tiny valid GP4 binary score in memory for unit tests (100% original)."""
    out = bytearray()

    def _byte_str(s: str, buf_len: int) -> None:
        b = s.encode("latin-1")[:buf_len]
        out.append(len(b))
        out.extend(b + b"\x00" * (buf_len - len(b)))

    def _int_byte_str(s: str) -> None:
        b = s.encode("latin-1")
        out.extend(struct.pack("<i", len(b) + 1))
        out.append(len(b))
        out.extend(b)

    _byte_str("FICHIER GUITAR PRO v4.06", 30)
    for txt in (title, "", "MaxFabio Test", "Demo", "MaxFabio", "", "", ""):
        _int_byte_str(txt)
    out.extend(struct.pack("<i", 0))  # notices
    out.append(0)  # triplet feel
    out.extend(struct.pack("<i", 0))  # lyric track
    for _ in range(5):
        out.extend(struct.pack("<ii", 1, 0))  # empty lyric lines
    out.extend(struct.pack("<i", bpm))
    out.append(0)  # key
    out.extend(struct.pack("<i", 0))  # octave
    for _ in range(64):
        out.extend(struct.pack("<i", 24))  # steel guitar
        out.extend(b"\x60\x40\x00\x00\x00\x00\x00\x00")
    out.extend(struct.pack("<ii", 1, 1))  # 1 measure, 1 track
    # Measure header (4/4)
    out.append(0x03)
    out.extend(bytes([4, 4]))
    # Track header
    out.append(0x00)
    _byte_str("Guitarra", 40)
    out.extend(struct.pack("<i", 6))
    for midi in (64, 59, 55, 50, 45, 40, 0):
        out.extend(struct.pack("<i", midi))
    out.extend(struct.pack("<iiiii", 1, 1, 2, 24, 0))
    out.extend(b"\x00\xff\x00\x00")
    # Measure 1, Track 1: 4 quarter notes (C4, E4, G4, C5)
    out.extend(struct.pack("<i", 4))
    for fret, str_bit in ((1, 5), (0, 6), (3, 6), (8, 6)):
        out.append(0x00)  # beat flags
        out.append(0x00)  # quarter note (exp=0)
        out.append(1 << str_bit)
        out.append(0x20)  # note_type present
        out.append(0x01)  # normal note
        out.append(fret)
    return bytes(out)
