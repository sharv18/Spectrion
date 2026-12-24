import numpy as np

from app.dsp.insights import channel_insights

FS = 1000.0
T = np.arange(5000) / FS


def answers(x, fs=FS):
    c = channel_insights("x", x, fs)
    return c, {a.question: a for a in c.answers}


def noise(s, seed=1):
    return s * np.random.default_rng(seed).normal(size=T.size)


def test_spike_times_are_located():
    x = np.sin(2 * np.pi * 50 * T) + noise(0.1)
    x[[700, 2100, 3900]] += 6
    c, a = answers(x)
    assert [round(t, 1) for t in c.events.x] == [0.7, 2.1, 3.9]
    assert "3 sudden" in a["When do sudden spikes happen?"].answer
    assert a["Does the level change?"].status == "clear"


def test_level_jump_time_and_levels():
    x = np.where(T < 2.5, 1.0, 3.0) * np.sin(2 * np.pi * 60 * T) + noise(0.1)
    _, a = answers(x)
    text = a["Does the level change?"].answer
    assert "around 2.5 s" in text and "0.7" in text and "2.1" in text


def test_frequency_step_harmonics_and_offset():
    x = np.sin(2 * np.pi * np.where(T < 2.5, 50, 120) * T)
    assert "moves between" in answers(x)[1]["Does the frequency change?"].answer
    h = np.sin(2 * np.pi * 50 * T) + 0.5 * np.sin(2 * np.pi * 150 * T) + 2 + noise(0.05)
    a = answers(h)[1]
    assert "harmonics" in a["Are the tones related?"].answer and a["Is there a constant offset?"].status == "found"
    u = np.sin(2 * np.pi * 120 * T) + 0.5 * np.sin(2 * np.pi * 350 * T) + noise(0.05)
    assert "not whole multiples" in answers(u)[1]["Are the tones related?"].answer


def test_clipping_gaps_and_no_sample_rate():
    _, a = answers(np.clip(2 * np.sin(2 * np.pi * 20 * T), -1, 1))
    assert a["Is it clipped?"].status == "found"
    quiet = np.sin(2 * np.pi * 50 * T)
    quiet[2000:3000] = 0
    assert answers(quiet)[1]["Are there silent gaps?"].status == "found"
    c, a = answers(noise(1.0), None)
    assert a["What is the main frequency?"].status == "unknown" and c.energy_by_band is None
