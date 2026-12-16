from pathlib import Path
import sys
import time

MAX_ROM = 0x90000

def validar(data):
    n = len(data)
    print(f'Tamanho: {n:,} bytes ({n/1024:.2f} KiB)'.replace(',', '.'))
    if n < 16 or data[:4] != b'NES\x1a':
        raise ValueError('Arquivo nao e uma ROM iNES valida. Extraia o .nes se estiver compactado.')
    h = data[:16]
    mapper = (h[6] >> 4) | (h[7] & 0xf0)
    prg, chr_ = h[4]*16384, h[5]*8192
    print(f'Mapper: {mapper} | PRG: {prg//1024} KiB | CHR: {chr_//1024} KiB')
    erros = []
    if n > MAX_ROM:
        erros.append(f'ROM excede o limite atual de {MAX_ROM} bytes (incluindo o cabecalho).')
    if h[7] & 0x0f: erros.append('Formato nao suportado pelo firmware atual (somente iNES 1).')
    if h[6] & 4: erros.append('Trainer nao suportado pelo firmware atual.')
    if not prg: erros.append('PRG-ROM ausente.')
    if mapper not in (0, 1, 2, 3, 4, 7, 66, 227): erros.append(f'Mapper {mapper} nao habilitado.')
    if mapper in (3, 4, 66) and not chr_: erros.append('CHR-RAM ainda nao habilitada para este mapper.')
    if mapper in (7, 66, 227) and prg < 32768: erros.append('PRG-ROM pequena demais para este mapper.')
    if mapper == 227 and (prg != 524288 or chr_): erros.append('Mapper 227 experimental: somente PRG 512 KiB com CHR-RAM.')
    if not chr_: print('CHR-RAM: 8 KiB alocados pelo emulador.')
    if n != 16 + prg + chr_ + (512 if h[6]&4 else 0): erros.append('Tamanho nao corresponde ao cabecalho iNES.')
    if erros: raise ValueError('\n'.join(erros))
    return mapper

def escolher():
    if len(sys.argv)>1: return Path(sys.argv[1])
    try:
        import tkinter as tk
        from tkinter import filedialog
        root=tk.Tk(); root.withdraw()
        try:
            root.attributes('-topmost', True)
            path=filedialog.askopenfilename(title='Escolha uma ROM NES',filetypes=[('ROM Nintendo NES','*.nes'),('Todos os arquivos','*.*')],initialdir=str(Path(__file__).resolve().parent))
        finally: root.destroy()
        if not path: raise SystemExit('Cancelado. Nenhuma ROM foi alterada.')
    except Exception as exc:
        print('Janela indisponivel:',exc)
        path=input('Caminho completo da ROM .nes: ').strip().strip('"')
        if not path: raise SystemExit('Cancelado.')
    return Path(path)

def main():
    rom=escolher(); print('ROM:',rom.name)
    data=rom.read_bytes(); validar(data)
    print('ROM aprovada na verificacao inicial. Compatibilidade de jogo ainda depende do emulador.')
    import serial
    from serial.tools import list_ports
    for p in list_ports.comports(): print(p.device,p.description)
    port=(sys.argv[2] if len(sys.argv)>2 else input('Porta COM do ESP32: ')).strip().upper()
    if not port: raise ValueError('Informe uma porta COM.')
    h=2166136261
    for b in data: h=((h^b)*16777619)&0xffffffff
    print('Feche o monitor serial. Se necessario, pressione EN/RESET quando aparecer a espera.')
    with serial.Serial(port,115200,timeout=.25,write_timeout=10) as s:
        def wait(tokens,seconds=20):
            end=time.monotonic()+seconds
            while time.monotonic()<end:
                line=s.readline().decode(errors='replace').strip()
                if line and line!='ACK': print(line)
                if line.startswith('ERR'): raise RuntimeError(line)
                if any(line.startswith(t) for t in tokens): return line
            raise TimeoutError('Sem resposta. Feche o monitor serial, execute de novo e pressione EN/RESET.')
        time.sleep(.4); s.write(b'?\n'); line=wait(['NES READY'],30)
        if 'NAO MONTADO' in line:
            raise RuntimeError('LittleFS nao montado. Nenhuma formatacao foi executada; verifique a montagem antes de continuar.')
        s.write(f'U {len(data)} {h:08x}\n'.encode()); wait(['READY'])
        for off in range(0,len(data),512):
            chunk=data[off:off+512]; s.write(chunk); wait(['ACK'],10)
            if off%16384==0 or off+len(chunk)==len(data): print(f'{off+len(chunk)}/{len(data)} bytes ({100*(off+len(chunk))/len(data):.1f}%)')
        wait(['STORED']); s.write(b'Q\n'); s.flush()
        print('ROM gravada. O ESP32 iniciara o novo jogo.')

if __name__=='__main__':
    try: main()
    except (Exception, KeyboardInterrupt) as exc:
        print('\nERRO:',exc)
        sys.exit(1)
