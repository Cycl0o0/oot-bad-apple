#!/usr/bin/env python3
"""Dependency-free BPS1 patch creation, application, and verification.

The creator is tuned for ROM hacks: unchanged data at the same offset becomes
SourceRead actions, while a compact sparse index finds long blocks that moved
to a different offset and emits SourceCopy actions.  TargetRead is used only
for genuinely new bytes.  The reader accepts all four BPS action types,
including overlapping TargetCopy actions.
"""

from __future__ import annotations

import argparse
import os
import struct
import sys
import tempfile
import zlib
from array import array
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


MAGIC = b"BPS1"
SOURCE_READ = 0
TARGET_READ = 1
SOURCE_COPY = 2
TARGET_COPY = 3
ACTION_NAMES = ("SourceRead", "TargetRead", "SourceCopy", "TargetCopy")

ANCHOR_BYTES = 8
DEFAULT_INDEX_STRIDE = 16
DEFAULT_MIN_MATCH = 16
MAX_U64 = (1 << 64) - 1


class BpsError(RuntimeError):
    """A malformed patch, incompatible source, or invalid command input."""


@dataclass(frozen=True)
class PatchInfo:
    source_size: int
    target_size: int
    metadata: bytes
    action_counts: tuple[int, int, int, int]
    source_crc32: int
    target_crc32: int
    patch_crc32: int


@dataclass(frozen=True)
class CreateStats:
    patch_size: int
    action_counts: tuple[int, int, int, int]


def encode_number(value: int) -> bytes:
    """Encode an unsigned integer using the BPS variable-length format."""
    if not 0 <= value <= MAX_U64:
        raise ValueError("BPS numbers must be unsigned 64-bit integers")
    encoded = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value == 0:
            encoded.append(byte | 0x80)
            return bytes(encoded)
        encoded.append(byte)
        value -= 1


def decode_number(data: bytes | bytearray | memoryview, offset: int, limit: int | None = None) -> tuple[int, int]:
    """Decode one BPS variable-length integer and return (value, next offset)."""
    if limit is None:
        limit = len(data)
    value = 0
    shift = 1
    for _ in range(10):
        if offset >= limit:
            raise BpsError("truncated BPS variable-length integer")
        byte = data[offset]
        offset += 1
        value += (byte & 0x7F) * shift
        if value > MAX_U64:
            raise BpsError("BPS variable-length integer exceeds 64 bits")
        if byte & 0x80:
            return value, offset
        shift <<= 7
        value += shift
        if value > MAX_U64:
            raise BpsError("BPS variable-length integer exceeds 64 bits")
    raise BpsError("BPS variable-length integer is too long")


def encode_signed(value: int) -> bytes:
    """Encode a signed relative offset as the unsigned representation BPS uses."""
    magnitude = -value if value < 0 else value
    encoded = (magnitude << 1) | int(value < 0)
    return encode_number(encoded)


def decode_signed(data: bytes | bytearray | memoryview, offset: int, limit: int | None = None) -> tuple[int, int]:
    encoded, offset = decode_number(data, offset, limit)
    magnitude = encoded >> 1
    return (-magnitude if encoded & 1 else magnitude), offset


def _crc32(data: bytes | bytearray | memoryview) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def _append_action(output: bytearray, mode: int, length: int) -> None:
    if mode not in range(4) or length <= 0:
        raise ValueError("invalid BPS action")
    output.extend(encode_number(((length - 1) << 2) | mode))


def _common_prefix(first: bytes, first_pos: int, second: bytes, second_pos: int) -> int:
    """Find a common-prefix length with large comparisons performed in C."""
    limit = min(len(first) - first_pos, len(second) - second_pos)
    matched = 0
    block = 64 * 1024
    while matched + block <= limit:
        if first[first_pos + matched:first_pos + matched + block] != second[
            second_pos + matched:second_pos + matched + block
        ]:
            break
        matched += block

    remaining = min(block, limit - matched)
    if remaining == 0:
        return matched
    if first[first_pos + matched:first_pos + matched + remaining] == second[
        second_pos + matched:second_pos + matched + remaining
    ]:
        return matched + remaining

    low = 0
    high = remaining
    while low < high:
        middle = (low + high + 1) // 2
        if first[first_pos + matched:first_pos + matched + middle] == second[
            second_pos + matched:second_pos + matched + middle
        ]:
            low = middle
        else:
            high = middle - 1
    return matched + low


def _mix_u64(value: int) -> int:
    """MurmurHash3's 64-bit finalizer, used only to place exact anchor keys."""
    value ^= value >> 33
    value = (value * 0xFF51AFD7ED558CCD) & MAX_U64
    value ^= value >> 33
    value = (value * 0xC4CEB9FE1A85EC53) & MAX_U64
    return value ^ (value >> 33)


class _SourceIndex:
    """Memory-bounded open-addressed index of sparse 8-byte source anchors."""

    def __init__(self, source: bytes, stride: int) -> None:
        if stride <= 0:
            raise ValueError("index stride must be positive")
        if len(source) > 0xFFFFFFFE:
            raise BpsError("source is too large for the in-memory patch creator")
        self.source = source
        self.stride = stride
        if len(source) < ANCHOR_BYTES:
            self.mask = 0
            self.keys = array("Q")
            self.first = array("I")
            self.last = array("I")
            return

        final_position = len(source) - ANCHOR_BYTES
        sample_count = (final_position // stride) + 1
        if final_position % stride:
            sample_count += 1
        capacity = 2
        while capacity < sample_count * 2:
            capacity <<= 1
        self.mask = capacity - 1
        self.keys = array("Q", [0]) * capacity
        self.first = array("I", [0]) * capacity
        self.last = array("I", [0]) * capacity

        for position in range(0, final_position + 1, stride):
            self._insert(position)
        if final_position % stride:
            self._insert(final_position)

    def _insert(self, position: int) -> None:
        key = struct.unpack_from(">Q", self.source, position)[0]
        slot = _mix_u64(key) & self.mask
        while self.first[slot]:
            if self.keys[slot] == key:
                stored = position + 1
                if self.first[slot] != stored:
                    self.last[slot] = stored
                return
            slot = (slot + 1) & self.mask
        self.keys[slot] = key
        self.first[slot] = position + 1

    def candidates(self, target: bytes, position: int) -> tuple[int, ...]:
        if not self.first or position + ANCHOR_BYTES > len(target):
            return ()
        key = struct.unpack_from(">Q", target, position)[0]
        slot = _mix_u64(key) & self.mask
        while self.first[slot]:
            if self.keys[slot] == key:
                first = self.first[slot] - 1
                if self.last[slot]:
                    return first, self.last[slot] - 1
                return (first,)
            slot = (slot + 1) & self.mask
        return ()


def _action_size(mode: int, length: int, relative_delta: int | None = None) -> int:
    size = len(encode_number(((length - 1) << 2) | mode))
    if relative_delta is not None:
        size += len(encode_signed(relative_delta))
    return size


def create_patch(
    source: bytes,
    target: bytes,
    metadata: bytes = b"",
    *,
    index_stride: int = DEFAULT_INDEX_STRIDE,
    min_match: int = DEFAULT_MIN_MATCH,
) -> tuple[bytes, CreateStats]:
    """Create a BPS1 patch and return it with action statistics."""
    if not isinstance(metadata, bytes):
        raise TypeError("metadata must be bytes")
    if min_match < ANCHOR_BYTES:
        raise ValueError(f"minimum match must be at least {ANCHOR_BYTES}")

    patch = bytearray(MAGIC)
    patch.extend(encode_number(len(source)))
    patch.extend(encode_number(len(target)))
    patch.extend(encode_number(len(metadata)))
    patch.extend(metadata)

    source_index = _SourceIndex(source, index_stride)
    action_counts = [0, 0, 0, 0]
    source_relative = 0
    target_pos = 0
    literal_start = 0

    def flush_literals(end: int) -> None:
        nonlocal literal_start
        if end > literal_start:
            _append_action(patch, TARGET_READ, end - literal_start)
            patch.extend(target[literal_start:end])
            action_counts[TARGET_READ] += 1
        literal_start = end

    while target_pos < len(target):
        best_mode = -1
        best_length = 0
        best_source = 0
        best_saving = 0

        # Same-offset data needs no relative-offset operand, so even fairly
        # short SourceRead spans are worthwhile.
        same_limit = min(len(source), len(target))
        if target_pos < same_limit:
            probe = min(4, same_limit - target_pos)
            if probe and source[target_pos:target_pos + probe] == target[target_pos:target_pos + probe]:
                same_length = _common_prefix(source, target_pos, target, target_pos)
                if same_length >= 4 or target_pos + same_length == len(target):
                    saving = same_length - _action_size(SOURCE_READ, same_length)
                    if saving > best_saving:
                        best_mode = SOURCE_READ
                        best_length = same_length
                        best_saving = saving

        # Sparse indexing still finds a moved run within at most stride-1
        # literal bytes, without allocating a Python dictionary per ROM byte.
        for source_pos in source_index.candidates(target, target_pos):
            length = _common_prefix(source, source_pos, target, target_pos)
            if length < min_match:
                continue
            delta = source_pos - source_relative
            saving = length - _action_size(SOURCE_COPY, length, delta)
            if saving > best_saving:
                best_mode = SOURCE_COPY
                best_length = length
                best_source = source_pos
                best_saving = saving

        if best_mode < 0:
            target_pos += 1
            continue

        flush_literals(target_pos)
        _append_action(patch, best_mode, best_length)
        if best_mode == SOURCE_COPY:
            patch.extend(encode_signed(best_source - source_relative))
            source_relative = best_source + best_length
        action_counts[best_mode] += 1
        target_pos += best_length
        literal_start = target_pos

    flush_literals(len(target))
    patch.extend(struct.pack("<I", _crc32(source)))
    patch.extend(struct.pack("<I", _crc32(target)))
    patch.extend(struct.pack("<I", _crc32(patch)))
    result = bytes(patch)
    return result, CreateStats(len(result), tuple(action_counts))


def _read_header(patch: bytes) -> tuple[int, int, bytes, int, int]:
    if len(patch) < len(MAGIC) + 3 + 12 or patch[:4] != MAGIC:
        raise BpsError("not a BPS1 patch")
    payload_end = len(patch) - 12
    offset = len(MAGIC)
    source_size, offset = decode_number(patch, offset, payload_end)
    target_size, offset = decode_number(patch, offset, payload_end)
    metadata_size, offset = decode_number(patch, offset, payload_end)
    metadata_end = offset + metadata_size
    if metadata_end > payload_end:
        raise BpsError("metadata extends beyond the action stream")
    return source_size, target_size, patch[offset:metadata_end], metadata_end, payload_end


def inspect_patch(patch: bytes) -> PatchInfo:
    """Validate patch structure/checksum and return its header/action summary."""
    if len(patch) < len(MAGIC) + 3 + 12 or patch[:4] != MAGIC:
        raise BpsError("not a BPS1 patch")
    stored_patch_crc = struct.unpack_from("<I", patch, len(patch) - 4)[0]
    if _crc32(patch[:-4]) != stored_patch_crc:
        raise BpsError("patch CRC32 mismatch")

    source_size, target_size, metadata, offset, payload_end = _read_header(patch)
    output_pos = 0
    source_relative = 0
    target_relative = 0
    action_counts = [0, 0, 0, 0]

    while output_pos < target_size:
        action, offset = decode_number(patch, offset, payload_end)
        mode = action & 3
        length = (action >> 2) + 1
        if length > target_size - output_pos:
            raise BpsError("action writes beyond the declared target size")
        if mode == SOURCE_READ:
            if output_pos + length > source_size:
                raise BpsError("SourceRead extends beyond the source")
        elif mode == TARGET_READ:
            if offset + length > payload_end:
                raise BpsError("TargetRead literal is truncated")
            offset += length
        elif mode == SOURCE_COPY:
            delta, offset = decode_signed(patch, offset, payload_end)
            source_relative += delta
            if source_relative < 0 or source_relative + length > source_size:
                raise BpsError("SourceCopy extends beyond the source")
            source_relative += length
        else:
            delta, offset = decode_signed(patch, offset, payload_end)
            target_relative += delta
            if target_relative < 0 or target_relative >= output_pos:
                raise BpsError("TargetCopy references data not yet produced")
            target_relative += length
        action_counts[mode] += 1
        output_pos += length

    if offset != payload_end:
        raise BpsError("unexpected bytes after the BPS action stream")
    source_crc, target_crc, patch_crc = struct.unpack_from("<III", patch, payload_end)
    return PatchInfo(
        source_size,
        target_size,
        metadata,
        tuple(action_counts),
        source_crc,
        target_crc,
        patch_crc,
    )


def apply_patch(source: bytes, patch: bytes) -> bytes:
    """Apply a BPS1 patch, validating source, target, and patch CRC32 values."""
    info = inspect_patch(patch)
    if len(source) != info.source_size:
        raise BpsError(f"source size is {len(source)}, patch requires {info.source_size}")
    if _crc32(source) != info.source_crc32:
        raise BpsError("source CRC32 mismatch (wrong base ROM)")

    _, target_size, _, offset, payload_end = _read_header(patch)
    output = bytearray()
    source_relative = 0
    target_relative = 0

    while len(output) < target_size:
        action, offset = decode_number(patch, offset, payload_end)
        mode = action & 3
        length = (action >> 2) + 1
        if mode == SOURCE_READ:
            start = len(output)
            output.extend(source[start:start + length])
        elif mode == TARGET_READ:
            output.extend(patch[offset:offset + length])
            offset += length
        elif mode == SOURCE_COPY:
            delta, offset = decode_signed(patch, offset, payload_end)
            source_relative += delta
            output.extend(source[source_relative:source_relative + length])
            source_relative += length
        else:
            delta, offset = decode_signed(patch, offset, payload_end)
            target_relative += delta
            for _ in range(length):
                output.append(output[target_relative])
                target_relative += 1

    result = bytes(output)
    if _crc32(result) != info.target_crc32:
        raise BpsError("target CRC32 mismatch after applying patch")
    return result


def _write_atomic(path: Path, data: bytes) -> None:
    # Keep the final path itself unresolved: replacing an output symlink is
    # safer than following it and silently overwriting the file it points to.
    path = Path(os.path.abspath(os.fspath(path.expanduser())))
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(prefix=f".{path.name}.", dir=path.parent, delete=False) as output:
            temporary_name = output.name
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary_name, path)
    finally:
        if temporary_name is not None:
            try:
                os.unlink(temporary_name)
            except FileNotFoundError:
                pass


def _format_actions(counts: tuple[int, int, int, int]) -> str:
    return ", ".join(f"{name}={count}" for name, count in zip(ACTION_NAMES, counts))


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create, apply, and verify checksum-safe BPS1 patches.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    create = subparsers.add_parser("create", help="create a patch from SOURCE and TARGET")
    create.add_argument("source", type=Path)
    create.add_argument("target", type=Path)
    create.add_argument("patch", type=Path)
    create.add_argument("--metadata", default="", help="UTF-8 patch metadata")
    create.add_argument("--index-stride", type=int, default=DEFAULT_INDEX_STRIDE)
    create.add_argument("--min-match", type=int, default=DEFAULT_MIN_MATCH)
    create.add_argument("--no-verify", action="store_true", help="skip the post-write round-trip check")

    apply = subparsers.add_parser("apply", help="apply PATCH to SOURCE and write TARGET")
    apply.add_argument("source", type=Path)
    apply.add_argument("patch", type=Path)
    apply.add_argument("target", type=Path)

    verify = subparsers.add_parser("verify", help="verify PATCH against SOURCE and optionally TARGET")
    verify.add_argument("source", type=Path)
    verify.add_argument("patch", type=Path)
    verify.add_argument("target", type=Path, nargs="?")

    info = subparsers.add_parser("info", help="validate and summarize a patch without its source")
    info.add_argument("patch", type=Path)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        if args.command == "create":
            source = args.source.read_bytes()
            target = args.target.read_bytes()
            patch, stats = create_patch(
                source,
                target,
                args.metadata.encode("utf-8"),
                index_stride=args.index_stride,
                min_match=args.min_match,
            )
            _write_atomic(args.patch, patch)
            if not args.no_verify and apply_patch(source, patch) != target:
                raise BpsError("internal round-trip verification failed")
            print(
                f"wrote {args.patch} ({stats.patch_size} bytes; "
                f"{_format_actions(stats.action_counts)})"
            )
        elif args.command == "apply":
            target = apply_patch(args.source.read_bytes(), args.patch.read_bytes())
            _write_atomic(args.target, target)
            print(f"wrote {args.target} ({len(target)} bytes, CRC32 {_crc32(target):08x})")
        elif args.command == "verify":
            target = apply_patch(args.source.read_bytes(), args.patch.read_bytes())
            if args.target is not None and target != args.target.read_bytes():
                raise BpsError("verified patch output differs from the supplied target")
            print(f"verified target ({len(target)} bytes, CRC32 {_crc32(target):08x})")
        else:
            patch = args.patch.read_bytes()
            info = inspect_patch(patch)
            metadata = info.metadata.decode("utf-8", errors="replace")
            print(f"source: {info.source_size} bytes, CRC32 {info.source_crc32:08x}")
            print(f"target: {info.target_size} bytes, CRC32 {info.target_crc32:08x}")
            print(f"actions: {_format_actions(info.action_counts)}")
            if metadata:
                print(f"metadata: {metadata}")
        return 0
    except (BpsError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
