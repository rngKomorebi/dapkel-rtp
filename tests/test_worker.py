"""The workers, driven without running a helper exe.

'subprocess.Popen' is replaced, so nothing is executed: the tests check the
command a worker builds, what it does with the result -- and that it never
starts the exe at all when an argument cannot reach it intact. The fake can
also write the '.bin' the real exe would have written, so the run record the
acquisition worker produces can be checked end to end.
"""

import functools
import json
import os
import subprocess
import threading

import pytest
from PyQt5 import QtCore

from conftest import encode_frames
from dapkel_rtp.functions import system_check
from dapkel_rtp.functions.metadata import METADATA_FILENAME
from dapkel_rtp.gui.gui import worker

DLL_NOT_FOUND = 0xC0000135


@pytest.fixture
def exe_dir(tmp_path):
    # The workers only check that the exe exists; it is never started.
    helpers = tmp_path / "helpers"
    helpers.mkdir()
    (helpers / "Kelpie_v2.exe").write_bytes(b"")
    (helpers / "Kelpie_v2_pwr_mgt.exe").write_bytes(b"")
    return str(helpers)


@pytest.fixture
def fake_popen(monkeypatch, random_fields):
    """Replace subprocess.Popen in the worker; record every command it gets.

    ``install(returncode, write_frames=0, hang=False, fail=None)``:
    *write_frames* writes that many frames to the .bin the command names, as
    Kelpie_v2.exe would; *hang* makes the process never finish on its own
    (only 'kill' ends it); *fail* is an OSError to raise instead of starting.
    """
    calls = []

    def install(returncode, write_frames=0, hang=False, fail=None):
        class FakePopen:
            def __init__(self, cmd, **kwargs):
                if fail is not None:
                    raise fail
                calls.append(cmd)
                self.returncode = None
                self._killed = False
                if write_frames and cmd[0].endswith("Kelpie_v2.exe"):
                    path = cmd[4] + cmd[5] + ".bin"
                    with open(path, "wb") as fh:
                        fh.write(encode_frames(random_fields(write_frames)))

            def communicate(self, timeout=None):
                if hang and not self._killed:
                    raise subprocess.TimeoutExpired("Kelpie", timeout)
                self.returncode = 1 if self._killed else returncode
                return "", ""

            def kill(self):
                self._killed = True

        monkeypatch.setattr(worker.subprocess, "Popen", FakePopen)
        return calls

    return install


@pytest.fixture
def western_code_page(monkeypatch):
    """Check arguments against cp1252 on every OS, not only on Windows."""
    monkeypatch.setattr(
        worker,
        "unpassable_argument",
        functools.partial(system_check.unpassable_argument, encoding="cp1252"),
    )


def acquisition(exe_dir, folder, metadata=None):
    params = {
        "exe_dir": exe_dir,
        "folder": folder,
        "filename": "data",
        "program_tag": "ORT",
        "nacq": 3,
        "start_index": 1,
        "chip_config": 2,
        "exposure_time": 40,
        "nframes": 1000,
    }
    if metadata is not None:
        params["metadata"] = metadata
    return worker.AcquisitionWorker(params)


def live_view(exe_dir, folder):
    return worker.LiveViewWorker(
        {
            "exe_dir": exe_dir,
            "folder": folder,
            "filename": "live",
            "mode_64": False,
            "hitmap_mode": "count",
            "nframes": 100,
            "exposure_time": 200,
            "chip_config": 0,
            "firmware_version": "short_exposure",
        }
    )


def finished_with(w):
    got = []
    w.finished.connect(lambda ok, msg: got.append((ok, msg)))
    w.run()  # synchronously, on this thread
    return got


def run_with_timeout(w, seconds=10.0):
    """Run a worker's loop on a plain thread; fail, not hang, if it never ends.

    Connect to the worker's signals with Qt.DirectConnection when using this:
    emitted from another thread, an ordinary connection is queued for an
    event loop that is not running here.
    """
    thread = threading.Thread(target=w.run, daemon=True)
    thread.start()
    thread.join(seconds)
    if thread.is_alive():
        w.kill()
        thread.join(5)
        pytest.fail(f"the worker was still running after {seconds} s")


# --- the acquisition worker --------------------------------------------------


def test_acquisition_explains_missing_runtime(exe_dir, tmp_path, fake_popen):
    calls = fake_popen(DLL_NOT_FOUND)

    got = finished_with(acquisition(exe_dir, str(tmp_path / "out")))

    assert len(calls) == 1  # stopped at the first failure
    ok, msg = got[0]
    assert not ok
    assert "could not start" in msg


def test_acquisition_refuses_unpassable_folder(
    exe_dir, tmp_path, fake_popen, western_code_page
):
    calls = fake_popen(0)

    got = finished_with(acquisition(exe_dir, str(tmp_path / "Сергей")))

    assert calls == []  # the exe was never started
    ok, msg = got[0]
    assert not ok
    assert "ANSI code page" in msg


def test_acquisition_passes_the_exe_its_arguments_in_order(
    exe_dir, tmp_path, fake_popen
):
    calls = fake_popen(0, write_frames=2)
    folder = str(tmp_path / "out")

    got = finished_with(acquisition(exe_dir, folder))

    assert got == [(True, "All 3 acquisitions complete.")]
    # Kelpie_v2.exe chip_config exposure nframes folder\ filename
    assert calls[0][1:] == ["2", "40", "1000", folder + os.sep, "data_ORT1"]
    assert [c[5] for c in calls] == ["data_ORT1", "data_ORT2", "data_ORT3"]


def test_acquisition_writes_its_run_record(exe_dir, tmp_path, fake_popen):
    fake_popen(0, write_frames=4)
    folder = tmp_path / "out"

    got = finished_with(
        acquisition(
            exe_dir,
            str(folder),
            metadata={"firmware_version": "short_exposure", "bias_voltage_v": 22.0},
        )
    )

    assert got[0][0]
    doc = json.loads((folder / METADATA_FILENAME).read_text(encoding="utf-8"))
    (run,) = doc["runs"]
    assert run["status"] == "completed"
    assert run["n_files_written"] == 3
    assert run["total_frames"] == 3000
    assert run["open_shutter_clks"] == 40
    assert run["mode"] == "timestamp"  # ORT
    assert run["file_index_range"] == [1, 3]
    assert run["bias_voltage_v"] == 22.0
    # The probe of the first file sees the 4 frames the fake wrote.
    assert run["readout"]["frame_slots_in_file"] == 4


def test_acquisition_killed_mid_file_is_recorded_as_aborted(
    exe_dir, tmp_path, fake_popen
):
    fake_popen(0, hang=True)
    folder = tmp_path / "out"
    w = acquisition(
        exe_dir, str(folder), metadata={"firmware_version": "short_exposure"}
    )
    got = []
    w.finished.connect(
        lambda ok, msg: got.append((ok, msg)), QtCore.Qt.DirectConnection
    )

    killer = threading.Timer(0.3, w.kill)
    killer.start()
    run_with_timeout(w)
    killer.cancel()

    ok, msg = got[0]
    assert not ok
    assert "Stopped" in msg
    # The file being written when the exe was killed is incomplete, so it is
    # not counted; the record says the run was aborted, not that it is
    # still running.
    (run,) = json.loads(
        (folder / METADATA_FILENAME).read_text(encoding="utf-8")
    )["runs"]
    assert run["status"] == "aborted"
    assert run["n_files_written"] == 0


def test_acquisition_reports_an_exe_that_cannot_start(
    exe_dir, tmp_path, fake_popen
):
    fake_popen(0, fail=PermissionError("Access is denied"))

    got = finished_with(acquisition(exe_dir, str(tmp_path / "out")))

    # Reported through 'finished' -- the tab's running state ends -- rather
    # than escaping run() and leaving the tab waiting for ever.
    ok, msg = got[0]
    assert not ok
    assert "Could not start Kelpie_v2.exe" in msg
    assert "Access is denied" in msg


# --- the live-view worker ----------------------------------------------------


def test_live_view_stops_instead_of_retrying_forever(exe_dir, tmp_path, fake_popen):
    calls = fake_popen(DLL_NOT_FOUND)
    w = live_view(exe_dir, str(tmp_path / "live"))
    errors = []
    w.error.connect(errors.append, QtCore.Qt.DirectConnection)

    run_with_timeout(w)  # fails, not hangs, if the failure were retried

    assert len(calls) == 1
    assert "could not start" in errors[-1]


def test_live_view_refuses_unpassable_folder(
    exe_dir, tmp_path, fake_popen, western_code_page
):
    calls = fake_popen(0)
    w = live_view(exe_dir, str(tmp_path / "Сергей"))
    errors = []
    w.error.connect(errors.append, QtCore.Qt.DirectConnection)

    run_with_timeout(w)

    assert calls == []
    assert "ANSI code page" in errors[-1]


def test_live_view_emits_a_hitmap_and_stops_on_abort(exe_dir, tmp_path, fake_popen):
    fake_popen(0, write_frames=5)
    w = live_view(exe_dir, str(tmp_path / "live"))
    frames = []

    def on_frame(payload):
        frames.append(payload)
        w.abort()  # one pass is enough

    w.frame.connect(on_frame, QtCore.Qt.DirectConnection)
    run_with_timeout(w)

    assert len(frames) == 1
    payload = frames[0]
    assert payload["hitmap"].shape == (32, 32)
    assert payload["frames"] == 5
    assert payload["frames_requested"] == 100
    # The rate divides by the 9 us frame, not the 1 us (200-tick) shutter.
    assert payload["live_per_frame"] == pytest.approx(9e-6)


def test_workers_report_done_before_finished(exe_dir, tmp_path, fake_popen):
    """The tabs read 'done' in their finished handler, not isRunning()."""
    fake_popen(0)
    w = worker.PowerMgtWorker(exe_dir, str(tmp_path / "program_ORC.txt"), str(tmp_path))
    seen = []
    w.finished.connect(lambda ok, msg: seen.append(w.done))
    w.run()
    assert seen == [True]
