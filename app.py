# -*- coding: utf-8 -*-
"""Конвертер валют: USD, UAH, RUB, BYN, KZT, EUR, SGD, CNY, PLN.

Запуск:  python app.py        (Python 3.8+, без внешних библиотек)
Откроется браузер с адресом http://127.0.0.1:8765/

Курсы загружаются только по запросу (кнопка «Обновить курс»),
история запросов хранится в файле history.sqlite рядом с программой.
"""
import csv
import io
import json
import os
import socket
import sqlite3
import sys
import threading
import time
import traceback
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import sources  # noqa: E402

VERSION = "1.2.0"

DB_PATH = os.path.join(BASE, "history.sqlite")
INDEX_PATH = os.path.join(BASE, "index.html")
HOST = "127.0.0.1"
PORT = 8765
INDEX_HTML = None  # Android: страница передаётся из ресурсов приложения

_cache = {}
_cache_lock = threading.Lock()
_db_lock = threading.Lock()


# ------------------------------------------------------------------ база истории

def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def db_init():
    with _db_lock, db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                amount REAL, from_cur TEXT, to_cur TEXT, result REAL, rate REAL,
                kind TEXT, source TEXT, country TEXT, bank TEXT, mode TEXT,
                rate_date TEXT, details TEXT
            )""")


HIST_FIELDS = ["amount", "from_cur", "to_cur", "result", "rate", "kind", "source",
               "country", "bank", "mode", "rate_date", "details"]


def db_add(rec):
    vals = [rec.get(f) for f in HIST_FIELDS]
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _db_lock, db() as con:
        cur = con.execute(f"INSERT INTO history (ts,{','.join(HIST_FIELDS)}) VALUES (?{',?' * len(HIST_FIELDS)})",
                          [ts] + vals)
        return cur.lastrowid


def db_list(limit=1000, q=""):
    sql = "SELECT * FROM history"
    args = []
    if q:
        sql += " WHERE from_cur LIKE ? OR to_cur LIKE ? OR source LIKE ? OR ts LIKE ?"
        args = [f"%{q}%"] * 4
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(int(limit))
    with _db_lock, db() as con:
        return [dict(r) for r in con.execute(sql, args)]


def db_clear():
    with _db_lock, db() as con:
        con.execute("DELETE FROM history")


def db_delete(rid):
    with _db_lock, db() as con:
        con.execute("DELETE FROM history WHERE id=?", (int(rid),))


def fmt_num(v, digits=6):
    if v is None:
        return ""
    s = f"{v:.{digits}f}".rstrip("0").rstrip(".")
    return s.replace(".", ",")


def history_csv():
    rows = db_list(limit=10 ** 9)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    w.writerow(["Дата и время", "Сумма", "Из", "В", "Результат", "Курс (1 из = X в)",
                "Тип", "Источник", "Режим", "Дата курса", "Детали"])
    mode_names = sources.MODE_NAMES
    for r in rows:
        w.writerow([r["ts"], fmt_num(r["amount"], 4), r["from_cur"], r["to_cur"], fmt_num(r["result"], 4),
                    fmt_num(r["rate"], 8), "Банк" if r["kind"] == "bank" else "Справочный",
                    r["source"], mode_names.get(r["mode"] or "", ""), r["rate_date"], r["details"] or ""])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


# ------------------------------------------------------------------ курсы

def get_rates(params, refresh):
    kind = params.get("kind")
    key = json.dumps([kind, params.get("src"), params.get("country"), params.get("bank"), params.get("mode")])
    with _cache_lock:
        hit = _cache.get(key)
    if hit and not refresh:
        d = dict(hit[1])
        d["cached"] = True
        return d
    d = sources.fetch(kind, params.get("src"), params.get("country"), params.get("bank"), params.get("mode"))
    d["fetched_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _cache_lock:
        _cache[key] = (time.time(), d)
    d = dict(d)
    d["cached"] = False
    return d


# ------------------------------------------------------------------ HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "CurrencyConverter/" + VERSION

    def log_message(self, fmt, *args):  # тихий журнал
        pass

    def send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8") or "{}") if n else {}

    def do_GET(self):
        u = urlparse(self.path)
        p = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path in ("/", "/index.html"):
                if INDEX_HTML is not None:
                    return self.send(200, INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8")
                with open(INDEX_PATH, "rb") as f:
                    return self.send(200, f.read(), "text/html; charset=utf-8")
            if u.path == "/api/catalog":
                return self.send(200, {**sources.catalog(), "version": VERSION})
            if u.path == "/api/rates":
                return self.send(200, get_rates(p, p.get("refresh") == "1"))
            if u.path == "/api/history":
                return self.send(200, db_list(int(p.get("limit", 1000)), p.get("q", "")))
            if u.path == "/api/history.csv":
                name = "history_" + datetime.now().strftime("%Y%m%d_%H%M") + ".csv"
                return self.send(200, history_csv(), "text/csv; charset=utf-8",
                                 {"Content-Disposition": f'attachment; filename="{name}"'})
            return self.send(404, {"error": "не найдено"})
        except Exception as e:
            if isinstance(e, ValueError):
                return self.send(422, {"error": str(e)})
            traceback.print_exc()
            return self.send(502, {"error": f"источник недоступен ({type(e).__name__}: {e})"})

    def do_POST(self):
        u = urlparse(self.path)
        try:
            if u.path == "/api/history":
                rid = db_add(self.read_json())
                return self.send(200, {"ok": True, "id": rid})
            if u.path == "/api/history/clear":
                db_clear()
                return self.send(200, {"ok": True})
            if u.path == "/api/history/delete":
                db_delete(self.read_json().get("id"))
                return self.send(200, {"ok": True})
            return self.send(404, {"error": "не найдено"})
        except Exception as e:
            traceback.print_exc()
            return self.send(500, {"error": str(e)})


def free_port(start):
    for port in range(start, start + 50):
        with socket.socket() as s:
            if os.name != "nt":
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((HOST, port))
                return port
            except OSError:
                continue
    raise RuntimeError("нет свободного порта")


def start_background(db_path=None, index_html=None, port=PORT):
    """Запуск сервера в фоновом потоке (используется Android-приложением). Возвращает адрес."""
    global DB_PATH, INDEX_HTML
    if db_path:
        DB_PATH = db_path
    if index_html is not None:
        INDEX_HTML = index_html
    db_init()
    srv = ThreadingHTTPServer((HOST, free_port(port)), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://{HOST}:{srv.server_address[1]}/"


def main():
    db_init()
    port = free_port(PORT)
    srv = ThreadingHTTPServer((HOST, port), Handler)
    url = f"http://{HOST}:{port}/"
    print(f"Конвертер валют запущен: {url}")
    print("История: " + DB_PATH)
    print("Для остановки нажмите Ctrl+C")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
