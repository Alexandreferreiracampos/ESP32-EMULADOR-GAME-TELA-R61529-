from pathlib import Path
import re, shutil, datetime, sys
root=Path(__file__).resolve().parent
sketch=root/'nes_esp32'

def once(s, old, new):
    if s.count(old)!=1: raise RuntimeError('Trecho nao reconhecido: '+old[:80])
    return s.replace(old,new,1)

def patch(s):
    if '#include "audio_nes.h"' in s:
        if 'audioFrame();' not in s or 'audioStart(playfunc)' not in s: raise RuntimeError('Patch audio incompleto.')
        return s
    if 'NES V9 |' not in s: raise RuntimeError('Use o port.cpp V9 ou V11 (video V9).')
    s=once(s,'static uint32_t emuFrames=0;', '#include "audio_nes.h"\nstatic uint32_t emuFrames=0;')
    s=once(s,'extern "C" void arcade_count_emu_frame(void){ __atomic_add_fetch(&emuFrames,1u,__ATOMIC_RELAXED); }','extern "C" void arcade_count_emu_frame(void){ __atomic_add_fetch(&emuFrames,1u,__ATOMIC_RELAXED); audioFrame(); }')
    s=once(s,'void iniciarLCD(){','void iniciarLCD(){\n  pinMode(AUDIO_PIN,OUTPUT);digitalWrite(AUDIO_PIN,LOW);')
    s=once(s,'s->sample_rate=22050;s->bps=16;', 's->sample_rate=AUDIO_RATE;s->bps=16;')
    s=once(s,'void osd_setsound(void (*)(void*,int)){} // APU emulada, nenhuma saida I2S de audio','void osd_setsound(void (*playfunc)(void*,int)){audioStart(playfunc);}')
    s=once(s,'void osd_shutdown(){','void osd_shutdown(){audioStop();')
    s=s.replace('sem audio fisico','audio V12 GPIO5')
    s=s.replace('Serial.println("MENU: reiniciando");ESP.restart();','Serial.println("MENU: reiniciando");audioStop();ESP.restart();')
    return s

def main():
    p=sketch/'port.cpp'; core=sketch/'src'/'nes'/'nes.c'; header=sketch/'audio_nes.h'
    for f in (p,core):
        if not f.is_file():raise RuntimeError('Projeto nao encontrado: '+str(f))
    dup=[f.name for f in sketch.glob('port*.cpp') if f.name!='port.cpp']
    if dup:raise RuntimeError('Mova copias .cpp para fora do sketch: '+', '.join(dup))
    c=core.read_text(encoding='utf-8')
    if len(re.findall(r'\barcade_count_emu_frame\s*\(\s*\)\s*;',c))!=1:
        raise RuntimeError('Hook de quadros V5/V9 ausente. Execute MEDIR_CORE.bat da V5 antes de continuar.')
    old=p.read_text(encoding='utf-8'); new=patch(old)
    if new==old:
        if header.exists(): print('Audio ja instalado. Ajuste audio_nes.h se desejar.');return
        raise RuntimeError('Patch existe mas audio_nes.h ausente. Restaure o backup antes de reinstalar.')
    if header.exists():raise RuntimeError('audio_nes.h ja existe; mova para fora do sketch antes de instalar.')
    payload=root/'AUDIO_V12'/'audio_nes.h'
    if not payload.is_file():raise RuntimeError('Extraia todo o ZIP, incluindo AUDIO_V12.')
    backup=root/('BACKUP_ANTES_AUDIO_'+datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    backup.mkdir();shutil.copy2(p,backup/p.name)
    shutil.copy2(payload,header)
    try:p.write_text(new,encoding='utf-8')
    except Exception:
        header.unlink(missing_ok=True);shutil.copy2(backup/p.name,p);raise
    print('OK: audio V12 instalado em '+('V11 Wi-Fi/menu' if 'NES_MENU_V11' in new else 'V9'))
    print('Backup:',backup)
    print('AUDIO_MODO=1: teste curto com 1N4004. Modo 2 exige diodo rapido.')
    print('Compile sem apagar Flash. Nao altere particoes.')
if __name__=='__main__':
    try:main()
    except Exception as e:print('ERRO:',e);sys.exit(1)
