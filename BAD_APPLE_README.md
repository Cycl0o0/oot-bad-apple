# Ocarina of Time: Bad Apple player

This project builds a real PAL Nintendo 64 ROM hack that boots directly into a
custom blank Bad Apple theater. Adult Link remains playable with the normal
camera, HUD, buttons, and pause interface while the converted video plays. Its
mono soundtrack is mixed into the game audio, and an audio master clock keeps
video synchronized at PAL timing. Playback loops at the end.

## Required local files

Only this exact clean base ROM is supported:

- Game: *The Legend of Zelda: Ocarina of Time* (Europe) (En,Fr,De) (Rev 1)
- Format: big-endian `.z64`
- MD5: `d714580dd74c2c033f5e1b6dc0aeac77`
- Current local path:
  `/Users/cyclolysis/Downloads/09_Jeux_Emulation/2026/Legend of Zelda, The - Ocarina of Time (Europe) (En,Fr,De) (Rev 1).z64`

The converter's default source video is:

`/Users/cyclolysis/Downloads/badapple.mp4`

From the repository root, verify and link the base ROM on macOS:

```sh
BASE_ROM='/Users/cyclolysis/Downloads/09_Jeux_Emulation/2026/Legend of Zelda, The - Ocarina of Time (Europe) (En,Fr,De) (Rev 1).z64'
md5 -q "$BASE_ROM"
mkdir -p baseroms/pal-1.1
ln -sf "$BASE_ROM" baseroms/pal-1.1/baserom.z64
```

Do not continue if the MD5 output differs. A byte-swapped `.n64`/`.v64` dump
is not interchangeable with the required `.z64` file.

## Direct-boot theater

Power-on runs one black initialization frame through OoT's normal Console Logo
state. This preserves the retail SRAM initialization and CIC 6105 audio-enable
path without making the user wait at the visible Nintendo logo. The title
screen and file selector are then bypassed, and the theater loads immediately.

The theater replaces the retail Hyrule Cutscene Map with custom scene and room
data. It contains centered adult Link, a normal gameplay camera, a large
invisible floor, and invisible boundary walls. It intentionally has no room
art, other actors, room object list, skybox, or background music, leaving a
clean stage for the movie and its soundtrack. Normal gameplay HUD elements and
buttons are enabled.

This is an ephemeral session marked internally with `fileNum = 0xFF`; it does
not load, create, or overwrite any of the three real OoT save slots. A guard
also prevents the pause menu's Save action from writing to SRAM. The UI may
acknowledge Save, but theater state always resets to its preset on ROM reboot.

## Convert the video

The dependency-free Python converter streams decoded frames and audio from
ffmpeg; it does not create a huge directory of raw frames. Its defaults produce
160x120, 20 fps, 1-bit delta video and mono 16 kHz IMA ADPCM audio:

```sh
python3 tools/bad_apple/build_stream.py --validate
```

The explicit equivalent is:

```sh
python3 tools/bad_apple/build_stream.py \
  --input /Users/cyclolysis/Downloads/badapple.mp4 \
  --output assets/bad_apple/bad_apple.bav \
  --ffmpeg /opt/homebrew/Cellar/ffmpeg/8.1.1/bin/ffmpeg \
  --validate
```

To check an already generated stream without rerunning ffmpeg:

```sh
python3 tools/bad_apple/build_stream.py \
  --validate-only assets/bad_apple/bad_apple.bav
```

## Set up and build

This tree uses GNU Make (`gmake`) and the OoT decompilation toolchain. Shell
compiler flags intended for Apple Clang can leak into the historical IDO MIPS
compiler and break it (for example, `-mcpu=apple-m1`). Unset all four common
flag variables for setup and every build. The Homebrew curl path also avoids a
macOS certificate-chain failure seen with the system curl configuration.

First-time setup:

```sh
env -u CFLAGS -u CXXFLAGS -u CPPFLAGS -u LDFLAGS \
  PATH="/opt/homebrew/opt/curl/bin:$PATH" \
  gmake setup VERSION=pal-1.1 -j8
```

Build the modded, compressed ROM:

```sh
env -u CFLAGS -u CXXFLAGS -u CPPFLAGS -u LDFLAGS \
  PATH="/opt/homebrew/opt/curl/bin:$PATH" \
  gmake compress VERSION=pal-1.1 NON_MATCHING=1 COMPARE=0 -j8
```

`NON_MATCHING=1` enables code changes, and `COMPARE=0` disables the expected
clean-ROM checksum comparison. The important generated files are:

- `assets/bad_apple/bad_apple.bav` — converted, validated media stream.
- `build/pal-1.1/oot-pal-1.1.z64` — uncompressed development ROM.
- `build/pal-1.1/oot-pal-1.1-compressed.z64` — final ROM for an emulator or
  compatible flash cartridge.
- `build/pal-1.1/oot-pal-1.1.elf` and `.map` — debugging/link information.

## Controls and display modes

Hold `L`, then tap the second button:

| Control | Action |
| --- | --- |
| `L + R` | Pause or resume Bad Apple playback |
| `L + A` | Cycle Playable, PIP, and Full modes |
| `L + B` | Hide or show the video while gameplay continues |
| `L + C-Left` | Seek backward 10 seconds |
| `L + C-Right` | Seek forward 10 seconds |
| `L + C-Down` | Restart from the beginning |
| `L + C-Up` | Hide or show the Bad Apple status/control UI |
| `L + Z` | Invert black and white |

The modes are:

- **Playable** draws the video as the blank theater's backdrop. Link remains
  visible and controllable in front, with the native HUD and menus on top.
- **PIP** places a 120x90 video window in the upper-right corner.
- **Full** fills the screen with video, then lets OoT draw its native HUD,
  messages, pause interface, and other overlay elements over it.

Opening the pause screen pauses Bad Apple audio and its master clock. The
optional Bad Apple UI shows play state, display mode, elapsed/total time,
buffering state, a progress bar, and the control reminder. It starts hidden so
the native OoT HUD is unobstructed; press `L + C-Up` to reveal it.

## Create or apply a BPS release patch

The included `bps.py` uses the standard BPS1 format and validates the source,
target, and patch CRC32 values. Its creator uses SourceRead and indexed
SourceCopy actions so unchanged or merely moved ROM data is not stored again.

Create and immediately round-trip verify a patch against the clean base ROM:

```sh
python3 tools/bad_apple/bps.py create \
  baseroms/pal-1.1/baserom.z64 \
  build/pal-1.1/oot-pal-1.1-compressed.z64 \
  build/pal-1.1/oot-bad-apple-pal-1.1.bps \
  --metadata 'OoT Bad Apple - PAL Europe Rev 1'

python3 tools/bad_apple/bps.py verify \
  baseroms/pal-1.1/baserom.z64 \
  build/pal-1.1/oot-bad-apple-pal-1.1.bps \
  build/pal-1.1/oot-pal-1.1-compressed.z64
```

Apply that patch elsewhere using another verified clean base ROM:

```sh
python3 tools/bad_apple/bps.py apply \
  /path/to/clean-pal-rev1.z64 \
  /path/to/oot-bad-apple-pal-1.1.bps \
  /path/to/oot-bad-apple-pal-1.1.z64
```

Run the patcher unit tests with:

```sh
python3 -m unittest tools.bad_apple.test_bps -v
```

## Release checksums

The `v1.0.0-pal11-bad-apple` release was produced from the final tested build.
Use these values to verify every stage:

| File | Size | MD5 | SHA-256 |
| --- | ---: | --- | --- |
| Clean PAL Rev 1 base ROM | 33,554,432 | `d714580dd74c2c033f5e1b6dc0aeac77` | `74f9266fd7fa23cc700b5b46a21fbe99cdc6ea10438bc4b48eeb625763b8611c` |
| `oot-bad-apple-pal-1.1.bps` | 7,978,267 | `686b05ab52f144d47eefb0976056e330` | `4a35cfbd2eee09aedb9bd206af37e3df17e6129bef274882ee0ad116fdf9205f` |
| Patched ROM output | 41,943,040 | `44498ca8f92c6e7753ef4647bdcc87ff` | `4715900e8bbfb88e35ab223e0a639493e65a5d579f365fd732a9fe32ad33b95a` |

The patched ROM carries the valid N64 header checksum
`5BCB8E90 D65B0EB0`. The BPS patch was also applied to a fresh temporary file
and compared byte-for-byte with the target before release.

## License

Original hack code and tooling are Copyright (C) 2026 cycl0o0 and available
under the GNU Affero General Public License v3.0 or later; see [LICENSE](LICENSE).
Third-party components retain their respective notices and terms.

## Legal note

No Nintendo base ROM is included or intended for redistribution. Keep the
full `.z64` output local and distribute a patch only. Recipients must supply
their own lawfully obtained, checksum-matching PAL Rev 1 ROM. The generated
media stream and a patch containing it may also embody material from the source
video; distribute those only if you have the necessary rights or permission.
