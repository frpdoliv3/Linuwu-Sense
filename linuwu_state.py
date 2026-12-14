#!/usr/bin/python3
"""Save and restore validated Linuwu Sense sysfs settings for systemd."""

import argparse
import errno
import json
import os
from pathlib import Path
import re
import stat
import struct
import sys
import tempfile

DEVICE = Path("/sys/devices/platform/acer-wmi")
STATE = Path("/var/lib/linuwu-sense")
RUNTIME = Path("/run/linuwu-sense")
LEGACY = Path("/etc")
POWER = "power_profiles"
EFFECT = "four_zone_mode"
RESTORE_EFFECT = "restore_four_zone_mode"
ZONES = "per_zone_mode"
KEYBOARD = (EFFECT, ZONES)


def validate(attribute, values):
    """Check all fields, including the inactive power profile, before writing."""
    if not isinstance(values, list) or any(type(v) is not int for v in values):
        raise ValueError("expected integer settings")
    if attribute == POWER:
        limits = (100, 100, 6, 100, 100, 6)
        if len(values) != 6 or values[2] not in (1, 6) or values[5] not in (0, 1, 4, 5, 6):
            raise ValueError("invalid thermal profile")
    elif attribute == EFFECT:
        limits = (7, 9, 100, 2, 255, 255, 255)
        if len(values) == 7 and values[0] in (3, 4) and values[3] == 0:
            raise ValueError("missing effect direction")
    elif attribute == ZONES:
        limits = (0xffffff, 0xffffff, 0xffffff, 0xffffff, 100)
    else:
        raise ValueError("unknown control")
    if len(values) != len(limits) or any(not 0 <= v <= m for v, m in zip(values, limits)):
        raise ValueError("invalid settings or field count")


def encode(attribute, values):
    validate(attribute, values)
    return ",".join(f"{v:06x}" if attribute == ZONES and i < 4 else str(v)
                    for i, v in enumerate(values))


def read_control(directory, attribute):
    fields = (directory / attribute).read_text(encoding="ascii").rstrip("\n").split(",")
    values = []
    for i, field in enumerate(fields):
        color = attribute == ZONES and i < 4
        if not re.fullmatch(r"[a-fA-F0-9]{6}" if color else r"[0-9]{1,3}", field):
            raise ValueError("invalid firmware response")
        values.append(int(field, 16 if color else 10))
    validate(attribute, values)
    return values


def read_file(path):
    # Reject links and special files, including FIFOs, without blocking.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o022 or info.st_nlink != 1):
            raise ValueError(f"unsafe permissions or file type for {path}")
        data = f.read(4097)
        if len(data) > 4096:
            raise ValueError("oversized settings file")
        return data


def legacy_settings(power):
    # Original packed x86 layouts. unpack requires an exact byte count.
    if power:
        return POWER, list(struct.unpack("<6i", read_file(LEGACY / "predator_state")))
    active, *values = struct.unpack("<8B4Qi", read_file(LEGACY / "four_zone_kb_state"))
    if active not in (0, 1):
        raise ValueError("invalid legacy keyboard mode")
    return (ZONES, values[7:]) if active else (EFFECT, values[:7])


def atomic_save(path, attribute, values):
    validate(attribute, values)
    record = {"version": 1, "control": attribute, "values": values}
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="ascii")
    try:
        with tmp:
            json.dump(record, tmp)
            tmp.write("\n")
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, path)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def write_control(directory, attribute, values):
    payload = encode(attribute, values).encode("ascii")
    # Older drivers only expose the interactive control. Never retry a
    # rejected restore through that control after a firmware error.
    if attribute == EFFECT and (directory / RESTORE_EFFECT).exists():
        attribute = RESTORE_EFFECT
    # sysfs expects a single complete write per transaction.
    with (directory / attribute).open("wb", buffering=0) as f:
        if f.write(payload) != len(payload):
            raise OSError("incomplete sysfs write")


def reset_power(directory):
    # The driver validates both triplets before applying either. Only EINVAL
    # permits trying a model that supports just one of Eco (6) and Balanced (1).
    for battery, ac in ((6, 1), (1, 1), (6, 6)):
        try:
            write_control(directory, POWER, [0, 0, battery, 0, 0, ac])
            return
        except OSError as error:
            if error.errno != errno.EINVAL:
                raise
    raise ValueError("no supported default power profile")


def restore(directory, path, power):
    try:
        data = read_file(path)
    except FileNotFoundError:
        try:
            attribute, values = legacy_settings(power)
        except FileNotFoundError:
            if power:
                reset_power(directory)
            return
    else:
        record = json.loads(data)
        if (not isinstance(record, dict) or set(record) != {"version", "control", "values"}
                or type(record["version"]) is not int or record["version"] != 1):
            raise ValueError("invalid settings format or version")
        attribute, values = record["control"], record["values"]

    if attribute not in ((POWER,) if power else KEYBOARD):
        raise ValueError("unexpected control")
    write_control(directory, attribute, values)


def control_identity(directory, power):
    """Identify both the sysfs group and the control recreated on a bind."""
    try:
        group = directory.stat()
        control = (directory / (POWER if power else "active_mode")).stat()
    except FileNotFoundError:
        return None
    return f"{group.st_dev}:{group.st_ino} {control.st_dev}:{control.st_ino}\n".encode("ascii")


def save(directory, path, power, identity=None):
    attribute = POWER if power else (directory / "active_mode").read_text().strip()
    if not power and attribute not in KEYBOARD:
        raise ValueError("unknown active keyboard mode")
    try:
        values = read_control(directory, attribute)
    except OSError as error:
        # HID-only keyboards have no effect to report until their first write.
        if attribute == EFFECT and error.errno == errno.ENODATA:
            return
        raise
    if not power and (directory / "active_mode").read_text().strip() != attribute:
        raise OSError("keyboard mode changed during save")
    if identity is not None and control_identity(directory, power) != identity:
        raise OSError("device changed during save")
    atomic_save(path, attribute, values)


def run(action):
    failed = False
    for group in ("nitro_sense", "predator_sense", "four_zoned_kb"):
        directory = DEVICE / group
        power = group != "four_zoned_kb"
        path = STATE / ("power.json" if power else "keyboard.json")
        # A separate oneshot process saves on stop. Default to preserving
        # existing records if startup failed or the device appeared late.
        ready = RUNTIME / group
        try:
            if action is restore:
                ready.unlink(missing_ok=True)
            elif not ready.is_file():
                continue
            identity = control_identity(directory, power)
            if identity is None:
                continue
            if action is restore:
                restore(directory, path, power)
                if control_identity(directory, power) != identity:
                    raise OSError("device changed during restore")
                fd = os.open(ready, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as marker:
                    marker.write(identity)
            elif read_file(ready) == identity:
                save(directory, path, power, identity)
            else:
                print(f"Skipping save for {group} until the device is restored", file=sys.stderr)
        except (OSError, ValueError, struct.error, RecursionError) as error:
            print(f"{action.__name__} {group}: {error}", file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("save", "restore"))
    sys.exit(run(save if parser.parse_args().action == "save" else restore))
