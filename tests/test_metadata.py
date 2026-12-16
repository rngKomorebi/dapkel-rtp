import json
import os
import re

import numpy as np
import pytest

from conftest import encode_frames
from dapkel_rtp import __version__
from dapkel_rtp.functions.metadata import (
    FALLBACK_FILENAME,
    METADATA_FILENAME,
    build_run_record,
    file_names_for_run,
    new_run_id,
    probe_readout,
    read_runs,
    run_for_file,
    upsert_run,
)

SETTINGS = {
    "folder": "D:/data/run",
    "filename_prefix": "SPDC",
    "program_tag": "ORT",
    "mode": "timestamp",
    "start_index": 3,
    "nacq_requested": 5,
    "nframes": 1000,
    "open_shutter_clks": 200,  # 1 us
    "firmware_version": "long_exposure",
}


def record(run_id="r1", n_files=2, **kwargs):
    return build_run_record(
        SETTINGS,
        run_id=run_id,
        status="completed",
        started=1_790_000_000.0,
        finished=1_790_000_012.5,
        n_files_written=n_files,
        per_file_elapsed_s=[6.0, 6.5],
        **kwargs,
    )


def test_new_run_id_is_reproducible_and_folder_specific():
    a = new_run_id(1_790_000_000.0, "D:/a", "SPDC")
    assert a == new_run_id(1_790_000_000.0, "D:/a", "SPDC")
    assert a != new_run_id(1_790_000_000.0, "D:/b", "SPDC")
    assert re.fullmatch(r".+-[0-9a-f]{8}", a)


def test_build_run_record_derives_timing_and_files():
    rec = record()

    assert rec["open_shutter_time_s"] == pytest.approx(1e-6)
    assert rec["frame_acq_time_s"] == pytest.approx(10e-6)
    assert rec["total_frames"] == 2000
    assert rec["wallclock_time_s"] == pytest.approx(2000 * 10e-6)
    assert rec["wallclock_time_measured_s"] == 12.5
    assert rec["file_index_range"] == [3, 4]
    assert rec["per_file_elapsed_s"] == {"min": 6.0, "median": 6.25, "max": 6.5}
    assert rec["app_version"] == __version__
    assert file_names_for_run(rec) == ["SPDC_ORT3.bin", "SPDC_ORT4.bin"]


def test_build_run_record_survives_missing_settings():
    rec = build_run_record({}, run_id="r", status="running", started=0.0)
    assert rec["nframes"] == 0
    assert rec["file_index_range"] is None
    assert file_names_for_run(rec) == []


def test_upsert_appends_then_replaces(tmp_path):
    folder = str(tmp_path)
    upsert_run(folder, record("r1"))
    upsert_run(folder, record("r2"))
    upsert_run(folder, {**record("r1"), "status": "aborted"})

    runs = read_runs(folder)
    assert [r["run_id"] for r in runs] == ["r1", "r2"]
    assert runs[0]["status"] == "aborted"
    assert not list(tmp_path.glob("*.tmp"))


def test_upsert_never_overwrites_a_foreign_metadata_json(tmp_path):
    foreign = tmp_path / METADATA_FILENAME
    foreign.write_text('{"operator": "not ours"}', encoding="utf-8")

    written = upsert_run(str(tmp_path), record())

    assert written.endswith(FALLBACK_FILENAME)
    assert json.loads(foreign.read_text(encoding="utf-8")) == {"operator": "not ours"}
    assert [r["run_id"] for r in read_runs(str(tmp_path))] == ["r1"]


def test_run_for_file(tmp_path):
    upsert_run(str(tmp_path), record("r1"))
    assert run_for_file(str(tmp_path / "SPDC_ORT4.bin"))["run_id"] == "r1"
    assert run_for_file(str(tmp_path / "SPDC_ORT5.bin")) is None


def test_probe_readout_short_run(make_bin, random_fields, dead_frame):
    # 3 frames asked for, 2 surplus slots: under one block, so a dead tail.
    path = make_bin(raw=encode_frames(random_fields(3)) + dead_frame * 2)

    probe = probe_readout(path, 3)

    assert probe["frame_slots_in_file"] == 5
    # Never written, so not duplicates: the record must not call them both.
    assert probe["duplicate_tail_frames"] == 0
    assert probe["unwritten_tail_frames"] == 2
    assert probe["duplicate_tail_source_start"] is None
    assert probe["independent_frames"] == 3
    assert probe["verified"] is None
    assert "never wrote" in probe["note"]


def test_probe_readout_no_tail(make_bin, random_fields):
    path = make_bin(random_fields(3))
    probe = probe_readout(path, 3)
    assert probe["duplicate_tail_frames"] == 0
    assert "no slots past nframes" in probe["note"]


# --- the replay path, on a 4-frame "block" so the files stay tiny ---


@pytest.fixture
def block_of_4(monkeypatch):
    from dapkel_rtp.functions import hitmap, metadata

    monkeypatch.setattr(metadata, "REPLAY_BLOCK_FRAMES", 4)
    monkeypatch.setattr(
        metadata,
        "tail_is_replay",
        lambda path, n: hitmap.tail_is_replay(path, n, block_frames=4),
    )


def test_probe_readout_replayed_tail(make_bin, random_fields, block_of_4):
    # 6 frames asked for; slots 6-7 replay slots 2-3, one block back.
    fields = random_fields(6)
    path = make_bin(np.concatenate([fields, fields[2:4]]))

    probe = probe_readout(path, 6)

    assert probe["frame_slots_in_file"] == 8
    assert probe["independent_frames"] == 6
    assert probe["duplicate_tail_frames"] == 2
    assert probe["unwritten_tail_frames"] == 0
    assert probe["duplicate_tail_source_start"] == 2
    assert probe["verified"] is True
    assert "byte-exact replay" in probe["note"]


def test_probe_readout_tail_that_is_not_a_replay(make_bin, random_fields, block_of_4):
    path = make_bin(random_fields(8))
    probe = probe_readout(path, 6)
    assert probe["verified"] is False
    assert "NOT a byte-exact replay" in probe["note"]


def test_probe_readout_interrupted_file(make_bin, random_fields):
    # The exe stopped after 2 of the 5 frames asked for.
    probe = probe_readout(make_bin(random_fields(2)), 5)
    assert probe["independent_frames"] == 2
    assert probe["duplicate_tail_frames"] == probe["unwritten_tail_frames"] == 0


# --- the record ---


def test_unknown_firmware_is_recorded_as_unknown():
    rec = build_run_record(
        {**SETTINGS, "firmware_version": None},
        run_id="r",
        status="completed",
        started=0.0,
        n_files_written=1,
    )
    # Not silently short_exposure: that would write a 9 us frame and a wrong
    # camera time into the record of what may be a long-exposure run.
    assert rec["firmware_version"] is None
    assert rec["frame_acq_time_s"] is None
    assert rec["wallclock_time_s"] is None
    assert "unknown" in rec["frame_acq_time_source"]


def test_record_hashes_the_bitstream(tmp_path):
    import hashlib

    bit = tmp_path / "Kelpie_top.bit"
    bit.write_bytes(b"\x00\x09\x0f\xf0 not really a bitstream")
    rec = build_run_record(
        {**SETTINGS, "firmware_bitfile": str(bit)},
        run_id="r",
        status="completed",
        started=0.0,
    )
    assert rec["firmware_bitfile"] == "Kelpie_top.bit"
    assert rec["firmware_bitfile_sha256"] == hashlib.sha256(bit.read_bytes()).hexdigest()


def test_run_for_file_prefers_the_newest_run(tmp_path):
    older = {**record("old"), "started_utc": "2026-01-01T00:00:00.000Z"}
    newer = {**record("new"), "started_utc": "2026-02-01T00:00:00.000Z"}
    upsert_run(str(tmp_path), older)
    upsert_run(str(tmp_path), newer)
    assert run_for_file(str(tmp_path / "SPDC_ORT3.bin"))["run_id"] == "new"


# --- reading and writing the file ---


def test_newer_schema_version_is_kept(tmp_path):
    (tmp_path / METADATA_FILENAME).write_text(
        json.dumps({"schema_version": 5, "runs": []}), encoding="utf-8"
    )
    upsert_run(str(tmp_path), record())
    doc = json.loads((tmp_path / METADATA_FILENAME).read_text(encoding="utf-8"))
    assert doc["schema_version"] == 5


def test_hand_edited_schema_version_does_not_stop_the_record(tmp_path):
    (tmp_path / METADATA_FILENAME).write_text(
        json.dumps({"schema_version": "1.0", "runs": []}), encoding="utf-8"
    )
    upsert_run(str(tmp_path), record())
    assert [r["run_id"] for r in read_runs(str(tmp_path))] == ["r1"]


def test_foreign_utf16_file_is_left_alone(tmp_path):
    foreign = tmp_path / METADATA_FILENAME
    foreign.write_text('{"made by": "PowerShell"}', encoding="utf-16")

    written = upsert_run(str(tmp_path), record())

    assert written.endswith(FALLBACK_FILENAME)
    assert foreign.read_text(encoding="utf-16") == '{"made by": "PowerShell"}'
    assert [r["run_id"] for r in read_runs(str(tmp_path))] == ["r1"]


def test_read_runs_reads_both_files(tmp_path):
    folder = str(tmp_path)
    upsert_run(folder, record("r1"))
    # metadata.json becomes unreadable (a hand edit that broke it): the next
    # record goes to the fallback file...
    (tmp_path / METADATA_FILENAME).write_text("{ broken", encoding="utf-8")
    upsert_run(folder, record("r2"))
    # ... and once it is repaired, both files' runs are read.
    (tmp_path / METADATA_FILENAME).write_text(
        json.dumps({"schema_version": 1, "runs": [record("r1")]}), encoding="utf-8"
    )
    assert sorted(r["run_id"] for r in read_runs(folder)) == ["r1", "r2"]


def test_neither_file_readable_raises_and_overwrites_nothing(tmp_path):
    for name in (METADATA_FILENAME, FALLBACK_FILENAME):
        (tmp_path / name).write_text("not json", encoding="utf-8")
    with pytest.raises(OSError, match="neither"):
        upsert_run(str(tmp_path), record())
    for name in (METADATA_FILENAME, FALLBACK_FILENAME):
        assert (tmp_path / name).read_text(encoding="utf-8") == "not json"


def test_replace_is_retried_while_the_file_is_locked(tmp_path, monkeypatch):
    from dapkel_rtp.functions import metadata

    real_replace = os.replace
    attempts = []

    def locked_twice(src, dst):
        attempts.append(dst)
        if len(attempts) <= 2:
            raise PermissionError(13, "in use by another program")
        real_replace(src, dst)

    monkeypatch.setattr(metadata.os, "replace", locked_twice)
    monkeypatch.setattr(metadata.time, "sleep", lambda s: None)

    upsert_run(str(tmp_path), record())

    assert len(attempts) == 3
    assert [r["run_id"] for r in read_runs(str(tmp_path))] == ["r1"]
    assert not list(tmp_path.glob("*.tmp"))


def test_a_lock_that_never_clears_raises_and_leaves_no_temp_file(
    tmp_path, monkeypatch
):
    from dapkel_rtp.functions import metadata

    def always_locked(src, dst):
        raise PermissionError(13, "in use by another program")

    monkeypatch.setattr(metadata.os, "replace", always_locked)
    monkeypatch.setattr(metadata, "REPLACE_RETRY_S", 0.0)

    with pytest.raises(PermissionError):
        upsert_run(str(tmp_path), record())
    assert not list(tmp_path.glob("*.tmp"))
