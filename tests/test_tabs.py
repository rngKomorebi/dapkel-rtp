"""The tabs' state machines, driven with fake workers.

Every worker class a tab can start is replaced before the tab is built, so
nothing here starts Kelpie_v2.exe or Kelpie_v2_pwr_mgt.exe: a fake worker only
records that it was made, and the test decides when and how it finishes.
"""

import os
from types import SimpleNamespace

import numpy as np
import pytest
from PyQt5.QtCore import QObject, Qt, pyqtSignal

from dapkel_rtp.gui.gui import (
    main_window,
    tab_acquisition,
    tab_chain_acquisition,
    tab_live_view,
)
from dapkel_rtp.gui.gui._paths import FIRMWARE_SHORT_EXPOSURE, programs_dir
from dapkel_rtp.gui.gui.fpga_state import FPGA

SHORT = FIRMWARE_SHORT_EXPOSURE


def program(tag):
    """The shipped program file's path, as the tabs' combo boxes hold it."""
    return os.path.join(programs_dir(), f"program_{tag}.txt")


class _Fake(QObject):
    """What every fake worker shares: started, never running on its own."""

    def __init__(self):
        super().__init__()
        self.done = False
        self.calls = []

    def start(self):
        self.calls.append("start")

    def isRunning(self):
        return not self.done

    def abort(self):
        self.calls.append("abort")

    def kill(self):
        self.calls.append("kill")

    def wait(self, ms=None):
        return True


class FakePwr(_Fake):
    log = pyqtSignal(str)
    finished = pyqtSignal(bool, str)

    def __init__(self, exe_dir, program_file, cwd):
        super().__init__()
        self.program_file = program_file
        MADE.append(self)

    def finish(self, ok=True):
        self.done = True
        self.finished.emit(ok, "fake power management")


class FakeAcq(_Fake):
    log = pyqtSignal(str)
    progress = pyqtSignal(int)
    finished = pyqtSignal(bool, str)

    def __init__(self, params):
        super().__init__()
        self.params = params
        MADE.append(self)

    def finish(self, ok=True):
        self.done = True
        self.finished.emit(ok, "fake acquisition")


class FakeLive(_Fake):
    frame = pyqtSignal(object)
    stage = pyqtSignal(str)
    error = pyqtSignal(str)
    finished = pyqtSignal()

    def __init__(self, params):
        super().__init__()
        self.params = params
        MADE.append(self)

    def finish(self):
        self.done = True
        self.finished.emit()


MADE: list = []


@pytest.fixture
def fakes(qapp, monkeypatch):
    """No real worker can be made by any tab while a test runs."""
    MADE.clear()
    for module in (tab_acquisition, tab_chain_acquisition, tab_live_view):
        monkeypatch.setattr(module, "PowerMgtWorker", FakePwr)
    monkeypatch.setattr(tab_acquisition, "AcquisitionWorker", FakeAcq)
    monkeypatch.setattr(tab_chain_acquisition, "AcquisitionWorker", FakeAcq)
    monkeypatch.setattr(tab_live_view, "LiveViewWorker", FakeLive)
    FPGA.release_all()
    FPGA.clear()
    yield MADE
    FPGA.release_all()
    FPGA.clear()


def made(kind):
    return [w for w in MADE if isinstance(w, kind)]


# --- Chain Acquisition -------------------------------------------------------


def test_abort_during_a_reprogram_ends_the_chain_cleanly(fakes, tmp_path):
    tab = tab_chain_acquisition.ChainAcquisitionTab()
    tab.folder_edit.setText(str(tmp_path))
    tab._job_blocks[0].select_program_by_tag("S0C")  # auto Power Mgt
    made(FakePwr)[-1].finish()
    assert FPGA.loaded == (program("S0C"), SHORT)

    tab._on_add_job_clicked()
    tab._job_blocks[1].select_program_by_tag("S1C")
    tab._run_chain()
    made(FakeAcq)[-1].finish()  # job 1 done; job 2 needs S1C loaded
    reprogram = made(FakePwr)[-1]
    assert reprogram.program_file == program("S1C")

    tab._abort()
    reprogram.finish(ok=True)

    # The reprogram happened, so the other tabs must hear what is loaded...
    assert FPGA.loaded == (program("S1C"), SHORT)
    # ... and the chain is over: buttons back, Abort off, camera released.
    assert not tab.abort_btn.isEnabled()
    assert tab.pwr_btn.isEnabled()
    assert tab._add_btn.isEnabled()
    assert FPGA.owner is None
    assert len(made(FakeAcq)) == 1  # job 2 never started


def test_chain_locks_its_settings_while_running(fakes, tmp_path):
    tab = tab_chain_acquisition.ChainAcquisitionTab()
    tab.folder_edit.setText(str(tmp_path))
    FPGA.set_loaded(program("ORT"), SHORT)
    tab._refresh_readiness()

    tab._run_chain()

    for widget in (tab.folder_edit, tab.firmware_combo, tab.settings_btn, tab.browse_btn):
        assert not widget.isEnabled()
    params = made(FakeAcq)[-1].params
    assert params["folder"] == str(tmp_path)
    made(FakeAcq)[-1].finish()
    assert tab.folder_edit.isEnabled()


# --- Single Acquisition ------------------------------------------------------


def test_single_acquisition_asks_before_overwriting(fakes, tmp_path, monkeypatch):
    (tmp_path / "data_ORT1.bin").write_bytes(b"old run")
    tab = tab_acquisition.AcquisitionTab()
    tab.folder_edit.setText(str(tmp_path))
    FPGA.set_loaded(program("ORT"), SHORT)
    assert tab.run_btn.isEnabled()

    answers = iter([None, "renumber"])
    monkeypatch.setattr(
        tab_acquisition, "ask_about_existing", lambda *a: next(answers)
    )

    tab._run()  # cancelled
    assert made(FakeAcq) == []
    assert FPGA.owner is None

    tab._run()  # renumbered
    (acq,) = made(FakeAcq)
    assert acq.params["start_index"] == 2
    assert tab.start_num_spin.value() == 2
    assert FPGA.owner == tab.HW_NAME

    acq.finish()
    assert FPGA.owner is None
    assert tab.run_btn.isEnabled()


def test_run_follows_the_shared_state_not_a_private_copy(fakes, tmp_path):
    tab = tab_acquisition.AcquisitionTab()
    FPGA.set_loaded(program("ORT"), SHORT)
    assert tab.run_btn.isEnabled()

    # Another tab takes the camera: nothing here may start.
    FPGA.claim("Live View")
    assert not tab.run_btn.isEnabled()
    assert not tab.pwr_btn.isEnabled()
    FPGA.release("Live View")
    assert tab.run_btn.isEnabled()

    # Another tab loads a different program: Run needs Power Mgt again.
    FPGA.set_loaded(program("ORC"), SHORT)
    assert not tab.run_btn.isEnabled()


# --- Live View ---------------------------------------------------------------


def payload(shape, mode="count"):
    frames = 100 if shape == (32, 32) else np.full(shape, 100.0)
    out = {
        "hitmap": np.ones(shape),
        "frames": frames,
        "frames_read": 100,
        "frames_requested": 100,
        "mode": mode,
        "live_per_frame": 2e-7,
        "unit": "cps",
        "live_source": "test",
    }
    if shape == (64, 64):
        out["frames_by_tag"] = {t: 100 for t in ("S0C", "S1C", "S2C", "S3C")}
    return out


def test_live_view_reads_the_shared_fpga_state(fakes):
    tab = tab_live_view.LiveViewTab()
    orc = tab.program_combo.currentData()
    FPGA.set_loaded(orc, SHORT)
    assert tab.start_btn.isEnabled()
    # Loaded elsewhere: this tab used to keep believing its own copy.
    FPGA.set_loaded(program("ORT"), SHORT)
    assert not tab.start_btn.isEnabled()


def test_live_view_locks_its_selectors_while_running(fakes, tmp_path):
    tab = tab_live_view.LiveViewTab()
    tab.folder_edit.setText(str(tmp_path))
    FPGA.set_loaded(tab.program_combo.currentData(), SHORT)

    tab._start()

    (live,) = made(FakeLive)
    for widget in (tab.program_combo, tab.firmware_combo, tab.mode_combo, tab.pwr_btn):
        assert not widget.isEnabled()
    assert FPGA.owner == "Live View"
    assert live.params["folder"] == str(tmp_path)

    live.finish()
    assert tab.program_combo.isEnabled() and tab.start_btn.isEnabled()
    assert FPGA.owner is None


def test_mode_switch_during_power_mgt_enables_nothing(fakes):
    tab = tab_live_view.LiveViewTab()
    tab._run_pwr_mgt()
    assert made(FakePwr)
    assert not tab.mode_combo.isEnabled()

    tab._on_mode_change(1)  # as if the switch got through anyway

    assert not tab.start_btn.isEnabled()
    assert not tab.pwr_btn.isEnabled()


def test_ctrl_click_on_a_map_from_the_other_mode_masks_nothing(fakes, monkeypatch):
    tab = tab_live_view.LiveViewTab()
    tab.mode_combo.setCurrentIndex(1)
    tab._on_frame(payload((64, 64)))
    tab.mode_combo.setCurrentIndex(0)  # the 64x64 map is still on screen
    monkeypatch.setattr(
        tab_live_view.QApplication, "keyboardModifiers", lambda: Qt.ControlModifier
    )
    click = SimpleNamespace(
        inaxes=tab._plot_ax, button=1, xdata=50.0, ydata=50.0, dblclick=False
    )

    tab._on_press(click)

    assert tab.mask_window.shape == (32, 32)
    assert tab.mask_window.pixels() == []
    tab._on_frame(payload((32, 32)))  # used to raise IndexError here


def test_a_quadrant_without_data_is_left_out_of_the_stats(fakes):
    tab = tab_live_view.LiveViewTab()
    p = payload((64, 64))
    p["hitmap"] = np.full((64, 64), 10.0)
    p["frames"][1::2, 1::2] = 0  # S2C delivered nothing
    p["frames_by_tag"]["S2C"] = 0

    tab._on_frame(p)

    assert "no data from S2C" in tab.status_label.text()
    # Every measured pixel reads 10 / (100 frames x 0.2 us) = 5e5 cps, so
    # the mean is that rate. With the empty quadrant's zeros counted in, it
    # was three quarters of it, 3.75e5.
    title = tab._plot_ax.get_title()
    assert "mean 5e+05" in title and "median 5e+05" in title


# --- the main window ---------------------------------------------------------


class _RunningWorker:
    def __init__(self, stops_on_abort):
        self.calls = []
        self._stops = stops_on_abort

    def isRunning(self):
        return True

    def abort(self):
        self.calls.append("abort")

    def kill(self):
        self.calls.append("kill")

    def wait(self, ms):
        self.calls.append("wait")
        return self._stops or "kill" in self.calls

    def terminate(self):  # pragma: no cover - must never be called
        self.calls.append("terminate")


def test_closing_during_a_run_asks_then_stops_without_terminate(fakes, monkeypatch):
    window = main_window.MainWindow()
    stubborn = _RunningWorker(stops_on_abort=False)
    window._acq_tab._worker = stubborn
    monkeypatch.setattr(
        main_window.QMessageBox, "question", lambda *a, **k: main_window.QMessageBox.Yes
    )

    window.close()

    # Asked to stop, given time, then its exe killed -- never terminated.
    assert stubborn.calls == ["abort", "wait", "kill", "wait"]
    window._acq_tab._worker = None


def test_declining_the_close_keeps_the_run_going(fakes, monkeypatch):
    window = main_window.MainWindow()
    window.show()
    worker = _RunningWorker(stops_on_abort=True)
    window._live_tab._worker = worker
    monkeypatch.setattr(
        main_window.QMessageBox, "question", lambda *a, **k: main_window.QMessageBox.No
    )

    window.close()

    assert window.isVisible()
    assert worker.calls == []
    window._live_tab._worker = None
    window.close()
