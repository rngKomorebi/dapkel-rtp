import numpy as np
import pytest

from conftest import count_fields, encode_frames
from dapkel_rtp.functions.data_quality import detect_tag
from dapkel_rtp.functions.hitmap import (
    MODE_COUNT,
    MODE_TIMESTAMP,
    SPAD_LAYOUT,
    AccumulationAborted,
    accumulate_hitmap,
    color_limits,
    frames_in_file,
    independent_frames,
    live_time_per_frame,
    mode_for_program,
    peak_occupancy,
    photon_rate,
    stitch_quadrants,
    tail_is_replay,
    valid_frame_mask,
)
from dapkel_rtp.functions.timing import (
    FIRMWARE_LONG_EXPOSURE,
    FIRMWARE_SHORT_EXPOSURE,
)
from dapkel_rtp.functions.unpack import unpack


@pytest.mark.parametrize(
    "program, mode",
    [
        ("program_ORC.txt", MODE_COUNT),
        ("program_S2C.txt", MODE_COUNT),
        (r"C:\programs\program_ORT.txt", MODE_TIMESTAMP),
        ("program_C3T.txt", MODE_TIMESTAMP),
        # The pair programs count, although their tags do not end in C.
        ("program_coincS0S1.txt", MODE_COUNT),
        ("program_ORS0S2.txt", MODE_COUNT),
        # A renamed copy of a shipped program keeps that program's mode: it
        # used to be read off the last letter and became a timestamp program.
        ("program_S0C_v2.txt", MODE_COUNT),
        ("program_ORC (copy).txt", MODE_COUNT),
        ("", MODE_TIMESTAMP),
    ],
)
def test_mode_for_program(program, mode):
    assert mode_for_program(program) == mode


@pytest.mark.parametrize(
    "name", ["program_S0C_v2.txt", "program_ORT.txt", "program_coincS0S2.txt"]
)
def test_program_and_data_file_agree_on_the_tag(name):
    # The live view reads the mode off the program file, Data Quality off the
    # data file named after it; the two must not disagree.
    tag = detect_tag(name)
    assert mode_for_program(name) == mode_for_program(f"program_{tag}.txt")


def test_frames_in_file_counts_whole_slots(make_bin, random_fields, dead_frame):
    path = make_bin(raw=encode_frames(random_fields(3)) + dead_frame[:100])
    assert frames_in_file(path) == 3


def test_valid_frame_mask_flags_dead_frames(make_bin, random_fields, dead_frame):
    # The chip's idle pattern: every word of the frame identical, non-zero.
    idle = bytes([0x0A, 0x0B, 0x0C, 0x0D]) * 512
    live = encode_frames(random_fields(2))
    raw = dead_frame + live[:2048] + idle + live[2048:]
    path = make_bin(raw=raw)

    mask = valid_frame_mask(path, 4)

    np.testing.assert_array_equal(mask, [False, True, False, True])


def test_count_hitmap_sums_counts_and_skips_dead(make_bin, rng, dead_frame):
    counts = rng.integers(0, 512, size=(4, 32, 32))
    path = make_bin(raw=encode_frames(count_fields(counts)) + dead_frame)

    hitmap, frames, read = accumulate_hitmap(path, 5, MODE_COUNT)

    np.testing.assert_array_equal(hitmap, counts.sum(axis=0))
    assert frames == 4
    assert read == 5


def test_timestamp_hitmap_counts_valid_frames_not_values(make_bin, random_fields):
    fields = random_fields(6)
    path = make_bin(fields)
    ts, counts = unpack(path, 6)

    hitmap, frames, _ = accumulate_hitmap(path, 6, MODE_TIMESTAMP)

    np.testing.assert_array_equal(hitmap, (ts > 0).sum(axis=2))
    assert hitmap.max() <= frames == 6
    # The trap the module warns about: summing 'photon_counts' is not this.
    assert not np.array_equal(hitmap, counts.sum(axis=2))


@pytest.mark.parametrize("mode", [MODE_COUNT, MODE_TIMESTAMP])
def test_chunk_size_never_changes_the_result(make_bin, random_fields, mode):
    path = make_bin(random_fields(7))
    whole = accumulate_hitmap(path, 7, mode, chunk_frames=7)
    for chunk in (1, 2, 3):
        hitmap, frames, read = accumulate_hitmap(path, 7, mode, chunk_frames=chunk)
        np.testing.assert_array_equal(hitmap, whole[0])
        assert (frames, read) == whole[1:]


def test_never_reads_past_nframes(make_bin, random_fields):
    path = make_bin(random_fields(5))
    first3, frames, read = accumulate_hitmap(path, 3, MODE_TIMESTAMP)
    ts, _ = unpack(path, 3)
    np.testing.assert_array_equal(first3, (ts > 0).sum(axis=2))
    assert frames == read == 3


def test_accumulate_stops_when_asked(make_bin, random_fields):
    path = make_bin(random_fields(6))
    polls = []

    def should_abort():
        polls.append(1)
        return len(polls) > 2

    with pytest.raises(AccumulationAborted):
        accumulate_hitmap(path, 6, MODE_COUNT, chunk_frames=2, should_abort=should_abort)
    assert len(polls) == 3  # polled before each chunk, stopped before the third


def test_accumulate_rejects_bad_input(make_bin, random_fields):
    path = make_bin(random_fields(1))
    with pytest.raises(ValueError, match="mode"):
        accumulate_hitmap(path, 1, "photons")
    empty = make_bin(raw=b"\x00" * 100, name="empty.bin")
    with pytest.raises(ValueError, match="no whole"):
        accumulate_hitmap(empty, 1)


# --- the readout's block replay, on a 4-frame "block" to keep files tiny ---


def test_independent_frames_finds_replay_start(make_bin, random_fields):
    fields = random_fields(6)
    # 6 fresh frames, then slots 6..7 replay slots 2..3 (block of 4).
    path = make_bin(np.concatenate([fields, fields[2:4]]))

    assert independent_frames(path, block_frames=4) == 6
    assert tail_is_replay(path, 6, block_frames=4) is True
    assert tail_is_replay(path, 5, block_frames=4) is False


def test_independent_frames_scans_past_a_matching_stretch(make_bin, random_fields):
    # Block of 4. Slots 4-5 equal slots 0-1 (dark count data repeats frames by
    # chance), but slot 6 is fresh again: the run wrote 7 frames. Stopping at
    # the first stretch that matched would answer 4 and lose frames 4-6.
    fields = random_fields(7)
    fields[4:6] = fields[0:2]
    path = make_bin(fields)

    assert independent_frames(path, block_frames=4, chunk_frames=1) == 7
    assert independent_frames(path, block_frames=4, chunk_frames=2) == 7


def test_independent_frames_without_replay(make_bin, random_fields):
    path = make_bin(random_fields(8))
    assert independent_frames(path, block_frames=4) == 8
    # A file no longer than one block cannot replay.
    assert independent_frames(path, block_frames=8) == 8


def test_tail_is_replay_none_when_uncheckable(make_bin, random_fields):
    path = make_bin(random_fields(6))
    assert tail_is_replay(path, 6, block_frames=4) is None  # no tail
    assert tail_is_replay(path, 3, block_frames=4) is None  # shorter than a block


# --- turning a hitmap into a rate ---


def test_live_time_per_frame():
    # short_exposure: the fixed 9 us frame, whatever the shutter inside it.
    live, unit, _ = live_time_per_frame(MODE_COUNT, FIRMWARE_SHORT_EXPOSURE, 1e-6)
    assert (live, unit) == (9e-6, "cps")
    assert live_time_per_frame(MODE_COUNT, FIRMWARE_SHORT_EXPOSURE, 0)[0] == 9e-6

    live, unit, _ = live_time_per_frame(MODE_TIMESTAMP, FIRMWARE_LONG_EXPOSURE, 1e-6)
    assert live == pytest.approx(10e-6)
    assert unit == "Hz"

    assert live_time_per_frame(MODE_COUNT, "unknown", 1e-6)[0] is None


def test_timestamp_rate_capped_at_camera_frame_rate():
    # Every frame fired: the rate is 1 / 9 us = 111 kHz, not 1 / shutter.
    live, _, _ = live_time_per_frame(MODE_TIMESTAMP, FIRMWARE_SHORT_EXPOSURE, 4e-6)
    rate = photon_rate(np.full((32, 32), 1000.0), 1000, live)
    assert rate.max() == pytest.approx(1 / 9e-6)


def test_photon_rate():
    hitmap = np.full((32, 32), 10.0)
    np.testing.assert_allclose(photon_rate(hitmap, 100, 1e-6), 1e5)
    assert photon_rate(hitmap, 100, None) is None
    assert photon_rate(hitmap, 0, 1e-6) is None

    # Per-pixel frame counts: a quadrant with no frames stays 0, not inf.
    frames = np.full((32, 32), 100)
    frames[:16, :16] = 0
    rate = photon_rate(hitmap, frames, 1e-6)
    assert np.all(rate[:16, :16] == 0)
    assert np.all(np.isfinite(rate))


def test_peak_occupancy():
    hitmap = np.zeros((32, 32))
    hitmap[5, 7] = 30
    hitmap[20, 1] = 10
    assert peak_occupancy(hitmap, 60) == (0.5, 5, 7)
    assert peak_occupancy(hitmap, 0) is None


def test_color_limits():
    assert color_limits(np.array([[1.0, 4.0], [2.0, 3.0]])) == (1.0, 4.0)
    # Flat map: widened so the scale is drawable.
    assert color_limits(np.zeros((2, 2))) == (0.0, 1.0)
    # Non-finite values are ignored, not propagated.
    assert color_limits(np.array([1.0, np.nan, 5.0, np.inf])) == (1.0, 5.0)


# --- the 64x64 full-sensor map ---


# The SPADs of a 2x2 macropixel are indexed CLOCKWISE -- S0 S1 / S3 S2 -- as
# dapkel documents and tests (dapkel/tests/test_spad_geometry.py): S1 is S0's
# horizontal neighbour, S3 its vertical one, S2 its diagonal one. Spelled out
# here independently of the source.
EXPECTED_LAYOUT = {"S0C": (0, 0), "S1C": (0, 1), "S2C": (1, 1), "S3C": (1, 0)}


def test_spad_layout_is_clockwise():
    assert SPAD_LAYOUT == EXPECTED_LAYOUT


def test_stitch_puts_each_quadrant_on_its_own_cells():
    quads = {
        tag: (np.full((32, 32), float(i + 1)), 100 * (i + 1))
        for i, tag in enumerate(EXPECTED_LAYOUT)
    }

    hitmap, frames = stitch_quadrants(quads)

    assert hitmap.shape == frames.shape == (64, 64)
    # Top-left macropixel, read off by position, not through SPAD_LAYOUT:
    assert hitmap[0, 0] == 1  # S0: top left
    assert hitmap[0, 1] == 2  # S1: top right -- horizontal neighbour
    assert hitmap[1, 1] == 3  # S2: bottom right -- diagonal
    assert hitmap[1, 0] == 4  # S3: bottom left -- vertical neighbour
    assert frames[1, 1] == 300 and frames[1, 0] == 400
    # And everywhere else, the same pattern repeats per macropixel.
    np.testing.assert_array_equal(hitmap[1::2, 0::2], 4)
    np.testing.assert_array_equal(hitmap[1::2, 1::2], 3)


def test_stitch_keeps_a_quadrants_pixels_in_order():
    s2 = np.arange(32 * 32, dtype=float).reshape(32, 32)
    quads = {tag: (np.zeros((32, 32)), 1) for tag in EXPECTED_LAYOUT}
    quads["S2C"] = (s2, 1)

    hitmap, _ = stitch_quadrants(quads)

    # S2's pixel (r, c) is sensor pixel (2r + 1, 2c + 1).
    np.testing.assert_array_equal(hitmap[1::2, 1::2], s2)
    assert hitmap[2 * 5 + 1, 2 * 12 + 1] == s2[5, 12]
