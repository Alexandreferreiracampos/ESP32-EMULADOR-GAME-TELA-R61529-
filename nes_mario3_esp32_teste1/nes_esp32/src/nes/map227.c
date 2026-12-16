/* Mapper 227 - ESP32 NES project, new implementation.
 * Uses the Nofrendo mapper interface (LGPL-2.0).
 * Address latch layout: NESdev INES Mapper 227.
 * https://www.nesdev.org/wiki/INES_Mapper_227
 * Experimental: no DIP switch variants or save-state register support.
 */
#include "../noftypes.h"
#include "nes_mmc.h"
#include "nes_ppu.h"

static void mapper227_write(uint32 addr, uint8 value)
{
    unsigned bank = ((addr & 0x007c) >> 2) | ((addr & 0x0100) >> 3);
    unsigned low = bank, high = bank;
    (void)value;
    if (addr & 1) {
        low &= ~1u;
        high = low | 1u;
    }
    if (!(addr & 0x80)) {
        /* Fixed upper bank within selected 128 KiB group. */
        high = (bank & ~7u) | ((addr & 0x200) ? 7u : 0u);
    }
    mmc_bankrom(16, 0x8000, (int)low);
    mmc_bankrom(16, 0xc000, (int)high);
    if (addr & 2) ppu_mirror(0, 0, 1, 1);
    else ppu_mirror(0, 1, 0, 1);
}

static void mapper227_init(void)
{
    mapper227_write(0x8000, 0);
}

static map_memwrite mapper227_writes[] = {
    {0x8000, 0xffff, mapper227_write},
    {(uint32)-1, (uint32)-1, 0}
};

mapintf_t map227_intf = {
    227, "Mapper 227 multicart", mapper227_init,
    0, 0, 0, 0, 0, mapper227_writes, 0
};
