#!/usr/bin/env python3
import asyncio
import hashlib
import hmac
import json
import os
import secrets
import socket
import time
from urllib.parse import parse_qs, urlsplit

# Paste your 64-character lowercase SHA-256 hex hash here ONLY if not using Codespaces Secrets.
# SELKIES_PASS_HASH or SELKIES_PASSWORD Codespaces Secrets override this automatically.
PASS_HASH = "PASTE_YOUR_SHA256_HASH_HERE"

UPSTREAM_HOST = os.environ.get("UPSTREAM_HOST", "selkies-proxy")
UPSTREAM_PORT = int(os.environ.get("UPSTREAM_PORT", "3000"))
LISTEN_PORT = int(os.environ.get("LISTEN_PORT", "3001"))

COOKIE_NAME = "sp_session"
SESSION_TTL = 12 * 60 * 60
MAX_FAILS = 5
GLOBAL_MAX_FAILS = 25
COOLDOWN_SEC = 15
MAX_HEAD_BYTES = 65536
MAX_BODY_BYTES = 4096


def _is_sha256_hex(val: str) -> bool:
    return len(val) == 64 and all(c in "0123456789abcdef" for c in val)


def _resolve_expected_hash():
    env_hash = os.environ.get("SELKIES_PASS_HASH", "").strip().lower()
    if _is_sha256_hex(env_hash):
        return env_hash
    env_pw = os.environ.pop("SELKIES_PASSWORD", "")
    if env_pw:
        return hashlib.sha256(env_pw.encode("utf-8")).hexdigest()
    local_hash = PASS_HASH.strip().lower()
    if _is_sha256_hex(local_hash):
        return local_hash
    return None


EXPECTED_HASH = _resolve_expected_hash()
_sessions: dict[str, float] = {}
_ip_state: dict[str, list[float]] = {}
_global_state = {"count": 0, "window_start": 0.0, "until": 0.0}

LOCK_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Selkies Proxy — Locked</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root {
    --bg: #070a12;
    --surface: rgba(15, 21, 35, 0.9);
    --border: rgba(148, 163, 184, 0.2);
    --text: #f1f5f9;
    --muted: #94a3b8;
    --accent: #00e5ff;
    --accent-2: #a855f7;
    --danger: #f87171;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    min-height: 100vh;
    font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
    background:
      radial-gradient(circle at 20% 15%, rgba(0, 229, 255, 0.14), transparent 40%),
      radial-gradient(circle at 80% 85%, rgba(168, 85, 247, 0.16), transparent 42%),
      var(--bg);
    color: var(--text);
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 20px;
  }
  .card {
    width: 100%;
    max-width: 380px;
    padding: 28px;
    border-radius: 18px;
    background: var(--surface);
    border: 1px solid var(--border);
    box-shadow: 0 24px 60px rgba(0, 0, 0, 0.6);
    display: flex;
    flex-direction: column;
    gap: 14px;
    text-align: center;
  }
  h1 {
    margin: 0;
    font-size: 22px;
    font-weight: 800;
    letter-spacing: -0.02em;
    background: linear-gradient(135deg, #fff 30%, var(--accent));
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
  }
  p {
    margin: 0;
    font-size: 13px;
    color: var(--muted);
    line-height: 1.5;
  }
  .input-wrap {
    position: relative;
    display: flex;
    align-items: center;
  }
  input {
    width: 100%;
    padding: 12px 58px 12px 14px;
    border-radius: 11px;
    border: 1px solid var(--border);
    background: rgba(7, 10, 18, 0.85);
    color: var(--text);
    font-size: 15px;
    outline: none;
  }
  input:focus {
    border-color: var(--accent);
    box-shadow: 0 0 0 3px rgba(0, 229, 255, 0.18);
  }
  .toggle {
    position: absolute;
    right: 8px;
    background: transparent;
    border: 0;
    color: var(--muted);
    font-size: 12px;
    cursor: pointer;
    padding: 6px;
  }
  .toggle:hover { color: var(--text); }
  .submit {
    width: 100%;
    padding: 12px;
    border: 0;
    border-radius: 11px;
    background: linear-gradient(135deg, var(--accent), var(--accent-2));
    color: #060911;
    font-weight: 700;
    font-size: 14.5px;
    cursor: pointer;
  }
  .submit:hover:not(:disabled) { filter: brightness(1.08); }
  .submit:disabled { opacity: 0.5; cursor: not-allowed; }
  .msg {
    min-height: 18px;
    font-size: 12.5px;
    color: var(--danger);
  }
  .hint {
    font-size: 11.5px;
    color: var(--muted);
  }
  code {
    color: var(--accent);
    background: rgba(255, 255, 255, 0.06);
    padding: 1px 5px;
    border-radius: 4px;
  }
</style>
</head>
<body>
  <form class="card" id="lockForm" method="POST" action="/__sp_auth" autocomplete="off">
    <h1>Selkies Proxy Locked</h1>
    <p>Enter your passcode to launch your session.</p>
    <div class="input-wrap">
      <input id="pw" name="passcode" type="password" placeholder="Passcode" autofocus required>
      <button class="toggle" id="vis" type="button">Show</button>
    </div>
    <button class="submit" id="btn" type="submit">Unlock</button>
    <div class="msg" id="msg"></div>
    <div class="hint">Visit <code>/__sp_lock</code> anytime to lock again.</div>
  </form>
<script>
const form = document.getElementById("lockForm");
const pw = document.getElementById("pw");
const btn = document.getElementById("btn");
const msg = document.getElementById("msg");
const vis = document.getElementById("vis");

if (window.location.search.includes("err=1")) {
  msg.textContent = "Wrong passcode.";
}
vis.onclick = () => {
  const show = pw.type === "password";
  pw.type = show ? "text" : "password";
  vis.textContent = show ? "Hide" : "Show";
  pw.focus();
};

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  btn.disabled = true;
  msg.textContent = "";
  try {
    const res = await fetch("/__sp_auth", {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "Accept": "application/json"
      },
      body: JSON.stringify({ passcode: pw.value })
    });
    const data = await res.json().catch(() => ({}));
    if (res.ok && data.ok) {
      window.location.replace("/");
      return;
    }
    msg.textContent = data.error || "Wrong passcode.";
    pw.value = "";
    pw.focus();
  } catch {
    msg.textContent = "Connection error. Try again.";
  } finally {
    btn.disabled = false;
  }
});
</script>
</body>
</html>
""".encode("utf-8")


def _set_nodelay(writer: asyncio.StreamWriter) -> None:
    sock = writer.get_extra_info("socket")
    if sock is not None:
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass


def _parse_cookie(cookie_header: str) -> str:
    for part in cookie_header.split(";"):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        if k.strip() == COOKIE_NAME:
            return v.strip()
    return ""


def _valid_session(cookie_header: str) -> bool:
    tok = _parse_cookie(cookie_header)
    if not tok:
        return False
    now = time.time()
    exp = _sessions.get(tok)
    if exp is None or exp <= now:
        _sessions.pop(tok, None)
        return False
    return True


def _prune_sessions(now: float) -> None:
    if len(_sessions) > 1000:
        expired = [k for k, exp in _sessions.items() if exp <= now]
        for k in expired:
            _sessions.pop(k, None)


def _remaining_lockout(key: str, now: float) -> int:
    if now < _global_state["until"]:
        return int(_global_state["until"] - now) + 1
    rec = _ip_state.get(key)
    if rec and now < rec[1]:
        return int(rec[1] - now) + 1
    return 0


def _record_fail(key: str, now: float) -> tuple[int, bool]:
    if len(_ip_state) > 500:
        stale = [k for k, r in _ip_state.items() if now >= r[1] and r[0] == 0]
        for k in stale:
            _ip_state.pop(k, None)

    if now - _global_state["window_start"] > 60:
        _global_state["window_start"] = now
        _global_state["count"] = 0
    _global_state["count"] += 1
    if _global_state["count"] >= GLOBAL_MAX_FAILS:
        _global_state["until"] = now + COOLDOWN_SEC
        _global_state["count"] = 0

    rec = _ip_state.get(key)
    if not rec:
        rec = [0, 0.0]
        _ip_state[key] = rec
    rec[0] += 1
    if rec[0] >= MAX_FAILS:
        rec[0] = 0
        rec[1] = now + COOLDOWN_SEC
        return 0, True
    return MAX_FAILS - int(rec[0]), False


def _client_key(headers: dict[str, str], writer: asyncio.StreamWriter) -> str:
    xff = headers.get("x-forwarded-for", "")
    if xff:
        return xff.split(",")[-1].strip() or "unknown"
    peer = writer.get_extra_info("peername")
    return peer[0] if peer else "unknown"


def _cookie_attr(headers: dict[str, str]) -> str:
    proto = headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return "; Secure" if proto == "https" else ""


async def _read_head(reader: asyncio.StreamReader):
    buf = bytearray()
    while True:
        idx = buf.find(b"\r\n\r\n")
        if idx != -1:
            return bytes(buf[:idx]), bytes(buf[idx + 4:])
        if len(buf) >= MAX_HEAD_BYTES:
            return None, b""
        chunk = await asyncio.wait_for(reader.read(4096), timeout=15)
        if not chunk:
            return None, b""
        buf.extend(chunk)


async def _read_body(reader: asyncio.StreamReader, leftover: bytes, length: int) -> bytes:
    if len(leftover) >= length:
        return leftover[:length]
    rest = await asyncio.wait_for(reader.readexactly(length - len(leftover)), timeout=10)
    return leftover + rest


async def _send_response(
    writer: asyncio.StreamWriter,
    status: int,
    reason: str,
    body: bytes = b"",
    content_type: str = "text/plain; charset=utf-8",
    extra_headers: list[tuple[str, str]] | None = None,
) -> None:
    lines = [
        f"HTTP/1.1 {status} {reason}",
        f"Content-Type: {content_type}",
        f"Content-Length: {len(body)}",
        "Cache-Control: no-store",
        "X-Content-Type-Options: nosniff",
        "Connection: close",
    ]
    if extra_headers:
        for k, v in extra_headers:
            lines.append(f"{k}: {v}")
    raw = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body
    writer.write(raw)
    await writer.drain()


async def _upstream_ready() -> bool:
    u_writer = None
    try:
        u_reader, u_writer = await asyncio.wait_for(
            asyncio.open_connection(UPSTREAM_HOST, UPSTREAM_PORT), timeout=2
        )
        u_writer.write(b"GET / HTTP/1.0\r\nHost: localhost\r\n\r\n")
        await u_writer.drain()
        first = await asyncio.wait_for(u_reader.read(64), timeout=2)
        return first.startswith(b"HTTP/")
    except Exception:
        return False
    finally:
        if u_writer is not None:
            try:
                u_writer.close()
                await u_writer.wait_closed()
            except Exception:
                pass


async def _pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
    try:
        while True:
            data = await src.read(65536)
            if not data:
                break
            dst.write(data)
            await dst.drain()
    except (ConnectionError, asyncio.CancelledError, OSError):
        pass


def _parse_headers(raw_lines: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    cookies: list[str] = []
    conns: list[str] = []
    for line in raw_lines:
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        lk = k.strip().lower()
        sv = v.strip()
        if lk == "cookie":
            cookies.append(sv)
        elif lk == "connection":
            conns.append(sv)
        else:
            out[lk] = sv
    if cookies:
        out["cookie"] = "; ".join(cookies)
    if conns:
        out["connection"] = ", ".join(conns)
    return out


async def _handle_auth(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    headers: dict[str, str],
    leftover: bytes,
) -> None:
    wants_json = "application/json" in headers.get("accept", "").lower()

    if EXPECTED_HASH is None:
        msg = "Setup required: set SELKIES_PASSWORD secret (or add your SHA-256 hash to .devcontainer/gate.py)."
        if wants_json:
            await _send_response(writer, 503, "Service Unavailable", json.dumps({"ok": False, "error": msg}).encode(), "application/json")
        else:
            await _send_response(writer, 503, "Service Unavailable", msg.encode())
        return

    now = time.time()
    key = _client_key(headers, writer)
    wait = _remaining_lockout(key, now)
    if wait > 0:
        msg = f"Too many attempts. Try again in {wait}s."
        if wants_json:
            await _send_response(writer, 429, "Too Many Requests", json.dumps({"ok": False, "error": msg}).encode(), "application/json")
        else:
            await _send_response(writer, 429, "Too Many Requests", msg.encode())
        return

    try:
        cl = int(headers.get("content-length", "0"))
    except ValueError:
        await _send_response(writer, 400, "Bad Request", b"Invalid Content-Length")
        return
    if cl < 0 or cl > MAX_BODY_BYTES:
        await _send_response(writer, 413, "Payload Too Large", b"Request body too large")
        return

    try:
        body = await _read_body(reader, leftover, cl)
    except Exception:
        await _send_response(writer, 400, "Bad Request", b"Incomplete body")
        return

    ctype = headers.get("content-type", "").lower()
    passcode = ""
    if "application/json" in ctype:
        try:
            payload = json.loads(body.decode("utf-8"))
            if isinstance(payload, dict) and isinstance(payload.get("passcode"), str):
                passcode = payload["passcode"]
        except Exception:
            await _send_response(writer, 400, "Bad Request", json.dumps({"ok": False, "error": "Invalid JSON."}).encode(), "application/json")
            return
    else:
        parsed = parse_qs(body.decode("utf-8", errors="ignore"), keep_blank_values=True)
        vals = parsed.get("passcode")
        if vals:
            passcode = vals[0]

    if not passcode:
        msg = "Enter your passcode first."
        if wants_json:
            await _send_response(writer, 400, "Bad Request", json.dumps({"ok": False, "error": msg}).encode(), "application/json")
        else:
            await _send_response(writer, 303, "See Other", extra_headers=[("Location", "/?err=1")])
        return

    entered_hash = hashlib.sha256(passcode.encode("utf-8")).hexdigest()
    if hmac.compare_digest(entered_hash, EXPECTED_HASH):
        _ip_state.pop(key, None)
        _prune_sessions(now)
        tok = secrets.token_urlsafe(32)
        _sessions[tok] = now + SESSION_TTL
        cookie = f"{COOKIE_NAME}={tok}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL}{_cookie_attr(headers)}"
        if wants_json:
            await _send_response(writer, 200, "OK", b'{"ok":true}', "application/json", [("Set-Cookie", cookie)])
        else:
            await _send_response(writer, 303, "See Other", extra_headers=[("Set-Cookie", cookie), ("Location", "/")])
        return

    await asyncio.sleep(0.25)
    left, locked = _record_fail(key, time.time())
    if locked:
        msg = f"Too many attempts. Try again in {COOLDOWN_SEC}s."
    else:
        msg = f"Wrong passcode ({left} left before cooldown)."
    if wants_json:
        await _send_response(writer, 401, "Unauthorized", json.dumps({"ok": False, "error": msg}).encode(), "application/json")
    else:
        await _send_response(writer, 303, "See Other", extra_headers=[("Location", "/?err=1")])


async def _proxy_request(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    head: bytes,
    raw_lines: list[str],
    headers: dict[str, str],
    leftover: bytes,
) -> None:
    conn_tokens = {t.strip().lower() for t in headers.get("connection", "").split(",")}
    is_upgrade = "upgrade" in conn_tokens and bool(headers.get("upgrade", "").strip())

    u_writer = None
    try:
        u_reader, u_writer = await asyncio.wait_for(
            asyncio.open_connection(UPSTREAM_HOST, UPSTREAM_PORT), timeout=10
        )
        _set_nodelay(writer)
        _set_nodelay(u_writer)

        if is_upgrade:
            u_writer.write(head + b"\r\n\r\n" + leftover)
        else:
            filtered = [raw_lines[0]]
            for line in raw_lines[1:]:
                lk = line.split(":", 1)[0].strip().lower()
                if lk in ("connection", "keep-alive"):
                    continue
                filtered.append(line)
            filtered.append("Connection: close")
            u_writer.write(("\r\n".join(filtered) + "\r\n\r\n").encode("latin-1") + leftover)
        await u_writer.drain()

        t_c2u = asyncio.create_task(_pipe(reader, u_writer))
        t_u2c = asyncio.create_task(_pipe(u_reader, writer))

        done, pending = await asyncio.wait({t_c2u, t_u2c}, return_when=asyncio.FIRST_COMPLETED)
        if is_upgrade or t_u2c in done:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        else:
            if u_writer.can_write_eof():
                try:
                    u_writer.write_eof()
                except OSError:
                    pass
            await t_u2c
    except Exception:
        try:
            await _send_response(writer, 502, "Bad Gateway", b"Selkies Proxy is still starting up. Refresh in a moment.")
        except Exception:
            pass
    finally:
        if u_writer is not None:
            try:
                u_writer.close()
                await u_writer.wait_closed()
            except Exception:
                pass


async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    _set_nodelay(writer)
    try:
        head, leftover = await _read_head(reader)
        if head is None:
            return
        raw_lines = head.decode("latin-1").split("\r\n")
        parts = raw_lines[0].split(" ", 2)
        if len(parts) != 3:
            await _send_response(writer, 400, "Bad Request", b"Malformed request")
            return
        method, target, _ = parts
        path = urlsplit(target).path
        headers = _parse_headers(raw_lines[1:])

        if path == "/__sp_health":
            await _send_response(writer, 200, "OK", b"ok")
            return
        if path == "/__sp_ready":
            if await _upstream_ready():
                await _send_response(writer, 200, "OK", b"ready")
            else:
                await _send_response(writer, 503, "Service Unavailable", b"booting")
            return
        if path == "/__sp_lock":
            tok = _parse_cookie(headers.get("cookie", ""))
            if tok:
                _sessions.pop(tok, None)
            clear = f"{COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0{_cookie_attr(headers)}"
            await _send_response(writer, 303, "See Other", extra_headers=[("Set-Cookie", clear), ("Location", "/")])
            return
        if path == "/__sp_auth" and method.upper() == "POST":
            await _handle_auth(reader, writer, headers, leftover)
            return

        if not _valid_session(headers.get("cookie", "")):
            accept = headers.get("accept", "").lower()
            is_ws = "upgrade" in headers.get("connection", "").lower()
            if method.upper() == "GET" and not is_ws and path != "/favicon.ico" and ("text/html" in accept or path == "/"):
                await _send_response(
                    writer,
                    200,
                    "OK",
                    LOCK_HTML,
                    "text/html; charset=utf-8",
                    [
                        ("X-Frame-Options", "DENY"),
                        ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'"),
                    ],
                )
            elif path == "/favicon.ico":
                await _send_response(writer, 204, "No Content")
            else:
                await _send_response(writer, 401, "Unauthorized", b"Locked. Open / and enter your passcode.")
            return

        await _proxy_request(reader, writer, head, raw_lines, headers, leftover)
    except Exception:
        pass
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass


async def main() -> None:
    if EXPECTED_HASH is None:
        print("WARNING: No passcode hash configured — gate will stay locked until PASS_HASH or SELKIES_PASSWORD is set.", flush=True)
    else:
        print("Selkies Proxy lock gate active on port", LISTEN_PORT, flush=True)
    server = await asyncio.start_server(handle_client, "0.0.0.0", LISTEN_PORT, reuse_address=True, backlog=128)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
