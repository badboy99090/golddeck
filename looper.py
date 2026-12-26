"""Beat looper — record the master mix (or mic) for N bars, loop it on-beat.

Capture runs through `parecord` on a monitor source (proven path from the
golddeck days), the WAV comes back as a numpy buffer, and playback is a
sampler deck with a full-length loop so the loop point snaps to the beat
grid of whatever is playing.

Choose source: 'master' (djone_master.monitor) or a mic source name.
"""
from __future__ import annotations
import subprocess, threading, os, tempfile
import numpy as np
import soundfile as sf
from engine import SR

MASTER_SRC = "djone_master.monitor"


class Looper:
    def __init__(self, engine):
        self.engine = engine
        self.slot = None            # sampler deck index (5) used for the loop
        self.bars = 2
        self.src = MASTER_SRC
        self._proc = None
        self.recording = False

    def _deck(self):
        return self.engine.samplers[4]      # sampler 5 = looper slot

    def capture_start(self, bars: int | None = None):
        if self.recording:
            return False
        self.bars = int(bars or self.bars)
        m = next((x for x in self.engine.decks[:2] if x.playing and x.bpm), None)
        bpm = abs(m.rate) * m.bpm if m else 120.0
        self.dur_s = self.bars * 4 * 60.0 / bpm
        self._proc = subprocess.Popen(
            ["parecord", f"--device={self.src}", "--format=float32le",
             "--rate=48000", "--channels=2", self._tmp_path()],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.recording = True
        threading.Thread(target=self._finish_after, daemon=True).start()
        return True

    def _tmp_path(self):
        self._tmp = os.path.join(tempfile.gettempdir(), "golddeck-loop.wav")
        return self._tmp

    def _finish_after(self):
        threading.Event().wait(self.dur_s + 0.05)
        self.capture_stop()

    def capture_stop(self):
        if self._proc:
            self._proc.terminate()
            self._proc.wait(timeout=5)
            self._proc = None
        self.recording = False
        return self.load_last()

    def load_last(self, path: str | None = None):
        path = path or self._tmp
        if not os.path.exists(path):
            return False
        data, sr = sf.read(path, dtype="float32", always_2d=True)
        if sr != SR:
            # cheap linear resample — loops tolerate it; upgrade: soxr
            n = int(len(data) * SR / sr)
            data = np.interp(np.linspace(0, len(data) - 1, n),
                             np.arange(len(data)), data[:, 0]).astype(np.float32)
            data = np.stack([data, data], axis=1)
        d = self._deck()
        d.buf = data
        d.pos = 0.0
        d.loop = (0, len(data))           # engine loop = (start,end) samples
        d.playing = True
        d.bpm = 0                          # looper rides, never masters
        self.slot = 5
        return True

    def loop_toggle(self):
        d = self._deck()
        d.playing = not d.playing

    def clear(self):
        d = self._deck()
        d.playing = False
        d.buf = None
        d.loop = None

    # -- mic variant -------------------------------------------------------
    def sources(self):
        out = subprocess.run(["pactl", "list", "sources", "short"],
                             capture_output=True, text=True).stdout
        return [r.split("\t")[1] for r in out.splitlines() if r.strip()]
