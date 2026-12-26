"""Mimic synth — record a sound, play it back chromatically as a synthesizer.

How: extract one stable cycle of the recording (pitch-tracked), build a
wavetable from it, then a wavetable oscillator can play ANY note at ANY
pitch while keeping the source's timbre. That is a genuine synthesizer
mimic, not a sampler loop: the patch is (waveform, pitch, envelope,
brightness) and it responds to note numbers.

Record via `parecord` (mic) — same proven capture path as the looper.
"""
from __future__ import annotations
import os, subprocess, tempfile
import numpy as np
from engine import SR


def _f0_autocorr(x: np.ndarray, lo_hz: float = 60.0, hi_hz: float = 1200.0):
    n = len(x)
    lo, hi = int(SR / hi_hz), int(SR / lo_hz)
    seg = x[: min(n, SR)] * np.hanning(min(n, SR))
    ac = np.correlate(seg, seg, "full")[n - 1 if n <= SR else SR - 1:]
    ac = ac[:hi] / (ac[0] + 1e-9)
    if lo >= len(ac):
        return None
    k = int(np.argmax(ac[lo:])) + lo
    return SR / k if ac[k] > 0.25 else None       # 0.25 floor: unpitched junk


def _one_cycle(x: np.ndarray, f0: float, table_len: int = 2048):
    """Cut one period at a zero-crossing, resample to table_len, phase-align."""
    period = SR / f0
    i0 = int(np.argmax(np.diff(np.sign(x[:len(x) - int(period)]))))
    cyc = x[i0: i0 + int(period)]
    if len(cyc) < 8:
        return None
    t = np.linspace(0, 1, table_len, endpoint=False)
    return np.interp(t, np.linspace(0, 1, len(cyc)), cyc).astype(np.float32)


class MimicPatch:
    """Wavetable synth patch mimicking a recording. render(notes) plays it."""

    def __init__(self, table: np.ndarray, f0: float, attack=0.01, release=0.15):
        self.table = table / (np.max(np.abs(table)) + 1e-9)
        self.f0 = f0
        self.attack, self.release = attack, release

    def note_hz(self, note: int) -> float:
        """note: MIDI number. 0 = play back at the recorded pitch."""
        return self.f0 * (2.0 ** ((note) / 12.0)) if note else self.f0

    def render(self, note: int, dur_s: float = 0.5, gain: float = 0.7):
        f = self.note_hz(note)
        n = int(dur_s * SR)
        t = np.arange(n) / SR
        phase = (f * t * len(self.table)) % len(self.table)
        i0 = phase.astype(int)
        i1 = (i0 + 1) % len(self.table)
        frac = phase - i0
        x = (self.table[i0] * (1 - frac) + self.table[i1] * frac)
        a = int(self.attack * SR)
        r = int(self.release * SR)
        env = np.ones(n)
        if a:
            env[:a] = np.linspace(0, 1, a)
        env[n - r:] *= np.linspace(1, 0, r)
        x *= env * gain
        return np.stack([x, x], axis=1).astype(np.float32)


class Mimic:
    """Record from mic -> MimicPatch. Kept patches: name -> (path, patch)."""

    def __init__(self, engine):
        self.engine = engine
        self.patch: MimicPatch | None = None
        self.library: dict[str, str] = {}    # name -> wav path on disk
        self.slot = 4                        # sampler deck 4 plays the mimic

    def record(self, seconds: float = 1.5, src: str | None = None):
        if src is None:
            src = next((s for s in self.sources() if "monitor" not in s
                        and "source" in s.lower() or "mic" in s.lower()),
                       self.sources()[0])
        path = os.path.join(tempfile.gettempdir(), "golddeck-mimic.wav")
        subprocess.run(["parecord", f"--device={src}", "--format=float32le",
                        "--rate=48000", "--channels=1", "--record-time",
                        str(seconds), path], check=False, capture_output=True,
                       timeout=seconds + 5)
        return self.build_from_file(path)

    def build_from_file(self, path: str, name: str | None = None):
        import soundfile as sf
        x, sr = sf.read(path, dtype="float32")
        if x.ndim > 1:
            x = x[:, 0]
        if sr != SR:
            n = int(len(x) * SR / sr)
            x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
        f0 = _f0_autocorr(x)
        if not f0:
            return None
        table = _one_cycle(x, f0)
        if table is None:
            return None
        self.patch = MimicPatch(table, f0)
        if name:
            keep = os.path.expanduser(f"~/.local/share/golddeck/mimic-{name}.wav")
            os.makedirs(os.path.dirname(keep), exist_ok=True)
            import shutil
            shutil.copy(path, keep)
            self.library[name] = keep
        return self.patch

    def play_note(self, note: int = 0, dur_s: float = 0.5):
        if not self.patch:
            return False
        d = self.engine.samplers[self.slot - 1]
        d.buf = self.patch.render(note, dur_s)
        d.pos = 0.0
        d.playing = True
        return True

    def sources(self):
        out = subprocess.run(["pactl", "list", "sources", "short"],
                             capture_output=True, text=True).stdout
        return [r.split("\t")[1] for r in out.splitlines() if r.strip()]
