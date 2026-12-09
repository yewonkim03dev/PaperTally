"""Check a source icon image against the default icon group of each Windows EXE."""

import struct
import sys
from pathlib import Path

from win32ctypes.pywin32 import win32api

LOAD_LIBRARY_AS_DATAFILE = 2
RT_ICON = 3
RT_GROUP_ICON = 14
ICON_HEADER = struct.Struct("<HHH")
ICO_ENTRY = struct.Struct("<BBBBHHII")
GROUP_ENTRY = struct.Struct("<BBBBHHIH")


def source_image() -> bytes:
    icon = Path("assets/questionnaire.ico").read_bytes()
    _, _, count = ICON_HEADER.unpack_from(icon)
    for index in range(count):
        width, height, _, _, _, _, size, offset = ICO_ENTRY.unpack_from(
            icon, ICON_HEADER.size + index * ICO_ENTRY.size,
        )
        if (width, height) == (32, 32):
            return icon[offset:offset + size]
    raise ValueError("The source icon is missing its 32x32 image.")


def verify(executable: Path, expected: bytes) -> None:
    handle = win32api.LoadLibraryEx(str(executable.resolve()), 0, LOAD_LIBRARY_AS_DATAFILE)
    try:
        group_name = win32api.EnumResourceNames(handle, RT_GROUP_ICON)[0]
        group = win32api.LoadResource(handle, RT_GROUP_ICON, group_name)
        _, _, count = ICON_HEADER.unpack_from(group)
        for index in range(count):
            width, height, *_, resource_id = GROUP_ENTRY.unpack_from(group, ICON_HEADER.size + index * GROUP_ENTRY.size)
            if (width, height) == (32, 32) and win32api.LoadResource(handle, RT_ICON, resource_id) == expected:
                print(f"Verified embedded icon in {executable}")
                return
    finally:
        win32api.FreeLibrary(handle)
    raise SystemExit(f"{executable} is missing the expected 32x32 image in its default icon group.")


if __name__ == "__main__":
    expected = source_image()
    for name in sys.argv[1:]:
        verify(Path(name), expected)
