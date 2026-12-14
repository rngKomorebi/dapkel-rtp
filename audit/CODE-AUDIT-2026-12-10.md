# dapkel-rtp code audit — 2026-12-10

Audited: `develop` at `28524b0` ("Added option to run custom FW"), version 0.6.0. Read-only: nothing in
the repository was changed except that this file was added.

## Verdict

The numeric core is in good shape. Decoding, hitmap, rate, timing and data-quality code is correct
as far as it could be checked, handles empty and broken files cleanly, and a strong test suite
pins it (10 of 14 deliberate breakages were caught).

The problems sit around the core, in four clusters:

1. **The 64×64 live map puts two quadrants in the wrong cells (B1).** The S2C and S3C positions
   are swapped. This is the same bug `dapkel` fixed in its own CHANGELOG, and it was never carried
   over.
2. **Data can be lost or mislabelled in normal use.**
   - The released exe's default output folder is deleted when the app closes (B2).
   - Closing the window kills running acquisitions without asking (B3).
   - Repeated or chained runs silently overwrite existing files (B4).
   - Several paths let one tab reprogram the FPGA under another tab's run (B5–B9).
3. **Robustness.** An exception in any Qt slot kills the app with no message (B11), and one bad
   stored setting stops it from starting (B12).
4. **Documentation that contradicts the code.**
   - Under short_exposure, the help text and the on-screen frame label name the wrong rate
     divisor, a factor of 45 at the default shutter (D2).
   - The CHANGELOG's "byte-identical bitstream" claim, on which data provenance rests, is false
     (D3).

**Rewrite answer: no.** The slow step is slow because of its array layout, not because of Python.
A same-language version is 4.5–6.5× faster with identical results. After that fix, each live pass
is limited by the camera exe (~73 ms) and the matplotlib redraw (~120 ms), and a port would change
neither.

## How this was checked

**Read in full by the lead:** the core and the hot path.
- `functions/unpack.py`, `hitmap.py`, `timing.py`, `data_quality.py`
- `gui/gui/worker.py`
- `src/main.py`, `main.spec`, `pyproject.toml`, `requirements.txt`, `MANIFEST.in`, `.gitignore`
- both CI workflows

**Read in full by four parallel reviewers.** Each was given the code and the confirmed facts, not
the lead's hypotheses.
- **Tabs:** live view, acquisition, chain, data quality, pixel mask.
- **Platform:** metadata, firmware store, system_check, paths, packaging, CI.
- **Application shell:** main window, widgets, theme, style, preferences, help.
- **Tests, docs and hygiene:** every test file; README, CHANGELOG and the in-app help checked
  against the code; inventory of legacy code.

Each High finding, and each finding that drives a recommendation, was re-read against the source
by the lead. Anything not re-checked is marked *(reviewer, not re-checked)*.

**What was run.** Project venv `C:\Users\bruce\venvs\dapkel-rtp`: Python 3.11.5, numpy 2.4.6,
PyQt5 5.15.11, matplotlib 3.11.0, pytest 9.2.0. All runs used a `git archive` copy in a scratch
folder, with `QSettings` redirected from the registry to an INI file, plus `TEMP`, `LOCALAPPDATA`
and `MPLCONFIGDIR` redirected.
- **Test suite:** 108 passed, 1 skipped (the skip is the off-Windows code-page test).
- **Lint:** ruff 0.16.1 with rule sets `F,E9,B,S,C90,PLE,PERF`.
- **Benchmark:** the hot path on the real `live/live.bin` (1000 frames) and on synthetic files of
  8 192, 50 000 and 200 000 frames, with a same-language fast version checked to give exactly the
  same result. The live-view redraw was timed offscreen.
- **Real data:** a probe over all 1000 local `exp time scope test_ORT*.bin` files (10 000 frames,
  timestamp mode).
- **Edge cases:** 0-byte, truncated, all-zero and degenerate files, odd program names.
- **Mutation checks:**
  - 14 mutations of the core, by the lead;
  - 10 mutations of `metadata.py`, 6 of `firmware_store.py` and 5 of `system_check.py`, by a
    reviewer.
- **Wheel build:** built from a clean copy and its contents listed.
- **Cross-check:** the sibling `dapkel` repository, read-only.

**Not done.**
- No camera: nothing that depends on hardware behaviour was run, and the `Kelpie_v2*.exe` helpers
  were never started.
- PyInstaller was not run, so the exe and its smoke test were not built or exercised.
- CI history was not checked (`gh` is not installed).
- High-DPI behaviour was not tested (offscreen only).
- Count-mode dark frames could not be probed (the only count file on disk is 0 bytes).
- No dependency vulnerability scan: the dependencies are version ranges, not pins.
- The conda install line was not tried.
- Only Windows with Python 3.11 was used.

**Severity.**
- **High:** wrong results or lost work in normal use.
- **Medium:** wrong in a plausible situation, or a real cost.
- **Low:** cosmetic, latent or rare.

## 1. Bugs

### Results and data

| # | Sev. | Where | Problem (+ fix) |
|---|---|---|---|
| B1 | High | `gui/gui/worker.py:457-462` | **64×64 stitching has S2C and S3C swapped.** `_SPAD_LAYOUT` is row-major (`S2C: (1, 0)`, `S3C: (1, 1)`), but the SPADs in a macropixel are indexed clockwise: `S0 S1 / S3 S2`, so S2 → (1,1) and S3 → (1,0). This is recorded as a fixed bug in `dapkel/CHANGELOG.md:905` ("`S2C` and `S3C` swapped, so quadrant data landed on the wrong cells of every (64, 64) map"), and `dapkel/src/dapkel/core/reduce.py:47` plus `dapkel/tests/test_spad_geometry.py` enforce it. As a result, every 64×64 live map shows S2 data where S3 belongs and the reverse, so a hot pixel or beam feature in those cells is reported at the wrong Row/Column, and 64×64 masks are saved in the wrong coordinates. No test catches it (see T1). *Fix:* swap the two entries, add a geometry test, and convert any 64×64 masks users have saved (exchange the (1,0) and (1,1) cells of each macropixel). |
| B2 | High | `tab_acquisition.py:458`, `tab_chain_acquisition.py:452`, `tab_data_quality.py:128`, `tab_live_view.py:385`, with `_paths.py:20-31` | **In the released exe, the default output folder is deleted on exit.** `functions_dir()` points inside `sys._MEIPASS`, the temporary folder a one-file PyInstaller exe unpacks into and removes when it closes; `_paths.py:51-53` says so itself. An exe user who keeps the pre-filled Output Folder writes every `.bin` and `metadata.json` there and loses them at exit. *Fix:* default to a folder under the user's Documents (or require a choice), and refuse any output path inside `sys._MEIPASS`. |
| B3 | High | `main_window.py:152-162` | **Closing the window kills running work without asking.** It calls `QThread.terminate()` on every running worker. There is no prompt, `abort()` is not used, and the `Kelpie_v2*.exe` child started by `subprocess.run` keeps running on its own, still holding the camera. The run's `metadata.json` stays at `status: "running"`, and an orphaned Power Mgt leaves the shared FPGA state wrong for the next run in the same kernel. Qt warns that `terminate()` can kill a thread while it holds a lock. The reviewer reproduced the orphaned child. *Fix:* ask before closing during a run; abort the worker; start the exe with `Popen` so it can be killed; wait for the thread; write the final metadata. |
| B4 | High | `tab_chain_acquisition.py:244-249` (`copy_from`), and the start paths at `tab_acquisition.py:651-729` and `tab_chain_acquisition.py:675-711` | **Repeated and chained runs overwrite existing `.bin` files without warning.** "Add Job" copies the prefix and Start#, so job 2 writes the same `data_ORT1.bin…` names as job 1. Running Single Acquisition twice with the defaults does the same. The exe does not truncate, so a shorter rerun leaves the old run's frames in the file tail, and `metadata.json` ends up with two records naming the same files. *Fix:* check for existing target files before starting; offer to continue from the next free index, or refuse. |
| B5 | High | `tab_chain_acquisition.py:791-794`, `883-887` | **Aborting a chain while it reprograms between jobs locks up the tab.** `_abort` only clears `_pending_jobs`, and `_on_chain_pwr_mgt_finished` then returns early without calling `_on_chain_done` or `FPGA.set_loaded`. Run, Power Mgt and Add stay disabled with Abort enabled, and the shared state still names the previous program although the FPGA now holds the new one. Other tabs then acquire under the wrong program name. Re-read by the lead. *Fix:* in that early return, record the program if the reprogram succeeded and call `_on_chain_done(False)`. |
| B6 | High | `tab_live_view.py:172-175, 486`; `tab_acquisition.py:547-551, 784` | **Tabs can drive the hardware under each other.** Live View keeps a private `_pwr_mgt_state` and never reads the shared `FPGA` state (re-read: the only `FPGA.` calls are `set_loaded` and `clear`). A program or firmware change in Live View triggers Power Mgt automatically, even while a Single or Chain run is going. The acquisition tab ignores FPGA changes while busy, then re-enables Run unconditionally when it finishes. The reviewer reproduced two outcomes: Live View summing timestamp bits as counts after another tab loaded ORT, and the rest of a long run acquired with a different program while still named and recorded as the original. *Fix:* one application-wide "hardware busy" lock that every tab checks before it starts any exe, and have Live View use the shared `FPGA` state. |
| B7 | Medium | `tab_live_view.py:619-622, 440-456, 609` | **Live View's firmware and program combos stay editable during a run, but the worker keeps the old values.** Switching to long_exposure mid-run updates the label and the shutter, while the worker keeps `firmware_version: short_exposure`, so the rate divisor is wrong. Changing the program mid-run shows the new program while the preview keeps the old mode. *(reviewer, ran it)* *Fix:* disable both combos while running. |
| B8 | Medium | `tab_live_view.py:405-408, 537-546` | **Switching 32↔64 while Power Mgt is running enables Start/Power Mgt again.** This lets two exes run on one board at once, and Power Mgt finishing during a 64×64 run publishes a false `FPGA.set_loaded(ORC)`. *(reviewer, ran it)* *Fix:* gate the buttons on `_pwr_worker` being idle. |
| B9 | Medium | `tab_chain_acquisition.py:769, 805, 832` | **A chain reads the folder, firmware and chip config live for every job, and none of those widgets is disabled.** Editing them during job 1 sends job 2 to another folder or firmware. *(reviewer, ran it)* *Fix:* snapshot them at Run, as the Single Acquisition tab does. |
| B10 | Medium | `tab_live_view.py:1044-1047`; `pixel_mask.py:340-341` | **A Ctrl+click can store an out-of-range mask pixel that crashes the app.** The bounds check uses the plotted shape, but the toggle goes to the mask of the selected mode. After a 64×64 run, switching to 32×32 and Ctrl+clicking at (50,50) stores (50,50) in the 32×32 mask, and the next frame raises `IndexError` inside a slot, which ends the process (B11). Bounds check re-read by the lead. *Fix:* check against `mask_window.shape`. |
| B11 | Medium | `src/main.py` (no `sys.excepthook` anywhere in `src/`) | **Any exception in a Qt slot ends the process with no message.** With PyQt5 5.15, an unhandled exception in a slot aborts the process; the reviewer saw exit code `0xC0000409` and empty stderr. In the windowed exe the window simply vanishes, and in the interactive window the kernel dies. This is what turns B10, B12 and B22 into crashes. *Fix:* install an excepthook that logs the exception and shows it in a message box. |
| B12 | Medium | `theme.py:669-688` | **One bad stored setting stops the app from starting, every time.** `load()` promises that a bad entry "must never stop the application opening", but `s.value(..., type=int)` raises `TypeError` for a non-integer font size, and colour overrides are stored without validation (a bad one raises later in `_rgb` or `rcParams.update`). The `ThemeManager` is built before any window, so recovery means editing the registry. No try/except was found on re-read. *Fix:* wrap each read, validate it, and fall back to the default. |
| B13 | Medium | `metadata.py:602-606` | **If another program has `metadata.json` open, the final record is lost.** `os.replace` raises `PermissionError` when an editor, indexer, antivirus or sync client holds the file. There is no retry, the `.tmp` file stays in the data folder, and the folder keeps the "running" record written after file 1 (`n_files_written: 1`). There is also no `fsync`, so a power cut can leave an empty file. *(reviewer, ran it)* *Fix:* retry the replace for a few seconds and `fsync` before it. |
| B14 | Medium | `firmware_widgets.py:292-311`; `firmware_store.py:62, 165, 268-275` | **A custom firmware name that differs only in case (`myfw` vs `MyFW`) replaces a firmware that is in use.** Windows paths are case-insensitive but the in-use check compares exact strings, so it misses. Later metadata records the new bitstream's hash and timing while the FPGA still runs the old one. Trailing dots and reserved names (`CON`, `NUL`) behave similarly. *(reviewer, ran it)* *Fix:* compare names case-folded; reject trailing dots and reserved names. |
| B15 | Medium | `worker.py:276` | **An OSError from `subprocess.run` (exe blocked by antivirus, access denied) is not caught in `AcquisitionWorker`,** unlike the live and power-management workers. The thread dies, `finished` is never emitted, and the tab stays in the running state with Abort enabled. *Fix:* catch it, as `_run_32` does. |
| B16 | Medium | `main.py:91-92`, `style.py:127` | **On high-DPI screens the interface text is tiny.** High-DPI scaling is never enabled (`AA_EnableHighDpiScaling` is absent), and every font size is in pixels. At 150–200 % Windows scaling the text shows at 1/2–2/3 of its intended size, and the largest Preferences size (24 px) cannot fix it. *(reviewer, plausible; not testable offscreen)* *Fix:* set the attribute before the `QApplication` is created. |

### Lower severity

| # | Sev. | Where | Problem (+ fix) |
|---|---|---|---|
| B17 | Low | `tab_live_view.py:804, 916-920` | After a mode switch, the first mask edit re-renders the last map, which snaps the mask window back to the old shape. A later Save can then save the 32×32 mask while the mode says 64×64. *(reviewer, ran it)* |
| B18 | Low | `tab_live_view.py:954-955`; `pixel_mask.py:163` | A hand-edited mask such as `"32x32": [5, 12]` crashes Save mask (a `TypeError` in a slot). `saved_pixels` reads `"12"` as (1,2) and `[1.9, 2.7]` as (1,2) without complaint. *(reviewer, ran it)* *Fix:* validate each entry as two integers in range. |
| B19 | Low | `tab_live_view.py:807-819` | In 64×64 mode, a quadrant that delivered no frames enters the mean, median and colour floor as zeros. Its "No data from S2C" notice is overwritten a moment later. *(reviewer, read)* |
| B20 | Low | `tab_acquisition.py:682`, chain `:832`, live `:550` | A relative output folder is resolved against `exe_dir` by the exe (its working directory) but against the process cwd by Python, so data and metadata end up in different places. *Fix:* `os.path.abspath` the folder. *(reviewer, plausible)* |
| B21 | Low | `tab_live_view.py:574-590` | 64×64 Start skips the missing-bitstream check, so a deleted custom `.bit` retries forever with a bare exit code. `FPGA.clear()` also runs before the quadrant-program check, so a refused start still invalidates the other tabs' Run. *(reviewer, read)* |
| B22 | Low | `tab_data_quality.py:351-361` | Rescan catches only `NotADirectoryError`, so a `PermissionError` from an unreadable folder escapes the slot and kills the app (B11). *(reviewer, read)* |
| B23 | Low | `metadata.py:507-590` | Problems with reading `metadata.json`: *(reviewer, ran it)* (1) if our own file becomes unreadable, records silently go to `metadata_dapkel_rtp.json`, and `read_runs` never reads both files; (2) a foreign UTF-16 or cp1252 `metadata.json` raises `UnicodeDecodeError`, which is not caught; (3) `"schema_version": "1.0"` raises `ValueError`. |
| B24 | Low | `metadata.py:380` | If a selected custom firmware's folder is deleted, the next record falls back to `short_exposure` without warning, which gives the wrong `frame_acq_time_s` for a long-exposure build. *(reviewer, read)* |
| B25 | Low | `firmware_store.py:268-289` | If adding a firmware fails partway, the half-created folder blocks that name and is invisible in the app. *(reviewer, ran it)* |
| B26 | Low | `metadata.py:234-254` | `app_git_commit`: (1) it records HEAD with no marker for uncommitted changes; (2) a wheel installed inside another repository records that repository's HEAD; (3) the frozen exe looks `git` up on the default search path, which includes the exe's own folder. |
| B27 | Low | `style.py:74-81` | `rcParams.update` is never undone, so after the app runs in the interactive window, the user's own figures in that kernel come out in the app's dark theme. |
| B28 | Low | `main_window.py:104-117`; `main.py:109` | Help, Preferences and mask windows stay open and frozen after the main window closes in the interactive window. *(reviewer, ran it)* |
| B29 | Low | `theme.py:615-626`; `main_window.py:96` | Re-selecting the current preset in View → Theme wipes all custom colours with no confirmation. *(reviewer, read)* |
| B30 | Low | `main_window.py:119-123`; `help.py:99-105` | (1) Each plot-font step re-applies the whole stylesheet and redraws every tab (0.18–0.29 s). (2) The user guide loses its scroll position on a theme change. *(reviewer, ran it)* |
| B31 | Low | `hitmap.py:179-200` vs `data_quality.py:187-234` | The two mode detectors disagree for renamed programs: `program_S0C_v2.txt` gives timestamp from the program name, while a `.bin` named `…S0C…` gives count. This is latent, because programs only come from the shipped folder. (Ran it.) |

Checked and clean:
- **Decode.** `unpack.py` matches the bit-exploding reference bit for bit, for all six fields.
- **Empty and broken files.** 0-byte, truncated, all-zero and past-the-end inputs, `nframes=0`, and NaN or Inf maps all give clean errors or sensible values (ran it).
- **Dead-frame rejection, on real timestamp data.** Of 10 000 frames, 7 083 had no pixel fire, and none were dropped as dead, so the "frames that carried data" divisor is not biased on this data. It could not be checked for count-mode dark frames.
- **Snapshotting.** Per-pass parameter snapshots in the workers, and the Single Acquisition tab's full snapshot.
- **Rendering.** The live view reuses its plot artists and coalesces redraws, so nothing accumulates over a long run.
- **Repeated windows in one process.** Rebuilding the window four times in one process left no deleted-object errors.

## 2. Security

| # | Sev. | Where | Problem (+ fix) |
|---|---|---|---|
| S1 | Medium | `.github/workflows/build-release.yml:3-6, 80-91` | **The release is not gated on the tests.** `tests.yml` is a separate workflow, so a push to main whose pytest fails still builds and publishes the exe; only the smoke test gates it. `workflow_dispatch` has no branch restriction, so "Run workflow" on `develop` publishes an untested build as the latest release. Without `target_commitish`, the tag is probably created on main's HEAD rather than the commit that was built *(plausible; not run)*. *Fix:* run pytest in the release job (this keeps the "every commit to main releases" behaviour), restrict dispatch to main, and pass `target_commitish: ${{ github.sha }}`. |
| S2 | Medium | `build-release.yml:8-9, 16, 31-33, 81`; `src/main.spec:78` | **The release job runs unpinned third-party code that can reach a write token.** The whole job has `contents: write`, and checkout keeps the token in `.git/config`. In that job, `pip install` resolves unpinned version ranges and an unpinned PyInstaller, and the third-party `softprops/action-gh-release@v2` is pinned only by a movable tag. The exe is unsigned, no checksum is published, and no `pip freeze` is recorded, so a release's numpy, matplotlib and PyQt5 versions cannot be recovered. *Fix:* pin actions by SHA, `persist-credentials: false`, install from a constraints/lock file, upload a SHA-256 next to the exe, and log `pip freeze` into the release body. |
| S3 | Low | `functions/helpers/kelpie_run.py:63, 86-99`; `functions/tools/liveimaging.py:80-97` | **Two legacy scripts run the camera exes when imported,** with no `__main__` guard, and both ship in the wheel (confirmed from a wheel built from a clean tree). Any import, from an IDE indexer, autodoc or a stray `import`, starts Power Mgt or ten 10 000-frame acquisitions with stale settings (`clk_shift = 0`, the legacy bitstream). *Fix:* move them out of the package, or put the code behind a guard. |

Checked and clean:
- No `eval`, `exec`, `pickle` or `shell=True`; every subprocess call takes a list of arguments.
- The ANSI code-page refusal in `system_check` is correct: it accepts ü, –, € and š, and rejects best-fit substitutes, Cyrillic and emoji.
- Firmware names cannot escape the store folder, and removal is confined to it.
- The only untrusted input parsed is JSON.
- No secrets are in the repository.
- Lint found no security issue beyond the subprocess calls already listed. The one `S105` "password" warning is a false positive on `VERDICT_PASS`.

## 3. Speed, and whether to rewrite

### Measurements

The hot step is `hitmap.accumulate_hitmap`, run once per live pass (and per quadrant in 64×64
mode). "Fast" is a throwaway same-language version that reads each chunk once as big-endian words,
reduces over frames in the file's native layout, and maps onto the 32×32 grid once at the end. It
produced identical hitmaps, frame counts and read counts in every case.

| Input | Mode | Size | Current: time | Current: peak memory | Fast: time | Fast: peak memory | Speed-up |
|---|---|---|---|---|---|---|---|
| `live/live.bin` (real, 1000 frames) | count | 2 MB | 0.057 s | 35 MB | 0.011 s | 6 MB | 5.2× |
| `live/live.bin` (real, 1000 frames) | timestamp | 2 MB | 0.109 s | 47 MB | 0.024 s | 9 MB | 4.5× |
| synthetic, 8 192 frames | count | 16 MB | 0.56 s | 86 MB | 0.086 s | 48 MB | 6.5× |
| synthetic, 8 192 frames | timestamp | 16 MB | 0.78 s | 125 MB | 0.27 s | 72 MB | 2.8× |
| synthetic, 50 000 frames | count | 98 MB | 3.07 s | 86 MB | 0.56 s | 48 MB | 5.5× |
| synthetic, 50 000 frames | timestamp | 98 MB | 4.28 s | 125 MB | 1.25 s | 72 MB | 3.4× |
| synthetic, 200 000 frames | count | 391 MB | 12.8 s | 86 MB | 2.27 s | 48 MB | 5.6× |
| synthetic, 200 000 frames | timestamp | 391 MB | 19.8 s | 125 MB | 4.95 s | 72 MB | 4.0× |

Peak memory is flat in the input size for both versions, because both walk the file in chunks.

Other per-pass costs:

| Step | Measured |
|---|---|
| `Kelpie_v2.exe`, one pass (always dumps a 16 MiB block) | median 73 ms (min 58, max 186), from 1000 runs recorded in `helpers/data/metadata.json` |
| Live-view redraw (GUI thread, 1400×900, offscreen) | median 120 ms, first 250 ms; same for 32×32 and 64×64 |
| `valid_frame_mask`, 2000 frames | 8 ms |
| `independent_frames`, 16 384 slots | 37 ms |
| Data Quality, 200 000 frames (in a worker thread) | 19.6 s, peak 158 MB |
| One theme or plot-font change | 0.18–0.29 s *(reviewer)* |

### Findings

| # | Sev. | Where | Problem (+ fix) |
|---|---|---|---|
| P1 | Medium | `functions/unpack.py:94-109`; `hitmap.py:455-471` | **The live decode is 4.5–6.5× slower than it needs to be.** It scatters every frame into a float64 `(32, 32, n)` array, boolean-indexes that array again, and reads each chunk from disk twice (once for the dead-frame mask, once for the decode). At the default 1000 frames, decoding costs 57–109 ms per pass, as much as the camera exe itself. *Fix:* reduce in the native layout (above) behind the same `accumulate_hitmap` signature; `collect_time_codes` can use the same approach. |
| P2 | Low | `worker.py:560-594` | **Stop takes up to a full decode to respond.** Abort is checked before and after the decode, never during it. At the maximum 1 024 000 frames, Stop (and window close) waits about 65 s in count mode and 100 s in timestamp mode *(extrapolated from the 200 000-frame row, not measured)*. *Fix:* pass an abort callback into the chunk loop, as `collect_time_codes` already does. |

### Recommendation

1. **Is the slow step slow because of Python?** No. A same-language version of the hot step is
   4.5–6.5× faster on identical output, so the cause is the data layout and the double read. Fix
   it in place.
2. **What dominates after that fix?** At 1000 frames a pass becomes roughly 73 ms (exe) + 11–24 ms
   (decode) in the worker, with a 120 ms matplotlib redraw on the GUI thread. The exe and the
   redraw dominate, and a port changes neither. If the refresh rate matters, the next lever is the
   redraw: fewer title and text updates per frame, blitting, or a faster image widget. These are
   suggestions; none was measured.
3. **Compiled kernel?** Only very large live passes (≥ 100 000 frames) stay decode-bound after the
   fix, at about 170 MB/s (count) and 80 MB/s (timestamp). A compiled kernel could approach disk
   speed *(estimated, not measured)*. Consider it only if multi-hundred-megabyte live passes are a
   real use case.

Staged plan:

1. **Pin behaviour.** Add a test that compares `accumulate_hitmap` against an independently
   encoded synthetic file in both modes, including dead frames and a partial last chunk; the
   existing tests already catch most core mutations.
2. **Replace the body** of `accumulate_hitmap` with the native-layout reduction, and add the abort
   callback (P2).
3. **Re-measure.** Stop when the decode for the default 1000 frames is below the exe time (~73 ms);
   the throwaway version already reaches 11–24 ms.
4. **Only if large passes matter:** a small compiled function with the same signature as the chunk
   reduction (numba or a C extension), keeping the numpy path as the fallback. It would have to be
   bundled by PyInstaller and covered by the smoke test.

## 4. Tests

The suite runs in 7 s and passes (108 passed, 1 skipped). The core is well pinned: the lead's
mutations of the decode, dead-frame rejection, timestamp validity, frame limit, live time,
long-exposure frame and clock period were all caught.

### Surviving mutations

| # | Sev. | Module | Mutation the suite did not catch |
|---|---|---|---|
| T1 | High | `worker.py:738-741` | Swapping rows and columns in the 64×64 stitching. No test covers `LiveViewWorker`'s reduction or layout, which is how B1 went unnoticed. |
| T2 | Medium | `metadata.py` | 9 of 10 survived *(reviewer)*. They include: a negative `duplicate_tail_frames`, the replay boundary `<` → `<=`, the replay source start, the replay and non-replay notes swapped, `schema_version` downgraded, the default firmware flipped to long_exposure, and `firmware_bitfile_sha256` always `None`. `probe_readout` is only tested at `nframes=3`. |
| T3 | Medium | `firmware_store.py` | 4 of 5 non-equivalent mutations survived *(reviewer)*: the `remove_custom` folder guard deleted, `looks_like_bitstream` returning True on error, the legacy-fallback provenance flag, and the list sort. |
| T4 | Low | `system_check.py` | 2 of 5 survived *(reviewer)*: the code page `mbcs` → `utf-8`, and a wrong default System32 path. The default is only tested with ASCII. |
| T5 | Low | `hitmap.py:291-297` | `independent_frames` stopping at the first matching chunk instead of scanning to the last mismatch. The docstring explains why scanning on matters (dark count-mode data), but nothing tests it. |
| T6 | Low | `data_quality.py` | The quantile `side="left"` → `"right"` change, and `FAIL_UNIQUE` 4 → 2. `VERDICT_SUSPECT` is never reached by any test. |

### Gaps

| # | Sev. | Where | Gap |
|---|---|---|---|
| T7 | Medium | `tests/test_worker.py:57-70, 96-104` | The acquisition path that writes `metadata.json` is never run: the params have no `"metadata"` key, and the tests check only how many commands were issued, not their arguments. Swapping `exposure_time` and `nframes` in the exe command would pass. |
| T8 | Low | — | Many modules have no tests: `pixel_mask.py`'s pure parsers, `widgets.py`, `theme.py` load and save, `fpga_state.py`, the chip-config bit assembly and the tabs' state machines. The tabs are only constructed, never driven, so B4–B10 had no test that could catch them. |
| T9 | Low | `tests/test_unpack.py:7-15` | The expected timestamps are computed with a copy of the implementation's own formula. There is no golden frame from hardware or from `matlab/kelpie_data_ddr3.m`. |
| T10 | Low | `tests/test_gui.py:11`, `test_worker.py:13`, `test_firmware_store.py:181` | `importorskip` guards on PyQt5, which is a hard dependency, can turn a broken Qt install into green skips. CI runs without `-rs`, so the skips would not be visible. |
| T11 | Low | `tests/conftest.py:18` | The `LOCALAPPDATA` temp folder is never removed, so every run leaves a folder in `%TEMP%`. `QSettings` is not isolated either: the GUI test reads the developer's registry theme, and a future test that changes a preference would write to it. |
| T12 | Low | `tests/test_worker.py:120-129` | There is no per-test timeout. A regression in the "stops instead of retrying forever" test would hang every CI job for up to 6 h instead of failing. |

## 5. Documentation

| # | Sev. | Where | Problem (+ fix) |
|---|---|---|---|
| D1 | High | `help_content.py:202-203, 287-288, 386, 396, 557-558` | The help says the output folder defaults to `functions/data` or `functions/live`. The real default is `functions/helpers/data`, and in the exe it is a temporary folder that disappears (B2). There is no warning. Fix B2, then correct the text. |
| D2 | Medium | `help_content.py:407, 422-423, 460-461`; `tab_live_view.py:458-465` | **The help and the on-screen frame label name the wrong rate divisor.** The help says "the frame length is what the rate is divided by", and the frame label shows 9.000 µs/frame under short_exposure. The code divides by the **open shutter time** under short_exposure (`hitmap.py:512-527`), so anyone converting the colour bar back to counts is off by 45× at the default 0.2 µs. Line 468 of the help ("1/(frames × shutter)") already contradicts line 461. Re-read by the lead. *Fix:* make the label show the live time per frame, and correct the help. |
| D3 | Medium | `CHANGELOG.md:304-311` | **False:** "`short_exposure/bitfile/Kelpie_top.bit` is byte-identical to the legacy `bitfile/Kelpie_top.bit`". The three tracked bitstreams all differ (lead: `8c8d6d59…` legacy, `30523ed5…` short, `ed35696c…` long; the reviewer read build dates 2026/07/27, 08/05 and 04/09 from the file headers). The CHANGELOG's conclusion that "every `.bin` on the drive was acquired with the short-exposure firmware" therefore has no support from the repository, and selecting short_exposure today loads a different bitstream from the legacy one the existing data was taken with. *Fix:* correct the entry and establish which build each data batch used. |
| D4 | Medium | `README.md:137-194`; `pyproject.toml` | The README never says how to start the app. There is no `[project.gui-scripts]` entry, `src/main.py` is outside the package, and the PyInstaller command appears only in a docstring. |
| D5 | Low | `help_content.py:408-409, 435-436` | The help says changing the firmware in Live View does **not** run Power Mgt. In 32×32 mode it does (`tab_live_view.py:438-490`). |
| D6 | Low | `README.md:97-100`; `CHANGELOG.md:489-492` | The README names reference scripts `extract_dcr.py` and `dcr_hitmap.py`, which never existed in this repo. The CHANGELOG says nothing in `functions/` reads `frame_rate_cnt.txt`, but `tools/exposure_sweep.py:154-161` does. |
| D7 | Low | `README.md:185` | The conda line asks conda-forge for `PyQt5`; its package is named `pyqt` *(reviewer, plausible)*. |
| D8 | Low | various | Stale or inconsistent details. (1) The firmware-folder READMEs say "put the bitstream here", though the bitstreams are committed. (2) A tooltip example gives `data1.bin`; real files are named `data_ORT1.bin` (`tab_acquisition.py:334`). (3) "Explorer shows 5–7 % smaller": it is a fixed 4.6 %. (4) The CHANGELOG says the Live View shutter default is 0.1 µs; it is 0.2 µs. (5) "6×" vs "~10×" for the unpack speed-up. (6) The `check_file` docstring says `nframes=None` examines the whole file; it measures where the replay starts. |
| D9 | Low | `metadata.json` record, `metadata.py` `probe_readout` | For a run shorter than one block, the record reports `duplicate_tail_frames: 8182`, while its own note says those slots "cannot be a replay" (seen in the local `helpers/data/metadata.json`). |
| D10 | Low | `help_content.py:447-452, 498` | Two rows of the Live View controls table refer the reader elsewhere ("See *Masking hot pixels* below") instead of explaining. You prefer help text that explains each control in place. |

Checked and clean: tab names, keyboard shortcuts, default values and ranges (#Acq, frame choices,
bias, shutter caps, Data Quality bins and pixel), verdict rules, the chip-bit table, the registry
key, the CI matrix claims, and the timing, metadata and system_check docstrings.

## 6. Structure and repository hygiene

| # | Sev. | Where | Problem (+ fix) |
|---|---|---|---|
| H1 | Medium | `functions/tools/*.py`, `functions/helpers/kelpie_run.py` | Four legacy scripts, unused by live code, ship in the wheel (confirmed from a clean wheel build). Two of them run the camera when imported (S3). `matlab/`, `gui/gui_design/` and `assets/` are not shipped. *Fix:* move the scripts to a top-level `scripts/` or `archive/` folder outside the package. |
| H2 | Low | `tab_acquisition.py` vs `tab_chain_acquisition.py` | 147 of 705 non-blank lines are duplicated verbatim: settings state, bias box, button row, firmware/Power Mgt gating, metadata dict. Every Power Mgt or metadata fix, including B6, has to be made twice. *Fix:* a shared base class or helper module. |
| H3 | Low | `data_quality.py:118-138`, `hitmap.py:200`, the chain tab's `_PROG_CATEGORIES` | Program tags are defined in three places by three rules, so a new `program_X.txt` acquires fine but gets no verdict in Data Quality. `FRAME_BLOCK` (`widgets.py:27`) is defined separately from `REPLAY_BLOCK_FRAMES`. Copies of `CLK_PERIOD`, `NBITS` and `CLK_SHIFT` live in the legacy scripts. |
| H4 | Low | — | Oversized modules: `tab_live_view.py` 1141 lines (one class does masks, zoom, plotting, firmware and the worker), `tab_chain_acquisition.py` 892, `worker.py` 814 (`_run_64` complexity 16). |
| H5 | Low | `params/masks/D0_M0.json` | A user's saved mask is committed. It reaches only people running from source, through a one-time migration, and is copied into every test run's temp folder. Either ship it as a preset or stop tracking it. |
| H6 | Low | `.gitignore` | Correct for `helpers/data/` (16 GB on this machine), `helpers/live/`, `__pycache__` and `*.bin`, and none of that data can reach the wheel or the exe. Not covered: `helpers/test_manual/` and the legacy scripts' output folders (`helpers/exposure_sweep/`, `tools/test/`), where a `metadata.json` could be committed by accident. |
| H7 | Low | local environment | The project venv still has a stale installed `dapkel-rtp 0.4.1` and an editable install under the old name `dapkel 0.0.1`. `src/build/` (July) and `src/dapkel_rtp.egg-info` (0.4.1, stale `SOURCES.txt`) are leftovers. The venv's setuptools 65.5 is below the project's own `setuptools>=68` build requirement. None of this is in git, but it is what a local build sees. |
| H8 | Low | lint | No undefined names or real errors. One unused import in live code (`metadata.py:81`, `time`); three in legacy scripts. Four functions above complexity 10. One `assert` in production code (`firmware_store.py:288`; harmless, since the exe is built without `-O`). |

Binaries in git (two exes, two DLLs, three distinct bitstreams) are all detected as binary, so
`text=auto` does not corrupt them.

## 7. Suggested order of work

1. **B1 + T1.** Fix the 64×64 layout, add a geometry test, and convert saved 64×64 masks. This is
   one dict edit and one test, and it corrects every full-array live map.
2. **B2 + D1.** Move the default output folder out of the exe's temporary folder, and refuse paths
   inside it.
3. **B3, B15, B11, P2.** Worker lifecycle in one pass:
   - start the exes with `Popen` so they can be killed;
   - make abort work during the decode;
   - catch `OSError` everywhere;
   - confirm before closing during a run;
   - install an excepthook.
4. **B4.** Refuse to overwrite existing `.bin` files, or continue numbering after the last one.
5. **B5–B9.** One application-wide hardware lock plus the shared `FPGA` state in every tab,
   including Live View, and snapshot all chain settings at Run. This is easier after H2.
6. **S1, S2.** Run the tests in the release job, restrict dispatch to main, pin actions and build
   dependencies, and publish a checksum.
7. **D2, D3.** Correct the rate-divisor text and label. Retract the "byte-identical" claim and find
   out which bitstream the existing data used.
8. **B12, B13, B14, B10.** Settings that cannot stop startup, a retry around the metadata write,
   case-insensitive firmware names, mask bounds.
9. **P1.** The native-layout decode (staged plan in section 3).
10. **T2–T7, S3/H1, H2, D4.** Tests for metadata and the worker command line, move the legacy
    scripts out of the package, de-duplicate the acquisition tabs, document how to run the app.
11. The remaining Low items.

## Side effects of this audit

- **In the repository:** only this file, `audit/CODE-AUDIT-2026-12-10.md` (the `audit/` folder was
  created for it). It is untracked and not committed. `git status` was otherwise clean before and
  after, and the branch stayed `develop`. Running `git status` may have refreshed git's index
  cache.
- **In the session scratchpad**
  (`C:\Users\bruce\AppData\Local\Temp\claude\s\483971530048\scratchpad\`):
  - a `git archive` copy of HEAD (`copy\`);
  - the `QSettings` redirect plugin (`plugins\`);
  - benchmark and probe scripts;
  - the four reviewers' folders (`rev_tabs`, `rev_platform`, `rev_shell`, `rev_tests`), holding
    test scripts, source copies, a probe firmware store and probe `metadata.json` files;
  - matplotlib's cache (`mpl\`);
  - pytest temp folders, including ~40 `dapkel-rtp-tests-*` folders left by the suite's own
    conftest (T11);
  - the built wheel (`wheel_out\`).

  The synthetic benchmark files (537 MB) and the wheel's source copy were deleted afterwards.
- **Network:** building the wheel downloaded the build backend (setuptools/wheel) from PyPI into a
  temporary build environment in the scratchpad; nothing was installed into any environment, and
  pip's cache was disabled.
- **Local data:** the real data under `src\dapkel_rtp\functions\helpers\data` and `helpers\live`
  was only read.
- **Not touched:**
  - the registry (all `QSettings` access was redirected to INI files in the scratchpad);
  - `%LOCALAPPDATA%`;
  - the project venv and every other venv;
  - the sibling `dapkel` repository (read only);
  - the Kelpie exes (never run).
