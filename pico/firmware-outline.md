# Pico pad-box firmware outline

MIDI Fighter-style 4x4 tactile pad box on a Raspberry Pi Pico (RP2040).
Plugs in as USB MIDI; golddeck consumes it directly via `maps/pico4x4.json`.

## Wiring

- 16 tactile switches in a 4x4 key matrix: 4 row pins + 4 column pins on the
  Pico's GPIO. No diodes needed for this size (only one key at a time matters
  for pad performance; if you ever want full n-key rollover, add a 1N4148 per
  switch).
- Suggested pins (GP numbers): rows GP2/GP3/GP4/GP5, cols GP6/GP7/GP8/GP9.
- Rows = outputs (drive HIGH one at a time), cols = inputs with internal
  pull-ups (`Pin(p, Pin.IN, Pin.PULL_UP)`); a pressed key reads LOW.
- 3.3V logic only — the Pico is not 5V tolerant on GPIO.
- TUSS4470 ultrasonic (2026-12-25): IN = GP10, VOUT = A0/GP26. Transducer on
  the TUSS4470's OUT pins, VDD = 5V, common GND with the Pico. Firmware bursts
  IN, times until the echo envelope on A0 crosses threshold, maps 5–100 cm to
  CC 75 (deck A volume in `maps/pico4x4.json`). Tune `TUSS["thresh"]` against
  the real part's idle noise on first power-up.
- Optional WS2812 strip: data on GP16, strip 5V/GND from VBUS/GND, one pixel
  behind each pad (level-shift 3.3→5V with a 74AHCT125 if the strip misreads).

## Firmware — pick ONE stack

### Option A: CircuitPython (adafruit_midi) — easiest to iterate

```python
# code.py — 4x4 pad matrix -> USB MIDI, debounced, ~40 lines
import time, board, digitalio, usb_midi
import adafruit_midi
from adafruit_midi.note_on import NoteOn
from adafruit_midi.note_off import NoteOff

ROWS = [digitalio.DigitalInOut(getattr(board, f"GP{p}")) for p in (2, 3, 4, 5)]
COLS = [digitalio.DigitalInOut(getattr(board, f"GP{p}")) for p in (6, 7, 8, 9)]
for r in ROWS:
    r.switch_to_output(value=False)
for c in COLS:
    c.switch_to_input(pull=digitalio.Pull.UP)

midi = adafruit_midi.MIDI(midi_out=usb_midi.ports[1], out_in_channel=0)
BASE = 36                      # pads 1..16 -> notes 36..51 (golddeck map)
pressed = {}                   # (row, col) -> time pressed (debounce)
DEBOUNCE = 0.02

while True:
    now = time.monotonic()
    for ri, r in enumerate(ROWS):
        r.value = True
        for ci, c in enumerate(COLS):
            key = (ri, ci)
            hit = not c.value  # pull-up: LOW = pressed
            if hit and key not in pressed:
                midi.send(NoteOn(BASE + ri * 4 + ci, 127))
                pressed[key] = now
            elif not hit and key in pressed and now - pressed[key] > DEBOUNCE:
                midi.send(NoteOff(BASE + ri * 4 + ci, 0))
                del pressed[key]
        r.value = False
    time.sleep(0.001)
```

Add WS2812 later with `neopixel.NeoPixel(board.GP16, 16)` — set pixel i on
`NoteOn`, off on `NoteOff` (also listen on `midi.receive()` for host feedback).

### Option B: Arduino-Pico (earlephilhower core) — if you prefer C++

```cpp
#include <MIDI.h>              // MIDI.h over USB, "Adafruit TinyUSB" not needed
MIDI_CREATE_DEFAULT_INSTANCE();
const uint8_t ROWS[4] = {2, 3, 4, 5}, COLS[4] = {6, 7, 8, 9};
bool down[16]; uint32_t tDown[16];
void setup() {
  for (auto p : ROWS) pinMode(p, OUTPUT);
  for (auto p : COLS) pinMode(p, INPUT_PULLUP);
  MIDI.begin();
}
void loop() {
  for (uint8_t r = 0; r < 4; r++) {
    digitalWrite(ROWS[r], HIGH);
    for (uint8_t c = 0; c < 4; c++) {
      uint8_t i = r * 4 + c;
      bool hit = !digitalRead(COLS[c]);          // LOW = pressed
      if (hit != down[i] && millis() - tDown[i] > 20) {   // debounce 20 ms
        down[i] = hit; tDown[i] = millis();
        uint8_t n = 36 + i;
        hit ? MIDI.sendNoteOn(n, 127, 1) : MIDI.sendNoteOff(n, 0, 1);
      }
    }
    digitalWrite(ROWS[r], LOW);
  }
  delay(1);
}
```

## Flash

- CircuitPython: hold BOOTSEL while plugging in, drag `adafruit-circuitpython-
  raspberry_pi_pico-en_US-*.uf2` onto the RPI-RP2 drive, then save the sketch
  above as `code.py`. Libraries needed: `adafruit_midi` (bundle into /lib).
- Arduino-Pico: install the earlephilhower core in the Boards Manager, pick
  "Raspberry Pi Pico", Tools > USB Stack > "Pico SDK", upload (IDE puts it in
  BOOTSEL mode automatically on first upload).

## How golddeck consumes it

Plug USB into your computer — the Pico enumerates as an ALSA raw MIDI port. The
parent program auto-connects the first ALSA MIDI in port (python-rtmidi) on
startup and dispatches NoteOn/CC through `maps/pico4x4.json`. Verify with
`aconnect -l` (look for "Pico"/"CircuitPython" in the client list); if it
isn't auto-connected, `aconnect 24:0 <golddeck-client>:0` by hand once.

No golddeck-side changes needed for notes/CCs — the JSON map is the contract.

## 2026-12-25 — firmware is now BUILT

`firmware/code.py` + `firmware/lib/` in this dir; CircuitPython 9.2.4 UF2 vendored
as `../circuitpython.uf2`. Flash everything with
`../flash.sh` (run twice: UF2 step, then code.py+lib step). A live MicroPython Pico
needs no BOOTSEL button: `../flash.sh bootsel /dev/pico-9938` (stops hostmon, runs
machine.bootloader()). Restore picolcd: `../flash.sh restore` + picolcd deploy.
Contract locked by `~/golddeck/tests/test_pico_contract.py` (23/23 pytest).
