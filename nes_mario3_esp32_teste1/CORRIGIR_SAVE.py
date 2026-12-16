from pathlib import Path
import datetime, shutil, sys
root=Path(__file__).resolve().parent
sketch=root/'nes_esp32'
try:
    port=sketch/'port.cpp'; pause=sketch/'pause_nes.h'
    if not port.is_file() or not pause.is_file(): raise RuntimeError('Extraia os arquivos na pasta principal que contem nes_esp32 (V13 instalada).')
    s=port.read_text(encoding='utf-8-sig')
    required=['NES_PAUSE_V13','snapBlocks','snapLines','slotFree','asyncEnabled','SNAP_ROWS','SNAP_BLOCKS','#include "pause_nes.h"']
    if not all(x in s for x in required): raise RuntimeError('port.cpp nao corresponde a V13 esperada; nenhuma alteracao feita.')
    old=pause.read_text(encoding='utf-8-sig')
    if 'V13.1 SAVE RAM' in old: print('Correcao ja instalada.');sys.exit(0)
    if not all(x in old for x in ['RAM insuficiente para salvar','static void pauseMenu()','state_save()','state_load()']): raise RuntimeError('pause_nes.h nao reconhecido; nenhuma alteracao feita.')
    backup=root/('BACKUP_SAVE_V13_'+datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    backup.mkdir();shutil.copy2(pause,backup/'pause_nes.h')
    new=(root/'SAVE_V13_1'/'pause_nes.h').read_bytes()
    tmp=pause.with_suffix('.h.tmp');tmp.write_bytes(new);tmp.replace(pause)
    print('OK: V13.1 instalada. Backup:',backup)
    print('Compile e grave sem alterar particoes ou apagar a Flash.')
except Exception as e:
    print('ERRO:',e);sys.exit(1)
