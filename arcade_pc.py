"""Retro Arcade PC | Windows x64. Standalone frontend using Libretro and pygame.
Keep beside the old arcade_usb_v3.py to reuse cores, BIOS and saves.
API: https://github.com/libretro/libretro-common/blob/master/include/libretro.h
"""
import argparse, ctypes as C, hashlib, io, os, sys, time, subprocess, urllib.request, zipfile
from pathlib import Path
import numpy as np

BASE = Path(__file__).resolve().parent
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
    raw=C.string_at(data,pitch*(h-1)+w*bpp)
    a=np.ndarray((h,w),dtype='<u4' if fmt==1 else '<u2',buffer=raw,strides=(pitch,bpp))
    rgb=np.empty((h,w,3),dtype=np.uint8)
    if fmt==1:
        rgb[:,:,0]=(a>>16)&255; rgb[:,:,1]=(a>>8)&255; rgb[:,:,2]=a&255
    else:
        r=(a>>(10 if fmt==0 else 11))&31; g=(a>>5)&(31 if fmt==0 else 63); b=a&31
        rgb[:,:,0]=(r<<3)|(r>>2); rgb[:,:,2]=(b<<3)|(b>>2)
        rgb[:,:,1]=((g<<3)|(g>>2)) if fmt==0 else ((g<<2)|(g>>4))
    return rgb

class Core:
    def __init__(self,dll,rom,savedir):
        self.dll=C.CDLL(str(dll)); self.fmt=0; self.frame=None; self.keys=0; self.error=None
        self.variables={}; self.loaded=False; self.initialized=False; self.aspect=0; self.fps=60
        self.shutdown=False; self.want_video=True
        self.sample_rate=44100; self.audio_enabled=True; self.audio_parts=bytearray()
        self.paths={9:os.fsencode(BASE/'bios'),19:os.fsencode(dll),30:os.fsencode(rom.parent),31:os.fsencode(savedir)}
        (BASE/'bios').mkdir(exist_ok=True); savedir.mkdir(parents=True,exist_ok=True)
        self.callbacks=[ENV(self.env),VIDEO(self.video),AUDIO(self.audio_sample),BATCH(self.audio_batch),POLL(lambda:None),INPUT(self.input)]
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
            av=AV(); self.get_system_av_info(C.byref(av)); self.aspect=av.geometry.aspect_ratio; self.fps=av.timing.fps or 60; self.sample_rate=av.timing.sample_rate or 44100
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
                av=C.cast(p,C.POINTER(AV)).contents; self.aspect=av.geometry.aspect_ratio; self.fps=av.timing.fps or self.fps; self.sample_rate=av.timing.sample_rate or self.sample_rate; return True
            if cmd==37: self.aspect=C.cast(p,C.POINTER(Geometry)).contents.aspect_ratio; return True
            if cmd in (51,51|0x10000): return True # input bitmask support
            if cmd==52: write_ptr(p,U,0); return True # legacy options
            if cmd==(47|0x10000): write_ptr(p,C.c_int,3 if self.audio_enabled else 1); return True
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
    def audio_sample(self,left,right):
        if self.audio_enabled and len(self.audio_parts)<524288:
            import struct
            self.audio_parts.extend(struct.pack('<hh',left,right))
    def audio_batch(self,data,n):
        if self.audio_enabled and data and 0<n<=131072 and len(self.audio_parts)+n*4<=524288:
            self.audio_parts.extend(C.string_at(data,n*4))
        return n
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

class AudioOutput:
    """Small bounded PCM queue. Video continues if no sound device is present."""
    def __init__(self, pg, core, enabled):
        self.pg=pg; self.channel=None; self.pending=bytearray(); self.rate=0
        core.audio_enabled=enabled
        if enabled: self.configure(core)
    def configure(self,core):
        try:
            self.pg.mixer.quit()
            self.rate=max(8000,min(192000,round(core.sample_rate)))
            self.pg.mixer.init(frequency=self.rate,size=-16,channels=2,buffer=512,allowedchanges=0)
            self.channel=self.pg.mixer.Channel(0)
            self.pending.clear(); core.audio_parts.clear()
            self.chunk=max(512,round(self.rate*.05))*4
        except Exception as e:
            print('Audio indisponivel:',e,flush=True)
            self.channel=None; core.audio_enabled=False
    def clear(self,core):
        if self.channel: self.channel.stop()
        self.pending.clear(); core.audio_parts.clear()
    def feed(self,core):
        if not self.channel: core.audio_parts.clear(); return
        if round(core.sample_rate)!=self.rate:
            self.configure(core)
            if not self.channel: return
        self.pending.extend(core.audio_parts); core.audio_parts.clear()
        if len(self.pending)>self.chunk*3:
            del self.pending[:-self.chunk*2]
        while len(self.pending)>=self.chunk:
            busy=self.channel.get_busy()
            if busy and self.channel.get_queue() is not None: break
            sound=self.pg.mixer.Sound(buffer=bytes(self.pending[:self.chunk]))
            del self.pending[:self.chunk]
            if busy: self.channel.queue(sound)
            else: self.channel.play(sound)


def viewport(width,height,ratio):
    width=max(1,width); height=max(1,height)
    if not .1<ratio<10: ratio=4/3
    w=min(width,max(1,round(height*ratio)))
    h=min(height,max(1,round(w/ratio)))
    return (width-w)//2,(height-h)//2,w,h


def game_ratio(system,core):
    if system=='Atari 2600': return 4/3
    if system=='Game Boy Advance': return 3/2
    if system=='Game Boy / Color': return 160/144
    if .1<core.aspect<10: return core.aspect
    if core.frame is not None: return core.frame.shape[1]/core.frame.shape[0]
    return 4/3


def play(args):
    if os.name!='nt' or C.sizeof(P)!=8: raise RuntimeError('Use Python 64 bits no Windows')
    import pygame as pg
    rom=Path(args.rom).resolve(); name=SYSTEMS[args.system][0]
    if not rom.is_file() or rom.suffix.lower() not in SYSTEMS[args.system][1]:
        raise ValueError('ROM nao corresponde ao console selecionado')
    dll=get_core(name); folder=BASE/'saves'/name; folder.mkdir(parents=True,exist_ok=True)
    tag=rom.stem+'-'+hashlib.sha256(rom.read_bytes()).hexdigest()[:12]
    state=folder/(tag+'.state'); ram=folder/(tag+'.srm')
    core=Core(dll,rom,folder)
    try:
        core.sram(ram,True)
        pg.display.init(); pg.font.init()
        window_size=(args.width,args.height); fullscreen=args.fullscreen
        screen=pg.display.set_mode((0,0) if fullscreen else window_size,pg.FULLSCREEN if fullscreen else pg.RESIZABLE)
        font=pg.font.Font(None,28)
        audio=AudioOutput(pg,core,not args.mute)
        mapping={0:pg.K_z,1:pg.K_a,3:pg.K_RETURN,4:pg.K_UP,5:pg.K_DOWN,6:pg.K_LEFT,7:pg.K_RIGHT,8:pg.K_x,9:pg.K_s,10:pg.K_q,11:pg.K_w}
        if args.system.startswith('Game Boy'): mapping[0],mapping[8]=pg.K_x,pg.K_z
        def title(suffix=''):
            pg.display.set_caption(f'Retro Arcade PC | {rom.stem} | {args.system}'+suffix)
        title()
        print('Setas: mover | Z/X: botoes | A/S: Y/X | Q/W: L/R | Enter: Start | Shift: Select',flush=True)
        print('P pausa | F2 reinicia | F5 salva | F8 carrega | F11 tela cheia | ESC menu',flush=True)
        paused=False; focused=True; running=True; deadline=time.perf_counter(); status=''; status_until=0; frames=0; report=deadline
        while running and not core.shutdown:
            if core.error: raise RuntimeError('Erro em callback libretro') from core.error
            for event in pg.event.get():
                if event.type==pg.QUIT: running=False
                elif event.type==pg.WINDOWFOCUSLOST: focused=False
                elif event.type==pg.WINDOWFOCUSGAINED: focused=True
                elif event.type==pg.VIDEORESIZE and not fullscreen:
                    window_size=(max(1,event.w),max(1,event.h)); screen=pg.display.get_surface()
                elif event.type==pg.KEYDOWN:
                    k=event.key
                    if k==pg.K_ESCAPE: running=False
                    elif k==pg.K_F11:
                        if not fullscreen: window_size=screen.get_size()
                        fullscreen=not fullscreen
                        screen=pg.display.set_mode((0,0) if fullscreen else window_size,pg.FULLSCREEN if fullscreen else pg.RESIZABLE)
                    elif k==pg.K_p:
                        paused=not paused; audio.clear(core); deadline=time.perf_counter()
                        title(' | PAUSADO' if paused else '')
                    elif k in (pg.K_F2,pg.K_F5,pg.K_F8):
                        try:
                            if k==pg.K_F2: core.reset(); audio.clear(core); status='Jogo reiniciado'
                            elif k==pg.K_F5: core.save(state); status='Estado salvo'
                            elif not state.exists(): status='Nenhum estado salvo'
                            else: core.load(state); audio.clear(core); status='Estado carregado'
                        except Exception as e: status='Erro: '+str(e)
                        status_until=time.monotonic()+2; print(status,flush=True)
            if not running: break
            if not paused:
                keys=pg.key.get_pressed()
                core.keys=0
                if focused:
                    core.keys=sum(1<<i for i,k in mapping.items() if keys[k])
                    if keys[pg.K_LSHIFT] or keys[pg.K_RSHIFT]: core.keys|=1<<2
                    if args.system=='Atari 2600' and (keys[pg.K_z] or keys[pg.K_x]): core.keys|=1|256
                core.run(); audio.feed(core); frames+=1
            else: core.keys=0
            screen.fill((0,0,0))
            if core.frame is not None:
                a=core.frame; h,w=a.shape[:2]
                surface=pg.image.frombuffer(a.tobytes(),(w,h),'RGB')
                x,y,tw,th=viewport(*screen.get_size(),game_ratio(args.system,core))
                if (tw,th)!=(w,h): surface=(pg.transform.smoothscale if args.smooth else pg.transform.scale)(surface,(tw,th))
                screen.blit(surface,(x,y))
            def overlay(message,center=False):
                txt=font.render(message,True,(255,255,255),(20,20,20))
                x=max(0,(screen.get_width()-txt.get_width())//2)
                y=max(0,(screen.get_height()-txt.get_height())//2) if center else max(0,screen.get_height()-txt.get_height()-12)
                screen.blit(txt,(x,y))
            if paused: overlay('PAUSADO - P para continuar',True)
            if time.monotonic()<status_until: overlay(status)
            pg.display.flip()
            now=time.perf_counter()
            if now-report>=3:
                title(' | PAUSADO' if paused else f' | {frames/(now-report):.1f} FPS')
                frames=0; report=now
            fps=30 if paused else max(10,min(240,core.fps))
            deadline+=1/fps; delay=deadline-time.perf_counter()
            if delay>0: time.sleep(delay)
            elif delay<-.1: deadline=time.perf_counter()
    finally:
        try: core.sram(ram)
        finally:
            try: core.close()
            finally: pg.quit()


def launcher():
    import tkinter as tk
    from tkinter import ttk,filedialog,messagebox
    root=tk.Tk(); root.title('Retro Arcade PC'); root.geometry('720x450'); root.minsize(610,410)
    frame=ttk.Frame(root,padding=24); frame.pack(fill='both',expand=True)
    ttk.Label(frame,text='RETRO ARCADE PC',font=('Segoe UI',24,'bold')).pack(anchor='w')
    ttk.Label(frame,text='Escolha uma ROM e jogue no monitor do computador.').pack(anchor='w',pady=(0,20))
    system=tk.StringVar(value='Atari 2600'); rom=tk.StringVar(); resolution=tk.StringVar(value='960 x 640'); full=tk.BooleanVar(); mute=tk.BooleanVar(); smooth=tk.BooleanVar()
    grid=ttk.Frame(frame); grid.pack(fill='x'); grid.columnconfigure(1,weight=1)
    def row(n,label,widget):
        ttk.Label(grid,text=label).grid(row=n,column=0,sticky='w',pady=6,padx=(0,10)); widget.grid(row=n,column=1,sticky='ew',pady=6)
    row(0,'Console',ttk.Combobox(grid,textvariable=system,values=list(SYSTEMS),state='readonly'))
    row(1,'ROM',ttk.Entry(grid,textvariable=rom))
    row(2,'Janela inicial',ttk.Combobox(grid,textvariable=resolution,values=['640 x 480','960 x 640','1280 x 720','1280 x 960','1600 x 900'],state='readonly'))
    opts=ttk.Frame(frame); opts.pack(fill='x',pady=8)
    for text,var in [('Tela cheia',full),('Sem audio',mute),('Imagem suavizada',smooth)]: ttk.Checkbutton(opts,text=text,variable=var).pack(side='left',padx=(0,15))
    status=tk.StringVar(value='F11: tela cheia | ESC: voltar ao menu | F5/F8: salvar/carregar')
    ttk.Label(frame,textvariable=status,wraplength=630).pack(anchor='w',pady=8)
    child=None
    def start():
        nonlocal child
        if child and child.poll() is None: return
        path=Path(rom.get())
        if not path.is_file() or path.suffix.lower() not in SYSTEMS[system.get()][1]:
            messagebox.showerror('ROM','Escolha uma ROM existente e o console correto.'); return
        w,h=resolution.get().split(' x ')
        cmd=[sys.executable,str(Path(__file__).resolve()),'--play','--system',system.get(),'--rom',str(path.resolve()),'--width',w,'--height',h]
        for var,flag in [(full,'--fullscreen'),(mute,'--mute'),(smooth,'--smooth')]:
            if var.get(): cmd.append(flag)
        try: child=subprocess.Popen(cmd,creationflags=getattr(subprocess,'CREATE_NEW_CONSOLE',0))
        except OSError as e: messagebox.showerror('Erro',str(e)); return
        button.config(state='disabled'); browse_button.config(state='disabled'); status.set('Abrindo jogo... na primeira vez, o core pode ser baixado.'); root.iconify(); root.after(300,check)
    def browse():
        exts=sorted({e for _,es in SYSTEMS.values() for e in es})
        path=filedialog.askopenfilename(filetypes=[('ROMs',' '.join('*'+e for e in exts)),('Todos','*.*')])
        if not path: return
        rom.set(path); matches=[s for s,(_,es) in SYSTEMS.items() if Path(path).suffix.lower() in es]
        if len(matches)==1: system.set(matches[0]); start()
        elif len(matches)>1:
            reply=messagebox.askyesnocancel('ROM .bin','Esta ROM e de Atari 2600?\nSim = Atari 2600\nNao = Mega Drive\nCancelar = voltar ao menu')
            if reply is not None: system.set('Atari 2600' if reply else 'Mega Drive / Genesis'); start()
        else: messagebox.showerror('ROM','Extensao nao suportada nesta versao.')
    def check():
        if child.poll() is None: root.after(300,check); return
        button.config(state='normal'); browse_button.config(state='normal'); root.deiconify(); root.lift()
        status.set('Jogo encerrado.' if child.returncode==0 else 'Erro no jogo. Confira arcade_pc_error.log.')
    def close():
        if child and child.poll() is None: messagebox.showinfo('Jogo ativo','Feche a janela do jogo ou pressione ESC antes.'); return
        root.destroy()
    browse_button=ttk.Button(grid,text='Procurar...',command=browse); browse_button.grid(row=1,column=2,padx=(8,0))
    button=ttk.Button(frame,text='JOGAR ROM SELECIONADA',command=start); button.pack(fill='x',pady=5)
    ttk.Label(frame,text='ROMs .bin: escolha Atari ou Mega Drive. Os jogos nao estao incluidos.').pack(anchor='w',pady=8)
    root.protocol('WM_DELETE_WINDOW',close); root.mainloop()


def main():
    p=argparse.ArgumentParser(description='Retro Arcade PC')
    p.add_argument('--play',action='store_true'); p.add_argument('--system',choices=list(SYSTEMS)); p.add_argument('--rom')
    p.add_argument('--width',type=int,default=960); p.add_argument('--height',type=int,default=640)
    p.add_argument('--fullscreen',action='store_true'); p.add_argument('--mute',action='store_true'); p.add_argument('--smooth',action='store_true')
    args=p.parse_args()
    if args.play:
        if not args.rom or not args.system: p.error('--play requer --rom e --system')
        if not 64<=args.width<=8192 or not 64<=args.height<=8192: p.error('Dimensoes invalidas')
        play(args)
    else: launcher()

if __name__=='__main__':
    try: main()
    except Exception:
        import traceback
        msg=traceback.format_exc(); print(msg,flush=True)
        try: (BASE/'arcade_pc_error.log').write_text(msg,encoding='utf-8')
        except OSError: pass
        if '--play' in sys.argv:
            try: input('Erro. Pressione Enter para voltar ao menu...')
            except (EOFError,KeyboardInterrupt): pass
        sys.exit(1)
