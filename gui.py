"""
SABOT — 開啟遊戲用的瀏覽器（Chrome / Edge）、主線循環、線上更新、加入 Discord、序號授權
"""
import json
import os
import queue
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
import tkinter as tk
from tkinter import ttk, messagebox

import updater
import licensing

APP_TITLE = 'SABOT'
VERSION = '1.0.6'
DEFAULT_PORT = 9339          # RoBot 用的是 9229；兩個程式要用不同的連接埠才不會互相搶瀏覽器
RO_PORT = 9229
EDGE_PORT = 9340             # Edge 用另一個連接埠，Chrome 和 Edge 的遊戲視窗才能同時開
DISCORD_URL = 'https://discord.gg/HsUFaePnXF'
BASE_DIR = updater.BASE_DIR
CONFIG_PATH = os.path.join(BASE_DIR, 'bot_config.json')
NO_UPDATE = os.path.exists(os.path.join(BASE_DIR, 'no_update.flag'))

DEFAULT_CONFIG = {
    'browser': {
        'url': 'https://www.sa-survivors.com/survivors/',
        'port': DEFAULT_PORT,
        'edge_port': EDGE_PORT,
        'kind': 'chrome',
        'chrome_path': '',
        'edge_path': '',
        'window_size': [1280, 960],
        'keep_focus': True,
    },
    'auto': {
        'again': False,
    },
    'update': {
        'repo': 'EricTsai0506/SASUP',
        'token': '',
        'check_on_start': True,
    },
}
URL_HINT = 'sa-survivors'

EDGE_PATHS = [
    r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
    r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
    os.path.expandvars(r'%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe'),
]
CHROME_PATHS = [
    r'C:\Program Files\Google\Chrome\Application\chrome.exe',
    r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
    os.path.expandvars(r'%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe'),
]
BROWSERS = {
    'chrome': {'name': 'Google Chrome', 'short': 'Chrome', 'paths': CHROME_PATHS, 'exe': 'chrome.exe',
               'path_key': 'chrome_path', 'profile': 'chrome_profile'},
    'edge': {'name': 'Microsoft Edge', 'short': 'Edge', 'paths': EDGE_PATHS, 'exe': 'msedge.exe',
             'path_key': 'edge_path', 'profile': 'edge_profile'},
}
BACKGROUND_FLAGS = [
    '--disable-backgrounding-occluded-windows',
    '--disable-renderer-backgrounding',
    '--disable-background-timer-throttling',
    '--disable-features=CalculateNativeWinOcclusion',
    '--no-first-run',
    '--no-default-browser-check',
]


def load_config():
    cfg = {k: dict(v) for k, v in DEFAULT_CONFIG.items()}
    try:
        with open(CONFIG_PATH, encoding='utf-8-sig') as f:
            user = json.load(f)
        for sec in cfg:
            if isinstance(user.get(sec), dict):
                cfg[sec].update(user[sec])
    except FileNotFoundError:
        pass
    except Exception:
        pass
    # 舊版（RO）留下來的設定改用新的預設值
    if 'ro-survivors' in str(cfg['browser'].get('url') or '') or not cfg['browser'].get('url'):
        cfg['browser']['url'] = DEFAULT_CONFIG['browser']['url']
    # 9229 是 RoBot 的連接埠：SABOT 改用自己的，兩個程式才能同時開
    try:
        port = int(cfg['browser'].get('port') or 0)
    except (TypeError, ValueError):
        port = 0
    if port in (0, RO_PORT):
        cfg['browser']['port'] = DEFAULT_PORT
        cfg['_port_migrated'] = True
    # Edge 的連接埠不能和 Chrome 的或 RoBot 的一樣
    try:
        eport = int(cfg['browser'].get('edge_port') or 0)
    except (TypeError, ValueError):
        eport = 0
    if eport in (0, RO_PORT, int(cfg['browser']['port'])):
        cfg['browser']['edge_port'] = EDGE_PORT if int(cfg['browser']['port']) != EDGE_PORT else EDGE_PORT + 1
        cfg['_port_migrated'] = True
    repo = str(cfg['update'].get('repo') or '').strip()
    if not repo or repo.lower() == 'erictsai0506/rosup':
        cfg['update']['repo'] = DEFAULT_CONFIG['update']['repo']
    return cfg


def save_config(cfg):
    try:
        data = {}
        try:
            with open(CONFIG_PATH, encoding='utf-8-sig') as f:
                data = json.load(f)
        except Exception:
            data = {}
        for sec in DEFAULT_CONFIG:
            cur = data.get(sec) if isinstance(data.get(sec), dict) else {}
            cur.update(cfg[sec])
            data[sec] = cur
        with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# ---------- 遊戲用的瀏覽器 ----------
def browser_kind(cfg):
    k = str(cfg['browser'].get('kind') or 'chrome').lower()
    return k if k in BROWSERS else 'chrome'


def find_browser(kind, custom=''):
    for p in ([custom] if custom else []) + BROWSERS[kind]['paths']:
        if p and os.path.exists(p):
            return p
    return None


def _http_json(port, path, timeout=2.0):
    with urllib.request.urlopen('http://127.0.0.1:%d%s' % (port, path), timeout=timeout) as r:
        return json.loads(r.read().decode('utf-8'))


def port_alive(port):
    try:
        _http_json(port, '/json/version', 1.0)
        return True
    except Exception:
        return False


def running_kind(port):
    """目前佔用這個連接埠的是哪一種瀏覽器：'chrome' / 'edge' / None"""
    try:
        v = _http_json(port, '/json/version', 1.0)
    except Exception:
        return None
    ua = str(v.get('User-Agent', '')) + ' ' + str(v.get('Browser', ''))
    return 'edge' if 'Edg' in ua else 'chrome'


def launch_browser(kind, exe, url, port, profile_dir, size, log):
    b = BROWSERS[kind]
    cur = running_kind(port)
    if cur:
        if cur != kind:
            log('現在開著的遊戲視窗是 %s，不是 %s。請先把那個遊戲視窗關掉再按一次'
                % (BROWSERS[cur]['short'], b['short']))
            return False
        log('遊戲用的 %s 已經開著' % b['short'])
        return True
    if not exe:
        log('找不到 %s（%s），請先安裝，或在 bot_config.json 的 %s 填入它的完整路徑'
            % (b['name'], b['exe'], b['path_key']))
        return False
    os.makedirs(profile_dir, exist_ok=True)
    args = [exe,
            '--remote-debugging-port=%d' % port,
            '--user-data-dir=%s' % profile_dir,
            '--window-size=%d,%d' % (int(size[0]), int(size[1])),
            '--app=%s' % url] + BACKGROUND_FLAGS
    kw = {}
    if sys.platform == 'win32':
        kw['creationflags'] = 8
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
    log('開啟遊戲用的 %s…' % b['short'])
    for _ in range(60):
        if port_alive(port):
            return True
        time.sleep(0.5)
    log('%s 沒有回應。請把已經開著的遊戲視窗全部關掉，再按一次' % b['short'])
    return False


def port_for(cfg, kind):
    """每種瀏覽器各用一個連接埠：Chrome 用 port、Edge 用 edge_port"""
    bc = cfg['browser']
    if kind == 'edge':
        return int(bc.get('edge_port', EDGE_PORT))
    return int(bc.get('port', DEFAULT_PORT))


def open_game_browser(cfg, log):
    """依設定開啟遊戲用的瀏覽器；回傳 (成功?, port, 是不是這次才開的)"""
    bc = cfg['browser']
    kind = browser_kind(cfg)
    b = BROWSERS[kind]
    port = port_for(cfg, kind)
    fresh = not port_alive(port)
    exe = find_browser(kind, bc.get(b['path_key'], ''))
    size = bc.get('window_size') or [1280, 960]
    ok = launch_browser(kind, exe, bc.get('url') or DEFAULT_CONFIG['browser']['url'], port,
                        os.path.join(BASE_DIR, b['profile']), size, log)
    return ok, port, fresh


class FocusKeeper(threading.Thread):
    """讓遊戲分頁一直當作「在焦點中」，切到其他視窗時遊戲不會自己暫停。
    只對瀏覽器下設定，不在遊戲網頁裡執行任何程式碼；連線只在本機（127.0.0.1）。"""

    def __init__(self, port, log):
        super().__init__(daemon=True)
        self.port = port
        self.log = log
        self.stop_flag = False
        self.said_ok = False
        self.said_fail = False

    def _find_page(self):
        pages = [t for t in _http_json(self.port, '/json/list') if t.get('type') == 'page']
        if not pages:
            return None
        for t in pages:
            if URL_HINT in str(t.get('url', '')).lower():
                return t
        return pages[0]

    def _session(self):
        import websocket
        t = self._find_page()
        if not t or not t.get('webSocketDebuggerUrl'):
            return
        ws = websocket.create_connection(t['webSocketDebuggerUrl'], timeout=10, suppress_origin=True)
        try:
            ws.send(json.dumps({'id': 1, 'method': 'Emulation.setFocusEmulationEnabled',
                                'params': {'enabled': True}}))
            ws.send(json.dumps({'id': 2, 'method': 'Page.setWebLifecycleState',
                                'params': {'state': 'active'}}))
            ws.settimeout(3)
            n = 10
            while not self.stop_flag:
                try:
                    msg = ws.recv()
                except websocket.WebSocketTimeoutException:
                    # 每 3 秒再下一次：別的連線（例如自動操作）中斷時瀏覽器可能把設定取消，補回來
                    n += 1
                    ws.send(json.dumps({'id': n, 'method': 'Emulation.setFocusEmulationEnabled',
                                        'params': {'enabled': True}}))
                    continue
                if not msg:
                    break
                try:
                    d = json.loads(msg)
                except Exception:
                    continue
                if d.get('id') == 1:
                    if 'error' in d:
                        if not self.said_fail:
                            self.said_fail = True
                            self.log('這個瀏覽器不支援保持焦點，切到其他視窗時遊戲可能會自己暫停')
                    elif not self.said_ok:
                        self.said_ok = True
                        self.log('已讓遊戲分頁保持焦點（切到其他視窗時遊戲不會自己暫停）')
        finally:
            try:
                ws.close()
            except Exception:
                pass

    def run(self):
        dead = 0
        while not self.stop_flag:
            if not port_alive(self.port):
                dead += 1
                if dead >= 5:
                    self.log('遊戲視窗已關閉')
                    return
                time.sleep(2)
                continue
            dead = 0
            try:
                self._session()
            except Exception as e:
                if not self.said_fail and not self.said_ok:
                    self.said_fail = True
                    self.log('無法設定保持焦點：%s' % e)
            time.sleep(2)

    def stop(self):
        self.stop_flag = True


# ---------- 視窗 ----------
class App:
    def __init__(self, root):
        self.root = root
        root.title('%s  v%s' % (APP_TITLE, VERSION))
        root.geometry('560x640')
        root.minsize(480, 460)
        self.q = queue.Queue()
        self.cfg = load_config()
        if self.cfg.pop('_port_migrated', False):
            save_config(self.cfg)
        self.lic = None
        self.keepers = {}            # port -> FocusKeeper（Chrome、Edge 各一個）
        self.bots = {}               # port -> QuestBot
        self.main_port = None        # 主線循環跑在哪一個視窗
        self.main_on = False
        self.again_on = bool(self.cfg['auto'].get('again', False))
        self.bot_starting = False
        self.opening = False
        self.updating = False
        self.build()
        root.protocol('WM_DELETE_WINDOW', self.on_close)
        root.after(100, self.poll)
        if not NO_UPDATE:
            root.after(2500, lambda: self.check_update(quiet=True))
        root.after(1500, self.verify_update)
        root.after(300, self.startup_license)
        root.after(4000, self.auto_tick)
        self.refresh_auto_ui()

    def build(self):
        fr = ttk.Frame(self.root, padding=12)
        fr.pack(fill='both', expand=True)

        lf = ttk.LabelFrame(fr, text='序號授權', padding=8)
        lf.pack(fill='x')
        self.lic_label = ttk.Label(lf, text='檢查中…')
        self.lic_label.pack(side='left', fill='x', expand=True)
        ttk.Button(lf, text='輸入序號', command=self.show_activate).pack(side='right')

        gf = ttk.LabelFrame(fr, text='遊戲', padding=8)
        gf.pack(fill='x', pady=(10, 0))
        row = ttk.Frame(gf)
        row.pack(fill='x')
        self.open_btn = ttk.Button(row, text='開啟遊戲', command=self.open_game_edge)
        self.open_btn.pack(side='left')
        ttk.Button(row, text='加入 Discord', command=self.open_discord).pack(side='left', padx=8)
        self.kind_var = tk.StringVar(value=BROWSERS[browser_kind(self.cfg)]['name'])
        kind_box = ttk.Combobox(row, textvariable=self.kind_var, state='readonly', width=16,
                                values=[BROWSERS[k]['name'] for k in ('chrome', 'edge')])
        kind_box.pack(side='right')
        kind_box.bind('<<ComboboxSelected>>', self.on_kind_change)
        ttk.Label(row, text='瀏覽器').pack(side='right', padx=(0, 6))
        self.keep_var = tk.BooleanVar(value=bool(self.cfg['browser'].get('keep_focus', True)))
        ttk.Checkbutton(gf, text='切到其他視窗時不讓遊戲自己暫停', variable=self.keep_var,
                        command=self.on_keep_toggle).pack(anchor='w', pady=(8, 0))

        qf = ttk.LabelFrame(fr, text='自動操作', padding=8)
        qf.pack(fill='x', pady=(10, 0))
        qrow = ttk.Frame(qf)
        qrow.pack(fill='x')
        self.quest_btn = ttk.Button(qrow, text='▶ 開始主線', command=self.start_quest)
        self.quest_btn.pack(side='left')
        self.quest_stop_btn = ttk.Button(qrow, text='■ 停止', command=self.stop_quest, state='disabled')
        self.quest_stop_btn.pack(side='left', padx=8)
        self.quest_status = ttk.Label(qrow, text='未執行')
        self.quest_status.pack(side='left', padx=4)
        self.again_var = tk.BooleanVar(value=self.again_on)
        ttk.Checkbutton(qf, text='每場遊戲結束時自動按「再來一局／再打一次」（勾選時不回村莊）', variable=self.again_var,
                        command=self.on_again_toggle).pack(anchor='w', pady=(8, 0))

        uf = ttk.LabelFrame(fr, text='線上更新（目前版本 v%s）' % VERSION, padding=8)
        uf.pack(fill='x', pady=(10, 0))
        self.upd_btn = ttk.Button(uf, text='檢查更新', command=self.check_update)
        self.upd_btn.pack(side='left')
        self.upd_status = ttk.Label(uf, text='停用（no_update.flag）' if NO_UPDATE else '')
        self.upd_status.pack(side='left', padx=8)
        self.auto_var = tk.BooleanVar(value=bool(self.cfg['update'].get('check_on_start', True)))
        ttk.Checkbutton(uf, text='開啟時自動檢查', variable=self.auto_var,
                        command=self.on_auto_toggle).pack(side='right')

        box = ttk.Frame(fr)
        box.pack(fill='both', expand=True, pady=(10, 0))
        self.log_box = tk.Text(box, height=8, state='disabled', wrap='char')
        sb = ttk.Scrollbar(box, command=self.log_box.yview)
        self.log_box.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        self.log_box.pack(side='left', fill='both', expand=True)

    # ----- 紀錄 -----
    def add_log(self, text):
        self.q.put(str(text))

    def poll(self):
        try:
            while True:
                line = self.q.get_nowait()
                self.log_box.configure(state='normal')
                self.log_box.insert('end', time.strftime('%H:%M:%S ') + line + '\n')
                self.log_box.see('end')
                self.log_box.configure(state='disabled')
        except queue.Empty:
            pass
        self.root.after(150, self.poll)

    # ----- 序號授權 -----
    def refresh_license(self):
        try:
            r = licensing.check()
        except Exception as e:
            r = {'ok': False, 'msg': '授權檢查失敗：%s' % e}
        self.lic = r
        soon = r.get('ok') and r.get('days_left', 0) <= 3
        color = '#1a7f37' if (r.get('ok') and not soon) else ('#c08000' if r.get('ok') else '#c0392b')
        txt = str(r.get('msg', '')) + ('\u3000快到期了，記得續購' if soon else '')
        self.lic_label.config(text=txt, foreground=color)
        return r

    def startup_license(self):
        r = self.refresh_license()
        if not r.get('ok'):
            self.show_activate()

    def show_activate(self):
        win = tk.Toplevel(self.root)
        win.title('輸入序號')
        win.transient(self.root)
        win.resizable(False, False)
        fr = ttk.Frame(win, padding=14)
        fr.pack(fill='both', expand=True)
        ttk.Label(fr, text='1. 把這台電腦的機器碼，連同付款人姓名寄給賣家：').grid(
            row=0, column=0, columnspan=2, sticky='w')
        mc = tk.StringVar(value=licensing.machine_code())
        ttk.Entry(fr, textvariable=mc, width=26, font=('Consolas', 13), state='readonly').grid(
            row=1, column=0, sticky='w', pady=(4, 10))
        msg = ttk.Label(fr, text=(self.lic or {}).get('msg', '') if not (self.lic or {}).get('ok') else '')

        def copy_code():
            self.root.clipboard_clear()
            self.root.clipboard_append(mc.get())
            msg.config(text='已複製機器碼', foreground='#1a7f37')

        ttk.Button(fr, text='複製', command=copy_code).grid(row=1, column=1, sticky='w', padx=6, pady=(4, 10))
        ttk.Label(fr, text='2. 收到序號後貼在下面，按「啟用」：').grid(row=2, column=0, columnspan=2, sticky='w')
        txt = tk.Text(fr, width=52, height=4, font=('Consolas', 10), wrap='char')
        txt.grid(row=3, column=0, columnspan=2, sticky='ew', pady=(4, 6))
        msg.grid(row=4, column=0, columnspan=2, sticky='w')

        def do_activate():
            key = txt.get('1.0', 'end').strip()
            if not key:
                msg.config(text='請先貼上序號', foreground='#c0392b')
                return
            try:
                r = licensing.activate(key)
            except Exception as e:
                r = {'ok': False, 'msg': '啟用失敗：%s' % e}
            if r.get('ok'):
                self.refresh_license()
                self.add_log('序號啟用成功：%s' % r.get('msg', ''))
                messagebox.showinfo(APP_TITLE, '啟用成功！\n%s' % r.get('msg', ''), parent=win)
                win.destroy()
            else:
                msg.config(text=str(r.get('msg', '')), foreground='#c0392b')

        bf = ttk.Frame(fr)
        bf.grid(row=5, column=0, columnspan=2, sticky='e', pady=(8, 0))
        ttk.Button(bf, text='啟用', command=do_activate).pack(side='right')
        ttk.Button(bf, text='關閉', command=win.destroy).pack(side='right', padx=6)
        txt.focus_set()
        win.grab_set()

    # ----- 開啟瀏覽器 -----
    def ports(self):
        """{port: 瀏覽器簡稱}，Chrome 和 Edge 各一個"""
        return {port_for(self.cfg, k): BROWSERS[k]['short'] for k in ('chrome', 'edge')}

    def log_for(self, port):
        tag = '[%s] ' % self.ports().get(port, str(port))
        return lambda text: self.add_log(tag + str(text))

    def open_game_edge(self):
        r = self.refresh_license()
        if not r.get('ok'):
            self.show_activate()
            return
        if self.opening:
            return
        self.opening = True
        keep = bool(self.keep_var.get())

        def work():
            try:
                ok, port, _ = open_game_browser(self.cfg, self.add_log)
                if ok and keep:
                    self.start_keeper(port)
            except Exception as e:
                self.add_log('開啟遊戲失敗：%s' % e)
            finally:
                self.opening = False

        threading.Thread(target=work, daemon=True).start()

    # ----- 自動操作：主線循環、每場結束按「再來一局」 -----
    def alive_bots(self):
        return {p: b for p, b in list(self.bots.items()) if b.is_alive()}

    def quest_running(self):
        return bool(self.alive_bots())

    def refresh_auto_ui(self):
        def f():
            n = len(self.alive_bots())
            busy = self.main_on
            self.quest_btn.configure(state='disabled' if busy else 'normal')
            self.quest_stop_btn.configure(state='normal' if busy else 'disabled')
            if self.main_on:
                txt = '● 主線執行中（%s）' % self.ports().get(self.main_port, '')
                if self.again_on:
                    txt += '＋再來一局'
            elif self.again_on and n:
                txt = '● 等每場結束按「再來一局」' + ('（%d 個視窗）' % n if n > 1 else '')
            elif self.again_on:
                txt = '等遊戲視窗開啟…'
            else:
                txt = '未執行'
            self.quest_status.configure(text=txt, foreground='#1a7f37' if (n or self.main_on) else '')
        self.root.after(0, f)

    def _on_bot_done(self, port):
        if port == self.main_port:
            self.main_on = False
        self.refresh_auto_ui()

    def _on_main_stop(self, port):
        if port == self.main_port:
            self.main_on = False
        self.refresh_auto_ui()

    def _start_bot(self, port):
        """（在背景執行緒呼叫）這個視窗的 bot 還沒在跑就開一個；已經在跑就只更新開關"""
        want_main = self.main_on and port == self.main_port
        bot = self.bots.get(port)
        if bot and bot.is_alive():
            bot.auto_again = self.again_on
            if want_main and not bot.main_quest:
                bot.start_main()
            return True
        try:
            import sa_quest
        except Exception as e:
            self.add_log('自動操作載入失敗：%s' % e)
            return False
        bot = sa_quest.QuestBot(port, self.log_for(port), on_done=lambda: self._on_bot_done(port),
                                main_quest=want_main, auto_again=self.again_on,
                                on_main_stop=lambda: self._on_main_stop(port))
        self.bots[port] = bot
        bot.start()
        return True

    def start_quest(self):
        r = self.refresh_license()
        if not r.get('ok'):
            self.show_activate()
            return
        if self.main_on or self.opening or self.updating:
            return
        self.opening = True
        self.main_on = True
        self.main_port = port_for(self.cfg, browser_kind(self.cfg))
        self.refresh_auto_ui()

        def work():
            started = False
            try:
                ok, port, fresh = open_game_browser(self.cfg, self.add_log)
                if not ok:
                    return
                if fresh:
                    self.add_log('遊戲視窗剛開啟，請先登入並進到遊戲的城鎮畫面；主線循環會自己等')
                    time.sleep(3)
                started = self._start_bot(port)
            except Exception as e:
                self.add_log('主線循環啟動失敗：%s' % e)
            finally:
                self.opening = False
                if not started:
                    self.main_on = False
                self.refresh_auto_ui()

        threading.Thread(target=work, daemon=True).start()

    def stop_quest(self):
        self.main_on = False
        bot = self.bots.get(self.main_port)
        if bot:
            bot.main_quest = False
            if not self.again_on:
                bot.stop()
            self.add_log('停止主線循環' + ('（仍會在每場結束時按「再來一局」）' if self.again_on else '…'))
        self.refresh_auto_ui()

    def on_again_toggle(self):
        self.again_on = bool(self.again_var.get())
        self.cfg['auto']['again'] = self.again_on
        save_config(self.cfg)
        for port, bot in self.alive_bots().items():
            bot.auto_again = self.again_on
            if not self.again_on and not (self.main_on and port == self.main_port):
                bot.stop()
        if self.again_on:
            self.add_log('已勾選：每場遊戲結束時自動按「再來一局」或「再打一次」（開著的遊戲視窗都會動作）')
        else:
            self.add_log('已取消：每場結束不再自動按「再來一局」')
        self.refresh_auto_ui()

    def auto_tick(self):
        """每 3 秒檢查一次。Chrome 和 Edge 的遊戲視窗各看各的，開著的時候：
        ・有勾「不讓遊戲自己暫停」但保持焦點沒在跑 → 開起來
        ・有勾「再來一局」但自動操作沒在跑 → 開起來"""
        try:
            lic_ok = bool((self.lic or {}).get('ok'))
            idle = not self.bot_starting and not self.opening and not self.updating
            keep = bool(self.cfg['browser'].get('keep_focus', True))
            todo = []
            for port in self.ports():
                bot = self.bots.get(port)
                kp = self.keepers.get(port)
                need_bot = self.again_on and not (bot and bot.is_alive())
                need_keeper = keep and not (kp and kp.is_alive())
                if need_bot or need_keeper:
                    todo.append((port, need_bot, need_keeper))
            if lic_ok and idle and todo:
                self.bot_starting = True

                def work():
                    try:
                        for port, need_bot, need_keeper in todo:
                            if not port_alive(port):
                                continue
                            if need_keeper:
                                self.start_keeper(port)
                            if need_bot:
                                self._start_bot(port)
                                time.sleep(2)
                    except Exception:
                        pass
                    finally:
                        self.bot_starting = False
                        self.refresh_auto_ui()

                threading.Thread(target=work, daemon=True).start()
        except Exception:
            pass
        self.root.after(3000, self.auto_tick)

    def start_keeper(self, port):
        kp = self.keepers.get(port)
        if kp and kp.is_alive():
            return
        kp = FocusKeeper(port, self.log_for(port))
        self.keepers[port] = kp
        kp.start()

    def on_keep_toggle(self):
        keep = bool(self.keep_var.get())
        self.cfg['browser']['keep_focus'] = keep
        save_config(self.cfg)
        if keep:
            if (self.lic or {}).get('ok'):
                def work():
                    for port in self.ports():
                        if port_alive(port):
                            self.start_keeper(port)
                threading.Thread(target=work, daemon=True).start()
        else:
            had = False
            for kp in self.keepers.values():
                had = had or kp.is_alive()
                kp.stop()
            self.keepers = {}
            if had:
                self.add_log('已取消保持焦點')

    def on_kind_change(self, _evt=None):
        name = self.kind_var.get()
        kind = next((k for k, v in BROWSERS.items() if v['name'] == name), 'chrome')
        if kind == browser_kind(self.cfg):
            return
        self.cfg['browser']['kind'] = kind
        save_config(self.cfg)
        self.add_log('「開啟遊戲」改用 %s（登入資料和另一個瀏覽器是分開的；另一個瀏覽器的遊戲視窗可以繼續開著）' % name)

    def open_discord(self):
        try:
            webbrowser.open(DISCORD_URL)
        except Exception as e:
            self.add_log('開啟 Discord 連結失敗：%s' % e)

    # ----- 線上更新 -----
    def on_auto_toggle(self):
        self.cfg['update']['check_on_start'] = bool(self.auto_var.get())
        save_config(self.cfg)

    def set_upd(self, text):
        self.root.after(0, lambda: self.upd_status.configure(text=text))

    def check_update(self, quiet=False):
        if NO_UPDATE or self.updating:
            return
        uc = self.cfg['update']
        repo = (uc.get('repo') or '').strip() or DEFAULT_CONFIG['update']['repo']
        if quiet and not uc.get('check_on_start', True):
            return
        token = uc.get('token', '')
        if not quiet:
            self.add_log('檢查更新中…')
            self.set_upd('檢查中…（最多 15 秒）')

        def work():
            try:
                info = updater.check(repo, VERSION, token)
            except Exception as e:
                if not quiet:
                    m = str(e)
                    self.set_upd('檢查失敗')
                    self.root.after(0, lambda: messagebox.showwarning(
                        APP_TITLE, '檢查更新失敗：' + m + '\n\n（連不上 GitHub 時，可以到 Discord 下載新版手動解壓覆蓋）'))
                    self.add_log('檢查更新失敗：%s' % m)
                return
            if info is None:
                if not quiet:
                    self.set_upd('已經是最新版 v%s' % VERSION)
                    self.add_log('已經是最新版 v%s' % VERSION)
                    self.root.after(0, lambda: messagebox.showinfo(APP_TITLE, '已經是最新版 v%s' % VERSION))
                return
            self.root.after(0, lambda: self.ask_update(info, token))

        threading.Thread(target=work, daemon=True).start()

    def verify_update(self):
        try:
            to = updater.take_pending()
        except Exception:
            to = None
        if not to:
            return
        if updater.parse_ver(VERSION) >= updater.parse_ver(to):
            self.add_log('已更新到 v%s' % VERSION)
            return
        messagebox.showwarning(
            APP_TITLE,
            '更新沒有成功：現在還是 v%s（要更新到 v%s）。\n\n常見原因：\n'
            '・程式放在 Program Files、OneDrive 同步中之類不能寫入的資料夾\n'
            '・防毒軟體擋住了檔案覆蓋\n・有另一個 SABOT 還開著\n\n'
            '請把整個資料夾搬到桌面或 D:\\ 再試，或下載新版手動解壓覆蓋。\n詳細記錄在 logs\\update.log' % (VERSION, to))

    def ask_update(self, info, token):
        notes = str(info.get('notes') or '').strip() or '（沒有寫更新內容）'
        if len(notes) > 900:
            notes = notes[:900] + '…'
        if not messagebox.askyesno(
                APP_TITLE, '有新版本 v%s（目前 v%s）\n\n%s\n\n要現在更新嗎？（設定、登入資料、序號都會保留，更新完會自動重開）'
                % (info.get('version'), VERSION, notes)):
            return
        if self.quest_running():                     # 更新前先把自動操作停掉
            self.main_on = False
            self.updating = True
            for bot in self.alive_bots().values():
                bot.stop()
            for bot in list(self.bots.values()):
                bot.join(5)
            self.updating = False
        if not updater.can_write():
            messagebox.showwarning(
                APP_TITLE, '程式所在的資料夾不能寫入，沒辦法自動更新：\n%s\n\n'
                '請把整個資料夾搬到桌面或 D:\\ 之類的地方再按更新，或下載新版手動解壓覆蓋。' % BASE_DIR)
            return
        self.updating = True
        save_config(self.cfg)
        self.add_log('下載新版 v%s…' % info.get('version'))
        last = [-1]

        def prog(done, total):
            pct = int(done * 100 / total) if total else 0
            if pct // 10 != last[0]:
                last[0] = pct // 10
                self.add_log('  下載中 %d%%' % pct)
                self.set_upd('下載中 %d%%' % pct)

        def work():
            try:
                tmp, src = updater.download(info, token, prog)
            except Exception as e:
                m = str(e)
                self.updating = False
                self.add_log('下載失敗：%s' % m)
                self.root.after(0, lambda: messagebox.showwarning(APP_TITLE, '下載失敗：' + m))
                return
            self.add_log('下載完成，關閉程式並換成新版…')
            self.set_upd('下載完成，程式會關掉，幾秒後自動重開')

            def finish():
                try:
                    updater.mark_pending(info.get('version'))
                    updater.apply_and_restart(tmp, src)
                except Exception as e:
                    self.updating = False
                    messagebox.showwarning(APP_TITLE, '更新失敗：%s' % e)
                    return
                self.root.destroy()
                os._exit(0)

            self.root.after(500, finish)

        threading.Thread(target=work, daemon=True).start()

    def on_close(self):
        try:
            for kp in self.keepers.values():
                kp.stop()
            for bot in self.bots.values():
                bot.stop()
            for bot in self.bots.values():
                bot.join(2)
        except Exception:
            pass
        self.root.destroy()


def selftest():
    """打包後的自我檢查（發佈流程用）：設定環境變數 SABOT_SELFTEST=1 再執行。
    結果寫到 logs\\selftest.txt（第一行 OK 或 FAIL），不開主視窗。"""
    lines = []
    ok = True
    try:
        import numpy as np
        import cv2
        import websocket      # noqa: F401
        import certifi        # noqa: F401
        import browser_cdp    # noqa: F401
        import sa_quest
        lines.append('version %s' % VERSION)
        lines.append('machine code: %s' % ('ok' if licensing.machine_code() else 'EMPTY'))
        lines.append('license: %s' % licensing.check().get('msg'))
        img = np.full((220, 700, 3), 255, np.uint8)
        cv2.putText(img, 'SABOT 123', (30, 140), cv2.FONT_HERSHEY_SIMPLEX, 3, (0, 0, 0), 6)
        items = sa_quest.read_screen(sa_quest.get_engine(lines.append), img)
        lines.append('ocr: %r' % items)
        if not any('123' in it.text for it in items):
            ok = False
            lines.append('ocr did not read the test image')
        root = tk.Tk()
        App(root)
        root.update()
        root.destroy()
        lines.append('window: ok')
    except Exception:
        ok = False
        lines.append(traceback.format_exc())
    try:
        os.makedirs(os.path.join(BASE_DIR, 'logs'), exist_ok=True)
        with open(os.path.join(BASE_DIR, 'logs', 'selftest.txt'), 'w', encoding='utf-8') as f:
            f.write(('OK' if ok else 'FAIL') + '\n' + '\n'.join(str(x) for x in lines) + '\n')
    except Exception:
        pass
    os._exit(0 if ok else 1)


def main():
    if os.environ.get('SABOT_SELFTEST') == '1':
        selftest()
    try:
        if sys.platform == 'win32':
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    root = tk.Tk()
    try:
        App(root)
    except Exception:
        err = traceback.format_exc()
        try:
            os.makedirs(os.path.join(BASE_DIR, 'logs'), exist_ok=True)
            with open(os.path.join(BASE_DIR, 'logs', 'error.txt'), 'w', encoding='utf-8') as f:
                f.write(err)
        except Exception:
            pass
        messagebox.showerror(APP_TITLE, err)
        root.destroy()
        return
    root.mainloop()


if __name__ == '__main__':
    main()
