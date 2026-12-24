"""Answers to questions that are hard to read from a raw waveform: when something happened, whether the level or pitch
changed, how noisy it is. Pure functions: arrays in, typed results out. Thresholds are stated in the answers."""
from __future__ import annotations

import itertools

import numpy as np
from scipy import signal as sps

from app.schemas.dsp import ChannelInsights, QuickAnswer, Series

_MAX_POINTS = 600
_MAX_EVENTS = 10


def _g(v: float) -> str:
    return f"{v:.4g}"


def _series(x, y, xl: str, yl: str) -> Series:
    return Series(x=np.asarray(x, float).tolist(), y=np.asarray(y, float).tolist(), x_label=xl, y_label=yl)


def _windows(x: np.ndarray, n: int) -> list[np.ndarray]:
    return np.array_split(np.arange(len(x)), min(n, max(1, len(x) // 4)))


def _events(x: np.ndarray) -> list[int]:
    """Indices of sudden events: robust z-score over 4 (same rule as the outlier count), neighbours merged, largest kept."""
    med = np.median(x)
    mad = np.median(np.abs(x - med))
    if mad <= 0:
        return []
    hits = np.flatnonzero(np.abs(0.6745 * (x - med) / mad) > 4)
    if not hits.size:
        return []
    gap = max(2, len(x) // 500)
    groups = np.split(hits, np.flatnonzero(np.diff(hits) > gap) + 1)
    return [int(g[np.argmax(np.abs(x[g] - med))]) for g in groups]


def _level_change(x: np.ndarray) -> tuple[int, float, float] | None:
    """Best split of the windowed level into two segments; reported only if the two levels differ by 25% or more."""
    wins = _windows(x, 100)
    if len(wins) < 10:
        return None
    ac = x - np.mean(x)
    rms = np.array([np.median(np.abs(ac[w])) for w in wins])  # median is not moved by a few spikes
    cost = [np.sum((rms[:i] - rms[:i].mean()) ** 2) + np.sum((rms[i:] - rms[i:].mean()) ** 2) for i in range(5, len(rms) - 4)]
    i = int(np.argmin(cost)) + 5
    before, after = float(rms[:i].mean()), float(rms[i:].mean())
    if max(before, after) <= 0 or max(before, after) < 1.25 * max(min(before, after), 1e-12):
        return None
    start = int(wins[i][0])
    b = float(np.sqrt(np.mean(ac[:start] ** 2)))
    a = float(np.sqrt(np.mean(ac[start:] ** 2)))
    return start, b, a


def channel_insights(name: str, x: np.ndarray, fs: float | None) -> ChannelInsights:
    x = np.asarray(x, float)
    n = len(x)
    at = (lambda i: i / fs) if fs else float
    when = (lambda i: f"{_g(at(i))} s") if fs else (lambda i: f"sample {i}")
    xl = "Time (s)" if fs else "Sample number"
    answers: list[QuickAnswer] = []
    add = lambda q, a, s: answers.append(QuickAnswer(question=q, answer=a, status=s))

    spectrum = None
    if fs and n >= 64:
        f, p = sps.welch(x, fs=fs, nperseg=min(n, 4096), detrend="constant")
        if p.sum() > 0:
            spectrum = (f, p)

    # main frequency, harmonics, noise
    tones: list[float] = []
    if spectrum:
        f, p = spectrum
        idx, _ = sps.find_peaks(p, height=20 * np.median(p))
        idx = idx[np.argsort(p[idx])[::-1]][:5]
        df = f[1] - f[0]
        # refine each peak between bins with a parabola through the log power
        for i in idx:
            a, b, c = np.log(p[i - 1: i + 2] + 1e-300)
            d = 0.5 * (a - c) / (a - 2 * b + c) if a - 2 * b + c else 0.0
            tones.append(float(f[i] + d * df))
        if tones:
            add("What is the main frequency?", f"About {_g(tones[0])} Hz.", "clear")
            base = min(tones)
            multiples = [t for t in tones if t != base and abs(t / base - round(t / base)) * base <= df and round(t / base) >= 2]
            if len(tones) > 1:
                others = ", ".join(_g(t) for t in sorted(tones) if t != base)
                if multiples:
                    add("Are the tones related?", f"{', '.join(_g(t) for t in sorted(multiples))} Hz are whole multiples (harmonics) of {_g(base)} Hz.", "found")
                else:
                    add("Are the tones related?", f"No. {others} Hz are not whole multiples of {_g(base)} Hz.", "clear")
            near = np.zeros(len(p), bool)
            for i in idx:
                near[max(0, i - 3): i + 4] = True
            noise = float(p[~near].sum())
            if noise > 0:
                db = 10 * np.log10(p[near].sum() / noise)
                verdict = "the tones are much stronger than the noise" if db > 10 else "noise and tones are comparable" if db > 0 else "noise is stronger than the tones"
                add("How noisy is it?", f"Tones are {db:.1f} dB above everything else: {verdict}.", "clear" if db > 10 else "found")
        else:
            add("What is the main frequency?", "No single frequency stands out (no peak reaches 20 times the typical level).", "clear")
    else:
        add("What is the main frequency?", "Unknown: the file has no sampling rate." if not fs else "Unknown: the recording is too short.", "unknown")

    ev = _events(x)
    if ev:
        top = sorted(sorted(ev, key=lambda i: -abs(x[i] - np.median(x)))[:_MAX_EVENTS])
        more = f" The {len(top)} largest are listed." if len(ev) > len(top) else ""
        add("When do sudden spikes happen?", f"{len(ev)} sudden event(s), at {', '.join(when(i) for i in top)}.{more}", "found")
    else:
        top = []
        add("When do sudden spikes happen?", "No sudden spikes: no sample is more than 4 robust deviations from the middle.", "clear")

    change = _level_change(x)
    if change:
        i, before, after = change
        add("Does the level change?", f"Yes, around {when(i)} it goes from {_g(before)} to {_g(after)} RMS.", "found")
    else:
        add("Does the level change?", "No lasting level change of 25% or more.", "clear")

    # pitch over time
    freq_time = None
    if spectrum and n >= 1024:
        nseg = int(min(max(1024, n // 40), 4096))
        f, t, s = sps.spectrogram(x - x.mean(), fs=fs, nperseg=nseg, noverlap=nseg // 2)
        best = np.argmax(s, axis=0)
        clear = s[best, np.arange(s.shape[1])] > 10 * np.median(s, axis=0)
        if clear.mean() > 0.6:
            # refine each window's peak between bins, as for the main frequency
            k = np.clip(best, 1, len(f) - 2)
            col = np.arange(s.shape[1])
            a, b, c = (np.log(s[k + o, col] + 1e-300) for o in (-1, 0, 1))
            den = a - 2 * b + c
            shift = np.divide(0.5 * (a - c), den, out=np.zeros_like(den), where=den != 0)
            tt, ff = t[clear], (f[k] + shift * (f[1] - f[0]))[clear]
            step = max(1, len(tt) // _MAX_POINTS)
            freq_time = _series(tt[::step], ff[::step], "Time (s)", "Strongest frequency (Hz)")
            lo, hi = np.percentile(ff, [5, 95])
            if hi - lo > 2 * (f[1] - f[0]):
                add("Does the frequency change?", f"Yes, the strongest frequency moves between about {_g(lo)} and {_g(hi)} Hz.", "found")
            else:
                add("Does the frequency change?", f"No, the strongest frequency stays near {_g(float(np.median(ff)))} Hz.", "clear")

    mean, std = float(x.mean()), float(x.std())
    if std > 0 and abs(mean) > 0.1 * std:
        add("Is there a constant offset?", f"Yes, the signal is centred on {_g(mean)}, not zero.", "found")
    else:
        add("Is there a constant offset?", "No meaningful offset from zero.", "clear")

    at_limit = int(np.count_nonzero(x == x.max()) + np.count_nonzero(x == x.min()))
    if std > 0 and at_limit > max(10, 0.005 * n):
        add("Is it clipped?", f"Possibly: {at_limit} samples sit exactly at the highest or lowest value.", "found")
    else:
        add("Is it clipped?", "No sign of clipping.", "clear")

    wins = _windows(x, min(_MAX_POINTS, 200))
    level = np.array([np.sqrt(np.mean((x[w] - mean) ** 2)) for w in wins])
    quiet = float(np.mean(level < 0.05 * np.median(level))) if np.median(level) > 0 else 0.0
    add("Are there silent gaps?", f"Yes, about {100 * quiet:.0f}% of the recording is nearly silent." if quiet > 0 else "No silent gaps.",
        "found" if quiet > 0 else "clear")

    bands = buildup = None
    if spectrum:
        f, p = spectrum
        edges = np.linspace(0, fs / 2, 9)
        share = [100 * p[(f >= lo) & (f < hi if hi < fs / 2 else f <= hi)].sum() / p.sum() for lo, hi in itertools.pairwise(edges)]
        bands = _series((edges[:-1] + edges[1:]) / 2, share, "Frequency band centre (Hz)", "Share of power (%)")
        cum = 100 * np.cumsum(p) / p.sum()
        step = max(1, len(f) // _MAX_POINTS)
        buildup = _series(f[::step], cum[::step], "Frequency (Hz)", "Power below this frequency (%)")
        add("Where is most of the energy?", f"90% of the signal's power is below {_g(float(f[np.searchsorted(cum, 90)]))} Hz.", "clear")

    centres = [at((int(w[0]) + int(w[-1])) / 2) for w in wins]
    return ChannelInsights(
        name=name, answers=answers,
        level_over_time=_series(centres, level, xl, "Level (RMS)"),
        events=_series([at(i) for i in top], [x[i] for i in top], xl, "Value"),
        frequency_over_time=freq_time, energy_by_band=bands, energy_buildup=buildup,
    )
