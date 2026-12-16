#pragma once
// Incluido depois de Key/keyEvent e das rotinas de video V9. Apenas core NES chama estas funcoes.
static const char *saveOverride=nullptr;
static char saveName[64]={}, saveTemp[68]={};
static uint64_t romHash=0;
static constexpr uint64_t HASH_INIT=14695981039346656037ULL;
static uint64_t hashBytes(uint64_t h,const uint8_t *b,size_t n){while(n--){h^=*b++;h*=1099511628211ULL;}return h;}
static bool hashFile(const char *name,uint64_t &hash,bool verifyFooter){
  FILE *f=fopen(name,"rb");if(!f)return false;
  if(fseek(f,0,SEEK_END)!=0){fclose(f);return false;}
  long size=ftell(f);rewind(f);
  if(size<16||size>600000||(verifyFooter && size<24)){fclose(f);return false;}
  long left=size-(verifyFooter?8:0);uint8_t buf[512];hash=HASH_INIT;
  while(left>0){size_t n=(size_t)(left>512?512:left);if(fread(buf,1,n,f)!=n){fclose(f);return false;}hash=hashBytes(hash,buf,n);left-=n;}
  bool ok=true;if(verifyFooter){uint64_t stored=0;ok=fread(&stored,1,8,f)==8&&stored==hash;}
  fclose(f);return ok;
}
static bool saveSupported(){
  nes_t *n=nes_getcontextptr();
  if(!n||!n->rominfo||!saveName[0])return false;
  int m=n->rominfo->mapper_number;
  // Primeiro teste de SNSS: NROM e MMC3; nao arriscar mapper multicartucho 227.
  return (m==0||m==4)&&n->rominfo->vrom_banks>0;
}
static bool hasSave(){uint64_t h;return saveSupported()&&hashFile(saveName,h,true);}
static void prepareSaveName(){
  saveName[0]=saveTemp[0]=0;
  if(!hashFile(romPath,romHash,false))return;
  snprintf(saveName,sizeof(saveName),"/littlefs/v13_%016llx.ss0",(unsigned long long)romHash);
  snprintf(saveTemp,sizeof(saveTemp),"%s.tmp",saveName);
}
// V13.1: o core NES esta pausado; o LCD nao precisa do snapshot de 60 KiB.
// Mantemos a tarefa e os semaforos vivos, sem permitir outro frame no LCD.
static bool pauseSnapshotReleased=false;
static constexpr uint32_t SAVE_RAM_CAPS=MALLOC_CAP_INTERNAL|MALLOC_CAP_8BIT;
static void saveRamReport(const char *stage){
  Serial.printf("V13.1 SAVE RAM | %s | interna %u | maior %u\n",stage,
    (unsigned)heap_caps_get_free_size(SAVE_RAM_CAPS),
    (unsigned)heap_caps_get_largest_free_block(SAVE_RAM_CAPS));
}
static void releaseSnapshotForSave(){
  if(pauseSnapshotReleased || !asyncEnabled)return;
  // O consumidor devolve slotFree somente apos terminar de usar os buffers.
  xSemaphoreTake(slotFree,portMAX_DELAY);
  saveRamReport("antes");
  asyncEnabled=false;
  for(auto &p:snapBlocks){free(p);p=nullptr;}
  for(auto &p:snapLines)p=nullptr;
  pauseSnapshotReleased=true;
  saveRamReport("snapshot liberado");
}
static void restoreSnapshotAfterSave(){
  if(!pauseSnapshotReleased)return;
  bool ok=true;
  for(int i=0;i<SNAP_BLOCKS;i++){
    snapBlocks[i]=(uint8_t*)heap_caps_malloc(WNES*SNAP_ROWS,SAVE_RAM_CAPS);
    if(!snapBlocks[i]){ok=false;break;}
    for(int j=0;j<SNAP_ROWS;j++)snapLines[i*SNAP_ROWS+j]=snapBlocks[i]+j*WNES;
  }
  if(!ok){
    for(auto &p:snapBlocks){free(p);p=nullptr;}
    for(auto &p:snapLines)p=nullptr;
  }
  // Sem frames pendentes: a tarefa existente continua esperando frameReady.
  // Se faltar RAM, videoBlit usa o caminho sincrono ate reiniciar o jogo.
  asyncEnabled=ok;
  pauseSnapshotReleased=false;
  xSemaphoreGive(slotFree);
  Serial.printf("V13.1 VIDEO | %s\n",ok?"DUAL restaurado":"SYNC temporario (reinicie para tentar DUAL)");
  saveRamReport("apos restaurar video");
}
static bool saveRamAvailable(){
  releaseSnapshotForSave();
  saveRamReport("antes SNSS");
  return heap_caps_get_largest_free_block(SAVE_RAM_CAPS)>=32000 &&
         heap_caps_get_free_size(SAVE_RAM_CAPS)>=42000;
}
static const char *saveGame(){
  if(!saveSupported())return "Save indisponivel neste mapper";
  if(!saveRamAvailable())return "RAM insuficiente para salvar";
  remove(saveTemp);state_setslot(0);saveOverride=saveTemp;
  int rc=state_save();saveOverride=nullptr;
  Serial.printf("V13.1 SNSS SAVE rc=%d\n",rc);saveRamReport("apos SNSS save");
  uint64_t h=0;
  if(rc!=0||!hashFile(saveTemp,h,false)){remove(saveTemp);return "Falha ao salvar (espaco/RAM)";}
  FILE *f=fopen(saveTemp,"ab");if(!f){remove(saveTemp);return "Falha ao finalizar save";}
  bool ok=fwrite(&h,1,8,f)==8;int closeRC=fclose(f);ok=ok&&closeRC==0;
  if(!ok||!hashFile(saveTemp,h,true)||rename(saveTemp,saveName)!=0){remove(saveTemp);return "Falha ao gravar; save anterior mantido";}
  Serial.printf("V13 SAVE OK: %s\n",saveName);return "Progresso salvo!";
}
static const char *loadGame(){
  if(!saveSupported())return "Save indisponivel neste mapper";
  if(!hasSave())return "Sem save valido para esta ROM";
  if(!saveRamAvailable())return "RAM insuficiente para carregar";
  state_setslot(0);saveOverride=saveName;int rc=state_load();saveOverride=nullptr;
  saveRamReport("apos SNSS load");
  Serial.printf("V13 LOAD %d: %s\n",rc,saveName);
  return rc==0?"Progresso carregado!":"Erro no load; reinicie o jogo";
}
static uint8_t pauseButtons(){return (digitalRead(4)==LOW?1:0)|(digitalRead(33)==LOW?2:0)|(digitalRead(34)==LOW?4:0)|(digitalRead(35)==LOW?8:0)|(digitalRead(39)==LOW?16:0);}
static void drawPause(int selected,const char *message){
  constexpr uint16_t bg=0x0862,row=0x1925,cyan=0x5EFF,text=0xFFFF;
  gfx->fillScreen(bg);gfx->fillRect(0,0,480,43,row);
  gfx->setTextSize(3);gfx->setTextColor(cyan,row);gfx->setCursor(12,9);gfx->print("JOGO PAUSADO");
  char res[42],vol[42];snprintf(res,sizeof(res),"Resolucao: %d x %d",OUT_W,OUT_H);
  snprintf(vol,sizeof(vol),"Volume: %d%% %s",AUDIO_VOLUME,AUDIO_I2S_HABILITADO?"":"(I2S off)");
  const char *labels[]={"Continuar", "Salvar progresso", "Carregar progresso",res,vol,"Voltar aos jogos"};
  for(int i=0;i<6;i++){int y=49+i*34;bool sel=i==selected;uint16_t c=sel?cyan:row;
    gfx->fillRoundRect(8,y,464,30,4,c);gfx->setTextSize(2);gfx->setTextColor(sel?bg:text,c);gfx->setCursor(14,y+7);gfx->printf("%c %s",sel?'>':' ',labels[i]);}
  gfx->setTextSize(1);gfx->setTextColor(text,bg);gfx->setCursor(12,260);gfx->print(message);
  gfx->setCursor(12,279);gfx->print("ESQ/DIR: navegar  |  A/START: confirmar  |  CIMA: reduzir ajuste");
  gfx->setCursor(12,296);gfx->print("Save experimental: mapper 0/4 com CHR-ROM, um por ROM");
}
static void pauseMenu(){
  // O timer para junto com o core: sem acumulacao de ticks durante a pausa.
  if(!nesTimer||esp_timer_stop(nesTimer)!=ESP_OK){Serial.println("V13: nao foi possivel pausar timer");return;}
  waitVideoIdle();audioSuspend();
  int oldMode=MODO_TELA,oldVol=AUDIO_VOLUME;
  int selected=0;bool done=false,reboot=false;
  const char *message=saveSupported()?"A/START para confirmar":"Este mapper nao tem save nesta versao";
  drawPause(selected,message);
  while(pauseButtons())delay(10);
  uint8_t last=0,stable=0;uint32_t changed=millis();
  while(!done){
    uint8_t b=pauseButtons();
    if(b!=last){last=b;changed=millis();}
    if(b!=stable&&millis()-changed>=35){
      uint8_t pressed=b&~stable;stable=b;bool redraw=true;
      if(pressed&1){selected=(selected+5)%6;message="";}
      else if(pressed&2){selected=(selected+1)%6;message="";}
      else if((pressed&16)&&(selected==3||selected==4)){
        if(selected==3)setDisplayMode((MODO_TELA+9)%10);
        else AUDIO_VOLUME=max(0,AUDIO_VOLUME-10);
        message="Ajuste alterado";
      }else if(pressed&12){
        switch(selected){
          case 0:done=true;break;
          case 1:message=saveGame();break;
          case 2:message=loadGame();break;
          case 3:setDisplayMode((MODO_TELA+1)%10);message="Resolucao alterada";break;
          case 4:AUDIO_VOLUME=(AUDIO_VOLUME>=100)?0:min(100,AUDIO_VOLUME+10);message="Volume alterado";break;
          case 5:done=true;reboot=true;break;
        }
      }else redraw=false;
      if(redraw&&!done)drawPause(selected,message);
    }
    delay(10);
  }
  if(oldMode!=MODO_TELA||oldVol!=AUDIO_VOLUME)writeSettings();
  if(reboot){Serial.println("V13: biblioteca");ESP.restart();}
  while(pauseButtons())delay(10);
  gfx->fillScreen(0);gfx->waitDMA();
  restoreSnapshotAfterSave();
  audioResume();
  if(esp_timer_start_periodic(nesTimer,nesTimerPeriod)!=ESP_OK){Serial.println("V13: erro reiniciar timer");ESP.restart();}
}
