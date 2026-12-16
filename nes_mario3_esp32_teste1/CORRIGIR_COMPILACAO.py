from pathlib import Path
import re
import sys

root = Path(__file__).resolve().parent
src = root / 'nes_esp32' / 'src'
header = src / 'memguard.h'
types = src / 'noftypes.h'
try:
    if not header.is_file() or not types.is_file():
        raise RuntimeError('Coloque estes dois arquivos na pasta que contem nes_esp32 e 1_PREPARAR_CORE.bat. O core precisa estar preparado.')
    h = header.read_bytes()
    t = types.read_bytes()
    nl = b'\r\n' if b'\r\n' in h else b'\n'
    if not re.search(rb'\bvoid\s*\*\s*mem_alloc\s*\(', h):
        marker = b'extern bool mem_debug;'
        if h.count(marker) != 1:
            raise RuntimeError('memguard.h diferente do esperado; nenhum arquivo foi alterado.')
        declaration = nl.join([b'/* ESP32: allocator implemented in port.cpp. */',b'#ifdef __cplusplus',b'extern "C" {',b'#endif',b'extern void *mem_alloc(int n, bool flag);',b'#ifdef __cplusplus',b'}',b'#endif',b'', marker])
        h = h.replace(marker, declaration, 1)
    # Keep NOFRENDO_DEBUG assertions, but avoid the 4096-entry guard table.
    t = re.sub(rb'(?m)^([ \t]*#[ \t]*define[ \t]+NOFRENDO_MEM_DEBUG\b[^\r\n]*)', rb'// \1', t)
    for p, content in ((header,h),(types,t)):
        original = p.read_bytes()
        if original != content:
            backup = p.with_suffix(p.suffix+'.bak')
            if not backup.exists(): backup.write_bytes(original)
            p.write_bytes(content)
            print('CORRIGIDO:',p.name)
        else:
            print('JA CORRIGIDO:',p.name)
    print('Pronto. Compile novamente no Arduino IDE. Nao rode 1_PREPARAR_CORE.bat outra vez.')
except Exception as e:
    print('ERRO:',e)
    sys.exit(1)
