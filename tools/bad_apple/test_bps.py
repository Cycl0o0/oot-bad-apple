from __future__ import annotations

import random
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from tools.bad_apple import bps


def manual_patch(source: bytes, target: bytes, actions: bytes, metadata: bytes = b"") -> bytes:
    patch = bytearray(bps.MAGIC)
    patch.extend(bps.encode_number(len(source)))
    patch.extend(bps.encode_number(len(target)))
    patch.extend(bps.encode_number(len(metadata)))
    patch.extend(metadata)
    patch.extend(actions)
    patch.extend(struct.pack("<I", zlib.crc32(source) & 0xFFFFFFFF))
    patch.extend(struct.pack("<I", zlib.crc32(target) & 0xFFFFFFFF))
    patch.extend(struct.pack("<I", zlib.crc32(patch) & 0xFFFFFFFF))
    return bytes(patch)


class NumberTests(unittest.TestCase):
    def test_known_varint_encodings(self) -> None:
        known = {
            0: b"\x80",
            1: b"\x81",
            127: b"\xff",
            128: b"\x00\x80",
            129: b"\x01\x80",
            255: b"\x7f\x80",
            256: b"\x00\x81",
        }
        for number, expected in known.items():
            with self.subTest(number=number):
                self.assertEqual(bps.encode_number(number), expected)

    def test_varint_round_trip_boundaries(self) -> None:
        values = [
            0,
            1,
            126,
            127,
            128,
            129,
            16_383,
            16_384,
            1 << 31,
            (1 << 32) - 1,
            (1 << 63) - 1,
            bps.MAX_U64,
        ]
        for number in values:
            with self.subTest(number=number):
                encoded = bps.encode_number(number)
                decoded, offset = bps.decode_number(encoded, 0)
                self.assertEqual(decoded, number)
                self.assertEqual(offset, len(encoded))

    def test_signed_round_trip(self) -> None:
        for number in (0, 1, -1, 127, -127, 65_536, -65_536, 1 << 31, -(1 << 31)):
            with self.subTest(number=number):
                encoded = bps.encode_signed(number)
                decoded, offset = bps.decode_signed(encoded, 0)
                self.assertEqual(decoded, number)
                self.assertEqual(offset, len(encoded))

    def test_rejects_truncated_varint(self) -> None:
        with self.assertRaises(bps.BpsError):
            bps.decode_number(b"\x00", 0)


class PatchTests(unittest.TestCase):
    def test_creator_round_trip_empty_and_small_inputs(self) -> None:
        cases = [
            (b"", b""),
            (b"abc", b"abc"),
            (b"abc", b"xyz"),
            (b"0123456789", b"0123X56789-extra"),
        ]
        for source, target in cases:
            with self.subTest(source=source, target=target):
                patch, _ = bps.create_patch(source, target, b"unit test")
                self.assertEqual(bps.apply_patch(source, patch), target)
                self.assertEqual(bps.inspect_patch(patch).metadata, b"unit test")

    def test_creator_finds_moved_source_data(self) -> None:
        source = random.Random(7).randbytes(128 * 1024)
        inserted = b"Bad Apple moved segment\0" * 19
        target = source[:4096] + inserted + source[4096:]
        patch, stats = bps.create_patch(source, target)
        info = bps.inspect_patch(patch)

        self.assertEqual(bps.apply_patch(source, patch), target)
        self.assertGreater(info.action_counts[bps.SOURCE_READ], 0)
        self.assertGreater(info.action_counts[bps.SOURCE_COPY], 0)
        self.assertLess(stats.patch_size, len(target) // 20)

    def test_creator_supports_backward_sourcecopy_offsets(self) -> None:
        source = random.Random(11).randbytes(64 * 1024)
        target = source[32_768:49_152] + source[1024:8192]
        patch, _ = bps.create_patch(source, target)
        self.assertEqual(bps.apply_patch(source, patch), target)
        self.assertGreaterEqual(bps.inspect_patch(patch).action_counts[bps.SOURCE_COPY], 2)

    def test_applies_overlapping_targetcopy(self) -> None:
        source = b""
        target = b"abcabcabc"
        actions = bytearray()
        actions.extend(bps.encode_number(((3 - 1) << 2) | bps.TARGET_READ))
        actions.extend(b"abc")
        actions.extend(bps.encode_number(((6 - 1) << 2) | bps.TARGET_COPY))
        actions.extend(bps.encode_signed(0))
        patch = manual_patch(source, target, actions)

        self.assertEqual(bps.apply_patch(source, patch), target)
        self.assertEqual(bps.inspect_patch(patch).action_counts[bps.TARGET_COPY], 1)

    def test_rejects_wrong_source(self) -> None:
        patch, _ = bps.create_patch(b"right", b"target")
        with self.assertRaisesRegex(bps.BpsError, "source CRC32"):
            bps.apply_patch(b"wrong", patch)

    def test_rejects_patch_crc_corruption(self) -> None:
        patch, _ = bps.create_patch(b"source", b"target")
        corrupted = bytearray(patch)
        corrupted[-1] ^= 0x80
        with self.assertRaisesRegex(bps.BpsError, "patch CRC32"):
            bps.inspect_patch(bytes(corrupted))

    def test_rejects_target_crc_corruption(self) -> None:
        patch, _ = bps.create_patch(b"source", b"target")
        corrupted = bytearray(patch)
        corrupted[-8] ^= 1
        corrupted[-4:] = struct.pack("<I", zlib.crc32(corrupted[:-4]) & 0xFFFFFFFF)
        with self.assertRaisesRegex(bps.BpsError, "target CRC32"):
            bps.apply_patch(b"source", bytes(corrupted))

    def test_cli_create_apply_and_verify(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_path = root / "source.bin"
            target_path = root / "target.bin"
            patch_path = root / "patch.bps"
            applied_path = root / "applied.bin"
            source_path.write_bytes(bytes(range(256)) * 64)
            target_path.write_bytes(b"new-prefix" + source_path.read_bytes())

            self.assertEqual(
                bps.main(["create", str(source_path), str(target_path), str(patch_path)]),
                0,
            )
            self.assertEqual(
                bps.main(["apply", str(source_path), str(patch_path), str(applied_path)]),
                0,
            )
            self.assertEqual(applied_path.read_bytes(), target_path.read_bytes())
            self.assertEqual(
                bps.main(["verify", str(source_path), str(patch_path), str(target_path)]),
                0,
            )

    def test_atomic_output_replaces_symlink_instead_of_following_it(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            protected = root / "protected.bin"
            output = root / "output.bin"
            protected.write_bytes(b"do not overwrite")
            output.symlink_to(protected)

            bps._write_atomic(output, b"new output")

            self.assertEqual(protected.read_bytes(), b"do not overwrite")
            self.assertFalse(output.is_symlink())
            self.assertEqual(output.read_bytes(), b"new output")


if __name__ == "__main__":
    unittest.main()
