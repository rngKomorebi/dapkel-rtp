"""Tab — Chain Acquisition.

Runs a sequence of acquisition jobs into one shared output folder.
Each job picks a different SPAD program; files are named by program tag,
so all four SxC types coexist flat in the folder.

Typical use: DCR measurement — stack S0C / S1C / S2C / S3C blocks, hit Run.

Everything a chain depends on beyond the job rows -- the folder, the firmware,
the chip settings, the exe folder and the bias -- is read once when Run is
pressed, and those controls are locked until the chain ends, so one chain
cannot mix folders or firmware. What it shares with Single Acquisition is in
'acquisition_common'.
"""

import glob
import os

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from dapkel_rtp.functions.timing import CLK_PERIOD

from ._paths import (
    FIRMWARE_LONG_EXPOSURE,
    FIRMWARE_SHORT_EXPOSURE,
    functions_dir,
    programs_dir,
)
from .acquisition_common import (
    DEFAULT_CHIP_STATE,
    EXP_UI,
    FIRMWARE_TIP,
    FRAME_READOUT_US,
    FpgaTabMixin,
    SettingsDialog,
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


# Program categories — checked in order; first match wins
_PROG_CATEGORIES = [
    ("Counting",            lambda tag: tag.endswith("C") and "OR" not in tag),
    ("Timestamps",          lambda tag: tag.endswith("T") and "OR" not in tag),
    ("First photon / OR",   lambda tag: "OR" in tag),
    ("Coincidences",        lambda tag: "coinc" in tag.lower()),
    ("Other",               lambda tag: True),
]


def _prog_tag(filename: str) -> str:
    """Extract the tag from a program filename, e.g. 'program_S0C.txt' → 'S0C'."""
    return os.path.splitext(filename)[0].replace("program_", "")


def _populate_program_combo(combo: "QComboBox", programs: list) -> None:
    """Fill *combo* with programs grouped under non-selectable category headers."""
    # Bucket by category, preserving order
    buckets: dict[str, list] = {label: [] for label, _ in _PROG_CATEGORIES}
    for name, path in programs:
        tag = _prog_tag(name)
        for label, test in _PROG_CATEGORIES:
            if test(tag):
                buckets[label].append((name, path))
                break

    for label, _ in _PROG_CATEGORIES:
        items = buckets[label]
        if not items:
            continue
        # Non-selectable section header
        combo.addItem(f"  {label}")
        header_idx = combo.count() - 1
        combo.model().item(header_idx).setEnabled(False)
        for name, path in items:
            combo.addItem(f"    {name}", userData=path)


# ---------------------------------------------------------------------------
# Single job row widget
# ---------------------------------------------------------------------------

class JobBlock(QFrame):
    """One acquisition job row — program selector + per-job parameters."""

    remove_requested = pyqtSignal(object)  # emits self

    def __init__(self, programs: list, parent=None):
        super().__init__(parent)
        # The timing model of the selected firmware -- all a job needs to know.
        self._timing = FIRMWARE_SHORT_EXPOSURE
        # Background and border come from the 'JobBlock' rule in style.make_qss.

        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 5, 8, 5)
        lay.setSpacing(8)

        self._num_label = QLabel("#")
        self._num_label.setFixedWidth(24)
        self._num_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._num_label.setObjectName("mutedMono")
        lay.addWidget(self._num_label)

        self.program_combo = QComboBox()
        self.program_combo.setMinimumWidth(170)
        _populate_program_combo(self.program_combo, programs)
        lay.addWidget(self.program_combo)

        lay.addWidget(QLabel("Frames:"))
        # 16 384 = 2 x REPLAY_BLOCK_FRAMES: fills the readout's 16 MiB quantum
        # exactly, so no slot in the file is a replay. Same default as the
        # Acquisition tab.
        self.nframes_combo = make_nframes_combo()
        self.nframes_combo.setToolTip(
            "Frames per .bin file for this job.\n" + FRAMES_TIP_BLOCK
        )
        lay.addWidget(self.nframes_combo)

        self.exp_label = QLabel("Shutter:")
        lay.addWidget(self.exp_label)
        self.exp_spin = QDoubleSpinBox()
        self.exp_spin.setRange(0.0, FRAME_READOUT_US)
        self.exp_spin.setDecimals(3)
        self.exp_spin.setValue(0.0)
        self.exp_spin.setSuffix(" µs")
        self.exp_spin.setFixedWidth(110)
        lay.addWidget(self.exp_spin)

        # Per job, because each job sets its own shutter time and under
        # long_exposure that changes how long the job takes.
        self.frame_label = QLabel()
        self.frame_label.setFixedWidth(150)
        self.frame_label.setObjectName("monoLabel")
        lay.addWidget(self.frame_label)

        lay.addWidget(QLabel("#Files:"))
        self.nacq_spin = QSpinBox()
        self.nacq_spin.setRange(1, 100_000)
        self.nacq_spin.setValue(10)
        self.nacq_spin.setFixedWidth(70)
        lay.addWidget(self.nacq_spin)

        lay.addWidget(QLabel("Prefix:"))
        self.prefix_edit = QLineEdit("data")
        self.prefix_edit.setFixedWidth(80)
        self.prefix_edit.setToolTip("Filename prefix for this job (e.g. 'data' → data_S0C1.bin)")
        lay.addWidget(self.prefix_edit)

        start_num_label = QLabel("Start#:")
        start_num_label.setMinimumWidth(start_num_label.sizeHint().width())
        lay.addWidget(start_num_label)
        self.start_num_spin = QSpinBox()
        self.start_num_spin.setRange(1, 1_000_000)
        self.start_num_spin.setValue(1)
        self.start_num_spin.setFixedWidth(70)
        self.start_num_spin.setToolTip(
            "Number to start this job's filename suffix from. Leave at 1\n"
            "for a fresh run, or set to one past your last file (e.g. 535\n"
            "if you stopped at data_S0C534.bin) to continue. If any file a\n"
            "job would write already exists, or two jobs would write the\n"
            "same file, Run asks before overwriting and offers to renumber."
        )
        lay.addWidget(self.start_num_spin)

        lay.addStretch()

        rm_btn = QPushButton("×")
        rm_btn.setFixedSize(26, 26)
        rm_btn.setToolTip("Remove this job")
        rm_btn.clicked.connect(lambda: self.remove_requested.emit(self))
        lay.addWidget(rm_btn)

        for spin in (self.exp_spin, self.nacq_spin):
            spin.valueChanged.connect(self._refresh_frame_label)
        self.nframes_combo.currentIndexChanged.connect(self._refresh_frame_label)
        self.set_timing(self._timing)

    def set_number(self, n: int):
        self._num_label.setText(str(n))

    def set_timing(self, timing: str) -> float | None:
        """Apply a timing model's meaning to this job's shutter box.

        *timing* is 'short_exposure' or 'long_exposure' -- for a custom
        firmware, the model it was added with. The register is the same in both
        but the frame it sits in is not, so the label, the tooltip and the cap
        all move with it. Returns the shutter value if it had to be clamped,
        else None, so the tab can say so rather than silently changing a number
        the operator typed.
        """
        self._timing = timing
        ui = EXP_UI[timing]
        self.exp_label.setText(ui["label"])
        self.exp_spin.setToolTip(ui["tip"])
        before = self.exp_spin.value()
        self.exp_spin.setMaximum(ui["maximum"])
        after = self.exp_spin.value()
        self._refresh_frame_label()
        return after if after != before else None

    def frame_acq_time_us(self) -> float:
        """This job's frame length under the currently selected firmware."""
        if self._timing == FIRMWARE_LONG_EXPOSURE:
            return self.exp_spin.value() + FRAME_READOUT_US
        return FRAME_READOUT_US

    def _refresh_frame_label(self):
        frame_us = self.frame_acq_time_us()
        total_s = (
            frame_us
            * 1e-6
            * self.nframes_combo.currentData()
            * self.nacq_spin.value()
        )
        self.frame_label.setText(f"{frame_us:.3f} µs/frm · {total_s:.4g} s")

    def copy_from(self, other: "JobBlock") -> None:
        """Take every parameter from *other*, numbering on from its files.

        Used when appending a job: a chain is nearly always the same
        measurement repeated with one thing varied, so the previous job is a
        far better starting point than the defaults. Copies the program too —
        changing that one combo is the usual single edit. Start# continues
        after the previous job's last file, so two jobs that end up with the
        same program and prefix do not write the same file names.
        """
        self.program_combo.setCurrentIndex(other.program_combo.currentIndex())
        self.nframes_combo.setCurrentIndex(other.nframes_combo.currentIndex())
        self.exp_spin.setValue(other.exp_spin.value())
        self.nacq_spin.setValue(other.nacq_spin.value())
        self.prefix_edit.setText(other.prefix_edit.text())
        self.start_num_spin.setValue(
            other.start_num_spin.value() + other.nacq_spin.value()
        )
        self._refresh_frame_label()

    def select_program_by_tag(self, tag: str) -> bool:
        """Select the first selectable program whose filename contains *tag*."""
        model = self.program_combo.model()
        for i in range(self.program_combo.count()):
            if model.item(i).isEnabled() and tag in self.program_combo.itemText(i):
                self.program_combo.setCurrentIndex(i)
                return True
        return False

    def job_params(self) -> dict | None:
        path = self.program_combo.currentData()
        if not path or not os.path.isfile(path):
            return None
        tag = os.path.splitext(os.path.basename(path))[0].replace("program_", "")
        return {
            "program_path": path,
            "program_tag": tag,
            "nframes": self.nframes_combo.currentData(),
            "exp_time_us": self.exp_spin.value(),
            "nacq": self.nacq_spin.value(),
            "prefix": self.prefix_edit.text() or "data",
            "start_index": self.start_num_spin.value(),
        }


def _renumbered(folder: str, jobs: list[dict]) -> list[dict]:
    """Jobs moved, where needed, to the next numbers free on disk and in the chain."""
    taken: set[str] = set()
    out = []
    present = {
        n.casefold()
        for n in existing_outputs(
            folder,
            [
                name
                for jp in jobs
                for name in planned_names(
                    jp["prefix"], jp["program_tag"], jp["start_index"], jp["nacq"]
                )
            ],
        )
    }
    for jp in jobs:
        names = planned_names(
            jp["prefix"], jp["program_tag"], jp["start_index"], jp["nacq"]
        )
        if any(n.casefold() in taken or n.casefold() in present for n in names):
            start = next_free_index(
                folder, jp["prefix"], jp["program_tag"], taken
            )
            jp = {**jp, "start_index": start}
            names = planned_names(jp["prefix"], jp["program_tag"], start, jp["nacq"])
        taken.update(n.casefold() for n in names)
        out.append(jp)
    return out


def _chain_clashes(folder: str, jobs: list[dict]) -> list[str]:
    """Files the chain would write over: on disk, or already written by an earlier job."""
    clashes = []
    seen: set[str] = set()
    all_names = []
    for i, jp in enumerate(jobs, 1):
        for name in planned_names(
            jp["prefix"], jp["program_tag"], jp["start_index"], jp["nacq"]
        ):
            all_names.append(name)
            if name.casefold() in seen:
                clashes.append(f"{name}  (written by an earlier job, then job {i})")
            seen.add(name.casefold())
    clashes.extend(existing_outputs(folder, all_names))
    return clashes


# ---------------------------------------------------------------------------
# Chain Acquisition tab
# ---------------------------------------------------------------------------

class ChainAcquisitionTab(FpgaTabMixin, QWidget):
    HW_NAME = "Chain Acquisition"

    def __init__(self):
        super().__init__()
        self._worker: AcquisitionWorker | None = None
        self._pwr_worker: PowerMgtWorker | None = None
        # What is loaded on the FPGA is shared state, not this tab's (see
        # fpga_state). Only the in-flight request is local.
        self._pwr_mgt_pending_state: tuple[str, str] | None = None
        self._chip_state: dict = dict(DEFAULT_CHIP_STATE)
        self._exe_dir = functions_dir()
        self._programs: list = []          # [(display_name, full_path), …]
        self._job_blocks: list[JobBlock] = []
        self._pending_jobs: list[dict] = []
        self._total_jobs = 0
        self._completed_jobs = 0
        # Everything a running chain reads besides its jobs, fixed at Run.
        self._chain: dict | None = None
        self._build_ui()
        self._load_programs()
        self._init_default_job()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setSpacing(10)
        root.setContentsMargins(10, 10, 10, 10)

        # ---- Output folder ----
        out_grp = QGroupBox("Output Folder")
        out_lay = QHBoxLayout(out_grp)
        out_lay.setContentsMargins(8, 6, 8, 8)
        self.folder_edit = QLineEdit()
        self.folder_edit.setPlaceholderText(
            "Folder for all job outputs — files named by program tag…"
        )
        self.folder_edit.setMinimumHeight(32)
        self.browse_btn = QPushButton("Browse…")
        self.browse_btn.setFixedWidth(90)
        self.browse_btn.setFixedHeight(32)
        self.browse_btn.clicked.connect(self._browse_folder)
        out_lay.addWidget(self.folder_edit)
        out_lay.addWidget(self.browse_btn)
        root.addWidget(out_grp)

        # ---- Firmware / bias row ----
        # Both are rig state, not per-job: one bitstream is loaded at a time,
        # and the bias comes off a bench supply the app cannot switch between
        # jobs. Recording them per job would suggest otherwise.
        rig_row = QHBoxLayout()
        rig_row.setSpacing(8)

        rig_row.addWidget(QLabel("Firmware:"))
        self.firmware_combo = FirmwareCombo()
        self.firmware_combo.setMinimumWidth(200)
        self.firmware_combo.setToolTip(FIRMWARE_TIP)
        rig_row.addWidget(self.firmware_combo)

        rig_row.addSpacing(16)
        rig_row.addWidget(QLabel("Bias:"))
        self.bias_spin = make_bias_spin()
        rig_row.addWidget(self.bias_spin)

        rig_row.addStretch()

        self.fpga_label = QLabel()
        rig_row.addWidget(self.fpga_label)
        root.addLayout(rig_row)

        # ---- Settings row ----
        settings_row = QHBoxLayout()
        settings_row.addWidget(QLabel("Jobs  (run top to bottom):"))
        settings_row.addStretch()
        self.settings_btn = QPushButton("⚙  Settings")
        self.settings_btn.setFixedWidth(120)
        self.settings_btn.clicked.connect(self._open_settings)
        settings_row.addWidget(self.settings_btn)
        root.addLayout(settings_row)

        # ---- Scrollable job list ----
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumHeight(220)
        scroll.setFrameShape(QFrame.NoFrame)
        self._jobs_container = QWidget()
        self._jobs_layout = QVBoxLayout(self._jobs_container)
        self._jobs_layout.setSpacing(4)
        self._jobs_layout.setContentsMargins(0, 0, 4, 0)
        self._jobs_layout.addStretch()
        scroll.setWidget(self._jobs_container)
        root.addWidget(scroll)

        # ---- Add job button ----
        add_row = QHBoxLayout()
        self._add_btn = QPushButton("+  Add Job")
        self._add_btn.setFixedWidth(110)
        self._add_btn.setFixedHeight(30)
        self._add_btn.clicked.connect(self._on_add_job_clicked)
        add_row.addWidget(self._add_btn)
        add_row.addStretch()
        root.addLayout(add_row)

        # ---- Power Mgt / Run / Abort ----
        btn_row, self.pwr_btn, self.run_btn, self.abort_btn = make_action_row(
            "▶   Run Chain", "Run Power Mgt first to activate"
        )
        self.pwr_btn.clicked.connect(self._run_pwr_mgt)
        self.run_btn.clicked.connect(self._run_chain)
        self.abort_btn.clicked.connect(self._abort)
        root.addLayout(btn_row)

        # ---- Progress ----
        # Height comes from TimedProgressBar._MIN_HEIGHT, which is sized to the
        # bar's own font; pinning it here clipped the text when that font grew.
        self.chain_bar = TimedProgressBar()
        root.addWidget(self.chain_bar)

        # ---- Log ----
        self.log_edit = QTextEdit()
        self.log_edit.setReadOnly(True)
        root.addWidget(self.log_edit, stretch=1)

    # ------------------------------------------------------------------
    # Program list and defaults
    # ------------------------------------------------------------------

    def _load_programs(self):
        prog_dir = programs_dir()
        if not os.path.isdir(prog_dir):
            return
        for fp in sorted(glob.glob(os.path.join(prog_dir, "program_*.txt"))):
            self._programs.append((os.path.basename(fp), fp))

    def _init_default_job(self):
        self.folder_edit.setText(os.path.join(functions_dir(), "data"))
        block = self.add_job()
        block.select_program_by_tag("ORT")
        self._refresh_fpga_label()
        # Connected only after the default selection settles, so app
        # startup doesn't auto-trigger a Power Mgt run before the user
        # does anything.
        block.program_combo.currentIndexChanged.connect(
            lambda _idx, b=block: self._on_job_program_change(b)
        )
        self.firmware_combo.firmwareChanged.connect(self._on_firmware_change)
        FPGA.changed.connect(self._on_fpga_changed)
        FPGA.busy_changed.connect(self._on_busy_changed)

    def _on_add_job_clicked(self):
        previous = self._job_blocks[-1] if self._job_blocks else None
        block = self.add_job()
        if previous is not None:
            block.copy_from(previous)
        block.program_combo.currentIndexChanged.connect(
            lambda _idx, b=block: self._on_job_program_change(b)
        )

    # ------------------------------------------------------------------
    # Job block management
    # ------------------------------------------------------------------

    def _renumber_jobs(self):
        for i, b in enumerate(self._job_blocks, 1):
            b.set_number(i)

    def add_job(self) -> JobBlock:
        """Create and append a new job block; return it. Callers are
        responsible for wiring up program-change auto-triggering (see
        _init_default_job / _on_add_job_clicked) since only job #1 should
        gate Power Mgt / Run Chain."""
        block = JobBlock(self._programs, self._jobs_container)
        block.set_timing(self._timing())
        block.remove_requested.connect(self._remove_job)
        self._jobs_layout.insertWidget(
            max(0, self._jobs_layout.count() - 1), block
        )
        self._job_blocks.append(block)
        self._renumber_jobs()
        return block

    def _remove_job(self, block: JobBlock):
        self._jobs_layout.removeWidget(block)
        block.deleteLater()
        if block in self._job_blocks:
            self._job_blocks.remove(block)
        self._renumber_jobs()
        self._refresh_readiness()

    # ------------------------------------------------------------------
    # Dialogs / folder
    # ------------------------------------------------------------------

    def _browse_folder(self):
        start = self.folder_edit.text() or functions_dir()
        d = QFileDialog.getExistingDirectory(self, "Select Output Folder", start)
        if d:
            self.folder_edit.setText(d)

    def _open_settings(self):
        dlg = SettingsDialog(self._chip_state, self._exe_dir, parent=self)
        if dlg.exec_() == QDialog.Accepted:
            self._chip_state = dlg.chip_state()
            self._exe_dir = dlg.exe_dir()

    # ------------------------------------------------------------------
    # Firmware and readiness
    # ------------------------------------------------------------------

    def _ready_program(self) -> str | None:
        return self._job_blocks[0].program_combo.currentData() if self._job_blocks else None

    def _report_busy(self, owner):
        self._log(f"{owner} is using the camera — stop it there first.")

    def _on_firmware_change(self, _key: str = ""):
        """Re-label every job's shutter box, then reprogram the FPGA."""
        name = label_of(self._firmware())
        timing = self._timing()
        clamped = [
            (i, block.set_timing(timing))
            for i, block in enumerate(self._job_blocks, 1)
        ]
        if self._job_blocks:
            self._on_job_program_change(self._job_blocks[0])
        # Reported after the reprogram, not before: _run_pwr_mgt clears the log,
        # which would swallow these. Never silently -- the operator entered a
        # number and got another one.
        for i, value in clamped:
            if value is not None:
                self._log(
                    f"Job {i}: shutter capped at {value:.3f} µs by {name}."
                )

    def _on_job_program_change(self, block: JobBlock):
        """Auto-run Power Mgt whenever job #1's program or the firmware
        actually changes, since the FPGA must be reprogrammed for either. Only
        job #1 gates Power Mgt / Run Chain readiness; jobs 2+ are reprogrammed
        automatically as needed by the chain executor (see _start_next_job)."""
        if not self._job_blocks or self._job_blocks[0] is not block:
            return
        if self._busy():
            return  # a chain or a Power Mgt run is in flight
        if FPGA.busy_for(self.HW_NAME) is not None:
            self._refresh_readiness()
            return  # another tab is using the camera; do not reprogram it

        program_path = block.program_combo.currentData()
        if program_path is None:
            return  # category header, not a real selection

        if (program_path, self._firmware()) == FPGA.loaded:
            self._refresh_readiness()
        else:
            self._run_pwr_mgt()

    def _set_controls_enabled(self, enabled: bool):
        """The controls that must not move while this tab drives the camera."""
        for w in (
            self.pwr_btn,
            self._jobs_container,
            self._add_btn,
            self.firmware_combo,
            self.folder_edit,
            self.browse_btn,
            self.settings_btn,
        ):
            w.setEnabled(enabled)
        if not enabled:
            self.run_btn.setEnabled(False)

    def _run_pwr_mgt(self):
        if not self._job_blocks:
            self._log("ERROR: Add at least one job first.")
            return
        program_path = self._job_blocks[0].program_combo.currentData()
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
        self._pwr_worker.finished.connect(self._on_pwr_finished)
        self._pwr_worker.start()

    def _on_pwr_finished(self, success: bool, msg: str):
        if success:
            FPGA.set_loaded(*self._pwr_mgt_pending_state)
        else:
            FPGA.clear()  # what a failed Power Mgt left loaded is unknown
        self._log(("✓ " if success else "✗ ") + msg)
        self._log("-" * 60)
        self._set_controls_enabled(True)
        self._release()
        self._refresh_readiness()

    # ------------------------------------------------------------------
    # Chain execution
    # ------------------------------------------------------------------

    def _run_chain(self):
        folder = os.path.abspath(self.folder_edit.text().strip())
        if self._firmware_missing():
            self._log(
                f"ERROR: the firmware {label_of(self._firmware())} is no longer "
                "in the firmware folder. Choose another one."
            )
            self._refresh_readiness()
            return
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as exc:
            self._log(f"ERROR: Cannot create folder: {exc}")
            return

        job_params = []
        for i, block in enumerate(self._job_blocks):
            p = block.job_params()
            if p is None:
                self._log(f"ERROR: Job {i + 1} has an invalid program file.")
                return
            job_params.append(p)

        if not job_params:
            self._log("ERROR: No jobs configured.")
            return

        clashes = _chain_clashes(folder, job_params)
        if clashes:
            answer = self._ask_chain_renumber(clashes)
            if answer is None:
                self._log("Not started: files would be overwritten.")
                return
            if answer == "renumber":
                job_params = _renumbered(folder, job_params)
                for block, jp in zip(self._job_blocks, job_params, strict=True):
                    block.start_num_spin.setValue(jp["start_index"])

        if not self._claim():
            return

        firmware = self._firmware()
        self._chain = {
            "folder": folder,
            "firmware": firmware,
            "timing": self._timing(),
            "chip_state": dict(self._chip_state),
            "chip_config": chip_config_from_state(self._chip_state),
            "exe_dir": self._exe_dir,
            "bias": self.bias_spin.value(),
        }
        self._pending_jobs = job_params
        self._total_jobs = len(job_params)
        self._completed_jobs = 0

        self.chain_bar.setRange(0, self._total_jobs * 100)
        # One clock for the whole chain: the estimate spans every job left,
        # which is the number the user waiting on the chain wants.
        self.chain_bar.begin(f"Job 1/{self._total_jobs}")
        self._set_controls_enabled(False)
        self.abort_btn.setEnabled(True)
        self.log_edit.clear()
        self._log(f"Chain: {self._total_jobs} jobs  →  {folder}")
        self._log("=" * 60)
        self._start_next_job()

    def _ask_chain_renumber(self, clashes: list[str]):
        """'renumber', 'overwrite' or None (cancel) when files would clash."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Files would be overwritten")
        box.setText(
            f"{len(clashes)} file(s) this chain would write already exist, or "
            "are written by two of its jobs. Overwritten files are lost, and "
            "the exe does not shorten an existing file, so a shorter new file "
            "would also keep old frames at its end."
        )
        box.setDetailedText(
            "\n".join(clashes[:12])
            + (f"\n… and {len(clashes) - 12} more" if len(clashes) > 12 else "")
        )
        renumber = box.addButton(
            "Renumber the jobs that clash", QMessageBox.AcceptRole
        )
        overwrite = box.addButton("Overwrite", QMessageBox.DestructiveRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(renumber)
        box.exec_()
        clicked = box.clickedButton()
        if clicked is renumber:
            return "renumber"
        if clicked is overwrite:
            return "overwrite"
        return None

    def _start_next_job(self):
        """Peek at the next queued job; reprogram the FPGA first if it
        needs a different program than what's currently loaded (which
        happens whenever consecutive jobs use different SPAD programs --
        the FPGA has to be reprogrammed every time the program changes,
        not just once at the start of the chain)."""
        if not self._pending_jobs:
            self._on_chain_done(True)
            return

        jp = self._pending_jobs[0]
        firmware = self._chain["firmware"]
        if (jp["program_path"], firmware) != FPGA.loaded:
            cwd, bitfile, _, _ = resolve_bitstream(firmware)
            if bitfile is None:
                self._log(missing_bitstream_message(firmware, cwd))
                self._on_chain_done(False)
                return
            self._log(
                f"\nProgramming FPGA for {jp['program_tag']} "
                f"({label_of(firmware)})…"
            )
            self._pwr_mgt_pending_state = (jp["program_path"], firmware)
            self._pwr_worker = PowerMgtWorker(
                self._chain["exe_dir"], jp["program_path"], cwd
            )
            self._pwr_worker.log.connect(self._log)
            self._pwr_worker.finished.connect(self._on_chain_pwr_mgt_finished)
            self._pwr_worker.start()
            return

        self._run_current_job()

    def _on_chain_pwr_mgt_finished(self, success: bool, msg: str):
        self._log(("✓ " if success else "✗ ") + msg)
        # Recorded first, whatever happens next: an abort during the
        # reprogram does not undo it, and the other tabs must know what the
        # FPGA now holds.
        if success:
            FPGA.set_loaded(*self._pwr_mgt_pending_state)
        else:
            FPGA.clear()
        self._refresh_fpga_label()
        if not self._pending_jobs:
            # Aborted while this reprogram was in flight.
            self._on_chain_done(False)
            return
        if not success:
            self._on_chain_done(False)
            return
        self._run_current_job()

    def _run_current_job(self):
        jp = self._pending_jobs.pop(0)
        c = self._chain
        job_num = self._completed_jobs + 1
        exposure_time = round(jp["exp_time_us"] * 1e-6 / CLK_PERIOD)

        last_index = jp["start_index"] + jp["nacq"] - 1
        firmware = label_of(c["firmware"])
        frame_us = (
            jp["exp_time_us"] + FRAME_READOUT_US
            if c["timing"] == FIRMWARE_LONG_EXPOSURE
            else FRAME_READOUT_US
        )
        self._log(
            f"\n[Job {job_num}/{self._total_jobs}]  {jp['program_tag']}"
            f"  —  {jp['nacq']} × {jp['nframes']} frames"
            f"  |  shutter={jp['exp_time_us']:.3f} µs"
            f"  |  {frame_us:.3f} µs/frame ({firmware})"
        )
        self._log(
            f"  Files: {jp['prefix']}_{jp['program_tag']}{jp['start_index']}.bin"
            f" .. {jp['prefix']}_{jp['program_tag']}{last_index}.bin"
        )

        params = {
            "exe_dir": c["exe_dir"],
            "chip_config": c["chip_config"],
            "exposure_time": exposure_time,
            "nframes": jp["nframes"],
            "nacq": jp["nacq"],
            "folder": c["folder"],
            "filename": jp["prefix"],
            "program_tag": jp["program_tag"],
            "start_index": jp["start_index"],
            # One record per job, not per chain: each job has its own program,
            # frame count and shutter time, so one record for the whole chain
            # could not describe any of them.
            "metadata": metadata_settings(
                c["firmware"], c["chip_state"], c["bias"], jp["program_path"]
            ),
        }

        tag = jp["program_tag"]
        self._worker = AcquisitionWorker(params)
        self._worker.log.connect(self._log)
        self._worker.progress.connect(
            lambda pct, jn=job_num, t=tag: self._on_job_progress(pct, jn, t)
        )
        self._worker.finished.connect(self._on_job_finished)
        self._worker.start()

    def _on_job_progress(self, pct: int, job_num: int, tag: str):
        self.chain_bar.set_prefix(f"Job {job_num}/{self._total_jobs}  {tag}")
        self.chain_bar.setValue(self._completed_jobs * 100 + pct)

    def _on_job_finished(self, success: bool, msg: str):
        self._log(("✓ " if success else "✗ ") + msg)
        if not success:
            self._on_chain_done(False)
            return
        self._completed_jobs += 1
        self.chain_bar.setValue(self._completed_jobs * 100)
        self._start_next_job()

    def _on_chain_done(self, success: bool):
        self._pending_jobs.clear()
        self._chain = None
        self.abort_btn.setEnabled(False)
        self._log("=" * 60)
        if success:
            self.chain_bar.setValue(self._total_jobs * 100)
            self.chain_bar.end(f"Done — {self._total_jobs} jobs")
            self._log(f"✓ Chain complete — {self._total_jobs} jobs.")
        else:
            self.chain_bar.end(
                f"Stopped after {self._completed_jobs}/{self._total_jobs} jobs"
            )
            self._log(
                f"✗ Chain aborted after {self._completed_jobs}/{self._total_jobs} jobs."
            )
        self._set_controls_enabled(True)
        self._release()
        self._refresh_readiness()

    def _abort(self):
        self._pending_jobs.clear()
        if self._worker is not None and not self._worker.done:
            self._worker.abort()
        self._log("Abort requested…")

    def _log(self, msg: str):
        self.log_edit.append(msg)
        sb = self.log_edit.verticalScrollBar()
        sb.setValue(sb.maximum())
