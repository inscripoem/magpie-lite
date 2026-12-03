#!/usr/bin/env python3
"""Generate two explicit catalog-mode launchers over one verified B6 host."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess

BASE_HOST = 'be1178a2cff738dcf55f1b70b7d1f86e61a6b209381b9c0d599d25965818a88f'
BUN = 'a83d263767d839e4d2649ca8e35d07159c7afc99afdc96d731ced29e056dda0c'
CATALOG = '39bc367138d954d64ee61dafa3d591a8a7d638a28a84f58b9e160b1bd9da4f91'


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('repo','host','catalog','bun','out'):
        parser.add_argument('--'+name,type=Path,required=True)
    args=parser.parse_args()
    repo,host,catalog,bun,out = (getattr(args,key).resolve() for key in ('repo','host','catalog','bun','out'))
    assert digest(host)==BASE_HOST and digest(catalog)==CATALOG and digest(bun)==BUN
    out.mkdir()
    exp=repo/'build/lite/experiments/bun-catalog-index'
    subprocess.run([str(bun),str(exp/'prepare-host.mjs'),str(host),BASE_HOST,str(catalog),str(out/'common'),str(bun)],check=True)
    common=out/'common'
    launcher=(common/'fixture-bun').read_text()
    before='enabled = marker.is_file() and marker.read_bytes() == b"1\\n"'
    assert launcher.count(before)==1
    launcher=launcher.replace(before,'enabled = config["catalogIndexed"]')
    config=json.loads((common/'config.json').read_bytes())
    attribution={'baseHostSha256':BASE_HOST,'bunSha256':BUN,'catalogSha256':CATALOG,
                 'sourceSha256':{p.name:digest(p) for p in [exp/'prepare-host.mjs',exp/'host-sidecar.inc.js',exp/'scan.mjs',exp/'fixture-bun.py']},'modes':{}}
    for mode,enabled in (('raw',False),('indexed',True)):
        dest=out/mode
        shutil.copytree(common,dest)
        (dest/'config.json').chmod(0o600)
        (dest/'config.json').write_text(json.dumps({**config,'catalogIndexed':enabled},indent=2)+'\n')
        (dest/'fixture-bun').write_text(launcher)
        (dest/'fixture-bun').chmod(0o700)
        attribution['modes'][mode]={p.name:digest(p) for p in dest.iterdir() if p.is_file()}
    (out/'source-hashes.json').write_text(json.dumps(attribution,indent=2)+'\n')


if __name__=='__main__':
    main()
