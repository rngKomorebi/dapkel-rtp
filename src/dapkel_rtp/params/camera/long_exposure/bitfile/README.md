# long_exposure

`Kelpie_top.bit` here is the long-exposure bitstream, and it ships with the
app.

Frame is shutter + 9 µs.

`Kelpie_v2_pwr_mgt.exe` opens `./bitfile/Kelpie_top.bit` relative to its
working directory, so the app selects a firmware by which folder it runs the exe
from. See `gui/gui/_paths.py`.
