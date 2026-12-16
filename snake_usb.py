"""Snake USB - Turing Smart Screen 3.5 Rev A (480x320), Windows.
Dependencias: py -m pip install pyserial pillow
"""
import argparse
import random
import time
from collections import deque
from PIL import Image, ImageDraw, ImageFont, ImageChops

W,H=480,320
COLS,ROWS,CELL=28,15,16
X,Y=16,48
BG='#07121a'; GRID='#10232b'; GREEN='#3be673'; HEAD='#afff79'; FOOD='#ff526b'; TEXT='#dcecf0'

def font(n):
    for name in ('consolab.ttf','DejaVuSansMono-Bold.ttf','arialbd.ttf'):
        try: return ImageFont.truetype(name,n)
        except OSError: pass
    return ImageFont.load_default()
F14,F18,F26=map(font,(14,18,26))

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
    def __init__(self,best=0):
        self.best=best; self.score=0; self.ready=True; self.paused=False
        self.over=False; self.won=False
        self.body=deque([(8,7),(7,7),(6,7),(5,7)])
        self.direction=(1,0); self.pending=self.direction; self.turned=False
        self.food=self.new_food()
    def new_food(self):
        occupied=set(self.body)
        free=[(x,y) for y in range(ROWS) for x in range(COLS) if (x,y) not in occupied]
        return random.choice(free) if free else None
    def turn(self,d):
        if self.over or self.won or self.paused or self.turned: return
        if d==(-self.direction[0],-self.direction[1]): return
        self.pending=d; self.turned=d!=self.direction; self.ready=False
    def step(self):
        if self.ready or self.paused or self.over or self.won: return
        self.direction=self.pending; self.turned=False
        x,y=self.body[0]; dx,dy=self.direction; nxt=(x+dx,y+dy)
        eating=nxt==self.food
        occupied=set(self.body if eating else list(self.body)[:-1])
        if not (0<=nxt[0]<COLS and 0<=nxt[1]<ROWS) or nxt in occupied:
            self.over=True; return
        self.body.appendleft(nxt)
        if eating:
            self.score+=10; self.best=max(self.best,self.score); self.food=self.new_food()
            if self.food is None: self.won=True
        else: self.body.pop()
    def message(self):
        if self.won: return 'VOCE VENCEU!  R: REINICIAR'
        if self.over: return 'GAME OVER  |  R: REINICIAR'
        if self.paused: return 'PAUSADO  |  P: CONTINUAR'
        if self.ready: return 'SETAS / WASD OU ESPACO PARA JOGAR'
        return 'SETAS / WASD: MOVER   P: PAUSA   ESC: SAIR'
    def render(self):
        im=Image.new('RGB',(W,H),BG); d=ImageDraw.Draw(im)
        d.text((15,8),'SNAKE',font=F26,fill=HEAD)
        d.text((465,6),f'PONTOS {self.score:04}',font=F18,anchor='rt',fill=TEXT)
        d.text((465,28),f'RECORDE {self.best:04}',font=F14,anchor='rt',fill=GREEN)
        d.rectangle((X-2,Y-2,X+COLS*CELL+1,Y+ROWS*CELL+1),outline='#347154',width=2)
        for y in range(ROWS):
            for x in range(COLS):
                if (x+y)%2==0:
                    a,b=X+x*CELL,Y+y*CELL
                    d.rectangle((a,b,a+CELL-1,b+CELL-1),fill=GRID)
        if self.food is not None:
            x,y=self.food; a,b=X+x*CELL,Y+y*CELL
            d.ellipse((a+2,b+2,a+13,b+13),fill=FOOD)
            d.ellipse((a+4,b+3,a+6,b+5),fill='#ffccd3')
        for i,(x,y) in reversed(list(enumerate(self.body))):
            a,b=X+x*CELL,Y+y*CELL
            d.rounded_rectangle((a+1,b+1,a+14,b+14),radius=4,fill=HEAD if i==0 else GREEN)
            if i==0:
                dx,dy=self.direction
                if dx: eyes=[(a+(11 if dx>0 else 4),b+5),(a+(11 if dx>0 else 4),b+10)]
                else: eyes=[(a+5,b+(11 if dy>0 else 4)),(a+10,b+(11 if dy>0 else 4))]
                for ex,ey in eyes: d.rectangle((ex-1,ey-1,ex,ey),fill=BG)
        d.text((240,299),self.message(),font=F14,anchor='mt',fill=FOOD if self.over else TEXT)
        return im

def update(lcd,old,new):
    # Merge contiguous changed grid cells on each row. Static board stays on the LCD.
    diff=ImageChops.difference(old,new)
    def send(box):
        delta=diff.crop(box).getbbox()
        if delta:
            a,b=box[:2]; x,y,ex,ey=delta
            rect=(a+x,b+y,a+ex,b+ey)
            lcd.draw(new.crop(rect),rect[0],rect[1])
    send((0,0,W,Y-2)); send((0,Y+ROWS*CELL+2,W,H))
    for y in range(ROWS):
        b=Y+y*CELL; start=None
        for x in range(COLS+1):
            changed=x<COLS and diff.crop((X+x*CELL,b,X+(x+1)*CELL,b+CELL)).getbbox() is not None
            if changed and start is None: start=x
            elif not changed and start is not None:
                send((X+start*CELL,b,X+x*CELL,b+CELL)); start=None

def main():
    p=argparse.ArgumentParser(description='Snake para Turing Smart Screen 3.5 USB')
    p.add_argument('--port',default='COM4'); p.add_argument('--reverse',action='store_true'); p.add_argument('--no-flow',action='store_true')
    p.add_argument('--speed',type=float,default=.16,help='segundos entre movimentos, menor = mais rapido')
    p.add_argument('--preview',action='store_true')
    args=p.parse_args()
    if not .05<=args.speed<=2: p.error('--speed deve estar entre 0.05 e 2')
    game=Game()
    if args.preview: game.render().save('snake_preview.png'); return
    import msvcrt
    normal={'w':(0,-1),'s':(0,1),'a':(-1,0),'d':(1,0)}
    arrows={'H':(0,-1),'P':(0,1),'K':(-1,0),'M':(1,0)}
    lcd=None
    try:
        lcd=LCD(args.port,args.reverse,not args.no_flow)
        print('SNAKE: setas/WASD. ESPACO: iniciar. P: pausa. R: reiniciar. ESC: sair.',flush=True)
        print('Mantenha o PowerShell em foco.',flush=True)
        old=game.render(); lcd.draw(old); lcd.s.flush()
        deadline=time.monotonic()+args.speed
        while True:
            while msvcrt.kbhit():
                key=msvcrt.getwch()
                if key in ('\x00','\xe0'):
                    d=arrows.get(msvcrt.getwch())
                    if d: game.turn(d)
                    continue
                key=key.lower()
                if key=='\x1b': return
                if key=='r': game=Game(game.best); deadline=time.monotonic()+args.speed
                elif key=='p' and not game.ready and not game.over and not game.won: game.paused=not game.paused
                elif key==' ' and game.ready: game.ready=False
                elif key in normal: game.turn(normal[key])
            now=time.monotonic()
            if now>=deadline:
                game.step(); deadline=now+max(.055,args.speed*(.965**(game.score//10)))
            new=game.render(); update(lcd,old,new); old=new
            time.sleep(.025)
    except KeyboardInterrupt: pass
    except Exception as e:
        print('ERRO:',e,'\nFeche o software original, confira a COM e reconecte a tela.',flush=True); raise
    finally:
        if lcd: lcd.close()

if __name__=='__main__': main()
