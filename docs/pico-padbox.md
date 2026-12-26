# Pico pad-box — parts list and build

The hardware pad box for golddeck controllerism: a MIDI Fighter-style 4x4 pad
grid sending USB MIDI straight into golddeck's action map (`maps/pico4x4.json`).
Firmware plan: `../pico/firmware-outline.md`.

## Parts (all brand-new, per house rule)

| Part | Qty | Notes | ~AUD |
|---|---|---|---|
| Raspberry Pi Pico H | 1 | RP2040, USB Micro, soldered headers | $9 |
| Tactile switches 12x12mm | 16 | e.g. Adafruit/Altronics/Jaycar momentary, 4-pin | $10 |
| WS2812B strip, 16 LED (144/m cut) or 16-pixels | 1 | optional, pad lighting | $12 |
| 74AHCT125 level shifter | 1 | optional, 3.3V->5V for WS2812 data | $2 |
| Project box ~100x80x30mm | 1 | printed or ABS from Jaycar | $8 |
| Protoboard / perfboard | 1 | or 3D-print a switch grid plate | $5 |
| Dupont wires, heatshrink, standoffs | — | junk-bin assumed | $5 |
| **Total** | | **with LEDs** | **~$51** |
| | | **pads only** | **~$32** |

Suppliers: Jaycar, Altronics, Core Electronics, PiAustralia — all stock these
new; avoid eBay refurb boards entirely.

## Build steps

1. Print or drill a 4x4 grid plate, 12mm holes at 20mm pitch; snap the
   switches in.
2. Wire the matrix: common a row bus per switch row, a column bus per column
   (4 rows + 4 cols = 8 wires to the Pico). Pin map in the firmware outline:
   rows GP2-5, cols GP6-9.
3. (Optional) stick the WS2812 strip behind the pads, data in on GP16 through
   the AHCT125, power from VBUS (16 LEDs ≈ 300 mA max, USB is fine).
4. Mount the Pico, close the box, done — no external power needed, it runs on
   USB bus power.

## Test procedure

1. Plug USB into your computer.
2. `aconnect -l` — the Pico appears as a client (look for "Pico" or
   "CircuitPython"). If golddeck is already running it should be auto-connected
   to it; otherwise connect manually once: `aconnect <pico-client>:0 <golddeck>:0`.
3. Load a track, press pad 1 — deck A jumps to hotcue 1 (note 36 in
   `maps/pico4x4.json`). Press pads in row 3 — sample pads fire.
4. If a pad reads reversed (fires on release), that column's pull-up is
   missing — check the firmware pin init.

That's the whole induction: plug in, `aconnect -l` shows it, press pad,
golddeck acts.
