"""Deterministic DSP specialists. Each returns typed results with provenance; none touches an LLM."""
from __future__ import annotations

import time

import numpy as np
from scipy import signal as sps
from scipy import stats

from app.dsp.signal import Signal
from app.schemas.dsp import (
    DspProvenance,
    DspResult,
    FrequencyChannel,
    Histogram,
    Series,
    SpectralPeak,
    Spectrogram,
    StatisticalChannel,
    TimeDomainChannel,
)

MAX_SERIES_POINTS = 2000


def _decimate_mean(x: np.ndarray, y: np.ndarray, n_out: int = MAX_SERIES_POINTS) -> tuple[np.ndarray, np.ndarray]:
    if len(y) <= n_out:
        return x, y
    b = int(np.ceil(len(y) / n_out)); m = len(y) // b
    return x[: m * b].reshape(m, b).mean(axis=1), y[: m * b].reshape(m, b).mean(axis=1)


def _decimate_peak(x: np.ndarray, y: np.ndarray, n_out: int = MAX_SERIES_POINTS) -> tuple[np.ndarray, np.ndarray]:
    """Peak-hold decimation for spectra: a narrow tone must survive downsampling."""
    if len(y) <= n_out:
        return x, y
    b = int(np.ceil(len(y) / n_out)); m = len(y) // b
    return x[: m * b].reshape(m, b)[:, 0], y[: m * b].reshape(m, b).max(axis=1)


def _series(x, y, xl, yl) -> Series:
    return Series(x=np.asarray(x, float).tolist(), y=np.asarray(y, float).tolist(), x_label=xl, y_label=yl)


def _want(ops: list[str] | None, op: str) -> bool:
    return ops is None or op in ops


def _time_axis(sig: Signal, n: int) -> tuple[np.ndarray, str]:
    return (np.arange(n) / sig.fs, "Time (s)") if sig.fs else (np.arange(n, dtype=float), "Sample index")


# --------------------------------------------------------------------------- time domain

def autocorrelation(x: np.ndarray) -> np.ndarray:
    """Biased, normalised autocorrelation (lag 0 = 1) via FFT with zero padding."""
    x = x - x.mean()
    n = len(x)
    f = np.fft.rfft(x, 2 * n)
    r = np.fft.irfft(f * np.conj(f))[:n]
    return r / r[0] if r[0] > 0 else r


def run_time_domain(sig: Signal, ops: list[str] | None = None) -> DspResult:
    t0 = time.perf_counter()
    out: list[TimeDomainChannel] = []
    used: set[str] = {"waveform_stats"}
    for c in range(sig.analysed_channels):
        x = sig.data[:, c]
        rms = float(np.sqrt(np.mean(x**2))); peak = float(np.max(np.abs(x)))
        ch = TimeDomainChannel(name=sig.channel_names[c], rms=rms, peak_abs=peak, crest_factor=peak / rms if rms > 0 else None)
        t, xl = _time_axis(sig, len(x))
        if _want(ops, "envelope"):
            env = np.abs(sps.hilbert(x - x.mean()))
            ex, ey = _decimate_mean(t, env)
            ch.envelope = _series(ex, ey, xl, "Envelope (signal units)"); used.add("envelope")
        if _want(ops, "autocorrelation") and np.std(x) > 0:
            r = autocorrelation(x)
            lags = np.arange(len(r)) / (sig.fs or 1.0)
            keep = len(r) // 2  # lags beyond n/2 rest on fewer than half the samples
            lx, ly = _decimate_mean(lags[:keep], r[:keep])
            ch.autocorrelation = _series(lx, ly, "Lag (s)" if sig.fs else "Lag (samples)", "Normalised autocorrelation")
            # first strong peak after the correlation first falls below zero
            below = np.where(r[:keep] < 0)[0]
            if below.size:
                pk, _ = sps.find_peaks(r[:keep], height=0.2)
                pk = pk[pk > below[0]]
                if pk.size:
                    lag = pk[0] / (sig.fs or 1.0)
                    ch.autocorr_peak_lag_s = float(lag) if sig.fs else None
                    ch.autocorr_peak_value = float(r[pk[0]])
                    ch.periodicity_hz = float(1.0 / lag) if sig.fs else None
            used.add("autocorrelation")
        out.append(ch)
    prov = DspProvenance(domain="time", operations=sorted(used), parameters={"envelope": "abs(hilbert(x - mean))", "autocorr_min_peak": 0.2},
                         duration_ms=(time.perf_counter() - t0) * 1000)
    return DspResult(provenance=prov, time=out)


# --------------------------------------------------------------------------- frequency domain

def amplitude_spectrum(x: np.ndarray, fs: float) -> tuple[np.ndarray, np.ndarray]:
    """Single-sided amplitude spectrum, Hann window, coherent-gain corrected so a bin-centred sine of amplitude A reads A."""
    n = len(x)
    w = np.hanning(n)
    spec = np.fft.rfft((x - x.mean()) * w)
    amp = 2.0 * np.abs(spec) / w.sum()
    amp[0] /= 2.0
    if n % 2 == 0:
        amp[-1] /= 2.0
    return np.fft.rfftfreq(n, 1.0 / fs), amp


def welch_psd(x: np.ndarray, fs: float) -> tuple[np.ndarray, np.ndarray, int]:
    n = len(x)
    nperseg = n if n < 256 else int(min(8192, max(256, 2 ** np.floor(np.log2(n / 8)))))
    f, p = sps.welch(x, fs=fs, window="hann", nperseg=nperseg, noverlap=nperseg // 2, detrend="constant", scaling="density")
    return f, p, nperseg


def find_spectral_peaks(f: np.ndarray, amp: np.ndarray, max_peaks: int = 10, factor: float = 6.0) -> list[SpectralPeak]:
    """Peaks at least `factor` times the median amplitude (a robust noise reference), refined by parabolic interpolation."""
    med = float(np.median(amp))
    if med <= 0 or len(amp) < 5:
        return []
    idx, props = sps.find_peaks(amp, height=factor * med, distance=3)
    order = np.argsort(props["peak_heights"])[::-1][:max_peaks]
    out = []
    for i in idx[order]:
        if 0 < i < len(amp) - 1:
            a, b, c = np.log(np.maximum(amp[i - 1: i + 2], 1e-300))
            denom = a - 2 * b + c
            delta = 0.5 * (a - c) / denom if denom != 0 else 0.0
        else:
            delta = 0.0
        out.append(SpectralPeak(frequency_hz=float(f[i] + delta * (f[1] - f[0])), amplitude=float(amp[i]),
                                relative_to_median_db=float(20 * np.log10(amp[i] / med))))
    return out


def run_frequency_domain(sig: Signal, ops: list[str] | None = None) -> DspResult:
    if not sig.fs or sig.uniform is False:
        raise ValueError("Frequency-domain analysis needs a known, uniform sampling rate.")
    t0 = time.perf_counter()
    out: list[FrequencyChannel] = []
    used: set[str] = set()
    for c in range(sig.analysed_channels):
        x = sig.data[:, c]
        ch = FrequencyChannel(name=sig.channel_names[c], frequency_resolution_hz=sig.fs / len(x))
        if _want(ops, "spectrum"):
            f, amp = amplitude_spectrum(x, sig.fs)
            fx, fy = _decimate_peak(f, amp)
            ch.spectrum = _series(fx, fy, "Frequency (Hz)", "Amplitude (signal units)")
            ch.peaks = find_spectral_peaks(f, amp); used.add("spectrum")
        if _want(ops, "psd") and len(x) >= 256:
            f, p, _ = welch_psd(x, sig.fs)
            ch.psd = _series(*_decimate_peak(f, p), "Frequency (Hz)", "PSD (signal units² / Hz)")
            if p.sum() > 0:
                ch.spectral_centroid_hz = float(np.sum(f * p) / np.sum(p))
                pos = p[p > 0]
                ch.spectral_flatness = float(np.exp(np.mean(np.log(pos))) / np.mean(pos)) if pos.size == p.size else None
                ch.median_psd = float(np.median(p))
                ch.peak_to_median_psd_db = float(10 * np.log10(p.max() / np.median(p))) if np.median(p) > 0 else None
            used.add("psd")
        if _want(ops, "spectrogram") and len(x) >= 512:
            nper = int(min(1024, max(64, 2 ** np.floor(np.log2(len(x) / 32)))))
            f, t, s = sps.spectrogram(x, fs=sig.fs, window="hann", nperseg=nper, noverlap=nper * 3 // 4, detrend="constant", scaling="density")
            fi = np.linspace(0, len(f) - 1, min(len(f), 256)).astype(int)
            ti = np.linspace(0, len(t) - 1, min(len(t), 400)).astype(int)
            db = 10 * np.log10(np.maximum(s[np.ix_(fi, ti)], 1e-30))
            ch.spectrogram = Spectrogram(t_s=t[ti].tolist(), f_hz=f[fi].tolist(), power_db=db.tolist()); used.add("spectrogram")
        out.append(ch)
    prov = DspProvenance(domain="frequency", operations=sorted(used),
                         parameters={"window": "hann", "psd_method": "welch, 50% overlap", "peak_threshold": "6 x median amplitude"},
                         duration_ms=(time.perf_counter() - t0) * 1000)
    return DspResult(provenance=prov, frequency=out)


# --------------------------------------------------------------------------- statistics

def run_statistical(sig: Signal, ops: list[str] | None = None) -> DspResult:
    t0 = time.perf_counter()
    out: list[StatisticalChannel] = []
    used: set[str] = set()
    for c in range(sig.analysed_channels):
        x = sig.data[:, c]
        ch = StatisticalChannel(name=sig.channel_names[c])
        if _want(ops, "histogram"):
            bins = int(min(100, max(10, np.sqrt(len(x)))))
            dens, edges = np.histogram(x, bins=bins, density=True)
            ch.histogram = Histogram(bin_edges=edges.tolist(), density=dens.tolist())
            if np.std(x) > 0:
                ch.skewness, ch.excess_kurtosis = float(stats.skew(x)), float(stats.kurtosis(x))
            used.add("histogram")
        if _want(ops, "outliers"):
            med = np.median(x); mad = np.median(np.abs(x - med))
            if mad > 0:
                z = 0.6745 * (x - med) / mad  # 0.6745 makes MAD consistent with the standard deviation for Gaussian data
                ch.outlier_count = int(np.count_nonzero(np.abs(z) > 4)); ch.outlier_fraction = ch.outlier_count / len(x)
            used.add("outliers")
        if _want(ops, "stationarity") and len(x) >= 1000:
            w = np.array_split(x - x.mean(), 10)
            rms = np.array([np.sqrt(np.mean(p**2)) for p in w])
            ch.window_rms = rms.tolist()
            ch.rms_variation = float(rms.std() / rms.mean()) if rms.mean() > 0 else None
            used.add("stationarity")
        out.append(ch)
    prov = DspProvenance(domain="statistical", operations=sorted(used), parameters={"outlier_z": 4, "stationarity_windows": 10},
                         duration_ms=(time.perf_counter() - t0) * 1000)
    return DspResult(provenance=prov, statistical=out)
