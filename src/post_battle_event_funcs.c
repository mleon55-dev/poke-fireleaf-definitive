#include "global.h"
#include "script_pokemon_util.h"
#include "event_data.h"
#include "credits.h"
#include "overworld.h"
#include "hall_of_fame.h"
#include "load_save.h"
#include "item.h"
#include "post_battle_event_funcs.h"
#include "constants/fireleafdefinitive.h"
#include "constants/heal_locations.h"
#include "constants/items.h"

#ifdef FIRELEAF_DEFINITIVE
// A ticket already in the Bag counts as awarded. One that does not fit leaves
// its flags alone and is tried again at the next Continue or League clear.
static void TryGiveEventTicket(u16 itemId, u16 enableShipFlag, u16 receivedFlag)
{
    if (!CheckBagHasItem(itemId, 1) && !AddBagItem(itemId, 1))
        return;
    FlagSet(enableShipFlag);
    FlagSet(receivedFlag);
}

// The tickets the Switch release gives in the Hall of Fame. Each is checked on
// its own, and Champion Ribbons on the party play no part.
void TryGiveHallOfFameTickets(void)
{
    if (!FlagGet(FLAG_SYS_GAME_CLEAR))
        return;
    TryGiveEventTicket(ITEM_AURORA_TICKET, FLAG_ENABLE_SHIP_BIRTH_ISLAND, FLAG_RECEIVED_AURORA_TICKET);
#if FIRELEAF_DEFINITIVE_MYSTIC_TICKET
    TryGiveEventTicket(ITEM_MYSTIC_TICKET, FLAG_ENABLE_SHIP_NAVEL_ROCK, FLAG_RECEIVED_MYSTIC_TICKET);
#endif
}
#endif

bool8 EnterHallOfFame(void)
{
    bool8 ribbonState;
    bool8 *r7;
    int i;
    bool8 gaveAtLeastOneRibbon;
    HealPlayerParty();
    if (FlagGet(FLAG_SYS_GAME_CLEAR) == TRUE)
    {
        gHasHallOfFameRecords = TRUE;
    }
    else
    {
        gHasHallOfFameRecords = FALSE;
        FlagSet(FLAG_SYS_GAME_CLEAR);
    }
    if (GetGameStat(GAME_STAT_FIRST_HOF_PLAY_TIME) == 0)
    {
        SetGameStat(GAME_STAT_FIRST_HOF_PLAY_TIME, (gSaveBlock2Ptr->playTimeHours << 16) | (gSaveBlock2Ptr->playTimeMinutes << 8) | gSaveBlock2Ptr->playTimeSeconds);
    }
    SetContinueGameWarpStatus();
    SetContinueGameWarpToHealLocation(HEAL_LOCATION_PALLET_TOWN);
    gaveAtLeastOneRibbon = FALSE;
    for (i = 0, r7 = &ribbonState; i < PARTY_SIZE; i++)
    {
        if (GetMonData(&gPlayerParty[i], MON_DATA_SANITY_HAS_SPECIES) && !GetMonData(&gPlayerParty[i], MON_DATA_SANITY_IS_EGG))
        {
            if (!GetMonData(&gPlayerParty[i], MON_DATA_CHAMPION_RIBBON))
            {
                *r7 = TRUE;
                SetMonData(&gPlayerParty[i], MON_DATA_CHAMPION_RIBBON, &ribbonState);
                gaveAtLeastOneRibbon = TRUE;
            }
        }
    }
    if (gaveAtLeastOneRibbon == TRUE)
    {
        IncrementGameStat(GAME_STAT_RECEIVED_RIBBONS);
        FlagSet(FLAG_SYS_RIBBON_GET);
#if REVISION >= 0xA
        // The player has entered the Hall of Fame for the first time.
        // (At least, this is probably what was intended, except giving at least one Champion Ribbon does not imply first Hall of Fame entry)
        // Give the event tickets, and the flags for obtaining them, if required.
        if (!CheckBagHasItem(ITEM_AURORA_TICKET, 1))
        {
             AddBagItem(ITEM_AURORA_TICKET, 1);
             FlagSet(FLAG_ENABLE_SHIP_BIRTH_ISLAND);
             FlagSet(FLAG_RECEIVED_AURORA_TICKET);
             AddBagItem(ITEM_MYSTIC_TICKET, 1);
             FlagSet(FLAG_ENABLE_SHIP_NAVEL_ROCK);
             FlagSet(FLAG_RECEIVED_MYSTIC_TICKET);
        }
#endif
    }
#ifdef FIRELEAF_DEFINITIVE
    // Before the Hall of Fame screen saves the game.
    TryGiveHallOfFameTickets();
#endif
    SetMainCallback2(CB2_DoHallOfFameScreen);
    return FALSE;
}

bool8 SetCB2WhiteOut(void)
{
    SetMainCallback2(CB2_WhiteOut);
    return FALSE;
}
