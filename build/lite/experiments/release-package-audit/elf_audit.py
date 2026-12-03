from pathlib import Path
from collections import defaultdict
from hashlib import file_digest
import struct,json,mmap,subprocess,sys

def digest(p):
 with p.open('rb')as f:return file_digest(f,'sha256').hexdigest()
def pkg(name):
 if name.startswith(('type:','go:')):return '<compiler>'
 prefix=name.split('[',1)[0];slash=prefix.rfind('/');dot=prefix.find('.',slash+1)
 return name[:dot]if dot>=0 else '<assembly-or-unnamed>'
def audit(path):
 path=Path(path)
 with path.open('rb')as stream,mmap.mmap(stream.fileno(),0,access=mmap.ACCESS_READ)as m:
  assert m[:6]==b'\x7fELF\x02\x01'
  h=struct.unpack_from('<HHIQQQIHHHHHH',m,16);shoff,shsize,shnum,shstr=h[5],h[10],h[11],h[12]
  sections=[struct.unpack_from('<IIQQQQIIQQ',m,shoff+i*shsize)for i in range(shnum)]
  names=sections[shstr];tab=m[names[4]:names[4]+names[5]]
  named={tab[s[0]:tab.find(b'\0',s[0])].decode():s for s in sections}
  s=named['.gopclntab'];data=m[s[4]:s[4]+s[5]];magic,_,_,minlc,ptr=struct.unpack_from('<IBBBB',data)
  assert magic==0xfffffff1 and ptr==8
  nfunc,nfiles,unused,fnames,cu,files,pc,funcs=struct.unpack_from('<QQQQQQQQ',data,8)
  assert 0<nfunc<1000000 and fnames<cu<=files<=pc<=funcs<len(data)
  totals=defaultdict(lambda:{'functions':0,'text_pc_span_bytes':0,'unique_function_name_bytes':0})
  specific=[];name_seen=set();previous=-1;total=0
  for i in range(nfunc):
   start,off=struct.unpack_from('<II',data,funcs+i*8);end=struct.unpack_from('<I',data,funcs+(i+1)*8)[0]
   assert previous<=start<=end;previous=start;total+=end-start
   nameoff=struct.unpack_from('<i',data,funcs+off+4)[0];begin=fnames+nameoff;finish=data.index(b'\0',begin);name=data[begin:finish].decode()
   group=pkg(name);r=totals[group];r['functions']+=1;r['text_pc_span_bytes']+=end-start
   if nameoff not in name_seen:r['unique_function_name_bytes']+=finish-begin+1;name_seen.add(nameoff)
   if 'getMethods' in name and 'wailsapp' in name:specific.append({'name':name,'text_pc_span_bytes':end-start})
  info=json.loads(subprocess.check_output(['/workspace/.tools/go/bin/go','version','-m','-json',str(path)],text=True))
  return {'path':str(path),'resolved':str(path.resolve()),'sha256':digest(path),'file_bytes':path.stat().st_size,'go_version':info['GoVersion'],'build_settings':info['Settings'],'elf_sections':{name:{'bytes':s[5],'kind':'NOBITS'if s[1]==8 else'file-backed'}for name,s in named.items()if name},'pclntab':{'magic':hex(magic),'function_count':nfunc,'source_file_count':nfiles,'total_text_pc_span_bytes':total,'sections':{'header_to_funcnames':fnames,'function_names':cu-fnames,'compilation_units':files-cu,'file_names':pc-files,'pc_value_tables':funcs-pc,'function_tables_and_metadata':len(data)-funcs},'top_packages':sorted([{'package':k,**v}for k,v in totals.items()],key=lambda v:-v['text_pc_span_bytes'])[:25],'sqlite_packages':[{'package':k,**v}for k,v in totals.items()if k.startswith(('modernc.org/sqlite','modernc.org/libc'))],'sigstore_packages':[{'package':k,**v}for k,v in totals.items()if k.startswith(('github.com/sigstore/','github.com/google/certificate-transparency-go','github.com/in-toto/'))],'wails_getmethods':specific},'limits':'PC spans include alignment and possible adjacent code; these bytes are static attribution, not removable-byte savings. Full per-package pclntab and data attribution are not inferred.'}
rows=[audit(p)for p in sys.argv[1:]]
out=Path('/workspace/scratch/lite-release-package-audit/elf-attribution.json');out.write_text(json.dumps(rows,indent=2)+'\n')
for r in rows:
 print(json.dumps({k:r[k]for k in ['path','sha256','file_bytes','go_version']}|{'pclntab_summary':{k:v for k,v in r['pclntab'].items()if k not in('top_packages','sqlite_packages','sigstore_packages')},'top_text_packages':r['pclntab']['top_packages'][:8],'sqlite':r['pclntab']['sqlite_packages']},indent=2))
