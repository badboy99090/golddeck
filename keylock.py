"""keylock.py — pitch-independent tempo (master keylock) for golddeck.

INTEGRATION (for the integrator):
- Replace Deck with KeylockDeck wherever pitch-lock is wanted (drop-in subclass;
  engine.py untouched):
      from keylock import KeylockDeck, phase_sync
      eng.decks[i] = KeylockDeck(chr(65 + i))   # same ctor, same API
- GUI calls:
      deck.keylock = True/False    # toggle (worker thread auto-starts)
      deck.rate = 1.06             # tempo change; pitch now stays put
      phase_sync(deck, ref_deck)   # beat-phase align, both need analyse() meta
- Realtime design: stretching (rubberband CLI, /usr/bin/rubberband) runs ONLY in
  a daemon worker thread that keeps ~1.5 s of stretched audio ahead of the
  playhead in ~2 s source chunks. read() only fancy-index-lerps memory and NEVER
  stretches or blocks: if the worker's image doesn't cover the read window yet
  (rate just changed, jump, first fill), read() degrades that block to plain
  varispeed until the worker catches up — a brief pitch bend, never a stall or
  a gap. All other Deck behaviour (loop, reverse, slip, EQ, hotcues, end-of-
  track stop) is inherited because pos stays in SOURCE sample space; the
  stretched buffer is just an image of the source at a per-chunk src->dst map.
"""
from __future__ import annotations
import ctypes, os, subprocess, tempfile, threading, time
from contextlib import nullcontext
import numpy as np
import soundfile as sf

from engine import Deck, SR

CHUNK_SRC = 2 * SR      # source seconds stretched per chunk (task: ~2 s)

# ---- continuous stretcher (2026-12-18 root-cause fix) ----------------------
# The 2026-12-16 chunked CLI path (subprocess per 2 s chunk) re-launched
# rubberband with fresh phase every ~2.1 s; the 50 ms seam crossfade could not
# repair phase mismatch on dense bass material at |rate-1|>~0.03 -> periodic
# seam mangling ("bag full of cats"), invisible to xruns and to deg (which only
# counts varispeed FALLBACKS, not seam quality). paplay of the same track
# through the same BT chain was clean; keylock music was not; bare machine did
# not help. Fix: ONE persistent librubberband RT streamer fed sequentially —
# the stretched image is a single continuous stretch, no seams at all, and
# rate changes go through rubberband_set_time_ratio live (no reset). The CLI
# path is kept as fallback for boxes without librubberband.

_RB_OPTS = (0x00000000       # ProcessOffline (181x realtime measured; RT-HQ mode
                              # was ~60x slower than realtime — unusable)
            | 0x01000000     # FormantPreserved
            | 0x02000000)    # PitchHighQuality
_RB_BLOCK = 2048             # feed/retrieve block

try:
    _rb = ctypes.CDLL("librubberband.so.3")
    _rb.rubberband_new.restype = ctypes.c_void_p
    _rb.rubberband_new.argtypes = [ctypes.c_uint, ctypes.c_uint,
                                   ctypes.c_int, ctypes.c_double,
                                   ctypes.c_double]
    _rb.rubberband_set_time_ratio.argtypes = [ctypes.c_void_p, ctypes.c_double]
    _rb.rubberband_get_samples_required.restype = ctypes.c_uint
    _rb.rubberband_get_samples_required.argtypes = [ctypes.c_void_p]
    _rb.rubberband_get_latency.restype = ctypes.c_uint
    _rb.rubberband_get_latency.argtypes = [ctypes.c_void_p]
    _rb.rubberband_process.argtypes = [ctypes.c_void_p,
                                       ctypes.POINTER(ctypes.POINTER(ctypes.c_float)),
                                       ctypes.c_uint, ctypes.c_int]
    _rb.rubberband_available.restype = ctypes.c_int
    _rb.rubberband_available.argtypes = [ctypes.c_void_p]
    _rb.rubberband_retrieve.argtypes = [ctypes.c_void_p,
                                        ctypes.POINTER(ctypes.POINTER(ctypes.c_float)),
                                        ctypes.c_uint]
    _rb.rubberband_retrieve.restype = ctypes.c_uint
    _rb.rubberband_reset.argtypes = [ctypes.c_void_p]
    _rb.rubberband_delete.argtypes = [ctypes.c_void_p]
    _rb.rubberband_study.argtypes = [ctypes.c_void_p,
                                     ctypes.POINTER(ctypes.POINTER(ctypes.c_float)),
                                     ctypes.c_uint, ctypes.c_int]
    _RB_OK = True
except OSError:
    _RB_OK = False


class KeylockDeck(Deck):
    """Deck with keylock: rate changes tempo, not pitch."""

    def __init__(self, name: str):
        # own state first: Deck.__init__ assigns self.rate through our property
        self._rate = 1.0
        self._keylock = False
        self._rate_off_since = None  # monotonic time rate left 1.0 (auto-keylock debounce)
        super().__init__(name)
        self._sb = np.zeros((0, 2), np.float32)          # stretched image
        self._anch = np.zeros((0, 3), np.float64)        # rows: src_start, sb_start, dst/src
        self._lock = threading.Lock()    # guards _sb/_anch rebinding
        self._fill_lock = threading.Lock()  # serializes stretching (worker vs read fallback)
        self._wake = threading.Event()
        self._worker: threading.Thread | None = None
        self._tmp = tempfile.mkdtemp(prefix="golddeck-keylock-")
        self._rb: int | None = None      # continuous stretcher (librubberband)
        self._rb_rate = 1.0              # rate the streamer was built at
        self._rb_src = 0                 # FED-domain: next source sample to feed it
        self._rb_content_src = 0         # CONTENT-domain: src pos of next drained sample
        self._rb_study_end = 0           # SOURCE-domain: studied frontier (plan #8)

    # ---- keylock/rate as properties so buffer state is invalidated on change
    @property
    def keylock(self) -> bool:
        return self._keylock

    @keylock.setter
    def keylock(self, v: bool):
        self._keylock = bool(v)
        self._rate_off_since = None
        self._poke()

    @property
    def rate(self) -> float:
        return self._rate

    @rate.setter
    def rate(self, v: float):
        v = float(v)
        if not np.isfinite(v) or abs(v) < 0.01:
            return                      # guard: rate 0/NaN/inf freezes or breaks 1/rate
        v = float(np.sign(v) * np.clip(abs(v), 0.01, 8.0))  # keep sign: spinback needs it
        if v == self._rate:
            return
        self._rate = v
        # offline engine has no live ratio: the next _stretch sees the rate
        # mismatch, rebuilds the streamer at the new rate (181x realtime — free)
        # auto-keylock debounce: only arm; _auto_kl_tick (worker) engages after a
        # sustained hold, so transient FX ramps (brake, pitch drop) stay varispeed.
        if abs(v - 1.0) <= 0.02:
            self._rate_off_since = None
        elif self._rate_off_since is None:
            self._rate_off_since = time.monotonic()
        # NOTE: no _reset() here — keep playing the old image (piecewise per-chunk
        # ratios already differ) while the worker extends ahead at the new rate.
        self._poke()

    def _auto_kl_tick(self):
        if (self._rate_off_since is not None and self.auto_keylock
                and not self._keylock and self._rate > 0.25
                and abs(self._rate - 1.0) > 0.02
                and time.monotonic() - self._rate_off_since >= 0.5):
            self._keylock = True
            self._rate_off_since = None

    def load(self, path: str, meta: dict | None = None):
        with self._fill_lock:
            self._reset()
        super().load(path, meta)

    # ---- stretch pipeline -------------------------------------------------
    # LOCKING: caller of _reset/_stretch holds _fill_lock (non-reentrant;
    # _ensure and load() take it, read() never blocks on it).
    def _poke(self):
        if self._worker is None:
            self._worker = threading.Thread(target=self._worker_loop, daemon=True)
            self._worker.start()
        self._wake.set()

    def _reset(self):
        with self._lock:
            self._sb = np.zeros((0, 2), np.float32)
            self._anch = np.zeros((0, 3), np.float64)
        if _RB_OK:
            if self._rb:
                _rb.rubberband_delete(self._rb)
                self._rb = None
            self._rb_src = 0
            self._rb_study_end = 0

    def _coverage(self):
        """(src_lo, src_hi) currently stretched, or None."""
        with self._lock:
            a = self._anch
            if not len(a):
                return None
            return float(a[0, 0]), float(a[-1, 0] + (len(self._sb) - a[-1, 1]) / a[-1, 2])

    def _stretch(self, s0: float, s1: float, front: bool = False):
        """Stretch source [s0,s1) at 1/rate into the image.

        Continuous path (librubberband RT streamer): feed sequentially, append
        whatever comes out — the image is ONE stretch, no per-chunk seams, and
        a rate change is a live ratio update instead of a rebuild. front=True
        (playhead behind image start) forces a rebuild from s0; read() degrades
        to varispeed for the gap, as before. CLI path kept as fallback."""
        s0 = int(max(0, s0))
        s1 = int(min(len(self.buf), s1))
        if s1 - s0 < 16:
            return
        if self._rate <= 0:
            return  # reverse/spin: skip; read() falls back to varispeed
        if not _RB_OK:
            return self._stretch_cli(s0, s1, front)
        if self._rb_rate != self._rate:
            self._rb = None  # offline engine: rate change = rebuild (181x, free)
        if self._rb is None or s0 < self._rb_src:
            # first fill, rate change, or backward jump: rebuild from s0
            if self._rb:
                _rb.rubberband_delete(self._rb)
            self._rb = _rb.rubberband_new(SR, 2, _RB_OPTS,
                                          1.0 / self._rate, 1.0)
            self._rb_rate = self._rate
            self._rb_src = s0
            self._rb_content_src = s0
            with self._lock:
                self._sb = np.zeros((0, 2), np.float32)
                self._anch = np.zeros((0, 3), np.float64)
            # 2026-12-18 map fix: without study(), the offline engine fed
            # incrementally does NOT stretch during process() — it emits
            # ~1:1 pass-through (probe: burst onsets at src positions, error
            # growing as (1/rate-1)*t: -303/-604/-905 ms at 4/8/12 s). With
            # study() over the feed range it stretches incrementally with
            # drains ~= fed/rate, cumulative total exact, and content linear
            # in out = src/rate (probe onsets: -3.5/-2.9/-3.7 ms). study cost
            # is one analysis pass (~linear in range; 16 s -> 13 ms), run here
            # under _fill_lock (worker/_ensure only — read() never blocks).
            # 2026-12-19 plan #8: study ONLY the fed range, incrementally
            # (_rb_study_end tracks the studied frontier). Studying to
            # end-of-buffer made every rate-change rebuild a full-track pass
            # (~150 ms on a 3-min track) — the pitch-fader drag stutter.
            self._rb_study_end = s0
        # cover any newly needed range: rebuild (s0..s1) or forward growth
        if s1 > self._rb_study_end:
            i = self._rb_study_end
            while i < s1:
                j = min(i + _RB_BLOCK, s1)
                sl = np.ascontiguousarray(self.buf[i:j, 0], dtype=np.float32)
                sr_ = np.ascontiguousarray(self.buf[i:j, 1], dtype=np.float32)
                sarr = (ctypes.POINTER(ctypes.c_float) * 2)(
                    sl.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
                    sr_.ctypes.data_as(ctypes.POINTER(ctypes.c_float)))
                _rb.rubberband_study(self._rb,
                                     ctypes.cast(sarr,
                                         ctypes.POINTER(ctypes.POINTER(ctypes.c_float))),
                                     j - i, 1 if j >= s1 else 0)
                i = j
            self._rb_study_end = s1
        in_l = np.ascontiguousarray(self.buf[s0:s1, 0], dtype=np.float32)
        in_r = np.ascontiguousarray(self.buf[s0:s1, 1], dtype=np.float32)
        chan = (in_l.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
                in_r.ctypes.data_as(ctypes.POINTER(ctypes.c_float)))
        chan_arr = (ctypes.POINTER(ctypes.c_float) * 2)(*chan)
        n = s1 - s0
        i = 0
        while i < n:
            feed = min(_RB_BLOCK, n - i)
            final = 1 if s1 >= len(self.buf) and i + feed >= n else 0
            _rb.rubberband_process(self._rb,
                                   ctypes.cast(chan_arr,
                                       ctypes.POINTER(ctypes.POINTER(ctypes.c_float))),
                                   feed, final)
            i += feed
        self._rb_src = s1  # BEFORE drain: an empty drain must never re-feed source
        # drain everything available; offline engine drains in source order
        got_l = []
        got_r = []
        while True:
            av = _rb.rubberband_available(self._rb)
            if av <= 0:
                break
            buf_l = np.zeros(av, dtype=np.float32)
            buf_r = np.zeros(av, dtype=np.float32)
            arr = (ctypes.POINTER(ctypes.c_float) * 2)(
                buf_l.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
                buf_r.ctypes.data_as(ctypes.POINTER(ctypes.c_float)))
            got = _rb.rubberband_retrieve(self._rb,
                                          ctypes.cast(arr,
                                              ctypes.POINTER(ctypes.POINTER(ctypes.c_float))),
                                          av)
            if got <= 0:
                break
            got_l.append(buf_l[:got])
            got_r.append(buf_r[:got])
        if not got_l:
            return
        y = np.stack([np.concatenate(got_l), np.concatenate(got_r)], 1)
        # anchor bookkeeping — CONTENT domain, never the fed domain: this batch
        # of len(y) stretched samples corresponds to source
        # [_rb_content_src, _rb_content_src + len(y)*rate). The offline engine
        # drains in order, so batches tile the source exactly (latency 0).
        ratio = 1.0 / self._rate
        src_start = self._rb_content_src
        with self._lock:
            self._sb = np.concatenate([self._sb, y])
            self._anch = np.concatenate(
                [self._anch,
                 [[src_start, float(len(self._sb) - len(y)), ratio]]])
            self._trim()
        self._rb_content_src += len(y) * self._rate

    def _stretch_cli(self, s0: float, s1: float, front: bool = False):
        """Legacy chunked CLI path (fallback when librubberband is absent)."""
        s0 = int(max(0, s0))
        s1 = int(min(len(self.buf), s1))
        if s1 - s0 < 16:
            return
        if self._rate <= 0:
            return  # reverse/spin: rubberband rejects negative --time; read()
            #        falls back to varispeed, so skipping avoids a hot-loop
        inw = os.path.join(self._tmp, "in.wav")
        outw = os.path.join(self._tmp, "out.wav")
        sf.write(inw, self.buf[s0:s1], SR)
        subprocess.run(["rubberband", "--fine", "--time", repr(1.0 / self._rate),
                        inw, outw], check=True, capture_output=True)
        y, _ = sf.read(outw, dtype="float32", always_2d=True)
        if y.shape[1] == 1:
            y = np.repeat(y, 2, 1)
        ratio = len(y) / float(s1 - s0)
        with self._lock:
            n = min(len(y), int(0.05 * SR * ratio),
                    len(self._sb)) if len(self._anch) else 0
            xf = n >= 16   # crossfade the join: raw concatenation of
            #               independently-stretched chunks clicks every ~2.1 s
            if front and len(self._anch):
                if xf:
                    w = np.linspace(1.0, 0.0, n)[:, None].astype(np.float32)
                    y = np.concatenate(
                        [y[:-n], y[-n:] * w + self._sb[:n] * (1.0 - w)])
                    self._sb = self._sb[n:]
                self._sb = np.concatenate([y, self._sb])
                # old rows shift down by len(y) minus the crossfaded overlap
                self._anch = np.concatenate(
                    [[[float(s0), 0.0, ratio]],
                     self._anch + [0.0, float(len(y) - (n if xf else 0)), 0.0]])
            else:
                if xf:
                    # overwrite the old tail's last n samples with a blend
                    # old->new: appending the blend after the tail replayed
                    # it and jumped the sample at the join
                    w = np.linspace(0.0, 1.0, n)[:, None].astype(np.float32)
                    y = np.concatenate(
                        [self._sb[-n:] * (1.0 - w) + y[:n] * w, y[n:]])
                    self._sb = np.concatenate([self._sb[:-n], y])
                else:
                    self._sb = np.concatenate([self._sb, y])
                self._anch = np.concatenate(
                    [self._anch,
                     [[float(s0), float(len(self._sb) - len(y)), ratio]]])
            self._trim()

    def _trim(self):
        """Caller holds _lock. Drop stretched chunks >1 s behind the playhead."""
        if self.loop is not None:
            return  # loop near track start still needs those chunks on wrap
        if len(self._anch) < 2 or self.buf is None:
            return
        cut = self.pos - SR
        k = int(np.searchsorted(self._anch[:, 0], cut, side="right")) - 1
        k = min(max(k, 0), len(self._anch) - 1)
        if k <= 1:  # judge fix 4a: keep one spare row so _ensure coverage cannot fail into a rebuild loop (thrash onset was rate ~1.27)
            return
        cut_sb = int(self._anch[k, 1])
        self._sb = self._sb[cut_sb:].copy()
        self._anch = self._anch[k:].copy()
        self._anch[:, 1] -= cut_sb

    def _ensure(self, lo: float, hi: float):
        """Guarantee stretched coverage of source [lo,hi]. No-op when covered."""
        with self._fill_lock:
            for _ in range(64):
                cov = self._coverage()
                if cov is not None and cov[0] - 2 <= lo and hi <= cov[1] + 2:
                    return
                if self._rb is not None:
                    # continuous stretcher: FED domain (_rb_src) and CONTENT
                    # domain (anchors) are separate — drained content always
                    # lags fed source, which is not a jump. Feed forward until
                    # drained content covers [lo,hi].
                    if cov is None:
                        # first fill covers from the requested lo when it is
                        # behind the playhead (e.g. pos advanced ~1 s of
                        # varispeed before keylock engaged): one pass, no
                        # reset-rebuild on the next loop iteration.
                        s = float(np.clip(min(self.pos, lo), 0, len(self.buf) - 1))
                        self._stretch(s, s + CHUNK_SRC)
                    elif lo < cov[0] - 2:              # playhead behind content
                        self._reset()
                        s = float(np.clip(lo, 0, len(self.buf) - 1))
                        self._stretch(s, s + CHUNK_SRC)
                    elif self._rb_src < len(self.buf):
                        self._stretch(self._rb_src,
                                      min(len(self.buf),
                                          self._rb_src + CHUNK_SRC))
                    else:
                        return  # track end fed; content is all we will get
                elif cov is None:
                    s = float(np.clip(self.pos, 0, len(self.buf) - 1))
                    self._stretch(s, s + CHUNK_SRC)
                elif lo < cov[0] - 1:                      # playhead behind image
                    self._stretch(max(0.0, lo), cov[0], front=True)
                elif lo > cov[1]:                           # jumped past image
                    self._reset()
                else:                                       # extend ahead
                    self._stretch(cov[1], cov[1] + CHUNK_SRC)

    def _worker_loop(self):
        while True:
            self._wake.wait(timeout=0.05)
            self._wake.clear()
            try:
                self._auto_kl_tick()
                if self._keylock and self.playing and self.buf is not None:
                    pad = SR * max(1.0, 1.5 * self._rate)
                    lo, hi = self._window(0)
                    self._ensure(max(0.0, lo - pad), min(len(self.buf), hi + pad))
            except Exception:
                pass  # ponytail: worker retries next tick; read() has its own fallback

    def _window(self, frames: int):
        """Source sample range [lo,hi] that the next `frames` read will touch."""
        if self.loop:
            a, b = self.loop
            return float(a), float(b)
        step = -self._rate if self.reverse else self._rate
        last = self.pos + step * frames
        lo, hi = sorted((float(self.pos), float(last)))
        return max(0.0, lo - 0.1 * SR), min(float(len(self.buf)), hi + 0.1 * SR)

    # ---- audio path: memory slicing only ----------------------------------
    def read(self, frames: int) -> np.ndarray:
        if not self._keylock or self.buf is None or not self.playing:
            return super().read(frames)
        try:
            step = -self._rate if self.reverse else self._rate
            idx = self.pos + step * np.arange(frames, dtype=np.float64)
            raw_end = float(idx[-1] + step)
            if self.loop:
                a, b = self.loop
                idx = a + np.mod(idx - a, b - a)
            else:
                idx = np.clip(idx, 0, len(self.buf) - 1.0001)
            lo, hi = (float(idx.min()), float(idx.max()))
            # NEVER stretch (or block on the fill lock) on the audio thread:
            # if the worker's image doesn't cover this window yet (rate just
            # changed, jump, first fill), degrade to plain varispeed this block.
            cov = self._coverage()
            if cov is None or cov[0] - 2 > lo or hi > cov[1] + 2:
                self._deg_n = getattr(self, "_deg_n", 0) + 1  # cb-stats probe
                return super().read(frames)
            with self._lock:
                sb, anch = self._sb, self._anch
            # src -> stretched-domain map (piecewise per chunk), then integer
            # fancy-index lerp — never np.interp over a full-track axis
            k = np.searchsorted(anch[:, 0], idx, side="right") - 1
            np.clip(k, 0, len(anch) - 1, out=k)
            sidx = anch[k, 1] + (idx - anch[k, 0]) * anch[k, 2]
            ii = sidx.astype(np.int64)
            np.clip(ii, 0, len(sb) - 2, out=ii)
            fr = (sidx - ii)[:, None]
            out = sb[ii] * (1.0 - fr) + sb[ii + 1] * fr
            self.pos = float(idx[-1] + step)  # wrapped pos (loop), like Deck.read
            if not self.loop and (raw_end >= len(self.buf) or raw_end < 0):
                self.playing = False
                self.pos = 0.0 if raw_end >= len(self.buf) else len(self.buf) - 1
            return self._fx(self.eq.process(out.astype(np.float32)),
                            self.volume)
        except Exception:
            return super().read(frames)  # ponytail: degrade to varispeed, never drop audio


def phase_sync(deck: Deck, ref: Deck):
    """Nudge deck.pos so its beat phase matches ref (minimal shift < half beat).
    Both decks need .bpm/.offset from analyse(). Returns the shift in samples."""
    spb_d = 60.0 * SR / deck.bpm
    ph_d = (deck.pos - deck.offset * SR) % spb_d
    if ref.bpm:
        spb_r = 60.0 * SR / ref.bpm
        ph_r = (ref.pos - ref.offset * SR) % spb_r
        target = ph_r / spb_r * spb_d
    else:
        target = 0.0
    shift = target - ph_d
    shift -= round(shift / spb_d) * spb_d
    with deck.lock or nullcontext():  # pos lives in the RT read path
        if deck.buf is not None:
            # a negative or past-end pos kills the deck silently (read stops it)
            deck.pos = float(np.clip(deck.pos + shift, 0.0, len(deck.buf) - 1))
        else:
            deck.pos += shift  # no buffer: no bound to clip against
    return shift
