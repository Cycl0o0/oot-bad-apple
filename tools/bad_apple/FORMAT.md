# BAV1 media stream format

All integers are big-endian. The 64-byte header is `>4s6H12I`:

| Field | Type | Version 1 value |
| --- | --- | --- |
| magic | 4 bytes | `BAV1` |
| version, header size | 2 x u16 | 1, 64 |
| width, height | 2 x u16 | 160, 120 |
| FPS numerator, denominator | 2 x u16 | 20, 1 |
| frame count, keyframe interval | 2 x u32 | variable, 40 |
| frame index offset | u32 | 64 |
| video offset, video size | 2 x u32 | variable, 16-byte aligned |
| audio offset, audio size | 2 x u32 | variable |
| sample rate, sample count | 2 x u32 | 16000, variable |
| audio block samples, bytes | 2 x u32 | 505, 256 |
| flags | u32 | 0 |

The frame index has `frame_count + 1` u32 offsets relative to the start of the
video data. Zero padding aligns the video-data start to 16 bytes. Every indexed
frame offset and record span is also 16-byte aligned for N64 PI DMA. A decoder
stops once a record has produced its complete 2400-byte frame and ignores the
remaining zero alignment padding. Each video record begins with a type byte:

- Type 0 is followed by exactly 2400 raw 1-bpp bytes. Pixels are row-major and
  MSB first. Every 40th frame is type 0.
- Type 1 is an XOR delta against the preceding frame. Control bytes 0..127 skip
  1..128 unchanged output bytes. Controls 128..255 copy 1..128 literal XOR
  bytes which follow the control. Tokens must cover exactly 2400 output bytes.

The audio-data offset is 16-byte aligned. Audio is mono 16 kHz IMA ADPCM in
independent 256-byte blocks. Each block starts
with a signed 16-bit predictor, an unsigned 0..88 step index, and a zero reserved
byte. The remaining 252 bytes hold 504 IMA codes, **high nibble first**, for 505
decoded samples including the predictor. The final encoded block repeats its
last real input sample as padding; `audio_sample_count` excludes that padding.

Run the converter and its full validator with:

```sh
python3 tools/bad_apple/build_stream.py --validate
```

Validate an existing stream without invoking ffmpeg with:

```sh
python3 tools/bad_apple/build_stream.py --validate-only assets/bad_apple/bad_apple.bav
```
