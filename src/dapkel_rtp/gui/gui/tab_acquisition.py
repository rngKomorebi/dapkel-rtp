"""Tab 1 — Acquisition (compact layout).

The output folder is the primary, prominent control. All other acquisition
parameters live in a compact single-row toolbar. Chip configuration is
accessed via the Settings dialog (rarely changed in practice).

What this tab shares with Chain Acquisition -- the settings dialog, the button
row, the firmware gating, the run record, the overwrite check -- is in
'acquisition_common'.
"""

import glob
import os

from PyQt5.QtWidgets import (
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from dapkel_rtp.functions.timing import CLK_PERIOD

from ._paths import FIRMWARE_LONG_EXPOSURE, functions_dir, programs_dir
from .acquisition_common import (
    DEFAULT_CHIP_STATE,
    EXP_UI,
    FIRMWARE_TIP,
    FRAME_READOUT_US,
    FpgaTabMixin,
    SettingsDialog,
    ask_about_existing,
    chip_config_from_state,
    existing_outputs,
    fallback_message,
    make_action_row,
    make_bias_spin,
    metadata_settings,
    missing_bitstream_message,
    next_free_index,
    planned_names,
)
from .firmware_store import label_of, resolve_bitstream
from .firmware_widgets import FirmwareCombo
from .fpga_state import FPGA
from .widgets import FRAMES_TIP_BLOCK, TimedProgressBar, make_nframes_combo
from .worker import AcquisitionWorker, PowerMgtWorker

# Kept importable from here: other modules and scripts imported them from this
# tab before 'acquisition_common' existed.
__all__ = [
    "AcquisitionTab",
    "EXP_UI",
    "FIRMWARE_TIP",
    "FRAME_READOUT_US",
    "SettingsDialog",
]


# ---------------------------------------------------------------------------
# Acquisition tab
# ---------------------------------------------------------------------------


class AcquisitionTab(FpgaTabMixin, QWidget):
    HW_NAME = "Single Acquisition"

    def __init__(self):
        super().__init__()
        self._worker: AcquisitionWorker | None = None
        self._pwr_worker: PowerMgtWorker | None = None
        # Files the running acquisition asked for and has written so far --
        # what the progress bar's text counts through.
        self._nacq = 0
        self._files_done = 0
        self._chip_state: dict = dict(DEFAULT_CHIP_STATE)
        self._exe_dir = functions_dir()
        # What is loaded on the FPGA is shared state, not this tab's -- Live
        # View and the chain tab reprogram it too (see fpga_state). Only the
        # in-flight request is local.
        self._pwr_mgt_pending_state: tuple[str, str] | None = None
        self._build_ui()
        self._populate_programs()
        self._on_exp_context_change()
        # Connected after the initial population settles, so app startup
        # doesn't auto-trigger a Power Mgt run before the user does anything.
        self.program_combo.currentIndexChanged.connect(self._on_program_change)
        self.firmware_combo.firmwareChanged.connect(self._on_firmware_change)
        for spin in (self.exp_spin, self.nacq_spin):
            spin.valueChanged.connect(self._refresh_frame_label)
        self.nframes_combo.currentIndexChanged.connect(self._refresh_frame_label)
        FPGA.changed.connect(self._on_fpga_changed)
        FPGA.busy_changed.connect(self._on_busy_changed)

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setSpacing(10)
        root.setContentsMargins(10, 10, 10, 10)

        # ---- Output folder (prominent) ----
        out_grp = QGroupBox("Output Folder")
        out_lay = QHBoxLayout(out_grp)
        out_lay.setContentsMargins(8, 6, 8, 8)
        self.folder_edit = QLineEdit()
        self.folder_edit.setPlaceholderText(
            "Select output folder for .bin files…"
        )
        self.folder_edit.setMinimumHeight(32)
        self.browse_btn = QPushButton("Browse…")
        self.browse_btn.setFixedWidth(90)
        self.browse_btn.setFixedHeight(32)
        self.browse_btn.clicked.connect(self._browse_folder)
        out_lay.addWidget(self.folder_edit)
        out_lay.addWidget(self.browse_btn)
        root.addWidget(out_grp)

        # ---- Compact params row ----
        params = QHBoxLayout()
        params.setSpacing(8)

        params.addWidget(QLabel("Program:"))
        self.program_combo = QComboBox()
        self.program_combo.setMinimumWidth(130)
        params.addWidget(self.program_combo)

        params.addWidget(QLabel("Frames:"))
        # 16 384 = 2 x REPLAY_BLOCK_FRAMES, so the file holds exactly what was
        # asked for: the readout's 16 MiB quantum is filled and no slot is a
        # replay of an earlier one (which is what a 10 000-frame run gets).
        self.nframes_combo = make_nframes_combo()
        self.nframes_combo.setToolTip(
            "Frames per .bin file.\n" + FRAMES_TIP_BLOCK
        )
        params.addWidget(self.nframes_combo)

        params.addWidget(QLabel("#Acq:"))
        self.nacq_spin = QSpinBox()
        self.nacq_spin.setRange(1, 100_000)
        self.nacq_spin.setValue(10)
        self.nacq_spin.setFixedWidth(70)
        params.addWidget(self.nacq_spin)

        self.exp_label = QLabel("Shutter:")
        params.addWidget(self.exp_label)
        self.exp_spin = QDoubleSpinBox()
        self.exp_spin.setRange(0.0, FRAME_READOUT_US)
        self.exp_spin.setDecimals(3)
        self.exp_spin.setValue(0.0)
        self.exp_spin.setSuffix(" µs")
        self.exp_spin.setFixedWidth(110)
        params.addWidget(self.exp_spin)

        params.addWidget(QLabel("File:"))
        self.filename_edit = QLineEdit("data")
        self.filename_edit.setFixedWidth(90)
        self.filename_edit.setToolTip(
            "Output filename prefix. The program tag and the file number\n"
            "follow it: 'data' with program ORT gives data_ORT1.bin,\n"
            "data_ORT2.bin, …"
        )
        params.addWidget(self.filename_edit)

        start_num_label = QLabel("Start#:")
        start_num_label.setMinimumWidth(start_num_label.sizeHint().width())
        params.addWidget(start_num_label)
        self.start_num_spin = QSpinBox()
        self.start_num_spin.setRange(1, 1_000_000)
        self.start_num_spin.setValue(1)
        self.start_num_spin.setFixedWidth(80)
        self.start_num_spin.setToolTip(
            "Number to start the filename suffix from. Leave at 1 for a\n"
            "fresh run, or set to one past your last file (e.g. 535 if you\n"
            "stopped at data_ORT534.bin) to continue an interrupted run.\n"
            "If any file the run would write already exists, Run asks\n"
            "before overwriting it and offers the next free number."
        )
        params.addWidget(self.start_num_spin)

        params.addStretch()

        self.settings_btn = QPushButton("⚙  Settings")
        self.settings_btn.setFixedWidth(120)
        self.settings_btn.clicked.connect(self._open_settings)
        params.addWidget(self.settings_btn)

        root.addLayout(params)

        # ---- Firmware / derived frame time / bias ----
        # Second row rather than more widgets in the first: the firmware is rig
        # state (one bitstream is loaded at a time), the frame time is derived
        # from it, and the bias is a note for the record. Grouping them keeps
        # the cause next to its effect.
        fw_row = QHBoxLayout()
        fw_row.setSpacing(8)

        fw_row.addWidget(QLabel("Firmware:"))
        self.firmware_combo = FirmwareCombo()
        self.firmware_combo.setMinimumWidth(200)
        self.firmware_combo.setToolTip(FIRMWARE_TIP)
        fw_row.addWidget(self.firmware_combo)

        self.frame_label = QLabel()
        self.frame_label.setObjectName("monoLabel")
        self.frame_label.setToolTip(
            "One frame's length, derived from the firmware and the shutter\n"
            "time — and the run's total camera time at the current frame\n"
            "count. Worth a glance before a long acquisition: it is the\n"
            "number that says whether a run takes 0.1 s or 100 s."
        )
        fw_row.addWidget(self.frame_label)

        fw_row.addSpacing(16)
        fw_row.addWidget(QLabel("Bias:"))
        self.bias_spin = make_bias_spin()
        fw_row.addWidget(self.bias_spin)

        fw_row.addStretch()

        self.fpga_label = QLabel()
        self.fpga_label.setObjectName("mutedLabel")
        fw_row.addWidget(self.fpga_label)

        root.addLayout(fw_row)

        # ---- Power management / Run / Abort ----
        btn_row, self.pwr_btn, self.run_btn, self.abort_btn = make_action_row(
            "▶   Run Acquisition", "Run Power Mgt first to activate acquisition"
        )
        self.pwr_btn.clicked.connect(self._run_pwr_mgt)
        self.run_btn.clicked.connect(self._run)
        self.abort_btn.clicked.connect(self._abort)
        root.addLayout(btn_row)

        # ---- Progress ----
        # Height comes from TimedProgressBar._MIN_HEIGHT, which is sized to the
        # bar's own font; pinning it here clipped the text when that font grew.
        self.progress_bar = TimedProgressBar()
        root.addWidget(self.progress_bar)

        # ---- Log ----
        self.log_edit = QTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setMinimumHeight(320)
        root.addWidget(self.log_edit, stretch=1)

    def _populate_programs(self):
        prog_dir = programs_dir()
        if os.path.isdir(prog_dir):
            for fp in sorted(
                glob.glob(os.path.join(prog_dir, "program_*.txt"))
            ):
                self.program_combo.addItem(os.path.basename(fp), userData=fp)
            for i in range(self.program_combo.count()):
                if "ORT" in self.program_combo.itemText(i):
                    self.program_combo.setCurrentIndex(i)
                    break
        self.folder_edit.setText(os.path.join(functions_dir(), "data"))

    def _browse_folder(self):
        start = self.folder_edit.text() or functions_dir()
        d = QFileDialog.getExistingDirectory(
            self, "Select Output Folder", start
        )
        if d:
            self.folder_edit.setText(d)

    def _open_settings(self):
        dlg = SettingsDialog(self._chip_state, self._exe_dir, parent=self)
        if dlg.exec_() == QDialog.Accepted:
            self._chip_state = dlg.chip_state()
            self._exe_dir = dlg.exe_dir()

    # ------------------------------------------------------------------
    # Firmware, exposure semantics and derived timing
    # ------------------------------------------------------------------

    def _ready_program(self) -> str | None:
        return self.program_combo.currentData()

    def _report_busy(self, owner):
        self._log(f"{owner} is using the camera — stop it there first.")

    def _on_firmware_change(self, _key: str = ""):
        """Relabel the shutter box for the new firmware, then reprogram.

        Both halves matter: the same register means a different thing in each
        firmware, and the bitstream is only loaded by Power Mgt, so a selection
        that has not been programmed is not yet true of the hardware.
        """
        clamped = self._on_exp_context_change()
        self._on_program_change()
        if clamped is not None:
            # Logged after the reprogram, not before: _run_pwr_mgt clears the
            # log, which would swallow this. Never silently -- the operator
            # entered a number and got another one.
            before, after = clamped
            self._log(
                f"Shutter time capped at {after:.3f} µs by "
                f"{label_of(self._firmware())} (was {before:.3f} µs)."
            )

    def _on_exp_context_change(self) -> tuple[float, float] | None:
        """Apply the current firmware's meaning to the shutter box.

        Returns ``(before, after)`` when the new cap moved the value, so the
        caller can report it, else None.
        """
        ui = EXP_UI[self._timing()]
        self.exp_label.setText(ui["label"])
        self.exp_spin.setToolTip(ui["tip"])
        before = self.exp_spin.value()
        self.exp_spin.setMaximum(ui["maximum"])
        after = self.exp_spin.value()
        self._refresh_frame_label()
        self._refresh_fpga_label()
        return (before, after) if after != before else None

    def _refresh_frame_label(self):
        """Show the derived frame length and the run's total camera time."""
        shutter_us = self.exp_spin.value()
        frame_us = (
            shutter_us + FRAME_READOUT_US
            if self._timing() == FIRMWARE_LONG_EXPOSURE
            else FRAME_READOUT_US
        )
        total_s = (
            frame_us
            * 1e-6
            * self.nframes_combo.currentData()
            * self.nacq_spin.value()
        )
        self.frame_label.setText(
            f"frame = {frame_us:.3f} µs   ·   run = {total_s:.4g} s camera time"
        )

    # ------------------------------------------------------------------
    # Power management
    # ------------------------------------------------------------------

    def _on_program_change(self, _idx: int = 0):
        """Auto-run Power Mgt whenever the program or firmware actually
        changes, since the FPGA must be reprogrammed for either; Power Mgt
        is no longer something you have to remember to click first."""
        if self._busy():
            return  # an acquisition or a Power Mgt run is in flight
        if FPGA.busy_for(self.HW_NAME) is not None:
            self._refresh_readiness()
            return  # another tab is using the camera; do not reprogram it

        program_path = self.program_combo.currentData()
        if program_path is None:
            return

        if (program_path, self._firmware()) == FPGA.loaded:
            self._refresh_readiness()
        else:
            self._run_pwr_mgt()

    def _run_pwr_mgt(self):
        program_path = self.program_combo.currentData()
        if not program_path or not os.path.isfile(program_path):
            self._log("ERROR: Program file not found.")
            return

        firmware = self._firmware()
        name = label_of(firmware)
        cwd, bitfile, _, fell_back = resolve_bitstream(firmware)
        if bitfile is None:
            self._log(missing_bitstream_message(firmware, cwd))
            return
        if not self._claim():
            return

        self._set_controls_enabled(False)
        self.log_edit.clear()
        self._log(f"--- Power management initialisation ({name}) ---")
        if fell_back:
            self._log(fallback_message(firmware))
        self._log(f"  bitstream: {bitfile}")

        self._pwr_mgt_pending_state = (program_path, firmware)
        self._pwr_worker = PowerMgtWorker(self._exe_dir, program_path, cwd)
        self._pwr_worker.log.connect(self._log)
        self._pwr_worker.finished.connect(self._on_pwr_mgt_finished)
        self._pwr_worker.start()

    def _on_pwr_mgt_finished(self, success: bool, msg: str):
        if success:
            FPGA.set_loaded(*self._pwr_mgt_pending_state)
        else:
            # A failed or interrupted Power Mgt leaves the FPGA in a state
            # nobody knows; claiming the old program would be a guess.
            FPGA.clear()
        self._log(("✓ " if success else "✗ ") + msg)
        self._log("-" * 60)
        self._set_controls_enabled(True)
        self._release()
        self._refresh_readiness()

    def _set_controls_enabled(self, enabled: bool):
        """The controls that must not move while this tab drives the camera."""
        for w in (
            self.pwr_btn,
            self.program_combo,
            self.firmware_combo,
            self.folder_edit,
            self.browse_btn,
            self.settings_btn,
        ):
            w.setEnabled(enabled)
        if not enabled:
            self.run_btn.setEnabled(False)

    # ------------------------------------------------------------------
    # Running
    # ------------------------------------------------------------------

    def _run(self):
        program_path = self.program_combo.currentData()
        if not program_path or not os.path.isfile(program_path):
            self._log("ERROR: Program file not found.")
            return
        if self._firmware_missing():
            self._log(
                f"ERROR: the firmware {label_of(self._firmware())} is no longer "
                "in the firmware folder. Choose another one."
            )
            self._refresh_readiness()
            return
        if FPGA.loaded != (program_path, self._firmware()):
            self._log("The FPGA does not hold this program — run Power Mgt.")
            self._refresh_readiness()
            return

        program_tag = os.path.splitext(os.path.basename(program_path))[
            0
        ].replace("program_", "")
        folder = os.path.abspath(self.folder_edit.text().strip())
        prefix = self.filename_edit.text() or "data"
        nacq = self.nacq_spin.value()
        start_index = self.start_num_spin.value()

        clashes = existing_outputs(
            folder, planned_names(prefix, program_tag, start_index, nacq)
        )
        if clashes:
            free = next_free_index(folder, prefix, program_tag)
            answer = ask_about_existing(self, clashes, free)
            if answer is None:
                self._log("Not started: the files already exist.")
                return
            if answer == "renumber":
                start_index = free
                self.start_num_spin.setValue(free)

        if not self._claim():
            return

        chip_config = chip_config_from_state(self._chip_state)
        exposure_time = round(self.exp_spin.value() * 1e-6 / CLK_PERIOD)

        params = {
            "exe_dir": self._exe_dir,
            "chip_config": chip_config,
            "exposure_time": exposure_time,
            "nframes": self.nframes_combo.currentData(),
            "nacq": nacq,
            "folder": folder,
            "filename": prefix,
            "program_tag": program_tag,
            "start_index": start_index,
            "metadata": metadata_settings(
                self._firmware(),
                self._chip_state,
                self.bias_spin.value(),
                program_path,
            ),
        }

        self._set_controls_enabled(False)
        self.abort_btn.setEnabled(True)
        self._nacq = params["nacq"]
        self._files_done = 0
        self.progress_bar.begin(f"file 1/{self._nacq}")
        self.log_edit.clear()
        meta = params["metadata"]
        self._log(
            f"Starting {params['nacq']} × {params['nframes']} frames"
            f"  |  chip_config={chip_config}"
            f"  |  shutter={exposure_time} clks ({self.exp_spin.value():.3f} µs)"
        )
        self._log(
            f"Firmware: {meta['firmware_name']} "
            f"({meta['firmware_version']} timing)  |  "
            f"{self.frame_label.text().replace(chr(183), '|')}  |  bias="
            + (
                f"{meta['bias_voltage_v']:g} V"
                if meta["bias_voltage_v"] is not None
                else "not recorded"
            )
        )
        self._log(f"Output : {params['folder']}")
        self._log(
            f"Program: {os.path.basename(program_path)}  (tag={program_tag})"
        )
        self._log(
            f"Files  : {params['filename']}_{program_tag}{params['start_index']}"
            f".bin .. {params['filename']}_{program_tag}"
            f"{params['start_index'] + params['nacq'] - 1}.bin"
        )
        self._log("-" * 60)

        self._worker = AcquisitionWorker(params)
        self._worker.log.connect(self._log)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished.connect(self._on_finished)
        self._worker.start()

    def _abort(self):
        if self._worker:
            self._worker.abort()
            self._log("Abort requested…")

    def _on_progress(self, pct: int):
        """One more file on disk: advance the bar and name the next one.

        The worker emits after each file, so the count here is files finished;
        the one now running is the next, unless that was the last.
        """
        self._files_done += 1
        running = min(self._files_done + 1, self._nacq)
        self.progress_bar.set_prefix(f"file {running}/{self._nacq}")
        self.progress_bar.setValue(pct)

    def _on_finished(self, success: bool, msg: str):
        self.abort_btn.setEnabled(False)
        self._log("-" * 60)
        self._log(("✓ " if success else "✗ ") + msg)
        if success:
            self.progress_bar.setValue(100)
            self.progress_bar.end(f"{self._nacq} file(s) complete")
        else:
            # The value stays where it got to, so the text says how far.
            self.progress_bar.end(
                f"stopped after {self._files_done}/{self._nacq} file(s)"
            )
        self._set_controls_enabled(True)
        self._release()
        # Run comes back only if the FPGA still holds this program -- not
        # unconditionally, which let a run start on whatever another tab had
        # loaded meanwhile.
        self._refresh_readiness()

    def _log(self, msg: str):
        self.log_edit.append(msg)
        sb = self.log_edit.verticalScrollBar()
        sb.setValue(sb.maximum())
