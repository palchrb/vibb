#!/usr/bin/env python3
"""Check the owner's vibb-server setup from inside the tailnet (AM-187).

    python3 server/check.py https://sync.example.com http://vibb-server:3680
    python3 server/check.py                  # the addresses from server/.env

  1. the sync address answers GET /api/box/v1/healthz with {"ok": true}
     over HTTPS, with a valid TLS certificate, and does not show the
     phone app;
  2. a request held as long as the server holds a box's long-poll
     (VIBB_WAIT_S from .env + 5 s, 55 s by default; GET hold?s=)
     comes back through every proxy - not a 502/504 or a reset;
  3. the phone app answers on its address (tailnet), in server mode;
  4. --public-ip-check: the phone port must NOT answer from the
     internet. That cannot be seen from in here, so the line to run from
     a phone on mobile data is printed.

Python stdlib only; no proxy from the environment is used. Exit 0 when
every check passed, 1 otherwise. --allow-http lets the sync address be
plain http (the tests, a server on localhost)."""

import argparse
import http.client
import json
import os
import socket
import ssl
import sys
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
BOX = "/api/box/v1/"
MODE_META = 'name="vibb-mode" content="server"'


class Report:
    def __init__(self):
        self.failed = 0

    def ok(self, msg):
        print(f"✓ {msg}", flush=True)

    def bad(self, msg, fix=None):
        self.failed += 1
        print(f"✗ {msg}", flush=True)
        if fix:
            print(f"    Fiks: {fix}", flush=True)

    def note(self, msg):
        print(f"  {msg}", flush=True)


def read_env(path):
    """KEY=VALUE lines of a docker compose .env file -> dict."""
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
                    v = v[1:-1]
                out[k.strip()] = v
    except OSError:
        pass
    return out


def connect(url, timeout):
    """-> (connection, peer certificate or None) for an http(s) URL."""
    u = urllib.parse.urlsplit(url)
    if u.scheme == "https":
        conn = http.client.HTTPSConnection(
            u.hostname, u.port or 443, timeout=timeout,
            context=ssl.create_default_context())
    else:
        conn = http.client.HTTPConnection(u.hostname, u.port or 80,
                                          timeout=timeout)
    conn.connect()
    cert = conn.sock.getpeercert() if u.scheme == "https" else None
    return conn, cert


def get(url, path, timeout):
    """-> (status, body bytes, peer certificate or None). Raises OSError
    (incl. ssl and http.client errors) on no answer."""
    conn, cert = connect(url, timeout)
    try:
        base = urllib.parse.urlsplit(url).path.rstrip("/")
        conn.request("GET", base + path, headers={"Accept": "*/*"})
        r = conn.getresponse()
        return r.status, r.read(), cert
    finally:
        conn.close()


def why(e, url, timeout):
    """A network error in plain Norwegian."""
    u = urllib.parse.urlsplit(url)
    where = f"{u.hostname}:{u.port or (443 if u.scheme == 'https' else 80)}"
    if isinstance(e, ssl.SSLCertVerificationError):
        return f"TLS-sertifikatet er ikke gyldig ({e.verify_message})"
    if isinstance(e, ssl.SSLError):
        return f"TLS-feil mot {where} ({e.reason or e})"
    if isinstance(e, socket.gaierror):
        return f"navnet {u.hostname} finnes ikke (DNS)"
    if isinstance(e, ConnectionRefusedError):
        return f"ingen svarer på {where} (tilkobling nektet)"
    if isinstance(e, (TimeoutError, socket.timeout)):
        return f"ingen svar fra {where} på {timeout:.0f} s"
    if isinstance(e, (http.client.RemoteDisconnected, ConnectionResetError,
                      BrokenPipeError, http.client.IncompleteRead)):
        return f"forbindelsen til {where} ble brutt uten svar"
    return f"{where}: {type(e).__name__}: {e}"


def is_json_ok(body):
    try:
        return json.loads(body).get("ok") is True
    except (ValueError, AttributeError):
        return False


# --- the checks -------------------------------------------------------------------
def check_sync(rep, url, timeout):
    """healthz, TLS, and that this address is not the phone app.
    -> True when the address answers at all (the hold check needs it)."""
    https = urllib.parse.urlsplit(url).scheme == "https"
    host = urllib.parse.urlsplit(url).hostname
    t0 = time.monotonic()
    try:
        st, body, cert = get(url, BOX + "healthz", timeout)
    except (OSError, http.client.HTTPException) as e:
        rep.bad(f"Synk-adressen svarer ikke: {why(e, url, timeout)}",
                _sync_fix(e, host))
        return False
    took = time.monotonic() - t0
    if st == 200 and is_json_ok(body):
        rep.ok(f"Synk-adressen svarer: healthz {{\"ok\": true}} "
               f"({took:.2f} s)")
    else:
        rep.bad(f"Synk-adressen svarer {st}, ikke healthz {{\"ok\": true}}",
                "proxyen må sende /api/box/v1/* videre til port 3681 "
                "(VIBB_SYNC_BIND) på serveren, og containeren må kjøre "
                "(docker compose ps)")
    if https and cert:
        left = (ssl.cert_time_to_seconds(cert["notAfter"]) - time.time()) / 86400
        if left < 14:
            rep.bad(f"TLS-sertifikatet for {host} går ut om {left:.0f} dager",
                    "Caddy fornyer 30 dager før; se Caddy-loggen "
                    "(journalctl -u caddy) for hvorfor fornyelsen feiler")
        else:
            rep.ok(f"TLS-sertifikatet for {host} er gyldig "
                   f"(går ut om {left:.0f} dager)")
    elif not https:
        rep.note("(http: ingen TLS å sjekke - bare for testing)")
    try:
        _st, body, _c = get(url, "/", timeout)
    except (OSError, http.client.HTTPException):
        return True
    if MODE_META.encode() in body:
        rep.bad("Synk-adressen viser telefon-appen: den er åpen mot internett",
                "proxyen skal peke på port 3681 (boks-API-et), aldri 3680")
    else:
        rep.ok("Synk-adressen viser ikke telefon-appen")
    return True


def _sync_fix(e, host):
    if isinstance(e, ssl.SSLCertVerificationError):
        return (f"proxyen (Caddy) må ha et sertifikat for {host}, og "
                "L4-kanten må sende TLS uendret videre til den")
    if isinstance(e, socket.gaierror):
        return f"sjekk DNS-oppføringen for {host}"
    return ("sjekk kjeden L4-kant -> Caddy -> serveren:3681, og at "
            "containeren kjører (docker compose ps)")


def check_hold(rep, url, secs):
    """A request held `secs` seconds, like the box's long-poll."""
    rep.note(f"Holder en forespørsel i {secs:.0f} s, som boksens "
             "long-poll ...")
    wait = secs + 30
    lim = f"{90 if secs <= 60 else int(secs) + 60}s"   # the proxy timeouts
    t0 = time.monotonic()
    try:
        st, body, _c = get(url, f"{BOX}hold?s={secs:g}", wait)
    except (TimeoutError, socket.timeout):
        rep.bad(f"Ingen svar etter {wait:.0f} s",
                "en proxy holder forbindelsen uten å svare; sjekk Caddy "
                f"(`flush_interval -1`, `read_timeout {lim}`) og L4-kanten")
        return
    except (OSError, http.client.HTTPException) as e:
        took = time.monotonic() - t0
        rep.bad(f"Den lange forespørselen ble brutt etter {took:.0f} s: "
                f"{why(e, url, wait)}",
                "som regel L4-kanten (OCI-noden) sin idle-timeout: sett den "
                f"over {lim}. Er den høy nok, se Caddy `read_timeout` og "
                f"`write_idle` ({lim}, server/README.md)")
        return
    took = time.monotonic() - t0
    if st in (502, 504):
        rep.bad(f"En proxy svarte {st} etter {took:.0f} s i stedet for å "
                "vente",
                f"øk Caddy `read_timeout` (og `write_timeout`) til {lim} i "
                "reverse_proxy-blokken, og `write_idle` i servers-blokken "
                "(server/README.md). Svarer den "
                f"fortsatt etter ~{took:.0f} s, er grensen der")
    elif st == 404:
        rep.bad("Serveren kjenner ikke /api/box/v1/hold (eldre versjon)",
                "oppdater serveren: docker compose up -d --build")
    elif st == 429:
        rep.bad("Serveren avviste testen (for mange på kort tid)",
                "prøv igjen om litt")
    elif st != 200 or not is_json_ok(body):
        rep.bad(f"Den lange forespørselen fikk {st} etter {took:.0f} s")
    elif took < secs - 2:
        rep.bad(f"Svaret kom etter {took:.0f} s, ikke {secs:.0f} s",
                "noe foran serveren svarer selv; proxyen skal sende "
                "/api/box/v1/* til port 3681")
    else:
        rep.ok(f"En forespørsel holdt i {took:.0f} s kom gjennom proxyene "
               "(like lenge som serveren holder boksens long-poll)")


def check_pwa(rep, url, timeout):
    host = urllib.parse.urlsplit(url).hostname
    try:
        st, body, _c = get(url, "/", timeout)
    except (OSError, http.client.HTTPException) as e:
        fix = ("er du på tailnet? Porten publiseres med VIBB_PWA_PUBLISH "
               "(tailnet-IP-en:3680) i .env, eller `tailscale serve` foran")
        if isinstance(e, ssl.SSLCertVerificationError):
            fix = "bruk navnet `tailscale serve` har sertifikat for"
        rep.bad(f"Telefon-appen svarer ikke: {why(e, url, timeout)}", fix)
        return
    if st == 403 and b"host not allowed" in body:
        rep.bad(f"Telefon-appen avviser navnet {host}",
                f"legg {host} til i VIBB_PWA_HOSTS i .env og start på nytt "
                "(docker compose up -d)")
    elif st == 200 and MODE_META.encode() in body:
        rep.ok(f"Telefon-appen svarer på {url} (servermodus)")
    elif st == 200:
        rep.bad(f"{url} svarer, men ikke med vibb-serverens app",
                "er det boksens egen side? Serverens app er på port 3680 "
                "(VIBB_PWA_URL)")
    else:
        rep.bad(f"Telefon-appen svarer {st}")


def public_ip_check(sync_url, pwa_url):
    sync_host = urllib.parse.urlsplit(sync_url).hostname or "<synk-navnet>"
    # the container's phone port (behind `tailscale serve` the URL has none)
    u = urllib.parse.urlsplit(pwa_url or "")
    port = u.port if u.scheme == "http" and u.port else 3680
    print("! Telefon-appen skal IKKE svare fra internett. Det kan ikke "
          "sjekkes herfra (vi er på tailnet).", flush=True)
    print("  Fra en mobil på mobildata (Wi-Fi og Tailscale av), f.eks. i "
          "Termux:", flush=True)
    print(f"    curl -m 10 -sS -o /dev/null -w '%{{http_code}}\\n' "
          f"http://{sync_host}:{port}/", flush=True)
    print("  Riktig: 000 og en feil (timeout, nektet). Galt: 200, 403 eller "
          "et annet tall - da er "
          f"port {port} åpen: fjern port-videresendingen og publiser den "
          "bare på tailnet-IP-en (VIBB_PWA_PUBLISH).", flush=True)
    print("  Peker synk-navnet på en L4-kant, kjør linja også mot hjemmets "
          "offentlige IP.", flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Sjekk vibb-serverens oppsett.")
    ap.add_argument("sync_url", nargs="?",
                    help="synk-adressen (VIBB_PUBLIC_URL), https://...")
    ap.add_argument("pwa_url", nargs="?",
                    help="telefon-appens adresse (VIBB_PWA_URL)")
    ap.add_argument("--env", default=os.path.join(HERE, ".env"),
                    help="docker compose .env (default: server/.env)")
    ap.add_argument("--hold", type=float, default=None,
                    help="sekunder den lange forespørselen holdes "
                         "(standard: VIBB_WAIT_S i .env + 5, ellers 55; "
                         "maks 300)")
    ap.add_argument("--timeout", type=float, default=10)
    ap.add_argument("--allow-http", action="store_true",
                    help="godta http:// for synk-adressen (tester)")
    ap.add_argument("--public-ip-check", action="store_true",
                    help="skriv ut sjekken av at app-porten er stengt mot "
                         "internett")
    a = ap.parse_args(argv)
    env = read_env(a.env)
    sync_url = (a.sync_url or env.get("VIBB_PUBLIC_URL") or "").rstrip("/")
    pwa_url = (a.pwa_url or env.get("VIBB_PWA_URL") or "").rstrip("/")
    if a.hold is None:
        try:
            a.hold = float(env.get("VIBB_WAIT_S") or 50) + 5
        except ValueError:
            a.hold = 55.0
    if not 0 < a.hold <= 300:
        ap.error("--hold må være mellom 0 og 300")
    rep = Report()
    print("vibb-server: sjekker oppsettet", flush=True)
    rep.note(f"synk-adresse: {sync_url or '(mangler)'}")
    rep.note(f"app-adresse:  {pwa_url or '(mangler)'}")

    scheme = urllib.parse.urlsplit(sync_url).scheme
    if not sync_url:
        rep.bad("Ingen synk-adresse",
                "gi den som første argument, eller sett VIBB_PUBLIC_URL i .env")
    elif scheme not in ("https", "http") or (scheme == "http"
                                             and not a.allow_http):
        rep.bad(f"Synk-adressen må være https:// ({sync_url})",
                "boksene snakker bare https med serveren; TLS er proxyens jobb")
    elif check_sync(rep, sync_url, a.timeout):
        check_hold(rep, sync_url, a.hold)

    if not pwa_url:
        rep.bad("Ingen app-adresse",
                "gi den som andre argument, eller sett VIBB_PWA_URL i .env")
    elif urllib.parse.urlsplit(pwa_url).scheme not in ("http", "https"):
        rep.bad(f"App-adressen må være http:// eller https:// ({pwa_url})")
    else:
        check_pwa(rep, pwa_url, a.timeout)

    if a.public_ip_check:
        public_ip_check(sync_url, pwa_url)
    else:
        rep.note("(--public-ip-check skriver ut sjekken av at app-porten er "
                 "stengt mot internett)")
    if rep.failed:
        print(f"{rep.failed} ting må fikses.", flush=True)
        return 1
    print("Alt ser bra ut.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
