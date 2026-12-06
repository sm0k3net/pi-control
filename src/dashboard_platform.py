"""HTTP endpoints and scheduled platform health sampling."""
import hashlib
import http.client
import ipaddress
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

import cloud_postgres
import node_features
import remote_desktop
import platform_events
import usb_backup

ASSETS = {'platform-ui.js': 'application/javascript', 'platform-ui.css': 'text/css',
          'cloud-usb-ui.js': 'application/javascript'}
GET = {'/api/platform/backup', '/api/platform/events', '/api/platform/usb', '/api/platform/postgres',
       '/api/platform/node-tools', '/api/platform/desktop', '/api/platform/vault-tools', '/api/platform/bitwarden', '/api/platform/node-backup'}
POST = GET.copy()
GET.update(remote_desktop.MAC_GET)
ROOT = Path(__file__).resolve().parent
SAMPLE = Path('/run/pi-platform-cpu.json')


# This API gathers a fixed snapshot and calls text-only completion endpoints.
DIAGNOSTICS_PATH = '/api/platform/ai-diagnostics'
DIAGNOSTICS_CONFIG = ROOT / 'ai-diagnostics.json'
DIAGNOSTICS_PROVIDERS = {
    'openrouter': 'https://openrouter.ai/api/v1/chat/completions',
    'deepseek': 'https://api.deepseek.com/chat/completions',
    'opencode-go': 'https://opencode.ai/inference/go/openai/v1/chat/completions',
    'opencode': 'https://opencode.ai/zen/v1/chat/completions',
}
LOCAL_MODELS = {'qwen3:0.6b': 1536, 'qwen3:1.7b': 3072}
DIAGNOSTICS_LOCK = threading.Lock()
DIAGNOSTICS_JOB = {}


class RefuseRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, url):
        return None


def diagnostics_config():
    saved = usb_backup.load(DIAGNOSTICS_CONFIG, {}) or {}
    chat = usb_backup.load(ROOT / 'ai-providers.json', {}) or {}
    keys = {}
    for provider in DIAGNOSTICS_PROVIDERS:
        entry = saved.get('providers', {}).get(provider, {})
        # An explicitly cleared entry also disables a shared OpenRouter credential.
        keys[provider] = entry.get('key', chat.get('openrouter', '') if provider == 'openrouter' else '')
    return saved, keys


def diagnostics_status():
    config, keys = diagnostics_config()
    return {'preferred': config.get('preferred', 'openrouter'),
            'local_model': config.get('local_model', ''),
            'providers': {name: {'model': config.get('providers', {}).get(name, {}).get('model', ''),
                                  'has_key': bool(keys[name])}
                          for name in DIAGNOSTICS_PROVIDERS},
            'local_models': list(LOCAL_MODELS)}


def diagnostics_save(data):
    preferred, local_model = data.get('preferred'), data.get('local_model', '')
    if not isinstance(preferred, str) or preferred not in DIAGNOSTICS_PROVIDERS or local_model not in ('', *LOCAL_MODELS):
        raise ValueError('Проверьте порядок провайдеров и модель Ollama.')
    providers = data.get('providers')
    if not isinstance(providers, dict):
        raise ValueError('Не указаны настройки провайдеров.')
    saved, _ = diagnostics_config()
    entries = saved.get('providers', {})
    for provider in DIAGNOSTICS_PROVIDERS:
        entry = providers.get(provider, {})
        if not isinstance(entry, dict):
            raise ValueError('Некорректные настройки провайдера.')
        model, key = entry.get('model', ''), entry.get('key', '')
        if (not isinstance(model, str) or model and not re.fullmatch(r'[a-zA-Z0-9_./:@+-]{1,180}', model)
                or not isinstance(key, str) or key and not re.fullmatch(r'[!-~]{1,512}', key)):
            raise ValueError('Проверьте идентификатор модели и ключ API.')
        stored = entries.setdefault(provider, {})
        stored['model'] = model
        if entry.get('clear') is True:
            stored['key'] = ''
        elif key:
            stored['key'] = key
    usb_backup.save(DIAGNOSTICS_CONFIG, {'preferred': preferred, 'providers': entries, 'local_model': local_model})
    return diagnostics_status()


def diagnostics_snapshot():
    memory = {}
    for line in Path('/proc/meminfo').read_text().splitlines():
        field, value = line.split(':', 1)
        if field in ('MemTotal', 'MemAvailable'):
            memory[field] = int(value.split()[0]) // 1024
    disk = shutil.disk_usage('/')
    cores = os.cpu_count() or 1
    load = round(os.getloadavg()[0], 2)
    try:
        temp = round(int(Path('/sys/class/thermal/thermal_zone0/temp').read_text()) / 1000, 1)
    except (OSError, ValueError):
        temp = None
    with Path('/proc/uptime').open() as uptime:
        uptime_hours = round(float(uptime.read().split()[0]) / 3600, 1)
    snapshot = {'cores': cores, 'load_1m': load, 'temperature_c': temp,
                'memory_total_mib': memory['MemTotal'], 'memory_available_mib': memory['MemAvailable'],
                'root_free_mib': disk.free // 1024**2, 'root_used_pct': round(100 * disk.used / disk.total),
                'uptime_h': uptime_hours}
    rules = []
    if load >= cores:
        rules.append('high_load')
    if memory['MemAvailable'] <= max(256, memory['MemTotal'] * 0.12):
        rules.append('low_memory')
    if snapshot['root_used_pct'] >= 90 or disk.free < 2 * 1024**3:
        rules.append('low_disk')
    if temp is not None and temp >= 75:
        rules.append('high_temperature')
    return {'snapshot': snapshot, 'findings': rules}


def diagnostics_http(url, payload=None, key='', timeout=10):
    headers = {'Accept': 'application/json', 'Content-Type': 'application/json'}
    if key:
        headers['Authorization'] = 'Bearer ' + key
    request = urllib.request.Request(url, data=json.dumps(payload).encode() if payload is not None else None,
                                     headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), RefuseRedirects())
    # Incremental reads check a wall-clock deadline even for responses arriving in small pieces.
    deadline = time.monotonic() + timeout
    with opener.open(request, timeout=timeout) as response:
        chunks = bytearray()
        while len(chunks) <= 128 * 1024:
            if time.monotonic() >= deadline:
                raise TimeoutError('Diagnostic response timed out.')
            block = response.read1(min(8192, 128 * 1024 + 1 - len(chunks)))
            if not block:
                return json.loads(chunks)
            chunks.extend(block)
    raise ValueError('Diagnostic response exceeded the size limit.')


def diagnostics_text(result, local=False):
    message = result['message'] if local else result['choices'][0]['message']
    text = message.get('content')
    if isinstance(text, list):
        text = '\n'.join(part['text'] for part in text if isinstance(part, dict)
                         and part.get('type') == 'text' and isinstance(part.get('text'), str))
    if message.get('tool_calls') or not isinstance(text, str) or not text.strip():
        raise ValueError('No diagnostic explanation.')
    return text.strip()[:5000]


def diagnostics_ollama(model, messages, snapshot):
    import extras
    if (snapshot['memory_available_mib'] < LOCAL_MODELS[model] or snapshot['load_1m'] >= snapshot['cores']
            or (snapshot['temperature_c'] is not None and snapshot['temperature_c'] >= 75)):
        return None, 'resource_guard'
    host = extras.get_ip() or '127.0.0.1'
    address = ipaddress.IPv4Address(host)
    if not (address.is_private or address.is_loopback):
        return None, 'unavailable'
    endpoint = 'http://' + str(address) + ':11434'
    tags = diagnostics_http(endpoint + '/api/tags', timeout=4)
    if not any(item.get('name') == model or item.get('model') == model for item in tags.get('models', [])):
        return None, 'model_missing'
    reply = diagnostics_http(endpoint + '/api/chat', {'model': model, 'messages': messages,
                             'stream': False, 'keep_alive': 0, 'think': False,
                             'options': {'num_ctx': 1024, 'num_predict': 350, 'num_thread': 2}},
                             timeout=50)
    return diagnostics_text(reply, local=True), 'ok'


def diagnostics_explain(report, config, keys, cloud, language):
    messages = [{'role': 'system', 'content': 'Explain Raspberry Pi health in ' + language +
                 '. Use only the supplied measurements. Separate observations, possible causes, and checks. '
                 'Give a concise plain-text answer. Do not claim a diagnosis without evidence. '
                 'Suggest read-only checks in natural language. Do not output shell commands.'},
                {'role': 'user', 'content': json.dumps(report, ensure_ascii=False)}]
    if 'storage_bytes' in report:
        messages[0]['content'] += (' Focus on disk allocation, including DeepSeek Harness workspaces. '
                                   'Distinguish aggregate folder sizes from individual files. Never recommend deleting unreviewed data.')
    attempts = []
    preferred = config.get('preferred')
    ordered = sorted(DIAGNOSTICS_PROVIDERS, key=lambda name: name != preferred)
    if cloud:
        for provider in ordered:
            model = config.get('providers', {}).get(provider, {}).get('model')
            key = keys.get(provider)
            if not model or not key:
                continue
            try:
                payload = {'model': model, 'messages': messages, 'stream': False, 'max_tokens': 700}
                if provider == 'deepseek':
                    payload['thinking'] = {'type': 'disabled'}
                timeout = 10
                if provider == 'openrouter':
                    payload.update(max_tokens=3000, reasoning={'effort': 'low', 'exclude': True})
                    timeout = 40
                reply = diagnostics_http(DIAGNOSTICS_PROVIDERS[provider], payload, key, timeout=timeout)
                if isinstance(reply.get('error'), dict):
                    code = reply['error'].get('code')
                    reason = {401: 'credentials', 402: 'quota', 403: 'credentials',
                              429: 'quota'}.get(code, 'provider_error') if isinstance(code, int) else 'provider_error'
                    attempts.append({'provider': provider, 'reason': reason})
                    continue
                try:
                    answer = diagnostics_text(reply)
                except (ValueError, TypeError, KeyError, IndexError, AttributeError):
                    choices = reply.get('choices')
                    choice = choices[0] if isinstance(choices, list) and choices else None
                    reason = 'output_limit' if isinstance(choice, dict) and choice.get('finish_reason') == 'length' else 'empty'
                    attempts.append({'provider': provider, 'reason': reason})
                    continue
                return {'source': provider, 'model': model, 'answer': answer, 'attempts': attempts}
            except urllib.error.HTTPError as error:
                attempts.append({'provider': provider, 'reason': {401: 'credentials', 402: 'quota',
                                 403: 'credentials', 429: 'quota'}.get(error.code, 'unavailable')})
                error.close()
            except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, http.client.HTTPException):
                attempts.append({'provider': provider, 'reason': 'unavailable'})
    model = config.get('local_model')
    if model in LOCAL_MODELS:
        try:
            answer, reason = diagnostics_ollama(model, messages, report['snapshot'])
            if answer:
                return {'source': 'ollama', 'model': model, 'answer': answer, 'attempts': attempts}
        except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, http.client.HTTPException):
            reason = 'unavailable'
        attempts.append({'provider': 'ollama', 'reason': reason})
    return {'source': 'rules', 'model': '', 'answer': '', 'attempts': attempts}


def diagnostics_action(owner, data):
    op = data.get('op')
    if op == 'configure':
        return diagnostics_save(data)
    if op == 'snapshot':
        return diagnostics_snapshot()
    if op == 'history':
        return platform_events.health_history(data.get('hours', 24))
    with DIAGNOSTICS_LOCK:
        if op == 'poll':
            if (not DIAGNOSTICS_JOB or DIAGNOSTICS_JOB.get('owner') != owner or data.get('job') != DIAGNOSTICS_JOB.get('id')
                    or time.monotonic() - DIAGNOSTICS_JOB['created'] > 600):
                raise ValueError('Диагностический запрос истёк. Запустите его заново.')
            return {key: value for key, value in DIAGNOSTICS_JOB.items() if key not in ('owner', 'created')}
        if op != 'start':
            raise ValueError('Неизвестная операция диагностики.')
        if DIAGNOSTICS_JOB.get('state') == 'running':
            raise ValueError('Диагностика уже выполняется. Повторите позднее.')
        if time.monotonic() - DIAGNOSTICS_JOB.get('created', -60) < 8:
            raise ValueError('Подождите несколько секунд перед повторным запросом.')
        config, keys = diagnostics_config()
        report = diagnostics_snapshot()
        if data.get('focus') == 'storage':
            report['storage_bytes'] = storage_ai_summary()
        job_id = secrets.token_urlsafe(16)
        DIAGNOSTICS_JOB.clear()
        DIAGNOSTICS_JOB.update(id=job_id, owner=owner, created=time.monotonic(), state='running', **report)

        def run():
            result = {'state': 'error'}
            try:
                explained = diagnostics_explain(report, config, keys, data.get('cloud') is True,
                                                'English' if data.get('language') == 'en' else 'Russian')
                result = {'state': 'complete', **explained}
            finally:
                with DIAGNOSTICS_LOCK:
                    DIAGNOSTICS_JOB.update(result)

        threading.Thread(target=run, daemon=True, name='pi-diagnostics').start()
        return {'id': job_id, 'state': 'running', **report}


GET.add(DIAGNOSTICS_PATH)
POST.add(DIAGNOSTICS_PATH)


def get(handler):
    path = urlsplit(handler.path).path
    if path in remote_desktop.MAC_GET:
        return remote_desktop.mac_get(handler)
    name = path.removeprefix('/')
    if name in ASSETS:
        return handler.respond(200, (ROOT / name).read_bytes(), ASSETS[name] + '; charset=utf-8')
    if not handler.authenticated():
        return handler.respond(401, {'error': 'Требуется вход'})
    try:
        data = {DIAGNOSTICS_PATH: diagnostics_status,
                '/api/platform/backup': usb_backup.status,
                '/api/platform/events': platform_events.list_events,
                '/api/platform/usb': usb_backup.file_roots,
                '/api/platform/node-tools': node_features.status,
                '/api/platform/desktop': remote_desktop.status,
                '/api/platform/vault-tools': node_features.secret_catalog,
                '/api/platform/bitwarden': node_features.bw_status,
                '/api/platform/node-backup': node_features.node_backup_status,
                '/api/platform/postgres': cloud_postgres.status}[path]()
        return handler.respond(200, data)
    except (OSError, ValueError, subprocess.SubprocessError):
        return handler.respond(503, {'error': 'Состояние пока недоступно.'})


def post(handler, data):
    if not handler.authenticated():
        return handler.respond(401, {'error': 'Требуется вход'})
    try:
        result = {STORAGE_PATH: storage_action, '/api/platform/github': github_action, DIAGNOSTICS_PATH: lambda d: diagnostics_action(
                      hashlib.sha256(handler.headers.get('Cookie', '').encode()).digest(), d),
                  '/api/platform/backup': usb_backup.action,
                  '/api/platform/events': platform_events.action,
                  '/api/platform/node-tools': node_features.action,
                  '/api/platform/desktop': remote_desktop.action,
                  '/api/platform/vault-tools': node_features.enroll_service_secret,
                  '/api/platform/bitwarden': lambda d: node_features.bw_action(
                      hashlib.sha256(handler.headers.get('Cookie','').encode()).digest(),d),
                  '/api/platform/node-backup': node_features.node_backup_action,
                  '/api/platform/postgres': cloud_postgres.action,
                  '/api/platform/usb': lambda _: usb_backup.request_rescan()}[handler.path](data)
        return handler.respond(200, result)
    except ValueError as exc:
        return handler.respond(400, {'error': str(exc)})
    except (OSError, subprocess.SubprocessError):
        return handler.respond(503, {'error': 'Операция временно недоступна.'})


def sample():
    cpu = None
    fields = list(map(int, Path('/proc/stat').read_text().splitlines()[0].split()[1:9]))
    total, idle = sum(fields), sum(fields[3:5])
    previous = usb_backup.load(SAMPLE)
    usb_backup.save(SAMPLE, [total, idle])
    if previous and total > previous[0]:
        cpu = min(100, max(0, 100 * (1 - (idle - previous[1]) / (total - previous[0]))))
    try:
        temperature = int(Path('/sys/class/thermal/thermal_zone0/temp').read_text().strip()) / 1000
    except (OSError, ValueError):
        temperature = None
    disk = shutil.disk_usage('/')
    vpn_config = usb_backup.load(ROOT / 'vpn-routing.json', {}) or {}
    vpn_expected = bool(vpn_config.get('host') or vpn_config.get('containers'))
    vpn_down = False
    try:
        p = subprocess.run(['docker', 'inspect', '-f',
                            '{{.State.Running}} {{if .State.Health}}{{.State.Health.Status}}{{end}}',
                            'pi-extra-gluetun-1'], capture_output=True, text=True, timeout=10)
        state = p.stdout.strip().split()
        vpn_down = (vpn_expected or state[:1] == ['true']) and state != ['true', 'healthy']
    except (OSError, subprocess.TimeoutExpired):
        vpn_down = True if vpn_expected else None
    platform_events.monitor(cpu, temperature, round(disk.used * 100 / disk.total), vpn_down)




BOOT_STATE = ROOT / 'boot-service-preferences.json'
NATIVE_SERVICES = {'desktop', 'vnc', 'novnc', 'harness'}


def runtime_command(args):
    result=subprocess.run(args,capture_output=True,text=True,timeout=180)
    if result.returncode:
        raise ValueError('Не удалось применить настройку запуска сервиса.')
    return result.stdout.strip()


def record_service_state(key, verb, services):
    if verb not in ('start','stop') or key not in services and key not in NATIVE_SERVICES:
        return
    import fcntl
    with (ROOT/'boot-service-preferences.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        container=services.get(key,{}).get('container')
        state=usb_backup.load(BOOT_STATE,{}) or {}
        state[key]=verb=='start'
        usb_backup.save(BOOT_STATE,state)
        if container:
            policy='unless-stopped' if verb=='start' else 'no'
            runtime_command(['docker','update','--restart='+policy,container])
        elif key=='harness':
            runtime_command(['systemctl','enable' if verb=='start' else 'disable','dsh-web.service'])


def runtime_service_enabled(key, service):
    container=service.get('container')
    if container:
        try:
            return runtime_command(['docker','inspect','-f','{{.State.Running}}',container])=='true'
        except ValueError:
            return None
    units={'desktop':['systemctl','is-active','lightdm.service'],
           'novnc':['systemctl','--user','-M','sm0k3@','is-active','novnc-websockify.service'],
           'vnc':['runuser','-u','sm0k3','--','/usr/local/bin/pi-vnc','status'],
           'harness':['systemctl','is-active','dsh-web.service'],
           'tor':['systemctl','is-active','tor@default.service']}
    if key not in units:
        return None
    result=subprocess.run(units[key],capture_output=True,text=True,timeout=10)
    if key=='vnc':
        return 'Xtigervnc' in result.stdout
    return result.returncode==0


def service_boot(bootstrap=False):
    import server
    commands=server.COMMANDS
    services=server.SERVICES
    current=usb_backup.load(BOOT_STATE,{}) or {}
    issues=[]
    if bootstrap:
        keys=set(services)|NATIVE_SERVICES
        for key in sorted(keys):
            if key in current or key+':start' not in commands:
                continue
            try:
                result=runtime_service_enabled(key,services.get(key,{}))
                if result is not None:
                    record_service_state(key,'start' if result else 'stop',services)
            except (ValueError,OSError,subprocess.SubprocessError):
                issues.append(key)
    else:
        for key,enabled in sorted(current.items(),key=lambda item:(item[0]!='vpn', item[0])):
            verb='start' if enabled is True else 'stop'
            command=commands.get(key+':'+verb)
            if type(enabled) is not bool or not command:
                continue
            try:
                state=runtime_service_enabled(key,services.get(key,{}))
                if state is enabled or (state is None and not enabled):
                    continue
                runtime_command(command)
                record_service_state(key,verb,services)
            except (ValueError,OSError,subprocess.SubprocessError):
                issues.append(key)
    if issues:
        raise SystemExit('Could not restore settings for '+', '.join(issues))


if __name__ == '__main__':
    import sys
    if sys.argv[1:] in (['--restore-services'],['--initialize-services']):
        service_boot(bootstrap='--initialize-services' in sys.argv)
    else:
        sample()

# The index is replaced atomically so the previous measurement remains browsable during a scan.
import sqlite3
import stat
from contextlib import closing

STORAGE_DB = ROOT / 'storage-index.sqlite3'
STORAGE_LOCK = threading.Lock()
STORAGE_STATE = {'running': False, 'count': 0, 'error': ''}
STORAGE_PATH = '/api/platform/storage'
POST.add(STORAGE_PATH)


def storage_build(base, database, excluded, progress):
    root = str(base)
    device = base.stat().st_dev
    links = set()
    count = skipped = 0
    with closing(sqlite3.connect(database)) as db:
        db.executescript("""
            PRAGMA journal_mode=OFF;
            CREATE TABLE items(path TEXT PRIMARY KEY,parent TEXT,folder INTEGER,size INTEGER,harness INTEGER);
            CREATE TABLE summary(scanned INTEGER,skipped INTEGER);
        """)

        def visit(fd, path, harness):
            nonlocal count, skipped
            size = os.fstat(fd).st_blocks * 512
            with os.scandir(fd) as entries:
                for item in entries:
                    child = os.path.join(path, item.name)
                    if child in excluded:
                        continue
                    try:
                        child.encode('utf-8')
                        info = item.stat(follow_symlinks=False)
                        if info.st_dev != device:
                            continue
                        folder = stat.S_ISDIR(info.st_mode)
                        group = harness or (folder and item.name.lower() in ('deepseek-harness', '.deepseek-harness', '.dsh'))
                        if folder:
                            sub = os.open(item.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=fd)
                            try:
                                used = visit(sub, child, group)
                            finally:
                                os.close(sub)
                        else:
                            used = info.st_blocks * 512
                            if info.st_nlink > 1:
                                key = (info.st_dev, info.st_ino)
                                if key in links:
                                    used = 0
                                links.add(key)
                        db.execute('INSERT INTO items VALUES(?,?,?,?,?)', (child, path, folder, used, group))
                        size += used
                        count += 1
                        if count % 2048 == 0:
                            progress(count)
                    except (OSError, UnicodeError):
                        skipped += 1
            return size

        fd = os.open(base, os.O_DIRECTORY | os.O_RDONLY)
        try:
            total = visit(fd, root, False)
        finally:
            os.close(fd)
        db.execute('INSERT INTO items VALUES(?,?,?,?,?)', (root, '', 1, total, 0))
        db.execute('INSERT INTO summary VALUES(?,?)', (int(time.time()), skipped))
        db.executescript("""
            CREATE INDEX children ON items(parent,size DESC);
            CREATE INDEX largest ON items(folder,size DESC);
            CREATE INDEX workspaces ON items(harness,folder,size DESC);
        """)
        db.commit()
        progress(count)


def storage_scan():
    temporary = STORAGE_DB.with_suffix('.partial')
    def progress(count):
        if shutil.disk_usage(STORAGE_DB.parent).free < 128 * 1024**2:
            raise ValueError('Недостаточно свободного места для индекса (резерв 128 MiB).')
        with STORAGE_LOCK:
            STORAGE_STATE['count'] = count
    try:
        progress(0)
        temporary.unlink(missing_ok=True)
        temporary.touch(mode=0o600, exist_ok=False)
        mounts = {re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), line.split()[4])
                  for line in Path('/proc/self/mountinfo').read_text().splitlines()}
        storage_build(Path('/'), temporary, mounts | {str(STORAGE_DB), str(temporary)}, progress)
        os.replace(temporary, STORAGE_DB)
    except ValueError as exc:
        with STORAGE_LOCK:
            STORAGE_STATE['error'] = str(exc)
    except (OSError, sqlite3.Error, RecursionError):
        with STORAGE_LOCK:
            STORAGE_STATE['error'] = 'Не удалось завершить анализ. Проверьте доступ и свободное место.'
    finally:
        try:
            temporary.unlink(missing_ok=True)
        finally:
            with STORAGE_LOCK:
                STORAGE_STATE['running'] = False


def storage_action(data):
    op = data.get('op', 'status')
    with STORAGE_LOCK:
        if op == 'scan' and not STORAGE_STATE['running']:
            STORAGE_STATE.update(running=True, error='', count=0)
            threading.Thread(target=storage_scan, daemon=True, name='storage-index').start()
        state = dict(STORAGE_STATE)
    if not STORAGE_DB.is_file():
        return {**state, 'time': 0, 'rows': [], 'more': False}
    mode = data.get('view', 'tree')
    path = data.get('path', '/')
    offset = data.get('offset', 0)
    if type(offset) is not int or offset < 0 or not isinstance(path, str):
        raise ValueError('Некорректная страница.')
    queries = {'tree': ('parent=?', (path,)), 'files': ('folder=0', ()),
               'folders': ('folder=1 AND parent!=?', ('',)),
               'harness': ('harness=1 AND folder=1', ()), 'harness_files': ('harness=1 AND folder=0', ())}
    if mode == 'workspaces':
        queries[mode] = ("harness=1 AND folder=1 AND (parent LIKE '%/deepseek-harness' OR "
                         "parent LIKE '%/.deepseek-harness' OR parent LIKE '%/.dsh' OR parent LIKE '%/workspaces')", ())
    if mode not in queries:
        raise ValueError('Неизвестный вид анализа.')
    where, args = queries[mode]
    with closing(sqlite3.connect(STORAGE_DB)) as db:
        db.row_factory = sqlite3.Row
        stamp, skipped = db.execute('SELECT * FROM summary').fetchone()
        rows = list(db.execute('SELECT path,folder,size FROM items WHERE ' + where +
                               ' ORDER BY size DESC,path LIMIT 51 OFFSET ?', (*args, offset)))
    return {**state, 'time': stamp, 'skipped': skipped, 'rows': [dict(r) for r in rows[:50]], 'more': len(rows)>50}


def storage_ai_summary():
    if not STORAGE_DB.is_file():
        raise ValueError('Сначала измерьте использование хранилища.')
    with closing(sqlite3.connect(STORAGE_DB)) as db:
        # Only fixed categories and sizes leave the Pi. Private file and workspace names stay local.
        totals = dict(db.execute("SELECT path,size FROM items WHERE parent='/'"))
        summary = {name: totals.get('/'+name, 0) for name in ('home','var','usr','opt','boot','root')}
        summary['harness_files_bytes'], summary['largest_harness_file_bytes'] = db.execute(
            'SELECT coalesce(sum(size),0),coalesce(max(size),0) FROM items WHERE harness=1 AND folder=0').fetchone()
        summary['largest_file_bytes'] = db.execute('SELECT coalesce(max(size),0) FROM items WHERE folder=0').fetchone()[0]
        summary['scan_time'], summary['skipped_entries'] = db.execute('SELECT * FROM summary').fetchone()
        return summary

POST.add('/api/platform/github')
GITHUB_LOCK = threading.Lock()
GITHUB_META = Path('/var/lib/pi-control-github')


def github_action(data):
    """Operate on panel-created worktrees as their ordinary Linux user."""
    import base64
    import pwd
    import files6

    repo = data.get('repository', '')
    if not isinstance(repo, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9._-]{0,99}', repo):
        raise ValueError('Укажите owner/repository.')
    token = data.get('token', '')
    if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_]{0,512}', token):
        raise ValueError('Некорректный токен GitHub.')
    op = data.get('op')
    home = files6.ROOTS['home']
    account = pwd.getpwuid(home.stat().st_uid)
    if account.pw_uid == 0:
        raise ValueError('Для GitHub нужен домашний каталог обычного пользователя.')
    work = files6.resolve('home', 'GitHub/' + repo, must=False)
    container = GITHUB_META / repo.replace('/', '+')
    meta = container / 'git'
    url = 'https://github.com/' + repo + '.git'
    env = {'PATH':'/usr/bin:/bin', 'HOME':str(home), 'LC_ALL':'C', 'GIT_TERMINAL_PROMPT':'0',
           'GIT_CONFIG_GLOBAL':'/dev/null', 'GIT_CONFIG_NOSYSTEM':'1', 'GIT_ALLOW_PROTOCOL':'https'}
    if token:
        header = base64.b64encode(('x-access-token:' + token).encode()).decode()
        env.update(GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='http.'+url+'.extraHeader',
                   GIT_CONFIG_VALUE_0='Authorization: Basic '+header)
    identity = {'user':account.pw_uid, 'group':account.pw_gid, 'extra_groups':[]} if os.geteuid()==0 else {}
    options = ['git', '--literal-pathspecs', '-c', 'core.hooksPath=/dev/null', '-c', 'http.followRedirects=false',
               '-c', 'credential.helper=', '-c', 'submodule.recurse=false', '-c', 'gc.auto=0']
    def run(args):
        try:
            p = subprocess.run(args, env=env, cwd=home, stdin=subprocess.DEVNULL, capture_output=True,
                               timeout=120, **identity)
        except subprocess.TimeoutExpired:
            raise ValueError('GitHub не ответил за 120 секунд. Обновите состояние перед повтором.') from None
        if p.returncode:
            err = p.stderr.lower()
            if b'non-fast-forward' in err or b'fetch first' in err or b'fast-forward' in err:
                raise ValueError('Истории разошлись или удалённая ветка впереди. Проверьте ветки в терминале.')
            if any(x in err for x in (b'403', b'authentication', b'username', b'not found')):
                raise ValueError('Проверьте имя репозитория и права токена GitHub.')
            raise ValueError('Git не завершил операцию. Проверьте сеть, доступ и состояние ветки.')
        return p.stdout

    if not GITHUB_LOCK.acquire(blocking=False):
        raise ValueError('Другая операция GitHub ещё выполняется.')
    try:
        if op == 'clone':
            if work.exists() or container.exists():
                raise ValueError('Рабочая папка уже существует. Используйте «Состояние».')
            GITHUB_META.mkdir(mode=0o711, parents=True, exist_ok=True)
            container.mkdir(mode=0o700)
            if os.geteuid() == 0:
                os.chown(container, account.pw_uid, account.pw_gid)
            try:
                run(['mkdir','-p','--',str(work.parent)])
                run(options+['clone','--single-branch','--no-tags','--separate-git-dir='+str(meta),url,str(work)])
            except Exception:
                shutil.rmtree(container, ignore_errors=True)
                raise
        if not (meta/'HEAD').is_file() or not work.is_dir():
            raise ValueError('Сначала подключите репозиторий.')
        git = options+['--git-dir='+str(meta),'--work-tree='+str(work),'-C',str(work)]
        branch = run(git+['symbolic-ref','--short','HEAD']).decode().strip()
        def changes():
            return run(git+['status','--porcelain=v1','-z','--no-renames','--untracked-files=all'])
        def preview(raw):
            head = run(git+['for-each-ref','--format=%(objectname)','refs/heads/'+branch])
            return hashlib.sha256(head + raw).hexdigest()
        raw = changes()
        if op == 'pull':
            if raw:
                raise ValueError('В папке есть изменения. Сохраните их перед Pull.')
            run(git+['pull','--ff-only','--no-rebase',url,'refs/heads/'+branch])
        elif op == 'push':
            if data.get('preview') != preview(raw):
                raise ValueError('Список изменений обновился. Проверьте его перед Push.')
            if raw:
                message = data.get('message')
                if not isinstance(message,str) or not message.strip() or len(message)>240 or raw.count(b'\0')>200:
                    raise ValueError('Введите сообщение коммита. За один раз можно подтвердить до 200 изменений.')
                paths = [os.fsdecode(entry[3:]) for entry in raw.rstrip(b'\0').split(b'\0') if entry[1:2] != b' ']
                if paths:
                    run(git+['add','-A','--',*paths])
                run(git+['-c','user.name=Pi Control','-c','user.email=pi-control@users.noreply.github.com',
                         'commit','--no-gpg-sign','-m',message.strip()])
            run(git+['push',url,'HEAD:refs/heads/'+branch])
        elif op not in ('clone','status'):
            raise ValueError('Неизвестная операция GitHub.')
        raw = changes()
        names = raw.decode('utf-8','replace').split('\0')[:-1]
        return {'path': 'GitHub/'+repo, 'branch': branch, 'changes': names[:200], 'count':len(names),
                'preview':preview(raw)}
    finally:
        GITHUB_LOCK.release()
