#include "room.h"
#include "scene.h"
#include "stdbool.h"

extern RoomShapeNormal gBadAppleTheaterRoomShape;

/* Room headers must begin at offset zero in segment 3. */
SceneCmd gBadAppleTheaterRoom[] = {
    SCENE_CMD_ECHO_SETTINGS(0),
    SCENE_CMD_ROOM_BEHAVIOR(ROOM_TYPE_NORMAL, ROOM_ENV_DEFAULT, LENS_MODE_SHOW_ACTORS,
                            false /* warp songs enabled */),
    SCENE_CMD_SKYBOX_DISABLES(true /* no skybox */, true /* no sun/moon */),
    SCENE_CMD_TIME_SETTINGS(12, 0, 0 /* time does not move */),
    SCENE_CMD_ROOM_SHAPE(&gBadAppleTheaterRoomShape),
    SCENE_CMD_END(),
};

RoomShapeNormal gBadAppleTheaterRoomShape = {
    { ROOM_SHAPE_TYPE_NORMAL },
    0,
    NULL,
    NULL,
};
