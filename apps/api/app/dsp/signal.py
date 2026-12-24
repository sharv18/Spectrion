"""Loading, profiling, quality assessment and operation compatibility for sampled signals."""
from __future__ import annotations

import csv
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats
from scipy.io import wavfile

from app.schemas.api import OperationAvailability, QualityIssue, SignalMetadata
from app.schemas.dsp import ChannelProfile, SignalProfile

MAX_CHANNELS = 8  # channels beyond this are loaded but not analysed
MIN_SAMPLES = 16
TIME_COLUMNS = {"time", "t", "timestamp", "seconds", "sec", "time_s", "time(s)", "time (s)"}


class SignalLoadError(Exception):
    """The file cannot be read as a sampled signal. The message is shown to the user."""


@dataclass
class Signal:
    data: np.ndarray  # shape (n_samples, n_channels), float64, all finite after loading
    fs: float | None
    fs_source: str | None  # "time_column" | "file_header" | "user"
    channel_names: list[str]
    uniform: bool | None = None  # None when there is no time information at all
    time: np.ndarray | None = None  # explicit time axis (seconds), kept only when sampling is non-uniform
    n_nonfinite_filled: int = 0
    notes: list[str] = field(default_factory=list)
    load_time_ms: float = 0.0

    @property
    def n(self) -> int:
        return self.data.shape[0]

    @property
    def analysed_channels(self) -> int:
        return min(self.data.shape[1], MAX_CHANNELS)


# --------------------------------------------------------------------------- loading

def _fill_non_finite(data: np.ndarray) -> tuple[np.ndarray, int]:
    bad = ~np.isfinite(data)
    count = int(bad.sum())
    if count:
        data = data.copy()
        idx = np.arange(data.shape[0])
        for c in np.where(bad.any(axis=0))[0]:
            good = ~bad[:, c]
            if good.sum() < 2:
                continue  # entirely unusable channel; quality check reports it
            data[bad[:, c], c] = np.interp(idx[bad[:, c]], idx[good], data[good, c])
    return data, count


def _read_table(path: Path) -> pd.DataFrame:
    with path.open("r", errors="replace") as fh:
        head = fh.read(4096)
    first = head.splitlines()[0] if head else ""
    try:
        sep: str = csv.Sniffer().sniff(head, delimiters=",;\t |").delimiter
    except csv.Error:
        sep = ","
    if sep == " " or (sep not in first and len(first.split()) > 1):
        sep = r"\s+"
    fields = [f.strip() for f in (first.split(sep) if sep != r"\s+" else first.split())]

    def is_num(v: str) -> bool:
        try:
            float(v)
            return True
        except ValueError:
            return False

    header = None if fields and all(is_num(f) for f in fields) else 0
    try:
        df = pd.read_csv(path, sep=sep, header=header, engine="python" if sep == r"\s+" else "c", comment="#")
    except Exception as exc:
        raise SignalLoadError(f"The file could not be parsed as a table ({type(exc).__name__}).") from exc
    if header is None:
        df.columns = [f"ch{i + 1}" for i in range(df.shape[1])]
    return df


def _load_table(path: Path, user_fs: float | None) -> Signal:
    df = _read_table(path)
    df.columns = [str(c).strip() for c in df.columns]
    time_col = next((c for c in df.columns if c.lower() in TIME_COLUMNS and pd.api.types.is_numeric_dtype(df[c])), None)
    notes: list[str] = []
    numeric = df.select_dtypes("number")
    dropped = [c for c in df.columns if c not in numeric.columns]
    if dropped:
        notes.append(f"Ignored non-numeric columns: {', '.join(dropped[:5])}.")
    channels = numeric.drop(columns=[time_col]) if time_col else numeric
    if channels.shape[1] == 0 or channels.shape[0] == 0:
        raise SignalLoadError("No numeric signal columns were found.")
    data = channels.to_numpy(dtype=np.float64)
    names = list(channels.columns)

    fs, source, uniform, time_axis = None, None, None, None
    if time_col:
        t = df[time_col].to_numpy(dtype=np.float64)
        d = np.diff(t)
        if len(d) and np.all(np.isfinite(t)) and np.all(d > 0):
            med = float(np.median(d))
            uniform = bool(np.max(np.abs(d - med)) <= 0.01 * med)
            if uniform:
                fs, source = float(f"{1.0 / med:.10g}"), "time_column"
            else:
                time_axis = t
        else:
            raise SignalLoadError(f"The time column '{time_col}' is not strictly increasing, so the sampling cannot be trusted.")
        notes.append(f"Time column '{time_col}' is assumed to be in seconds.")
    elif user_fs:
        fs, source, uniform = user_fs, "user", True
    return Signal(data, fs, source, names, uniform, time_axis, notes=notes)


def _load_wav(path: Path) -> Signal:
    try:
        rate, raw = wavfile.read(path)
    except Exception as exc:
        raise SignalLoadError("The WAV file could not be read. Supported encodings are 8/16/32-bit PCM and 32/64-bit float.") from exc
    if raw.dtype == np.uint8:
        data = (raw.astype(np.float64) - 128.0) / 128.0
    elif np.issubdtype(raw.dtype, np.integer):
        data = raw.astype(np.float64) / float(np.iinfo(raw.dtype).max + 1)
    else:
        data = raw.astype(np.float64)
    data = data.reshape(-1, 1) if data.ndim == 1 else data
    names = ["mono"] if data.shape[1] == 1 else [f"ch{i + 1}" for i in range(data.shape[1])]
    return Signal(data, float(rate), "file_header", names, True, notes=["Amplitudes are normalised to full scale (±1.0)."])


def _load_npy(path: Path, user_fs: float | None) -> Signal:
    try:
        arr = np.load(path, allow_pickle=False)
    except Exception as exc:
        raise SignalLoadError("The NPY file could not be read (pickled objects are not accepted).") from exc
    if not np.issubdtype(arr.dtype, np.number) or np.iscomplexobj(arr):
        raise SignalLoadError("Only real-valued numeric NPY arrays are supported.")
    if arr.ndim not in (1, 2):
        raise SignalLoadError(f"Expected a 1-D or 2-D array, got {arr.ndim}-D.")
    data = arr.astype(np.float64).reshape(-1, 1) if arr.ndim == 1 else arr.astype(np.float64)
    notes = ["2-D arrays are read as (samples, channels)."]
    if data.shape[1] > data.shape[0]:
        notes.append("The array has more columns than rows; it may be transposed.")
    names = [f"ch{i + 1}" for i in range(data.shape[1])]
    return Signal(data, user_fs, "user" if user_fs else None, names, True if user_fs else None, notes=notes)


def load_signal(path: Path, fmt: str, user_fs: float | None = None) -> Signal:
    t0 = time.perf_counter()
    if fmt == "wav":
        sig = _load_wav(path)
    elif fmt == "npy":
        sig = _load_npy(path, user_fs)
    elif fmt in ("csv", "txt"):
        sig = _load_table(path, user_fs)
    else:
        raise SignalLoadError(f"Unsupported format '{fmt}'.")
    sig.data, sig.n_nonfinite_filled = _fill_non_finite(sig.data)
    sig.load_time_ms = (time.perf_counter() - t0) * 1000
    return sig


@lru_cache(maxsize=4)
def _load_cached(path: str, mtime: float, fmt: str, user_fs: float | None) -> Signal:
    return load_signal(Path(path), fmt, user_fs)


def load_cached(path: Path, fmt: str, user_fs: float | None = None) -> Signal:
    """Shared loader cache so preview, profiling and the specialists do not each re-read a large file."""
    return _load_cached(str(path), path.stat().st_mtime, fmt, user_fs)


def clear_signal_cache() -> None:
    _load_cached.cache_clear()


# --------------------------------------------------------------------------- profile

def profile_signal(sig: Signal) -> SignalProfile:
    out: list[ChannelProfile] = []
    for c in range(sig.data.shape[1]):
        x = sig.data[:, c]
        mean, std = float(np.mean(x)), float(np.std(x))
        rms = float(np.sqrt(np.mean(x**2)))
        peak = float(np.max(np.abs(x)))
        centred = x - mean
        zc = float(np.count_nonzero(np.diff(np.signbit(centred)))) / max(len(x) - 1, 1)
        out.append(ChannelProfile(
            name=sig.channel_names[c], n_samples=len(x), mean=mean, std=std, rms=rms, min=float(x.min()), max=float(x.max()),
            peak_to_peak=float(x.max() - x.min()), crest_factor=peak / rms if rms > 0 else None,
            skewness=float(stats.skew(x)) if std > 0 else None, excess_kurtosis=float(stats.kurtosis(x)) if std > 0 else None,
            zero_crossing_rate=zc,
        ))
    return SignalProfile(channels=out, uniform_sampling=sig.uniform, nyquist_hz=sig.fs / 2 if sig.fs else None,
                         n_nonfinite_filled=sig.n_nonfinite_filled)


def metadata_of(sig: Signal) -> SignalMetadata:
    duration = None
    if sig.time is not None:
        duration = float(sig.time[-1] - sig.time[0])
    elif sig.fs:
        duration = sig.n / sig.fs
    return SignalMetadata(sample_rate_hz=sig.fs, sampling_source=sig.fs_source, n_samples=sig.n, n_channels=sig.data.shape[1],
                          duration_s=duration, channel_names=sig.channel_names, load_time_ms=round(sig.load_time_ms, 1))


# --------------------------------------------------------------------------- quality

def assess_quality(sig: Signal, profile: SignalProfile) -> list[QualityIssue]:
    q: list[QualityIssue] = []
    add = lambda sev, code, msg: q.append(QualityIssue(severity=sev, code=code, message=msg))
    total = sig.data.size
    if sig.n < MIN_SAMPLES:
        add("error", "too_short", f"Only {sig.n} samples. At least {MIN_SAMPLES} are needed for any analysis.")
    elif sig.n < 256:
        add("warning", "short_signal", f"Only {sig.n} samples. Spectral estimates will be coarse.")
    if sig.n_nonfinite_filled:
        frac = sig.n_nonfinite_filled / total
        sev = "error" if frac > 0.01 else "warning"
        add(sev, "non_finite", f"{sig.n_nonfinite_filled} NaN or infinite values ({frac:.2%}) were replaced by linear interpolation."
            + (" That is too many to trust the results." if sev == "error" else ""))
    for ch in profile.channels[: sig.analysed_channels]:
        if ch.std == 0:
            add("error" if len(profile.channels) == 1 else "warning", "constant_signal", f"Channel '{ch.name}' is constant.")
            continue
        x = sig.data[:, profile.channels.index(ch)]
        at_ext = max(np.count_nonzero(x == ch.max), np.count_nonzero(x == ch.min))
        if sig.n >= 100 and at_ext >= 5 and at_ext / sig.n >= 0.005:
            add("warning", "possible_clipping", f"Channel '{ch.name}': {at_ext / sig.n:.2%} of samples sit exactly at the extreme value, which can indicate clipping.")
        if abs(ch.mean) > ch.std:
            add("info", "dc_offset", f"Channel '{ch.name}' has a DC offset ({ch.mean:.4g}) larger than its standard deviation ({ch.std:.4g}).")
    if sig.data.shape[1] > MAX_CHANNELS:
        add("warning", "many_channels", f"The file has {sig.data.shape[1]} channels; only the first {MAX_CHANNELS} are analysed.")
    if sig.uniform is False:
        add("warning", "non_uniform_sampling", "Samples are not evenly spaced in time, so frequency-domain analysis is unavailable.")
    if sig.fs is None and sig.uniform is not False:
        add("warning", "no_sample_rate", "No sampling rate was found. Enter it to enable frequency analysis; time-domain analysis works without it.")
    for note in sig.notes:
        add("info", "note", note)
    return q


# --------------------------------------------------------------------------- compatibility

_OPS = [  # id, label, min samples, needs uniform sampling rate
    ("waveform_stats", "Waveform measurements", MIN_SAMPLES, False),
    ("envelope", "Amplitude envelope", 64, False),
    ("autocorrelation", "Autocorrelation", 64, False),
    ("spectrum", "Amplitude spectrum (FFT)", 64, True),
    ("psd", "Power spectral density", 256, True),
    ("spectrogram", "Spectrogram", 512, True),
    ("histogram", "Amplitude distribution", 64, False),
    ("outliers", "Outlier detection", 64, False),
    ("stationarity", "Stationarity (windowed RMS)", 1000, False),
]
OPERATION_IDS = [o[0] for o in _OPS]


def operation_availability(meta: SignalMetadata, quality: list[QualityIssue]) -> list[OperationAvailability]:
    n = meta.n_samples or 0
    blocked = any(i.severity == "error" for i in quality)
    out = []
    for op_id, label, min_n, needs_fs in _OPS:
        reason = None
        if blocked:
            reason = "The file has a blocking data-quality error."
        elif n < min_n:
            reason = f"Needs at least {min_n} samples; the signal has {n}."
        elif needs_fs and not meta.sample_rate_hz:
            reason = "Needs a known, uniform sampling rate."
        out.append(OperationAvailability(id=op_id, label=label, available=reason is None, reason=reason))
    return out


# --------------------------------------------------------------------------- ingest + preview

@dataclass
class Ingested:
    status: str
    metadata: SignalMetadata | None
    profile: SignalProfile | None
    quality: list[QualityIssue]


def ingest(path: Path, fmt: str, user_fs: float | None) -> Ingested:
    try:
        sig = load_signal(path, fmt, user_fs)
    except SignalLoadError as exc:
        return Ingested("invalid", None, None, [QualityIssue(severity="error", code="unreadable", message=str(exc))])
    profile = profile_signal(sig)
    quality = assess_quality(sig, profile)
    status = "invalid" if any(i.severity == "error" for i in quality) else "validated"
    return Ingested(status, metadata_of(sig), profile, quality)


def preview(sig: Signal, max_points: int = 2000) -> dict:
    """Min/max decimation: each bucket keeps its extremes, so spikes survive downsampling."""
    n = sig.n
    x_full = sig.time if sig.time is not None else (np.arange(n) / sig.fs if sig.fs else np.arange(n, dtype=np.float64))
    label = "Time (s)" if (sig.time is not None or sig.fs) else "Sample index"
    cols = range(sig.analysed_channels)
    if n <= max_points:
        chans = [(sig.channel_names[c], sig.data[:, c], sig.data[:, c]) for c in cols]
        return {"x": x_full, "x_label": label, "decimated": False, "n": n, "channels": chans}
    b = int(np.ceil(n / max_points))
    m = n // b
    trim = m * b
    x = x_full[:trim].reshape(m, b).mean(axis=1)
    chans = []
    for c in cols:
        blk = sig.data[:trim, c].reshape(m, b)
        chans.append((sig.channel_names[c], blk.min(axis=1), blk.max(axis=1)))
    return {"x": x, "x_label": label, "decimated": True, "n": n, "channels": chans}
