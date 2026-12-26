"""golddeck track library — SQLite metadata, key detection, structure, set ordering.

Headless (no Qt): analyse_file reuses engine.analyse for bpm/offset and adds
numpy-only key detection (Krumhansl-Schmuckler) + RMS structure analysis,
per-beat grid (drift-snapped, DJ.Studio AI-Flex pattern), segments + auto
hotcues (djay TrackSense pattern, coarse), background incremental scanner.
"""
from __future__ import annotations
import json, math, os, sqlite3, threading, time
import numpy as np
from scipy.signal import butter, lfilter, lfilter_zi

import engine

DB_PATH = os.path.expanduser("~/.local/share/golddeck/library.db")

_COLS = ("path,bpm,offset,key,camelot,energy,mix_in_s,mix_out_s,"
         "duration_s,err,analysed_at,beat_grid,segments,hotcues,last_played,"
         "tracklist,chroma,key_changes,vocal_map")
_JSON_COLS = ("beat_grid", "segments", "hotcues", "tracklist",
              "chroma", "key_changes", "vocal_map")

# Camelot: (C=0) note index -> code, majors B / minors A
CAMELOT_MAJ = {0: "8B", 1: "3B", 2: "10B", 3: "5B", 4: "12B", 5: "7B",
               6: "2B", 7: "9B", 8: "4B", 9: "11B", 10: "6B", 11: "1B"}
CAMELOT_MIN = {0: "5A", 1: "12A", 2: "7A", 3: "2A", 4: "9A", 5: "4A",
               6: "11A", 7: "6A", 8: "1A", 9: "8A", 10: "3A", 11: "10A"}
NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

_KS_MAJ = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09,
                    2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
_KS_MIN = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53,
                    2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


def init(db: str | None = None) -> sqlite3.Connection:
    path = db or DB_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("PRAGMA journal_mode=WAL")     # 3 writers (GUI, bg thread,
    con.execute("PRAGMA busy_timeout=30000")   # scan_library_bg.py) must not collide
    con.execute("""CREATE TABLE IF NOT EXISTS tracks(
        path TEXT PRIMARY KEY, bpm REAL, offset REAL, key TEXT, camelot TEXT,
        energy REAL, mix_in_s REAL, mix_out_s REAL, duration_s REAL,
        err TEXT, analysed_at REAL, beat_grid TEXT, segments TEXT,
        hotcues TEXT, last_played REAL, tracklist TEXT,
        chroma TEXT, key_changes TEXT, vocal_map TEXT)""")
    for col in _COLS.split(","):
        if col == "path":
            continue
        # derive the migration from _COLS: the old hand-list missed columns
        # added later (offset), so get() crashed on pre-brain DBs
        try:  # ponytail: ALTER for pre-existing DBs; new DBs already have the cols
            con.execute(f"ALTER TABLE tracks ADD COLUMN {col}")
        except sqlite3.OperationalError:
            pass
    return con


def get(path: str, con: sqlite3.Connection | None = None) -> dict | None:
    own = con is None
    con = con or init()
    try:
        row = con.execute(f"SELECT {_COLS} FROM tracks WHERE path=?", (path,)).fetchone()
        if not row:
            return None
        d = dict(zip(_COLS.split(","), row))
        for c in _JSON_COLS:
            if d[c]:
                try:
                    d[c] = json.loads(d[c])
                except ValueError:
                    d[c] = None
        return d
    finally:
        if own:
            con.close()


def mark_played(path: str, con: sqlite3.Connection | None = None) -> None:
    own = con is None
    con = con or init()
    try:
        con.execute("UPDATE tracks SET last_played=? WHERE path=?", (time.time(), path))
        con.commit()
    finally:
        if own:
            con.close()


def put(path: str, meta: dict, con: sqlite3.Connection | None = None) -> None:
    own = con is None
    con = con or init()
    try:
        if meta.get("err"):
            # failed (re-)analysis: keep every previously good column, stamp
            # only err/analysed_at — INSERT OR REPLACE would null bpm/key/etc.
            cur = con.execute("UPDATE tracks SET err=?, analysed_at=? WHERE path=?",
                              (meta["err"], time.time(), path))
            if cur.rowcount:
                con.commit()
                return
            # brand-new path that errored: fall through, insert the err row
        cols = _COLS.split(",")
        row = {**{c: None for c in cols}, **{k: v for k, v in meta.items() if k in cols},
               "path": path, "analysed_at": meta.get("analysed_at", time.time())}
        for c in _JSON_COLS:  # lists -> json text for sqlite
            if isinstance(row.get(c), (list, dict)):
                row[c] = json.dumps(row[c])
        con.execute(f"INSERT OR REPLACE INTO tracks({','.join(cols)})"
                    f" VALUES({','.join('?' * len(cols))})",
                    [row[c] for c in cols])
        con.commit()
    finally:
        if own:
            con.close()


_bg_lock = threading.Lock()
_bg_thread: threading.Thread | None = None


def start_background(paths, progress=None, every: int = 10,
                     db: str | None = None) -> threading.Thread | None:
    """Incremental background scan (one at a time). Daemon thread; returns
    the thread or None if a scan is already running."""
    global _bg_thread
    with _bg_lock:
        if _bg_thread and _bg_thread.is_alive():
            return None

        def _run():
            con = init(db)
            try:
                cb = (lambda i, total, p: progress(i, total, p)
                      if (i % every == 0 or i == total) else None) if progress else None
                scan(paths, progress=cb, con=con)
            finally:
                con.close()

        _bg_thread = threading.Thread(target=_run, daemon=True, name="golddeck-libscan")
        _bg_thread.start()
        return _bg_thread


def _chroma(a: np.ndarray, sr: int) -> np.ndarray:
    """12-dim energy-weighted chroma over STFT frames. a = mono at sr (~12 kHz)."""
    hop, win = 2048, 4096
    if len(a) < win:  # too short to analyse — pad rather than crash
        a = np.pad(a, (0, win - len(a)))
    nfr = max(1, (len(a) - win) // hop)
    freqs = np.fft.rfftfreq(win, 1.0 / sr)
    ok = (freqs >= 55) & (freqs <= 2000)
    cls = (np.round(12 * np.log2(np.maximum(freqs, 1e-9) / 440.0)).astype(int) + 9) % 12
    chroma = np.zeros(12)
    for i in range(nfr):
        m = np.abs(np.fft.rfft(a[i * hop:i * hop + win] * np.hanning(win)))
        e = m * m  # energy weighting
        chroma += np.bincount(cls[ok], weights=e[ok], minlength=12)
    return chroma


def _ks_best(chroma: np.ndarray) -> tuple[str, str]:
    """Best Krumhansl-Schmuckler rotation of a chroma vector -> (name, camelot)."""
    best = (-2.0, 0, "major")
    for prof, mode in ((_KS_MAJ, "major"), (_KS_MIN, "minor")):
        p = (prof - prof.mean()) / prof.std()
        for r in range(12):
            c = np.roll(chroma, -r)
            v = float(np.dot(c - c.mean(), p) / max(1e-9, np.linalg.norm(c - c.mean())))
            if v > best[0]:
                best = (v, r, mode)
    _, r, mode = best
    name = f"{NOTES[r]} {mode}"
    camelot = (CAMELOT_MAJ if mode == "major" else CAMELOT_MIN)[r]
    return name, camelot


def _detect_key(a: np.ndarray, sr: int) -> tuple[str, str]:
    """Krumhansl-Schmuckler over STFT chroma. a = mono at sr (~12 kHz)."""
    chroma = _chroma(a, sr)
    if chroma.sum() <= 0:
        return "", ""
    return _ks_best(chroma)


def _key_changes(a: np.ndarray, sr: int, segments: list,
                 track_camelot: str) -> list:
    """Local KS key vs the track's, found by sliding an 8 s window (4 s hop)
    through each segment >=8 s — RMS segments can't see same-loudness key
    shifts, so one pass per segment would miss them.
    [{"t_s": window start, "from": track camelot, "to": local camelot}],
    consecutive windows agreeing are reported once."""
    out = []
    for seg in segments or []:
        if seg["end_s"] - seg["start_s"] < 8.0:
            continue
        prev_cam, prev_diff = None, False
        t = seg["start_s"]
        while t + 8.0 <= seg["end_s"] + 1e-6:
            c = _chroma(a[int(t * sr):int((t + 8.0) * sr)], sr)
            cam = _ks_best(c)[1] if c.sum() > 0 else ""
            # empty track_camelot (silent/flat chroma): every window would
            # count as a change and feed _best a bogus -0.6 penalty forever
            diff = bool(cam) and bool(track_camelot) and cam != track_camelot
            if diff and not (prev_diff and cam == prev_cam):
                out.append({"t_s": round(t, 2), "from": track_camelot,
                            "to": cam})
            prev_cam, prev_diff = cam, diff
            t += 4.0
    return out


def _vocal_map(a: np.ndarray, sr: int, segments: list) -> list:
    """Per-segment vocal flag: bandpass 300-3400 Hz (one lfilter pass), then
    vocal = segment spectral flatness at/below the track median — tonal
    mid-band (chords, voice) reads flat-peaked, noise tails read flat-high."""
    if a is None or not len(a) or not segments:
        return []
    b, bf = butter(2, [300 / (sr / 2), 3400 / (sr / 2)], btype="band")
    x = lfilter(b, bf, a, zi=lfilter_zi(b, bf) * a[0])[0]
    win, hop = 1024, 512

    def _flat(seg):
        s = x[int(seg["start_s"] * sr):int(seg["end_s"] * sr)]
        if len(s) < win:
            s = np.pad(s, (0, win - len(s)))
        nfr = max(1, (len(s) - win) // hop)
        vals = np.empty(nfr)
        for i in range(nfr):
            m = np.abs(np.fft.rfft(s[i * hop:i * hop + win] * np.hanning(win)))
            vals[i] = (np.exp(np.mean(np.log(m + 1e-12)))
                       / max(np.mean(m), 1e-12))
        return float(np.median(vals))

    flats = [_flat(seg) for seg in segments]
    med = float(np.median(flats))
    return [{"start_s": seg["start_s"], "end_s": seg["end_s"],
             "vocal": f <= med} for seg, f in zip(segments, flats)]


def _structure(a: np.ndarray, sr: int) -> dict:
    """RMS envelope in 0.5 s windows -> mix_in/mix_out/energy/segments/hotcues."""
    w = int(sr * 0.5)
    if len(a) < w:  # sub-second file: pad one window rather than reshape-crash
        a = np.pad(a, (0, w - len(a)))
    n = max(1, len(a) // w)
    rms = np.sqrt(np.mean(a[:n * w].reshape(n, w) ** 2, axis=1))
    env = np.convolve(rms, np.ones(5) / 5, mode="same")  # ~2.5 s smooth
    thr = 0.25 * np.median(rms)
    above = env > thr
    dur = len(a) / sr
    mix_in = 0.0
    for i in range(len(above) - 1):  # sustain: 2 consecutive windows (~1 s)
        if above[i] and above[i + 1]:
            mix_in = i * 0.5
            break
    mix_out = dur
    for i in range(len(above) - 1, -1, -1):
        if above[i]:
            mix_out = (i + 1) * 0.5
            break
    return {"mix_in_s": round(min(mix_in, 30.0), 2),
            "mix_out_s": round(max(mix_out, dur - 30.0), 2),
            "energy": round(float(np.clip(np.mean(rms) / max(np.max(rms), 1e-9), 0, 1)), 3),
            "duration_s": round(dur, 2),
            "segments": _segments(env, dur),
            "hotcues": _hotcues(env, dur)}


def _segments(env: np.ndarray, dur: float) -> list:
    """Coarse section map from the smoothed envelope (0.5 s windows).
    States: quiet <0.22*max, high >0.62*max, else mid. Runs <4 s merge into
    the previous segment. Labels: intro/break/outro + build(mid)/drop(high)."""
    if not len(env) or np.max(env) <= 0:
        return []
    e = env / np.max(env)
    hi, lo = 0.62, 0.22
    states = np.where(e > hi, 2, np.where(e < lo, 0, 1))
    runs = []
    s = 0
    for i in range(1, len(states)):
        if states[i] != states[s]:
            runs.append([states[s], s * 0.5, i * 0.5])
            s = i
    runs.append([states[s], s * 0.5, dur])
    merged = []
    for r in runs:  # merge <4 s runs into previous
        if merged and r[2] - r[1] < 4.0:
            merged[-1][2] = r[2]
        else:
            merged.append(list(r))
    lab = {0: "break", 1: "build", 2: "drop"}
    out = []
    for st, t0, t1 in merged:
        name = lab[st]
        if not out and st == 0:
            name = "intro"
        elif st == 0 and t1 >= dur - 1.0:
            name = "outro"
        out.append({"label": name, "start_s": round(t0, 1), "end_s": round(t1, 1)})
    return out


def _hotcues(env: np.ndarray, dur: float) -> list:
    """Auto cues at each segment start (djay Magic Cues, coarse). Max 8."""
    segs = _segments(env, dur)
    return [s["start_s"] for s in segs[:8] if s["start_s"] > 0.5]


def _beat_grid(a: np.ndarray, sr: int, bpm: float, offset: float) -> list:
    """Per-beat times: predicted grid offset + n*period, each snapped to the
    nearest onset-flux peak within ±50 ms (follows tempo drift, AI-Flex pattern)."""
    hop = 256
    if len(a) <= hop:  # near-empty file: grid is just the offset
        return [round(offset, 3)] if offset < len(a) / sr else []
    fps = sr / hop
    nfr = max(1, (len(a) - hop) // hop)
    m = np.abs(a[:nfr * hop].reshape(nfr, hop)).max(1).astype(np.float32)
    flux = np.maximum(0.0, np.diff(m, prepend=m[0]))
    period = 60.0 / bpm
    slack = int(0.05 * fps)
    beats, t, drift = [], offset, 0.0
    while t < len(a) / sr - 0.2:
        i = int(t * fps)
        lo, hi2 = max(0, i - slack), min(nfr, i + slack)
        j = lo + int(np.argmax(flux[lo:hi2])) if hi2 > lo else i
        snapped = j / fps
        drift = 0.6 * drift + 0.4 * (snapped - t)  # track local drift
        beats.append(round(snapped, 3))
        t = snapped + period - drift * 0.5  # ponytail: leaky correction; PLL if drift >0.5%/beat
    return beats


def analyse_file(path: str) -> dict:
    """Full analysis, no Qt. Returns meta dict; {"err": ...} on failure."""
    try:
        meta = dict(engine.analyse(path))  # bpm, offset
        a = engine.load_audio(path)[::4, 0]  # ~12 kHz mono
        sr = engine.SR // 4
        chroma = _chroma(a, sr)
        name, camelot = ("", "") if chroma.sum() <= 0 else _ks_best(chroma)
        meta.update(key=name, camelot=camelot)
        meta.update(_structure(a, sr))
        meta["beat_grid"] = _beat_grid(a, sr, meta["bpm"], meta["offset"])
        norm = float(np.linalg.norm(chroma))
        meta["chroma"] = ([round(float(c), 8) for c in chroma / max(norm, 1e-9)]
                          if norm > 0 else None)
        try:
            meta["key_changes"] = _key_changes(a, sr, meta.get("segments"),
                                               camelot)
        except Exception:
            meta["key_changes"] = []
        try:
            meta["vocal_map"] = _vocal_map(a, sr, meta.get("segments"))
        except Exception:
            meta["vocal_map"] = []
        return meta
    except Exception as e:
        return {"err": str(e)}


def scan(paths, progress=None, force: bool = False, con: sqlite3.Connection | None = None):
    """Analyse missing/stale entries. Safe to call in a background thread."""
    own = con is None
    con = con or init()
    try:
        for i, p in enumerate(paths):
            row = None if force else get(p, con)
            if os.path.isdir(p):
                # a directory is never a track: skip instead of probing with ffmpeg
                # (also wipes any legacy junk row for it)
                con.execute("DELETE FROM tracks WHERE path=?", (p,))
                con.commit()
                if progress:
                    progress(i + 1, len(paths), p)
                continue
            if not os.path.exists(p):
                # dead row: set_builder/_best queue it (SQL only, no exists
                # check) and the AutoDJ transition dies on the missing file
                con.execute("DELETE FROM tracks WHERE path=?", (p,))
                con.commit()
                if progress:
                    progress(i + 1, len(paths), p)
                continue
            stale = (row is None or row.get("err")
                     or row.get("analysed_at", 0) < os.path.getmtime(p))
            if stale:
                put(p, analyse_file(p), con)
            if progress:
                progress(i + 1, len(paths), p)
    finally:
        if own:
            con.close()


def _cam_pen(c1: str, c2: str) -> float:
    if not c1 or not c2:
        return 3.0
    if c1 == c2:
        return 0.0
    n1, n2 = int(c1[:-1]), int(c2[:-1])
    same_side = c1[-1] == c2[-1]
    adj = (abs(n1 - n2) % 11) == 1 or {n1, n2} == {1, 12}
    return 1.0 if (adj and same_side) else 3.0


def similarity(m1: dict | None, m2: dict | None) -> float:
    """Cosine over [chroma*4, energy, bpm/50], mapped [-1,1] -> [0,1].
    0.5 neutral when either meta lacks chroma (pre-Task-1 rows)."""
    if not m1 or not m2 or not m1.get("chroma") or not m2.get("chroma"):
        return 0.5
    def vec(m):
        return np.array(m["chroma"] * 4 + [m.get("energy") or 0.0,
                                           (m.get("bpm") or 0.0) / 50.0])
    v1, v2 = vec(m1), vec(m2)
    n1, n2 = np.linalg.norm(v1), np.linalg.norm(v2)
    if n1 == 0 or n2 == 0:  # all-zero vector (silent/placeholder chroma) -> neutral
        return 0.5
    return float((np.dot(v1, v2) / (n1 * n2) + 1) / 2)


def order_flow(paths) -> list:
    """Greedy harmonic ordering: min |bpm diff|*2 + camelot penalty each step."""
    rows = {p: (get(p) or {}) for p in paths}
    known = [p for p in paths if rows[p].get("bpm") and rows[p].get("camelot")]
    unknown = [p for p in paths if p not in known]
    if not known:
        return list(paths)
    cur = max(known, key=lambda p: rows[p].get("energy") or 0)
    out, rem = [cur], [p for p in known if p != cur]
    while rem:
        b, c = rows[cur].get("bpm"), rows[cur].get("camelot")
        cur = min(rem, key=lambda p: abs(rows[p]["bpm"] - b) * 2
                  + _cam_pen(c, rows[p]["camelot"])
                  + (1.0 - similarity(rows[cur], rows[p])))
        out.append(cur)
        rem.remove(cur)
    return out + unknown


# --- set construction brain (pure metadata, no audio) ---

_ARC_FNS = {  # energy target over set position t in [0,1]
    "build": lambda t: 0.3 + 0.6 * t,
    "peak": lambda t: 0.8,
    "wave": lambda t: 0.35 + 0.35 * math.sin(2 * math.pi * t),
    "chill": lambda t: 0.6 - 0.35 * t,
}

_CAND_COLS = ("path,bpm,camelot,energy,duration_s,last_played,"
              "vocal_map,key_changes,chroma")


def _jl(s):
    """Candidate JSON column -> parsed value or None (bad/missing text)."""
    try:
        return json.loads(s) if s else None
    except ValueError:
        return None


def _dominant_vocal(vm) -> bool | None:
    """Majority vocal by duration over a vocal map; None when no map."""
    if not vm:
        return None
    spans = [max(0.0, s.get("end_s", 0) - s.get("start_s", 0)) for s in vm]
    tot = sum(spans)
    if tot <= 0:
        return None
    return sum(d for d, s in zip(spans, vm) if s.get("vocal")) > tot / 2


def _best(con, want: float, cur, exclude: set, now: float,
          room: float | None = None, paths=None, cur_meta: dict | None = None):
    """Highest-scoring candidate vs cur=(bpm, camelot) or None on first pick.
    score = -(|energy-want|*3 + _cam_pen + |bpm delta|*0.15 + recent_penalty
              + vocal-on-vocal 0.8 + key-change risk 0.6 + 0.5*(1-similarity))
    SQL pre-filters to the 400 candidates closest in energy; python scores.
    New terms only apply when cur_meta (full previous-track meta) is given;
    all are penalties — a candidate is never excluded."""
    sql = (f"SELECT {_CAND_COLS} FROM tracks WHERE bpm IS NOT NULL"
           " AND camelot IS NOT NULL AND energy IS NOT NULL")
    args = []
    if paths is not None:
        if not paths:
            return None
        sql += f" AND path IN ({','.join('?' * len(paths))})"
        args += list(paths)
    sql += " ORDER BY ABS(energy - ?) LIMIT 400"
    args.append(want)
    cur_bpm, cur_cam = cur or (None, None)
    cur_vocal = _dominant_vocal(cur_meta.get("vocal_map")) if cur_meta else None
    best, best_s = None, -1e18
    for path, bpm, cam, energy, dur, lp, vm_s, kc_s, ch_s in con.execute(sql, args):
        if path in exclude:
            continue
        dur = dur or 0.0
        if room is not None and dur > room:
            continue
        pen = 0.5 if (lp is not None and now - lp < 86400) else 0.0
        s = -(abs(energy - want) * 3
              + (_cam_pen(cur_cam, cam) if cur_cam else 0.0)
              + (abs(bpm - cur_bpm) * 0.15 if cur_bpm else 0.0)
              + pen)
        if cur_meta:
            if cur_vocal and _dominant_vocal(_jl(vm_s)):
                s -= 0.8  # vocal-on-vocal fatigue: prefer an instrumental breather
            if _jl(kc_s):
                s -= 0.6  # mid-track key change: harmonic-mix risk
            s -= 0.5 * (1.0 - similarity(cur_meta, {"chroma": _jl(ch_s),
                                                    "bpm": bpm, "energy": energy}))
        if s > best_s:
            best, best_s = (path, bpm, cam, energy, dur), s
    return best


def set_builder(con_or_paths, minutes: float, arc: str = "build",
                seed_path: str | None = None) -> list:
    """Greedy set of track paths totalling ~minutes*60 (+-10%).
    con_or_paths = sqlite3.Connection, or a list of candidate paths (opens
    its own connection). arc picks the energy curve; seed_path starts it."""
    own = not isinstance(con_or_paths, sqlite3.Connection)
    con = init() if own else con_or_paths
    pool = con_or_paths if own else None  # list-of-paths form restricts picks
    try:
        curve = _ARC_FNS.get(arc, _ARC_FNS["build"])
        target = minutes * 60.0
        out, total, now = [], 0.0, time.time()
        cur = None
        if seed_path:
            r = con.execute("SELECT bpm,camelot,duration_s FROM tracks"
                            " WHERE path=?", (seed_path,)).fetchone()
            if r and r[0] and r[1]:
                out.append(seed_path)
                total += r[2] or 0.0
                cur = (r[0], r[1])
        while target > 0 and total < target * 0.9:
            pick = _best(con, curve(min(total / target, 1.0)), cur, set(out),
                         now, room=target * 1.1 - total, paths=pool)
            if not pick:
                break
            path, bpm, cam, _e, dur = pick
            out.append(path)
            total += dur
            cur = (bpm, cam)
        return out
    finally:
        if own:
            con.close()


def next_track(prev_meta: dict | None, recent, con=None,
               want_energy: float | None = None):
    """Single-step AutoDJ picker: same scoring vs prev_meta's bpm/camelot/
    energy (default 0.6 with no prev). Paths in recent are excluded."""
    own = con is None
    con = con or init()
    try:
        prev = prev_meta or {}
        want = (want_energy if want_energy is not None
                else prev.get("energy") or 0.6)
        cur = ((prev.get("bpm"), prev.get("camelot"))
               if prev.get("bpm") and prev.get("camelot") else None)
        pick = _best(con, want, cur, set(recent or []), time.time(),
                     cur_meta=prev or None)
        return pick[0] if pick else None
    finally:
        if own:
            con.close()
