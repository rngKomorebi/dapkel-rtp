# short_exposure

`Kelpie_top.bit` here is the short-exposure bitstream, and it ships with the
app.

Frame is a fixed 9 µs; the shutter opens for part of it.

`Kelpie_v2_pwr_mgt.exe` opens `./bitfile/Kelpie_top.bit` relative to its
working directory, so the app selects a firmware by which folder it runs the exe
from. See `gui/gui/_paths.py`. This bitstream is a different build from the
legacy one in `params/camera/bitfile/` (their SHA-256 hashes differ), so data
taken with the legacy file was not necessarily taken with this one.
