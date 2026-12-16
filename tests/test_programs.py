"""The readout mode of every program tag, checked against the program files.

A tag's mode decides whether the count field is summed (counts) or only
tested for a valid timestamp (timestamps), so a wrong entry in COUNT_TAGS makes
the live view and Data Quality show a different quantity and the run record
state the wrong mode. The pair programs (ORS0S*, coincS0S*) were listed as
timestamp programs for exactly that reason: their tags do not end in C.

The authority is the program file itself. Each of its 1024 little-endian
32-bit words configures one macropixel with a 16-entry lookup table and one
mode bit (1 = timestamp, 0 = count). Words come in blocks of 32 that alternate
where the mode bit sits: bit 0 in even blocks, bit 16 in odd ones.
"""

import os

import numpy as np
import pytest

from dapkel_rtp.functions.programs import (
    COUNT_TAGS,
    KNOWN_TAGS,
    MODE_COUNT,
    MODE_TIMESTAMP,
    find_tag,
    mode_for_tag,
)
from dapkel_rtp.gui.gui._paths import programs_dir

PAIR_TAGS = ("ORS0S1", "ORS0S2", "ORS0S3", "coincS0S1", "coincS0S2", "coincS0S3")


def mode_bits(tag):
    """The mode bit of every macropixel word in program_<tag>.txt."""
    path = os.path.join(programs_dir(), f"program_{tag}.txt")
    words = np.fromfile(path, dtype="<u4")
    assert words.size == 1024, f"{path}: {words.size} words, expected 1024"
    odd_block = (np.arange(words.size) // 32) % 2 == 1
    return np.where(odd_block, (words >> 16) & 1, words & 1)


@pytest.mark.parametrize("tag", KNOWN_TAGS)
def test_mode_matches_the_program_file(tag):
    bits = mode_bits(tag)
    # One mode for the whole sensor: a mix would mean the bit is read from
    # the wrong place, not that the program is half count, half timestamp.
    assert np.unique(bits).size == 1
    expected = MODE_TIMESTAMP if bits[0] else MODE_COUNT
    assert mode_for_tag(tag) == expected


@pytest.mark.parametrize("tag", PAIR_TAGS)
def test_pair_programs_count(tag):
    assert tag in COUNT_TAGS
    assert mode_for_tag(tag) == MODE_COUNT
    # Data files named after the program resolve to the same tag and mode.
    found = find_tag(f"Ambient light_{tag}12.bin")
    assert found == tag
    assert mode_for_tag(found) == MODE_COUNT


def test_every_shipped_program_is_known():
    shipped = {
        name.removeprefix("program_").removesuffix(".txt")
        for name in os.listdir(programs_dir())
        if name.startswith("program_") and name.endswith(".txt")
    }
    assert shipped == set(KNOWN_TAGS)
