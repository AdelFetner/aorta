#!/usr/bin/env python3
"""The film's sound, made from nothing: a struggling heart, the burst, the rush, and a resolution.

    python3 sound.py out.wav        needs numpy
"""
import sys, wave
import numpy as np

R = 48000
CLOG_BEATS, BURST, PAGE, TITLE, END = [0.55, 1.55, 2.55, 3.55], 4.6, 10.4, 14.0, 18.0
N = int(END * R)
t = np.arange(N) / R
rng = np.random.default_rng(7)
left, right = np.zeros(N), np.zeros(N)


def put(x, at, gain=1.0, pan=0.0):
    i = int(at * R)
    n = min(len(x), N - i)
    left[i:i + n] += x[:n] * gain * np.sqrt((1 - pan) / 2) * 1.414
    right[i:i + n] += x[:n] * gain * np.sqrt((1 + pan) / 2) * 1.414


def band(n, lo, hi):
    """Noise between two frequencies, with soft edges."""
    f = np.fft.rfftfreq(n, 1 / R)
    s = np.fft.rfft(rng.standard_normal(n)) * np.exp(-(np.maximum(lo - f, 0) / (lo * 0.4)) ** 2 - (np.maximum(f - hi, 0) / (hi * 0.4)) ** 2)
    x = np.fft.irfft(s, n)
    return x / np.abs(x).max()


def thump(f0, f1, length, decay):
    u = np.arange(int(length * R)) / R
    f = f1 + (f0 - f1) * np.exp(-u * 28)
    x = np.sin(2 * np.pi * np.cumsum(f) / R) * np.exp(-u * decay) * np.minimum(u / 0.004, 1)
    return np.tanh(x * 1.8) / 0.95


def heart(at, gain):
    put(thump(95, 44, 0.45, 11), at, gain)
    put(thump(120, 56, 0.35, 15), at + 0.24, gain * 0.6)


def ramp(a, b):
    return np.clip((t - a) / (b - a), 0, 1)


def note(f, a, b, attack=0.6, release=0.8, bright=5):
    """A soft string-like tone: a few harmonics, slightly out of tune with each other."""
    env = np.clip((t - a) / attack, 0, 1) * np.clip((b + release - t) / release, 0, 1)
    out = np.zeros(N)
    for k in range(1, bright + 1):
        for d in (-0.12, 0.11):
            out += np.sin(2 * np.pi * (f * k + d * k) * t + k * d * 9) / k ** 1.7
    return out * env * env


# Before: a heart that pushes against something, and the pressure behind it.
for i, at in enumerate(CLOG_BEATS):
    heart(at, 0.42 + 0.05 * i)
press = band(N, 40, 160) * ramp(0, 4.5) ** 2 * (t < BURST) * 0.20
creak = band(N, 300, 900) * ramp(2.5, 4.55) ** 3 * (t < BURST) * 0.10 * (1 + 0.6 * np.sin(2 * np.pi * (3 + 2 * t) * t))
left += press + creak * 0.7
right += press + creak

# The burst.
put(thump(150, 34, 1.8, 2.6), BURST, 0.95)
u = np.arange(int(1.6 * R)) / R
put(band(len(u), 500, 5000) * np.exp(-u * 3.4) * np.minimum(u / 0.01, 1), BURST, 0.34)

# The rush: air on both sides, and a heart that now runs twice as fast.
calm = np.interp(t, [BURST, BURST + 0.5, PAGE - 0.1, PAGE + 0.3, TITLE, END - 0.6, END], [0, 1, 1, 0.45, 0.45, 0.0, 0])
swirl = 1 + 0.35 * np.sin(2 * np.pi * 1.0 * t)
left += band(N, 250, 2400) * calm * 0.075 * swirl
right += band(N, 250, 2400) * calm * 0.075 * (2 - swirl)
at = BURST + 0.95
while at < TITLE - 0.3:
    heart(at, 0.50)
    at += 0.725

# Harmony arrives with the flow: A minor, F, C, G, and home to A major.
A = 110.0
chords = [(BURST + 0.3, 7.6, (0, 7, 12, 15)), (7.6, PAGE, (-4, 3, 8, 12)), (PAGE, 12.2, (3, 10, 15, 19)), (12.2, TITLE, (-2, 5, 10, 14)), (TITLE, END - 1.6, (0, 7, 12, 16, 19))]
for a, b, steps in chords:
    for i, st in enumerate(steps):
        x = note(A * 2 ** (st / 12), a, b) * 0.042
        w = (i / (len(steps) - 1) - 0.5) * 0.9
        left += x * (1 - w)
        right += x * (1 + w)
# A quick arpeggio while the counter climbs and the page is up.
at, k = BURST + 0.35, 0
while at < TITLE - 0.2:
    steps = next(s for a, b, s in chords if a - 0.1 <= at < b)
    f = A * 4 * 2 ** (steps[k % len(steps)] / 12)
    u = np.arange(int(0.5 * R)) / R
    put(np.sin(2 * np.pi * f * u + 1.2 * np.exp(-u * 18) * np.sin(4 * np.pi * f * u)) * np.exp(-u * 9) * np.minimum(u / 0.003, 1), at, 0.075, 0.6 if k % 2 else -0.6)
    at += 0.725 / 4
    k += 1

# The title lands on one last calm beat, and another.
put(thump(120, 41, 2.2, 1.8), TITLE, 0.75)
heart(TITLE + 1.6, 0.42)
heart(TITLE + 2.7, 0.28)

# A small room, and a ceiling.
def room(x, seed):
    n = int(1.4 * R)
    r = np.random.default_rng(seed).standard_normal(n) * np.exp(-np.arange(n) / R * 4.5)
    size = 1 << int(np.ceil(np.log2(N + n)))
    y = np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(r, size), size)[:N]
    return x + 0.16 * y / np.abs(y).max() * np.abs(x).max()


mix = np.stack([room(left, 1), room(right, 2)], 1)
mix *= (np.clip(t / 0.02, 0, 1) * np.clip((END - t) / 0.5, 0, 1))[:, None]
mix = np.tanh(mix / np.abs(mix).max() * 1.5) * 0.86 / np.tanh(1.5)
with wave.open(sys.argv[1], "wb") as w:
    w.setnchannels(2), w.setsampwidth(2), w.setframerate(R)
    w.writeframes((mix * 32767).astype("<i2").tobytes())
