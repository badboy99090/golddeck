"""Action registry — the ONE contract every controller speaks.

Voice (LLM), MIDI, keyboard, and the phone page all end here. Names are
stable JSON strings; args are plain numbers/strings. call() returns a short
status line suitable for chat/LED/toast feedback.
"""
from __future__ import annotations
import glob, inspect, os, re

MUSIC = os.path.expanduser("~/Music/Mixxx/library")

DECKS = {"a": 0, "b": 1, "c": 2, "d": 3}


class Actions:
    def __init__(self, engine, bank, seq, looper, mimic):
        self.engine, self.bank, self.seq = engine, bank, seq
        self.looper, self.mimic = looper, mimic
        self.library: list[str] = sorted(glob.glob(MUSIC + "/**/*.m4a", recursive=True)) \
            + sorted(glob.glob(MUSIC + "/**/*.mp3", recursive=True)) \
            + sorted(glob.glob(MUSIC + "/**/*.wav", recursive=True)) \
            + sorted(glob.glob(MUSIC + "/**/*.flac", recursive=True)) \
            + sorted(glob.glob(MUSIC + "/**/*.ogg", recursive=True))
        self._tap_times: list[float] = []

    # ---- helpers -----------------------------------------------------------
    def _deck(self, d):
        return self.engine.decks[DECKS.get(str(d).lower(), 0)]

    def _find_track(self, query: str) -> str | None:
        q = os.path.splitext(query.lower())[0]
        words = [w for w in re.findall(r"\w+", q) if not w.isdigit()]
        if not words:
            return None
        scored = []
        for p in self.library:
            b = os.path.basename(p).lower()
            hit = sum(1 for w in words if re.search(rf"\b{w}\b", b))
            if hit:
                scored.append((hit / len(words), p))
        if not scored:
            return None
        # best coverage first; tie -> shortest basename (most direct match)
        scored.sort(key=lambda t: (-t[0], len(os.path.basename(t[1]))))
        return scored[0][1]

    # ---- dispatch ----------------------------------------------------------
    def call(self, name: str, arg=None, arg2=None) -> str:
        try:
            fn = getattr(self, "do_" + name.replace(".", "_"), None)
            if fn is None:
                return f"no action: {name}"
            # bind by signature: no-arg actions (seq_start etc.) get nothing,
            # missing args fall through to defaults instead of overriding with None
            names = list(inspect.signature(fn).parameters)
            kwargs = {}
            if names and arg is not None:
                kwargs[names[0]] = arg
            if len(names) > 1 and arg2 is not None:
                kwargs[names[1]] = arg2
            return fn(**kwargs)
        except Exception as ex:            # controllers must never kill audio
            return f"{name} failed: {ex}"

    # ---- decks -------------------------------------------------------------
    def do_deck_toggle(self, d="a"):
        k = self._deck(d)
        k.playing = not k.playing
        return f"deck {d} {'playing' if k.playing else 'stopped'}"

    def do_deck_play(self, d="a"):
        self._deck(d).playing = True
        return f"deck {d} playing"

    def do_deck_stop(self, d="a"):
        self._deck(d).playing = False
        return f"deck {d} stopped"

    def do_deck_load(self, query, d="a"):
        path = query if os.path.exists(query) else self._find_track(str(query))
        if not path:
            return f"no track matches: {query}"
        from library import get, init
        meta = get(path, init()) or {}
        k = self._deck(d)
        k.load(path, meta)
        k.playing = True
        return f"deck {d}: {os.path.basename(path)}"

    def do_deck_cue_jump(self, d="a", cue=1):
        self._deck(d).hit_hotcue(int(cue))
        return f"deck {d} cue {cue}"

    def do_deck_cue_set(self, d="a", cue=1):
        k = self._deck(d)
        k.set_hotcue(int(cue), k.pos / 48000)
        return f"deck {d} cue {cue} set"

    def do_deck_loop(self, beats=1.0, d="a"):
        self._deck(d).loop_roll(float(beats))
        return f"deck {d} loop {beats} beats"

    def do_deck_loop_exit(self, d="a"):
        self._deck(d).loop_exit()
        return f"deck {d} loop off"

    def do_deck_jump(self, beats=4.0, d="a"):
        self._deck(d).jump_beats(float(beats))
        return f"deck {d} jump {beats}"

    def do_deck_repeat(self, beats=0.5, d="a"):
        """Beatmasher: momentary beat-repeat. Call again with beats=0 to exit."""
        k = self._deck(d)
        if not beats:
            k.loop_exit()
            return f"deck {d} beatmasher off"
        k.beat_repeat(float(beats))
        return f"deck {d} repeat {beats}"

    def do_deck_filter(self, v=0.0, d="a"):
        self._deck(d).fx_filter = max(-1.0, min(1.0, float(v)))
        return f"deck {d} filter {self._deck(d).fx_filter:.2f}"

    def do_deck_echo(self, v=0.0, d="a"):
        self._deck(d).fx_echo = max(0.0, min(1.0, float(v)))
        return f"deck {d} echo {self._deck(d).fx_echo:.2f}"

    def do_deck_vol(self, v=0.85, d="a"):
        self._deck(d).volume = max(0.0, min(1.0, float(v)))
        return f"deck {d} vol {self._deck(d).volume:.2f}"

    def do_deck_sync(self, d="b", ref="a"):
        e = self.engine
        r = e.match_to(self._deck(d), self._deck(ref))
        return f"deck {d} synced" if r else "sync failed (no bpm)"

    def do_deck_keylock(self, d="a"):
        k = self._deck(d)
        k.keylock = not k.keylock
        return f"deck {d} keylock {'on' if k.keylock else 'off'}"

    def do_deck_spin(self, d="a"):
        self.engine._spinback(self._deck(d), self._deck(d), 0.6)
        return f"deck {d} spinback"

    def do_xfade(self, v=0.5):
        self.engine.xf = max(0.0, min(1.0, float(v)))
        return f"xfade {self.engine.xf:.2f}"

    # ---- samples -------------------------------------------------------------
    def do_sample_play(self, pad=1):
        self.bank.trigger(int(pad))
        return f"pad {pad}"

    def do_sample_stop(self, pad=1):
        self.bank.stop(int(pad))
        return f"pad {pad} stopped"

    # ---- sequencer -----------------------------------------------------------
    def do_seq_toggle(self, lane=0, step=0):
        on = self.seq.toggle(int(lane), int(step))
        return f"seq {lane}/{step} {'on' if on else 'off'}"

    def do_seq_start(self):
        self.seq.start()
        return "seq running"

    def do_seq_stop(self):
        self.seq.stop()
        return "seq stopped"

    def do_seq_clear(self):
        self.seq.clear()
        return "seq cleared"

    def do_seq_swing(self, v=0.0):
        self.seq.swing = max(0.0, min(0.3, float(v)))
        return f"swing {self.seq.swing:.2f}"

    # ---- looper --------------------------------------------------------------
    def do_loop_record(self, bars=2):
        ok = self.looper.capture_start(int(bars) if bars else None)
        return f"recording {self.looper.bars} bars" if ok else "already recording"

    def do_loop_stop(self):
        ok = self.looper.capture_stop()
        return "loop loaded" if ok else "no capture"

    def do_loop_toggle(self):
        self.looper.loop_toggle()
        return "loop toggled"

    def do_loop_clear(self):
        self.looper.clear()
        return "loop cleared"

    # ---- mimic ---------------------------------------------------------------
    def do_mimic_record(self, secs=1.5):
        p = self.mimic.record(float(secs))
        if not p:
            return "mimic failed (no stable pitch) — try a sustained tone"
        return f"mimic patch @ {p.f0:.0f} Hz"

    def do_mimic_note(self, note=0):
        ok = self.mimic.play_note(int(note) if note else 0)
        return f"mimic note {note}" if ok else "no patch — mimic.record first"

    # ---- master --------------------------------------------------------------
    def do_master_bpm(self, v=120.0):
        for d in self.engine.decks[:2]:
            if d.meta is not None:
                d.meta["bpm"] = float(v)
        return f"master bpm {v}"

    def do_master_tap(self):
        import time
        now = time.time()
        self._tap_times = [t for t in self._tap_times if now - t < 3.0] + [now]
        if len(self._tap_times) >= 3:
            gaps = [b - a for a, b in zip(self._tap_times, self._tap_times[1:])]
            self.call("master_bpm", round(60.0 / (sum(gaps) / len(gaps)), 1))
        return f"tap ({len(self._tap_times)})"

    def do_fx_tilt(self, x=0.0, y=0.0):
        """Phone gyro → performance FX: tilt forward = filter, sideways = echo."""
        a = self._deck("b")
        a.fx_filter = max(-1.0, min(1.0, float(y) * 1.5))
        a.fx_echo = max(0.0, min(1.0, abs(float(x)) - 0.3))
        return "tilt"

    # ---- sets (AutoDJ) ------------------------------------------------------
    def do_set_load(self, path):
        """Load a set json {tracks:[{path,...}]} into the AutoDJ queue and
        start it: first track plays deck A, engine crossfades when it
        approaches its analysed mix-out point."""
        import json as _json
        from library import get, init
        with open(path) as f:
            plan = _json.load(f)
        con = init()
        queue = []
        for t in plan.get("tracks") or []:
            p = t.get("path")
            if p and os.path.exists(p):
                queue.append((p, get(p, con)))
        if not queue:
            return "set empty"
        e = self.engine
        e.autodj[:] = queue
        e.autodj_on = True
        first, meta = queue.pop(0)
        e.decks[0].load(first, meta)
        e.decks[0].playing = True
        e.decks[0].volume = 0.85
        return f"set: {len(queue)+1} tracks queued, deck A rolling"

    def do_set_stop(self):
        e = self.engine
        e.autodj_on = False
        e.autodj.clear()
        return "autodj stopped, queue cleared"

    # ---- status (voice/status pages) ----------------------------------------
    def do_status(self, _=None):
        e = self.engine
        rows = []
        for i, d in enumerate(e.decks[:2]):
            name = os.path.basename(d.track or "-")[:32]
            rows.append(f"{chr(65+i)}={'P' if d.playing else '-'} {name} "
                        f"{d.bpm:.0f}bpm pos {d.pos/48000:.0f}s")
        return " | ".join(rows)
