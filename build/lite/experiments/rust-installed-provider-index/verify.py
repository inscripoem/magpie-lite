#!/usr/bin/env python3
"""Recheck exact stream, pin, source and catalog-acceptance evidence."""
import argparse
import hashlib
import json
from pathlib import Path
from statistics import median


def read(path):
    return json.loads(path.read_bytes())


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run',type=Path)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--reference',type=Path,required=True)
    args=parser.parse_args()
    summary=read(args.run/'summary.json')
    assert summary['complete'] and summary['concurrency']==30 and len(summary['runs'])==6
    assert summary['content_bytes_per_stream']==4<<20
    reference=read(args.reference)
    assert hashlib.sha256(args.reference.read_bytes()).hexdigest()==summary['sha256']['reference']
    expected_pins={name:row['pin'] for name,row in reference['raw']['before_accounts'].items()}
    expected_hash=hashlib.sha256(('0123456789abcdef'*256*1024).encode()).hexdigest()
    groups={'raw':[],'indexed':[]}
    wire_hashes=set()
    pids=set()
    verified=[]
    for entry in summary['runs']:
        assert entry['mode'] in groups
        row=read(args.run/entry['file'])
        assert row['passed'] and row['mode']=='rust' and row['catalog_mode']==entry['mode']
        assert row['vendor_counts']=={'few':15,'many-4567':15}
        assert row['pins']==expected_pins
        assert all(sum(flow['pin']==pin for flow in row['flows'])==15 for pin in expected_pins.values())
        assert len(row['flows'])==len(row['vendor_calls'])==30
        assert row['uploads']['opened']==row['uploads']['complete']==30
        for flow in row['flows']:
            assert flow['text_sha256']==expected_hash
            assert flow['content_events']==1024 and flow['finish_events']==flow['terminal_events']==1
            wire_hashes.add(flow['wire_sha256'])
        samples=read(args.run/Path(entry['file']).with_name('samples.json'))
        load=[s for s in samples if s['stage']=='load']
        assert load
        peak=max(load,key=lambda s:sum(p['pss_bytes'] for p in s['processes']))
        assert len(peak['processes'])==2
        assert row['memory']['load']['peak_pss_bytes']==sum(p['pss_bytes'] for p in peak['processes'])
        bun,= [p for p in peak['processes'] if p['name']=='bun']
        rust,= [p for p in peak['processes'] if p['name']!='bun']
        assert bun['pid']==entry['bun_pid']==row['bun_pid'] and bun['pid'] not in pids
        pids.add(bun['pid'])
        acceptance=row['index_acceptance']
        if entry['mode']=='indexed':
            assert len(acceptance)==1 and acceptance[0]['pid']==bun['pid'] and acceptance[0]['indexed']
            assert acceptance[0]['sha256']==summary['sha256']['catalog'] and acceptance[0]['entries']==326
        else:
            assert not acceptance
        groups[entry['mode']].append(row)
        verified.append({'trial':entry['trial'],'mode':entry['mode'],'bun_pid':bun['pid'],
                         'peak_pss_bytes':row['memory']['load']['peak_pss_bytes'],
                         'peak_role_pss_bytes':{'rust':rust['pss_bytes'],'bun':bun['pss_bytes']},
                         'index_acceptance':acceptance})
    assert len(wire_hashes)==1 and all(len(v)==3 for v in groups.values())
    result={'status':'passed','scope':summary['scope'],'measurement':'sum of Linux /proc PSS over gateway and exact Bun; no GUI',
            'verified_streams':180,'original_go_pins':expected_pins,'wire_sha256':next(iter(wire_hashes)),'sha256':summary['sha256'],
            'metrics':summary['metrics'],'runs':verified,
            'role_median_pss_mib_at_total_peaks':{mode:{role:median(r['peak_role_pss_bytes'][role] for r in verified if r['mode']==mode)/2**20
                for role in ('rust','bun')} for mode in groups}}
    args.out.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result['metrics'],indent=2))


if __name__=='__main__':
    main()
