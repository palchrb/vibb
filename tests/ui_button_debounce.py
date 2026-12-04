#!/usr/bin/env python3
"""AM-137: a quick tap during a repaint must not leave a button "held".

Field 2026-12-03/04: "A gjør ingenting" on the speaker popup, then "prev
(B) is dead in the carousel, next (Y) works". LgpioInput samples the pins;
an edge inside the 50 ms bounce window was swallowed AND its level
remembered. The window opens when the press is first SAMPLED, not when
the finger went down — so a tap that began during a repaint (nobody
samples then) could be released <50 ms after its press was seen. That
release vanished for good, the button stayed in `down`, and every later
A or B release looked like a failed A+B combo and was swallowed.

1. the swallowed release is taken on the next sample: nothing stays down
2. with A tapped that way, B still answers (and Y)
3. a real contact bounce is still not two presses
"""
import os
import sys
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "pi"))
os.environ.setdefault("VIBB_UI_PNG", "/dev/null")

import ui  # noqa: E402

clock = {"now": 100.0, "timeline": []}


class FakeLG:
    @staticmethod
    def gpio_read(h, pin):
        lvl = 1
        for t, levels in clock["timeline"]:
            if clock["now"] >= t and pin in levels:
                lvl = levels[pin]
        return lvl


def rig():
    inp = object.__new__(ui.LgpioInput)
    inp._lg, inp._h = FakeLG, 1
    inp.queue, inp.down, inp.tainted, inp._long_sent = [], {}, set(), {}
    inp._b_gesture = inp.b_hold = inp.gesture_mode = False
    inp.wake = threading.Event()
    inp._edge_at = {n: 0.0 for n in ui.GpioInput.PINS}
    inp._level = {n: 1 for n in ui.GpioInput.PINS}
    return inp


def run(inp, times):
    got = []
    for t in times:
        clock["now"] = 100.0 + t
        got += inp.poll(0)
    return got


P = ui.GpioInput.PINS
real = time.monotonic
ui.time.monotonic = lambda: clock["now"]
ui.log = lambda m: None
try:
    # 1. A goes down during a 150 ms repaint (no samples), is first seen
    #    at t=0.15 and released at t=0.17: the release is 20 ms after the
    #    sampled press
    inp = rig()
    clock["timeline"] = [(100.02, {P["a"]: 0}), (100.17, {P["a"]: 1})]
    got = run(inp, (0.0, 0.15, 0.18, 0.23))
    assert got == ["a"], f"the tap must arrive, once: {got}"
    assert inp.down == {}, f"a button is still 'held': {inp.down}"
    print("1. a release inside the bounce window is taken on the next sample OK")

    # 2. after such a tap B is alive (it was swallowed as a failed A+B combo)
    clock["timeline"] += [(100.50, {P["b"]: 0}), (100.62, {P["b"]: 1}),
                          (100.90, {P["y"]: 0}), (101.02, {P["y"]: 1})]
    got = run(inp, (0.50, 0.55, 0.60, 0.65, 0.70, 0.90, 0.95, 1.00, 1.05))
    assert got == ["b", "y"], f"B must answer after a quick A tap: {got}"
    assert inp.down == {} and inp.tainted == set()
    print("2. B and Y both answer afterwards OK")

    # 3. bounce: down, up for 10 ms, down again, then a real release
    inp = rig()
    clock["timeline"] = [(100.00, {P["y"]: 0}), (100.01, {P["y"]: 1}),
                         (100.02, {P["y"]: 0}), (100.20, {P["y"]: 1})]
    got = run(inp, (0.0, 0.01, 0.02, 0.07, 0.12, 0.20, 0.25))
    assert got == ["y"], f"a bounce is one press: {got}"
    print("3. a contact bounce is still one press OK")
finally:
    ui.time.monotonic = real
print("\nBUTTON DEBOUNCE OK — no phantom hold after a quick tap.")
