"""What the hardware tabs share: chip settings, the camera claim, run records.

Single Acquisition and Chain Acquisition used to carry their own copies of the
same blocks -- the chip-config dialog and arithmetic, the bias box, the button
row, the firmware/Power Mgt gating and the metadata dictionary -- so every fix
had to be made twice and occasionally was made once. They live here now, and
Live View uses the parts that apply to it.

This file can also be imported as a module and contains:

    * SettingsDialog - chip-config bits and the Kelpie_v2.exe folder.

    * chip_config_from_state - the chip_config integer for a set of bits.

    * make_bias_spin / make_action_row - widgets both acquisition tabs show.

    * metadata_settings - the tab's half of a run's metadata.json record.

    * planned_names / existing_outputs / next_free_index - what a run would
    write, which of it is already on disk, and where numbering is free.

    * FpgaTabMixin - firmware, the FPGA label, Run readiness and the claim on
    the camera, for any tab that starts the vendor exes.
"""

from __future__ import annotations

import os
import re

from PyQt5.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from dapkel_rtp.functions.timing import FRAME_READOUT_S

from ._paths import BITFILE_NAME, FIRMWARE_LONG_EXPOSURE, FIRMWARE_SHORT_EXPOSURE
from .firmware_store import (
    firmware_metadata,
    is_custom,
    label_of,
    timing_of,
)
from .fpga_state import FPGA
from .worker import CLK_SHIFT, NBITS

# Microseconds, for the spin boxes; functions.timing owns the value.
FRAME_READOUT_US = FRAME_READOUT_S * 1e6

# What the Exposure box means, per firmware. Under short_exposure the frame is
# a fixed 9 µs and the shutter opens inside it, so a value above 9 µs is not a
# longer exposure -- it is meaningless, hence the cap. Under long_exposure the
# firmware adds the 9 µs readout to whatever the shutter time is.
EXP_UI = {
    FIRMWARE_SHORT_EXPOSURE: {
        "label": "Shutter:",
        "maximum": FRAME_READOUT_US,
        "tip": (
            "How long the shutter is open inside the fixed 9 µs frame, set\n"
            "directly: whatever you enter here is what the register gets,\n"
            "e.g. 0.2 µs → 200 ns. Readout takes the rest of the frame:\n"
            "readout = 9 µs - shutter, so the frame is 9 µs regardless.\n"
            "Capped at 9 µs because a longer shutter has nowhere to go in\n"
            "this firmware -- switch to long_exposure for that.\n"
            "(Requires external_frame_trigger OFF in Settings -- that's a\n"
            "separate SMA hardware-sync feature.)"
        ),
    },
    FIRMWARE_LONG_EXPOSURE: {
        "label": "Shutter X:",
        "maximum": 1_000_000.0,
        "tip": (
            "How long the shutter is open, set directly. This firmware adds\n"
            "9 µs of readout on top, so the frame is X + 9 µs and the run\n"
            "takes correspondingly longer -- watch the frame time shown\n"
            "beside this box before starting a long acquisition.\n"
            "(Requires external_frame_trigger OFF in Settings -- that's a\n"
            "separate SMA hardware-sync feature.)"
        ),
    },
}

FIRMWARE_TIP = (
    "Which FPGA bitstream to load. Changing this reprograms the FPGA\n"
    "immediately, exactly as changing the program does -- the bitstream is\n"
    "only loaded by Power Mgt, so a selection that has not been programmed\n"
    "would be a claim about a combo box rather than about the hardware.\n"
    "\n"
    "short_exposure: the frame is always 9 µs; the shutter opens for part\n"
    "of it (50-500 ns in practice).\n"
    "long_exposure: the frame is shutter + 9 µs.\n"
    "\n"
    "\"Add custom firmware…\" at the bottom of the list adds another .bit\n"
    "(an external-APD build, say). It is copied into this install's\n"
    "firmware folder and listed here from then on, with the timing model\n"
    "you chose for it. \"Remove custom firmware…\" deletes that copy.\n"
    "\n"
    "Recorded in metadata.json together with the bitstream's SHA-256."
)

BIAS_TIP = (
    "SPAD bias voltage, for the record only -- the app cannot set it, you\n"
    "still dial it on the supply. Written to metadata.json, which is the\n"
    "first time this number has been recorded anywhere machine-readable\n"
    "(until now it lived only in folder names like '22V').\n"
    "Set it to 0 to leave it blank in the record rather than guess."
)

# The chip-config bits every hardware tab starts from.
DEFAULT_CHIP_STATE = {
    "chip_debug": False,
    "chip_timing": True,
    "clk_shift": False,
    "chip_artif_rdout": False,
    "single_shot_noise": False,
    "memory_select0": False,
    "memory_select1": False,
    "debug_last_row": False,
    "external_frame_trigger": False,
}

# Bit position of each chip_config flag. clk_shift is not one of them: it is
# passed to Power Mgt separately (worker.CLK_SHIFT). Bit 3 is reserved.
_CHIP_BITS = {
    "chip_debug": 0,
    "chip_timing": 1,
    "chip_artif_rdout": 2,
    "single_shot_noise": 4,
    "memory_select0": 5,
    "memory_select1": 6,
    "debug_last_row": 7,
    "external_frame_trigger": 8,
}


def chip_config_from_state(state: dict) -> int:
    """The chip_config integer Kelpie_v2.exe takes, from the ticked bits."""
    value = 0
    for key, bit in _CHIP_BITS.items():
        if state.get(key):
            value |= 1 << bit
    return value


# ---------------------------------------------------------------------------
# Settings dialog  (chip configuration + exe directory)
# ---------------------------------------------------------------------------


class SettingsDialog(QDialog):
    """Chip-config bits and Kelpie_v2.exe directory."""

    _BITS = [
        ("chip_debug",        "chip_debug"),
        ("chip_timing",       "chip_timing  (external trigger)"),
        ("clk_shift",         "clk_shift"),
        ("chip_artif_rdout",  "chip_artif_rdout"),
        ("single_shot_noise", "single_shot_noise"),
        ("memory_select0",    "memory_select0"),
        ("memory_select1",    "memory_select1"),
        ("debug_last_row",    "debug_last_row"),
        ("external_frame_trigger", "external_frame_trigger  (wait for SMA sync trigger)"),
    ]

    # Extra guidance for bits whose behavior isn't obvious from the label
    # alone; shown as a tooltip on that checkbox specifically.
    _TOOLTIPS = {
        "external_frame_trigger": (
            "When checked: each frame's acquisition starts on an external\n"
            "trigger pulse (SMA input) instead of free-running. With N\n"
            "frames set, the acquisition only completes once you've supplied\n"
            "N trigger pulses -- each pulse must be spaced >9 µs apart from\n"
            "the last (to let one frame's readout finish before the next\n"
            "trigger arrives). Exposure time itself can be set as low as 5 ns.\n"
            "When unchecked: free-running as before, same ~5 ns exposure floor."
        ),
    }

    def __init__(self, chip_state: dict, exe_dir: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(320)
        root = QVBoxLayout(self)

        # ---- Chip configuration (each row is a full QCheckBox — entire row clickable) ----
        chip_grp = QGroupBox("Chip Configuration")
        chip_lay = QVBoxLayout(chip_grp)

        self._cbs: dict = {}
        for key, label in self._BITS:
            cb = QCheckBox(label)
            cb.setChecked(bool(chip_state.get(key, False)))
            cb.toggled.connect(self._refresh_label)
            if key in self._TOOLTIPS:
                cb.setToolTip(self._TOOLTIPS[key])
            self._cbs[key] = cb
            chip_lay.addWidget(cb)

        config_row = QHBoxLayout()
        config_row.addWidget(QLabel("chip_config ="))
        self._config_label = QLabel()
        self._config_label.setStyleSheet(
            "font-family: Consolas, monospace; font-weight: bold;"
        )
        config_row.addWidget(self._config_label)
        config_row.addStretch()
        chip_lay.addLayout(config_row)
        root.addWidget(chip_grp)

        # ---- Exe directory ----
        exe_grp = QGroupBox("Kelpie_v2.exe Directory")
        exe_lay = QHBoxLayout(exe_grp)
        self._exe_edit = QLineEdit(exe_dir)
        exe_btn = QPushButton("Browse…")
        exe_btn.setFixedWidth(75)
        exe_btn.clicked.connect(self._browse_exe)
        exe_lay.addWidget(self._exe_edit)
        exe_lay.addWidget(exe_btn)
        root.addWidget(exe_grp)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)

        self._refresh_label()

    def _browse_exe(self):
        d = QFileDialog.getExistingDirectory(
            self, "Select Kelpie_v2.exe Directory", self._exe_edit.text()
        )
        if d:
            self._exe_edit.setText(d)

    def _refresh_label(self):
        self._config_label.setText(str(self.chip_config()))

    def chip_state(self) -> dict:
        return {k: cb.isChecked() for k, cb in self._cbs.items()}

    def chip_config(self) -> int:
        return chip_config_from_state(self.chip_state())

    def exe_dir(self) -> str:
        return self._exe_edit.text()


# ---------------------------------------------------------------------------
# Widgets both acquisition tabs show
# ---------------------------------------------------------------------------


def make_bias_spin() -> QDoubleSpinBox:
    spin = QDoubleSpinBox()
    spin.setRange(0.0, 100.0)
    spin.setDecimals(2)
    spin.setValue(22.0)
    spin.setSuffix(" V")
    spin.setSpecialValueText("")  # 0 shows blank → null on record
    spin.setFixedWidth(90)
    spin.setToolTip(BIAS_TIP)
    return spin


def make_action_row(run_text: str, run_tip: str):
    """The Power Mgt / Run / Abort row: ``(layout, pwr, run, abort)``."""
    row = QHBoxLayout()

    pwr = QPushButton("⚡  Power Mgt")
    pwr.setObjectName("pwr_btn")
    pwr.setFixedHeight(46)
    pwr.setFixedWidth(150)
    pwr.setToolTip("Initialise FPGA via Kelpie_v2_pwr_mgt.exe")

    run = QPushButton(run_text)
    run.setObjectName("run_btn")
    run.setFixedHeight(46)
    run.setEnabled(False)
    run.setToolTip(run_tip)

    abort = QPushButton("■   Abort")
    abort.setObjectName("abort_btn")
    abort.setFixedHeight(46)
    abort.setFixedWidth(130)
    abort.setEnabled(False)

    row.addWidget(pwr)
    row.addWidget(run)
    row.addWidget(abort)
    return row, pwr, run, abort


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------


def missing_bitstream_message(firmware: str, cwd: str) -> str:
    folder = os.path.join(cwd, "bitfile")
    if is_custom(firmware):
        return (
            f"ERROR: the custom firmware {label_of(firmware)} has no "
            f"{BITFILE_NAME} in {folder}. Add it again."
        )
    return (
        f"ERROR: no {BITFILE_NAME} for {firmware}, and none in the "
        f"legacy folder either. Put one in {folder}."
    )


def fallback_message(firmware: str) -> str:
    # The selection cannot be honoured, so say so rather than let the log
    # imply the requested firmware was loaded.
    return (
        f"  ! no bitstream at params/camera/{firmware}/bitfile/"
        f"{BITFILE_NAME} — falling back to the legacy one. The "
        "firmware in metadata.json is then your selection, not an "
        "observation."
    )


def fpga_label_text() -> str:
    """Say what is actually loaded, not what is selected."""
    if FPGA.loaded is None:
        return "FPGA: not programmed this session"
    program, firmware = FPGA.loaded
    return f"FPGA: {label_of(firmware)} · {os.path.basename(program)}"


# ---------------------------------------------------------------------------
# The run record
# ---------------------------------------------------------------------------


def metadata_settings(
    firmware: str, chip_state: dict, bias: float, program_path: str
) -> dict:
    """The half of a run's record only the tab knows.

    The worker fills in everything it passed to the exe, so nothing here can
    disagree with what was actually run. See 'functions.metadata'.
    """
    loaded = FPGA.loaded
    return {
        "program_file": program_path,
        **firmware_metadata(
            firmware, loaded[1] if loaded is not None else None
        ),
        "chip_config_bits": dict(chip_state),
        # 0 shows blank in the box and means "not recorded" -- better an
        # empty slot than a number nobody checked.
        "bias_voltage_v": bias if bias > 0 else None,
        "power_management": {
            "ran": loaded is not None,
            "program_file": (
                os.path.basename(loaded[0]) if loaded is not None else None
            ),
            "firmware_version": (
                timing_of(loaded[1]) if loaded is not None else None
            ),
            "firmware_name": (
                label_of(loaded[1]) if loaded is not None else None
            ),
            "clk_shift": CLK_SHIFT,
            "nbits": NBITS,
        },
    }


# ---------------------------------------------------------------------------
# Not overwriting data
# ---------------------------------------------------------------------------


def planned_names(prefix: str, tag: str, start: int, count: int) -> list[str]:
    """The '.bin' names a run of *count* files from index *start* writes."""
    return [f"{prefix}_{tag}{i}.bin" for i in range(start, start + count)]


def _names_in(folder: str) -> set[str]:
    """File names in *folder*, case-folded (Windows names ignore case)."""
    try:
        return {name.casefold() for name in os.listdir(folder)}
    except OSError:
        return set()


def existing_outputs(folder: str, names: list[str]) -> list[str]:
    """Which of *names* are already files in *folder*."""
    present = _names_in(folder)
    return [name for name in names if name.casefold() in present]


def next_free_index(
    folder: str, prefix: str, tag: str, taken: set[str] | None = None
) -> int:
    """One past the highest index of ``<prefix>_<tag><i>.bin`` in *folder*.

    *taken* adds names that are not on disk yet but will be (an earlier job of
    the same chain), case-folded.
    """
    pattern = re.compile(
        re.escape(f"{prefix}_{tag}".casefold()) + r"(\d+)\.bin"
    )
    highest = 0
    for name in _names_in(folder) | (taken or set()):
        match = pattern.fullmatch(name)
        if match:
            highest = max(highest, int(match.group(1)))
    return highest + 1


def ask_about_existing(parent, clashes: list[str], free_start: int | None):
    """Ask what to do when a run would write over existing files.

    Returns 'renumber', 'overwrite' or None (cancel). *free_start* is the
    index renumbering would start from, or None when renumbering is not
    offered.
    """
    shown = "\n".join(clashes[:8]) + (
        f"\n… and {len(clashes) - 8} more" if len(clashes) > 8 else ""
    )
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Warning)
    box.setWindowTitle("Files already exist")
    box.setText(
        f"{len(clashes)} file(s) this run would write already exist and would "
        "be overwritten. The exe does not shorten an existing file, so a "
        "shorter new file would also keep the old run's frames at its end."
    )
    box.setDetailedText(shown)
    renumber = None
    if free_start is not None:
        renumber = box.addButton(
            f"Number from {free_start} instead", QMessageBox.AcceptRole
        )
    overwrite = box.addButton("Overwrite them", QMessageBox.DestructiveRole)
    box.addButton(QMessageBox.Cancel)
    box.setDefaultButton(renumber or box.button(QMessageBox.Cancel))
    box.exec_()
    clicked = box.clickedButton()
    if renumber is not None and clicked is renumber:
        return "renumber"
    if clicked is overwrite:
        return "overwrite"
    return None


# ---------------------------------------------------------------------------
# Firmware, readiness and the claim on the camera
# ---------------------------------------------------------------------------


class FpgaTabMixin:
    """Shared behaviour of a tab that programs the FPGA and runs the exes.

    The tab provides: ``HW_NAME`` (its name, for the claim on the camera),
    ``firmware_combo``, ``fpga_label``, ``pwr_btn``, a run button returned by
    '_run_button', ``_worker`` / ``_pwr_worker``, and '_ready_program' (the
    program path Run needs to be loaded, or None).
    """

    HW_NAME = "?"

    # -- what the tab provides -------------------------------------------

    def _run_button(self):
        return self.run_btn

    def _ready_program(self) -> str | None:
        raise NotImplementedError

    # -- firmware ----------------------------------------------------------

    def _firmware(self) -> str:
        """The selected firmware key -- which bitstream (see firmware_store)."""
        return self.firmware_combo.key()

    def _timing(self) -> str:
        """The timing model the selected firmware follows."""
        return timing_of(self._firmware()) or FIRMWARE_SHORT_EXPOSURE

    def _firmware_missing(self) -> bool:
        """True when the selected firmware is a custom one that is gone."""
        return timing_of(self._firmware()) is None

    # -- state ----------------------------------------------------------------

    def _busy(self) -> bool:
        """This tab's own worker or Power Mgt has not reported back yet.

        Read from the workers' 'done' flag, not isRunning(): inside the
        finished handler the thread may still be returning.
        """
        return any(
            w is not None and not w.done
            for w in (self._worker, self._pwr_worker)
        )

    def _refresh_fpga_label(self):
        self.fpga_label.setText(fpga_label_text())

    def _refresh_readiness(self):
        """Enable Power Mgt and Run for what is true right now.

        Run needs the FPGA to hold this tab's program and firmware, no other
        tab to be using the camera, and the firmware to still exist. Nothing
        changes while this tab's own work is running -- its finished handler
        calls this again.
        """
        self._refresh_fpga_label()
        if self._busy():
            return
        run = self._run_button()
        other = FPGA.busy_for(self.HW_NAME)
        if other is not None:
            self.pwr_btn.setEnabled(False)
            run.setEnabled(False)
            run.setToolTip(f"{other} is using the camera.")
            return
        self.pwr_btn.setEnabled(True)
        if self._firmware_missing():
            run.setEnabled(False)
            run.setToolTip(
                f"The firmware {label_of(self._firmware())} is no longer in "
                "the firmware folder. Choose another one."
            )
            return
        ready = FPGA.loaded == (self._ready_program(), self._firmware())
        run.setEnabled(ready)
        run.setToolTip(
            ""
            if ready
            else "The FPGA does not hold this program and firmware — run "
            "Power Mgt before acquiring."
        )

    def _on_fpga_changed(self):
        """Another tab reprogrammed the FPGA: stop claiming it is ready.

        Deliberately does not reprogram — two tabs reacting to the same signal
        would race to drive one board. Reprogramming stays a consequence of a
        user action on the tab in front of them.
        """
        self._refresh_readiness()

    def _on_busy_changed(self):
        self._refresh_readiness()

    # -- the claim ------------------------------------------------------------

    def _claim(self) -> bool:
        """Take the camera for this tab; say who has it when that fails."""
        if FPGA.claim(self.HW_NAME):
            return True
        self._report_busy(FPGA.owner)
        return False

    def _release(self):
        FPGA.release(self.HW_NAME)

    def _report_busy(self, owner: str | None):
        """Tell the user another tab has the camera (each tab says it its way)."""
        raise NotImplementedError
