#!/opt/bin/python3
import fcntl, hmac, json, os, re, shutil, subprocess, sys, time, uuid, urllib.request
from pathlib import Path

BASE = Path('/opt/var/lib/xray-status')
STAGING = BASE / 'staging'
BACKUPS = BASE / 'backups'
TOKEN_FILE = Path('/opt/etc/xray-status/admin.token')
CONFIG_DIR = Path('/opt/etc/xray/configs')
GENERATOR = Path('/opt/lib/xray-status/xkeen_generator.py')
XRAY = Path('/opt/sbin/xray')
XKEEN = Path('/opt/sbin/xkeen')
MANAGED = ('04_outbounds.json','05_routing.json','07_observatory.json')
MAX_BODY = 512 * 1024


def reply(obj, status='200 OK'):
    print(f'Status: {status}')
    print('Content-Type: application/json; charset=utf-8')
    print('Cache-Control: no-store')
    print('X-Content-Type-Options: nosniff')
    print()
    print(json.dumps(obj, ensure_ascii=False))


def fail(msg, status='400 Bad Request', **extra):
    out = {'ok': False, 'error': msg}
    out.update(extra)
    reply(out, status)
    raise SystemExit(0)


def require_post_and_token():
    if os.environ.get('REQUEST_METHOD', '') != 'POST':
        fail('POST required', '405 Method Not Allowed')
    if not TOKEN_FILE.is_file():
        fail('Admin token is not configured', '500 Internal Server Error')
    expected = TOKEN_FILE.read_text(encoding='utf-8').strip()
    supplied = os.environ.get('HTTP_X_XRAY_STATUS_TOKEN', '')
    if not supplied or not hmac.compare_digest(supplied, expected):
        fail('Invalid admin token', '403 Forbidden')


def read_json_body():
    try:
        n = int(os.environ.get('CONTENT_LENGTH') or '0')
    except ValueError:
        fail('Invalid Content-Length')
    if n <= 0 or n > MAX_BODY:
        fail('Request body is empty or too large')
    raw = sys.stdin.buffer.read(n)
    try:
        return json.loads(raw.decode('utf-8'))
    except Exception as e:
        fail(f'Invalid JSON body: {e}')


def run(cmd, timeout=45, env=None):
    if env is None:
        env = os.environ.copy()
    env['PATH'] = '/opt/bin:/opt/sbin:/usr/bin:/usr/sbin:/bin:/sbin'
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                       timeout=timeout, env=env)
    out = re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', p.stdout or '').strip()
    if len(out) > 12000:
        out = out[-12000:]
    return p.returncode, out



def get_xray_pids():
    try:
        rc, out = run(['/opt/bin/pidof', 'xray'], timeout=5)
        if rc != 0 or not out.strip():
            rc, out = run(['pidof', 'xray'], timeout=5)
        return {int(x) for x in out.split() if x.isdigit()}
    except Exception:
        return set()


def get_metrics_port():
    settings = Path('/opt/etc/xray-status/config.env')
    if settings.is_file():
        try:
            txt = settings.read_text(encoding='utf-8', errors='ignore')
            m = re.search(r"^METRICS_PORT=['\"]?([0-9]+)", txt, re.M)
            if m:
                return int(m.group(1))
        except Exception:
            pass
    # Fallback: inspect JSON configs.
    try:
        for cfg in sorted(CONFIG_DIR.glob('*.json')):
            try:
                data = json.loads(cfg.read_text(encoding='utf-8'))
            except Exception:
                continue
            listen = ((data.get('metrics') or {}).get('listen') or '')
            m = re.search(r':([0-9]+)$', listen)
            if m:
                return int(m.group(1))
    except Exception:
        pass
    return 11111


def metrics_json(port):
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/debug/vars', timeout=3) as r:
            if r.status != 200:
                return None
            return json.loads(r.read().decode('utf-8', errors='replace'))
    except Exception:
        return None


def metrics_ready(port):
    return metrics_json(port) is not None


def observatory_snapshot(port, expected_tags=None):
    data = metrics_json(port)
    if data is None:
        return None
    obs = data.get('observatory') or {}
    records = {}
    if isinstance(obs, dict):
        for key, value in obs.items():
            if isinstance(value, dict):
                tag = str(value.get('outbound_tag') or key)
                records[tag] = value
            else:
                records[str(key)] = {'alive': False}
    expected = set(expected_tags or [])
    if expected:
        matched = expected.intersection(records.keys())
        alive = {tag for tag in matched if bool(records.get(tag, {}).get('alive'))}
    else:
        matched = set(records.keys())
        alive = {tag for tag, value in records.items() if bool(value.get('alive'))}
    return {
        'total': len(records),
        'matched': len(matched),
        'alive': len(alive),
        'matched_tags': sorted(matched),
        'alive_tags': sorted(alive),
    }

def tail_file(path, max_chars=8000):
    try:
        txt = Path(path).read_text(encoding='utf-8', errors='replace')
        return txt[-max_chars:]
    except Exception:
        return ''


def restart_xkeen_verified(wait_seconds=200, expected_tags=None, require_observatory=False):
    old_pids = get_xray_pids()
    metrics_port = get_metrics_port()
    log_path = Path('/opt/var/log/xray-status-xkeen-restart.log')
    log_path.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env['PATH'] = '/opt/bin:/opt/sbin:/usr/bin:/usr/sbin:/bin:/sbin'

    with log_path.open('w', encoding='utf-8') as log:
        try:
            proc = subprocess.Popen(
                [str(XKEEN), '-restart'],
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                env=env, cwd='/opt/sbin', start_new_session=True, close_fds=True
            )
        except Exception as e:
            return False, f'Cannot start xkeen -restart: {e}'

    deadline = time.time() + wait_seconds
    saw_xray_down = False
    restarted = False
    new_pids = set()
    last_snapshot = None
    expected_tags = list(expected_tags or [])
    coverage_required = max(1, (len(expected_tags) * 8 + 9) // 10) if expected_tags else 0

    while time.time() < deadline:
        current = get_xray_pids()
        if not current:
            saw_xray_down = True
        if current and (saw_xray_down or current != old_pids):
            restarted = True
            new_pids = current

        if restarted and metrics_ready(metrics_port):
            if not require_observatory:
                return True, (
                    f'Xray restarted successfully. old_pid={sorted(old_pids)} '
                    f'new_pid={sorted(new_pids)} metrics=127.0.0.1:{metrics_port} OK\n'
                    + tail_file(log_path)
                ).strip()

            last_snapshot = observatory_snapshot(metrics_port, expected_tags)
            if last_snapshot is not None:
                if last_snapshot['matched'] >= coverage_required and last_snapshot['alive'] >= 1:
                    return True, (
                        f'Xray restarted successfully. old_pid={sorted(old_pids)} '
                        f'new_pid={sorted(new_pids)} metrics=127.0.0.1:{metrics_port} OK; '
                        f'observatory matched={last_snapshot["matched"]}/{len(expected_tags)} '
                        f'alive={last_snapshot["alive"]}\n' + tail_file(log_path)
                    ).strip()

        rc = proc.poll()
        if rc is not None and rc != 0 and not restarted:
            return False, f'xkeen -restart exited with rc={rc} before Xray restarted\n' + tail_file(log_path)
        time.sleep(2)

    current = get_xray_pids()
    snap_text = f' observatory={last_snapshot}' if last_snapshot is not None else ''
    return False, (
        f'Xray health-check was not confirmed within {wait_seconds}s. '
        f'old_pid={sorted(old_pids)} current_pid={sorted(current)} '
        f'metrics=127.0.0.1:{metrics_port} ready={metrics_ready(metrics_port)}{snap_text}\n'
        + tail_file(log_path)
    ).strip()

def xray_test(confdir):
    if not XRAY.is_file():
        return False, f'Xray binary not found: {XRAY}'
    env = os.environ.copy()
    if Path('/opt/etc/xray/dat').is_dir():
        env.setdefault('XRAY_LOCATION_ASSET', '/opt/etc/xray/dat')
    cmd = [str(XRAY), 'run', '-test', '-confdir', str(confdir)]
    try:
        rc, out = run(cmd, timeout=60, env=env)
    except subprocess.TimeoutExpired:
        return False, '$ ' + ' '.join(cmd) + '\nTIMEOUT'
    return rc == 0, '$ ' + ' '.join(cmd) + '\n' + out


def conflicting_observatory_files(root):
    root = Path(root)
    result = []
    for cfg in sorted(root.glob('*.json')):
        if cfg.name == '07_observatory.json':
            continue
        try:
            data = json.loads(cfg.read_text(encoding='utf-8'))
        except Exception:
            continue
        if isinstance(data, dict) and 'observatory' in data:
            result.append(cfg)
    return result


def remove_conflicting_observatories(root):
    removed = []
    for cfg in conflicting_observatory_files(root):
        removed.append(cfg.name)
        cfg.unlink()
    return removed


def expected_observatory_tags(root):
    cfg = Path(root) / '07_observatory.json'
    try:
        data = json.loads(cfg.read_text(encoding='utf-8'))
        tags = ((data.get('observatory') or {}).get('subjectSelector') or [])
        return [str(x) for x in tags if str(x)]
    except Exception:
        return []

def safe_generation_id(v):
    return bool(re.fullmatch(r'[0-9]{8}-[0-9]{6}-[a-f0-9]{8}', v or ''))


def prune():
    now = time.time()
    for root, age in ((STAGING, 2*86400), (BACKUPS, 30*86400)):
        if not root.exists():
            continue
        for p in root.iterdir():
            try:
                if p.is_dir() and now - p.stat().st_mtime > age:
                    shutil.rmtree(p)
            except Exception:
                pass


def generate():
    require_post_and_token()
    data = read_json_body()
    subscription = data.get('subscription', '')
    strategy = data.get('strategy', 'leastLoad')
    if strategy not in ('leastLoad','random','roundRobin'):
        fail('Unsupported strategy')
    if not isinstance(subscription, str) or 'vless://' not in subscription:
        fail('No vless:// links found')

    STAGING.mkdir(parents=True, exist_ok=True, mode=0o700)
    BACKUPS.mkdir(parents=True, exist_ok=True, mode=0o700)
    prune()
    gid = time.strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:8]
    stage = STAGING / gid
    generated = stage / 'generated'
    staged_config = stage / 'configs'
    stage.mkdir(mode=0o700)
    generated.mkdir(mode=0o700)
    sub = stage / 'subscription.txt'
    sub.write_text(subscription.rstrip() + '\n', encoding='utf-8')
    os.chmod(sub, 0o600)

    try:
        rc, gout = run([sys.executable, str(GENERATOR), str(sub), '--outdir', str(generated), '--strategy', strategy], timeout=60)
    except subprocess.TimeoutExpired:
        fail('Generator timed out')
    if rc != 0:
        fail('Generator failed', generator_output=gout)

    try:
        summary = json.loads((generated/'generation_summary.json').read_text(encoding='utf-8'))
    except Exception as e:
        fail(f'Cannot read generation summary: {e}')

    if not CONFIG_DIR.is_dir():
        fail(f'Xray config directory not found: {CONFIG_DIR}')
    shutil.copytree(CONFIG_DIR, staged_config, symlinks=True)
    conflicts_detected = remove_conflicting_observatories(staged_config)
    for name in MANAGED:
        src = generated / name
        if not src.is_file():
            fail(f'Generator did not create {name}')
        dst = staged_config / name
        if dst.exists() or dst.is_symlink():
            dst.unlink()
        shutil.copy2(src, dst)

    ok, test_output = xray_test(staged_config)
    state = {
        'generation_id': gid,
        'created_at': int(time.time()),
        'strategy': strategy,
        'xray_test_ok': ok,
    }
    (stage/'state.json').write_text(json.dumps(state), encoding='utf-8')
    os.chmod(stage/'state.json', 0o600)

    if not ok:
        reply({'ok': False, 'error': 'Generated configuration failed xray test',
               'generation_id': gid, 'summary': summary, 'xray_test': test_output,
               'conflicting_observatory_files': conflicts_detected})
        return

    reply({'ok': True, 'generation_id': gid, 'summary': summary,
           'xray_test': test_output, 'ready_to_apply': True,
           'conflicting_observatory_files': conflicts_detected})


def restore_backup(backup_dir, manifest):
    for name in MANAGED:
        dst = CONFIG_DIR / name
        if manifest.get(name):
            src = backup_dir / name
            if src.is_file():
                tmp = CONFIG_DIR / (name + '.rollback')
                shutil.copy2(src, tmp)
                os.replace(tmp, dst)
        else:
            try:
                dst.unlink()
            except FileNotFoundError:
                pass

    for name in manifest.get('_conflicting_observatory', []):
        src = backup_dir / 'conflicts' / name
        if src.is_file():
            tmp = CONFIG_DIR / (name + '.rollback')
            shutil.copy2(src, tmp)
            os.replace(tmp, CONFIG_DIR / name)


def archive_disabled_conflicts(backup_dir, conflict_names, stamp):
    if not conflict_names:
        return []
    disabled = CONFIG_DIR.parent / 'disabled'
    disabled.mkdir(parents=True, exist_ok=True)
    archived = []
    for name in conflict_names:
        src = backup_dir / 'conflicts' / name
        if not src.is_file():
            continue
        dst = disabled / name
        if dst.exists():
            dst = disabled / f'{name}.{stamp}.disabled'
        shutil.copy2(src, dst)
        archived.append(str(dst))
    return archived


def apply():
    require_post_and_token()
    BASE.mkdir(parents=True, exist_ok=True)
    with (BASE / "apply.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fail("Another Apply is running", "409 Conflict")
        apply_locked()

def apply_locked():
    require_post_and_token()
    data = read_json_body()
    gid = data.get('generation_id', '')
    if not safe_generation_id(gid):
        fail('Invalid generation_id')
    stage = STAGING / gid
    generated = stage / 'generated'
    state_file = stage / 'state.json'
    if not state_file.is_file():
        fail('Generation not found or expired', '404 Not Found')
    state = json.loads(state_file.read_text(encoding='utf-8'))
    if not state.get('xray_test_ok'):
        fail('This generation did not pass xray test')

    strategy = state.get('strategy', 'leastLoad')
    expected_tags = expected_observatory_tags(generated) if strategy == 'leastLoad' else []
    if strategy == 'leastLoad' and not expected_tags:
        fail('Generated leastLoad configuration has no Observatory tags')

    # Build a temporary confdir exactly as the final live directory should look:
    # generated 04/05/07 + no competing top-level observatory JSON files.
    recheck = stage / 'recheck-configs'
    if recheck.exists():
        shutil.rmtree(recheck)
    shutil.copytree(CONFIG_DIR, recheck, symlinks=True)
    remove_conflicting_observatories(recheck)
    for name in MANAGED:
        dst = recheck / name
        if dst.exists() or dst.is_symlink():
            dst.unlink()
        shutil.copy2(generated/name, dst)
    ok, pretest = xray_test(recheck)
    if not ok:
        fail('Pre-apply xray test failed; live config was not changed', xray_test=pretest)

    stamp = time.strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6]
    backup = BACKUPS / stamp
    backup.mkdir(parents=True, mode=0o700)
    manifest = {}
    for name in MANAGED:
        src = CONFIG_DIR / name
        manifest[name] = src.is_file()
        if src.is_file():
            shutil.copy2(src, backup/name)

    live_conflicts = conflicting_observatory_files(CONFIG_DIR)
    conflict_names = [p.name for p in live_conflicts]
    manifest['_conflicting_observatory'] = conflict_names
    if conflict_names:
        (backup/'conflicts').mkdir(mode=0o700)
        for src in live_conflicts:
            shutil.copy2(src, backup/'conflicts'/src.name)

    (backup/'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    os.chmod(backup/'manifest.json', 0o600)

    try:
        # Remove competing Observatory configs from the live confdir.
        # They are already preserved in this transaction's backup.
        for src in live_conflicts:
            src.unlink()

        for name in MANAGED:
            src = generated / name
            tmp = CONFIG_DIR / (name + '.new')
            shutil.copy2(src, tmp)
            os.replace(tmp, CONFIG_DIR/name)

        live_ok, live_test = xray_test(CONFIG_DIR)
        if not live_ok:
            restore_backup(backup, manifest)
            rollback_ok, rollback_test = xray_test(CONFIG_DIR)
            reply({'ok': False, 'error': 'Live config test failed; old files restored. Xray was NOT restarted.',
                   'backup': str(backup), 'xray_test': live_test,
                   'rollback_test_ok': rollback_ok, 'rollback_test': rollback_test})
            return

        if not XKEEN.is_file():
            restore_backup(backup, manifest)
            fail(f'XKeen binary not found: {XKEEN}; old config restored', '500 Internal Server Error')

        restart_ok, restart_out = restart_xkeen_verified(
            wait_seconds=200,
            expected_tags=expected_tags,
            require_observatory=(strategy == 'leastLoad')
        )

        if not restart_ok:
            restore_backup(backup, manifest)
            # Restore old configuration and only require the old Xray to come back with Metrics.
            rollback_ok, rout = restart_xkeen_verified(wait_seconds=180, require_observatory=False)
            reply({'ok': False,
                   'error': 'New Xray config failed runtime health-check; old config restored.',
                   'backup': str(backup), 'restart_output': restart_out,
                   'rollback_restart_ok': rollback_ok, 'rollback_restart_output': rout})
            return

        disabled_conflicts = archive_disabled_conflicts(backup, conflict_names, stamp)

        # Staging contains pasted subscription credentials; remove it after successful apply.
        shutil.rmtree(stage, ignore_errors=True)
        prune()
        reply({'ok': True,
               'message': 'Configuration applied; Xray/XKeen restarted and Observatory health-check passed',
               'backup': str(backup), 'xray_test': live_test, 'restart_output': restart_out,
               'disabled_conflicting_observatory_files': disabled_conflicts})
    except Exception as e:
        try:
            restore_backup(backup, manifest)
        except Exception:
            pass
        fail(f'Apply failed; rollback attempted: {e}', '500 Internal Server Error', backup=str(backup))

def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ''
    try:
        if mode == 'generate':
            generate()
        elif mode == 'apply':
            apply()
        else:
            fail('Unknown backend mode', '500 Internal Server Error')
    except SystemExit:
        raise
    except Exception as e:
        fail(f'Unhandled backend error: {e}', '500 Internal Server Error')

if __name__ == '__main__':
    main()
