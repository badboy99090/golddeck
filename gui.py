"""golddeck GUI — one PySide6 window, everything routes through Actions.call.

Run:  python gui.py [track.json-or-none]
      python gui.py --smoke          (construct + quit after 1.5s, never audio)
No audio: env GOLDDECK_NO_AUDIO=1 (used by tests).
"""
from __future__ import annotations

import importlib
import json
import os
import sys
import threading

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QApplication, QDoubleSpinBox, QGridLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QMainWindow, QPushButton,
                               QSlider, QSpinBox, QTextEdit, QVBoxLayout, QWidget)

SR = 48000
HERE = os.path.dirname(os.path.abspath(__file__))

# Actions whose FIRST arg is the deck letter vs those that take deck second.
DECK_FIRST = {"deck_toggle", "deck_play", "deck_stop", "deck_cue_jump", "deck_cue_set",
              "deck_loop_exit", "deck_spin", "deck_sync"}
DECK_SECOND = {"deck_loop", "deck_jump", "deck_repeat", "deck_filter", "deck_echo", "deck_vol"}

LANE_COLORS = ("#d04040", "#4080d0", "#40c060")  # kick red, snare blue, hat green
LOOP_BEATS = [("1/16", 0.0625), ("1/8", 0.125), ("1/4", 0.25), ("1/2", 0.5),
              ("1", 1.0), ("2", 2.0), ("4", 4.0)]
MIMIC_NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B", "C"]

DEFAULT_KEYS = {
    "Space": {"action": "deck_toggle", "arg": "a"},
    "Z":     {"action": "deck_toggle", "arg": "a"},
    "X":     {"action": "deck_toggle", "arg": "b"},
    "Q": {"action": "deck_cue_jump", "arg": "a", "arg2": 1},
    "W": {"action": "deck_cue_jump", "arg": "a", "arg2": 2},
    "E": {"action": "deck_cue_jump", "arg": "a", "arg2": 3},
    "R": {"action": "deck_cue_jump", "arg": "a", "arg2": 4},
    "T": {"action": "deck_cue_jump", "arg": "a", "arg2": 5},
    "Y": {"action": "deck_cue_jump", "arg": "a", "arg2": 6},
    "U": {"action": "deck_cue_jump", "arg": "a", "arg2": 7},
    "I": {"action": "deck_cue_jump", "arg": "a", "arg2": 8},
    **{str(i + 1): {"action": "deck_cue_jump", "arg": "b", "arg2": i + 1} for i in range(8)},
    "A": {"action": "sample_play", "arg": 1}, "S": {"action": "sample_play", "arg": 2},
    "D": {"action": "sample_play", "arg": 3}, "F": {"action": "sample_play", "arg": 4},
    "G": {"action": "sample_play", "arg": 5}, "H": {"action": "sample_play", "arg": 6},
    "J": {"action": "sample_play", "arg": 7}, "K": {"action": "sample_play", "arg": 8},
    "Left":  {"action": "deck_jump", "arg": -4, "arg2": "a"},
    "Right": {"action": "deck_jump", "arg": 4, "arg2": "a"},
    "L":     {"action": "deck_loop", "arg": 1, "arg2": "a"},
    "O":     {"action": "deck_loop_exit", "arg": "a"},
    "V":     {"action": "seq_start"},
    "B":     {"action": "seq_stop"},
    "N":     {"action": "seq_clear"},
    "M":     {"action": "mimic_record", "arg": 1.5},
    ",":     {"action": "mimic_note", "arg": 0},
    "P":     {"action": "master_tap"},
}


def load_keymap() -> dict:
    path = os.path.join(HERE, "maps", "keys.json")
    if os.path.exists(path):
        try:
            with open(path) as f:
                return json.load(f)
        except Exception:
            pass
    return DEFAULT_KEYS


def key_args(entry: dict):
    """Map a keymap entry to Actions.call(name, arg, arg2) args, honouring 'deck'."""
    if "deck" in entry:
        deck, act = entry["deck"], entry["action"]
        if act in DECK_FIRST:
            return (deck, entry["arg"]) if "arg" in entry else (deck, None)
        if act in DECK_SECOND:
            return (entry.get("arg"), deck)
    return entry.get("arg"), entry.get("arg2")


class GoldDeck:
    """Wiring contract bundle — see module docstring of actions.py."""

    def __init__(self):
        from engine import Engine
        from samples import SampleBank
        from sequencer import Sequencer
        from looper import Looper
        from mimic import Mimic
        from actions import Actions
        self.engine = Engine(decks=4)
        self.bank = SampleBank(self.engine)
        self.seq = Sequencer(self.engine, self.bank)
        self.looper = Looper(self.engine)
        self.mimic = Mimic(self.engine)
        self.act = Actions(self.engine, self.bank, self.seq, self.looper, self.mimic)

    def start_audio(self):
        self.engine.start()


class PadButton(QPushButton):
    """Left click -> left callback (clicked signal), right click -> right callback."""

    def __init__(self, text, on_right=None, parent=None):
        super().__init__(text, parent)
        self._on_right = on_right

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.RightButton and self._on_right:
            self._on_right()
            ev.accept()
            return
        super().mousePressEvent(ev)


class MainWindow(QMainWindow):
    def __init__(self, gd: GoldDeck):
        super().__init__()
        self.app = gd
        self.keys = load_keymap()
        self.services = {"midi": "off", "phone": ":9462", "voice": "off"}
        self.hotcue_btns, self.seq_btns, self.pad_btns = {}, {}, {}
        self.deck_labels, self.deck_play_btns = {}, {}
        self.wave = {}

        self.setWindowTitle("golddeck")
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setSpacing(6)

        decks = QHBoxLayout()
        decks.addWidget(self._deck_strip("a"))
        decks.addWidget(self._deck_strip("b"))
        root.addLayout(decks)
        root.addWidget(self._mixer_row())
        root.addWidget(self._sample_pads())
        seq_row = QHBoxLayout()
        seq_row.addWidget(self._sequencer())
        side = QVBoxLayout()
        side.addWidget(self._looper())
        side.addWidget(self._mimic())
        seq_row.addLayout(side)
        root.addLayout(seq_row)

        keys_lab = QLabel("keys: " + self._keymap_text())
        keys_lab.setWordWrap(True)   # legend must not set window min-width
        root.addWidget(keys_lab)
        self._build_voice_dock()
        self._build_statusbar()

        self.poll = QTimer(self, interval=300, timeout=self._poll)
        self.poll.start()
        self.slow = QTimer(self, interval=2000, timeout=self._poll_slow)
        self.slow.start()
        self._poll_slow()

    # ---- construction helpers ---------------------------------------------
    def _deck_strip(self, letter: str) -> QGroupBox:
        box = QGroupBox(f"Deck {letter.upper()}")
        v = QVBoxLayout(box)
        v.setSpacing(3)
        info = QLabel("-")
        self.deck_labels[letter] = info
        v.addWidget(info)
        from waveform import WaveWidget
        idx = "abcd".index(letter)
        self.wave[letter] = WaveWidget(lambda i=idx: self.app.engine.decks[i])
        v.addWidget(self.wave[letter])

        row = QHBoxLayout()
        play = QPushButton("PLAY")
        self.deck_play_btns[letter] = play
        play.clicked.connect(lambda _, l=letter: self._act("deck_toggle", l))
        stop = QPushButton("STOP")
        stop.clicked.connect(lambda _, l=letter: self._act("deck_stop", l))
        row.addWidget(play), row.addWidget(stop)
        v.addLayout(row)

        cues = QHBoxLayout()
        for n in range(1, 9):
            b = PadButton(str(n), on_right=lambda l=letter, k=n: self._act("deck_cue_set", l, k))
            b.setMaximumWidth(40)
            b.clicked.connect(lambda _, l=letter, k=n: self._act("deck_cue_jump", l, k))
            cues.addWidget(b)
            self.hotcue_btns[(letter, n)] = b
        v.addLayout(cues)

        loops = QHBoxLayout()
        for text, beats in LOOP_BEATS:
            b = QPushButton(text)
            b.setMaximumWidth(44)
            b.clicked.connect(lambda _, w=beats, l=letter: self._act("deck_loop", w, l))
            loops.addWidget(b)
        jump_l = QPushButton("-4")
        jump_l.setMaximumWidth(40)
        jump_l.clicked.connect(lambda _, l=letter: self._act("deck_jump", -4, l))
        jump_r = QPushButton("+4")
        jump_r.setMaximumWidth(40)
        jump_r.clicked.connect(lambda _, l=letter: self._act("deck_jump", 4, l))
        loops.addWidget(jump_l), loops.addWidget(jump_r)
        v.addLayout(loops)

        row = QHBoxLayout()
        mash = QPushButton("BEATMASHER")
        mash.pressed.connect(lambda _, l=letter: self._act("deck_repeat", 0.5, l))
        mash.released.connect(lambda _, l=letter: self._act("deck_repeat", 0, l))
        row.addWidget(mash)
        v.addLayout(row)

        row = QHBoxLayout()
        for name, lo, hi, act in (("filter", -1.0, 1.0, "deck_filter"),
                                  ("echo", 0.0, 1.0, "deck_echo"),
                                  ("vol", 0.0, 1.0, "deck_vol")):
            row.addWidget(QLabel(name))
            s = QSlider(Qt.Orientation.Horizontal)
            s.setRange(int(lo * 100), int(hi * 100))
            s.setValue(85 if act == "deck_vol" else 0)
            s.valueChanged.connect(lambda val, a=act, l=letter: self._act(a, val / 100.0, l))
            row.addWidget(s)
        v.addLayout(row)

        row = QHBoxLayout()
        sync = QPushButton("SYNC")
        sync.clicked.connect(lambda _, l=letter: self._act("deck_sync", l, "b" if l == "a" else "a"))
        spin = QPushButton("SPIN")
        spin.clicked.connect(lambda _, l=letter: self._act("deck_spin", l))
        row.addWidget(sync), row.addWidget(spin)
        v.addLayout(row)
        return box

    def _mixer_row(self) -> QGroupBox:
        box = QGroupBox("Mixer")
        h = QHBoxLayout(box)
        h.addWidget(QLabel("xfade"))
        xf = QSlider(Qt.Orientation.Horizontal)
        xf.setRange(0, 100)
        xf.setValue(50)
        xf.valueChanged.connect(lambda val: self._act("xfade", val / 100.0))
        h.addWidget(xf, 2)
        h.addWidget(QLabel("bpm"))
        bpm = QDoubleSpinBox(decimals=1, value=120.0, minimum=60.0, maximum=200.0)
        bpm.valueChanged.connect(lambda val: self._act("master_bpm", float(val)))
        h.addWidget(bpm)
        tap = QPushButton("TAP")
        tap.clicked.connect(lambda: self._act("master_tap"))
        h.addWidget(tap)
        return box

    def _sample_pads(self) -> QGroupBox:
        box = QGroupBox("Samples")
        grid = QGridLayout(box)
        for i in range(8):
            pad = i + 1
            b = PadButton(str(pad), on_right=lambda p=pad: self._act("sample_stop", p))
            b.setMinimumHeight(34)
            b.clicked.connect(lambda _, p=pad: self._act("sample_play", p))
            self.pad_btns[pad] = b
            grid.addWidget(b, i // 4, i % 4)
        return box

    def _sequencer(self) -> QGroupBox:
        box = QGroupBox("Sequencer")
        v = QVBoxLayout(box)
        grid = QGridLayout()
        grid.setSpacing(2)
        for step in range(16):
            lab = QLabel(str(step + 1))
            lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(lab, 0, step + 1)
        for lane in range(3):
            lab = QLabel(("kick", "snare", "hat")[lane])
            grid.addWidget(lab, lane + 1, 0)
            color = LANE_COLORS[lane]
            for step in range(16):
                b = QPushButton()
                b.setCheckable(True)
                b.setFixedSize(26, 22)
                b.setStyleSheet(
                    f"QPushButton{{background:#262a33}} QPushButton:checked{{background:{color}}}")
                b.setChecked(bool(self.app.seq.pattern[lane, step]))
                b.clicked.connect(lambda _, l=lane, s=step, btn=b: self._seq_click(l, s, btn))
                self.seq_btns[(lane, step)] = b
                grid.addWidget(b, lane + 1, step + 1)
        v.addLayout(grid)
        row = QHBoxLayout()
        for text, act in (("RUN", "seq_start"), ("STOP", "seq_stop"), ("CLEAR", "seq_clear")):
            b = QPushButton(text)
            b.clicked.connect(lambda _, a=act: self._act(a))
            row.addWidget(b)
        row.addWidget(QLabel("swing"))
        sw = QSlider(Qt.Orientation.Horizontal)
        sw.setRange(0, 30)
        sw.valueChanged.connect(lambda val: self._act("seq_swing", val / 100.0))
        row.addWidget(sw)
        v.addLayout(row)
        return box

    def _seq_click(self, lane, step, btn):
        self._act("seq_toggle", lane, step)
        btn.setChecked(bool(self.app.seq.pattern[lane, step]))

    def _looper(self) -> QGroupBox:
        box = QGroupBox("Looper")
        v = QVBoxLayout(box)
        row = QHBoxLayout()
        row.addWidget(QLabel("bars"))
        self.loop_bars = QSpinBox(minimum=1, maximum=8, value=2)
        row.addWidget(self.loop_bars)
        rec = QPushButton("REC")
        rec.clicked.connect(lambda: self._act("loop_record", self.loop_bars.value()))
        stop = QPushButton("STOP")
        stop.clicked.connect(lambda: self._act("loop_stop"))
        tog = QPushButton("TOGGLE")
        tog.clicked.connect(lambda: self._act("loop_toggle"))
        clr = QPushButton("CLEAR")
        clr.clicked.connect(lambda: self._act("loop_clear"))
        for b in (rec, stop, tog, clr):
            row.addWidget(b)
        v.addLayout(row)
        self.loop_rec_label = QLabel("")
        v.addWidget(self.loop_rec_label)
        return box

    def _mimic(self) -> QGroupBox:
        box = QGroupBox("Mimic")
        v = QVBoxLayout(box)
        rec = QPushButton("REC (1.5s)")
        # mimic.record blocks ~1.5s (parecord) — keep it off the GUI thread.
        rec.clicked.connect(lambda: threading.Thread(
            target=lambda: self.app.act.call("mimic_record", 1.5), daemon=True).start())
        v.addWidget(rec)
        notes = QGridLayout()
        for i, name in enumerate(MIMIC_NOTES):
            b = QPushButton(name)
            b.setMaximumWidth(38)
            b.clicked.connect(lambda _, n=i - 12: self._act("mimic_note", n))
            notes.addWidget(b, i // 7, i % 7)
        v.addLayout(notes)
        self.mimic_label = QLabel("no patch")
        v.addWidget(self.mimic_label)
        return box

    def _build_voice_dock(self):
        dock_w = QWidget()
        v = QVBoxLayout(dock_w)
        v.setContentsMargins(2, 2, 2, 2)
        self.chat_log = QTextEdit(readOnly=True)
        self.chat_log.setMaximumHeight(90)
        v.addWidget(self.chat_log)
        self.chat_in = QLineEdit(placeholderText="type an action, e.g. deck_toggle a")
        self.chat_in.returnPressed.connect(self._chat_submit)
        v.addWidget(self.chat_in)
        # status labels live HERE, not in statusBar(): the window spans two
        # stacked displays and the Qt statusbar lands on the bezel seam —
        # invisible (found 2026-12-25 watching the midi label).
        h = QHBoxLayout()
        self.sink_label = QLabel("audio: off")
        self.xrun_label = QLabel("xruns: 0")
        self.svc_label = QLabel("midi: off | phone: :9462 | voice: off")
        for w in (self.sink_label, self.xrun_label, self.svc_label):
            w.setStyleSheet("color:#8899aa;")
            h.addWidget(w)
        h.addStretch(1)
        v.addLayout(h)
        # lean: plain bottom section, no QDockWidget spaghetti
        self.centralWidget().layout().addWidget(dock_w)

    def _build_statusbar(self):
        pass  # labels moved into the voice dock row (bezel-seam visibility fix)

    def _keymap_text(self) -> str:
        parts = []
        for k, e in self.keys.items():
            extra = f" {e['arg']}" if "arg" in e else ""
            if "arg2" in e:
                extra += f"/{e['arg2']}"
            parts.append(f"{k}={e['action']}{extra}")
        return ", ".join(parts)

    # ---- runtime -----------------------------------------------------------
    def _act(self, name, arg=None, arg2=None) -> str:
        out = self.app.act.call(name, arg, arg2)
        # no statusBar(): it sits on the bezel seam (see voice-dock comment).
        # Feedback goes to the inline svc row; _poll_slow restores it within 2s.
        self.svc_label.setText(out)
        return out

    def _chat_submit(self):
        text = self.chat_in.text().strip()
        if not text:
            return
        voice = self.app.__dict__.get("voice_mod")
        if voice is not None and hasattr(voice, "handle"):
            out = voice.handle(text)
        else:
            out = self._chat_action(text)
        self.chat_log.append(f"> {text}\n{out}")
        self.chat_in.clear()

    def _chat_action(self, text: str) -> str:
        tokens = text.split()
        if not tokens:
            return ""
        name = tokens[0].lower()
        if not hasattr(self.app.act, "do_" + name):
            return f"no action: {name}"
        args = [float(t) if "." in t else int(t) for t in tokens[1:]]
        return self._act(name, *args)

    def keyPressEvent(self, ev):
        # modifiers must be in the text or "Shift+L" can never match
        mods = ev.modifiers()
        parts = [p for p, m in (("Shift", Qt.KeyboardModifier.ShiftModifier),
                                ("Ctrl", Qt.KeyboardModifier.ControlModifier),
                                ("Alt", Qt.KeyboardModifier.AltModifier))
                 if mods & m]
        parts.append(QKeySequence(ev.key()).toString())
        text = "+".join(parts)
        entry = self.keys.get(text)
        if entry:
            arg, arg2 = key_args(entry)
            self._act(entry["action"], arg, arg2)
            ev.accept()
            return
        super().keyPressEvent(ev)

    def _poll(self):
        e = self.app.engine
        if e.autodj_on:                      # AutoDJ transitions drive off this timer
            e.tick_autodj()
        for letter, lab in self.deck_labels.items():
            d = e.decks[ord(letter.upper()) - 65]
            name = os.path.basename(d.track) if d.track else "-"
            arrow = "▶" if d.playing else "■"
            lab.setText(f"{arrow} {name}  {d.bpm:.1f} bpm  {d.pos / SR:.1f}s")
        lo = self.app.looper
        self.loop_rec_label.setText("● REC" if lo.recording else ("loop on" if lo.slot else ""))
        patch = self.app.mimic.patch
        self.mimic_label.setText(f"{patch.f0:.0f} Hz" if patch is not None else "no patch")

    def _poll_slow(self):
        # hotplug retry: MIDI ports (kbd-midi daemon, Pico) may appear after us
        if self.services.get("midi") == "off":
            m = self.app.__dict__.get("midi_mod")
            if m is not None and callable(getattr(m, "start", None)):
                self.services["midi"] = m.start(self.app)
        sink = getattr(self.app.engine, "sink", None)
        self.sink_label.setText(f"audio: {sink}" if sink else "audio: off")
        self.xrun_label.setText(f"xruns: {self.app.engine.xruns}")
        self.svc_label.setText(" | ".join(f"{k}: {v}" for k, v in self.services.items()))


def main(argv=None):
    argv = sys.argv if argv is None else argv
    smoke = "--smoke" in argv
    no_audio = smoke or os.environ.get("GOLDDECK_NO_AUDIO") == "1"
    if smoke:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication(argv)
    app.setStyleSheet("""
        QWidget { background: #15171c; color: #d8d8d8; font-size: 12px; }
        QGroupBox { border: 1px solid #33384a; border-radius: 5px; margin-top: 8px; }
        QGroupBox::title { subcontrol-origin: margin; left: 8px; }
        QPushButton { background: #262a33; border: 1px solid #3a3f4b;
                      border-radius: 4px; padding: 3px 8px; }
        QPushButton:pressed, QPushButton:checked { background: #3d5a80; }
    """)
    gd = GoldDeck()
    if not no_audio:
        gd.start_audio()
    win = MainWindow(gd)
    gd.act.services = win.services  # attach BEFORE servers start (state API reads it)
    for name in ("midi", "phone", "voice"):
        try:
            m = importlib.import_module(name)
            start = getattr(m, "start", None)
            gd.__dict__[name + "_mod"] = m
            win.services[name] = start(gd) if callable(start) else "on"
        except Exception:
            win.services[name] = "off"
    gd.act.services = win.services  # phone/state API exposes midi label
    win._poll_slow()
    win.show()
    print("keys:", win._keymap_text())
    if len(argv) > 1 and argv[1] != "--smoke":
        gd.act.call("deck_load", argv[1], "a")
    if smoke:
        QTimer.singleShot(1500, app.quit)
    app.exec()


if __name__ == "__main__":
    main()
