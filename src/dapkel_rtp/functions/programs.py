"""Kelpie program tags, and the readout mode each one implies.

A program file is ``program_<TAG>.txt``, and the acquisition tabs name their
output ``<prefix>_<TAG><index>.bin``, so the tag is how both a program and a
data file say which readout they belong to. Two things are read off it:

    * the *mode*: the ``*C`` programs (``ORC``, ``S0C``..``S3C``) and the
      pair programs (``ORS0S1``..``ORS0S3``, ``coincS0S1``..``coincS0S3``)
      record photon counts; every other program (``ORT``, ``S*T``, ``C*T``)
      records first-photon timestamps, whose "count" bits are really
      coarse-timestamp bits and must never be summed (see 'functions.hitmap');

    * whether the tag is one of the programs this app ships, so a file name
      can be matched to its program without guessing.

This used to be decided in two places by two different rules -- "the program
file name ends in C" for the live view and the run record, "a known tag stands
in the file name" for Data Quality -- and they disagreed on a renamed program
such as ``program_S0C_v2.txt``. Both now go through 'find_tag' here.

This file can also be imported as a module and contains the following
functions:

    * find_tag - the known tag in a program or data file name, or None.

    * mode_for_tag - 'count' or 'timestamp' for a tag.
"""

from __future__ import annotations

import os
import re

MODE_COUNT = "count"
MODE_TIMESTAMP = "timestamp"

# The programs in params/camera/programs, as spelled there.
KNOWN_TAGS = (
    "ORS0S1",
    "ORS0S2",
    "ORS0S3",
    "coincS0S1",
    "coincS0S2",
    "coincS0S3",
    "ORC",
    "ORT",
    "S0C",
    "S1C",
    "S2C",
    "S3C",
    "S0T",
    "S1T",
    "S2T",
    "S3T",
    "C2T",
    "C3T",
    "C4T",
)

# The tags whose data are photon counts. Every other known tag is a timestamp
# program.
#
# This is not a naming convention: the program file itself sets the mode. Each
# of its 1024 little-endian 32-bit words configures one macropixel with 17
# bits, a 16-entry lookup table over the four SPADs plus one mode bit, 1 for
# timestamps and 0 for counts. Words come in blocks of 32 that alternate where
# the mode bit sits: bit 0 in the first block, bit 16 in the next, and so on.
# The pair programs carry mode 0 in every word, so they count -- the OR of two
# SPADs and their coincidence (AND) -- although their tags do not end in C.
# tests/test_programs.py reads the bit out of every shipped program and checks
# it against this set.
COUNT_TAGS = frozenset(
    {
        "ORC",
        "S0C",
        "S1C",
        "S2C",
        "S3C",
        "ORS0S1",
        "ORS0S2",
        "ORS0S3",
        "coincS0S1",
        "coincS0S2",
        "coincS0S3",
    }
)

# A tag must stand on its own: preceded by the start of the name or a
# non-letter (the '_' of 'program_' and of '<prefix>_'), and followed by the
# end, a digit (the acquisition index, 'data_ORT12.bin') or a non-letter.
# Longest first, so 'ORS0S1' wins over any shorter tag inside it.
_TAG_RE = re.compile(
    "(?<![A-Za-z])("
    + "|".join(sorted(KNOWN_TAGS, key=len, reverse=True))
    + ")(?![A-Za-z])",
    re.IGNORECASE,
)

_BY_UPPER = {tag.upper(): tag for tag in KNOWN_TAGS}


def find_tag(path: str | None) -> str | None:
    """Return the known program tag in a file name, or None.

    Works for program files (``program_S0C.txt``, ``program_S0C_v2.txt``) and
    for data files (``data_ORT12.bin``). Matching ignores case and returns the
    tag spelled as in KNOWN_TAGS.

    Parameters
    ----------
    path : str | None
        Path to, or name of, the file.

    Returns
    -------
    str | None
        The tag, or None when the name carries no known tag.
    """
    match = _TAG_RE.search(os.path.basename(path or ""))
    if match is None:
        return None
    return _BY_UPPER[match.group(1).upper()]


def mode_for_tag(tag: str) -> str:
    """Return 'count' for a counting program's tag, 'timestamp' otherwise.

    A tag that is not a known one falls back to the naming convention the
    programs follow: a tag ending in C counts photons.
    """
    known = _BY_UPPER.get(tag.upper())
    if known is not None:
        return MODE_COUNT if known in COUNT_TAGS else MODE_TIMESTAMP
    return MODE_COUNT if tag.upper().endswith("C") else MODE_TIMESTAMP
