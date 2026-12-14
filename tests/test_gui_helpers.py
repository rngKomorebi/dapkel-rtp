"""The GUI's pure helpers: chip settings, file collisions, masks, labels, state.

No window is built here, and nothing starts an exe.
"""

import json

import pytest
from PyQt5 import QtCore

from dapkel_rtp.gui.gui import pixel_mask
from dapkel_rtp.gui.gui.acquisition_common import (
    DEFAULT_CHIP_STATE,
    chip_config_from_state,
    existing_outputs,
    next_free_index,
    planned_names,
)
from dapkel_rtp.gui.gui.fpga_state import FpgaState
from dapkel_rtp.gui.gui.tab_chain_acquisition import _chain_clashes, _renumbered
from dapkel_rtp.gui.gui.widgets import FRAME_BLOCK, FRAME_CHOICES, FRAME_MAX, _label

# --- chip_config: one bit per flag, as Kelpie_run.m and the exe take them ---

BITS = {
    "chip_debug": 1,
    "chip_timing": 2,
    "chip_artif_rdout": 4,
    # bit 3 is reserved
    "single_shot_noise": 16,
    "memory_select0": 32,
    "memory_select1": 64,
    "debug_last_row": 128,
    "external_frame_trigger": 256,
}


@pytest.mark.parametrize("flag, value", BITS.items())
def test_each_chip_flag_sets_its_own_bit(flag, value):
    state = {key: False for key in DEFAULT_CHIP_STATE}
    state[flag] = True
    assert chip_config_from_state(state) == value


def test_clk_shift_is_not_a_chip_config_bit():
    state = {key: False for key in DEFAULT_CHIP_STATE}
    state["clk_shift"] = True
    assert chip_config_from_state(state) == 0


def test_default_chip_config_is_chip_timing_only():
    assert chip_config_from_state(DEFAULT_CHIP_STATE) == 2


# --- not writing over existing data ---


def test_existing_outputs_ignores_case(tmp_path):
    (tmp_path / "DATA_ORT3.bin").write_bytes(b"")
    names = planned_names("data", "ORT", 1, 4)
    assert names == ["data_ORT1.bin", "data_ORT2.bin", "data_ORT3.bin", "data_ORT4.bin"]
    assert existing_outputs(str(tmp_path), names) == ["data_ORT3.bin"]


def test_next_free_index_is_past_the_highest(tmp_path):
    for name in ("data_ORT1.bin", "data_ORT10.bin", "data_ORC50.bin", "data_ORT7.bin.bak"):
        (tmp_path / name).write_bytes(b"")
    assert next_free_index(str(tmp_path), "data", "ORT") == 11
    assert next_free_index(str(tmp_path), "other", "ORT") == 1
    assert next_free_index(str(tmp_path), "data", "ORT", {"data_ort20.bin"}) == 21


def job(tag="ORT", start=1, n=3, prefix="data"):
    return {
        "program_path": f"program_{tag}.txt",
        "program_tag": tag,
        "nframes": 8192,
        "exp_time_us": 0.2,
        "nacq": n,
        "prefix": prefix,
        "start_index": start,
    }


def test_chain_clashes_between_jobs_and_with_disk(tmp_path):
    (tmp_path / "data_S0C2.bin").write_bytes(b"")
    jobs = [job("ORT", 1, 3), job("ORT", 3, 2), job("S0C", 1, 2)]

    clashes = _chain_clashes(str(tmp_path), jobs)

    assert any(c.startswith("data_ORT3.bin") and "job 2" in c for c in clashes)
    assert "data_S0C2.bin" in clashes
    assert len(clashes) == 2


def test_renumbering_moves_only_the_jobs_that_clash(tmp_path):
    (tmp_path / "data_S0C1.bin").write_bytes(b"")
    jobs = [job("ORT", 1, 3), job("ORT", 1, 3), job("S0C", 1, 2), job("S1C", 1, 2)]

    moved = _renumbered(str(tmp_path), jobs)

    assert [j["start_index"] for j in moved] == [1, 4, 2, 1]
    assert _chain_clashes(str(tmp_path), moved) == []


# --- who is using the camera ---


def test_only_one_tab_can_hold_the_camera(qapp):
    state = FpgaState()
    seen = []
    state.busy_changed.connect(lambda: seen.append(state.owner))

    assert state.claim("Live View")
    assert state.claim("Live View")  # its own claim again is fine
    assert not state.claim("Single Acquisition")
    assert state.busy_for("Single Acquisition") == "Live View"
    assert state.busy_for("Live View") is None

    state.release("Single Acquisition")  # not the holder: nothing happens
    assert state.owner == "Live View"
    state.release("Live View")
    assert state.owner is None and state.claim("Single Acquisition")
    state.release_all()
    assert seen == ["Live View", None, "Single Acquisition", None]


# --- pixel masks ---


def test_parse_pixel_list():
    assert pixel_mask.parse_pixel_list("5,12; 30,0-3", 32, 32) == [
        (5, 12), (30, 0), (30, 1), (30, 2), (30, 3),
    ]
    assert pixel_mask.parse_pixel_list("2:1, 7", 32, 32) == [(1, 7), (2, 7)]
    for bad in ("5", "5,12,3", "a,1", "32,0", "0,40-41"):
        with pytest.raises(ValueError):
            pixel_mask.parse_pixel_list(bad, 32, 32)


def test_board_names():
    assert pixel_mask.board_name("d0", "D") == "D0"
    assert pixel_mask.board_name("3", "M") == "M3"
    assert pixel_mask.board_name("D_0", "D") is None  # '_' separates the boards
    assert pixel_mask.board_name("", "D") is None


@pytest.mark.parametrize(
    "entry", ["12", [1], [1, 2, 3], [1.9, 2], [True, 3], ["1", "2"], None]
)
def test_saved_pixels_refuses_what_is_not_a_pixel(entry):
    data = {"masks": {"32x32": [[0, 0], entry]}}
    with pytest.raises(ValueError):
        pixel_mask.saved_pixels(data, 32, 32)


def test_saved_pixels_accepts_whole_numbers():
    data = {"masks": {"32x32": [[3, 7], [5.0, 12.0]]}}
    assert pixel_mask.saved_pixels(data, 32, 32) == [(3, 7), (5, 12)]
    assert pixel_mask.saved_pixels(data, 64, 64) is None
    with pytest.raises(ValueError, match="outside"):
        pixel_mask.saved_pixels({"masks": {"32x32": [[31, 32]]}}, 32, 32)


def test_writing_one_shape_keeps_the_other(tmp_path):
    path = str(tmp_path / "D0_M0.json")
    pixel_mask.write_mask_file(path, "D0", "M0", (64, 64), [(40, 2)])
    first = pixel_mask.read_mask_file(path)
    pixel_mask.write_mask_file(path, "D0", "M0", (32, 32), [(5, 12), (3, 7)], first)

    data = pixel_mask.read_mask_file(path)
    assert pixel_mask.saved_pixels(data, 64, 64) == [(40, 2)]
    assert pixel_mask.saved_pixels(data, 32, 32) == [(3, 7), (5, 12)]
    # One pixel per line, as the file is meant to be edited by hand.
    assert "[3, 7]" in open(path, encoding="utf-8").read()


def test_shipped_preset_mask_is_valid():
    from dapkel_rtp.gui.gui._paths import preset_masks_dir

    path = f"{preset_masks_dir()}/D0_M0.json"
    data = pixel_mask.read_mask_file(path)
    assert pixel_mask.saved_pixels(data, 32, 32)
    assert json.load(open(path, encoding="utf-8"))["daughterboard"] == "D0"


# --- the frame-count picker ---


def test_frame_choices_are_whole_blocks():
    assert FRAME_BLOCK == 8192
    assert all(n % FRAME_BLOCK == 0 for n in FRAME_CHOICES)
    assert FRAME_CHOICES[-1] == FRAME_MAX == 125 * FRAME_BLOCK


def test_frame_label_states_decimal_megabytes():
    assert _label(16_384) == "16 384 (34 MB)"
    assert _label(1_024_000) == "1 024 000 (2097 MB)"


# --- stored theme settings ---


@pytest.fixture
def stored_settings(qapp):
    # conftest.py sends every QSettings to a scratch INI file.
    s = QtCore.QSettings("DAPKEL", "dapkel-rtp")
    s.clear()
    yield s
    s.clear()
    s.sync()


def test_bad_stored_theme_settings_do_not_stop_startup(stored_settings):
    from dapkel_rtp.gui.gui.theme import (
        DEFAULT_PLOT_FONT_SIZE,
        DEFAULT_PRESET,
        UI_FONT_AUTO,
        ThemeManager,
    )

    s = stored_settings
    s.setValue("theme/preset", "gone_in_a_later_version")
    s.setValue("theme/ui_font_size", "abc")
    s.setValue("theme/plot_font_size", "eleven")
    s.setValue("theme/overrides/accent", "red")  # not '#rrggbb'
    s.setValue("theme/overrides/window", "#000000; } QWidget { color: red")
    s.setValue("theme/overrides/colormap", "no_such_colormap")
    s.setValue("theme/overrides/grid_on", "maybe")
    s.setValue("theme/overrides/text", "#ABCDEF")  # this one is fine
    s.sync()

    manager = ThemeManager()

    assert manager.preset_key == DEFAULT_PRESET
    assert manager.ui_font_size == UI_FONT_AUTO
    # Unreadable: the default, not the smallest size there is.
    assert manager.plot_font_size == DEFAULT_PLOT_FONT_SIZE
    assert manager.overrides() == {"text": "#ABCDEF"}
    assert manager.theme.text == "#ABCDEF"  # and the theme can be built


def test_old_64x64_masks_move_to_the_spads_they_meant(tmp_path):
    # Saved before the layout fix, when S2 and S3 were stitched swapped: no
    # 'layout' key. (41, 3) was then an S3 pixel's cell; S3 is now at column
    # 2 of that macropixel. Even rows (S0, S1) were always right.
    old = {
        "daughterboard": "D0",
        "motherboard": "M0",
        "masks": {"64x64": [[41, 2], [41, 3], [40, 2]], "32x32": [[5, 12]]},
    }
    assert sorted(pixel_mask.saved_pixels(old, 64, 64)) == [(40, 2), (41, 2), (41, 3)]
    assert pixel_mask.saved_pixels({**old, "masks": {"64x64": [[41, 3]]}}, 64, 64) == [
        (41, 2)
    ]
    assert pixel_mask.saved_pixels(old, 32, 32) == [(5, 12)]  # 32x32 untouched

    # Saving the other shape into an old file converts the kept 64x64 mask
    # and marks the file, so reading it back does not convert it twice.
    path = str(tmp_path / "D0_M0.json")
    pixel_mask.write_mask_file(path, "D0", "M0", (32, 32), [(1, 1)], old)
    again = pixel_mask.read_mask_file(path)
    assert again["layout"] == pixel_mask.MASK_LAYOUT
    assert sorted(pixel_mask.saved_pixels(again, 64, 64)) == sorted(
        pixel_mask.saved_pixels(old, 64, 64)
    )
