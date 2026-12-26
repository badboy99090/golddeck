#!/usr/bin/env python3
"""LMS-GD-002 — TUSS4470 2-wire transducer -> Raspberry Pi Pico -> host USB MIDI.
Sources: TI SLDS251A rev A (pinout, component values), pico/firmware/code.py."""
import schemdraw
import schemdraw.elements as elm
from schemdraw.elements import Ic, IcPin, Rect

RED, BLUE = '#cc0000', '#0055cc'
d = schemdraw.Drawing(show=False)
d.config(fontsize=10)

def wire(a, b, midx):
    d.add(elm.Line().at(a).tox(midx))
    d.add(elm.Line().toy(b))
    d.add(elm.Line().tox(b))

# ---------------- U1: TUSS4470 ----------------
ic1 = Ic(size=(9, 8.5), pins=[
    IcPin(name='INP', pin='12', side='left', slot='4/4'),
    IcPin(name='INN', pin='11', side='left', slot='3/4'),
    IcPin(name='OUTA', pin='15', side='left', slot='2/4'),
    IcPin(name='OUTB', pin='16', side='left', slot='1/4'),
    IcPin(name='IO1', pin='7', side='right', slot='7/7'),
    IcPin(name='IO2', pin='8', side='right', slot='6/7'),
    IcPin(name='NCS', pin='3', side='right', slot='5/7'),
    IcPin(name='SCLK', pin='4', side='right', slot='4/7'),
    IcPin(name='SDI', pin='5', side='right', slot='3/7'),
    IcPin(name='SDO', pin='6', side='right', slot='2/7'),
    IcPin(name='VOUT', pin='9', side='right', slot='1/7'),
    IcPin(name='VPWR', pin='20', side='top', slot='2/6'),
    IcPin(name='VDD', pin='10', side='top', slot='3/6'),
    IcPin(name='VDRV', pin='17', side='top', slot='4/6'),
    IcPin(name='FLT', pin='18', side='top', slot='5/6'),
    IcPin(name='GND', pin='14', side='bot', slot='2/5'),
    IcPin(name='SGND', pin='13', side='bot', slot='3/5'),
    IcPin(name='DGND', pin='2', side='bot', slot='4/5'),
])
u1 = d.add(ic1.anchor('center').at((8, 6)).label(
    'U1  TUSS4470', 'center', fontsize=11, ofst=(0, 0.7)))
d.add(elm.Label().at(u1.absanchors['center']).label(
    'Transformer-drive\nultrasonic AFE\nWQFN-20 (RTJ)', 'center', fontsize=9, ofst=(0, -0.7)))
a1 = u1.absanchors
x1R = a1['IO1'][0]  # right edge stub end

# ---------------- U2: Pico ----------------
ic2 = Ic(size=(8.5, 8.5), pins=[
    IcPin(name='GP10', pin='14', side='left', slot='7/7'),
    IcPin(name='GP11', pin='15', side='left', slot='6/7'),
    IcPin(name='GP17', pin='22', side='left', slot='5/7'),
    IcPin(name='GP18', pin='24', side='left', slot='4/7'),
    IcPin(name='GP19', pin='25', side='left', slot='3/7'),
    IcPin(name='GP16', pin='21', side='left', slot='2/7'),
    IcPin(name='GP26/A0', pin='31', side='left', slot='1/7'),
    IcPin(name='VBUS', pin='40', side='top', slot='2/4'),
    IcPin(name='3V3OUT', pin='36', side='top', slot='3/4'),
    IcPin(name='GND', pin='38', side='bot', slot='3/5'),
    IcPin(name='USB', pin='1', side='right', slot='1/1'),
])
u2 = d.add(ic2.anchor('center').at((a1['IO1'][0] + 11.5, a1['center'][1])).label(
    'U2  Raspberry Pi Pico', 'center', fontsize=11, ofst=(0, 0.7)))
d.add(elm.Label().at(u2.absanchors['center']).label(
    'RP2040 / CircuitPython\ngolddeck pad-box (USB MIDI)', 'center', fontsize=9, ofst=(0, -0.7)))
a2 = u2.absanchors

# ---------------- digital wires U1 -> U2 ----------------
pairs = [('IO1', 'GP10', 1.2), ('IO2', 'GP11', -1.2), ('NCS', 'GP17', 0.9),
         ('SCLK', 'GP18', -0.9), ('SDI', 'GP19', 0.45), ('SDO', 'GP16', -0.45),
         ('VOUT', 'GP26/A0', 0.0)]
for n1, n2, off in pairs:
    mid = (a1[n1][0] + a2[n2][0]) / 2 + off
    wire(a1[n1], a2[n2], mid)
d.add(elm.Label().at(((a1['IO2'][0] + a2['GP11'][0]) / 2, a1['IO2'][1] + 0.38)).label('CLK 40 kHz', fontsize=9))
d.add(elm.Label().at(((a1['NCS'][0] + a2['GP17'][0]) / 2 + 1.5, a1['NCS'][1] - 0.55)).label('SPI  100–500 kHz', fontsize=9))
d.add(elm.Label().at(((a1['VOUT'][0] + a2['GP26/A0'][0]) / 2 + 1.9, a1['VOUT'][1] - 0.45)).label('ECHO ENVELOPE 0–3.3 V', fontsize=9))

# firmware gap callout (red box around IO1/IO2 wires, margin note below)
gx1, gx2 = a1['IO1'][0] + 0.4, a2['GP10'][0] - 0.4
gy1, gy2 = a1['IO2'][1] - 0.5, a1['IO1'][1] + 0.5
d.add(Rect((gx1, gy1), (gx2, gy2), fill=False, color=RED, ls='--').at((0, 0)).theta(0))
d.add(elm.Label().at((gx2 - 0.5, gy2 + 0.35)).label('BURST_EN', fontsize=9, halign='right'))
d.add(elm.Label().at((gx1 - 0.15, gy2 + 0.3)).label('1', color=RED, fontsize=10, halign='left'))

# ---------------- analog: transducer (off-board, 2-wire) ----------------
yP, yN = a1['INP'][1], a1['INN'][1]
yA, yB = a1['OUTA'][1], a1['OUTB'][1]
xT = a1['INP'][0] - 8.0
d.add(elm.Terminal().at((xT, yA)).label('XDCR1  40 kHz piezo\n2-wire, off-board', loc='left', fontsize=9)
     .label('DRV_A', loc='right', fontsize=9))
d.add(elm.Terminal().at((xT, yB)).label('DRV_B', loc='right', fontsize=9))
d.add(elm.Line().at((xT, yA)).tox(a1['OUTA']))
d.add(elm.Line().at((xT, yB)).tox(a1['OUTB']))
d.add(elm.Line().at(a1['INP']).tox(a1['INP'][0] - 2.2))
d.add(elm.Capacitor().at((a1['INP'][0] - 2.2, yP)).tox(a1['INP'][0] - 3.4).label('CINP  330 pF 40 V', loc='top', fontsize=9))
d.add(elm.Line().at((a1['INP'][0] - 3.4, yP)).tox(a1['INP'][0] - 3.8))
d.add(elm.Line().at((a1['INP'][0] - 3.8, yP)).toy(yA))
d.add(elm.Dot().at((a1['INP'][0] - 3.8, yA)))
d.add(elm.Line().at(a1['INN']).tox(a1['INN'][0] - 1.4))
d.add(elm.Capacitor().at((a1['INN'][0] - 1.4, yN)).tox(a1['INN'][0] - 2.6).label('CINN  27 nF [calc @40 kHz]', loc='top', fontsize=9))
d.add(elm.Line().at((a1['INN'][0] - 2.6, yN)).tox(a1['INN'][0] - 3.2))
d.add(elm.Line().at((a1['INN'][0] - 3.2, yN)).toy(yB))
d.add(elm.Dot().at((a1['INN'][0] - 3.2, yB)))
d.add(Rect((xT - 1.8, yB - 1.2), (a1['INP'][0] - 4.6, yP + 1.0), fill=False, color=BLUE, ls='dashdot').at((0, 0)).theta(0).label(
    'OFF-BOARD', loc='bottom', color=BLUE, fontsize=9, ofst=(0, -0.3)))

# ---------------- power: rails above ----------------
yT1 = max(a1[p][1] for p in ('VPWR', 'VDD', 'VDRV', 'FLT'))
yT2 = max(a2[p][1] for p in ('VBUS', '3V3OUT'))
y5, y3 = yT1 + 3.6, yT1 + 5.0
xVP, xVD = a1['VPWR'][0], a1['VDD'][0]
xVB, x33 = a2['VBUS'][0], a2['3V3OUT'][0]
d.add(elm.Line().at(a2['VBUS']).toy(y5))
d.add(elm.Line().at((xVP, y5)).tox(xVB).label('+5V  VBUS (U2 pin 40)', loc='top', fontsize=9))
d.add(elm.ResistorIEC().at((xVP, y5)).toy(a1['VPWR']))
d.add(elm.Label().at((xVP + 0.35, a1['VPWR'][1] + 1.0)).label('RPWR  10 Ω', fontsize=9, halign='left'))
d.add(elm.Line().at(a2['3V3OUT']).toy(y3))
d.add(elm.Line().at((xVD, y3)).tox(x33).label('+3V3  3V3OUT (U2 pin 36)', loc='top', fontsize=9))
d.add(elm.Line().at((xVD, y3)).toy(a1['VDD']))
# decoupling
d.add(elm.Dot().at((xVP, yT1 + 2.7)))
d.add(elm.Line().at((xVP, yT1 + 2.7)).tox(xVP - 1.4))
d.add(elm.Capacitor().at((xVP - 1.4, yT1 + 2.7)).toy(yT1 + 1.5))
d.add(elm.Label().at((xVP - 1.7, yT1 + 2.1)).label('CPWR1  100 nF 50 V', fontsize=9, halign='right'))
d.add(elm.Ground().at((xVP - 1.4, yT1 + 1.5)))
d.add(elm.Dot().at((xVP, yT1 + 2.1)))
d.add(elm.Line().at((xVP, yT1 + 2.1)).tox(xVP - 2.8))
d.add(elm.Capacitor().at((xVP - 2.8, yT1 + 2.1)).toy(yT1 + 0.9))
d.add(elm.Label().at((xVP - 3.1, yT1 + 1.5)).label('CPWR2  2 µF 40 V', fontsize=9, halign='right'))
d.add(elm.Ground().at((xVP - 2.8, yT1 + 0.9)))
d.add(elm.Dot().at((xVD, yT1 + 2.3)))
d.add(elm.Line().at((xVD, yT1 + 2.3)).tox((xVD + a1['VDRV'][0]) / 2))
d.add(elm.Capacitor().at(((xVD + a1['VDRV'][0]) / 2, yT1 + 2.3)).toy(yT1 + 1.1))
d.add(elm.Label().at((xVD - 0.25, yT1 + 1.8)).label('CVDD  10 nF >5 V', fontsize=9, halign='right'))
d.add(elm.Ground().at(((xVD + a1['VDRV'][0]) / 2, yT1 + 1.1)))
# VDRV cap
xVR = a1['VDRV'][0]
d.add(elm.Line().at(a1['VDRV']).toy(yT1 + 1.5))
d.add(elm.Line().at((xVR, yT1 + 1.5)).tox(x1R + 1.5))
d.add(elm.Capacitor().at((x1R + 1.5, yT1 + 1.5)).toy(yT1 + 0.3).label('CDRV  1 µF [?]', loc='right', fontsize=9, ofst=(0.35, 0.3)))
d.add(elm.Ground().at((x1R + 1.5, yT1 + 0.3)))
# FLT cap
d.add(elm.Line().at(a1['FLT']).toy(yT1 + 0.8))
d.add(elm.Line().at((a1['FLT'][0], yT1 + 0.8)).tox(x1R + 3.2))
d.add(elm.Capacitor().at((x1R + 3.2, yT1 + 0.8)).toy(yT1 - 0.4).label('CFLT  15 nF 5 V', loc='right', fontsize=9, ofst=(0.35, 0.2)))
d.add(elm.Ground().at((x1R + 3.2, yT1 - 0.4)))

# ---------------- grounds ----------------
d.add(elm.Ground().at(a1['GND']).label('GND', loc='bot', fontsize=9, ofst=(0, -0.15)))
d.add(elm.Ground().at(a1['SGND']).label('SGND', loc='bot', fontsize=9, ofst=(0, -0.15)))
d.add(elm.Ground().at(a1['DGND']).label('DGND', loc='bot', fontsize=9, ofst=(0, -0.15)))
d.add(elm.Ground().at(a2['GND']).label('GND', loc='bot', fontsize=9, ofst=(0, -0.15)))
yB1 = min(a1[p][1] for p in ('GND', 'SGND', 'DGND'))
d.add(elm.Label().at((a1['center'][0], yB1 - 1.2)).label(
    'All grounds common. Star point at U2 GND (pin 38); ferrite bead optional per TI §10.', fontsize=9))

# ---------------- host box ----------------
xH = a2['USB'][0] + 5.5
yH = a2['USB'][1]
d.add(elm.Line().at(a2['USB']).tox(xH - 0.7).label('USB cable', loc='top', fontsize=9))
d.add(Rect((xH - 0.7, yH - 1.3), (xH + 4.5, yH + 1.5), fill=False, color=BLUE, ls='dashdot').at((0, 0)).theta(0).label(
    'HOST: this computer\nUSB-MIDI host\ngolddeck deck_vol (CC 75)', loc='center', color=BLUE, fontsize=9))

# ---------------- PCB outlines ----------------
m = 1.0
d.add(Rect((a1['INP'][0] - 3.4, yB1 - m), (x1R + 3.6, yT1 + 2.4), fill=False, color=BLUE, ls='dashdot').at((0, 0)).theta(0).label(
    'PCB: TUSS4470 MODULE', loc='top', color=BLUE, fontsize=9, ofst=(-7.0, 0.3)))
d.add(Rect((a2['GP10'][0] - m, a2['GND'][1] - m), (a2['USB'][0] + m, yT2 + m), fill=False, color=BLUE, ls='dashdot').at((0, 0)).theta(0).label(
    'PCB: RASPBERRY PI PICO', loc='top', color=BLUE, fontsize=9, ofst=(0, 0.25)))

# ---------------- LEGEND PANELS ----------------
yL = yB1 - 2.6
d.add(elm.Label().at((0.5, yL + 0.45)).label(
    'NOTE 1 (red box): FIRMWARE GAP — code.py today bursts GP10 only. Needed: GP11 = 40 kHz PWM clock to IO2,\n'
    'SPI init at boot (IO_MODE=1, BURST_PULSE 8–16). See code.py line 52. Wiring above is the required target.',
    color=RED, fontsize=8.5, halign='left'))
d.add(elm.Label().at((0.5, yL)).label('A — SYMBOLS', fontsize=10, halign='left'))
d.add(elm.ResistorIEC().at((0.8, yL - 0.9)).right().length(1.6).label('resistor (IEC)', loc='right', fontsize=8.5))
d.add(elm.Capacitor().at((0.8, yL - 1.9)).right().length(1.6).label('capacitor', loc='right', fontsize=8.5))
d.add(elm.Terminal().at((6.0, yL - 0.9)).label('terminal (off-board)', loc='right', fontsize=8.5))
d.add(elm.Ground().at((6.0, yL - 2.2)).label('ground', loc='right', fontsize=8.5))
d.add(Ic(size=(1.6, 1.2), pins=[IcPin(name='A', pin='1', side='left'), IcPin(name='Y', pin='2', side='right')]).at((10.5, yL - 1.3)))
d.add(elm.Label().at((10.5, yL - 0.15)).label('IC — named + numbered pins', fontsize=8.5, halign='left'))
d.add(Rect((14.5, yL - 2.0), (17.0, yL - 0.8), fill=False, color=BLUE, ls='dashdot').at((0, 0)).theta(0))
d.add(elm.Label().at((14.5, yL - 0.25)).label('PCB / off-board outline (blue dash-dot)', fontsize=8.5, halign='left'))
d.add(elm.Line().at((19.5, yL - 1.4)).tox(22.0))
d.add(elm.Dot().at((20.8, yL - 1.4)))
d.add(elm.Label().at((19.5, yL - 0.25)).label('dot = junction; cross w/o dot = no join', fontsize=8.5, halign='left'))

yBp = yL - 3.2
d.add(elm.Label().at((0.5, yBp)).label('B — PIN NAMES', fontsize=10, halign='left'))
d.add(elm.Label().at((0.5, yBp - 1.7)).label(
    'VPWR = driver supply in (5–36 V)    VDD = AFE supply in (3.1–5.5 V, here 3.3 V)\n'
    'VDRV = H-bridge drive supply (cap to GND)    FLT = logamp low-pass filter cap\n'
    'IO1 = burst enable in    IO2 = burst clock in (40 kHz)    VOUT = echo envelope out\n'
    'NCS/SCLK/SDI/SDO = SPI config bus    OUTA/OUTB = transducer drive (H-bridge)\n'
    'INP/INN = echo receive in    SGND = quiet sensor gnd    DGND = digital gnd\n'
    'GP10/GP11/GP16–19/GP26 = Pico GPIO (3.3 V logic)', fontsize=8.5, halign='left'))

d.add(elm.Label().at((11.0, yBp)).label('C — SEMICONDUCTORS', fontsize=10, halign='left'))
d.add(elm.Label().at((11.0, yBp - 1.2)).label(
    'U1  TUSS4470 (TI SLDS251A): VPWR 5–36 V, VDD 3.1–5.5 V,\n'
    '        IO thresholds VIH 0.7×VDD / VIL 0.3×VDD, burst 40 kHz–1 MHz\n'
    'U2  RP2040 (Pico): GPIO 3.3 V, ADC GP26 12-bit; VBUS = USB 5 V\n'
    'OUT3 (pin 1) not used. Optional D1 1N4001 on VPWR omitted (bench USB supply).', fontsize=8.5, halign='left'))

# ---------------- title block ----------------
yTb = yBp - 4.4
d.add(Rect((0.5, yTb - 1.9), (17.0, yTb), fill=False).at((0, 0)).theta(0).label(
    'GOLDDECK   DWG: LMS-GD-002  SHT 1/1   REV A   2026-12-25\n'
    'TITLE: TUSS4470 2-wire ultrasonic -> Pico -> host USB MIDI (golddeck CC 75)\n'
    'UNITS: V / Ω / F / Hz      DRAWN: Claude (AI draft)\n'
    'SOURCES: TI SLDS251A rev A; ~/golddeck/pico/firmware/code.py; maps/pico4x4.json',
    loc='center', fontsize=8.5))

import os
_HERE = os.path.dirname(os.path.abspath(__file__))
d.save(os.path.join(_HERE, 'LMS-GD-002.svg'))
print('saved')
