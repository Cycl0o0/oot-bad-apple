#!/usr/bin/env python3
"""Unit tests for the deterministic parts of the BAV1 converter."""

from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path

try:
    from . import build_stream as bav
except ImportError:  # Allows direct unittest discovery from this directory.
    import build_stream as bav


class VideoCodecTests(unittest.TestCase):
    def test_header_is_exactly_64_bytes(self) -> None:
        self.assertEqual(bav.HEADER_SIZE, 64)
        header = bav.make_header(2, 123, 256, 505)
        self.assertEqual(len(header), 64)
        parsed = bav.StreamHeader.unpack(header)
        self.assertEqual(parsed.magic, b"BAV1")
        self.assertEqual(parsed.video_data_offset, bav.align_up(64 + 3 * 4))

    def test_pack_monochrome_is_msb_first(self) -> None:
        pixels = bytearray(bav.WIDTH * bav.HEIGHT)
        pixels[:16] = bytes((255, 0, 255, 0, 0, 255, 0, 255, 0, 255, 0, 255, 255, 0, 255, 0))
        packed = bav.pack_monochrome(bytes(pixels))
        self.assertEqual(packed[:2], bytes((0xA5, 0x5A)))

    def test_delta_round_trip_and_full_coverage(self) -> None:
        previous = bytes((index * 37) & 0xFF for index in range(bav.FRAME_BYTES))
        current = bytearray(previous)
        current[0] ^= 0x80
        current[127:135] = b"badapple"
        current[1000] ^= 0xFF
        current[-1] ^= 1
        encoded = bav.encode_delta(previous, bytes(current))
        self.assertEqual(bav.decode_delta(previous, encoded), bytes(current))

    def test_delta_rejects_truncated_payload(self) -> None:
        with self.assertRaises(bav.StreamError):
            bav.decode_delta(bytes(bav.FRAME_BYTES), b"\x80")

    def test_literal_never_crosses_128_byte_limit(self) -> None:
        previous = bytes(bav.FRAME_BYTES)
        current = bytearray(bav.FRAME_BYTES)
        current[:127] = b"\xff" * 127
        current[129] = 0xFF
        encoded = bav.encode_delta(previous, bytes(current))
        self.assertEqual(bav.decode_delta(previous, encoded), bytes(current))

    def test_delta_accepts_only_short_zero_dma_padding(self) -> None:
        previous = bytes(bav.FRAME_BYTES)
        encoded = bav.encode_delta(previous, previous)
        self.assertEqual(
            bav.decode_delta(previous, encoded + bytes(7), allow_padding=True),
            previous,
        )
        with self.assertRaises(bav.StreamError):
            bav.decode_delta(previous, encoded + b"\x01", allow_padding=True)
        with self.assertRaises(bav.StreamError):
            bav.decode_delta(previous, encoded + bytes(16), allow_padding=True)


class AudioCodecTests(unittest.TestCase):
    def test_block_size_sample_count_and_nibble_order(self) -> None:
        samples = [int(15000 * math.sin(index / 17.0)) for index in range(bav.AUDIO_BLOCK_SAMPLES)]
        block, final_index = bav.encode_ima_block(samples)
        decoded = bav.decode_ima_block(block)
        self.assertEqual(len(block), 256)
        self.assertEqual(len(decoded), 505)
        self.assertIn(final_index, range(89))
        self.assertEqual(decoded[0], samples[0])

        # The first code occupies the high nibble; decoding only that code must
        # produce the same second sample as the full high-first block decoder.
        predictor = decoded[0]
        initial_index = block[2]
        high_predictor, _ = bav.ima_decode_nibble(block[4] >> 4, predictor, initial_index)
        self.assertEqual(high_predictor, decoded[1])

    def test_constant_block_stays_near_constant(self) -> None:
        samples = [1234] * bav.AUDIO_BLOCK_SAMPLES
        block, _ = bav.encode_ima_block(samples)
        decoded = bav.decode_ima_block(block)
        self.assertLessEqual(max(abs(value - 1234) for value in decoded), 3)


class ContainerValidationTests(unittest.TestCase):
    def test_tiny_valid_container(self) -> None:
        raw_frame = bytes(bav.FRAME_BYTES)
        raw_record = b"\x00" + raw_frame
        video = raw_record + bytes(bav.align_up(len(raw_record)) - len(raw_record))
        audio, _ = bav.encode_ima_block([0] * bav.AUDIO_BLOCK_SAMPLES)
        header = bav.make_header(1, len(video), len(audio), bav.AUDIO_BLOCK_SAMPLES)
        index = (0).to_bytes(4, "big") + len(video).to_bytes(4, "big")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tiny.bav"
            index_end = len(header) + len(index)
            index_padding = bytes(bav.align_up(index_end) - index_end)
            path.write_bytes(header + index + index_padding + video + audio)
            parsed = bav.validate_stream(path)
            self.assertEqual(parsed.frame_count, 1)

    def test_validator_rejects_unaligned_frame_index(self) -> None:
        raw_record = b"\x00" + bytes(bav.FRAME_BYTES)
        video = raw_record + bytes(bav.align_up(len(raw_record)) - len(raw_record))
        audio, _ = bav.encode_ima_block([0] * bav.AUDIO_BLOCK_SAMPLES)
        header = bav.make_header(1, len(video), len(audio), bav.AUDIO_BLOCK_SAMPLES)
        # The final offset is intentionally one byte short and therefore unaligned.
        index = (0).to_bytes(4, "big") + (len(video) - 1).to_bytes(4, "big")
        index_end = len(header) + len(index)
        contents = header + index + bytes(bav.align_up(index_end) - index_end) + video + audio
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad-index.bav"
            path.write_bytes(contents)
            with self.assertRaises(bav.StreamError):
                bav.validate_stream(path)


if __name__ == "__main__":
    unittest.main()
