#include <Arduino.h>
#include <LittleFS.h>
#include <esp_partition.h>
#include <esp_heap_caps.h>
#include <esp_timer.h>
#include <esp_attr.h>
#include <stdio.h>
#include <string.h>
#if !CONFIG_IDF_TARGET_ESP32
#error Este projeto usa o ESP32 classico.
#endif
// A implementacao do core C e chamada atraves de uma ponte C++ em port.cpp.
extern void iniciarLCD();
extern void telaMensagem(const char *s);
extern void iniciarEmulador();
static const char *ROM_PATH="/mario.nes";
static const char *TEMP_PATH="/incoming.nes";
static const uint32_t MAX_ROM=0x90000;
static const uint8_t *mapped=nullptr;
static size_t mappedSize=0;
static esp_partition_mmap_handle_t mapHandle;
static bool fsReady=false;
static uint8_t buf[512], checkBuf[512];

extern "C" const uint8_t *arcade_rom_data(size_t offset, size_t size) {
  if(!mapped || offset>mappedSize || size>mappedSize-offset) return nullptr;
  return mapped+offset;
}
extern "C" bool arcade_rom_contains(const void *p) {
  uintptr_t a=(uintptr_t)p, b=(uintptr_t)mapped;
  return mapped && a>=b && a-b<mappedSize;
}
static void memoria(){
  Serial.printf("CPU %s %u MHz | Flash %u | heap %u | maior DMA %u | PSRAM %u\n", ESP.getChipModel(), ESP.getCpuFreqMHz(), ESP.getFlashChipSize(), ESP.getFreeHeap(), heap_caps_get_largest_free_block(MALLOC_CAP_DMA), ESP.getPsramSize());
}
static bool montar(){ return LittleFS.begin(false,"/littlefs",5,"spiffs"); }
static bool validar(File &f){
  if(!f || f.size()<16 || f.size()>MAX_ROM) return false;
  uint8_t h[16];
  if(!f.seek(0)||f.read(h,16)!=16||memcmp(h,"NES\x1a",4)) return false;
  unsigned mapper=(h[6]>>4)|(h[7]&0xf0);
  size_t size=16+(size_t)h[4]*16384+(size_t)h[5]*8192;
  // iNES 1, mappers habilitados; CHR-RAM simples, sem trainer.
  bool supported = mapper==0 || mapper==1 || mapper==2 || mapper==3 || mapper==4 || mapper==7 || mapper==66 || mapper==227;
  if((h[7]&0x0f)!=0 || (h[6]&4) || !h[4] || !supported || size!=f.size()) return false;
  if((mapper==3 || mapper==4 || mapper==66) && !h[5]) return false;
  if((mapper==7 || mapper==66 || mapper==227) && h[4]<2) return false;
  if(mapper==227 && (h[4]!=32 || h[5]!=0)) return false;
  Serial.printf("ROM iNES mapper %u | PRG %u KiB | CHR %u KiB | %u bytes\n",mapper,h[4]*16,h[5]*8,(unsigned)size);
  return f.seek(0);
}
static bool mapearROM(){
  File f=LittleFS.open(ROM_PATH,"r");
  if(!validar(f)){Serial.println("ROM INVALIDA OU NAO ENCONTRADA");return false;}
  size_t size=f.size();
  const esp_partition_t *p=esp_partition_find_first(ESP_PARTITION_TYPE_DATA,(esp_partition_subtype_t)0x40,"nesrom");
  if(!p||size>p->size){Serial.println("Particao nesrom ausente/pequena; confira partitions.csv");return false;}
  bool igual=true;
  for(size_t off=0;off<size;off+=sizeof(buf)){
    size_t n=min(sizeof(buf),size-off);
    if(f.read(buf,n)!=n || esp_partition_read(p,off,checkBuf,n)!=ESP_OK){return false;}
    if(memcmp(buf,checkBuf,n)){igual=false;break;}
  }
  if(!igual){
    Serial.println("Copiando ROM do LittleFS para particao mapeavel (somente se mudou)...");
    if(esp_partition_erase_range(p,0,(size+4095)&~size_t(4095))!=ESP_OK || !f.seek(0))return false;
    for(size_t off=0;off<size;off+=sizeof(buf)){
      size_t n=min(sizeof(buf),size-off);
      if(f.read(buf,n)!=n||esp_partition_write(p,off,buf,n)!=ESP_OK||esp_partition_read(p,off,checkBuf,n)!=ESP_OK||memcmp(buf,checkBuf,n))return false;
      if((off&0x3fff)==0)delay(1);
    }
  }
  f.close(); const void *ptr=nullptr;
  if(esp_partition_mmap(p,0,size,ESP_PARTITION_MMAP_DATA,&ptr,&mapHandle)!=ESP_OK)return false;
  mapped=(const uint8_t*)ptr; mappedSize=size;
  Serial.printf("ROM mapeada na Flash: %u bytes (sem copia integral na RAM)\n",(unsigned)size);
  return true;
}
static bool receber(uint32_t size,uint32_t expected){
  if(!fsReady||size<16||size>MAX_ROM){Serial.println("ERR FS/SIZE");return false;}
  const esp_partition_t *rompart=esp_partition_find_first(ESP_PARTITION_TYPE_DATA,(esp_partition_subtype_t)0x40,"nesrom");
  if(!rompart || rompart->size<MAX_ROM){Serial.println("ERR PARTITION: grave a tabela nova");return false;}
  LittleFS.remove(TEMP_PATH);
  File f=LittleFS.open(TEMP_PATH,"w"); if(!f){Serial.println("ERR OPEN");return false;}
  uint32_t hash=2166136261u;
  Serial.println("READY");
  for(uint32_t off=0;off<size;){
    size_t n=min((uint32_t)sizeof(buf),size-off);
    if(Serial.readBytes((char*)buf,n)!=n||f.write(buf,n)!=n){f.close();LittleFS.remove(TEMP_PATH);Serial.println("ERR TRANSFER");return false;}
    for(size_t j=0;j<n;j++)hash=(hash^buf[j])*16777619u;
    off+=n;Serial.println("ACK");
  }
  f.close();f=LittleFS.open(TEMP_PATH,"r");bool ok=hash==expected&&validar(f);f.close();
  if(!ok){LittleFS.remove(TEMP_PATH);Serial.println("ERR HASH/ROM");return false;}
  LittleFS.remove(ROM_PATH);
  if(!LittleFS.rename(TEMP_PATH,ROM_PATH)){Serial.println("ERR RENAME");return false;}
  Serial.println("STORED");return true;
}
void setup(){
  Serial.begin(115200);Serial.setTimeout(5000);delay(250);
  setCpuFrequencyMhz(240); iniciarLCD();
  memoria();fsReady=montar();telaMensagem("NES - aguardando ROM");
  uint32_t deadline=millis()+8000;
  bool autoStart=fsReady&&LittleFS.exists(ROM_PATH);
  String line;
  Serial.printf("NES READY | LittleFS %s | U bytes hash, F FORMATAR, Q iniciar, M memoria\n",fsReady?"OK":"NAO MONTADO");
  for(;;){
    while(Serial.available()){
      char c=Serial.read();if(c=='\r')continue;
      if(c!='\n'){if(line.length()<96)line+=c;else line="";continue;}
      line.trim();
      if(line=="?")Serial.printf("NES READY | LittleFS %s\n",fsReady?"OK":"NAO MONTADO");
      else if(line=="M")memoria();
      else if(line=="F"){
        if(fsReady)LittleFS.end();fsReady=false;
        // begin(true) formata somente se montagem falhar; F explicito formata de todo modo.
        if(LittleFS.format())fsReady=montar();
        Serial.println(fsReady?"FORMATTED":"ERR FORMAT");autoStart=false;
      }else if(line.startsWith("U ")){
        unsigned long n=0,h=0;
        if(sscanf(line.c_str()+2,"%lu %lx",&n,&h)==2 && receber(n,h)){autoStart=true;deadline=millis()+8000;}
      }else if(line=="Q"){
        if(fsReady&&LittleFS.exists(ROM_PATH)){autoStart=true;deadline=millis();}
        else Serial.println("ERR NO ROM");
      }
      line="";
    }
    if(autoStart&&(int32_t)(millis()-deadline)>=0){
      if(mapearROM()){memoria();iniciarEmulador();telaMensagem("Emulador terminou - reinicie");for(;;)delay(1000);}
      autoStart=false;
    }
    delay(5);
  }
}
void loop(){}
