"""Phone controller — stdlib HTTP server bridging the web page to Actions.

GET  /            -> web/controller.html
GET  /api/state   -> JSON status snapshot
GET  /api/search  -> ?q=&genre= track browse (library.db)
GET  /api/genres  -> music subfolder list
GET  /api/sets    -> saved AutoDJ playlists
GET  /api/samples -> pad slot labels
POST /api/action    -> {"name": ..., "arg": ..., "arg2": ...} -> act.call()
POST /api/set_save  -> {"name": ..., "tracks": [...]}
POST /api/set_delete-> {"name": ...}
"""
from __future__ import annotations
import json, os, re, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
RATE_LIMIT = 20  # POSTs per second — ignore above this
SETS_DIR = os.path.expanduser("~/.local/share/golddeck/sets")
EXTS = (".m4a", ".mp3", ".wav", ".flac", ".ogg")


class PhoneServer:
    def __init__(self, act, port=9462):
        self.act = act
        self.port = port
        self._httpd = None
        self._window_start = 0.0
        self._posts = 0

    def start(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # silence
                pass

            def _send(self, code, body, ctype="application/json"):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                try:
                    if self.path == "/":
                        with open(os.path.join(HERE, "web", "controller.html"), "rb") as f:
                            self._send(200, f.read(), "text/html; charset=utf-8")
                    elif self.path == "/api/state":
                        self._send(200, server._state().encode())
                    elif self.path.startswith("/api/search"):
                        self._send(200, server._search(self.path).encode())
                    elif self.path == "/api/genres":
                        self._send(200, json.dumps(server._genres()).encode())
                    elif self.path == "/api/sets":
                        self._send(200, json.dumps(server._sets()).encode())
                    elif self.path == "/api/samples":
                        self._send(200, json.dumps(server._samples()).encode())
                    elif self.path == "/manifest.json":
                        self._send(200, json.dumps({"name": "golddeck", "short_name": "golddeck",
                            "start_url": "/", "display": "fullscreen", "background_color": "#0d0f12",
                            "theme_color": "#e8a33d"}).encode(), "application/manifest+json")
                    else:
                        self._send(404, b'{"ok":false,"say":"no route"}')
                except Exception as ex:
                    self._send(500, json.dumps({"ok": False, "say": str(ex)}).encode())

            def do_POST(self):
                if self.path == "/api/action":
                    self._action()
                elif self.path == "/api/set_save":
                    self._set_save()
                elif self.path == "/api/set_delete":
                    self._set_delete()
                else:
                    self._send(404, b'{"ok":false,"say":"no route"}')

            def _read(self):
                n = int(self.headers.get("Content-Length", 0))
                return json.loads(self.rfile.read(n) or b"{}")

            def _action(self):
                now = time.monotonic()
                # ponytail: single-window limiter; per-client buckets if it matters
                if now - server._window_start < 1.0:
                    server._posts += 1
                    if server._posts > RATE_LIMIT:
                        return self._send(429, b'{"ok":false,"say":"slow down"}')
                else:
                    server._window_start, server._posts = now, 1
                try:
                    req = self._read()
                except Exception:
                    return self._send(400, b'{"ok":false,"say":"bad json"}')
                name = str(req.get("name", ""))
                say = server.act.call(name, req.get("arg"), req.get("arg2"))
                self._send(200, json.dumps({"ok": True, "say": say}).encode())

            def _set_save(self):
                try:
                    req = self._read()
                except Exception:
                    return self._send(400, b'{"ok":false,"say":"bad json"}')
                name = re.sub(r"[^\w -]", "", str(req.get("name", ""))).strip()[:60]
                tracks = [t for t in req.get("tracks", []) if os.path.exists(t)]
                if not name or not tracks:
                    return self._send(200, b'{"ok":false,"say":"need name + tracks"}')
                os.makedirs(SETS_DIR, exist_ok=True)
                path = os.path.join(SETS_DIR, name + ".json")
                with open(path, "w") as f:
                    json.dump({"name": name, "tracks": [{"path": t} for t in tracks]}, f, indent=1)
                self._send(200, json.dumps({"ok": True, "say": f"saved {name} ({len(tracks)} tracks)"}).encode())

            def _set_delete(self):
                try:
                    req = self._read()
                except Exception:
                    return self._send(400, b'{"ok":false,"say":"bad json"}')
                name = re.sub(r"[^\w -]", "", str(req.get("name", ""))).strip()[:60]
                path = os.path.join(SETS_DIR, name + ".json")
                if os.path.isfile(path):
                    os.remove(path)
                self._send(200, json.dumps({"ok": True, "say": f"deleted {name}"}).encode())

        self._httpd = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        self._httpd.daemon_threads = True
        t = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        t.start()
        return t

    def stop(self):
        if self._httpd:
            self._httpd.shutdown()

    # ---- library browse ----------------------------------------------------
    @staticmethod
    def _genres():
        root = os.path.expanduser("~/Music/Mixxx/library")
        try:
            return sorted(d for d in os.listdir(root)
                          if os.path.isdir(os.path.join(root, d)))
        except OSError:
            return []

    def _search(self, path) -> str:
        from urllib.parse import urlparse, parse_qs, unquote
        q = parse_qs(urlparse(path).query)
        words = [unquote(w).lower() for w in q.get("q", [""])[0].split() if w]
        genre = unquote(q.get("genre", [""])[0]).strip("/ ")
        limit = min(int(q.get("limit", ["150"])[0] or 150), 300)
        root = os.path.expanduser("~/Music/Mixxx/library")
        prefix = os.path.join(root, genre) if genre else root
        try:
            from library import init
            con = init()
            rows = con.execute(
                "SELECT path, bpm, camelot, energy FROM tracks WHERE path LIKE ? "
                "ORDER BY last_played DESC NULLS LAST LIMIT 4000",
                (prefix + "%",)).fetchall()
        except Exception:
            rows = []
        out = []
        for p, bpm, camelot, energy in rows:
            if not p.lower().endswith(EXTS):
                continue
            b = os.path.basename(p).lower()
            if not all(w in b for w in words):
                continue
            out.append({"path": p, "name": os.path.splitext(os.path.basename(p))[0],
                        "bpm": bpm, "key": camelot, "energy": energy})
            if len(out) >= limit:
                break
        out.sort(key=lambda t: (-len(words) if words else 0, -(t["energy"] or 0)))
        return json.dumps({"tracks": out})

    def _sets(self):
        os.makedirs(SETS_DIR, exist_ok=True)
        out = []
        for f in sorted(os.listdir(SETS_DIR)):
            if not f.endswith(".json"):
                continue
            try:
                with open(os.path.join(SETS_DIR, f)) as fh:
                    n = len(json.load(fh).get("tracks", []))
            except Exception:
                n = 0
            out.append({"name": f[:-5], "count": n})
        return out

    def _samples(self):
        bank = getattr(self.act, "bank", None)
        voices = getattr(bank, "VOICES", ()) if bank else ()
        out = []
        for pad in range(1, 17):
            slot = ""
            if bank:
                p = (getattr(bank, "slots", {}) or {}).get(pad)
                if p:
                    slot = os.path.splitext(os.path.basename(p))[0]
            if not slot and pad <= len(voices):
                slot = voices[pad - 1] or ""
            out.append({"pad": pad, "label": slot or ("pad " + str(pad))})
        return out

    # ---- state snapshot ----------------------------------------------------
    def _state(self) -> str:
        e = self.act.engine
        a, b = e.decks[0], e.decks[1]
        seq = self.act.seq
        looper = self.act.looper
        return json.dumps({
            "status": self.act.call("status"),
            "bpm": float(a.bpm or b.bpm or 0.0),
            "playing": [bool(a.playing), bool(b.playing)],
            "pos_s": [a.pos / 48000.0, b.pos / 48000.0],
            "track": [os.path.basename(a.track or "") if a.track else "",
                      os.path.basename(b.track or "") if b.track else ""],
            "seq": bool(getattr(seq, "running", False)) if seq else False,
            "loop_rec": bool(getattr(looper, "recording", False)) if looper else False,
            "midi": (getattr(self.act, "services", {}) or {}).get("midi", "?"),
        })


if __name__ == "__main__":
    from engine import Engine
    from actions import Actions
    act = Actions(Engine(4), None, None, None, None)
    PhoneServer(act).start()
    print("golddeck phone on http://127.0.0.1:9462")
    threading.Event().wait()


# ---- gui glue -----------------------------------------------------------
def start(gd):
    ps = PhoneServer(gd.act)
    ps.start()
    gd.phone_server = ps
    return f":{ps.port}"
