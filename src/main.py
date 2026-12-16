"""Entry point for the Kelpie v2 GUI application.

Run directly:
    python main.py

Run it in the VS Code interactive window (or any IPython kernel) as often as you
like: the session's QApplication is reused rather than replaced, so a second run
neither kills the kernel nor opens a window that never paints. The call returns
when the window is closed.

Build a standalone executable with PyInstaller (uses main.spec, which bundles
the program files/bitfile/helper exes that plain --onefile can't discover):
    pyinstaller --clean main.spec
"""

import os
import sys
import traceback

# Ensure the src/ directory is on the path so `dapkel_rtp` is importable
# when running from the repo root or from a bundled exe.
try:
    _HERE = os.path.dirname(os.path.abspath(__file__))
except NameError:
    # Interactive / notebook context — use the current working directory
    _HERE = os.path.abspath(os.getcwd())
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import matplotlib
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QMessageBox

from dapkel_rtp.gui.app_icon import app_icon, claim_taskbar_identity
from dapkel_rtp.gui.gui.main_window import MainWindow
from dapkel_rtp.gui.gui.style import apply_mpl_theme, apply_qss, mpl_rc
from dapkel_rtp.gui.title_bar import install_dark_title_bars


# The QApplication and the window live here, not in main()'s locals, and the
# reason is the crash you get otherwise. In an interpreter that outlives the call
# -- the VS Code interactive window, a notebook, any IPython kernel -- locals are
# dropped when main() returns, which destroys the QApplication and the window in
# an order Qt does not survive. The second run then dies inside Qt with an access
# violation: no traceback, no Python error, just "the kernel died". Module
# globals keep both alive until something replaces them.
_APP = None
_WINDOW = None

# matplotlib's settings as they were before the first run put the app's theme
# into them, restored when the window closes (see _restore_rc).
_RC_BEFORE = None

# The exception hook that was in place before ours, so ours can hand on to it.
_PREVIOUS_HOOK = None


def _enable_high_dpi() -> None:
    """Let Qt scale the interface on a high-DPI screen.

    Must come before the QApplication exists, and only then has any effect --
    so it is skipped on a second run in the same interpreter, where the
    application from the first run is reused. Without it, Qt 5 draws at one
    device pixel per pixel: at 150-200 % Windows scaling the text is half to
    two thirds of its intended size and no font setting makes up for it.
    """
    if QApplication.instance() is None:
        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
        QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)


def _show_unhandled(exc_type, exc, tb) -> None:
    """Report an exception nothing caught, instead of dying in silence.

    With PyQt5 an exception escaping a slot calls qFatal unless an exception
    hook has been installed: the windowed exe simply vanished, the
    interactive window's kernel died, and a running acquisition went with
    them. This prints the traceback as before (through the previous hook) and
    shows it in a message box; the app keeps running.
    """
    if _PREVIOUS_HOOK is not None:
        _PREVIOUS_HOOK(exc_type, exc, tb)
    if issubclass(exc_type, KeyboardInterrupt) or QApplication.instance() is None:
        return
    text = "".join(traceback.format_exception(exc_type, exc, tb))
    try:
        box = QMessageBox(_WINDOW)
        box.setIcon(QMessageBox.Critical)
        box.setWindowTitle("DAPKEL-RTP — unexpected error")
        box.setText(
            f"{exc_type.__name__}: {exc}\n\nThe app is still running, but "
            "the action that failed may not have completed."
        )
        box.setDetailedText(text)
        box.exec_()
    except Exception:  # noqa: BLE001 - never raise from the hook itself
        pass


def _install_exception_hook() -> None:
    """Install '_show_unhandled' once, however often main() is run."""
    global _PREVIOUS_HOOK
    if sys.excepthook is not _show_unhandled:
        _PREVIOUS_HOOK = sys.excepthook
        sys.excepthook = _show_unhandled


def _restore_rc() -> None:
    """Put matplotlib back as it was before the app themed it.

    The theme is global state; without this, every figure the user draws in
    the same kernel after closing the app came out in the app's dark theme.
    """
    if _RC_BEFORE is not None:
        matplotlib.rcParams.update(_RC_BEFORE)


def _qt_loop_already_running() -> bool:
    """True only when something else is already spinning a Qt event loop.

    That is the one case where this module must not call ``exec_()``: doing so
    would block the caller's loop. An IPython/Jupyter kernel -- the VS Code
    interactive window, a notebook -- spins one only when Qt GUI integration has
    been switched on with ``%gui qt``, which is not the default. Without it
    nothing processes Qt events, so a window opened without ``exec_()`` never
    paints: it comes up blank and dead, which is exactly what a second run did
    when this decision was based on whether a QApplication already existed
    (after the first run one always does).
    """
    try:
        from IPython import get_ipython
    except ImportError:
        return False  # not an IPython session at all
    ip = get_ipython()
    if ip is None:
        return False  # IPython importable, but this is a plain interpreter
    # Set by %gui qt to 'qt' / 'qt5' / 'qt6'; empty or None when off.
    return str(getattr(ip, "active_eventloop", "") or "").startswith("qt")


def main():
    """Open the window, and run the Qt event loop unless something else is.

    Safe to call more than once in the same interpreter: the existing
    QApplication is reused (a second one in one process is fatal) and the
    previous window is closed properly rather than garbage-collected. The event
    loop is entered on every call, so the window works on the second run as it
    did on the first; the call returns when the window is closed, as it always
    has. Only a session already running a Qt loop is left to run its own.
    """
    global _APP, _WINDOW, _RC_BEFORE

    _install_exception_hook()

    if _WINDOW is not None:
        # Through closeEvent, so a run left over from the previous call stops
        # its worker threads instead of being torn down underneath them. First,
        # because closing restores matplotlib's settings -- after the new
        # window's theme went in, that would undo it.
        _WINDOW.close()
        if _WINDOW.isVisible():
            # Its close was declined (a run is going on it): keep using it
            # rather than open a second window beside it.
            if not _qt_loop_already_running():
                _APP.exec_()
            return _WINDOW

    # Only the settings the theme changes, as they were before the first run:
    # writing all of rcParams back would also re-set deprecated keys.
    if _RC_BEFORE is None:
        _RC_BEFORE = {key: matplotlib.rcParams[key] for key in mpl_rc()}
    # Apply the theme's matplotlib colours BEFORE any Figure is created
    apply_mpl_theme()

    # Before the QApplication, and so before any window exists: this is
    # what tells Windows which taskbar button the process owns, and it is
    # only read once, when that button is first created.
    claim_taskbar_identity()
    _enable_high_dpi()

    existing = QApplication.instance()
    _APP = existing if existing is not None else QApplication(sys.argv)
    _APP.setApplicationName("DAPKEL-RTP")
    # Set on the application, not the window, so every window the app
    # opens inherits it -- the dialogs included.
    _APP.setWindowIcon(app_icon())
    apply_qss(_APP)
    # Before the first window is shown, so it never appears with a light bar.
    install_dark_title_bars(_APP)

    _WINDOW = MainWindow()
    _WINDOW.closed.connect(_restore_rc)
    _WINDOW.show()

    if not _qt_loop_already_running():
        _APP.exec_()

    return _WINDOW


if __name__ == "__main__":
    # Set only by the release workflow, to check that the built exe starts and
    # carries its helper files before it is published (see gui/smoke.py).
    _smoke_report = os.environ.get("DAPKEL_RTP_SMOKE_TEST")
    if _smoke_report:
        from dapkel_rtp.gui.smoke import run_smoke_test

        # The smoke test creates the QApplication itself, before main() runs,
        # so the scaling has to be switched on here for it to take effect.
        _enable_high_dpi()
        sys.exit(run_smoke_test(_smoke_report, main))
    main()
