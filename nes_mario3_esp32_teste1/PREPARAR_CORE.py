"""Download and patch the upstream LGPL Nofrendo core into this sketch."""
import io, re, shutil, sys, urllib.request, zipfile
from pathlib import Path
root=Path(__file__).resolve().parent
sketch=root/'nes_esp32'
url='https://codeload.github.com/moononournation/arduino-nofrendo/zip/refs/heads/master'
# Optionally pass a locally downloaded original GitHub ZIP as argument.
blob=Path(sys.argv[1]).read_bytes() if len(sys.argv)>1 else urllib.request.urlopen(url,timeout=60).read()
z=zipfile.ZipFile(io.BytesIO(blob)); stage=root/'_core_stage'
if stage.exists(): shutil.rmtree(stage)
stage.mkdir()
for name in z.namelist():
    bits=name.split('/')
    if len(bits)>2 and bits[1]=='src' and not name.endswith('/'):
        rel=Path(*bits[2:]); assert '..' not in rel.parts
        p=stage/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(z.read(name))
    elif len(bits)==2 and bits[1] in ('COPYING.LGPL','AUTHORS','README','README.md'):
        (root/('NOFRENDO_'+bits[1])).write_bytes(z.read(name))
p=stage/'nes'/'nes_rom.c'; s=p.read_text(encoding='utf-8')
# Preserve all upstream license notices. Replace only the PRG/CHR loader and its ownership checks.
start=s.index('static int rom_loadrom('); end=s.index('/* If we\'ve got a VS.',start)
s=s[:start]+'''/* ESP32 adaptation: immutable iNES PRG/CHR read directly from mapped flash. */
extern const uint8 *arcade_rom_data(size_t offset, size_t size);
extern bool arcade_rom_contains(const void *p);
static int rom_loadrom(FILE *fp, rominfo_t *r)
{
    (void)fp;
    size_t p = (size_t)r->rom_banks * ROM_BANK_LENGTH;
    size_t c = (size_t)r->vrom_banks * VROM_BANK_LENGTH;
    if (!p || !c || (r->flags & ROM_FLAG_TRAINER)) return -1;
    r->rom = (uint8 *)arcade_rom_data(16, p);
    r->vrom = (uint8 *)arcade_rom_data(16+p, c);
    return (r->rom && r->vrom) ? 0 : -1;
}

'''+s[end:]
for field in ['rom','vrom']:
    old=f'if ((*rominfo)->{field})'; new=f'if ((*rominfo)->{field} && !arcade_rom_contains((*rominfo)->{field}))'
    if s.count(old)!=1: raise RuntimeError('unexpected free code '+field)
    s=s.replace(old,new)
p.write_text(s,encoding='utf-8')
# Ensure the core yields when ahead of its timer so the idle watchdog is serviced.
p=stage/'nes'/'nes.c';s=p.read_text(encoding='utf-8'); s='#include <freertos/FreeRTOS.h>\n#include <freertos/task.h>\n'+s
old='''         nes_renderframe(true);
         system_video(true);
      }
   }
}'''
new='''         nes_renderframe(true);
         system_video(true);
      }
      else { vTaskDelay(1); }
      // Give the idle task a chance even if rendering falls behind.
      static unsigned yield_count = 0;
      if ((++yield_count & 15) == 0) vTaskDelay(1);
   }
}'''
if s.count(old)!=1: raise RuntimeError('Unexpected NES main loop; upstream changed.')
s=s.replace(old,new);p.write_text(s,encoding='utf-8')
# Catch framebuffer allocation failure before entering emulation.
p=stage/'nofrendo.c';s=p.read_text(encoding='utf-8');old='vid_setmode(NES_SCREEN_WIDTH, NES_SCREEN_HEIGHT);'
if s.count(old)!=1:raise RuntimeError('Unexpected vid_setmode call')
s=s.replace(old,'if (vid_setmode(NES_SCREEN_WIDTH, NES_SCREEN_HEIGHT)) return -1;');p.write_text(s,encoding='utf-8')
# Fix old bitmap size rounding (safe even with an odd pitch).
p=stage/'bitmap.c';s=p.read_text(encoding='utf-8');s=s.replace('((pitch * height) + 3) & 0xFFFFFFF8','(((pitch + 3) & ~3) * height) + 4');p.write_text(s,encoding='utf-8')
# Install only after the required patch checks succeeded.
dest=sketch/'src'
if dest.exists(): shutil.rmtree(dest)
shutil.move(str(stage),str(dest))
print('CORE PREPARADO:',dest)
