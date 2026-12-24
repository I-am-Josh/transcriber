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


def run(*parts, flush=False, ended=None):
    """Feed the audio in 10 ms chunks; return (segmenter, utterances)."""
    audio = np.concatenate(parts)
    seg = Segmenter("Me", ended=ended)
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


def test_how_someone_sounds_decides_how_long_a_pause_ends_their_line():
    def lines(gap, chance):
        return len(run(quiet(2), talk(1), quiet(gap), ended=lambda audio: chance)[1])

    assert lines(0.4, 0.95) == 1  # surely finished
    assert lines(0.6, 0.7) == 0 and lines(0.8, 0.7) == 1  # may be
    assert lines(1.2, 0.1) == 0 and lines(1.5, 0.1) == 1  # stopped mid-sentence
    assert lines(0.6, None) == 0 and lines(0.8, None) == 1  # can't be told
    # Each pause is judged by itself.
    assert len(run(quiet(2), talk(1), quiet(1), talk(1), quiet(0.5),
                   ended=lambda audio: 0.95 if len(audio) > 2.5 * SAMPLE_RATE else 0.1)[1]) == 1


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


def noise(seconds, rms, seed=1):
    rng = np.random.default_rng(seed)
    return (rng.standard_normal(int(seconds * SAMPLE_RATE)) * rms).astype(np.float32)


def talk_and_pauses(pairs, floor):
    """`pairs` times: 2 s of talk over a noise floor, then a 1.2 s pause at that floor."""
    parts = []
    for i in range(pairs):
        parts += [talk(2) + noise(2, floor, seed=2 * i), noise(1.2, floor, seed=2 * i + 1)]
    return parts


def test_noise_floor_after_digital_silence():
    # Notes started before joining the call: the other side is exact zeros,
    # then call audio arrives with its own noise floor. Every pause must
    # still end a line, not just the 30-second limit.
    _, out = run(silence(3), *talk_and_pauses(5, 0.0015))
    assert len(out) == 5
    assert all(len(u.audio) / SAMPLE_RATE < 3 for u in out)


def test_room_gets_louder_mid_line():
    # The room's noise rises well above what it was when the line started.
    _, out = run(quiet(2), *talk_and_pauses(5, 0.005))
    assert len(out) == 5


def test_loudest_run_is_what_the_gate_needs():
    from speech import loudest_run, speech_start
    audio = np.concatenate([quiet(1), talk(0.5), quiet(1)])
    loudest = loudest_run(audio)
    assert abs(loudest - 0.1 / np.sqrt(2)) < 0.01  # a 0.1 sine's RMS
    assert speech_start(audio, loudest * 0.99) is not None
    assert speech_start(audio, loudest * 1.01) is None
    assert loudest_run(silence(0.1)) == 0.0  # too short to have a run


def test_dictation_gate_is_lower_than_meetings():
    from speech import DICTATION_ABOVE_NOISE, speech_level
    room = 10 ** (-49.5 / 20)  # a measured room
    whisper = 10 ** (-41.5 / 20)  # a whisper that was missed at 10 dB
    assert speech_level(room) > whisper  # meeting notes: unchanged
    assert speech_level(room, DICTATION_ABOVE_NOISE) < whisper
