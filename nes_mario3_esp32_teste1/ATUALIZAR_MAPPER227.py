from pathlib import Path
import re, shutil, sys, datetime

root = Path(__file__).resolve().parent
sketch = root / 'nes_esp32'
nes = sketch / 'src' / 'nes'

def once(s, old, new, label):
    if s.count(old) != 1:
        raise RuntimeError(f'{label}: codigo diferente do esperado. Nenhum arquivo foi alterado.')
    return s.replace(old,new,1)

def read(p):
    return p.read_text(encoding='utf-8')

def main():
    rom = nes/'nes_rom.c'; mmc = nes/'mmclist.c'; ppu = nes/'nes_ppu.c'
    ino = sketch/'nes_esp32.ino'; part = sketch/'partitions.csv'
    mapper = nes/'map227.c'; uploader = root/'ENVIAR_ROM.py'; bat = root/'2_ENVIAR_ROM.bat'
    if not all(p.is_file() for p in (rom,mmc,ppu,ino,part,sketch/'port.cpp')):
        raise RuntimeError('Extraia os arquivos na pasta do projeto JA FUNCIONAL, que contem nes_esp32/src/nes.')
    changes = {}
    s = read(rom)
    if 'arcade_rom_contains' not in s or 'arcade_rom_data' not in s:
        raise RuntimeError('Core original sem mapeamento Flash. Use a pasta que ja roda Mario 3.')
    if 'ESP32_CHR_RAM_V3' not in s:
        s = once(s, '    if (!p || !c || (r->flags & ROM_FLAG_TRAINER)) return -1;\n    r->rom = (uint8 *)arcade_rom_data(16, p);\n    r->vrom = (uint8 *)arcade_rom_data(16+p, c);\n    return (r->rom && r->vrom) ? 0 : -1;', '''    /* ESP32_CHR_RAM_V3: PRG/CHR-ROM in flash; CHR-RAM allocated only when needed. */
    if (!p || (r->flags & ROM_FLAG_TRAINER)) return -1;
    r->rom = (uint8 *)arcade_rom_data(16, p);
    if (!r->rom) return -1;
    if (c) {
        r->vrom = (uint8 *)arcade_rom_data(16+p, c);
        return r->vrom ? 0 : -1;
    }
    r->vram = NOFRENDO_MALLOC(VRAM_LENGTH);
    if (!r->vram) return -1;
    memset(r->vram, 0, VRAM_LENGTH);
    return 0;''', 'nes_rom.c')
        changes[rom] = s
    s = read(mmc)
    if '&map227_intf' not in s:
        s = once(s,'extern mapintf_t map231_intf;', 'extern mapintf_t map231_intf;\nextern mapintf_t map227_intf;', 'mmclist extern')
        s = once(s,'&map231_intf,', '&map231_intf,\n        &map227_intf,', 'mmclist table')
        changes[mmc] = s
    if mapper.exists() and 'Mapper 227 - ESP32 NES project' not in read(mapper):
        raise RuntimeError('map227.c ja existe com outro conteudo. Nao sobrescrito.')
    changes[mapper] = read(root/'map227.c')
    s = read(ppu)
    if 'ESP32_FLASH_CHR_V3' not in s:
        s = once(s,'void ppu_write(uint32 address, uint8 value)', '/* ESP32_FLASH_CHR_V3: do not write through a pointer into mapped ROM. */\nextern bool arcade_rom_contains(const void *p);\nvoid ppu_write(uint32 address, uint8 value)', 'PPU write function')
        s = once(s,'PPU_MEM(ppu.vaddr) = 0xFF;', 'if (!arcade_rom_contains(&PPU_MEM(ppu.vaddr))) PPU_MEM(ppu.vaddr) = 0xFF;', 'PPU write during render')
        s = once(s,'PPU_MEM(addr) = value;', 'if (!arcade_rom_contains(&PPU_MEM(addr))) PPU_MEM(addr) = value;', 'PPU normal write')
        changes[ppu] = s
    s = read(ino)
    if 'MAX_ROM=0x90000' not in s:
        s = once(s,'MAX_ROM=0x80000','MAX_ROM=0x90000','limite ROM')
        s = once(s,'if((h[7]&0x0c)!=0 || (h[6]&4) || !h[4] || !h[5] || (mapper!=0 && mapper!=4) || size!=f.size()) return false;', '''bool supported = mapper==0 || mapper==1 || mapper==2 || mapper==3 || mapper==4 || mapper==7 || mapper==66 || mapper==227;
  if((h[7]&0x0f)!=0 || (h[6]&4) || !h[4] || !supported || size!=f.size()) return false;
  if((mapper==3 || mapper==4 || mapper==66) && !h[5]) return false;
  if((mapper==7 || mapper==66 || mapper==227) && h[4]<2) return false;
  if(mapper==227 && (h[4]!=32 || h[5]!=0)) return false;''','validacao ROM')
        s = s.replace('// Escopo inicial: iNES 1, NROM e MMC3 com CHR-ROM, sem trainer.','// iNES 1, mappers habilitados; CHR-RAM simples, sem trainer.')
        s = once(s,'  LittleFS.remove(TEMP_PATH);\n  File f=LittleFS.open(TEMP_PATH,"w");', '''  const esp_partition_t *rompart=esp_partition_find_first(ESP_PARTITION_TYPE_DATA,(esp_partition_subtype_t)0x40,"nesrom");
  if(!rompart || rompart->size<MAX_ROM){Serial.println("ERR PARTITION: grave a tabela nova");return false;}
  LittleFS.remove(TEMP_PATH);
  File f=LittleFS.open(TEMP_PATH,"w");''','receber ROM')
        changes[ino] = s
    s = read(part)
    old = 'factory,app,factory,0x10000,0x200000,\nnesrom,data,0x40,0x210000,0x80000,'
    new = 'factory,app,factory,0x10000,0x1f0000,\nnesrom,data,0x40,0x200000,0x90000,'
    if new not in s:
        changes[part] = once(s,old,new,'tabela de particoes')
    changes[uploader] = read(root/'ENVIAR_ROM_V3.py')
    changes[bat] = read(root/'2_ENVIAR_ROM_V3.bat').replace('ENVIAR_ROM_V3.py','ENVIAR_ROM.py')
    backup = root/('BACKUP_ANTES_227_'+datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    for p in changes:
        if p.exists():
            dest = backup/p.relative_to(root)
            dest.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(p,dest)
    for p,contents in changes.items():
        p.write_text(contents,encoding='utf-8')
        print('OK:',p.relative_to(root))
    print('BACKUP:',backup)
    print('ATUALIZADO. Nao execute 1_PREPARAR_CORE.bat. Compile e grave o sketch.')

if __name__=='__main__':
    try: main()
    except Exception as e:
        print('ERRO:',e);sys.exit(1)
