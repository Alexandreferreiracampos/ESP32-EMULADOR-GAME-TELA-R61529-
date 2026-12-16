"""Game Boy / Game Boy Color on Turing Smart Screen Rev A, Windows.
Install: py -m pip install "pyboy>=2.0,<3" pyserial numpy
Run: py gameboy_usb.py [game.gb] [--port COM4] [--fps 15]
Protocol reference: https://github.com/mathoudebine/turing-smart-screen-python
"""
import argparse
import ctypes
import os
from pathlib import Path
import threading
import time
import numpy as np

W, H = 480, 320
GW, GH = 160, 144

class LCD:
    def __init__(self, port, reverse=False, flow=True, brightness=75):
        import serial
        self.s = serial.Serial(port, 115200, timeout=.7, write_timeout=10, rtscts=flow)
        try:
            self.s.write(b'\x45' * 6)
            print('LCD HELLO:', self.s.read(6).hex() or '(sem resposta; continuando)', flush=True)
            self.s.reset_input_buffer()
            self.command(109)
            self.command(110, int(255 * (1 - brightness / 100)))
            self.s.write(bytes([0,0,0,0,0,121,103 if reverse else 102,1,224,1,64,0,0,0,0,0]))
            time.sleep(.15)
        except BaseException:
            self.s.close()
            raise

    def command(self, code, x=0, y=0, x2=0, y2=0):
        packed = (x << 30) | (y << 20) | (x2 << 10) | y2
        self.s.write(packed.to_bytes(5, 'big') + bytes([code]))

    def draw(self, a, x=0, y=0):
        h,w = a.shape
        assert 0 <= x < x+w <= W and 0 <= y < y+h <= H
        raw = a.astype('<u2', copy=False).tobytes()
        self.command(197, x, y, x+w-1, y+h-1)
        for pos in range(0, len(raw), W*8):
            self.s.write(raw[pos:pos+W*8])

    def close(self):
        self.s.close()


def rgb565(a):
    a = a.astype(np.uint16)
    return ((a[:,:,0] & 248) << 8) | ((a[:,:,1] & 252) << 3) | (a[:,:,2] >> 3)


def dirty_rects(old, new, scale):
    """Coordinates in native Game Boy pixels, end exclusive."""
    if old is None:
        return [(0,0,GW,GH)]
    mask = old != new
    if not mask.any():
        return []
    # Full-frame transfer is more efficient when most of the image is dirty.
    if mask.mean() > .60:
        return [(0,0,GW,GH)]
    rects = []
    tile = 16
    for y in range(0,GH,tile):
        strip = mask[y:y+tile]
        active = strip.reshape(tile, GW//tile,tile).any(axis=(0,2))
        start = None
        for i,changed in enumerate(list(active)+[False]):
            if changed and start is None:
                start = i
            elif not changed and start is not None:
                x0,x1 = start*tile,i*tile
                yy,xx = np.nonzero(strip[:,x0:x1])
                rects.append((x0+int(xx.min()),y+int(yy.min()),x0+int(xx.max())+1,y+int(yy.max())+1))
                start=None
    # Merge vertically aligned rectangles to reduce command overhead.
    merged=[]
    for r in rects:
        for i,m in enumerate(merged):
            if m[0]==r[0] and m[2]==r[2] and m[3]==r[1]:
                merged[i]=(m[0],m[1],m[2],r[3]); break
        else:
            merged.append(r)
    full=GW*GH*scale*scale*2+6
    cost=sum((r[2]-r[0])*(r[3]-r[1])*scale*scale*2+80 for r in merged)
    return [(0,0,GW,GH)] if cost>=full*.85 else merged


def transfer(lcd, old, new, scale):
    ox=(W-GW*scale)//2; oy=(H-GH*scale)//2
    for x,y,x1,y1 in dirty_rects(old,new,scale):
        patch=new[y:y1,x:x1]
        if scale==2:
            patch=patch.repeat(2,axis=0).repeat(2,axis=1)
        lcd.draw(patch,ox+x*scale,oy+y*scale)


class Sender(threading.Thread):
    """One latest-frame slot. Slow USB never queues stale game frames."""
    def __init__(self,lcd,scale,fps):
        super().__init__(daemon=True)
        self.lcd=lcd; self.scale=scale; self.fps=fps
        self.cv=threading.Condition(); self.pending=None; self.stopping=False
        self.error=None; self.frames=0

    def submit(self,frame):
        with self.cv:
            self.pending=frame
            self.cv.notify()

    def run(self):
        old=None
        try:
            self.lcd.draw(np.zeros((H,W),dtype=np.uint16))
            deadline=0
            while True:
                with self.cv:
                    while self.pending is None and not self.stopping:
                        self.cv.wait()
                    if self.stopping: break
                    delay=deadline-time.monotonic()
                    if delay>0:
                        self.cv.wait(delay)
                        continue
                    frame=self.pending; self.pending=None
                started=time.monotonic()
                transfer(self.lcd,old,frame,self.scale)
                self.lcd.s.flush()
                old=frame; self.frames+=1
                deadline=started+1/self.fps
        except Exception as exc:
            self.error=exc
        finally:
            self.lcd.close()

    def finish(self):
        with self.cv:
            self.stopping=True; self.cv.notify_all()
        self.join(12)
        if self.is_alive():
            print('Aviso: USB ainda ocupado; desconecte se necessario.',flush=True)


def choose_rom():
    import tkinter as tk
    from tkinter import filedialog
    root=tk.Tk(); root.withdraw(); root.attributes('-topmost',True)
    try:
        return filedialog.askopenfilename(title='Selecione a ROM de Game Boy',filetypes=[('Game Boy / Game Boy Color','*.gb *.gbc'),('Todos os arquivos','*.*')])
    finally:
        root.destroy()


def main():
    p=argparse.ArgumentParser(description='Game Boy USB - Turing Smart Screen 3.5 Rev A')
    p.add_argument('rom',nargs='?'); p.add_argument('--port',default='COM4')
    p.add_argument('--fps',type=int,default=15,help='Limite de quadros enviados ao LCD (nao altera o jogo)')
    p.add_argument('--scale',type=int,choices=[1,2],default=2)
    p.add_argument('--reverse',action='store_true'); p.add_argument('--no-flow',action='store_true')
    p.add_argument('--brightness',type=int,default=75)
    p.add_argument('--green',action='store_true',help='Paleta verde para Game Boy monocromatico')
    args=p.parse_args()
    if not 1<=args.fps<=60 or not 0<=args.brightness<=100:
        p.error('FPS 1..60; brilho 0..100')
    if os.name!='nt': p.error('Este programa usa o teclado do Windows.')
    path=args.rom or choose_rom()
    if not path: return
    rom=Path(path).expanduser().resolve()
    if not rom.is_file() or rom.suffix.lower() not in ('.gb','.gbc'):
        p.error('Selecione um arquivo .gb ou .gbc existente, descompactado.')
    from pyboy import PyBoy
    options=dict(window='null',sound_emulated=False)
    if args.green: options['color_palette']=(0x9BBC0F,0x8BAC0F,0x306230,0x0F380F)
    gb=PyBoy(str(rom),**options)
    gb.set_emulation_speed(1)
    sender=None; lcd=None
    try:
        lcd=LCD(args.port,args.reverse,not args.no_flow,args.brightness)
        sender=Sender(lcd,args.scale,args.fps); sender.start()
        print('ROM:',rom.name,'| Tela:',args.port,'| FPS LCD alvo:',args.fps,flush=True)
        print('Setas: mover | Z: A | X: B | Enter: Start | Shift: Select',flush=True)
        print('P: pausa | F5: salvar | F8: carregar | ESC: sair',flush=True)
        print('Teclado global enquanto o programa estiver aberto. Mantenha o PowerShell selecionado.',flush=True)
        keymap={'up':0x26,'down':0x28,'left':0x25,'right':0x27,'a':0x5A,'b':0x58,'start':0x0D,'select':0x10}
        actions={'pause':0x50,'save':0x74,'load':0x77,'exit':0x1B}
        get=ctypes.windll.user32.GetAsyncKeyState
        def down(k): return bool(get(k)&0x8000)
        previous={k:down(v) for k,v in actions.items()}
        held=set(); paused=False
        state=rom.with_name(rom.name+'.usb.state')
        next_frame=0; last_report=time.monotonic(); previous_count=0
        while True:
            if sender.error: raise RuntimeError('Falha na comunicacao USB') from sender.error
            current={k:down(v) for k,v in actions.items()}
            pressed={k for k in current if current[k] and not previous[k]}; previous=current
            if 'exit' in pressed: break
            if 'pause' in pressed:
                paused=not paused; print('Pausado' if paused else 'Continuando',flush=True)
            if 'save' in pressed:
                try:
                    temp=state.with_name(state.name+'.tmp')
                    with temp.open('wb') as f: gb.save_state(f)
                    temp.replace(state); print('Salvo:',state,flush=True)
                except Exception as exc: print('Erro ao salvar:',exc,flush=True)
            if 'load' in pressed:
                if not state.exists(): print('Nenhum save state encontrado.',flush=True)
                else:
                    try:
                        with state.open('rb') as f: gb.load_state(f)
                        for k in keymap: gb.button_release(k)
                        held.clear(); print('Estado carregado.',flush=True)
                    except Exception as exc: print('Erro ao carregar:',exc,flush=True)
            if paused:
                time.sleep(.015); continue
            keys={k for k,v in keymap.items() if down(v)}
            for k in keys-held: gb.button_press(k)
            for k in held-keys: gb.button_release(k)
            held=keys
            now=time.monotonic(); render=now>=next_frame
            if not gb.tick(1,render=render,sound=False): break
            if render:
                sender.submit(rgb565(gb.screen.ndarray)); next_frame=now+1/args.fps
            if now-last_report>=5:
                count=sender.frames
                print(f'LCD: {(count-previous_count)/(now-last_report):.1f} quadros/s (inclui quadros sem alteracoes)',flush=True)
                previous_count=count; last_report=now
    except KeyboardInterrupt:
        pass
    finally:
        try: gb.stop(save=True)
        finally:
            if sender and sender.is_alive(): sender.finish()
            elif lcd and (sender is None or sender.ident is None): lcd.close()

if __name__=='__main__':
    try: main()
    except Exception as exc:
        import traceback
        traceback.print_exc()
        print('\nConfira a COM4, feche o software original e use uma ROM valida.',flush=True)
        raise SystemExit(1)
