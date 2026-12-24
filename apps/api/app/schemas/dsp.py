"""Typed DSP outputs. Every number here is computed by app/dsp; nothing is model-generated."""
from typing import Literal

from pydantic import BaseModel, Field


class Series(BaseModel):
    x: list[float]
    y: list[float]
    x_label: str
    y_label: str


class ChannelProfile(BaseModel):
    name: str
    n_samples: int
    mean: float
    std: float
    rms: float
    min: float
    max: float
    peak_to_peak: float
    crest_factor: float | None = Field(None, description="peak |x| / rms; None when rms is 0")
    skewness: float | None = None
    excess_kurtosis: float | None = None
    zero_crossing_rate: float | None = Field(None, description="crossings of the mean per sample")


class SignalProfile(BaseModel):
    channels: list[ChannelProfile]
    uniform_sampling: bool | None = None
    nyquist_hz: float | None = None
    n_nonfinite_filled: int = 0


class SpectralPeak(BaseModel):
    frequency_hz: float = Field(description="parabolically interpolated peak frequency")
    amplitude: float = Field(description="amplitude at the peak bin; scalloping loss up to 1.4 dB for off-bin tones")
    relative_to_median_db: float


class Spectrogram(BaseModel):
    t_s: list[float]
    f_hz: list[float]
    power_db: list[list[float]] = Field(description="10*log10 of PSD (unit^2/Hz), rows = frequency, cols = time")


class TimeDomainChannel(BaseModel):
    name: str
    rms: float
    peak_abs: float
    crest_factor: float | None
    envelope: Series | None = None
    autocorrelation: Series | None = None
    autocorr_peak_lag_s: float | None = None
    autocorr_peak_value: float | None = None
    periodicity_hz: float | None = Field(None, description="1 / lag of the first strong autocorrelation peak")


class FrequencyChannel(BaseModel):
    name: str
    frequency_resolution_hz: float
    spectrum: Series | None = None
    psd: Series | None = None
    peaks: list[SpectralPeak] = []
    spectral_centroid_hz: float | None = None
    spectral_flatness: float | None = Field(None, description="geometric / arithmetic mean of the PSD, 0..1")
    median_psd: float | None = None
    peak_to_median_psd_db: float | None = None
    spectrogram: Spectrogram | None = None


class Histogram(BaseModel):
    bin_edges: list[float]
    density: list[float]


class StatisticalChannel(BaseModel):
    name: str
    histogram: Histogram | None = None
    skewness: float | None = None
    excess_kurtosis: float | None = None
    outlier_method: str = "robust z-score (median/MAD), |z| > 4"
    outlier_count: int | None = None
    outlier_fraction: float | None = None
    window_rms: list[float] | None = None
    rms_variation: float | None = Field(None, description="std/mean of windowed RMS; high values suggest non-stationarity")


class DspProvenance(BaseModel):
    domain: Literal["time", "frequency", "statistical"]
    operations: list[str]
    parameters: dict[str, float | int | str]
    duration_ms: float


class DspResult(BaseModel):
    provenance: DspProvenance
    time: list[TimeDomainChannel] | None = None
    frequency: list[FrequencyChannel] | None = None
    statistical: list[StatisticalChannel] | None = None


class QuickAnswer(BaseModel):
    """A plain-language answer to a question that is hard to read off a raw plot."""
    question: str
    answer: str
    status: Literal["found", "clear", "unknown"]  # found: worth a look; clear: checked, nothing notable


class ChannelInsights(BaseModel):
    name: str
    answers: list[QuickAnswer]
    level_over_time: Series
    events: Series  # x = time of each sudden event, y = sample value there
    frequency_over_time: Series | None = None
    energy_by_band: Series | None = None  # x = band centre (Hz), y = percent of power
    energy_buildup: Series | None = None  # x = frequency (Hz), y = cumulative percent of power


class SignalInsights(BaseModel):
    time_unit: Literal["s", "sample"]
    channels: list[ChannelInsights]
