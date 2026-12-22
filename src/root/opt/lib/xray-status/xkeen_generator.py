#!/opt/bin/python3
import argparse, json, re, sys
from pathlib import Path
from urllib.parse import urlsplit, unquote_plus

BALANCER_TAG = "vless-auto-all"
SLOW_KEYWORDS = ["new york", "india", "turkey", "kazakhstan", "japan", "israel"]
BOOST_KEYWORDS = ["germany.0005"]
ANTI_WHITELIST_KEYWORDS = ["anti", "анти", "white", "бел"]


def decode_component(v):
    return unquote_plus(v or "")


def parse_qs_first(q):
    out = {}
    if not q:
        return out
    for part in q.lstrip('?').split('&'):
        if not part:
            continue
        k, sep, v = part.partition('=')
        k = decode_component(k)
        if k not in out:
            out[k] = decode_component(v if sep else "")
    return out


def qget(q, key, default=""):
    return str(q.get(key, default))


def decode_name(fragment):
    name = decode_component((fragment or "").lstrip('#'))
    return name.strip() or "vless"


def slugify(value, max_len=42):
    v = value.lower()
    v = v.replace('анти', 'anti').replace('белые', 'whitelist').replace('белых', 'whitelist')
    v = v.replace('списки', '').replace('списков', '')
    v = re.sub(r'[^0-9a-z]+', '-', v)
    v = re.sub(r'-+', '-', v).strip('-') or 'node'
    v = v[:max_len].strip('-') or 'node'
    return v


def unique_tag(index, name, uid, used):
    slug = slugify(name)
    suffix = uid[-4:] if len(uid) > 4 else uid
    if suffix and (slug == suffix or slug.endswith('-' + suffix)):
        base = f"vless-{index:02d}-{slug}"
    else:
        base = f"vless-{index:02d}-{slug}-{suffix}"
    tag = base
    n = 2
    while tag in used:
        tag = f"{base}-{n}"
        n += 1
    used.add(tag)
    return tag


def parse_alpn(v):
    return [x.strip() for x in (v or '').split(',') if x.strip()]


def node_cost(meta):
    name = str(meta['name']).lower()
    if any(k in name for k in BOOST_KEYWORDS):
        return 0.8
    if any(k in name for k in SLOW_KEYWORDS):
        return 4.0
    if any(k in name for k in ANTI_WHITELIST_KEYWORDS):
        return 1.0
    return 1.0


def parse_vless(line, index, used):
    line = line.strip()
    if not line or line.startswith('#'):
        raise ValueError('empty/comment line')
    if not line.startswith('vless://'):
        raise ValueError('not a vless link: ' + line[:40])

    u = urlsplit(line)
    uid = decode_component(u.username or '')
    address = u.hostname or ''
    port = u.port or 443
    query = parse_qs_first(u.query)
    name = decode_name(u.fragment)
    tag = unique_tag(index, name, uid, used)

    if not uid:
        raise ValueError(f'missing UUID/user id in {name}')
    if not address:
        raise ValueError(f'missing server address in {name}')

    security = qget(query, 'security', 'none') or 'none'
    network = (qget(query, 'type', 'tcp') or 'tcp').lower()
    if network == 'raw':
        network = 'tcp'
    encryption = qget(query, 'encryption', 'none') or 'none'
    flow = qget(query, 'flow', '')

    # Xray 26.12+ removed the legacy VLESS outbound settings.vnext/users shape.
    # VLESS outbound settings are now flat: address/port/id/encryption/flow/level.
    settings = {
        'address': address,
        'port': int(port),
        'id': uid,
        'encryption': encryption,
        'level': 8,
    }
    if flow:
        settings['flow'] = flow

    # `network` is still accepted by current Xray as an alias of `method`.
    # Keep it for compatibility with the user's existing XKeen configs.
    stream = {'network': network, 'security': security}
    if security == 'tls':
        tls = {
            'serverName': qget(query, 'sni', ''),
            'allowInsecure': False,
            'show': False,
            'fingerprint': qget(query, 'fp', 'random'),
        }
        alpn = parse_alpn(qget(query, 'alpn', ''))
        if alpn:
            tls['alpn'] = alpn
        stream['tlsSettings'] = tls
    elif security == 'reality':
        stream['realitySettings'] = {
            'show': False,
            'serverName': qget(query, 'sni', ''),
            'fingerprint': qget(query, 'fp', 'random'),
            'publicKey': qget(query, 'pbk', ''),
            'shortId': qget(query, 'sid', ''),
            'spiderX': qget(query, 'spx', ''),
        }

    if network == 'xhttp':
        xhttp = {
            'mode': qget(query, 'mode', 'auto'),
            'path': qget(query, 'path', '/'),
        }
        host = qget(query, 'host', '')
        if host:
            xhttp['host'] = host
        # XHTTP share links may carry advanced options as URL-encoded JSON in `extra`.
        extra_raw = qget(query, 'extra', '')
        if extra_raw:
            try:
                extra = json.loads(extra_raw)
                if isinstance(extra, dict):
                    xhttp['extra'] = extra
            except Exception:
                pass
        stream['xhttpSettings'] = xhttp
    elif network == 'tcp':
        stream['tcpSettings'] = {'header': {'type': 'none'}}
    elif network == 'grpc':
        mode = qget(query, 'mode', 'gun')
        grpc = {'serviceName': qget(query, 'serviceName', ''), 'multiMode': mode == 'multi'}
        authority = qget(query, 'authority', '')
        if authority:
            grpc['authority'] = authority
        stream['grpcSettings'] = grpc
    elif network in ('ws', 'websocket'):
        # Xray accepts both aliases; normalize to ws for compatibility with older configs.
        stream['network'] = 'ws'
        ws = {'path': qget(query, 'path', '/') or '/'}
        host = qget(query, 'host', '')
        if host:
            ws['host'] = host
        stream['wsSettings'] = ws
    elif network == 'httpupgrade':
        hu = {'path': qget(query, 'path', '/') or '/'}
        host = qget(query, 'host', '')
        if host:
            hu['host'] = host
        stream['httpupgradeSettings'] = hu

    outbound = {
        'tag': tag,
        'protocol': 'vless',
        'settings': settings,
        'streamSettings': stream,
    }
    meta = {'name': name, 'tag': tag, 'network': network, 'security': security, 'address': address}
    return {'outbound': outbound, 'meta': meta}


def read_links(text):
    return [m.group(0).strip() for m in re.finditer(r'vless://\S+', text)]


def build_outbounds(parsed):
    arr = [x['outbound'] for x in parsed]
    arr += [
        {'tag': 'direct', 'protocol': 'freedom'},
        {'tag': 'block', 'protocol': 'blackhole', 'settings': {'response': {'type': 'http'}}},
    ]
    return {'outbounds': arr}


def build_rules(b):
    r = []
    r.append({'network': 'udp', 'port': '443', 'outboundTag': 'block', 'type': 'field'})
    r.append({'inboundTag': ['redirect','tproxy'], 'outboundTag':'block', 'type':'field', 'network':'udp', 'port':'135,137,138,139'})
    r.append({'inboundTag':['redirect','tproxy'], 'outboundTag':'block', 'type':'field', 'domain':['analytics.yandex','appcenter.ms','app-measurement.com','firebase.io','crashlytics.com']})
    r.append({'inboundTag':['redirect','tproxy'], 'outboundTag':'direct', 'type':'field', 'domain':['domain:vk.com','domain:vk.ru','domain:userapi.com','domain:vk-cdn.net','domain:vkuseraudio.net','domain:vkuserlive.net','domain:vkvideo.ru','domain:mail.ru','domain:mycdn.me']})
    r.append({'inboundTag':['redirect','tproxy'], 'balancerTag':b, 'type':'field', 'ip':['ext:geoip_v2fly.dat:google','ext:geoip_v2fly.dat:twitter']})
    r.append({'inboundTag':['redirect','tproxy'], 'balancerTag':b, 'type':'field', 'network':'tcp,udp', 'port':'80,443,596-599,1400,5222', 'ip':['91.108.4.0/22','91.108.8.0/22','91.108.12.0/22','91.108.16.0/22','91.108.20.0/22','91.108.56.0/22','91.108.58.0/23','95.161.64.0/20','149.154.160.0/20','149.154.162.0/23','149.154.164.0/23','149.154.166.0/23','149.154.168.0/22','149.154.172.0/22','185.76.151.0/24','104.20.26.0/24','172.66.170.0/24','188.166.3.0/24','91.105.192.0/23','ext:geoip_v2fly.dat:telegram']})
    r.append({'inboundTag':['redirect','tproxy'], 'balancerTag':b, 'type':'field', 'domain':['ext:geosite_v2fly.dat:openai','ext:geosite_v2fly.dat:speedtest','ext:geosite_v2fly.dat:discord','ext:geosite_v2fly.dat:twitter','ext:geosite_v2fly.dat:youtube','ext:geosite_v2fly.dat:facebook','ext:geosite_v2fly.dat:instagram','ext:geosite_v2fly.dat:tiktok','ext:geosite_v2fly.dat:netflix','ext:geosite_v2fly.dat:tidal','ext:geosite_v2fly.dat:intel','ext:geosite_v2fly.dat:whatsapp','ext:geosite_v2fly.dat:spotify','ext:geosite_v2fly.dat:autodesk','ext:geosite_v2fly.dat:google-gemini','ext:geosite_v2fly.dat:google-deepmind','ext:geosite_v2fly.dat:soundcloud','ext:geosite_v2fly.dat:linkedin','ext:geosite_v2fly.dat:notion','ext:geosite_v2fly.dat:playstation','ext:geosite_v2fly.dat:github','status.rockblack.pro','rockblack.pro','rockblack.su','domain:grok.com','manus.im','cloudflare-ech.com','rutracker.org','rutracker.net','static.rutracker.cc','lostfilm.tv','themoviedb.org','image.tmdb.org','4pda.to','grok.com','ext:geosite_v2fly.dat:roblox','roblox.com','robloxengine.com','rbxcdn.com','robloxcdn.com','rbxgame.com','rbxtrk.com','robloxlabs.com','rbxes.com','firebase-settings.crashlytics.com','firebaseinstallations.googleapis.com','kp-pro.cloud','firebaseremoteconfigrealtime.googleapis.com','firebaseremoteconfig.googleapis.com','cdn32.lol','kino.pub','domain:viber.com','domain:viber.me','domain:viber.co','domain:vbcdn.com','domain:vbcdn.net','s-bid.rmp.rakuten.com','es.amplreq.com','venetia.iad.appboy.com','acr.amplreq.com','content.cdn.viber.com','app.adjust.com','app.adjust.io','googleads.g.doubleclick.net','media.cdn.viber.com','domain:claude.ai','domain:anthropic.com']})
    r.append({'inboundTag':['redirect','tproxy'], 'balancerTag':b, 'type':'field', 'network':'tcp', 'port':'10000,11005,9339,9443,2233,543,25565'})
    r.append({'inboundTag':['redirect','tproxy'], 'balancerTag':b, 'type':'field', 'network':'tcp,udp', 'port':'20000-28000'})
    r.append({'type':'field', 'inboundTag':['redirect','tproxy'], 'balancerTag':b, 'ip':['ext:geoip_zkeenip.dat:akamai','ext:geoip_zkeenip.dat:amazon']})
    r.append({'inboundTag':['redirect','tproxy'], 'balancerTag':b, 'type':'field', 'network':'udp', 'port':'19200-19400,50000-50030'})
    r.append({'type':'field', 'inboundTag':['redirect','tproxy'], 'balancerTag':b, 'ip':['ext:zkeenip.dat:discord','ext:zkeenip.dat:cloudflare','ext:zkeenip.dat:google']})
    r.append({'inboundTag':['redirect','tproxy'], 'balancerTag':b, 'type':'field', 'network':'tcp,udp', 'port':'49152-65535', 'ip':['103.140.28.0/23','128.116.0.0/17','141.193.3.0/24','205.201.62.0/24']})
    r.append({'inboundTag':['redirect','tproxy'], 'balancerTag':b, 'type':'field', 'network':'tcp,udp', 'port':'443,3478,46420', 'ip':['31.13.24.0/21','31.13.64.0/18','45.64.40.0/22','57.141.0.0/20','57.141.16.0/21','57.144.0.0/14','66.220.144.0/20','69.63.176.0/20','69.171.224.0/19','74.119.76.0/22','102.132.96.0/20','103.4.96.0/22','129.134.0.0/17','157.240.0.0/17','157.240.192.0/18','163.70.128.0/17','163.77.132.0/23','163.77.136.0/23','173.252.64.0/19','173.252.96.0/19','179.60.192.0/22','185.60.216.0/22','185.89.216.0/22','204.15.20.0/22']})
    r.append({'type':'field', 'inboundTag':['redirect','tproxy'], 'outboundTag':'direct', 'protocol':['bittorrent']})
    r.append({'inboundTag':['redirect','tproxy'], 'outboundTag':'direct', 'type':'field', 'domain':['wink.ru','ngenix.net']})
    r.append({'inboundTag':['redirect','tproxy'], 'outboundTag':'direct', 'type':'field'})
    return r


def build_routing(parsed, strategy):
    tags = [x['meta']['tag'] for x in parsed]
    if strategy == 'leastLoad':
        strat = {'type':'leastLoad', 'settings': {'expected':6, 'maxRTT':'5s', 'baselines':['1s'], 'costs':[{'regexp':False,'match':x['meta']['tag'],'value':node_cost(x['meta'])} for x in parsed]}}
    else:
        strat = {'type': strategy}
    return {'routing': {'domainStrategy':'IPIfNonMatch', 'balancers':[{'tag':BALANCER_TAG,'selector':tags,'strategy':strat}], 'rules':build_rules(BALANCER_TAG)}}


def build_observatory(parsed, strategy):
    if strategy != 'leastLoad':
        return {}
    return {'observatory': {'subjectSelector':[x['meta']['tag'] for x in parsed], 'probeUrl':'https://www.google.com/generate_204', 'probeInterval':'90s', 'enableConcurrency':True}}


def write_json(path, obj):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def generate_text(text, outdir, strategy='leastLoad'):
    if strategy not in {'leastLoad','random','roundRobin'}:
        raise ValueError('Unsupported strategy')
    links = read_links(text)
    if not links:
        raise ValueError('No vless:// links found in subscription')
    parsed, warnings, used = [], [], set()
    for idx, link in enumerate(links, 1):
        try:
            parsed.append(parse_vless(link, idx, used))
        except Exception as e:
            warnings.append(f'#{idx}: {e}')
    if not parsed:
        raise ValueError('No valid VLESS links parsed')
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    write_json(outdir/'04_outbounds.json', build_outbounds(parsed))
    write_json(outdir/'05_routing.json', build_routing(parsed, strategy))
    write_json(outdir/'07_observatory.json', build_observatory(parsed, strategy))
    summary = {
        'parsed_nodes': len(parsed),
        'strategy': strategy,
        'balancerTag': BALANCER_TAG,
        'generated_files':['04_outbounds.json','05_routing.json','07_observatory.json'],
        'tags':[x['meta']['tag'] for x in parsed],
        'costs':{x['meta']['tag']:node_cost(x['meta']) for x in parsed},
        'warnings':warnings,
    }
    write_json(outdir/'generation_summary.json', summary)
    return summary


def main():
    p = argparse.ArgumentParser()
    p.add_argument('subscription')
    p.add_argument('--outdir', default='xkeen_generated')
    p.add_argument('--strategy', choices=['leastLoad','random','roundRobin'], default='leastLoad')
    a = p.parse_args()
    try:
        text = Path(a.subscription).read_text(encoding='utf-8-sig')
        s = generate_text(text, a.outdir, a.strategy)
        print(json.dumps(s, ensure_ascii=False))
    except Exception as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return 1
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
