import struct

import pytest

from msi_runtime_checks import REQUIRED_RUNTIME_DLLS, validate_runtime_bundle, validate_runtime_names


def test_msi_names_accept_long_names_and_require_all_files():
    validate_runtime_names([f"SHORT|{name.upper()}" for name in REQUIRED_RUNTIME_DLLS])
    with pytest.raises(RuntimeError, match="missing"):
        validate_runtime_names([])


def test_bundle_requires_x64_runtime_files(tmp_path):
    image = bytearray(128)
    image[:2] = b"MZ"
    struct.pack_into("<I", image, 0x3c, 64)
    image[64:70] = b"PE\0\0\x64\x86"
    for name in REQUIRED_RUNTIME_DLLS:
        (tmp_path / name).write_bytes(image)
    validate_runtime_bundle(tmp_path)
    (tmp_path / "msvcp140.dll").write_bytes(b"bad")
    with pytest.raises(RuntimeError, match="Invalid runtime"):
        validate_runtime_bundle(tmp_path)
