"""Checks for app-local Microsoft C++ runtimes in Windows builds."""

from pathlib import Path
import struct

REQUIRED_RUNTIME_DLLS = frozenset({
    "vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll",
    "msvcp140_1.dll", "msvcp140_2.dll",
})


def validate_runtime_names(names):
    available = {name.rsplit("|", 1)[-1].lower() for name in names}
    missing = sorted(REQUIRED_RUNTIME_DLLS - available)
    if missing:
        raise RuntimeError("Microsoft C++ runtime files are missing: " + ", ".join(missing))


def validate_runtime_bundle(directory):
    directory = Path(directory)
    files = {p.name.lower(): p for p in directory.iterdir() if p.is_file()}
    validate_runtime_names(files)
    for name in REQUIRED_RUNTIME_DLLS:
        with files[name].open("rb") as stream:
            if stream.read(2) != b"MZ":
                raise RuntimeError(f"Invalid runtime DLL: {files[name]}")
            stream.seek(0x3c)
            offset = struct.unpack("<I", stream.read(4))[0]
            stream.seek(offset)
            if stream.read(4) != b"PE\0\0" or stream.read(2) != b"\x64\x86":
                raise RuntimeError(f"Runtime DLL is not a valid x64 PE file: {files[name]}")


def validate_msi_runtime(path):
    import msilib
    database = msilib.OpenDatabase(str(path), msilib.MSIDBOPEN_READONLY)
    view = database.OpenView("SELECT `FileName` FROM `File`")
    view.Execute(None)
    names = []
    while record := view.Fetch():
        names.append(record.GetString(1))
    view.Close()
    validate_runtime_names(names)
