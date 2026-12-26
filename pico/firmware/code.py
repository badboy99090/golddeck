# golddeck Pico 4x4 pad box — USB MIDI controller firmware (CircuitPython)
# Map contract: maps/pico4x4.json — pads 1..16 = notes 36..51, LEDs echo host,
# CC 75 = TUSS4470 ultrasonic hand distance.
# Wiring: rows GP2/3/4/5 (outputs, drive HIGH one at a time), cols GP6/7/8/9
# (inputs, pull-ups; LOW = pressed). WS2812 strip: data GP16, 16 px, VBUS power.
# TUSS4470: IN = GP10 (burst trigger), VOUT = A0/GP26 (echo envelope, ADC).
#           Transducer on OUT pins, 5V on VDD, common GND with Pico.
import time, board, digitalio, usb_midi, analogio
import adafruit_midi
from adafruit_midi.note_on import NoteOn
from adafruit_midi.note_off import NoteOff
from adafruit_midi.control_change import ControlChange

ROWS = [digitalio.DigitalInOut(getattr(board, f"GP{p}")) for p in (2, 3, 4, 5)]
COLS = [digitalio.DigitalInOut(getattr(board, f"GP{p}")) for p in (6, 7, 8, 9)]
for r in ROWS:
    r.switch_to_output(value=False)
for c in COLS:
    c.switch_to_input(pull=digitalio.Pull.UP)

midi = adafruit_midi.MIDI(midi_out=usb_midi.ports[1], midi_in=usb_midi.ports[0],
                          out_in_channel=0, in_in_channel=0)

# WS2812 optional — firmware works pads-only if the strip is absent/miswired.
leds = None
try:
    import neopixel
    leds = neopixel.NeoPixel(board.GP16, 16, brightness=0.3, auto_write=False)
except Exception:
    pass

BASE = 36            # pad i (row-major) -> note 36+i; golddeck map expects this
DEBOUNCE = 0.02      # s
COLOR_ON = (60, 0, 120)
COLOR_OFF = (0, 0, 0)

pressed = {}         # (row, col) -> monotonic time of press
down = {}            # pad index -> LED currently on

def set_led(pad, on):
    down[pad] = on
    if leds:
        leds[pad] = COLOR_ON if on else COLOR_OFF
        leds.show()

for i in range(16):
    set_led(i, False)

# --- TUSS4470 ultrasonic -> CC 75 (mapped to deck A volume in pico4x4.json) ---
# Analog VOUT variant: burst on IN, time until echo envelope crosses ADC threshold.
# Tuning knobs — set THRESH against the real part's idle noise before gig use.
TUSS_IN = digitalio.DigitalInOut(board.GP10)
TUSS_IN.switch_to_output(value=False)
TUSS_VOUT = analogio.AnalogIn(board.A0)
TUSS = {"burst_us": 400,       # burst hold (~16 cycles @ 40 kHz)
        "window_us": 12000,    # listen window; 12 ms = ~2 m max
        "thresh": 4000,        # 16-bit ADC crossing level — TUNE against noise
        "cm_lo": 5.0,          # nearest mapped distance
        "cm_hi": 100.0,        # furthest mapped distance
        "hyst": 2}             # CC steps of movement before resending

def tuss_range():
    """One ToF cycle: returns distance in cm, or None if no echo."""
    TUSS_IN.value = True
    t0 = time.monotonic_ns()
    while time.monotonic_ns() - t0 < TUSS["burst_us"] * 1000:
        pass
    TUSS_IN.value = False
    end = t0 + TUSS["window_us"] * 1000
    while time.monotonic_ns() < end:
        if TUSS_VOUT.value > TUSS["thresh"]:
            us = (time.monotonic_ns() - t0) / 1000.0
            return us * 0.01715       # 343 m/s, round trip / 2
    return None

tuss_hist = []       # last 3 readings for median filter
tuss_cc = None       # last CC value sent
tuss_tick = 0

while True:
    now = time.monotonic()
    for ri, r in enumerate(ROWS):
        r.value = True
        for ci, c in enumerate(COLS):
            key = (ri, ci)
            pad = ri * 4 + ci
            hit = not c.value                     # pull-up: LOW = pressed
            if hit and key not in pressed:
                midi.send(NoteOn(BASE + pad, 127))
                set_led(pad, True)
                pressed[key] = now
            elif not hit and key in pressed and now - pressed[key] > DEBOUNCE:
                midi.send(NoteOff(BASE + pad, 0))
                # no local LED-off: host echoes the OFF back (see receive loop)
                del pressed[key]
        r.value = False
    # host LED feedback (golddeck map "led" section) — accept NoteOn/Off any channel
    msg = midi.receive()
    if isinstance(msg, NoteOn) and msg.velocity > 0:
        n = msg.note - BASE
        if 0 <= n < 16:
            set_led(n, True)
    elif isinstance(msg, NoteOff):
        n = msg.note - BASE
        if 0 <= n < 16:
            set_led(n, False)
    # TUSS4470 ranging every 3rd loop (~10 ms blocking worst case, pads still win)
    tuss_tick += 1
    if tuss_tick % 3 == 0:
        d = tuss_range()
        tuss_hist = (tuss_hist + [d])[-3:]
        if len(tuss_hist) == 3:
            good = sorted(x for x in tuss_hist if x is not None)
            if good:
                cm = good[1] if len(good) == 3 else good[0]   # median (or lone hit)
                span = TUSS["cm_hi"] - TUSS["cm_lo"]
                v = max(0, min(127, int((cm - TUSS["cm_lo"]) / span * 127)))
                if tuss_cc is None or abs(v - tuss_cc) >= TUSS["hyst"]:
                    tuss_cc = v
                    midi.send(ControlChange(75, v))
            # no echo: hold last value, send nothing
    time.sleep(0.001)
