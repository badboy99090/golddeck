"""MIDI-in controller layer — the custom-controller port.

Connects to the first ALSA/raw MIDI in port (a Pico pad box, Midi Fighter,
any grid controller), applies a declarative map (maps/*.json), routes to
Actions, and sends basic LED feedback (note on/off) for pads whose action
has observable state.

Map format (maps/pico4x4.json — see that file for the canonical example):
  notes: {"<note#>": {"action": "...", "arg": ..., "arg2": ...}}
  cc:    {"<cc#>": {"action": "...", "arg": ..., "scale": [min, max]}}
"""
from __future__ import annotations
import json, os

MAP_DIR = os.path.join(os.path.dirname(__file__), "maps")


class MidiController:
    def __init__(self, act, map_name="pico4x4"):
        self.act = act
        self.map = self._load(map_name)
        self.in_port_name = None
        self._midi_in = None
        self._running = False

    def _load(self, name):
        for cand in (f"{name}.json", "keys.json"):
            p = os.path.join(MAP_DIR, cand)
            if os.path.exists(p):
                try:
                    with open(p) as f:
                        return json.load(f)
                except Exception:
                    return {"notes": {}, "cc": {}}
        return {"notes": {}, "cc": {}}

    # -- discovery -----------------------------------------------------------
    def ports(self):
        try:
            import rtmidi
            return list(rtmidi.MidiIn(rtmidi.API_LINUX_ALSA).get_ports())
        except Exception:
            return []

    def start(self, port_index: int = 0, port_name: str | None = None):
        if self._running:
            return False
        try:
            import rtmidi
        except ImportError:
            return False
        ports = self.ports()
        # resolve by NAME against a fresh listing — an index captured earlier
        # goes stale when devices appear/disappear (kbd-midi daemon, USB churn).
        if port_name is not None:
            real = [i for i, p in enumerate(ports) if p == port_name]
            if not real:
                return False
            port_index = real[0]
        else:
            # 2026-12-25: default pick skips ALSA's phantom "Midi Through Port-0"
            # so index 0 means a real device when one lands at any index.
            if port_index == 0 and len(ports) > 1:
                real = [i for i, p in enumerate(ports) if "Midi Through" not in p]
                if real:
                    port_index = real[0]
        if not ports:
            return False
        self._midi_in = rtmidi.MidiIn(rtmidi.API_LINUX_ALSA)
        self._midi_in.open_port(port_index)
        self.in_port_name = ports[port_index]
        self._midi_in.set_callback(self._on_msg)
        self._running = True
        return True

    def stop(self):
        self._running = False
        if self._midi_in:
            try:
                self._midi_in.close_port()
            except Exception:
                pass
            self._midi_in = None

    # -- dispatch ------------------------------------------------------------
    def _on_msg(self, event, _ignored=None):
        msg = event[0]
        if not msg:
            return
        status, d1, d2 = msg[0], msg[1] if len(msg) > 1 else 0, \
            msg[2] if len(msg) > 2 else 0
        kind = status & 0xF0
        if kind == 0x90 and d2 > 0:            # note on
            entry = self.map.get("notes", {}).get(str(d1))
            if entry:
                self.act.call(entry["action"], entry.get("arg"),
                              entry.get("arg2"))
        elif kind == 0xB0:                     # CC
            entry = self.map.get("cc", {}).get(str(d1))
            if entry:
                lo, hi = (entry.get("scale") or [0, 1])
                v = lo + (hi - lo) * (d2 / 127.0)
                # value-first: do_deck_echo(v, d) etc.; arg2 None -> fn(v) for xfade
                self.act.call(entry["action"], v, entry.get("arg"))

    # -- LED feedback (dead code 2026-12-25: never called; opens ports[0] blind.
    # TODO: map "led" sections promise unimplemented feedback.)
    def led(self, note: int, on: bool):
        try:
            import rtmidi
            out = rtmidi.MidiOut(rtmidi.API_LINUX_ALSA)
            ports = out.get_ports()
            if ports:
                out.open_port(0)
                out.send_message([0x90 if on else 0x80, note, 127 if on else 0])
        except Exception:
            pass


# ---- gui glue -----------------------------------------------------------
_ctrl = None
_ctrls: list[MidiController] = []


def start(gd):
    """Open every real MIDI in port; each port gets its map by name
    (KBMidi → kbmidi.json, anything else → pico4x4.json)."""
    global _ctrl, _ctrls
    _ctrls = []
    probe = MidiController(gd.act)
    names = []
    for port in probe.ports():
        if "Midi Through" in port:
            continue
        map_name = "kbmidi" if "KBMidi" in port else "pico4x4"
        if any(c.in_port_name == port for c in _ctrls):
            continue
        c = MidiController(gd.act, map_name)
        if c.start(port_name=port):
            _ctrls.append(c)
            if _ctrl is None:
                _ctrl = c
            names.append(f"{map_name}:{port}")
    if _ctrls:
        gd.midi_controller = _ctrl
        return "+".join(names)
    return "off"
