#include <Arduino.h>
#include <Preferences.h>
#include <stdio.h>
#define LGFX_USE_V1
#include <LovyanGFX.hpp>
#include <esp_attr.h>
#include <esp_timer.h>
#include <esp_heap_caps.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <freertos/semphr.h>
#include <stdlib.h>
#include <string.h>
extern "C" {
#include "src/noftypes.h"
#include "src/nofrendo.h"
#include "src/osd.h"
#include "src/event.h"
#include "src/log.h"
#include "src/nofconfig.h"
#include "src/nes/nes.h"
#include "src/nes/nesinput.h"
#include "src/nes/nesstate.h"
}
// 20 MHz ja funcionou no equipamento. Se houver artefatos, teste 10 MHz.
static constexpr uint32_t LCD_HZ=20000000;
// true: janela unica + writePixelsDMA; false: pushImageDMA por bloco.
static constexpr bool STREAM_CONTINUO=true;
// V9: false retorna ao video sincrono da V5.
static constexpr bool VIDEO_DUAL_CORE=true;
class RunnerLCD : public lgfx::LGFX_Device {
  lgfx::Bus_Parallel8 lcdBus;
  lgfx::Panel_R61529 panel;
public:
  RunnerLCD() {
    auto bc=lcdBus.config();
    bc.i2s_port=I2S_NUM_0;
    bc.freq_write=LCD_HZ;
    bc.pin_wr=26; bc.pin_rd=-1; bc.pin_rs=27;
    bc.pin_d0=13; bc.pin_d1=14; bc.pin_d2=16; bc.pin_d3=17;
    bc.pin_d4=18; bc.pin_d5=19; bc.pin_d6=21; bc.pin_d7=22;
    lcdBus.config(bc);
    panel.setBus(&lcdBus);
    auto pc=panel.config();
    pc.pin_cs=23; pc.pin_rst=25; pc.pin_busy=-1;
    pc.memory_width=pc.panel_width=320;
    pc.memory_height=pc.panel_height=480;
    pc.offset_x=pc.offset_y=pc.offset_rotation=0;
    pc.readable=false; pc.invert=false; pc.rgb_order=true;
    pc.dlen_16bit=false; pc.bus_shared=false;
    panel.config(pc);
    setPanel(&panel);
  }
  void clockHz(uint32_t hz) { waitDMA(); lcdBus.setClock(hz); }
};
static RunnerLCD display;
static RunnerLCD *gfx=&display;

// 0 = tamanho original; 1 = formato TV 4:3; 2 = tela cheia;
// 3 = proporcao exata dos pixels da imagem NES.
// 4 = 320x240 (4:3, desempenho); 5 = 360x270 (4:3, intermediario);
// 6 = 384x288; 7 = 352x264; 8 = 336x252; 9 = 344x258 (todos 4:3).
static int MODO_TELA=1;
static constexpr int LCD_W=480, LCD_H=320;
static int OUT_W=MODO_TELA==0?256:MODO_TELA==1?426:MODO_TELA==2?480:MODO_TELA==3?341:MODO_TELA==4?320:MODO_TELA==5?360:MODO_TELA==6?384:MODO_TELA==7?352:MODO_TELA==8?336:344;
static int OUT_H=(MODO_TELA==0||MODO_TELA==4)?240:MODO_TELA==5?270:MODO_TELA==6?288:MODO_TELA==7?264:MODO_TELA==8?252:MODO_TELA==9?258:320;
static int OUT_X=(LCD_W-OUT_W)/2, OUT_Y=(LCD_H-OUT_H)/2;
// Comparar primeiro com os mesmos blocos de 8 da V7/V8.
static constexpr int STRIP_H=8; // testar 16 separadamente, se desejado
// 0 = algoritmo V7; 1 = stores de 16 bits; 2 = stores alinhados de 32 bits.
// Os algoritmos 1 e 2 especializados se aplicam a 384x288 (modo 6).
static constexpr int EXPAND_ALGO=2;
static_assert(EXPAND_ALGO>=0 && EXPAND_ALGO<=2,"Algoritmo invalido");
static_assert(STRIP_H>0 && STRIP_H<=16,"Bloco invalido");

// Dois buffers de RAM interna. Com 8 linhas e 480 colunas: 15360 bytes.
// Enquanto o DMA envia um bloco, a CPU prepara o outro.
static DMA_ATTR uint16_t pixels[2][LCD_W*STRIP_H] __attribute__((aligned(4)));
static uint8_t xmap[LCD_W], ymap[LCD_H];
static uint16_t palette[256];
static uint16_t paletteDMA[256];
#include "audio_nes.h"
static uint32_t emuFrames=0;
// Chamado apenas se o instalador opcional de medicao do core for executado.
extern "C" void arcade_count_emu_frame(void){ __atomic_add_fetch(&emuFrames,1u,__ATOMIC_RELAXED); audioFrame(); }
static uint32_t readEmuFrames(){return __atomic_load_n(&emuFrames,__ATOMIC_RELAXED);}
static uint32_t skippedBusy=0;
static uint32_t readSkipped(){return __atomic_load_n(&skippedBusy,__ATOMIC_RELAXED);}
static constexpr bool BOTAO_B=false; // true apenas com GPIO36 ligado e pull-up externo
static constexpr int WNES=256,HNES=240;
static esp_timer_handle_t nesTimer=nullptr;
static uint64_t nesTimerPeriod=1000000ULL/60;
static void (*tickFn)()=nullptr;
static char configPath[]="/littlefs/nofrendo.cfg";
static char romPath[96]="/littlefs/mario.nes";
static bitmap_t *surface=nullptr;
static uint8_t dummy[4];
// Uma copia indexada (8 bpp), dividida em 8 blocos de 7680 bytes.
// O bitmap original pertence ao core NES e nunca e lido pelo outro nucleo.
static constexpr int SNAP_ROWS=30, SNAP_BLOCKS=HNES/SNAP_ROWS;
static_assert(HNES%SNAP_ROWS==0,"snapshot rows");
static uint8_t *snapBlocks[SNAP_BLOCKS]={};
static const uint8_t *snapLines[HNES]={};
static uint16_t snapPalette[256];
static SemaphoreHandle_t slotFree=nullptr, frameReady=nullptr;
static bool workerTried=false, asyncEnabled=false;
static void waitVideoIdle(){
  if(asyncEnabled){xSemaphoreTake(slotFree,portMAX_DELAY);xSemaphoreGive(slotFree);}
}
// NES_PAUSE_V13: runtime settings; change only with the LCD worker idle.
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
  Serial.printf("V13 CONFIG | modo %d | volume %d | NVS %s\n",MODO_TELA,AUDIO_VOLUME,(a&&b)?"OK":"ERRO");
}
static void prepareSaveName();
void iniciarLCD(){
  pinMode(32,OUTPUT);digitalWrite(32,HIGH);
  gfx->begin();gfx->setRotation(1);gfx->setColorDepth(16);gfx->setSwapBytes(true);
  gfx->fillScreen(0);
  setDisplayMode(MODO_TELA);
}
void telaMensagem(const char *s){waitVideoIdle();gfx->fillScreen(0);gfx->setTextColor(0xffff);gfx->setTextSize(2);gfx->setCursor(10,20);gfx->println(s);}
// NES_MENU_V11: interface do menu. So chamada antes de iniciar o emulador.
void telaMenu(const char *const *names,int count,int selected,const char *network,unsigned freeKiB){
  constexpr uint16_t bg=0x0862, panelBg=0x1925, cyan=0x5EFF, text=0xFFFF, muted=0xBDF7;
  gfx->fillScreen(bg);
  gfx->fillRect(0,0,480,48,panelBg);
  gfx->setTextSize(3);gfx->setTextColor(cyan,panelBg);gfx->setCursor(12,12);gfx->print("NES ESP32");
  gfx->setTextSize(2);gfx->setTextColor(muted,panelBg);gfx->setCursor(290,16);gfx->printf("%d jogos",count);
  if(!count){
    gfx->setTextColor(text,bg);gfx->setCursor(12,85);gfx->println("Nenhum jogo instalado");
    gfx->setCursor(12,115);gfx->println("Envie uma ROM pelo Wi-Fi.");
  }else{
    int first=(selected/6)*6;
    for(int i=first;i<count&&i<first+6;i++){
      int y=54+(i-first)*30;bool active=i==selected;
      uint16_t row=active?cyan:panelBg;gfx->fillRoundRect(8,y,464,27,4,row);
      gfx->setTextSize(2);gfx->setTextColor(active?bg:text,row);gfx->setCursor(14,y+5);
      char label[36];snprintf(label,sizeof(label),"%s",names[i]);
      if(strlen(names[i])>=sizeof(label)){label[32]='.';label[33]='.';label[34]='.';label[35]=0;}
      gfx->printf("%c %s",active?'>':' ',label);
    }
  }
  gfx->setTextSize(1);gfx->setTextColor(muted,bg);gfx->setCursor(12,239);
  gfx->printf("Jogo %d/%d  |  Livre: %u KiB",count?selected+1:0,count,freeKiB);
  gfx->setTextSize(2);gfx->setTextColor(text,bg);gfx->setCursor(12,254);gfx->print(network);
  gfx->setCursor(12,278);gfx->print("ESQ/DIR: escolher | A/START: jogar");
  gfx->setTextSize(1);gfx->setTextColor(muted,bg);gfx->setCursor(12,304);gfx->print("Wi-Fi somente no menu | CIMA + START: pausa");
}
void iniciarEmulador(const char *path){
  snprintf(romPath,sizeof(romPath),"/littlefs%s",path);
  readSettings();prepareSaveName();
  gfx->fillScreen(0);char *args[]={romPath};
  Serial.printf("NOFRENDO START | NES 256x240 -> LCD %dx%d | V9 | I2S DMA %lu Hz | blocos %d | audio V13 MAX98357A opcional\n",OUT_W,OUT_H,(unsigned long)LCD_HZ,STRIP_H);
  int rc=nofrendo_main(1,args);waitVideoIdle();Serial.printf("NOFRENDO END %d\n",rc);
}
static int videoInit(int,int){return 0;}
static void videoEnd(){waitVideoIdle();if(surface)bmp_destroy(&surface);}
static int videoMode(int,int){return 0;}
static void videoPalette(rgb_t *p){
  for(int i=0;i<256;i++){
    const uint16_t c=((p[i].r&248)<<8)|((p[i].g&252)<<3)|(p[i].b>>3);
    palette[i]=c;
    // RGB565 ja na ordem de bytes do LCD, evita conversao a cada pixel.
    paletteDMA[i]=__builtin_bswap16(c);
  }
}
static void videoClear(uint8 c){waitVideoIdle();gfx->fillScreen(palette[c]);}
// Nofrendo usa o proprio bitmap primario quando custom_blit esta definido.
// Este objeto existe apenas para a inicializacao de vid_findmode.
static bitmap_t *videoLock(){if(!surface)surface=bmp_createhw(dummy,WNES,HNES,0);return surface;}
static void videoUnlock(int,rect_t*){} // o core consulta width/height depois do unlock
// V7 como referencia. Para os outros tamanhos, nao usar a rotina lenta da V8.
static void __attribute__((optimize("O3"))) expandReference(const uint8_t *src, uint16_t *dst, const uint16_t *colors){
  int x=0;
  for(;x+3<OUT_W;x+=4){
    dst[x]=colors[src[xmap[x]]];
    dst[x+1]=colors[src[xmap[x+1]]];
    dst[x+2]=colors[src[xmap[x+2]]];
    dst[x+3]=colors[src[xmap[x+3]]];
  }
  for(;x<OUT_W;x++)dst[x]=colors[src[xmap[x]]];
}
// 4 pixels de origem -> 6 de destino. Stores naturais, sem memcpy pequeno.
// may_alias permite acessar a memoria do buffer uint16_t por palavras de 32 bits.
static_assert(__BYTE_ORDER__==__ORDER_LITTLE_ENDIAN__, "V9 requer little endian");
typedef uint32_t AliasWord __attribute__((may_alias));
static void IRAM_ATTR __attribute__((optimize("O3"))) expand384(
    const uint8_t *__restrict__ src, uint16_t *__restrict__ dst,
    const uint16_t *__restrict__ colors){
  if(EXPAND_ALGO==2 && ((uintptr_t)dst & 3u)==0){
    AliasWord *out=reinterpret_cast<AliasWord*>(dst);
    for(int i=0;i<64;i++,src+=4,out+=3){
      const uint32_t a=colors[src[0]], b=colors[src[1]];
      const uint32_t c=colors[src[2]], d=colors[src[3]];
      out[0]=a|(a<<16);
      out[1]=b|(c<<16);
      out[2]=c|(d<<16);
    }
  }else{
    for(int i=0;i<64;i++,src+=4,dst+=6){
      const uint16_t a=colors[src[0]], b=colors[src[1]];
      const uint16_t c=colors[src[2]], d=colors[src[3]];
      dst[0]=a; dst[1]=a; dst[2]=b;
      dst[3]=c; dst[4]=c; dst[5]=d;
    }
  }
}
static inline void expandLine(const uint8_t *src,uint16_t *dst,const uint16_t *colors){
  if(OUT_W==384 && EXPAND_ALGO!=0)expand384(src,dst,colors);
  else expandReference(src,dst,colors);
}
static void renderFrame(const uint8_t *const *lines,const uint16_t *colors,bool async){
  static uint32_t frames=0, at=millis(), emuAt=readEmuFrames(), skippedAt=readSkipped();
  static uint64_t total=0, prepTotal=0, waitTotal=0, submitTotal=0;
  const int64_t begin=esp_timer_get_time();
  unsigned buf=0;
  const bool oldSwap=gfx->getSwapBytes();
  gfx->setSwapBytes(false); // os pixels ja estao na ordem de bytes do LCD
  gfx->startWrite();
  if(STREAM_CONTINUO)gfx->setAddrWindow(OUT_X,OUT_Y,OUT_W,OUT_H);
  for(int y=0;y<OUT_H;y+=STRIP_H){
    const int64_t prepStart=esp_timer_get_time();
    const int rows=(OUT_H-y<STRIP_H)?OUT_H-y:STRIP_H;
    uint16_t *block=pixels[buf];
    int prevSy=-1;
    for(int j=0;j<rows;j++){
      const int sy=ymap[y+j];
      uint16_t *dst=block+j*OUT_W;
      if(j>0 && sy==prevSy){
        memcpy(dst,dst-OUT_W,OUT_W*sizeof(uint16_t));
      }else{
        expandLine(lines[sy],dst,colors);
      }
      prevSy=sy;
    }
    int64_t t=esp_timer_get_time();
    prepTotal+=t-prepStart;
    gfx->waitDMA();
    int64_t u=esp_timer_get_time();
    waitTotal+=u-t;
    if(STREAM_CONTINUO){
      gfx->writePixelsDMA(block,OUT_W*rows,false);
    }else{
      gfx->pushImageDMA(OUT_X,OUT_Y+y,OUT_W,rows,block);
    }
    submitTotal+=esp_timer_get_time()-u;
    buf^=1;
  }
  const int64_t t=esp_timer_get_time();
  gfx->waitDMA();
  waitTotal+=esp_timer_get_time()-t;
  gfx->endWrite();
  gfx->setSwapBytes(oldSwap);
  total+=esp_timer_get_time()-begin;
  frames++;
  uint32_t now=millis();
  if(now-at>=2000){
    const uint32_t elapsed=now-at;
    const uint32_t emuNow=readEmuFrames();
    const uint32_t skippedNow=readSkipped();
    Serial.printf("NES V9 | LCD %.2f FPS | ",frames*1000.0/elapsed);
    if(emuNow!=emuAt)Serial.printf("EMU %.2f FPS | ",(emuNow-emuAt)*1000.0/elapsed);
    else Serial.print("EMU n/a | ");
    Serial.printf("video %.2f ms | preparo %.2f ms | espera %.2f ms | envio %.2f ms | heap %u | maior %u | clock %lu Hz | %dx%d | stream %d | algo %d | bloco %d\n",
      total/1000.0/frames,prepTotal/1000.0/frames,waitTotal/1000.0/frames,submitTotal/1000.0/frames,
      ESP.getFreeHeap(),heap_caps_get_largest_free_block(MALLOC_CAP_8BIT),(unsigned long)LCD_HZ,OUT_W,OUT_H,(int)STREAM_CONTINUO,(OUT_W==384?EXPAND_ALGO:0),STRIP_H);
    Serial.printf("V9 | modo %s | nucleo LCD %d | descartes ocupado %u | RAM interna %u | maior interno %u\n",
      async?"DUAL":"SYNC",(int)xPortGetCoreID(),(unsigned)(skippedNow-skippedAt),
      (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL|MALLOC_CAP_8BIT),
      (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL|MALLOC_CAP_8BIT));
    at=now;emuAt=emuNow;skippedAt=skippedNow;frames=0;total=0;prepTotal=0;waitTotal=0;submitTotal=0;
  }
}
// Unico consumidor do snapshot. Libera o slot APOS o ultimo waitDMA.
static void videoWorker(void*){
  for(;;){
    xSemaphoreTake(frameReady,portMAX_DELAY);
    renderFrame(snapLines,snapPalette,true);
    xSemaphoreGive(slotFree);
    vTaskDelay(1); // deixa o idle do outro nucleo executar
  }
}
static void releaseFailedWorker(){
  if(slotFree){vSemaphoreDelete(slotFree);slotFree=nullptr;}
  if(frameReady){vSemaphoreDelete(frameReady);frameReady=nullptr;}
  for(auto &p:snapBlocks){free(p);p=nullptr;}
}
static void tryStartWorker(){
  if(workerTried)return;
  workerTried=true;
  if(!VIDEO_DUAL_CORE)return;
  constexpr uint32_t caps=MALLOC_CAP_INTERNAL|MALLOC_CAP_8BIT;
  constexpr uint32_t reserve=24000, stackBytes=6144;
  // Deixa uma margem interna para pilhas, DMA e alocacoes tardias.
  if(heap_caps_get_free_size(caps)<WNES*HNES+stackBytes+reserve){
    Serial.println("V9: RAM interna insuficiente; usando SYNC V5");return;
  }
  for(int i=0;i<SNAP_BLOCKS;i++){
    snapBlocks[i]=(uint8_t*)heap_caps_malloc(WNES*SNAP_ROWS,caps);
    if(!snapBlocks[i]){releaseFailedWorker();Serial.println("V9: snapshot indisponivel; usando SYNC V5");return;}
    for(int j=0;j<SNAP_ROWS;j++)snapLines[i*SNAP_ROWS+j]=snapBlocks[i]+j*WNES;
  }
  slotFree=xSemaphoreCreateBinary();frameReady=xSemaphoreCreateBinary();
  if(!slotFree||!frameReady){releaseFailedWorker();Serial.println("V9: semaforo indisponivel; usando SYNC V5");return;}
  xSemaphoreGive(slotFree);
  const int emuCore=xPortGetCoreID();
  if(xTaskCreatePinnedToCore(videoWorker,"nesLCD",stackBytes,nullptr,1,nullptr,1-emuCore)!=pdPASS){
    releaseFailedWorker();Serial.println("V9: tarefa indisponivel; usando SYNC V5");return;
  }
  asyncEnabled=true;
  Serial.printf("V9 DUAL ATIVO | NES core %d | LCD core %d | snapshot %u bytes | RAM interna %u\n",emuCore,1-emuCore,(unsigned)(WNES*HNES),(unsigned)heap_caps_get_free_size(caps));
}
static void videoBlit(bitmap_t *b,int,rect_t*){
  if(!b||b->width<WNES||b->height<HNES)return;
  tryStartWorker(); // somente depois que o core alocou seu bitmap principal
  if(!asyncEnabled){renderFrame(b->line,paletteDMA,false);return;}
  // Sem fila de quadros antigos: se o LCD estiver ocupado, nao bloquear NES.
  if(xSemaphoreTake(slotFree,0)!=pdTRUE){__atomic_add_fetch(&skippedBusy,1u,__ATOMIC_RELAXED);return;}
  for(int i=0;i<SNAP_BLOCKS;i++){
    for(int j=0;j<SNAP_ROWS;j++)memcpy(snapBlocks[i]+j*WNES,b->line[i*SNAP_ROWS+j],WNES);
  }
  memcpy(snapPalette,paletteDMA,sizeof(snapPalette));
  xSemaphoreGive(frameReady);
}
static viddriver_t driver={"R61529 I2S DMA",videoInit,videoEnd,videoMode,videoPalette,videoClear,videoLock,videoUnlock,videoBlit,false};
struct Key{int pin;int event;bool previous;};
static Key keys[]={{33,event_joypad1_right,false},{4,event_joypad1_left,false},{34,event_joypad1_a,false},{35,event_joypad1_start,false},{36,event_joypad1_b,false},{39,event_joypad1_up,false}};
static void keyEvent(int e,bool pressed){event_t f=event_get(e);if(f)f(pressed?INP_STATE_MAKE:INP_STATE_BREAK);}
#include "pause_nes.h"
static void timerCallback(void*){if(tickFn)tickFn();}
static int logger(const char *s){return printf("%s",s);}
extern "C" {
void *mem_alloc(int n,bool){return n>0?heap_caps_malloc(n,MALLOC_CAP_INTERNAL|MALLOC_CAP_8BIT):nullptr;}
void osd_getvideoinfo(vidinfo_t *v){v->default_width=WNES;v->default_height=HNES;v->driver=&driver;}
void osd_getsoundinfo(sndinfo_t *s){s->sample_rate=AUDIO_RATE;s->bps=16;}
void osd_setsound(void (*playfunc)(void*,int)){audioStart(playfunc);}
int osd_init(){nofrendo_log_chain_logfunc(logger);for(auto &k:keys){if(k.pin==36&&!BOTAO_B)continue;pinMode(k.pin,k.pin>=34?INPUT:INPUT_PULLUP);}return 0;}
void osd_shutdown(){audioStop();if(nesTimer){esp_timer_stop(nesTimer);esp_timer_delete(nesTimer);nesTimer=nullptr;}}
int osd_main(int,char *argv[]){config.filename=configPath;return main_loop(argv[0],system_nes);}
int osd_installtimer(int frequency,void *func,int,void*,int){
  if(frequency<=0)return -1;
  if(nesTimer){esp_timer_stop(nesTimer);esp_timer_delete(nesTimer);nesTimer=nullptr;}
  tickFn=reinterpret_cast<void(*)()>(func);esp_timer_create_args_t args={};args.callback=timerCallback;args.name="nesclock";
  if(esp_timer_create(&args,&nesTimer)!=ESP_OK)return -1;
  nesTimerPeriod=1000000ULL/frequency;
  return esp_timer_start_periodic(nesTimer,nesTimerPeriod)==ESP_OK?0:-1;
}
void osd_getinput(){
  bool right=digitalRead(33)==LOW,left=digitalRead(4)==LOW;
  // A + Start simultaneos = Select; esquerda + direita = baixo.
  bool a=digitalRead(34)==LOW, start=digitalRead(35)==LOW;
  // CIMA + START: abre o menu sem enviar este acorde ao jogo.
  bool up=digitalRead(39)==LOW;
  static bool pauseHeld=false;static uint32_t pauseSince=0;
  if(start&&up){
    if(!pauseHeld){pauseHeld=true;pauseSince=millis();}
  }else pauseHeld=false;
  bool pauseNow=pauseHeld&&millis()-pauseSince>=650;
  if(pauseHeld){start=false;up=false;}
  bool chord=a&&start, down=left&&right;static bool prevSelect=false,prevDown=false;
  if(chord!=prevSelect){keyEvent(event_joypad1_select,chord);prevSelect=chord;}
  if(down!=prevDown){keyEvent(event_joypad1_down,down);prevDown=down;}
  bool v[]={right&&!down,left&&!down,a&&!chord,start&&!chord,BOTAO_B&&(digitalRead(36)==LOW),up&&!down};
  static_assert(sizeof(v)/sizeof(v[0])==sizeof(keys)/sizeof(keys[0]), "key count mismatch");
  for(unsigned i=0;i<sizeof(keys)/sizeof(keys[0]);i++){if(v[i]!=keys[i].previous){keyEvent(keys[i].event,v[i]);keys[i].previous=v[i];}}
  if(pauseNow){
    for(auto &k:keys){if(k.previous){keyEvent(k.event,false);k.previous=false;}}
    if(prevSelect){keyEvent(event_joypad1_select,false);prevSelect=false;}
    if(prevDown){keyEvent(event_joypad1_down,false);prevDown=false;}
    pauseMenu();pauseHeld=false;
  }
}
void osd_getmouse(int *x,int *y,int *b){*x=*y=*b=0;}
void osd_fullname(char *dest,const char *src){strncpy(dest,src,PATH_MAX);dest[PATH_MAX-1]=0;}
char *osd_newextension(char *s,char *ext){
  if(saveOverride && !strcmp(ext,".ss0")){strncpy(s,saveOverride,PATH_MAX);s[PATH_MAX-1]=0;return s;}
  char *p=strrchr(s,'.');if(p)strcpy(p,ext);return s;
}
int osd_makesnapname(char*,int){return -1;}
}
