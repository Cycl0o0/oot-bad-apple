#!/usr/bin/env python3
"""Convert Bad Apple video and audio into the ROM's compact BAV1 stream.

The converter intentionally uses only the Python standard library.  Decoded
video and audio are consumed from ffmpeg pipes, so the build never creates a
directory full of raw frames (which would be several hundred megabytes).
"""

from __future__ import annotations

import argparse
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Iterator, Sequence


MAGIC = b"BAV1"
VERSION = 1
HEADER = struct.Struct(">4s6H12I")
HEADER_SIZE = HEADER.size

WIDTH = 160
HEIGHT = 120
FPS_NUM = 20
FPS_DEN = 1
KEYFRAME_INTERVAL = 40
FRAME_BYTES = WIDTH * HEIGHT // 8

AUDIO_SAMPLE_RATE = 16_000
AUDIO_BLOCK_SAMPLES = 505
AUDIO_BLOCK_BYTES = 256

# Flag bits are reserved for future format changes.  Version 1 uses MSB-first
# pixels and high-nibble-first IMA codes unconditionally.
FLAGS = 0
DMA_ALIGNMENT = 16

DEFAULT_SOURCE = Path("/Users/cyclolysis/Downloads/badapple.mp4")
DEFAULT_OUTPUT = Path(__file__).resolve().parents[2] / "assets/bad_apple/bad_apple.bav"
KNOWN_FFMPEG = Path("/opt/homebrew/Cellar/ffmpeg/8.1.1/bin/ffmpeg")


IMA_INDEX_TABLE = (-1, -1, -1, -1, 2, 4, 6, 8)
IMA_STEP_TABLE = (
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31,
    34, 37, 41, 45, 50, 55, 60, 66, 73, 80, 88, 97, 107, 118, 130,
    143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449,
    494, 544, 598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411,
    1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327, 3660, 4026,
    4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442,
    11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623,
    27086, 29794, 32767,
)


class StreamError(RuntimeError):
    """A malformed input or failed conversion."""


@dataclass(frozen=True)
class StreamHeader:
    magic: bytes
    version: int
    header_size: int
    width: int
    height: int
    fps_num: int
    fps_den: int
    frame_count: int
    keyframe_interval: int
    frame_index_offset: int
    video_data_offset: int
    video_data_size: int
    audio_data_offset: int
    audio_data_size: int
    audio_sample_rate: int
    audio_sample_count: int
    audio_block_samples: int
    audio_block_bytes: int
    flags: int

    @classmethod
    def unpack(cls, data: bytes) -> "StreamHeader":
        if len(data) != HEADER_SIZE:
            raise StreamError(f"header is {len(data)} bytes, expected {HEADER_SIZE}")
        return cls(*HEADER.unpack(data))


@dataclass(frozen=True)
class BuildStats:
    frame_count: int
    raw_frames: int
    delta_frames: int
    raw_video_bytes: int
    encoded_video_bytes: int
    audio_sample_count: int
    audio_blocks: int
    audio_bytes: int
    output_bytes: int


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def align_up(value: int, alignment: int = DMA_ALIGNMENT) -> int:
    if alignment <= 0 or alignment & (alignment - 1):
        raise ValueError("alignment must be a positive power of two")
    return (value + alignment - 1) & -alignment


def find_ffmpeg(requested: str | os.PathLike[str] | None = None) -> str:
    """Return a usable ffmpeg path, preferring the known working Homebrew build."""
    candidates: list[str] = []
    if requested:
        candidates.append(os.fspath(requested))
    if os.environ.get("FFMPEG"):
        candidates.append(os.environ["FFMPEG"])
    candidates.extend((str(KNOWN_FFMPEG), "/opt/homebrew/bin/ffmpeg"))
    found = shutil.which("ffmpeg")
    if found:
        candidates.append(found)

    for candidate in candidates:
        path = shutil.which(candidate) if os.sep not in candidate else candidate
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return os.path.realpath(path)
    raise StreamError(
        "ffmpeg was not found; pass --ffmpeg PATH or set the FFMPEG environment variable"
    )


def read_record(stream: BinaryIO, size: int) -> bytes:
    """Read up to one fixed-size record, tolerating short pipe reads."""
    chunks = bytearray()
    while len(chunks) < size:
        chunk = stream.read(size - len(chunks))
        if not chunk:
            break
        chunks.extend(chunk)
    return bytes(chunks)


def _start_ffmpeg(command: Sequence[str]) -> subprocess.Popen[bytes]:
    try:
        return subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError as exc:
        raise StreamError(f"could not start ffmpeg: {exc}") from exc


def _finish_ffmpeg(process: subprocess.Popen[bytes], operation: str) -> None:
    assert process.stderr is not None
    stderr = process.stderr.read().decode("utf-8", "replace").strip()
    status = process.wait()
    if status != 0:
        detail = f": {stderr}" if stderr else ""
        raise StreamError(f"ffmpeg failed while extracting {operation} (exit {status}){detail}")


def iter_gray_frames(source: Path, ffmpeg: str) -> Iterator[bytes]:
    """Yield 160x120 grayscale frames directly from an ffmpeg stdout pipe."""
    filter_graph = (
        "crop=1440:1080:(iw-1440)/2:(ih-1080)/2,"
        "scale=160:120:flags=area,format=gray,fps=fps=20:round=near"
    )
    command = (
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-i",
        str(source),
        "-map",
        "0:v:0",
        "-an",
        "-vf",
        filter_graph,
        "-fps_mode",
        "passthrough",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray",
        "pipe:1",
    )
    process = _start_ffmpeg(command)
    assert process.stdout is not None
    try:
        while True:
            frame = read_record(process.stdout, WIDTH * HEIGHT)
            if not frame:
                break
            if len(frame) != WIDTH * HEIGHT:
                process.kill()
                process.wait()
                raise StreamError(
                    f"ffmpeg returned a truncated video frame ({len(frame)} bytes)"
                )
            yield frame
    finally:
        process.stdout.close()
    _finish_ffmpeg(process, "video")


def pack_monochrome(gray: bytes, threshold: int = 128) -> bytes:
    """Threshold grayscale pixels into MSB-first, row-major 1-bpp bytes."""
    if len(gray) != WIDTH * HEIGHT:
        raise ValueError(f"expected {WIDTH * HEIGHT} grayscale bytes, got {len(gray)}")
    if not 0 <= threshold <= 255:
        raise ValueError("threshold must be in the range 0..255")

    packed = bytearray(FRAME_BYTES)
    out = 0
    for base in range(0, len(gray), 8):
        value = 0
        value |= (gray[base] >= threshold) << 7
        value |= (gray[base + 1] >= threshold) << 6
        value |= (gray[base + 2] >= threshold) << 5
        value |= (gray[base + 3] >= threshold) << 4
        value |= (gray[base + 4] >= threshold) << 3
        value |= (gray[base + 5] >= threshold) << 2
        value |= (gray[base + 6] >= threshold) << 1
        value |= gray[base + 7] >= threshold
        packed[out] = value
        out += 1
    return bytes(packed)


def encode_delta(previous: bytes, current: bytes) -> bytes:
    """Encode a 1-bpp frame as skip/literal runs of XOR bytes.

    Short zero runs inside a literal are retained when that costs no more than
    opening a skip and a new literal token.  This keeps the encoder simple and
    deterministic while avoiding the worst token overhead.
    """
    if len(previous) != FRAME_BYTES or len(current) != FRAME_BYTES:
        raise ValueError(f"delta frames must both be exactly {FRAME_BYTES} bytes")
    xor = bytes(a ^ b for a, b in zip(previous, current))
    encoded = bytearray()
    offset = 0

    while offset < FRAME_BYTES:
        if xor[offset] == 0:
            end = offset + 1
            while end < FRAME_BYTES and xor[end] == 0 and end - offset < 128:
                end += 1
            encoded.append(end - offset - 1)
            offset = end
            continue

        end = offset + 1
        while end < FRAME_BYTES and end - offset < 128:
            if xor[end] != 0:
                end += 1
                continue
            zero_end = end + 1
            literal_limit = min(FRAME_BYTES, offset + 128)
            while (
                zero_end < literal_limit
                and xor[zero_end] == 0
                and zero_end - end <= 2
            ):
                zero_end += 1
            zero_length = zero_end - end
            if (
                zero_length <= 2
                and zero_end < literal_limit
                and xor[zero_end] != 0
            ):
                end = zero_end
                continue
            break
        encoded.append(0x80 | (end - offset - 1))
        encoded.extend(xor[offset:end])
        offset = end

    return bytes(encoded)


def decode_delta(previous: bytes, encoded: bytes, allow_padding: bool = False) -> bytes:
    """Decode one delta payload (without its frame type byte).

    Container validation passes ``allow_padding=True`` because each indexed
    record is rounded to a 16-byte PI-DMA span. The decoder consumes tokens only
    until the 2400-byte output is covered, then accepts at most 15 zero bytes.
    """
    if len(previous) != FRAME_BYTES:
        raise StreamError(f"previous frame is {len(previous)} bytes, expected {FRAME_BYTES}")
    result = bytearray(previous)
    source = 0
    target = 0
    while target < FRAME_BYTES:
        if source >= len(encoded):
            raise StreamError("delta frame ended before covering the output frame")
        control = encoded[source]
        source += 1
        length = (control & 0x7F) + 1
        if target + length > FRAME_BYTES:
            raise StreamError("delta token runs past the output frame")
        if control & 0x80:
            if source + length > len(encoded):
                raise StreamError("delta literal is truncated")
            for index in range(length):
                result[target + index] ^= encoded[source + index]
            source += length
        target += length
    if source != len(encoded):
        padding = encoded[source:]
        if not allow_padding or len(padding) >= DMA_ALIGNMENT or any(padding):
            raise StreamError("delta frame contains invalid trailing bytes")
    return bytes(result)


def encode_video(
    source: Path,
    ffmpeg: str,
    destination: Path,
    threshold: int,
    progress: bool,
) -> tuple[list[int], int, int]:
    """Write encoded frame records and return offsets, raw count, delta count."""
    offsets = [0]
    previous: bytes | None = None
    raw_frames = 0
    delta_frames = 0
    started = time.monotonic()

    with destination.open("wb") as output:
        for frame_number, gray in enumerate(iter_gray_frames(source, ffmpeg)):
            current = pack_monochrome(gray, threshold)
            force_raw = frame_number % KEYFRAME_INTERVAL == 0 or previous is None
            delta = b"" if force_raw else encode_delta(previous, current)
            if force_raw or len(delta) >= FRAME_BYTES:
                record = b"\x00" + current
                raw_frames += 1
            else:
                record = b"\x01" + delta
                delta_frames += 1
            padded_size = align_up(len(record))
            output.write(record)
            output.write(bytes(padded_size - len(record)))
            offsets.append(offsets[-1] + padded_size)
            previous = current
            if progress and (frame_number + 1) % 500 == 0:
                elapsed = max(time.monotonic() - started, 0.001)
                print(
                    f"video: {frame_number + 1} frames "
                    f"({(frame_number + 1) / elapsed:.1f} fps, {offsets[-1] / 1048576:.2f} MiB)",
                    flush=True,
                )

    if len(offsets) == 1:
        raise StreamError("ffmpeg produced no video frames")
    if progress:
        print(
            f"video: {len(offsets) - 1} frames, {raw_frames} raw, "
            f"{delta_frames} delta, {offsets[-1] / 1048576:.2f} MiB",
            flush=True,
        )
    return offsets, raw_frames, delta_frames


def ima_encode_nibble(sample: int, predictor: int, index: int) -> tuple[int, int, int]:
    """Encode one PCM sample and return (nibble, new predictor, new index)."""
    step = IMA_STEP_TABLE[index]
    difference = sample - predictor
    nibble = 0
    if difference < 0:
        nibble = 8
        difference = -difference

    reconstructed = step >> 3
    if difference >= step:
        nibble |= 4
        difference -= step
        reconstructed += step
    half = step >> 1
    if difference >= half:
        nibble |= 2
        difference -= half
        reconstructed += half
    quarter = step >> 2
    if difference >= quarter:
        nibble |= 1
        reconstructed += quarter

    if nibble & 8:
        predictor -= reconstructed
    else:
        predictor += reconstructed
    predictor = clamp(predictor, -32768, 32767)
    index = clamp(index + IMA_INDEX_TABLE[nibble & 7], 0, 88)
    return nibble, predictor, index


def ima_decode_nibble(nibble: int, predictor: int, index: int) -> tuple[int, int]:
    """Decode one IMA nibble and return (new predictor, new index)."""
    if not 0 <= nibble <= 15:
        raise ValueError("IMA nibble must be in the range 0..15")
    step = IMA_STEP_TABLE[index]
    reconstructed = step >> 3
    if nibble & 4:
        reconstructed += step
    if nibble & 2:
        reconstructed += step >> 1
    if nibble & 1:
        reconstructed += step >> 2
    predictor = predictor - reconstructed if nibble & 8 else predictor + reconstructed
    predictor = clamp(predictor, -32768, 32767)
    index = clamp(index + IMA_INDEX_TABLE[nibble & 7], 0, 88)
    return predictor, index


def encode_ima_block(samples: Sequence[int], initial_index: int = 0) -> tuple[bytes, int]:
    """Encode exactly 505 PCM samples into one 256-byte seekable IMA block.

    The first sample is the big-endian predictor in the block header.  The
    remaining 504 codes are packed high nibble first, matching the N64 decoder.
    """
    if len(samples) != AUDIO_BLOCK_SAMPLES:
        raise ValueError(f"IMA block requires {AUDIO_BLOCK_SAMPLES} samples")
    if not 0 <= initial_index <= 88:
        raise ValueError("IMA initial index must be in the range 0..88")
    predictor = clamp(int(samples[0]), -32768, 32767)
    index = initial_index
    output = bytearray(struct.pack(">hBB", predictor, index, 0))
    high_nibble: int | None = None
    for sample in samples[1:]:
        nibble, predictor, index = ima_encode_nibble(int(sample), predictor, index)
        if high_nibble is None:
            high_nibble = nibble
        else:
            output.append((high_nibble << 4) | nibble)
            high_nibble = None
    if high_nibble is not None:  # 504 codes should always make complete bytes.
        output.append(high_nibble << 4)
    if len(output) != AUDIO_BLOCK_BYTES:
        raise AssertionError(f"internal error: IMA block is {len(output)} bytes")
    return bytes(output), index


def decode_ima_block(block: bytes) -> list[int]:
    """Decode a block for validation/tests, using high-nibble-first order."""
    if len(block) != AUDIO_BLOCK_BYTES:
        raise StreamError(f"IMA block is {len(block)} bytes, expected {AUDIO_BLOCK_BYTES}")
    predictor, index, reserved = struct.unpack_from(">hBB", block)
    if index > 88:
        raise StreamError(f"IMA block has invalid step index {index}")
    if reserved != 0:
        raise StreamError(f"IMA block has nonzero reserved byte {reserved}")
    samples = [predictor]
    for packed in block[4:]:
        for nibble in (packed >> 4, packed & 0x0F):
            predictor, index = ima_decode_nibble(nibble, predictor, index)
            samples.append(predictor)
    if len(samples) != AUDIO_BLOCK_SAMPLES:
        raise AssertionError("internal error: decoded IMA block sample count is wrong")
    return samples


def encode_audio(
    source: Path,
    ffmpeg: str,
    destination: Path,
    progress: bool,
) -> tuple[int, int]:
    """Extract mono 16 kHz PCM from ffmpeg and encode fixed-size IMA blocks."""
    command = (
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-i",
        str(source),
        "-map",
        "0:a:0",
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(AUDIO_SAMPLE_RATE),
        "-f",
        "s16le",
        "-acodec",
        "pcm_s16le",
        "pipe:1",
    )
    process = _start_ffmpeg(command)
    assert process.stdout is not None
    sample_count = 0
    block_count = 0
    step_index = 0
    last_sample = 0
    bytes_per_block = AUDIO_BLOCK_SAMPLES * 2

    try:
        with destination.open("wb") as output:
            while True:
                pcm = read_record(process.stdout, bytes_per_block)
                if not pcm:
                    break
                if len(pcm) & 1:
                    process.kill()
                    process.wait()
                    raise StreamError("ffmpeg returned an odd number of PCM bytes")
                actual_samples = len(pcm) // 2
                samples = list(struct.unpack(f"<{actual_samples}h", pcm))
                sample_count += actual_samples
                if samples:
                    last_sample = samples[-1]
                if actual_samples < AUDIO_BLOCK_SAMPLES:
                    samples.extend([last_sample] * (AUDIO_BLOCK_SAMPLES - actual_samples))
                block, step_index = encode_ima_block(samples, step_index)
                output.write(block)
                block_count += 1
                if progress and block_count % 1000 == 0:
                    print(
                        f"audio: {sample_count / AUDIO_SAMPLE_RATE:.1f} s, "
                        f"{block_count * AUDIO_BLOCK_BYTES / 1048576:.2f} MiB",
                        flush=True,
                    )
    finally:
        process.stdout.close()
    _finish_ffmpeg(process, "audio")

    if sample_count == 0:
        raise StreamError("ffmpeg produced no audio samples")
    if progress:
        print(
            f"audio: {sample_count} samples ({sample_count / AUDIO_SAMPLE_RATE:.3f} s), "
            f"{block_count} blocks, {block_count * AUDIO_BLOCK_BYTES / 1048576:.2f} MiB",
            flush=True,
        )
    return sample_count, block_count


def make_header(
    frame_count: int,
    video_size: int,
    audio_size: int,
    audio_sample_count: int,
) -> bytes:
    index_offset = HEADER_SIZE
    video_offset = align_up(index_offset + (frame_count + 1) * 4)
    audio_offset = video_offset + video_size
    return HEADER.pack(
        MAGIC,
        VERSION,
        HEADER_SIZE,
        WIDTH,
        HEIGHT,
        FPS_NUM,
        FPS_DEN,
        frame_count,
        KEYFRAME_INTERVAL,
        index_offset,
        video_offset,
        video_size,
        audio_offset,
        audio_size,
        AUDIO_SAMPLE_RATE,
        audio_sample_count,
        AUDIO_BLOCK_SAMPLES,
        AUDIO_BLOCK_BYTES,
        FLAGS,
    )


def copy_file(source: Path, destination: BinaryIO, chunk_size: int = 1024 * 1024) -> None:
    with source.open("rb") as input_file:
        shutil.copyfileobj(input_file, destination, chunk_size)


def build_stream(
    source: Path,
    output: Path,
    ffmpeg: str,
    threshold: int = 128,
    progress: bool = True,
) -> BuildStats:
    """Build an atomic, deterministic BAV1 file from an input media file."""
    source = source.expanduser().resolve()
    output = output.expanduser().resolve()
    if not source.is_file():
        raise StreamError(f"input video does not exist: {source}")
    output.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix=".badapple-build-", dir=output.parent) as temp_name:
        temp_dir = Path(temp_name)
        video_path = temp_dir / "video.bin"
        audio_path = temp_dir / "audio.bin"
        assembled_path = temp_dir / "bad_apple.bav"

        offsets, raw_frames, delta_frames = encode_video(
            source, ffmpeg, video_path, threshold, progress
        )
        sample_count, audio_blocks = encode_audio(source, ffmpeg, audio_path, progress)
        frame_count = len(offsets) - 1
        video_size = offsets[-1]
        audio_size = audio_blocks * AUDIO_BLOCK_BYTES
        header = make_header(frame_count, video_size, audio_size, sample_count)

        with assembled_path.open("wb") as assembled:
            assembled.write(header)
            assembled.write(struct.pack(f">{len(offsets)}I", *offsets))
            assembled.write(bytes(align_up(HEADER_SIZE + len(offsets) * 4) - assembled.tell()))
            copy_file(video_path, assembled)
            copy_file(audio_path, assembled)
            assembled.flush()
            os.fsync(assembled.fileno())

        os.replace(assembled_path, output)

    stats = BuildStats(
        frame_count=frame_count,
        raw_frames=raw_frames,
        delta_frames=delta_frames,
        raw_video_bytes=frame_count * FRAME_BYTES,
        encoded_video_bytes=video_size,
        audio_sample_count=sample_count,
        audio_blocks=audio_blocks,
        audio_bytes=audio_size,
        output_bytes=output.stat().st_size,
    )
    if progress:
        ratio = video_size / max(stats.raw_video_bytes, 1)
        print(
            f"wrote {output} ({stats.output_bytes / 1048576:.2f} MiB); "
            f"video is {ratio:.1%} of raw 1-bpp",
            flush=True,
        )
    return stats


def validate_stream(path: Path, deep: bool = True) -> StreamHeader:
    """Validate offsets, every frame record, and every IMA block."""
    path = path.expanduser().resolve()
    try:
        file_size = path.stat().st_size
    except OSError as exc:
        raise StreamError(f"cannot stat stream {path}: {exc}") from exc

    with path.open("rb") as stream:
        header = StreamHeader.unpack(stream.read(HEADER_SIZE))
        expected_values = (
            ("magic", header.magic, MAGIC),
            ("version", header.version, VERSION),
            ("header_size", header.header_size, HEADER_SIZE),
            ("width", header.width, WIDTH),
            ("height", header.height, HEIGHT),
            ("fps_num", header.fps_num, FPS_NUM),
            ("fps_den", header.fps_den, FPS_DEN),
            ("keyframe_interval", header.keyframe_interval, KEYFRAME_INTERVAL),
            ("audio_sample_rate", header.audio_sample_rate, AUDIO_SAMPLE_RATE),
            ("audio_block_samples", header.audio_block_samples, AUDIO_BLOCK_SAMPLES),
            ("audio_block_bytes", header.audio_block_bytes, AUDIO_BLOCK_BYTES),
            ("flags", header.flags, FLAGS),
        )
        for name, actual, expected in expected_values:
            if actual != expected:
                raise StreamError(f"invalid {name}: {actual!r}, expected {expected!r}")
        if header.frame_count == 0:
            raise StreamError("stream has no video frames")
        if header.audio_sample_count == 0:
            raise StreamError("stream has no audio samples")

        index_end = HEADER_SIZE + (header.frame_count + 1) * 4
        expected_video_offset = align_up(index_end)
        if header.frame_index_offset != HEADER_SIZE:
            raise StreamError("frame index does not immediately follow the header")
        if header.video_data_offset != expected_video_offset:
            raise StreamError("video data does not follow the aligned frame index")
        if header.video_data_offset % DMA_ALIGNMENT:
            raise StreamError("video data offset is not 16-byte aligned")
        if header.video_data_size % DMA_ALIGNMENT:
            raise StreamError("video data size is not 16-byte aligned")
        if header.audio_data_offset != header.video_data_offset + header.video_data_size:
            raise StreamError("audio data does not immediately follow video data")
        if header.audio_data_offset % DMA_ALIGNMENT:
            raise StreamError("audio data offset is not 16-byte aligned")
        if file_size != header.audio_data_offset + header.audio_data_size:
            raise StreamError(
                f"file length is {file_size}, header describes "
                f"{header.audio_data_offset + header.audio_data_size} bytes"
            )
        expected_blocks = (
            header.audio_sample_count + AUDIO_BLOCK_SAMPLES - 1
        ) // AUDIO_BLOCK_SAMPLES
        if header.audio_data_size != expected_blocks * AUDIO_BLOCK_BYTES:
            raise StreamError("audio size does not match sample count and fixed block size")

        stream.seek(header.frame_index_offset)
        index_data = stream.read((header.frame_count + 1) * 4)
        if len(index_data) != (header.frame_count + 1) * 4:
            raise StreamError("truncated frame index")
        offsets = struct.unpack(f">{header.frame_count + 1}I", index_data)
        if offsets[0] != 0 or offsets[-1] != header.video_data_size:
            raise StreamError("frame index endpoints do not match video data")
        if any(left >= right for left, right in zip(offsets, offsets[1:])):
            raise StreamError("frame offsets are not strictly increasing")
        if any(offset % DMA_ALIGNMENT for offset in offsets):
            raise StreamError("one or more frame offsets are not 16-byte aligned")
        stream.seek(index_end)
        index_padding = stream.read(header.video_data_offset - index_end)
        if any(index_padding):
            raise StreamError("frame-index alignment padding is not zero")

        if deep:
            previous: bytes | None = None
            for frame_number, (start, end) in enumerate(zip(offsets, offsets[1:])):
                stream.seek(header.video_data_offset + start)
                record = stream.read(end - start)
                if len(record) != end - start:
                    raise StreamError(f"frame {frame_number} is truncated")
                if record[0] == 0:
                    if len(record) < FRAME_BYTES + 1:
                        raise StreamError(
                            f"raw frame {frame_number} is {len(record)} bytes, "
                            f"expected at least {FRAME_BYTES + 1}"
                        )
                    padding = record[FRAME_BYTES + 1:]
                    if len(padding) >= DMA_ALIGNMENT or any(padding):
                        raise StreamError(f"raw frame {frame_number} has invalid padding")
                    current = record[1:FRAME_BYTES + 1]
                elif record[0] == 1:
                    if previous is None:
                        raise StreamError("first video frame is a delta")
                    try:
                        current = decode_delta(previous, record[1:], allow_padding=True)
                    except StreamError as exc:
                        raise StreamError(f"invalid delta frame {frame_number}: {exc}") from exc
                else:
                    raise StreamError(f"frame {frame_number} has unknown type {record[0]}")
                if frame_number % KEYFRAME_INTERVAL == 0 and record[0] != 0:
                    raise StreamError(f"required keyframe {frame_number} is not raw")
                previous = current

            stream.seek(header.audio_data_offset)
            for block_number in range(expected_blocks):
                block = stream.read(AUDIO_BLOCK_BYTES)
                try:
                    decode_ima_block(block)
                except StreamError as exc:
                    raise StreamError(f"invalid audio block {block_number}: {exc}") from exc
            if stream.read(1):
                raise StreamError("stream contains data after its audio blocks")

    return header


def format_validation(path: Path, header: StreamHeader) -> str:
    duration = header.audio_sample_count / header.audio_sample_rate
    return (
        f"validated {path}: {header.frame_count} frames, {duration:.3f} s audio, "
        f"{header.video_data_size / 1048576:.2f} MiB video, "
        f"{header.audio_data_size / 1048576:.2f} MiB audio"
    )


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build or validate the compact BAV1 stream used by the OoT ROM hack."
    )
    parser.add_argument("--input", type=Path, default=DEFAULT_SOURCE, help="source MP4")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="output .bav")
    parser.add_argument("--ffmpeg", help="path to a working ffmpeg executable")
    parser.add_argument(
        "--threshold",
        type=int,
        default=128,
        metavar="0..255",
        help="grayscale value considered white (default: 128)",
    )
    parser.add_argument(
        "--validate",
        action="store_true",
        help="deeply validate the completed output after building",
    )
    parser.add_argument(
        "--validate-only",
        type=Path,
        metavar="FILE",
        help="validate an existing BAV1 stream without running ffmpeg",
    )
    parser.add_argument("--quiet", action="store_true", help="suppress conversion progress")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.validate_only is not None:
            header = validate_stream(args.validate_only, deep=True)
            print(format_validation(args.validate_only, header))
            return 0
        if not 0 <= args.threshold <= 255:
            raise StreamError("--threshold must be in the range 0..255")
        ffmpeg = find_ffmpeg(args.ffmpeg)
        build_stream(args.input, args.output, ffmpeg, args.threshold, not args.quiet)
        if args.validate:
            header = validate_stream(args.output, deep=True)
            print(format_validation(args.output, header))
        return 0
    except (OSError, StreamError, ValueError, struct.error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
