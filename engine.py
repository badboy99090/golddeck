"""golddeck audio engine — decks, mixer, samplers, AutoDJ. Replaces Mixxx.

Own DSP: sounddevice callback at 48 kHz, numpy blocks, scipy biquad EQ,
equal-power crossfader, varispeed (vinyl-style pitch), soft-clip master.
No Mixxx, no MIDI bridge, no null sinks, no start order.
"""
from __future__ import annotations
import collections, errno, fcntl, json, os, subprocess, threading, time
from collections import deque
from contextlib import nullcontext
import numpy as np
import sounddevice as sd
import soundfile as sf
from scipy.signal import butter, lfilter, lfilter_zi

SR = 48000
_WIRED_SINK = "alsa_output.usb-Generic_USB_Audio-00.HiFi__Speaker__sink"
BLOCK = 2048   # 43 ms deadline (reverted from 512: live-set crackle measured 10/121 windows; paplay same path clean = callback overrun). 2026-12-23: "laggy" crackle on the wired
               # path survived every routing/quantum fix while the browser
               # (fine-grained pulse feed) was clean on the same sink — the
               # 2048-block feed was the remaining difference. Callback
               # measures 1-4 ms, so 512 leaves ~4x headroom. Was 2048 (43ms).
MUSIC_DIR = os.path.expanduser("~/Music/Mixxx")


def load_audio(path: str) -> np.ndarray:
    """Any file to float32 (N,2) @ 48 kHz. soundfile first, ffmpeg fallback."""
    try:
        a, sr = sf.read(path, dtype="float32", always_2d=True)
    except Exception:
        raw = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", path, "-f", "f32le", "-ac", "2",
             "-ar", str(SR), "-"], capture_output=True, check=True).stdout
        return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).copy()
    if a.shape[1] == 1:
        a = np.repeat(a, 2, axis=1)
    if sr != SR:  # polyphase sinc resample (linear interp aliased — quality fix 2026-12-25)
        from math import gcd
        from scipy.signal import resample_poly
        g = gcd(SR, sr)
        a = np.stack([resample_poly(a[:, c], SR // g, sr // g) for c in range(2)], 1)
    return np.ascontiguousarray(a, dtype=np.float32)


# predecode cache: AutoDJ next-track decode done ~45 s early on a worker
# thread so tick_autodj never holds the GIL mid-decode at a transition
# (the guaranteed multi-underrun event). Bounded to 2 tracks (~140 MB).
_PREDECODE: dict = {}
_PREDECODE_LOCK = threading.Lock()
_predecode_inflight: set = set()
_PREDECODE_ERR: dict = {}   # path -> decode error; predecode must not fail silently


def predecode(path: str):
    with _PREDECODE_LOCK:
        if path in _PREDECODE or path in _predecode_inflight:
            return
        _predecode_inflight.add(path)

    def _run():
        try:
            buf = load_audio(path)
            with _PREDECODE_LOCK:
                _PREDECODE[path] = buf
                _PREDECODE_ERR.pop(path, None)
                while len(_PREDECODE) > 2:
                    _PREDECODE.pop(next(iter(_PREDECODE)))
        except Exception as ex:
            with _PREDECODE_LOCK:  # recorded so tick_autodj skips instead of
                _PREDECODE_ERR[path] = repr(ex)[:200]  # a synchronous re-decode
        finally:
            with _PREDECODE_LOCK:
                _predecode_inflight.discard(path)

    threading.Thread(target=_run, daemon=True).start()


def analyse(path: str) -> dict:
    """BPM + first-beat offset from onset-flux autocorrelation. ~1-2 s/track."""
    a = load_audio(path)[::4, 0]  # 12 kHz mono is plenty for tempo
    hop, win = 256, 1024
    if len(a) < win:  # truncated decode: pad so the frame window always matches
        a = np.pad(a, (0, win - len(a)))
    nfr = max(1, (len(a) - win) // hop)
    flux = np.zeros(nfr, np.float32)
    pm = None
    for i in range(nfr):
        s = i * hop
        m = np.abs(np.fft.rfft(a[s:s + win] * np.hanning(win)))
        if i:
            d = m - pm
            flux[i] = np.sqrt(max(0.0, float(d @ d)))
        pm = m
    flux -= flux.mean()
    fps = (SR / 4) / hop
    lags = np.arange(int(fps * 60 / 200), int(fps * 60 / 60))
    lags = lags[lags < len(flux)]  # sub-second files: fewer frames than lags
    if not len(lags):  # too short for tempo at all — pad so callers get numbers
        lags = np.array([max(1, len(flux) - 1)])
    ac = np.array([float(flux[:len(flux) - l] @ flux[l:]) for l in lags])
    lag = lags[int(np.argmax(ac))]
    bpm = 60.0 * fps / lag
    while bpm < 90:  bpm *= 2
    while bpm > 180: bpm /= 2
    # first beat: earliest flux peak inside one beat period
    off = float(np.argmax(flux[:lag]) / fps) if len(flux[:lag]) else 0.0
    return {"bpm": round(bpm, 2), "offset": round(off, 3)}


def _effective_out_s(meta: dict | None) -> float | None:
    """Mix-out point: end of the last loud (drop/build) section, not mid-outro."""
    if not meta:
        return None
    for seg in reversed(meta.get("segments") or []):
        if seg.get("label") in ("drop", "build"):
            return float(seg["end_s"])
    return meta.get("mix_out_s")


def _xfade_len(bpm_delta: float) -> float:
    """BPM-tuned crossfade: close tempos get up to 16 s, big gaps clamp to 4 s."""
    return max(4.0, min(16.0, 16.0 - 12.0 * min(1.0, abs(bpm_delta) / 6.0)))


class EQ:
    """3-band kill EQ, Linkwitz-Riley tree (allpass-complementary):
    stage 1 splits x at 250 Hz into low | rest, stage 2 splits rest at 4 kHz
    into mid | high. LR4 = butter2 cascaded twice; LP+HP of one crossover sum
    to an allpass — unity gain is magnitude-flat (no band holes, unlike the
    old independent LP/BP/HP which left 100–150 Hz and 3.5–8 kHz dips), and
    each killed band rejects at 24 dB/oct (unlike plain 1−LP subtraction,
    which leaks by phase mismatch).
    Bands only — the deck's own read() applies echo/filter/volume after this
    (Deck._fx) so the echo wet tap can bypass the volume fader."""
    XO_LO, XO_HI = 250.0, 4000.0  # low|mid, mid|high crossovers (Hz)

    def __init__(self, deck: "Deck | None" = None):
        self.deck = deck
        self.gain = {"low": 1.0, "mid": 1.0, "high": 1.0}  # 0=kill 1=unity
        fc1, fc2 = self.XO_LO / (SR / 2), self.XO_HI / (SR / 2)
        # each entry: (b, a) applied TWICE = LR4; key = filter id
        self._cf = {"lo_lp": butter(2, fc1, "low"), "lo_hp": butter(2, fc1, "high"),
                    "md_lp": butter(2, fc2, "low"), "md_hp": butter(2, fc2, "high")}
        self._zi: dict[tuple[str, int], np.ndarray] = {}

    def _lr4(self, key: str, x: np.ndarray) -> np.ndarray:
        b, a = self._cf[key]
        y = np.array(x, dtype=np.float64)  # copy — never mutate caller's buffer
        for c in (0, 1):
            zi = self._zi.get((key, c))
            if zi is None:
                zi = lfilter_zi(b, a) * x[0, c]
            y[:, c], zi = lfilter(b, a, x[:, c], zi=zi)        # pass 1
            y[:, c], zi = lfilter(b, a, y[:, c], zi=zi)        # pass 2
            self._zi[(key, c)] = zi
        return y

    def process(self, x: np.ndarray) -> np.ndarray:
        if all(g < 0.005 for g in self.gain.values()):
            self._zi = {}  # ponytail: zi stale after full kill — reset
            return np.zeros_like(x)
        lo = self._lr4("lo_lp", x)
        if self.gain["mid"] >= 0.005 or self.gain["high"] >= 0.005:
            rest = self._lr4("lo_hp", x)
            mid = self._lr4("md_lp", rest)
            hi = self._lr4("md_hp", rest)
        else:
            mid = hi = 0.0
        return self.gain["low"] * lo + self.gain["mid"] * mid + self.gain["high"] * hi


class Deck:
    """One playback channel: varispeed, hotcues, loop, slip, reverse."""
    quantize = True          # snap jumps/cues/loops to the beat grid
    auto_keylock = True      # big rate moves engage keylock (KeylockDeck.rate setter)
    PHRASE = 32              # beats per phrase

    def __init__(self, name: str):
        self.name = name
        self.buf = None            # (N,2) float32
        self.pos = 0.0             # float sample index
        self.rate = 1.0            # varispeed
        self.playing = False
        self.volume = 0.85
        self.pfl = False
        self.eq = EQ(self)
        self.hotcues: dict[int, float] = {}  # n -> sample pos
        self.fx_filter = 0.0      # -1..1: neg = LP sweep (20k→200 Hz), pos = HP (20→2 kHz)
        self.fx_echo = 0.0        # 0..1: beat-synced feedback delay
        self._flt = None          # (b, a) current filter coeffs
        self._flt_v = 0.0
        self._flt_zi: dict[int, np.ndarray] = {}
        self._echo_rb = None      # (N,2) ring buffer
        self._echo_d = 0
        self._echo_i = 0
        self.lock = None          # Engine sets this to its own lock
        self.loop = None           # (start, end) samples, None = off
        self.slip_pos = None       # slip mode parking position
        self.reverse = False
        self.track = None          # file path
        self.meta = None           # analyse() dict (bpm, key, mix points...)
        self.bpm = 0.0
        self.offset = 0.0
        self.onair = True          # crossfader side assign
        self.gen = 0               # bumped on every load: transition threads
        #                          (_eq_swap/_fade_to/_spinback) abort on change

    def load(self, path: str, meta: dict | None = None):
        with _PREDECODE_LOCK:  # pop under the lock: a concurrent eviction
            buf = _PREDECODE.pop(path, None)  # must not silently drop it
        if buf is None:
            buf = load_audio(path)  # decode OUTSIDE the lock (slow, file I/O)
        with self.lock or nullcontext():
            self.gen += 1        # invalidate any in-flight transition threads
            self.buf = buf       # atomic swap — callback never sees half-state
            self.track = path
            self.pos = 0.0
            self.playing = False
            self.hotcues.clear()
            for i, t in enumerate((meta or {}).get("hotcues") or []):
                if i >= 8:  # GUI/midi have 8 hotcue slots, 1-indexed
                    break
                self.hotcues[i + 1] = float(t) * SR
            self._flt_zi, self._flt_v, self._flt = {}, 0.0, None  # fresh FX state
            self._echo_rb, self._echo_i = None, 0
            self.loop = None
            self.meta = meta
            self.eq.gain = {"low": 1.0, "mid": 1.0, "high": 1.0}
            # meta-less load must NOT keep the previous track's bpm: tempo
            # match and phrase math would warp against stale values
            self.bpm, self.offset = (
                (meta.get("bpm", 0.0), meta.get("offset", 0.0)) if meta
                else (0.0, 0.0))

    def jump(self, samples: float):
        if self.buf is not None:
            self.pos = float(np.clip(samples, 0, len(self.buf) - 1))

    # ---- FX: echo + filter (called from read(), post-EQ) ---------------------
    def _fx(self, x: np.ndarray, vol: float | None = None) -> np.ndarray:
        """Echo first, filter last — the filter then shapes the echo tail too.
        vol multiplies the DRY path only: the echo wet tap bypasses the deck
        fader, so a tail keeps ringing after the volume is pulled down
        (Echo Throw). vol=None = caller already applied volume (old callers)."""
        tap = self._echo_tap(x * vol if vol is not None else x) \
            if self.fx_echo > 0.005 else None
        if vol is not None:
            x = x * vol
        if tap is not None:
            x = x + self.fx_echo * tap
        if abs(self.fx_filter) > 0.005:
            x = self._fx_filter(x)
        return x

    def _echo_tap(self, x: np.ndarray) -> np.ndarray:
        """Charge the ring buffer with x, return the delayed tap."""
        v = self.fx_echo
        d = max(64, int(60.0 * SR / (self.bpm or 120.0)))  # one beat
        if self._echo_rb is None or self._echo_d != d:  # bpm moved -> new length
            self._echo_rb = np.zeros((d, 2), np.float32)
            self._echo_d, self._echo_i = d, 0
        rb, i, n = self._echo_rb, self._echo_i, len(x)
        idx = (i + np.arange(n)) % d
        tap = rb[idx]                      # fancy gather = copy, safe to overwrite
        rb[idx] = x + 0.45 * v * tap       # feedback
        self._echo_i = (i + n) % d
        return tap

    def _fx_filter(self, x: np.ndarray) -> np.ndarray:
        v = self.fx_filter
        if abs(v - self._flt_v) > 0.002:   # knob moved: new coeffs, fresh state
            if v < 0:   # LP: 20 kHz -> 200 Hz as v goes 0 -> -1
                fc = 20000.0 * (0.01 ** -v)
                b, a = butter(2, min(fc, SR * 0.45) / (SR / 2), "low")
            else:       # HP: 20 Hz -> 2 kHz as v goes 0 -> +1
                fc = 20.0 * (100.0 ** v)
                b, a = butter(2, max(fc, 5.0) / (SR / 2), "high")
            self._flt, self._flt_v, self._flt_zi = (b, a), v, {}
        b, a = self._flt
        for c in (0, 1):
            zi = self._flt_zi.get(c)
            if zi is None:
                zi = lfilter_zi(b, a) * x[0, c]
            x[:, c], self._flt_zi[c] = lfilter(b, a, x[:, c], zi=zi)
        return x

    # ---- hotcues / beat jump ------------------------------------------------
    def set_hotcue(self, n: int, pos_s: float | None):
        with self.lock or nullcontext():
            if pos_s is None:
                self.hotcues.pop(n, None)
            else:
                self.hotcues[n] = float(pos_s) * SR

    # ---- quantize helpers (meta beat_grid preferred, bpm+offset fallback) ----
    def _grid_arr(self) -> np.ndarray | None:
        bg = (self.meta or {}).get("beat_grid") if self.meta else None
        return np.asarray(bg, float) if bg else None

    def nearest_beat(self, pos_s: float) -> float | None:
        """Nearest beat time (s) on this deck's grid. None = no bpm/grid."""
        g = self._grid_arr()
        if g is not None and len(g):
            i = int(np.searchsorted(g, pos_s))
            lo, hi = g[max(0, i - 1)], g[min(len(g) - 1, i)]
            return float(lo if pos_s - lo <= hi - pos_s else hi)
        if self.bpm:
            spb = 60.0 / self.bpm
            return self.offset + round((pos_s - self.offset) / spb) * spb
        return None

    def nearest_phrase(self, pos_s: float) -> float | None:
        """Nearest PHRASE-beat boundary time (s)."""
        g = self._grid_arr()
        if g is not None and len(g):
            i = int(np.searchsorted(g, pos_s))
            i = min(max(self.PHRASE * round(i / self.PHRASE), 0), len(g) - 1)
            return float(g[i])
        if self.bpm:
            spb = 60.0 / self.bpm
            k = round((pos_s - self.offset) / (self.PHRASE * spb))
            return self.offset + k * self.PHRASE * spb
        return None

    def _beat_index(self, pos_s: float) -> int | None:
        """Index of the beat at/just before pos_s (grid-relative)."""
        g = self._grid_arr()
        if g is not None and len(g):
            return int(np.searchsorted(g, pos_s, side="right")) - 1
        if self.bpm:
            return int((pos_s - self.offset) // (60.0 / self.bpm))
        return None

    def phrase_count(self) -> int | None:
        """1..PHRASE: beat position within the current phrase. None = no grid."""
        i = self._beat_index(self.pos / SR)
        return None if i is None else i % self.PHRASE + 1

    def _snap(self):
        """Quantize: snap pos to the nearest grid beat. Caller holds the lock."""
        if not self.quantize or self.buf is None:
            return
        t = self.nearest_beat(self.pos / SR)
        if t is not None:
            self.pos = float(np.clip(t * SR, 0, len(self.buf) - 1))

    def jump_phrase(self, n: int):
        """Jump n whole phrases (32 beats), phrase-aligned."""
        with self.lock or nullcontext():
            if self.buf is None or not self.bpm:
                return
            g = self._grid_arr()
            if g is not None and len(g):
                i = self.PHRASE * round(int(np.searchsorted(g, self.pos / SR))
                                        / self.PHRASE)
                self.jump(g[min(max(i + self.PHRASE * n, 0), len(g) - 1)] * SR)
                return
            spb = 60.0 * SR / self.bpm
            base = self.offset * SR
            k = self.PHRASE * round((self.pos - base) / (self.PHRASE * spb))
            self.jump(base + (k + self.PHRASE * n) * spb)

    def hit_hotcue(self, n: int):
        with self.lock or nullcontext():
            p = self.hotcues.get(n)
            if p is not None:
                self.pos = p
                self._snap()
                self.playing = True

    def jump_beats(self, n: int):
        with self.lock or nullcontext():
            if self.buf is not None and self.bpm:
                self.jump(self.pos + n * 60.0 * SR / self.bpm)
                self._snap()

    # ---- performance primitives (combos.py pads; additive, lock-safe) --------
    def loop_roll(self, n_beats: float):
        """Mini beat-loop at the current position (poor-man's slip: the
        pre-loop position is remembered; loop_exit() jumps back to it)."""
        with self.lock or nullcontext():
            if self.buf is None or not self.bpm or n_beats <= 0:
                return
            if self.slip_pos is None:
                self.slip_pos = self.pos
                self._snap()  # quantize: loop entry lands on the grid beat
            w = n_beats * 60.0 * SR / self.bpm
            self.loop = (float(self.pos), min(self.pos + w, len(self.buf) - 1))

    def loop_exit(self):
        """Leave a loop_roll: jump back to the stored pre-loop position."""
        with self.lock or nullcontext():
            self.loop = None
            if self.slip_pos is not None:
                self.jump(self.slip_pos)
                self.slip_pos = None

    def beat_repeat(self, n_beats: float):
        """loop_roll quantised down to the current beat (masher style)."""
        if self.buf is None or not self.bpm:
            return
        spb = 60.0 * SR / self.bpm
        self.jump(self.offset * SR + ((self.pos - self.offset * SR) // spb) * spb)
        self.loop_roll(n_beats)

    def read(self, frames: int) -> np.ndarray:
        """Next block at current rate/pos, honouring loop + reverse."""
        if self.buf is None or not self.playing:
            return np.zeros((frames, 2), np.float32)
        step = -self.rate if self.reverse else self.rate
        idx = self.pos + step * np.arange(frames, dtype=np.float64)
        raw_end = float(idx[-1] + step)
        if self.loop:
            a, b = self.loop
            w = b - a
            idx = a + np.mod(idx - a, w)
        else:
            idx = np.clip(idx, 0, len(self.buf) - 1.0001)
        # ponytail: np.interp over full-track axis stalls RT (170 ms/block);
        # manual lerp via fancy indexing is the realtime-safe equivalent
        ii = idx.astype(np.int64)
        np.clip(ii, 0, len(self.buf) - 2, out=ii)
        fr = (idx - ii)[:, None]
        out = self.buf[ii] * (1.0 - fr) + self.buf[ii + 1] * fr
        self.pos = float(idx[-1] + step)
        if not self.loop and (raw_end >= len(self.buf) or raw_end < 0):
            self.playing = False
            self.pos = 0.0 if raw_end >= len(self.buf) else len(self.buf) - 1
        return self._fx(self.eq.process(out.astype(np.float32)), self.volume)

    def remaining_s(self) -> float:
        if self.buf is None:
            return 0.0
        return max(0.0, (len(self.buf) - self.pos) / (SR * abs(self.rate)))


class Engine:
    """Owns decks + master. process() is the audio callback body (also testable)."""
    def __init__(self, decks: int = 4):
        try:
            from keylock import KeylockDeck  # drop-in: adds keylock + phase sync
        except Exception:
            KeylockDeck = Deck
        self.decks = [KeylockDeck(chr(65 + i)) for i in range(decks)]
        self.samplers = [Deck(f"S{i+1}") for i in range(8)]
        self.xf = 0.5
        self.master_gain = 0.9
        self.stream = None
        # 2026-12-25 review: serialise stream lifecycle — watch thread and GUI
        # thread both close/reopen; without this a race leaks a second live
        # OutputStream (doubled audio) and can double-spawn the watch thread.
        self._stream_lock = threading.Lock()
        self._watch_started = False
        self.rec_file = None
        self.tap_fd = None  # raw s16le master tap for ffmpeg (stream/record video audio)
        self._tap_q = None      # SPSC tap queue (None = tap closed)
        self._tap_writer_t = None
        self.autodj: list[str | tuple] = []  # path | (path, meta) | (path, meta, spec), pair = A,B
        self.autodj_on = False
        self.autodj_hold = ""   # why AutoDJ is ON but not transitioning ("" = live)
        self.autodj_len_s: float | None = None  # manual transition-length override
        self._cb_n = 0
        self._cb_max_ms = 0.0
        self._cb_dump = False   # callback flags, _sink_watch does the disk I/O
        self.xruns = 0
        self._rec_lock = threading.Lock()
        self._rec_q = None      # SPSC recording queue (None = not recording)
        self._rec_writer_t = None
        self.lock = threading.RLock()  # reentrant: deck methods take it, and
        # combos.py runs step batches under it that call those deck methods
        for d in self.decks + self.samplers:
            d.lock = self.lock  # deck methods share the engine lock

    # ---- crossfader: equal power, deck A left, B right, C/D always on
    def _deck_gain(self, i: int) -> float:
        d = self.decks[i]
        if not d.onair:
            return 1.0
        if i == 0:
            return np.cos(self.xf * np.pi / 2)
        if i == 1:
            return np.sin(self.xf * np.pi / 2)
        return 1.0

    def process(self, frames: int) -> np.ndarray:
        mix = np.zeros((frames, 2), np.float32)
        with self.lock:
            for i, d in enumerate(self.decks):
                if d.playing and d.buf is not None:
                    mix += d.read(frames) * self._deck_gain(i)
            for s in self.samplers:  # samplers bypass the crossfader
                if s.playing and s.buf is not None:
                    mix += s.read(frames)
        # soft clip with a KNEE: the old tanh(x*1.2) saturated everything
        # (single-deck 0.7 peaks came out ~19% squashed = audible fuzz).
        # Linear below 0.8, smooth tanh rail to 1.0 above.
        x = mix * self.master_gain
        ax = np.abs(x)
        out = np.where(ax <= 0.8, x,
                       np.sign(x) * (0.8 + 0.2 * np.tanh((ax - 0.8) * 5.0))
                       ).astype(np.float32)
        # RT callback: NO locks, NO disk I/O. Recording goes through the SPSC
        # queue to the writer thread; the tap drops on EAGAIN/EPIPE (#1, #2).
        q = self._rec_q
        if q is not None and len(q) < 200:  # writer wedged >8 s: drop audio,
            q.append(out)                   # never block or grow unbounded
        q = self._tap_q
        if q is not None and len(q) < 200:  # writer wedged >8 s: drop, never block
            q.append((np.clip(out, -1, 1) * 32767).astype("<i2").tobytes())
        return out

    # ---- live output
    @staticmethod
    def _pick_sink(want: str | None = None) -> str | None:
        """Best sink: the wanted one if alive, else BT, else any non-null."""
        import subprocess as sp
        try:
            rows = sp.run(["pactl", "list", "sinks", "short"],
                          capture_output=True, text=True, timeout=5).stdout.splitlines()
            names = [r.split("\t")[1] for r in rows if r.strip()]
        except Exception:
            return want
        if want in names:
            return want
        # 2026-12-25: wired USB first. The djone_master route belongs to
        # golddeck; when that null sink is absent the old fallback hit bluez,
        # putting master on the BT leg (crackle-prone, echo vs AUX).
        if _WIRED_SINK in names:
            return _WIRED_SINK
        if "djone_master" in names:
            return "djone_master"
        # 2026-12-25 audit: never fall through to bluez — the MT7922 BT leg
        # crackles. No clean sink = stay silent; _sink_watch re-routes to
        # wired the moment it reappears.
        return None

    def start(self, sink: str | None = None):
        """Open the master stream. sink = PipeWire node name (e.g. bluez Z607).
        Must be called before any other PipeWire client picks defaults here.
        Never falls into agentos_stream (old null sink)."""
        with self._stream_lock:  # 2026-12-25 review: watch thread + GUI race
            if self.stream is not None:
                return
            sink = self._pick_sink(sink)
            if sink:
                os.environ["PIPEWIRE_NODE"] = sink
            else:
                # 2026-12-25 review: no clean sink — drop any stale node pin,
                # else master lands on the previous sink (often bluez) by
                # the back door this function's fallback just removed.
                os.environ.pop("PIPEWIRE_NODE", None)
            dev = next((i for i, d in enumerate(sd.query_devices())
                        if d["name"] == "pipewire" and d["max_output_channels"] > 0), None)
            self.stream = sd.OutputStream(
                samplerate=SR, blocksize=BLOCK, channels=2, dtype="float32",
                device=dev, callback=self._cb)
            self.stream.start()
            self.sink = sink
            if not self._watch_started:
                self._watch_started = True
                threading.Thread(target=self._sink_watch, daemon=True).start()

    @staticmethod
    def _ensure_bridge():
        """Reload the djone_master null sink after a PipeWire restart wipes
        pulse modules. Harmless no-op when it already exists."""
        import subprocess as sp
        try:
            rows = sp.run(["pactl", "list", "sinks", "short"],
                          capture_output=True, text=True, timeout=5).stdout.splitlines()
            if any(r.split("\t")[1] == "djone_master" for r in rows if r.strip()):
                return
            sp.run(["pactl", "load-module", "module-null-sink",
                    "sink_name=djone_master",
                    "sink_properties=device.description=golddeck-master"],
                   capture_output=True, text=True, timeout=5)
        except Exception:
            pass  # pactl down: _pick_sink's want fallback already handles it

    @staticmethod
    def _bridge_alive() -> bool:
        """True only when the loopback is actually capturing djone_master.monitor.
        A present-but-dead bridge (target sink unplugged) would otherwise leave
        the master playing into a null sink with no audible output."""
        import subprocess as sp
        try:
            rows = sp.run(["pactl", "list", "source-outputs", "short"],
                          capture_output=True, text=True, timeout=5).stdout.splitlines()
            return any("djone_master.monitor" in r for r in rows)
        except Exception:
            return True  # can't tell -> don't flap the routing

    def _sink_watch(self):
        """Re-route master when its sink dies (Z607 BT disconnect) and back
        when it returns. Polls pactl every 3 s — ponytail: polling, switch to
        pactl subscribe if 3 s re-route delay ever bothers."""
        want = self.sink
        last_n = -1
        stall = 0
        while True:
            time.sleep(3)
            self._dump_cb_stats()
            self._enforce_attachment()
            if self.stream is None:
                continue
            # 2026-12-25 audit: a dead stream (pipewire restart keeps the sink
            # NAME stable, so the re-route below never fires) stalls _cb_n.
            # Reopen after two consecutive stalled polls (~6 s).
            if self._cb_n == last_n:
                stall += 1
                if stall >= 2:
                    stall = 0
                    with self._stream_lock:  # review fix: kill under lock
                        try:
                            self.stream.stop(); self.stream.close()
                        except Exception:
                            pass
                        self.stream = None
                    self.start(want)
                    continue
            else:
                stall = 0
            last_n = self._cb_n
            if want == "djone_master" and not self._bridge_alive():
                self._ensure_bridge()      # restore null sink; launcher/unit
                # owns the loopback. Until it returns, prefer the wired sink
                # DIRECT (clean) over djone_master (silent) or bluez (crackle).
                target = self._pick_sink(_WIRED_SINK)
                if target == "djone_master" or (target or "").startswith("bluez"):
                    continue               # nothing clean available; stay put
            else:
                target = self._pick_sink(want)
            cur = os.environ.get("PIPEWIRE_NODE")
            if target and target != cur:
                with self._stream_lock:  # review fix: re-route under lock
                    try:
                        self.stream.stop()
                        self.stream.close()
                    except Exception:
                        pass
                    os.environ["PIPEWIRE_NODE"] = target
                    dev = next((i for i, d in enumerate(sd.query_devices())
                                if d["name"] == "pipewire" and d["max_output_channels"] > 0), None)
                    self.stream = sd.OutputStream(
                        samplerate=SR, blocksize=BLOCK, channels=2, dtype="float32",
                        device=dev, callback=self._cb)
                    self.stream.start()
                    self.sink = target

    def _enforce_attachment(self):
        """2026-12-25 live test: WirePlumber can attach the stream to the
        DEFAULT sink even though target.object names the right one (seen once:
        master on BT while targeting wired). If attachment != self.sink,
        move it back. Cheap: 2 pactl calls per 3 s poll."""
        if not self.sink:
            return
        import subprocess as sp, json as _json
        try:
            d = _json.loads(sp.run(["pactl", "--format=json", "list", "sink-inputs"],
                                   capture_output=True, text=True, timeout=5).stdout or "[]")
            me = str(os.getpid())
            mine = next((s for s in d
                         if str(s.get("properties", {}).get("application.process.id", "")) == me),
                        None)
            if mine is None:
                # ALSA-plugin streams (sounddevice -> pipewire) carry NO pid
                # property — seen live 2026-12-25: pid match always missed, so
                # the BT re-link guard never fired. Fall back to the ALSA
                # playback signature (Chromium shows media.name "Playback").
                mine = next((s for s in d
                             if s.get("properties", {}).get("media.name") == "ALSA Playback"),
                            None)
            if not mine:
                return  # no stream yet
            sinks = sp.run(["pactl", "list", "short", "sinks"],
                           capture_output=True, text=True, timeout=5).stdout.splitlines()
            want = next((int(r.split("\t")[0]) for r in sinks
                         if r.split("\t")[1] == self.sink), None)
            if want is not None and mine.get("sink") != want:
                sp.run(["pactl", "move-sink-input", str(mine["index"]), str(want)],
                       capture_output=True, text=True, timeout=5)
        except Exception:
            pass  # pactl/json hiccup: next poll retries

    def _cb(self, outdata, frames, _time, _status):
        if _status:  # underflow/overflow flags — the click/distortion tell
            self.xruns += 1
        t0 = time.perf_counter()
        outdata[:] = self.process(frames)
        dt = (time.perf_counter() - t0) * 1000.0
        if dt > self._cb_max_ms:
            self._cb_max_ms = dt
        self._cb_n += 1
        if self._cb_n % 1373 == 0:  # ~2 min at 43 ms blocks: flag a dump;
            self._cb_dump = True    # disk I/O stays OUT of the RT callback

    def _dump_cb_stats(self):
        """Called from _sink_watch (3 s poll), never from _cb."""
        if not self._cb_dump:
            return
        self._cb_dump = False
        try:
            os.makedirs(os.path.expanduser("~/.local/share/golddeck"), exist_ok=True)
            with open(os.path.expanduser(
                    "~/.local/share/golddeck/cb-stats.log"), "a") as f:
                decks = " ".join(
                    f"{d.name}={'P' if d.playing else '-'}"
                    f"{getattr(d, 'rate', 1.0):.2f}"
                    f"{'k' if getattr(d, 'keylock', False) else ''}"
                    f"e{d.fx_echo:.2f}f{d.fx_filter:+.2f}v{d.volume:.2f}"
                    for d in self.decks[:2])
                f.write(f"{time.strftime('%H:%M:%S')} blocks={self._cb_n} "
                        f"xruns={self.xruns} "
                        f"max_cb_ms={self._cb_max_ms:.1f} "
                        f"budget_ms={BLOCK/SR*1000:.0f} "
                        f"deg={sum(getattr(d, '_deg_n', 0) for d in self.decks)} "
                        f"{decks}\n")
                for d in self.decks:
                    d._deg_n = 0  # windowed
            self._cb_max_ms = 0.0  # windowed max
            self._cb_max_ms = 0.0  # windowed max
        except Exception:
            pass

    def stop(self):
        if self.stream:
            self.stream.stop()
            self.stream.close()
            self.stream = None

    def record_start(self, path=None):
        path = path or os.path.expanduser(
            f"~/Music/Mixxx/Recordings/golddeck-{time.strftime('%Y%m%d-%H%M%S')}.wav")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        f = sf.SoundFile(path, "w", SR, 2, "PCM_16")  # slow open BEFORE the lock
        q = deque()
        with self._rec_lock:
            self.rec_file, self._rec_q = f, q
            self._rec_writer_t = threading.Thread(
                target=self._rec_writer, args=(f, q), daemon=True)
            self._rec_writer_t.start()
        return path

    def _rec_writer(self, f, q):
        """Drains the SPSC queue OFF the audio thread. None = flush + exit."""
        while True:
            try:
                x = q.popleft()
            except IndexError:
                time.sleep(0.02)  # ponytail: 20 ms poll; Event if latency matters
                continue
            if x is None:
                return
            f.write(x)

    def record_stop(self):
        with self._rec_lock:
            q, f, t = self._rec_q, self.rec_file, self._rec_writer_t
            self._rec_q, self.rec_file, self._rec_writer_t = None, None, None
        if q is not None:  # sentinel AFTER _rec_q=None: no RT appends behind it
            q.append(None)
        if t is not None:
            t.join(timeout=10)
        if f is not None:
            f.close()

    # ---- raw master tap: s16le bytes on a FIFO, ffmpeg-friendly
    def tap_start(self, fifo: str):
        """Point the tap at an existing FIFO. ffmpeg opens the read side.
        Opened NON-blocking OUTSIDE _rec_lock: a dead ffmpeg (never opens the
        read end) must not stall the audio callback that shares this lock."""
        if self.tap_fd is not None:
            raise RuntimeError("tap already open")
        fd = None
        for _ in range(150):               # up to ~15 s for ffmpeg to appear
            try:
                fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)  # ENXIO until reader
                break
            except OSError as ex:
                if ex.errno != errno.ENXIO:
                    raise
                time.sleep(0.1)
        if fd is None:
            raise RuntimeError("tap: no reader opened the FIFO (ffmpeg dead?)")
        # O_NONBLOCK was needed only for the open probe (ENXIO until the
        # reader appears). Flip to BLOCKING for the writer thread: a blocking
        # os.write parks in the kernel at full pipe speed — no 2 ms EAGAIN
        # spin (which starved the drain and lost the tail on tap_stop).
        # The RT callback only enqueues, so it never blocks either way.
        fcntl.fcntl(fd, fcntl.F_SETFL,
                    fcntl.fcntl(fd, fcntl.F_GETFL) & ~os.O_NONBLOCK)
        with self._rec_lock:
            self.tap_fd = fd
        self._tap_q = collections.deque()
        self._tap_writer_t = threading.Thread(
            target=self._tap_writer, args=(fd, self._tap_q), daemon=True)
        self._tap_writer_t.start()
        return fd

    def _tap_writer(self, fd, q):
        """Drain tap blocks to the FIFO off the RT thread. Blocking write
        (pipe full) is fine here; OSError = consumer dead: close the fd."""
        while True:
            try:
                p = q.popleft()
            except IndexError:
                time.sleep(0.002)
                continue
            if p is None:
                break
            try:
                os.write(fd, p)
            except OSError:
                with self._rec_lock:   # EPIPE/EBADF etc: consumer died
                    if self.tap_fd is not None:
                        try:
                            os.close(self.tap_fd)
                        except OSError:
                            pass
                        self.tap_fd = None
                return

    def tap_stop(self):
        # flush order matters: end the writer and let it drain the queue
        # BEFORE closing the fd, or the tail blocks die with EBADF
        q, t = self._tap_q, self._tap_writer_t
        self._tap_q = None
        if q is not None:
            q.append(None)  # sentinel ends the writer
        if t is not None:
            t.join(timeout=10)
        with self._rec_lock:
            if self.tap_fd is not None:
                try:
                    os.close(self.tap_fd)
                except OSError:
                    pass
                self.tap_fd = None

    # ---- AutoDJ: structure-aware transitions A<->B (djay/VDJ pattern)
    def tick_autodj(self):
        if not self.autodj_on:
            return
        # live/sample/stem decks can't take AutoDJ loads — A/B must be tracks
        avail = [d for d in self.decks[:2]
                 if getattr(d, "src_mode", "track") == "track"]
        if len(avail) < 2:
            off = [d.name for d in self.decks[:2]
                   if getattr(d, "src_mode", "track") != "track"]
            self.autodj_hold = f"deck {'+'.join(off) or 'A/B'} not on a track"
            return
        a, b = avail
        cur, nxt = (a, b) if a.playing else (b, a)
        if cur.buf is None:
            self.autodj_hold = f"deck {cur.name} empty"
            return
        if not self.autodj or nxt.playing:
            self.autodj_hold = "" if nxt.playing else "queue empty"
            return
        # decode the next track early: a GIL-held decode at the transition
        # boundary is the classic glitch source (hundreds of ms)
        try:
            o = _effective_out_s(cur.meta)
            # fallback: no mix-out meta -> still predecode by time remaining
            if (o is not None and cur.pos / SR > o - 45) or \
                    cur.remaining_s() < 45:
                head = self.autodj[0]
                predecode(head[0] if isinstance(head, (tuple, list)) else head)
        except Exception:
            pass
        # mix_out point: end of last loud section beats the old blind 4 s rule
        out_s = _effective_out_s(cur.meta)
        at_out = out_s is not None and cur.pos >= out_s * SR
        if cur.playing and not at_out:
            pos_s = cur.pos / SR
            ph = cur.nearest_phrase(pos_s)
            beat = 60.0 / (cur.bpm or 120.0)
            ph_len = Deck.PHRASE * beat
            # no grid, or no boundary after this one (track shorter than a
            # phrase / past the last boundary): old 4 s end-of-track timing
            if ph is None or ph + ph_len >= len(cur.buf) / SR - beat / 2:
                if cur.remaining_s() > 4.0:
                    return
            elif abs(ph - pos_s) > beat / 2 or \
                    cur.remaining_s() * abs(getattr(cur, "rate", 1.0)) > ph_len:
                return  # mid-phrase: hold for the boundary (remaining_s is
                #         wall-clock; ph_len is track-seconds — scale it)
        item = self.autodj.pop(0)
        if isinstance(item, tuple):
            path, meta = item[0], item[1]
            spec = item[2] if len(item) > 2 else None  # manual override
        else:
            path, meta, spec = item, None, None
        with _PREDECODE_LOCK:  # predecode already proved it undecodable:
            perr = _PREDECODE_ERR.get(path)  # skip here, never a synchronous
        if perr and path not in _PREDECODE:  # re-decode in the GUI tick (#9)
            self.autodj_hold = \
                f"decode failed: {os.path.basename(path)} ({perr})"
            return
        if meta is None:  # queue items without meta (set builder): lazy fetch
            try:
                import library
                meta = library.get(path)
            except Exception:
                meta = None
        if self.autodj_len_s:  # manual length beats both picker and item spec
            spec = dict(spec or {})
            spec["len_s"] = float(self.autodj_len_s)
        try:
            nxt.load(path, meta)  # replaces the idle deck's stale track
        except Exception as ex:   # deleted/missing file: skip, keep the rig live
            self.autodj_hold = f"load failed: {os.path.basename(path)} ({ex})"
            return
        if meta and meta.get("mix_in_s"):  # skip the intro
            nxt.pos = float(meta["mix_in_s"]) * SR
        nxt.playing = True
        self._autodj_tempo(cur, nxt)
        self._transition(cur, nxt, meta, spec)
        self.autodj_hold = ""

    def _autodj_tempo(self, cur: Deck, nxt: Deck):
        """AutoDJ tempo policy: bring the FASTER deck down to the slower bpm
        (max -8%), never speed anything up; keylock holds pitch both sides."""
        cb, nb = getattr(cur, "bpm", 0), getattr(nxt, "bpm", 0)
        if not cb or not nb:
            return
        eff = cb * getattr(cur, "rate", 1.0)
        if abs(eff - nb) / nb > 0.08:
            return  # ponytail: >8% apart, rates can't meet — leave them alone
        target = max(min(eff, nb), eff * 0.92)  # slow down toward nb, cap -8%; never speed up
        if abs(target / eff - 1.0) > 0.005:  # slow the playing deck down to it
            if hasattr(cur, "keylock"):
                cur.keylock = True
            cur.rate = cur.rate * target / eff
        r = target / nb
        if abs(r - 1.0) > 0.005:
            if hasattr(nxt, "keylock"):
                nxt.keylock = True
            nxt.rate = float(np.clip(r, 0.92, 1.0))  # incoming never speeds up
        try:
            from keylock import phase_sync
            phase_sync(nxt, cur)
        except Exception:
            pass  # ponytail: phase nice-to-have; tempo+keylock are the fix

    def tempo_match(self, tgt: Deck, ref: Deck, clamp=(0.92, 1.08)) -> float | None:
        """BPM-match tgt to ref's live tempo via rate. Keylock on so pitch
        holds while tempo moves. Nearest of {r, r/2, 2r} to 1.0 covers
        half/double bpm families. Returns the new rate, or None (no BPMs)."""
        if not getattr(tgt, "bpm", 0) or not getattr(ref, "bpm", 0):
            return None
        r = ref.bpm * getattr(ref, "rate", 1.0) / tgt.bpm
        r = min((r, r / 2, r * 2), key=lambda v: abs(v - 1.0))
        r = float(np.clip(r, *clamp))
        if hasattr(tgt, "keylock"):
            tgt.keylock = True
        tgt.rate = r
        return r

    def match_to(self, tgt: Deck, master: Deck) -> float | None:
        """ANY-mode sync: beat-match any two tracks. Chooses the half/double
        ratio {0.5,1,2} whose required varispeed sits closest inside the
        0.5-2.0 sync clamp (the manual pitch fader keeps its ±8% clamp),
        sets rate so effective bpm matches master, keylock on, then beat-
        phase aligns. Returns the new rate, or None (no BPMs)."""
        tb, mb = getattr(tgt, "bpm", 0), getattr(master, "bpm", 0)
        if not tb or not mb:
            return None
        m_eff = mb * getattr(master, "rate", 1.0)
        r = min((0.5, 1.0, 2.0),
                key=lambda k: (abs(np.clip(m_eff / (tb * k), 0.5, 2.0)
                                   - m_eff / (tb * k)), abs(k - 1.0)))
        rate = float(np.clip(m_eff / (tb * r), 0.5, 2.0))
        if hasattr(tgt, "keylock"):
            tgt.keylock = True
        tgt.rate = rate
        try:
            from keylock import phase_sync
            phase_sync(tgt, master)
        except Exception:
            pass  # ponytail: phase nice-to-have; tempo+keylock are the fix
        return rate

    def _pick_style(self, cur_meta: dict | None, nxt_meta: dict | None) -> str:
        """camelot-adjacent pair = slow EQ swap; big energy jump = cut; else fade.
        Spinback: coming down hard, or a cut where the bpm gap is small."""
        ck, nk = (cur_meta or {}).get("camelot"), (nxt_meta or {}).get("camelot")
        adjacent = ck and nk and ck != nk and (
            ck[-1] == nk[-1] and abs(int(ck[:-1]) - int(nk[:-1])) in (1, 11))
        ce, ne = (cur_meta or {}).get("energy", 0) or 0, (nxt_meta or {}).get("energy", 0) or 0
        if ce and ne and ne < ce * 0.7:  # big energy drop
            return "spinback"
        if adjacent:
            return "eqswap"
        if ce and ne and ne / max(ce, 0.05) > 1.5:
            cb, nb = (cur_meta or {}).get("bpm") or 0, (nxt_meta or {}).get("bpm") or 0
            if cb and nb and abs(cb - nb) < 2.0:  # cut makes no sense at same tempo
                return "spinback"
            return "cut"
        return "xfade"

    def _transition(self, cur: Deck, nxt: Deck, nxt_meta: dict | None,
                    spec: dict | None = None):
        """spec = {"style": ..., "len_s": ...} manual override — beats the picker."""
        spec = spec or {}
        cur_meta = getattr(cur, "meta", None)
        style = spec.get("style") or self._pick_style(cur_meta, nxt_meta)
        seconds = spec.get("len_s")
        if seconds is None:
            if style == "xfade":
                seconds = _xfade_len((cur_meta or {}).get("bpm", 0.0)
                                     - (nxt_meta or {}).get("bpm", 0.0))
            elif style == "eqswap":
                ck, nk = (cur_meta or {}).get("camelot"), (nxt_meta or {}).get("camelot")
                seconds = 12.0 if ck and nk and ck == nk else 8.0
            else:
                seconds = 0.6 if style == "spinback" else 0.0
        self._log_mix(cur, nxt, style, seconds, spec)
        if style == "spinback":
            self._spinback(cur, nxt, seconds)
            return
        if style == "cut":
            with self.lock:
                self.xf = 1.0 if nxt is self.decks[1] else 0.0
                cur.playing = False
            return
        if style == "eqswap":  # bass swap: lows trade places under the fade
            threading.Thread(target=self._eq_swap, args=(cur, nxt, seconds),
                             daemon=True).start()
        self._fade_to(nxt, seconds)

    def _spinback(self, cur: Deck, nxt: Deck, seconds: float = 0.6):
        """Reverse-scratch tail: ramp rate to -50% over `seconds`, then hard cut."""
        ak = getattr(cur, "auto_keylock", False)
        kl = getattr(cur, "keylock", False)
        if kl:
            cur.keylock = False  # keylock stretching can't follow a scratch
        if ak:
            cur.auto_keylock = False  # rate writes below must not re-engage it
        def run():
            start = max(cur.rate, 0.05)
            steps = max(1, int(seconds / (BLOCK / SR)))
            g0 = cur.gen  # a mid-scratch load invalidates this whole ramp
            for s in range(steps + 1):
                if cur.gen != g0:
                    with self.lock:  # undo our partial ramp; hand the fresh
                        cur.rate = start  # track back intact — no cut, no xf
                        if hasattr(cur, "keylock"):
                            cur.keylock = kl
                        if ak:
                            cur.auto_keylock = True
                    return
                with self.lock:
                    cur.rate = start - (start + 0.5) * s / steps  # -> -0.5
                time.sleep(BLOCK / SR)
            with self.lock:
                self.xf = 1.0 if nxt is self.decks[1] else 0.0
                cur.playing = False
                cur.rate = start
                if ak:
                    cur.auto_keylock = True
        threading.Thread(target=run, daemon=True).start()

    def _fade_to(self, target: Deck, seconds: float = 2.0):
        other = self.decks[1] if target is self.decks[0] else self.decks[0]
        target_xf = 1.0 if target is self.decks[1] else 0.0
        steps = max(1, int(SR * seconds / BLOCK))
        g0 = other.gen  # a load of `other` mid-fade must not be killed by it

        def fade():
            x0 = self.xf  # glide from the CURRENT fader position, not from 0
            for s in range(steps + 1):
                if other.gen != g0:
                    return  # stale fade: don't stop the freshly loaded deck
                with self.lock:
                    self.xf = x0 + (target_xf - x0) * s / steps
                time.sleep(BLOCK / SR)
            other.playing = False
        threading.Thread(target=fade, daemon=True).start()

    def _eq_swap(self, cur: Deck, nxt: Deck, seconds: float):
        steps = max(1, int(seconds / (BLOCK / SR)))
        g0, g1 = cur.gen, nxt.gen  # a load invalidates this bass swap
        for s in range(steps + 1):
            if cur.gen != g0 or nxt.gen != g1:
                return  # Deck.load resets eq gains — stale swap must not ramp
            f = s / steps
            with self.lock:
                cur.eq.gain["low"] = 1.0 - f      # old bass rides out
                nxt.eq.gain["low"] = f            # new bass rides in
            time.sleep(BLOCK / SR)

    def _log_mix(self, cur: Deck, nxt: Deck, style: str, seconds: float = 0.0,
                 spec: dict | None = None):
        """Append-only mix history (Pacemaker mix-feed pattern, local)."""
        try:
            with open(os.path.expanduser(
                    "~/.local/share/golddeck/mixlog.jsonl"), "a") as f:
                f.write(json.dumps({
                    "t": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "from": os.path.basename(cur.track) if cur.track else None,
                    "to": os.path.basename(nxt.track) if nxt.track else None,
                    "style": style,
                    "len_s": round(float(seconds), 2),
                    "spec": spec or None,
                    "xf": round(self.xf, 2)}) + "\n")
        except OSError:
            pass
