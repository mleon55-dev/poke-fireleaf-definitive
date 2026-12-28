#include "global.h"
#include "gflib.h"
#include "mail.h"
#include "mail_data.h"
#include "constants/items.h"
#include "pokemon_icon.h"

#define UNOWN_OFFSET 30000

void ClearMailData(void)
{
    u8 i;

    for (i = 0; i < MAIL_COUNT; i++)
        ClearMailStruct(&gSaveBlock1Ptr->mail[i]);
}

void ClearMailStruct(struct Mail *mail)
{
    s32 i;

    for (i = 0; i < MAIL_WORDS_COUNT; i++)
        mail->words[i] = 0xFFFF;
    for (i = 0; i < PLAYER_NAME_LENGTH + 1; i++)
        mail->playerName[i] = EOS;
    for (i = 0; i < 4; i++)
        mail->trainerId[i] = 0;
    mail->species = SPECIES_BULBASAUR;
    mail->itemId = ITEM_NONE;
}

#ifdef FIRELEAF_DEFINITIVE
// Party Mail always lives in the first PARTY_SIZE records (the rest are the PC
// Mailbox), and the record must describe the Mail the Pokemon holds.
static bool8 IsPartyMailRecord(u8 mailId, u16 heldItem)
{
    return mailId < PARTY_SIZE && gSaveBlock1Ptr->mail[mailId].itemId == heldItem;
}

bool8 HasFreePartyMailRecord(void)
{
    u8 i;

    for (i = 0; i < PARTY_SIZE; i++)
    {
        if (gSaveBlock1Ptr->mail[i].itemId == ITEM_NONE)
            return TRUE;
    }
    return FALSE;
}

// Call before removing or replacing a held item. A Mail item with no record of
// its own is moved like any other item, so its stale index goes with it.
void ClearUnbackedMailId(struct Pokemon *mon)
{
    u8 mailId = MAIL_NONE;

    if (ItemIsMail(GetMonData(mon, MON_DATA_HELD_ITEM)) && !MonHasMail(mon))
        SetMonData(mon, MON_DATA_MAIL, &mailId);
}

// Frees party records that no Pokemon owns, such as Mail written over by
// Recycle after Knock Off, and drops indices that name no record of their own.
// Call only on a freshly loaded save. It reads the saved party, which is always
// the real one; the party in RAM is swapped out for some battles and the recap.
void RepairStrandedPartyMail(void)
{
    u32 owned = 0;
    u8 i;
    u8 noMail = MAIL_NONE;

    for (i = 0; i < PARTY_SIZE; i++)
    {
        struct Pokemon *mon = &gSaveBlock1Ptr->playerParty[i];

        if (GetMonData(mon, MON_DATA_SPECIES) == SPECIES_NONE)
            continue;
        if (MonHasMail(mon))
            owned |= 1 << GetMonData(mon, MON_DATA_MAIL);
        else if (GetMonData(mon, MON_DATA_MAIL) != MAIL_NONE)
            SetMonData(mon, MON_DATA_MAIL, &noMail);
    }
    for (i = 0; i < PARTY_SIZE; i++)
    {
        if (!(owned & (1 << i)) && gSaveBlock1Ptr->mail[i].itemId != ITEM_NONE)
            ClearMailStruct(&gSaveBlock1Ptr->mail[i]);
    }
}
#endif

bool8 MonHasMail(struct Pokemon *mon)
{
    u16 heldItem = GetMonData(mon, MON_DATA_HELD_ITEM);
#ifdef FIRELEAF_DEFINITIVE
    if (ItemIsMail(heldItem) && IsPartyMailRecord(GetMonData(mon, MON_DATA_MAIL), heldItem))
#else
    if (ItemIsMail(heldItem) && GetMonData(mon, MON_DATA_MAIL) != 0xFF)
#endif
        return TRUE;
    else
        return FALSE;
}

u8 GiveMailToMon(struct Pokemon *mon, u16 itemId)
{
    u8 heldItem[2];
    u8 id, i;
    u16 species;
    u32 personality;

    heldItem[0] = itemId;
    heldItem[1] = itemId >> 8;
    for (id = 0; id < PARTY_SIZE; id++)
    {
        if (gSaveBlock1Ptr->mail[id].itemId == 0)
        {
            for (i = 0; i < MAIL_WORDS_COUNT; i++)
                gSaveBlock1Ptr->mail[id].words[i] = 0xFFFF;
            for (i = 0; i < PLAYER_NAME_LENGTH && gSaveBlock2Ptr->playerName[i] != EOS; i++)
                gSaveBlock1Ptr->mail[id].playerName[i] = gSaveBlock2Ptr->playerName[i];
            for (; i <= 5; i++)
                gSaveBlock1Ptr->mail[id].playerName[i] = CHAR_SPACE;
            gSaveBlock1Ptr->mail[id].playerName[i] = EOS;
            for (i = 0; i < 4; i++)
                gSaveBlock1Ptr->mail[id].trainerId[i] = gSaveBlock2Ptr->playerTrainerId[i];
            species = GetBoxMonData(&mon->box, MON_DATA_SPECIES);
            personality = GetBoxMonData(&mon->box, MON_DATA_PERSONALITY);
            gSaveBlock1Ptr->mail[id].species = SpeciesToMailSpecies(species, personality);
            gSaveBlock1Ptr->mail[id].itemId = itemId;
            SetMonData(mon, MON_DATA_MAIL, &id);
            SetMonData(mon, MON_DATA_HELD_ITEM, heldItem);
            return id;
        }
    }
    return 0xFF;
}

u16 SpeciesToMailSpecies(u16 species, u32 personality)
{
    if (species == SPECIES_UNOWN) {
        u32 mailSpecies = GetUnownLetterByPersonality(personality) + UNOWN_OFFSET;
        return mailSpecies;
    }
    return species;
}

u16 MailSpeciesToSpecies(u16 mailSpecies, u16 *unownLetter)
{
    u16 result;

    if (mailSpecies >= UNOWN_OFFSET && mailSpecies < (UNOWN_OFFSET + NUM_UNOWN_FORMS))
    {
        result = SPECIES_UNOWN;
        *unownLetter = mailSpecies - UNOWN_OFFSET;
    }
    else
    {
        result = mailSpecies;
    }
    return result;
}

u8 GiveMailToMon2(struct Pokemon *mon, struct Mail *mail)
{
    u8 heldItem[2];
    u16 itemId = mail->itemId;
    u8 mailId = GiveMailToMon(mon, itemId);

    if (mailId == 0xFF)
        return 0xFF;
    gSaveBlock1Ptr->mail[mailId] = *mail;
    SetMonData(mon, MON_DATA_MAIL, &mailId);
    heldItem[0] = itemId;
    heldItem[1] = itemId >> 8;

    SetMonData(mon, MON_DATA_HELD_ITEM, heldItem);

    return mailId;
}

static bool32 DummyMailFunc(void)
{
    return FALSE;
}

void TakeMailFromMon(struct Pokemon *mon)
{
    u8 heldItem[2];
    u8 mailId;

    if (MonHasMail(mon))
    {
        mailId = GetMonData(mon, MON_DATA_MAIL);
        gSaveBlock1Ptr->mail[mailId].itemId = ITEM_NONE;
        mailId = 0xFF;
        heldItem[0] = ITEM_NONE;
        heldItem[1] = ITEM_NONE << 8;
        SetMonData(mon, MON_DATA_MAIL, &mailId);
        SetMonData(mon, MON_DATA_HELD_ITEM, heldItem);
    }
}

void ClearMailItemId(u8 mailId)
{
    gSaveBlock1Ptr->mail[mailId].itemId = ITEM_NONE;
}

u8 TakeMailFromMon2(struct Pokemon *mon)
{
    u8 i, newMailId;
    u8 newHeldItem[2];

    newHeldItem[0] = ITEM_NONE;
    newHeldItem[1] = ITEM_NONE << 8;
    newMailId = 0xFF;
#ifdef FIRELEAF_DEFINITIVE
    if (!MonHasMail(mon))
        return 0xFF;
#endif
    for (i = PARTY_SIZE; i < MAIL_COUNT; i++)
    {
        if (gSaveBlock1Ptr->mail[i].itemId == ITEM_NONE)
        {
            memcpy(&gSaveBlock1Ptr->mail[i], &gSaveBlock1Ptr->mail[GetMonData(mon, MON_DATA_MAIL)], sizeof(struct Mail));
            gSaveBlock1Ptr->mail[GetMonData(mon, MON_DATA_MAIL)].itemId = ITEM_NONE;
            SetMonData(mon, MON_DATA_MAIL, &newMailId);
            SetMonData(mon, MON_DATA_HELD_ITEM, newHeldItem);
            return i;
        }
    }
    return 0xFF;
}

bool8 ItemIsMail(u16 itemId)
{
    switch (itemId)
    {
    case ITEM_ORANGE_MAIL:
    case ITEM_HARBOR_MAIL:
    case ITEM_GLITTER_MAIL:
    case ITEM_MECH_MAIL:
    case ITEM_WOOD_MAIL:
    case ITEM_WAVE_MAIL:
    case ITEM_BEAD_MAIL:
    case ITEM_SHADOW_MAIL:
    case ITEM_TROPIC_MAIL:
    case ITEM_DREAM_MAIL:
    case ITEM_FAB_MAIL:
    case ITEM_RETRO_MAIL:
        return TRUE;
    default:
        return FALSE;
    }
}
