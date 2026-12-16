"""Mini Mario USB: jogo de plataforma original inspirado em Mario.
Windows / Turing Smart Screen 3.5 Rev A, 480x320.
Dependencias: py -m pip install pyserial pillow
"""
import argparse
import time
from PIL import Image, ImageDraw, ImageFont, ImageChops

W,H=480,320
SKY='#78baf0'; GROUND=272; PW,PH=22,30

def font(n):
    for name in ('consolab.ttf','DejaVuSansMono-Bold.ttf','arialbd.ttf'):
        try: return ImageFont.truetype(name,n)
        except OSError: pass
    return ImageFont.load_default()
F12,F16,F24=map(font,(12,16,24))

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

# Rectangles are half-open (left, top, right, bottom).
LEVELS=[
    ([(0,190),(247,480)],[(74,204,146,224),(285,204,357,224)],[(28,229),(88,185),(112,185),(136,185),(216,218),(300,185),(324,185),(348,185),(442,235)],[(105,160),(355,428)]),
    ([(0,139),(196,320),(378,480)],[(36,205,108,225),(216,192,288,212),(399,204,447,224)],[(45,186),(70,186),(95,186),(167,216),(227,173),(252,173),(277,173),(348,216),(425,185)],[(52,112),(232,294),(393,450)]),
    ([(0,178),(243,480)],[(45,211,117,231),(115,165,187,185),(270,204,342,224),(350,160,422,180)],[(58,192),(83,192),(109,192),(130,146),(155,146),(210,214),(285,185),(310,185),(365,141),(390,141),(415,141)],[(105,150),(270,327),(370,436)])
]

def overlap(a,b): return a[0]<b[2] and a[2]>b[0] and a[1]<b[3] and a[3]>b[1]

def sprite(rows,palette,scale=2):
    im=Image.new('RGBA',(len(rows[0]),len(rows)),(0,0,0,0)); d=ImageDraw.Draw(im)
    for y,row in enumerate(rows):
        for x,c in enumerate(row):
            if c in palette: d.point((x,y),fill=palette[c])
    return im.resize((im.width*scale,im.height*scale),Image.Resampling.NEAREST)

HERO=sprite([
'..RRRRRR...', '.RRRRRRRRR.', '..BBBBSS...', '.BSBSSKSS..', '.BSSSSSSSS.', '..SSSSSSS..', '..RRURR....', '.RRRUURRR..', 'SRRUUURRS..', 'SSUYYUUSS..', '..UUUUUU...', '..UU.UUU...', '.UU...UU...', 'BBB...BBB..', 'BBB...BBBB.'
],{'R':'#e72d36','B':'#66351d','S':'#ffc18b','K':'#25202b','U':'#244aca','Y':'#ffdb44'})
ENEMY=sprite(['...BBBB...','..BBBBBB..','.BBBBBBBB.','BBBBBBBBBB','BWKBBKWB B'.replace(' ', 'B'),'BBBBBBBBBB','..SSSSSS..','..SSSSSS..','KKK....KKK'],{'B':'#9a4c24','S':'#e5b47d','W':'#ffffff','K':'#33232b'})

class Game:
    def __init__(self):
        self.stage=0; self.score=0; self.lives=3; self.ready=True; self.paused=False; self.over=False; self.won=False
        self.load()
    def load(self):
        ground,blocks,coins,enemies=LEVELS[self.stage]
        self.ground=ground; self.blocks=blocks; self.solids=[(a,GROUND,b,H+100) for a,b in ground]+blocks
        self.coins=set(coins); self.enemies=[[(a+b)/2,1,a,b] for a,b in enemies]
        self.bg=self.background(); self.spawn()
    def spawn(self):
        self.x=12.; self.y=GROUND-PH; self.vy=0.; self.on_ground=True; self.facing=1; self.walk=0.
    def die(self):
        self.lives-=1
        if self.lives<=0: self.over=True
        else:
            self.enemies=[[(a+b)/2,1,a,b] for a,b in LEVELS[self.stage][3]]; self.spawn()
    def rect(self): return (self.x,self.y,self.x+PW,self.y+PH)
    def step(self,dt,direction=0,jump=False):
        if self.ready or self.paused or self.over or self.won: return
        if direction:
            self.facing=direction; self.walk+=dt*10
        if jump and self.on_ground: self.vy=-335; self.on_ground=False
        dx=direction*155*dt; self.x=max(0,min(W-PW,self.x+dx))
        for s in self.solids:
            if overlap(self.rect(),s):
                if dx>0: self.x=s[0]-PW
                elif dx<0: self.x=s[2]
        prev_y=self.y
        self.vy=min(500,self.vy+790*dt); self.y+=self.vy*dt; self.on_ground=False
        for s in self.solids:
            if overlap(self.rect(),s):
                if self.vy>=0 and prev_y+PH<=s[1]+.01:
                    self.y=s[1]-PH; self.vy=0; self.on_ground=True
                elif self.vy<0 and prev_y>=s[3]-.01:
                    self.y=s[3]; self.vy=0
        if self.y>H+15: self.die(); return
        for cx,cy in list(self.coins):
            if overlap(self.rect(),(cx-7,cy-9,cx+8,cy+10)):
                self.coins.remove((cx,cy)); self.score+=100
        for e in self.enemies[:]:
            e[0]+=e[1]*39*dt
            if e[0]>=e[3] or e[0]<=e[2]: e[0]=max(e[2],min(e[3],e[0])); e[1]*=-1
            if overlap(self.rect(),(e[0],GROUND-18,e[0]+20,GROUND)):
                if self.vy>0 and prev_y+PH<=GROUND-14:
                    self.enemies.remove(e); self.y=GROUND-18-PH; self.vy=-220; self.score+=200
                else: self.die(); return
        if self.x+PW>=469 and self.y<GROUND:
            self.score+=500
            if self.stage==len(LEVELS)-1: self.won=True
            else: self.stage+=1; self.load()
    def background(self):
        im=Image.new('RGB',(W,H),SKY); d=ImageDraw.Draw(im)
        for x,y in [(50,75),(245,65),(380,92)]:
            d.rounded_rectangle((x,y+8,x+59,y+27),radius=9,fill='#eaf7ff'); d.ellipse((x+12,y,x+35,y+23),fill='#eaf7ff')
        for x,y in [(0,216),(138,198),(333,213)]:
            d.polygon([(x,y+56),(x+48,y),(x+101,y+56)],fill='#73c780')
        for a,b in self.ground:
            d.rectangle((a,GROUND,b-1,297),fill='#a6552a'); d.rectangle((a,GROUND,b-1,GROUND+5),fill='#40a64b')
            for yy in (280,292):
                for xx in range(a+(0 if yy==280 else 8),b,16):
                    d.line((xx,yy,xx,min(yy+11,297)),fill='#713a22')
                d.line((a,yy,b-1,yy),fill='#713a22')
        for a,b,c,e in self.blocks:
            for x in range(a,c,24):
                d.rectangle((x,b,min(x+23,c-1),e-1),fill='#cb8437',outline='#633918',width=2)
                d.line((x+3,b+3,min(x+19,c-2),b+3),fill='#ffce77',width=2)
                d.text((x+12,b+10),'?',font=F12,fill='#fff0a0',anchor='mm')
        d.rectangle((468,121,471,GROUND-1),fill='#eff8eb'); d.ellipse((465,116,474,125),fill='#ffdc4e')
        d.polygon([(468,126),(434,138),(468,150)],fill='#2baf49'); d.rectangle((460,GROUND-8,479,GROUND-1),fill='#805a42')
        d.rectangle((0,0,W,36),fill='#14243c'); d.rectangle((0,298,W,H),fill='#14243c')
        return im
    def render(self):
        im=self.bg.copy(); d=ImageDraw.Draw(im)
        d.text((8,8),'MARIO USB',font=F16,fill='#ffdd58')
        d.text((154,8),f'PTS {self.score:05}',font=F16,fill='white')
        d.text((300,8),f'VIDAS {self.lives}',font=F16,fill='white')
        d.text((471,8),f'{self.stage+1}/3',font=F16,fill='white',anchor='rt')
        for x,y in self.coins:
            d.ellipse((x-6,y-9,x+6,y+9),fill='#ffda38',outline='#b67b13',width=2); d.line((x,y-5,x,y+5),fill='#fff3a0',width=2)
        for ex,*_ in self.enemies: im.paste(ENEMY,(round(ex),GROUND-18),ENEMY)
        if not self.over:
            hero=HERO if self.facing>0 else HERO.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            im.paste(hero,(round(self.x),round(self.y)),hero)
        msg='SETAS / A D: MOVER    ESPACO: PULAR    P: PAUSA'
        if self.ready: msg='ESPACO PARA INICIAR   |   ESC PARA SAIR'
        if self.paused: msg='PAUSADO - P PARA CONTINUAR'
        if self.over: msg='GAME OVER - R PARA REINICIAR'
        if self.won: msg='VOCE VENCEU! - R PARA JOGAR NOVAMENTE'
        d.text((240,309),msg,font=F12,fill='white',anchor='mm')
        if self.ready or self.paused or self.over or self.won:
            d.rounded_rectangle((94,83,386,153),radius=8,fill='#14243c',outline='#ffdd58',width=2)
            title='MINI MARIO' if self.ready else 'PAUSADO' if self.paused else 'GAME OVER' if self.over else 'PARABENS!'
            d.text((240,103),title,font=F24,fill='#ffdd58',anchor='mm')
            d.text((240,134),'ESPACO: JOGAR' if self.ready else 'P: CONTINUAR' if self.paused else 'R: REINICIAR',font=F16,fill='white',anchor='mm')
        return im

def update(lcd,old,new):
    diff=ImageChops.difference(old,new)
    if not diff.getbbox(): return
    # Small horizontal bands; merge adjacent dirty tiles, trim to changed pixels.
    tile=32
    for y in range(0,H,tile):
        end=min(H,y+tile); start=None
        for x in range(0,W+tile,tile):
            changed=x<W and diff.crop((x,y,min(W,x+tile),end)).getbbox() is not None
            if changed and start is None: start=x
            elif not changed and start is not None:
                b=diff.crop((start,y,min(x,W),end)).getbbox()
                if b:
                    a,c,e,f=b; rect=(start+a,y+c,start+e,y+f)
                    lcd.draw(new.crop(rect),rect[0],rect[1])
                start=None

def main():
    p=argparse.ArgumentParser(description='Mini Mario USB - Turing Smart Screen 3.5')
    p.add_argument('--port',default='COM4'); p.add_argument('--reverse',action='store_true'); p.add_argument('--no-flow',action='store_true')
    p.add_argument('--fps',type=int,default=20); p.add_argument('--preview',action='store_true')
    args=p.parse_args()
    if not 5<=args.fps<=60: p.error('--fps deve estar entre 5 e 60')
    game=Game()
    if args.preview:
        game.ready=False; game.render().save('mario_preview.png'); return
    import ctypes
    user32=ctypes.windll.user32
    keys={'left':(0x25,0x41),'right':(0x27,0x44),'jump':(0x20,0x26,0x57),'pause':(0x50,), 'reset':(0x52,), 'exit':(0x1b,)}
    def readkeys(): return {k:any(user32.GetAsyncKeyState(v)&0x8000 for v in codes) for k,codes in keys.items()}
    lcd=None
    try:
        lcd=LCD(args.port,args.reverse,not args.no_flow)
        print('MARIO USB: setas/A D, ESPACO ou seta para cima: pular; P: pausa; R: reiniciar; ESC: sair.',flush=True)
        old=game.render(); lcd.draw(old); lcd.s.flush()
        previous=readkeys(); last=time.monotonic(); accum=0; deadline=last; pending_jump=False; oldstage=game.stage
        while True:
            now=time.monotonic(); accum+=min(.20,now-last); last=now
            k=readkeys(); pressed=lambda name:k[name] and not previous[name]
            if pressed('exit'): break
            if pressed('reset'): game=Game(); oldstage=-1; pending_jump=False
            if pressed('pause') and not (game.ready or game.over or game.won): game.paused=not game.paused
            if pressed('jump'):
                if game.ready: game.ready=False
                elif not game.paused: pending_jump=True
            previous=k
            while accum>=1/60:
                game.step(1/60,int(k['right'])-int(k['left']),pending_jump); pending_jump=False; accum-=1/60
            if now>=deadline:
                new=game.render()
                if oldstage!=game.stage: lcd.draw(new); oldstage=game.stage
                else: update(lcd,old,new)
                old=new; deadline=now+1/args.fps
            time.sleep(.005)
    except KeyboardInterrupt: pass
    except Exception as e:
        print('ERRO:',e,'\nFeche o software original e confira a porta COM4.',flush=True); raise
    finally:
        if lcd: lcd.close()

if __name__=='__main__': main()
