#include "constants/event_bg.h"
#include "constants/event_object_movement.h"
#include "constants/event_objects.h"
#include "constants/flags.h"
#include "constants/items.h"
#include "constants/map_scripts.h"
#include "constants/layouts.h"
#include "constants/maps.h"
#include "constants/trainer_types.h"
#include "constants/vars.h"
#include "constants/weather.h"
    .include "asm/macros.inc"
    .include "constants/constants.inc"

    .section .rodata

@ Hidden items that differ in EarthBrown. The collected flag is the same in both builds.
.ifdef FIRELEAF_DEFINITIVE
    .equiv HIDDEN_ITEM_SSANNE_EXTERIOR, ITEM_PP_MAX
.else
    .equiv HIDDEN_ITEM_SSANNE_EXTERIOR, ITEM_LAVA_COOKIE
.endif

    .include "data/maps/events.inc"
