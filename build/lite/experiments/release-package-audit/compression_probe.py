from pathlib import Path
from hashlib import file_digest,sha256
import json,os,shutil,subprocess,time

root=Path('/workspace/magpie-lite');input=root/'dist/magpie-lite-cli-6edf1889';out=Path('/workspace/scratch/lite-release-package-audit/compression');out.mkdir(exist_ok=False)
def digest(p):
 with p.open('rb')as f:return file_digest(f,'sha256').hexdigest()
want='b5a3dc9256309e5cc79c86ea020b408cf53746452630959463413f5c4d8df1f3'
assert digest(input)==want
report={'input':{'path':str(input),'bytes':input.stat().st_size,'sha256':want,'build_head':'6edf1889b1ebb406d0e306c1003fb4637ece7e0a'},'scope':'additional download artifacts only; unchanged decompressed executable, installation size and application runtime memory; cannot replace canonical raw updater assets','tools':{},'runs':[]}
profiles=[]
for tool,levels in [('gzip',[1,6,9]),('zstd',[3,9])]:
 exe=shutil.which(tool)
 if not exe:
  report['tools'][tool]={'available':False};continue
 version=subprocess.check_output([exe,'--version'],text=True).splitlines()[0]
 report['tools'][tool]={'path':exe,'version':version,'sha256':digest(Path(exe))}
 for level in levels:profiles.append((tool,exe,level))
for tool,exe,level in profiles:
 if shutil.disk_usage(out).free<300*1024*1024:
  report['error']='available disk space below 300 MiB before next profile';break
 suffix='gz'if tool=='gzip'else'zst';path=out/f'magpie-lite-cli-6edf1889-{tool}-{level}.{suffix}'
 argv=[exe,'-n',f'-{level}','-c',str(input)]if tool=='gzip'else[exe,'-q','-T1',f'-{level}','-c',str(input)]
 print(f'compressing {tool}-{level}',flush=True)
 with path.open('wb')as compressed,(out/f'{tool}-{level}.stderr').open('wb')as log:
  start=time.monotonic_ns();proc=subprocess.Popen(argv,stdout=compressed,stderr=log)
  pid,status,usage=os.wait4(proc.pid,0);elapsed=(time.monotonic_ns()-start)/1e6;proc.returncode=os.waitstatus_to_exitcode(status)
 row={'tool':tool,'level':level,'argv':argv,'exit_code':proc.returncode,'wall_ms':elapsed,'cpu_ms':(usage.ru_utime+usage.ru_stime)*1000,'peak_rss_kib':usage.ru_maxrss,'file':path.name,'bytes':path.stat().st_size,'sha256':digest(path),'free_bytes_after':shutil.disk_usage(out).free}
 if proc.returncode:
  report['runs'].append(row);report['error']='compression failed';break
 if tool=='gzip':
  with path.open('rb')as f:header=f.read(10)
  assert header[:3]==b'\x1f\x8b\x08'and header[3]&8==0 and header[4:8]==b'\0'*4
  row['gzip_metadata']={'mtime':0,'filename_present':False,'header_hex':header.hex()}
 decode=[exe,'-d','-c',str(path)]if tool=='gzip'else[exe,'-q','-d','-c',str(path)]
 actual=sha256();total=0
 with(out/f'{tool}-{level}-decode.stderr').open('wb')as log:
  start=time.monotonic_ns();proc=subprocess.Popen(decode,stdout=subprocess.PIPE,stderr=log)
  while True:
   chunk=proc.stdout.read(1<<20)
   if not chunk:break
   actual.update(chunk);total+=len(chunk)
  proc.stdout.close();pid,status,usage=os.wait4(proc.pid,0);proc.returncode=os.waitstatus_to_exitcode(status)
  row['decode']={'argv':decode,'exit_code':proc.returncode,'wall_ms':(time.monotonic_ns()-start)/1e6,'cpu_ms':(usage.ru_utime+usage.ru_stime)*1000,'peak_rss_kib':usage.ru_maxrss,'bytes':total,'sha256':actual.hexdigest()}
 assert proc.returncode==0 and total==input.stat().st_size and actual.hexdigest()==want
 row['roundtrip_verified']=True;row['download_reduction_percent']=100*(1-path.stat().st_size/input.stat().st_size)
 report['runs'].append(row);(out/'result.json').write_text(json.dumps(report,indent=2)+'\n')
assert digest(input)==want
report['input_unchanged']=True
(out/'result.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps({'scope':report['scope'],'input':report['input'],'error':report.get('error'),'runs':[{k:v for k,v in r.items()if k in('tool','level','bytes','wall_ms','cpu_ms','peak_rss_kib','download_reduction_percent','roundtrip_verified')}for r in report['runs']]},indent=2))
