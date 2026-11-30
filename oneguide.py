"""OneGuide: one XMLTV guide from Gracenote (or TVTV.us) and an HDHomeRun tuner.

Replaces zap2xml + HDHomeRunEPG_To_XmlTv + remove_url. Channels come from the
tuner's lineup. Each one gets its Gracenote listings when Gracenote carries the
same station, and the tuner's guide fills whatever Gracenote leaves out. Without
a Gracenote account, TVTV.us gives the same stations' listings for a ZIP code,
with no descriptions or images.
"""

import argparse
import gzip
import html
import http.cookiejar
import json
import os
import re
import socket
import ssl
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

VERSION = "1.3"
GRACENOTE = "https://tvlistings.gracenote.com/"
# Gracenote's listings answer only for affiliate IDs it knows, and it retires them now and then
# (zap2xml's broke that way). Tried in order until one works; --affiliate puts another first.
AFFILIATES = ["tribnyc2dl", "orbebb", "cha"]
# TVTV.us shows Gracenote's listings with no login. Its pages load them as htmx partials,
# which answer only requests that say they come from htmx.
TVTV = "https://tvtv.us/"
TVTV_DAYS_MAX = 8
# tmsimg.com, the host zap2xml uses, fails certificate checks (zap2xml turns
# them off). Kodi checks them, so it can't show those images. zpmc serves the
# same files with a valid certificate.
ASSETS = "https://zpmc.tmsimg.com/assets/"


def tls_context():
    """Certificates trusted for https: Windows' own list plus Mozilla's (certifi, bundled).
    A fresh Windows install fetches root certificates only when something asks Windows for
    one, and browsers never do, so a new PC can lack Gracenote's (Amazon Root CA 1) even
    though its browser opens the site fine."""
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(certifi.where())
    except (ImportError, OSError, ssl.SSLError):
        pass
    # What Python sets up when it makes the context itself. TVTV.us's Cloudflare front refuses
    # (403) a TLS hello without these, so a hand-made context has to match.
    ctx.set_alpn_protocols(["http/1.1"])
    if ctx.post_handshake_auth is not None:
        ctx.post_handshake_auth = True
    return ctx


TLS = tls_context()
# urlopen() everywhere (images and the rest) uses the same certificates.
urllib.request.install_opener(urllib.request.build_opener(urllib.request.HTTPSHandler(context=TLS)))

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36")
GRID_HOURS = 3
DETAILS_MAX_AGE = 7 * 86400
PLACEHOLDERS = re.compile(r"^(Channel No Longer Available|To Be Announced|TBA)$", re.I)

quiet = False


def log(*args):
    if not quiet:
        print(*args, flush=True)


# ---------------------------------------------------------------- http

class Http:
    def __init__(self, retries, pause):
        self.retries = retries
        self.pause = pause
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
            urllib.request.HTTPSHandler(context=TLS))
        self.requests = 0
        self.bytes = 0
        self.last_error = ""

    def fetch(self, url, data=None, headers=None, ok_missing=False):
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        hdrs = {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"}
        hdrs.update(headers or {})
        for attempt in range(1, self.retries + 1):
            try:
                if self.pause:
                    time.sleep(self.pause)
                self.requests += 1
                with self.opener.open(urllib.request.Request(url, body, hdrs), timeout=60) as r:
                    raw = r.read()
                    if r.headers.get("Content-Encoding") == "gzip":
                        raw = gzip.decompress(raw)
                    self.bytes += len(raw)
                    return raw.decode("utf-8")
            except urllib.error.HTTPError as e:
                if ok_missing and e.code in (400, 404):
                    return None
                if e.code == 429:
                    # Too many requests: wait as long as the server asks, or a while.
                    wait = int(e.headers.get("Retry-After") or 0) or 30 * attempt
                    log(f"  server busy, waiting {wait} s")
                    time.sleep(wait)
                    continue
                err = f"HTTP {e.code}"
            except (urllib.error.URLError, socket.timeout, ConnectionError) as e:
                err = str(getattr(e, "reason", e))
            self.last_error = err
            log(f"  attempt {attempt} failed: {err}")
            time.sleep(2 + attempt)
        return None

    def json(self, url, **kw):
        text = self.fetch(url, **kw)
        return json.loads(text) if text else None


def read_gz(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return f.read()


def write_gz(path, text):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


# ---------------------------------------------------------------- tuner

def broadcast_discover():
    """HDHomeRun discovery on UDP 65001: ask for any tuner, any ID, and return the base URL of
    every one that answers. GT Media tuners answer too, with their own port (the X1 app can't use
    port 80), so the base URL comes from the reply (tag 0x2A) when it has one."""
    payload = bytes([0x01, 4, 0, 0, 0, 1, 0x02, 4, 0xFF, 0xFF, 0xFF, 0xFF])
    packet = struct.pack(">HH", 2, len(payload)) + payload
    packet += struct.pack("<I", zlib.crc32(packet) & 0xFFFFFFFF)
    # A plain broadcast leaves on one adapter only, often a VPN or WSL one, so
    # send it from every local address.
    try:
        local = sorted({a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)})
    except OSError:
        local = []
    found = []
    for _ in range(2):
        for addr in local or ["0.0.0.0"]:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.settimeout(0.5)
                try:
                    sock.bind((addr, 0))
                    sock.sendto(packet, ("255.255.255.255", 65001))
                except OSError:
                    continue
                while True:
                    try:
                        data, (ip, _) = sock.recvfrom(2048)
                    except OSError:
                        break
                    if len(data) < 8 or struct.unpack(">H", data[:2])[0] != 3:
                        continue
                    base = "http://" + ip
                    end = min(len(data) - 4, 4 + struct.unpack(">H", data[2:4])[0])
                    at = 4
                    while at + 2 <= end:
                        tag, length, value = data[at], data[at + 1], at + 2
                        if length & 0x80:
                            if at + 3 > end:
                                break
                            length = (length & 0x7F) | (data[at + 2] << 7)
                            value += 1
                        if value + length > end:
                            break
                        if tag == 0x2A and length > 7:
                            base = data[value:value + length].decode("ascii", "replace").rstrip("/")
                        at = value + length
                    if base not in found:
                        found.append(base)
    return found


def fetch_device(net, base):
    """The tuner's discover.json, or None. One quiet try: this asks whether a tuner is there at all
    (a GT Media tuner on the X1 refuses port 80, for one), so failing isn't an error."""
    try:
        req = urllib.request.Request(base + "/discover.json", headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=5) as r:
            disc = json.loads(r.read().decode("utf-8"))
        net.requests += 1
    except (OSError, ValueError):
        return None
    if not isinstance(disc, dict) or not disc.get("DeviceID"):
        return None
    return {"base": disc.get("BaseURL", base).rstrip("/"), "id": disc["DeviceID"],
            "model": disc.get("ModelNumber", ""), "name": disc.get("FriendlyName", ""),
            "auth": disc.get("DeviceAuth", ""), "lineup": disc.get("LineupURL", ""),
            # GT Media Tuner bridging an ADTH box says which box (not in a real HDHomeRun)
            "adth": disc.get("AdthBox", "")}


def is_gtmedia(tuner):
    """GT Media Tuner (the HDTV Mate stick's service, or the X1 app). Not a SiliconDust device:
    it has no SiliconDust guide, and it receives ATSC 3.0 only."""
    return tuner["model"].startswith("GTMEDIA")


def find_adth_boxes(skip=()):
    """ADTH ATSC 3.0 boxes with their Network Tuner Function on. They don't answer HDHomeRun
    discovery, so try port 5531 on every address of the home network (the /24 this computer
    reaches the internet through; virtual adapters for VMs, WSL or VPNs only slow it down).
    Returns [(address, channel count)]."""
    import ipaddress
    try:
        # Which local address the internet route uses (a UDP "connect" sends nothing).
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
            u.connect(("8.8.8.8", 53))
            me = u.getsockname()[0]
    except OSError:
        return []
    if not ipaddress.ip_address(me).is_private:
        return []
    net = ipaddress.ip_network(me + "/24", strict=False)
    hosts = [str(h) for h in net.hosts() if str(h) != me and str(h) not in skip]

    def probe(host):
        try:
            with socket.create_connection((host, 5531), 1.5):
                pass
        except OSError:
            return None
        try:
            with urllib.request.urlopen(f"http://{host}:5531/tolka/api/tv-anywhere/v2/service", timeout=5) as r:
                services = json.loads(r.read().decode("utf-8", "replace"))
            return (host, len(services)) if isinstance(services, list) else None
        except (OSError, ValueError):
            return None

    with ThreadPoolExecutor(max_workers=254) as pool:
        return [r for r in pool.map(probe, hosts) if r]


def find_tuners(net, addresses):
    """Every tuner: the given addresses (an address with no port tries 80, then GT Media Tuner's
    5004), and whatever answers discovery. HDHomeRuns come first."""
    tuners, seen = [], set()

    def add(t):
        if t and t["id"] not in seen:
            seen.add(t["id"])
            tuners.append(t)

    for a in addresses:
        a = a if a.startswith("http") else "http://" + a
        t = fetch_device(net, a)
        if not t and ":" not in a.split("//", 1)[1]:
            t = fetch_device(net, a + ":5004")
        if not t:
            log(f"No tuner answered at {a}")
        add(t)
    if not addresses:
        for base in broadcast_discover():
            add(fetch_device(net, base))
        # SiliconDust's cloud list is the fallback for networks where broadcasts don't reach the tuner.
        if not any(not is_gtmedia(t) for t in tuners):
            for dev in net.json("https://api.hdhomerun.com/discover", ok_missing=True) or []:
                if dev.get("DeviceID") and dev.get("LocalIP") and dev["DeviceID"] not in seen:
                    add(fetch_device(net, "http://" + dev["LocalIP"]))
    tuners.sort(key=is_gtmedia)
    return tuners


def station_id(url):
    m = re.search(r"/US(\d+)\.", url or "")
    return m.group(1) if m else None


def number_key(num):
    return [int(p) if p.isdigit() else 0 for p in re.split(r"[.\-]", num)]


def read_tuner(net, tuner, days, channels=None):
    """Adds the tuner's channels (and, for an HDHomeRun, its guide) to channels. A channel number
    another tuner already listed keeps that tuner's entry."""
    channels = {} if channels is None else channels
    base = tuner["base"]
    lineup = net.json(tuner["lineup"] or base + "/lineup.json") or []
    added = 0
    for item in lineup:
        num = item.get("GuideNumber")
        if num and num not in channels:
            channels[num] = {"number": num, "name": item.get("GuideName", ""),
                             "icon": None, "station": None, "events": [], "aliases": [],
                             "url": item.get("URL"), "drm": bool(item.get("DRM")), "base": base,
                             "atsc3": (item.get("AudioCodec") == "AC4" or item.get("VideoCodec") == "HEVC"
                                       or bool(item.get("ATSC3")))}
            added += 1

    log(f"Tuner {tuner['model']} at {base}: {len(lineup)} channels ({added} new)")
    auth = "" if is_gtmedia(tuner) else tuner["auth"]
    if not auth:
        if not is_gtmedia(tuner):
            log("  the tuner gave no DeviceAuth, so there is no tuner guide")
        return channels

    start = int(time.time())
    seen = set()
    for day in range(days):
        url = ("https://api.hdhomerun.com/api/guide.php?DeviceAuth="
               + urllib.parse.quote(auth, safe="") + f"&Start={start + day * 86400}&Duration=24")
        data = net.json(url, ok_missing=True)
        if not data:
            break
        count = 0
        for ch in data:
            num = ch.get("GuideNumber")
            c = channels.get(num)
            if c is None:
                continue
            if ch.get("ImageURL"):
                c["icon"] = ch["ImageURL"]
                c["station"] = station_id(ch["ImageURL"])
            for g in ch.get("Guide", []):
                key = (num, g.get("StartTime"))
                if key in seen or not g.get("Title") or g.get("EndTime", 0) <= g.get("StartTime", 0):
                    continue
                seen.add(key)
                c["events"].append(tuner_event(g))
                count += 1
        log(f"  tuner guide day {day + 1}: {count} programs")
    return channels


def tuner_event(g):
    e = {"start": g["StartTime"], "stop": g["EndTime"], "title": g["Title"],
         "subtitle": g.get("EpisodeTitle"), "desc": g.get("Synopsis"),
         "icon": g.get("ImageURL"), "categories": list(g.get("Filter", [])),
         "new": bool(g.get("First")), "live": False, "source": "tuner"}
    m = re.match(r"S(\d+)E(\d+)", g.get("EpisodeNumber", ""))
    if m:
        e["season"], e["episode"] = int(m.group(1)), int(m.group(2))
    if g.get("OriginalAirdate"):
        e["aired"] = g["OriginalAirdate"]
        if g["OriginalAirdate"] + 48 * 3600 > g["StartTime"]:
            e["new"] = True
    return e


# ---------------------------------------------------------------- signal

SIGNAL_FILE = "signal.json"
SIGNAL_HISTORY = 14      # probes remembered per station
SIGNAL_MIN_SYMBOLS = 90  # symbol quality below this means a broken-up picture


def major(num):
    return num.split(".")[0].split("-")[0]


def probe(c):
    """Tune one channel for a few seconds and read the tuner's status.
    None means it couldn't be tested (every tuner busy, or DRM)."""
    url = c["url"] + ("&" if "?" in c["url"] else "?") + "duration=10"
    got, status, t0 = 0, {}, time.time()
    try:
        r = urllib.request.urlopen(url, timeout=6)
    except urllib.error.HTTPError as e:
        if e.code == 503:
            return None
        return {"lock": False}
    except OSError:
        return {"lock": False}
    try:
        with r:
            while time.time() - t0 < 3:
                b = r.read(65536)
                if not b:
                    break
                got += len(b)
            if got:
                with urllib.request.urlopen(c["base"] + "/status.json", timeout=5) as s:
                    for t in json.load(s):
                        if t.get("VctNumber") == c["number"]:
                            status = t
    except (OSError, ValueError):
        pass
    if not got:
        return {"lock": False}
    return {"lock": True, "strength": status.get("SignalStrengthPercent", 0),
            "quality": status.get("SignalQualityPercent", 0),
            "symbols": status.get("SymbolQualityPercent", 0)}


def check_signal(channels, cache, min_quality, min_good, test_atsc3):
    """Tune each station once, remember the results, and return the channel
    numbers to leave out: stations that came in well in fewer than min_good
    percent of the remembered probes. ATSC 3.0 stations are kept untested
    unless test_atsc3 is set."""
    path = os.path.join(cache, SIGNAL_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            history = json.load(f)
    except (OSError, ValueError):
        history = {}

    stations = {}
    for c in sorted(channels.values(), key=lambda c: number_key(c["number"])):
        stations.setdefault(major(c["number"]), []).append(c)

    def good(p):
        return (p.get("lock") and p.get("symbols", 0) >= SIGNAL_MIN_SYMBOLS
                and p.get("quality", 0) >= min_quality)

    log(f"Signal check: {len(stations)} stations")
    drop = set()
    now = int(time.time())
    for m, cs in stations.items():
        if all(c["atsc3"] for c in cs) and not test_atsc3:
            log(f"  {m:>4} {cs[0]['name']:<10} ATSC 3.0, kept without testing")
            continue
        test = next((c for c in cs if not c["drm"] and c["url"]), None)
        if not test:
            log(f"  {m:>4} {cs[0]['name']:<10} can't be tested (DRM), kept")
            continue
        p = probe(test)
        if p is None:
            note = "no free tuner, "
        else:
            p["time"] = now
            history[m] = (history.get(m, []) + [p])[-SIGNAL_HISTORY:]
            note = (f"strength {p['strength']:>3} quality {p['quality']:>3} symbols {p['symbols']:>3}, "
                    if p["lock"] else "no signal, ")
        past = history.get(m, [])
        n_good = sum(1 for q in past if good(q))
        keep = not past or n_good * 100 >= min_good * len(past)
        if not keep:
            drop.update(c["number"] for c in cs)
        log(f"  {m:>4} {test['name']:<10} {note}good {n_good}/{len(past)}, "
            + ("kept" if keep else f"left out ({len(cs)} channels)"))

    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(history, f, indent=1)
    os.replace(tmp, path)
    return drop


# ---------------------------------------------------------------- gracenote

class Gracenote:
    def __init__(self, net, user, password, cache, affiliates=None):
        self.net = net
        self.cache = cache
        self.affiliates = list(affiliates or AFFILIATES)
        self.aid = self.affiliates[0]
        r = net.json(GRACENOTE + "api/user/login",
                     data={"emailid": user, "password": password,
                           "usertype": "0", "facebookuser": "false"})
        if not r or not r.get("token"):
            # Gracenote answers a wrong email or password with 401; anything else means
            # this computer couldn't get through to it (no internet, DNS, a firewall).
            if r is None and net.last_error not in ("", "HTTP 401"):
                sys.exit(f"Couldn't reach Gracenote ({net.last_error}). Check this computer's "
                         "internet connection and try again.")
            sys.exit("Gracenote login failed. Check the user name and password.")
        self.token = r["token"]
        pref = ",".join(f for f, k in (("m", "isMusic"), ("p", "isPPV"), ("h", "isHD")) if r.get(k))
        self.pref = pref or "-"
        props = r.get("properties", {})
        self.postal = props.get("2002", "")
        self.country = props.get("2003", "USA")
        self.headend, _, self.device = props.get("2004", "").partition(":")
        self.device = self.device or "-"
        favs = net.json(GRACENOTE + "api/user/favorites", data={"token": self.token},
                        headers={"X-Requested-With": "XMLHttpRequest"})
        self.favorites = set((favs or {}).get("channels") or [])
        log(f"Gracenote: logged in, {len(self.favorites)} favorite channels")

    def params(self):
        return {"token": self.token, "postalCode": self.postal, "countryCode": self.country,
                "headendId": self.headend, "device": self.device, "aid": self.aid}

    def grid_block(self, t):
        """One block of the listings grid. The first block also finds a working affiliate ID:
        Gracenote refuses one it has retired (an HTTP 4xx), so the next in the list is tried."""
        while True:
            q = {"time": t, "timespan": GRID_HOURS, "pref": self.pref,
                 "lineupId": f"{self.country}-{self.headend}-DEFAULT", "postalCode": self.postal,
                 "country": self.country, "headendId": self.headend, "device": self.device,
                 "aid": self.aid, "token": self.token, "TMSID": "",
                 "AffiliateID": self.aid, "FromPage": "TV Grid", "ActivityID": "1",
                 "OVDID": "", "isOverride": "true"}
            self.net.last_error = ""
            text = self.net.fetch(GRACENOTE + "api/grid?" + urllib.parse.urlencode(q))
            refused = not text and self.net.last_error.startswith("HTTP 4")
            if not refused or getattr(self, "aid_checked", False):
                if text:
                    self.aid_checked = True
                return text
            nxt = self.affiliates.index(self.aid) + 1
            if nxt >= len(self.affiliates):
                log(f"Gracenote refused every affiliate ID ({', '.join(self.affiliates)}). "
                    "Find a working one (a tvlistings.gracenote.com/grid-affiliates.html?aid=... page "
                    "that opens) and pass it with --affiliate.")
                self.aid_checked = True
                return text
            log(f"Gracenote refused affiliate ID {self.aid} ({self.net.last_error}); trying {self.affiliates[nxt]}")
            self.aid = self.affiliates[nxt]

    def grid(self, days, use_favorites):
        now = datetime.now().astimezone()
        block = now.replace(hour=now.hour // GRID_HOURS * GRID_HOURS, minute=0, second=0, microsecond=0)
        t = int(block.timestamp())
        stations = {}
        for n in range(days * 24 // GRID_HOURS):
            path = os.path.join(self.cache, f"grid-{t}.json.gz")
            text = self.grid_block(t)
            if text:
                write_gz(path, text)
            elif os.path.exists(path):
                log("  using the last copy of this block")
                text = read_gz(path)
            if not text:
                log(f"  Gracenote has nothing from {datetime.fromtimestamp(t)}, stopping there")
                break
            self.parse_grid(json.loads(text), stations, use_favorites)
            log(f"  Gracenote block {n + 1}/{days * 24 // GRID_HOURS}")
            t += GRID_HOURS * 3600
        return stations

    def parse_grid(self, data, stations, use_favorites):
        for ch in data.get("channels", []):
            sid = ch.get("channelId")
            if not sid or (use_favorites and self.favorites and sid not in self.favorites):
                continue
            num = (ch.get("channelNo") or "").lstrip("0")
            s = stations.setdefault(sid, {"station": sid, "number": num,
                                          "callsign": ch.get("callSign", ""), "icon": None,
                                          "events": {}})
            thumb = ch.get("thumbnail") or ""
            if thumb:
                thumb = thumb.split("?")[0]
                s["icon"] = thumb if thumb.startswith("http") else "https:" + thumb
            for ev in ch.get("events", []):
                e = grid_event(ev)
                if e:
                    s["events"][e["start"]] = e

    def details(self, series_id):
        path = os.path.join(self.cache, f"series-{series_id}.json.gz")
        if os.path.exists(path) and time.time() - os.path.getmtime(path) < DETAILS_MAX_AGE:
            return json.loads(read_gz(path))
        q = self.params()
        q["programSeriesID"] = series_id
        q["clickstream[FromPage]"] = "TV Grid"
        text = self.net.fetch(GRACENOTE + "api/program/overviewDetails", data=q,
                              headers={"X-Requested-With": "XMLHttpRequest"})
        if not text:
            return json.loads(read_gz(path)) if os.path.exists(path) else None
        write_gz(path, text)
        return json.loads(text)


class Tvtv:
    """Listings from TVTV.us for a ZIP code's antenna lineup (Gracenote's USA-OTA<ZIP>). Station
    IDs and channel numbers are Gracenote's, so they merge the same way; there are no
    descriptions, ratings or program images."""

    def __init__(self, net, zip_code, cache):
        self.net = net
        self.cache = cache
        self.zip = zip_code
        self.lineup_id = f"USA-OTA{zip_code}"

    def fetch(self, path, cache_name=None):
        text = self.net.fetch(TVTV + path, headers={"HX-Request": "true", "Referer": TVTV},
                              ok_missing=True)
        if cache_name:
            cached = os.path.join(self.cache, cache_name)
            if text:
                write_gz(cached, text)
            elif os.path.exists(cached):
                text = read_gz(cached)
        return text

    def lineup(self):
        """Station ID -> station, without listings yet."""
        text = self.fetch(f"partial/lineup/{self.lineup_id}", f"tvtv-lineup-{self.zip}.html.gz") or ""
        stations = {}
        for m in re.finditer(r"<a\s([^>]*\bdata-ch=[^>]*)>(.*?)</a>", text, re.S):
            a, inner = attrs(m.group(1)), m.group(2)
            sid, num = a.get("data-id"), (a.get("data-ch") or "").lstrip("0")
            if not sid or sid in stations:
                continue
            img = re.search(r"<img\s([^>]*)>", inner)
            ia = attrs(img.group(1)) if img else {}
            callsign = ia.get("title") or re.sub(r"^\S+\s+", "", ia.get("alt", ""))
            logo = (ia.get("data-light") or "").rsplit("/", 1)[-1]
            stations[sid] = {"station": sid, "number": num, "callsign": callsign,
                             "icon": f"{ASSETS}{logo}?w=360" if logo else None, "events": {}}
        return stations

    def grid(self, days, wanted=None):
        stations = self.lineup()
        if not stations:
            return {}
        if wanted:
            stations = {k: v for k, v in stations.items() if wanted(v)}
        days = max(1, min(days, TVTV_DAYS_MAX))
        day0 = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        jobs = [(st, int((day0 + timedelta(days=d)).timestamp() * 1000))
                for st in stations.values() for d in range(days)]
        log(f"TVTV.us: {len(stations)} stations for ZIP {self.zip}, {days} days")

        def one(job):
            st, ms = job
            return st, self.fetch(f"partial/source/{ms}/{st['station']}",
                                  f"tvtv-{st['station']}-{ms}.html.gz")

        done = missing = 0
        with ThreadPoolExecutor(4) as pool:
            for st, text in pool.map(one, jobs):
                done += 1
                if not text:
                    missing += 1
                for e in tvtv_events(text or ""):
                    st["events"][e["start"]] = e
                if done % 100 == 0:
                    log(f"  {done}/{len(jobs)}")
        if missing:
            log(f"  TVTV.us had nothing for {missing} of {len(jobs)} station-days")
        return stations


def attrs(text):
    return {k: html.unescape(v) for k, v in re.findall(r'([\w-]+)="([^"]*)"', text)}


TVTV_KINDS = {"M": "Movie", "S": "Sports", "N": "News"}


def tvtv_events(text):
    """The airings in one of TVTV.us's station-day partials."""
    events = []
    for m in re.finditer(r'<div\s+class="gridAiring([^"]*)"([^>]*)>(.*?)</div>', text, re.S):
        a = attrs(m.group(2))
        if not a.get("data-time", "").isdigit() or not a.get("data-runtime", "").isdigit():
            continue
        # A long airing repeats its title in two inner divs; the first is enough.
        inner = re.sub(r"^<div>", "", m.group(3).strip())
        title, _, sub = inner.partition('<span class="gridSubtitle">')
        title = html.unescape(re.sub(r"<[^>]+>", "", title)).strip()
        sub = html.unescape(re.sub(r"<[^>]+>", "", sub)).strip() or None
        start = int(a["data-time"]) // 1000
        stop = start + int(a["data-runtime"]) * 60
        if not title or stop <= start:
            continue
        tms = a.get("data-id", "")
        quals = [q.strip() for q in a.get("data-qualifiers", "").split(",")]
        kinds = m.group(1).split()
        e = {"start": start, "stop": stop, "title": title, "subtitle": sub, "desc": None,
             "id": tms, "series": None, "generic": tms[:2] == "SH" and tms.endswith("0000"),
             "year": None, "rating": None,
             "categories": [TVTV_KINDS[k] for k in kinds if k in TVTV_KINDS],
             "new": "New" in quals, "live": "Live" in quals,
             "premiere": "Premiere" in quals, "finale": "Finale" in quals,
             "cc": "CC" in quals, "source": "tvtv"}
        # A movie's subtitle is "(year, genre)".
        mv = re.match(r"^\((\d{4})(?:,\s*(.+))?\)$", sub or "")
        if tms[:2] == "MV" and mv:
            e["subtitle"], e["year"] = None, mv.group(1)
            e["categories"] += [g.strip() for g in (mv.group(2) or "").split(",") if g.strip()]
        if (e["new"] or e["live"]) and tms[10:14] != "0000":
            e["aired"] = int(datetime.fromtimestamp(start).replace(tzinfo=timezone.utc)
                             .replace(hour=0, minute=0, second=0).timestamp())
        events.append(e)
    return events


def parse_utc(text):
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%MZ"):
        try:
            return int(datetime.strptime(text, fmt).replace(tzinfo=timezone.utc).timestamp())
        except (ValueError, TypeError):
            pass
    return None


image_width = 720


def asset(name):
    # Gracenote's originals run to several MB; its server scales them on request.
    url = ASSETS + name + ".jpg"
    return f"{url}?w={image_width}" if image_width else url


def grid_event(ev):
    p = ev.get("program", {})
    start, stop = parse_utc(ev.get("startTime")), parse_utc(ev.get("endTime"))
    if not start or not stop or stop <= start or not p.get("title"):
        return None
    flags = ev.get("flag") or []
    e = {"start": start, "stop": stop, "title": p["title"], "subtitle": p.get("episodeTitle"),
         "desc": p.get("shortDesc"), "id": p.get("id", ""), "series": p.get("seriesId"),
         "generic": p.get("isGeneric") in (True, "1", 1),
         "year": p.get("releaseYear"), "rating": ev.get("rating"),
         "categories": [re.sub("^filter-", "", g, flags=re.I) for g in ev.get("filter") or []],
         "new": "New" in flags, "live": "Live" in flags,
         "premiere": "Premiere" in flags, "finale": "Finale" in flags,
         "cc": "CC" in (ev.get("tags") or []), "source": "gracenote"}
    if ev.get("thumbnail"):
        e["icon"] = asset(ev["thumbnail"])
    if str(p.get("season") or "").isdigit():
        e["season"] = int(p["season"])
    if str(p.get("episode") or "").isdigit():
        e["episode"] = int(p["episode"])
    if (e["new"] or e["live"]) and e["id"][10:14] != "0000":
        # First airing is today, as a local date; real air dates are UTC midnights.
        e["aired"] = int(datetime.fromtimestamp(start).replace(tzinfo=timezone.utc)
                         .replace(hour=0, minute=0, second=0).timestamp())
    return e


def add_details(e, d):
    genres = [g for g in (d.get("seriesGenres") or "").split("|") if g]
    for g in genres:
        if g.lower() not in (c.lower() for c in e["categories"]):
            e["categories"].append(g)
    tab = d.get("overviewTab") or {}
    e["presenters"] = [c["name"] for c in tab.get("cast") or [] if (c.get("role") or "").lower() == "host"]
    e["actors"] = [(c["name"], c.get("characterName")) for c in tab.get("cast") or []
                   if (c.get("role") or "").lower() != "host"]
    for role in ("director", "writer", "producer"):
        e[role + "s"] = [c["name"] for c in tab.get("crew") or [] if role in (c.get("role") or "").lower()]
    if not e.get("icon") and d.get("seriesImage"):
        e["icon"] = asset(d["seriesImage"])
    if e["id"][:2] in ("MV", "SH") and len(d.get("seriesDescription") or "") > len(e.get("desc") or ""):
        e["desc"] = d["seriesDescription"]
    if e["id"].startswith("EP"):
        eps = [tab.get("upcomingEpisode") or {}] + list(d.get("upcomingEpisodeTab") or [])
        for ue in eps:
            if (ue.get("tmsID") or "").lower() == e["id"].lower():
                aired = parse_utc(ue.get("originalAirDate"))
                if aired and ue["originalAirDate"] != "1000-01-01T00:00Z":
                    e["aired"] = aired
                break


# ---------------------------------------------------------------- merge

def merge(channels, stations, use_tuner, use_gracenote, service="Gracenote"):
    by_station = {s["station"]: s for s in stations.values()}
    by_number = {}
    for s in stations.values():
        by_number.setdefault(s["number"], []).append(s)

    def usable(s):
        return s and any(not PLACEHOLDERS.match(e["title"]) for e in s["events"].values())

    stats = {"gracenote": 0, "tuner": 0, "both": 0}
    for c in channels.values():
        # Same channel number first. The tuner's station IDs come from its logo
        # URLs, which are sometimes a network's logo shared by several stations,
        # so they're only a fallback, mainly for ATSC 3.0 simulcasts (103.1 = 3.1).
        same = [s for s in by_number.get(c["number"], []) if usable(s)]
        g = same[0] if len(same) == 1 else None
        if not g and c["station"] and usable(by_station.get(c["station"])):
            g = by_station[c["station"]]
        if not g and c.get("atsc3"):
            # An ATSC 3.0 simulcast numbered 100 up (108.1) with no station ID to go by, as from
            # a GT Media tuner: Gracenote lists it under the ATSC 1.0 number (8.1).
            simulcast = atsc1_number(c["number"])
            same = [s for s in by_number.get(simulcast, []) if usable(s)] if simulcast else []
            g = same[0] if len(same) == 1 else None
        if c["number"] in use_tuner:
            g = None
        elif g and c["number"] not in use_gracenote and not agrees(g, c["events"]):
            log(f"  {c['number']} {c['name']}: {service}'s {g['number']} {g['callsign']} "
                "doesn't match the tuner's listings, using the tuner's (--use-gracenote to change)")
            g = None
        c["gracenote"] = g
        events = []
        if g:
            events = [e for e in g["events"].values() if not PLACEHOLDERS.match(e["title"])]
            c["callsign"] = g["callsign"]
            c["icon"] = c["icon"] or g["icon"]
            # TVTV.us gives no descriptions; the tuner's guide has them for the airings it lists.
            tuner_at = {e["start"]: e for e in c["events"]}
            for e in events:
                t = tuner_at.get(e["start"])
                if e.get("desc") or not t or simple(t["title"]) != simple(e["title"]):
                    continue
                e["desc"] = t.get("desc")
                for k in ("icon", "season", "episode"):
                    if not e.get(k) and t.get(k):
                        e[k] = t[k]
        covered = sorted((e["start"], e["stop"]) for e in events)
        added = 0
        for e in c["events"]:
            if not overlaps(covered, e["start"], e["stop"]):
                events.append(e)
                added += 1
        if g and added:
            stats["both"] += 1
        elif g:
            stats["gracenote"] += 1
        elif events:
            stats["tuner"] += 1
        c["events"] = sorted(events, key=lambda e: e["start"])
    return stats


def atsc1_number(num):
    """108.1 gives 8.1; numbers under 100 give None."""
    m = re.match(r"^(\d+)\.(\d+)$", num)
    if not m or int(m.group(1)) < 100:
        return None
    return f"{int(m.group(1)) - 100}.{m.group(2)}"


def gracenote_channels(stations, tuners_channels):
    """The channel list when there's no HDHomeRun: Gracenote's own lineup. A GT Media tuner's
    ATSC 3.0 numbers (108.1) become extra names on the matching Gracenote channel (8.1), so
    Kodi and other XMLTV readers find them."""
    channels = {}
    for st in sorted(stations.values(), key=lambda st: number_key(st["number"] or "0")):
        num = st["number"]
        if not num:
            continue
        if num in channels:
            log(f"  Gracenote lists {num} twice ({channels[num]['name']} and {st['callsign']}); using the first")
            continue
        channels[num] = {"number": num, "name": st["callsign"], "icon": None, "station": st["station"],
                         "events": [], "aliases": [], "url": None, "drm": False, "atsc3": False,
                         "base": None}
    for num in sorted(tuners_channels, key=number_key):
        c = tuners_channels[num]
        if c["drm"]:
            continue
        target = num if num in channels else atsc1_number(num)
        if target in channels and target != num:
            channels[target]["aliases"].append(f"{num} {c['name']}".strip())
        elif target not in channels:
            log(f"  {num} {c['name']} on the tuner isn't in the Gracenote lineup")
    return channels


def simple(title):
    return re.sub(r"[^a-z0-9]", "", title.lower())


def agrees(station, tuner_events):
    """True unless the tuner's listings plainly disagree with Gracenote's."""
    titles = {}
    for e in station["events"].values():
        titles.setdefault(e["start"] // 60, set()).add(simple(e["title"]))
    checked = matched = 0
    for e in tuner_events:
        minute = e["start"] // 60
        if minute in titles:
            checked += 1
            matched += simple(e["title"]) in titles[minute]
    return checked < 6 or matched * 3 >= checked


def overlaps(spans, start, stop):
    for s, t in spans:
        if s >= stop:
            break
        if t > start:
            return True
    return False


# ---------------------------------------------------------------- images

class Images:
    def __init__(self, net, folder, prefix=None):
        self.net = net
        self.folder = folder
        self.prefix = prefix
        self.done = {}
        self.fetched = 0
        self.failed = 0
        if folder:
            os.makedirs(folder, exist_ok=True)

    def fetch_all(self, channels):
        """Download every image the guide uses, several at a time."""
        if not self.folder:
            return
        urls = set()
        for c in channels.values():
            urls.add(c["icon"])
            urls.update(e.get("icon") for e in c["events"])
        urls.discard(None)
        urls.discard("")
        with ThreadPoolExecutor(8) as pool:
            for url, path in zip(urls, pool.map(self.download, urls)):
                self.done[url] = path
        self.failed = sum(1 for u, p in self.done.items() if p == u)
        # Drop images the guide hasn't used for two weeks.
        used = {os.path.basename(p) for p in self.done.values()}
        for name in os.listdir(self.folder):
            path = os.path.join(self.folder, name)
            if name not in used and os.path.getmtime(path) < time.time() - 14 * 86400:
                os.remove(path)
            elif name in used:
                os.utime(path)

    def download(self, url):
        parts = urllib.parse.urlparse(url)
        stem, ext = os.path.splitext(parts.path.strip("/").replace("/", "_"))
        size = re.search(r"w=(\d+)", parts.query)
        name = re.sub(r"[^\w.\-]", "_", stem + (f"_w{size.group(1)}" if size else "") + ext)
        path = os.path.abspath(os.path.join(self.folder, name))
        if os.path.exists(path):
            return path
        for attempt in range(3):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = r.read()
                with open(path + ".tmp", "wb") as f:
                    f.write(data)
                os.replace(path + ".tmp", path)
                self.fetched += 1
                return path
            except urllib.error.HTTPError as e:
                if e.code in (403, 404):
                    break
            except Exception:
                pass
            time.sleep(2 + attempt * 3)
        return url  # leave the web address in the guide

    def get(self, url):
        if not url or not self.folder:
            return url
        path = self.done.get(url, url)
        if self.prefix and path != url:
            # How other computers reach the folder, such as a network share.
            path = self.prefix.rstrip("\\/") + "\\" + os.path.basename(path)
        return path


# ---------------------------------------------------------------- xmltv

def utc_day(t, fmt):
    # fromtimestamp() rejects dates before 1970 on Windows; old reruns have them.
    return (datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=t)).strftime(fmt)


def xml_time(t):
    return datetime.fromtimestamp(t).astimezone().strftime("%Y%m%d%H%M%S %z")


def sub(parent, tag, text=None, **attrs):
    el = ET.SubElement(parent, tag, {k.replace("_", "-"): str(v) for k, v in attrs.items()})
    if text is not None:
        el.text = str(text)
    return el


def write_xmltv(path, channels, images, mark, source="Gracenote and HDHomeRun"):
    tv = ET.Element("tv", {"source-info-name": source,
                           "generator-info-name": f"OneGuide {VERSION}"})
    ordered = sorted(channels.values(), key=lambda c: number_key(c["number"]))
    for c in ordered:
        ch = sub(tv, "channel", id=c["number"])
        names = [f"{c['number']} {c['name']}", c["number"], c["name"]] + c.get("aliases", [])
        if c.get("callsign") and c["callsign"] != c["name"]:
            names.append(c["callsign"])
        for n in dict.fromkeys(n for n in names if n.strip()):
            sub(ch, "display-name", n)
        if c["icon"]:
            sub(ch, "icon", src=images.get(c["icon"]))

    total = 0
    for c in ordered:
        for e in c["events"]:
            total += 1
            p = sub(tv, "programme", start=xml_time(e["start"]), stop=xml_time(e["stop"]),
                    channel=c["number"])
            title = e["title"]
            if ("new" in mark and e["new"]) or ("live" in mark and e["live"]):
                title += " *"
            sub(p, "title", title, lang="en")
            if e.get("subtitle"):
                sub(p, "sub-title", e["subtitle"], lang="en")
            if e.get("desc"):
                sub(p, "desc", e["desc"], lang="en")
            credits = [(r, n) for r in ("director", "actor", "writer", "producer", "presenter")
                       for n in e.get(r + "s", [])]
            if credits:
                cr = sub(p, "credits")
                for role, name in credits:
                    if role == "actor":
                        sub(cr, "actor", name[0], **({"role": name[1]} if name[1] else {}))
                    else:
                        sub(cr, role, name)
            if e.get("year"):
                sub(p, "date", e["year"])
            elif e.get("aired") and (e.get("id", "")[:2] == "EP" or e["source"] == "tuner"):
                sub(p, "date", utc_day(e["aired"], "%Y%m%d"))
            for g in dict.fromkeys(e["categories"]):
                sub(p, "category", g[:1].upper() + g[1:], lang="en")
            sub(p, "length", (e["stop"] - e["start"]) // 60, units="minutes")
            if e.get("icon"):
                sub(p, "icon", src=images.get(e["icon"]))
            s, n = e.get("season"), e.get("episode")
            if s or n:
                sub(p, "episode-num", f"S{s or 0:02d}E{n or 0:02d}", system="onscreen")
            m = re.match(r"^(..\d{8})(\d{4})", e.get("id", ""))
            if m:
                sub(p, "episode-num", f"{m.group(1)}.{m.group(2)}", system="dd_progid")
            if s and n:
                sub(p, "episode-num", f"{s - 1}.{n - 1}.", system="xmltv_ns")
            if not e["new"] and not e["live"] and (e.get("id", "")[:2] in ("EP", "SH") or e["source"] == "tuner"):
                attrs = {}
                if e.get("aired"):
                    attrs["start"] = utc_day(e["aired"], "%Y%m%d000000")
                sub(p, "previously-shown", **attrs)
            if e.get("premiere"):
                sub(p, "premiere", "Premiere")
            if e.get("finale"):
                sub(p, "last-chance", "Finale")
            if e["new"]:
                sub(p, "new")
            if e.get("cc"):
                sub(p, "subtitles", type="teletext")
            if e.get("rating"):
                sub(sub(p, "rating"), "value", e["rating"])

    ET.indent(tv, "\t")
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE tv SYSTEM "xmltv.dtd">\n')
        f.write(ET.tostring(tv, encoding="utf-8"))
        f.write(b"\n")
    os.replace(tmp, path)
    return len(ordered), total


# ---------------------------------------------------------------- main

def main():
    global quiet, image_width
    ap = argparse.ArgumentParser(description="One XMLTV guide from Gracenote and your tuners (HDHomeRun, GT Media).")
    ap.add_argument("-u", "--user", default=os.environ.get("ONEGUIDE_USER"),
                    help="Gracenote (tvlistings.gracenote.com) user name, or set ONEGUIDE_USER")
    ap.add_argument("-p", "--password", default=os.environ.get("ONEGUIDE_PASSWORD"),
                    help="Gracenote password, or set ONEGUIDE_PASSWORD")
    ap.add_argument("--login-file", metavar="FILE",
                    help='read the Gracenote login from a JSON file, {"user": ..., "password": ...}, '
                         "so it isn't on the command line (used by Direct Tuner Setup)")
    ap.add_argument("--check-login", action="store_true",
                    help="only sign in to Gracenote and check that a lineup is set, then stop")
    ap.add_argument("--source", choices=("auto", "gracenote", "tvtv"), default="auto",
                    help="where listings come from: gracenote (needs a login), tvtv (TVTV.us, needs "
                         "--zip, no descriptions) or auto: Gracenote, with TVTV.us when that fails (default)")
    ap.add_argument("--zip", default="", metavar="ZIP",
                    help="ZIP code for TVTV.us listings (default: the Gracenote account's, once known)")
    ap.add_argument("--check-tvtv", action="store_true",
                    help="check that TVTV.us has an antenna lineup for --zip, then stop")
    ap.add_argument("--affiliate", default="", metavar="ID",
                    help="a Gracenote affiliate ID to try first (built in: " + ", ".join(AFFILIATES) + ")")
    ap.add_argument("--list-tuners", action="store_true",
                    help="only list the tuners found, one per line (brand, name, address), then stop")
    ap.add_argument("-d", "--days", type=int, default=5, help="days of Gracenote listings (default 5)")
    ap.add_argument("--tuner-days", type=int, default=3,
                    help="days to ask the tuner's guide for; it stops at what SiliconDust has (default 3)")
    ap.add_argument("-t", "--tuner", default="",
                    help="tuner addresses, separated by commas, such as 192.168.1.50 or "
                         "192.168.1.60:5004 (default: find them automatically)")
    ap.add_argument("-o", "--output", default="xmltv.xml", help="output file (default xmltv.xml)")
    ap.add_argument("-c", "--cache", default="cache", help="cache folder (default cache)")
    ap.add_argument("-D", "--details", action="store_true",
                    help="add cast, crew, genres and series images (one request per series, cached a week)")
    ap.add_argument("-I", "--image-dir",
                    help="download all program and channel images to this folder and point the guide at them")
    ap.add_argument("--image-path", metavar="PATH",
                    help="folder name to write in the guide for -I images, such as a network share "
                         "other computers can reach (default: the folder's local path)")
    ap.add_argument("-W", "--image-width", type=int, default=720,
                    help="width to ask Gracenote for program images, 0 for the originals (default 720)")
    ap.add_argument("-A", "--mark", default="", help='append " *" to titles: "new", "live" or "new live"')
    ap.add_argument("-a", "--all", action="store_true", help="use all Gracenote channels, not only favorites")
    ap.add_argument("--no-gracenote", action="store_true",
                    help="use only the tuner's guide (no Gracenote or TVTV.us)")
    ap.add_argument("--use-tuner", default="", metavar="LIST",
                    help="channels that always use the tuner's guide, such as 35.3,44.3")
    ap.add_argument("--use-gracenote", default="", metavar="LIST",
                    help="channels that use Gracenote even when its listings disagree with the tuner's")
    ap.add_argument("--signal", action="store_true",
                    help="tune each station on every run and leave out the ones that don't come in well; "
                         "results are remembered, so a station is judged on its last 14 runs")
    ap.add_argument("--min-quality", type=int, default=0, metavar="PCT",
                    help="with --signal, the tuner's signal quality a station needs to count as good (default 0)")
    ap.add_argument("--min-good", type=int, default=50, metavar="PCT",
                    help="with --signal, the share of remembered runs a station must be good in (default 50)")
    ap.add_argument("--signal-atsc3", action="store_true",
                    help="with --signal, test ATSC 3.0 stations too (by default they're always kept)")
    ap.add_argument("--keep", default="", metavar="LIST",
                    help="channels or stations always kept, such as 14 or 14.1,14.2")
    ap.add_argument("--drop", default="", metavar="LIST",
                    help="channels or stations always left out, such as 22 or 42.9,42.10")
    ap.add_argument("-S", "--sleep", type=float, default=0, help="seconds to wait between requests")
    ap.add_argument("-r", "--retries", type=int, default=3, help="tries per request (default 3)")
    ap.add_argument("-q", "--quiet", action="store_true", help="no progress output")
    ap.add_argument("--version", action="version", version=f"OneGuide {VERSION}")
    args = ap.parse_args()
    first = args.affiliate.strip()
    affiliates = ([first] if first else []) + [a for a in AFFILIATES if a != first]
    quiet = args.quiet
    image_width = max(0, args.image_width)
    if args.login_file:
        try:
            with open(args.login_file, encoding="utf-8-sig") as f:
                login = json.load(f)
        except (OSError, ValueError) as e:
            sys.exit(f"Can't read the login file {args.login_file}: {e}")
        args.user = args.user or login.get("user")
        args.password = args.password or login.get("password")

    began = time.time()
    os.makedirs(args.cache, exist_ok=True)
    net = Http(max(1, min(args.retries, 20)), args.sleep)

    if args.list_tuners:
        tuners = find_tuners(net, [a.strip() for a in args.tuner.split(",") if a.strip()])
        # One line per tuner. An ADTH box is used through GT Media Tuner's bridge: a bridged box
        # is listed once, as the box; one nobody bridges yet is listed so setup can offer to.
        shared = {}
        for t in tuners:
            if t.get("adth"):
                shared[t["adth"]] = urllib.parse.urlparse(t["base"]).hostname or t["base"]
                continue
            print(f"{'GT Media' if is_gtmedia(t) else 'HDHomeRun'}\t{t['name'] or t['model']}\t{t['base']}")
        for box, bridge in shared.items():
            print(f"ADTH\tADTH box, shared by GT Media Tuner on {bridge}\thttp://{box}:5531")
        for host, count in find_adth_boxes(skip=shared.keys()):
            print(f"ADTH\tADTH box ({count} channels), not shared yet\thttp://{host}:5531")
        return

    args.zip = args.zip.strip()
    if args.zip and not re.fullmatch(r"\d{5}", args.zip):
        sys.exit(f"{args.zip} isn't a ZIP code: enter the five digits.")
    zip_file = os.path.join(args.cache, "zip.txt")

    if args.check_tvtv:
        if not args.zip:
            sys.exit("Enter your ZIP code.")
        st = Tvtv(net, args.zip, args.cache).lineup()
        if not st:
            if net.last_error and net.last_error != "HTTP 404":
                sys.exit(f"Couldn't reach TVTV.us ({net.last_error}). Check this computer's internet "
                         "connection and try again.")
            sys.exit(f"TVTV.us has no antenna lineup for ZIP {args.zip}. Check the ZIP code.")
        print(f"TVTV.us: {len(st)} antenna channels for ZIP {args.zip}")
        return

    if args.check_login:
        if not args.user or not args.password:
            sys.exit("Enter your Gracenote user name and password.")
        gn = Gracenote(net, args.user, args.password, args.cache, affiliates)
        if not gn.headend or not gn.postal:
            sys.exit("Signed in, but this Gracenote account has no TV lineup yet. At tvlistings.gracenote.com, "
                     "set your ZIP code and choose your provider (for an antenna, the local broadcast lineup).")
        remember_zip(zip_file, gn.postal)
        print(f"Signed in. Lineup {gn.headend} for ZIP {gn.postal}"
              + (f", {len(gn.favorites)} favorite channels" if gn.favorites else ", all channels (no favorites set)"))
        return

    def channel_list(text):
        return {n.strip() for n in text.split(",") if n.strip()}

    def listed(num, names):
        return num in names or major(num) in names

    tuners = find_tuners(net, sorted(channel_list(args.tuner), key=args.tuner.find))
    hdhomeruns = [t for t in tuners if not is_gtmedia(t)]
    for t in tuners:
        log(f"Found {t['name'] or t['model']} {t['id']} at {t['base']}")
    tuner_channels = {}
    for t in tuners:
        read_tuner(net, t, args.tuner_days, tuner_channels)
    # Without an HDHomeRun, the channel list comes from Gracenote (see below).
    channels = tuner_channels if hdhomeruns else {}
    if not hdhomeruns:
        if args.no_gracenote:
            sys.exit("No HDHomeRun tuner found, and --no-gracenote leaves nothing to build the guide from.")
        log("No HDHomeRun tuner found: the guide comes from the listings service alone"
            + (", with the GT Media tuner's channel numbers added" if tuners else ""))
    drop = {n for n in channels if listed(n, channel_list(args.drop))}
    if args.signal and hdhomeruns:
        drop |= check_signal(channels, args.cache, args.min_quality, args.min_good, args.signal_atsc3)
    elif args.signal:
        log("Signal check skipped: it needs an HDHomeRun's channel list")
    drop = {n for n in drop if not listed(n, channel_list(args.keep))}
    for n in drop:
        del channels[n]
    if drop:
        log(f"Left out {len(drop)} channels, {len(channels)} remain")

    stations = {}
    gn = None
    service = "Gracenote"
    if not args.no_gracenote:
        login = bool(args.user and args.password)
        if args.source == "gracenote" and not login:
            sys.exit("Give the Gracenote user name and password with -u and -p, or use --no-gracenote.")
        if args.source != "tvtv" and login:
            try:
                gn = Gracenote(net, args.user, args.password, args.cache, affiliates)
                remember_zip(zip_file, gn.postal)
                stations = gn.grid(args.days, not args.all)
            except SystemExit as e:
                if args.source == "gracenote":
                    raise
                log(f"{e} Trying TVTV.us instead.")
                gn = None
            if gn and not stations and args.source == "auto":
                log("Gracenote gave no listings. Trying TVTV.us instead.")
                gn = None
        if not stations and args.source != "gracenote":
            zip_code = args.zip
            if not zip_code and os.path.exists(zip_file):
                with open(zip_file, encoding="utf-8") as f:
                    zip_code = f.read().strip()
            if not zip_code:
                sys.exit("Give a ZIP code with --zip for TVTV.us listings, or a Gracenote login with -u and -p.")
            if hdhomeruns:
                # Only the stations the tuner has (ATSC 3.0 simulcasts are listed under 1.0 numbers).
                nums = set(channels) | {atsc1_number(n) for n in channels}
                ids = {c["station"] for c in channels.values() if c["station"]}

                def wanted(st):
                    return st["number"] in nums or st["station"] in ids
            else:
                wanted = None
            service = "TVTV.us"
            stations = Tvtv(net, zip_code, args.cache).grid(args.days, wanted)
            if not stations:
                log(f"TVTV.us gave no listings for ZIP {zip_code}")
        if not stations and not hdhomeruns:
            sys.exit("No listings, and no HDHomeRun guide to fall back on.")
        if not hdhomeruns:
            channels = gracenote_channels(stations, tuner_channels)
            drop = {n for n in channels if listed(n, channel_list(args.drop))
                    and not listed(n, channel_list(args.keep))}
            for n in drop:
                del channels[n]
        if args.details and gn:
            needed = {}
            for s in stations.values():
                for e in s["events"].values():
                    if e.get("series") and not e["generic"]:
                        needed.setdefault(e["series"], []).append(e)
            log(f"Gracenote details for {len(needed)} series")
            for i, (sid, evs) in enumerate(needed.items(), 1):
                d = gn.details(sid)
                if d:
                    for e in evs:
                        add_details(e, d)
                if i % 100 == 0:
                    log(f"  {i}/{len(needed)}")

    stats = merge(channels, stations, channel_list(args.use_tuner), channel_list(args.use_gracenote),
                  service)
    log(f"Channels: {stats['gracenote']} from {service}, {stats['both']} from {service} "
        f"plus the tuner, {stats['tuner']} from the tuner only")

    images = Images(net, args.image_dir, args.image_path)
    images.fetch_all(channels)
    if args.image_dir:
        log(f"Images: {len(images.done) - images.failed} in {args.image_dir} "
            f"({images.fetched} new, {images.failed} couldn't be downloaded)")
    n_ch, n_prog = write_xmltv(args.output, channels, images, args.mark.lower(),
                               f"{service} and HDHomeRun" if hdhomeruns else service)
    purge(args.cache, args.days)
    log(f"Wrote {args.output}: {n_ch} channels, {n_prog} programs, "
        f"{net.requests} requests, {time.time() - began:.0f} s")


def remember_zip(path, zip_code):
    """Gracenote's ZIP code, for TVTV.us when Gracenote fails some later day."""
    if zip_code and re.fullmatch(r"\d{5}", zip_code):
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(zip_code)
        except OSError:
            pass


def purge(cache, days):
    cutoff = time.time() - (days + 2) * 86400
    for name in os.listdir(cache):
        path = os.path.join(cache, name)
        if name.startswith(("grid-", "tvtv-")) and os.path.getmtime(path) < cutoff:
            os.remove(path)
        elif name.startswith("series-") and os.path.getmtime(path) < time.time() - 4 * DETAILS_MAX_AGE:
            os.remove(path)


if __name__ == "__main__":
    main()
