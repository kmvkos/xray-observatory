#!/opt/bin/python3
"""Control Center, no new login: existing token protects management operations."""
import base64
import collections
import contextlib
import datetime
import fcntl
import hmac
import ipaddress
import json
import math
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
import admin_backend as core
from xray_json import load as load_xray_json

STATE = core.BASE / 'control'
HISTORY = STATE / 'history'
SNAPSHOTS = STATE / 'snapshots'
CONFIG = Path('/opt/etc/xray-status/config.env')
BIN = Path('/opt/bin/xray-observatory-update')
LOGS = {'xray': '/opt/var/log/xray/error.log', 'access': '/opt/var/log/xray/access.log',
        'restart': '/opt/var/log/xray-status-xkeen-restart.log', 'dashboard': '/opt/var/log/lighttpd-xray.log',
        'update': str(STATE / 'update.log')}
os.umask(0o077)

def settings():
    result = {}
    if CONFIG.is_file():
        for line in CONFIG.read_text().splitlines():
            k, sep, v = line.partition('=')
            if sep: result[k] = v.strip("'\"")
    return result

def init():
    for p in (STATE, HISTORY, SNAPSHOTS):
        p.mkdir(parents=True, exist_ok=True, mode=0o700)

@contextlib.contextmanager
def lock(name, blocking=False):
    init()
    path = core.BASE / 'apply.lock' if name == 'apply' else STATE / (name + '.lock')
    with path.open('a') as f:
        try: fcntl.flock(f, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError: raise ValueError('Операция уже выполняется')
        yield

def load(path):
    return load_xray_json(path)

def write(path, value):
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    os.replace(tmp, path)

def tail(path, limit=65536):
    try:
        with Path(path).open('rb') as f:
            f.seek(max(0, f.seek(0, 2)-limit))
            return f.read().decode('utf-8', 'replace')
    except OSError: return ''

def redact(s):
    # Avoid exposing subscription URLs, UUIDs and the current admin token in logs.
    s = re.sub(r'vless://[^\s]+', '[VLESS hidden]', s)
    s = re.sub(r'(?i)\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b', '[UUID hidden]', s)
    try:
        token = core.TOKEN_FILE.read_text().strip()
        if token: s = s.replace(token, '[TOKEN hidden]')
    except OSError: pass
    return s

def observations():
    raw = core.metrics_json(core.get_metrics_port())
    if raw is None: return None
    obs = raw.get('observatory') or {}
    if not isinstance(obs, dict): return {}
    result = {}
    for k, v in obs.items():
        if isinstance(v, dict):
            tag = str(v.get('outbound_tag') or k)
            delay = v.get('delay')
            result[tag] = {'alive': bool(v.get('alive')), 'delay': delay if isinstance(delay,(int,float)) and math.isfinite(delay) and delay >= 0 else None}
    return result

def system():
    def read(p):
        try: return Path(p).read_text().strip()
        except OSError: return ''
    def cpu():
        try:
            a = list(map(int, read('/proc/stat').splitlines()[0].split()[1:9]))
            return sum(a), sum(a[3:5])
        except (ValueError, IndexError): return 0,0
    a,b = cpu(); time.sleep(.15); c,d = cpu()
    mem = {}
    for line in read('/proc/meminfo').splitlines():
        m = re.match(r'(\w+):\s+(\d+)', line)
        if m: mem[m[1]] = int(m[2])*1024
    total=mem.get('MemTotal',0); available=mem.get('MemAvailable',mem.get('MemFree',0)+mem.get('Buffers',0)+mem.get('Cached',0))
    thermal=[]
    for p in sorted(Path('/sys/class/thermal').glob('thermal_zone*')):
        try:
            n=float(read(p/'temp')); thermal.append({'name':read(p/'type') or p.name,'celsius':n/1000 if abs(n)>200 else n})
        except ValueError: pass
    interfaces=[]
    for line in read('/proc/net/dev').splitlines()[2:]:
        name, sep, rest=line.partition(':')
        if sep:
            v=rest.split()
            if len(v)>=16: interfaces.append({'name':name.strip(),'rx':int(v[0]),'tx':int(v[8])})
    disk=shutil.disk_usage('/opt')
    return {'cpu':round(100*(1-(d-b)/(c-a)),1) if c>a else None,'ram_total':total,'ram_used':max(0,total-available),
            'uptime':float(read('/proc/uptime').split()[0] or 0),'temperature':thermal,'interfaces':interfaces,
            'disk_total':disk.total,'disk_free':disk.free,'xray':bool(core.get_xray_pids())}

def collect():
    init()
    now=int(time.time())
    obs=observations()
    with lock('history'):
        day=datetime.datetime.fromtimestamp(now,datetime.timezone.utc).strftime('%Y-%m-%d')
        path=HISTORY/(day+'.jsonl')
        with path.open('a') as f:
            f.write(json.dumps({'t':now,'obs':obs},separators=(',',':'))+'\n')
        # limit storage to seven days and 32 MiB total, preserve most recent files
        size=0
        for p in sorted(HISTORY.glob('*.jsonl'),reverse=True):
            size+=p.stat().st_size
            if now-p.stat().st_mtime>7*86400 or size>32*1024*1024: p.unlink()

def history(hours, tag):
    init()
    cutoff=time.time()-hours*3600
    counts=collections.defaultdict(lambda:[0,0,0,0])
    points=[]
    for p in sorted(HISTORY.glob('*.jsonl')):
        if p.stat().st_mtime<cutoff: continue
        with p.open() as stream:
          for line in stream:
            try: r=json.loads(line)
            except ValueError: continue
            if r['t']<cutoff or r['obs'] is None: continue
            for k,v in r['obs'].items():
                c=counts[k];c[0]+=1;c[1]+=int(v['alive'])
                if v['alive'] and v['delay'] is not None: c[2]+=v['delay']; c[3]+=1
            if tag in r['obs']:
                v=r['obs'][tag];points.append([r['t'],v['delay'] if v['alive'] else None,int(v['alive'])])
    stride=max(1,math.ceil(len(points)/720))
    return {'nodes':[{'tag':k,'samples':v[0],'uptime':round(100*v[1]/v[0],2),'avg':round(v[2]/v[3],1) if v[3] else None} for k,v in sorted(counts.items())],
            'points':points[::stride]}

def flow_data(seconds=60):
    opts=settings()
    p=Path(opts.get('ACCESS_LOG',LOGS['access']))
    now=time.time()
    rows=[]
    latest=None
    parsed=0
    # Match the access.log format used by the classic dashboard, including IPv6.
    pattern=re.compile(r'^(\d{4}[-/]\d\d[-/]\d\d)[ T](\d\d:\d\d:\d\d(?:\.\d+)?)(?:Z)?\s+from\s+(\S+)\s+accepted\s+(\S+)\s+\[([^\]]+)\]')
    readable=True
    limited=False
    try:
        with p.open('rb') as f:
            size=f.seek(0,2); limited=size>2*1024*1024
            f.seek(max(0,size-2*1024*1024))
            if limited: f.readline()
            lines=f.read().decode('utf-8','replace').splitlines()
    except OSError:
        readable=False; lines=[]
    for line in lines:
        m=pattern.match(line)
        if not m: continue
        try:
            dt=datetime.datetime.fromisoformat(m[1].replace('/','-')+'T'+m[2])
            # Xray access timestamps were interpreted as UTC by v8.
            if opts.get('ACCESS_LOG_TZ','UTC').upper()!='LOCAL':
                dt=dt.replace(tzinfo=datetime.timezone.utc)
            t=dt.timestamp()
            source=re.sub(r'^(tcp|udp):','',m[3])
            ip,port=source.rsplit(':',1)
            ip=str(ipaddress.ip_address(ip.strip('[]')))
            protocol,sep,dest=m[4].partition(':')
            tag=re.split(r'\s+(?:->|>>)\s+',m[5])[-1].strip()
        except (ValueError,OverflowError): continue
        parsed+=1; latest=max(t,latest or t)
        if not -5<=now-t<=seconds: continue
        rows.append({'date':m[1], 'time':m[2], 'timestamp':t,'source_ip':ip,'source_port':port,'protocol':protocol if sep else '', 'destination':dest if sep else protocol,'outbound':tag})
    clients=collections.defaultdict(lambda:{'flows':0,'tunnels':set(),'last':0})
    counts=collections.defaultdict(lambda:{'flows':0,'ips':set()})
    for f in rows:
        r=clients[f['source_ip']];r['flows']+=1;r['tunnels'].add(f['outbound']);r['last']=max(r['last'],f['timestamp'])
        c=counts[f['outbound']];c['flows']+=1;c['ips'].add(f['source_ip'])
    return {'clients':[{'ip':k,**v,'tunnels':sorted(v['tunnels'])} for k,v in sorted(clients.items())],
            'counts':{k:{'flows':v['flows'],'active_ips':len(v['ips'])} for k,v in counts.items()},
            'flows':rows[-2000:], 'readable':readable,'parsed':parsed,'latest':latest,'limited':limited,'seconds':seconds,'truncated':len(rows)>2000}

def clients():
    return flow_data()['clients']

def metrics_data():
    raw=core.metrics_json(core.get_metrics_port())
    result={'observatory':(raw or {}).get('observatory') or {},'costs':[],'warnings':[]}
    if raw is None: result['error']='Xray Metrics недоступен'
    try:
        route=Path(settings().get('ROUTING',str(core.CONFIG_DIR/'05_routing.json')))
        for bal in load(route).get('routing',{}).get('balancers',[]):
            if bal.get('strategy',{}).get('type')=='leastLoad':
                result['costs'].extend(bal['strategy'].get('settings',{}).get('costs',[]))
    except (OSError,ValueError) as e:
        result['warnings'].append(str(e))
    return result

def config_files():
    return {p.name:load(p) for p in sorted(core.CONFIG_DIR.glob('*.json')) if p.is_file()}

def saved_snapshot():
    init()
    name=time.strftime('%Y%m%d-%H%M%S')+'-'+os.urandom(4).hex()
    dst=SNAPSHOTS/name
    dst.mkdir(mode=0o700)
    for p in core.CONFIG_DIR.glob('*.json'):
        if p.is_file(): shutil.copy2(p,dst/p.name)
    # bound the number of manual/transaction backups without touching v8 backups
    for p in sorted(SNAPSHOTS.iterdir(),reverse=True)[20:]:
        if p.is_dir(): shutil.rmtree(p)
    return name

def snapshot_path(name):
    if not isinstance(name,str) or not re.fullmatch(r'\d{8}-\d{6}-[a-f0-9]{8}',name): raise ValueError('Некорректный backup')
    p=SNAPSHOTS/name
    if not p.is_dir(): raise ValueError('Backup не найден')
    return p

def commit_configs(changes, full=False, already_locked=False):
    """Test a complete staged config, then commit with backup and verified restart."""
    if not isinstance(changes,dict) or not changes: raise ValueError("Пустая конфигурация")
    with (contextlib.nullcontext() if already_locked else lock('apply')):
        with tempfile.TemporaryDirectory(dir=STATE) as folder:
            stage=Path(folder)
            for p in core.CONFIG_DIR.glob('*.json'):
                if not full: shutil.copy2(p,stage/p.name)
            for name,data in changes.items():
                if not re.fullmatch(r'[A-Za-z0-9_.-]+\.json',name) or not isinstance(data,dict): raise ValueError('Некорректный JSON')
                write(stage/name,data)
            ok,out=core.xray_test(stage)
            if not ok: raise ValueError('Xray test: '+redact(out))
            name=saved_snapshot()
            backup=snapshot_path(name)
            old_running=bool(core.get_xray_pids())
            def restore():
                for p in core.CONFIG_DIR.glob('*.json'):
                    if not (backup/p.name).exists(): p.unlink()
                for p in backup.glob('*.json'):
                    tmp=core.CONFIG_DIR/(p.name+'.restore')
                    shutil.copy2(p,tmp);os.replace(tmp,core.CONFIG_DIR/p.name)
            try:
                if full:
                    for p in core.CONFIG_DIR.glob('*.json'):
                        if not (stage/p.name).exists(): p.unlink()
                for p in stage.glob('*.json'):
                    if full or p.name in changes: write(core.CONFIG_DIR/p.name,load(p))
                ok,out=core.xray_test(core.CONFIG_DIR)
                if not ok: raise RuntimeError(redact(out))
                if old_running:
                    ok,out=core.restart_xkeen_verified(wait_seconds=200)
                    if not ok: raise RuntimeError(redact(out))
                return {'backup':name,'restarted':old_running}
            except Exception as e:
                restore()
                rollback=core.restart_xkeen_verified(wait_seconds=180)[0] if old_running else True
                raise RuntimeError(f'Rollback {name}: {rollback}; {e}') from e

def tunnel_info():
    docs={};warnings=[]
    for p in sorted(core.CONFIG_DIR.glob('*.json')):
        try:
            doc=load(p)
            if not isinstance(doc,dict): raise ValueError('Ожидается объект JSON')
            docs[p.name]=doc
        except (OSError,ValueError) as e: warnings.append(f'{p.name}: {e}')
    out=[]
    for doc in docs.values():
        for v in doc.get('outbounds',[]):
            if v.get('protocol') not in ('vless','vmess','trojan','shadowsocks','socks','http','wireguard'): continue
            opts=v.get('settings') or {}; servers=opts.get('vnext') or opts.get('servers') or []
            address=opts.get('address') or (servers[0].get('address') if servers else None)
            if v.get('tag'): out.append({'tag':v['tag'],'protocol':v['protocol'],'server':address})
    routing=docs.get('05_routing.json',{}).get('routing',{})
    return {'outbounds':out,'balancers':routing.get('balancers',[]),'warnings':warnings}

def tunnel_change(data):
    with lock('apply'):
        return tunnel_change_locked(data)

def tunnel_change_locked(data):
    cfg=load(core.CONFIG_DIR/'05_routing.json')
    info=tunnel_info()
    if info['warnings']: raise ValueError('Исправьте ошибки конфигов перед изменением балансировки')
    tags={v['tag'] for v in info['outbounds'] if v['protocol']=='vless'}
    tag=data.get('tag')
    if tag not in tags: raise ValueError('Туннель не найден')
    bal=next((x for x in cfg['routing']['balancers'] if x.get('tag')==data.get('balancer')),None)
    if not bal: raise ValueError('Балансировщик не найден')
    selector=bal.get('selector',[])
    if not selector or any(x not in tags for x in selector) or any(t!=x and t.startswith(x) for x in tags for x in selector):
        raise ValueError('Управление доступно только для точных VLESS selector без пересечений')
    if 'enabled' in data:
        if data['enabled'] and tag not in selector: selector.append(tag)
        if not data['enabled'] and tag in selector: selector.remove(tag)
        if not selector: raise ValueError('Нельзя отключить последний туннель')
    if 'cost' in data:
        cost=float(data['cost'])
        if not math.isfinite(cost) or not 0<=cost<=100000: raise ValueError('Cost вне диапазона')
        if bal.get('strategy',{}).get('type')!='leastLoad': raise ValueError('Cost доступен только для leastLoad')
        costs=bal['strategy'].setdefault('settings',{}).setdefault('costs',[])
        costs[:]=[c for c in costs if c.get('regexp') or c.get('match')!=tag]
        costs.insert(0,{'regexp':False,'match':tag,'value':cost})
    return commit_configs({'05_routing.json':cfg},already_locked=True)

def job_status():
    state=STATE/'update.status'
    return {'status':state.read_text().strip() if state.exists() else 'idle','log':redact(tail(LOGS['update'],20000))}

def update_worker():
    init()
    with lock('update-job',blocking=True):
        (STATE/'update.status').write_text('running')
        try:
            with Path(LOGS['update']).open('w') as f:
                p=subprocess.run([str(BIN)],stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT,timeout=900)
            (STATE/'update.status').write_text('ok' if p.returncode==0 else 'failed')
        except Exception:
            (STATE/'update.status').write_text('failed')

def start_update():
    if not BIN.is_file(): raise ValueError('Updater не установлен')
    with lock('update-job'):
        if job_status()['status']=='starting': raise ValueError('Обновление запускается')
        (STATE/'update.status').write_text('starting')
        subprocess.Popen([sys.executable,__file__,'update-worker'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True,close_fds=True)
    return job_status()

def subscription(data):
    # Saved local list, never served as static file. Fetch/auto-apply intentionally not implicit.
    path=STATE/'subscription.txt'
    if 'text' in data:
        s=data['text']
        if not isinstance(s,str) or len(s)>400000 or 'vless://' not in s: raise ValueError('Требуется список VLESS')
        tmp=path.with_suffix('.tmp');tmp.write_text(s);os.replace(tmp,path)
    return {'text':path.read_text() if path.exists() else ''}

def stats():
    # Only use a locally configured Stats API; no reset, no extra listener created.
    addr=settings().get('STATS_API','')
    if not re.fullmatch(r'127\.0\.0\.1:[0-9]{1,5}',addr): return {'available':False,'reason':'STATS_API не настроен'}
    rc,out=core.run([str(core.XRAY),'api','statsquery','--server='+addr],timeout=5)
    if rc: return {'available':False,'reason':'Stats API недоступен'}
    try: data=json.loads(out)
    except ValueError: return {'available':False,'reason':'Ответ Stats API не JSON'}
    return {'available':True,'counters':data.get('stat',[])}

def speedtest(tag):
    outbound=next((x for doc in config_files().values() for x in doc.get('outbounds',[]) if x.get('tag')==tag and x.get('protocol')=='vless'),None)
    if not outbound: raise ValueError('Туннель не найден')
    with lock('speedtest'), tempfile.TemporaryDirectory(dir=STATE) as folder:
        # Temporary standalone Xray, no modifications to production configuration.
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            port=sock.getsockname()[1]
        cfg=Path(folder)/'probe.json'
        write(cfg,{'log':{'loglevel':'error'},'inbounds':[{'listen':'127.0.0.1','port':port,'protocol':'socks','settings':{'auth':'noauth','udp':False}}],
                   'outbounds':[outbound]})
        env=os.environ.copy();env['XRAY_LOCATION_ASSET']='/opt/etc/xray/dat'
        proc=subprocess.Popen([str(core.XRAY),'run','-c',str(cfg)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=env)
        try:
            for _ in range(30):
                if proc.poll() is not None: raise ValueError('Тестовый Xray не запустился')
                try:
                    with socket.create_connection(('127.0.0.1',port),timeout=.2): break
                except OSError: time.sleep(.1)
            else: raise ValueError('Тестовый SOCKS не запустился')
            rc,out=core.run(['/opt/bin/curl','-fsS','--max-time','25','--socks5-hostname',f'127.0.0.1:{port}',
                             '-o','/dev/null','-w','%{size_download} %{time_total} %{speed_download}',
                             'https://speed.cloudflare.com/__down?bytes=1048576'],timeout=30)
            if rc: raise ValueError('Тест не удался: '+redact(out))
            n,seconds,rate=map(float,out.split())
            return {'bytes':int(n),'seconds':round(seconds,2),'mbps':round(rate*8/1e6,2)}
        finally:
            proc.terminate()
            try: proc.wait(timeout=3)
            except subprocess.TimeoutExpired: proc.kill();proc.wait()

def fetch_subscription(url):
    from urllib.parse import urlsplit
    if not isinstance(url,str) or len(url)>4096: raise ValueError('Некорректный URL')
    u=urlsplit(url)
    if u.scheme!='https' or not u.hostname or u.username or u.password: raise ValueError('Требуется HTTPS URL без userinfo')
    # Never follow redirects into local services. Explicit administrator action only.
    addresses=socket.getaddrinfo(u.hostname,u.port or 443,type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses): raise ValueError('Локальные адреса запрещены')
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs): return None
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    try:
        with opener.open(url,timeout=15) as r: body=r.read(400001)
    except Exception: raise ValueError('Не удалось скачать подписку (HTTPS, без редиректов)')
    if len(body)>400000: raise ValueError('Подписка слишком большая')
    try:
        text=body.decode('utf-8')
        if 'vless://' not in text: text=base64.b64decode(body.strip()+b'===').decode('utf-8')
    except Exception: raise ValueError('Подписка не в формате VLESS')
    if 'vless://' not in text: raise ValueError('VLESS-ссылок нет')
    return {'text':text}

def subscription_schedule(data=None):
    path=STATE/'subscription-schedule.json'
    if data is not None and 'url' in data:
        hours=int(data.get('hours',0))
        url=data['url']
        if hours not in (0,1,6,12,24): raise ValueError('Интервал 0/1/6/12/24 ч')
        if hours and (not isinstance(url,str) or not url.startswith('https://')): raise ValueError('Требуется HTTPS')
        with lock('subscription-refresh'):
            write(path,{'url':url if hours else '', 'hours':hours,'last':0,'status':'waiting' if hours else 'disabled'})
    return load(path) if path.exists() else {'url':'','hours':0,'last':0,'status':'disabled'}

def refresh_subscription():
    with lock('subscription-refresh'):
        cfg=subscription_schedule()
        if not cfg['hours'] or time.time()-cfg['last']<cfg['hours']*3600: return
        cfg['last']=int(time.time())
        try:
            body=fetch_subscription(cfg['url'])['text']
            p=STATE/'subscription-preview.txt'
            tmp=p.with_suffix('.tmp');tmp.write_text(body);os.replace(tmp,p)
            cfg['status']='ready'
        except Exception as e: cfg['status']=redact(str(e))
        write(STATE/'subscription-schedule.json',cfg)

def geo(tag):
    node=next((x for x in tunnel_info()['outbounds'] if x['tag']==tag),None)
    if not node or not node.get('server'): raise ValueError('Адрес сервера не найден')
    server=node['server']
    try:
        ip=socket.getaddrinfo(server,None)[0][4][0]
    except OSError:
        return {'available':False,'server':server,'ip':None,'text':'DNS: адрес сервера не удалось разрешить'}
    exe=shutil.which('geoiplookup6' if ':' in ip else 'geoiplookup')
    if not exe:
        return {'available':False,'server':server,'ip':ip,'text':'Страна неизвестна: локальная база GeoIP не установлена. Никаких внешних запросов не выполнялось.'}
    rc,out=core.run([exe,ip],timeout=5)
    return {'available':rc==0,'server':server,'ip':ip,'text':out.strip() or 'Страна неизвестна'}

def dispatch(data):
    action=data.get('action')
    if action=='system': return system()
    if action=='history': return history(min(168,max(1,int(data.get('hours',24)))),str(data.get('tag','')))
    if action=='clients': return clients()
    if action=='flows': return flow_data(min(3600,max(60,int(data.get('seconds',60)))))
    if action=='metrics': return metrics_data()
    if action=='tunnels': return tunnel_info()
    if action=='stats': return stats()
    # Existing token, no new account/login. Sensitive reads also restricted.
    core.require_post_and_token()
    if action=='logs':
        name=data.get('name')
        if name not in LOGS: raise ValueError('Неизвестный журнал')
        return {'text':redact(tail(LOGS[name]))}
    if action=='routing': return load(core.CONFIG_DIR/'05_routing.json')
    if action=='save-routing': return commit_configs({'05_routing.json':data['config']})
    if action=='tunnel-change': return tunnel_change(data)
    if action=='backups': return sorted([p.name for p in SNAPSHOTS.iterdir() if p.is_dir()],reverse=True)
    if action=='backup':
        with lock('apply'): return {'backup':saved_snapshot()}
    if action=='restore':
        p=snapshot_path(data.get('name'))
        return commit_configs({f.name:load(f) for f in p.glob('*.json')},full=True)
    if action=='subscription': return subscription(data)
    if action=='fetch-subscription': return fetch_subscription(data.get('url'))
    if action=='speedtest': return speedtest(data.get('tag'))
    if action=='geo': return geo(data.get('tag'))
    if action=='subscription-schedule': return subscription_schedule(data)
    if action=='subscription-preview':
        p=STATE/'subscription-preview.txt'
        return {'text':p.read_text() if p.exists() else ''}
    if action=='export': return config_files()
    if action=='import': return commit_configs(data['config'],full=True)
    if action=='update-status': return job_status()
    if action=='update-check':
        rc,out=core.run([str(BIN),'--check'],timeout=90)
        return {'code':rc,'text':redact(out)}
    if action=='update': return start_update()
    raise ValueError('Неизвестная операция')

def main():
    init()
    if len(sys.argv)>1:
        if sys.argv[1]=='collect':
            with lock('collector'):
                while True:
                    try: collect(); refresh_subscription()
                    except Exception as e: print(e,file=sys.stderr,flush=True)
                    time.sleep(60)
        elif sys.argv[1]=='update-worker': update_worker()
        elif sys.argv[1] in ('metrics-cgi','flows-cgi'):
            print('Content-Type: application/json\nCache-Control: no-store\n')
            print(json.dumps(metrics_data() if sys.argv[1]=='metrics-cgi' else flow_data(3600)['flows'],ensure_ascii=False))
        return
    try:
        if os.environ.get('REQUEST_METHOD')!='POST': core.fail('POST required','405 Method Not Allowed')
        data=core.read_json_body()
        if not isinstance(data,dict): raise ValueError('JSON object required')
        core.reply({'ok':True,'data':dispatch(data)})
    except Exception as e:
        core.fail(redact(str(e)),'400 Bad Request')

if __name__=='__main__': main()
