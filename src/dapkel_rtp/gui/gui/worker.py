"""Background QThread workers for acquisition.

Every worker that starts one of the vendor exes starts it through
'_ExeWorker._run_exe', which keeps hold of the child process. That is what
lets the window be closed in the middle of a run without leaving the exe
running on its own: 'kill' ends the child, then the worker winds down and
reports, instead of the thread being terminated underneath an exe that keeps
the camera busy.
"""

import os
import subprocess
import time

from PyQt5.QtCore import QThread, pyqtSignal

from dapkel_rtp.functions.system_check import (
    explain_exit_code,
    unpassable_argument,
)
from dapkel_rtp.functions.timing import CLK_PERIOD

# ---------------------------------------------------------------------------
# Power management (replicates lines 1-72 of scripts/legacy/liveimaging.py)
# ---------------------------------------------------------------------------

NBITS = 17 * (32 * 32) - 1  # 17407
CLK_SHIFT = 2400

# Kelpie_v2.exe / Kelpie_v2_pwr_mgt.exe are console-subsystem executables.
# When this app itself has no console -- the case for the --noconsole
# PyInstaller build -- Windows would otherwise flash open a brand new
# console window for each one. Passed to every child process started below.
# getattr: the flag exists only on Windows, and this module must still import
# elsewhere (the GUI tests build the window on Linux too).
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# How often a running exe is checked for a kill request, in seconds.
_POLL_S = 0.1


def _refuse_args(cmd: list[str]) -> str | None:
    """Why a helper exe cannot be given these arguments, or None if it can.

    The exes read argv in the ANSI code page (see 'functions.system_check'),
    so a path outside it would reach them as '?' and the run would write to,
    or read from, somewhere that does not exist.
    """
    bad = unpassable_argument(cmd[1:])
    if bad is None:
        return None
    return (
        f"Cannot pass {bad!r} to {os.path.basename(cmd[0])}: it contains "
        "characters this PC's ANSI code page lacks, which the exe would "
        "receive as '?'. Use a folder and file name with plain ASCII "
        "characters only (for a program file, run the app from such a path)."
    )


def _failure(what: str, returncode: int) -> tuple[str, bool]:
    """Message for a helper's non-zero exit, and whether retrying is futile.

    Futile when Windows refused to start the exe at all (a missing Visual C++
    runtime, say): every retry fails the same way, so say how to fix it once
    rather than repeating the exit code forever.
    """
    explained = explain_exit_code(returncode)
    if explained is not None:
        return explained, True
    return f"{what} failed (exit code {returncode})", False


def _pwr_mgt_command(exe_dir: str, program_file: str) -> list[str]:
    return [
        os.path.join(exe_dir, "Kelpie_v2_pwr_mgt.exe"),
        str(NBITS),
        program_file,
        program_file,
        program_file,
        program_file,
        str(CLK_SHIFT),
    ]


# The live view keeps running until the user stops it. A pass can fail for
# reasons that are over by the next one -- the exe exiting non-zero, a 0-byte
# or short .bin (observed after an interrupted run), a decode error -- so a
# failed pass is reported and retried, never a reason to end the preview.
# Only this short pause is inserted, so a persistently failing exe cannot spin
# the loop at full speed.
_RETRY_PAUSE_S = 0.3


def _truncate_bin(filepath: str) -> None:
    """Empty a live-view '.bin' before the acquisition overwrites it.

    The '.bin' is at least as long as the readout's 16 MiB block, so a pass
    that writes fewer frames than the one before it would otherwise leave the
    previous acquisition's frames sitting in the tail, where they would be
    accumulated as if they were current -- the beam having moved in between,
    that shows up as blobs jumping around or doubling. Starting from an empty
    file makes anything this pass did not write either absent or zero, both of
    which the hitmap reduction detects and drops.
    """
    try:
        with open(filepath, "wb"):
            pass
    except OSError:
        pass  # the exe creates the file itself; nothing to clear


class _ExeWorker(QThread):
    """A worker that runs vendor exes and can be stopped, gently or not.

    'abort' asks the worker to stop at its next opportunity, letting an exe
    that is already running finish, so the file it is writing is complete.
    'kill' also ends the running exe at once -- for when the window is being
    closed and waiting for a long acquisition is not an option.
    """

    def __init__(self):
        super().__init__()
        self._abort = False
        self._kill = False
        # Set just before the final 'finished' is emitted. The tabs read this
        # rather than isRunning(): when their finished handler runs, the thread
        # may not quite have returned yet, and must not count as busy.
        self.done = False

    def abort(self):
        self._abort = True

    def kill(self):
        """Abort, and end the exe now rather than when it is done."""
        self._abort = True
        self._kill = True

    def _run_exe(
        self, cmd: list[str], cwd: str, *, merge_stderr: bool = False
    ) -> tuple[int, str, str, bool]:
        """Run *cmd* to completion, unless 'kill' is called meanwhile.

        Returns ``(returncode, stdout, stderr, killed)``. Raises OSError when
        the exe cannot be started at all.
        """
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT if merge_stderr else subprocess.PIPE,
            cwd=cwd,
            creationflags=_NO_WINDOW,
            text=True,
            errors="replace",
        )
        while True:
            try:
                out, err = proc.communicate(timeout=_POLL_S)
                return proc.returncode, out or "", err or "", False
            except subprocess.TimeoutExpired:
                if self._kill:
                    proc.kill()
                    out, err = proc.communicate()
                    return proc.returncode, out or "", err or "", True


class PowerMgtWorker(_ExeWorker):
    """Runs Kelpie_v2_pwr_mgt.exe once to initialise the FPGA."""

    log = pyqtSignal(str)
    finished = pyqtSignal(bool, str)  # (success, message)

    def __init__(self, exe_dir: str, program_file: str, bitfile_dir: str):
        super().__init__()
        self._exe_dir = exe_dir
        self._program_file = program_file
        self._bitfile_dir = bitfile_dir

    def run(self):
        try:
            ok, msg = self._program()
        except Exception as exc:  # noqa: BLE001 - always report back
            ok, msg = False, f"Power management stopped on an internal error: {exc!r}"
        self.done = True
        self.finished.emit(ok, msg)

    def _program(self) -> tuple[bool, str]:
        cmd = _pwr_mgt_command(self._exe_dir, self._program_file)
        if not os.path.isfile(cmd[0]):
            return False, f"Kelpie_v2_pwr_mgt.exe not found at: {cmd[0]}"
        refused = _refuse_args(cmd)
        if refused is not None:
            return False, refused
        self.log.emit(f"Running: {os.path.basename(cmd[0])}")
        self.log.emit(
            f"  nbits={NBITS}, clk_shift={CLK_SHIFT}"
            f", program={os.path.basename(self._program_file)}"
        )

        try:
            # The exe resolves ./bitfile/Kelpie_top.bit from its cwd.
            returncode, output, _, killed = self._run_exe(
                cmd, self._bitfile_dir, merge_stderr=True
            )
        except OSError as exc:
            return False, str(exc)

        output = output.strip()
        if output:
            self.log.emit(f"  {output.replace(chr(10), chr(10) + '  ')}")
        if killed:
            return False, "Power management stopped before it finished."
        if returncode != 0:
            msg, _ = _failure("Power management", returncode)
            return False, msg
        return True, "Power management initialisation complete."


# ---------------------------------------------------------------------------
# Acquisition worker
# ---------------------------------------------------------------------------


class AcquisitionWorker(_ExeWorker):
    """Runs Kelpie_v2.exe nacq times in a background thread.

    Also writes the run's ``metadata.json`` beside the data, when the caller
    put a ``metadata`` dict in ``params`` (see 'functions.metadata'). The record
    is built from the parameters this worker actually passed to the exe, not
    from a separate copy, so it cannot drift from what was run.

    It is written twice: once after the first file, with ``status='running'``,
    so a long run is documented from the start and a record exists even if the
    app is killed; and once at the end with the outcome. Both writes reuse the
    same ``run_id``, so the second replaces the first rather than adding to it.

    'finished' is emitted on every path out of 'run', an unexpected exception
    included, so the tab never sits in its running state with nothing coming.
    """

    log = pyqtSignal(str)
    progress = pyqtSignal(int)  # 0–100 percent
    finished = pyqtSignal(bool, str)  # (success, message)

    def __init__(self, params: dict):
        super().__init__()
        self.params = params
        self._run_id: str | None = None
        self._readout: dict | None = None
        self._bytes_per_file: int | None = None
        # The run so far, for the record written on whichever path ends it.
        self._settings: dict | None = None
        self._started = 0.0
        self._elapsed: list[float] = []
        self._written = 0

    def run(self):
        try:
            ok, msg = self._acquire()
        except Exception as exc:  # noqa: BLE001 - always report back
            self._record("failed")
            ok, msg = False, f"Acquisition stopped on an internal error: {exc!r}"
        self.done = True
        self.finished.emit(ok, msg)

    def _record(self, status: str):
        if self._settings is not None:
            self._write_metadata(
                self._settings,
                status,
                self._started,
                None if status == "running" else time.time(),
                self._elapsed,
                self._written,
            )

    def _acquire(self) -> tuple[bool, str]:
        p = self.params
        exe_path = os.path.join(p["exe_dir"], "Kelpie_v2.exe")

        if not os.path.isfile(exe_path):
            return False, f"Kelpie_v2.exe not found at: {exe_path}"

        try:
            os.makedirs(p["folder"], exist_ok=True)
        except OSError as exc:
            return False, f"Cannot create output folder: {exc}"

        # The exe does string concatenation so it needs a trailing separator
        folder_exe = p["folder"].rstrip(os.sep) + os.sep

        nacq = p["nacq"]
        start_index = p.get("start_index", 1)
        self._settings = self._metadata_settings(exe_path)
        self._started = time.time()

        for i in range(nacq):
            if self._abort:
                self._record("aborted")
                return False, "Aborted by user"

            filename_i = f"{p['filename']}_{p['program_tag']}{start_index + i}"
            cmd = [
                exe_path,
                str(p["chip_config"]),
                str(p["exposure_time"]),
                str(p["nframes"]),
                folder_exe,
                filename_i,
            ]
            refused = _refuse_args(cmd)
            if refused is not None:
                self._record("failed")
                return False, refused
            self.log.emit(f"[{i + 1}/{nacq}] Running: {filename_i}")

            t0 = time.perf_counter()
            try:
                returncode, out, err, killed = self._run_exe(cmd, p["exe_dir"])
            except OSError as exc:
                # The exe could not be started at all: blocked by antivirus,
                # access denied, removed since the check above.
                self._record("failed")
                return False, f"Could not start Kelpie_v2.exe: {exc}"
            took = time.perf_counter() - t0

            if out.strip():
                self.log.emit(f"  stdout: {out.strip()}")
            if killed:
                # The file this exe was writing is incomplete, so it is not
                # counted as written.
                self._record("aborted")
                return False, f"Stopped during acquisition {i + 1}"
            if returncode != 0:
                if err.strip():
                    self.log.emit(f"  stderr: {err.strip()}")
                self._record("failed")
                msg, _ = _failure(f"Acquisition {i + 1}", returncode)
                return False, msg

            self._elapsed.append(took)
            self._written += 1
            filepath = os.path.join(p["folder"], filename_i + ".bin")
            if self._written == 1:
                # Measure the readout shape once per run: one byte pass over
                # one file confirms that everything past 'nframes' really is a
                # replay of earlier frames, so a firmware change shows up
                # instead of being assumed away.
                self._probe_first_file(filepath, p["nframes"])
                self._record("running")

            pct = int((i + 1) / nacq * 100)
            self.progress.emit(pct)
            self.log.emit(f"  Done ({pct}%)")

        self._record("completed")
        return True, f"All {nacq} acquisitions complete."

    # ------------------------------------------------------------------
    # Metadata
    # ------------------------------------------------------------------

    def _metadata_settings(self, exe_path: str) -> dict:
        """The tab's settings, overwritten with what was actually executed."""
        from dapkel_rtp.functions.hitmap import mode_for_program

        p = self.params
        settings = dict(p.get("metadata") or {})
        settings.update(
            {
                "folder": p["folder"],
                "filename_prefix": p["filename"],
                "program_tag": p["program_tag"],
                "mode": mode_for_program(p["program_tag"]),
                "start_index": p.get("start_index", 1),
                "nacq_requested": p["nacq"],
                "nframes": p["nframes"],
                "open_shutter_clks": p["exposure_time"],
                "chip_config": p["chip_config"],
                "exe": exe_path,
            }
        )
        return settings

    def _probe_first_file(self, filepath: str, nframes: int):
        """Record what the first '.bin' holds; never fail the run over it."""
        if not self.params.get("metadata"):
            return
        from dapkel_rtp.functions.metadata import probe_readout

        try:
            self._readout = probe_readout(filepath, int(nframes))
            self._bytes_per_file = self._readout["bytes_in_file"]
        except (OSError, ValueError) as exc:
            self.log.emit(f"  ! could not inspect {os.path.basename(filepath)}: {exc}")
            return
        if self._readout["verified"] is False:
            # Worth shouting about: every file measured so far has a replayed
            # tail, so one that does not may hold data this run wrote.
            self.log.emit(
                f"  ! {os.path.basename(filepath)}: slots past frame {nframes} "
                "are NOT a replay of earlier frames -- look at them before "
                "trusting or discarding them."
            )

    def _write_metadata(
        self,
        settings: dict,
        status: str,
        started: float,
        finished: float | None,
        elapsed: list,
        written: int,
    ):
        """Merge this run's record into the folder's metadata.json.

        Never raises: a run whose data landed fine must not be reported as
        failed because its record could not be written.
        """
        if not self.params.get("metadata"):
            return
        from dapkel_rtp.functions.metadata import build_run_record, new_run_id, upsert_run

        try:
            if self._run_id is None:
                self._run_id = new_run_id(
                    started, settings["folder"], settings["filename_prefix"]
                )
            record = build_run_record(
                settings,
                run_id=self._run_id,
                status=status,
                started=started,
                finished=finished,
                n_files_written=written,
                per_file_elapsed_s=elapsed,
                readout=self._readout,
                bytes_per_file=self._bytes_per_file,
            )
            path = upsert_run(settings["folder"], record)
        except Exception as exc:  # noqa: BLE001 - metadata never fails a run
            self.log.emit(f"  ! metadata not written: {exc}")
            return
        if status != "running":
            camera = record["wallclock_time_s"]
            self.log.emit(
                f"  Metadata: {os.path.basename(path)} "
                f"({status}, {written} file(s), "
                f"{record['total_frames']:,} frames, "
                + (
                    f"{camera:.3f} s camera time)"
                    if camera is not None
                    else "camera time unknown)"
                )
            )


# ---------------------------------------------------------------------------
# Live view worker
# ---------------------------------------------------------------------------


class LiveViewWorker(_ExeWorker):
    """Continuously runs Kelpie_v2.exe and previews a hitmap of each
    acquisition.

    Each pass emits an accumulated *hitmap* reduced over the frames of the
    acquisition — the same reduction dapkel's ``hitmap_analysis`` performs
    offline — not a single decoded frame. The frames are captured either
    way, and reducing over them is what makes the preview reproduce the
    offline hitmaps instead of a shot-noise-dominated snapshot.

    Which reduction depends on the loaded program: photon counts are summed
    for the ``*C`` programs, frames-with-a-valid-timestamp are counted for
    the timestamp programs (where the counts field holds timestamp bits and
    must not be summed). Frames that carry no data are dropped. Both live in
    dapkel_rtp.functions.hitmap.

    Two modes:

    * Single-channel (32x32): each pass reacquires ``nframes`` frames into
      one constantly-overwritten .bin file and accumulates them into a
      32x32 hitmap.
    * Full-array (64x64): cycles through the four quadrant programs
      (S0C/S1C/S2C/S3C), reprogramming the FPGA before each quadrant's
      acquisition (required because a quadrant is only exposed on the
      DDR3 bus while its program is loaded) and stitching the four
      accumulated 32x32 hitmaps into one 64x64 map with
      'hitmap.stitch_quadrants', which follows the clockwise SPAD layout.

    Stop ('abort') lets the exe already running finish, then stops before the
    next one; a decode in progress stops at its next chunk.
    """

    # dict payload: {"hitmap": (32,32)/(64,64) accumulated counts or
    # occupancy, "frames": frames that carried data and were accumulated,
    # "frames_read": frames read, "frames_requested": frames asked for,
    # "mode": hitmap.MODE_*, "live_per_frame": seconds per frame (the frame
    # length) or None, "unit": rate unit, "live_source": where it came from}
    frame = pyqtSignal(object)
    stage = pyqtSignal(str)  # progress text within one composite frame
    error = pyqtSignal(str)
    finished = pyqtSignal()

    def __init__(self, params: dict):
        super().__init__()
        self.params = params

    def run(self):
        # Whatever happens, 'finished' has to be emitted: if this thread died
        # on an unhandled exception the tab would sit there with Stop enabled,
        # no frames arriving and no way back -- which looks exactly like the
        # acquisition having stopped for no reason.
        try:
            self._run()
        except BaseException as exc:  # noqa: BLE001 - last-resort reporter
            self.error.emit(f"Live view stopped on an internal error: {exc!r}")
        finally:
            self.done = True
            self.finished.emit()

    def _run(self):
        p = self.params
        exe_path = os.path.join(p["exe_dir"], "Kelpie_v2.exe")
        if not os.path.isfile(exe_path):
            self.error.emit(f"Kelpie_v2.exe not found at: {exe_path}")
            return

        try:
            os.makedirs(p["folder"], exist_ok=True)
        except OSError as exc:
            self.error.emit(f"Cannot create output folder: {exc}")
            return

        if p["mode_64"]:
            self._run_64(exe_path)
        else:
            self._run_32(exe_path)

    def _retry_pause(self):
        """Wait briefly after a failed pass, still responsive to Stop."""
        deadline = time.monotonic() + _RETRY_PAUSE_S
        while not self._abort and time.monotonic() < deadline:
            time.sleep(0.05)

    def _stopping(self) -> bool:
        return self._abort

    def _acquire_into(
        self, exe_path: str, filename: str, nframes: int, exposure_ticks: int
    ) -> tuple[str, str | None, bool]:
        """Run one acquisition into ``<folder>/<filename>.bin``.

        Returns ``(filepath, problem, fatal)``: *problem* is None on success,
        otherwise what to report; *fatal* means retrying cannot help.
        """
        p = self.params
        # The exe does string concatenation so it needs a trailing separator
        folder_exe = p["folder"].rstrip(os.sep) + os.sep
        filepath = os.path.join(p["folder"], filename + ".bin")
        _truncate_bin(filepath)
        cmd = [
            exe_path,
            str(p["chip_config"]),
            str(exposure_ticks),
            str(nframes),
            folder_exe,
            filename,
        ]
        refused = _refuse_args(cmd)
        if refused is not None:
            return filepath, refused, True
        try:
            returncode, _, err, killed = self._run_exe(cmd, p["exe_dir"])
        except OSError as exc:
            return filepath, f"Could not start the exe ({exc})", False
        if killed:
            return filepath, "stopped", True
        if returncode != 0:
            msg, fatal = _failure("Acquisition", returncode)
            if fatal:
                return filepath, msg, True
            return (
                filepath,
                f"acquisition failed (exit code {returncode}): {err.strip()}",
                False,
            )
        return filepath, None, False

    # ------------------------------------------------------------------
    # Single-channel (32x32) loop
    # ------------------------------------------------------------------

    def _run_32(self, exe_path: str):
        from dapkel_rtp.functions.hitmap import (
            AccumulationAborted,
            accumulate_hitmap,
            live_time_per_frame,
        )

        p = self.params
        mode = p["hitmap_mode"]
        retries = 0

        while not self._abort:
            # Snapshot the parameters the GUI thread can change mid-run
            # (nframes/exposure via the spinboxes) ONCE per pass: the very
            # same nframes must drive the acquisition and the decode, or a
            # mid-pass edit would have us read frames this pass never wrote
            # and mix in leftovers from the previous one.
            nframes = int(p["nframes"])
            exposure_ticks = int(p["exposure_time"])

            filepath, problem, fatal = self._acquire_into(
                exe_path, p["filename"], nframes, exposure_ticks
            )
            if self._abort:
                break
            if problem is not None:
                if fatal:
                    self.error.emit(problem)
                    return
                # Retry instead of ending the preview -- the next acquisition
                # usually succeeds, and the user decides when to stop.
                retries += 1
                self.error.emit(f"{problem}; retrying [{retries}]")
                self._retry_pause()
                continue

            # Reduce over every captured frame, not just frame 0 -- the
            # acquisition already holds them, and that is what makes the
            # preview match the offline hitmap analysis.
            try:
                hitmap, frames, frames_read = accumulate_hitmap(
                    filepath, nframes, mode, should_abort=self._stopping
                )
            except AccumulationAborted:
                break
            except Exception as exc:  # noqa: BLE001 - a bad pass must not stop us
                # An empty or short .bin means that one acquisition produced
                # nothing usable; report it and take the next one. Anything
                # else unexpected is treated the same way, because a live view
                # that quits on its own is worse than one that complains.
                retries += 1
                self.error.emit(
                    f"Unusable acquisition, retrying [{retries}]: {exc}"
                )
                self._retry_pause()
                continue
            retries = 0

            live, unit, live_source = live_time_per_frame(
                mode, p["firmware_version"], exposure_ticks * CLK_PERIOD
            )
            self.frame.emit(
                {
                    "hitmap": hitmap,
                    "frames": frames,
                    "frames_read": frames_read,
                    "frames_requested": nframes,
                    "mode": mode,
                    "live_per_frame": live,
                    "unit": unit,
                    "live_source": live_source,
                }
            )

    # ------------------------------------------------------------------
    # Full-array (64x64) quadrant-cycling loop
    # ------------------------------------------------------------------

    def _program_quadrant(self, program_file: str) -> tuple[bool, str, bool]:
        """Run Power Mgt for one quadrant. Returns (ok, message, fatal)."""
        p = self.params
        cmd = _pwr_mgt_command(p["exe_dir"], program_file)
        if not os.path.isfile(cmd[0]):
            return False, f"Kelpie_v2_pwr_mgt.exe not found at: {cmd[0]}", True
        refused = _refuse_args(cmd)
        if refused is not None:
            return False, refused, True
        try:
            returncode, _, _, killed = self._run_exe(
                cmd, p["pwr_cwd"], merge_stderr=True
            )
        except OSError as exc:
            return False, str(exc), False
        if killed:
            return False, "stopped", True
        if returncode != 0:
            msg, fatal = _failure("Power management", returncode)
            return False, msg, fatal
        return True, "ok", False

    def _run_64(self, exe_path: str):
        from dapkel_rtp.functions.hitmap import (
            SPAD_LAYOUT,
            AccumulationAborted,
            accumulate_hitmap,
            live_time_per_frame,
            stitch_quadrants,
        )

        p = self.params
        quadrant_programs = p["quadrant_programs"]  # tag -> program file path
        mode = p["hitmap_mode"]
        retries = 0

        while not self._abort:
            # Per-quadrant accumulated hitmaps with their own frame counts:
            # each quadrant is a separate acquisition, so each is normalised by
            # the frames *it* delivered rather than rescaled onto a common
            # basis. Nothing is scaled to match anything else.
            quad_maps: dict = {}
            # Snapshot once per composite frame, so all four quadrants share
            # one acquisition setting even if the GUI is edited mid-cycle.
            nframes = int(p["nframes"])
            exposure_ticks = int(p["exposure_time"])
            frames_read_min = nframes
            for i, tag in enumerate(SPAD_LAYOUT):
                if self._abort:
                    return

                self.stage.emit(f"Programming {tag} ({i + 1}/4)…")
                ok, msg, fatal = self._program_quadrant(quadrant_programs[tag])
                if not ok and fatal:
                    if msg != "stopped":
                        self.error.emit(f"{tag} programming failed: {msg}")
                    return
                if not ok:
                    retries += 1
                    self.error.emit(
                        f"{tag} programming failed, retrying [{retries}]: {msg}"
                    )
                    self._retry_pause()
                    break
                if self._abort:
                    return

                self.stage.emit(f"Acquiring {tag} ({i + 1}/4)…")
                filepath, problem, fatal = self._acquire_into(
                    exe_path, f"live_{tag}", nframes, exposure_ticks
                )
                if problem is not None:
                    if fatal:
                        if problem != "stopped":
                            self.error.emit(problem)
                        return
                    retries += 1
                    self.error.emit(f"{tag}: {problem}; retrying [{retries}]")
                    self._retry_pause()
                    break

                try:
                    quad, frames_q, read_q = accumulate_hitmap(
                        filepath, nframes, mode, should_abort=self._stopping
                    )
                except AccumulationAborted:
                    return
                except Exception as exc:  # noqa: BLE001 - see _run_32
                    # One unusable quadrant means no composite frame this
                    # round; take the next cycle rather than ending the view.
                    retries += 1
                    self.error.emit(
                        f"{tag} unusable, retrying [{retries}]: {exc}"
                    )
                    self._retry_pause()
                    break
                quad_maps[tag] = (quad, frames_q)
                frames_read_min = min(frames_read_min, read_q)

            if self._abort:
                return
            if len(quad_maps) < len(SPAD_LAYOUT):
                continue  # a quadrant needs retrying; start the next cycle
            retries = 0

            # Stitch onto the full sensor grid, each quadrant carrying its own
            # valid-frame count so the rate can be formed per pixel from what
            # that quadrant actually measured -- no quadrant is scaled to
            # match another. Quadrants that delivered nothing keep a frame
            # count of 0 and are reported rather than filled in.
            hitmap64, frames64 = stitch_quadrants(quad_maps)

            frames_by_tag = {t: used for t, (_, used) in quad_maps.items()}
            live, unit, live_source = live_time_per_frame(
                mode, p["firmware_version"], exposure_ticks * CLK_PERIOD
            )
            self.frame.emit(
                {
                    "hitmap": hitmap64,
                    "frames": frames64,
                    "frames_by_tag": frames_by_tag,
                    "frames_read": frames_read_min,
                    "frames_requested": nframes,
                    "mode": mode,
                    "live_per_frame": live,
                    "unit": unit,
                    "live_source": live_source,
                }
            )


# ---------------------------------------------------------------------------
# Data-quality worker
# ---------------------------------------------------------------------------


class DataQualityWorker(QThread):
    """Runs one data-quality check over a single '.bin' file.

    No hardware is touched: this only decodes a file that is already on disk.
    It runs off the GUI thread because a full-length acquisition is hundreds
    of chunks of decoding, and it reports progress per chunk so a long file
    can be watched and aborted.
    """

    progress = pyqtSignal(int)  # 0-100 percent of frames examined
    finished = pyqtSignal(object)  # summary dict from data_quality.check_file
    error = pyqtSignal(str)

    def __init__(self, params: dict):
        super().__init__()
        self.params = params
        self._abort = False
        self.done = False

    def abort(self):
        self._abort = True

    def kill(self):
        """Same as 'abort': there is no child process to end."""
        self._abort = True

    def run(self):
        # An unhandled exception here would leave the tab with Abort enabled
        # and no result ever arriving, which looks exactly like a check that
        # silently hung -- report it instead.
        from dapkel_rtp.functions.data_quality import check_file

        p = self.params
        try:
            summary = check_file(
                p["filepath"],
                p["nframes"],
                p["pixel"],
                p["mode"],
                progress=self._on_progress,
                should_abort=lambda: self._abort,
            )
        except Exception as exc:  # noqa: BLE001 - last-resort reporter
            self.done = True
            self.error.emit(str(exc))
            return
        self.done = True
        self.finished.emit(summary)

    def _on_progress(self, done: int, total: int):
        self.progress.emit(int(done / total * 100) if total else 0)
