"""Firmware the user has added to this install, alongside the two that ship.

The app ships two bitstreams, ``short_exposure`` and ``long_exposure``. Any
other build -- an external-APD variant, a debug build from the FPGA designers --
used to mean copying it over one of those two by hand, after which the record
said ``short_exposure`` about a bitstream that was nothing of the kind.

Now a ``.bit`` can be *added*: it is copied into
'_paths.custom_firmware_dir' (``%LOCALAPPDATA%\\DAPKEL\\dapkel-rtp\\firmware``),
one folder per firmware, laid out the way Kelpie_v2_pwr_mgt.exe needs::

    <custom_firmware_dir>/<name>/bitfile/Kelpie_top.bit
    <custom_firmware_dir>/<name>/firmware.json

The exe opens './bitfile/Kelpie_top.bit' relative to its working directory, so
the folder is the cwd it runs from, exactly as for the shipped two. The copy
means the firmware outlives the file it was added from (a Downloads folder gets
cleaned), and the shipped bitstreams are never touched. The folder is per user
and outside the exe's own, so a newer exe finds the same firmware.

Nothing else remembers what was added: the folder *is* the list, so a restart
finds it again and deleting the folder forgets it.

**Firmware keys.** Every Firmware box stores a key: ``short_exposure`` or
``long_exposure`` for the shipped two, ``custom:<name>`` for an added one. The
key is what identifies the bitstream (the FPGA state compares keys, so switching
from the shipped short_exposure to a custom one reprograms). It is *not* what
the timing maths reads: an added firmware declares which of the two timing
models it follows, and 'timing_of' returns that. ``metadata.json`` keeps
``firmware_version`` as the timing model -- the vocabulary ``dapkel`` reads --
and names the bitstream in ``firmware_name`` beside it.

No Qt here, so it is testable without a display; the widgets that drive it are
in 'firmware_widgets'.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass
from typing import NamedTuple

from ._paths import (
    BITFILE_NAME,
    FIRMWARE_LONG_EXPOSURE,
    FIRMWARE_SHORT_EXPOSURE,
    FIRMWARE_VERSIONS,
    custom_firmware_dir,
    firmware_bitfile,
    resolve_pwr_mgt_cwd,
)

CUSTOM_PREFIX = "custom:"
MANIFEST_NAME = "firmware.json"

# A name becomes a folder name and a key, so keep it to what is safe as both.
# No trailing '.': Windows drops it from a folder name, so 'fw.' would be
# stored as 'fw' and the key would no longer find its own folder.
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}(?<!\.)$")

# Device names Windows will not create as a folder, with or without an
# extension ('nul', 'COM1', 'aux.bit').
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {
    f"{dev}{i}" for dev in ("COM", "LPT") for i in range(1, 10)
}

# Every Xilinx .bit starts with this 13-byte preamble (a 9-byte field of
# 0F F0 pairs, then the length of the next field). Not proof of a good
# bitstream, but a file without it is certainly not one.
BIT_PREAMBLE = bytes.fromhex("00090ff00ff00ff00ff0000001")

LEGACY_SOURCE = "legacy fallback (params/camera/bitfile)"

__all__ = [
    "CUSTOM_PREFIX",
    "CustomFirmware",
    "Bitstream",
    "is_custom",
    "valid_name",
    "looks_like_bitstream",
    "list_custom",
    "get_custom",
    "all_keys",
    "add_custom",
    "remove_custom",
    "timing_of",
    "label_of",
    "resolve_bitstream",
    "firmware_metadata",
]


@dataclass(frozen=True)
class CustomFirmware:
    """One added firmware, as found on disk."""

    name: str
    timing: str  # FIRMWARE_SHORT_EXPOSURE or FIRMWARE_LONG_EXPOSURE
    folder: str
    source_file: str | None = None
    added_utc: str | None = None
    sha256: str | None = None

    @property
    def key(self) -> str:
        return CUSTOM_PREFIX + self.name

    @property
    def bitfile(self) -> str:
        return os.path.join(self.folder, "bitfile", BITFILE_NAME)


class Bitstream(NamedTuple):
    """What Power Mgt will load for a firmware key."""

    cwd: str  # run Kelpie_v2_pwr_mgt.exe from here
    bitfile: str | None  # the .bit it will open, None if there is none
    source: str  # for metadata.json: where the .bit came from
    fell_back: bool  # a shipped firmware's .bit is missing; legacy used


# ---------------------------------------------------------------------------
# Names and keys
# ---------------------------------------------------------------------------


def is_custom(key: str | None) -> bool:
    return bool(key) and key.startswith(CUSTOM_PREFIX)


def valid_name(name: str) -> bool:
    """A name usable as a folder and a key: letters, digits, '.', '_', '-'.

    Not a shipped firmware's name in any case, not a Windows device name,
    and not ending in '.'.
    """
    if not _NAME_RE.match(name or ""):
        return False
    if name.casefold() in {v.casefold() for v in FIRMWARE_VERSIONS}:
        return False
    return name.split(".")[0].upper() not in _RESERVED


def suggest_name(path: str) -> str:
    """A valid name from a file's stem, e.g. 'Kelpie_FW_external_APD'."""
    stem = os.path.splitext(os.path.basename(path))[0]
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-")[:64]
    if not name or not name[0].isalnum():
        name = "custom_" + name if name else "custom"
    if not valid_name(name):
        name = (name + "_custom")[-64:].lstrip("._-") or "custom"
    return name


def looks_like_bitstream(path: str) -> bool:
    """True when the file starts like a Xilinx .bit."""
    try:
        with open(path, "rb") as fh:
            return fh.read(len(BIT_PREAMBLE)) == BIT_PREAMBLE
    except OSError:
        return False


# ---------------------------------------------------------------------------
# The store
# ---------------------------------------------------------------------------


def _read(folder: str) -> CustomFirmware | None:
    """The firmware in *folder*, or None when it is incomplete.

    A folder without a .bit, or whose manifest is missing or names no valid
    timing model, is skipped rather than guessed at: guessing the timing would
    write a wrong frame length into every run's record.
    """
    name = os.path.basename(folder)
    if not valid_name(name):
        return None
    if not os.path.isfile(os.path.join(folder, "bitfile", BITFILE_NAME)):
        return None
    try:
        with open(os.path.join(folder, MANIFEST_NAME), encoding="utf-8") as fh:
            manifest = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(manifest, dict):
        return None
    timing = manifest.get("timing")
    if timing not in FIRMWARE_VERSIONS:
        return None
    return CustomFirmware(
        name=name,
        timing=timing,
        folder=folder,
        source_file=manifest.get("source_file"),
        added_utc=manifest.get("added_utc"),
        sha256=manifest.get("sha256"),
    )


def list_custom() -> list[CustomFirmware]:
    """Every added firmware, sorted by name (case-insensitive)."""
    root = custom_firmware_dir()
    if not os.path.isdir(root):
        return []
    found = []
    for entry in sorted(os.listdir(root), key=str.lower):
        folder = os.path.join(root, entry)
        if os.path.isdir(folder):
            fw = _read(folder)
            if fw is not None:
                found.append(fw)
    return found


def _existing_folder(name: str) -> str | None:
    """The store folder that *name* refers to, as spelled on disk, or None.

    Matched without regard to case, the way Windows matches folder names: a
    firmware added as 'MyFW' is the same folder whether asked for as 'MyFW'
    or 'myfw', and must be found -- and named -- as 'MyFW' either way, or the
    in-use check compares the wrong key and lets a selected firmware be
    replaced.
    """
    root = custom_firmware_dir()
    try:
        entries = os.listdir(root)
    except OSError:
        return None
    wanted = name.casefold()
    for entry in entries:
        path = os.path.join(root, entry)
        if entry.casefold() == wanted and os.path.isdir(path):
            return path
    return None


def get_custom(key: str) -> CustomFirmware | None:
    """The added firmware behind *key*, or None if it is not (or no longer) there.

    Case-insensitive: the result carries the name as stored, so its 'key'
    may differ in case from the one asked for.
    """
    if not is_custom(key):
        return None
    name = key[len(CUSTOM_PREFIX):]
    if not valid_name(name):
        return None
    folder = _existing_folder(name)
    return _read(folder) if folder is not None else None


def all_keys() -> list[str]:
    """Shipped firmware first, then the added ones."""
    return list(FIRMWARE_VERSIONS) + [fw.key for fw in list_custom()]


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def add_custom(
    source: str, name: str, timing: str, replace: bool = False
) -> CustomFirmware:
    """Copy *source* into the store as firmware *name*.

    Parameters
    ----------
    source : str
        The .bit to add. It is copied; the original can be moved or deleted
        afterwards.
    name : str
        Shown in the Firmware boxes and written to metadata.json. See
        'valid_name'.
    timing : str
        Which timing model the bitstream follows: 'short_exposure' (fixed
        9 µs frame) or 'long_exposure' (shutter + 9 µs).
    replace : bool
        Overwrite a firmware of the same name (compared without regard to
        case, as Windows compares folder names). Otherwise that raises.

    Raises
    ------
    ValueError
        Bad name or timing, or *source* is not a file.
    FileExistsError
        *name* is taken and *replace* is False.
    OSError
        The copy failed. A firmware being replaced is left as it was, and a
        new one leaves no folder behind.
    """
    if not valid_name(name):
        raise ValueError(
            f"{name!r} cannot be a firmware name: use letters, digits, '.', "
            "'_' and '-', start with a letter or digit, end with a letter, "
            "digit, '_' or '-', at most 64 characters, not short_exposure or "
            "long_exposure, and not a Windows device name such as CON or NUL."
        )
    if timing not in FIRMWARE_VERSIONS:
        raise ValueError(
            f"timing must be {FIRMWARE_SHORT_EXPOSURE!r} or "
            f"{FIRMWARE_LONG_EXPOSURE!r}, got {timing!r}"
        )
    if not os.path.isfile(source):
        raise ValueError(f"not a file: {source}")

    existing = _existing_folder(name)
    if existing is not None and _read(existing) is not None and not replace:
        raise FileExistsError(
            f"a firmware called {os.path.basename(existing)!r} already exists"
        )
    # An existing folder keeps its spelling; one that holds no complete
    # firmware (a copy that failed half-way) is reused rather than left to
    # block the name while being invisible in the app.
    folder = existing or os.path.join(custom_firmware_dir(), name)
    created = existing is None
    name = os.path.basename(folder)

    bit_dir = os.path.join(folder, "bitfile")
    target = os.path.join(bit_dir, BITFILE_NAME)
    manifest_path = os.path.join(folder, MANIFEST_NAME)
    try:
        os.makedirs(bit_dir, exist_ok=True)
        # Copied beside the target and moved over it only once complete, and
        # the manifest likewise, so a failure never leaves a new .bit under
        # the old manifest (or a half-copied one under any manifest).
        shutil.copyfile(source, target + ".tmp")
        manifest = {
            "name": name,
            "timing": timing,
            "source_file": os.path.abspath(source),
            "added_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(
                timespec="seconds"
            ),
            "sha256": _sha256(target + ".tmp"),
        }
        with open(manifest_path + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=2)
        os.replace(target + ".tmp", target)
        os.replace(manifest_path + ".tmp", manifest_path)
    except OSError:
        for leftover in (target + ".tmp", manifest_path + ".tmp"):
            if os.path.exists(leftover):
                os.remove(leftover)
        if created and os.path.isdir(folder):
            shutil.rmtree(folder, ignore_errors=True)
        raise
    fw = _read(folder)
    if fw is None:  # just written; only a concurrent deletion gets here
        raise OSError(f"the firmware written to {folder} could not be read back")
    return fw


def remove_custom(key: str) -> None:
    """Delete an added firmware's folder -- the app's copy, not the original.

    Only ever a folder directly inside 'custom_firmware_dir', so a bad key
    cannot reach anything else.
    """
    fw = get_custom(key)
    if fw is None:
        return
    root = os.path.realpath(custom_firmware_dir())
    folder = os.path.realpath(fw.folder)
    if os.path.dirname(folder) != root:
        raise ValueError(f"refusing to delete outside {root}: {folder}")
    shutil.rmtree(folder)


# ---------------------------------------------------------------------------
# What a key means
# ---------------------------------------------------------------------------


def timing_of(key: str | None) -> str | None:
    """The timing model a firmware follows, or None for an unknown key."""
    if key in FIRMWARE_VERSIONS:
        return key
    fw = get_custom(key) if key else None
    return fw.timing if fw is not None else None


def label_of(key: str | None) -> str:
    """The firmware's name as shown to people -- also for a removed one."""
    if not key:
        return "none"
    if is_custom(key):
        return key[len(CUSTOM_PREFIX):]
    return key


def resolve_bitstream(key: str) -> Bitstream:
    """Where Power Mgt runs from for *key*, and which .bit that loads.

    A shipped firmware whose .bit is missing falls back to the legacy
    params/camera/bitfile/ (see '_paths.resolve_pwr_mgt_cwd'). An added one
    never does: falling back would load something other than what was asked
    for and record it as the added firmware.
    """
    if is_custom(key):
        fw = get_custom(key)
        if fw is None:
            folder = os.path.join(custom_firmware_dir(), label_of(key))
            return Bitstream(folder, None, f"custom: {label_of(key)}", False)
        source = f"custom: {fw.name}"
        if fw.source_file:
            source += f" (added from {fw.source_file})"
        return Bitstream(fw.folder, fw.bitfile, source, False)

    cwd, bitfile = resolve_pwr_mgt_cwd(key)
    if firmware_bitfile(key) is not None:
        return Bitstream(cwd, bitfile, key, False)
    return Bitstream(cwd, bitfile, LEGACY_SOURCE, True)


def firmware_metadata(key: str, loaded_key: str | None) -> dict:
    """The firmware half of a run's metadata settings.

    ``firmware_version`` is the timing model, the word ``dapkel`` understands;
    ``firmware_name`` says which bitstream -- the same word for a shipped
    firmware, the added name for a custom one.
    """
    bits = resolve_bitstream(key)
    return {
        "firmware_version": timing_of(key),
        "firmware_name": label_of(key),
        "firmware_bitfile": bits.bitfile,
        "firmware_bitfile_source": bits.source,
        "firmware_programmed_this_session": loaded_key == key,
    }
