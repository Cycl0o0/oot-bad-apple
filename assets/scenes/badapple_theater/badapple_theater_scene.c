#include "actor.h"
#include "array_count.h"
#include "camera.h"
#include "object.h"
#include "player.h"
#include "room.h"
#include "save.h"
#include "scene.h"
#include "segment_symbols.h"
#include "sequence.h"
#include "skybox.h"
#include "stdbool.h"

extern ActorEntry gBadAppleTheaterPlayerEntryList[1];
extern RomFile gBadAppleTheaterRoomList[1];
extern Spawn gBadAppleTheaterSpawnList[1];
extern EnvLightSettings gBadAppleTheaterLightSettings[1];
extern CollisionHeader gBadAppleTheaterCollision;

/* Scene headers must begin at offset zero in segment 2. */
SceneCmd gBadAppleTheaterScene[] = {
    SCENE_CMD_SOUND_SETTINGS(0, NATURE_ID_NONE, NA_BGM_NO_MUSIC),
    SCENE_CMD_ROOM_LIST(1, gBadAppleTheaterRoomList),
    SCENE_CMD_MISC_SETTINGS(SCENE_CAM_TYPE_DEFAULT, WORLD_MAP_AREA_HYRULE_FIELD),
    SCENE_CMD_COL_HEADER(&gBadAppleTheaterCollision),
    SCENE_CMD_SPAWN_LIST(gBadAppleTheaterSpawnList),
    SCENE_CMD_SPECIAL_FILES(NAVI_QUEST_HINTS_NONE, OBJECT_GAMEPLAY_DANGEON_KEEP),
    SCENE_CMD_PLAYER_ENTRY_LIST(1, gBadAppleTheaterPlayerEntryList),
    SCENE_CMD_SKYBOX_SETTINGS(SKYBOX_NONE, 0, LIGHT_MODE_SETTINGS),
    SCENE_CMD_ENV_LIGHT_SETTINGS(1, gBadAppleTheaterLightSettings),
    SCENE_CMD_END(),
};

ActorEntry gBadAppleTheaterPlayerEntryList[1] = {
    {
        ACTOR_PLAYER,
        { 0, 0, 0 },
        { 0, 0, 0 },
        PLAYER_PARAMS(PLAYER_START_MODE_IDLE, PLAYER_START_BG_CAM_DEFAULT),
    },
};

RomFile gBadAppleTheaterRoomList[1] = {
    ROM_FILE(hiral_demo_room_0),
};

Spawn gBadAppleTheaterSpawnList[1] = {
    { 0, 0 },
};

EnvLightSettings gBadAppleTheaterLightSettings[1] = {
    {
        { 80, 80, 80 },
        { 73, 73, 73 },
        { 200, 200, 200 },
        { -73, -73, -73 },
        { 100, 100, 100 },
        { 0, 0, 0 },
        BLEND_RATE_AND_FOG_NEAR(20, 996),
        12800,
    },
};

BgCamInfo gBadAppleTheaterBgCamList[1] = {
    { CAM_SET_NORMAL0, 0, NULL },
};

SurfaceType gBadAppleTheaterSurfaceTypes[1] = {
    {
        {
            SURFACETYPE0(0, 0, FLOOR_TYPE_0, 0, WALL_TYPE_0, FLOOR_PROPERTY_0, false, false),
            SURFACETYPE1(SURFACE_MATERIAL_DIRT, FLOOR_EFFECT_0, 0, 0, false, CONVEYOR_SPEED_DISABLED,
                         CONVEYOR_DIRECTION_FROM_BINANG(0), false),
        },
    },
};

/*
 * A large invisible floor and four inward-facing walls keep Link in a stable,
 * otherwise empty arena for the duration of the movie.
 */
CollisionPoly gBadAppleTheaterPolyList[] = {
    { 0, { { COLPOLY_VTX(0, 0), COLPOLY_VTX(1, 0), COLPOLY_VTX(2, 0) } },
      { COLPOLY_SNORMAL(0.0f), COLPOLY_SNORMAL(1.0f), COLPOLY_SNORMAL(0.0f) }, 0 },
    { 0, { { COLPOLY_VTX(0, 0), COLPOLY_VTX(2, 0), COLPOLY_VTX(3, 0) } },
      { COLPOLY_SNORMAL(0.0f), COLPOLY_SNORMAL(1.0f), COLPOLY_SNORMAL(0.0f) }, 0 },

    { 0, { { COLPOLY_VTX(0, 0), COLPOLY_VTX(5, 0), COLPOLY_VTX(1, 0) } },
      { COLPOLY_SNORMAL(1.0f), COLPOLY_SNORMAL(0.0f), COLPOLY_SNORMAL(0.0f) }, 8000 },
    { 0, { { COLPOLY_VTX(0, 0), COLPOLY_VTX(4, 0), COLPOLY_VTX(5, 0) } },
      { COLPOLY_SNORMAL(1.0f), COLPOLY_SNORMAL(0.0f), COLPOLY_SNORMAL(0.0f) }, 8000 },

    { 0, { { COLPOLY_VTX(3, 0), COLPOLY_VTX(2, 0), COLPOLY_VTX(6, 0) } },
      { COLPOLY_SNORMAL(-1.0f), COLPOLY_SNORMAL(0.0f), COLPOLY_SNORMAL(0.0f) }, 8000 },
    { 0, { { COLPOLY_VTX(3, 0), COLPOLY_VTX(6, 0), COLPOLY_VTX(7, 0) } },
      { COLPOLY_SNORMAL(-1.0f), COLPOLY_SNORMAL(0.0f), COLPOLY_SNORMAL(0.0f) }, 8000 },

    { 0, { { COLPOLY_VTX(1, 0), COLPOLY_VTX(6, 0), COLPOLY_VTX(2, 0) } },
      { COLPOLY_SNORMAL(0.0f), COLPOLY_SNORMAL(0.0f), COLPOLY_SNORMAL(-1.0f) }, 8000 },
    { 0, { { COLPOLY_VTX(1, 0), COLPOLY_VTX(5, 0), COLPOLY_VTX(6, 0) } },
      { COLPOLY_SNORMAL(0.0f), COLPOLY_SNORMAL(0.0f), COLPOLY_SNORMAL(-1.0f) }, 8000 },

    { 0, { { COLPOLY_VTX(0, 0), COLPOLY_VTX(3, 0), COLPOLY_VTX(7, 0) } },
      { COLPOLY_SNORMAL(0.0f), COLPOLY_SNORMAL(0.0f), COLPOLY_SNORMAL(1.0f) }, 8000 },
    { 0, { { COLPOLY_VTX(0, 0), COLPOLY_VTX(7, 0), COLPOLY_VTX(4, 0) } },
      { COLPOLY_SNORMAL(0.0f), COLPOLY_SNORMAL(0.0f), COLPOLY_SNORMAL(1.0f) }, 8000 },
};

Vec3s gBadAppleTheaterVtxList[] = {
    { -8000, 0, -8000 },
    { -8000, 0, 8000 },
    { 8000, 0, 8000 },
    { 8000, 0, -8000 },
    { -8000, 1000, -8000 },
    { -8000, 1000, 8000 },
    { 8000, 1000, 8000 },
    { 8000, 1000, -8000 },
};

CollisionHeader gBadAppleTheaterCollision = {
    /* Keep the floor inside the static broadphase even if spawn settles a little below y = 0. */
    { -8000, -100, -8000 },
    { 8000, 1000, 8000 },
    ARRAY_COUNT(gBadAppleTheaterVtxList),
    gBadAppleTheaterVtxList,
    ARRAY_COUNT(gBadAppleTheaterPolyList),
    gBadAppleTheaterPolyList,
    gBadAppleTheaterSurfaceTypes,
    gBadAppleTheaterBgCamList,
    0,
    NULL,
};
