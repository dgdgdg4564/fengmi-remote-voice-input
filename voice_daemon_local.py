import subprocess, time, os, sys, json, wave, ctypes, struct, threading
from ctypes import wintypes
import numpy as np
import sherpa_onnx
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
from parse_pcap import usbpcap_payload, parse_att

U = os.environ.get("USBPcapCMD", r"C:\Program Files\USBPcap\USBPcapCMD.exe")
FF = os.environ.get("FENGMI_FFMPEG", r"C:\Program Files\ffmpeg\bin\ffmpeg.exe")
LOG = os.environ.get("FENGMI_LOG", os.path.join(BASE, "daemon.log"))
PIPE = r"\\.\pipe\fengmi_voice"
lock = threading.Lock()
k32 = ctypes.windll.kernel32
user32 = ctypes.windll.user32

def log(s):
    from datetime import datetime
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(datetime.now().strftime("%H:%M:%S.%f")[:12] + " " + s + "\n")

open(LOG, "w").close()
log("loading model")
MODEL_DIR = os.environ.get("FENGMI_SENSEVOICE_DIR", os.path.join(BASE, "asr", "sensevoice"))
rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
    model=os.path.join(MODEL_DIR, "model.int8.onnx"),
    tokens=os.path.join(MODEL_DIR, "tokens.txt"),
    num_threads=4, use_itn=True, language="zh")

class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", wintypes.LPARAM)]
class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", wintypes.LPARAM)]
class _INPUTunion(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("pad", ctypes.c_byte * 32)]
class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTunion)]

def send_uni(scan, flags):
    inp = INPUT(type=1)
    inp.u.ki.wVk = 0; inp.u.ki.wScan = scan; inp.u.ki.dwFlags = flags
    inp.u.ki.time = 0; inp.u.ki.dwExtraInfo = 0
    return user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

def tap_vk(vk):
    inp = INPUT(type=1)
    inp.u.ki.wVk = vk; inp.u.ki.wScan = 0; inp.u.ki.dwFlags = 0
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
    inp.u.ki.dwFlags = 2
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

typed = ""
def replace_text(new):
    global typed
    if new == typed:
        return
    k = 0
    m = min(len(typed), len(new))
    while k < m and typed[k] == new[k]:
        k += 1
    if len(typed) - k:
        for _ in range(len(typed) - k):
            tap_vk(0x08)
        time.sleep(0.01)
    for ch in new[k:]:
        send_uni(ord(ch), 0x0004)
        send_uni(ord(ch), 0x0004 | 0x0002)
        time.sleep(0.002)
    typed = new

import re as _re
HOTWORDS_FILE = os.path.join(BASE, "hotwords.txt")
_hot = {}
_explicit = {}

def load_hotwords():
    _hot.clear(); _explicit.clear()
    try:
        for line in open(HOTWORDS_FILE, encoding="utf-8"):
            line = line.strip()
            if not line or line.startswith("#"): continue
            if "=" in line:
                a, b = line.split("=", 1); _explicit[a.strip().lower()] = b.strip(); continue
            _hot[line.replace(" ", "").lower()] = line
    except FileNotFoundError:
        pass

COMMON_WORDS = set("the this that with from have what when which there their would could about after before other because people into over just like make time very your good also more most some such than then them these they were will word work open file check test simple camera weather today sunny warm fast easy hard only also even much many well please hello".split())
load_hotwords()

def _editdist(a, b):
    if abs(len(a) - len(b)) > 2: return 9
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]

def _fix_tok(tok):
    low = tok.lower()
    if low in _explicit: return _explicit[low]
    n = low.replace("-", "").replace(" ", "")
    if n in _hot: return _hot[n]
    if len(n) >= 4:
        best = None
        for k, v in _hot.items():
            if len(k) < 4: continue
            if n.startswith(k) and len(n) - len(k) <= 3:
                return v
            d = _editdist(n, k)
            if d <= (1 if len(k) <= 6 else 2) and (best is None or d < best[0]):
                best = (d, v)
        if best and low not in COMMON_WORDS: return best[1]
    return tok

def post_correct(text):
    if not text: return text
    for a, b in _explicit.items():
        if " " in a and a in text.lower():
            text = _re.sub(_re.escape(a), b, text, flags=_re.I)
    toks = list(_re.finditer(r"[A-Za-z][A-Za-z0-9\.\-]+", text))
    out = []; pos = 0; i = 0
    while i < len(toks):
        m = toks[i]
        out.append(text[pos:m.start()])
        # 试双词合并（如 "sense voiceice"）
        done = False
        if i + 1 < len(toks) and text[m.end():toks[i+1].start()] == " ":
            joined = m.group() + toks[i+1].group()
            fixed = _fix_tok(joined)
            if fixed != joined:
                out.append(fixed); pos = toks[i+1].end(); i += 2; done = True
        if not done:
            out.append(_fix_tok(m.group())); pos = m.end(); i += 1
    out.append(text[pos:])
    return "".join(out)

def _decode_one(a):
    st_ = rec.create_stream(); st_.accept_waveform(16000, a); rec.decode_stream(st_)
    return st_.result.text.strip()

def decode(pcm):
    if len(pcm) < 3200:
        return ""
    a = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    n = len(a)
    if n <= 16000 * 24:
        t = _decode_one(a)
    else:
        parts = []
        step = 16000 * 20
        for i in range(0, n, step):
            seg = a[i:i + step]
            if len(seg) < 800: break
            parts.append(_decode_one(seg))
        t = "".join(parts)
    return post_correct(t)

st = dict(active=False, ff=None, pcm=None, th=None, last=0.0, last_partial=0.0, last_plen=0,
          reset_typed=False, t0=0.0)

def pcm_reader(ff, pcm):
    while True:
        c = ff.stdout.read(4096)
        if not c:
            break
        with lock:
            pcm.extend(c)

def on_frame(sbc57):
    with lock:
        if not st["active"]:
            st["reset_typed"] = True
            ff = subprocess.Popen([FF, "-hide_banner", "-loglevel", "error", "-f", "sbc", "-i", "pipe:0",
                                   "-f", "s16le", "-ar", "16000", "-ac", "1", "pipe:1"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
            pcm = bytearray()
            th = threading.Thread(target=pcm_reader, args=(ff, pcm), daemon=True); th.start()
            now = time.time()
            st.update(active=True, ff=ff, pcm=pcm, th=th, last=now, last_partial=now, last_plen=0, t0=now)
            log("SESSION start")
        st["last"] = time.time()
        ff = st["ff"]
    try:
        ff.stdin.write(sbc57)
    except Exception as e:
        log("write err %r" % e)

# ---------- 抓包（命名管道，失败自动重连） ----------
pcap_buf = bytearray()
hci_buf = b""
hdr_done = False
endian = "<"
PIPE_ACCESS_INBOUND = 1

def handle_pkt(pkt):
    global hci_buf
    u = usbpcap_payload(pkt)
    if not u or u["transfer"] != 3 or u["endpoint"] != 0x82 or not (u["info"] & 1):
        return
    hci_buf += u["payload"]
    while len(hci_buf) >= 4:
        dlen = struct.unpack("<H", hci_buf[2:4])[0]
        if dlen > 2048:
            log("hci desync dlen=%d, buffer reset" % dlen)
            hci_buf = b""
            break
        if len(hci_buf) < 4 + dlen:
            break
        data = hci_buf[4:4 + dlen]
        hci_buf = hci_buf[4 + dlen:]
        r = parse_att(data)
        if not r: continue
        op, h, val = r
        if val and len(val) >= 59 and val[2] == 0xAD:
            on_frame(bytes(val[2:59]))

def feed(data):
    global hdr_done, endian, pcap_buf
    pcap_buf.extend(data)
    if not hdr_done:
        if len(pcap_buf) < 24: return
        magic = bytes(pcap_buf[:4])
        if magic == b"\xd4\xc3\xb2\xa1": endian = "<"
        elif magic == b"\xa1\xb2\xc3\xd4": endian = ">"
        else: log("bad pcap magic %r" % magic)
        del pcap_buf[:24]; hdr_done = True
    while len(pcap_buf) >= 16:
        ts, tu, incl, orig = struct.unpack(endian + "IIII", bytes(pcap_buf[:16]))
        if incl > 65536:
            log("bad incl=%d, pcap buffer reset" % incl); pcap_buf.clear(); hdr_done = False; return
        if len(pcap_buf) < 16 + incl: break
        pkt = bytes(pcap_buf[16:16 + incl]); del pcap_buf[:16 + incl]
        try: handle_pkt(pkt)
        except Exception as e: log("pkt err %r" % e)

def capture_loop():
    global hdr_done, pcap_buf, hci_buf
    while True:
        h = k32.CreateNamedPipeW(PIPE, PIPE_ACCESS_INBOUND, 0, 1, 1 << 20, 1 << 20, 0, None)
        proc = subprocess.Popen([U, "-d", r"\\.\USBPcap1", "-A", "-o", PIPE],
                                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        k32.ConnectNamedPipe(h, None)
        log("pipe connected, reading...")
        buf = ctypes.create_string_buffer(65536)
        n = wintypes.DWORD(0)
        total = 0
        while True:
            ok = k32.ReadFile(h, buf, 65536, ctypes.byref(n), None)
            if not ok:
                break
            total += n.value
            if n.value:
                feed(buf.raw[:n.value])
        log("capture lost err=%d total=%d, restarting" % (k32.GetLastError(), total))
        try: k32.CloseHandle(h)
        except Exception: pass
        try: proc.kill()
        except Exception: pass
        pcap_buf.clear(); hci_buf = b""; hdr_done = False
        time.sleep(1.0)

threading.Thread(target=capture_loop, daemon=True).start()
log("READY")

def finalize():
    global typed
    with lock:
        ff = st["ff"]; pcm = st["pcm"]; th = st["th"]; last = st["last"]; t0 = st["t0"]
        st["active"] = False; st["ff"] = None
    t_end = time.time()
    try: ff.stdin.close()
    except Exception: pass
    try: ff.wait(timeout=1.5)
    except Exception: ff.kill()
    th.join(timeout=0.5)
    with lock:
        data = bytes(pcm)
    t_dec0 = time.time()
    text = decode(data)
    t_dec1 = time.time()
    log("final dur=%.2f tail=%.2fs decode=%.2fs len=%d text=%r" % (last - t0, t_end - last, t_dec1 - t_dec0, len(data), text))
    if text:
        replace_text(text)

while True:
    time.sleep(0.03)
    now = time.time()
    with lock:
        if st["reset_typed"]:
            typed = ""; st["reset_typed"] = False
        active = st["active"]; last = st["last"]; lastp = st["last_partial"]
        plen = len(st["pcm"]) if st["pcm"] is not None else 0
        last_plen = st["last_plen"]
    if active:
        if now - last > 0.25:
            finalize()
        elif now - lastp > 0.9 and plen > 4800 and plen - last_plen >= 8000 and plen < 16000 * 2 * 12:
            with lock:
                st["last_partial"] = now
                st["last_plen"] = plen
                snap = bytes(st["pcm"])
            t_p0 = time.time()
            text = decode(snap)
            log("partial %.2fs %r" % (time.time() - t_p0, text))
            if text:
                replace_text(text)