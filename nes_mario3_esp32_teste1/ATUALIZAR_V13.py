from pathlib import Path
import re, shutil, datetime, sys
root=Path(__file__).resolve().parent
sketch=root/'nes_esp32'

def once(s,a,b):
    if s.count(a)!=1: raise RuntimeError('Trecho nao reconhecido: '+a[:100])
    return s.replace(a,b,1)

def patch_port(s):
    if 'NES_PAUSE_V13' in s: raise RuntimeError('V13 ja instalada; nao execute novamente.')
    if 'NES V9 |' not in s or 'NES_MENU_V11' not in s: raise RuntimeError('Necessario port.cpp V11 com motor V9. Nao alterei o projeto.')
    # A V12 tem audio instalado; tambem aceita V11 sem audio.
    if '#include "audio_nes.h"' not in s:
        s=once(s,'static uint32_t emuFrames=0;', '#include "audio_nes.h"\nstatic uint32_t emuFrames=0;')
        s=once(s,'__atomic_add_fetch(&emuFrames,1u,__ATOMIC_RELAXED); }','__atomic_add_fetch(&emuFrames,1u,__ATOMIC_RELAXED); audioFrame(); }')
        s=once(s,'s->sample_rate=22050;s->bps=16;','s->sample_rate=AUDIO_RATE;s->bps=16;')
        s=once(s,'void osd_setsound(void (*)(void*,int)){} // APU emulada, nenhuma saida I2S de audio','void osd_setsound(void (*playfunc)(void*,int)){audioStart(playfunc);}')
        s=once(s,'void osd_shutdown(){','void osd_shutdown(){audioStop();')
    else:
        if 'audioFrame();' not in s or 'audioStart(playfunc)' not in s:raise RuntimeError('Audio V12 modificado; nao reconhecido.')
        s=s.replace('  pinMode(AUDIO_PIN,OUTPUT);digitalWrite(AUDIO_PIN,LOW);\n','')
    s=once(s,'#include <Arduino.h>','#include <Arduino.h>\n#include <Preferences.h>\n#include <stdio.h>')
    s=once(s,'#include "src/nes/nesinput.h"','#include "src/nes/nesinput.h"\n#include "src/nes/nesstate.h"')
    s,n=re.subn(r'static constexpr int MODO_TELA\s*=\s*(\d+)\s*;',r'static int MODO_TELA=\1;',s,count=1)
    if n!=1:raise RuntimeError('Modo de tela nao reconhecido')
    for key in ('OUT_W','OUT_H','OUT_X'):
        s=once(s,'static constexpr int '+key+'=','static int '+key+'=')
    s=once(s,'static_assert(MODO_TELA>=0 && MODO_TELA<=9, "Modo de tela invalido");','')
    s=once(s,'static esp_timer_handle_t nesTimer=nullptr;','static esp_timer_handle_t nesTimer=nullptr;\nstatic uint64_t nesTimerPeriod=1000000ULL/60;')
    # Keeping all V9 DMA buffers and the specialized IRAM 384-pixel conversion.
    old='''  for(int x=0;x<OUT_W;x++)xmap[x]=(x*WNES)/OUT_W;
  for(int y=0;y<OUT_H;y++)ymap[y]=(y*HNES)/OUT_H;'''
    s=once(s,old,'  setDisplayMode(MODO_TELA);')
    s=once(s,'void iniciarLCD(){','''// NES_PAUSE_V13: runtime settings; change only with the LCD worker idle.
static void setDisplayMode(int mode){
  static const int widths[]={256,426,480,341,320,360,384,352,336,344};
  static const int heights[]={240,320,320,320,240,270,288,264,252,258};
  if(mode<0||mode>9)mode=6;
  MODO_TELA=mode;OUT_W=widths[mode];OUT_H=heights[mode];
  OUT_X=(LCD_W-OUT_W)/2;OUT_Y=(LCD_H-OUT_H)/2;
  for(int x=0;x<OUT_W;x++)xmap[x]=(x*WNES)/OUT_W;
  for(int y=0;y<OUT_H;y++)ymap[y]=(y*HNES)/OUT_H;
}
static void readSettings(){
  Preferences p;if(!p.begin("nes-v13",true))return;
  setDisplayMode(p.getUChar("mode",MODO_TELA));AUDIO_VOLUME=min(100,(int)p.getUChar("volume",50));p.end();
}
static void writeSettings(){
  Preferences p;if(!p.begin("nes-v13",false)){Serial.println("V13: NVS indisponivel");return;}
  size_t a=p.putUChar("mode",MODO_TELA),b=p.putUChar("volume",AUDIO_VOLUME);p.end();
  Serial.printf("V13 CONFIG | modo %d | volume %d | NVS %s\\n",MODO_TELA,AUDIO_VOLUME,(a&&b)?"OK":"ERRO");
}
static void prepareSaveName();
void iniciarLCD(){''')
    s=once(s,'  snprintf(romPath,sizeof(romPath),"/littlefs%s",path);','  snprintf(romPath,sizeof(romPath),"/littlefs%s",path);\n  readSettings();prepareSaveName();')
    s=s.replace('audio V12 GPIO5','audio V13 MAX98357A opcional').replace('sem audio fisico','audio V13 MAX98357A opcional')
    s=s.replace('CIMA + START 2s: voltar','CIMA + START: pausa')
    s=once(s,'static void timerCallback(void*){if(tickFn)tickFn();}', '#include "pause_nes.h"\nstatic void timerCallback(void*){if(tickFn)tickFn();}')
    s=once(s,'  return esp_timer_start_periodic(nesTimer,1000000ULL/frequency)==ESP_OK?0:-1;', '  nesTimerPeriod=1000000ULL/frequency;\n  return esp_timer_start_periodic(nesTimer,nesTimerPeriod)==ESP_OK?0:-1;')
    start=s.index('  // Retorno limpo ao menu,')
    end=s.index('  bool chord=',start)
    s=s[:start]+'''  // CIMA + START: abre o menu sem enviar este acorde ao jogo.
  bool up=digitalRead(39)==LOW;
  static bool pauseHeld=false;static uint32_t pauseSince=0;
  if(start&&up){
    if(!pauseHeld){pauseHeld=true;pauseSince=millis();}
  }else pauseHeld=false;
  bool pauseNow=pauseHeld&&millis()-pauseSince>=650;
  if(pauseHeld){start=false;up=false;}
'''+s[end:]
    s=once(s,'digitalRead(39)==LOW&&!down};','up&&!down};')
    marker='  for(unsigned i=0;i<sizeof(keys)/sizeof(keys[0]);i++){if(v[i]!=keys[i].previous){keyEvent(keys[i].event,v[i]);keys[i].previous=v[i];}}'
    s=once(s,marker,marker+'''
  if(pauseNow){
    for(auto &k:keys){if(k.previous){keyEvent(k.event,false);k.previous=false;}}
    if(prevSelect){keyEvent(event_joypad1_select,false);prevSelect=false;}
    if(prevDown){keyEvent(event_joypad1_down,false);prevDown=false;}
    pauseMenu();pauseHeld=false;
  }''')
    s=once(s,"char *osd_newextension(char *s,char *ext){char *p=strrchr(s,'.');if(p)strcpy(p,ext);return s;}",'''char *osd_newextension(char *s,char *ext){
  if(saveOverride && !strcmp(ext,".ss0")){strncpy(s,saveOverride,PATH_MAX);s[PATH_MAX-1]=0;return s;}
  char *p=strrchr(s,'.');if(p)strcpy(p,ext);return s;
}''')
    return s

def patch_snss(s):
    if 'V13_SNSS' in s:raise RuntimeError('SNSS ja modificado')
    a=s.index('SNSS_CloseFile(SNSS_FILE **snssFile)'); start=s.index('{',a); end=s.index('\n}',start)+2
    s=s[:start]+'''{
   /* V13_SNSS: tolerate open/write failures; release temporary RAM after each save. */
   SNSS_RETURN_CODE rc = SNSS_OK;
   if (snssFile && *snssFile && (*snssFile)->fp) {
      if (SNSS_OPEN_WRITE == (*snssFile)->mode) {
         if (fseek((*snssFile)->fp, 0, SEEK_SET) != 0 || SNSS_WriteFileHeader(*snssFile) != SNSS_OK)
            rc = SNSS_CLOSE_FAILED;
      }
      if (fclose((*snssFile)->fp) != 0) rc = SNSS_CLOSE_FAILED;
      (*snssFile)->fp = NULL;
   }
   if (snssFileBlock) { NOFRENDO_FREE(snssFileBlock); snssFileBlock = NULL; }
   if (blockBytes) { NOFRENDO_FREE(blockBytes); blockBytes = NULL; }
   if (snssFile) *snssFile = NULL;
   return rc;
}'''+s[end:]
    # The upstream loader uses unaligned casts. memcpy avoids Xtensa alignment faults.
    s=once(s,'#include "libsnss.h"','''#include "libsnss.h"
static unsigned int v13_load32(const void *p) { unsigned int v; memcpy(&v,p,sizeof(v)); return v; }
static unsigned short v13_load16(const void *p) { unsigned short v; memcpy(&v,p,sizeof(v)); return v; }''')
    s,n=re.subn(r'\*\(\(unsigned (int|short) \*\)\s*([^\n]+?)\)',lambda m:('v13_load32' if m[1]=='int' else 'v13_load16')+'('+m[2]+')',s)
    if n<6:raise RuntimeError('Leituras SNSS nao reconhecidas')
    s,n=re.subn(r'(blockBytes = NOFRENDO_MALLOC\(BASE_BLOCK_LENGTH\);\s*\n\s*\})',r'\1\n    if (!blockBytes) return SNSS_OUT_OF_MEMORY;',s)
    if n<2:raise RuntimeError('Alocacao SNSS nao reconhecida')
    return s

def patch_state(s):
    # Always include SRAM, even when zero, so load clears stale bytes.
    a=s.index('   /* Check to see if any SRAM was written to */')
    b=s.index('   if (state->rominfo->sram_banks > 8)',a)
    s=s[:a]+'   if (!state->rominfo->sram || sram_length <= 0)\n      return -1;\n\n'+s[b:]
    s=once(s,'   int i;\n   bool written = false;\n   int sram_length;','   int sram_length;')
    # Native SNSS previously omitted APU enable register on restore.
    s=once(s,'for (i = 0; i < 0x15; i++)','for (i = 0; i <= 0x15; i++)')
    s=once(s,'if (i != 0x13) /* do NOT trigger OAM DMA! */','if (i != 0x14) /* do not write the OAM DMA register */')
    return s

def main():
    port=sketch/'port.cpp'; snss=sketch/'src/libsnss/libsnss.c'; state=sketch/'src/nes/nesstate.c'; core=sketch/'src/nes/nes.c'; ino=sketch/'nes_esp32.ino'
    for f in (port,snss,state,core,ino,sketch/'src/nes/nesstate.h'):
        if not f.is_file():raise RuntimeError('Arquivo necessario ausente: '+str(f))
    if 'GameManager' not in ino.read_text(encoding='utf-8'):raise RuntimeError('Instale V11 Wi-Fi/menu primeiro.')
    if 'arcade_count_emu_frame();' not in core.read_text(encoding='utf-8'):raise RuntimeError('Hook V5/V9 de quadros ausente.')
    duplicates=[x.name for x in sketch.glob('port*.cpp') if x.name!='port.cpp']
    if duplicates:raise RuntimeError('Remova copias .cpp do sketch: '+', '.join(duplicates))
    changes={port:patch_port(port.read_text(encoding='utf-8')),snss:patch_snss(snss.read_text(encoding='utf-8')),state:patch_state(state.read_text(encoding='utf-8'))}
    for name in ('audio_nes.h','pause_nes.h'):
        changes[sketch/name]=(root/'V13'/name).read_text(encoding='utf-8')
    backup=root/('BACKUP_V13_'+datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'));backup.mkdir()
    for f in changes:
        if f.exists():
            b=backup/f.relative_to(sketch);b.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(f,b)
    try:
        for f,s in changes.items():f.write_text(s,encoding='utf-8')
    except Exception:
        for f in changes:
            b=backup/f.relative_to(sketch)
            if b.exists():shutil.copy2(b,f)
            else:f.unlink(missing_ok=True)
        raise
    print('OK V13: pausa, configuracoes, save experimental e I2S opcional.')
    print('Backup:',backup)
    print('Desconecte BC337 do GPIO5. Audio I2S vem DESATIVADO.')
    print('Compile sem alterar particoes ou apagar Flash.')
if __name__=='__main__':
    try:main()
    except Exception as e:print('ERRO:',e);sys.exit(1)
