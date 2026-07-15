#ifndef BAD_APPLE_H
#define BAD_APPLE_H

#include "ultra64.h"

struct PlayState;

void BadApple_Update(struct PlayState* play);
void BadApple_DrawWorld(struct PlayState* play);
void BadApple_DrawOverlay(struct PlayState* play);

s32 BadApple_AudioSubmitBuffer(s16* buffer, u16 length, u16 rate);

#endif
