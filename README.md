# golddeck

A DJ program with its own audio engine — decks, mixer, samplers, AutoDJ, looper,
keylock — plus the DIY MIDI pad-box hardware it was built for.

## The problem

Mixxx is great but heavy; commercial DJ software is subscription-locked and
closed. golddeck is a readable, hackable DJ engine in Python you can actually
modify: one DSP engine, no external DJ framework, no MIDI bridge daemon, no
start-order ceremony.

## Features

- **Own DSP core** — sounddevice callback at 48 kHz, numpy block processing,
  scipy biquad EQ, equal-power crossfader, varispeed (vinyl-style pitch),
  soft-clip master limiter.
- Decks, mixer, samplers, **AutoDJ**, **looper**, **keylock**.
- **Keylock** — time-stretch independent of pitch.
- **Map-based MIDI** — any controller works by editing a JSON map
  (`maps/*.json`). Ships with maps for a 4x4 pad grid, a keyboard, and phone.
- **Pico pad-box firmware** — CircuitPython firmware for a Raspberry Pi Pico
  4x4 pad controller (see `pico/`), plus the TUSS4470 ultrasonic pad variant
  (LMS-GD-002 schematic pack in `docs/`).

## Install

```bash
pip install numpy scipy sounddevice python-rtmidi   # rtmidi for MIDI controllers
python engine.py          # or run gui.py for the interface
```

Linux + PipeWire/PulseAudio out of the box. Any class-compliant USB MIDI
controller: copy a map from `maps/`, edit CC/note numbers, done.

## Hardware

The `pico/` folder has everything to build the companion pad box: firmware
(`code.py`), build guide (`docs/pico-padbox.md`, ~$51 AUD in parts), and the
schematic generator for the pad PCB. Kits and boards may be available — see
the Funding section.

## Licence

MIT — see [LICENSE](LICENSE).

## Supporting this project

golddeck is free and open source. If it earns its keep at your gigs:

- [GitHub Sponsors](https://github.com/sponsors/badboy99090) — monthly or one-off
- Hardware kits (pad-box PCB + parts list, assembled option) — via Tindie, linked here when live
- Paid integration help (map your controller, wire it into your rig) — open a discussion first

All sponsorship goes back into hardware for testing and more controller maps.
