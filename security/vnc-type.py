#!/usr/bin/env python3
"""iwinv 웹 콘솔(noVNC)에 키보드가 안 먹을 때, 같은 VNC 접속으로 키 입력을 직접 보낸다. (2026-11-08)

맥북에서 실행 (추가 설치 없음, 파이썬 표준 라이브러리만 사용):
  python3 vnc-type.py '<noVNC 창의 주소 전체>'

- 콘솔 창 주소(…vnc_auto.html?path=%3Ftoken%3D…)를 그대로 붙여 넣는다.
- 로그인 이름과 비밀번호는 이 맥북에서 직접 입력받아 VNC 로만 보낸다. 화면·파일·로그에 남기지 않는다.
- 로그인 → sudo 로 SSH 재시작·fail2ban 차단 해제 → 콘솔 화면을 console.png 로 저장.
- --shot 만 주면 아무것도 입력하지 않고 화면만 저장한다.
"""
import base64, getpass, os, socket, ssl, struct, sys, time, zlib
from urllib.parse import urlparse, parse_qs, unquote

# ---------- 최소 WebSocket 클라이언트 ----------
class WS:
    def __init__(self, url):
        u = urlparse(url)
        port = u.port or (443 if u.scheme == "wss" else 80)
        raw = socket.create_connection((u.hostname, port), timeout=15)
        self.s = ssl.create_default_context().wrap_socket(raw, server_hostname=u.hostname) if u.scheme == "wss" else raw
        key = base64.b64encode(os.urandom(16)).decode()
        path = (u.path or "/") + (("?" + u.query) if u.query else "")
        req = (f"GET {path} HTTP/1.1\r\nHost: {u.hostname}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: binary\r\n"
               f"Origin: {'https' if u.scheme == 'wss' else 'http'}://{u.hostname}:{port}\r\n\r\n")
        self.s.sendall(req.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            c = self.s.recv(1)
            if not c:
                raise SystemExit("웹소켓 연결이 닫혔습니다 (토큰 만료?)")
            head += c
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise SystemExit("웹소켓 연결 실패: " + head.split(b"\r\n", 1)[0].decode(errors="replace"))
        self.buf = b""

    def send(self, data):
        mask = os.urandom(4)
        n = len(data)
        hdr = bytes([0x82]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536
                               else bytes([0x80 | 127]) + struct.pack(">Q", n))
        self.s.sendall(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _frame(self):
        def rx(k):
            out = b""
            while len(out) < k:
                c = self.s.recv(k - len(out))
                if not c:
                    raise SystemExit("연결이 끊겼습니다")
                out += c
            return out
        b0, b1 = rx(2)
        n = b1 & 0x7F
        if n == 126:
            n = struct.unpack(">H", rx(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", rx(8))[0]
        m = rx(4) if b1 & 0x80 else None
        p = rx(n)
        if m:
            p = bytes(b ^ m[i % 4] for i, b in enumerate(p))
        op = b0 & 0x0F
        if op == 0x8:
            raise SystemExit("서버가 연결을 닫았습니다")
        if op == 0x9:  # ping
            return b""
        return p

    def recv(self, k):
        while len(self.buf) < k:
            self.buf += self._frame()
        out, self.buf = self.buf[:k], self.buf[k:]
        return out

# ---------- RFB (VNC) ----------
SHIFT = 0xFFE1
SPECIAL = {"\n": 0xFF0D, "\t": 0xFF09}
NEEDS_SHIFT = set('ABCDEFGHIJKLMNOPQRSTUVWXYZ~!@#$%^&*()_+{}|:"<>?')

class VNC:
    def __init__(self, url):
        self.w = WS(url)
        ver = self.w.recv(12)
        self.w.send(b"RFB 003.008\n")
        n = self.w.recv(1)[0]
        if n == 0:
            ln = struct.unpack(">I", self.w.recv(4))[0]
            raise SystemExit("VNC 거부: " + self.w.recv(ln).decode(errors="replace"))
        types = list(self.w.recv(n))
        if 1 not in types:
            raise SystemExit(f"VNC 가 비밀번호 인증을 요구합니다 (보안 유형 {types}). 이 방법은 쓸 수 없습니다.")
        self.w.send(bytes([1]))
        if struct.unpack(">I", self.w.recv(4))[0] != 0:
            raise SystemExit("VNC 인증 실패")
        self.w.send(bytes([1]))  # shared
        self.W, self.H = struct.unpack(">HH", self.w.recv(4))
        pf = self.w.recv(16)
        self.bpp, _, self.be, _, rmax, gmax, bmax, rs, gs, bs = struct.unpack(">BBBBHHHBBB", pf[:13])
        self.rmax, self.gmax, self.bmax, self.rs, self.gs, self.bs = rmax, gmax, bmax, rs, gs, bs
        name_len = struct.unpack(">I", self.w.recv(4))[0]
        name = self.w.recv(name_len).decode(errors="replace")
        print(f"VNC 연결됨: {name} {self.W}x{self.H} ({ver.decode().strip()})")
        self.w.send(struct.pack(">BxHii", 2, 2, 0, -223))  # SetEncodings: Raw + DesktopSize(부팅 중 해상도 변경)

    def key(self, sym, down):
        self.w.send(struct.pack(">BBxxI", 4, 1 if down else 0, sym))

    def type(self, text, delay=0.03):
        for ch in text:
            sym = SPECIAL.get(ch, ord(ch))
            sh = ch in NEEDS_SHIFT
            if sh:
                self.key(SHIFT, True)
            self.key(sym, True)
            self.key(sym, False)
            if sh:
                self.key(SHIFT, False)
            time.sleep(delay)

    def screenshot(self, path):
        self.w.send(struct.pack(">BBHHHH", 3, 0, 0, 0, self.W, self.H))
        img = bytearray(self.W * self.H * 3)
        while True:
            t = self.w.recv(1)[0]
            if t == 0:
                break
            if t == 2:  # bell
                continue
            if t == 1:  # colormap
                _, first, n = struct.unpack(">xHH", self.w.recv(5))
                self.w.recv(n * 6)
                continue
            if t == 3:  # cut text
                self.w.recv(3)
                self.w.recv(struct.unpack(">I", self.w.recv(4))[0])
                continue
            raise SystemExit(f"알 수 없는 VNC 메시지 {t}")
        self.w.recv(1)
        nrect = struct.unpack(">H", self.w.recv(2))[0]
        Bpp = self.bpp // 8
        endian = ">" if self.be else "<"
        fmt = {1: "B", 2: "H", 4: "I"}[Bpp]
        for _ in range(nrect):
            x, y, w, h, enc = struct.unpack(">HHHHi", self.w.recv(12))
            if enc == -223:  # 해상도 변경
                self.W, self.H = w, h
                img = bytearray(self.W * self.H * 3)
                continue
            if enc != 0:
                raise SystemExit(f"예상 못 한 인코딩 {enc}")
            data = self.w.recv(w * h * Bpp)
            for row in range(h):
                for col in range(w):
                    v = struct.unpack_from(endian + fmt, data, (row * w + col) * Bpp)[0]
                    r = ((v >> self.rs) & self.rmax) * 255 // max(self.rmax, 1)
                    g = ((v >> self.gs) & self.gmax) * 255 // max(self.gmax, 1)
                    b = ((v >> self.bs) & self.bmax) * 255 // max(self.bmax, 1)
                    if y + row >= self.H or x + col >= self.W:
                        continue
                    o = ((y + row) * self.W + x + col) * 3
                    img[o:o + 3] = bytes((r, g, b))
        raw = b"".join(b"\x00" + bytes(img[r * self.W * 3:(r + 1) * self.W * 3]) for r in range(self.H))
        def chunk(tag, d):
            return struct.pack(">I", len(d)) + tag + d + struct.pack(">I", zlib.crc32(tag + d) & 0xFFFFFFFF)
        png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", self.W, self.H, 8, 2, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
        with open(path, "wb") as f:
            f.write(png)
        print(f"화면 저장: {os.path.abspath(path)}")


def ws_url(console_url):
    """noVNC 창 주소(…vnc_auto.html?path=%3Ftoken%3D…) → 웹소켓 주소."""
    u = urlparse(console_url.strip())
    qs = parse_qs(u.query)
    path = unquote(qs.get("path", [""])[0]) if "path" in qs else ""
    if not path and "token" in qs:
        path = "?token=" + qs["token"][0]
    if not path.startswith("/"):
        path = "/" + path
    scheme = "wss" if u.scheme == "https" else "ws"
    return f"{scheme}://{u.netloc}{path}"


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        sys.exit(1)
    url = ws_url(args[0])
    print("웹소켓:", url.split("token=")[0] + "token=…")
    v = VNC(url)
    if "--shot" in sys.argv:
        v.screenshot("console.png")
        return
    # Enter 없이 글자만 입력: --text ' console=tty1 init=/bin/bash' [--wait=초]   (GRUB 편집 등)
    if "--text" in sys.argv:
        i = sys.argv.index("--text")
        v.type(sys.argv[i + 1])
        wait = next((float(a.split("=", 1)[1]) for a in sys.argv if a.startswith("--wait=")), 1.0)
        time.sleep(wait)
        v.screenshot("console.png")
        return
    # 비밀번호 입력란에 비밀번호만: --pw [--wait=초]   (긴급 모드 root 비밀번호 등)
    if "--pw" in sys.argv:
        pw = getpass.getpass("입력할 비밀번호 (화면에 안 보임, 이 맥북에서만): ")
        v.type(pw + "\n")
        pw = None
        wait = next((float(a.split("=", 1)[1]) for a in sys.argv if a.startswith("--wait=")), 4.0)
        time.sleep(wait)
        v.screenshot("console.png")
        return
    # 재부팅 중 부팅 메뉴(GRUB) 잡기: --grub [--for=초]
    # 연결해 둔 채로 iwinv 에서 재부팅하면, Esc 를 계속 눌러 메뉴에서 멈추게 하고 2초마다 화면을 console.png 로 갱신한다.
    if "--grub" in sys.argv:
        dur = next((float(a.split("=", 1)[1]) for a in sys.argv if a.startswith("--for=")), 180.0)
        print(f"{int(dur)}초 동안 Esc 를 계속 누릅니다. 지금 iwinv 에서 '재부팅' 을 누르세요. console.png 가 2초마다 갱신됩니다.")
        end = time.time() + dur
        last = 0
        while time.time() < end:
            v.key(0xFF1B, True); v.key(0xFF1B, False)
            time.sleep(0.25)
            if time.time() - last > 2:
                try:
                    v.screenshot("console.png")
                except SystemExit:
                    raise
                last = time.time()
        return
    # 조합 키: --combo ctrl+alt+f2  (가상 콘솔 전환 등)
    if "--combo" in sys.argv:
        i = sys.argv.index("--combo")
        names = sys.argv[i + 1].lower().split("+")
        syms = {"ctrl": 0xFFE3, "alt": 0xFFE9, "shift": 0xFFE1, "enter": 0xFF0D, "del": 0xFFFF, "sysrq": 0xFF61,
                "esc": 0xFF1B, "up": 0xFF52, "down": 0xFF54, "left": 0xFF51, "right": 0xFF53,
                "end": 0xFF57, "home": 0xFF50, "backspace": 0xFF08, "tab": 0xFF09, "space": 0x20}
        # --repeat=N: 같은 조합을 N 번 (예: down 을 5번)
        times = next((int(a.split("=", 1)[1]) for a in sys.argv if a.startswith("--repeat=")), 1)
        syms.update({f"f{n}": 0xFFBE + n - 1 for n in range(1, 13)})
        seq = [syms[n] if n in syms else ord(n) for n in names]
        for _ in range(times):
            for s in seq:
                v.key(s, True)
                time.sleep(0.05)
            for s in reversed(seq):
                v.key(s, False)
                time.sleep(0.05)
            time.sleep(0.15)
        wait = next((float(a.split("=", 1)[1]) for a in sys.argv if a.startswith("--wait=")), 3.0)
        time.sleep(wait)
        v.screenshot("console.png")
        return
    # 이미 로그인된 콘솔에 명령 한 줄: --cmd '명령' [--sudo] [--wait=초]
    if "--cmd" in sys.argv:
        i = sys.argv.index("--cmd")
        cmd = sys.argv[i + 1] if i + 1 < len(sys.argv) else ""
        wait = next((float(a.split("=", 1)[1]) for a in sys.argv if a.startswith("--wait=")), 5.0)
        pw = getpass.getpass("sudo 비밀번호 (화면에 안 보임): ") if "--sudo" in sys.argv else None
        v.type(cmd + "\n")
        if pw is not None:
            time.sleep(2.0)
            v.type(pw + "\n")
            pw = None
        time.sleep(wait)
        v.screenshot("console.png")
        return
    user = input("서버 로그인 계정 [icrf]: ").strip() or "icrf"
    pw = getpass.getpass(f"{user} 비밀번호 (화면에 안 보임, 이 맥북에서만 입력): ")
    v.type("\n"); time.sleep(1.5)
    v.type(user + "\n"); time.sleep(2.0)
    v.type(pw + "\n"); time.sleep(4.0)
    # SSH 다시 띄우기 + fail2ban 차단 해제 (sudo 비밀번호 한 번)
    v.type("sudo systemctl restart ssh.socket ssh; sudo fail2ban-client unban --all; systemctl is-active ssh.socket ssh\n")
    time.sleep(2.5)
    v.type(pw + "\n"); time.sleep(6.0)
    pw = None
    v.screenshot("console.png")
    print("맥북에서 'ssh icrf.kr' 로 다시 접속해 보세요. 결과 화면은 console.png 입니다.")


if __name__ == "__main__":
    main()
