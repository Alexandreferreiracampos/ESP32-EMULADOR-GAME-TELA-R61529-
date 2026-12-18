#pragma once
#include <Arduino.h>

// V13.2 - controle serial NES, alimentado APENAS em 3,3 V.
// GPIO27 permanece RS/DC do LCD. 4/33 eram botoes; 34 era o A.
// GPIO34 e somente entrada: pull-up EXTERNO 10 kOhm para 3,3 V.
static constexpr int CONTROLE_LATCH = 4;
static constexpr int CONTROLE_CLOCK = 33;
static constexpr int CONTROLE_DATA = 34;
// Primeira versao usa os mesmos tempos e 16 clocks do teste funcional.
static constexpr unsigned CONTROLE_LATCH_US = 100;
static constexpr unsigned CONTROLE_CLOCK_US = 100;

enum ControleBotao : uint8_t {
  PAD_A=1u<<0, PAD_B=1u<<1, PAD_SELECT=1u<<2, PAD_START=1u<<3,
  PAD_UP=1u<<4, PAD_DOWN=1u<<5, PAD_LEFT=1u<<6, PAD_RIGHT=1u<<7
};

// Reserva os pinos reais do LCD V13.1, I2S1 audio, UART e flash.
constexpr bool controlePinoReservado(int p) {
  return p==13||p==14||p==16||p==17||p==18||p==19||p==21||p==22||
         p==23||p==25||p==26||p==27||p==32||
         p==2||p==5||p==15||p==1||p==3||(p>=6&&p<=11);
}
static_assert(!controlePinoReservado(CONTROLE_LATCH) &&
              !controlePinoReservado(CONTROLE_CLOCK) &&
              !controlePinoReservado(CONTROLE_DATA), "Controle conflita com LCD/audio/flash/UART");
static_assert(CONTROLE_LATCH!=CONTROLE_CLOCK && CONTROLE_LATCH!=CONTROLE_DATA &&
              CONTROLE_CLOCK!=CONTROLE_DATA, "GPIOs repetidos no controle");
static_assert(CONTROLE_LATCH<34 && CONTROLE_CLOCK<34, "LATCH e CLOCK precisam de GPIO de saida");

inline void controleIniciar() {
  pinMode(CONTROLE_LATCH, OUTPUT);
  pinMode(CONTROLE_CLOCK, OUTPUT);
  pinMode(CONTROLE_DATA, INPUT); // pull-up externo do GPIO34
  digitalWrite(CONTROLE_LATCH, LOW);
  digitalWrite(CONTROLE_CLOCK, HIGH);
  Serial.printf("NES V13.2 | CONTROLE 3V3 | LATCH %d | CLOCK %d | DATA %d | 16 clocks | %u us\n",
                CONTROLE_LATCH, CONTROLE_CLOCK, CONTROLE_DATA, CONTROLE_CLOCK_US);
}

// Retorna 1 em cada bit pressionado, ja invertido em relacao ao fio DATA.
// Preserva o ciclo de 16 pulsos do teste, mas o NES usa os primeiros 8.
// Chamado sequencialmente pelo menu OU pelo core NES (nunca pelo worker LCD).
inline uint8_t controleLer() {
  uint8_t pressed=0;
  digitalWrite(CONTROLE_CLOCK,HIGH);
  digitalWrite(CONTROLE_LATCH,HIGH);
  delayMicroseconds(CONTROLE_LATCH_US);
  digitalWrite(CONTROLE_LATCH,LOW);
  delayMicroseconds(CONTROLE_LATCH_US);
  for(unsigned i=0;i<16;i++) {
    digitalWrite(CONTROLE_CLOCK,LOW);
    delayMicroseconds(CONTROLE_CLOCK_US);
    if(i<8 && digitalRead(CONTROLE_DATA)==LOW) pressed |= uint8_t(1u<<i);
    digitalWrite(CONTROLE_CLOCK,HIGH);
    delayMicroseconds(CONTROLE_CLOCK_US);
  }
  return pressed;
}

// Diagnostico somente no menu, quando o estado estabilizado mudar.
inline void controleLog(uint8_t buttons) {
  static const char* const nomes[]={"A","B","SELECT","START","CIMA","BAIXO","ESQUERDA","DIREITA"};
  Serial.print("CONTROLE | RAW: ");
  for(unsigned i=0;i<8;i++) {Serial.print((buttons&(1u<<i))?0:1);Serial.print(' ');}
  Serial.print("| BOTOES: ");
  if(!buttons) Serial.print("NENHUM");
  for(unsigned i=0;i<8;i++) if(buttons&(1u<<i)) {Serial.print(nomes[i]);Serial.print(' ');}
  Serial.println();
}
