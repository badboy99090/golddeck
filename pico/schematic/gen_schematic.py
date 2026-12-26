#!/usr/bin/env python3
"""golddeck pad-box 4x4 + TUSS4470 ultrasonic — schematic sheets (schemdraw, IEC style).

Sheet 1: legend (flow layout). Sheet 2: schematic (absolute coords, here-corrected labels).
Sources: TI TUSS4470 datasheet SLD251A (Fig 5-1 pinout, Fig 8-1 typical application,
Table 8-1 values, Fig 7-2 IO_MODE 1 burst timing), golddeck pico/firmware-outline.md.
"""
import schemdraw
import schemdraw.elements as elm
from schemdraw.elements import Ic, IcPin

import os
OUT = os.path.dirname(os.path.abspath(__file__))
MONO = 'DejaVu Sans Mono'

# ================================================================ SHEET 1: LEGEND (flow layout)
s = schemdraw.Drawing(show=False)
s.config(fontsize=9)

s += elm.Label().label('LEGEND — golddeck pad-box + TUSS4470 (LMS-GD-001)', loc='left', fontsize=13)
s += elm.Label().at((0, -1.3)).label('A. SYMBOLS', loc='left', fontsize=11)

# symbol rows: element + its own attached label (element labels are reliable)
s += elm.ResistorIEC().at((0, -2.2)).right().label('Resistor (IEC)', loc='right', fontsize=9)
s += elm.Capacitor().at((6.5, -2.2)).right().label('Capacitor (polarised shows +)', loc='right', fontsize=9)
s += elm.Diode().at((0, -3.4)).right().label('Diode (bar = cathode)', loc='right', fontsize=9)
s += elm.Ground().at((6.8, -3.4)).label('Ground (GND)', loc='right', fontsize=8)
s += elm.Vdd().at((0, -4.6)).label('Supply rail (net name)', loc='right', fontsize=8)
s += elm.Switch().at((6.5, -4.6)).right().label('Switch (tactile, matrix cell)', loc='right', fontsize=9)
s += Ic(pins=[IcPin(name='P1', side='L'), IcPin(name='P2', side='L'),
              IcPin(name='P3', side='L')], w=1.6, size=(1.6, 2.4)).theta(0).at((0.2, -7.6)).label(
    'IC (pins named + numbered)', loc='right', fontsize=9)
s += elm.Terminal().at((6.8, -6.6)).label('Terminal (off-board stud)', loc='right', fontsize=9)

s += elm.Label().at((0, -8.6)).label(
    'Blue dash-dot box = PCB outline.  Solid dot = junction.  No dot = cross unconnected.', loc='left', fontsize=9)
s += elm.Label().at((0, -9.3)).label(
    'Same net name (e.g. +5V_VPWR) on two rail arrows = same net.  RefDes + pin numbers small, function names big.',
    loc='left', fontsize=9)

yb = -10.6
s += elm.Label().at((0, yb)).label('B. PIN NAMES', loc='left', fontsize=11)
pins = [
    ('VBUS', 'USB 5 V supply from the host computer'),
    ('3V3', 'Pico 3.3 V regulator output'),
    ('GP2..GP5 / ROW1..ROW4', 'matrix row drive outputs (scan HIGH one at a time)'),
    ('GP6..GP9 / COL1..COL4', 'matrix column inputs, internal pull-ups, LOW = pressed'),
    ('GP10 / UCLK', 'ultrasonic burst clock out (40 kHz square wave to IO2)'),
    ('GP11 / UEN', 'ultrasonic burst enable out (active LOW to IO1, IO_MODE 1)'),
    ('GP26 / A0 / UECHO', 'analog in — echo envelope from TUSS4470 VOUT'),
    ('GP16 / LED', 'WS2812 neopixel data out'),
    ('IO1 / IO2', 'TUSS4470 burst enable / burst clock inputs (IO_MODE 1, Fig 7-2)'),
    ('VOUT', 'TUSS4470 demodulated echo analog output, <= VDD + 0.3 V'),
    ('OUTA / OUTB', 'TUSS4470 internal H-bridge transducer drive outputs (Case 1)'),
    ('VDRV', 'TUSS4470 H-bridge driver supply pin (regulated, C2 reservoir)'),
    ('FLT', 'TUSS4470 logamp low-pass filter pin (C4 to GND)'),
    ('INP / INN', 'TUSS4470 positive / negative transducer receive inputs'),
    ('NCS SCLK SDI SDO', 'TUSS4470 SPI: chip select, clock, data in, data out'),
    ('VPWR', 'TUSS4470 power-stage supply, 5-36 V (here 5 V from VBUS)'),
    ('VDD', 'TUSS4470 voltage regulator input, 3.1-5.5 V'),
    ('DGND / GND / SGND', 'TUSS4470 digital / power / sensor (quiet) grounds'),
    ('DIN / DOUT', 'WS2812 strip data in / data out (chained)'),
]
for i, (name, desc) in enumerate(pins):
    s += elm.Label().at((0, yb - 0.55 * (i + 1))).label(name.ljust(24) + '= ' + desc, loc='left',
                                                        halign='left', fontsize=9, font=MONO)

yc = yb - 0.55 * (len(pins) + 2)
s += elm.Label().at((0, yc)).label('C. SEMICONDUCTORS (datasheet numbers for fault-finding)', loc='left', fontsize=11)
semi = [
    ('U1', 'RP2040 "Raspberry Pi Pico" — 3V3 out <= 300 mA; GPIO NOT 5 V tolerant;'),
    ('', 'ADC 0-3.3 V 12-bit (VOUT <= VDD+0.3 = 3.6 V worst case at VDD=3.3 V — ADC pin safe)'),
    ('U2', 'TUSS4470RTJR WQFN-20 — VPWR 5-36 V; VDD 3.1-5.5 V; VDRV >= VPWR + 0.3 V'),
    ('', 'or internal reg (levels 4.5-21 V via SPI); H-bridge Rds(on) 30 Ohm hi / 20 Ohm lo side;'),
    ('', 'echo comparator thresholds 0.37-1.59 V (VOUT_SCALE_SEL/ECHO_INT_THR_SEL);'),
    ('', 'SPI needed at boot: VDRV reg enable + IO_MODE + BURST_PULSE (fw TODO)'),
    ('D1', '1N4001 — Vf ~= 1.0-1.1 V @ 0.2-1 A (optional, TI Fig 8-1)'),
    ('U3', 'WS2812B — DIN logic 3.3 V marginal at 5 V supply; strip on VBUS 5 V'),
    ('S1..S16', 'tactile switches SPST NO (matrix cells)'),
]
for i, (ref, desc) in enumerate(semi):
    s += elm.Label().at((0, yc - 0.55 * (i + 1))).label(ref.ljust(8) + desc, loc='left',
                                                         halign='left', fontsize=9, font=MONO)

# title block (bottom-right of content)
s += elm.Rect((0, 0), (7.0, 2.6)).theta(0).at((12.5, -27.6)).fill('white')
tb = ['golddeck project',
      'Drawing: LMS-GD-001   Rev: A   Date: 2026-12-25',
      'Sheet 1 of 2: LEGEND',
      'Units: V / uF / nF / Ohm   Drawn by: Claude (AI draft)',
      'Source: TI SLD251A TUSS4470 ds.; pico/firmware-outline.md']
for i, txt in enumerate(tb):
    s += elm.Label().at((12.7, -27.35 - 0.45 * i)).label(txt, loc='left', halign='left', fontsize=9)

s.save(f'{OUT}/sheet1.svg')

# ================================================================ SHEET 2: SCHEMATIC
d = schemdraw.Drawing(show=False)
d.config(fontsize=9)


def LA(x, y, txt, fs=9, loc='left'):
    # element-attached label: text starts at (x, y) regardless of flow state
    d.add(elm.Line().at((x, y)).to((x + 0.001, y)).color('white')
          .label(txt, loc='center', halign='left', fontsize=fs, color='black'))


def R(x, y, lbl):
    d.add(elm.Vdd().at((x, y)).label(lbl, loc='right', fontsize=8))


def GND(x, y, lbl='GND'):
    d.add(elm.Ground().at((x, y)).label(lbl, loc='right', fontsize=7))


def BOX(x1, y1, x2, y2, name):
    d.add(elm.Rect((0, 0), (x2 - x1, y2 - y1)).theta(0).at((x1, y1)).fill('white').color('blue').linestyle(':'))
    LA(x1 + 0.15, y2 - 0.25, name, fs=9)


def DOT(x, y):
    d.add(elm.Dot().at((x, y)))


def SEG(x1, y1, x2, y2):
    d.add(elm.Line().at((x1, y1)).to((x2, y2)))


def pinnum(ic, nm, num, side):
    a = ic.absanchors[nm]
    off = {'L': (-0.55, 0.0), 'R': (0.55, 0.0), 'T': (0.0, 0.4), 'B': (0.0, -0.35)}[side]
    px, py = a[0] + off[0], a[1] + off[1]
    d.add(elm.Line().at((px, py)).to((px + 0.001, py)).color('white')
          .label(num, loc='center', fontsize=6, color='black'))


LA(1, 17.2, 'SCHEMATIC — golddeck pad-box 4x4 + TUSS4470 ultrasonic ranging (LMS-GD-001 Rev A)', fs=13)

# ---------------- power chain (top-left) ----------------
d += elm.Terminal().at((1.2, 14.6)).label('J1  VBUS IN\n(host USB)', loc='left')
SEG(1.2, 14.6, 2.2, 14.6)
DOT(2.2, 14.6)
SEG(2.2, 14.6, 2.2, 13.9)
R(2.2, 13.9, '+5V_VBUS')
SEG(2.2, 14.6, 2.2, 15.4)
SEG(2.2, 15.4, 2.8, 15.4)
d += elm.Diode().at((2.8, 15.4)).right().length(1.2).label('D1 1N4001 (opt.)', loc='top', fontsize=8)
d += elm.ResistorIEC().at((4.4, 15.4)).right().length(1.4).label('R1 10 Ω (opt.)', loc='top', fontsize=8)
DOT(6.2, 15.4)
R(6.2, 15.4, '+5V_VPWR')
d += elm.Capacitor().at((7.0, 15.4)).down().length(1.2).label('C1 100 nF', loc='bottom', fontsize=8)
GND(7.0, 14.2)
DOT(7.0, 15.4)
R(8.6, 15.4, '+3V3')

# ---------------- U2 TUSS4470 (body 3.8..10.2 x 3.0..11.4) ----------------
u2 = d.add(Ic(pins=[
        IcPin(name='VDD', side='T'), IcPin(name='VPWR', side='T'),
        IcPin(name='FLT', side='L'), IcPin(name='VDRV', side='L'),
        IcPin(name='INN', side='L'), IcPin(name='INP', side='L'),
        IcPin(name='OUTB', side='L'), IcPin(name='OUTA', side='L'),
        IcPin(name='VOUT', side='R'), IcPin(name='IO1', side='R'), IcPin(name='IO2', side='R'),
        IcPin(name='', side='B', anchorname='NCS'), IcPin(name='', side='B', anchorname='SCLK'),
        IcPin(name='', side='B', anchorname='SDI'), IcPin(name='', side='B', anchorname='SDO'),
        IcPin(name='', side='B', anchorname='DGND'), IcPin(name='', side='B', anchorname='GND'),
        IcPin(name='', side='B', anchorname='SGND'),
    ], w=6.4, size=(6.4, 8.4))
    .label('U2  TUSS4470RTJR  WQFN-20', loc='top', fontsize=10)
    .theta(0).at((3.8, 3.0)))
for _nm, _lbl in [('NCS', 'NCS'), ('SCLK', 'SCLK'), ('SDI', 'SDI'), ('SDO', 'SDO'),
                  ('DGND', 'DGND'), ('GND', 'GND'), ('SGND', 'SGND')]:
    _a = u2.absanchors[_nm]
    LA(_a[0], 1.6, _lbl, fs=7, loc='center')
SIDES2 = {'VDD': 'T', 'VPWR': 'T', 'FLT': 'L', 'VDRV': 'L', 'INN': 'L', 'INP': 'L',
          'OUTB': 'L', 'OUTA': 'L', 'VOUT': 'R', 'IO1': 'R', 'IO2': 'R',
          'NCS': 'B', 'SCLK': 'B', 'SDI': 'B', 'SDO': 'B', 'DGND': 'B', 'GND': 'B', 'SGND': 'B'}
for nm, num in [('VDD', '10'), ('VPWR', '20'), ('FLT', '18'), ('VDRV', '17'),
                ('INN', '11'), ('INP', '12'), ('OUTB', '16'), ('OUTA', '15'),
                ('VOUT', '9'), ('IO1', '7'), ('IO2', '8'), ('NCS', '3'), ('SCLK', '4'),
                ('SDI', '5'), ('SDO', '6'), ('DGND', '2'), ('GND', '14'), ('SGND', '13')]:
    pinnum(u2, nm, num, SIDES2[nm])

a = u2.absanchors['VDD']
SEG(a[0], a[1], a[0], 12.3)
R(a[0], 12.3, '+3V3')
a = u2.absanchors['VPWR']
SEG(a[0], a[1], a[0], 12.3)
R(a[0], 12.3, '+5V_VPWR')

for nm, lbl in [('DGND', 'DGND'), ('GND', 'GND'), ('SGND', 'SGND')]:
    a = u2.absanchors[nm]
    SEG(a[0], a[1], a[0], 2.3)
    GND(a[0], 2.3, lbl)
LA(0.2, 1.15, 'EPAD (pin 21) of U2 soldered to GND plane', fs=7)
LA(0.2, 8.7, 'XDCR1: 40 kHz piezo transducer, off-board\n(PUI Audio UTR-1440K-class or similar)', fs=7, loc='right')

# VDRV cap
a = u2.absanchors['VDRV']
SEG(a[0], a[1], 2.3, a[1])
d += elm.Capacitor(polar=True).at((2.3, a[1])).down().length(1.2).label(
    'C2 2 µF 40 V (+)', loc='left', fontsize=8)
GND(2.3, a[1] - 1.2)
DOT(2.3, a[1])

# FLT cap
a = u2.absanchors['FLT']
SEG(a[0], a[1], 2.8, a[1])
d += elm.Capacitor().at((2.8, a[1])).down().length(0.8).label(
    'C4 16 nF (calc)', loc='left', fontsize=8)
GND(2.8, a[1] - 0.8)
DOT(2.8, a[1])

# ---------------- transducer + receive network ----------------
oa, ob = u2.absanchors['OUTA'], u2.absanchors['OUTB']
inn, inp = u2.absanchors['INN'], u2.absanchors['INP']
SEG(oa[0], oa[1], 2.7, oa[1])
DOT(2.7, oa[1])
d += elm.Capacitor().at((2.7, oa[1])).down().length(0.9).label('XDCR1', loc='left', fontsize=8)
DOT(2.7, oa[1] - 0.9)
SEG(2.7, oa[1] - 0.9, 3.1, oa[1] - 0.9)
SEG(3.1, oa[1] - 0.9, 3.1, ob[1])
SEG(3.1, ob[1], ob[0], ob[1])
SEG(2.7, oa[1], 1.9, oa[1])
DOT(1.9, oa[1])
d += elm.Capacitor().at((1.9, oa[1])).down().length(1.0).label('C5 330 pF', loc='left', fontsize=8)
DOT(1.9, oa[1] - 1.0)
d += elm.ResistorIEC().at((1.9, oa[1] - 1.0)).down().length(1.2).label('R2 2 kΩ', loc='left', fontsize=8)
GND(1.9, oa[1] - 2.2)
SEG(1.9, oa[1] - 1.0, 2.9, oa[1] - 1.0)
SEG(2.9, oa[1] - 1.0, 2.9, inp[1])
SEG(2.9, inp[1], inp[0], inp[1])
SEG(inn[0], inn[1], 3.1, inn[1])
d += elm.Capacitor().at((3.1, inn[1])).down().length(1.0).label('C6 100 nF (calc)', loc='left', fontsize=8)
GND(3.1, inn[1] - 1.0)
DOT(3.1, inn[1])

# ---------------- U1 Pico (body 12.2..15.6 x 3.2..12.6) ----------------
u1 = d.add(Ic(pins=[
        IcPin(name='VBUS', side='T'), IcPin(name='3V3', side='T'),
        IcPin(name='UCLK', side='L'), IcPin(name='UEN', side='L'), IcPin(name='UECHO', side='L'),
        IcPin(name='LED', side='R'), IcPin(name='ROW4', side='R'), IcPin(name='ROW3', side='R'),
        IcPin(name='ROW2', side='R'), IcPin(name='ROW1', side='R'), IcPin(name='COL4', side='R'),
        IcPin(name='COL3', side='R'), IcPin(name='COL2', side='R'), IcPin(name='COL1', side='R'),
    ], w=3.4, size=(3.4, 9.4))
    .theta(0).at((12.2, 3.2)))
for nm, num in [('VBUS', 'VSYS'), ('3V3', '36'), ('UCLK', '34'), ('UEN', '32'), ('UECHO', '31'),
                ('LED', '21'), ('ROW4', '18'), ('ROW3', '17'), ('ROW2', '16'), ('ROW1', '15'),
                ('COL4', '14'), ('COL3', '13'), ('COL2', '12'), ('COL1', '11')]:
    pinnum(u1, nm, num, 'T' if nm in ('VBUS', '3V3') else ('L' if nm in ('UCLK', 'UEN', 'UECHO') else 'R'))

LA(12.5, 8.6, 'U1 RP2040\nRaspberry Pi Pico', fs=10, loc='right')
a = u1.absanchors['VBUS']
SEG(a[0], a[1], a[0], 12.9)
R(a[0], 12.9, '+5V_VBUS')
a = u1.absanchors['3V3']
SEG(a[0], a[1], a[0], 12.9)
R(a[0], 12.9, '+3V3')

# signal wires U2 → U1
io2, io1, vout = u2.absanchors['IO2'], u2.absanchors['IO1'], u2.absanchors['VOUT']
uc, ue, uec = u1.absanchors['UCLK'], u1.absanchors['UEN'], u1.absanchors['UECHO']
SEG(vout[0], vout[1], 11.0, vout[1])
SEG(11.0, vout[1], 11.0, uec[1])
SEG(11.0, uec[1], uec[0], uec[1])
SEG(io1[0], io1[1], 11.2, io1[1])
SEG(11.2, io1[1], 11.2, ue[1])
SEG(11.2, ue[1], ue[0], ue[1])
SEG(io2[0], io2[1], 11.4, io2[1])
SEG(11.4, io2[1], 11.4, uc[1])
SEG(11.4, uc[1], uc[0], uc[1])
LA(10.75, vout[1] + 0.2, 'echo envelope', fs=7)
LA(10.75, io1[1] + 0.2, 'burst enable', fs=7)
LA(10.75, io2[1] + 0.2, '40 kHz clock', fs=7)

# JP1 SPI header below U2 bottom pins
jp = d.add(Ic(pins=[IcPin(name='NCS', side='T'), IcPin(name='SCLK', side='T'),
                    IcPin(name='SDI', side='T'), IcPin(name='SDO', side='T')],
             w=4.6, size=(4.6, 1.0))
          .label('JP1 SPI config header (fw boot init)', loc='bottom', fontsize=8)
          .theta(0).at((5.0, 0.4)))
for nm, num in [('NCS', '1'), ('SCLK', '2'), ('SDI', '3'), ('SDO', '4')]:
    a = jp.absanchors[nm]
    LA(a[0], a[1] + 0.12, num, fs=6)
jog = {'NCS': 2.15, 'SCLK': 2.05, 'SDI': 1.95, 'SDO': 1.85}
for nm in ['NCS', 'SCLK', 'SDI', 'SDO']:
    b = u2.absanchors[nm]
    t = jp.absanchors[nm]
    SEG(b[0], b[1], b[0], jog[nm])
    DOT(b[0], b[1])
    SEG(b[0], jog[nm], t[0], jog[nm])
    SEG(t[0], jog[nm], t[0], t[1])
    DOT(t[0], jog[nm])
# ---------------- pad matrix ----------------
rows_y = [11.6, 12.4, 13.2, 14.0]
cols_x = [19.2, 20.4, 21.6, 22.8]
BOX(17.2, 11.2, 24.6, 16.6, 'PAD PANEL (box lid) — 16 tactile switches, off Pico PCB')
for i, ry in enumerate(rows_y):
    SEG(18.0, ry, 23.8, ry)
    LA(17.95, ry, f'ROW{i+1}', fs=8)
for ci, cx in enumerate(cols_x):
    SEG(cx, 16.9, cx, 15.5)
    y = 15.5
    for ri, ry in enumerate(rows_y):
        SEG(cx, y, cx, ry)
        DOT(cx, ry)
        n = ri * 4 + ci + 1
        d += elm.Switch().at((cx, ry)).up().length(0.5).label(f'S{n}', loc='left', fontsize=7)
        y = ry + 0.5
LA(18.0, 11.0, 'S1..S16 = pads 1..16 = notes 36..51 row-major (golddeck maps/pico4x4.json)', fs=7, loc='right')

stx = {'ROW1': 16.1, 'ROW2': 16.3, 'ROW3': 16.5, 'ROW4': 16.7}
for i, nm in enumerate(['ROW1', 'ROW2', 'ROW3', 'ROW4']):
    a = u1.absanchors[nm]
    DOT(a[0], a[1])
    SEG(a[0], a[1], stx[nm], a[1])
    SEG(stx[nm], a[1], stx[nm], rows_y[i])
    SEG(stx[nm], rows_y[i], 18.0, rows_y[i])
BUSY = 17.2
cstx = {'COL1': 15.2, 'COL2': 15.4, 'COL3': 15.6, 'COL4': 15.8}
for nm in ['COL1', 'COL2', 'COL3', 'COL4']:
    a = u1.absanchors[nm]
    DOT(a[0], a[1])
    SEG(a[0], a[1], cstx[nm], a[1])
    SEG(cstx[nm], a[1], cstx[nm], BUSY)
    DOT(cstx[nm], BUSY)
SEG(15.2, BUSY, 22.8, BUSY)
DOT(15.2, BUSY)
for cx in cols_x:
    DOT(cx, BUSY)
    SEG(cx, BUSY, cx, 16.9)

# ---------------- WS2812 strip ----------------
led = u1.absanchors['LED']
DOT(led[0], led[1])
SEG(led[0], led[1], 16.8, led[1])
SEG(16.8, led[1], 16.8, 1.5)
u3 = d.add(Ic(pins=[IcPin(name='DIN', side='L'), IcPin(name='VDD', side='T'),
                    IcPin(name='GND', side='B'), IcPin(name='DOUT', side='R')],
             w=1.8, size=(1.8, 1.2))
          .label('U3 WS2812B\n(1 of 16, chain)', loc='right', fontsize=8)
          .theta(0).at((17.0, 1.0)))
for nm, num, side in [('DIN', '4', 'L'), ('VDD', '1', 'T'), ('GND', '3', 'B'), ('DOUT', '2', 'R')]:
    pinnum(u3, nm, num, side)
SEG(16.8, 1.5, u3.absanchors['DIN'][0], 1.5)
a = u3.absanchors['VDD']
SEG(a[0], a[1], a[0], 2.7)
R(a[0] + 0.6, 2.7, '+5V_VBUS')
a = u3.absanchors['GND']
GND(a[0], a[1])
d += elm.Line().at((u3.absanchors['DOUT'][0], 1.5)).right().length(0.9)
LA(21.3, 1.5, '→ next pixel … x16', fs=8, loc='right')
LA(17.0, 0.4, 'off-board strip, VBUS powered', fs=7, loc='right')

BOX(11.9, 2.9, 15.9, 13.8, 'PCB: pad-box (Pico)')

notes = ('NOTES:\n'
         '1. U2 burst per IO_MODE 1 (ds Fig 7-2): UEN LOW enables burst, UCLK supplies\n'
         '    40 kHz square wave; OUTA/OUTB pulse XDCR1 (H-bridge, Case 1 direct drive).\n'
         '2. SPI init at boot required (JP1): enable VDRV regulator, IO_MODE=1,\n'
         '    BURST_PULSE=16 — firmware TODO, not yet written.\n'
         '3. C4/C6 calculated per ds Eq 3/2 @ 40 kHz; verify on bench.\n'
         '4. All grounds common; SGND = U2 quiet sensor ground.\n'
         '5. Pico ADC safe: VOUT ≤ VDD+0.3 V = 3.6 V max.\n'
         '6. Pin numbers from TI datasheet Fig 5-1 (U2) and Pico pinout (U1).\n'
         '7. U2 internal pulls: NCS/IO1/IO2 pull up to VDD, SCLK/SDI pull down\n'
         '    to GND, 80–130 kΩ (ds §6.9).')
LA(17.4, 8.6, notes, fs=7, loc='right')

d.add(elm.Rect((0, 0), (6.2, 2.4)).theta(0).at((24.4, 4.8)).fill('white'))
for txt, yy, fs in [('golddeck project', 6.9, 10),
                    ('Drawing: LMS-GD-001   Rev: A   Date: 2026-12-25', 6.45, 9),
                    ('Sheet 2 of 2: SCHEMATIC', 6.05, 9),
                    ('Units: V / µF / nF / Ω   Drawn by: Claude (AI draft)', 5.65, 9),
                    ('Source: TI SLD251A (Fig 5-1, 7-2, 8-1, T8-1)', 5.25, 8)]:
    LA(24.6, yy, txt, fs=fs, loc='right')

d.save(f'{OUT}/sheet2.svg')
print('saved')
