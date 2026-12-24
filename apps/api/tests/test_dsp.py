"""Scientific correctness: every expectation below is analytic or derived from a known synthetic signal."""
import numpy as np
import pytest
from scipy.io import wavfile

from app.dsp.analysis import (
    amplitude_spectrum,
    autocorrelation,
    run_frequency_domain,
    run_statistical,
    run_time_domain,
    welch_psd,
)
from app.dsp.signal import (
    Signal,
    SignalLoadError,
    assess_quality,
    ingest,
    load_signal,
    operation_availability,
    preview,
    profile_signal,
)

FS = 1000.0


def make(x, fs=FS, **kw) -> Signal:
    x = np.asarray(x, float).reshape(len(x), -1)
    return Signal(x, fs, "user" if fs else None, [f"ch{i}" for i in range(x.shape[1])], True if fs else None, **kw)


def tone(f, a=1.0, n=1000, fs=FS, phase=0.0):
    return a * np.sin(2 * np.pi * f * np.arange(n) / fs + phase)


def test_sine_amplitude_and_rms():
    sig = make(tone(50, 2.0))
    t = run_time_domain(sig, ["waveform_stats"]).time[0]
    assert t.rms == pytest.approx(2 / np.sqrt(2), rel=1e-3)
    assert t.crest_factor == pytest.approx(np.sqrt(2), rel=1e-2)
    f, amp = amplitude_spectrum(sig.data[:, 0], FS)
    assert f[np.argmax(amp)] == pytest.approx(50.0)
    assert amp.max() == pytest.approx(2.0, rel=1e-3)  # calibrated: bin-centred tone reads its true amplitude


def test_off_bin_tone_peak_frequency_is_interpolated():
    sig = make(tone(50.4, 1.0))
    peaks = run_frequency_domain(sig, ["spectrum"]).frequency[0].peaks
    assert peaks and peaks[0].frequency_hz == pytest.approx(50.4, abs=0.1)


def test_two_tones_are_both_found():
    sig = make(tone(80, 1.0) + tone(220, 0.5))
    freqs = sorted(round(p.frequency_hz) for p in run_frequency_domain(sig, ["spectrum"]).frequency[0].peaks[:2])
    assert freqs == [80, 220]


def test_welch_psd_obeys_parseval():
    rng = np.random.default_rng(0)
    x = rng.normal(0, 1.5, 20000)
    f, p, _ = welch_psd(x, FS)
    assert np.sum(p) * (f[1] - f[0]) == pytest.approx(np.var(x), rel=0.05)


def test_white_noise_is_flat_and_gaussian():
    x = np.random.default_rng(1).normal(0, 1, 50000)
    sig = make(x)
    fr = run_frequency_domain(sig, ["psd"]).frequency[0]
    assert fr.spectral_flatness > 0.85
    assert fr.spectral_centroid_hz == pytest.approx(FS / 4, rel=0.05)
    st = run_statistical(sig).statistical[0]
    assert abs(st.skewness) < 0.05 and abs(st.excess_kurtosis) < 0.1
    assert st.outlier_fraction < 0.001


def test_tone_in_noise_is_far_above_noise_floor():
    x = tone(100, 1.0, 8000) + np.random.default_rng(2).normal(0, 0.1, 8000)
    fr = run_frequency_domain(make(x), ["spectrum", "psd"]).frequency[0]
    assert fr.peaks[0].frequency_hz == pytest.approx(100, abs=0.5)
    assert fr.peak_to_median_psd_db > 30


def test_autocorrelation_finds_period():
    r = autocorrelation(tone(50, 1.0, 2000))
    assert r[0] == pytest.approx(1.0) and r[20] > 0.9 and r[10] < -0.9  # period 20 samples
    ch = run_time_domain(make(tone(50, 1.0, 2000)), ["autocorrelation"]).time[0]
    assert ch.periodicity_hz == pytest.approx(50.0, rel=0.02)


def test_white_noise_has_no_periodicity():
    ch = run_time_domain(make(np.random.default_rng(3).normal(0, 1, 4000)), ["autocorrelation"]).time[0]
    assert ch.periodicity_hz is None


def test_envelope_of_am_signal():
    t = np.arange(4000) / FS
    x = (1 + 0.5 * np.sin(2 * np.pi * 2 * t)) * np.sin(2 * np.pi * 100 * t)
    env = run_time_domain(make(x), ["envelope"]).time[0].envelope
    y = np.array(env.y)
    assert y.max() == pytest.approx(1.5, rel=0.05) and y[len(y) // 8: -len(y) // 8].min() == pytest.approx(0.5, abs=0.1)


def test_chirp_spectrogram_frequency_rises():
    t = np.arange(8000) / FS
    x = np.sin(2 * np.pi * (20 * t + 0.5 * 40 * t**2))  # 20 Hz -> 340 Hz
    sg = run_frequency_domain(make(x), ["spectrogram"]).frequency[0].spectrogram
    p = np.array(sg.power_db); f = np.array(sg.f_hz)
    ridge = f[p.argmax(axis=0)]
    assert ridge[-2] > ridge[1] + 200 and np.all(np.diff(ridge[2:-2]) > -15)


def test_nonstationary_signal_has_high_rms_variation():
    x = np.concatenate([np.random.default_rng(4).normal(0, 0.1, 3000), np.random.default_rng(5).normal(0, 2.0, 3000)])
    assert run_statistical(make(x), ["stationarity"]).statistical[0].rms_variation > 0.5
    steady = run_statistical(make(np.random.default_rng(6).normal(0, 1, 6000)), ["stationarity"]).statistical[0]
    assert steady.rms_variation < 0.05


def test_outliers_detected():
    x = np.random.default_rng(7).normal(0, 1, 5000); x[[10, 900, 4000]] = 40
    assert run_statistical(make(x), ["outliers"]).statistical[0].outlier_count >= 3


def test_frequency_domain_refuses_without_sample_rate():
    with pytest.raises(ValueError):
        run_frequency_domain(make(tone(5), fs=None))


# ----------------------------------------------------------------------- loaders and quality

def test_csv_with_time_column(tmp_path):
    t = np.arange(500) / 250.0
    p = tmp_path / "a.csv"
    p.write_text("time,ecg,note\n" + "\n".join(f"{a},{np.sin(a)},x" for a in t))
    sig = load_signal(p, "csv")
    assert sig.fs == pytest.approx(250.0) and sig.channel_names == ["ecg"] and sig.fs_source == "time_column"


def test_csv_without_time_needs_user_rate(tmp_path):
    p = tmp_path / "b.csv"
    p.write_text("\n".join(str(v) for v in tone(10, 1, 300)))  # headerless numeric
    assert load_signal(p, "csv").fs is None
    sig = load_signal(p, "csv", user_fs=300.0)
    assert sig.fs == 300.0 and sig.n == 300 and sig.fs_source == "user"
    q = ingest(p, "csv", None)
    assert any(i.code == "no_sample_rate" for i in q.quality) and q.status == "validated"
    ops = {o.id: o for o in operation_availability(q.metadata, q.quality)}
    assert ops["waveform_stats"].available and not ops["spectrum"].available


def test_nonuniform_time_column_blocks_frequency_ops(tmp_path):
    t = np.cumsum(np.r_[0.01, np.random.default_rng(8).uniform(0.005, 0.02, 499)])
    p = tmp_path / "c.csv"
    p.write_text("t,x\n" + "\n".join(f"{a},{np.sin(a)}" for a in t))
    r = ingest(p, "csv", None)
    assert r.profile.uniform_sampling is False and r.metadata.sample_rate_hz is None
    assert not {o.id: o for o in operation_availability(r.metadata, r.quality)}["spectrum"].available


def test_decreasing_time_is_rejected(tmp_path):
    p = tmp_path / "d.csv"
    p.write_text("t,x\n0,1\n2,1\n1,1\n3,1\n")
    assert ingest(p, "csv", None).status == "invalid"


def test_wav_roundtrip_normalises_and_reads_rate(tmp_path):
    p = tmp_path / "e.wav"
    wavfile.write(p, 8000, (tone(440, 0.5, 4000, 8000) * 32767).astype(np.int16))
    sig = load_signal(p, "wav")
    assert sig.fs == 8000 and sig.fs_source == "file_header" and np.max(np.abs(sig.data)) == pytest.approx(0.5, abs=1e-3)


def test_npy_loading_and_rejections(tmp_path):
    np.save(tmp_path / "f.npy", np.random.default_rng(9).normal(size=(500, 3)))
    assert load_signal(tmp_path / "f.npy", "npy", 100.0).data.shape == (500, 3)
    np.save(tmp_path / "g.npy", np.zeros((4, 4, 4)))
    with pytest.raises(SignalLoadError):
        load_signal(tmp_path / "g.npy", "npy")
    np.save(tmp_path / "h.npy", np.array(["a", "b"]))
    with pytest.raises(SignalLoadError):
        load_signal(tmp_path / "h.npy", "npy")


def test_garbage_file_is_invalid_not_a_crash(tmp_path):
    p = tmp_path / "i.wav"
    p.write_bytes(b"not a wav at all")
    r = ingest(p, "wav", None)
    assert r.status == "invalid" and r.quality[0].code == "unreadable"


def test_quality_detects_clipping_nan_constant_and_short():
    x = np.clip(tone(5, 3.0, 2000), -1, 1)
    sig = make(x); codes = {i.code for i in assess_quality(sig, profile_signal(sig))}
    assert "possible_clipping" in codes
    y = tone(5, 1, 1000); y[[3, 400]] = np.nan
    from app.dsp.signal import _fill_non_finite
    s2 = make(y); s2.data, s2.n_nonfinite_filled = _fill_non_finite(s2.data)
    assert np.all(np.isfinite(s2.data)) and any(i.code == "non_finite" for i in assess_quality(s2, profile_signal(s2)))
    s3 = make(np.ones(500)); assert any(i.code == "constant_signal" and i.severity == "error" for i in assess_quality(s3, profile_signal(s3)))
    s4 = make(np.arange(8.0)); assert any(i.code == "too_short" for i in assess_quality(s4, profile_signal(s4)))


def test_preview_decimation_preserves_spikes():
    x = np.zeros(100_000); x[54321] = 9.0
    pv = preview(make(x), 1000)
    assert pv["decimated"] and len(pv["x"]) <= 1000 and pv["channels"][0][2].max() == 9.0
