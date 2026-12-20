#!/usr/bin/env python3
"""Builds epg.json: a compact Czech TV guide (36 hours ahead) for Free My TV on Samsung.

Sources (both public, no login):
  - tvprogram.centrum.cz JSON API (ČT, Nova, Prima, HBO, sport…)
  - Skylink XMLTV on GitHub (370network/skylink-xmltv) for channels centrum.cz lacks (CANAL+ Sport)

Output (UTC epoch seconds, so the TV needs no time-zone parsing):
  {"generated": 1766246400, "channels": [{"id": "ct1", "name": "ČT1", "p": [[start, stop, "title"], ...]}, ...]}

Robust by design: one failing source or channel never empties the file. If the run produces fewer channels than
the previous epg.json still covers, the old data for those channels is kept (until it runs out).
"""
import datetime as dt
import gzip
import io
import json
import os
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET

HOURS = 36
UA = {'User-Agent': 'tv-epg/1.0 (+https://github.com/vlcekpetr/tv-epg)'}
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'epg.json')

# (our id, display name, source, source id)
CHANNELS = [
    ('ct1', 'ČT1', 'centrum', '1'),
    ('ct2', 'ČT2', 'centrum', '2'),
    ('ct24', 'ČT24', 'centrum', '24'),
    ('ctsport', 'ČT sport', 'centrum', '18'),
    ('nova', 'Nova', 'centrum', '3'),
    ('novacinema', 'Nova Cinema', 'centrum', '78'),
    ('prima', 'Prima', 'centrum', '4'),
    ('primacool', 'Prima Cool', 'centrum', '92'),
    ('cnnprima', 'CNN Prima News', 'centrum', '818'),
    ('hbo', 'HBO', 'centrum', '5'),
    ('novasport1', 'Nova Sport 1', 'centrum', '17'),
    ('canalsport', 'CANAL+ Sport', 'skylink', 'CANAL+ Sport (SK)'),
    ('eurosport', 'Eurosport', 'centrum', '16'),
]

SKYLINK_URL = 'https://raw.githubusercontent.com/370network/skylink-xmltv/refs/heads/main/a3b_a1.xml'


def fetch(url, timeout=60):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
        if r.headers.get('Content-Encoding') == 'gzip':
            data = gzip.decompress(data)
        return data


def iso_to_epoch(s):
    return int(dt.datetime.fromisoformat(s.replace('Z', '+00:00')).timestamp())


def centrum(ids, now, end):
    out = {i: [] for i in ids}
    day = dt.datetime.fromtimestamp(now, dt.timezone.utc).astimezone(dt.timezone(dt.timedelta(hours=1))).date()
    for d in range(3):  # today, tomorrow, day after: covers 36 h in any time zone
        date = (day + dt.timedelta(days=d)).isoformat()
        q = '&'.join('channels%5B%5D=' + i for i in ids)
        try:
            data = json.loads(fetch('https://tvprogram.centrum.cz/api/broadcasting/%s?%s' % (date, q)))
        except Exception as e:  # noqa: BLE001 - one day failing must not stop the rest
            print('centrum %s failed: %s' % (date, e), file=sys.stderr)
            continue
        for cid, progs in data.items():
            for p in progs or []:
                try:
                    a, b = iso_to_epoch(p['start']), iso_to_epoch(p['stop'])
                except Exception:  # noqa: BLE001
                    continue
                if b > now and a < end and cid in out:
                    out[cid].append([a, b, (p.get('title') or '').strip()])
        time.sleep(1)
    return out


def xmltv_time(s):
    return int(dt.datetime.strptime(s.strip(), '%Y%m%d%H%M%S %z').timestamp())


def skylink(names, now, end):
    out = {n: [] for n in names}
    try:
        raw = fetch(SKYLINK_URL, timeout=180)
    except Exception as e:  # noqa: BLE001
        print('skylink failed: %s' % e, file=sys.stderr)
        return out
    idmap = {}
    for ev, el in ET.iterparse(io.BytesIO(raw), events=('end',)):
        if el.tag == 'channel':
            n = el.findtext('display-name')
            if n in out:
                idmap[el.get('id')] = n
            el.clear()
        elif el.tag == 'programme':
            n = idmap.get(el.get('channel'))
            if n:
                try:
                    a, b = xmltv_time(el.get('start')), xmltv_time(el.get('stop'))
                except Exception:  # noqa: BLE001
                    a = b = 0
                if b > now and a < end:
                    out[n].append([a, b, (el.findtext('title') or '').strip()])
            el.clear()
    return out


def main():
    now = int(time.time())
    end = now + HOURS * 3600
    got = {}
    got.update({('centrum', k): v for k, v in centrum([c[3] for c in CHANNELS if c[2] == 'centrum'], now, end).items()})
    got.update({('skylink', k): v for k, v in skylink([c[3] for c in CHANNELS if c[2] == 'skylink'], now, end).items()})

    old = {}
    try:
        with open(OUT, encoding='utf-8') as f:
            for c in json.load(f).get('channels', []):
                old[c['id']] = [p for p in c.get('p', []) if p[1] > now]
    except Exception:  # noqa: BLE001
        pass

    channels, fresh = [], 0
    for cid, name, src, sid in CHANNELS:
        progs = sorted({(a, b, t) for a, b, t in got.get((src, sid), []) if t and b > a}, key=lambda p: p[0])
        if progs:
            fresh += 1
        else:
            progs = old.get(cid, [])  # keep what the last run had for this channel
        if progs:
            channels.append({'id': cid, 'name': name, 'p': [list(p) for p in progs]})

    if not fresh:
        print('No source answered: epg.json left as it was.', file=sys.stderr)
        return 1
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump({'generated': now, 'hours': HOURS, 'channels': channels}, f, ensure_ascii=False, separators=(',', ':'))
    print('epg.json: %d channels (%d fresh), %d programmes, %d bytes' % (
        len(channels), fresh, sum(len(c['p']) for c in channels), os.path.getsize(OUT)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
