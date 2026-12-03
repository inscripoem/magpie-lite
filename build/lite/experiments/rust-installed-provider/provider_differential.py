#!/usr/bin/env python3
"""Compare the installed b6 FakeCo provider on actual Go and Rust gateways."""
import argparse
from contextlib import contextmanager
import hashlib
from http.cookiejar import CookieJar
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit, parse_qs
import urllib.request

COMMIT = 'b6c843dbad7029f16d0d74a994b7c490b2299e10'
FAKE = 'internal/plugin/testdata/fake/index.js'
FAKE_SHA = '0b8f0cb85b2f512da255797f02a0fb64a06fe839920e157120c083fa4b7a9d55'
HOST_SHA = '126add51950508571124cd1b410c1bae4d4bb46f8b7a5e65b73126b70529befc'
SOCKET_HOST_SHA = 'be1178a2cff738dcf55f1b70b7d1f86e61a6b209381b9c0d599d25965818a88f'
HOST_SHAS = {'framed':HOST_SHA,'socket':SOCKET_HOST_SHA}
PACKAGE = '@fixture/opencode-fake'
SPEC = PACKAGE + '@1.2.3'
PROVIDER = 'fakeco'
ACCOUNTS = {'few': 'fakeco', 'many-4567': 'fakeco#2'}
SHARED = 'fakeco/fake-1'
NEW = 'fakeco/fake-after'
ACCOUNT_ROUTE = '/v1/magpie/accounts?provider=fakeco&models=1'
ACCOUNT_FULL_ROUTE = '/v1/magpie/accounts?provider=fakeco&models=full'
CHAT = '/v1/chat/completions'
REFRESH = '/api/provider/models'
MODEL_LISTINGS = ('cold_models','refreshed_models')
LOGIN_SNAPSHOTS = {'boot':'logins.boot.json','off':'logins.off.json'}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def source_file(repo, path):
    return subprocess.check_output(['git', 'show', f'{COMMIT}:{path}'], cwd=repo)


def seed(repo, config):
    pkg = config/'plugins/node_modules'/PACKAGE
    (pkg/'lib').mkdir(parents=True)
    plugin = source_file(repo, FAKE)
    require(len(plugin) == 42413 and hashlib.sha256(plugin).hexdigest() == FAKE_SHA,
            'b6 fixture bytes differ from the audited source')
    (pkg/'lib/provider.js').write_bytes(plugin)
    documents = {
        pkg/'package.json': ({'name': PACKAGE, 'version':'1.2.3', 'type':'module',
                             'exports':{'./server':{'import':'./lib/provider.js'}}}, 121),
        config/'plugins.json': ({'plugins':[{'spec':SPEC}]}, 53),
        config/'plugin-auth.json': ({slot:{'type':'api','key':key} for key,slot in ACCOUNTS.items()}, 81),
    }
    for file,(data,size) in documents.items():
        content = encode(data)
        require(len(content) == size, f'{file.name} fixture shape changed')
        file.write_bytes(content)
    (config/'settings.json').write_bytes(encode({'noStats':True}))
    return {str(file.relative_to(config)): len(encode(value)) for file,(value,_) in documents.items()}


class Vendor(BaseHTTPRequestHandler):
    """A private source with one visible revision change and an exact request ledger."""
    def log_message(self, *args):
        pass

    def reply(self, payload, media):
        self.send_response(200)
        self.send_header('Content-Type',media)
        self.send_header('Content-Length',str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_CONNECT(self):
        self.send_error(503, 'the local fixture refuses outside services')

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path != '/models' or url.netloc:
            self.send_error(503, 'the local fixture refuses outside services')
            return
        refresh = parse_qs(url.query).get('refresh') == ['1']
        with self.server.lock:
            if refresh:
                self.server.version = 'after'
            revision = self.server.version
            self.server.reads.append({'refresh':refresh,'reply':revision})
        self.reply(revision.encode(), 'text/plain')

    def do_POST(self):
        if self.path != CHAT:
            self.send_error(503, 'the local fixture refuses outside services')
            return
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        account = self.headers.get('Authorization','')
        received = {'path':self.path,'authorization':account,'plugin_model':self.headers.get('x-plugin-model'),
                    'plugin_models':self.headers.get('x-models'),'body':body}
        with self.server.lock:
            self.server.calls.append(received)
        if account.removeprefix('Bearer ') not in ACCOUNTS:
            self.send_error(403,'expected a synthetic account')
            return
        payload = {'id':'fixture-1','object':'chat.completion.chunk','created':1700000000,'model':body['model'],
                   'choices':[{'index':0,'delta':{'role':'assistant','content':'provider differential ok'},'finish_reason':None}]}
        if body.get('stream'):
            finish = {**payload,'choices':[{'index':0,'delta':{},'finish_reason':'stop'}]}
            response = b'data: '+encode(payload)+b'\n\ndata: '+encode(finish)+b'\n\ndata: [DONE]\n\n'
            self.reply(response,'text/event-stream')
        else:
            payload['object'] = 'chat.completion'
            payload['choices'] = [{'index':0,'message':payload['choices'][0]['delta'],'finish_reason':'stop'}]
            self.reply(encode(payload),'application/json')


@contextmanager
def local_vendor(handler=Vendor):
    server = ThreadingHTTPServer(('127.0.0.1',0),handler)
    server.daemon_threads,server.lock = True,threading.Lock()
    server.version,server.reads,server.calls = 'before',[],[]
    thread = threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    try:
        yield server,f'http://127.0.0.1:{server.server_port}'
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


class Client:
    def __init__(self, address):
        self.origin = 'http://'+address
        self.jar = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(self.jar))

    def request(self, route, data=None, pin=None):
        require(route.startswith('/') and not route.startswith('//'),'request must remain loopback')
        headers = {'Origin':self.origin,'Referer':self.origin+'/','Content-Type':'application/json'}
        if pin is not None:
            headers['X-Magpie-Account'] = pin
        req = urllib.request.Request(self.origin+route, None if data is None else encode(data), headers)
        try:
            response = self.opener.open(req,timeout=35)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read()
            media = response.headers.get_content_type()
            if media == 'application/json':
                value = json.loads(raw)
            elif media == 'text/event-stream':
                value = [json.loads(event) if event != b'[DONE]' else '[DONE]'
                         for line in raw.splitlines() if line.startswith(b'data:')
                         for event in [line[5:].strip()]]
            else:
                value = raw.decode(errors='replace')
            return {'status':response.status,'media':media,'value':value}

    def json(self, route, data=None):
        response = self.request(route,data)
        require(response['status']==200 and isinstance(response['value'],dict), f'{route}: {response!r}')
        return response['value']


def wait(process, description, action, timeout=22):
    end = time.monotonic() + timeout
    last = None
    while time.monotonic() < end:
        require(process.poll() is None, f'gateway exited before {description}: {process.returncode}')
        try:
            found = action()
            if found:
                return found
        except (URLError,OSError) as error:
            last = error
        time.sleep(.06)
    raise RuntimeError(f'{description} timed out: {last}')


def public_models(body):
    rows = [row for row in body['data'] if row['id'].startswith(PROVIDER+'/')]
    return {'object':body['object'],'data':sorted(rows,key=lambda row:row['id'])}


def expected_models(revision):
    return sorted(f'{PROVIDER}/fake-{part}' for part in ('1','claude','gemini',revision))


def account_map(body, *, full=False):
    require(body.get('object')=='list' and isinstance(body.get('data'),list),'unexpected accounts response')
    aliases = {}
    for row in body['data']:
        require(row['provider']==PROVIDER and row['pin']==PROVIDER+'/'+row['id'],f'invalid pin: {row!r}')
        label = row.get('user') or row['label']
        account = {'API key':'few','API key (2)':'many-4567','API key …few':'few','API key …4567':'many-4567'}.get(label)
        require(account is not None and account not in aliases,f'unexpected account label: {label!r}')
        require(isinstance(row['on'],bool),'account must have an explicit on state')
        models = row.get('models',[])
        require(isinstance(models,list),'the accounts models field must be an array')
        if full:
            require(all(isinstance(m,dict) and isinstance(m.get('id'),str) and m['id'].startswith(PROVIDER+'/')
                        for m in models),'models=full must return objects with qualified model IDs')
        else:
            require(all(isinstance(m,str) for m in models),'models=1 must return string IDs')
        aliases[account] = row
    require(set(aliases)==set(ACCOUNTS),f'expected both discovered plugin accounts: {aliases!r}')
    return aliases


def check_login_bytes(blob, phase):
    rows = json.loads(blob)
    require(isinstance(rows,list) and len(rows)==len(ACCOUNTS),'unexpected Go login record count')
    require(all(row.get('agent')=='plugin:'+PROVIDER for row in rows),'login snapshot escaped the synthetic provider')
    by_slot = {row.get('home'):row for row in rows}
    require(set(by_slot)==set(ACCOUNTS.values()),'the login snapshot has other auth slots')
    states = {name:by_slot[slot].get('on',False) for name,slot in ACCOUNTS.items()}
    require(states=={'few':True,'many-4567':phase=='boot'},f'login snapshot {phase} saved wrong on flags: {states!r}')
    return states


def capture_logins(path, output, report, phase):
    blob = path.read_bytes()
    states = check_login_bytes(blob,phase)
    saved = output/LOGIN_SNAPSHOTS[phase]
    saved.write_bytes(blob)
    report.setdefault('login_snapshots',{})[phase] = {'file':saved.name,'sha256':hashlib.sha256(blob).hexdigest(),
                                                      'bytes':len(blob),'on':states,'author':'go'}


def go_login_snapshots(reference_path, reference, include_off):
    snapshots = {}
    for phase in ('boot','off') if include_off else ('boot',):
        info = reference.get('login_snapshots',{}).get(phase)
        require(info is not None and info.get('author')=='go' and info.get('file')==LOGIN_SNAPSHOTS[phase],
                f'the Go reference needs its real {phase} login snapshot')
        blob = (reference_path.parent/LOGIN_SNAPSHOTS[phase]).read_bytes()
        require(len(blob)==info['bytes'] and hashlib.sha256(blob).hexdigest()==info['sha256'],
                f'the Go {phase} login snapshot changed')
        require(check_login_bytes(blob,phase)==info['on'],f'inconsistent Go {phase} login metadata')
        snapshots[phase] = blob
    return snapshots


def replace_logins(path, blob):
    # A reader sees either complete Go file. os.replace also changes the
    # inode, independently of the resolution of any mtime watcher.
    staged = path.with_name('logins.contract-stage.json')
    staged.write_bytes(blob)
    os.replace(staged,path)
    require(path.read_bytes()==blob,'the isolated profile did not preserve the exact Go bytes')


def connect_admin(process, client, secret):
    def login():
        response = client.request('/?k='+quote(secret))
        return response['status']==200 and any(client.jar)
    wait(process,'the loopback admin sign-in cookie',login)


def normalize(value, replacements, *, model_listing=False):
    if isinstance(value, str):
        for old,new in replacements:
            value = value.replace(old,new)
        return value
    if isinstance(value, list):
        return [normalize(row,replacements,model_listing=model_listing) for row in value]
    if isinstance(value, dict):
        return {key:normalize(item,replacements,model_listing=model_listing) for key,item in value.items()
                if not (model_listing and key=='created')}
    return value


def account_rows(mapping,replacements, *, full=False):
    key = (lambda row:row['id']) if full else None
    return {name:normalize({**row,'models':sorted(row.get('models',[]),key=key)},
                           replacements,model_listing=full)
            for name,row in sorted(mapping.items())}


def small_chat(gateway, server, label, model, pin, account, checks):
    request = {'model':model,'stream':True,'messages':[{'role':'user','content':'one local provider contract response'}]}
    with server.lock:
        before = len(server.calls)
    response = gateway.request(CHAT,request,pin)
    with server.lock:
        seen = list(server.calls[before:])
    checks[label] = {'response':response,'vendor':seen}
    if account is not None:
        require(response['status']==200 and response['media']=='text/event-stream',f'{label} failed: {response!r}')
        require(response['value'].count('[DONE]')==1,f'{label} did not finish one valid stream')
        require(len(seen)==1 and seen[0]['authorization']=='Bearer '+account,
                f'{label} routed to the wrong vendor account: {seen!r}')
        models = seen[0]['plugin_models'].split(',')
        if account=='few':
            require(models==['fake-1'],f'{label} leaked another account model list: {models!r}')
        else:
            require(set(models)=={x.split('/',1)[1] for x in expected_models('after')},
                    f'{label} used the wrong or stale vendor model list: {models!r}')
    elif label=='wrong_model':
        require(response['status']>=400,f'{label} unexpectedly succeeded: {response!r}')
        require(all(row['authorization']=='Bearer few' for row in seen),f'{label} fell through to another account')
    else:
        require(response['status']>=400 and not seen,f'{label} fell through: {response!r} {seen!r}')


def wait_models(process, gateway, revision):
    def ready():
        response = gateway.request('/v1/models')
        if response['status']!=200 or not isinstance(response['value'],dict):
            return None
        catalog = public_models(response['value'])
        return [row['id'] for row in catalog['data']]==expected_models(revision) and catalog
    return wait(process,'the installed provider catalog at '+revision,ready)


def run_contract(process, gateway, admin, server, secret, hook_log, report, output, include_off, login_path,
                 go_snapshots, *, full_account_models=False, original_accounts=None):
    cold = wait_models(process,gateway,'before')
    with server.lock:
        cold_reads = list(server.reads)
    require(cold_reads and all(not x['refresh'] for x in cold_reads),f'cold listing was not ordinary: {cold_reads!r}')
    report['raw'] = {'cold_models':cold,'before_account_response':gateway.json(ACCOUNT_ROUTE)}
    before = account_map(report['raw']['before_account_response'])
    require(all(row['on'] for row in before.values()), 'both fixture accounts must initially be on')
    if original_accounts is not None:
        expected = {name:(row['id'],row['pin']) for name,row in original_accounts.items()}
        actual = {name:(row['id'],row['pin']) for name,row in before.items()}
        require(actual == expected, f'the original Go account IDs or pins changed: expected {expected!r}, got {actual!r}')
        report['original_go_pins_preserved'] = True
    if report['mode']=='go':
        capture_logins(login_path,output,report,'boot')
    connect_admin(process,admin,secret)
    refreshed = admin.json(REFRESH,{'id':PROVIDER})
    report['raw']['refresh'] = refreshed
    require(refreshed['count']==4 and refreshed['provider']['id']==PROVIDER,f'unexpected model refresh: {refreshed!r}')
    after = wait_models(process,gateway,'after')
    with server.lock:
        refresh_reads = list(server.reads[len(cold_reads):])
    require(any(row=={'refresh':True,'reply':'after'} for row in refresh_reads),
            f'explicit refresh did not reach the vendor: {refresh_reads!r}')
    after_accounts = account_map(gateway.json(ACCOUNT_ROUTE))
    require(all(row['on'] and row['pin']==before[account]['pin'] for account,row in after_accounts.items()),
            'refresh changed a live account or its public pin')
    full_response = gateway.json(ACCOUNT_FULL_ROUTE) if full_account_models else None
    if full_response is not None:
        full_accounts = account_map(full_response,full=True)
        for name,row in full_accounts.items():
            ids = sorted(model['id'] for model in row['models'])
            require(ids==expected_models('after'),f'models=full gave the wrong refreshed models for {name}')
            account = {key:value for key,value in row.items() if key!='models'}
            require(account=={key:value for key,value in after_accounts[name].items() if key!='models'},
                    f'models=full changed the account fields for {name}')
    few_pin = after_accounts['few']['pin']
    many_pin = after_accounts['many-4567']['pin']
    calls = {}
    report['raw']['calls'] = calls
    for label,model,pin,account in (
        ('few_qualified',SHARED,few_pin,'few'),
        ('few_bare',SHARED,after_accounts['few']['id'],'few'),
        ('many_qualified',SHARED,many_pin,'many-4567'),
        ('no_pin_model_specific',NEW,None,'many-4567'),
        ('wrong_model',NEW,few_pin,None),
        ('unknown_qualified',SHARED,'fakeco/not-a-fixture-account',None),
        ('unknown_bare',SHARED,'not-a-fixture-account',None),
    ):
        small_chat(gateway,server,label,model,pin,account,calls)
    hooks = hook_log.read_text().splitlines()
    require({'asked few','asked many-4567'}<=set(hooks),f'missing actual per-account models hooks: {hooks!r}')
    opaque_ids = sorted((pair for name,row in after_accounts.items()
                         for pair in ((row['pin'],f'<pin:{name}>'),(row['id'],f'<id:{name}>'))),
                        key=lambda pair:len(pair[0]),reverse=True)
    replacements = [(gateway.origin,'<gateway>'),(report['vendor_origin'],'<vendor>'),*opaque_ids]
    if admin.origin != gateway.origin:
        replacements.append((admin.origin,'<admin>'))
    report['verification'] = {'regular_vendor_reads':len(cold_reads),'refresh_vendor_reads':refresh_reads,'hooks':hooks}
    report['raw'] = {'cold_models':cold,'refreshed_models':after,'refresh':refreshed,'before_accounts':before,
                     'after_accounts':after_accounts,'calls':calls}
    # Refresh has a larger editor schema. Keep its whole response above,
    # and compare its observed operation and model IDs in this first gate.
    refreshed_fields = {'count':refreshed['count'],'dropped':sorted(refreshed.get('dropped') or []),
                        'provider':refreshed['provider']['id'],
                        'models':sorted(row['id'] for row in refreshed['provider']['models'])}
    normalized = {'cold_models':normalize(cold,replacements,model_listing=True),
                  'refreshed_models':normalize(after,replacements,model_listing=True),
                  'refresh':refreshed_fields,'before_accounts':account_rows(before,replacements),
                  'after_accounts':account_rows(after_accounts,replacements),
                  'calls':normalize(calls,replacements)}
    if full_response is not None:
        report['raw']['after_full_account_response'] = full_response
        normalized['after_full_accounts'] = account_rows(full_accounts,opaque_ids,full=True)
    if include_off:
        if report['mode']=='go':
            admin.json('/api/login/off',{'agent':'plugin:'+PROVIDER,'user':after_accounts['many-4567']['user']})
        else:
            replace_logins(login_path,go_snapshots['off'])
            report['login_inputs']['off']['applied'] = True

        def reread_off():
            states = account_map(gateway.json(ACCOUNT_ROUTE))
            return states['few']['on'] and not states['many-4567']['on'] and states

        states = wait(process,'the running gateway to reread the disabled account',reread_off)
        require(states['many-4567']['pin']==many_pin and states['few']['pin']==few_pin,'reread changed a stable pin')
        if report['mode']=='go':
            capture_logins(login_path,output,report,'off')
        else:
            report['login_inputs']['off']['observed_in_same_process'] = True
        off = {}
        small_chat(gateway,server,'explicit_off_pin',SHARED,many_pin,'many-4567',off)
        report['off_oracle'] = {'accounts':account_rows(states,replacements),'calls':normalize(off,replacements)}
    return normalized


def stop(process):
    if process.poll() is not None:
        return
    os.killpg(process.pid,signal.SIGTERM)
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid,signal.SIGKILL)
        process.wait(timeout=5)



def upload_events(path):
    return path.read_text(encoding='ascii').splitlines() if path.is_file() else []


def verify_upload_events(path, transport, expected):
    events = upload_events(path)
    wanted = expected if transport=='socket' else 0
    opened,complete = events.count('opened'),events.count('complete')
    require(opened==complete==wanted and len(events)==2*wanted,
            f'{transport}: expected {wanted} opened/completed uploads, found {opened}/{complete}: {events!r}')
    queue = 0
    for event in events:
        queue += 1 if event=='opened' else -1
        require(queue>=0,'upload completion preceded its opening')
    return {'events':events,'expected':wanted,'opened':opened,'complete':complete}


@contextmanager
def launch_installed(args, origin, report, go_snapshots, *, secret=None, nonce=None):
    """Launch the shared installed b6 profile for a contract or load fixture."""
    sys.path.insert(0,str(args.repo/'build/lite'))
    from benchmark import free_address
    from sandbox import environment
    transport = args.transport
    require(transport in HOST_SHAS,'expected a framed or socket fixture transport')
    report.update(transport=transport,expected_host_sha256=HOST_SHAS[transport])
    if args.mode=='rust' or transport=='socket':
        require(args.host is not None,f'{transport} requires the exact supplied b6 host')
    if args.host is not None:
        digest = sha(args.host)
        require(digest==HOST_SHAS[transport],f'the supplied host is not the b6 {transport} variant')
        report['supplied_host_sha256'] = digest
    if args.mode=='rust':
        require(args.catalog is not None and 'boot' in go_snapshots,'Rust needs the stock catalog and exact Go boot state')
    args.out.mkdir(parents=True,exist_ok=True)
    upload_report = (args.out/'uploads.txt').resolve()
    require(not upload_report.exists(),'use an output directory without old upload events')
    secret,nonce = secret or secrets.token_hex(16),nonce or secrets.token_hex(16)
    with tempfile.TemporaryDirectory(prefix='magpie-lite-bench-') as tmp:
        home = Path(tmp).resolve()
        env = environment(home)
        config = Path(env['XDG_CONFIG_HOME'])/'magpie'
        report['fixture_sizes'] = seed(args.repo,config)
        login_path = config/'logins.json'
        if go_snapshots:
            inputs = report.setdefault('login_inputs',{})
            for phase,blob in go_snapshots.items():
                inputs.setdefault(phase,{'file':LOGIN_SNAPSHOTS[phase],'bytes':len(blob),
                    'sha256':hashlib.sha256(blob).hexdigest(),'on':check_login_bytes(blob,phase),
                    'method':'before_spawn' if phase=='boot' else 'live_replace','applied':False})
            replace_logins(login_path,go_snapshots['boot'])
            inputs['boot']['applied'] = True
        hook_log = home/'model-hooks.log'
        address = free_address()
        web = address
        env.update(MAGPIE_ADDR=address,MAGPIE_BUN=str(args.bun.resolve()),GOMAXPROCS='4',MAGPIE_DRAIN='0',
                   FAKE_BASE=origin+'/v1',FAKE_API=origin+'/v1',FAKE_MODELS=origin+'/models',
                   FAKE_MODELS_LOG=str(hook_log),HTTP_PROXY=origin,HTTPS_PROXY=origin,
                   http_proxy=origin,https_proxy=origin,NO_PROXY='127.0.0.1,localhost',
                   no_proxy='127.0.0.1,localhost',MAGPIE_LITE_NATIVE_UPLOAD_REPORT=str(upload_report))
        if transport=='socket':
            env['MAGPIE_LITE_NATIVE_UPLOAD'] = 'socket'
        report['vendor_origin'] = origin
        if args.mode=='go':
            env['MAGPIE_WEB_KEY'] = secret
            while web==address:
                web = free_address()
            launch = [str(args.binary.resolve()),'web','--addr',web,'--no-open']
        else:
            env.update(MAGPIE_LITE_RUST_FIXTURE='1',MAGPIE_LITE_RUST_PROVIDER_COMPAT='1',
                       MAGPIE_LITE_RUST_COMPAT_HOST=transport,MAGPIE_LITE_RUST_CATALOG=str(args.catalog.resolve()),
                       MAGPIE_LITE_RUST_HOST=str(args.host.resolve()),MAGPIE_LITE_RUST_ROSTER_KEY=secret,
                       MAGPIE_LITE_RUST_ROSTER_NONCE=nonce,MAGPIE_LITE_RUST_PERSIST_ACCOUNTS='1')
            launch = [str(args.binary.resolve()),'serve']
        with (home/'gateway.log').open('w+') as log:
            process = subprocess.Popen(launch,env=env,stdout=log,stderr=log,start_new_session=True)
            try:
                yield SimpleNamespace(process=process,gateway=Client(address),admin=Client(web),secret=secret,
                                      hook_log=hook_log,login_path=login_path,upload_report=upload_report)
            finally:
                stop(process)
                log.seek(0)
                (args.out/'gateway.log').write_text(log.read().replace(secret,'[fixture key]').replace(nonce,'[fixture cookie]'))


def model_scope(reference, candidate, mode):
    detail = {'mode':mode,'compared_model_row_fields':['id'] if mode=='ids' else 'all normalized fields',
              'account_models_full':'all normalized fields' if 'after_full_accounts' in candidate else 'not requested',
              'refresh_fields':['count','dropped','provider.id','provider.models[].id'],
              'different_model_metadata':{}}
    expected,actual = dict(reference),dict(candidate)
    for field in MODEL_LISTINGS:
        go_rows = {row['id']:row for row in expected[field]['data']}
        rust_rows = {row['id']:row for row in actual[field]['data']}
        for model in sorted(go_rows.keys()&rust_rows.keys()):
            before,after = go_rows[model],rust_rows[model]
            keys = sorted(k for k in before.keys()|after.keys()
                          if k not in before or k not in after or before[k]!=after[k])
            if keys:
                detail['different_model_metadata'].setdefault(field,{})[model] = keys
        if mode=='ids':
            expected[field] = {**expected[field],'data':[{'id':name} for name in sorted(go_rows)]}
            actual[field] = {**actual[field],'data':[{'id':name} for name in sorted(rust_rows)]}
    return expected,actual,detail


def compare(reference, candidate):
    paths = [field for field in sorted(reference.keys()|candidate.keys()) if reference.get(field)!=candidate.get(field)]
    if 'calls' in paths:
        before,after = reference.get('calls',{}),candidate.get('calls',{})
        paths.extend('calls.'+name for name in sorted(before.keys()|after.keys()) if before.get(name)!=after.get(name))
    return paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=('go','rust'))
    parser.add_argument('--repo',required=True,type=Path)
    parser.add_argument('--binary',required=True,type=Path)
    parser.add_argument('--bun',required=True,type=Path)
    parser.add_argument('--catalog',type=Path)
    parser.add_argument('--host',type=Path)
    parser.add_argument('--transport',choices=tuple(HOST_SHAS),default='framed')
    parser.add_argument('--full-account-models',action='store_true',
                        help='compare the complete accounts models=full response after refresh')
    parser.add_argument('--reference',type=Path)
    parser.add_argument('--off-oracle',action='store_true',help='capture or replay Go off state without requiring Rust off admin')
    parser.add_argument('--model-rows',choices=('exact','ids'),default='exact',
                        help='optionally project only public catalog row IDs while keeping vendor and wire exact')
    parser.add_argument('--out',required=True,type=Path)
    args = parser.parse_args()
    args.repo,args.binary,args.bun,args.out = [p.resolve() for p in (args.repo,args.binary,args.bun,args.out)]
    args.out.mkdir(parents=True)
    if args.mode=='rust':
        require(args.reference is not None and args.catalog is not None and args.host is not None,
                'Rust needs the known Go reference, catalog and exact b6 transport host')
    elif args.reference is not None:
        parser.error('--reference is for a Rust comparison')
    report = {'source':COMMIT,'fixture_sha256':FAKE_SHA,'mode':args.mode,
              'passed':False,'binary_sha256':sha(args.binary),'bun_sha256':sha(args.bun)}
    secret,nonce = secrets.token_hex(16),secrets.token_hex(16)
    try:
        reference,go_snapshots = None,{}
        if args.reference is not None:
            reference = json.loads(args.reference.read_text())
            require(reference.get('passed') is True and reference['source']==COMMIT and reference['fixture_sha256']==FAKE_SHA,
                    'the reference is not an exact passing Go oracle')
            go_snapshots = go_login_snapshots(args.reference,reference,args.off_oracle)
            report['login_inputs'] = {phase:{**reference['login_snapshots'][phase],
                'method':'before_spawn' if phase=='boot' else 'live_replace','applied':False} for phase in go_snapshots}
        with local_vendor() as (server,origin), launch_installed(args,origin,report,go_snapshots,
                                                                 secret=secret,nonce=nonce) as session:
            report['normalized'] = run_contract(session.process,session.gateway,session.admin,server,
                session.secret,session.hook_log,report,args.out,args.off_oracle,session.login_path,go_snapshots,
                full_account_models=args.full_account_models,
                original_accounts=reference['raw']['before_accounts'] if reference is not None else None)
        report['upload_events'] = upload_events(session.upload_report)
        wanted = sum(case['response']['status']==200 for case in report['normalized']['calls'].values())
        if args.off_oracle:
            wanted += sum(case['response']['status']==200 for case in report['off_oracle']['calls'].values())
        report['upload'] = verify_upload_events(session.upload_report,args.transport,wanted)
        if reference is not None:
            expected,actual,scope = model_scope(reference['normalized'],report['normalized'],args.model_rows)
            report['model_row_comparison'] = scope
            report['differences'] = compare(expected,actual)
            require(not report['differences'],f'Go/Rust differences: {report["differences"]}')
            if args.off_oracle:
                require(reference.get('off_oracle')==report['off_oracle'],'off-account pin behavior differs')
        report['passed'] = True
        (args.out/'normal.json').write_text(json.dumps(report['normalized'],ensure_ascii=False,indent=2)+'\n')
    except Exception as error:
        report['error'] = f'{type(error).__name__}: {error}'.replace(secret,'[fixture key]').replace(nonce,'[fixture cookie]')
        raise
    finally:
        (args.out/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(f'{args.mode}: installed, refreshed, and pinned {PROVIDER} with real vendor observations')


if __name__ == '__main__':
    main()
