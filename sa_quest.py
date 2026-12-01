"""
sa_quest.py — 自動操作（石器時代 倖存者）

兩種功能，可以各自開關：
  main_quest  主線循環（流程見下）
  auto_again  每場遊戲結束時自動按「再來一局」或「再打一次」（勾選時不回村莊）

主線循環的流程：
  城鎮：點左上角「主線 第N章 …」那一列
  劇情對話框：按左下角「跳過」
  主線畫面：「聽他說（接受委託）」→（對話跳過）→「出發去○○」
  出發之後：等戰鬥結束，結算畫面按「回到村莊」，回到城鎮後再從頭來

做法：透過本機瀏覽器（Chrome / Edge）的遠端控制取得畫面 → 文字辨識 → 找到按鈕上的字再點。
所有溝通都在本機（127.0.0.1），不在遊戲網頁裡執行任何程式碼。
"""
import os
import random
import re
import threading
import time

URL_HINT = 'sa-survivors'

_engine = None
_engine_lock = threading.Lock()
_ocr_lock = threading.Lock()


def _limit_threads(log):
    """文字辨識最多用幾個 CPU 核心（避免整台電腦變卡）"""
    try:
        import onnxruntime as ort
        from rapidocr_onnxruntime import utils as ru
        n = max(1, min(3, (os.cpu_count() or 4) // 4))
        orig = ort.SessionOptions

        def _opts():
            o = orig()
            o.intra_op_num_threads = n
            o.inter_op_num_threads = 1
            return o

        if hasattr(ru, 'SessionOptions'):
            ru.SessionOptions = _opts
            log('文字辨識最多使用 %d 個 CPU 核心' % n)
    except Exception:
        pass


def get_engine(log):
    global _engine
    with _engine_lock:
        if _engine is None:
            _limit_threads(log)
            from rapidocr_onnxruntime import RapidOCR
            try:
                _engine = RapidOCR(det_model_path=None, det_limit_side_len=1600,
                                   det_limit_type='max', use_angle_cls=False)
            except Exception:
                _engine = RapidOCR()
        return _engine


class Item:
    __slots__ = ('text', 'cx', 'cy', 'w', 'h', 'rx', 'ry')

    def __init__(self, text, cx, cy, w, h, W, H):
        self.text = text
        self.cx, self.cy, self.w, self.h = cx, cy, w, h
        self.rx, self.ry = cx / W, cy / H        # 佔畫面的比例

    def __repr__(self):
        return '%s@(%.2f,%.2f)' % (self.text, self.rx, self.ry)


def read_screen(engine, img, min_score=0.4):
    H, W = img.shape[:2]
    with _ocr_lock:                  # 兩個遊戲視窗共用同一個辨識引擎，一次只讓一個用
        res, _ = engine(img)
    items = []
    for box, text, score in (res or []):
        try:
            if float(score) < min_score:
                continue
        except Exception:
            pass
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        x, y = min(xs), min(ys)
        w, h = max(xs) - x, max(ys) - y
        t = re.sub(r'\s+', '', str(text))
        if t:
            items.append(Item(t, x + w / 2, y + h / 2, w, h, W, H))
    return items


def _has(text, *words):
    return any(w in text for w in words)


# ---------- 畫面判斷（輸入：辨識到的文字清單） ----------
def find_dialog(items):
    """劇情對話框：右下角有「空白鍵 / 點一下繼續」"""
    for it in items:
        if it.ry > 0.84 and it.rx > 0.55 and _has(it.text, '點一下', '点一下', '空白'):
            return it
    return None


def is_main_screen(items):
    """主線畫面：上方有「第一部／第二部」分頁或「第 N 章 / 共 M 章」"""
    n = 0
    for it in items:
        if it.ry < 0.14:
            if _has(it.text, '第一部', '第二部'):
                n += 1
            elif re.search(r'章.?共\d+章', it.text):
                n += 1
            elif _has(it.text, '北島支', '北岛支'):
                n += 1
    return n >= 1


def main_buttons(items):
    """主線畫面右側內容框下方的按鈕文字"""
    return [it for it in items if 0.745 <= it.ry <= 0.83 and 0.40 <= it.rx <= 0.80]


def find_accept(items):
    for it in main_buttons(items):
        if _has(it.text, '接受', '委託', '委托') or re.search(r'他[説說说]', it.text):
            return it
    return None


def find_depart(items):
    for it in main_buttons(items):
        if _has(it.text, '出發去', '出发去', '發去', '发去'):
            return it
    return None


REPORT_WORDS = ('回報', '回报', '領取', '领取', '領獎', '交付', '完成委')


def find_report(items):
    for it in main_buttons(items):
        if _has(it.text, *REPORT_WORDS):
            return it
    return None


def find_other_button(items):
    """主線畫面上不認得的按鈕（只拿來寫紀錄，不會去點）"""
    for it in main_buttons(items):
        if not _has(it.text, '再', '一次') and it.rx < 0.70:
            return it
    return None


def find_town_main_row(items):
    """城鎮左上角「★ 主線 第N章 …」那一列"""
    for it in items:
        if it.rx < 0.42 and 0.10 <= it.ry <= 0.22 and (re.search(r'第\d+章', it.text)
                                                       or (_has(it.text, '主線', '主线') and '章' in it.text)):
            return it
    return None


def find_return_village(items):
    """結算畫面的「回到村莊」（也接受「返回村莊」）"""
    for it in items:
        if _has(it.text, '回到村', '返回村', '回村莊', '回村庄'):
            return it
    return None


def find_again(items):
    """結算畫面的「再來一局」或「再打一次」。
    注意主線畫面有一顆「再聽一次」，字很像，不能按到：只認有「局」或「打」的，而且主線畫面上一律不按"""
    if is_main_screen(items):
        return None
    for it in items:
        if not (0.80 <= it.ry <= 0.97):
            continue
        t = it.text
        if _has(t, '聽', '听'):
            continue
        if (_has(t, '再來一局', '再来一局', '再打一次') or re.search(r'再.{0,2}一局', t)
                or re.search(r'再打.{0,2}次', t) or re.search(r'打一次', t)):
            return it
        # 辨識有時會漏掉「打」字只剩「再一次」：位置夠低（結算畫面的按鈕列）才算
        if it.ry >= 0.84 and re.search(r'再.{0,2}一次', t):
            return it
    return None


def chapter_of(items):
    for it in items:
        m = re.search(r'第(\d+)章.?共(\d+)章', it.text)
        if m:
            return int(m.group(1)), int(m.group(2))
    return None


# ---------- 主程式 ----------
class QuestBot(threading.Thread):
    def __init__(self, port, log, on_done=None, main_quest=True, auto_again=False, on_main_stop=None):
        super().__init__(daemon=True)
        self.port = port
        self.log = log
        self.on_done = on_done
        self.on_main_stop = on_main_stop
        self.main_quest = main_quest      # 主線循環（可以在執行中開關）
        self.auto_again = auto_again      # 每場結束自動按「再來一局」（可以在執行中開關）
        self.again_count = 0
        self.last_again = 0.0
        self.stop_flag = False
        self.page = None
        self.phase = 'idle'          # idle / battle
        self.departures = 0
        self.depart_t = 0.0
        self.last_click = ('', 0.0)
        self.same_click = 0
        self.last_note = ''
        self.main_idle_since = 0.0
        self.unknown_since = 0.0
        self.t_start = time.time()

    def stop(self):
        self.stop_flag = True

    def start_main(self):
        """執行中再打開主線循環"""
        self.phase = 'idle'
        self.main_idle_since = 0.0
        self.same_click = 0
        self.main_quest = True

    def end_main(self, reason=''):
        """主線循環自己停下來（卡住、沒有可按的按鈕…）；有勾「再來一局」的話程式繼續等每場結束"""
        if reason:
            self.log(reason)
        self.main_quest = False
        self.phase = 'idle'
        self.same_click = 0
        if self.on_main_stop:
            try:
                self.on_main_stop()
            except Exception:
                pass

    def note(self, text):
        """同一句話不要一直重複寫"""
        if text != self.last_note:
            self.last_note = text
            self.log(text)

    def sleep(self, sec):
        end = time.time() + sec
        while not self.stop_flag and time.time() < end:
            time.sleep(0.05)

    # ----- 點擊 -----
    def click(self, x, y, what, jx=6, jy=4):
        x = float(x) + random.uniform(-jx, jx)
        y = float(y) + random.uniform(-jy, jy)
        p = self.page
        self.sleep(random.uniform(0.25, 0.6))        # 模擬閱讀時間
        if self.stop_flag:
            return
        p.mouse_move(x, y)
        time.sleep(random.uniform(0.05, 0.12))
        p.mouse_down(x, y)
        time.sleep(random.uniform(0.05, 0.11))
        p.mouse_up(x, y)
        key = what
        if self.last_click[0] == key and time.time() - self.last_click[1] < 15:
            self.same_click += 1
        else:
            self.same_click = 1
        self.last_click = (key, time.time())
        self.last_note = ''
        self.log('點「%s」' % what)

    def click_item(self, it, what):
        self.click(it.cx, it.cy, what, jx=max(3, it.w * 0.25), jy=max(2, it.h * 0.2))

    # ----- 一輪判斷 -----
    def step(self, img, items):
        H, W = img.shape[:2]

        # 0. 每場結束自動按「再來一局」（有勾的話優先，不回村莊）
        if self.auto_again:
            ag = find_again(items)
            if ag:
                name = '再來一局' if '局' in ag.text else '再打一次'
                self.unknown_since = 0.0
                if time.time() - self.last_again > 20:
                    self.again_count += 1
                    self.log('第 %d 場結束，按「%s」' % (self.again_count, name))
                self.last_again = time.time()
                self.click_item(ag, name)
                if self.main_quest:
                    self.phase = 'battle'
                    self.depart_t = time.time()
                return 3.0
        if not self.main_quest:
            return 4.0                                       # 只等每場結束，其他都不碰（少看幾次畫面省 CPU）

        # 1. 劇情對話框 → 跳過
        dlg = find_dialog(items)
        if dlg:
            self.click(W * 0.146, dlg.cy, '跳過')
            return 1.0

        main = is_main_screen(items)

        # 2. 主線畫面
        if main:
            self.unknown_since = 0.0
            if self.phase == 'battle' and time.time() - self.depart_t < 6:
                return 0.8                                   # 剛按了出發，等畫面換掉
            b = find_accept(items)
            if b:
                ch = chapter_of(items)
                if ch:
                    self.note('主線第 %d 章（共 %d 章）：接受委託' % ch)
                self.main_idle_since = 0.0
                self.click_item(b, '聽他說（接受委託）')
                return 1.2
            b = find_depart(items)
            if b:
                self.main_idle_since = 0.0
                self.click_item(b, b.text)
                self.phase = 'battle'
                self.depart_t = time.time()
                self.departures += 1
                self.log('第 %d 次出發，等戰鬥結束…' % self.departures)
                return 2.0
            b = find_report(items)
            if b:
                self.main_idle_since = 0.0
                self.click_item(b, b.text)
                return 1.2
            # 沒有認得的按鈕
            if not self.main_idle_since:
                self.main_idle_since = time.time()
            other = find_other_button(items)
            if other:
                self.note('主線畫面上有不認得的按鈕「%s」，先不點（請截圖回報）' % other.text)
            if time.time() - self.main_idle_since > 25:
                self.end_main('主線畫面上沒有可以按的按鈕（可能這一章還不能接，或主線已經全部完成），主線循環停止')
            return 1.0
        self.main_idle_since = 0.0

        # 3. 戰鬥結束 → 回到村莊
        rv = find_return_village(items)
        if rv:
            self.unknown_since = 0.0
            if self.phase == 'battle':
                self.log('戰鬥結束（出發後 %d 秒）' % int(time.time() - self.depart_t))
            self.click_item(rv, '回到村莊')
            self.phase = 'idle'
            return 2.0

        # 4. 出發之後、還沒回村莊：等
        if self.phase == 'battle':
            self.unknown_since = 0.0
            return 1.5

        # 5. 城鎮 → 點主線那一列
        row = find_town_main_row(items)
        if row:
            self.unknown_since = 0.0
            self.note('城鎮：%s' % row.text)
            self.click_item(row, '主線')
            return 1.5

        # 6. 都不是
        if not self.unknown_since:
            self.unknown_since = time.time()
        elif time.time() - self.unknown_since > 20:
            self.note('目前的畫面沒有認得的東西，等待中…（卡住的話請截圖回報）')
        return 1.0

    def run(self):
        try:
            self._run()
        except Exception as e:
            self.log('自動操作發生錯誤：%s' % e)
        finally:
            try:
                if self.page:
                    self.page.close()
            except Exception:
                pass
            self.log('自動操作已停止（主線出發 %d 次、再來一局 %d 次，共 %d 分鐘）'
                     % (self.departures, self.again_count, int((time.time() - self.t_start) / 60)))
            if self.on_done:
                try:
                    self.on_done()
                except Exception:
                    pass

    def _run(self):
        self.log('載入文字辨識…')
        engine = get_engine(self.log)
        import browser_cdp as bc
        self.page = bc.CdpPage(self.port, URL_HINT, log=self.log)
        try:
            self.page.frame_interval = 0.4
        except Exception:
            pass
        # 注意：這裡不能自己對瀏覽器下「保持焦點」。瀏覽器的規則是：下過這個設定的連線一中斷，
        # 整個分頁的保持焦點就被取消，連介面那邊（gui.FocusKeeper）設的也一起失效。
        # 保持焦點一律交給 gui.FocusKeeper 那一條連線負責。
        self.log('開始：%s' % '、'.join(n for n, on in (('主線循環', self.main_quest), ('每場結束按「再來一局」', self.auto_again)) if on))
        last_frame_id = None
        last_new = time.time()
        while not self.stop_flag:
            if not (self.main_quest or self.auto_again):
                return
            if getattr(self.page, '_closed', False):
                self.log('和遊戲視窗的連線中斷了')
                return
            img = self.page.latest(3.0)
            if img is None:
                self.note('拿不到遊戲畫面，等待中…')
                self.sleep(1.0)
                continue
            fid = getattr(self.page, 'frame_t', None)
            if fid is not None and fid == last_frame_id:
                if time.time() - last_new > 10:
                    self.note('遊戲畫面超過 10 秒沒有更新（遊戲視窗被縮到最小？），等待中…')
                self.sleep(0.2)
                continue
            last_frame_id = fid
            last_new = time.time()
            items = read_screen(engine, img)
            if self.stop_flag:
                return
            if self.same_click >= 8:
                what = self.last_click[0]
                self.same_click = 0
                if what in ('再來一局', '再打一次'):
                    self.log('「%s」連按 8 次畫面都沒變，先等 1 分鐘（請截圖回報）' % what)
                    self.sleep(60)
                    continue
                self.end_main('同一個按鈕「%s」連按 8 次畫面都沒變，主線循環停止（請截圖回報）' % what)
                continue
            wait = self.step(img, items)
            self.sleep(wait)
