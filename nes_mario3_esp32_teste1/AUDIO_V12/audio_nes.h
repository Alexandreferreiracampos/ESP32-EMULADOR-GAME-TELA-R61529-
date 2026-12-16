#pragma once
// Audio experimental NES: GPIO5 -> 470R -> BC337; speaker com 100R em serie.
// 0 = desativado; 1 = audio 1-bit 8 kHz (teste curto com 1N4004);
// 2 = audio 16 kHz com modulador sigma-delta (usar diodo rapido).
#include <driver/gptimer.h>
#include <driver/sdm.h>
#include <soc/gpio_reg.h>
#include <soc/soc.h>

static constexpr int AUDIO_MODO=2;
static constexpr int AUDIO_PIN=5;
static constexpr int AUDIO_VOLUME=20; // 0..100; amplitude, nao potencia
static_assert(AUDIO_MODO>=0 && AUDIO_MODO<=2,"Modo audio invalido");
static_assert(AUDIO_VOLUME>=0 && AUDIO_VOLUME<=100,"Volume invalido");
static constexpr int AUDIO_RATE=AUDIO_MODO==1?8000:AUDIO_MODO==2?16000:22050;
static constexpr unsigned AUDIO_RING=1024;
static constexpr unsigned AUDIO_MASK=AUDIO_RING-1;
static constexpr unsigned AUDIO_PREFILL=(AUDIO_RATE+29)/30;
static uint8_t audioRing[AUDIO_RING];
static int16_t audioPCM[(AUDIO_RATE+59)/60];
static uint32_t audioHead=0,audioTail=0,audioUnder=0,audioOver=0,audioTicks=0;
static unsigned audioFrac=0,audioError=0;
static bool audioPrimed=false,audioEnabled=false,audioTimerEnabled=false,audioTimerRunning=false,audioSDMEnabled=false;
static gptimer_handle_t audioTimer=nullptr;
static sdm_channel_handle_t audioSDM=nullptr;
static void (*audioProcess)(void*,int)=nullptr;

static inline void IRAM_ATTR audioPinOut(bool on){
  if(on) REG_WRITE(GPIO_OUT_W1TS_REG,1u<<AUDIO_PIN);
  else REG_WRITE(GPIO_OUT_W1TC_REG,1u<<AUDIO_PIN);
}
static bool IRAM_ATTR audioAlarm(gptimer_handle_t,const gptimer_alarm_event_data_t*,void*){
  __atomic_add_fetch(&audioTicks,1u,__ATOMIC_RELAXED);
  uint32_t r=__atomic_load_n(&audioTail,__ATOMIC_RELAXED);
  uint32_t w=__atomic_load_n(&audioHead,__ATOMIC_ACQUIRE);
  if(!audioPrimed && w-r>=AUDIO_PREFILL)audioPrimed=true;
  unsigned sample=0;
  if(audioPrimed){
    if(r!=w){sample=audioRing[r&AUDIO_MASK];__atomic_store_n(&audioTail,r+1,__ATOMIC_RELEASE);}
    else{audioPrimed=false;audioError=0;__atomic_add_fetch(&audioUnder,1u,__ATOMIC_RELAXED);}
  }
  if(AUDIO_MODO==1){
    // Modulacao por densidade de pulsos em baixa velocidade; som rudimentar.
    audioError+=sample;
    bool on=audioError>=256;
    if(on)audioError-=256;
    audioPinOut(on);
  }else if(AUDIO_MODO==2 && audioSDM){
    // API IDF 5.5: chamada permitida em ISR. Sem acesso ao I2S do LCD.
    sdm_channel_set_duty(audioSDM,(int8_t)((int)sample-128));
  }
  return false;
}
static void audioStop(){
  audioEnabled=false;audioProcess=nullptr;
  if(audioTimer){
    if(audioTimerRunning)gptimer_stop(audioTimer);
    if(audioTimerEnabled)gptimer_disable(audioTimer);
    gptimer_del_timer(audioTimer);audioTimer=nullptr;
  }
  audioTimerRunning=false;audioTimerEnabled=false;
  if(audioSDM){
    sdm_channel_set_duty(audioSDM,-128);
    if(audioSDMEnabled)sdm_channel_disable(audioSDM);
    sdm_del_channel(audioSDM);audioSDM=nullptr;
  }
  audioSDMEnabled=false;
  pinMode(AUDIO_PIN,OUTPUT);digitalWrite(AUDIO_PIN,LOW);
}
static bool audioCheck(esp_err_t rc,const char *what){
  if(rc==ESP_OK)return true;
  Serial.printf("AUDIO ERRO %s: %s | continuando sem som\n",what,esp_err_to_name(rc));
  audioStop();return false;
}
static void audioStart(void (*process)(void*,int)){
  audioStop();
  if(!AUDIO_MODO||!process)return;
  audioHead=audioTail=audioUnder=audioOver=audioTicks=0;
  audioFrac=audioError=0;audioPrimed=false;
  if(AUDIO_MODO==2){
    sdm_config_t cfg={};cfg.gpio_num=AUDIO_PIN;cfg.clk_src=SDM_CLK_SRC_DEFAULT;cfg.sample_rate_hz=312500;
    if(!audioCheck(sdm_new_channel(&cfg,&audioSDM),"SDM novo"))return;
    if(!audioCheck(sdm_channel_enable(audioSDM),"SDM habilitar"))return;
    audioSDMEnabled=true;
    if(!audioCheck(sdm_channel_set_duty(audioSDM,-128),"SDM silencio"))return;
  }
  gptimer_config_t cfg={};cfg.clk_src=GPTIMER_CLK_SRC_DEFAULT;cfg.direction=GPTIMER_COUNT_UP;cfg.resolution_hz=4000000;
  if(!audioCheck(gptimer_new_timer(&cfg,&audioTimer),"timer novo"))return;
  uint32_t hz=0;
  if(!audioCheck(gptimer_get_resolution(audioTimer,&hz),"timer clock"))return;
  if(hz<AUDIO_RATE || hz%AUDIO_RATE){Serial.printf("AUDIO clock inesperado %u\n",(unsigned)hz);audioStop();return;}
  gptimer_event_callbacks_t callbacks={};callbacks.on_alarm=audioAlarm;
  if(!audioCheck(gptimer_register_event_callbacks(audioTimer,&callbacks,nullptr),"timer callback"))return;
  gptimer_alarm_config_t alarm={};alarm.alarm_count=hz/AUDIO_RATE;alarm.reload_count=0;alarm.flags.auto_reload_on_alarm=true;
  if(!audioCheck(gptimer_set_alarm_action(audioTimer,&alarm),"timer alarme"))return;
  if(!audioCheck(gptimer_enable(audioTimer),"timer habilitar"))return;
  audioTimerEnabled=true;
  if(!audioCheck(gptimer_start(audioTimer),"timer iniciar"))return;
  audioTimerRunning=true;audioProcess=process;audioEnabled=true;
  Serial.printf("AUDIO V12 | GPIO %d | modo %d | %d Hz | volume %d | buffer %u bytes\n",AUDIO_PIN,AUDIO_MODO,AUDIO_RATE,AUDIO_VOLUME,AUDIO_RING);
}
// Executado no MESMO nucleo da CPU/PPU/APU, uma vez por quadro emulado,
// inclusive quando o LCD descarta o quadro. ISR apenas consome amostras.
static void audioFrame(){
  if(!audioEnabled||!audioProcess)return;
  audioFrac+=AUDIO_RATE;
  unsigned n=audioFrac/60;audioFrac%=60;
  audioProcess(audioPCM,(int)n);
  uint32_t w=__atomic_load_n(&audioHead,__ATOMIC_RELAXED);
  uint32_t r=__atomic_load_n(&audioTail,__ATOMIC_ACQUIRE);
  int peak=0;
  for(unsigned i=0;i<n;i++){int s=audioPCM[i];int a=s<0?-s:s;if(a>peak)peak=a;}
  if(n>AUDIO_RING-(w-r)){__atomic_add_fetch(&audioOver,1u,__ATOMIC_RELAXED);}
  else{
    for(unsigned i=0;i<n;i++){
      int duty=(AUDIO_VOLUME==0||peak<128)?0:128+(int(audioPCM[i])*AUDIO_VOLUME)/32768;
      audioRing[(w+i)&AUDIO_MASK]=(uint8_t)duty;
    }
    __atomic_store_n(&audioHead,w+n,__ATOMIC_RELEASE);
  }
  static uint32_t last=0;uint32_t now=millis();
  if(now-last>=2000){last=now;Serial.printf("AUDIO V12 | fila %u | faltas %u | descartes %u | ticks %u | pico PCM %d\n",(unsigned)(__atomic_load_n(&audioHead,__ATOMIC_ACQUIRE)-__atomic_load_n(&audioTail,__ATOMIC_ACQUIRE)),(unsigned)__atomic_load_n(&audioUnder,__ATOMIC_RELAXED),(unsigned)__atomic_load_n(&audioOver,__ATOMIC_RELAXED),(unsigned)__atomic_load_n(&audioTicks,__ATOMIC_RELAXED),peak);}
}
