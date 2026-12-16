#pragma once
#include <driver/i2s_std.h>
// Habilite somente depois de remover o circuito BC337 e instalar o MAX98357A.
static constexpr bool AUDIO_I2S_HABILITADO=false;
static constexpr int AUDIO_BCLK=5, AUDIO_LRCLK=15, AUDIO_DIN=2;
static constexpr int AUDIO_RATE=24000; // 400 amostras por quadro NTSC
static int AUDIO_VOLUME=50;
static i2s_chan_handle_t audioTX=nullptr;
static bool audioRunning=false;
static void (*audioProcess)(void*,int)=nullptr;
static unsigned audioDropped=0;
static void audioSuspend(){
  if(audioTX){
    if(audioRunning)i2s_channel_disable(audioTX);
    i2s_del_channel(audioTX);audioTX=nullptr;
  }
  audioRunning=false;
}
static bool audioCheck(esp_err_t e,const char *where){
  if(e==ESP_OK)return true;
  Serial.printf("AUDIO I2S | %s: %s | sem som\n",where,esp_err_to_name(e));
  audioSuspend();return false;
}
static void audioResume(){
  if(!AUDIO_I2S_HABILITADO||!audioProcess||!AUDIO_VOLUME||audioRunning)return;
  i2s_chan_config_t cfg=I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_1,I2S_ROLE_MASTER);
  cfg.dma_desc_num=6;cfg.dma_frame_num=200;cfg.auto_clear=true;
  if(!audioCheck(i2s_new_channel(&cfg,&audioTX,nullptr),"novo canal I2S1"))return;
  i2s_std_config_t stdcfg={};
  stdcfg.clk_cfg=I2S_STD_CLK_DEFAULT_CONFIG(AUDIO_RATE);
  stdcfg.slot_cfg=I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT,I2S_SLOT_MODE_STEREO);
  stdcfg.gpio_cfg.mclk=I2S_GPIO_UNUSED;
  stdcfg.gpio_cfg.bclk=(gpio_num_t)AUDIO_BCLK;
  stdcfg.gpio_cfg.ws=(gpio_num_t)AUDIO_LRCLK;
  stdcfg.gpio_cfg.dout=(gpio_num_t)AUDIO_DIN;
  stdcfg.gpio_cfg.din=I2S_GPIO_UNUSED;
  if(!audioCheck(i2s_channel_init_std_mode(audioTX,&stdcfg),"configurar"))return;
  if(!audioCheck(i2s_channel_enable(audioTX),"habilitar"))return;
  audioRunning=true;audioDropped=0;
  Serial.printf("AUDIO V13 | I2S1 MAX98357A | %d Hz | volume %d | BCLK %d WS %d DIN %d\n",AUDIO_RATE,AUDIO_VOLUME,AUDIO_BCLK,AUDIO_LRCLK,AUDIO_DIN);
}
static void audioStop(){audioSuspend();audioProcess=nullptr;}
static void audioStart(void (*process)(void*,int)){
  audioStop();audioProcess=process;
  if(!AUDIO_I2S_HABILITADO)Serial.println("AUDIO V13 | modulo desativado na configuracao");
  else audioResume();
}
static void audioFrame(){
  if(!audioProcess || !AUDIO_I2S_HABILITADO)return;
  static int16_t pcm[AUDIO_RATE/60];
  audioProcess(pcm,AUDIO_RATE/60);
  if(!audioRunning)return;
  static int16_t stereo[2*(AUDIO_RATE/60)];
  for(unsigned i=0;i<AUDIO_RATE/60;i++){
    int16_t v=(int16_t)((int32_t)pcm[i]*AUDIO_VOLUME/100);
    stereo[2*i]=stereo[2*i+1]=v;
  }
  size_t written=0;
  esp_err_t e=i2s_channel_write(audioTX,stereo,sizeof(stereo),&written,0);
  if(e!=ESP_OK||written!=sizeof(stereo))audioDropped++;
  static unsigned last=0;unsigned now=millis();
  if(now-last>=2000){last=now;Serial.printf("AUDIO V13 | blocos incompletos %u | volume %d\n",audioDropped,AUDIO_VOLUME);audioDropped=0;}
}
