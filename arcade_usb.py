"""USB Retro Arcade - Windows x64 / Turing Rev A 480x320.
Core API: https://github.com/libretro/libretro-common/blob/master/include/libretro.h
LCD protocol: https://github.com/mathoudebine/turing-smart-screen-python
"""
import argparse, ctypes as C, hashlib, io, os, sys, time, threading, subprocess, urllib.request, zipfile
from pathlib import Path
import numpy as np

BASE = Path(__file__).resolve().parent
W,H=480,320
SYSTEMS = {
    'Atari 2600': ('stella', ('.a26','.bin')),
    'Game Boy / Color': ('gambatte', ('.gb','.gbc')),
    'Game Boy Advance': ('mgba', ('.gba',)),
    'NES / Nintendinho': ('fceumm', ('.nes',)),
    'Super Nintendo': ('snes9x', ('.sfc','.smc')),
    'Mega Drive / Genesis': ('genesis_plus_gx', ('.md','.gen','.smd','.bin')),
    'Master System': ('genesis_plus_gx', ('.sms',)),
    'Game Gear': ('genesis_plus_gx', ('.gg',)),
}
BUILDBOT='https://buildbot.libretro.com/nightly/windows/x86_64/latest/'

def get_core(name):
    folder=BASE/'cores'; folder.mkdir(exist_ok=True)
    dll=folder/(name+'_libretro.dll')
    if dll.exists(): return dll
    print('Baixando core oficial:',name,flush=True)
    req=urllib.request.Request(BUILDBOT+dll.name+'.zip',headers={'User-Agent':'USB Retro Arcade/1.0'})
    with urllib.request.urlopen(req,timeout=60) as r:
        data=r.read(100_000_001)
    if len(data)>100_000_000: raise RuntimeError('Download grande demais')
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        member=next((n for n in z.namelist() if Path(n).name==dll.name),None)
        if not member: raise RuntimeError('DLL ausente no ZIP oficial')
        temp=dll.with_suffix('.tmp'); temp.write_bytes(z.read(member)); temp.replace(dll)
    return dll

# libretro ABI (cdecl)
U=C.c_uint; B=C.c_bool; P=C.c_void_p; S=C.c_size_t; CP=C.c_char_p
class Info(C.Structure):
    _fields_=[('name',CP),('version',CP),('extensions',CP),('need_fullpath',B),('block_extract',B)]
class Game(C.Structure):
    _fields_=[('path',CP),('data',P),('size',S),('meta',CP)]
class Geometry(C.Structure):
    _fields_=[('base_width',U),('base_height',U),('max_width',U),('max_height',U),('aspect_ratio',C.c_float)]
class Timing(C.Structure):
    _fields_=[('fps',C.c_double),('sample_rate',C.c_double)]
class AV(C.Structure):
    _fields_=[('geometry',Geometry),('timing',Timing)]
class Variable(C.Structure):
    _fields_=[('key',CP),('value',CP)]
ENV=C.CFUNCTYPE(B,U,P); VIDEO=C.CFUNCTYPE(None,P,U,U,S)
AUDIO=C.CFUNCTYPE(None,C.c_int16,C.c_int16); BATCH=C.CFUNCTYPE(S,P,S)
POLL=C.CFUNCTYPE(None); INPUT=C.CFUNCTYPE(C.c_int16,U,U,U,U)

def write_ptr(p,t,value): C.cast(p,C.POINTER(t))[0]=value

def decode_frame(data,w,h,pitch,fmt):
    bpp=4 if fmt==1 else 2
    if not 0<w<=2048 or not 0<h<=2048 or not w*bpp<=pitch<=65536:
        raise ValueError('Dimensoes de video invalidas')
    raw=C.string_at(data,pitch*h)
    a=np.ndarray((h,w),dtype='<u4' if fmt==1 else '<u2',buffer=raw,strides=(pitch,bpp))
    if fmt==1:
        return (((a>>8)&0xf800)|((a>>5)&0x7e0)|((a>>3)&31)).astype(np.uint16)
    if fmt==0:
        return (((a&0x7c00)<<1)|((a&0x03e0)<<1)|((a&0x0200)>>4)|(a&31)).astype(np.uint16)
    return a.copy()

class Core:
    def __init__(self,dll,rom,savedir):
        self.dll=C.CDLL(str(dll)); self.fmt=0; self.frame=None; self.keys=0; self.error=None
        self.variables={}; self.loaded=False; self.initialized=False; self.aspect=0; self.fps=60
        self.shutdown=False; self.want_video=True
        self.paths={9:os.fsencode(BASE/'bios'),19:os.fsencode(dll),30:os.fsencode(rom.parent),31:os.fsencode(savedir)}
        (BASE/'bios').mkdir(exist_ok=True); savedir.mkdir(parents=True,exist_ok=True)
        self.callbacks=[ENV(self.env),VIDEO(self.video),AUDIO(lambda l,r:None),BATCH(lambda p,n:n),POLL(lambda:None),INPUT(self.input)]
        specs=[('retro_set_environment',None,[ENV]),('retro_set_video_refresh',None,[VIDEO]),('retro_set_audio_sample',None,[AUDIO]),('retro_set_audio_sample_batch',None,[BATCH]),('retro_set_input_poll',None,[POLL]),('retro_set_input_state',None,[INPUT]),('retro_init',None,[]),('retro_deinit',None,[]),('retro_api_version',U,[]),('retro_get_system_info',None,[C.POINTER(Info)]),('retro_get_system_av_info',None,[C.POINTER(AV)]),('retro_load_game',B,[C.POINTER(Game)]),('retro_unload_game',None,[]),('retro_run',None,[]),('retro_reset',None,[]),('retro_set_controller_port_device',None,[U,U]),('retro_serialize_size',S,[]),('retro_serialize',B,[P,S]),('retro_unserialize',B,[P,S]),('retro_get_memory_data',P,[U]),('retro_get_memory_size',S,[U])]
        for name,ret,args in specs:
            f=getattr(self.dll,name); f.restype=ret; f.argtypes=args; setattr(self,name[6:],f)
        try:
            if self.api_version()!=1: raise RuntimeError('Versao libretro nao suportada')
            for (name,_,_),cb in zip(specs,self.callbacks): getattr(self.dll,name)(cb)
            self.init(); self.initialized=True
            info=Info(); self.get_system_info(C.byref(info))
            self.rom_path=os.fsencode(rom)
            self.rom_data=None if info.need_fullpath else C.create_string_buffer(rom.read_bytes())
            game=Game(self.rom_path,C.cast(self.rom_data,P) if self.rom_data is not None else None,rom.stat().st_size if self.rom_data is not None else 0,None)
            if not self.load_game(C.byref(game)): raise RuntimeError('Core recusou a ROM: confira console, arquivo e BIOS')
            self.loaded=True; self.set_controller_port_device(0,1)
            av=AV(); self.get_system_av_info(C.byref(av)); self.aspect=av.geometry.aspect_ratio; self.fps=av.timing.fps or 60
            print('Core:',info.name.decode(errors='replace'),'| FPS emulacao:',round(self.fps,2),flush=True)
        except BaseException:
            self.close(); raise
    def env(self,cmd,p):
        try:
            if cmd==7: self.shutdown=True; return True
            if cmd in self.paths and p: write_ptr(p,CP,self.paths[cmd]); return True
            if cmd==3: write_ptr(p,B,True); return True # can dupe
            if cmd==10:
                fmt=C.cast(p,C.POINTER(C.c_int))[0]
                if fmt not in (0,1,2): return False
                self.fmt=fmt; return True
            if cmd==16: # legacy core options: use first advertised choice
                a=C.cast(p,C.POINTER(Variable)); i=0
                while i<4096 and a[i].key:
                    value=a[i].value or b''
                    self.variables[a[i].key]=value.split(b';',1)[-1].strip().split(b'|',1)[0]; i+=1
                return True
            if cmd==15:
                v=C.cast(p,C.POINTER(Variable)).contents; v.value=self.variables.get(v.key); return bool(v.value)
            if cmd==17: write_ptr(p,B,False); return True
            if cmd==32:
                av=C.cast(p,C.POINTER(AV)).contents; self.aspect=av.geometry.aspect_ratio; self.fps=av.timing.fps or self.fps; return True
            if cmd==37: self.aspect=C.cast(p,C.POINTER(Geometry)).contents.aspect_ratio; return True
            if cmd in (51,51|0x10000): return True # input bitmask support
            if cmd==52: write_ptr(p,U,0); return True # legacy options
            if cmd==(47|0x10000): write_ptr(p,C.c_int,1); return True # video enabled, audio disabled
            if cmd==39: write_ptr(p,U,0); return True # English
            if cmd==24: write_ptr(p,C.c_uint64,2); return True # joypad capability
            if cmd==2: write_ptr(p,B,False); return True # overscan
            if cmd in (8,11,18,35): return True
            return False
        except Exception as e: self.error=e; return False
    def input(self,port,device,index,id):
        if port or device&255!=1: return 0
        if id==256: return self.keys
        return int(bool(self.keys&(1<<id))) if id<16 else 0
    def video(self,data,w,h,pitch):
        if data and data!=P(-1).value and self.want_video:
            try: self.frame=decode_frame(data,w,h,pitch,self.fmt)
            except Exception as e: self.error=e
    def save(self,path):
        n=self.serialize_size()
        if not 0<n<=128*1024*1024: raise RuntimeError('Core sem save state suportado')
        buf=C.create_string_buffer(n)
        if not self.serialize(buf,n): raise RuntimeError('Falha ao salvar estado')
        atomic(path,buf.raw)
    def load(self,path):
        data=path.read_bytes(); buf=C.create_string_buffer(data)
        if not self.unserialize(buf,len(data)): raise RuntimeError('Save state incompativel')
    def sram(self,path,load=False):
        n=self.get_memory_size(0); p=self.get_memory_data(0)
        if not p or not 0<n<=64*1024*1024: return
        if load:
            if path.exists():
                data=path.read_bytes()
                if len(data)==n: C.memmove(p,data,n)
        else: atomic(path,C.string_at(p,n))
    def close(self):
        if self.loaded: self.unload_game(); self.loaded=False
        if self.initialized: self.deinit(); self.initialized=False

def atomic(path,data):
    t=path.with_suffix(path.suffix+'.tmp'); t.write_bytes(data); t.replace(path)
class LCD:
    def __init__(self, port, reverse=False, flow=True, brightness=75, bulk=False, baud=115200):
        self.chunk = 32768 if bulk else W*8
        import serial
        self.s = serial.Serial(port, baud, timeout=.7, write_timeout=10, rtscts=flow)
        try:
            self.s.write(b'\x45' * 6)
            hello = self.s.read(6)
            print('LCD HELLO:', hello.hex() or '(sem resposta)', '| baud:', baud, flush=True)
            if baud != 115200 and hello != b'\x01'*6:
                raise RuntimeError('Sem HELLO valido na velocidade experimental. Volte a 115200.')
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
        for pos in range(0, len(raw), self.chunk):
            part = raw[pos:pos+self.chunk]
            if self.s.write(part) != len(part):
                raise IOError("Escrita USB incompleta")
        return len(raw)+6

    def close(self):
        self.s.close()



def fit_frame(a,aspect,mode):
    h,w=a.shape
    if mode in ('native','fast','mini'):
        factor={'native':1.0,'fast':2/3,'mini':0.5}[mode]
        dw,dh=max(1,round(w*factor)),max(1,round(h*factor))
        if dw>W or dh>H: k=min(W/dw,H/dh); dw=max(1,int(dw*k)); dh=max(1,int(dh*k))
    elif mode=='stretch': dw,dh=W,H
    else:
        ratio=aspect if .2<aspect<5 else w/h
        limit_w,limit_h=(360,240) if mode=='balanced' else (W,H)
        dw=min(limit_w,max(1,round(limit_h*ratio))); dh=min(limit_h,max(1,round(dw/ratio)))
    x=np.arange(dw)*w//dw; y=np.arange(dh)*h//dh
    out=np.zeros((H,W),np.uint16); ox=(W-dw)//2; oy=(H-dh)//2
    out[oy:oy+dh,ox:ox+dw]=a[y[:,None],x[None,:]]
    return out

def rectangles(old,new):
    # Never replace a small game viewport with a full-screen transfer.
    if old is None: return [(0,0,W,H)]
    diff=old!=new
    ys=np.flatnonzero(diff.any(axis=1)); xs=np.flatnonzero(diff.any(axis=0))
    if not len(ys): return []
    box=(int(xs[0]),int(ys[0]),int(xs[-1])+1,int(ys[-1])+1)
    x0,y0,x1,y1=box
    # Dense scrolling: a single bounded write has low command overhead.
    if diff[y0:y1,x0:x1].mean() >= .65: return [box]
    # Compare two tile sizes and a bounding rectangle. Account for the
    # fixed cost of a serial write, not just raw pixels.
    def cost(rs):
        return sum((r-l)*(b-t)*2+256 for l,t,r,b in rs)
    best=[box]; bestcost=cost(best)
    for tile in (16,32):
        rs=[]; last={}
        for y in range(0,H,tile):
            row=diff[y:y+tile]
            active=row.reshape(tile,W//tile,tile).any(axis=(0,2))
            # Merge across short gaps when cheaper than a second command.
            cols=np.flatnonzero(active)
            if not len(cols): last={}; continue
            groups=np.split(cols,np.flatnonzero(np.diff(cols)>1)+1)
            nxt={}
            for g in groups:
                l=int(g[0])*tile; r=(int(g[-1])+1)*tile
                yy,xx=np.nonzero(row[:,l:r])
                rect=(l+int(xx.min()),y+int(yy.min()),l+int(xx.max())+1,y+int(yy.max())+1)
                key=(rect[0],rect[2]); j=last.get(key)
                if j is not None and 0<=rect[1]-rs[j][3]<=2:
                    q=rs[j]; rs[j]=(q[0],q[1],q[2],rect[3]); nxt[key]=j
                else:
                    nxt[key]=len(rs); rs.append(rect)
            last=nxt
        c=cost(rs)
        if c<bestcost: best,bestcost=rs,c
    # Compare narrower bands; useful when scrolling leaves HUD/static rows intact.
    for band in (2,4,8):
        rs=[]
        for y in range(y0,y1,band):
            yy,xx=np.nonzero(diff[y:min(y+band,y1),x0:x1])
            if not len(xx): continue
            r=(x0+int(xx.min()),y+int(yy.min()),x0+int(xx.max())+1,y+int(yy.max())+1)
            if rs:
                a=rs[-1]; union=(min(a[0],r[0]),a[1],max(a[2],r[2]),r[3])
                if cost([union])<=cost([a,r]): rs[-1]=union; continue
            rs.append(r)
        c=cost(rs)
        if c<bestcost: best,bestcost=rs,c
    return best

class Sender(threading.Thread):
    def __init__(self,lcd,fps):
        super().__init__(daemon=True); self.lcd=lcd; self.fps=fps; self.cv=threading.Condition(); self.pending=None; self.stop=False; self.error=None; self.count=0; self.bytes_sent=0; self.busy_seconds=0.0; self.last_ms=0.0; self.max_ms=0.0; self.max_bytes=0
    def submit(self,a):
        with self.cv: self.pending=a; self.cv.notify()
    def run(self):
        old=None; deadline=0
        try:
            while True:
                with self.cv:
                    while self.pending is None and not self.stop: self.cv.wait()
                    if self.stop: break
                    delay=deadline-time.monotonic()
                    if delay>0: self.cv.wait(delay); continue
                    a=self.pending; self.pending=None
                started=time.monotonic(); rs=rectangles(old,a)
                sent=0
                for x,y,x1,y1 in rs: sent+=self.lcd.draw(a[y:y1,x:x1],x,y)
                if rs:
                    self.lcd.s.flush()
                    elapsed=time.monotonic()-started
                    with self.cv:
                        self.count+=1; self.bytes_sent+=sent; self.busy_seconds+=elapsed; self.last_ms=elapsed*1000; self.max_ms=max(self.max_ms,self.last_ms); self.max_bytes=max(self.max_bytes,sent)
                old=a; deadline=started+1/self.fps
        except Exception as e: self.error=e
        finally: self.lcd.close()
    def stats(self):
        with self.cv:
            out=(self.count,self.bytes_sent,self.busy_seconds,self.last_ms,self.max_ms,self.max_bytes)
            self.max_ms=0.0; self.max_bytes=0
            return out
    def finish(self):
        with self.cv: self.stop=True; self.cv.notify_all()
        self.join(12)

def play(args):
    if os.name!='nt' or C.sizeof(P)!=8: raise RuntimeError('Use Python 64 bits no Windows')
    rom=Path(args.rom).resolve(); name=SYSTEMS[args.system][0]
    if not rom.is_file() or rom.suffix.lower() not in SYSTEMS[args.system][1]: raise ValueError('ROM nao corresponde ao console selecionado')
    dll=get_core(name); folder=BASE/'saves'/name; folder.mkdir(parents=True,exist_ok=True)
    tag=rom.stem+'-'+hashlib.sha256(rom.read_bytes()).hexdigest()[:12]
    state=folder/(tag+'.state'); ram=folder/(tag+'.srm')
    core=Core(dll,rom,folder); sender=None; lcd=None
    try:
        core.sram(ram,True)
        lcd=LCD(args.port,args.reverse,not args.no_flow,75,args.bulk,args.baud); sender=Sender(lcd,args.fps); sender.start()
        print('Setas: mover | Z/X: B/A | A/S: Y/X | Q/W: L/R | Enter: Start | Shift: Select',flush=True)
        print('Atari: Z ou X = fogo | Enter = RESET | Shift = SELECT',flush=True)
        print('P pausa | F5 salva | F8 carrega | F2 reinicia | ESC volta ao menu',flush=True)
        get=C.windll.user32.GetAsyncKeyState
        def down(k): return bool(get(k)&0x8000)
        # RetroPad B,Y,Select,Start,Up,Down,Left,Right,A,X,L,R
        mapping={0:0x5A,1:0x41,2:0x10,3:0x0D,4:0x26,5:0x28,6:0x25,7:0x27,8:0x58,9:0x53,10:0x51,11:0x57}
        if args.system.startswith('Game Boy'): mapping[0],mapping[8]=0x58,0x5A
        actions={'pause':0x50,'save':0x74,'load':0x77,'reset':0x71,'exit':0x1b}
        prev={k:down(v) for k,v in actions.items()}; paused=False; deadline=time.perf_counter(); next_send=0; report=deadline; last=0; last_bytes=0; last_busy=0.0
        while not core.shutdown:
            if sender.error: raise RuntimeError('Erro de transmissao LCD') from sender.error
            if core.error: raise RuntimeError('Erro em callback libretro') from core.error
            cur={k:down(v) for k,v in actions.items()}; hit={k for k in cur if cur[k] and not prev[k]}; prev=cur
            if 'exit' in hit: break
            if 'pause' in hit: paused=not paused; print('Pausado' if paused else 'Continuando',flush=True)
            for action in hit & {'save','load','reset'}:
                try:
                    if action=='save': core.save(state); print('Estado salvo',flush=True)
                    elif action=='load': core.load(state); print('Estado carregado',flush=True)
                    else: core.reset()
                except Exception as e: print('Aviso:',e,flush=True)
            if paused: time.sleep(.015); deadline=time.perf_counter(); continue
            core.keys=sum(1<<i for i,k in mapping.items() if down(k))
            if args.system=='Atari 2600' and (down(0x5A) or down(0x58)): core.keys|=1|256
            now=time.perf_counter(); core.want_video=now>=next_send; core.run()
            if core.want_video and core.frame is not None:
                ratio=4/3 if args.system=='Atari 2600' else core.aspect
                if args.system=='Game Boy Advance': ratio=1.5
                if args.system=='Game Boy / Color': ratio=160/144
                sender.submit(fit_frame(core.frame,ratio,args.mode))
                next_send=max(next_send+1/args.fps,now)
            deadline+=1/max(10,min(240,core.fps)); delay=deadline-time.perf_counter()
            if delay>0: time.sleep(delay)
            elif delay<-.15: deadline=time.perf_counter()
            if now-report>=5:
                count,bytes_sent,busy,ms,peak,peak_bytes=sender.stats()
                interval=now-report; delta_bytes=bytes_sent-last_bytes; delta_busy=busy-last_busy
                rate=delta_bytes/max(delta_busy,.001)/1024 if delta_busy>0 else 0
                print(f'LCD: {(count-last)/interval:.1f} FPS reais | {delta_bytes/interval/1024:.0f} KiB/s medio | {rate:.0f} KiB/s em envio | ultimo {ms:.0f} ms | pico {peak:.0f} ms / {peak_bytes/1024:.1f} KiB',flush=True)
                report=now; last=count; last_bytes=bytes_sent; last_busy=busy
    except KeyboardInterrupt: pass
    finally:
        try: core.sram(ram)
        finally:
            try: core.close()
            finally:
                if sender: sender.finish()
                elif lcd: lcd.close()

def launcher():
    import tkinter as tk
    from tkinter import ttk,filedialog,messagebox
    root=tk.Tk(); root.title('USB RETRO ARCADE 3.0'); root.geometry('730x590'); root.minsize(690,550)
    frame=ttk.Frame(root,padding=20); frame.pack(fill='both',expand=True)
    ttk.Label(frame,text='USB RETRO ARCADE 3.0',font=('Segoe UI',22,'bold')).pack(anchor='w')
    ttk.Label(frame,text='Turing 3.5 | 480 x 320 | escolha o console e a ROM').pack(anchor='w',pady=(0,18))
    system=tk.StringVar(value='Atari 2600'); rom=tk.StringVar(); port=tk.StringVar(value='COM4'); fps=tk.StringVar(value='30'); mode=tk.StringVar(value='fast'); baud=tk.StringVar(value='115200'); reverse=tk.BooleanVar(); noflow=tk.BooleanVar(); bulk=tk.BooleanVar()
    grid=ttk.Frame(frame); grid.pack(fill='x'); grid.columnconfigure(1,weight=1)
    def row(n,label,widget): ttk.Label(grid,text=label).grid(row=n,column=0,sticky='w',pady=5,padx=(0,10)); widget.grid(row=n,column=1,sticky='ew',pady=5)
    combo=ttk.Combobox(grid,textvariable=system,values=list(SYSTEMS),state='readonly'); row(0,'Console',combo)
    def browse():
        path=filedialog.askopenfilename(filetypes=[('ROMs',' '.join('*'+e for e in sorted({e for _,exts in SYSTEMS.values() for e in exts}))),('Todos','*.*')])
        if path:
            rom.set(path); ext=Path(path).suffix.lower(); matches=[s for s,(_,exts) in SYSTEMS.items() if ext in exts]
            if len(matches)==1: system.set(matches[0])
            elif matches and system.get() not in matches: system.set(matches[0])
            if len(matches)>1: messagebox.showinfo('Formato ambiguo','Selecione o console correto para este arquivo .bin (Atari ou Mega Drive).')
    row(1,'ROM',ttk.Entry(grid,textvariable=rom)); ttk.Button(grid,text='Procurar...',command=browse).grid(row=1,column=2,padx=(8,0))
    row(2,'Porta USB',ttk.Entry(grid,textvariable=port)); row(3,'FPS LCD',ttk.Combobox(grid,textvariable=fps,values=['5','10','15','20','30','60'],state='readonly'))
    row(4,'Imagem',ttk.Combobox(grid,textvariable=mode,values=['mini','fast','native','balanced','fit','stretch'],state='readonly'))
    row(5,'Baud USB (experimental)',ttk.Combobox(grid,textvariable=baud,values=['115200','460800','921600','2000000'],state='readonly'))
    opts=ttk.Frame(frame); opts.pack(fill='x',pady=8); ttk.Checkbutton(opts,text='Inverter tela',variable=reverse).pack(side='left'); ttk.Checkbutton(opts,text='Desativar RTS/CTS',variable=noflow).pack(side='left',padx=15)
    ttk.Checkbutton(frame,text='USB turbo (experimental: blocos maiores)',variable=bulk).pack(anchor='w')
    ttk.Label(frame,text='mini: 50% da ROM | fast: 67% | native: 100% | fit: tela maior. Baud acima de 115200 e experimental.',wraplength=620).pack(anchor='w',pady=(6,0))
    status=tk.StringVar(value='30 FPS e um limite; veja o FPS real no terminal.'); ttk.Label(frame,textvariable=status,wraplength=550).pack(anchor='w',pady=8)
    child=None
    def start():
        nonlocal child
        path=Path(rom.get()); ext=path.suffix.lower()
        if not path.is_file() or ext not in SYSTEMS[system.get()][1]: messagebox.showerror('ROM','Escolha uma ROM existente e o console correto.'); return
        cmd=[sys.executable,str(Path(__file__).resolve()),'--play','--system',system.get(),'--rom',str(path.resolve()),'--port',port.get().strip(),'--fps',fps.get(),'--mode',mode.get(),'--baud',baud.get()]
        if reverse.get(): cmd.append('--reverse')
        if noflow.get(): cmd.append('--no-flow')
        if bulk.get(): cmd.append('--bulk')
        try: child=subprocess.Popen(cmd,creationflags=subprocess.CREATE_NEW_CONSOLE)
        except OSError as e: messagebox.showerror('Erro',str(e)); return
        button.config(state='disabled'); testbutton.config(state='disabled'); status.set('Jogo aberto. Use ESC para voltar ao menu.'); root.iconify(); root.after(300,check)
    def benchmark_start():
        nonlocal child
        cmd=[sys.executable,str(Path(__file__).resolve()),'--benchmark','--port',port.get().strip(),'--baud',baud.get()]
        if reverse.get(): cmd.append('--reverse')
        if noflow.get(): cmd.append('--no-flow')
        if bulk.get(): cmd.append('--bulk')
        try: child=subprocess.Popen(cmd,creationflags=subprocess.CREATE_NEW_CONSOLE)
        except OSError as e: messagebox.showerror('Erro',str(e)); return
        button.config(state='disabled'); testbutton.config(state='disabled'); status.set('Teste de USB aberto. Confira o terminal e as cores na tela.'); root.after(300,check)
    def check():
        if child.poll() is None: root.after(300,check); return
        button.config(state='normal'); testbutton.config(state='normal'); root.deiconify(); root.lift(); status.set('Jogo encerrado.' if child.returncode==0 else 'Erro no jogo. Confira o terminal ou arcade_error.log.')
    def close():
        if child and child.poll() is None: messagebox.showinfo('Jogo ativo','Pressione ESC no jogo antes de fechar o arcade.'); return
        root.destroy()
    button=ttk.Button(frame,text='JOGAR NA TELA USB',command=start); button.pack(fill='x',pady=5); testbutton=ttk.Button(frame,text='TESTAR VELOCIDADE USB',command=benchmark_start); testbutton.pack(fill='x',pady=5); root.protocol('WM_DELETE_WINDOW',close); root.mainloop()

def benchmark(args):
    print('Teste: confira se aparecem 4 faixas de cores, sem corrupcao.',flush=True)
    lcd=LCD(args.port,args.reverse,not args.no_flow,75,args.bulk,args.baud)
    try:
        for w,h in [(480,320),(240,160),(160,107),(120,80)]:
            samples=[]
            # Clear around the smaller test area; exclude setup from measurement.
            lcd.draw(np.zeros((H,W),np.uint16)); lcd.s.flush()
            for i in range(4):
                palette=np.array([0xf800,0x07e0,0x001f,0xffff],dtype=np.uint16)
                a=np.broadcast_to(palette[(np.arange(w)*4//w+i)%4],(h,w))
                start=time.perf_counter(); n=lcd.draw(a,(W-w)//2,(H-h)//2); lcd.s.flush()
                samples.append(time.perf_counter()-start)
            avg=sum(samples)/len(samples)
            print(f'{w}x{h}: {n/1024:.1f} KiB | {avg*1000:.0f} ms | {n/avg/1024:.1f} KiB/s | {1/avg:.1f} FPS estimados',flush=True)
        print('Teste concluido. Se as cores estiverem incorretas, volte a 115200 e desative Turbo.',flush=True)
    finally: lcd.close()
    try: input('Enter para fechar o teste...')
    except (EOFError,KeyboardInterrupt): pass

def main():
    p=argparse.ArgumentParser(); p.add_argument('--play',action='store_true'); p.add_argument('--system',choices=list(SYSTEMS)); p.add_argument('--rom'); p.add_argument('--port',default='COM4'); p.add_argument('--fps',type=int,default=30,choices=range(1,61),metavar='1-60'); p.add_argument('--mode',choices=['mini','fast','native','balanced','fit','stretch'],default='fast'); p.add_argument('--reverse',action='store_true'); p.add_argument('--no-flow',action='store_true'); p.add_argument('--bulk',action='store_true'); p.add_argument('--baud',type=int,choices=[115200,460800,921600,2000000],default=115200); p.add_argument('--benchmark',action='store_true'); args=p.parse_args()
    if args.benchmark: benchmark(args)
    elif args.play:
        if not args.rom or not args.system: p.error('--play requer --rom e --system')
        play(args)
    else: launcher()
if __name__=='__main__':
    try: main()
    except Exception:
        import traceback
        msg=traceback.format_exc(); print(msg,flush=True)
        try: (BASE/'arcade_error.log').write_text(msg,encoding='utf-8')
        except OSError: pass
        if '--play' in sys.argv or '--benchmark' in sys.argv:
            try: input('Erro. Pressione Enter para voltar ao menu...')
            except (EOFError,KeyboardInterrupt): pass
        sys.exit(1)
