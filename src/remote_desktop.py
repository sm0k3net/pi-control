"""Saved Tailscale desktop targets, launched in the Pi's noVNC session."""
import base64
import hashlib
import http.client
import ipaddress
import json
import os
import re
import secrets
import select
import socket
import struct
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode

from maintenance_updates import atomic

STORE = Path(__file__).resolve().parent / 'remote-desktops.json'
TAILNET = ipaddress.ip_network('100.64.0.0/10')
LOCK = threading.Lock()
USER = os.environ.get('PI_NOVNC_USER', 'sm0k3')
MACHINE = ['--user', '--machine=' + USER + '@.host']
STACK = ['novnc-xvnc.service', 'novnc-desktop.service', 'novnc-websockify.service']


def status():
    try:
        targets = json.loads(STORE.read_text())
    except FileNotFoundError:
        targets = []
    return {'targets': targets, 'viewers': {'vnc': bool(viewer('vnc')),
                                            'mac': '/pc-novnc/core/rfb.js' in NOVNC_ASSETS or ARD_SCRIPT in NOVNC_ASSETS,
                                            'browser_vnc': '/pc-novnc/core/rfb.js' in NOVNC_ASSETS,
                                            'rdp': bool(viewer('rdp') and terminal())}}


def viewer(protocol):
    names = {'mac': ('remmina',), 'vnc': ('xtigervncviewer', 'tigervncviewer'), 'rdp': ('xfreerdp3', 'xfreerdp')}
    return next((path for name in names[protocol] if (path := shutil.which(name))), None)


def terminal():
    if program := shutil.which('xfce4-terminal'):
        return [program, '--disable-server', '--hold', '--execute']
    if program := shutil.which('xterm'):
        return [program, '-hold', '-e']
    return []


def wait_no_vnc(address):
    for _ in range(16):
        conn = http.client.HTTPConnection(address, 9595, timeout=1)
        try:
            conn.request('GET', '/vnc.html')
            if conn.getresponse().status == 200:
                return
        except (OSError, http.client.HTTPException):
            pass
        finally:
            conn.close()
        time.sleep(0.4)
    raise ValueError('Служба noVNC не открыла порт 9595 через Tailscale.')


def execute(args, timeout=15):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=True).stdout


def launch(target):
    if target['protocol'] == 'mac':
        return mac_session(target)
    binary = viewer(target['protocol'])
    if not binary:
        raise ValueError('Клиент удалённого рабочего стола ещё не установлен.')
    rdp_terminal = terminal() if target['protocol'] == 'rdp' else []
    if target['protocol'] == 'rdp' and not rdp_terminal:
        raise ValueError('Для RDP нужен xfce4-terminal или xterm в сеансе noVNC.')
    ip = target['address']
    routes = json.loads(execute(['ip', '-j', 'route', 'get', ip]))
    if not routes or routes[0].get('dev') != 'tailscale0':
        raise ValueError('К устройству нет маршрута через tailscale0.')
    address = ipaddress.ip_address(execute(['tailscale', 'ip', '-4']).strip())
    if address not in TAILNET:
        raise ValueError('У Raspberry Pi нет IPv4 Tailscale.')
    execute(['systemctl', *MACHINE, 'start', *STACK], timeout=35)
    wait_no_vnc(str(address))
    name = 'pi-remote-desktop-' + target['id']
    # Clearing a stale service also makes reconnect deterministic.
    subprocess.run(['systemctl', *MACHINE, 'stop', name + '.service'],
                   capture_output=True, timeout=10)
    username = target.get('username') or ''
    if target['protocol'] == 'vnc':
        args = [binary, ip + '::5900']
    elif username:
        args = rdp_terminal + [binary, '/v:' + ip, '/u:' + username, '/dynamic-resolution']
    else:
        script = ("""printf '%s' 'Windows username (DOMAIN\\user or user@example.com): '; """
                  'IFS= read -r login && [ -n "$login" ] && '
                  'exec "$1" "/v:$2" "/u:$login" /dynamic-resolution')
        args = rdp_terminal + ['/bin/sh', '-c', script, 'rdp-login', binary, ip]
    execute(['systemd-run', *MACHINE, '--collect', '--unit=' + name,
             '--setenv=DISPLAY=:5', *args])
    return {'address': str(address), 'port': 9595}


def action(data):
    op = data.get('op')
    with LOCK:
        targets = status()['targets']
        if op in ('add', 'edit'):
            label = str(data.get('name', '')).strip()
            ip = ipaddress.ip_address(str(data.get('address', '')).strip())
            protocol = data.get('protocol')
            username = str(data.get('username', '')).strip()
            if not label or len(label) > 80 or ip not in TAILNET or protocol not in ('mac', 'vnc', 'rdp'):
                raise ValueError('Укажите название, протокол и IPv4 Tailscale.')
            if len(username) > 128 or re.search(r'[\x00-\x1f]', username):
                raise ValueError('Некорректное имя пользователя.')
            target_id = uuid.uuid4().hex
            if op == 'edit':
                target_id = data.get('id')
                if not any(item['id'] == target_id for item in targets):
                    raise ValueError('Рабочий стол не найден.')
            elif len(targets) >= 30:
                raise ValueError('Можно сохранить до 30 рабочих столов.')
            target = {'id': target_id, 'name': label, 'address': str(ip),
                      'protocol': protocol, 'username': username if protocol != 'vnc' else ''}
            if op == 'edit':
                targets = [target if item['id'] == target_id else item for item in targets]
            else:
                targets.append(target)
        else:
            target = next((item for item in targets if item['id'] == data.get('id')), None)
            if not target:
                raise ValueError('Рабочий стол не найден.')
            if op == 'open':
                if target['protocol']=='mac':
                    if data.get('native') is True:
                        return launch({**target, 'protocol': 'vnc'})
                    return mac_session(target,legacy=data.get('legacy') is True)
                if target['protocol']=='vnc' and '/pc-novnc/core/rfb.js' in NOVNC_ASSETS:
                    return mac_session(target,legacy=True)
                return launch(target)
            if op != 'remove':
                raise ValueError('Неизвестное действие.')
            targets.remove(target)
        atomic(STORE, json.dumps(targets, ensure_ascii=False).encode())
        return status()


NOVNC = Path(__file__).resolve().parent / 'novnc-client'
ARD_ROOT = NOVNC.parent / 'novnc-ard'
ARD_SCRIPT = '/pc-ard/ard/ard-patch.js'


def browser_assets(root, prefix, directories):
    return {prefix + path.relative_to(root).as_posix(): path
            for folder in directories for path in (root/folder).rglob('*.js')
            if path.is_file() and not path.is_symlink()}


NOVNC_ASSETS = {**browser_assets(NOVNC,'/pc-novnc/',('core','vendor')),
                **browser_assets(ARD_ROOT,'/pc-ard/',('ard','noVNC/core','noVNC/vendor'))}
MAC_PAGE = '/mac-desktop.html'
MAC_CODE = '/mac-desktop.js'
MAC_SOCKET = '/api/platform/mac-rfb'
MAC_GET = {MAC_PAGE, MAC_CODE, MAC_SOCKET, *NOVNC_ASSETS}
MAC_TICKETS = {}
MAC_LOCK = threading.Lock()
MAC_SLOTS = threading.BoundedSemaphore(3)
FRAME_LIMIT = 4 * 1024 * 1024


def mac_connection(address):
    if ipaddress.IPv4Address(address) not in TAILNET:
        raise ValueError('Для Mac нужен адрес Tailscale.')
    routes = json.loads(execute(['ip', '-j', 'route', 'get', address]))
    if not routes or routes[0].get('dev') != 'tailscale0':
        raise ValueError('К Mac нет маршрута через Tailscale.')
    return socket.create_connection((address, 5900), timeout=6)


def mac_session(target, legacy=False):
    apple = not legacy and ARD_SCRIPT in NOVNC_ASSETS
    if not apple and '/pc-novnc/core/rfb.js' not in NOVNC_ASSETS:
        raise ValueError('Модуль noVNC ещё не установлен.')
    address = target['address']
    try:
        with mac_connection(address) as remote:
            with remote.makefile('rb') as stream:
                banner = stream.read(12)
    except OSError:
        raise ValueError('Mac не отвечает на TCP 5900. Проверьте «Общий экран» и доступ по Tailscale.') from None
    if not banner.startswith(b'RFB '):
        raise ValueError('Mac не вернул приветствие VNC на порту 5900.')
    now = time.monotonic()
    ticket = secrets.token_urlsafe(32)
    with MAC_LOCK:
        for key, (expiry, _) in list(MAC_TICKETS.items()):
            if expiry <= now:
                del MAC_TICKETS[key]
        if len(MAC_TICKETS) >= 20:
            raise ValueError('Слишком много ожидающих сеансов. Повторите через минуту.')
        MAC_TICKETS[ticket] = (now + 60, address)
    return {'url': MAC_PAGE + '#' + urlencode({'ticket':ticket, 'username':target.get('username',''),
                                                   'engine':'ard' if apple else 'legacy',
                                                   'desktop':'vnc' if target.get('protocol') == 'vnc' else 'mac'})}


def mac_get(handler):
    path = handler.path
    if not handler.authenticated():
        return handler.respond(401, {'error':'Войдите в Pi Control перед подключением к Mac.'})
    if path == MAC_PAGE:
        host = handler.headers.get('Host','')
        if not re.fullmatch(r'[A-Za-z0-9.\-\[\]:]{1,255}', host):
            return handler.respond(400, {'error':'Некорректный адрес панели.'})
        body = MAC_HTML.encode()
        handler.send_response(200)
        handler.send_header('Content-Type','text/html; charset=utf-8')
        handler.send_header('Content-Length',str(len(body)))
        handler.send_header('Cache-Control','no-store')
        handler.send_header('X-Content-Type-Options','nosniff')
        handler.send_header('Referrer-Policy','no-referrer')
        handler.send_header('X-Frame-Options','DENY')
        handler.send_header('Content-Security-Policy',
                            "default-src 'self'; script-src 'self'; style-src 'self'; "
                            f"connect-src 'self' wss://{host}; img-src 'self' data:; "
                            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        handler.end_headers()
        handler.wfile.write(body)
        return
    if path == MAC_CODE:
        return handler.respond(200, MAC_SCRIPT.encode(), 'application/javascript; charset=utf-8')
    if path in NOVNC_ASSETS:
        return handler.respond(200, NOVNC_ASSETS[path].read_bytes(), 'application/javascript; charset=utf-8')
    return mac_socket(handler)


def mac_socket(handler):
    headers = handler.headers
    protocols = [item.strip() for item in headers.get('Sec-WebSocket-Protocol','').split(',')]
    tickets = [item[3:] for item in protocols if re.fullmatch(r'pc-[A-Za-z0-9_-]{43}',item)]
    key = headers.get('Sec-WebSocket-Key','')
    if (headers.get('Origin') != 'https://' + headers.get('Host','')
            or headers.get('Upgrade','').lower() != 'websocket'
            or 'upgrade' not in headers.get('Connection','').lower()
            or headers.get('Sec-WebSocket-Version') != '13'
            or not re.fullmatch(r'[0-9A-Za-z+/]{22}==',key)
            or 'binary' not in protocols or len(tickets) != 1):
        return handler.respond(403, {'error':'Некорректный запрос WebSocket.'})
    with MAC_LOCK:
        entry = MAC_TICKETS.pop(tickets[0],None)
    if not entry or entry[0] <= time.monotonic():
        return handler.respond(403, {'error':'Приглашение истекло. Откройте Mac из карточки снова.'})
    if not MAC_SLOTS.acquire(blocking=False):
        return handler.respond(503, {'error':'Открыто слишком много сеансов Mac.'})
    try:
        try:
            remote = mac_connection(entry[1])
        except (OSError, ValueError, subprocess.SubprocessError):
            return handler.respond(502, {'error':'Mac не отвечает на подключение.'})
        accept = base64.b64encode(hashlib.sha1(
            (key+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode(),
            usedforsecurity=False).digest()).decode()
        try:
            handler.wfile.write(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n'
                                 'Connection: Upgrade\r\nSec-WebSocket-Protocol: binary\r\n'
                                 f'Sec-WebSocket-Accept: {accept}\r\n\r\n').encode())
            handler.wfile.flush()
            handler.close_connection = True
            handler.connection.settimeout(10)
            pass_rfb(handler.connection,remote)
        except (OSError, ValueError):
            pass
        finally:
            remote.close()
    finally:
        MAC_SLOTS.release()


def websocket_frame(payload, opcode=2):
    size = len(payload)
    header = bytes((0x80 | opcode, size)) if size < 126 else (
        bytes((0x80 | opcode, 126)) + struct.pack('!H',size) if size <= 65535 else
        bytes((0x80 | opcode, 127)) + struct.pack('!Q',size))
    return header + payload


def browser_frames(buffer):
    while len(buffer) >= 2:
        header, length = buffer[:2]
        opcode = header & 15
        if not length & 128 or header & 112 or opcode not in (0,2,8,9,10):
            raise ValueError('Invalid WebSocket frame.')
        length &= 127
        extended = 2 if length == 126 else 8 if length == 127 else 0
        offset = 2 + extended
        if len(buffer) < offset + 4:
            break
        if extended:
            length = int.from_bytes(buffer[2:offset],'big')
        if length > FRAME_LIMIT or (opcode >= 8 and (length > 125 or not header & 128)):
            raise ValueError('Invalid WebSocket payload size.')
        end = offset + 4 + length
        if len(buffer) < end:
            break
        mask = buffer[offset:offset+4]
        payload = bytes(value ^ mask[index % 4] for index,value in enumerate(buffer[offset+4:end]))
        del buffer[:end]
        yield opcode,payload


def pass_rfb(client, remote):
    buffer = bytearray()
    while True:
        if client.pending():
            readable,_,_ = select.select([remote],[],[],0)
            readable.append(client)
        else:
            readable,_,_ = select.select([client,remote],[],[],1800)
        if not readable:
            return
        if remote in readable:
            data = remote.recv(65536)
            if not data:
                client.sendall(websocket_frame(b'\x03\xe8',8))
                return
            client.sendall(websocket_frame(data))
        if client in readable:
            data = client.recv(65536)
            if not data:
                return
            buffer.extend(data)
            for opcode,payload in browser_frames(buffer):
                if opcode == 8:
                    client.sendall(websocket_frame(payload,8))
                    return
                if opcode == 9:
                    client.sendall(websocket_frame(payload,10))
                if opcode in (0,2) and payload:
                    remote.sendall(payload)


MAC_HTML = '''<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Mac · Pi Control</title><link rel="stylesheet" href="/maintenance-ui.css"></head>
<body class="mac-desktop"><header><div><a href="/">Pi Control</a><h1>Общий экран Mac</h1></div>
<div class="mac-controls"><label>Режим изображения <select id="mac-mode">
<option value="compat">Совместимость Mac</option><option value="auto">Автоматический</option></select></label>
<label id="mac-display-row" hidden>Дисплей <select id="mac-display"></select></label>
<button id="mac-refresh" disabled>Обновить экран</button><button id="mac-fullscreen" hidden>Во весь экран</button><button id="mac-fit" type="button" aria-pressed="true" disabled>Вписать экран</button><p id="mac-status" role="status">Подключаемся по Tailscale…</p></div></header>
<main id="mac-screen"></main>
<dialog id="mac-login"><form><h2>Вход на Mac</h2><label id="mac-user-row">Имя пользователя macOS
<input name="username" autocomplete="username"></label><label>Пароль Mac<input name="password" type="password" autocomplete="current-password"></label>
<button type="submit">Подключиться</button><button type="button" id="mac-cancel">Отмена</button></form></dialog>
<dialog id="mac-session-choice"><h2>Какой экран открыть?</h2><p>Mac запросил тип сеанса после входа.</p>
<button type="button" id="mac-share-screen">Экран Mac</button>
<button type="button" id="mac-virtual-screen">Виртуальный экран</button>
<button type="button" id="mac-stop-choice">Отмена</button></dialog>
<script type="module" src="/mac-desktop.js"></script></body></html>'''

MAC_SCRIPT = '''
const query = new URLSearchParams(location.hash.slice(1));
const apple=query.get('engine')==='ard';
const generic=query.get('desktop')==='vnc';
if(generic){
  document.title='VNC · Pi Control';
  document.querySelector('h1').textContent='Удалённый рабочий стол VNC';
  document.querySelector('#mac-login h2').textContent='Вход в VNC';
  document.querySelector('#mac-user-row').firstChild.textContent='Имя пользователя';
  document.querySelector('#mac-login input[name=password]').labels[0].firstChild.textContent='Пароль VNC';
}
let RFB;
try {
  if(apple){
    RFB=(await import('/pc-ard/noVNC/core/rfb.js')).default;
    await import('/pc-ard/ard/ard-patch.js');
  }else RFB=(await import('/pc-novnc/core/rfb.js')).default;
}catch(error){
  document.getElementById('mac-status').textContent='Не удалось загрузить клиент общего экрана.';
  throw error;
}

class MacRFB extends RFB {
  _sendEncodings() {
    if(apple||document.getElementById('mac-mode').value==='auto')return super._sendEncodings();
    RFB.messages.clientEncodings(this._sock,[0,-223]);
  }
  refreshFrame() {
    if(this._rfbConnectionState!=='connected'||!this._fbWidth||!this._fbHeight)return;
    this.frameReported=false;
    if(apple&&this._rfbAppleARD)return this._ardRequestFullUpdate(this._fbWidth,this._fbHeight);
    this._sendEncodings();
    RFB.messages.fbUpdateRequest(this._sock,false,0,0,this._fbWidth,this._fbHeight);
  }
  _handleRect() {
    const {encoding,width,height}=this._FBU;
    const complete=super._handleRect();
    const pixels=Number.isInteger(encoding)&&encoding>=0&&encoding<1100&&encoding!==1010&&width&&height;
    if(complete&&pixels&&this._fbWidth&&this._fbHeight&&!this.frameReported){
      this.frameReported=true;this.dispatchEvent(new CustomEvent('mac-frame',{
      detail:{width:this._fbWidth,height:this._fbHeight}
    }));}
    return complete;
  }
}
const ticket = query.get('ticket');
history.replaceState(null,'',location.pathname);
const status=document.getElementById('mac-status');
const dialog=document.getElementById('mac-login');
const form=dialog.querySelector('form');
const choice=document.getElementById('mac-session-choice');
let rfb,reason='',watchFrame,frameSize=null,recovery=0;
const refresh=document.getElementById('mac-refresh');
const mode=document.getElementById('mac-mode');
const fit=document.getElementById('mac-fit');
const screen=document.getElementById('mac-screen');
const fullscreen=document.getElementById('mac-fullscreen');
if(document.fullscreenEnabled){
  fullscreen.hidden=false;
  fullscreen.onclick=()=>document.fullscreenElement?document.exitFullscreen():document.body.requestFullscreen();
  document.addEventListener('fullscreenchange',()=>{
    fullscreen.textContent=document.fullscreenElement?'Выйти из полноэкранного режима':'Во весь экран';
  });
}
fit.onclick=()=>{
  rfb.scaleViewport=!rfb.scaleViewport;
  fit.setAttribute('aria-pressed',String(rfb.scaleViewport));
  screen.classList.toggle('mac-actual-size',!rfb.scaleViewport);
};
const sample=document.createElement('canvas');sample.width=32;sample.height=32;
const context=sample.getContext('2d',{willReadFrequently:true});
function hasVisibleImage(){
  const canvas=screen.querySelector('canvas');
  if(!context||!canvas?.width||!canvas.height)return false;
  context.drawImage(canvas,0,0,sample.width,sample.height);
  const rgba=context.getImageData(0,0,sample.width,sample.height).data;
  for(let i=0;i<rgba.length;i+=4){
    if(rgba[i+3]&&(rgba[i]>12||rgba[i+1]>12||rgba[i+2]>12))return true;
  }
  return false;
}
function watchImage(){
  clearInterval(watchFrame);
  const deadline=performance.now()+6500;
  watchFrame=setInterval(()=>{
    if(frameSize&&hasVisibleImage()){
      clearInterval(watchFrame);
      status.textContent=(generic?'Экран VNC':'Экран Mac')+' · '+frameSize.width+' × '+frameSize.height;
      return;
    }
    if(performance.now()<deadline)return;
    clearInterval(watchFrame);
    if(apple&&recovery++===0){
      mode.value='reduced';rfb.ardQualityPreset='thousands';requestFrame();return;
    }
    status.textContent=frameSize?'Получен чёрный кадр. Выберите дисплей или другой режим в карточке устройства.':
      'Вход принят, но изображение не получено. Нажмите «Обновить экран» или смените режим подключения.';
  },350);
}
function requestFrame(){
  if(!rfb||refresh.disabled)return;
  frameSize=null;
  status.textContent='Запрашиваем полный кадр…';
  rfb.refreshFrame();watchImage();
}
if (!ticket || !window.isSecureContext || !crypto.subtle) {
  status.textContent=ticket?'Браузеру нужен доверенный HTTPS-сертификат панели.':'Откройте сеанс заново из Pi Control.';
} else {
  const socket=new URL('/api/platform/mac-rfb',location.href);
  socket.protocol='wss:';
  rfb=new MacRFB(document.getElementById('mac-screen'),socket.href,{shared:true,wsProtocols:['binary','pc-'+ticket]});
  rfb.scaleViewport=true;
  if(generic){mode.value='auto';mode.options[0].textContent='Несжатый режим';}
  if(apple){
    const displays=document.getElementById('mac-display');
    let displayInitialized=false;
    rfb.addEventListener('arddisplayinfo',({detail})=>{
      const list=(detail.displays||[]).filter(d=>Number.isInteger(d.id));
      if(!displayInitialized&&list.length){
        displayInitialized=true;
        if(list.length>1&&rfb.ardSelectedDisplay==null){
          rfb.ardSelectedDisplay=(list.find(d=>d.main)||list[0]).id;
        }
      }
      displays.replaceChildren(new Option('Все дисплеи','all'),...list.map((d,i)=>
        new Option((d.main?'Основной дисплей':'Дисплей '+(i+1))+' · '+d.w+' × '+d.h,String(d.id))));
      displays.value=rfb.ardSelectedDisplay==null?'all':String(rfb.ardSelectedDisplay);
      document.getElementById('mac-display-row').hidden=list.length<2;
    });
    displays.onchange=()=>{
      recovery=0;rfb.ardSelectedDisplay=displays.value==='all'?null:Number(displays.value);
      requestFrame();
    };
    mode.options[0].textContent='Стандартный ARD';
    mode.options[1].textContent='Автокачество ARD';
    mode.add(new Option('Совместимость · 16 бит','reduced'));
    mode.value='auto';
    rfb.ardQualityPreset='adaptive';
    const share=document.getElementById('mac-share-screen'),virtual=document.getElementById('mac-virtual-screen');
    rfb.addEventListener('ardsessionselect',event=>{
      virtual.disabled=!(event.detail.allowedCommands&4);
      share.disabled=!(event.detail.allowedCommands&3);
      status.textContent='Mac запрашивает тип сеанса.';
      if(!choice.open)choice.showModal();
    });
    share.onclick=()=>{choice.close();rfb.selectSessionType(1);};
    virtual.onclick=()=>{choice.close();rfb.selectSessionType(2);};
    document.getElementById('mac-stop-choice').onclick=()=>{choice.close();rfb.disconnect();};
    choice.addEventListener('cancel',()=>rfb.disconnect());
  }
  form.elements.username.value=query.get('username')||'';
  rfb.addEventListener('credentialsrequired',event=>{
    const needsUser=event.detail.types.includes('username');
    document.getElementById('mac-user-row').hidden=!needsUser;
    form.elements.username.required=needsUser;
    form.elements.password.value='';
    form.elements.password.required=true;
    if(!dialog.open)dialog.showModal();
    (needsUser&&!form.elements.username.value?form.elements.username:form.elements.password).focus();
    status.textContent='Mac запрашивает учётные данные.';
  });
  rfb.addEventListener('connect',()=>{
    fit.disabled=refresh.disabled=false;
    status.textContent='Вход принят · ждём изображение';
    watchImage();
  });
  rfb.addEventListener('mac-frame',event=>{
    frameSize=event.detail;
  });
  rfb.addEventListener('securityfailure',event=>{
    reason=event.detail.reason||'Mac отклонил вход.';
    status.textContent=reason;
  });
  rfb.addEventListener('disconnect',()=>{
    clearInterval(watchFrame);fit.disabled=refresh.disabled=true;
    if(dialog.open)dialog.close();
    if(choice.open)choice.close();
    form.elements.password.value='';
    status.textContent=reason||'Соединение закрыто. Повторите вход из карточки Mac.';
  });
}
refresh.onclick=()=>{recovery=0;requestFrame();};
mode.onchange=()=>{
  recovery=0;
  if(apple&&rfb)rfb.ardQualityPreset={auto:'adaptive',compat:'millions',reduced:'thousands'}[mode.value];
  if(!refresh.disabled)requestFrame();
};
form.onsubmit=event=>{
  event.preventDefault();
  rfb.sendCredentials({username:form.elements.username.value,password:form.elements.password.value});
  form.elements.password.value='';
  dialog.close();
  status.textContent='Проверяем учётные данные на Mac…';
};
document.getElementById('mac-cancel').onclick=()=>{dialog.close();rfb?.disconnect();};
dialog.addEventListener('cancel',()=>rfb?.disconnect());'''
