# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.7.0] - 2026-12-14

Fixes from the code audit of 2026-12-10 (`audit/CODE-AUDIT-2026-12-10.md`,
finding ids in brackets).

### Fixed

- **The 64×64 live map put two quadrants on the wrong cells** (B1). S2C and
  S3C were stitched row-major (S2 at row offset 1 / column 0, S3 at 1 / 1),
  but the SPADs of a macropixel are numbered clockwise, `S0 S1 / S3 S2`, as
  `dapkel` documents, tests and fixed in its own CHANGELOG. Every 64×64 map
  showed S2's data where S3 belongs and the reverse. The layout now lives in
  `functions/hitmap.py` (`SPAD_LAYOUT`, `stitch_quadrants`) with a test spelled
  out independently of the code. 64×64 masks saved before this release were
  saved in the old layout; they are moved to the SPADs they meant when they are
  loaded (in odd rows, the two cells of each macropixel swap). Mask files now
  record `"layout": "clockwise"`, which is how an old file is told from a new
  one, so nothing is converted twice.
- Closing the window during a run no longer terminates the worker threads
  (B3). It asks first, stops the workers, gives an exe already running a few
  seconds to finish its file, then kills it -- instead of leaving it running on
  its own, holding the camera -- and records the run as *aborted* rather than
  leaving it *running*. Help, Preferences and the mask window close with it.
- Acquisitions no longer overwrite existing files without asking (B4). Single
  Acquisition and Chain Acquisition check every file a run would write, and
  between the jobs of a chain, and offer to renumber, overwrite or cancel.
  *+ Add Job* numbers on from the job above instead of copying its Start#.
- Aborting a chain while the FPGA was being reprogrammed between two jobs left
  the tab locked with Abort lit and the shared FPGA state naming the previous
  program (B5). The chain now ends cleanly and records what was loaded.
- Only one tab drives the camera at a time (B6, B8). A tab claims the camera
  before it starts any exe and releases it when done; the others grey out
  Power Mgt and Run until then. Before, Live View could reprogram the FPGA in
  the middle of a Single or Chain acquisition, whose remaining files were then
  recorded under the wrong program. Live View now follows the shared FPGA state
  instead of a private copy, so a program loaded on another tab is noticed.
- Live View locks Mode, Program, Firmware, the folder and Settings while it
  runs (B7): changing the firmware mid-run used to change the label while the
  rate kept the old divisor. Chain Acquisition reads the folder, firmware, chip
  settings, exe folder and bias once, at Run, and locks them (B9).
- Run and Start come back after a run only if the FPGA still holds their
  program, instead of unconditionally.
- Ctrl+click on a map left from the other mode stored an out-of-range pixel,
  and the next frame crashed the app (B10). It now masks nothing and says why.
  A mask edit after a mode switch no longer flips the mask window back to the
  old map's shape (B17).
- An exception in a Qt slot no longer ends the app silently (B11): a message
  box shows it, with the traceback under *Show Details*, and the app keeps
  running. `Kelpie_v2.exe` failing to start (antivirus, access denied) is
  reported instead of leaving Single Acquisition waiting for ever (B15).
- One bad value in the stored theme settings no longer stops the app from
  starting, at every start (B12). Each value is read and checked on its own;
  colours must be `#rrggbb`, a colormap must exist in matplotlib, and an
  unreadable font size falls back to its default rather than the smallest one.
- `metadata.json` writes retry for 5 s while another program has the file
  open, are flushed to disk before they replace the old file, and leave no
  `.tmp` file behind (B13). A `metadata.json` that cannot be read (a foreign
  one in UTF-16, a broken hand edit, `"schema_version": "1.0"`) is left alone
  without failing the record, and `read_runs` now reads `metadata.json` and the
  fallback file together (B23).
- A custom firmware name that differs only in capitals from an existing one is
  the same firmware, as it is to Windows, and is protected by the in-use check
  (B14). Names ending in `.` and Windows device names (CON, NUL, COM1, …) are
  refused. A failed add no longer leaves a half-written folder that blocks the
  name, and a failed replace leaves the old firmware whole (B25).
- A custom firmware deleted while selected is no longer recorded as
  `short_exposure` (B24): Run is greyed out, and a record whose timing is
  unknown says so (`firmware_version`, `frame_acq_time_s` and
  `wallclock_time_s` are null) instead of guessing a 9 µs frame.
- In 64×64 mode a quadrant that delivered no frames is drawn blank and left out
  of the colour scale and the mean/median/max, which it used to pull down as
  zeros; the status line names it (B19).
- Output folders are made absolute before use, so the exe (which runs from its
  own folder) and the app agree on where a relative folder is (B20). 64×64
  Start checks the bitstream before it begins, and a refused start no longer
  invalidates the other tabs' Run (B21). An unreadable folder in Data Quality
  is reported instead of crashing the app (B22).
- `app_git_commit` is null in the exe instead of whatever `git.exe` the search
  path finds, is recorded only when this source tree is the repository git
  finds, and carries `-dirty` when it has uncommitted changes (B26).
- Closing the app restores matplotlib's settings, so figures drawn afterwards
  in the same interactive session are no longer in the app's theme (B27).
- Choosing the theme preset already in use no longer wipes custom colours from
  the View menu; Preferences asks before doing it, and before *Reset to
  defaults* (B29). A plot-font change no longer restyles the whole interface,
  and the user guide keeps its place when the theme changes (B30).
- The program tag, and so the reduction mode, is read the same way by Live
  View, the run record and Data Quality (B31): a renamed `program_S0C_v2.txt`
  is a count program everywhere. `functions/programs.py` holds the tags.
- `probe_readout` no longer calls the never-written slots of a run shorter than
  one readout block "duplicates" (D9): they are `unwritten_tail_frames`.

### Changed

- The live decode is 4.5× faster in count mode and 8× in timestamp mode, with
  identical results (P1): it reduces in the file's own layout and reads each
  chunk once. Stop now interrupts the decode between chunks instead of waiting
  for a long file to be read to the end (P2).
- High-DPI scaling is on, so the interface is the intended size at 150 % or
  200 % Windows scaling (B16). Needs checking on such a screen.
- `params/masks/D0_M0.json` ships with the app (wheel and exe) as a preset that
  *Load mask…* offers next to the user's own masks (H5).
- The four stand-alone scripts that predate the app (`kelpie_run.py`,
  `liveimaging.py`, `exposure_sweep.py`, `single_acquisition_reference.py`)
  moved from inside the package to `scripts/legacy/` (S3, H1). Two of them
  started the camera on import, and all four shipped in the wheel.
- The two acquisition tabs share their settings dialog, buttons, firmware
  gating, run record and overwrite check through `gui/gui/acquisition_common.py`
  instead of two copies of each (H2).
- The release workflow runs the tests before it builds, builds from the exact
  versions in `requirements-build.txt`, and publishes the exe's SHA-256 and the
  list of libraries it contains beside it. Manual runs release only from main.
  The tag is created on the commit that was built. Actions are pinned to
  commits, and only the release step holds a token that can write (S1, S2).
- The Live View label beside the Shutter box shows the live time the rate is
  divided by -- the open shutter under `short_exposure` -- instead of the 9 µs
  frame, which was 45× off at the default 0.2 µs (D2). The help says the same.

### Documentation

- README: how to run the app and build the exe (D4); the reference scripts
  that do not exist removed (D6); the conda route uses pip for PyPI names (D7).
- The in-app help: the rate divisor (D2), what changing the firmware does in
  Live View (D5), the mask controls explained in place (D10), the 64×64 cell
  layout, the 4.6 % Explorer difference, and the new behaviours above.
- The 0.4.x-era entry below that called the short-exposure bitstream
  "byte-identical" to the legacy one is corrected in place (D3). The Live View
  shutter default is 0.2 µs; an earlier entry below says 0.1 µs.

### Tests

- 216 tests (from 108). New: the 64×64 geometry and the conversion of old
  64×64 masks, decode values worked out by
  hand from the MATLAB reference, the fast decode against the old one, the
  replay scan, every data-quality verdict, the metadata replay path, file
  locking and foreign files, the firmware store's names and failure paths, the
  default code page, the tabs' state machines with fake workers (no exe is
  started), the close path, and bad stored settings. Every mutation that
  survived the audit's checks is now caught.
- The tests no longer touch the registry (QSettings goes to a temporary INI
  file) and remove their temporary folder when they end. CI lists skipped
  tests (`-rs`), and a worker test that would hang now fails after 10 s.

## [0.6.0] - 2026-11-05

### Added

- Custom firmware. Every Firmware box (Single Acquisition, Chain Acquisition,
  Live View) now ends with *Add custom firmware…*: pick a `.bit` (e.g.
  `Kelpie_FW_external_APD.bit`), name it, and say whether it follows
  `short_exposure` or `long_exposure` timing. The app copies it into
  `%LOCALAPPDATA%\DAPKEL\dapkel-rtp\firmware` (per user, shared by the exe and
  a source run), one folder per firmware laid out as
  `<name>/bitfile/Kelpie_top.bit` plus a `firmware.json`, so it is listed again
  after a restart, with a newer exe, and after the original is deleted. The
  shipped bitstreams and the release exe are untouched. *Remove custom
  firmware…* deletes the copy; a firmware still selected in any box cannot be
  removed. *Open firmware folder…* shows the folder in Explorer.
  Adding or removing on one tab updates the other tabs' boxes without changing
  their selection or reprogramming the FPGA.
- `metadata.json` gains `firmware_name` (top level and under
  `power_management`). `firmware_version` stays the timing model, the word
  `dapkel` reads; for a custom firmware it is the timing it was added with, and
  `firmware_bitfile_source` reads `custom: <name> (added from <path>)`.

### Changed

- Saved pixel masks move to `%LOCALAPPDATA%\DAPKEL\dapkel-rtp\masks`, from a
  `masks` folder beside the exe (or `src/dapkel_rtp/params/masks/` from
  source). An exe kept on the desktop no longer puts a folder there, and a
  newer exe finds the same masks. On first start the old folder's masks are
  copied across once; the originals stay, and nothing already in the new
  folder is overwritten.
- The FPGA state now tracks which bitstream is loaded, not just its timing
  model, so switching between a shipped firmware and a custom one with the same
  timing reprograms the FPGA. A custom firmware whose copy has gone stops Power
  Mgt with an error instead of falling back to the legacy bitstream.

## [0.5.0] - 2026-11-04

### Added

- Hot-pixel masking in Live View, ported from daplis-rtp. Ctrl+click a pixel
  on the map to mask or unmask it, or open *Edit mask…* for a window that
  lists the masked pixels and takes new ones typed as `row,col` (ranges
  allowed, e.g. `30,0-3`). A masked pixel is drawn blank with a cross and left
  out of the colour scale, the mean/median/max and the peak occupancy, and the
  map already on screen is redrawn at once. 32×32 and 64×64 keep separate
  masks. *Reset mask* clears it. The mask lives in `gui/pixel_mask.py`.
- *Save mask…* / *Load mask…* in Live View. Saving asks for the
  daughterboard and motherboard (e.g. D0 and M0) and writes `D0_M0.json`,
  which holds one mask per map (`32x32`, `64x64`) as `[row, col]` pairs;
  saving one map keeps the other, and replacing a different saved mask asks
  first. Files go to `src/dapkel_rtp/params/masks/`, or to a `masks` folder
  beside the exe when frozen, since the onefile bundle's own folder is
  deleted on exit.
- A test suite (`tests/`, run with `pytest` after `pip install -e ".[dev]"`)
  and a *Tests* workflow that runs it on every push and pull request, on
  Windows and Ubuntu for Python 3.10–3.15. No camera is needed: the tests
  write synthetic `.bin` files with known pixel fields and check `unpack`,
  the hitmap and its block-replay detection, the data-quality verdicts and
  the `metadata.json` store against them, and build the full GUI window
  headless. Before this nothing was tested, and the only CI job built the
  exe on Python 3.11.
- The release workflow starts the exe it built before publishing it. With
  `DAPKEL_RTP_SMOKE_TEST` set to a file path, the exe builds its main window,
  checks that the helper exes, programs, bitfiles and icons were bundled,
  quits on its own and writes what it found to that file
  (`gui/smoke.py`). A build that fails this is not released. Before, nothing
  ever started the published exe, so a file missing from `main.spec` would
  only have shown up on a user's PC.
- Clear messages when the PC cannot run the helper exes
  (`functions/system_check.py`). A helper that Windows refuses to start,
  because the Visual C++ 2015–2022 runtime is missing, reports which DLLs
  are missing from System32 and where to get the redistributable. Before,
  it reported only `exit code 3221225781`, and the live view retried that
  forever. An Output Folder, file name or program path with characters
  outside the PC's ANSI code page is refused before the exe starts: both
  helpers read their arguments as ANSI, so the exe would have got `?` in
  their place. The README has a new *System requirements* section listing
  the Visual C++ runtime and the Opal Kelly USB driver.

### Changed

- Dependencies are capped below their next major version (`numpy<3`,
  `matplotlib<4`, `PyQt5<6`) in both `pyproject.toml` and `requirements.txt`.
  They had lower bounds only, so the next major release would have been
  installed — and frozen into the next exe — untested. A test now fails when
  the two files disagree.

### Fixed

- `gui/gui/worker.py` could not be imported outside Windows: it read
  `subprocess.CREATE_NO_WINDOW`, which exists only there, so the GUI failed
  to open on Linux or macOS. It now falls back to no flag, as
  `functions/metadata.py` already did.
- A `TypeError` in `title_bar.dark_title_bar` printed in the interactive
  window on some interactions: Qt sends `WinIdChange` while a window's native
  handle is torn down or replaced, when `winId()` is `None`. Such a window is
  now skipped.
- Mouse zoom in Live View: scroll to zoom about the pixel under the mouse,
  drag to pan, double-click for the whole map. The zoom survives refreshes,
  window resizes and a restart in the same mode, and the toolbar's Home still
  returns to the full view.

## [0.4.1] - 2026-11-02

### Changed

- The frame-count picker offers eight choices instead of every block:
  8192, doubling up to 524 288 (1 to 64 blocks), then 1 024 000.
- Each option in the frame-count picker shows the file size it means in
  brackets, in whole decimal MB, e.g. "65 536 (134 MB)". The box sizes itself to the longest
  label instead of a fixed 100 px, which cut "1 024 000" off.

### Fixed

- Frame counts stop at 1 024 000 (125 blocks of 8192), the most a run can
  take: the picker on Single and Chain Acquisition no longer offers 1 032 192
  to 1 048 576, and Live View's Frames/acq no longer goes up to 1 100 000.

## [0.4.0] - 2026-11-01

### Added

- Themes and a Preferences window, ported from daplis-rtp. *View → Theme* picks
  one of eleven presets: **Deep Space**, the look the application shipped with
  and still the default, plus the ten daplis-rtp presets (dark: Cyberpunk,
  Midnight, Night wave, Blueprint, High contrast; light: Daylight, Komorebi,
  Earth, Solarized, Publication). *View → Preferences…* (Ctrl+,) changes the
  accent, the plot colours, the histogram colour, the hitmap colormap, the grid
  and both font sizes. The interface font defaults to *Auto*, which is the old
  window-height scaling. Every change applies at once, to the window and to the
  plots already drawn, and is stored per user through `QSettings`
  (`HKCU\Software\DAPKEL\dapkel-rtp`).
- Preferences also offers the window's own colours, not just the accent:
  window background, panels, input fields, buttons, borders, text, secondary
  and muted text, and the OK / Warning / Error status colours, in two columns
  beside the plot colours. Hover and button-fill shades are worked out again
  from whichever colour they belong to, so they keep matching.
- `gui/theme.py` holds the presets and the user's overrides; `gui/style.py`
  builds the stylesheet and the matplotlib settings from them, so nothing else
  in the GUI hard-codes a colour any more. Deep Space produces exactly the
  stylesheet and rcParams of 0.3.0.
- A *Help* menu beside *View*. *Help → User guide* (F1) opens a searchable
  guide, in its own window and in the current theme, at the section for the
  tab in front. It covers getting started, the key concepts (programs,
  firmware, Power Mgt and the shared FPGA state, frame blocks, chip bits, the
  files written), every control on every tab, the Data Quality verdict rules,
  themes, troubleshooting and shortcuts. *Help → About* gives the version.
  The text lives in `gui/help_content.py`, apart from the window code in
  `gui/help.py`, so it can be kept in step with the tabs.
- Every window's Windows title bar is dark, whatever the theme and whatever
  the system's light/dark setting (`gui/title_bar.py`).

### Changed

- The frame-count picker offers every whole 8192-frame block up to 1 048 576
  frames (2 GiB, the board's DDR3), not just the first four.
- Single and Chain Acquisition start on the ORT program instead of S3C.
- `style.apply_mpl_dark` is now `apply_mpl_theme`.

## [0.3.0] - 2026-09-15

### Added

- An application icon, in every size Qt and Windows actually ask for. The
  artwork is drawn once at 1024 px (`assets/dapkel-rtp-icon.svg`, and the
  browser render of it beside it); `tools/make_icons.py` resamples that into
  `src/dapkel_rtp/resources` as six PNGs (16/32/48/64/128/256) and a `.ico`
  carrying seven. Qt is handed the whole set rather than one large image
  because it scales whatever it is given, and a 16 px title-bar icon
  downscaled on the fly from 1024 px arrives as a smudge. The rendered files
  are committed on purpose: the release build has no image library available
  to it and renders nothing itself, so re-run the script after the artwork
  changes and commit what it writes.
- `gui/app_icon.py`, which also claims an "application user model ID"
  (`cvut.fjfi.dapkel-rtp`) before the first window exists. Without that claim a
  Python process inherits the interpreter's identity, so the window showed our
  icon while the taskbar button showed Python's — and grouped with every other
  PyQt application running. It is a no-op off Windows, where the desktop
  matches a window to its launcher by the class name Qt already sets.
- `hitmap.peak_occupancy` — the fraction of frames the single busiest pixel
  fired in, with that pixel's row and column. This is the one number that says
  whether the rate map still means what it looks like: the readout reports at
  most one firing per macropixel per frame, so a bright pixel's response
  compresses long before it pins, and doubling the light raises the shown rate
  by 98% at an occupancy of 0.02 but only 10% at 0.90. Nothing is corrected and
  no threshold is defined here — where linearity stops being good enough is a
  judgement about the measurement, not a property of the data.
- The pixel's coordinates come back with the fraction because the fraction
  alone cannot tell the two cases apart. High occupancy inside the beam spot
  means the shutter is too long for the signal; the same figure on a lone pixel
  out in the dark field is a hot pixel, and shortening the shutter for its sake
  would only throw signal away. The operator reads the coordinates against the
  map and decides.
- `widgets.TimedProgressBar` (with `format_duration`), a progress bar that
  carries elapsed and estimated-remaining time and paints its own text — dark
  over the filled chunk, light over the empty groove, because no single colour
  is readable over both. Used by the acquisition, chain and data-quality tabs.

### Changed

- Live View states the peak occupancy in timestamp mode, as a bare number with
  no word judging it. A label like "saturating" reads as "pinned" when 64% is
  not. Count mode does not show it: there the hitmap sums real counts up to the
  9-bit field's limit, so the ratio would be a fraction of nothing.
- The three progress bars no longer pin their own height. They are sized from
  `TimedProgressBar._MIN_HEIGHT`, which follows the bar's font; the fixed 18/22
  px clipped the text once that font grew. The bar's font is now three points
  above the other monospaced widgets — it is the one readout watched from
  across the room during a run that takes minutes, and it has a whole line to
  itself.
- The chain tab runs one clock for the whole chain rather than per job, since
  the number someone waiting on it wants is when the *chain* ends.
- `main()` can be called more than once in an interpreter that outlives it — a
  notebook, the VS Code interactive window. The QApplication and window are
  module globals rather than locals, because dropping them at return destroys
  the two in an order Qt does not survive: the second run died inside Qt with
  an access violation, no traceback, just "the kernel died". The event loop is
  entered on every call unless something else is already spinning one, which is
  only true under `%gui qt`; deciding that from "does a QApplication already
  exist" was wrong, because after the first run one always does, and the window
  then came up blank and dead.
- The icon is set on the QApplication rather than the window, so every
  top-level window inherits it, message boxes included.
- `main.spec` stamps the `.ico` into the executable, so a downloaded build
  carries the icon in Explorer, on the desktop and in Alt-Tab before it is ever
  run, and bundles the PNGs explicitly — they are read by name through
  `importlib.resources` and never imported, so PyInstaller's analysis cannot
  see them. `pyproject.toml` and a new `MANIFEST.in` ship the same files in the
  wheel and sdist. The 1024 px master and the SVG stay in `assets` and are
  deliberately not shipped.
- The icon artwork has no wordmark and fills its own canvas, both for the
  taskbar. At 16 px the wordmark resampled to an illegible smear across the
  bottom third and crowded the sensor grid — the only part that still reads at
  that size — into the top. Separately, the tile drew 30 px in a 32 px taskbar
  slot against a full 32 for VS Code and Paint, because a transparent margin
  baked into artwork is margin Windows still counts as part of the icon; the
  SVG's viewBox is cropped to the tile for that reason. The 5x4 matrix of large
  cells replaced an 8x6 of small ones for the same reason in a different guise:
  the tile is darker than the taskbar itself, so the squircle has no silhouette
  and only the lit cells register as the icon at all. Measured on a #1f1f1f
  taskbar, that roughly doubled the share of the slot that actually glows.
  Shrinking the cells or restoring the outer margin would undo it.

### Removed

- The live view's repaint-rate readout. The preview refreshes a few times a
  second, each pass a whole acquisition plus its decode, and stating that next
  to the word "frame" — which here means a 9 µs camera frame, i.e. 111 kfps —
  put two numbers four orders of magnitude apart under one name and helped
  nobody read the map. The hitmap count is shown instead.

## [0.2.0] - 2026-08-09

### Investigated: a `.bin` holds more frame slots than the run asked for

Settled, so it does not need asking a third time. The operator enters 10 000
frames and every file measured is 16 384 frame slots. **The camera records
exactly the 10 000 asked for.** Slots 10 000–16 383 are a **byte-exact replay of
slots 1 808–8 191** — offset exactly 8 192 frames, which is 16 MiB.

Measured by hashing all 16 384 slots of each file: exactly 10 000 unique, first
duplicate pair `(1808, 10000)`, one distinct repeat offset `[8192]`. Identical in
`2026.07.22/SPDC_ORT1/2/50/100.bin`, `2026.07.24`, `2026.07.27`, `2026.07.31`
(`ORC`, count mode) and `2026.08.03` — and `slots[10000:16384] ==
slots[1808:8192]` holds byte-for-byte on the count-mode `2026.06.29`,
`2026.07.03` and `2026.07.08` DCR files too. Timestamp and count programs,
internal and external trigger, weeks apart: deterministic plumbing, not residue.

The file size is quantised to 16 MiB blocks, `slots = 8192 * ceil(nframes /
8192)` — not "the next power of two", which the 800-frame live-view file
(8 192 slots) rules out. The exe's own transfer size `ep 0x07 = nframes*512 - 8`
= 20 479 968 B is *smaller* than the 33 554 432 B file, so the length comes from
the exe's buffer, not that register. And because the duplicates are perfectly
frame-aligned across every file, there is no 32-byte shortfall anywhere: the
`-8` is benign and the last frame is complete.

Consequences, stated precisely because they are easy to overstate:

- Nothing is being discarded and there is **no extra data**. Re-analysing at
  16 384 frames would double-count 6 384 frames per file — inflating counts ~64 %
  and injecting duplicated timestamps into every histogram.
- The photon rate was already right, and for a better reason than
  self-consistency: `accumulate_hitmap`'s `read = min(nframes, frames_in_file)`
  reads exactly the real frames.
- `nframes * frame_acq_time` is the correct camera time. It is not 1.64× short.
- Host side is clean: `worker.py` passes the spin box value to `argv[3]`
  verbatim, with no rounding anywhere.

Wall clock, from file mtimes: the 100-file 2026-07-22 batch took 68.2 s, median
0.649 s per acquisition, against 96.85 ms of camera time per file — a **~14 %
duty cycle**.

### The existing data is all short_exposure

> **Correction (2026-12-10).** The "byte-identical" statement below is false,
> and was false in the commit that made it (44b0df7). The three tracked
> bitstreams are three different files:
>
> | file | sha256 | bytes | build date in the `.bit` header |
> |---|---|---|---|
> | `params/camera/bitfile/` (legacy) | `8c8d6d59…` | 2 894 673 | 2026/07/27 |
> | `params/camera/short_exposure/bitfile/` | `30523ed5…` | 2 798 117 | 2026/08/05 |
> | `params/camera/long_exposure/bitfile/` | `ed35696c…` | 2 776 373 | 2026/04/09 |
>
> So the repository does not show which bitstream the existing data was taken
> with, and choosing *short_exposure* today loads a different build from the
> legacy one. The legacy folder also held the 2026/04/09 build (now the
> long_exposure file) from 31de4b3 (2026-07-06) until a0df966 (2026-07-28). The
> wall-clock argument below still holds for the 2026-07-22 batch; the
> bitstream argument does not, and the original text is kept as it was
> written.

That wall clock excludes a millisecond-scale frame for the 2026-07-22 batch
(10 000 frames at a 10 ms frame would be 100 s per file, not 0.65 s), which
contradicted the belief that it was long-exposure data. The bitstreams settle it:
`params/camera/short_exposure/bitfile/Kelpie_top.bit` is **byte-identical** to
the legacy `params/camera/bitfile/Kelpie_top.bit` that every run so far was taken
with (sha256 `8c8d6d59f1716369…`, 2 895 KB), while the long-exposure bitstream is
a different file (`ed35696cc2640258…`, 2 776 KB).

So every `.bin` on the drive was acquired with the short-exposure firmware: a
fixed 9 µs frame, consistent with the ~9.7 µs the counter reads back and with the
0.65 s-per-file wall clock. Nothing has yet been taken in long-exposure mode.

### Investigated: the live-view rate does not depend on the frame count

Raised because the previewed rate visibly moves when `Frames/acq` changes, which
it must not — more frames buy precision, not a bigger number. The reduction is
clean; the *summary statistics on screen* were the ones moving.

Measured on `2026.08.07/SPDC_10MHz/SPDC_10MHz_S0T101.bin` (8192 frames, all
carrying data), reading prefixes of 50 → 8192 frames of the **same** file, so
the light is identical by construction:

| frames | one count | mean | median | max |
|-------:|----------:|-----:|-------:|----:|
| 50 | 100 kHz | 24.2 kHz | 0 | 1.60 MHz |
| 200 | 25 kHz | 22.1 kHz | 0 | 1.28 MHz |
| 1000 | 5 kHz | 22.6 kHz | 5.00 kHz | 1.27 MHz |
| 8192 | 610 Hz | 22.5 kHz | 7.32 kHz | 1.33 MHz |

The mean is flat to ±2 % over a 164× range of frame counts — and ±0.6 % across
six consecutive files at 8192 frames (22.34–22.60 kHz), so that ±2 % *is* the
counting noise, not a trend. The rate is nframes-invariant, as it should be.

The median and the max are not, and cannot be. A pixel that fired `k` times in
`N` frames reads `k / (N * shutter)`, so the map is a grid of that step: 100 kHz
per count at 50 frames, 610 Hz at 8192, against a median pixel of ~7.3 kHz. At
50–200 frames the median pixel has not fired at all and reads 0; at 1000 it has
fired once and reads one whole rung, 5 kHz. The max is the extreme of 1024 such
estimates and sets the colourbar top, so the entire colour scale moves with it.

Rule of thumb: the median pixel here fires once per ~680 frames, so ~68 000
frames are needed for 10 % on a single pixel. The mean reaches that in tens.

### Added

- `metadata.json` beside every acquisition, one record per run, appended to a
  `runs` array so a folder can hold several (a `Start#` continuation, or two
  chain jobs sharing a folder). Written by `AcquisitionWorker` from the
  parameters it actually passed to the exe, so it cannot drift from what ran.
  Written once after the first file with `status: "running"` and again at the end
  with the outcome (`completed` / `aborted` / `failed`), both under the same
  `run_id`; a leftover `"running"` means the app never got to finish. Atomic
  (temp + replace), and an existing `metadata.json` this app did not write is
  never overwritten — the record goes to `metadata_dapkel_rtp.json` instead.
- The record carries the `readout` block above — requested `nframes` *and* the
  raw file shape side by side, since those two disagreeing is the whole story
  and keeping one destroys the evidence. `readout.verified` byte-compares the
  tail of the run's first file once per run, so a firmware change shows up
  instead of being assumed away.
- Firmware selector (`short_exposure` / `long_exposure`). `Kelpie_v2_pwr_mgt.exe`
  takes no bitstream argument — it opens the hardcoded relative path
  `./bitfile/Kelpie_top.bit` — so a version is chosen by launching it from
  `params/camera/short_exposure/` or `params/camera/long_exposure/`, each with
  its own `bitfile/`. Nothing is copied or overwritten and both bitstreams stay
  inspectable. Changing the selection reprograms the FPGA immediately, exactly as
  changing the program already did. Until a bitstream is placed the app falls
  back to the legacy `params/camera/bitfile/` and says so, and the record marks
  `firmware_bitfile_source` accordingly.
- Bias-voltage box (default 22 V, 0 shows blank and records `null`). The app
  cannot set the supply; this is the first time the number has been recorded
  anywhere machine-readable — until now it lived only in folder names like
  `22V`.
- The acquisition tab shows the derived frame length and the run's total camera
  time, and the chain tab shows them per job. It is the number that says whether
  a run takes 0.1 s or 100 s.
- `hitmap.independent_frames` measures where the replay starts without needing a
  record, and `hitmap.tail_is_replay` checks it exactly when `nframes` is known.
- `functions/timing.py` — the one place that answers how long a frame takes and
  how long its shutter is open. The frame length used to be derived three
  different ways (a counter file, the exposure register, a hardcoded 9 µs), which
  is how the app came to disagree with itself and with `dapkel`. The firmware
  vocabulary and the 9 µs readout constant were also defined in three files;
  now once.
- Live View has the same firmware selector as the acquisition tabs, and shows the
  frame length its rate divides by. It needed one: without knowing the firmware
  the previewed colourbar has no defensible unit, which is what reading it out of
  `frame_rate_cnt.txt` amounted to.

### Changed

- Two keys describe the timing, and they describe both firmware versions with no
  nulls: `open_shutter_time_s` (how long the shutter is open in one frame — the
  register times 5 ns, in *both* versions) and `frame_acq_time_s` (how long one
  frame takes: a fixed 9 µs under `short_exposure`, `open_shutter + 9 µs` under
  `long_exposure`). This deliberately does **not** reuse `dapkel`'s
  `frame_cycle_s` / `exp_time_s` / `exposure_window_s` triple, which needs a null
  in every record and puts two near-identical names on two different quantities.
  Nothing reads an rtp acquisition record yet, so the divergence costs nothing
  today; when the two are wired together, `dapkel` learns these names. Do not
  "fix" it back. `firmware_version` keeps `dapkel`'s exact vocabulary, because
  that one *is* shared.
- `wallclock_time_s` keeps `dapkel`'s meaning — `total_frames *
  frame_acq_time_s`, derived camera time. The measured host duration is a
  separate key, `wallclock_time_measured_s`. They differ by 7× on real data, so
  one name for both would make every rate wrong by that factor.
- The acquisition tab's `Exp` box is now `Shutter:` and is capped at 9 µs under
  `short_exposure`, where a longer value is meaningless; it becomes
  `Shutter X:` with no cap under `long_exposure`. A cap that moves the operator's
  value is logged, never applied silently.
- Data Quality lists file sizes in *slots*, not "frames" — the count is the
  block-padded file size, never a frame count.
- **Frames is a picker, not a free number**, on Acquisition, Chain Acquisition
  and Data Quality: 8192, 16 384, 24 576, 32 768 — whole 16 MiB readout blocks
  (`gui.widgets.FRAME_BLOCK`). A run that stops mid-block leaves the surplus
  slots replaying earlier frames, which is the whole subject of the first
  section above; offering only multiples removes the way in. Data Quality keeps
  its `all` entry. Live View deliberately keeps a free spin box: it throws every
  pass away, so a mid-block stop never reaches a file anyone keeps, and the
  frame count there is a refresh-rate choice.
- **Both live-view rates now divide by the live (shutter-open) time**, which is
  what `dapkel` divides by, so the two modes are comparable with each other and
  with the offline rate map: `rate = hitmap / (frames * live_per_frame)`, where
  `live_per_frame` is the open shutter under `short_exposure` (only that window
  of the fixed 9 µs frame is photon-sensitive; the rest is readout) and the whole
  `shutter + 9 µs` frame under `long_exposure`. This mirrors
  `dapkel.core.timing.resolve_live_time`'s `short_window` / `full_window` split.
  Two changes in one:
  - `MODE_TIMESTAMP` divided by a frame period read out of
    `frame_rate_cnt.txt`, and showed no rate at all when that file was missing or
    failed its plausibility check. Nothing reads that counter now, so a rate is
    always available and always defensible.
  - `MODE_COUNT` divided by the shutter already, and keeps doing so — the
    intermediate version of this branch moved it to `frame_acq_time` on the
    mistaken belief that `dapkel` normalised by the frame. It does not: it
    divides by `nframes * n_files * acq_window`.
  A zero shutter under `short_exposure` leaves nothing trustworthy to divide by
  (register 0 still returns counts, so the true window is unknown, not zero), so
  the counted map is shown instead of a rate invented from a default.
  One deliberate difference from `dapkel` remains: `frames` here is the number of
  frames that *carried data*, not the number requested, so a pass that starts
  with idle frames does not dim the whole map. `dapkel` divides by the requested
  `nframes`, so it reads lower than the live view by that fraction.
- Live View leads with the **mean** rate over the array, then median and max,
  and the status line says what one photon is worth (`one count = 5e+03 Hz`).
  The mean is the one number that does not move with `Frames/acq`; the other two
  are grid artefacts at low frame counts, per the section above. The `Frames/acq`
  tooltip now says so at the control itself.
- Live View's shutter default was 20 µs, which under `short_exposure` is longer
  than the whole 9 µs frame — it can only ever have been a long-exposure value or
  a number the firmware ignored. Now 0.1 µs, the operator's stated typical
  window.
- `hitmap.resolve_frame_period` is gone, with `_READOUT_FLOOR_S` and
  `_PERIOD_CEILING_S`, the plausibility guard that existed only to sanity-check
  the counter. `live_time_per_frame(mode, firmware_version, open_shutter_time_s)`
  replaces the old `(mode, exposure, folder, nframes)` signature — it no longer
  needs a folder, because it no longer reads anything from disk.

### Fixed

- Data Quality's `Frames = all` read every slot in the file, so on a
  10 000-frame acquisition it histogrammed 6 384 frames twice — 39 % of every
  default-setting check was duplicated entries. It now measures where the replay
  starts and stops there, and the report says which limit it used and why.
- No measurement data ships in the release or reaches git. `main.spec` bundled
  the whole `functions/helpers` folder, which is also the app's default output
  path, so every acquisition sitting there went into the exe —
  `live/live.bin` alone was 16 MB of stale preview data. The four vendor
  binaries are now listed individually and the payload is 9.1 MB instead of
  25.9 MB. `.gitignore` gained `*.bin` (the two folder rules only covered the
  default paths, so an acquisition taken anywhere else in the tree was still
  offerable to `git add`) and `frame_rate_cnt.txt`. Nothing of the kind was
  tracked, so this is a guard, not a removal.
- Data Quality creates its default folder before the first scan. It used to
  exist only because the release bundled it — with stale acquisitions inside —
  so dropping that would have opened the released app on `⚠ Not a folder`.
- Each tab cached the FPGA's loaded program privately, so reprogramming from one
  tab left the others believing something untrue: hitting Run on the acquisition
  tab after a live-view session went ahead with whatever program live view had
  left loaded. The state now lives in one place (`gui/fpga_state.py`); a tab that
  reprograms publishes it, and the others disable Run until Power Mgt has been
  run again rather than reprogramming themselves and racing for the board. Live
  View clears the state instead of publishing one — in 64×64 mode it reprograms
  per quadrant inside its worker loop, so what is loaded when it stops is not
  knowable, and unknown is the honest answer.

### Removed

- **Nothing in the app reads `frame_rate_cnt.txt`.** `grep -rn frame_rate_cnt`
  over `gui/` and `functions/` now returns only this CHANGELOG, the two reference
  scripts flagged below, and prose explaining why it is not used. The exe keeps
  writing the file and the app leaves it alone.

  It is not usable as a frame period. Across the group's drive it holds 11
  distinct values, it is overwritten by every acquisition so only the last
  survives, and it does not track the exposure register coherently: the
  50/100/200/500 ns sweep preserved in `2026.07.31/hitmap test` reads 9.700,
  9.710, 9.700 and 9.770 µs per frame — not monotonic, and 50 → 500 ns moves the
  period by 70 ns where the register asks for 450 ns. One live-view folder's
  value implies ~8 300 frames for a file holding ~500.

  Under the `dapkel` reading (total ticks ÷ `nframes`) the large values do land
  at 9.685–9.770 µs, which is why the period was believable for so long.

### Flagged, not fixed

- `matlab/extract_DCR.m` carries a warning header: it reads the counter as ticks
  *per frame*, so its frame period is a factor of `nframes` too long — 96.85 ms
  instead of 9.685 µs — making every DCR it prints 10 000× too small. The ports
  `extract_dcr.py` and `dcr_hitmap.py` share the error. These are reference
  copies of what the group runs, so nothing was corrected on the operator's
  behalf; the decision is theirs.
- `functions/tools/exposure_sweep.py` conclusions are marked **unproven**. Its
  channel 1 was that same counter, so "the frame period did not move, therefore
  the firmware ignores the exposure register" was never supported — the
  instrument reading the period had no resolution to speak of. Its counts channel
  is unaffected. Re-deriving needs host wall-clock timing or a scope on the frame
  trigger.

## [0.1.0] - 2026-08-02

### Changed

- Live view now previews an accumulated hitmap instead of a single decoded
  frame, following dapkel's `hitmap_analysis`: every frame the acquisition
  wrote is reduced into one map and the colourbar reads photon rate.
- Live view no longer mirrors the image horizontally, so its orientation
  matches the offline hitmap plots.
- The colour scale spans the full measured range. Hot pixels are shown as
  counted — nothing is clipped, and the scale is not smoothed or carried over
  between refreshes.
- Nothing displayed is estimated. The count-mode rate divides by the exposure
  the GUI set; the timestamp-mode rate divides by the frame period the exe
  measured into `frame_rate_cnt.txt`, and when that is missing or fails its
  consistency check the counted map (frames fired) is shown in its own units
  instead of a rate derived from an assumed frame period.
- Every frame is counted: the previous 5000-frame preview cap is gone. Long
  acquisitions are decoded in chunks instead, so a million-frame acquisition
  costs bounded memory rather than being truncated or running out of it.
- The live view keeps acquiring until Stop. A failed acquisition — the exe
  exiting non-zero, an exe that cannot be started, a 0-byte/short/undecodable
  `.bin`, a failed quadrant reprogram, or an unexpected error — is reported and
  retried after a short pause, instead of ending the preview.
- In 64x64 mode each quadrant is normalised by the frames that quadrant
  delivered rather than rescaled onto a common frame count, and the title
  reports the spread when they differ.
- Disabled line edits, combo boxes and spin boxes are now dimmed like the
  buttons already were; previously they looked live while ignoring every
  click. Affects every tab.

### Fixed

- Live view picks the reduction from the loaded program, as
  `hitmap_analysis` does. For the timestamp programs (`ORT`, `S*T`, `C*T`, the
  OR/coincidence programs) `unpack`'s `photon_counts` holds coarse-timestamp
  bits, not counts; summing it weighted every firing by a random 1..~90, which
  showed up as speckle, a peak that jumped between refreshes and column
  structure. Those programs now use the occupancy reduction
  (frames with a valid timestamp) and a rate in Hz, bounded by the one
  firing per frame period the readout can report; the `*C` programs keep the
  summed-count reduction and cps.
- Frames that carry no data are excluded from the hitmap and from the rate
  normalisation. The `.bin` is a fixed 16 MiB DDR3 dump, so it contains both
  slots the acquisition never wrote (all-zero) and idle-pattern frames from
  before data started flowing (every word identical — 152 of 800 on one
  acquisition). Counting them diluted the rate by however many a pass happened
  to begin with, dimming and brightening the whole map between refreshes.
- Live view snapshots `nframes`/exposure once per pass. Both were read from the
  worker's params dict twice — once for the acquisition, once for the decode —
  while the spinboxes can mutate them from the GUI thread in between, so an
  edit mid-pass could have the decode read frames that pass never wrote and
  mix in the previous acquisition's data.
- The live-view `.bin` is emptied before each acquisition, so a pass that
  writes fewer frames than the one before it cannot leave the previous
  acquisition's frames in the tail of the fixed-size buffer to be accumulated
  as if they were current.
- The live-view worker always signals completion, even if it hits an internal
  error. Previously an unhandled exception in the worker thread left the tab
  with Stop enabled and no frames arriving, which looked exactly like the
  acquisition having stopped for no reason.

### Added

- **Data Quality tab.** Point it at the folder being acquired into, pick one
  of the `.bin` files it lists, press Run: the file is decoded and its TDC-code
  distribution is shown, the check `dapkel.functions.data_quality` runs
  offline, now available in the app that took the data. It answers the one
  question worth answering while the camera is still set up — did the TDC
  actually record timing? — which otherwise fails silently, `unpack` returning
  plausible integers and every downstream analysis still producing a shape.
  Codes can be pooled over the whole array or histogrammed for one pixel, and
  the per-pixel valid-timestamp map beside the histogram shows whether the
  timing came from the whole sensor or a corner.
- `dapkel_rtp.functions.data_quality` — file listing with frame counts and
  program tags, chunked accumulation of a file's exact per-code histogram
  (so pooling every pixel of a million-frame acquisition costs a fixed ~64 kB
  instead of a billion values), the statistics drawn from it, and a
  three-way verdict.
  - No verdict is given for a `*C` (count) file, where the bits decoded here
    are photon counts rather than time and still make a plausible-looking
    distribution — nor for a file whose name carries no program tag, until
    you say which program wrote it. The numbers are always reported either
    way; only the verdict waits on knowing what it is judging.
  - The verdict thresholds are heuristics over those reported numbers, not
    physics, and are named constants in one place. A narrow spread is only
    ever `SUSPECT`, never `FAIL`: a pulsed source at a fixed delay
    legitimately concentrates the first-photon times.
  - Frames that carry no data are dropped structurally, by the same
    `hitmap.valid_frame_mask` the live view uses, so the unwritten tail of
    the fixed-size DDR3 dump is not counted as frames that failed to record.
- `dapkel_rtp.functions.hitmap` — the two hitmap reductions, dead-frame
  detection, chunked accumulation, photon-rate conversion (cps/Hz) and the
  full-range colour limits.
- `dapkel_rtp.functions.unpack.unpack` — shift/mask decoder, bit-for-bit
  identical to `unpack_kelpie_binary_data` but ~10x faster, with options to
  skip timestamp decoding and to start at a given frame. Together those are
  what make counting every frame of an acquisition per refresh affordable.

## [0.0.1] - 2026-07-05

Initial commit.

### Added

- GUI, functions for starting single acquisition and a chain of acquisitions, and a live view tab.
