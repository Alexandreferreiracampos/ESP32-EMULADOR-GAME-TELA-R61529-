"""Pong USB - Turing 3.5 Rev A, Windows, 480x320. Python 3.10+.
Instale: py -m pip install pyserial pillow
Protocolo: https://github.com/mathoudebine/turing-smart-screen-python/wiki/Control-screen-from-your-own-code
"""
import argparse
import math
import random
import time
from PIL import Image, ImageDraw, ImageFont

W,H=480,320
TOP,BOTTOM=48,285
PH,PW,R=48,8,4
LEFT,RIGHT=19,453
BG='#050b16'; INK='#dbeafe'; CYAN='#43e9ff'; PINK='#ff648b'

def font(size):
    for name in ('consolab.ttf','DejaVuSansMono-Bold.ttf','arialbd.ttf'):
        try: return ImageFont.truetype(name,size)
        except OSError: pass
    return ImageFont.load_default()
F14,F18,F26=map(font,(14,18,26))

def clamp(v,a,b): return max(a,min(b,v))

class LCD:
    def __init__(self,port,reverse=False,flow=True):
        import serial
        self.s=serial.Serial(port,115200,timeout=.7,write_timeout=40,rtscts=flow)
        try:
            self.s.write(b'\x45'*6)
            print('HELLO:',self.s.read(6).hex() or '(sem resposta)',flush=True)
            self.s.reset_input_buffer()
            self.command(109); self.command(110,65)
            self.s.write(bytes([0,0,0,0,0,121,103 if reverse else 102,1,224,1,64,0,0,0,0,0]))
            time.sleep(.15)
        except BaseException:
            self.s.close(); raise
    def command(self,code,x=0,y=0,x2=0,y2=0):
        packed=(x<<30)|(y<<20)|(x2<<10)|y2
        self.s.write(packed.to_bytes(5,'big')+bytes([code]))
    def draw(self,im,x=0,y=0):
        w,h=im.size
        assert 0<=x<x+w<=W and 0<=y<y+h<=H
        raw=bytearray(w*h*2)
        for i,(r,g,b) in enumerate(im.convert('RGB').getdata()):
            v=((r&248)<<8)|((g&252)<<3)|(b>>3)
            raw[2*i]=v&255; raw[2*i+1]=v>>8
        self.command(197,x,y,x+w-1,y+h-1)
        for start in range(0,len(raw),W*8): self.s.write(raw[start:start+W*8])
    def close(self): self.s.close()

class Game:
    def __init__(self,two=False):
        self.two=two; self.score=[0,0]; self.paused=False; self.winner=None
        self.paddles=[(TOP+BOTTOM)/2]*2
        self.serve(random.choice((-1,1)))
        self.ready=True
    def serve(self,direction):
        self.x=W/2; self.y=(TOP+BOTTOM)/2
        self.vx=direction*135; self.vy=random.choice((-1,1))*random.uniform(40,75)
        self.ready=True
    def step(self,dt,p1=0,p2=0):
        if self.paused or self.winner is not None: return
        if not self.two:
            target=self.y if self.vx>0 and not self.ready else (TOP+BOTTOM)/2
            p2=clamp((target-self.paddles[1])/18,-1,1)
        for i,v in enumerate((p1,p2)):
            self.paddles[i]=clamp(self.paddles[i]+v*(190 if i==0 or self.two else 133)*dt,TOP+PH/2+2,BOTTOM-PH/2-2)
        if self.ready: return
        ox=self.x
        self.x+=self.vx*dt; self.y+=self.vy*dt
        if self.y<TOP+R+1: self.y=2*(TOP+R+1)-self.y; self.vy=abs(self.vy)
        if self.y>BOTTOM-R-1: self.y=2*(BOTTOM-R-1)-self.y; self.vy=-abs(self.vy)
        lp=LEFT+PW+R; rp=RIGHT-R
        for i,plane in enumerate((lp,rp)):
            hit=(self.vx<0 and ox>=plane>=self.x) if i==0 else (self.vx>0 and ox<=plane<=self.x)
            if hit and abs(self.y-self.paddles[i])<=PH/2+R:
                angle=clamp((self.y-self.paddles[i])/(PH/2),-1,1)*0.95
                speed=min(300,math.hypot(self.vx,self.vy)*1.06)
                self.x=plane; self.vx=(1 if i==0 else -1)*speed*math.cos(angle); self.vy=speed*math.sin(angle)
        if self.x< -R or self.x>W+R:
            i=1 if self.x<0 else 0; self.score[i]+=1
            if self.score[i]>=7: self.winner=i
            else: self.serve(1 if i==0 else -1)
    def message(self):
        if self.winner is not None: return ('VOCE' if self.winner==0 and not self.two else 'CPU' if not self.two else f'JOGADOR {self.winner+1}')+' VENCEU!  R: REINICIAR'
        if self.paused: return 'PAUSADO - P PARA CONTINUAR'
        if self.ready: return 'ESPACO PARA SACAR'
        return 'W/S + SETAS: MOVER' if self.two else 'W/S OU SETAS: MOVER'
    def render(self):
        im=Image.new('RGB',(W,H),BG); d=ImageDraw.Draw(im)
        d.text((13,7),'PONG',font=F26,fill=CYAN)
        d.text((W//2,4),f'{self.score[0]:02} : {self.score[1]:02}',font=F26,fill=INK,anchor='mt')
        d.text((467,12),'2 JOG.' if self.two else 'VS CPU',font=F18,fill=PINK,anchor='rt')
        d.rectangle((7,TOP,472,BOTTOM),outline='#25405c',width=2)
        for y in range(TOP+7,BOTTOM-5,16): d.rectangle((239,y,240,y+7),fill='#25405c')
        for i,x in enumerate((LEFT,RIGHT)):
            y=round(self.paddles[i]); d.rectangle((x,y-PH//2,x+PW-1,y+PH//2-1),fill=(CYAN,PINK)[i])
        if self.winner is None:
            x,y=round(self.x),round(self.y)
            d.ellipse((x-R,y-R,x+R,y+R),fill='#ffffff')
        d.text((240,296),self.message(),font=F14,anchor='mt',fill=INK)
        return im
    def boxes(self):
        x,y=round(self.x),round(self.y)
        return [(LEFT,round(self.paddles[0])-PH//2,LEFT+PW,round(self.paddles[0])+PH//2),
                (RIGHT,round(self.paddles[1])-PH//2,RIGHT+PW,round(self.paddles[1])+PH//2),
                (max(0,min(W,x-R)),max(0,y-R),max(0,min(W,x+R+1)),min(H,y+R+1)) if self.winner is None else None,
                (0,0,W,42),(0,290,W,H)]

def union(a,b): return (min(a[0],b[0]),min(a[1],b[1]),max(a[2],b[2]),max(a[3],b[3]))
def update(lcd,old,new,oldboxes,newboxes):
    from PIL import ImageChops
    # Only repaint changed sprite bounds, score and footer; restore background from new image.
    for a,b in zip(oldboxes,newboxes):
        boxes=[r for r in (a,b) if r and r[0]<r[2] and r[1]<r[3]]
        if not boxes: continue
        if len(boxes)==2 and max(a[0],b[0])<=min(a[2],b[2])+2 and max(a[1],b[1])<=min(a[3],b[3])+2:
            boxes=[union(a,b)]
        for box in dict.fromkeys(boxes):
            current=new.crop(box); delta=ImageChops.difference(old.crop(box),current).getbbox()
            if delta:
                lcd.draw(current.crop(delta),box[0]+delta[0],box[1]+delta[1])

def main():
    p=argparse.ArgumentParser(description='Pong para Turing Smart Screen 3.5 USB')
    p.add_argument('--port',default='COM4'); p.add_argument('--reverse',action='store_true'); p.add_argument('--no-flow',action='store_true')
    p.add_argument('--two-player',action='store_true'); p.add_argument('--fps',type=int,default=25); p.add_argument('--preview',action='store_true')
    args=p.parse_args(); game=Game(args.two_player)
    if args.preview: game.render().save('pong_preview.png'); return
    if not 5<=args.fps<=60: p.error('--fps deve estar entre 5 e 60')
    import ctypes,msvcrt
    pressed=lambda vk: bool(ctypes.windll.user32.GetAsyncKeyState(vk)&0x8000)
    lcd=None
    try:
        lcd=LCD(args.port,args.reverse,not args.no_flow)
        print('PONG: W/S ou setas. ESPACO: sacar. P: pausa. R: reiniciar. ESC: sair.',flush=True)
        print('No modo 2 jogadores: W/S esquerda, setas cima/baixo direita.',flush=True)
        print('Mantenha o PowerShell selecionado; as teclas de movimento sao lidas enquanto o jogo roda.',flush=True)
        old=game.render(); oldboxes=game.boxes(); t=time.perf_counter(); lcd.draw(old); lcd.s.flush()
        print(f'Tela inicial enviada em {time.perf_counter()-t:.2f}s.',flush=True)
        previous=time.perf_counter(); interval=1/args.fps
        while True:
            start=time.perf_counter(); dt=min(.05,start-previous); previous=start
            while msvcrt.kbhit():
                k=msvcrt.getwch().lower()
                if k in ('\x00','\xe0'): msvcrt.getwch(); continue
                if k=='\x1b': return
                if k=='r': game=Game(args.two_player)
                if k=='p' and game.winner is None: game.paused=not game.paused
                if k==' ' and game.winner is None and not game.paused: game.ready=False
            ws=int(pressed(0x53))-int(pressed(0x57)); arrows=int(pressed(0x28))-int(pressed(0x26))
            game.step(dt,ws if args.two_player else clamp(ws+arrows,-1,1),arrows)
            new=game.render(); newboxes=game.boxes(); update(lcd,old,new,oldboxes,newboxes); old,oldboxes=new,newboxes
            time.sleep(max(0.001,interval-(time.perf_counter()-start)))
    except KeyboardInterrupt: pass
    except Exception as e:
        print('ERRO:',e,'\nFeche o software original, confira a COM e reconecte a tela.',flush=True); raise
    finally:
        if lcd: lcd.close()

if __name__=='__main__': main()
