import numpy as np

from speech import SAMPLE_RATE, Segmenter

T0 = 1_700_000_000.0

def quiet(seconds):
    rng = np.random.default_rng(0)
    return (rng.standard_normal(int(seconds * SAMPLE_RATE)) * 1e-4).astype(np.float32)


def silence(seconds):
    return np.zeros(int(seconds * SAMPLE_RATE), dtype=np.float32)


def talk(seconds):
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (0.1 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)


def run(*parts, flush=False):
    """Feed the audio in 10 ms chunks; return (segmenter, utterances)."""
    audio = np.concatenate(parts)
    seg = Segmenter("Me")
    out = []
    step = SAMPLE_RATE // 100
    for i in range(0, len(audio), step):
        chunk = audio[i : i + step]
        out += seg.feed(chunk, T0 + (i + len(chunk)) / SAMPLE_RATE)
    if flush:
        out += seg.flush(T0 + len(audio) / SAMPLE_RATE)
    return seg, out


def test_one_utterance_after_pause():
    _, out = run(quiet(2), talk(1), quiet(1))
    assert len(out) == 1
    u = out[0]
    assert u.speaker == "Me"
    assert abs(u.start - (T0 + 2)) < 0.2
    assert 0.9 < len(u.audio) / SAMPLE_RATE < 1.6


def test_short_gap_keeps_one_line():
    _, out = run(quiet(2), talk(1), quiet(0.4), talk(1), quiet(1))
    assert len(out) == 1


def test_long_gap_splits():
    _, out = run(quiet(2), talk(1), quiet(1), talk(1), quiet(1))
    assert len(out) == 2


def test_max_length_cut():
    dip_at = 27
    _, out = run(quiet(2), talk(dip_at), quiet(0.3), talk(35 - dip_at - 0.3), quiet(1))
    assert len(out) == 2
    assert len(out[0].audio) / SAMPLE_RATE <= 30
    assert abs(out[0].end - (T0 + 2 + dip_at + 0.15)) < 0.5
    assert abs(out[1].start - out[0].end) < 0.5
    assert abs(len(out[1].audio) / SAMPLE_RATE - (35 - dip_at - 0.15)) < 1


def test_too_short_dropped():
    _, out = run(quiet(2), talk(0.1), quiet(1))
    assert out == []


def test_open_since_and_flush():
    seg, out = run(quiet(2), talk(1))
    assert out == []
    assert abs(seg.open_since - (T0 + 2)) < 0.2
    out = seg.flush(T0 + 3)
    assert len(out) == 1
    assert seg.open_since is None


def test_digital_silence_floor():
    _, out = run(silence(2), talk(1), silence(1))
    assert len(out) == 1


def test_flush_late_keeps_fed_times():
    seg, _ = run(quiet(2), talk(1))
    out = seg.flush(T0 + 3 + 5)
    assert len(out) == 1
    assert abs(out[0].start - (T0 + 2)) < 0.2
    assert abs(out[0].end - (T0 + 3)) < 0.2
