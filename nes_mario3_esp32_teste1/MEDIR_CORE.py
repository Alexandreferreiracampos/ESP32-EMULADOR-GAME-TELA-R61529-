from pathlib import Path
import re
import sys

p=Path(__file__).resolve().parent/'nes_esp32'/'src'/'nes'/'nes.c'
try:
    raw=p.read_bytes()
    s=raw.decode('utf-8')
    if 'arcade_count_emu_frame' in s:
        if s.count('arcade_count_emu_frame') != 2:
            raise RuntimeError('Marcador inesperado. Nenhum arquivo alterado.')
        print('Medicao ja instalada.')
        sys.exit(0)
    start=re.search(r'(?m)^static void nes_renderframe\(bool draw_flag\)[ \t]*\r?\n\{',s)
    if not start: raise RuntimeError('Funcao nes_renderframe nao reconhecida.')
    end=re.search(r'(?m)^static void system_video\(bool draw\)',s[start.end():])
    if not end: raise RuntimeError('Fim da funcao nao reconhecido.')
    i=start.start(); j=start.end()+end.start()
    body=s[i:j]
    marker=list(re.finditer(r'(?m)^([ \t]*)nes\.scanline[ \t]*=[ \t]*0;[ \t]*(\r?\n)(?=[ \t]*\})',body))
    if len(marker)!=1: raise RuntimeError('Final do quadro nao reconhecido.')
    m=marker[0]; nl=m.group(2)
    body=body[:m.end()]+m.group(1)+'arcade_count_emu_frame();'+nl+body[m.end():]
    out=s[:i]+'extern void arcade_count_emu_frame(void);'+nl+body+s[j:]
    backup=p.with_name('nes.c.v5.bak')
    if backup.exists(): raise RuntimeError('Backup ja existe. Nenhuma alteracao feita.')
    backup.write_bytes(raw)
    p.write_bytes(out.encode('utf-8'))
    print('OK: medicao de quadros NES instalada. Recompile o firmware.')
    print('Para voltar a V4, restaure nes.c.v5.bak para nes.c e o port.cpp V4.')
except Exception as e:
    print('ERRO:',e)
    sys.exit(1)
