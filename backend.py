"""
PlannerTaTe — Flask backend для LiteGraph frontend.
Отдаёт статику фронтенда + HTTP API:
  GET  /api/load   -> вернуть saved graph.json
  POST /api/save   -> сохранить graph JSON
  POST /api/notify -> отправить уведомление (Telegram / VK Max)

Запуск:  python backend.py
Затем открыть в браузере: http://localhost:5001
"""
import os
import json
import sys
import hmac
import time
import ctypes
if sys.platform == "win32":
    import ctypes.wintypes
import secrets
import socket
import subprocess
import hashlib
import glob
import shutil
import threading
import queue
import urllib.request
from flask import Flask, request, jsonify, send_from_directory, Response, send_file, redirect

# --- Где что лежит (нужно для собранного PlannerTaTe.exe, 03.10.26) --------------------------
# Программа работает и из исходников (python backend.py), и как один собранный файл. Собранный
# распаковывает свой код во временную папку, поэтому:
#   * неизменяемые части (собранный сайт, диалог выбора файла) читаются ИЗ СБОРКИ — RES_DIR;
#   * записываемые файлы (граф, ключ, лицензия, состояние) лежат РЯДОМ С ПРОГРАММОЙ, а если туда
#     писать нельзя (exe положили в Program Files) — в папку пользователя (%APPDATA%\PlannerTaTe).
FROZEN = bool(getattr(sys, "frozen", False))
PROG_DIR = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))
RES_DIR = getattr(sys, "_MEIPASS", None) or PROG_DIR


def _writable(folder):
    """Можно ли писать в папку. os.access на Windows врёт, поэтому пробуем создать файл."""
    probe = os.path.join(folder, ".plannertate_probe")
    try:
        with open(probe, "w", encoding="utf-8") as f:
            f.write("1")
        os.remove(probe)
        return True
    except OSError:
        return False


def _data_dir():
    """Папка с данными (граф, ключ, лицензия).

    Из исходников — сам проект (как было всегда). У собранной программы — папка пользователя:
    иначе рядом с exe на рабочем столе появлялись бы graph.json и access_key.txt. Можно задать
    свою папку переменной PLANNERTATE_DATA (нужно для проверок рядом с рабочим приложением).
    """
    forced = os.environ.get("PLANNERTATE_DATA")
    if forced:
        os.makedirs(forced, exist_ok=True)
        return forced
    if not FROZEN and _writable(PROG_DIR):
        return PROG_DIR
    d = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "PlannerTaTe")
    os.makedirs(d, exist_ok=True)
    return d


BASE_DIR = _data_dir()
app = Flask(__name__, static_folder=os.path.join(RES_DIR, 'frontend', 'dist'), static_url_path='')
GRAPH_FILE = os.path.join(BASE_DIR, 'graph.json')
LICENSE_FILE = os.path.join(BASE_DIR, 'license.json')   # флаг «лицензия оплачена» — переживает перезапуск

# --- Тема оформления компьютера для телефона (03.10.26, просьба Ярослава) --------------------
# Тема выбирается в браузере компьютера и лежит в его localStorage — телефону её не видно.
# Поэтому компьютер сообщает выбранную тему серверу, а телефон забирает её при синхронизации
# и открывает планировщик в той же теме. Файл рядом с graph.json, как остальные настройки.
UI_FILE = os.path.join(BASE_DIR, 'ui_state.json')

# --- Ключ доступа для сети (03.10.26, просьба Ярослава) ------------------------------------
# Сервер слушает 0.0.0.0, чтобы с ним работал телефон, поэтому раньше любой в той же сети
# мог прочитать и перезаписать граф (проверено: /api/load отдавал все карточки, /api/save
# был открыт на запись). Теперь: со СВОЕГО компьютера (127.0.0.1) — свободно; из сети —
# обязателен ключ: заголовок X-Plannertate-Key, ссылка ?key=... или кука после входа по форме.
KEY_FILE = os.path.join(BASE_DIR, 'access_key.txt')
KEY_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'   # без похожих 0/O и 1/I/L — ключ диктуют руками
KEY_LEN = 10
_bad_attempts = {}          # ip -> список времён отказов (для журнала, без блокировок)

# --- Новый пользователь: свой адрес в сети и установка приложения на телефон (03.10.26) -------
# Просьба Ярослава: у другого человека вайфай другой, поэтому адрес зашивать нельзя — компьютерная
# часть сама определяет свой адрес в сети, показывает ссылку и QR, а ключ выводит на экран.
PORT = int(os.environ.get("PLANNERTATE_PORT") or 5001)
PHONE_SEEN_FILE = os.path.join(BASE_DIR, 'phone_prompt.json')    # «Позже» в окне установки
# Приложение телефона: свежее рядом с программой (можно подменить, не пересобирая), иначе — то,
# что зашито в сборку.
APK_LOCAL = os.path.join(PROG_DIR, 'app', 'PlannerTaTe.apk')
APK_IN_BUILD = os.path.join(RES_DIR, 'app', 'PlannerTaTe.apk')
APK_DEV = os.path.join(os.path.expanduser("~"), "Projects", "PlannerTaTePhone",
                       "app", "build", "outputs", "apk", "debug", "app-debug.apk")
KEY_EXISTED = os.path.exists(KEY_FILE)     # до первого запуска ключа нет — это и есть признак


def _local_ips():
    """Все IPv4-адреса этого компьютера (включая VPN-адаптеры)."""
    ips = []
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip and not ip.startswith('127.'):
                ips.append(ip)
    except OSError:
        pass
    return ips


_NET_CACHE = {"at": 0.0, "data": None}


def _net_addresses():
    """Адреса компьютера с разбором: какой годится для КАБЕЛЯ (USB-модем), какой — для сети.

    Зачем (просьба Ярослава 04.10.26): у нового пользователя может не быть Wi-Fi, и тогда
    телефон подключается кабелем в режиме «USB-модем». У компьютера появляется отдельный
    адаптер (Remote NDIS / USB Ethernet) со своим адресом — именно его и надо показать в
    инструкции «Нет Wi-Fi». Разбор делаем одним вызовом PowerShell (описание адаптера иначе
    не узнать) и кэшируем на 5 секунд, чтобы не тормозить страницу.
    """
    now = time.time()
    if _NET_CACHE["data"] and now - _NET_CACHE["at"] < 5:
        return _NET_CACHE["data"]
    pairs = []
    if os.name == "nt":
        ps = ("Get-NetIPAddress -AddressFamily IPv4 | "
              "Where-Object { $_.IPAddress -notlike '127.*' } | ForEach-Object { "
              "$a = Get-NetAdapter -InterfaceIndex $_.InterfaceIndex -ErrorAction SilentlyContinue; "
              "'{0}|{1}' -f $_.IPAddress, ($a.InterfaceDescription) }")
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                               capture_output=True, text=True, timeout=8,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            for line in (r.stdout or "").splitlines():
                line = line.strip()
                if "|" in line:
                    ip, _, desc = line.partition("|")
                    ip, desc = ip.strip(), desc.strip()
                    if ip and not ip.startswith("127."):
                        pairs.append((ip, desc))
        except Exception as e:
            print("[сеть] не смог опросить адаптеры:", e, file=sys.stderr, flush=True)
    if not pairs:                                   # без PowerShell — только адреса
        pairs = [(ip, "") for ip in _local_ips()]
    cable, main, vpn = "", "", []
    for ip, desc in pairs:
        d = desc.lower()
        if ("ndis" in d) or ("usb" in d and "ethernet" in d):
            if not cable:
                cable = ip
        elif any(k in d for k in ("vpn", "wireguard", "tailscale", "zerotier", "openvpn", "tap-")):
            vpn.append(ip)
        elif not main:
            main = ip
    if not main:                                    # остались только кабель/VPN — берём любой
        for ip, _d in pairs:
            if ip != cable:
                main = ip
                break
    # "pairs" — полный список (адрес, описание адаптера): нужен _lan_ip(), чтобы отбросить
    # виртуальные адаптеры по описанию, а не только по ключевым словам VPN (17.10.26)
    data = {"cable": cable, "main": main or (pairs[0][0] if pairs else "127.0.0.1"),
            "vpn": vpn, "pairs": pairs}
    _NET_CACHE.update(at=now, data=data)
    return data


# Адреса, до которых телефон из Wi-Fi достучаться не может в принципе: петлобак, адрес без
# DHCP (link-local) и адрес раздачи интернета Windows (ICS / мобильный хот-спот).
_LAN_BAD_PREFIXES = ('127.', '169.254.', '192.168.137.')
# Описания адаптеров-«недомашних»: туннели и виртуальные адаптеры. Берём из описания, а не
# только из диапазона, потому что у VPN бывает адрес и вида 192.168.x, а у Hyper-V — 172.x.
_LAN_BAD_HINTS = ('vpn', 'wireguard', 'tailscale', 'zerotier', 'openvpn', 'tap-',
                  'wi-fi direct', 'wifi direct', 'virtual adapter', 'bluetooth',
                  'vethernet', 'hyper-v', 'loopback', 'wan miniport', 'ppp')


def _udp_probe_ip():
    """Адрес, с которым ОС сама пошла бы наружу (UDP-сокет ничего не отправляет)."""
    for probe in (('8.8.8.8', 80), ('192.168.0.1', 80), ('10.0.0.1', 80)):
        sk = None
        try:
            sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sk.settimeout(0.2)
            sk.connect(probe)
            ip = sk.getsockname()[0]
            if ip and not ip.startswith('127.'):
                return ip
        except OSError:
            pass
        finally:
            if sk is not None:
                try:
                    sk.close()
                except OSError:
                    pass
    return None


def _lan_ip():
    """Свой адрес в ДОМАШНЕЙ сети — по нему телефон находит компьютер.

    04.10.26 (нашёл Ярослав): на компьютере может быть поднят VPN (AdGuard), и тогда «адрес
    по умолчанию» — это адрес туннеля (172.16.x.x), до которого телефон в Wi-Fi не достучится.
    Поэтому сначала берём обычные домашние диапазоны: 192.168.x → 10.x → 172.16-31.x, и только
    если ничего из этого нет — адрес туннеля. Наружу ничего не уходит: UDP-сокет лишь
    «подключается», чтобы ядро показало исходящий адрес, пакет при этом не отправляется.

    17.10.26 (разбор «на другом компьютере телефон не достучался до адреса из QR»): раньше
    главный выбор делался по ПЕРВОМУ адаптеру в порядке PowerShell (nets["main"]), а порядок
    этот ничем не защищён. Первым может встать виртуальный адаптер (Hyper-V / vEthernet,
    Wi-Fi Direct, Bluetooth PAN), адрес раздачи Windows 192.168.137.1 или адрес без DHCP
    169.254.x — телефон до него не дойдёт, и QR ведёт в никуда. Поэтому теперь:
      • мусорные диапазоны (127.*, 169.254.*, 192.168.137.*) и адаптеры-туннели/виртуальные
        (по описанию) отбрасываются сразу;
      • из оставшихся берётся обычный домашний диапазон (192.168 → 10 → 172.16-31), а при
        равных — адрес, которым ОС сама пошла бы наружу (он точно маршрутизируемый);
      • «main» из разбора адаптеров — только если вообще ничего подходящего не нашлось.
    """
    udp = _udp_probe_ip()
    cands = [ip for ip in dict.fromkeys(_local_ips() + ([udp] if udp else []))
             if ip and not ip.startswith('127.')]

    def _rank(ip):
        if ip.startswith('192.168.'):
            return 0
        if ip.startswith('10.'):
            return 1
        if ip.startswith('172.'):
            try:
                if 16 <= int(ip.split('.')[1]) <= 31:
                    return 2
            except (IndexError, ValueError):
                pass
        return 3

    try:
        nets = _net_addresses()
    except Exception:
        nets = {}
    # адреса, до которых телефон из Wi-Fi не достучится: туннели + виртуальные адаптеры
    bad = set(nets.get("vpn") or [])
    for ip, desc in (nets.get("pairs") or []):
        d = (desc or "").lower()
        if any(k in d for k in _LAN_BAD_HINTS):
            bad.add(ip)

    def _ok(ip):
        return bool(ip) and not ip.startswith(_LAN_BAD_PREFIXES) and ip not in bad

    good = [ip for ip in cands if _ok(ip)]
    if good:
        return sorted(good, key=lambda ip: (_rank(ip), 0 if ip == udp else 1))[0]

    if nets.get("main"):                            # ничего подходящего — прежний порядок
        return nets["main"]
    if cands:
        return sorted(cands, key=_rank)[0]
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith('127.'):
            return ip
    except OSError:
        pass
    return '127.0.0.1'


def _apk_file():
    """Файл приложения: рядом с программой, иначе внутри сборки, иначе собранный в проекте."""
    for cand in (APK_LOCAL, APK_IN_BUILD, APK_DEV):
        if os.path.exists(cand):
            return cand
    return APK_LOCAL


def _phone_seen():
    """Показывали ли уже окно «Установить приложение на телефон»."""
    try:
        with open(PHONE_SEEN_FILE, encoding='utf-8') as f:
            return bool(json.load(f).get('seen'))
    except (OSError, ValueError):
        return False


def _access_key():
    """Ключ из access_key.txt; при первом запуске создаём и печатаем в консоль."""
    try:
        with open(KEY_FILE, encoding='utf-8') as f:
            key = f.read().strip()
        if key:
            return key
    except OSError:
        pass
    key = ''.join(secrets.choice(KEY_ALPHABET) for _ in range(KEY_LEN))
    try:
        with open(KEY_FILE, 'w', encoding='utf-8') as f:
            f.write(key + '\n')
        print('[key] создан ключ доступа для сети:', key, file=sys.stderr, flush=True)
    except OSError as e:
        print('[key] не смог записать access_key.txt:', e, file=sys.stderr, flush=True)
    return key


def _client_key():
    return (request.headers.get('X-Plannertate-Key')
            or request.args.get('key')
            or request.cookies.get('plannertate_key')
            or '')


def _is_local():
    return request.remote_addr in ('127.0.0.1', '::1')


def _note_bad_attempt():
    ip = request.remote_addr or '?'
    now = time.time()
    arr = [t for t in _bad_attempts.get(ip, []) if now - t < 600]
    arr.append(now)
    _bad_attempts[ip] = arr
    if len(arr) % 5 == 0:
        print(f'[key] отказ в доступе ({len(arr)} за 10 мин) с {ip}', file=sys.stderr, flush=True)


def _key_page(message=''):
    """Страница входа: ввести ключ один раз, дальше браузер носит куку."""
    nxt = request.args.get('next') or '/'
    if not nxt.startswith('/'):
        nxt = '/'
    html = f"""<!doctype html><html lang="ru"><meta charset="utf-8">
<title>PlannerTaTe — ключ доступа</title>
<style>body{{font-family:system-ui,Segoe UI,sans-serif;background:#16181f;color:#eef;margin:0;
display:flex;align-items:center;justify-content:center;height:100vh}}form{{background:#22242e;
padding:28px 32px;border-radius:14px;box-shadow:0 10px 30px #0008;min-width:300px}}
h1{{font-size:17px;margin:0 0 6px}}p{{color:#9aa2b5;font-size:13px;margin:0 0 14px;line-height:1.4}}
input{{width:100%;box-sizing:border-box;padding:11px 12px;border-radius:9px;border:1px solid #3a3d4a;
background:#1b1d25;color:#eef;font-size:16px;letter-spacing:3px;text-transform:uppercase}}
button{{margin-top:12px;width:100%;padding:11px;border:0;border-radius:9px;cursor:pointer;
font-size:14px;font-weight:700;color:#fff;background:linear-gradient(180deg,#ffa53c,#f08019)}}</style>
<form method="post" action="/__key"><h1>PlannerTaTe</h1>
<p>{message or 'Введите ключ доступа. Он лежит в файле access_key.txt рядом с graph.json'}</p>
<input name="key" autofocus autocomplete="off" autocapitalize="characters" spellcheck="false">
<input type="hidden" name="next" value="{nxt}"><button>Войти</button></form></html>"""
    return Response(html, status=401, mimetype='text/html')


@app.before_request
def _net_guard():
    if _is_local():
        return None                                  # свой компьютер — как раньше, без ключа
    # Раздача приложения открыта для всех (03.10.26, просьба Ярослава): в самом APK ключа нет,
    # ключ вводится один раз в приложении, поэтому скачать установщик можно без пароля.
    if request.path in ('/apk', '/ping'):
        return None
    want = _access_key()
    got = _client_key()
    if got and hmac.compare_digest(str(got), str(want)):
        return None                                  # ключ верный (заголовок, ссылка или кука)
    if request.method == 'POST' and request.path == '/__key':
        entered = (request.form.get('key') or '').strip().upper()
        if hmac.compare_digest(entered, want):
            nxt = request.form.get('next') or '/'
            if not nxt.startswith('/'):
                nxt = '/'
            resp = redirect(nxt)
            resp.set_cookie('plannertate_key', want, httponly=True, samesite='Lax', max_age=60 * 60 * 24 * 365)
            return resp
        _note_bad_attempt()
        return _key_page('Ключ не подошёл — попробуй ещё раз.')
    _note_bad_attempt()
    return _key_page()


@app.after_request
def _remember_key(resp):
    """Ключ пришёл ссылкой ?key=... — запоминаем куку, чтобы страница работала целиком."""
    # Иришка 23.10.26: страницу НЕ кэшируем. Иначе после обновления приложения браузер
    # показывает старый интерфейс (Ярослав ловил «меню не в той точке» на старой странице).
    try:
        if resp.mimetype == 'text/html':
            resp.headers['Cache-Control'] = 'no-store, must-revalidate'
            resp.headers['Pragma'] = 'no-cache'
            resp.headers['Expires'] = '0'
    except Exception:
        pass
    if not _is_local() and request.args.get('key'):
        want = _access_key()
        if hmac.compare_digest(str(request.args['key']), str(want)) and not request.cookies.get('plannertate_key'):
            resp.set_cookie('plannertate_key', want, httponly=True, samesite='Lax', max_age=60 * 60 * 24 * 365)
    return resp



# --- Настройки уведомлений (замените на реальные значения) ---
CONFIG = {
    "telegram": {  # Telegram Bot API
        "bot_token": os.environ.get("TG_BOT_TOKEN", ""),   # токен бота из @BotFather
        "chat_id": os.environ.get("TG_CHAT_ID", ""),        # кому отправлять
        "enabled": False,
    },
    "vkmax": {        # VK Max (dev.max.ru Bot API)
        "api_token": os.environ.get("VKMAX_API_TOKEN", ""),  # токен из dev.max.ru
        "endpoint": "https://max.ru/api/v1/messages/send",
        "enabled": False,
    },
}


def _send_telegram(text):
    cfg = CONFIG["telegram"]
    if not cfg["enabled"] or not cfg["bot_token"]:
        return ("off", f"Telegram бот не настроен (TG_BOT_TOKEN)")
    import urllib.request
    url = f"https://api.telegram.org/bot{cfg['bot_token']}/sendMessage"
    payload = json.dumps({"chat_id": cfg["chat_id"], "text": text}).encode()
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = json.loads(resp.read().decode())
    return ("ok", "") if data.get("ok") else ("err", data.get("description", ""))


def _send_vkmax(text):
    cfg = CONFIG["vkmax"]
    if not cfg["enabled"] or not cfg["api_token"]:
        return ("off", f"VK Max API не настроен (VKMAX_API_TOKEN)")
    import urllib.request
    req = urllib.request.Request(cfg["endpoint"], data=json.dumps({"text": text}).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": cfg["api_token"]})
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = json.loads(resp.read().decode())
    return ("ok", "") if data.get("status") in (True, "ok") else ("err", str(data))


# --- Напоминания: уведомление на компьютере (Windows) -------------------------------------
# Просьба Ярослава 01.10.26: напоминание с каналом «На компьютере» должно само показать
# уведомление Windows в срок. Показывает backend.py, поэтому работает и когда браузер закрыт
# (нужно, чтобы был запущен backend.py). Повторения бесконечные (решение Ярослава 01.10.26):
# у напоминания есть только время и частота, конца у серии нет; «однократно» прозвучит один раз
# и больше не напомнит — карточка при этом остаётся на холсте.
STATE_FILE = os.path.join(BASE_DIR, "notify_state.json")   # что уже прозвучало: {"<id>": "ГГГГ-ММ-ДД ЧЧ:ММ"}
TICK_SECONDS = 20          # как часто проверяем время
# Если backend.py был выключен, догоняем напоминание в пределах этого окна (просьба Ярослава
# 29.11.26). Было 10 минут: включаешь компьютер в 10:15 — напоминание в 10:00 молча пропадало.
# Теперь окно 3 часа: опоздавшее показывается с пометкой «было в 10:00».
CATCHUP_MINUTES = 180
# С какого опоздания пишем пометку «было в ...» (в минутах). Меньшие опоздания — обычный вид,
# чтобы тикающая раз в 20 секунд проверка не печатала «было в» на точном срабатывании.
LATE_NOTE_MINUTES = 2

WEEKDAYS = {0, 1, 2, 3, 4}   # понедельник = 0 (datetime.weekday())

import datetime as _dt
import threading as _th
import time as _time


def _parse_date(v):
    try:
        return _dt.date.fromisoformat(str(v or "").strip())
    except Exception:
        return None


def _parse_time(v):
    txt = str(v or "").strip()
    if ":" not in txt:
        return None
    hh, _, mm = txt.partition(":")
    try:
        hh, mm = int(hh), int(mm)
    except Exception:
        return None
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return None
    return _dt.time(hh, mm)


def _matches_repeat(due, repeat, day):
    """Попадает ли день `day` в серию напоминания (серия бесконечная — см. шапку блока)."""
    if day < due:
        return False
    r = (repeat or "once").lower()
    if r in ("once", "однократно"):
        return day == due
    if r == "daily":
        return True
    if r == "weekly":
        return (day - due).days % 7 == 0
    if r == "weekdays":
        return day.weekday() in WEEKDAYS
    if r == "monthly":
        # то же число месяца; если в месяце столько дней нет — последний день месяца
        last = (day.replace(day=28) + _dt.timedelta(days=4)).replace(day=1) - _dt.timedelta(days=1)
        return day.day == min(due.day, last.day)
    if r == "yearly":
        # тот же день и месяц каждый год (Ярослав 29.11.26). Год создания не важен: серия
        # бесконечная. 29 февраля в невисокосные годы — 28-е, как у месячного 31-го.
        last = (day.replace(day=28) + _dt.timedelta(days=4)).replace(day=1) - _dt.timedelta(days=1)
        return day.month == due.month and day.day == min(due.day, last.day)
    return False


def due_reminders(nodes, state, now, catchup_minutes=CATCHUP_MINUTES):
    """Кому пора показать уведомление. Чистая функция — без файлов и без показа: её и проверяем.

    Возвращает список словарей: id, когда (datetime), заголовок, описание, опоздание в минутах.
    Смотрим ТОЛЬКО сегодняшний день: если backend.py был выключен сутки, старые напоминания
    не вываливаются пачкой, а тихо пропускаются. Внутри сегодняшнего дня догоняем опоздавшие
    в пределах catchup_minutes (по умолчанию 3 часа) и помечаем их в late_minutes.
    """
    out = []
    today = now.date()
    for n in nodes or []:
        if (n.get("kind") or "task") != "notify":
            continue
        due = _parse_date(n.get("due"))
        t = _parse_time(n.get("remindTime"))
        if not due or not t:
            continue
        if not _matches_repeat(due, n.get("repeatMode"), today):
            continue
        when = _dt.datetime.combine(today, t)
        if when > now:
            continue                                     # ещё не время
        if (now - when) > _dt.timedelta(minutes=catchup_minutes):
            continue                                     # время прошло, пока backend был выключен
        if state.get(str(n.get("id"))) == when.strftime("%Y-%m-%d %H:%M"):
            continue                                     # это срабатывание уже прозвучало
        if "pc" not in (n.get("channels") or []):
            continue                                     # канал «На компьютере» не выбран
        out.append({"id": n.get("id"), "when": when, "title": str(n.get("title") or "").strip(),
                    "description": str(n.get("description") or "").strip(),
                    "late_minutes": int((now - when).total_seconds() // 60)})
    out.sort(key=lambda r: r["when"])
    return out


def _show_toast(title, msg):
    """Уведомление Windows. Если winotify недоступен — не падаем, а жалуемся в консоль."""
    try:
        from winotify import Notification, audio
        toast = Notification(app_id="PlannerTaTe", title=title, msg=msg, duration="long")
        toast.set_audio(audio.Default, loop=False)
        toast.show()
        return True, ""
    except Exception as e:
        return False, str(e)


def _load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_state(state):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print("[напоминания] не смог сохранить состояние:", e)


# --- Защита от затирания чужих карточек (03.11.26) ------------------------------------------
# Страница держит граф в памяти и присылает его целиком. Если между её загрузкой и сохранением
# карточку создали другие (телефон через /api/task/add, другая вкладка, MCP), в присланном графе
# её нет — и сохранение её стирало. 03.11.26 так пропали две карточки с телефона (Koroko.ru и
# «Игра механника»): их приняли в 18:28, а автосохранение вкладки, открытой раньше, снесло их в
# 19:45. Теперь страница присылает baseIds — номера карточек, которые она видела при загрузке.
# Карточка, которой нет в присланном графе и которой не было в baseIds, появилась ПОЗЖЕ: её
# возвращаем вместе со связями. Карточка из baseIds, которой нет в графе, — осознанное удаление,
# его пропускаем (иначе удаление карточек с компьютера перестало бы работать).
def _keep_foreign_nodes(data, base_ids):
    """Вернуть в граф карточки, появившиеся после загрузки страницы. Возвращает (граф, сколько)."""
    if base_ids is None:
        return data, 0                      # старая страница без baseIds — ведём себя как раньше
    nodes = data.get("nodes")
    if not isinstance(nodes, list):
        return data, 0
    try:
        with open(GRAPH_FILE, encoding="utf-8") as f:
            disk = json.load(f)
    except Exception:
        return data, 0
    have = {n.get("id") for n in nodes}
    kept_ids = set()
    for n in disk.get("nodes") or []:
        if not isinstance(n, dict):
            continue
        nid = n.get("id")
        if nid in have or nid in base_ids:
            continue
        nodes.append(n)
        have.add(nid)
        kept_ids.add(nid)
    if not kept_ids:
        return data, 0
    links = data.get("links")
    if isinstance(links, dict):
        links = list(links.values())
    if not isinstance(links, list):
        links = []
    have_link = {l[0] for l in links if isinstance(l, list) and l}
    for l in disk.get("links") or []:
        if not isinstance(l, list) or len(l) < 5 or l[0] in have_link:
            continue
        # Возвращаем только связи вернувшихся карточек: связь между двумя «своими» карточками,
        # которую пользователь сознательно убрал, возвращать нельзя.
        if l[1] not in kept_ids and l[3] not in kept_ids:
            continue
        if l[1] not in have or l[3] not in have:
            continue                        # второй конец тоже удалён — линия не нужна
        links.append(l)
        have_link.add(l[0])
        src = next((n for n in nodes if n.get("id") == l[1]), None)
        if src is not None:
            outs = src.get("outputs") or []
            if outs:
                cur = outs[0].get("links")
                cur = list(cur) if isinstance(cur, list) else []
                if l[0] not in cur:
                    cur.append(l[0])
                outs[0]["links"] = cur
        dst = next((n for n in nodes if n.get("id") == l[3]), None)
        if dst is not None:
            ins = dst.get("inputs") or []
            if ins and not ins[0].get("link"):
                ins[0]["link"] = l[0]
    data["links"] = links
    print("[граф] вернул карточки, о которых вкладка не знала: %s"
          % ", ".join(str(i) for i in sorted(kept_ids)))
    return data, len(kept_ids)


# --- Запись графа: атомарно, со страховкой и с защитой от «схлопывания» (07.10.26) ----------
# Раньше автосохранение приложения писало graph.json напрямую: сбой в момент записи портил
# файл, а случайный пустой граф (баг страницы, пустая вкладка) за 600 мс затирал весь план.
# Теперь любая запись графа идёт через _write_graph: временный файл + os.replace (файл либо
# старый, либо новый — полуслоя не бывает), и мы не сохраняем граф, в котором карточек
# внезапно стало сильно меньше, чем на диске.
# 10.10.26 (просьба Ярослава): АВТОМАТИЧЕСКИЕ резервные копии при сохранении ОТКЛЮЧЕНЫ —
# копии делаются только вручную (кнопка в сайдбаре /api/backup или команда backup_graph).
GRAPH_SHRINK_MIN = 8            # на графе меньше столько карточек — защиту не включаем
GRAPH_SHRINK_RATIO = 0.5        # автосохранение отклоняем, если карточек стало меньше половины


# --- Номера связей и карточек: счётчики не должны отставать (14.11.26) ----------------------
# Причина жалобы «карточка связалась с совсем другой»: LiteGraph выдаёт номер новой связи как
# ++graph.last_link_id и НЕ проверяет, занят ли он. Страница присылает свой счётчик — он
# отстаёт, если связи успели создать другое окно, телефон или MCP. /api/save писал счётчик
# как есть, и следующая связь получала номер уже существующей, молча затирая её в
# graph.links. Номера в портах (inputs[].link / outputs[].links) при этом оставались прежними —
# линия рисовалась «от» одной карточки «к» совсем другой.
# Правило: в файле счётчик ВСЕГДА равен максимуму по факту, а совпадение номера с другой
# связью разруливается при сохранении: старая связь возвращается, новая получает свободный.
def _plain_links(data):
    """Список связей графа (LiteGraph хранит их объектом, в файле — массивом)."""
    links = (data or {}).get("links")
    if isinstance(links, dict):
        links = list(links.values())
    return links if isinstance(links, list) else []


def _refresh_counters(data):
    """last_node_id / last_link_id = максимум по факту (номера устройств не учитываем).

    Без этого вкладка с устаревшим счётчиком создавала связь с занятым номером — и старая
    связь исчезала под новой (найдено по живому графу 14.11.26: связь 364 «Изумрудный город →
    Фонтан забвения» оказалась связью «Персонажи → Питомцы»).
    """
    nodes = (data or {}).get("nodes") or []
    ids = [int(n.get("id") or 0) for n in nodes if int(n.get("id") or 0) < PHONE_ID_BASE]
    data["last_node_id"] = max(ids) if ids else 0
    lids = [int(l[0]) for l in _plain_links(data)
            if isinstance(l, list) and l and int(l[0] or 0) < PC_LINK_LIMIT]
    data["last_link_id"] = max(lids) if lids else 0
    return data


def _port_out_add(node, slot, lid):
    """Дописать номер связи в выход узла (зеркало для отрисовки линии)."""
    outs = node.get("outputs") or []
    if not outs:
        return
    if slot < 0 or slot >= len(outs):
        slot = 0
    cur = outs[slot].get("links")
    cur = list(cur) if isinstance(cur, list) else []
    if lid not in cur:
        cur.append(lid)
    outs[slot]["links"] = cur


def _port_out_swap(node, slot, old, new):
    """Заменить номер связи в выходе узла (старый номер мог быть переиспользован)."""
    outs = node.get("outputs") or []
    if not outs:
        return
    if slot < 0 or slot >= len(outs):
        slot = 0
    cur = outs[slot].get("links")
    cur = list(cur) if isinstance(cur, list) else []
    cur = [new if x == old else x for x in cur]
    if new not in cur:
        cur.append(new)
    outs[slot]["links"] = cur


def _port_in_swap(node, slot, old, new):
    """Заменить номер связи во входе узла — только в том слоте, куда она пришла."""
    ins = node.get("inputs") or []
    if 0 <= slot < len(ins) and ins[slot].get("link") == old:
        ins[slot]["link"] = new


def _fix_link_id_collisions(data):
    """Один номер связи — две разные связи. Возвращает (data, сколько перенумеровано).

    Присланный граф мог «проглотить» чужую связь: страница с устаревшим last_link_id дала
    новой связи номер существующей, и в её памяти graph.links[номер] перезаписался. В портах
    обеих карточек номер остался, в файле связь одна. Здесь возвращаем из файла связь, которую
    затёрли (если оба конца живы), и выдаём новой свободный номер.
    """
    try:
        with open(GRAPH_FILE, encoding="utf-8") as f:
            disk = json.load(f)
    except Exception:
        return data, 0
    disk_links = {}
    for l in disk.get("links") or []:
        if isinstance(l, list) and len(l) >= 5:
            try:
                disk_links[int(l[0])] = [int(l[0]), int(l[1]), int(l[2]), int(l[3]), int(l[4]),
                                         l[5] if len(l) > 5 else "*"]
            except (TypeError, ValueError):
                continue
    links = _plain_links(data)
    nodes = {}
    for n in data.get("nodes") or []:
        try:
            nodes[int(n.get("id"))] = n
        except (TypeError, ValueError):
            pass
    used, final = set(), set()
    for l in links:
        if isinstance(l, list) and l:
            try:
                used.add(int(l[0]))
            except (TypeError, ValueError):
                pass
    next_id = max([x for x in list(used) + [int(data.get("last_link_id") or 0)]
                   if x < PC_LINK_LIMIT] or [0])
    renamed = 0
    out = []
    for l in links:
        if not (isinstance(l, list) and len(l) >= 5):
            continue
        try:
            lid, o, oslot, t, tslot = int(l[0]), int(l[1]), int(l[2]), int(l[3]), int(l[4])
        except (TypeError, ValueError):
            continue
        link = [lid, o, oslot, t, tslot, l[5] if len(l) > 5 else "*"]
        dl = disk_links.get(lid)
        if dl and (dl[1], dl[3]) != (o, t):
            # Номер занят ДРУГОЙ связью: этой выдаём свободный, старую возвращаем из файла.
            next_id += 1
            new_id = next_id
            src, dst = nodes.get(o), nodes.get(t)
            if src is not None:
                _port_out_swap(src, oslot, lid, new_id)
            if dst is not None:
                _port_in_swap(dst, tslot, lid, new_id)
            link[0] = new_id
            renamed += 1
            used.discard(lid)
            if lid not in final and dl[1] in nodes and dl[3] in nodes:
                out.append(dl)
                final.add(lid)
                _port_out_add(nodes[dl[1]], dl[2], lid)
                ins = nodes[dl[3]].get("inputs") or []
                if 0 <= dl[4] < len(ins) and not ins[dl[4]].get("link"):
                    ins[dl[4]]["link"] = lid
        if link[0] in final:
            continue
        out.append(link)
        final.add(link[0])
    if renamed:
        data["links"] = out
        print("[граф] перенумеровано связей: %d (номера совпали с другими связями)" % renamed)
    return data, renamed


def _graph_node_count(data):
    n = (data or {}).get("nodes")
    return len(n) if isinstance(n, list) else 0



def _write_graph(data, force=False, tag="auto"):
    """Единственная точка записи графа. Возвращает (ok, ошибка).

    force=True — явное действие пользователя (сохранить/восстановить): пишем что бы там ни
    было. tag оставлен для совместимости вызовов (раньше попадал в имена копий).
    """
    try:
        _refresh_counters(data)          # счётчики = максимум по факту (см. пояснение выше)
        new_n = _graph_node_count(data)
        if not force and os.path.exists(GRAPH_FILE):
            try:
                with open(GRAPH_FILE, encoding="utf-8") as f:
                    old_n = _graph_node_count(json.load(f))
            except Exception:
                old_n = 0                            # файл повреждён — пустой граф не защищаем
            if old_n >= GRAPH_SHRINK_MIN and new_n < int(old_n * GRAPH_SHRINK_RATIO):
                print("[граф] сохранение отклонено: карточек %d вместо %d" % (new_n, old_n))
                return False, ("карточек стало %d вместо %d — сохранение отклонено, "
                               "в файле остался прежний граф" % (new_n, old_n))
        tmp = GRAPH_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, GRAPH_FILE)                  # подмена одним движением
        return True, ""
    except Exception as e:
        print("[граф] ошибка записи:", e)
        return False, str(e)


def load_graph_nodes():
    try:
        with open(GRAPH_FILE, encoding="utf-8") as f:
            return (json.load(f) or {}).get("nodes") or []
    except Exception:
        return []


def fire_due_reminders(now=None, dry_run=False):
    """Один проход: что пора — то и показываем. Возвращает список показанного."""
    now = now or _dt.datetime.now()
    nodes = load_graph_nodes()
    state = _load_state()
    fired = []
    for r in due_reminders(nodes, state, now):
        text = r["title"] or "Напоминание"
        msg = r["when"].strftime("%H:%M")
        # Догон (просьба Ярослава 29.11.26): напоминание прозвучало позже своего времени —
        # пишем «было в 10:00», чтобы было видно: это пропущенное, а не новое.
        if r.get("late_minutes", 0) >= LATE_NOTE_MINUTES:
            msg = "было в " + msg
        if r["description"]:
            msg += " · " + r["description"][:200]
        if not dry_run:
            ok, err = _show_toast("⏰ " + text, msg)
            if not ok:
                print("[напоминания] уведомление не показано:", err)
        state[str(r["id"])] = r["when"].strftime("%Y-%m-%d %H:%M")
        fired.append({"id": r["id"], "when": r["when"].strftime("%Y-%m-%d %H:%M"), "title": text})
        print(f"[напоминания] {'(проверка) ' if dry_run else ''}показано: {text} — {msg}")
    if fired and not dry_run:
        _save_state(state)
    return fired


def _reminder_loop():
    while True:
        try:
            fire_due_reminders()
        except Exception as e:
            print("[напоминания] ошибка:", e)
        _time.sleep(TICK_SECONDS)


def start_reminder_thread():
    t = _th.Thread(target=_reminder_loop, name="reminders", daemon=True)
    t.start()
    return t


# --- Routes ---
# Что показать, если файлов интерфейса нет на месте (30.11.26, баг Ярослава):
# приложение работало как один exe и распаковывало интерфейс в %TEMP%\_MEI…;
# чистка временных файлов удаляла эту папку, сервер отвечал пустым 404 и человек
# видел «страница не найдена» без объяснений. Теперь вместо 404 — понятная страница.
STALE_HTML = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<title>PlannerTaTe — нет файлов интерфейса</title>
<style>
 body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
      background:#12161f;color:#e8ecf4;font:15px/1.6 "Segoe UI",system-ui,sans-serif}
 .box{max-width:620px;padding:28px 32px;border:1px solid #2b3444;border-radius:14px;background:#171d29}
 h1{margin:0 0 12px;font-size:20px}
 p{margin:0 0 10px}
 ol{margin:10px 0 0 18px;padding:0}
 code{background:#0e1219;padding:2px 6px;border-radius:6px;font-size:13px}
 .muted{margin-top:16px;color:#8d99ad;font-size:13px}
</style></head><body><div class="box">
<h1>Не удалось показать интерфейс</h1>
<p>Файлы интерфейса PlannerTaTe пропали с диска: временную папку приложения
очистила Windows или антивирус. Задачи и настройки при этом целы — они хранятся отдельно,
в <code>%APPDATA%\\PlannerTaTe</code>.</p>
<p><strong>Что сделать:</strong></p>
<ol>
 <li>Закройте PlannerTaTe полностью: значок в трее → «Выход».</li>
 <li>Запустите приложение снова — файлы восстановятся сами.</li>
</ol>
<p class="muted">PlannerTaTe could not load its interface: the app's temporary folder was
cleaned by Windows or an antivirus. Your tasks are safe. Quit the app from the tray icon
and start it again — the files restore automatically.</p>
</div></body></html>"""


def _interface_missing():
    """True, если собранного интерфейса нет на диске (папку распаковки удалили)."""
    return not os.path.isfile(os.path.join(app.static_folder or "", "index.html"))


@app.route("/")
def index():
    if _interface_missing():
        return STALE_HTML, 503
    return send_from_directory(app.static_folder, "index.html")


@app.route("/<path:path>")
def static_files(path):
    if _interface_missing() and path in ("", "index.html"):
        return STALE_HTML, 503
    return send_from_directory(app.static_folder, path)


# --- Версия графа на диске (1.10, решение Ярослава 06.11.26) -------------------------
# Открытое окно держит граф в памяти, а карточки приходят мимо него: телефон и планшет
# пишут в phone_tasks.json (и в graph.json через /api/task/add), Hermes (MCP) правит
# graph.json напрямую, вторая вкладка сохраняет его же. Страница опрашивает ЭТУ подпись
# и сама подтягивает свежий граф — нажимать F5 больше не нужно.
def _graph_rev():
    """Дешёвая подпись состояния: mtime+size graph.json и списка задач устройств."""
    parts = []
    for p in (GRAPH_FILE, PHONE_TASKS_FILE):
        try:
            st = os.stat(p)
            parts.append("%x-%x" % (st.st_mtime_ns, st.st_size))
        except OSError:
            parts.append("-")
    return "r" + "-".join(parts)


# --- Одно окно: вторая вкладка только смотрит (просьба Ярослава 14.11.26) --------------------
# Причина: каждая вкладка держит свой граф в памяти и сохраняет его целиком. Два окна,
# открытые одновременно, давали две «правды» — и связи/карточки переезжали друг на друга.
# Теперь сервер выдаёт «аренду» первой вкладке; вторая получает отказ и переходит в просмотр.
# Освобождение — при закрытии вкладки (release); страховка от зависшей аренды — 10 минут.
_TAB_LOCK = threading.Lock()
_TAB_STATE = {"id": "", "seen": 0.0}
_TAB_STALE_SECONDS = 600.0


def _tab_owner_stale(now):
    """Аренда висит без подтверждений дольше страховки — считаем, что окно закрылось."""
    return (not _TAB_STATE["id"]) or (now - _TAB_STATE["seen"]) > _TAB_STALE_SECONDS


def _tab_claim(tid, force=False):
    now = time.monotonic()
    with _TAB_LOCK:
        cur = _TAB_STATE["id"]
        if cur and cur != tid and not force and not _tab_owner_stale(now):
            return {"ok": False, "owner": cur, "age": round(now - _TAB_STATE["seen"], 1)}
        _TAB_STATE["id"] = tid
        _TAB_STATE["seen"] = now
        return {"ok": True, "owner": tid, "age": 0.0}


@app.route("/api/tab/claim", methods=["POST"])
def api_tab_claim():
    """Первая вкладка становится главной; вторая получает ok:false и режим просмотра."""
    data = request.get_json(silent=True) or {}
    tid = str(data.get("tab") or "").strip()[:64]
    if not tid:
        return jsonify({"status": "error", "error": "нужен tab"}), 400
    return jsonify(_tab_claim(tid))


@app.route("/api/tab/take", methods=["POST"])
def api_tab_take():
    """«Работать здесь»: это окно забирает аренду, прежнее станет только просмотром."""
    data = request.get_json(silent=True) or {}
    tid = str(data.get("tab") or "").strip()[:64]
    if not tid:
        return jsonify({"status": "error", "error": "нужен tab"}), 400
    return jsonify(_tab_claim(tid, force=True))


@app.route("/api/tab/release", methods=["POST"])
def api_tab_release():
    """Вкладка закрывается — аренда сразу свободна, чтобы новое окно не ждало."""
    data = request.get_json(silent=True) or {}
    tid = str(data.get("tab") or "").strip()[:64]
    with _TAB_LOCK:
        if _TAB_STATE["id"] and _TAB_STATE["id"] == tid:
            _TAB_STATE["id"] = ""
            _TAB_STATE["seen"] = 0.0
    return jsonify({"status": "ok"})


@app.route("/api/rev", methods=["GET"])
def api_rev():
    """Версия графа на диске — крошечный ответ для авторазгрузки открытого окна.

    Ключ доступа не проверяем: наружу не уходит ничего, кроме хеша файла (тот же режим,
    что у /api/load и /ping), а телефонный WebView этот путь не перехватывает — страница
    на телефоне просто получает 404 и не трогает свой граф.

    14.11.26 (просьба Ярослава): здесь же «аренда» вкладки. Параметр ?tab=ID подтверждает,
    что окно живо; ответ tabMine=false означает, что граф сейчас пишет другое окно — это
    окно переходит в режим просмотра. Так два окна не могут одновременно менять связи.
    """
    tid = str(request.args.get("tab") or "").strip()[:64]
    mine = True
    if tid:
        now = time.monotonic()
        with _TAB_LOCK:
            if _TAB_STATE["id"] == tid:
                _TAB_STATE["seen"] = now
            elif _TAB_STATE["id"] and not _tab_owner_stale(now):
                mine = False
    return jsonify({"rev": _graph_rev(), "tabMine": mine, "tabOwner": _TAB_STATE["id"]})


@app.route("/api/load", methods=["GET"])
def api_load():
    if not os.path.exists(GRAPH_FILE):
        return jsonify({"status": "ok", "nodes": [], "links": []})
    try:
        with open(GRAPH_FILE, encoding="utf-8") as f:
            data = json.load(f)
        data, changed = _merge_phone_tasks(data)      # карточки, созданные на телефоне
        if changed:
            _write_graph(data, tag="phone_merge")
        return jsonify(data)
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


@app.route("/api/save", methods=["POST"])
def api_save():
    try:
        data = request.get_json(force=True)
    except Exception:
        return jsonify({"status": "error", "error": "invalid JSON"}), 400
    if not isinstance(data, dict):
        return jsonify({"status": "error", "error": "expected object"}), 400
    # Карточки, созданные на телефоне, не должны теряться, если приложение в браузере
    # сохраняет граф, не зная о них (оно держит граф в памяти).
    # force=1 — явное сохранение (Ctrl+S): пишем любой граф, даже «схлопнутый» (защита ниже).
    force = request.args.get("force") == "1"
    # baseIds — номера карточек, которые страница видела при загрузке (03.11.26): то, чего в её
    # графе нет и чего не было в baseIds, создали другие — такие карточки возвращаем (см. ниже).
    raw_base = data.pop("baseIds", None)
    base_ids = None
    if isinstance(raw_base, list):
        base_ids = set()
        for x in raw_base:
            try:
                base_ids.add(int(x))
            except (TypeError, ValueError):
                pass
    data, added = _merge_phone_tasks(data)
    data, kept = _keep_foreign_nodes(data, base_ids)
    # Номер связи мог совпасть с уже существующей (вкладка держала устаревший last_link_id):
    # старую связь возвращаем, новую перенумеровываем — иначе линия «переезжает» на другую карточку.
    data, renamed = _fix_link_id_collisions(data)
    ok, err = _write_graph(data, force=force)
    if not ok:
        return jsonify({"status": "error", "error": err}), 409
    _gc_image_blobs(data)
    return jsonify({"status": "ok", "kept": kept, "renamed": renamed, "rev": _graph_rev()})


# --- Картинки карточек: отдельные файлы, не data-URL в графе (07.10.26) ---------------------
# Раньше уменьшенный JPEG ехал внутри graph.json как data-URL: граф распухал, и каждое
# автосохранение пересылало все картинки заново. Теперь картинка кладётся один раз в папку
# blobs/ рядом с graph.json, а в карточке живёт короткая ссылка /images/<хэш>.jpg.
# Старые карточки с data-URL продолжают работать как есть.
IMAGES_DIR = os.path.join(BASE_DIR, "blobs")
_IMAGE_NAME_RE = r"^[0-9a-f]{8,64}\.(jpg|png|gif|webp)$"


def _image_refs(data):
    """Имена файлов blobs/, на которые ссылается граф (только наши /images/<имя>)."""
    import re as _re
    refs = set()
    for n in (data or {}).get("nodes") or []:
        img = str(n.get("image") or "")
        if img.startswith("/images/"):
            name = os.path.basename(img)
            if _re.match(_IMAGE_NAME_RE, name):
                refs.add(name)
    return refs


def _gc_image_blobs(data):
    """Удаляет файлы blobs/, на которые никто не ссылается (моложе суток не трогаем —
    карточка могла быть создана секунду назад и ещё не доехать до сервера)."""
    try:
        if not os.path.isdir(IMAGES_DIR):
            return
        refs = _image_refs(data)
        cutoff = time.time() - 24 * 3600
        for fn in os.listdir(IMAGES_DIR):
            if fn in refs:
                continue
            try:
                if os.path.getmtime(os.path.join(IMAGES_DIR, fn)) < cutoff:
                    os.remove(os.path.join(IMAGES_DIR, fn))
            except OSError:
                pass
    except Exception as e:
        print("[картинки] чистка не удалась:", e)


@app.route("/api/image/save", methods=["POST"])
def api_image_save():
    """Принять одну картинку карточки: сохранить в blobs/ и вернуть ссылку для графа."""
    f = request.files.get("file")
    if not f:
        return jsonify({"status": "error", "error": "нет файла"}), 400
    data = f.read()
    if not data or len(data) > 4 * 1024 * 1024:
        return jsonify({"status": "error", "error": "файл пустой или слишком большой"}), 400
    # Разрешаем только картинки, которые умеет рисовать сам браузер.
    head = data[:12]
    if not (head.startswith(b"\xff\xd8") or head.startswith(b"\x89PNG")
            or head[:4] in (b"GIF8",) or data[4:12] == b"WEBPVP"):
        return jsonify({"status": "error", "error": "это не картинка"}), 400
    ext = "jpg" if head.startswith(b"\xff\xd8") else (
          "png" if head.startswith(b"\x89PNG") else (
          "gif" if head[:4] == b"GIF8" else "webp"))
    name = hashlib.sha256(data).hexdigest()[:32] + "." + ext   # одинаковая картинка — один файл
    try:
        os.makedirs(IMAGES_DIR, exist_ok=True)
        path = os.path.join(IMAGES_DIR, name)
        if not os.path.exists(path):
            tmp = path + ".tmp"
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, path)
        return jsonify({"status": "ok", "url": "/images/" + name})
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


@app.route("/api/image/from_path", methods=["POST"])
def api_image_from_path():
    """Картинка с диска → в blobs/ (фон «Дома» из диалога выбора, 09.10.26).
    Путь даёт сам сервер (диалог pick_file), браузер его не отдаёт. Проверки те же,
    что у /api/image/save: только картинки, которые рисует браузер, не больше 4 МБ."""
    bad = _api_guard()
    if bad:
        return bad
    data = request.get_json(silent=True) or {}
    path = str(data.get("path") or "").strip()
    if not path or not os.path.isfile(path):
        return jsonify({"status": "error", "error": "файл не найден"}), 404
    try:
        if os.path.getsize(path) > 4 * 1024 * 1024:
            return jsonify({"status": "error", "error": "файл слишком большой"}), 400
        with open(path, "rb") as fh:
            data_b = fh.read()
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500
    head = data_b[:12]
    if not (head.startswith(b"\xff\xd8") or head.startswith(b"\x89PNG")
            or head[:4] in (b"GIF8",) or data_b[4:12] == b"WEBPVP"):
        return jsonify({"status": "error", "error": "это не картинка"}), 400
    ext = "jpg" if head.startswith(b"\xff\xd8") else (
          "png" if head.startswith(b"\x89PNG") else (
          "gif" if head[:4] == b"GIF8" else "webp"))
    name = hashlib.sha256(data_b).hexdigest()[:32] + "." + ext   # одинаковая картинка — один файл
    try:
        os.makedirs(IMAGES_DIR, exist_ok=True)
        p2 = os.path.join(IMAGES_DIR, name)
        if not os.path.exists(p2):
            tmp = p2 + ".tmp"
            with open(tmp, "wb") as fh:
                fh.write(data_b)
            os.replace(tmp, p2)
        return jsonify({"status": "ok", "url": "/images/" + name})
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


@app.route("/images/<name>")
def image_file(name):
    """Отдать картинку карточки из blobs/ (имя — хэш, путь к чужим файлам закрыт)."""
    import re as _re
    if not _re.match(_IMAGE_NAME_RE, name):
        return jsonify({"status": "error", "error": "неверное имя"}), 400
    if not os.path.isdir(IMAGES_DIR):
        return jsonify({"status": "error", "error": "нет картинок"}), 404
    return send_from_directory(IMAGES_DIR, name, max_age=86400)


@app.route("/api/notify", methods=["POST"])
def api_notify():
    try:
        data = request.get_json(force=True)
    except Exception:
        return jsonify({"status": "error", "error": "invalid JSON"}), 400
    channel = (data.get("channel") or "").lower()
    text = data.get("text", "")
    if not text.strip():
        return jsonify({"status": "error", "error": "empty message"})
    if channel in ("telegram", "tg"):
        status, err = _send_telegram(text)
        return jsonify({"status": status if status == "ok" else "error",
                        "error": err, "channel": "telegram"})
    elif channel in ("vkmax", "vk", "max"):
        status, err = _send_vkmax(text)
        return jsonify({"status": status if status == "ok" else "error",
                        "error": err, "channel": "vkmax"})
    return jsonify({"status": "error", "error": f"unknown channel: {channel}"})


@app.route("/api/reminders/due", methods=["GET"])
def api_reminders_due():
    """Что сейчас пора показать (без показа и без записи) — для проверок и отладки."""
    now = _dt.datetime.now()
    state = _load_state()
    rows = due_reminders(load_graph_nodes(), state, now)
    return jsonify({"status": "ok", "now": now.strftime("%Y-%m-%d %H:%M"), "count": len(rows),
                    "items": [{"id": r["id"], "when": r["when"].strftime("%Y-%m-%d %H:%M"),
                               "title": r["title"]} for r in rows]})


@app.route("/api/reminders/check", methods=["POST"])
def api_reminders_check():
    """Показать всё, что пора, прямо сейчас (кнопка «проверить» / ручной запуск)."""
    fired = fire_due_reminders()
    return jsonify({"status": "ok", "fired": fired})


# Адрес, на котором слушает сервер.
# 01.10.26 по просьбе Ярослава: открыли в домашнюю сеть, чтобы смотреть приложение
# с телефона в браузере (http://192.168.0.101:5001) — раньше было только 127.0.0.1,
# то есть с телефона достучаться было нельзя. Если доступ с телефона не нужен или
# мешает, запусти с PLANNERTATE_HOST=127.0.0.1. Внимание: с 0.0.0.0 приложение доступно
# любому в этой Wi-Fi (у API нет пароля) — поэтому в брандмауэре правило открыто
# только для локальной подсети.
BIND_HOST = os.environ.get("PLANNERTATE_HOST", "0.0.0.0")


@app.route("/api/reminders/export", methods=["GET"])
def api_reminders_export():
    """Расписание срабатываний для телефона (см. reminder_schedule)."""
    try:
        return jsonify(reminder_schedule())
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


@app.route("/api/devices", methods=["GET"])
def api_devices():
    """Устройства для уведомлений на этом компьютере (29.11.26).

    Телефон забирает список при синхронизации и даёт выбрать, какое он устройство:
    раньше выбор был жёстким «Смартфон/Планшет», а теперь к ним добавляются
    пользовательские устройства (id d3, d4, …; type = phone/tablet для значка).
    """
    try:
        nodes = load_graph_nodes()
        devs = _device_tiles(nodes)
        out = []
        for d in devs:
            # Подписи для phone/tablet телефон переводит сам (локализация на его стороне).
            out.append({"id": d["id"], "type": d["type"], "name": d["name"]})
        return jsonify({"status": "ok", "devices": out})
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


@app.route("/api/task/add", methods=["POST"])
def api_task_add():
    """Принять задачу, созданную на телефоне, и положить карточку в свободное место."""
    data = request.get_json(silent=True) or {}
    try:
        nid, pos = _add_phone_task(data)
    except ValueError as e:
        return jsonify({"status": "error", "error": str(e)}), 400
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500
    return jsonify({"status": "ok", "id": nid, "x": pos[0], "y": pos[1]})

@app.route("/ping", methods=["GET"])
def ping():
    """Опознание: приложение на телефоне прощупывает сеть и по этому ответу понимает,
    что нашло именно PlannerTaTe, а не чужой сервер на том же порту. Ключ не требуется."""
    return jsonify({"app": "plannertate", "name": "PlannerTaTe", "port": PORT})


# --- Страница установки приложения на телефон/планшет (04.10.26, просьба Ярослава) ----------
# Ссылка со ключом (?key=...&device=...) ведёт сюда: сначала скачать APK, потом — когда приложение
# уже стоит — одной кнопкой открыть его с готовым адресом компьютера, ключом и типом устройства.
# Так ключ не надо диктовать руками: он приезжает в QR-коде, а приложение подставляет его само.
def _ui_lang():
    """Язык интерфейса компьютера ('en' | 'ru'). Фронтенд сообщает его серверу вместе с темой
    (POST /api/ui_state, поле lang), сервер хранит в ui_state.json. По этому языку печатаются
    страница установки по QR и сообщение «Установить MCP на Hermes» (просьба Ярослава 30.10.26).
    Если язык ещё не сообщался — русский."""
    try:
        with open(UI_FILE, encoding='utf-8') as f:
            return 'en' if str((json.load(f) or {}).get('lang') or '').strip().lower() == 'en' else 'ru'
    except Exception:
        return 'ru'


# Тексты страницы установки по языку компьютера (30.10.26): раньше страница была только русской.
INSTALL_T = {
    'ru': {
        'title': 'установка',
        'sub': 'Установка на {DEV}. Компьютер в сети:',
        'li1': 'Скачайте приложение и установите его (разрешите установку из этого источника).',
        'li2': 'Вернитесь сюда и нажмите «Открыть и заполнить» — адрес и ключ подставятся сами.',
        'open': 'Открыть и заполнить (адрес и ключ)',
        'dl': 'Скачать приложение (APK)',
        'nowarn': 'Файл приложения ещё не положен рядом с программой (папка app).',
        'key': 'Ключ доступа:',
        'foot': '{DEV} должен быть в той же сети Wi-Fi, что и компьютер.',
        'phone': 'телефон', 'tablet': 'планшет',
    },
    'en': {
        'title': 'install',
        'sub': 'Install on your {DEV}. Computer on the network:',
        'li1': 'Download the app and install it (allow installing from this source).',
        'li2': 'Come back here and press "Open and fill in" — the address and key are filled for you.',
        'open': 'Open and fill in (address and key)',
        'dl': 'Download the app (APK)',
        'nowarn': 'The app file is not placed next to the program (app folder) yet.',
        'key': 'Access key:',
        'foot': 'Your {DEV} must be on the same Wi-Fi network as the computer.',
        'phone': 'phone', 'tablet': 'tablet',
    },
}

INSTALL_HTML = """<!doctype html><html lang="{LANG}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>PlannerTaTe — {T_TITLE}</title>
<style>
body{font-family:system-ui,Segoe UI,sans-serif;background:#16181f;color:#eef;margin:0;padding:24px;line-height:1.5}
.box{max-width:460px;margin:0 auto}
h1{font-size:22px;margin:0 0 4px}
.sub{color:#9aa2b5;font-size:14px;margin:0 0 18px}
.btn{display:block;text-align:center;text-decoration:none;margin:10px 0;padding:14px;border-radius:12px;
font-size:16px;font-weight:700;color:#fff;background:linear-gradient(180deg,#ffa53c,#f08019)}
.btn.ghost{background:#22242e;border:1px solid #3a3d4a;color:#eef;font-weight:600}
ol{color:#c7ccda;font-size:14px;padding-left:20px}
.key{margin-top:16px;padding:12px;border-radius:10px;background:#22242e;border:1px solid #3a3d4a;font-size:14px;color:#9aa2b5}
.key b{color:#fff;font-size:20px;letter-spacing:.14em;font-family:ui-monospace,Consolas,monospace}
.warn{color:#d9822b;font-size:14px}
.foot{margin-top:16px;color:#8b93a6;font-size:12px}
</style></head><body><div class="box">
<h1>PlannerTaTe</h1>
<p class="sub">{T_SUB} <b>{HOST}</b></p>
<ol>
<li>{T_LI1}</li>
<li>{T_LI2}</li>
</ol>
{DL}
<a class="btn ghost" href="{INTENT}">{T_OPEN}</a>
<div class="key">{T_KEY} <b>{KEY}</b></div>
<p class="foot">{T_FOOT}</p>
</div></body></html>"""


def _install_page(has_apk):
    from urllib.parse import quote
    L = INSTALL_T[_ui_lang()]
    device = 'tablet' if (request.args.get('device') or '').strip().lower() == 'tablet' else 'phone'
    key = (request.args.get('key') or '').strip() or _access_key()
    ip = _lan_ip()
    host_port = "%s:%d" % (ip, PORT)
    dev_word = L['tablet'] if device == 'tablet' else L['phone']
    fallback = "http://%s/apk?raw=1" % host_port
    intent = ("intent://setup?host=%s&port=%d&key=%s&device=%s"
              "#Intent;scheme=plannertate;package=com.plannertate.phone;"
              "S.browser_fallback_url=%s;end" % (ip, PORT, key, device, quote(fallback, safe='')))
    dl = ('<a class="btn" href="/apk?raw=1">%s</a>' % L['dl'] if has_apk
          else '<div class="warn">%s</div>' % L['nowarn'])
    html = INSTALL_HTML
    for a, b in (('{LANG}', 'en' if L is INSTALL_T['en'] else 'ru'),
                 ('{T_TITLE}', L['title']),
                 ('{T_SUB}', L['sub'].replace('{DEV}', dev_word)),
                 ('{T_LI1}', L['li1']), ('{T_LI2}', L['li2']),
                 ('{T_OPEN}', L['open']), ('{T_KEY}', L['key']),
                 ('{T_FOOT}', L['foot'].replace('{DEV}', dev_word)),
                 ('{KEY}', key), ('{HOST}', host_port),
                 ('{DL}', dl), ('{INTENT}', intent.replace('&', '&amp;'))):
        html = html.replace(a, b)
    return Response(html, mimetype='text/html')


@app.route("/apk", methods=["GET"])
def apk_download():
    path = _apk_file()
    has = os.path.exists(path)
    # ?raw=1 или заход без параметров — отдаём сам файл, как раньше.
    if request.args.get("raw") or not (request.args.get("device") or request.args.get("key")):
        if not has:
            return jsonify({"status": "error", "error": "APK ещё не собран"}), 404
        return send_file(path, as_attachment=True, download_name="PlannerTaTe.apk")
    return _install_page(has)


@app.route("/api/phone/state", methods=["GET"])
def phone_state():
    """Что показать на экране установки: свой адрес в сети, ссылку, ключ и признак первого запуска."""
    ip = _lan_ip()
    path = _apk_file()
    key = _access_key()
    return jsonify({
        "firstRun": not KEY_EXISTED,
        "promptSeen": _phone_seen(),
        "lanIp": ip,
        "port": PORT,
        "link": f"http://{ip}:{PORT}/apk",
        # Ссылки установки со ключом и типом устройства (04.10.26): QR ведёт на страницу установки,
        # откуда приложение ставится, а уже установленное — открывается с готовым адресом и ключом.
        "installPhone": f"http://{ip}:{PORT}/apk?key={key}&device=phone",
        "installTablet": f"http://{ip}:{PORT}/apk?key={key}&device=tablet",
        # Кабельный путь (кнопка «Нет Wi-Fi»): адрес адаптера USB-модема, если он поднят (04.10.26)
        "cableIp": _net_addresses().get("cable", ""),
        "cableLink": (f"http://{_net_addresses()['cable']}:{PORT}/apk"
                      if _net_addresses().get("cable") else ""),
        "installPhoneCable": (f"http://{_net_addresses()['cable']}:{PORT}/apk?key={key}&device=phone"
                              if _net_addresses().get("cable") else ""),
        "installTabletCable": (f"http://{_net_addresses()['cable']}:{PORT}/apk?key={key}&device=tablet"
                               if _net_addresses().get("cable") else ""),
        "key": key,
        "apkReady": os.path.exists(path),
        "apkSize": os.path.getsize(path) if os.path.exists(path) else 0,
    })


@app.route("/api/phone/prompt_seen", methods=["POST"])
def phone_prompt_seen():
    """Запомнить, что окно «Установить приложение на телефон?» уже показано (нажали «Позже»)."""
    try:
        with open(PHONE_SEEN_FILE, 'w', encoding='utf-8') as f:
            json.dump({"seen": True, "at": time.strftime('%Y-%m-%d %H:%M')}, f, ensure_ascii=False)
    except OSError as e:
        print('[phone] не смог записать phone_prompt.json:', e, file=sys.stderr, flush=True)
    return jsonify({"status": "ok"})


# --- Резервная копия графа (кнопка-значок в сайдбаре, 04.10.26) ----------------------------
# Раньше копию делал только MCP-сервер перед записью; с 10.10.26 автокопии при записи
# отключены — эта кнопка (и команда backup_graph в Hermes) — единственный источник копий.
# Рядом с graph.json кладём graph.json.bak_<дата>_<время>_manual и держим 20 свежих.
BACKUP_KEEP = 20


@app.route("/api/backup", methods=["POST"])
def api_backup():
    bad = _api_guard()
    if bad:
        return bad
    if not os.path.exists(GRAPH_FILE):
        return jsonify({"status": "error", "error": "графа ещё нет"}), 404
    try:
        import shutil
        name = "graph.json.bak_%s_manual" % time.strftime("%Y-%m-%d_%H%M%S")
        shutil.copy2(GRAPH_FILE, os.path.join(BASE_DIR, name))
        baks = sorted(f for f in os.listdir(BASE_DIR) if f.startswith("graph.json.bak_"))
        for old in baks[:-BACKUP_KEEP]:
            try:
                os.remove(os.path.join(BASE_DIR, old))
            except OSError:
                pass
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500
    print("[бэкап] создана резервная копия:", name)
    return jsonify({"status": "ok", "file": name})


# --- Восстановление графа из резервной копии (кнопка-значок рядом с «создать копию», 04.10.26) ---
# Список копий и подмена графа. Перед подменой текущий граф тоже сохраняется копией, поэтому
# неверное восстановление можно отменить. Доступ — только со своего компьютера (как у бэкапа).
_BACKUP_NAME_RE = r"^graph\.json\.bak_[A-Za-z0-9_.\-]+$"


@app.route("/api/backups", methods=["GET"])
def api_backups():
    bad = _api_guard()
    if bad:
        return bad
    items = []
    try:
        for fn in os.listdir(BASE_DIR):
            if not (fn.startswith("graph.json.bak_") or fn == "graph.json.pretest"):
                continue
            try:
                st = os.stat(os.path.join(BASE_DIR, fn))
            except OSError:
                continue
            items.append({"file": fn, "size": st.st_size,
                          "mtime": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))})
    except OSError as e:
        return jsonify({"status": "error", "error": str(e)}), 500
    items.sort(key=lambda r: r["file"], reverse=True)     # в имени дата → новые сверху
    return jsonify({"status": "ok", "items": items[:60]})


@app.route("/api/restore", methods=["POST"])
def api_restore():
    bad = _api_guard()
    if bad:
        return bad
    import re as _re
    import shutil
    data = request.get_json(silent=True) or {}
    name = os.path.basename(str(data.get("file") or "").strip())
    if not _re.match(_BACKUP_NAME_RE, name):
        return jsonify({"status": "error", "error": "неверное имя копии"}), 400
    src = os.path.join(BASE_DIR, name)
    if not os.path.exists(src):
        return jsonify({"status": "error", "error": "копия не найдена"}), 404
    try:
        with open(src, encoding="utf-8") as f:
            restored = json.load(f)                       # копия должна быть валидным графом
        # Счётчики копии могли отстать (её сделали до того, как появились новые связи):
        # новые связи и карточки получили бы занятые номера. Пересчитываем по факту.
        _refresh_counters(restored)
        safety = ""
        if os.path.exists(GRAPH_FILE):
            safety = "graph.json.bak_%s_before_restore" % time.strftime("%Y-%m-%d_%H%M%S")
            shutil.copy2(GRAPH_FILE, os.path.join(BASE_DIR, safety))
        ok, err = _write_graph(restored, force=True, tag="restore")
        if not ok:
            return jsonify({"status": "error", "error": err}), 500
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500
    print("[восстановление] граф заменён копией:", name, "| прежний сохранён как:", safety or "(нет)")
    return jsonify({"status": "ok", "file": name, "safety": safety})

# --- Обмен с телефоном (приложение PlannerTaTe для Android) --------------------------------
# Ярослав 01.10.26: приложение на телефоне скачивает копию страницы и данные, ставит свои
# будильники по готовому расписанию и умеет СОЗДАВАТЬ задачи. Правок существующего с телефона
# не бывает — поэтому и разбора конфликтов не нужно.
PHONE_TASKS_FILE = os.path.join(BASE_DIR, "phone_tasks.json")

# --- Раздельные номера для карточек с устройств (просьба Ярослава 06.10.26) ------------------
# Задачи с телефона и планшета нумеруются в СВОИХ диапазонах, чтобы номера компьютера и
# устройств не могли совпасть: пока страница на компьютере открыта и не перезагружена, её
# новая карточка могла занять номер только что приехавшей задачи — и задача терялась при
# слиянии (найдено тестом 06.10.26). Компьютер продолжает нумеровать с единицы, как раньше;
# номера нигде не показываются — диапазоны нужны только для защиты от совпадений.
PHONE_ID_BASE = 10000000    # телефон:  10 000 001, 10 000 002, ... (14.11.26 сдвинут с 1 000 000,
                            # чтобы новые карточки телефона не пересекались с накопленными 1 000 xxx)
TABLET_ID_BASE = 11000000   # планшет:  11 000 001, 11 000 002, ...
DEV_LINK_BASE = 12000000    # связи, созданные вместе с задачами устройств
PC_LINK_LIMIT = 1000000     # номер связи компьютера — только ниже этого значения (1..999 999)
NEW_DEV_BASE = 13000000     # новые (пользовательские) устройства: 13 000 000 + k*100 000


# --- Устройства для уведомлений (29.11.26) ------------------------------------------------
# Раньше каналы были жёсткими: pc / phone / tablet. Теперь в панели напоминания можно
# добавить своё устройство: тип (смартфон/планшет) задаёт значок, имя — подпись на плитке.
# phone и tablet остаются как есть — старые карточки и старые APK продолжают работать.
# Новые устройства получают внутренний id d3, d4, …; id плитки = этот же id.
def _is_new_device(dev):
    v = str(dev or "").strip().lower()
    if len(v) < 2 or v[0] != "d" or not v[1:].isdigit():
        return False
    # Ограничения на КОЛИЧЕСТВО устройств нет (просьба Ярослава 29.11.26): держим только
    # осмысленный диапазон номеров, чтобы не пересечься с другими диапазонами карточек.
    return 3 <= int(v[1:]) <= 999


def _is_device_channel(ch):
    v = str(ch or "").strip().lower()
    return v in ("phone", "tablet") or _is_new_device(v)


def _device_tiles(nodes):
    """Список устройств из графа: [{id, type, name}] в порядке появления на холсте."""
    out = []
    for n in nodes or []:
        if (n.get("kind") or "") != "device":
            continue
        dev = str(n.get("device") or "phone").strip().lower()
        if dev == "home":
            continue
        dtype = str(n.get("deviceType") or ("tablet" if dev == "tablet" else "phone")).lower()
        if dtype not in ("phone", "tablet"):
            dtype = "phone"
        name = str(n.get("deviceName") or "").strip()
        out.append({"id": dev, "type": dtype, "name": name})
    return out


def _device_id_base(dev):
    """Диапазон номеров карточек для устройства (чтобы номера не сталкивались)."""
    if dev == "tablet":
        return TABLET_ID_BASE
    if dev == "phone":
        return PHONE_ID_BASE
    if _is_new_device(dev):
        try:
            k = max(0, int(str(dev)[1:]) - 3)
        except Exception:
            k = 0
        return NEW_DEV_BASE + k * 100000
    return PHONE_ID_BASE


def _phone_tasks_load():
    if not os.path.exists(PHONE_TASKS_FILE):
        return {}
    try:
        with open(PHONE_TASKS_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _phone_tasks_save(d):
    try:
        with open(PHONE_TASKS_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print("[телефон] не смог сохранить список задач: " + str(e))


def _merge_phone_tasks(graph):
    """Вставить карточки с телефона (и их связи), которых нет в графе.

    Нужно потому, что приложение в браузере держит граф в памяти и сохраняет его целиком:
    без этой вставки карточка, созданная на телефоне, пропала бы при первом же сохранении
    с компьютера. Когда браузер присылает граф, в котором карточка уже есть, она считается
    «усвоенной» и убирается из списка. Связь едет вместе с карточкой — иначе напоминание,
    созданное на телефоне, осталось бы без привязки к задаче (Ярослав 02.10.26).
    """
    pending = _phone_tasks_load()
    if not pending:
        return graph, False
    nodes = graph.get("nodes") or []
    have = {n.get("id") for n in nodes}
    links = graph.get("links")
    if isinstance(links, dict):
        links = list(links.values())
    if not isinstance(links, list):
        links = []
    have_link = {l[0] for l in links if isinstance(l, list) and l}
    changed = False
    left = {}
    for key, rec in pending.items():
        node = rec.get("node") if isinstance(rec, dict) and "node" in rec else rec
        if not isinstance(node, dict):
            continue
        extra = rec.get("links") if isinstance(rec, dict) else None
        fresh = False
        nid = node.get("id")
        # «Уже есть» — это только КАРТОЧКА С ТЕМ ЖЕ НАЗВАНИЕМ. Если номер занят другой
        # карточкой (совпали диапазоны/счётчики), карточку телефона нельзя считать усвоенной:
        # иначе она пропадает, а её связь прицепляется к чужой карточке (жалоба Ярослава 14.11.26).
        clash = next((n for n in nodes if n.get("id") == nid), None)
        if clash is not None and str(clash.get("title") or "") != str(node.get("title") or ""):
            _base = TABLET_ID_BASE if int(nid or 0) >= TABLET_ID_BASE else PHONE_ID_BASE
            _used = [int(n.get("id") or 0) for n in nodes
                     if _base <= int(n.get("id") or 0) < _base + 1000000]
            new_id = (max(_used) + 1) if _used else _base + 1
            node["id"] = new_id
            for l in extra or []:
                if isinstance(l, list) and len(l) >= 4:
                    if l[1] == nid:
                        l[1] = new_id
                    if l[3] == nid:
                        l[3] = new_id
            nid = new_id
            print("[телефон] номер %s был занят другой карточкой — выдан %s: %s"
                  % (key, nid, node.get("title", "")))
        if nid not in have:
            nodes.append(node)
            have.add(nid)
            fresh = True
        for l in extra or []:
            if isinstance(l, list) and l and l[0] not in have_link:
                links.append(l)
                have_link.add(l[0])
                fresh = True
                # Зеркало у ИСТОЧНИКА: если источник связи уже живёт в графе браузера
                # (например, панель устройства), дописываем номер связи в его выходной порт —
                # иначе после перезагрузки линия «панель → задача» не нарисуется (урок о зеркалах).
                _src = next((n for n in nodes if n.get("id") == l[1]), None)
                if _src is not None:
                    _outs = _src.get("outputs") or []
                    if _outs:
                        _cur = _outs[0].get("links")
                        _cur = list(_cur) if isinstance(_cur, list) else []
                        if l[0] not in _cur:
                            _cur.append(l[0])
                        _outs[0]["links"] = _cur
        if fresh:
            changed = True
            left[key] = rec                      # ещё не усвоено — держим дальше
    if changed:
        graph["nodes"] = nodes
        graph["links"] = links
        # Номера устройств (диапазоны PHONE_ID_BASE / DEV_LINK_BASE) в компьютерные счётчики
        # не подмешиваем — счётчики компьютера обязаны остаться маленькими.
        _plain_ids = [int(n.get("id") or 0) for n in nodes if int(n.get("id") or 0) < PHONE_ID_BASE]
        graph["last_node_id"] = max([int(graph.get("last_node_id") or 0)] + _plain_ids)
        _plain_lids = [int(v) for v in have_link if int(v) < DEV_LINK_BASE]
        if _plain_lids:
            graph["last_link_id"] = max([int(graph.get("last_link_id") or 0)] + _plain_lids)
    # Сравнение left != pending тут не работает: node — тот же объект, что в pending, и после
    # перенумерации меняется в обоих словарях. Сохраняем всегда, когда что-то вставили.
    if changed or left != pending:
        _phone_tasks_save(left)
    return graph, changed


# Цвет карточки-напоминания — тот же, что в приложении (App.vue, NOTIFY_COLOR).
NOTIFY_COLOR = "#9b7bd9"


def _find_nearest_free_pos(nodes, ax, ay, w=100, h=56, pad=10, step=8, rings=12):
    """Ближайшее СВОБОДНОЕ место к точке-якорю (правый верхний угол плитки устройства).

    Зачем: прежний поиск шёл только вниз и при плотной застройке увозил карточку с
    телефона на сотни пикселей от плитки. Здесь перебираем места кольцами вокруг якоря
    (сначала рядом, потом дальше) и берём первое свободное — так карточка ПОЯВЛЯЕТСЯ
    рядом с плиткой; дальше её двигают руками (просьба Ярослава 29.11.26).
    """
    rects = []
    for n in nodes:
        p = n.get("pos") or [0, 0]
        s = n.get("size") or [100, 56]
        rects.append((p[0], p[1], p[0] + s[0], p[1] + s[1]))

    def free(x, y):
        for (l, tp, r, b) in rects:
            if not (x + w + pad <= l or r + pad <= x or y + h + pad <= tp or b + pad <= y):
                return False
        return True

    dx_step = int(w) + int(step)
    dy_step = int(h) + int(step)
    best = None
    for ring in range(0, rings + 1):
        # точки кольца: по горизонтали и вертикали на расстоянии ring шагов
        for dx in range(-ring, ring + 1):
            for dy in range(-ring, ring + 1):
                if max(abs(dx), abs(dy)) != ring:
                    continue
                x = int(round(ax + dx * dx_step))
                y = int(round(ay + dy * dy_step))
                # Горизонтальный сдвиг «дороже» вертикального: карточки выстраиваются
                # колонкой у плитки, а не разъезжаются в стороны.
                dist = (dx * dx_step * 2.5) ** 2 + (dy * dy_step) ** 2
                # предпочитаем места правее и ниже плитки при равном расстоянии
                key = (dist, 0 if dx >= 0 else 1, 0 if dy >= 0 else 1)
                if best is not None and key >= best[0]:
                    continue
                if free(x, y):
                    best = (key, x, y)
        if best is not None:
            return [best[1], best[2]]
    # совсем не нашли — прежний путь «вниз», чтобы карточка не потерялась
    return _find_free_pos_beside(nodes, ax, ay, w, h, pad=pad, step=step)


def _find_free_pos_beside(nodes, x, y, w=100, h=56, pad=18, step=26):
    """Место для карточки, ПРИВЯЗАННОЙ к другой: сразу справа от неё, а если занято — ниже.

    Так же ставит напоминание и приложение (кнопка «+⏰»): родитель → напоминание справа.
    Без этого напоминание улетало бы в общий «свободный» угол и связь тянулась бы через холст.

    pad/step — зазоры: для карточек с телефона/планшета передаём маленькие (10/8), чтобы
    они ПОЯВЛЯЛИСЬ рядом с плиткой и шли плотной колонкой (просьба Ярослава 29.11.26:
    «появлялись рядом, потом их можно переместить»). Дальше карточку двигают руками.
    """
    rects = []
    for n in nodes:
        p = n.get("pos") or [0, 0]
        s = n.get("size") or [100, 56]
        rects.append((p[0], p[1], p[0] + s[0], p[1] + s[1]))
    for _ in range(200):
        clash = False
        for (l, tp, r, b) in rects:
            if not (x + w + pad <= l or r + pad <= x or y + h + pad <= tp or b + pad <= y):
                clash = True
                break
        if not clash:
            break
        y += h + step
    return [int(round(x)), int(round(y))]


def _phone_size_for(title, base=(100, 56)):
    """Размер карточки под название — как fitCard в приложении: ширина 100…200."""
    w, h = int(base[0] or 100), int(base[1] or 56)
    extra = len(title) - 14
    if extra > 0:
        w = min(200, w + extra * 6)
    return [w, h]


def _file_card_size_for(title, base=(100, 56)):
    """Размер карточки-файла от устройства — «максимально низко, но название целиком» (06.10.26).
    Описания у карточки нет (06.10.26: «не надо писать, что файл с телефона — связь и так
    показывает источник»), поэтому высота = полоса со значком + строки названия + запас.
    Точнее высоту по шрифтам темы подберёт приложение при загрузке (fitFileCard)."""
    w = int(base[0] or 100)
    extra = len(title) - 14
    if extra > 0:
        w = min(200, w + extra * 6)
    per = max(60, w - 24)                  # ширина строки названия (поле w-24, как в отрисовке)
    lines = max(1, (int(len(title) * 6.5) + per - 1) // per)   # ~6.5 px на символ при titleSize
    h = 19 + lines * 15 + 4                # полоса со значком ~19; строки названия; запас
    return [w, h]


def _phone_card(tpl, nid, pos, size, title, kind):
    """Карточка ровно того же вида, как живые карточки в graph.json.

    Форму входов/выходов берём у живой карточки, но ССЫЛКИ НА СВЯЗИ не переносим:
    у новой карточки связей ещё нет, а унаследованный номер связи сделал бы вход
    «занятым» и связь задачи с напоминанием не нарисовалась бы.
    """
    def _ports(src, is_input):
        out = []
        for p in src or []:
            q = dict(p) if isinstance(p, dict) else {}
            if is_input:
                q["link"] = None
            else:
                q["links"] = []
            out.append(q)
        return out
    t = tpl or {}
    return {
        "id": nid, "type": "rectnode", "pos": pos, "size": size,
        "flags": {}, "order": 0, "mode": 0,
        "inputs": _ports(t.get("inputs"), True),
        "outputs": _ports(t.get("outputs"), False),
        "title": title, "properties": {},
        "color": t.get("color") or "#5b8fd9",
        "bgcolor": "rgba(0,0,0,0)",
        "status": "", "description": "", "due": "",
        "tags": [], "image": "", "file": "", "dimMode": "auto", "kind": kind,
        # Напоминание, созданное БЕЗ участия компьютера (телефон/MCP), получает флаг autoFit:
        # фронтенд при загрузке графа поставит ему МИНИМАЛЬНУЮ ширину по умолчанию
        # (Ярослав 12.10.26). Компьютер знает шрифты и реальную длину подписей, поэтому
        # расчёт делает он, а не Python. Флаг снимается сразу после подгонки.
        **({"autoFit": 1} if kind == "notify" else {}),
    }


def _find_free_pos(nodes, w=100, h=56, pad=18):
    """Свободное место для новой карточки: правее всех существующих, а если там занято — ниже."""
    rects = []
    for n in nodes:
        p = n.get("pos") or [0, 0]
        s = n.get("size") or [100, 56]
        rects.append((p[0], p[1], p[0] + s[0], p[1] + s[1]))
    if not rects:
        return [60, 60]
    x = max(r[2] for r in rects) + 60
    y = min(r[1] for r in rects)
    for _ in range(400):
        clash = False
        for (l, t, r, b) in rects:
            if not (x + w + pad <= l or r + pad <= x or y + h + pad <= t or b + pad <= y):
                clash = True
                break
        if not clash:
            return [int(round(x)), int(round(y))]
        y += h + 26
    return [int(round(x)), int(round(y))]


def _add_phone_task(data):
    """Создать карточки из данных телефона. Возвращает (id, pos) или бросает ValueError.

    Галочка «Напоминание» на телефоне даёт ДВЕ карточки: саму задачу и привязанное к ней
    напоминание — ровно так, как это делает кнопка «+⏰» в панели задачи (родитель →
    напоминание). Раньше в этом случае появлялась одна карточка, и это было напоминание:
    самой задачи не возникало (замечание Ярослава 02.10.26).
    """
    title = (data.get("title") or "").strip()
    if not title:
        raise ValueError("нет названия")
    with open(GRAPH_FILE, encoding="utf-8") as f:
        graph = json.load(f)
    nodes = graph.get("nodes") or []
    links = graph.get("links")
    if isinstance(links, dict):
        links = list(links.values())
    if not isinstance(links, list):
        links = []
    template = next((n for n in nodes if (n.get("kind") or "task") == "task"), None)
    notify_tpl = next((n for n in nodes if (n.get("kind") or "task") == "notify"), None)
    # Статусы — ровно те же пять, что в панели карточки на компьютере (замечание Ярослава 03.10.26):
    # none («—», статус не заполнен), done, wip, waiting, problem. Русские и английские подписи
    # принимаем от прежних сборок телефона и переводим в ключи.
    status = str(data.get("status") or "waiting").strip()
    status = {"—": "none", "Готово": "done", "В работе": "wip", "Ожидает": "waiting",
              "Проблема": "problem", "Done": "done", "In progress": "wip",
              "Waiting": "waiting", "Problem": "problem"}.get(status, status)
    if status not in ("none", "done", "wip", "waiting", "problem"):
        status = "waiting"
    due = (data.get("due") or "").strip()
    # С телефона можно создать и просто задачу, и задачу с напоминанием (галочка «Напоминание»).
    want_notify = data.get("kind") == "notify"
    remind = "09:00"
    rem_due = due
    repeat = "once"
    chans = ["phone"]
    if want_notify:
        import re as _re
        # У напоминания может быть своя дата (поле «Дата напоминания» на телефоне); если её нет —
        # берём срок задачи, как было. Без даты напоминание бессмысленно: компьютер не знает, когда звонить.
        rem_due = (str(data.get("remindDate") or "").strip() or due)
        if not rem_due:
            raise ValueError("напоминанию нужен срок (дата)")
        raw = str(data.get("remindTime") or "").strip().replace(".", ":")
        m = _re.match(r"^(\d{1,2}):(\d{2})$", raw)
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            raise ValueError("неверное время напоминания")
        remind = "%02d:%s" % (int(m.group(1)), m.group(2))
        # Повторение и каналы — ровно те значения, что понимает панель карточки:
        # once | daily | weekly | weekdays | monthly и pc (Windows) | phone (телефон).
        repeat = str(data.get("repeatMode") or "once").strip().lower()
        if repeat not in ("once", "daily", "weekly", "weekdays", "monthly"):
            repeat = "once"
        raw_ch = data.get("channels")
        if isinstance(raw_ch, str):
            raw_ch = raw_ch.replace(";", ",").split(",")
        chans = [str(c).strip().lower() for c in (raw_ch or [])]
        # Канал — компьютер, известные боты или ЛЮБОЕ устройство (phone/tablet/d3…).
        chans = [c for c in chans
                 if c == "pc" or c in ("telegram", "vkmax") or _is_device_channel(c)]
        # 15.10.26: список без повторов (телефон мог прислать канал дважды — в списке
        # напоминаний он печатался дважды).
        chans = list(dict.fromkeys(chans))
        if not chans:
            # По умолчанию — ВСЕ ТРИ канала (просьба Ярослава 06.10.26): компьютер, телефон и
            # планшет; лишние пользователь снимает галочками. Сюда попадаем только со старых
            # сборок телефона, которые ещё не присылают список каналов.
            chans = ["pc", "phone", "tablet"]
    order0 = max([int(n.get("order") or 0) for n in nodes] + [0])
    # Устройство — из поля device (старые сборки его не шлют — считаем телефоном).
    # 29.11.26: устройство может быть пользовательским (d3, d4, …) — принимаем любой id,
    # который есть на холсте, иначе откатываемся на phone/tablet.
    _dev = str(data.get("device") or request.args.get("device") or "").strip().lower()
    _known = {d["id"] for d in _device_tiles(nodes)}
    if _dev not in _known:
        _dev = "tablet" if _dev == "tablet" else "phone"
    # Номер — из диапазона СВОЕГО устройства (см. PHONE_ID_BASE): компьютерные не трогаем,
    # совпадение исключено.
    _id_base = _device_id_base(_dev)
    _used = [int(n.get("id") or 0) for n in nodes
             if _id_base <= int(n.get("id") or 0) < _id_base + 1000000]
    nid = (max(_used) + 1) if _used else _id_base + 1
    size = list(template.get("size")) if template and template.get("size") else [100, 56]
    # Родитель (необязательно): с телефона можно создать и ПОДЗАДАЧУ — тогда карточка встаёт
    # рядом с родителем и связывается с ним (как двойной клик по карточке в приложении).
    parent = None
    if data.get("parent") not in (None, "", 0, "0"):
        try:
            pid = int(data.get("parent"))
        except Exception:
            pid = 0
        parent = next((n for n in nodes if int(n.get("id") or 0) == pid), None)
        if parent is None:
            print("[телефон] родитель id " + str(pid) + " не найден — создаю обычную задачу")
    # Панель устройства («Смартфон»/«Планшет», kind=device) — родитель задач, пришедших
    # синхронизацией с телефона/планшета (просьба Ярослава 06.10.26). Если панели в графе
    # ещё нет, задача просто встаёт как раньше, без связи. Тип (_dev) вычислен выше.
    dev_node = next((n for n in nodes if (n.get("kind") or "") == "device"
                     and (n.get("device") or "phone") == _dev), None)
    if parent is not None:
        ppos = parent.get("pos") or [0, 0]
        psize = parent.get("size") or [100, 56]
        pos = _find_nearest_free_pos(nodes, int(ppos[0]) + int(psize[0]) + 18, int(ppos[1]),
                                     int(size[0] or 100), int(size[1] or 56))
    else:
        pos = _find_free_pos(nodes, int(size[0] or 100), int(size[1] or 56))
    node = _phone_card(template, nid, pos, size, title, "task")
    node["order"] = order0 + 1
    node["status"] = status
    node["description"] = (data.get("description") or "").strip()
    node["due"] = due
    nodes.append(node)
    # Подзадачи: каждая строка поля «Подзадачи» с телефона — ОТДЕЛЬНАЯ карточка,
    # привязанная к задаче. То же самое делает поле «Подзадачи» в панели карточки.
    raw_subs = data.get("subtasks")
    if isinstance(raw_subs, str):
        raw_subs = raw_subs.replace("\r", "\n").split("\n")
    sub_titles = []
    for s in (raw_subs or []):
        s = str(s).strip()
        if s:
            sub_titles.append(s)
    kept = []                     # (карточка, её входящая связь) — для переноса в браузер
    new_links = []
    # Связи, созданные вместе с задачами устройств, нумеруются в СВОЁМ диапазоне
    # (DEV_LINK_BASE) — иначе новая связь на компьютере могла занять номер связи задачи.
    _lused = [int(l[0]) for l in links
              if isinstance(l, list) and l and DEV_LINK_BASE <= int(l[0] or 0) < DEV_LINK_BASE + 1000000]
    next_lid = max(_lused) if _lused else DEV_LINK_BASE
    if parent is not None:
        next_lid += 1
        new_links.append([next_lid, int(parent["id"]), 0, nid, 0, "*"])   # родитель → задача
        if node.get("inputs"):
            node["inputs"][0]["link"] = next_lid
        pouts = parent.get("outputs") or []
        if pouts:
            cur = pouts[0].get("links")
            pouts[0]["links"] = (list(cur) if isinstance(cur, list) else []) + [next_lid]
    if parent is None and dev_node is not None:
        # Задача пришла с устройства «с нуля» — вешаем её на панель устройства родителем:
        # так всё, что приехало синхронизацией, видно под своим устройством.
        next_lid += 1
        new_links.append([next_lid, int(dev_node["id"]), 0, nid, 0, "*"])   # панель → задача
        if node.get("inputs"):
            node["inputs"][0]["link"] = next_lid
        douts = dev_node.get("outputs") or []
        if douts:
            cur = douts[0].get("links")
            douts[0]["links"] = (list(cur) if isinstance(cur, list) else []) + [next_lid]
    if want_notify:
        # Напоминание — отдельная карточка, привязанная к задаче (выход задачи → вход напоминания).
        rid = nid + 1
        rsize = list(notify_tpl.get("size")) if notify_tpl and notify_tpl.get("size") else list(size)
        rpos = _find_free_pos_beside(nodes, int(pos[0]) + int(size[0]) + 60, int(pos[1]),
                                     int(rsize[0] or 100), int(rsize[1] or 56))
        rem = _phone_card(notify_tpl or template, rid, rpos, rsize, title, "notify")
        rem["order"] = order0 + 2
        rem["status"] = ""
        rem["description"] = node["description"]     # снимок с задачи — как делает панель «+⏰»
        rem["due"] = rem_due
        rem["color"] = NOTIFY_COLOR
        rem["remindTime"] = remind
        rem["repeatMode"] = repeat
        # Куда придёт — выбор Ярослава на экране телефона: «На телефоне» (будильник телефона)
        # и/или «На компьютере» (уведомление Windows). Компьютер сам читает каналы:
        # телефон получает в расписании только «phone», тост Windows — только «pc».
        rem["channels"] = chans
        next_lid += 1
        new_links.append([next_lid, nid, 0, rid, 0, "*"])
        if node.get("outputs"):
            outs = node["outputs"][0]
            cur = outs.get("links")
            outs["links"] = (list(cur) if isinstance(cur, list) else []) + [next_lid]
        if rem.get("inputs"):
            rem["inputs"][0]["link"] = next_lid
        nodes.append(rem)
        kept.append((rem, [[next_lid, nid, 0, rid, 0, "*"]]))
    for k, stitle in enumerate(sub_titles):
        sid = nid + 1 + (1 if want_notify else 0) + k
        ssize = _phone_size_for(stitle, size)
        spos = _find_free_pos_beside(nodes, int(pos[0]) + int(size[0]) + 60, int(pos[1]),
                                     int(ssize[0]), int(ssize[1]))
        sub = _phone_card(template, sid, spos, ssize, stitle, "task")
        sub["order"] = order0 + 3 + k
        sub["status"] = "waiting"
        nodes.append(sub)
        next_lid += 1
        link = [next_lid, nid, 0, sid, 0, "*"]                      # задача → подзадача
        new_links.append(link)
        if sub.get("inputs"):
            sub["inputs"][0]["link"] = next_lid
        outs = node.get("outputs") or []
        if outs:
            cur = outs[0].get("links")
            outs[0]["links"] = (list(cur) if isinstance(cur, list) else []) + [next_lid]
        kept.append((sub, [link]))
    # Счётчики КОМПЬЮТЕРА номерами устройств не поднимаем: last_node_id остаётся маленьким
    # (номера задач устройств живут в своих диапазонах, см. PHONE_ID_BASE).
    links = links + new_links
    graph["nodes"] = nodes
    graph["links"] = links
    _plain_ids = [int(n.get("id") or 0) for n in nodes if int(n.get("id") or 0) < PHONE_ID_BASE]
    graph["last_node_id"] = max([int(graph.get("last_node_id") or 0)] + _plain_ids)
    _write_graph(graph, tag="phone_add")
    pending = _phone_tasks_load()
    # Держим карточки (и их связи) до тех пор, пока браузер не пришлёт граф, где они уже есть.
    pending[str(nid)] = {"node": node, "links": [l for l in new_links if l[3] == nid]}
    for card, lks in kept:
        pending[str(card["id"])] = {"node": card, "links": lks}
    _phone_tasks_save(pending)
    extra = (" + напоминание id " + str(nid + 1)) if want_notify else ""
    if sub_titles:
        extra += " + подзадач: " + str(len(sub_titles))
    print("[телефон] принята задача id " + str(nid) + extra + ": " + title)
    return nid, pos


def reminder_schedule(days=60, limit_per_item=90):
    """Расписание срабатываний для телефона: компьютер считает сам, телефон только ставит будильники.

    Окно было 30 дней — а телефон ставит ограниченное число будильников (Alarms.LIMIT), поэтому
    реальное покрытие выходило вдвое меньше, и будильники могли молча кончиться. 29.11.26 окно
    расширено до 60 дней, лимит сработок на напоминание — 90.
    """
    import datetime as _dt          # модуль datetime в этом файле импортируется внутри функций
    now = _dt.datetime.now()
    today = now.date()
    out = []
    for n in load_graph_nodes():
        if (n.get("kind") or "task") != "notify":
            continue
        # Отдаём то, что должно звонить на телефоне ИЛИ на планшете (04.10.26): каналов стало три,
        # а устройств — два. Кто из них поставит будильник, решает САМ телефон/планшет по своему
        # типу (канал «phone» или «tablet») — компьютер лишь отдаёт расписание с каналами.
        _chans = n.get("channels") or []
        # Канал устройства — phone, tablet или пользовательское (d3, d4, …). Раньше
        # проверка была жёсткой («phone» или «tablet»), и новые устройства не получали
        # расписание (29.11.26).
        if not any(_is_device_channel(ch) for ch in _chans):
            continue
        due = _parse_date(n.get("due"))
        t = _parse_time(n.get("remindTime"))
        if not due or not t:
            continue
        repeat = n.get("repeatMode") or "once"
        # Окно расписания. Для ежегодных (29.11.26) 60 дней мало: годовое событие бывает
        # далеко, и телефон не получил бы будильник, пока дата не подойдёт ближе. Отдаём
        # два ближайших срабатывания независимо от окна (740 дней ≈ два года с лишним).
        horizon = 740 if str(repeat).lower() in ("yearly", "ежегодно") else days
        firings = []
        for shift in range(0, horizon + 1):
            day = today + _dt.timedelta(days=shift)
            if not _matches_repeat(due, repeat, day):
                continue
            when = _dt.datetime.combine(day, t)
            if when <= now:
                continue
            firings.append(when.strftime("%Y-%m-%d %H:%M"))
            if len(firings) >= limit_per_item:
                break
        if not firings:
            continue
        out.append({
            "id": n.get("id"),
            "title": n.get("title") or "",
            "description": (n.get("description") or "").strip()[:300],
            "channels": n.get("channels") or [],
            "firings": firings,
        })
    return {"status": "ok", "now": now.strftime("%Y-%m-%d %H:%M"), "days": days, "items": out}



# --- Файлы-ссылки на карточках: выбрать и открыть системной программой --------------
# Ярослав 03.10.26: «пусть в карточке остаётся ссылка на файл в системе, а по клику он
# открывается стандартной программой; копировать файлы в папку приложения не нужно».
# Файлы НЕ копируются — хранится только путь.
#
# ЗАЩИТА. Сервер слушает 0.0.0.0 (с ним работает телефон), поэтому «открыть файл» разрешено
# ТОЛЬКО с самого этого компьютера. Плюс требуем свой заголовок X-Plannertate-Client: чужой сайт в
# браузере не сможет дёрнуть эндпоинт без CORS-preflight, а мы его не разрешаем.
def _api_guard():
    if request.remote_addr not in ("127.0.0.1", "::1"):
        return jsonify({"status": "error", "error": "только с этого компьютера"}), 403
    if request.headers.get("X-Plannertate-Client") != "1":
        return jsonify({"status": "error", "error": "нет заголовка клиента"}), 403
    return None


# --- Живой звук компьютера на телефон (10.10.26, просьба Ярослава) ----------------------------
# Кнопка в приложении телефона открывает поток: сервер захватывает ВЕСЬ звук Windows
# (WASAPI loopback — что играет на колонках) и отдаёт его PCM-блоками, телефон играет их.
#
# Как устроено (переделано 10.10.26 после разбора зависаний):
#   • Захват живёт в ОДНОМ фоновом потоке-«насосе» на весь сервер и открывается лениво —
#     при первом включении кнопки. Когда на компьютере тишина, Windows не отдаёт из loopback
#     ни кадра, и насос спокойно ждёт внутри read(); ждёт только он, а не соединения.
#   • Каждый слушатель берёт звук из своей очереди. Если звука нет дольше 0,35 с, слушатель
#     подмешивает цифровую тишину ТЕМ ЖЕ темпом (блок за ~100 мс), поэтому поток для телефона
#     не замирает: обрыв связи замечается за доли секунды, и потоки не копятся. Раньше при
#     тишине read() стоял намертво — отсюда зависшие соединения и MemoryError в логах.
#   • Новый слушатель вытесняет прежнего (телефон один): у прежнего меняется seq, и его
#     генератор сам завершается. Насос при этом не перезапускается.
#   • Режим живёт строго по кнопке (10.10.26): насос стартует при первом подключении и САМ
#     останавливается, если слушателей нет дольше _AUDIO_IDLE_SECONDS — освобождает
#     устройство и перестаёт тратить процессор. Новое нажатие кнопки снова запускает насос
#     (в пределах грейса — «тёплый» старт, звук сразу; после — холодный, на доли секунды).
#   • Громкость ПК не «запекается» в поток: мастер-громкость устройства вывода читается
#     через COM (IAudioEndpointVolume) и блок домножается до уровня «как при 100%».
#     Измерено на этом ПК 10.10.26: уровень захвата ~ vol^1.745 (при 30% он в ~8 раз тише
#     полного; линейной была бы просто 0.3). Громкость регулируется на телефоне.
#   • Если pyaudiowpatch в сборке нет — вернём 501, приложение вежливо сообщит.
_AUDIO_LOCK = threading.Lock()
_AUDIO_STATE = {"seq": 0, "queue": None, "pump": False, "thread": None,
                "listeners": 0, "last_active": 0.0}
_AUDIO_CHUNK = 4800                     # кадров = 100 мс при 48 кГц стерео 16-bit
_AUDIO_SILENCE = b"\x00" * (_AUDIO_CHUNK * 4)   # кадры × 2 канала × 2 байта
_AUDIO_IDLE_SECONDS = 15.0              # столько ждём после отключения телефона — потом стоп

# --- Компенсация громкости (см. пояснение выше) ------------------------------------------------
_AUDIO_VOL = {"v": 1.0}                 # последняя известная мастер-громкость (0..1)
_AUDIO_VOL_CURVE = 1.745                # кривая устройства: захват ~ v^1.745 (измерено)
_AUDIO_VOL_MAX_GAIN = 40.0              # поправка не больше ×40 (ниже ~14% — плавный край)
_ole32 = ctypes.windll.ole32


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]


def _guid(text):
    g = _GUID()
    _ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(g))
    return g


_CLSID_MMDE = _guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}")   # MMDeviceEnumerator
_IID_MMDE = _guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
_IID_AEV = _guid("{5CDF2C82-841E-4546-9722-0CF74078229A}")     # IAudioEndpointVolume


def _com_fn(ptr, index, restype, *args):
    vt = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *args)(vt[index])


def _com_rel(ptr):
    try:
        _com_fn(ptr, 2, ctypes.c_ulong)(ptr)
    except Exception:
        pass


def _endpoint_volume():
    """Мастер-громкость активного устройства вывода (0..1) или None при любой осечке."""
    de = ctypes.c_void_p()
    if _ole32.CoCreateInstance(ctypes.byref(_CLSID_MMDE), None, 1,
                               ctypes.byref(_IID_MMDE), ctypes.byref(de)) != 0:
        return None
    try:
        dev = ctypes.c_void_p()
        hr = _com_fn(de, 4, ctypes.c_long, ctypes.c_uint32, ctypes.c_uint32,
                     ctypes.POINTER(ctypes.c_void_p))(de, 0, 0, ctypes.byref(dev))
        if hr != 0:
            return None
        try:
            aev = ctypes.c_void_p()
            hr = _com_fn(dev, 3, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.c_uint32,
                         ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                dev, ctypes.byref(_IID_AEV), 23, None, ctypes.byref(aev))
            if hr != 0:
                return None
            try:
                v = ctypes.c_float()
                hr = _com_fn(aev, 9, ctypes.c_long, ctypes.POINTER(ctypes.c_float))(
                    aev, ctypes.byref(v))
                if hr != 0:
                    return None
                return float(v.value)
            finally:
                _com_rel(aev)
        finally:
            _com_rel(dev)
    finally:
        _com_rel(de)


def _pcm16_scaled(data, gain, is_float):
    """Блок захвата → PCM16 с множителем gain (зажим по краям; из float32 — точнее)."""
    import array
    n = _AUDIO_CHUNK * 2                       # кадры × 2 канала
    src = array.array("f" if is_float else "h")
    src.frombytes(data)
    if len(src) < n:
        n = len(src)
    out = array.array("h", bytes(_AUDIO_CHUNK * 4))
    k = gain * (32767.0 if is_float else 1.0)
    for i in range(n):
        v = src[i] * k
        if v > 32767.0:
            v = 32767.0
        elif v < -32768.0:
            v = -32768.0
        out[i] = int(v)
    return out.tobytes()


def _audio_pump():
    """Один на всё приложение: читает loopback и складывает блоки в очередь слушателя.
    При сбое устройства закрывает поток и пробует открыть заново (с паузой, чтобы
    не крутиться вхолостую)."""
    import pyaudiowpatch as pa
    try:
        _ole32.CoInitializeEx(None, 0)      # COM в этом потоке: чтение громкости
    except Exception:
        pass
    p = None
    st = None
    is_float = False
    fails = 0
    while True:
        try:
            if st is None:
                if p is None:
                    p = pa.PyAudio()
                try:
                    dev = p.get_default_wasapi_loopback()
                except Exception:
                    dev = None
                if dev is None:             # нет loopback-устройства — берём любой вход
                    ins = [p.get_device_info_by_index(i) for i in range(p.get_device_count())
                           if p.get_device_info_by_index(i).get("maxInputChannels")]
                    if not ins:
                        raise RuntimeError("нет устройств записи")
                    dev = ins[0]
                rate = int(dev["defaultSampleRate"])
                try:
                    st = p.open(format=pa.paFloat32, channels=2, rate=rate,
                                input=True, input_device_index=dev["index"],
                                frames_per_buffer=_AUDIO_CHUNK)
                    is_float = True         # float32: компенсация громкости без потерь
                except Exception:
                    st = p.open(format=pa.paInt16, channels=2, rate=rate,
                                input=True, input_device_index=dev["index"],
                                frames_per_buffer=_AUDIO_CHUNK)
                    is_float = False
            data = st.read(_AUDIO_CHUNK, exception_on_overflow=False)
            # если слушателей нет дольше грейса — гасим режим (решение и флаг атомарно)
            with _AUDIO_LOCK:
                was_idle = (_AUDIO_STATE["listeners"] <= 0 and
                            time.monotonic() - _AUDIO_STATE["last_active"] > _AUDIO_IDLE_SECONDS)
                if was_idle:
                    _AUDIO_STATE["pump"] = False
            if was_idle:
                try:
                    st.stop_stream()
                    st.close()
                except Exception:
                    pass
                try:
                    p.terminate()           # освобождаем устройство — новый старт будет с нуля
                except Exception:
                    pass
                return
            # громкость ПК не должна влиять: домножаем блок до уровня «как при 100%»
            vol = _endpoint_volume()
            if vol is not None and vol > 0.001:
                _AUDIO_VOL["v"] = vol
            cur = _AUDIO_VOL["v"]
            gain = (cur ** -_AUDIO_VOL_CURVE) if cur > 0 else 1.0
            if gain < 1.0:
                gain = 1.0
            elif gain > _AUDIO_VOL_MAX_GAIN:
                gain = _AUDIO_VOL_MAX_GAIN
            if is_float or gain > 1.001:
                data = _pcm16_scaled(data, gain, is_float)
            fails = 0
            with _AUDIO_LOCK:
                q = _AUDIO_STATE["queue"]
            if q is not None:
                try:
                    q.put_nowait(data)
                except queue.Full:
                    try:
                        q.get_nowait()      # слушатель не успевает — роняем самый старый блок
                    except queue.Empty:
                        pass
                    try:
                        q.put_nowait(data)
                    except queue.Full:
                        pass
        except Exception:
            fails += 1
            try:
                if st is not None:
                    st.stop_stream()
                    st.close()
            except Exception:
                pass
            st = None
            if fails >= 3:
                if p is not None:
                    try:
                        p.terminate()       # устройство заупрямилось — начнём с нуля
                    except Exception:
                        pass
                    p = None
                fails = 0
            time.sleep(2.0 if fails == 0 else 0.5)


def _audio_listener(q, my):
    """Блоки для HTTP-ответа: живой звук из очереди; в тишине — цифровая тишина тем же
    темпом (~100 мс блок), чтобы поток не замирал (см. пояснение выше)."""
    last_rx = time.monotonic()
    next_silence = last_rx + 0.35           # когда звука нет — по каким часам подмешивать тишину
    try:
        while True:
            with _AUDIO_LOCK:
                if _AUDIO_STATE["seq"] != my:
                    return                      # подключился другой — завершаемся
            now = time.monotonic()
            if now - last_rx >= 0.35:           # система молчит — тишина ровно по часам
                if now >= next_silence:
                    if now - next_silence > 1.0:
                        next_silence = now      # сильно отстали — не догоняем пачкой
                    next_silence += 0.1
                    yield _AUDIO_SILENCE
                    continue
                wait = next_silence - now
            else:
                wait = 0.05
            try:
                chunk = q.get(timeout=wait)
            except queue.Empty:
                chunk = None
            if chunk is not None:
                last_rx = time.monotonic()
                next_silence = last_rx + 0.35
                yield chunk
    finally:
        # слушатель ушёл: отмечаем время — насос сам остановится через грейс, если никого
        with _AUDIO_LOCK:
            _AUDIO_STATE["listeners"] = max(0, _AUDIO_STATE["listeners"] - 1)
            _AUDIO_STATE["last_active"] = time.monotonic()
            if _AUDIO_STATE["queue"] is q:
                _AUDIO_STATE["queue"] = None


@app.route("/api/audio/stream")
def api_audio_stream():
    """Живой слушатель звука компьютера: новый подключившийся вытесняет прежнего."""
    try:
        import pyaudiowpatch  # noqa: F401  (в собранном exe должен быть в hiddenimports)
    except Exception:
        return jsonify({"status": "error", "error": "нет захвата звука (pyaudiowpatch)"}), 501
    q = queue.Queue(maxsize=10)                 # окно ~1 секунда звука
    with _AUDIO_LOCK:
        _AUDIO_STATE["seq"] += 1
        my = _AUDIO_STATE["seq"]
        _AUDIO_STATE["queue"] = q
        _AUDIO_STATE["listeners"] += 1
        _AUDIO_STATE["last_active"] = time.monotonic()
        th = _AUDIO_STATE["thread"]
        need_pump = (not _AUDIO_STATE["pump"]) or (th is not None and not th.is_alive())
        if need_pump:
            _AUDIO_STATE["pump"] = True
            th = threading.Thread(target=_audio_pump, name="ptt-audio-pump", daemon=True)
            _AUDIO_STATE["thread"] = th
    if need_pump:
        th.start()
    return Response(_audio_listener(q, my), mimetype="audio/L16;rate=48000;channels=2",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.route("/api/pick_file", methods=["POST"])
def api_pick_file():
    """Нативный диалог выбора файла ЛЮБОГО типа. Путь берём у Windows, а не у браузера:
    браузер путь выбранного или перетащенного файла не отдаёт (приватность), а сервер
    работает на том же компьютере и видит файловую систему как обычная программа."""
    bad = _api_guard()
    if bad:
        return bad
    data = request.get_json(silent=True) or {}
    name = str(data.get("name") or "").strip()
    folder = str(data.get("folder") or "").strip()
    script = os.path.join(RES_DIR, "pick_file.py")
    if FROZEN:
        # Собранный exe — не интерпретатор Python: запускаем его же в режиме диалога.
        cmd = [sys.executable, "--pick-file", name, folder]
    elif os.path.exists(script):
        cmd = [sys.executable, script, name, folder]
    else:
        return jsonify({"status": "error", "error": "нет pick_file.py"}), 500
    try:
        r = subprocess.run(cmd,
                           capture_output=True, text=True, encoding="utf-8", timeout=600)
    except Exception as e:
        return jsonify({"status": "error", "error": "диалог не открылся: %s" % e}), 500
    path = (r.stdout or "").strip()
    if not path:
        return jsonify({"status": "cancel"})          # пользователь закрыл диалог
    _remember_folder(path)   # раз человек сам показал файл из папки — ищем в ней и дальше
    return jsonify({"status": "ok", "path": os.path.normpath(path)})


# --- Папки, которые показал пользователь (07.10.26) -------------------------------------------
# Быстрый поиск брошенного файла смотрит личные папки и корни дисков на один уровень — в
# музыкальную библиотеку вида H:\MUSIC\ABBA\1975 - ABBA\01.flac он не ныряет. Но если человек
# ХОТЬ РАЗ выбрал файл из такой папки сам (диалог выбора), он тем самым доверил её приложению:
# запоминаем её и с этого момента ищем в ней ГЛУБОКО. Список — рядом с graph.json.
FILE_FOLDERS_FILE = os.path.join(BASE_DIR, "file_folders.json")
FILE_FOLDERS_MAX = 50
FILE_FOLDER_DEPTH = 6          # музыка обычно лежит на 3–5 уровнях, берём с запасом


def _file_folders():
    try:
        with open(FILE_FOLDERS_FILE, encoding="utf-8") as f:
            lst = json.load(f)
        return lst if isinstance(lst, list) else []
    except Exception:
        return []


def _remember_folder(path):
    """Запомнить папку выбранного файла (без дублей, корень диска — не в счёт: он и так
    сканируется, но нырять в целый диск глубоко нельзя — съест весь лимит времени)."""
    try:
        d = os.path.normcase(os.path.normpath(os.path.dirname(path)))
        if not d or (len(d) == 3 and d.endswith(":\\")):
            return
        lst = _file_folders()
        if any(os.path.normcase(str(x)) == d for x in lst):
            return
        lst.append(d)
        if len(lst) > FILE_FOLDERS_MAX:
            lst = lst[-FILE_FOLDERS_MAX:]
        tmp = FILE_FOLDERS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(lst, f, ensure_ascii=False, indent=2)
        os.replace(tmp, FILE_FOLDERS_FILE)
    except Exception as e:
        print("[файлы] не смог запомнить папку:", e)


# --- Опознание брошенного файла по приметам (06.10.26) -----------------------------------------
# Браузер НЕ отдаёт путь перетащенного файла (защита Chrome) — но отдаёт его приметы: имя,
# размер и время изменения. Просьба Ярослава: «Я не должен совершать каких-либо дополнительных
# действий — автоматически». Поэтому ищем файл на диске, сверяя ВСЕ ТРИ приметы: имя (без учёта
# регистра, как в Windows), размер (точно) и время изменения (±2 с). Это не «поиск по имени»:
# совпадение трёх примет практически однозначно указывает на тот самый файл.
LOCATE_MAX_SECONDS = 2.5     # общий лимит обхода, чтобы бросок файла не «подвисал»
LOCATE_SKIP_DIRS = {'$recycle.bin', 'system volume information', 'windows', 'users',
                    'program files', 'program files (x86)', 'programdata', 'recovery',
                    'perflogs', 'appdata', 'node_modules', '.git'}


def _locate_file(name, size, mtime):
    """Файл с такими приметами: имя + размер + время изменения (±2 с). None — не нашли."""
    want = name.lower()
    deadline = time.time() + LOCATE_MAX_SECONDS
    home = os.path.expanduser("~")

    def match(p):
        try:
            st = os.stat(p)
        except OSError:
            return False
        return st.st_size == size and abs(st.st_mtime - mtime) <= 2.0

    def scan_one(folder):
        """Файл с нужным именем прямо в папке (сверяем приметы)."""
        if time.time() > deadline or not os.path.isdir(folder):
            return None
        try:
            for e in os.listdir(folder):
                if e.lower() != want:
                    continue
                p = os.path.join(folder, e)
                if os.path.isfile(p) and match(p):
                    return p
        except OSError:
            pass
        return None

    def scan(folder, depth):
        """Глубина 0 — только папка; 1 — и её подпапки первым уровнем; больше — рекурсивно."""
        hit = scan_one(folder)
        if hit or depth <= 0:
            return hit
        try:
            subs = sorted(os.listdir(folder))
        except OSError:
            return None
        for e in subs:
            low = e.lower()
            if low in LOCATE_SKIP_DIRS or low.startswith('.'):
                continue
            if time.time() > deadline:
                return None
            hit = scan(os.path.join(folder, e), depth - 1)
            if hit:
                return hit
        return None

    # 0. Папки, которые человек сам показывал через диалог выбора: раз он однажды выбрал
    # файл из такой папки, ищем в ней глубоко (музыкальные библиотеки на 3–5 уровнях).
    for d in _file_folders():
        if time.time() > deadline:
            break
        hit = scan(d, FILE_FOLDER_DEPTH)
        if hit:
            return hit

    # 1. Личные папки: файлы чаще всего лежат тут (с одним уровнем вложенности).
    fast = [
        os.path.join(home, "Desktop"), os.path.join(home, "Downloads"),
        os.path.join(home, "Documents"), os.path.join(home, "Pictures"),
        os.path.join(home, "Music"), os.path.join(home, "Videos"),
        BASE_DIR,
        os.path.join(BASE_DIR, "device_files", "phone"),
        os.path.join(BASE_DIR, "device_files", "tablet"),
        os.path.join(BASE_DIR, "device_files", "inbox"),
        os.path.join(BASE_DIR, "hermes_files"),
    ]
    try:                                    # облачные папки (OneDrive, Яндекс.Диск, ...), если есть
        for e in os.listdir(home):
            low = e.lower()
            if low.startswith(("onedrive", "yandex", "яндекс", "dropbox", "google drive")):
                fast.append(os.path.join(home, e))
    except OSError:
        pass
    for d in fast:
        hit = scan(d, 1)
        if hit:
            return hit

    # 2. Корни дисков: файл мог лежать прямо на диске (например, G:\) или в его папке.
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        if time.time() > deadline:
            break
        root = letter + ":\\"
        if os.path.exists(root):
            hit = scan(root, 1)
            if hit:
                return hit
    return None


@app.route("/api/locate_file", methods=["POST"])
def api_locate_file():
    """Найти брошенный файл по приметам {name, size, mtime(сек)}; 'none' — не нашли."""
    bad = _api_guard()
    if bad:
        return bad
    data = request.get_json(silent=True) or {}
    name = os.path.basename(str(data.get("name") or "").strip().strip('"'))
    try:
        size = int(data.get("size", -1))
        mtime = float(data.get("mtime", 0))
    except (TypeError, ValueError):
        return jsonify({"status": "error", "error": "плохие приметы файла"}), 400
    if not name or size < 0:
        return jsonify({"status": "none"})
    hit = _locate_file(name, size, mtime)
    if not hit:
        return jsonify({"status": "none"})
    _remember_folder(hit)    # файл нашёлся в какой-то папке — раз человек с ней работает,
                             # ищем в ней и дальше глубоко (бросок файлов с 07.10.26)
    return jsonify({"status": "ok", "path": os.path.normpath(hit)})


def _top_windows():
    """Хэндлы настоящих видимых окон (с заголовком и размером) — {hwnd: pid}."""
    user32 = ctypes.windll.user32
    out = {}

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def enum_proc(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        if user32.GetWindow(hwnd, 4):                       # GW_OWNER — дочернее диалоговое
            return True
        if user32.GetWindowLongW(hwnd, -20) & 0x00020000:   # WS_EX_TOOLWINDOW — служебное
            return True
        if not user32.GetWindowTextLengthW(hwnd):
            return True
        r = ctypes.wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        if r.right - r.left < 100 or r.bottom - r.top < 100:
            return True
        wpid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        out[hwnd] = wpid.value
        return True

    user32.EnumWindows(enum_proc, 0)
    return out


def _bring_window_to_front(hwnd):
    """Поднять чужое окно наверх. Из фонового процесса (наш сервер) Windows просто так не
    разрешает SetForegroundWindow — нужны три законных способа вместе (07.10.26, после того
    как первый вариант с неверной константой 0x0009 ничего не менял):
      1) ForegroundLockTimeout — НАСТОЯЩИЕ константы 0x2000/0x2001 (0x0009 — давно мёртвая
         опция, на неё я и напоролся);
      2) «нажатие Alt» (keybd_event VK_MENU) — ещё один способ снять запрет;
      3) AttachThreadInput — присоединяемся к потоку активного окна, и фокус можно забрать.
    Плюс topmost-вспышка: она поднимает окно по z-порядку даже если фокус не отдали."""
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        SPI_GETLOCK, SPI_SETLOCK = 0x2000, 0x2001
        old = ctypes.c_uint32(0xFFFFFFFF)
        got = bool(user32.SystemParametersInfoW(SPI_GETLOCK, 0, ctypes.byref(old), 0))
        if got:
            user32.SystemParametersInfoW(SPI_SETLOCK, 0, ctypes.c_void_p(0), 0)
        user32.keybd_event(0x12, 0, 0, 0)                   # VK_MENU down
        user32.keybd_event(0x12, 0, 2, 0)                   # VK_MENU up
        fg = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) or 0
        my_tid = kernel32.GetCurrentThreadId()
        attached = bool(fg_tid and fg_tid != my_tid and
                        user32.AttachThreadInput(my_tid, fg_tid, True))
        try:
            user32.ShowWindow(hwnd, 9)                      # SW_RESTORE (свёрнутое тоже поднимем)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            user32.SetActiveWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(my_tid, fg_tid, False)
        SWP = 0x0002 | 0x0001                               # NOMOVE|NOSIZE
        user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, SWP)      # HWND_TOPMOST
        user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, SWP)      # HWND_NOTOPMOST (вверху, но не приклеено)
        if got and old.value != 0xFFFFFFFF:
            user32.SystemParametersInfoW(SPI_SETLOCK, 0, ctypes.c_void_p(old.value), 0)
        return True
    except Exception as e:
        print("[окно] поднять не удалось:", e)
        return False


@app.route("/api/open_file", methods=["POST"])
def api_open_file():
    """Открыть файл-ссылку стандартной программой системы (Windows: os.startfile)."""
    bad = _api_guard()
    if bad:
        return bad
    data = request.get_json(silent=True) or {}
    path = str(data.get("path") or "").strip().strip('"')
    if not path or not os.path.isabs(path):
        return jsonify({"status": "error", "error": "нужен полный путь к файлу"}), 400
    if not os.path.isfile(path):
        return jsonify({"status": "error", "error": "файл не найден"}), 404
    before = set(_top_windows()) if sys.platform == "win32" else set()
    try:
        if hasattr(os, "startfile"):
            os.startfile(path)                        # Windows: ассоциация системы (Блокнот, плеер и т.п.)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])
    except Exception as e:
        return jsonify({"status": "error", "error": "не удалось открыть: %s" % e}), 500
    # Окно запущенной программы должно оказаться поверх всех (07.10.26): AIMP выпрыгивает сам,
    # а MPC-HC при запуске из фонового сервера открывался под окном PlannerTaTe. Ищем НОВОЕ
    # окно (появилось после startfile); если плеер был запущен и окно просто обновилось —
    # берём окно, в заголовке которого имя файла.
    if sys.platform == "win32":
        def lift():
            stem = os.path.splitext(os.path.basename(path))[0].lower()
            found = None
            # холодный плеер/Word показывает окно 5–10 с: ждём до ~15 с
            for _ in range(75):
                time.sleep(0.2)
                now = _top_windows()
                fresh = [h for h in now if h not in before]
                if fresh:
                    found = fresh[0]
                    break
                user32 = ctypes.windll.user32
                for h in now:
                    n = user32.GetWindowTextLengthW(h)
                    if n:
                        buf = ctypes.create_unicode_buffer(n + 1)
                        user32.GetWindowTextW(h, buf, n + 1)
                        if stem and stem in buf.value.lower():
                            found = h
                            break
                if found:
                    break
            if not found:
                return
            # поднимаем и проверяем; некоторые плееры сами сбрасывают себя вниз — повторим
            user32 = ctypes.windll.user32
            for attempt in range(3):
                _bring_window_to_front(found)
                time.sleep(0.6)
                if user32.GetForegroundWindow() == found:
                    return
        threading.Thread(target=lift, daemon=True).start()
    return jsonify({"status": "ok"})


# --- Видео в карточке на холсте: поток файла для встроенного плеера (06.11.26) ---------------
# Просьба Ярослава: «включать видео прямо в карточке на холсте». Браузер играет видео только
# потоком с поддержкой Range (перемотка), поэтому отдаём локальный файл через
# send_file(conditional=True). Голый путь в src <video> не ставим: сначала JS просит пропуск
# (POST /api/media/open — под той же защитой, что open_file), затем короткоживущий токен едет
# в src. Так чужая страница в браузере не сможет тянуть файлы с этого компьютера.
_MEDIA_VIDEO_EXT = {"mp4", "m4v", "webm", "mov", "mkv", "avi", "ogv", "ts"}
_MEDIA_TICKETS = {}                  # токен -> (путь, срок годности)
_MEDIA_TICKET_TTL = 6 * 3600         # хватает на долгий просмотр и перемотки


def _media_ticket(path):
    now = time.time()
    for k in [k for k, v in list(_MEDIA_TICKETS.items()) if v[1] < now]:
        _MEDIA_TICKETS.pop(k, None)
    tok = secrets.token_hex(16)
    _MEDIA_TICKETS[tok] = (path, now + _MEDIA_TICKET_TTL)
    return tok


@app.route("/api/media/open", methods=["POST"])
def api_media_open():
    """Разрешение на проигрывание файла: проверяем, что это видео, и выдаём адрес потока."""
    bad = _api_guard()
    if bad:
        return bad
    data = request.get_json(silent=True) or {}
    path = str(data.get("path") or "").strip().strip('"')
    if not path or not os.path.isabs(path):
        return jsonify({"status": "error", "error": "нужен полный путь к файлу"}), 400
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    if ext not in _MEDIA_VIDEO_EXT:
        return jsonify({"status": "error", "error": "это не видео"}), 400
    if not os.path.isfile(path):
        return jsonify({"status": "error", "error": "файл не найден"}), 404
    return jsonify({"status": "ok", "url": "/api/media?t=" + _media_ticket(path)})


@app.route("/api/media", methods=["GET"])
def api_media():
    """Поток видео по пропуску (Range поддерживает send_file — нужен для перемотки)."""
    tok = (request.args.get("t") or "").strip()
    rec = _MEDIA_TICKETS.get(tok)
    if not rec or rec[1] < time.time():
        return jsonify({"status": "error", "error": "пропуск недействителен"}), 403
    if not os.path.isfile(rec[0]):
        return jsonify({"status": "error", "error": "файл не найден"}), 404
    return send_file(rec[0], conditional=True)


# --- Файлы для устройств: с плитки «Смартфон»/«Планшет» на устройство (06.10.26) --------------
# Просьба Ярослава: файл, брошенный на плитку устройства, «начинает копироваться» на телефон
# или планшет. Кладём файл в очередь BASE_DIR/device_files/<устройство>/ — устройство заберёт
# её при ближайшей синхронизации (чтение очереди добавим в приложение телефона отдельным шагом).
# Защита как у прочих файловых действий: только с этого компьютера и со своим заголовком клиента.
DEVICE_FILES_DIR = os.path.join(BASE_DIR, "device_files")


def _safe_file_name(name):
    """Имя файла без путей и запрещённых в Windows символов."""
    name = os.path.basename(str(name or "")).replace("\\", "_").replace("/", "_")
    name = "".join(ch for ch in name if ch not in '<>:"|?*').strip().strip(".")
    return name or "file"


@app.route("/api/device/file", methods=["POST"])
def api_device_file():
    bad = _api_guard()
    if bad:
        return bad
    dev = (request.args.get("device") or "").strip().lower()
    if dev not in ("phone", "tablet"):
        return jsonify({"status": "error", "error": "device должен быть phone или tablet"}), 400
    f = request.files.get("file")
    if f is None:
        return jsonify({"status": "error", "error": "файл не получен"}), 400
    folder = os.path.join(DEVICE_FILES_DIR, dev)
    os.makedirs(folder, exist_ok=True)
    name = _safe_file_name(f.filename)
    base, ext = os.path.splitext(name)
    path = os.path.join(folder, name)
    n = 2
    while os.path.exists(path):                      # одинаковые имена не затираем
        path = os.path.join(folder, "%s (%d)%s" % (base, n, ext))
        n += 1
    f.save(path)
    size = os.path.getsize(path)
    print("[устройство] файл для %s: %s (%d байт)" % (dev, os.path.basename(path), size))
    return jsonify({"status": "ok", "name": os.path.basename(path), "size": size})


@app.route("/api/device/files", methods=["GET"])
def api_device_files():
    """Очередь файлов для устройства (просьба Ярослава 06.10.26): телефон читает её при
    синхронизации и в приложении появляются «Файлы с компьютера» со ссылками."""
    dev = (request.args.get("device") or "").strip().lower()
    if dev not in ("phone", "tablet"):
        return jsonify({"status": "error", "error": "device должен быть phone или tablet"}), 400
    folder = os.path.join(DEVICE_FILES_DIR, dev)
    items = []
    try:
        for name in sorted(os.listdir(folder)):
            p = os.path.join(folder, name)
            if os.path.isfile(p):
                st = os.stat(p)
                items.append({"name": name, "size": int(st.st_size), "mtime": int(st.st_mtime)})
    except FileNotFoundError:
        pass
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500
    return jsonify({"status": "ok", "items": items})


@app.route("/api/device/file/get", methods=["GET"])
def api_device_file_get():
    """Скачать устройству файл из его очереди. Только из своей папки — имя проверяем
    на «путь наружу», чтобы из сети нельзя было вытащить произвольный файл."""
    dev = (request.args.get("device") or "").strip().lower()
    if dev not in ("phone", "tablet"):
        return jsonify({"status": "error", "error": "device должен быть phone или tablet"}), 400
    raw = str(request.args.get("name") or "")
    name = _safe_file_name(raw)
    if not raw or name != raw:
        return jsonify({"status": "error", "error": "плохое имя файла"}), 400
    folder = os.path.abspath(os.path.join(DEVICE_FILES_DIR, dev))
    look = os.path.abspath(os.path.join(folder, name))
    if not look.startswith(folder + os.sep) or not os.path.isfile(look):
        return jsonify({"status": "error", "error": "файл не найден"}), 404
    return send_file(look, as_attachment=True, download_name=name)


def _add_inbox_card(name, path, dev):
    """Карточка-ссылка на файл, приехавший с устройства: встаёт рядом с панелью устройства,
    как задачи с телефона. Кладём её и в «парковку» (phone_tasks.json) — браузер держит граф
    в памяти, и без этого его следующее сохранение стёрло бы карточку (тот же приём, что у
    задач с телефона, проверено 06.10.26)."""
    with open(GRAPH_FILE, encoding="utf-8") as f:
        graph = json.load(f)
    nodes = graph.get("nodes") or []
    links = graph.get("links")
    if isinstance(links, dict):
        links = list(links.values())
    if not isinstance(links, list):
        links = []
    template = next((n for n in nodes if (n.get("kind") or "task") == "task"), None)
    _id_base = _device_id_base(dev)
    _used = [int(n.get("id") or 0) for n in nodes
             if _id_base <= int(n.get("id") or 0) < _id_base + 1000000]
    nid = (max(_used) + 1) if _used else _id_base + 1
    _base_size = list(template.get("size")) if template and template.get("size") else [100, 56]
    size = _file_card_size_for(name, _base_size)
    dev_node = next((n for n in nodes if (n.get("kind") or "") == "device"
                     and (n.get("device") or "phone") == dev), None)
    if dev_node is not None:
        ppos = dev_node.get("pos") or [0, 0]
        psize = dev_node.get("size") or [56, 56]
        pos = _find_nearest_free_pos(nodes, int(ppos[0]) + int(psize[0]) + 18, int(ppos[1]),
                                     int(size[0]), int(size[1]))
    else:
        pos = _find_free_pos(nodes, int(size[0]), int(size[1]))
    order0 = max([int(n.get("order") or 0) for n in nodes] + [0])
    node = _phone_card(template, nid, pos, size, name, "task")
    node["order"] = order0 + 1
    node["status"] = "waiting"
    # Описание «Файл с телефона/планшета» не пишем (просьба Ярослава 06.10.26: «не надо писать,
    # что у нас телефона — у неё же есть связь, которая на это указывает»).
    node["files"] = [path]
    nodes.append(node)
    new_links = []
    if dev_node is not None:
        _lused = [int(l[0]) for l in links
                  if isinstance(l, list) and l and DEV_LINK_BASE <= int(l[0] or 0) < DEV_LINK_BASE + 1000000]
        lid = (max(_lused) if _lused else DEV_LINK_BASE) + 1
        new_links.append([lid, int(dev_node["id"]), 0, nid, 0, "*"])
        if node.get("inputs"):
            node["inputs"][0]["link"] = lid
        douts = dev_node.get("outputs") or []
        if douts:
            cur = douts[0].get("links")
            douts[0]["links"] = (list(cur) if isinstance(cur, list) else []) + [lid]
    graph["nodes"] = nodes
    graph["links"] = links + new_links
    _plain_ids = [int(n.get("id") or 0) for n in nodes if int(n.get("id") or 0) < PHONE_ID_BASE]
    graph["last_node_id"] = max([int(graph.get("last_node_id") or 0)] + _plain_ids)
    _write_graph(graph, tag="device_file")
    pending = _phone_tasks_load()
    pending[str(nid)] = {"node": node, "links": new_links}
    _phone_tasks_save(pending)
    print("[устройство] карточка-файл id " + str(nid) + ": " + name)
    return nid


@app.route("/api/device/upload", methods=["POST"])
def api_device_upload():
    """Файлы ОТ устройства на компьютер (просьба Ярослава 06.10.26): кладём в
    device_files/inbox/, а рядом с панелью устройства появляется карточка-ссылка на файл."""
    dev = (request.args.get("device") or "").strip().lower()
    # 29.11.26: файл может прийти с пользовательского устройства (d3, d4, …).
    _known = {d["id"] for d in _device_tiles(load_graph_nodes())}
    if dev not in _known:
        dev = "tablet" if dev == "tablet" else "phone"
    folder = os.path.join(DEVICE_FILES_DIR, "inbox")
    os.makedirs(folder, exist_ok=True)
    saved = []
    for f in (request.files.getlist("file") or []):
        if f is None or not str(f.filename or "").strip():
            continue
        name = _safe_file_name(f.filename)
        base, ext = os.path.splitext(name)
        path = os.path.join(folder, name)
        n = 2
        while os.path.exists(path):
            path = os.path.join(folder, "%s (%d)%s" % (base, n, ext))
            n += 1
        f.save(path)
        size = os.path.getsize(path)
        saved.append({"name": os.path.basename(path), "size": size, "path": os.path.normpath(path)})
        print("[устройство] файл с %s: %s (%d байт)" % (dev, os.path.basename(path), size))
    if not saved:
        return jsonify({"status": "error", "error": "файл не получен"}), 400
    cards = []
    for rec in saved:
        try:
            cards.append(_add_inbox_card(rec["name"], rec["path"], dev))
        except Exception as e:
            print("[устройство] карточку для файла не создал:", e)
    return jsonify({"status": "ok", "saved": saved, "cards": cards})


# --- Чат с Hermes (просьба Ярослава 06.10.26) ---------------------------------------------
# Кнопка «Hermes» в приложении телефона: сообщение уезжает на компьютер в файл hermes_chat.jsonl,
# агент Hermes отвечает в тот же файл, приложение показывает ленту. Канал пробуждения агента —
# вебхук Hermes на этом же компьютере (мгновенно); если недоступен — сообщение дождётся ответа,
# ничего не теряется. Секрет вебхука лежит файлом рядом с graph.json (в код не зашит).
HERMES_CHAT_FILE = os.path.join(BASE_DIR, "hermes_chat.jsonl")
HERMES_FILES_DIR = os.path.join(BASE_DIR, "hermes_files")   # вложения чата «Hermes» (06.10.26)
HERMES_WEBHOOK_URL = os.environ.get("HERMES_WEBHOOK_URL", "http://127.0.0.1:8644/webhooks/plannertate-chat")
_HERMES_LOCK = threading.Lock()


def _hermes_webhook_secret():
    v = (os.environ.get("HERMES_WEBHOOK_SECRET") or "").strip()
    if v:
        return v
    try:
        with open(os.path.join(BASE_DIR, "hermes_webhook_secret.txt"), encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""


def _hermes_chat_load():
    items = []
    try:
        with open(HERMES_CHAT_FILE, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if isinstance(rec, dict) and (rec.get("text") or rec.get("file_name")):
                    items.append(rec)
    except FileNotFoundError:
        pass
    return items


def _hermes_chat_append(kind, text, **extra):
    with _HERMES_LOCK:
        items = _hermes_chat_load()
        nid = max([int(i.get("id") or 0) for i in items] + [0]) + 1
        import datetime as _hdt        # как принято в этом файле — модуль берём внутри функции
        rec = {"id": nid, "ts": _hdt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
               "from": kind, "text": text}
        rec.update(extra)
        with open(HERMES_CHAT_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec


def _hermes_wake(rec):
    """Разбудить Hermes: POST на локальный вебхук Hermes — в фоне, чтобы телефону отвечали
    мгновенно. Подпись — generic HMAC V2: hex HMAC-SHA256 от "<unix>.<body>"."""
    def run():
        try:
            secret = _hermes_webhook_secret()
            if not secret:
                print("[hermes] секрет вебхука не задан — ответ придёт при следующем запуске")
                return
            wake_text = rec.get("text") or ""
            if rec.get("file_name"):
                wake_text = (wake_text + "\n[к сообщению приложен файл: %s | %s]"
                             % (rec.get("file_name"), rec.get("file_path") or "")).strip()
            body = json.dumps({"source": "plannertate", "id": rec.get("id"),
                               "text": wake_text, "device": rec.get("device") or "phone",
                               "ts": rec.get("ts")}, ensure_ascii=False).encode("utf-8")
            ts = str(int(time.time()))
            req = urllib.request.Request(HERMES_WEBHOOK_URL, data=body, method="POST")
            req.add_header("Content-Type", "application/json; charset=utf-8")
            req.add_header("X-Webhook-Timestamp", ts)
            sig = hmac.new(secret.encode("utf-8"), ts.encode() + b"." + body,
                           hashlib.sha256).hexdigest()
            req.add_header("X-Webhook-Signature-V2", sig)
            urllib.request.urlopen(req, timeout=6).read()
            print("[hermes] вебхук отправлен")
        except Exception as e:
            print("[hermes] вебхук не дошёл:", e)
    threading.Thread(target=run, daemon=True).start()


@app.route("/api/hermes/chat", methods=["GET", "POST"])
def api_hermes_chat():
    """Лента чата с Hermes: POST — сообщение от телефона, GET — записи новее since=<id>."""
    if request.method == "GET":
        try:
            since = int(request.args.get("since") or 0)
        except Exception:
            since = 0
        items = [i for i in _hermes_chat_load() if int(i.get("id") or 0) > since]
        return jsonify({"status": "ok", "items": items[-200:]})
    data = request.get_json(silent=True) or {}
    text = str(data.get("text") or "").strip()
    if not text:
        return jsonify({"status": "error", "error": "пустое сообщение"}), 400
    rec = _hermes_chat_append("user", text[:4000],
                              device=(str(data.get("device") or "") or "phone"))
    _hermes_wake(rec)
    return jsonify({"status": "ok", "id": rec["id"]})


@app.route("/api/hermes/reply", methods=["POST"])
def api_hermes_reply():
    """Ответ Hermes в чат (зовёт скрипт-мост hermes_chat_reply.py с этого компьютера)."""
    bad = _api_guard()
    if bad:
        return bad
    data = request.get_json(silent=True) or {}
    text = str(data.get("text") or "").strip()
    if not text:
        return jsonify({"status": "error", "error": "пустой ответ"}), 400
    rec = _hermes_chat_append("hermes", text[:8000], reply_to=data.get("id"))
    print("[hermes] ответ записан: id " + str(rec["id"]))
    return jsonify({"status": "ok", "id": rec["id"]})


@app.route("/api/hermes/attach", methods=["POST"])
def api_hermes_attach():
    """Файл из чата телефона (просьба Ярослава 06.10.26): сохраняем в hermes_files рядом
    с graph.json, в ленте появляется запись с именем файла, а Hermes получает пометку
    с полным путём — он может прочитать файл инструментом hermes_chat_file."""
    f = request.files.get("file")
    if f is None or not str(f.filename or "").strip():
        return jsonify({"status": "error", "error": "файл не получен"}), 400
    text = str(request.form.get("text") or "").strip()
    device = str(request.form.get("device") or "").strip() or "phone"
    os.makedirs(HERMES_FILES_DIR, exist_ok=True)
    name = _safe_file_name(f.filename)
    base, ext = os.path.splitext(name)
    path = os.path.join(HERMES_FILES_DIR, name)
    n = 2
    while os.path.exists(path):
        path = os.path.join(HERMES_FILES_DIR, "%s (%d)%s" % (base, n, ext))
        n += 1
    f.save(path)
    size = os.path.getsize(path)
    rec = _hermes_chat_append("user", text[:4000], device=device,
                              file_name=os.path.basename(path),
                              file_path=os.path.normpath(path),
                              file_size=size)
    _hermes_wake(rec)
    print("[hermes] вложение из чата: %s (%d байт)" % (os.path.basename(path), size))
    return jsonify({"status": "ok", "id": rec["id"], "file": os.path.basename(path)})


# --- Чат «Codex» из мобильного приложения (просьба Ярослава 23.11.26) ------------------------
# Вторая кнопка на телефоне рядом с «Hermes чат». Сообщение уезжает на компьютер в файл
# codex_chat.jsonl, сервер приложения сам запускает Codex CLI (`codex exec`) в режиме
# ТОЛЬКО ЧТЕНИЕ (файлы видит, но не меняет) и кладёт ответ обратно в ленту. Задачи идут
# по одной в очереди — Codex не любит параллельные запуски в одной папке.
CODEX_CHAT_FILE = os.path.join(BASE_DIR, "codex_chat.jsonl")
CODEX_FILES_DIR = os.path.join(BASE_DIR, "codex_files")   # вложения чата Codex (23.11.26)
CODEX_CHAT_DIR = os.environ.get("PLANNERTATE_CODEX_DIR") or os.path.join(os.path.expanduser("~"), "Projects")
_CODEX_CHAT_LOCK = threading.Lock()
_CODEX_QUEUE = queue.Queue()
_CODEX_WORKER = {"started": False}


def _codex_chat_load():
    items = []
    try:
        with open(CODEX_CHAT_FILE, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if isinstance(rec, dict) and rec.get("text"):
                    items.append(rec)
    except FileNotFoundError:
        pass
    return items


def _codex_chat_append(kind, text, **extra):
    with _CODEX_CHAT_LOCK:
        items = _codex_chat_load()
        nid = max([int(i.get("id") or 0) for i in items] + [0]) + 1
        import datetime as _cdt
        rec = {"id": nid, "ts": _cdt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
               "from": kind, "text": text}
        rec.update(extra)
        with open(CODEX_CHAT_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec


def _chat_file_text(path, limit=20000):
    """Текст вложения для промпта Codex: песочница read-only не пускает его за пределы
    рабочей папки (проверено 23.11.26 — и с --add-dir тоже), поэтому текстовые файлы
    передаём содержимым. Бинарные — только именем и размером."""
    try:
        with open(path, "rb") as f:
            data = f.read(limit * 4 + 4)
    except Exception:
        return ""
    if b"\x00" in data[:4096]:
        return ""
    for enc in ("utf-8", "cp1251", "utf-16"):
        try:
            return data.decode(enc)[:limit]
        except Exception:
            continue
    return ""


def _codex_run_one(rec):
    """Один вопрос → один запуск Codex. Песочница read-only: файлы читает, но не меняет."""
    qid = rec.get("id")
    exe = _codex_exe()
    if not exe:
        _codex_chat_append("codex", "Codex не найден на этом компьютере.", reply_to=qid)
        return
    prompt = ("Ты помогаешь Ярославу с его проектами на этом компьютере. "
              "Отвечай по-русски, коротко и по делу.\n\n" + (rec.get("text") or ""))
    if rec.get("file_name"):
        prompt += ("\n[к сообщению приложен файл: %s | %s]" % (rec.get("file_name"),
                                                             rec.get("file_path") or ""))
        body = rec.get("file_text") or ""
        if body:
            prompt += ("\n--- содержимое файла %s ---\n%s\n--- конец файла ---"
                       % (rec.get("file_name"), body))
        else:
            prompt += " (файл нетекстовый или слишком большой — доступны только имя и размер)"
    cmd = [exe, "exec", "--skip-git-repo-check", "--sandbox", "read-only",
           "--color", "never", prompt]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        r = subprocess.run(cmd, cwd=CODEX_CHAT_DIR, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=900, creationflags=flags)
    except subprocess.TimeoutExpired:
        _codex_chat_append("codex", "Codex не успел за 15 минут — задача прервана.", reply_to=qid)
        return
    except Exception as e:
        _codex_chat_append("codex", "Не удалось запустить Codex: %s" % e, reply_to=qid)
        return
    out = (r.stdout or "").strip()
    if r.returncode != 0:
        tail = ((r.stderr or "") + "\n" + out).strip().splitlines()
        msg = "\n".join(tail[-12:]) if tail else ("код " + str(r.returncode))
        _codex_chat_append("codex", "Не получилось (код %d):\n%s" % (r.returncode, msg[:3000]),
                           reply_to=qid)
        return
    if not out:
        out = (r.stderr or "").strip() or "Пустой ответ Codex."
    _codex_chat_append("codex", out[:8000], reply_to=qid)


def _codex_worker():
    while True:
        rec = _CODEX_QUEUE.get()
        try:
            _codex_run_one(rec)
        except Exception as e:
            try:
                _codex_chat_append("codex", "Ошибка: %s" % e, reply_to=rec.get("id"))
            except Exception:
                pass
        finally:
            _CODEX_QUEUE.task_done()


@app.route("/api/codex/chat", methods=["GET", "POST"])
def api_codex_chat():
    """Лента чата с Codex: POST — сообщение от телефона, GET — записи новее since=<id>."""
    if request.method == "GET":
        try:
            since = int(request.args.get("since") or 0)
        except Exception:
            since = 0
        items = [i for i in _codex_chat_load() if int(i.get("id") or 0) > since]
        return jsonify({"status": "ok", "items": items[-200:]})
    data = request.get_json(silent=True) or {}
    text = str(data.get("text") or "").strip()
    if not text:
        return jsonify({"status": "error", "error": "пустое сообщение"}), 400
    rec = _codex_chat_append("user", text[:4000],
                             device=(str(data.get("device") or "") or "phone"))
    _CODEX_QUEUE.put(rec)
    with _CODEX_CHAT_LOCK:
        if not _CODEX_WORKER["started"]:
            _CODEX_WORKER["started"] = True
            threading.Thread(target=_codex_worker, daemon=True).start()
    return jsonify({"status": "ok", "id": rec["id"]})


@app.route("/api/codex/attach", methods=["POST"])
def api_codex_attach():
    """Файл из чата Codex (23.11.26): сохраняем в codex_files рядом с graph.json,
    в ленте — запись с именем файла, Codex получает пометку с полным путём и может
    прочитать файл (песочница read-only)."""
    f = request.files.get("file")
    if f is None or not str(f.filename or "").strip():
        return jsonify({"status": "error", "error": "файл не получен"}), 400
    text = str(request.form.get("text") or "").strip()
    device = str(request.form.get("device") or "").strip() or "phone"
    os.makedirs(CODEX_FILES_DIR, exist_ok=True)
    name = _safe_file_name(f.filename)
    base, ext = os.path.splitext(name)
    path = os.path.join(CODEX_FILES_DIR, name)
    n = 2
    while os.path.exists(path):
        path = os.path.join(CODEX_FILES_DIR, "%s (%d)%s" % (base, n, ext))
        n += 1
    f.save(path)
    size = os.path.getsize(path)
    rec = _codex_chat_append("user", text[:4000], device=device,
                             file_name=os.path.basename(path),
                             file_path=os.path.normpath(path),
                             file_size=size,
                             file_text=_chat_file_text(path))
    _CODEX_QUEUE.put(rec)
    with _CODEX_CHAT_LOCK:
        if not _CODEX_WORKER["started"]:
            _CODEX_WORKER["started"] = True
            threading.Thread(target=_codex_worker, daemon=True).start()
    print("[codex] вложение из чата: %s (%d байт)" % (os.path.basename(path), size))
    return jsonify({"status": "ok", "id": rec["id"], "file": os.path.basename(path)})


# --- Кнопка «Установить MCP на Hermes» (просьба Ярослава 06.10.26) ---------------------------
# Приложение НЕ ставит MCP само (решение Ярослава): кнопка показывает готовое сообщение
# с путями к файлам — его копируют и отправляют Hermes, а тот ставит сервер своим ходом.
def _mcp_server_file():
    """Где лежит файл MCP-сервера: сначала РЯДОМ С ПРОГРАММОЙ (туда его кладёт установщик —
    именно этот путь показывается в сообщении: «куда поставилось, оттуда и подключаем»),
    затем репозиторий проекта, затем сборка."""
    repo = os.path.join(os.path.expanduser("~"), "PycharmProjects", "PlannerTaTe",
                        "mcp", "plannertate_mcp.py")
    repo2 = os.path.join(os.path.expanduser("~"), "Projects", "PlannerTaTe",
                         "mcp", "plannertate_mcp.py")
    for cand in (os.path.join(PROG_DIR, "mcp", "plannertate_mcp.py"),
                 repo2,
                 repo,
                 os.path.join(RES_DIR, "mcp", "plannertate_mcp.py")):
        if os.path.isfile(cand):
            return os.path.normpath(cand)
    return os.path.normpath(repo2)          # ничего не нашли — покажем ожидаемый путь


def _hermes_home():
    """Папка Hermes на этом компьютере (нужна только для строки «уже подключён или нет»)."""
    for cand in (os.environ.get("HERMES_HOME"),
                 os.path.join(os.environ.get("LOCALAPPDATA") or "", "hermes"),
                 os.path.join(os.path.expanduser("~"), ".hermes")):
        if cand and os.path.isdir(cand):
            return cand
    return ""


@app.route("/api/mcp/info", methods=["GET"])
def api_mcp_info():
    """Что показать в окне «Установить MCP на Hermes»: статус и готовое сообщение с путями."""
    import re as _re
    server = _mcp_server_file()
    graph = os.path.normpath(GRAPH_FILE)
    installed = False
    hh = _hermes_home()
    try:
        with open(os.path.join(hh, "config.yaml"), encoding="utf-8") as f:
            conf = f.read()
        installed = bool(_re.search(r"mcp_servers:\s*\n\s+plannertate:", conf))
    except Exception:
        installed = False
    text = ("Установи MCP-сервер для моего приложения PlannerTaTe.\n"
            "Файл сервера: %s\n"
            "Работать он должен с моим графом: %s\n"
            "Зарегистрируй его в Hermes как MCP-сервер \"plannertate\" — чтобы у тебя появились "
            "инструменты для моих задач, файлов и чата «Hermes».\n"
            "\n"
            "Затем настрой канал чата «Hermes» — без этого сообщения с телефона не будут тебя будить:\n"
            "1. Проверь, что платформа вебхуков включена и слушает порт 8644 (hermes webhook list "
            "подскажет; если ещё не включена — включи).\n"
            "2. Сгенерируй секрет вебхука — 64 знака hex (например, secrets.token_hex(32)).\n"
            "3. Сохрани его файлом hermes_webhook_secret.txt рядом с graph.json (в папке данных "
            "приложения) — им приложение подписывает каждое сообщение.\n"
            "4. Создай подписку Hermes ({text} и имена инструментов в промпте сохрани дословно):\n"
            "   hermes webhook subscribe plannertate-chat --deliver log --secret <СЕКРЕТ> "
            "--prompt \"Пользователь прислал сообщение из чата «Hermes» приложения PlannerTaTe. "
            "Его текст: {text}. Посмотри контекст инструментом hermes_chat_read (MCP plannertate), "
            "ответь по-русски коротко и по делу. ОБЯЗАТЕЛЬНОЕ финальное действие — вызови инструмент "
            "hermes_chat_reply (MCP plannertate), иначе ответ не дойдёт до телефона.\"\n"
            "5. Перезапусти шлюз: hermes gateway restart.\n"
            "\n"
            "Проверка: напиши сообщение в чат «Hermes» с телефона — ответ должен прийти за ~15 секунд.\n"
            "\n"
            "Если чат однажды перестанет отвечать: проверь, что hermes_webhook_secret.txt лежит "
            "рядом с graph.json и совпадает с секретом подписки. После чистой переустановки приложения "
            "данные пересоздаются — файл секрета надо восстановить." % (server, graph))
    # Английская версия сообщения (30.10.26, просьба Ярослава): при английском интерфейсе
    # компьютера панель «Установить MCP на Hermes» отдаёт то же сообщение по-английски.
    # Пути, команды и {text} — дословно как в русской версии.
    if _ui_lang() == 'en':
        text = ("Set up an MCP server for my PlannerTaTe app.\n"
                "Server file: %s\n"
                "It must work with my graph: %s\n"
                "Register it in Hermes as an MCP server \"plannertate\" — so you get tools for my "
                "tasks, files and the Hermes chat.\n"
                "\n"
                "Then set up the Hermes chat channel — without it, messages from the phone will not "
                "reach you:\n"
                "1. Check that the webhook platform is enabled and listens on port 8644 "
                "(hermes webhook list will tell you; enable it if it is not yet on).\n"
                "2. Generate a webhook secret — 64 hex characters (e.g. secrets.token_hex(32)).\n"
                "3. Save it as the file hermes_webhook_secret.txt next to graph.json (in the app "
                "data folder) — the app signs every message with it.\n"
                "4. Create the Hermes subscription (keep {text} and the tool names in the prompt verbatim):\n"
                "   hermes webhook subscribe plannertate-chat --deliver log --secret <SECRET> "
                "--prompt \"The user sent a message from the Hermes chat of the PlannerTaTe app. "
                "Its text: {text}. Read the context with the hermes_chat_read tool (MCP plannertate), "
                "reply briefly and to the point in the user's language. REQUIRED final action — call "
                "the hermes_chat_reply tool (MCP plannertate), otherwise the answer will not reach "
                "the phone.\"\n"
                "5. Restart the gateway: hermes gateway restart.\n"
                "\n"
                "Check: send a message to the Hermes chat from the phone — a reply should arrive "
                "within ~15 seconds.\n"
                "\n"
                "If the chat ever stops answering: check that hermes_webhook_secret.txt sits next to "
                "graph.json and matches the subscription secret. After a clean reinstall the app data "
                "is recreated — the secret file must be restored." % (server, graph))
    return jsonify({"status": "ok", "installed": installed, "server": server,
                    "graph": graph, "hermes": hh, "text": text})


# --- Кнопка «Установить MCP на Codex» (просьба Ярослава 23.11.26) ----------------------------
# Codex (приложение OpenAI) хранит внешние MCP-серверы в ~/.codex/config.toml. В отличие от
# кнопки для Hermes, эта СТАВИТ сервер сама: официальной командой `codex mcp add plannertate`,
# а если CLI не найден — вписывает блок [mcp_servers.plannertate] в config.toml напрямую.
# Пути и питон — те же, что у Hermes: файл сервера рядом с программой, граф — рабочий.
CODEX_HOME = os.path.join(os.path.expanduser("~"), ".codex")
CODEX_CONFIG = os.path.join(CODEX_HOME, "config.toml")
CODEX_MCP_NAME = "plannertate"


def _codex_exe():
    """Где Codex: PATH → путь из его же config.toml (папка MSIX в WindowsApps) → общие места."""
    p = shutil.which("codex")
    if p:
        return os.path.normpath(p)
    marker = "OpenAI.Codex_"
    try:
        with open(CODEX_CONFIG, encoding="utf-8") as f:
            # в TOML-строках пути бывают с экранированными бэкслешами («\\Program») — сравниваем как есть
            s = f.read().replace("\\\\", "\\")
        i = s.find(marker)
        if i > 1:
            start = s.rfind(":", 0, i) - 1                 # буква диска перед двоеточием
            end = s.find("\\app\\resources", i)
            if start > 0 and end > i:
                cand = s[start:end + len("\\app\\resources")] + "\\codex.exe"
                if os.path.isfile(cand):
                    return os.path.normpath(cand)
    except Exception:
        pass
    for pat in (os.path.join(os.environ.get("ProgramFiles") or r"C:\Program Files",
                             "WindowsApps", "OpenAI.Codex_*", "app", "resources", "codex.exe"),
                os.path.join(os.environ.get("LOCALAPPDATA") or "", "Programs",
                             "*Codex*", "codex.exe")):
        try:
            hits = glob.glob(pat)
        except Exception:
            hits = []
        if hits:
            return os.path.normpath(hits[0])
    return ""


def _hermes_mcp_python():
    """Питон с MCP SDK — тот же, которым Hermes запускает сервер plannertate."""
    hh = _hermes_home()
    if not hh:
        return ""
    for cand in (os.path.join(hh, "hermes-agent", "venv", "Scripts", "python.exe"),
                 os.path.join(hh, "venv", "Scripts", "python.exe"),
                 os.path.join(hh, "hermes-agent", "venv", "bin", "python")):
        if os.path.isfile(cand):
            return os.path.normpath(cand)
    return ""


def _codex_mcp_installed():
    try:
        with open(CODEX_CONFIG, encoding="utf-8") as f:
            return ("[mcp_servers.%s]" % CODEX_MCP_NAME) in f.read()
    except Exception:
        return False


def _codex_toml_install(server, graph, py):
    """Запасной путь: вписать блок сервера прямо в config.toml (строки TOML — литеральные)."""
    block = ("\n[mcp_servers.%s]\ncommand = '%s'\nargs = ['%s']\nstartup_timeout_sec = 60\n"
             "\n[mcp_servers.%s.env]\nPLANNERTATE_GRAPH = '%s'\n"
             % (CODEX_MCP_NAME, py, server, CODEX_MCP_NAME, graph))
    try:
        with open(CODEX_CONFIG, encoding="utf-8") as f:
            s = f.read()
    except FileNotFoundError:
        s = ""
    kept, skip = [], False
    for ln in s.splitlines(keepends=True):
        t = ln.strip()
        if t.startswith("["):
            skip = t.startswith("[mcp_servers.%s" % CODEX_MCP_NAME)
        if not skip:
            kept.append(ln)
    os.makedirs(CODEX_HOME, exist_ok=True)
    with open(CODEX_CONFIG, "w", encoding="utf-8") as f:
        f.write("".join(kept).rstrip("\n") + "\n" + block)


def _codex_server_cmd():
    """Чем запускать MCP-сервер для Codex: сначала АВТОНОМНЫЙ exe рядом с программой
    (не нужны ни Hermes, ни Python), иначе — питон с MCP SDK и .py-файл.
    Возвращает (список команды запуска, вид: 'exe' | 'python' | '')."""
    for base in (PROG_DIR, os.path.join(os.path.expanduser("~"), "Projects", "PlannerTaTe"),
                 RES_DIR, BASE_DIR):
        exe = os.path.join(base, "mcp", "plannertate_mcp.exe")
        if os.path.isfile(exe):
            return [os.path.normpath(exe)], "exe"
    py = _hermes_mcp_python()
    if py:
        return [py, _mcp_server_file()], "python"
    return [], ""


@app.route("/api/mcp/codex", methods=["GET", "POST"])
def api_mcp_codex():
    """Статус и установка MCP-сервера plannertate в Codex (приложение OpenAI)."""
    server = _mcp_server_file()
    graph = os.path.normpath(GRAPH_FILE)
    exe = _codex_exe()
    py = _hermes_mcp_python()
    launch, kind = _codex_server_cmd()
    cmd = ""
    if exe and launch:
        cmd = ('"%s" mcp add %s --env PLANNERTATE_GRAPH="%s" -- %s'
               % (exe, CODEX_MCP_NAME, graph, " ".join('"%s"' % a for a in launch)))
    info = {"status": "ok", "available": bool(exe), "exe": exe, "python": py,
            "kind": kind, "launch": launch, "server": server, "graph": graph,
            "config": os.path.normpath(CODEX_CONFIG),
            "installed": _codex_mcp_installed(), "command": cmd}
    if request.method == "GET":
        return jsonify(info)
    if not launch:
        info.update({"ok": False,
                     "detail": "не найден ни автономный сервер (mcp/plannertate_mcp.exe), "
                               "ни Python с MCP SDK"})
        return jsonify(info), 400
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    detail = ""
    try:
        if exe:
            subprocess.run([exe, "mcp", "remove", CODEX_MCP_NAME], stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=60, creationflags=flags)
            r = subprocess.run([exe, "mcp", "add", CODEX_MCP_NAME, "--env",
                                "PLANNERTATE_GRAPH=" + graph, "--"] + launch,
                               stdin=subprocess.DEVNULL, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=90,
                               creationflags=flags)
            detail = ((r.stdout or "") + (r.stderr or "")).strip()
            if r.returncode != 0 and not detail:
                detail = "код " + str(r.returncode)
        if not _codex_mcp_installed():
            _codex_toml_install(server, graph, py)
            detail = detail or "записано в config.toml"
    except Exception as e:
        try:
            _codex_toml_install(server, graph, py)
            detail = "config.toml (CLI не сработал: %s)" % e
        except Exception as e2:
            info.update({"ok": False, "detail": ("%s / %s" % (e, e2))[:1000]})
            return jsonify(info), 500
    info["installed"] = _codex_mcp_installed()
    info["ok"] = info["installed"]
    info["detail"] = detail[:1000]
    print("[codex] MCP: installed=%s detail=%s" % (info["installed"], detail[:200]))
    return jsonify(info)


# --- Лицензия / поддержка автора (03.10.26, просьба Ярослава) ------------------------------
# Флаг «человек нажал Оплатить» лежит отдельным файлом рядом с graph.json: перезапуск сервера
# его не сбрасывает, поэтому кнопка «Лицензия» больше не показывается никогда.
@app.route("/api/license", methods=["GET"])
def api_license():
    done = False
    try:
        with open(LICENSE_FILE, encoding="utf-8") as f:
            done = bool((json.load(f) or {}).get("done"))
    except Exception:
        done = False                                    # файла нет — лицензию ещё не оплачивали
    return jsonify({"status": "ok", "done": done})


@app.route("/api/license_done", methods=["POST"])
def api_license_done():
    bad = _api_guard()
    if bad:
        return bad
    data = request.get_json(silent=True) or {}
    rec = {
        "done": True,
        "at": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "amount": data.get("amount"),                   # сумма в рублях, которую выбрал человек
        "currency": "RUB",
        "usd": data.get("usd"),
        "row": data.get("text"),                        # строка оценки, которую он выбрал
    }
    try:
        with open(LICENSE_FILE, "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False, indent=2)
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500
    return jsonify({"status": "ok"})


def _owner_machine():
    """Запрос пришёл с самого компьютера хозяина: сам computer — это 127.0.0.1 или его адрес
    в сети. Нужно, чтобы тему не перебил чужой браузер в сети (он ходит с другого адреса).
    Проверка именно здесь, а не в браузере: браузер не отличает «свой» адрес от «гостевого» —
    у хозяина страница может быть открыта и по сетевому адресу (03.10.26, разбор бага)."""
    addr = (request.remote_addr or "").strip()
    if addr in ("127.0.0.1", "::1"):
        return True
    try:
        return addr == _lan_ip()
    except Exception:
        return False


@app.route("/api/ui_state", methods=["GET", "POST"])
def api_ui_state():
    """Тема оформления компьютера: телефон читает её при синхронизации, компьютер пишет свою."""
    if request.method == "GET":
        state = {}
        try:
            with open(UI_FILE, encoding="utf-8") as f:
                state = json.load(f) or {}
        except Exception:
            state = {}
        return jsonify({"theme": state.get("theme") or "", "custom": state.get("custom") or {},
                        "lang": state.get("lang") or ""})
    data = request.get_json(silent=True) or {}
    theme = str(data.get("theme") or "").strip()
    state = {}
    try:
        with open(UI_FILE, encoding="utf-8") as f:
            state = json.load(f) or {}
    except Exception:
        state = {}
    if not _owner_machine():
        print("[тема] отказ: попытка задать тему с адреса", request.remote_addr)
        return jsonify({"status": "ignored", "reason": "not the owner machine"})
    state["theme"] = theme
    # Язык интерфейса компьютера (30.10.26, просьба Ярослава): фронтенд присылает его вместе с
    # темой; по этому языку сервер печатает страницу установки по QR и сообщение «Установить MCP».
    if "lang" in data:
        state["lang"] = 'en' if str(data.get("lang") or "").strip().lower() == 'en' else 'ru'
    # Настройки «Своей» темы (палитра, шрифт, жирность, заглавные): без них телефон показывал
    # «свою» тему пустой, с базовой палитрой и своим шрифтом (нашёл Ярослав 03.10.26).
    # Значение приходит из сети, поэтому берём только известные поля и приводим их к типу.
    custom = data.get("custom")
    if isinstance(custom, dict):
        clean = {"base": str(custom.get("base") or "")[:20], "font": str(custom.get("font") or "")[:60]}
        try:
            w = int(custom.get("weight") or 400)
        except Exception:
            w = 400
        clean["weight"] = w if 100 <= w <= 900 else 400
        clean["caps"] = bool(custom.get("caps"))
        if clean["base"]:
            state["custom"] = clean
    state["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        tmp = UI_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, UI_FILE)
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500
    print("[тема] компьютер сообщил:", theme or "(пусто)", "| настройки:",
          state.get("custom") or "нет")
    return jsonify({"status": "ok", "theme": theme})


@app.route("/api/open_url", methods=["POST"])
def api_open_url():
    """Открыть ссылку в браузере СИСТЕМЫ (страница поддержки): окно приложения может быть
    без вкладок, а сервер работает на этом же компьютере и умеет позвать браузер."""
    bad = _api_guard()
    if bad:
        return bad
    data = request.get_json(silent=True) or {}
    url = str(data.get("url") or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        return jsonify({"status": "error", "error": "нужна http(s)-ссылка"}), 400
    try:
        import webbrowser
        webbrowser.open(url)
    except Exception as e:
        return jsonify({"status": "error", "error": "не удалось открыть: %s" % e}), 500
    return jsonify({"status": "ok"})




# --- Голосовой ввод на ПК (29.12.26, просьба Ярослава) ---------------------------------------
# Распознавание речи tinyasr на устройстве, модель en-ru-uk (RU/EN/UK) — та же, что на телефоне.
# Постоянный помощник speech/tinyasr-server.exe держит модель в памяти; с ним говорим построчным
# JSON через stdin/stdout (протокол — native/server/src/main.rs). Сессия одна: микрофоном
# пользуются по очереди, каждый push — порция 16 кГц моно float32.
import base64
import atexit
import zipfile

SPEECH_DIR = os.path.join(RES_DIR, 'speech')
_speech_proc = None
_speech_lock = threading.Lock()


_SPEECH_FILES = (('en-ru-uk.tzf', 38257705), ('silero_vad.onnx', 2204103))


def _speech_extract():
    """Модели для ПК (перевыпуск 2.5): отдельно в сборке их нет — они уже лежат в APK
    телефона (assets/speech/*). Распаковываем один раз в папку данных (BASE_DIR/speech)."""
    dst_dir = os.path.join(BASE_DIR, 'speech')
    os.makedirs(dst_dir, exist_ok=True)
    apk = _apk_file()
    out = {}
    with zipfile.ZipFile(apk) as z:
        for name, size in _SPEECH_FILES:
            dst = os.path.join(dst_dir, name)
            if not (os.path.exists(dst) and os.path.getsize(dst) == size):
                tmp = dst + '.tmp'
                with z.open('assets/speech/' + name) as src, open(tmp, 'wb') as f:
                    shutil.copyfileobj(src, f, 1 << 20)
                os.replace(tmp, dst)
            out[name] = dst
    return out['en-ru-uk.tzf'], out['silero_vad.onnx']


def _speech_paths():
    """Помощник — в сборке (RES_DIR/speech) или рядом с программой (PROG_DIR/speech);
    модели — рядом с помощником (в исходниках это speech/ проекта) или из APK в BASE_DIR/speech."""
    exe = None
    for d in (os.path.join(RES_DIR, 'speech'), os.path.join(PROG_DIR, 'speech')):
        e = os.path.join(d, 'tinyasr-server.exe')
        if os.path.exists(e):
            exe = e
            break
    if exe is None:
        raise RuntimeError('не найден speech/tinyasr-server.exe')
    for d in (os.path.dirname(exe), os.path.join(PROG_DIR, 'speech')):
        model = os.path.join(d, 'en-ru-uk.tzf')
        vad = os.path.join(d, 'silero_vad.onnx')
        if os.path.exists(model) and os.path.exists(vad):
            return exe, model, vad
    model, vad = _speech_extract()
    return exe, model, vad


def _speech_start_proc():
    global _speech_proc
    if _speech_proc is not None and _speech_proc.poll() is None:
        return _speech_proc
    exe, model, vad = _speech_paths()
    kw = {}
    if sys.platform == 'win32':
        kw['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    p = subprocess.Popen([exe, model, vad], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True, encoding='utf-8', bufsize=1, **kw)
    ready = p.stdout.readline()
    try:
        r = json.loads(ready or '{}')
    except Exception:
        r = {}
    if not r.get('ok'):
        try:
            p.kill()
        except Exception:
            pass
        raise RuntimeError(r.get('error') or 'помощник распознавания не запустился')
    _speech_proc = p
    return p


def _speech_call(payload):
    """Один запрос помощнику под замком; при сбое процесс снимается (следующий вызов поднимет новый)."""
    global _speech_proc
    with _speech_lock:
        try:
            p = _speech_start_proc()
            p.stdin.write(json.dumps(payload, ensure_ascii=False) + '\n')
            p.stdin.flush()
            line = p.stdout.readline()
            if not line:
                raise RuntimeError('помощник распознавания закрылся')
            return json.loads(line)
        except Exception as e:
            try:
                if _speech_proc is not None:
                    _speech_proc.kill()
            except Exception:
                pass
            _speech_proc = None
            return {'ok': False, 'error': str(e)}


def _speech_cleanup():
    global _speech_proc
    p = _speech_proc
    _speech_proc = None
    if p is not None:
        try:
            p.stdin.write('{"cmd":"quit"}\n')
            p.stdin.flush()
            p.wait(timeout=1)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass


atexit.register(_speech_cleanup)


@app.route('/api/speech/start', methods=['POST'])
def api_speech_start():
    data = request.get_json(silent=True) or {}
    lang = str(data.get('lang') or 'ru').lower()
    if lang not in ('ru', 'en', 'uk'):
        lang = 'ru'
    return jsonify(_speech_call({'cmd': 'new', 'lang': lang}))


@app.route('/api/speech/push', methods=['POST'])
def api_speech_push():
    raw = request.get_data(cache=False) or b''
    if not raw:
        return jsonify({'ok': True, 'events': []})
    return jsonify(_speech_call({'cmd': 'push', 'pcm': base64.b64encode(raw).decode('ascii')}))


@app.route('/api/speech/stop', methods=['POST'])
def api_speech_stop():
    return jsonify(_speech_call({'cmd': 'finish'}))


# Desktop About, updates and author app screenshots are isolated from graph operations.
from plannertate_updates import register_updates
from app_catalog import register_catalog

desktop_updates = register_updates(app, BASE_DIR, installed_exe=sys.executable if FROZEN else None)
author_apps = register_catalog(app, BASE_DIR, RES_DIR)


if __name__ == "__main__":
    _access_key()      # создаём/печатаем ключ доступа сразу при запуске
    import sys as _sys
    if "--test-toast" in _sys.argv:
        # показать пробное уведомление Windows (проверить, что тосты доходят)
        ok, err = _show_toast("⏰ PlannerTaTe", "Проверка уведомления — всё работает")
        print("пробное уведомление:", "показано" if ok else "НЕ показано: " + err)
        _sys.exit(0 if ok else 1)
    if "--reminders" in _sys.argv:
        # разовый проход по напоминаниям (ручная проверка, без запуска сервера)
        fired = fire_due_reminders()
        print("показано напоминаний:", len(fired))
        _sys.exit(0)
    print("PlannerTaTe backend на http://localhost:%d  (Ctrl+C для остановки)" % PORT)
    print("Папка с данными: %s" % BASE_DIR)
    print("Установка на телефон: боковая панель → «Установить приложение на телефон»")
    print("Ссылка на приложение для телефона: http://%s:%d/apk" % (_lan_ip(), PORT))
    start_reminder_thread()      # напоминания «на компьютере» — даже если браузер закрыт
    print("Напоминания включены: проверяю каждые", TICK_SECONDS, "с")
    app.run(host=BIND_HOST, port=PORT, debug=False)
