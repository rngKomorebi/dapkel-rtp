import numpy as np
import pytest

from conftest import encode_frames
from dapkel_rtp.functions.data_quality import (
    MODE_COUNT,
    MODE_TIMESTAMP,
    VERDICT_FAIL,
    VERDICT_NA,
    VERDICT_PASS,
    VERDICT_SUSPECT,
    check_file,
    collect_time_codes,
    detect_tag,
    format_report,
    histogram_for_display,
    mode_for_bin,
    scan_bin_files,
    summarize,
)


@pytest.mark.parametrize(
    "name, tag",
    [
        ("data_ORT12.bin", "ORT"),
        ("data_ort3.bin", "ORT"),
        (r"D:\run\SPDC_ORC1.bin", "ORC"),
        ("x_ORS0S1_3.bin", "ORS0S1"),
        ("run_coincs0s2_7.bin", "coincS0S2"),
        ("SORTED.bin", None),  # 'ORT' inside a word is not a tag
        ("random.bin", None),
        ("", None),
    ],
)
def test_detect_tag(name, tag):
    assert detect_tag(name) == tag


def test_mode_for_bin():
    assert mode_for_bin("a_S1C2.bin") == (MODE_COUNT, "S1C")
    assert mode_for_bin("a_C3T2.bin") == (MODE_TIMESTAMP, "C3T")
    assert mode_for_bin("nothing.bin") == (None, None)


def test_scan_bin_files_sorts_naturally(tmp_path):
    for name in ("d_ORT10.bin", "d_ORT2.bin", "d_ORT1.bin", "notes.txt"):
        (tmp_path / name).write_bytes(bytes(2048 * 3))

    entries = scan_bin_files(str(tmp_path))

    assert [e["name"] for e in entries] == ["d_ORT1.bin", "d_ORT2.bin", "d_ORT10.bin"]
    assert entries[0]["frames"] == 3
    assert entries[0]["mode"] == MODE_TIMESTAMP


def test_scan_bin_files_rejects_missing_folder(tmp_path):
    with pytest.raises(NotADirectoryError):
        scan_bin_files(str(tmp_path / "nope"))


def stuck_fields(nframes):
    """Even rows on one valid code, odd rows empty - a TDC that is not timing.

    The empty rows keep the frame's words from all being identical, which
    would make it a dead frame rather than a stuck one.
    """
    fields = np.zeros((nframes, 32, 32), dtype=np.uint32)
    fields[:, 0::2, :] = (300 << 4) | 9  # coarse 300, fine 9 -> code 2391
    return fields


def test_healthy_timestamp_file_passes(make_bin, random_fields):
    path = make_bin(random_fields(4), name="run_ORT1.bin")

    summary = check_file(path)

    assert summary["verdict"] == VERDICT_PASS
    assert summary["mode"] == MODE_TIMESTAMP
    assert summary["mode_source"] == "name"
    assert summary["frames_with_data"] == 4


def test_stuck_tdc_fails(make_bin):
    path = make_bin(stuck_fields(4), name="run_ORT1.bin")

    summary = check_file(path)

    assert summary["verdict"] == VERDICT_FAIL
    assert summary["unique"] == 1
    assert summary["top_code"] == 2391


def test_count_file_gets_no_verdict(make_bin, random_fields):
    path = make_bin(random_fields(2), name="run_ORC1.bin")
    assert check_file(path)["verdict"] == VERDICT_NA


def test_unknown_program_gets_no_verdict_unless_stated(make_bin, random_fields):
    path = make_bin(random_fields(2), name="untagged.bin")
    assert check_file(path)["verdict"] == VERDICT_NA

    stated = check_file(path, mode=MODE_TIMESTAMP)
    assert stated["verdict"] == VERDICT_PASS
    assert stated["mode_source"] == "stated"


def test_empty_file_fails(make_bin, dead_frame):
    path = make_bin(raw=dead_frame * 3, name="run_ORT1.bin")
    summary = check_file(path)
    assert summary["verdict"] == VERDICT_FAIL
    assert summary["frames_with_data"] == 0


def test_single_pixel_histogram(make_bin, random_fields):
    fields = random_fields(3)
    path = make_bin(fields)

    pooled = collect_time_codes(path)
    one = collect_time_codes(path, pixel=(4, 9))

    assert one["hist"].sum() == pooled["pixel_valid"][4, 9]
    with pytest.raises(ValueError, match="32x32"):
        collect_time_codes(path, pixel=(32, 0))


def test_abort_stops_between_chunks(make_bin, random_fields):
    path = make_bin(random_fields(4))
    calls = []

    result = collect_time_codes(
        path,
        chunk_frames=1,
        progress=lambda done, total: calls.append((done, total)),
        should_abort=lambda: len(calls) >= 2,
    )

    assert result["aborted"]
    assert result["frames_read"] == 2
    assert calls == [(1, 4), (2, 4)]


def test_encoder_roundtrip_guard():
    # If the encoder in conftest drifted, every test above would be checking
    # the encoder against itself. Pin one byte layout by hand: pixel (0, 0)
    # is the high field of channel 0's word 0, i.e. bytes 0..3 of the file.
    fields = np.zeros((1, 32, 32), dtype=np.uint32)
    fields[0, 0, 0] = 0x3FFF
    raw = encode_frames(fields)
    assert raw[:4] == bytes([0x0F, 0xFF, 0xC0, 0x00])
    assert raw[4:] == bytes(len(raw) - 4)


# --- the verdict, from histograms built by hand ---


def result_from_hist(counts: dict, frames=1000):
    """A 'collect_time_codes' result holding exactly these per-code counts."""
    hist = np.zeros(8185, dtype=np.int64)
    for code, n in counts.items():
        hist[code] = n
    return {
        "hist": hist,
        "pixel_valid": np.ones((32, 32), dtype=np.int64),
        "frames_read": frames,
        "frames_with_data": frames,
        "frames_in_file": frames,
        "pixel": None,
        "filepath": "run_ORT1.bin",
        "aborted": False,
    }


def test_quantiles_are_exact_on_a_per_code_histogram():
    # 1 code at 10, 98 at 20, 1 at 30: the 1st percentile is the 1st of 100
    # codes, 10; the 99th is the 99th, still 20.
    s = summarize(result_from_hist({10: 1, 20: 98, 30: 1}), MODE_TIMESTAMP)
    assert (s["p1"], s["median"], s["p99"]) == (10, 20, 20)
    assert s["n_codes"] == 100
    assert s["mean"] == pytest.approx(20.0)


@pytest.mark.parametrize(
    "unique, verdict",
    [(3, VERDICT_FAIL), (4, VERDICT_FAIL), (5, VERDICT_SUSPECT), (15, VERDICT_SUSPECT)],
)
def test_few_distinct_codes(unique, verdict):
    # Equal shares, so only the number of distinct codes decides.
    codes = {200 + 100 * i: 100 for i in range(unique)}
    assert summarize(result_from_hist(codes), MODE_TIMESTAMP)["verdict"] == verdict


def test_one_dominant_code_is_suspect():
    codes = {100 + 10 * i: 10 for i in range(40)}  # 40 codes, 400 counts
    codes[500] = 600  # 60 % of 1000
    s = summarize(result_from_hist(codes), MODE_TIMESTAMP)
    assert s["verdict"] == VERDICT_SUSPECT
    assert "60.0%" in s["reason"]


def test_narrow_spread_is_suspect():
    codes = {1000 + i: 50 for i in range(40)}  # 40 codes, all within 40
    s = summarize(result_from_hist(codes), MODE_TIMESTAMP)
    assert s["verdict"] == VERDICT_SUSPECT
    assert s["spread"] < 128


def test_too_few_codes_gets_no_verdict():
    codes = {100 + 50 * i: 1 for i in range(50)}  # 50 codes, under 100
    s = summarize(result_from_hist(codes), MODE_TIMESTAMP)
    assert s["verdict"] == VERDICT_NA
    assert "too few" in s["reason"]


def test_frames_with_data_but_no_timestamp_fails(make_bin):
    # Even rows hold coarse 1 / fine 8 -- code 0, not a valid one -- and odd
    # rows are empty. By rows, because a word carries two neighbouring pixels
    # of one row: filling alternate columns would make every word the same,
    # which is a dead frame. So the frames vary and carry data, but no pixel
    # recorded a timestamp.
    fields = np.zeros((3, 32, 32), dtype=np.uint32)
    fields[:, ::2, :] = (1 << 4) | 8
    path = make_bin(fields, name="run_ORT1.bin")

    summary = check_file(path)

    assert summary["frames_with_data"] == 3
    assert summary["n_codes"] == 0
    assert summary["verdict"] == VERDICT_FAIL


def test_histogram_for_display_keeps_every_count():
    hist = np.zeros(100, dtype=np.int64)
    hist[5] = 3
    hist[12] = 4
    edges, values = histogram_for_display(hist, bins=4)
    # Codes 5..12 span 8; four columns two codes wide, starting at 5.
    np.testing.assert_array_equal(edges, [5, 7, 9, 11, 13])
    np.testing.assert_array_equal(values, [3, 0, 0, 4])
    assert values.sum() == hist.sum()

    edges, values = histogram_for_display(np.zeros(10, dtype=np.int64))
    assert edges.size == values.size == 0


def test_format_report_states_the_verdict(make_bin, random_fields):
    path = make_bin(random_fields(4), name="run_ORT1.bin")
    text = format_report(check_file(path))
    lines = text.splitlines()
    assert len(lines) == 6
    assert lines[0].startswith("file     run_ORT1.bin")
    assert "tag ORT" in lines[0]
    assert lines[-1].startswith("verdict  PASS")
