#!/usr/bin/env python3
"""Pair identical Rust/Bun installed-provider loads with raw and indexed catalogs."""
import argparse
from contextlib import contextmanager
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import sys


def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec)
    sys.modules[name]=module
    spec.loader.exec_module(module)
    return module


def save(path,value):
    path.write_text(json.dumps(value,indent=2)+'\n')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('repo','measure','contract','reference','go','rust','bun','catalog','host','adapters','out'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--rust-sha256',required=True)
    parser.add_argument('--trials',type=int,default=3)
    parser.add_argument('--smoke',action='store_true')
    args=parser.parse_args()
    for key,value in vars(args).items():
        if isinstance(value,Path): setattr(args,key,value.resolve(strict=key!='out'))
    assert 1<=args.trials<=10
    args.out.mkdir(parents=True)
    sys.path.insert(0,str(args.repo/'build/lite'))
    import benchmark as bench
    measure=load('installed_measure',args.measure)
    fixture=load('provider_differential',args.contract)
    ids,snapshots=measure.ready_reference(args.reference,fixture)
    actual={key:fixture.sha(getattr(args,key)) for key in ('go','rust','bun','catalog','host','contract','measure','reference')}
    fixture.require(actual['go']==measure.GO and actual['bun']==measure.BUN and actual['rust']==args.rust_sha256,
                    'comparison binary attribution differs')
    inputs=json.loads((args.adapters/'source-hashes.json').read_bytes())
    fixture.require(inputs['bunSha256']==actual['bun'] and inputs['baseHostSha256']==actual['host'] and
                    inputs['catalogSha256']==actual['catalog'],'adapter sources differ')
    for mode,files in inputs['modes'].items():
        for name,digest in files.items():
            fixture.require(fixture.sha(args.adapters/mode/name)==digest,f'{mode}/{name} adapter bytes changed')
    original=fixture.launch_installed
    grouped={'raw':[],'indexed':[]}
    result={'complete':False,'source':fixture.COMMIT,
            'scope':'Linux headless Rust gateway and exact Bun, one installed provider, two original Go pins',
            'concurrency':measure.CONCURRENCY,'content_bytes_per_stream':len(bench.TEXT.encode())*(8 if args.smoke else bench.EVENTS),
            'read_chunk_bytes':measure.READ_SIZE,'read_pause_seconds':measure.READ_PAUSE,
            'sha256':actual,'adapters':inputs,'runs':[]}
    try:
        for trial in range(1,(1 if args.smoke else args.trials)+1):
            for mode in tuple(grouped) if trial%2 else reversed(tuple(grouped)):
                @contextmanager
                def launch(options,*positional,**keywords):
                    adapted=SimpleNamespace(**vars(options))
                    adapted.bun=args.adapters/mode/'fixture-bun'
                    with original(adapted,*positional,**keywords) as session:
                        yield session
                fixture.launch_installed=launch
                folder=args.out/f'{trial:02d}-{mode}'
                row=measure.run_case(args,fixture,bench,'rust',folder,ids,snapshots,8 if args.smoke else bench.EVENTS)
                samples=json.loads((folder/'samples.json').read_bytes())
                bun_pids={p['pid'] for s in samples for p in s['processes'] if p['name']=='bun'}
                fixture.require(len(bun_pids)==1,'could not bind one Bun identity to index acceptance')
                pid=next(iter(bun_pids))
                trace=args.adapters/mode/'indexed.jsonl'
                records=[json.loads(line) for line in trace.read_text().splitlines()] if trace.exists() else []
                accepted=[r for r in records if r['pid']==pid]
                if mode=='indexed':
                    fixture.require(len(accepted)==1 and accepted[0]['indexed'] and accepted[0]['sha256']==actual['catalog']
                                    and accepted[0]['entries']==326,'the measured Bun did not accept the exact index')
                else:
                    fixture.require(not accepted,'the raw catalog control unexpectedly used the index')
                row.update(catalog_mode=mode,bun_pid=pid,index_acceptance=accepted)
                save(folder/'load.json',row)
                grouped[mode].append(row)
                result['runs'].append({'trial':trial,'mode':mode,'file':f'{folder.name}/load.json','bun_pid':pid})
                print(f'{trial} {mode} whole-tree PSS {row["memory"]["load"]["peak_pss_bytes"]/2**20:.2f} MiB',flush=True)
        result['metrics']={mode:measure.metrics(rows) for mode,rows in grouped.items()}
        result['complete']=True
    finally:
        save(args.out/'summary.json',result)


if __name__=='__main__':
    main()
