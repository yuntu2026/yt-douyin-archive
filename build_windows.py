"""Build using a clean Windows x64 venv. Install Node 22/npm dependencies first."""
import argparse
import importlib.metadata as md
import json
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request

ROOT = Path(__file__).resolve().parent
NAME = '云途抖音入库工具'


def notices(dest, node):
    dest.mkdir(parents=True, exist_ok=True)
    for dist in md.distributions():
        for item in dist.files or ():
            if '.dist-info/' in str(item) and item.name.upper().startswith(('LICENSE','COPYING','NOTICE')):
                f = Path(dist.locate_file(item))
                if f.is_file():
                    shutil.copyfile(f, dest / (dist.name + '-' + f.name))
    shutil.copyfile(Path(sys.base_prefix) / 'LICENSE.txt', dest/'Python-LICENSE.txt')
    shutil.copyfile(node.parent / 'LICENSE', dest/'Node-LICENSE.txt')
    for number in ('GPL-3.0-only','LGPL-3.0-only'):
        text = (ROOT / 'licenses' / (number+'.txt')).read_text(encoding='utf-8')
        assert 'GNU' in text and 'Version 3' in text
        (dest/(number+'.txt')).write_text(text,encoding='utf-8')
    modules = json.loads((ROOT/'package-lock.json').read_text(encoding='utf-8'))['packages']
    (dest/'node-dependencies.txt').write_text('\n'.join(f"{k} {v.get('version')} {v.get('license','')}" for k,v in modules.items()),encoding='utf-8')


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument('--node', default=shutil.which('node'))
    cli.add_argument('--iscc', default=shutil.which('ISCC'))
    args=cli.parse_args()
    if not args.node:
        cli.error('Node.js 22 required')
    node=Path(args.node).resolve()
    if not (ROOT/'node_modules/@larksuiteoapi/lark-mcp/dist/cli.js').is_file():
        cli.error('Run npm ci --ignore-scripts first')
    subprocess.run([sys.executable, '-m','PyInstaller','--noconfirm','--windowed','--onedir','--noupx',
        '--name',NAME,'--icon','yuntu.ico','--exclude-module','imageio_ffmpeg','--exclude-module','tkinter',
        '--collect-all','yt_dlp','--copy-metadata','mcp','--collect-submodules','mcp.client',
        'release_entry.py'],cwd=ROOT,check=True)
    out=ROOT/'dist'/NAME/'_internal'
    for file in ('yuntu.png','config.example.json','funasr_worker.py','LICENSE.txt','THIRD_PARTY.md'):
        shutil.copyfile(ROOT/file,out/file)
    shutil.copyfile(node,out/'node.exe')
    shutil.copytree(ROOT/'node_modules',out/'node_modules',ignore=shutil.ignore_patterns('.cache','.bin','.npmrc','.env','*.log','*.map'))
    notices(out/'notices',node)
    if args.iscc:
        subprocess.run([args.iscc,'/Qp','installer.iss'],cwd=ROOT,check=True)


if __name__ == '__main__':
    main()
