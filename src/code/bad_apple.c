#include "bad_apple.h"

#include "alignment.h"
#include "audio.h"
#include "buffers.h"
#include "controller.h"
#include "dma.h"
#include "gfx.h"
#include "gfx_setupdl.h"
#include "libu64/gfxprint.h"
#include "play_state.h"
#include "segment_symbols.h"

#define BAD_APPLE_HEADER_SIZE 64
#define BAD_APPLE_WIDTH 160
#define BAD_APPLE_HEIGHT 120
#define BAD_APPLE_BITPLANE_SIZE ((BAD_APPLE_WIDTH * BAD_APPLE_HEIGHT) / 8)
#define BAD_APPLE_TEXTURE_SIZE ((BAD_APPLE_WIDTH * BAD_APPLE_HEIGHT) / 2)
#define BAD_APPLE_STRIP_HEIGHT 40
#define BAD_APPLE_STRIP_SIZE ((BAD_APPLE_WIDTH * BAD_APPLE_STRIP_HEIGHT) / 2)
#define BAD_APPLE_PACKET_SIZE 2432
#define BAD_APPLE_AUDIO_BLOCK_SIZE 256
#define BAD_APPLE_AUDIO_BLOCK_SAMPLES 505
#define BAD_APPLE_AUDIO_CACHE_BLOCKS 16
#define BAD_APPLE_MAX_VIDEO_FRAMES_PER_UPDATE 8
#define BAD_APPLE_MAX_AUDIO_BLOCKS_PER_UPDATE 4

typedef enum BadAppleMode {
    BAD_APPLE_MODE_THEATER,
    BAD_APPLE_MODE_PIP,
    BAD_APPLE_MODE_FULLSCREEN,
    BAD_APPLE_MODE_MAX
} BadAppleMode;

static ALIGNED(16) u8 sBadAppleHeader[BAD_APPLE_HEADER_SIZE];
static ALIGNED(16) u32 sBadAppleFrameOffsets[2];
static ALIGNED(16) u8 sBadApplePacket[BAD_APPLE_PACKET_SIZE];
static ALIGNED(16) u8 sBadAppleBits[BAD_APPLE_BITPLANE_SIZE];
static ALIGNED(16) u8 sBadAppleTextures[2][BAD_APPLE_TEXTURE_SIZE];
static ALIGNED(16) u8 sBadAppleAudioDma[BAD_APPLE_AUDIO_BLOCK_SIZE];
static ALIGNED(16) s16
    sBadAppleAudioPcm[BAD_APPLE_AUDIO_CACHE_BLOCKS][BAD_APPLE_AUDIO_BLOCK_SAMPLES];
static volatile s32 sBadAppleAudioBlockIds[BAD_APPLE_AUDIO_CACHE_BLOCKS];
static s32 sBadAppleAudioReplaceSlot;

static u32 sBadAppleFrameCount;
static u32 sBadAppleKeyframeInterval;
static u32 sBadAppleFrameIndexOffset;
static u32 sBadAppleVideoDataOffset;
static u32 sBadAppleVideoDataSize;
static u32 sBadAppleAudioDataOffset;
static u32 sBadAppleAudioDataSize;
static u32 sBadAppleAudioRate;
static u32 sBadAppleAudioSampleCount;
static u32 sBadAppleAudioBlockSamples;
static u32 sBadAppleAudioBlockBytes;
static u16 sBadAppleFpsNumerator;
static u16 sBadAppleFpsDenominator;

static volatile u32 sBadAppleSeekSerial;
static volatile u32 sBadAppleSeekSample;
static volatile u32 sBadAppleAudioSourcePos;
static volatile u32 sBadAppleAudibleClock;
static volatile u8 sBadApplePlaying;
static volatile u8 sBadAppleGamePaused;

static u32 sBadAppleAudioSeenSeekSerial;
static u32 sBadAppleVideoSeenSeekSerial;
static u32 sBadAppleAudioPhase;
static u32 sBadAppleLastSubmittedAdvance;
static s32 sBadAppleDecodedFrame = -1;
static s32 sBadAppleTextureIndex;
static s32 sBadAppleInitialized;
static s32 sBadAppleError;
static s32 sBadAppleVisible;
static s32 sBadAppleShowUi;
static s32 sBadAppleInvert;
static s32 sBadAppleMode;
static s32 sBadAppleBuffering;
static s32 sBadAppleAudioWarmup;

static s32 sBadAppleImaStepTable[89] = {
    7,     8,     9,     10,    11,    12,    13,    14,    16,    17,    19,    21,    23,    25,    28,
    31,    34,    37,    41,    45,    50,    55,    60,    66,    73,    80,    88,    97,    107,   118,
    130,   143,   157,   173,   190,   209,   230,   253,   279,   307,   337,   371,   408,   449,   494,
    544,   598,   658,   724,   796,   876,   963,   1060,  1166,  1282,  1411,  1552,  1707,  1878,  2066,
    2272,  2499,  2749,  3024,  3327,  3660,  4026,  4428,  4871,  5358,  5894,  6484,  7132,  7845,  8630,
    9493,  10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
};

static s8 sBadAppleImaIndexTable[16] = {
    -1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8,
};

static u16 BadApple_ReadU16(const u8* ptr) {
    return ((u16)ptr[0] << 8) | ptr[1];
}

static u32 BadApple_ReadU32(const u8* ptr) {
    return ((u32)ptr[0] << 24) | ((u32)ptr[1] << 16) | ((u32)ptr[2] << 8) | ptr[3];
}

static s16 BadApple_ClampS16(s32 value) {
    if (value > 32767) {
        return 32767;
    }
    if (value < -32768) {
        return -32768;
    }
    return value;
}

static void BadApple_ClearBits(void) {
    s32 i;

    for (i = 0; i < BAD_APPLE_BITPLANE_SIZE; i++) {
        sBadAppleBits[i] = 0;
    }
}

static void BadApple_ExpandTexture(void) {
    s32 i;
    s32 pair;
    s32 out = 0;
    s32 nextTexture = sBadAppleTextureIndex ^ 1;
    u8 bits;
    u8 pixelPair;

    for (i = 0; i < BAD_APPLE_BITPLANE_SIZE; i++) {
        bits = sBadAppleBits[i];
        if (sBadAppleInvert) {
            bits ^= 0xFF;
        }

        for (pair = 0; pair < 4; pair++) {
            pixelPair = 0;
            if (bits & (0x80 >> (pair * 2))) {
                pixelPair |= 0xF0;
            }
            if (bits & (0x40 >> (pair * 2))) {
                pixelPair |= 0x0F;
            }
            sBadAppleTextures[nextTexture][out++] = pixelPair;
        }
    }

    osWritebackDCache(sBadAppleTextures[nextTexture], BAD_APPLE_TEXTURE_SIZE);
    sBadAppleTextureIndex = nextTexture;
}

static s32 BadApple_DecodeFrame(s32 frame) {
    uintptr_t base = (uintptr_t)_badappleSegmentRomStart;
    u32 start;
    u32 end;
    u32 packetSize;
    u32 packetPos;
    u32 outputPos;
    u32 run;
    u8 control;
    s32 i;

    if ((frame < 0) || ((u32)frame >= sBadAppleFrameCount)) {
        return false;
    }

    if (DmaMgr_RequestSync(sBadAppleFrameOffsets, base + sBadAppleFrameIndexOffset + (frame * sizeof(u32)),
                           sizeof(sBadAppleFrameOffsets)) != 0) {
        return false;
    }

    start = sBadAppleFrameOffsets[0];
    end = sBadAppleFrameOffsets[1];
    if ((start >= end) || (end > sBadAppleVideoDataSize)) {
        return false;
    }

    packetSize = end - start;
    if ((packetSize > BAD_APPLE_PACKET_SIZE) || (packetSize & 0xF)) {
        return false;
    }

    if (DmaMgr_RequestSync(sBadApplePacket, base + sBadAppleVideoDataOffset + start, packetSize) != 0) {
        return false;
    }

    if (sBadApplePacket[0] == 0) {
        if (packetSize < BAD_APPLE_BITPLANE_SIZE + 1) {
            return false;
        }
        for (i = 0; i < BAD_APPLE_BITPLANE_SIZE; i++) {
            sBadAppleBits[i] = sBadApplePacket[i + 1];
        }
    } else if (sBadApplePacket[0] == 1) {
        if (sBadAppleDecodedFrame < 0) {
            return false;
        }

        packetPos = 1;
        outputPos = 0;
        while (outputPos < BAD_APPLE_BITPLANE_SIZE) {
            if (packetPos >= packetSize) {
                return false;
            }
            control = sBadApplePacket[packetPos++];
            run = (control & 0x7F) + 1;
            if (outputPos + run > BAD_APPLE_BITPLANE_SIZE) {
                return false;
            }

            if (control & 0x80) {
                if (packetPos + run > packetSize) {
                    return false;
                }
                for (i = 0; i < (s32)run; i++) {
                    sBadAppleBits[outputPos + i] ^= sBadApplePacket[packetPos + i];
                }
                packetPos += run;
            }
            outputPos += run;
        }
    } else {
        return false;
    }

    sBadAppleDecodedFrame = frame;
    return true;
}

static void BadApple_ResetVideo(u32 targetFrame) {
    u32 keyframe;

    keyframe = (targetFrame / sBadAppleKeyframeInterval) * sBadAppleKeyframeInterval;
    BadApple_ClearBits();
    sBadAppleDecodedFrame = (s32)keyframe - 1;
    sBadAppleBuffering = true;
}

static s16 BadApple_DecodeImaNibble(s32 code, s32* predictor, s32* stepIndex) {
    s32 step = sBadAppleImaStepTable[*stepIndex];
    s32 difference = step >> 3;

    if (code & 1) {
        difference += step >> 2;
    }
    if (code & 2) {
        difference += step >> 1;
    }
    if (code & 4) {
        difference += step;
    }

    if (code & 8) {
        *predictor -= difference;
    } else {
        *predictor += difference;
    }

    if (*predictor > 32767) {
        *predictor = 32767;
    } else if (*predictor < -32768) {
        *predictor = -32768;
    }

    *stepIndex += sBadAppleImaIndexTable[code & 0xF];
    if (*stepIndex < 0) {
        *stepIndex = 0;
    } else if (*stepIndex > 88) {
        *stepIndex = 88;
    }

    return *predictor;
}

static s32 BadApple_FindAudioBlock(s32 block) {
    s32 slot;

    for (slot = 0; slot < BAD_APPLE_AUDIO_CACHE_BLOCKS; slot++) {
        if (sBadAppleAudioBlockIds[slot] == block) {
            return slot;
        }
    }
    return -1;
}

static s32 BadApple_LoadAudioBlock(s32 block) {
    uintptr_t base = (uintptr_t)_badappleSegmentRomStart;
    s32 totalBlocks = sBadAppleAudioDataSize / BAD_APPLE_AUDIO_BLOCK_SIZE;
    s32 slot;
    s32 predictor;
    s32 stepIndex;
    s32 sample;
    s32 byteIndex;
    s32 code;

    if ((block < 0) || (block >= totalBlocks)) {
        return false;
    }

    slot = BadApple_FindAudioBlock(block);
    if (slot >= 0) {
        return true;
    }

    slot = sBadAppleAudioReplaceSlot;
    sBadAppleAudioBlockIds[slot] = -1;

    if (DmaMgr_RequestSync(sBadAppleAudioDma,
                           base + sBadAppleAudioDataOffset + (block * BAD_APPLE_AUDIO_BLOCK_SIZE),
                           BAD_APPLE_AUDIO_BLOCK_SIZE) != 0) {
        return false;
    }

    predictor = (s16)(((u16)sBadAppleAudioDma[0] << 8) | sBadAppleAudioDma[1]);
    stepIndex = sBadAppleAudioDma[2];
    if ((stepIndex < 0) || (stepIndex > 88) || (sBadAppleAudioDma[3] != 0)) {
        return false;
    }

    sBadAppleAudioPcm[slot][0] = predictor;
    for (sample = 1; sample < BAD_APPLE_AUDIO_BLOCK_SAMPLES; sample++) {
        byteIndex = 4 + ((sample - 1) >> 1);
        if (sample & 1) {
            code = sBadAppleAudioDma[byteIndex] >> 4;
        } else {
            code = sBadAppleAudioDma[byteIndex] & 0xF;
        }
        sBadAppleAudioPcm[slot][sample] = BadApple_DecodeImaNibble(code, &predictor, &stepIndex);
    }

    osWritebackDCache(sBadAppleAudioPcm[slot], sizeof(sBadAppleAudioPcm[slot]));
    sBadAppleAudioBlockIds[slot] = block;
    sBadAppleAudioReplaceSlot = (slot + 1) % BAD_APPLE_AUDIO_CACHE_BLOCKS;
    return true;
}

static void BadApple_PrefetchAudio(u32 aroundSample, s32 budget) {
    s32 totalBlocks = sBadAppleAudioDataSize / BAD_APPLE_AUDIO_BLOCK_SIZE;
    s32 firstBlock;
    s32 wanted;
    s32 loaded = 0;
    s32 i;

    if ((totalBlocks <= 0) || (sBadAppleAudioBlockSamples == 0)) {
        return;
    }

    firstBlock = aroundSample / sBadAppleAudioBlockSamples;
    for (i = 0; (i < BAD_APPLE_AUDIO_CACHE_BLOCKS) && (loaded < budget); i++) {
        wanted = firstBlock + i;
        if (wanted >= totalBlocks) {
            wanted -= totalBlocks;
        }
        if (BadApple_FindAudioBlock(wanted) < 0) {
            if (BadApple_LoadAudioBlock(wanted)) {
                loaded++;
            } else {
                sBadAppleError = true;
                return;
            }
        }
    }
}

static s32 BadApple_GetAudioSample(u32 sourcePos, s16* sample) {
    s32 block;
    s32 slot;
    s32 offset;

    if (sourcePos >= sBadAppleAudioSampleCount) {
        return false;
    }

    block = sourcePos / sBadAppleAudioBlockSamples;
    offset = sourcePos % sBadAppleAudioBlockSamples;
    slot = BadApple_FindAudioBlock(block);
    if (slot < 0) {
        return false;
    }

    *sample = sBadAppleAudioPcm[slot][offset];
    return true;
}

static void BadApple_RequestSeek(u32 sample) {
    if (sample >= sBadAppleAudioSampleCount) {
        sample = sBadAppleAudioSampleCount - 1;
    }
    sBadAppleSeekSample = sample;
    sBadAppleSeekSerial++;
    sBadAppleAudioWarmup = true;
}

static void BadApple_Init(void) {
    uintptr_t base = (uintptr_t)_badappleSegmentRomStart;
    s32 i;

    if (DmaMgr_RequestSync(sBadAppleHeader, base, BAD_APPLE_HEADER_SIZE) != 0) {
        sBadAppleError = true;
        return;
    }

    if ((sBadAppleHeader[0] != 'B') || (sBadAppleHeader[1] != 'A') || (sBadAppleHeader[2] != 'V') ||
        (sBadAppleHeader[3] != '1') || (BadApple_ReadU16(&sBadAppleHeader[4]) != 1) ||
        (BadApple_ReadU16(&sBadAppleHeader[6]) != BAD_APPLE_HEADER_SIZE) ||
        (BadApple_ReadU16(&sBadAppleHeader[8]) != BAD_APPLE_WIDTH) ||
        (BadApple_ReadU16(&sBadAppleHeader[10]) != BAD_APPLE_HEIGHT)) {
        sBadAppleError = true;
        return;
    }

    sBadAppleFpsNumerator = BadApple_ReadU16(&sBadAppleHeader[12]);
    sBadAppleFpsDenominator = BadApple_ReadU16(&sBadAppleHeader[14]);
    sBadAppleFrameCount = BadApple_ReadU32(&sBadAppleHeader[16]);
    sBadAppleKeyframeInterval = BadApple_ReadU32(&sBadAppleHeader[20]);
    sBadAppleFrameIndexOffset = BadApple_ReadU32(&sBadAppleHeader[24]);
    sBadAppleVideoDataOffset = BadApple_ReadU32(&sBadAppleHeader[28]);
    sBadAppleVideoDataSize = BadApple_ReadU32(&sBadAppleHeader[32]);
    sBadAppleAudioDataOffset = BadApple_ReadU32(&sBadAppleHeader[36]);
    sBadAppleAudioDataSize = BadApple_ReadU32(&sBadAppleHeader[40]);
    sBadAppleAudioRate = BadApple_ReadU32(&sBadAppleHeader[44]);
    sBadAppleAudioSampleCount = BadApple_ReadU32(&sBadAppleHeader[48]);
    sBadAppleAudioBlockSamples = BadApple_ReadU32(&sBadAppleHeader[52]);
    sBadAppleAudioBlockBytes = BadApple_ReadU32(&sBadAppleHeader[56]);

    if ((sBadAppleFpsNumerator == 0) || (sBadAppleFpsDenominator == 0) || (sBadAppleFrameCount == 0) ||
        (sBadAppleKeyframeInterval == 0) || (sBadAppleAudioRate == 0) || (sBadAppleAudioSampleCount == 0) ||
        (sBadAppleAudioBlockSamples != BAD_APPLE_AUDIO_BLOCK_SAMPLES) ||
        (sBadAppleAudioBlockBytes != BAD_APPLE_AUDIO_BLOCK_SIZE) ||
        (sBadAppleFrameIndexOffset & 0xF) || (sBadAppleVideoDataOffset & 0xF) ||
        (sBadAppleAudioDataOffset & 0xF) || (sBadAppleAudioDataSize % BAD_APPLE_AUDIO_BLOCK_SIZE)) {
        sBadAppleError = true;
        return;
    }

    for (i = 0; i < BAD_APPLE_AUDIO_CACHE_BLOCKS; i++) {
        sBadAppleAudioBlockIds[i] = -1;
    }
    sBadAppleAudioReplaceSlot = 0;

    BadApple_ClearBits();
    sBadAppleDecodedFrame = -1;
    sBadAppleTextureIndex = 0;
    sBadApplePlaying = true;
    sBadAppleGamePaused = false;
    sBadAppleVisible = true;
    sBadAppleShowUi = false;
    sBadAppleInvert = false;
    sBadAppleMode = BAD_APPLE_MODE_THEATER;
    sBadAppleSeekSample = 0;
    sBadAppleSeekSerial = 1;
    sBadAppleAudioSeenSeekSerial = 0;
    sBadAppleVideoSeenSeekSerial = 0;
    sBadAppleAudioSourcePos = 0;
    sBadAppleAudibleClock = 0;
    sBadAppleAudioPhase = 0;
    sBadAppleLastSubmittedAdvance = 0;
    sBadAppleAudioWarmup = true;
    sBadAppleInitialized = true;

    BadApple_PrefetchAudio(0, BAD_APPLE_AUDIO_CACHE_BLOCKS);
}

static void BadApple_HandleControls(PlayState* play) {
    Input* input = &play->state.input[0];
    u16 cur = input->cur.button;
    u16 press = input->press.button;
    u32 seek;

    if (((cur & BTN_L) && (press & BTN_R)) || ((cur & BTN_R) && (press & BTN_L))) {
        sBadApplePlaying = !sBadApplePlaying;
        input->press.button &= ~(BTN_L | BTN_R);
    } else if ((cur & BTN_L) && (press & BTN_A)) {
        sBadAppleMode++;
        if (sBadAppleMode >= BAD_APPLE_MODE_MAX) {
            sBadAppleMode = BAD_APPLE_MODE_THEATER;
        }
        input->press.button &= ~BTN_A;
    } else if ((cur & BTN_L) && (press & BTN_B)) {
        sBadAppleVisible = !sBadAppleVisible;
        input->press.button &= ~BTN_B;
    } else if ((cur & BTN_L) && (press & BTN_CLEFT)) {
        seek = sBadAppleAudibleClock;
        if (seek > sBadAppleAudioRate * 10) {
            seek -= sBadAppleAudioRate * 10;
        } else {
            seek = 0;
        }
        BadApple_RequestSeek(seek);
        input->press.button &= ~BTN_CLEFT;
    } else if ((cur & BTN_L) && (press & BTN_CRIGHT)) {
        seek = sBadAppleAudibleClock + (sBadAppleAudioRate * 10);
        BadApple_RequestSeek(seek);
        input->press.button &= ~BTN_CRIGHT;
    } else if ((cur & BTN_L) && (press & BTN_CDOWN)) {
        BadApple_RequestSeek(0);
        input->press.button &= ~BTN_CDOWN;
    } else if ((cur & BTN_L) && (press & BTN_CUP)) {
        sBadAppleShowUi = !sBadAppleShowUi;
        input->press.button &= ~BTN_CUP;
    } else if ((cur & BTN_L) && (press & BTN_Z)) {
        sBadAppleInvert = !sBadAppleInvert;
        BadApple_ExpandTexture();
        input->press.button &= ~BTN_Z;
    }
}

void BadApple_Update(PlayState* play) {
    u32 targetFrame;
    u32 prefetchSample;
    s32 framesDecoded = 0;
    s32 oldDecodedFrame;
    s32 seekChanged = false;

    if (!sBadAppleInitialized && !sBadAppleError) {
        BadApple_Init();
    }
    if (!sBadAppleInitialized || sBadAppleError) {
        return;
    }

    BadApple_HandleControls(play);
    sBadAppleGamePaused = IS_PAUSED(&play->pauseCtx);

    if (sBadAppleVideoSeenSeekSerial != sBadAppleSeekSerial) {
        seekChanged = true;
        targetFrame = (sBadAppleSeekSample * sBadAppleFpsNumerator) /
                      (sBadAppleAudioRate * sBadAppleFpsDenominator);
        if (targetFrame >= sBadAppleFrameCount) {
            targetFrame = sBadAppleFrameCount - 1;
        }
        BadApple_ResetVideo(targetFrame);
        sBadAppleVideoSeenSeekSerial = sBadAppleSeekSerial;
        prefetchSample = sBadAppleSeekSample;
    } else {
        prefetchSample = sBadAppleAudioSourcePos;
    }

    if (sBadAppleAudioWarmup) {
        BadApple_PrefetchAudio(prefetchSample, BAD_APPLE_AUDIO_CACHE_BLOCKS);
        sBadAppleAudioWarmup = false;
    } else {
        BadApple_PrefetchAudio(prefetchSample, BAD_APPLE_MAX_AUDIO_BLOCKS_PER_UPDATE);
    }

    if (seekChanged) {
        targetFrame = (sBadAppleSeekSample * sBadAppleFpsNumerator) /
                      (sBadAppleAudioRate * sBadAppleFpsDenominator);
    } else {
        targetFrame = (sBadAppleAudibleClock * sBadAppleFpsNumerator) /
                      (sBadAppleAudioRate * sBadAppleFpsDenominator);
    }
    if (targetFrame >= sBadAppleFrameCount) {
        targetFrame = sBadAppleFrameCount - 1;
    }
    if ((sBadAppleDecodedFrame >= 0) && ((u32)sBadAppleDecodedFrame > targetFrame)) {
        BadApple_ResetVideo(targetFrame);
    }

    oldDecodedFrame = sBadAppleDecodedFrame;
    while ((sBadAppleDecodedFrame < (s32)targetFrame) &&
           (framesDecoded < BAD_APPLE_MAX_VIDEO_FRAMES_PER_UPDATE)) {
        if (!BadApple_DecodeFrame(sBadAppleDecodedFrame + 1)) {
            sBadAppleError = true;
            return;
        }
        framesDecoded++;
    }

    sBadAppleBuffering = sBadAppleDecodedFrame < (s32)targetFrame;
    if (sBadAppleDecodedFrame != oldDecodedFrame) {
        BadApple_ExpandTexture();
    }
}

static Gfx* BadApple_DrawTexture(Gfx* gfx, s32 x, s32 y, s32 width, s32 height) {
    s32 strip;
    s32 top;
    s32 bottom;
    s32 stripHeight;
    u32 dsdx = (BAD_APPLE_WIDTH << 10) / width;
    u32 dtdy;
    u8* texture = sBadAppleTextures[sBadAppleTextureIndex];

    gDPPipeSync(gfx++);
    gDPSetCycleType(gfx++, G_CYC_1CYCLE);
    gDPSetTexturePersp(gfx++, G_TP_NONE);
    gDPSetTextureFilter(gfx++, G_TF_POINT);
    gDPSetTextureLUT(gfx++, G_TT_NONE);
    gDPSetCombineMode(gfx++, G_CC_MODULATEI_PRIM, G_CC_MODULATEI_PRIM);
    gDPSetRenderMode(gfx++, G_RM_OPA_SURF, G_RM_OPA_SURF2);
    gDPSetPrimColor(gfx++, 0, 0, 255, 255, 255, 255);
    gSPClearGeometryMode(gfx++, G_ZBUFFER | G_LIGHTING | G_FOG | G_CULL_FRONT | G_CULL_BACK);
    gSPTexture(gfx++, 0xFFFF, 0xFFFF, 0, G_TX_RENDERTILE, G_ON);

    for (strip = 0; strip < BAD_APPLE_HEIGHT / BAD_APPLE_STRIP_HEIGHT; strip++) {
        top = y + ((strip * BAD_APPLE_STRIP_HEIGHT * height) / BAD_APPLE_HEIGHT);
        bottom = y + (((strip + 1) * BAD_APPLE_STRIP_HEIGHT * height) / BAD_APPLE_HEIGHT);
        stripHeight = bottom - top;
        dtdy = (BAD_APPLE_STRIP_HEIGHT << 10) / stripHeight;

        gDPLoadTextureBlock_4b(gfx++, texture + (strip * BAD_APPLE_STRIP_SIZE), G_IM_FMT_I, BAD_APPLE_WIDTH,
                               BAD_APPLE_STRIP_HEIGHT, 0, G_TX_CLAMP, G_TX_CLAMP, G_TX_NOMASK, G_TX_NOMASK,
                               G_TX_NOLOD, G_TX_NOLOD);
        gSPTextureRectangle(gfx++, x << 2, top << 2, (x + width) << 2, bottom << 2, G_TX_RENDERTILE, 0, 0, dsdx,
                            dtdy);
    }

    gDPPipeSync(gfx++);
    return gfx;
}

static void BadApple_ClearDepth(GraphicsContext* gfxCtx) {
    OPEN_DISPS(gfxCtx, "../bad_apple.c", 1000);

    gDPPipeSync(POLY_OPA_DISP++);
    gDPSetColorImage(POLY_OPA_DISP++, G_IM_FMT_RGBA, G_IM_SIZ_16b, SCREEN_WIDTH, gZBuffer);
    gDPSetCycleType(POLY_OPA_DISP++, G_CYC_FILL);
    gDPSetRenderMode(POLY_OPA_DISP++, G_RM_NOOP, G_RM_NOOP2);
    gDPSetFillColor(POLY_OPA_DISP++, (GPACK_ZDZ(G_MAXFBZ, 0) << 16) | GPACK_ZDZ(G_MAXFBZ, 0));
    gDPFillRectangle(POLY_OPA_DISP++, 0, 0, SCREEN_WIDTH - 1, SCREEN_HEIGHT - 1);
    gDPPipeSync(POLY_OPA_DISP++);
    gDPSetColorImage(POLY_OPA_DISP++, G_IM_FMT_RGBA, G_IM_SIZ_16b, SCREEN_WIDTH, gfxCtx->curFrameBuffer);

    CLOSE_DISPS(gfxCtx, "../bad_apple.c", 1012);
}

void BadApple_DrawWorld(PlayState* play) {
    GraphicsContext* gfxCtx = play->state.gfxCtx;

    if (!sBadAppleInitialized || sBadAppleError || !sBadAppleVisible ||
        (sBadAppleMode != BAD_APPLE_MODE_THEATER)) {
        return;
    }

    BadApple_ClearDepth(gfxCtx);

    OPEN_DISPS(gfxCtx, "../bad_apple.c", 1026);
    POLY_OPA_DISP = BadApple_DrawTexture(POLY_OPA_DISP, 0, 0, SCREEN_WIDTH, SCREEN_HEIGHT);
    CLOSE_DISPS(gfxCtx, "../bad_apple.c", 1029);

    Gfx_SetupDL_25Opa(gfxCtx);
}

static const char* BadApple_ModeName(void) {
    if (sBadAppleMode == BAD_APPLE_MODE_PIP) {
        return "PIP";
    }
    if (sBadAppleMode == BAD_APPLE_MODE_FULLSCREEN) {
        return "FULL";
    }
    return "PLAYABLE";
}

static void BadApple_DrawUi(PlayState* play) {
    GraphicsContext* gfxCtx = play->state.gfxCtx;
    GfxPrint printer;
    u32 clock = sBadAppleAudibleClock;
    s32 minutes = (clock / sBadAppleAudioRate) / 60;
    s32 seconds = (clock / sBadAppleAudioRate) % 60;
    s32 totalMinutes = (sBadAppleAudioSampleCount / sBadAppleAudioRate) / 60;
    s32 totalSeconds = (sBadAppleAudioSampleCount / sBadAppleAudioRate) % 60;
    s32 progress = (clock * 238) / sBadAppleAudioSampleCount;

    if (!sBadAppleShowUi) {
        return;
    }

    OPEN_DISPS(gfxCtx, "../bad_apple.c", 1065);

    gDPPipeSync(OVERLAY_DISP++);
    gDPSetCycleType(OVERLAY_DISP++, G_CYC_FILL);
    gDPSetRenderMode(OVERLAY_DISP++, G_RM_NOOP, G_RM_NOOP2);
    gDPSetFillColor(OVERLAY_DISP++, (GPACK_RGBA5551(0, 0, 0, 1) << 16) | GPACK_RGBA5551(0, 0, 0, 1));
    gDPFillRectangle(OVERLAY_DISP++, 39, 214, 280, 222);
    gDPSetFillColor(OVERLAY_DISP++, (GPACK_RGBA5551(255, 255, 255, 1) << 16) |
                                      GPACK_RGBA5551(255, 255, 255, 1));
    if (progress > 0) {
        gDPFillRectangle(OVERLAY_DISP++, 41, 216, 41 + progress, 220);
    }
    gDPPipeSync(OVERLAY_DISP++);

    GfxPrint_Init(&printer);
    // The normal HUD shares the 0x400-command overlay display list. A shadowed
    // glyph costs four commands, so keep this player UI single-pass.
    printer.flags &= ~GFXP_FLAG_SHADOW;
    GfxPrint_Open(&printer, OVERLAY_DISP);
    GfxPrint_SetColor(&printer, 255, 255, 255, 255);
    GfxPrint_SetPos(&printer, 8, 1);
    GfxPrint_Printf(&printer, "BAD APPLE!!  %02d:%02d / %02d:%02d", minutes, seconds, totalMinutes, totalSeconds);
    GfxPrint_SetPos(&printer, 8, 2);
    GfxPrint_Printf(&printer, "%s  %s  %s%s", sBadApplePlaying ? "PLAY" : "PAUSE", BadApple_ModeName(),
                    sBadAppleVisible ? "VIDEO" : "HIDDEN", sBadAppleBuffering ? "  BUFFER" : "");
    GfxPrint_SetColor(&printer, 180, 255, 180, 255);
    GfxPrint_SetPos(&printer, 1, 26);
    GfxPrint_Printf(&printer, "L+R PLAY  L+A MODE  L+B VIDEO");
    GfxPrint_SetPos(&printer, 1, 27);
    GfxPrint_Printf(&printer, "L+C< / C> SEEK  L+Cv RESTART");
    GfxPrint_SetPos(&printer, 1, 28);
    GfxPrint_Printf(&printer, "L+C^ UI  L+Z INVERT");
    OVERLAY_DISP = GfxPrint_Close(&printer);
    GfxPrint_Destroy(&printer);

    CLOSE_DISPS(gfxCtx, "../bad_apple.c", 1102);
}

void BadApple_DrawOverlay(PlayState* play) {
    GraphicsContext* gfxCtx = play->state.gfxCtx;

    if (!sBadAppleInitialized || sBadAppleError) {
        return;
    }

    if (sBadAppleVisible && (sBadAppleMode != BAD_APPLE_MODE_THEATER)) {
        OPEN_DISPS(gfxCtx, "../bad_apple.c", 1116);
        if (sBadAppleMode == BAD_APPLE_MODE_PIP) {
            gDPPipeSync(OVERLAY_DISP++);
            gDPSetCycleType(OVERLAY_DISP++, G_CYC_FILL);
            gDPSetRenderMode(OVERLAY_DISP++, G_RM_NOOP, G_RM_NOOP2);
            gDPSetFillColor(OVERLAY_DISP++, (GPACK_RGBA5551(0, 0, 0, 1) << 16) | GPACK_RGBA5551(0, 0, 0, 1));
            gDPFillRectangle(OVERLAY_DISP++, 186, 16, 313, 113);
            gDPPipeSync(OVERLAY_DISP++);
            OVERLAY_DISP = BadApple_DrawTexture(OVERLAY_DISP, 190, 20, 120, 90);
        } else {
            OVERLAY_DISP = BadApple_DrawTexture(OVERLAY_DISP, 0, 0, SCREEN_WIDTH, SCREEN_HEIGHT);
        }
        CLOSE_DISPS(gfxCtx, "../bad_apple.c", 1131);
    }

    BadApple_DrawUi(play);
}

s32 BadApple_AudioSubmitBuffer(s16* buffer, u16 length, u16 rate) {
    u32 oldSourcePos;
    u32 oldPhase;
    u32 oldClock;
    u32 oldLastAdvance;
    u32 oldSeenSeekSerial;
    u32 startSourcePos;
    u32 advance;
    s16 movieSample;
    s32 available;
    s32 left;
    s32 right;
    s32 i;
    s32 result;

    if ((buffer == NULL) || (length == 0)) {
        return 0;
    }

    if (!sBadAppleInitialized || !sBadApplePlaying || sBadAppleGamePaused || sBadAppleError) {
        return osAiSetNextBuffer(buffer, length * 4);
    }

    oldSourcePos = sBadAppleAudioSourcePos;
    oldPhase = sBadAppleAudioPhase;
    oldClock = sBadAppleAudibleClock;
    oldLastAdvance = sBadAppleLastSubmittedAdvance;
    oldSeenSeekSerial = sBadAppleAudioSeenSeekSerial;

    if (sBadAppleAudioSeenSeekSerial != sBadAppleSeekSerial) {
        sBadAppleAudioSourcePos = sBadAppleSeekSample;
        sBadAppleAudioPhase = 0;
        sBadAppleLastSubmittedAdvance = 0;
        sBadAppleAudioSeenSeekSerial = sBadAppleSeekSerial;
    }

    startSourcePos = sBadAppleAudioSourcePos;
    Audio_InvalDCache(buffer, length * 4);

    for (i = 0; i < length; i++) {
        if (sBadAppleAudioSourcePos >= sBadAppleAudioSampleCount) {
            sBadAppleAudioSourcePos = 0;
            sBadAppleAudioPhase = 0;
        }

        available = BadApple_GetAudioSample(sBadAppleAudioSourcePos, &movieSample);
        if (available) {
            left = (buffer[i * 2] >> 1) + (((s32)movieSample * 3) >> 2);
            right = (buffer[(i * 2) + 1] >> 1) + (((s32)movieSample * 3) >> 2);
            buffer[i * 2] = BadApple_ClampS16(left);
            buffer[(i * 2) + 1] = BadApple_ClampS16(right);

            sBadAppleAudioPhase += sBadAppleAudioRate;
            while (sBadAppleAudioPhase >= rate) {
                sBadAppleAudioPhase -= rate;
                sBadAppleAudioSourcePos++;
            }
        }
    }

    Audio_WritebackDCache(buffer, length * 4);
    result = osAiSetNextBuffer(buffer, length * 4);
    if (result != 0) {
        sBadAppleAudioSourcePos = oldSourcePos;
        sBadAppleAudioPhase = oldPhase;
        sBadAppleAudibleClock = oldClock;
        sBadAppleLastSubmittedAdvance = oldLastAdvance;
        sBadAppleAudioSeenSeekSerial = oldSeenSeekSerial;
        return result;
    }

    if (sBadAppleAudioSourcePos >= startSourcePos) {
        advance = sBadAppleAudioSourcePos - startSourcePos;
    } else {
        advance = (sBadAppleAudioSampleCount - startSourcePos) + sBadAppleAudioSourcePos;
    }

    if (advance != 0) {
        if (startSourcePos >= sBadAppleLastSubmittedAdvance) {
            sBadAppleAudibleClock = startSourcePos - sBadAppleLastSubmittedAdvance;
        } else {
            sBadAppleAudibleClock = 0;
        }
        sBadAppleLastSubmittedAdvance = advance;
    }

    return 0;
}
