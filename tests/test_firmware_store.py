"""Custom firmware: added, listed after a restart, resolved, recorded, removed.

Every test points the store at a temporary folder, so nothing here touches the
real params/camera/ or the shipped bitstreams.
"""

import json
import os

import pytest

from dapkel_rtp.gui.gui import firmware_store as store
from dapkel_rtp.gui.gui._paths import (
    BITFILE_NAME,
    FIRMWARE_LONG_EXPOSURE,
    FIRMWARE_SHORT_EXPOSURE,
)

# What every Xilinx .bit starts with, then some filler.
FAKE_BIT = store.BIT_PREAMBLE + b"\x00\x3aKelpie_top;COMPRESS=TRUE" + bytes(64)


@pytest.fixture
def root(monkeypatch, tmp_path):
    folder = tmp_path / "firmware"
    monkeypatch.setattr(store, "custom_firmware_dir", lambda: str(folder))
    return folder


@pytest.fixture
def bitfile(tmp_path):
    path = tmp_path / "downloads" / "Kelpie_FW_external_APD.bit"
    path.parent.mkdir()
    path.write_bytes(FAKE_BIT)
    return path


def test_nothing_added_lists_only_the_shipped_two(root):
    assert store.list_custom() == []
    assert store.all_keys() == [FIRMWARE_SHORT_EXPOSURE, FIRMWARE_LONG_EXPOSURE]


def test_added_firmware_is_a_copy_laid_out_for_pwr_mgt(root, bitfile):
    fw = store.add_custom(str(bitfile), "external_APD", FIRMWARE_SHORT_EXPOSURE)

    assert fw.key == "custom:external_APD"
    assert fw.bitfile == str(root / "external_APD" / "bitfile" / BITFILE_NAME)
    assert open(fw.bitfile, "rb").read() == FAKE_BIT
    # The original can go; the copy stays.
    os.remove(bitfile)
    assert store.get_custom(fw.key) == fw


def test_added_firmware_survives_a_restart(root, bitfile):
    store.add_custom(str(bitfile), "external_APD", FIRMWARE_LONG_EXPOSURE)

    # A restart has nothing but the folder to go on.
    (fw,) = store.list_custom()
    assert fw.name == "external_APD"
    assert fw.timing == FIRMWARE_LONG_EXPOSURE
    assert fw.source_file == str(bitfile)
    assert fw.sha256 and len(fw.sha256) == 64
    assert store.all_keys()[-1] == "custom:external_APD"


def test_key_names_the_bitstream_timing_names_the_model(root, bitfile):
    store.add_custom(str(bitfile), "external_APD", FIRMWARE_LONG_EXPOSURE)

    assert store.timing_of("custom:external_APD") == FIRMWARE_LONG_EXPOSURE
    assert store.label_of("custom:external_APD") == "external_APD"
    assert store.timing_of(FIRMWARE_SHORT_EXPOSURE) == FIRMWARE_SHORT_EXPOSURE
    assert store.timing_of("custom:gone") is None
    assert store.label_of("custom:gone") == "gone"


def test_resolve_runs_pwr_mgt_from_the_custom_folder(root, bitfile):
    fw = store.add_custom(str(bitfile), "external_APD", FIRMWARE_SHORT_EXPOSURE)

    bits = store.resolve_bitstream(fw.key)

    assert bits.cwd == fw.folder
    assert bits.bitfile == fw.bitfile
    assert bits.source.startswith("custom: external_APD")
    assert not bits.fell_back


def test_missing_custom_never_falls_back_to_the_legacy_bitstream(root):
    bits = store.resolve_bitstream("custom:gone")

    assert bits.bitfile is None
    assert not bits.fell_back


def test_metadata_keeps_dapkels_vocabulary(root, bitfile):
    fw = store.add_custom(str(bitfile), "external_APD", FIRMWARE_LONG_EXPOSURE)

    meta = store.firmware_metadata(fw.key, loaded_key=fw.key)

    assert meta["firmware_version"] == FIRMWARE_LONG_EXPOSURE
    assert meta["firmware_name"] == "external_APD"
    assert meta["firmware_bitfile"] == fw.bitfile
    assert meta["firmware_programmed_this_session"] is True
    # The shipped short_exposure is a different bitstream with the same timing.
    assert (
        store.firmware_metadata(fw.key, FIRMWARE_LONG_EXPOSURE)[
            "firmware_programmed_this_session"
        ]
        is False
    )


def test_name_taken_needs_replace(root, bitfile):
    store.add_custom(str(bitfile), "external_APD", FIRMWARE_SHORT_EXPOSURE)

    with pytest.raises(FileExistsError):
        store.add_custom(str(bitfile), "external_APD", FIRMWARE_SHORT_EXPOSURE)

    fw = store.add_custom(
        str(bitfile), "external_APD", FIRMWARE_LONG_EXPOSURE, replace=True
    )
    assert fw.timing == FIRMWARE_LONG_EXPOSURE


@pytest.mark.parametrize(
    "name",
    ["", "../escape", "a b", "short_exposure", "long_exposure", "_leading", "x" * 65],
)
def test_bad_names_are_refused(root, bitfile, name):
    with pytest.raises(ValueError):
        store.add_custom(str(bitfile), name, FIRMWARE_SHORT_EXPOSURE)
    assert not root.exists() or list(root.iterdir()) == []


def test_bad_timing_is_refused(root, bitfile):
    with pytest.raises(ValueError, match="timing"):
        store.add_custom(str(bitfile), "external_APD", "medium_exposure")


def test_suggested_name_is_valid():
    assert store.suggest_name("C:/x/Kelpie_FW_external_APD.bit") == (
        "Kelpie_FW_external_APD"
    )
    for odd in ("C:/x/my firmware (v2).bit", "C:/x/__.bit", "C:/x/long_exposure.bit"):
        assert store.valid_name(store.suggest_name(odd))


def test_folder_with_a_bad_manifest_is_skipped_not_guessed(root, bitfile):
    fw = store.add_custom(str(bitfile), "external_APD", FIRMWARE_SHORT_EXPOSURE)
    manifest = os.path.join(fw.folder, store.MANIFEST_NAME)
    with open(manifest, "w", encoding="utf-8") as fh:
        json.dump({"timing": "unknown"}, fh)

    assert store.list_custom() == []


def test_bitstream_check(tmp_path, bitfile):
    assert store.looks_like_bitstream(str(bitfile))
    text = tmp_path / "notes.bit"
    text.write_text("not a bitstream")
    assert not store.looks_like_bitstream(str(text))


def test_remove_deletes_the_copy_only(root, bitfile):
    fw = store.add_custom(str(bitfile), "external_APD", FIRMWARE_SHORT_EXPOSURE)

    store.remove_custom(fw.key)

    assert store.list_custom() == []
    assert not os.path.exists(fw.folder)
    assert bitfile.exists()


# --- the Firmware box ---


# 'qapp' comes from conftest.py.


def test_combo_lists_added_firmware_and_keeps_selection(qapp, root, bitfile):
    app = qapp
    from dapkel_rtp.gui.gui.firmware_widgets import FIRMWARE_LIST, FirmwareCombo

    combo = FirmwareCombo()
    other = FirmwareCombo(compact=True)
    seen = []
    other.firmwareChanged.connect(seen.append)
    other.select_key(FIRMWARE_LONG_EXPOSURE)
    seen.clear()

    fw = store.add_custom(str(bitfile), "external_APD", FIRMWARE_SHORT_EXPOSURE)
    FIRMWARE_LIST.changed.emit()
    app.processEvents()

    for box in (combo, other):
        keys = [box.itemData(i) for i in range(box.count())]
        assert fw.key in keys
    # Another tab adding a firmware is not a firmware change here.
    assert other.key() == FIRMWARE_LONG_EXPOSURE
    assert seen == []

    combo.select_key(fw.key)
    assert combo.key() == fw.key
    assert combo.currentData() == fw.key


# --- names that Windows treats as the same folder, or will not create ---


def test_names_differing_only_in_case_are_one_firmware(root, bitfile):
    store.add_custom(str(bitfile), "MyFW", FIRMWARE_LONG_EXPOSURE)

    # Found by either spelling, and always under the spelling it was stored
    # with -- the key the Firmware boxes hold and the in-use check compares.
    same = store.get_custom("custom:myfw")
    assert same is not None and same.key == "custom:MyFW"
    assert store.timing_of("custom:myfw") == FIRMWARE_LONG_EXPOSURE

    with pytest.raises(FileExistsError, match="MyFW"):
        store.add_custom(str(bitfile), "myfw", FIRMWARE_SHORT_EXPOSURE)

    fw = store.add_custom(str(bitfile), "myfw", FIRMWARE_SHORT_EXPOSURE, replace=True)
    assert fw.key == "custom:MyFW"
    assert [f.key for f in store.list_custom()] == ["custom:MyFW"]


@pytest.mark.parametrize(
    "name", ["fw.", "CON", "nul", "COM1", "lpt9", "aux.bit", "Short_Exposure"]
)
def test_names_windows_would_mangle_are_refused(root, bitfile, name):
    assert not store.valid_name(name)
    with pytest.raises(ValueError):
        store.add_custom(str(bitfile), name, FIRMWARE_SHORT_EXPOSURE)


def test_a_half_written_folder_does_not_block_its_name(root, bitfile):
    # A first add that failed after creating the folder: no manifest, no .bit.
    (root / "external_APD" / "bitfile").mkdir(parents=True)
    assert store.list_custom() == []

    fw = store.add_custom(str(bitfile), "external_APD", FIRMWARE_SHORT_EXPOSURE)
    assert store.list_custom() == [fw]


def test_a_failed_copy_leaves_no_new_folder(root, bitfile, monkeypatch):
    def disk_full(src, dst):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(store.shutil, "copyfile", disk_full)
    with pytest.raises(OSError):
        store.add_custom(str(bitfile), "external_APD", FIRMWARE_SHORT_EXPOSURE)
    assert not (root / "external_APD").exists()


def test_a_failed_replace_keeps_the_old_firmware_whole(root, bitfile, monkeypatch):
    old = store.add_custom(str(bitfile), "external_APD", FIRMWARE_LONG_EXPOSURE)
    old_bit = open(old.bitfile, "rb").read()

    def disk_full(src, dst):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(store.shutil, "copyfile", disk_full)
    with pytest.raises(OSError):
        store.add_custom(
            str(bitfile), "external_APD", FIRMWARE_SHORT_EXPOSURE, replace=True
        )
    (fw,) = store.list_custom()
    assert fw.timing == FIRMWARE_LONG_EXPOSURE  # the old manifest
    assert open(fw.bitfile, "rb").read() == old_bit
    assert not list((root / "external_APD").rglob("*.tmp"))


def test_remove_refuses_a_folder_outside_the_store(root, bitfile, tmp_path, monkeypatch):
    outside = tmp_path / "elsewhere"
    (outside / "bitfile").mkdir(parents=True)
    fake = store.CustomFirmware(
        name="x", timing=FIRMWARE_SHORT_EXPOSURE, folder=str(outside)
    )
    root.mkdir()
    monkeypatch.setattr(store, "get_custom", lambda key: fake)

    with pytest.raises(ValueError, match="refusing"):
        store.remove_custom("custom:x")
    assert outside.exists()


def test_an_unreadable_file_is_not_a_bitstream(tmp_path):
    # A folder named like a .bit: opening it fails, which must read as "no".
    folder = tmp_path / "trap.bit"
    folder.mkdir()
    assert not store.looks_like_bitstream(str(folder))


def test_list_is_sorted_ignoring_case(root, bitfile):
    for name in ("beta", "Alpha", "charlie"):
        store.add_custom(str(bitfile), name, FIRMWARE_SHORT_EXPOSURE)
    assert [fw.name for fw in store.list_custom()] == ["Alpha", "beta", "charlie"]


def test_shipped_firmware_without_its_bitstream_says_it_fell_back(monkeypatch, tmp_path):
    legacy = tmp_path / "camera"
    monkeypatch.setattr(store, "firmware_bitfile", lambda key: None)
    monkeypatch.setattr(
        store,
        "resolve_pwr_mgt_cwd",
        lambda key: (str(legacy), str(legacy / "bitfile" / BITFILE_NAME)),
    )

    bits = store.resolve_bitstream(FIRMWARE_SHORT_EXPOSURE)

    assert bits.fell_back is True
    assert bits.source == store.LEGACY_SOURCE
    meta = store.firmware_metadata(FIRMWARE_SHORT_EXPOSURE, None)
    assert meta["firmware_bitfile_source"] == store.LEGACY_SOURCE
    assert meta["firmware_programmed_this_session"] is False
