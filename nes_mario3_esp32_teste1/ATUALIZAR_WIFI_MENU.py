from pathlib import Path
import re, shutil, datetime, sys

root=Path(__file__).resolve().parent
sketch=root/'nes_esp32'
payload=root/'WIFI_MENU_V11'

def replace_once(s, old, new):
    if s.count(old)!=1:
        raise RuntimeError('port.cpp diferente do esperado: '+old[:80])
    return s.replace(old,new,1)

def patch_port(s):
    if 'NES_MENU_V11' in s: return s
    if 'NES V9 |' not in s: raise RuntimeError('Restaure o port.cpp da V9 antes de instalar.')
    s=replace_once(s, 'static char romPath[]="/littlefs/mario.nes";', 'static char romPath[96]="/littlefs/mario.nes";')
    s=replace_once(s, 'void iniciarEmulador(){\n  gfx->fillScreen(0);char *args[]={romPath};', '''void iniciarEmulador(const char *path){
  snprintf(romPath,sizeof(romPath),"/littlefs%s",path);
  gfx->fillScreen(0);char *args[]={romPath};''')
    s=replace_once(s, 'void iniciarEmulador(const char *path){', '''// NES_MENU_V11: interface do menu. So chamada antes de iniciar o emulador.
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
  gfx->setTextSize(1);gfx->setTextColor(muted,bg);gfx->setCursor(12,304);gfx->print("Wi-Fi somente no menu | CIMA + START 2s: voltar");
}
void iniciarEmulador(const char *path){''')
    s=replace_once(s,'  bool a=digitalRead(34)==LOW, start=digitalRead(35)==LOW;','''  bool a=digitalRead(34)==LOW, start=digitalRead(35)==LOW;
  // Retorno limpo ao menu, sem manter o emulador e o Wi-Fi juntos na RAM.
  static bool returnHeld=false;static uint32_t returnSince=0;
  if(start && digitalRead(39)==LOW){
    if(!returnHeld){returnHeld=true;returnSince=millis();}
    if(millis()-returnSince>=2000){Serial.println("MENU: reiniciando");ESP.restart();}
  }else{returnHeld=false;}''')
    return s

def main():
    ino=sketch/'nes_esp32.ino'; port=sketch/'port.cpp'; partitions=sketch/'partitions.csv'
    for p in [ino,port,partitions,sketch/'src'/'nes'/'map227.c']:
        if not p.is_file():raise RuntimeError('Projeto V3/V9 funcional nao encontrado: '+str(p))
    if not re.search(r'nesrom\s*,\s*data\s*,\s*0x40\s*,\s*0x200000\s*,\s*0x90000',partitions.read_text()):
        raise RuntimeError('Tabela V3 nao encontrada. Nao alterei as particoes.')
    duplicates=[p.name for p in sketch.glob('port*.cpp') if p.name!='port.cpp']
    if duplicates:raise RuntimeError('Mova os backups .cpp para fora da pasta do sketch: '+', '.join(duplicates))
    current=port.read_text(encoding='utf-8')
    # Se a ultima versao ativa for V10, volta para o motor V9 incluido no pacote,
    # preservando o estado do botao B. Nenhuma outra versao e sobrescrita.
    if 'NES V10 |' in current:
        base=(payload/'port_v9_original.txt').read_text(encoding='utf-8')
        m=re.search(r'BOTAO_B\s*=\s*(true|false)',current)
        if m:base=re.sub(r'(BOTAO_B\s*=\s*)(true|false)',lambda x:x.group(1)+m.group(1),base,count=1)
    else:base=current
    new=patch_port(base)
    newino=(payload/'nes_esp32.ino').read_bytes()
    backup=root/('BACKUP_ANTES_WIFI_'+datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    backup.mkdir();shutil.copy2(ino,backup/ino.name);shutil.copy2(port,backup/port.name)
    port.write_text(new,encoding='utf-8');ino.write_bytes(newino)
    print('OK: menu + Wi-Fi instalados; motor de video V9 preservado.')
    print('Backup:',backup)
    print('Compile e grave sem apagar a Flash; nao execute 1_PREPARAR_CORE.bat.')

if __name__=='__main__':
    try:main()
    except Exception as exc:print('ERRO:',exc);sys.exit(1)
