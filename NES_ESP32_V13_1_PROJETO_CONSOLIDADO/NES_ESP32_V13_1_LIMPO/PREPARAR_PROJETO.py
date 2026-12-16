"""Importa o core funcional anterior ou reconstrói o core em uma pasta temporária.
Nenhum arquivo do projeto antigo ou da memória do ESP32 é alterado.
"""
from pathlib import Path
import re, shutil, subprocess, sys, tempfile, zipfile
import unicodedata

ROOT = Path(__file__).resolve().parent
SKETCH = ROOT / 'nes_esp32'


def normalize(s):
    return unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode().lower()


def ignored(folder, names):
    out = []
    for name in names:
        n = normalize(name)
        if (n in {'.git', '__pycache__', '.ds_store'} or n.startswith('backup') or
            ' - copia' in n or ' - copy' in n or
            n.endswith(('.bak', '.old', '.orig', '.tmp', '.pyc', '.o', '.a', '.elf', '.bin'))):
            out.append(name)
    return out


def validate(src):
    checks = {
        'nes/nes_rom.c': ('arcade_rom_contains', 'arcade_rom_data', 'ESP32_CHR_RAM_V3'),
        'nes/nes_ppu.c': ('ESP32_FLASH_CHR_V3',),
        'nes/mmclist.c': ('&map227_intf',),
        'nes/map227.c': ('Mapper 227 - ESP32 NES project',),
        'nes/nes.c': ('arcade_count_emu_frame();', 'vTaskDelay(1)'),
        'libsnss/libsnss.c': ('V13_SNSS', 'v13_load32', 'v13_load16'),
        'nes/nesstate.c': ('if (i != 0x14)', 'i <= 0x15'),
        'memguard.h': ('mem_alloc',),
        'noftypes.h': (),
        'nes/nesstate.h': (),
        'nofrendo.c': ('if (vid_setmode(NES_SCREEN_WIDTH, NES_SCREEN_HEIGHT)) return -1;',),
        'bitmap.c': (),
    }
    errors = []
    for rel, markers in checks.items():
        f = src / rel
        if not f.is_file():
            errors.append(rel + ' (ausente)')
            continue
        s = f.read_text(encoding='utf-8-sig')
        for marker in markers:
            if marker not in s: errors.append(rel + ' (falta ' + marker + ')')
        if rel == 'noftypes.h' and re.search(r'(?m)^\s*#\s*define\s+NOFRENDO_MEM_DEBUG\b', s):
            errors.append(rel + ' (debug de memoria ainda ativo)')
    if errors:
        raise RuntimeError('Core nao corresponde a V13.1 esperada:\n  ' + '\n  '.join(errors))


def get_sketch(path):
    path = Path(str(path).strip().strip('"')).expanduser().resolve()
    if (path/'nes_esp32'/'src').is_dir(): return path/'nes_esp32'
    if (path/'src').is_dir(): return path
    if path.name.lower()=='src' and (path/'nes').is_dir(): return path.parent
    raise RuntimeError('Nao encontrei nes_esp32/src no caminho informado.')


def copy_notices(old, destination):
    # Preserva avisos de licenca do core sem copiar ROMs, executaveis ou backups.
    for f in old.iterdir():
        if f.is_file() and (f.name.startswith('NOFRENDO_') or f.name.upper().startswith(('COPYING','LICENSE','AUTHORS'))):
            destination.mkdir(exist_ok=True)
            shutil.copy2(f,destination/f.name)


def install_core(source, old_sketch=None, notices=None):
    validate(source)
    if (SKETCH/'src').exists():
        validate(SKETCH/'src')
        print('O core ja esta preparado; nenhum arquivo foi substituido.')
        return
    with tempfile.TemporaryDirectory(prefix='nes_stage_', dir=ROOT) as td:
        staged = Path(td)/'src'
        shutil.copytree(source, staged, ignore=ignored)
        validate(staged)
        staged.rename(SKETCH/'src')
    if notices is not None: copy_notices(notices, ROOT/'licencas')
    if old_sketch is not None:
        copy_notices(old_sketch, ROOT/'licencas')
        old_port = old_sketch/'port.cpp'
        if old_port.is_file():
            m = re.search(r'\bBOTAO_B\s*=\s*(true|false)\b',old_port.read_text(encoding='utf-8-sig'))
            if m:
                port = SKETCH/'port.cpp'
                s = port.read_text(encoding='utf-8')
                port.write_text(re.sub(r'(\bBOTAO_B\s*=\s*)(true|false)\b', lambda x:x.group(1)+m.group(1),s,count=1), encoding='utf-8')
                print('Botao B preservado:',m.group(1))
    print('OK: core V13.1 instalado em', SKETCH/'src')


def fresh(upstream_zip=None):
    print('Reconstruindo core original com os patches V3, V5 e V13...')
    with tempfile.TemporaryDirectory(prefix='nes_core_') as td:
        work=Path(td)
        with zipfile.ZipFile(ROOT/'core_setup.zip') as z:z.extractall(work)
        scripts=['PREPARAR_CORE.py','CORRIGIR_COMPILACAO.py','ATUALIZAR_MAPPER227.py','MEDIR_CORE.py','CORE_SNSS.py']
        for name in scripts:
            cmd=[sys.executable,str(work/name)]
            if name=='PREPARAR_CORE.py' and upstream_zip:cmd.append(str(Path(upstream_zip).resolve()))
            subprocess.run(cmd,cwd=work,check=True)
        install_core(work/'nes_esp32'/'src',notices=work)


def main():
    if (SKETCH/'src').exists():
        validate(SKETCH/'src');print('Core ja instalado. Abra nes_esp32/nes_esp32.ino.');return
    args=sys.argv[1:]
    if args and args[0]=='--download':
        fresh(args[1] if len(args)>1 else None);return
    if args:
        old=get_sketch(args[0]);install_core(old/'src',old,old.parent);return
    default=ROOT.parent/'nes_mario3_esp32_teste1'
    print('NES ESP32 V13.1 - projeto consolidado')
    print('1 - Copiar o core ja funcional do projeto antigo (recomendado)')
    print('2 - Baixar/reconstruir o core do GitHub (necessita internet)')
    choice=input('Escolha [1]: ').strip() or '1'
    if choice=='2': fresh();return
    if choice!='1':raise RuntimeError('Opcao invalida.')
    print('Pasta sugerida:',default)
    old=get_sketch(input('Caminho do projeto antigo [Enter para sugerido]: ').strip() or default)
    install_core(old/'src',old,old.parent)
    print('Pronto! Abra nes_esp32/nes_esp32.ino no Arduino IDE.')

if __name__=='__main__':
    try:main()
    except Exception as exc:
        print('ERRO:',exc);sys.exit(1)
