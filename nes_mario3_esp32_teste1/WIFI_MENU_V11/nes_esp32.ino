#include <Arduino.h>
#include <LittleFS.h>
#include <WiFi.h>
#include <WebServer.h>
#include <esp_system.h>
#include <new>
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
extern void iniciarEmulador(const char *path);
extern void telaMenu(const char *const *names, int count, int selected, const char *network, unsigned freeKiB);
static const char *AP_NAME="NES-ESP32";
static const char *AP_PASSWORD="retro1234"; // altere se desejar, minimo 8 caracteres
static const char *TEMP_PATH="/.upload.tmp";
static const uint32_t MAX_ROM=0x90000;
static constexpr size_t MAX_PATH=72;
static constexpr int MAX_GAMES=48;
static constexpr uint32_t BOOT_MAGIC=0x4E455331;
struct BootRequest { uint32_t magic; char path[MAX_PATH]; };
RTC_NOINIT_ATTR static BootRequest bootRequest;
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
  // Mesma validacao da V3/mapper227, sem ampliar o escopo do core.
  bool supported=mapper==0 || mapper==1 || mapper==2 || mapper==3 || mapper==4 || mapper==7 || mapper==66 || mapper==227;
  if((h[7]&0x0f)!=0 || (h[6]&4) || !h[4] || !supported || size!=f.size()) return false;
  if((mapper==3 || mapper==4 || mapper==66) && !h[5]) return false;
  if((mapper==7 || mapper==66 || mapper==227) && h[4]<2) return false;
  if(mapper==227 && (h[4]!=32 || h[5]!=0)) return false;
  Serial.printf("ROM iNES mapper %u | PRG %u KiB | CHR %u KiB | %u bytes\n",mapper,h[4]*16,h[5]*8,(unsigned)size);
  return f.seek(0);
}
static bool mapearROM(const char *path){
  File f=LittleFS.open(path,"r");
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

// ROMs ficam na raiz do LittleFS. A particao nesrom continua sendo o cache de um jogo.
static bool gamePath(const String &p){
  if(p.length()<6 || p.length()>=MAX_PATH || p[0]!='/' || p.indexOf('/',1)>=0 || p.indexOf('\\')>=0 || p[1]=='.')return false;
  for(size_t i=1;i<p.length();i++){
    char c=p[i];
    if(!((c>='a'&&c<='z')||(c>='A'&&c<='Z')||(c>='0'&&c<='9')||strchr(" _-.()[]!+,&'",c)))return false;
  }
  String ext=p.substring(p.length()-4);ext.toLowerCase();return ext==".nes";
}
static String uploadPath(String name){
  name.replace('\\','/');int slash=name.lastIndexOf('/');if(slash>=0)name=name.substring(slash+1);
  name.trim();if(name.length()<5)return "";
  String ext=name.substring(name.length()-4);ext.toLowerCase();if(ext!=".nes")return "";
  String result="/";
  for(size_t i=0;i<name.length()-4 && result.length()<MAX_PATH-5;i++){
    char c=name[i];
    bool ok=(c>='a'&&c<='z')||(c>='A'&&c<='Z')||(c>='0'&&c<='9')||strchr(" _-.()[]!+,&'",c);
    result+=(ok?c:'_');
  }
  result+=".nes";
  return gamePath(result)?result:String("");
}
static String escapeHtml(const String &s){
  String r; r.reserve(s.length()+16);
  for(size_t i=0;i<s.length();i++)switch(s[i]){
    case '&':r+="&amp;";break;case '<':r+="&lt;";break;case '>':r+="&gt;";break;
    case '"':r+="&quot;";break;case '\'':r+="&#39;";break;default:r+=s[i];
  }return r;
}
static size_t freeFS(){if(!fsReady)return 0;size_t t=LittleFS.totalBytes(),u=LittleFS.usedBytes();return u<t?t-u:0;}
static void requestGame(const String &path){
  if(!gamePath(path)||!LittleFS.exists(path.c_str()))return;
  bootRequest.magic=0;
  snprintf(bootRequest.path,sizeof(bootRequest.path),"%s",path.c_str());
  bootRequest.magic=BOOT_MAGIC;
  telaMensagem("Iniciando jogo...");
  Serial.printf("JOGAR: %s | reinicio sem Wi-Fi\n",path.c_str());
  Serial.flush();delay(120);ESP.restart();
}

// Manager lives only in menu mode; never instantiate the HTTP server in game mode.
class GameManager {
  WebServer server{80};
  String paths[MAX_GAMES];
  int count=0,selected=0;
  bool dirty=true,apOK=false;
  String network, target, status;
  File incoming;
  size_t received=0;
  bool uploadOK=false, uploadSeen=false, uploadDone=false;
  uint8_t lastRaw=0, stable=0;
  uint32_t changed=0;

  void scan(){
    String old=(count>0)?paths[selected]:String("");
    for(auto &p:paths)p="";count=0;
    if(fsReady){
      File root=LittleFS.open("/");
      if(root){
        for(File f=root.openNextFile();f;f=root.openNextFile()){
          if(!f.isDirectory()){
            String p=f.name();if(!p.startsWith("/"))p=String("/")+p;
            if(gamePath(p)&&count<MAX_GAMES)paths[count++]=p;
          }f.close();
        }root.close();
      }
    }
    for(int i=1;i<count;i++)for(int j=i;j>0 && paths[j].compareTo(paths[j-1])<0;j--){String t=paths[j];paths[j]=paths[j-1];paths[j-1]=t;}
    selected=0;for(int i=0;i<count;i++)if(paths[i]==old)selected=i;
    dirty=true;
  }
  bool listed(const String &path){for(int i=0;i<count;i++)if(paths[i]==path)return true;return false;}
  void draw(){
    const char *names[MAX_GAMES];for(int i=0;i<count;i++)names[i]=paths[i].c_str()+1;
    telaMenu(names,count,selected,network.c_str(),(unsigned)(freeFS()/1024));dirty=false;
  }
  String page(const String &message){
    String h;if(!h.reserve(18000))return "Memoria insuficiente para pagina. Reinicie o ESP32.";
    h=F("<!doctype html><html lang='pt-BR'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>NES ESP32</title><style>body{background:#111827;color:#f8fafc;font:16px system-ui;margin:24px auto;padding:0 16px;max-width:720px}section{background:#1f2937;border-radius:12px;padding:16px;margin:16px 0}h1{color:#67e8f9}small{color:#cbd5e1}button,input{font:inherit;max-width:100%;margin:5px 0}button{background:#38bdf8;color:#082f49;border:0;border-radius:8px;padding:10px 14px;cursor:pointer}.del{background:#fb7185;color:#4c0519}.row{border-top:1px solid #475569;padding:10px 0;overflow-wrap:anywhere}form{margin:0}a{color:#67e8f9}</style><h1>NES ESP32 / Biblioteca</h1><small>Motor de video V9 | modo gerenciador</small>");
    if(message.length()){h+=F("<section>");h+=escapeHtml(message);h+=F("</section>");}
    h+=F("<section><b>Armazenamento:</b> ");h+=String(freeFS()/1024);h+=F(" KiB livres de ");h+=String(fsReady?LittleFS.totalBytes()/1024:0);h+=F(" KiB utilizaveis<br>ROM individual: ate 576 KiB (incluindo cabecalho)<br>Jogos: ");h+=String(count);h+=F(" / 48</section>");
    if(fsReady){
      h+=F("<section><h2>Adicionar jogo</h2><form action='/upload' method='post' enctype='multipart/form-data'><input required type='file' name='rom' accept='.nes'><br><button>Enviar ROM</button></form><small>Envie um jogo por vez. Nomes repetidos nao sao sobrescritos.</small></section>");
    }else h+=F("<section>LittleFS nao montado. Nenhuma formatacao automatica realizada.</section>");
    h+=F("<section><h2>Jogos instalados</h2>");if(!count)h+=F("Nenhum jogo encontrado.");
    for(int i=0;i<count;i++){
      File f=LittleFS.open(paths[i].c_str(),"r");unsigned n=f?(unsigned)f.size():0;f.close();
      String p=escapeHtml(paths[i]);h+=F("<div class='row'><b>");h+=escapeHtml(paths[i].substring(1));h+=F("</b><br><small>");h+=String(n/1024.0,1);h+=F(" KiB</small><form action='/play' method='post' style='display:inline-block;margin-left:12px'><input type='hidden' name='path' value=\"");h+=p;h+=F("\"><button>Jogar</button></form> <form action='/delete' method='post' style='display:inline-block' onsubmit=\"return confirm('Excluir este jogo?')\"><input type='hidden' name='path' value=\"");h+=p;h+=F("\"><button class='del'>Excluir</button></form></div>");
    }
    h+=F("</section><p>Ao jogar, o Wi-Fi sera desligado para liberar RAM. Pressione EN/RESET ou segure CIMA + START por 2 segundos para voltar ao menu.</p><a href='/'>Atualizar lista</a></html>");return h;
  }
  void sendPage(int code=200,const String &msg=""){
    server.sendHeader("Cache-Control","no-store");server.send(code,"text/html; charset=utf-8",page(msg));
  }
  void cleanup(){if(incoming)incoming.close();if(fsReady)LittleFS.remove(TEMP_PATH);}
  void fail(const char *msg){uploadOK=false;status=msg;cleanup();}
  void upload(){
    HTTPUpload &u=server.upload();
    if(u.status==UPLOAD_FILE_START){
      if(uploadSeen){fail("Envie apenas um arquivo por vez.");return;}
      uploadSeen=true;uploadDone=false;uploadOK=false;received=0;status="";target=uploadPath(u.filename);
      if(!fsReady){fail("LittleFS indisponivel.");return;}
      if(u.name!="rom"||!target.length()){fail("Selecione uma ROM .nes com nome valido.");return;}
      if(count>=MAX_GAMES){fail("Limite de 48 jogos atingido.");return;}
      if(LittleFS.exists(target.c_str())){fail("Ja existe um jogo com esse nome. Renomeie o arquivo no PC.");return;}
      cleanup();if(freeFS()<16384){fail("Espaco insuficiente.");return;}
      incoming=LittleFS.open(TEMP_PATH,"w");if(!incoming){fail("Nao foi possivel abrir arquivo temporario.");return;}
      uploadOK=true;Serial.printf("UPLOAD: %s\n",target.c_str());
    }else if(u.status==UPLOAD_FILE_WRITE){
      if(!uploadOK)return;
      if(u.currentSize>MAX_ROM-received){fail("ROM maior que 576 KiB.");return;}
      if(incoming.write(u.buf,u.currentSize)!=u.currentSize){fail("Espaco insuficiente ou erro de gravacao.");return;}
      received+=u.currentSize;
    }else if(u.status==UPLOAD_FILE_END){
      if(!uploadOK)return;
      incoming.close();File f=LittleFS.open(TEMP_PATH,"r");bool ok=received==u.totalSize&&validar(f);f.close();
      if(!ok){fail("ROM invalida, tamanho incorreto ou mapper nao suportado.");return;}
      uploadDone=true; // somente publica quando o POST termina
    }else if(u.status==UPLOAD_FILE_ABORTED){fail("Transferencia interrompida.");uploadSeen=false;uploadDone=false;}
  }
  void finishUpload(){
    bool ok=uploadSeen&&uploadOK&&uploadDone;
    if(ok){
      if(LittleFS.exists(target.c_str())||!LittleFS.rename(TEMP_PATH,target.c_str())){fail("Nao foi possivel salvar o jogo.");ok=false;}
      else{status=String("Jogo salvo: ")+target.substring(1);Serial.println(status);}
    }
    if(!ok){cleanup();if(!status.length())status="Nenhuma ROM recebida.";}
    uploadSeen=uploadOK=uploadDone=false;scan();sendPage(ok?200:400,status);
  }
  uint8_t buttons(){return (digitalRead(4)==LOW?1:0)|(digitalRead(33)==LOW?2:0)|(digitalRead(39)==LOW?4:0)|(digitalRead(34)==LOW?8:0)|(digitalRead(35)==LOW?16:0);}
  void input(){
    uint8_t raw=buttons();if(raw!=lastRaw){lastRaw=raw;changed=millis();}
    if(raw==stable||millis()-changed<30)return;
    uint8_t pressed=raw&~stable;stable=raw;if(!count)return;
    if(pressed& (1|4)){selected=(selected+count-1)%count;dirty=true;}
    else if(pressed&2){selected=(selected+1)%count;dirty=true;}
    else if(pressed&(8|16))requestGame(paths[selected]);
  }
public:
  void run(){
    pinMode(4,INPUT_PULLUP);pinMode(33,INPUT_PULLUP);pinMode(34,INPUT);pinMode(35,INPUT);pinMode(39,INPUT);
    stable=lastRaw=buttons();changed=millis();
    if(fsReady)LittleFS.remove(TEMP_PATH);scan();
    // Nao usar WiFi.begin() ou armazenar credenciais da rede residencial.
    WiFi.persistent(false);WiFi.mode(WIFI_AP);apOK=WiFi.softAP(AP_NAME,AP_PASSWORD);
    if(apOK){
      network=String(AP_NAME)+" | "+WiFi.softAPIP().toString();
      server.on("/",HTTP_GET,[this](){scan();sendPage();});
      server.on("/upload",HTTP_POST,[this](){finishUpload();},[this](){upload();});
      server.on("/delete",HTTP_POST,[this](){String p=server.arg("path");if(!fsReady||!gamePath(p)||!listed(p)){sendPage(404,"Jogo nao encontrado.");return;}bool ok=LittleFS.remove(p.c_str());scan();sendPage(ok?200:500,ok?"Jogo excluido.":"Erro ao excluir.");});
      server.on("/play",HTTP_POST,[this](){String p=server.arg("path");if(!fsReady||!gamePath(p)||!listed(p)){sendPage(404,"Jogo nao encontrado.");return;}File f=LittleFS.open(p.c_str(),"r");bool ok=validar(f);f.close();if(!ok){sendPage(400,"ROM invalida.");return;}server.send(200,"text/plain; charset=utf-8","Iniciando jogo. O Wi-Fi sera desligado.");delay(150);requestGame(p);});
      server.onNotFound([this](){server.send(404,"text/plain","Nao encontrado");});server.begin();
      Serial.printf("WIFI AP %s | IP %s\n",AP_NAME,WiFi.softAPIP().toString().c_str());
    }else{network="Wi-Fi falhou; EN para tentar";Serial.println("ERRO Wi-Fi AP");}
    if(!fsReady)network="LittleFS falhou - nao formatado";
    memoria();
    for(;;){
      if(apOK)server.handleClient();
      if(dirty)draw();
      input();delay(5);
    }
  }
};

void setup(){
  Serial.begin(115200);delay(250);setCpuFrequencyMhz(240);iniciarLCD();
  // Consome o pedido antes de qualquer operacao. Reset fisico volta ao menu.
  char chosen[MAX_PATH]={};
  if(esp_reset_reason()==ESP_RST_SW && bootRequest.magic==BOOT_MAGIC){
    memcpy(chosen,bootRequest.path,sizeof(chosen));chosen[sizeof(chosen)-1]=0;
  }
  bootRequest.magic=0;
  fsReady=montar();memoria();
  if(fsReady && chosen[0] && gamePath(String(chosen))){
    telaMensagem("Carregando ROM...");
    if(mapearROM(chosen)){
      memoria();iniciarEmulador(chosen);
      telaMensagem("Emulador terminou. Voltando...");delay(1000);ESP.restart();
    }
    telaMensagem("ROM invalida. Voltando ao menu.");delay(1300);
  }
  // Nao formatar LittleFS. Manager somente neste caminho, sem emulador em RAM.
  GameManager *manager=new(std::nothrow) GameManager;
  if(!manager){telaMensagem("Sem RAM para menu. Reinicie.");return;}
  manager->run();
}
void loop(){delay(1000);}
