#!/usr/bin/env python3
"""MC Bedrock Sync (PC側)
- 自動バックアップ(間隔/ON-OFF/対象/世代数 を設定可能)
- iPhoneアプリと同期するためのLANサーバー
使い方:  python mcsync_pc.py            (GUI)
         python mcsync_pc.py --headless (GUIなし。config.jsonの設定で動作)
標準ライブラリのみ。Python 3.9+ (Windowsは tkinter 同梱)
"""
import datetime
import json
import os
import secrets
import socket
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

CONF = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "config.json")

# カテゴリ名 -> com.mojang 直下のフォルダ ("all" は全部)
CATS = {
    "worlds": ["minecraftWorlds"],
    "behavior_packs": ["behavior_packs"],
    "resource_packs": ["resource_packs"],
    "skin_packs": ["skin_packs"],
    "world_templates": ["world_templates"],
    "settings": ["minecraftpe"],
    "screenshots": ["Screenshots"],
    "development": ["development_behavior_packs", "development_resource_packs", "development_skin_packs"],
}
CAT_LABELS = {
    "all": "すべて", "worlds": "ワールド", "behavior_packs": "ビヘイビアパック",
    "resource_packs": "リソースパック", "skin_packs": "スキンパック",
    "world_templates": "ワールドテンプレート", "settings": "設定(minecraftpe)",
    "screenshots": "スクリーンショット", "development": "開発用パック",
}

BASE = r"C:\Users\SAWA\AppData\Roaming\.minecraft_bedrock\installations\gamezukiyt\Latest Release\packageData\Users"
DEFAULT = {
    "roots": {
        "shared": BASE + r"\Shared\games\com.mojang",
        "user": BASE + r"\12144670395612581122\games\com.mojang",
    },
    "backup_dir": r"C:\Users\SAWA\MinecraftBackups",
    "backup_enabled": True,
    "backup_minutes": 30,
    "backup_keep": 20,
    "backup_cats": ["all"],
    "server_enabled": True,
    "port": 8765,
    "token": "",
}


def load():
    cfg = json.loads(json.dumps(DEFAULT))
    if os.path.exists(CONF):
        try:
            with open(CONF, encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception:
            pass
    if not cfg["token"]:
        cfg["token"] = secrets.token_hex(6)
    return cfg


def save(cfg):
    with open(CONF, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def iter_files(root, cats):
    dirs = [""] if "all" in cats else [d for c in cats for d in CATS.get(c, [])]
    for d in dirs:
        top = os.path.join(root, d) if d else root
        for dp, _, fs in os.walk(top):
            for fn in fs:
                if fn == "LOCK":
                    continue
                yield os.path.relpath(os.path.join(dp, fn), root).replace("\\", "/")


def do_backup(cfg, log, cats=None, only=None):
    cats = cats or cfg["backup_cats"]
    os.makedirs(cfg["backup_dir"], exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    for name, root in cfg["roots"].items():
        if only and name != only:
            continue
        if not os.path.isdir(root):
            log(f"[backup] パスなし: {root}")
            continue
        out = os.path.join(cfg["backup_dir"], f"{ts}_{name}.zip")
        n = 0
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
            for rel in iter_files(root, cats):
                try:
                    z.write(os.path.join(root, rel), rel)
                    n += 1
                except OSError as e:
                    log(f"[backup] skip {rel}: {e}")
        log(f"[backup] {out} ({n} files)")
        olds = sorted(f for f in os.listdir(cfg["backup_dir"]) if f.endswith(f"_{name}.zip"))
        for old in olds[:-int(cfg["backup_keep"])]:
            try:
                os.remove(os.path.join(cfg["backup_dir"], old))
            except OSError:
                pass


def make_handler(cfg, log):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _parse(self):
            if self.headers.get("X-Token") != cfg["token"]:
                self.send_error(403)
                return None
            u = urlparse(self.path)
            return u.path, {k: v[0] for k, v in parse_qs(u.query).items()}

        def _json(self, obj):
            b = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def _root(self, q):
            r = cfg["roots"].get(q.get("root", ""))
            if not r or not os.path.isdir(r):
                self.send_error(404, "root not found")
                return None
            return r

        def _safe(self, root, rel):
            base = os.path.realpath(root)
            p = os.path.realpath(os.path.join(root, rel))
            return p if p.startswith(base + os.sep) else None

        def do_GET(self):
            r = self._parse()
            if not r:
                return
            path, q = r
            if path == "/roots":
                return self._json({k: os.path.isdir(v) for k, v in cfg["roots"].items()})
            root = self._root(q)
            if not root:
                return
            if path == "/manifest":
                cats = q.get("cats", "all").split(",")
                out = []
                for rel in iter_files(root, cats):
                    try:
                        st = os.stat(os.path.join(root, rel))
                        out.append({"p": rel, "s": st.st_size, "m": int(st.st_mtime)})
                    except OSError:
                        pass
                return self._json(out)
            if path == "/file":
                p = self._safe(root, q.get("path", ""))
                if not p or not os.path.isfile(p):
                    return self.send_error(404)
                self.send_response(200)
                self.send_header("Content-Length", str(os.path.getsize(p)))
                self.end_headers()
                with open(p, "rb") as f:
                    while True:
                        b = f.read(1 << 20)
                        if not b:
                            break
                        self.wfile.write(b)
                return
            self.send_error(404)

        def do_PUT(self):
            r = self._parse()
            if not r:
                return
            path, q = r
            root = self._root(q)
            if not root or path != "/file":
                return
            p = self._safe(root, q.get("path", ""))
            if not p:
                return self.send_error(400)
            try:
                os.makedirs(os.path.dirname(p), exist_ok=True)
                left = int(self.headers.get("Content-Length", 0))
                tmp = p + ".mcsync.tmp"
                with open(tmp, "wb") as f:
                    while left > 0:
                        b = self.rfile.read(min(1 << 20, left))
                        if not b:
                            break
                        f.write(b)
                        left -= len(b)
                os.replace(tmp, p)
                m = int(self.headers.get("X-Mtime", time.time()))
                os.utime(p, (m, m))
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()
            except OSError as e:
                log(f"[server] PUT失敗 {q.get('path')}: {e}")
                self.send_error(500)

        def do_POST(self):
            r = self._parse()
            if not r:
                return
            path, q = r
            root = self._root(q)
            if not root or path != "/backup":
                return
            do_backup(cfg, log, cats=q.get("cats", "all").split(","), only=q["root"])
            self._json({"ok": True})

    return H


class Server:
    def __init__(self, cfg, log):
        self.cfg, self.log, self.httpd = cfg, log, None

    def start(self):
        if self.httpd:
            return
        self.httpd = ThreadingHTTPServer(("0.0.0.0", int(self.cfg["port"])), make_handler(self.cfg, self.log))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.log(f"[server] 開始 port={self.cfg['port']}")

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
            self.log("[server] 停止")


def backup_loop(cfg, log, stop):
    last = time.time()
    while not stop.is_set():
        if cfg["backup_enabled"] and time.time() - last >= max(1, int(cfg["backup_minutes"])) * 60:
            last = time.time()
            try:
                do_backup(cfg, log)
            except Exception as e:
                log(f"[backup] エラー: {e}")
        stop.wait(5)


def local_ips():
    try:
        return [i for i in socket.gethostbyname_ex(socket.gethostname())[2] if not i.startswith("127.")]
    except OSError:
        return []


def headless():
    cfg = load()
    save(cfg)
    stop = threading.Event()
    log = lambda s: print(time.strftime("%H:%M:%S"), s, flush=True)
    srv = Server(cfg, log)
    if cfg["server_enabled"]:
        srv.start()
    log(f"IP: {local_ips()}  token: {cfg['token']}")
    threading.Thread(target=backup_loop, args=(cfg, log, stop), daemon=True).start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        stop.set()
        srv.stop()


def gui():
    import tkinter as tk
    from tkinter import filedialog, ttk

    cfg = load()
    stop = threading.Event()
    win = tk.Tk()
    win.title("MC Bedrock Sync / Backup")
    f = ttk.Frame(win, padding=8)
    f.pack(fill="both", expand=True)
    txt = tk.Text(f, height=10, width=90)

    def log(s):
        win.after(0, lambda: (txt.insert("end", time.strftime("%H:%M:%S ") + s + "\n"), txt.see("end")))

    srv = Server(cfg, log)
    row = [0]
    rootvars = {}

    def path_row(label, var):
        ttk.Label(f, text=label).grid(row=row[0], column=0, sticky="w")
        ttk.Entry(f, textvariable=var, width=80).grid(row=row[0], column=1, sticky="we")

        def browse():
            d = filedialog.askdirectory(initialdir=var.get() or None)
            if d:
                var.set(os.path.normpath(d))

        ttk.Button(f, text="参照", command=browse).grid(row=row[0], column=2)
        row[0] += 1

    for name, p in cfg["roots"].items():
        rootvars[name] = tk.StringVar(value=p)
        path_row(f"com.mojang [{name}]", rootvars[name])
    bdir = tk.StringVar(value=cfg["backup_dir"])
    path_row("バックアップ先", bdir)

    def field(label, var, w=10):
        ttk.Label(f, text=label).grid(row=row[0], column=0, sticky="w")
        ttk.Entry(f, textvariable=var, width=w).grid(row=row[0], column=1, sticky="w")
        row[0] += 1

    minutes = tk.StringVar(value=str(cfg["backup_minutes"]))
    keep = tk.StringVar(value=str(cfg["backup_keep"]))
    port = tk.StringVar(value=str(cfg["port"]))
    token = tk.StringVar(value=cfg["token"])
    field("バックアップ間隔(分)", minutes)
    field("保存する世代数", keep)
    field("サーバーポート", port)
    field("トークン(iPhoneに入力)", token, 24)

    b_en = tk.BooleanVar(value=cfg["backup_enabled"])
    s_en = tk.BooleanVar(value=cfg["server_enabled"])
    ttk.Checkbutton(f, text="自動バックアップ ON", variable=b_en).grid(row=row[0], column=1, sticky="w")
    row[0] += 1
    ttk.Checkbutton(f, text="iPhone同期サーバー ON", variable=s_en).grid(row=row[0], column=1, sticky="w")
    row[0] += 1

    ttk.Label(f, text="バックアップ対象").grid(row=row[0], column=0, sticky="nw")
    cf = ttk.Frame(f)
    cf.grid(row=row[0], column=1, sticky="w")
    row[0] += 1
    catvars = {}
    for i, k in enumerate(["all"] + list(CATS)):
        catvars[k] = tk.BooleanVar(value=k in cfg["backup_cats"])
        ttk.Checkbutton(cf, text=CAT_LABELS[k], variable=catvars[k]).grid(row=i // 3, column=i % 3, sticky="w")

    def apply():
        cfg["roots"] = {k: v.get() for k, v in rootvars.items()}
        cfg["backup_dir"] = bdir.get()
        cfg["backup_minutes"] = int(minutes.get() or 30)
        cfg["backup_keep"] = int(keep.get() or 20)
        cfg["port"] = int(port.get() or 8765)
        cfg["token"] = token.get().strip() or secrets.token_hex(6)
        cfg["backup_enabled"] = b_en.get()
        cfg["server_enabled"] = s_en.get()
        cfg["backup_cats"] = [k for k, v in catvars.items() if v.get()] or ["all"]
        save(cfg)
        srv.stop()
        if cfg["server_enabled"]:
            try:
                srv.start()
            except OSError as e:
                log(f"[server] 起動失敗: {e}")
        log("設定を保存しました")

    def now():
        threading.Thread(target=lambda: do_backup(cfg, log), daemon=True).start()

    bf = ttk.Frame(f)
    bf.grid(row=row[0], column=1, sticky="w", pady=6)
    row[0] += 1
    ttk.Button(bf, text="保存して適用", command=apply).pack(side="left", padx=4)
    ttk.Button(bf, text="今すぐバックアップ", command=now).pack(side="left", padx=4)
    ttk.Label(f, text="iPhoneのホスト欄: " + ", ".join(f"{ip}:{cfg['port']}" for ip in local_ips())).grid(
        row=row[0], column=0, columnspan=3, sticky="w")
    row[0] += 1
    txt.grid(row=row[0], column=0, columnspan=3, sticky="nsew")

    threading.Thread(target=backup_loop, args=(cfg, log, stop), daemon=True).start()
    apply()

    def close():
        stop.set()
        srv.stop()
        win.destroy()

    win.protocol("WM_DELETE_WINDOW", close)
    win.mainloop()


if __name__ == "__main__":
    headless() if "--headless" in sys.argv else gui()
