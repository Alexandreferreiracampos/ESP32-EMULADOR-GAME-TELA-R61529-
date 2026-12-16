"""Mini Pac-Man para Turing Smart Screen 3.5 Rev A (Windows).
Protocolo de tela documentado pelo projeto turing-smart-screen-python.
https://github.com/mathoudebine/turing-smart-screen-python/wiki/Control-screen-from-your-own-code
"""
import argparse
import math
import random
import time
from collections import deque
from PIL import Image, ImageDraw, ImageFont

W, H, CELL = 480, 320, 20
MAZE = (
    '#######################',
    '#o....#.........#....o#',
    '#.###.#.###.###.#.###.#',
    '#.....................#',
    '#.###.###.#.###.###.#.#',
    '#.....#...#...#.......#',
    '#####.#.#...#.#.#######',
    '#.......#...#.........#',
    '#.###.#.#####.#.###.#.#',
    '#.....#.......#.......#',
    '#.###.###.#.###.###.#.#',
    '#o...................o#',
    '#######################',
)
OX, OY = 10, 40
START = (11, 11)
SPAWNS = [(10, 6), (11, 6), (12, 5), (11, 7)]
COLORS = ['#ff4040', '#ff9bd5', '#26e6fa', '#ffa538']
DIRS = [(1,0), (0,1), (-1,0), (0,-1)]
KEYS = {'w':(0,-1),'a':(-1,0),'s':(0,1),'d':(1,0), 'H':(0,-1),'K':(-1,0),'P':(0,1),'M':(1,0)}

def add(p,d): return p[0]+d[0],p[1]+d[1]
def walk(p):
    x,y=p
    return 0 <= y < len(MAZE) and 0 <= x < len(MAZE[y]) and MAZE[y][x] != '#'
def neighbors(p): return [add(p,d) for d in DIRS if walk(add(p,d))]
def distances(p):
    out={p:0}; q=deque([p])
    while q:
        a=q.popleft()
        for b in neighbors(a):
            if b not in out: out[b]=out[a]+1; q.append(b)
    return out

def font(size):
    try: return ImageFont.truetype('arialbd.ttf', size)
    except OSError: return ImageFont.load_default(size=size)
F20, F17, F14 = font(20), font(17), font(14)

class LCD:
    def __init__(self, port, reverse=False, flow=True):
        import serial
        self.s=serial.Serial(port,115200,timeout=0.7,write_timeout=40,rtscts=flow)
        try:
            self.s.write(b'\x45'*6)
            response=self.s.read(6)
            self.s.reset_input_buffer()
            print('Resposta HELLO:', response.hex() or '(sem resposta: normal na Turing original)', flush=True)
            self.cmd(109)
            self.cmd(110, 65)
            self.s.write(bytes([0,0,0,0,0,121,103 if reverse else 102,1,224,1,64,0,0,0,0,0]))
            time.sleep(.15)
        except BaseException:
            self.s.close(); raise
    def cmd(self, code, x=0,y=0,x2=0,y2=0):
        # Four 10-bit coordinates packed into five bytes, followed by opcode.
        packed=(x<<30)|(y<<20)|(x2<<10)|y2
        self.s.write(packed.to_bytes(5,'big')+bytes([code]))
    def draw(self,img,x=0,y=0):
        w,h=img.size
        assert 0<=x<x+w<=W and 0<=y<y+h<=H
        raw=bytearray(w*h*2)
        for i,(r,g,b) in enumerate(img.convert('RGB').getdata()):
            v=((r&248)<<8)|((g&252)<<3)|(b>>3)
            raw[2*i]=v&255; raw[2*i+1]=v>>8
        self.cmd(197,x,y,x+w-1,y+h-1)
        for offset in range(0,len(raw),W*8): self.s.write(raw[offset:offset+W*8])
    def close(self): self.s.close()

class Game:
    def __init__(self):
        self.dots={(x,y) for y,row in enumerate(MAZE) for x,v in enumerate(row) if v in '.o'}
        self.power={(x,y) for y,row in enumerate(MAZE) for x,v in enumerate(row) if v=='o'}
        self.dots.discard(START)
        self.score=0; self.lives=3; self.tick=0; self.fright=0; self.status='PRONTO'; self.paused=False
        self.reset_positions()
    def reset_positions(self):
        self.p=START; self.direction=(0,0); self.want=(0,0)
        self.ghosts=SPAWNS.copy(); self.prev=SPAWNS.copy(); self.fright=0; self.grace=10
    def step(self):
        if self.paused or self.status!='JOGANDO': return
        self.tick+=1
        self.fright=max(0,self.fright-1); self.grace=max(0,self.grace-1)
        oldp=self.p; oldg=self.ghosts.copy()
        if self.want!=(0,0) and walk(add(self.p,self.want)): self.direction=self.want
        if walk(add(self.p,self.direction)): self.p=add(self.p,self.direction)
        if self.p in self.dots:
            self.dots.remove(self.p); self.score+=10
            if self.p in self.power:
                self.power.remove(self.p); self.score+=40; self.fright=45
        if self.tick%2==0:
            ds=distances(self.p)
            for i,g in enumerate(self.ghosts):
                if self.tick < i*8: continue
                opts=neighbors(g); forward=[v for v in opts if v!=self.prev[i]] or opts
                if not forward: continue
                if random.random()<0.22: nxt=random.choice(forward)
                else: nxt=(max if self.fright else min)(forward,key=lambda v:ds.get(v,999))
                self.prev[i]=g; self.ghosts[i]=nxt
        for i,g in enumerate(self.ghosts):
            if g==self.p or (oldg[i]==self.p and g==oldp):
                if self.fright:
                    self.score+=200; self.ghosts[i]=SPAWNS[i]; self.prev[i]=SPAWNS[i]
                elif not self.grace:
                    self.lives-=1
                    if self.lives<=0: self.status='FIM DE JOGO'
                    else: self.reset_positions(); self.status='PRONTO'
                    break
        if not self.dots and self.lives>0: self.status='VITORIA!'
    def render(self):
        im=Image.new('RGB',(W,H),'black'); d=ImageDraw.Draw(im)
        d.text((10,5),'PAC-MAN',font=F20,fill='#ffe33a')
        d.text((166,7),f'PONTOS {self.score:05}',font=F17,fill='white')
        d.text((368,7),f'VIDAS {self.lives}',font=F17,fill='#ffe33a')
        for y,row in enumerate(MAZE):
            for x,v in enumerate(row):
                px,py=OX+x*CELL,OY+y*CELL
                if v=='#':
                    d.rectangle((px,py,px+19,py+19),fill='#061347')
                    for dx,dy in DIRS:
                        if walk((x+dx,y+dy)):
                            if dx==-1: d.line((px,py,px,py+19),fill='#4269ff',width=2)
                            if dx==1: d.line((px+19,py,px+19,py+19),fill='#4269ff',width=2)
                            if dy==-1: d.line((px,py,px+19,py),fill='#4269ff',width=2)
                            if dy==1: d.line((px,py+19,px+19,py+19),fill='#4269ff',width=2)
                elif (x,y) in self.dots:
                    r=4 if (x,y) in self.power else 2
                    d.ellipse((px+10-r,py+10-r,px+10+r,py+10+r),fill='#ffe0a6')
        for i,(x,y) in enumerate(self.ghosts):
            px,py=OX+x*CELL,OY+y*CELL; c='#233dff' if self.fright else COLORS[i]
            d.ellipse((px+2,py+1,px+17,py+16),fill=c)
            d.rectangle((px+2,py+9,px+17,py+16),fill=c)
            for j in (2,8,14): d.polygon([(px+j,py+15),(px+j+3,py+19),(px+j+5,py+15)],fill=c)
            for j in (5,12):
                d.ellipse((px+j,py+5,px+j+4,py+10),fill='white'); d.point((px+j+2,py+8),fill='#121d88')
        x,y=self.p; px,py=OX+x*CELL,OY+y*CELL
        direction=self.direction if self.direction!=(0,0) else (1,0)
        angle=math.degrees(math.atan2(direction[1],direction[0])); opening=34 if self.tick%2 else 13
        d.pieslice((px+1,py+1,px+18,py+18),angle+opening,angle+360-opening,fill='#ffdf00')
        footer='SETAS / WASD   |   P: PAUSA   |   ESC: SAIR'
        if self.paused: footer='PAUSADO - P para continuar'
        elif self.status=='PRONTO': footer='PRESSIONE UMA SETA PARA JOGAR'
        elif self.status!='JOGANDO': footer=self.status+' - R para reiniciar'
        elif self.fright: footer='PODER ATIVO! COMA OS FANTASMAS'
        d.text((240,307),footer,font=F14,anchor='mt',fill='white')
        return im

def update(lcd,old,new):
    if old is None: lcd.draw(new); return
    from PIL import ImageChops
    # Compare each row of tiles; merge adjacent dirty tiles, never redraw whole maze.
    for y in range(0,H,CELL):
        run=None
        for x in range(0,W+CELL,CELL):
            box=(x,y,min(x+CELL,W),min(y+CELL,H))
            changed=x<W and ImageChops.difference(old.crop(box),new.crop(box)).getbbox() is not None
            if changed and run is None: run=x
            if not changed and run is not None:
                lcd.draw(new.crop((run,y,x,min(y+CELL,H))),run,y); run=None

def main():
    parser=argparse.ArgumentParser(description='Pac-Man USB Turing 3.5 Rev A')
    parser.add_argument('--port',default='COM4'); parser.add_argument('--reverse',action='store_true')
    parser.add_argument('--no-flow',action='store_true'); parser.add_argument('--speed',type=float,default=0.16)
    parser.add_argument('--preview',action='store_true',help='Salvar uma imagem de teste e sair (sem LCD)')
    args=parser.parse_args(); game=Game()
    if args.preview: game.render().save('pacman_preview.png'); return
    import msvcrt
    lcd=None
    try:
        lcd=LCD(args.port,args.reverse,not args.no_flow)
        print('Pac-Man: setas ou WASD; P pausa; R reinicia; ESC sai. Mantenha este terminal em foco.',flush=True)
        old=game.render(); print('Enviando tela inicial...',flush=True)
        t=time.perf_counter(); lcd.draw(old); lcd.s.flush(); print(f'Tela inicial enviada em {time.perf_counter()-t:.2f}s.',flush=True)
        while True:
            t=time.perf_counter()
            while msvcrt.kbhit():
                k=msvcrt.getwch(); special=k in ('\x00','\xe0')
                if special: k=msvcrt.getwch()
                elif k=='\x1b': return
                elif k.lower()=='r': game=Game(); continue
                elif k.lower()=='p' and game.status=='JOGANDO': game.paused=not game.paused; continue
                direction=KEYS.get(k if special else k.lower())
                if direction:
                    game.want=direction
                    if game.status=='PRONTO': game.status='JOGANDO'
            game.step(); new=game.render(); update(lcd,old,new); old=new
            time.sleep(max(0.01,max(0.05,args.speed)-(time.perf_counter()-t)))
    except KeyboardInterrupt: pass
    except Exception as e:
        print(f'ERRO: {e}',flush=True); print('Feche o UsbMonitor, confira a COM e reconecte a tela antes de tentar novamente.'); raise
    finally:
        if lcd: lcd.close()

if __name__=='__main__': main()
