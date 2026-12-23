#!/usr/bin/env python3
"""根据模板式剪辑：量歌的节拍 → 出一张空的选镜表 → 检查并排出每一镜的时间 → 出一条粗剪。

  python3 template.py list                                  有哪些模板
  python3 template.py beat 歌.mp3                            量 BPM 和第一拍
  python3 template.py new one-day 选镜表.json [--short]       出一张空表，照着填
  python3 template.py plan 选镜表.json --out 文件夹            检查，排时间，出 时间表.md 和 字幕.srt
  python3 template.py cut 选镜表.json --out 文件夹             同上，再出一条竖屏粗剪

需要 Python 3.8+ 和 ffmpeg。只在本机读素材，不改动、不上传。歌要你自己准备，发布前确认能用。
"""
import argparse
import array
import json
import math
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

from footage import parse_time

HOME = Path(__file__).resolve().parents[1] / 'templates'
FPS, RATE, W, H = 30, 48000, 1080, 1920
SOUND = {                 # 声音类型：这一条的目标响度，音乐让开多少分贝
    '对白': (-18, 16), '回应': (-20, 12), '动作': (-23, 12), '环境': (-29, 6)}
ASK = {'surprise': '哪一刻最意外？', 'feeling': '哪一刻最有感觉？'}
SKIP = '跳过'
QUIET = 40                 # 写了 quiet 的那一镜，音乐退到几乎听不见
TAIL = .3                  # 一句话说完以后，再留这么久
SLACK = 30                 # 分钟。主事拍完再回头看近处，差这么多不算倒着走
HELP = {
    'file': '哪条素材。写全路径，或者从这张表所在的文件夹算起', 'at': '从素材的第几秒开始用', 'event': '这是哪件事，两三个字。必填',
    'why': '为什么选它。必填', 'clock': '几点，比如 07:20。正片第一镜必填；空着就是和上一镜同一个时间', 'sound': '要留的现场声：对白、回应、动作、环境。不留就空着',
    'keep': '那句话在这一镜里从第几秒到第几秒，比如 [0.2, 2.6]，从 at 算起。对白必填', 'hold': '这一镜最少停几秒，动作慢的填上。不填就由脚本分',
    'say': '字幕，一句一条，15 个字以内', 'text': '预告里那个瞬间的字，两到四个字', 'quiet': '写 true，这一镜音乐停下来，全片一两次', 'x、y': '横屏裁成竖屏时人在哪里，0 到 1，不填是正中间'}


class Problem(Exception):
    pass


def ff(args, **k):
    r = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y'] + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **k)
    if r.returncode:
        raise Problem('ffmpeg 没做成：' + r.stderr.decode('utf-8', 'replace').strip()[-400:])
    return r.stdout


def probe(path):
    r = subprocess.run(['ffprobe', '-v', 'error', '-show_format', '-show_streams', '-of', 'json', str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    d = json.loads(r.stdout or b'{}')
    S = d.get('streams', [])
    v = next((s for s in S if s.get('codec_type') == 'video' and not s.get('disposition', {}).get('attached_pic')), {})
    tags = {k.lower(): x for k, x in d.get('format', {}).get('tags', {}).items()}
    when = parse_time(tags.get('com.apple.quicktime.creationdate'))
    if when is None:
        when = parse_time(tags.get('creation_time') or v.get('tags', {}).get('creation_time'))
        when = when and when.astimezone()
    return dict(when=when, sec=float(v.get('duration') or d.get('format', {}).get('duration') or 0), video=bool(v),
                audio=any(s.get('codec_type') == 'audio' for s in S), hdr=v.get('color_transfer') == 'arib-std-b67', pq=v.get('color_transfer') == 'smpte2084')


def template(name):
    f = HOME / f'{name}.json'
    if not f.is_file():
        raise Problem(f'没有叫 {name} 的模板。现有：' + '、'.join(sorted(p.stem for p in HOME.glob('*.json'))))
    return json.loads(f.read_text(encoding='utf-8'))


# ---------- 节拍 ----------

def onsets(low_high):
    """两路声音（低频、高频交错排）→ 每 10 毫秒一个数：这一下有多突然。"""
    out = None
    for c in (0, 1):
        x = low_high[c::2]
        e = [math.log1p(sum(v * v for v in x[i:i + 80]) / 80) for i in range(0, len(x) - 80, 80)]
        d = [0.0] + [max(0.0, e[i] - (e[i - 1] + e[max(0, i - 2)]) / 2) for i in range(1, len(e))]
        m = sum(d) / max(1, len(d)) or 1
        d = [min(v / m, 12) for v in d]
        out = d if out is None else [p + q for p, q in zip(out, d)]
    near = [out[max(0, i - 20):i + 21] for i in range(len(out))]
    return [max(0.0, v - sum(w) / len(w)) for v, w in zip(out, near)]


def find_beat(on):
    """起伏 → (BPM, 第一拍的秒数, 有多肯定 0–1)。"""
    n, hits = len(on), [(i, v) for i, v in enumerate(on) if v > 0]
    power = sum(v * v for v in on)
    if n < 1500 or not power:
        raise Problem('这首歌太短，或者听不出鼓点。换一首，或者自己填 bpm 和 first_beat')
    same = [0.0] * 900                                   # 隔多久会重复一次
    for lag in range(25, 900):
        same[lag] = sum(v * on[i + lag] for i, v in hits if i + lag < n) / (n - lag) * n / power

    def at(x):
        i = int(x)
        return same[i] * (1 - x + i) + same[i + 1] * (x - i) if 25 <= i < 898 else 0.0
    score = {}
    for k in range(6500, 18001, 10):
        b = k / 100
        score[b] = sum(w * max(at(6000 / b * m + d) for d in (-1, 0, 1)) for m, w in ((1, 1), (2, 1), (4, 1), (8, .6))) \
            * math.exp(-.5 * (math.log2(b / 118) / .55) ** 2)
    top = max(score, key=score.get)
    other = max(v for b, v in score.items() if abs(math.log2(b / top)) > .06)

    def pulse(b, p):
        step = 6000 / b
        return sum(max(on[int(p + j * step):int(p + j * step) + 2]) for j in range(int((n - p - 2) / step)))
    # 先粗后细：速度差一点点，两分钟以后就错开一拍
    bpm, first = max(((top * (1 + k / 2000), i * 60 / top * 2.5) for k in range(-24, 25) for i in range(40)), key=lambda x: pulse(*x))
    bpm, first = max(((bpm * (1 + k / 20000), first + i / 2) for k in range(-10, 11) for i in range(-4, 5) if first + i / 2 >= 0), key=lambda x: pulse(*x))
    return round(bpm, 2), round(first / 100 + .005, 3), round(max(0.0, 1 - other / score[top]), 2)


def beat_of(path, seconds=140):
    raw = ff(['-t', str(seconds), '-i', str(path), '-filter_complex',
              '[0:a:0]aresample=8000,aformat=channel_layouts=mono,asplit[a][b];[a]lowpass=f=160[l];[b]highpass=f=1200[h];[l][h]amerge=inputs=2[o]',
              '-map', '[o]', '-f', 's16le', '-'])
    a = array.array('h')
    a.frombytes(raw)
    return find_beat(onsets(a))


# ---------- 空表 ----------

def blank(t, short=False):
    shots, tips, beat = [], [], 60 / (sum(t['music']['bpm']) / 2)
    for s in t['sections']:
        roles = list(s['roles'])
        long = s['bars']['short' if short else 'standard'] * t['beats_per_bar'] * 60 / t['music']['bpm'][0]
        rows = min(s['shots'][1], max(s['shots'][0], len(roles), math.ceil(long / (s['seconds'][1] * .7))))      # 照着填满，就撑得满这一段
        while len(roles) < rows:
            roles.insert(len(s['roles']) // 2, '过程')
        tips.append(f'{s["name"]}（{s["id"]}）：{s["shots"][0]}–{s["shots"][1]} 镜，一共约 {s["bars"]["short" if short else "standard"] * t["beats_per_bar"] * beat:.0f} 秒，单镜 {s["seconds"][0]:g}–{s["seconds"][1]:g} 秒，' +
                    ('这一段不能少' if s.get('must') else '没拍到就把这几行都删掉'))
        for r in roles:
            one = dict(section=s['id'], role=r, file='', at=0, event='', why='')
            if s['id'] == 'teaser':
                one['text'] = ''
            else:
                one.update(clock='', sound='', keep=[], hold=0, say=[])
            shots.append(one)
    return dict(怎么填=HELP, 配歌=f'{t["music"].get("song", "")} {t["music"]["note"]}'.strip(), 每段多长=tips, template=t['id'], length='short' if short else 'standard', title='', goodbye='',
                answers={k: '' for k in ASK}, music=dict(file='', bpm=0, first_beat=0), shots=shots)


# ---------- 检查和排时间 ----------

def minutes(clock):
    m = re.fullmatch(r'(\d{1,2}):(\d\d)', clock or '')
    if not m:
        return None
    h, k = int(m.group(1)), int(m.group(2))
    if h > 23 or k > 59:
        raise Problem(f'时间写错了：{clock}')
    return h * 60 + k


def share(total, low, high, heavy):
    """把 total 帧分给几个镜头，每个都在自己的上下限里。有声音的、关键的那几镜多分一点。"""
    if sum(low) > total or sum(high) < total:
        return None
    a, b = 0.0, float(max(high))

    def fit(m):
        return [int(min(h, max(lo, m * w))) for lo, h, w in zip(low, high, heavy)]
    for _ in range(60):
        m = (a + b) / 2
        if sum(fit(m)) < total:
            a = m
        else:
            b = m
    out = fit(a)
    k = 0
    while sum(out) != total:
        d = 1 if sum(out) < total else -1
        i = k % len(out)
        if low[i] <= out[i] + d <= high[i]:
            out[i] += d
        k += 1
    return out


def to_beat(cuts, start, beat, low, high, end):
    """能挪到拍子上的切点就挪过去；挪了会让动作剪不完的，不挪。"""
    pts = [start] + cuts + [end]
    for i in range(1, len(pts) - 1):
        near = round(round((pts[i] / FPS) / beat) * beat * FPS)
        if low[i - 1] <= near - pts[i - 1] <= high[i - 1] and low[i] <= pts[i + 1] - near <= high[i]:
            pts[i] = near
    return pts[1:-1]


def m_pq(info, f):
    m = info(f)
    return bool(m and m.get('pq'))


def called(n, sec, s):
    """第几镜、哪一段、哪条素材，一眼找得到。"""
    f = Path(s.get('file') or '').name
    return f'第 {n} 镜（{sec["name"]}·{s.get("role", "")}' + (f'，{f}）' if f else '）')


def plan(job, t, info):
    """info(file) → dict(sec, video, audio, hdr, when)。返回 (每一镜, 总帧数, 提醒)；有不对的地方抛 Problem，一次说全。"""
    bad, warn, rows = [], [], []
    for k, q in ASK.items():
        if not str(job.get('answers', {}).get(k, '')).strip():
            bad.append(f'还没问用户：「{q}」。问完把原话写进 answers.{k}；他不想答就写「{SKIP}」')
    lo_b, hi_b = t['music']['bpm']
    bpm = float(job.get('music', {}).get('bpm') or 0)
    if not 60 <= bpm <= 200:
        bpm = (lo_b + hi_b) / 2
        bad.append(f'先量节拍：python3 template.py beat 歌.mp3，把 bpm 和 first_beat 填进 music。下面的秒数先按每分钟 {bpm:g} 拍估')
    elif not lo_b <= bpm <= hi_b:
        warn.append(f'这个模板按 {lo_b}–{hi_b} BPM 设计，这首歌是 {bpm:g}，成片长短和快慢会不一样')
    if len(job.get('title', '')) > 10:
        bad.append('片名太长，10 个字以内')
    beat, length, trust = 60 / bpm, job.get('length', 'standard'), job.get('file_time', True)
    ids = [s['id'] for s in t['sections']]
    for n, s in enumerate(job['shots'], 1):
        if s.get('section') not in ids:
            bad.append(f'第 {n} 镜写了模板里没有的段落：{s.get("section")}')
    groups = [[(n, s) for n, s in enumerate(job['shots'], 1) if s.get('section') == i] for i in ids]
    if [n for g in groups for n, _ in g] != sorted(n for g in groups for n, _ in g):
        bad.append('选镜表的段落顺序和模板不一样')
    bars, used, last, teased, told, heard, prev = 0, {}, -1, set(), set(), 0, ''
    days, newest, gone = {}, {}, []
    for sec, group in zip(t['sections'], groups):
        a = round(bars * t['beats_per_bar'] * beat * FPS)
        name = f'「{sec["name"]}」'
        if not group:                                          # 没拍到的段落整段拿掉，后面往前接
            if sec.get('must'):
                bad.append(f'{name}一镜都没有，这一段不能少。{sec["missing"]}')
            else:
                warn.append(name + '没有选镜头，整段拿掉，后面往前接')
                gone.append(sec['name'])
            continue
        bars += sec['bars'][length]
        b = round(bars * t['beats_per_bar'] * beat * FPS)
        if not sec['shots'][0] <= len(group) <= sec['shots'][1]:
            bad.append(f'{name}要 {sec["shots"][0]}–{sec["shots"][1]} 镜，现在 {len(group)} 镜。{sec["missing"]}')
        if not sec.get('must') and not any(s.get('file') for _, s in group):
            bad.append(f'{name}还没选素材。没拍到，就把这一段的 {len(group)} 行都删掉')
            continue
        roles = [s.get('role') for _, s in group]
        where = [roles.index(r) if r in roles else None for r in sec['roles']]
        if None in where:
            bad.append(f'{name}缺：' + '、'.join(r for r, w in zip(sec['roles'], where) if w is None) + f'。{sec["missing"]}')
        elif where != sorted(where):
            bad.append(f'{name}的先后不对，应该是 ' + ' → '.join(sec['roles']))
        low, high, heavy, ok = [], [], [], True
        for n, s in group:
            f, me = s.get('file'), called(n, sec, s)
            if not f:
                bad.append(f'{me}还没选素材')
                ok = False
                continue
            if m_pq(info, f):
                warn.append(f'{me}是 HDR10（PQ），先转成普通视频再剪，不然颜色不对')
            if not s.get('why'):
                bad.append(f'{me}没写为什么选它')
            m = info(f)
            if not m or not m['video']:
                bad.append(f'{me}打不开：{f}。路径从选镜表所在的文件夹算起')
                ok = False
                continue
            at = float(s.get('at') or 0)
            have = int((m['sec'] - at) * FPS + 1e-6)
            need = float(s.get('hold') or 0)
            lines = [dict(text=x) if isinstance(x, str) else x for x in s.get('say') or []]
            keep = s.get('keep')
            if keep:
                if not 0 <= keep[0] < keep[1]:
                    bad.append(f'{me}的 keep 写反了')
                need = max(need, keep[1], min(keep[1] + TAIL, have / FPS))
                if s.get('sound') == '对白' and keep[0] < .15 and at >= .2:
                    warn.append(f'{me}一开头就在说话，听着会像少了半个字。at 往前挪 0.2 秒，keep 跟着加 0.2')
            elif s.get('sound') == '对白':
                bad.append(f'{me}是对白，写上 keep：这句话在镜头里从第几秒到第几秒，免得把话剪断')
            l = max(round(sec['seconds'][0] * FPS), math.ceil(need * FPS - 1e-6))
            h = max(l, min(have, round(sec['seconds'][1] * FPS)))
            if sec['id'] == 'teaser' and s.get('role') == '点题':     # 片名至少看两拍
                l = max(l, round(2 * beat * FPS))
                h = max(l, h)
            if have < l:
                bad.append(f'{me}从 {at:g} 秒起只剩 {max(0, have) / FPS:.1f} 秒，要 {l / FPS:.1f} 秒，差 {(l - have) / FPS:.1f} 秒')
                ok = False
            low.append(l)
            high.append(h)
            heavy.append(1.0 if sec['cut'] == 'beat' else 1.6 if s.get('sound') or s.get('role') in ('完成', '结果') else 1.0)
            if s.get('quiet') and not s.get('sound'):
                bad.append(f'{me}写了 quiet，要同时写 sound：音乐停了，得有声音留下来')
            if s.get('sound'):
                if s['sound'] not in SOUND:
                    bad.append(f'{me}的 sound 只能写：' + '、'.join(SOUND))
                elif not m['audio']:
                    bad.append(f'{me}没有声音，不能当{s["sound"]}用')
                elif sec['id'] != 'teaser':
                    heard += 1
            for x in lines:
                if len(x['text']) > 15:
                    warn.append(f'{me}的字幕超过 15 个字，断成两句：{x["text"]}')
            ev = (s.get('event') or '').strip()
            if not ev:
                bad.append(f'{me}没写 event：这是哪件事')
            (teased if sec['id'] == 'teaser' else told).add(ev)
            when = m.get('when') if trust else None
            when = when and when + timedelta(seconds=at)
            day = when and (when - timedelta(hours=4)).date()                          # 凌晨四点前算前一天
            if when:
                days.setdefault(day, []).append(n)
            if sec['id'] != 'teaser':
                c = s.get('clock') or ''
                if not c and last == -1 and not prev:
                    bad.append(f'{me}没写时间 clock。不知道几点，就写「清早」「傍晚」，不要编')
                prev = c or prev or '—'
                k = minutes(c)
                if k is not None:
                    k += 1440 if k < 240 <= last else 0                          # 过了零点还是这一天
                    if k < last:
                        bad.append(f'{me}的时间倒着走了：{c}')
                    last = max(last, k)
                    off = abs(when.hour * 60 + when.minute - k % 1440) if when else 0
                    if min(off, 1440 - off) > SLACK:
                        bad.append(f'{me}写的是 {c}，文件是 {when:%H:%M} 拍的。文件时间不准的话，在表头写 "file_time": false')
                if when:
                    top = newest.get(day, when)
                    if top - when > timedelta(minutes=SLACK):
                        bad.append(f'{me}是 {when:%H:%M} 拍的，放在了 {top:%H:%M} 的后面，时间倒着走了')
                    newest[day] = max(top, when)
        if not ok or len(low) != len(group):
            continue
        bye = round(.9 * FPS) if sec['id'] == 'end' and job.get('goodbye') else 0      # 最后留给黑底字
        b -= bye
        got = share(b - a, low, high, heavy)
        if got is None:
            if sum(low) > b - a:
                bad.append(f'{name}只有 {(b - a) / FPS:.1f} 秒，选的话和动作要 {sum(low) / FPS:.1f} 秒，多了 {(sum(low) - b + a) / FPS:.1f} 秒。拿掉一镜，或者把一句话挪到别的段')
            else:
                bad.append(f'{name}有 {(b - a) / FPS:.1f} 秒，现在的镜头最多撑 {sum(high) / FPS:.1f} 秒，还差 {(b - a - sum(high)) / FPS:.1f} 秒。再补一两镜，或者换长一点的')
            continue
        cuts, x = [], a
        for g in got[:-1]:
            x += g
            cuts.append(x)
        if sec['cut'] == 'beat':
            cuts = to_beat(cuts, a, beat, low, high, b)
        pts = [a] + cuts + [b]
        for i, (n, s) in enumerate(group):
            p, q = pts[i], pts[i + 1]
            at = float(s.get('at') or 0)
            for u, v, other in used.setdefault((sec['id'] == 'teaser', s['file']), []):
                if at < v - .05 and at + (q - p) / FPS > u + .05:
                    bad.append(f'{called(n, sec, s)}和第 {other} 镜用了同一段素材')
            used[sec['id'] == 'teaser', s['file']].append((at, at + (q - p) / FPS, n))
            rows.append(dict(s, n=n, section=sec['id'], name=sec['name'], cut=sec['cut'], start=p, end=q, at=at, clock=s.get('clock') or ''))
        if bye:
            rows.append(dict(n=len(job['shots']) + 1, section='end', name=sec['name'], cut=sec['cut'], role='告别', start=b, end=b + bye, at=0,
                             file='', black=True, text=job['goodbye'], why='黑底字，留一口气', clock=''))
    if len(days) > 1:
        most = max(days, key=lambda d: len(days[d]))
        bad.append(f'素材跨了 {len(days)} 天：' + '，'.join(f'{d:%m-%d} 有 {len(v)} 镜' for d, v in sorted(days.items())) +
                   f'。这个模板讲的是一天，先挑一天。不是 {most:%m-%d} 的：第 ' + '、'.join(str(n) for d, v in sorted(days.items()) if d != most for n in v) + ' 镜')
    if teased - told:
        bad.append('预告里有、正片里没有：' + '、'.join(sorted(teased - told)) + '。预告过的事，后面一定要出现')
    if teased and len(teased) < t['min_events']:
        bad.append(f'预告只讲了 {len(teased)} 件事，至少 {t["min_events"]} 件')
    if heard < t['min_sound']:
        bad.append(f'只有 {heard} 镜留了现场声，至少 {t["min_sound"]} 镜。先回去听素材')
    if bad:
        raise Problem('\n'.join(dict.fromkeys(bad)))
    now = ''
    for r in rows:                                             # 时间字幕：过了半小时以上才再出现一次
        c, k, j = r['clock'], minutes(r['clock']), minutes(now)
        near = c == now if k is None or j is None else min(abs(k - j), 1440 - abs(k - j)) < SLACK
        r['show_clock'] = c if r['section'] != 'teaser' and c and not near else ''
        now = r['show_clock'] or now
    total = rows[-1]['end']
    fast = sum(r['end'] - r['start'] for r in rows if r['cut'] == 'beat') / total
    if fast > .3:
        warn.append(f'卡点的段落占了 {fast:.0%}，超过三成')
    if len(gone) > 3:
        warn.append(f'拿掉了 {len(gone)} 段，这个模板可能不合适。问问用户要不要改成根据经验剪辑')
    if not any(r.get('quiet') for r in rows):
        warn.append('音乐从头响到尾，一次都没停。最意外或最有感觉的那一镜，加上 "quiet": true')
    if not any(r.get('sound') == '对白' for r in rows):
        warn.append('整条片子没有一句对白。确认素材里真的没人说话，再往下剪')
    return rows, total, warn


# ---------- 写出来 ----------

def stamp(f, comma=False):
    ms = round(f / FPS * 1000)
    s = f'{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}'
    return f'{s},{ms % 1000:03d}' if comma else f'{ms // 60000}:{ms / 1000 % 60:05.2f}'


def captions(rows, title):
    out = []
    for r in rows:
        a, b = r['start'], r['end']
        if r['section'] == 'teaser':
            text = title if r['role'] == '点题' else r.get('text', '')
            if text:
                out.append((a, b, text))
            continue
        lines = [dict(text=x) if isinstance(x, str) else x for x in r.get('say') or []]
        if not lines and r.get('text'):
            lines = [dict(text=r['text'])]
        for i, x in enumerate(lines):
            p = a + round(x.get('at', (r.get('keep') or [0])[0] if i == 0 else (b - a) / FPS * i / len(lines)) * FPS)
            q = a + round(lines[i + 1]['at'] * FPS) if i + 1 < len(lines) and 'at' in lines[i + 1] else \
                a + round((b - a) * (i + 1) / len(lines)) if i + 1 < len(lines) else b
            out.append((max(a, min(p, b - 1)), min(max(q, p + 1), b), x['text']))
    return out


def clocks(rows):
    """该出现的时间，停两秒就收。"""
    on = [r for r in rows if r.get('show_clock')]
    stop = [r['start'] for r in on[1:]] + [rows[-1]['start'] if rows[-1].get('black') else rows[-1]['end']]
    return [(r['start'], min(r['start'] + 2 * FPS, e), r['show_clock']) for r, e in zip(on, stop)]


def srt(cues):
    return '\n'.join(f'{i}\n{stamp(a, True)} --> {stamp(b, True)}\n{x}\n' for i, (a, b, x) in enumerate(cues, 1))


def table(job, t, rows, total, warn):
    L = [f'# {job.get("title") or "没起名"} · 时间表', '',
         f'模板「{t["name"]}」· {float(job["music"]["bpm"]):g} BPM · {len(rows)} 镜 · {stamp(total)}', '']
    if warn:
        L += ['**留意**', ''] + [f'- {w}' for w in warn] + ['']
    for s in t['sections']:
        g = [r for r in rows if r['section'] == s['id']]
        if not g:
            continue
        how = {'beat': '跟着拍子切', 'action': '动作做完再切', 'speech': '话说完再切'}[s['cut']]
        L += [f'## {s["name"]} · {stamp(g[0]["start"])}–{stamp(g[-1]["end"])} · {how}', '', s['do'] + s['sound'], '',
              '| 镜 | 进 | 长 | 素材 | 从第几秒 | 几点 | 声音 | 字 | 为什么 |', '|---|---|---|---|---|---|---|---|---|']
        for r in g:
            say = ' / '.join(x if isinstance(x, str) else x['text'] for x in r.get('say') or []) or r.get('text', '')
            if s['id'] == 'teaser' and r['role'] == '点题':
                say = job.get('title', '')
            snd = r.get('sound') or ''
            snd += '，音乐停' if r.get('quiet') else f'，音乐让 {SOUND[snd][1]} 分贝' if snd else ''
            L.append(f'| {r["n"]} | {stamp(r["start"])} | {(r["end"] - r["start"]) / FPS:.2f} | {Path(r["file"]).name or "黑底"} | {r["at"]:g} '
                     f'| {r["show_clock"]} | {snd} | {say} | {r.get("why", "")} |')
        look = [str(r['n']) for r in g if s['cut'] == 'action' and not r.get('hold') and not r.get('keep') and not r.get('black')]
        if look:
            L += ['', f'第 {"、".join(look)} 镜的长短是脚本分的。看一眼动作做完了没有，没做完就填 hold。']
        L.append('')
    return '\n'.join(L)


# ---------- 粗剪 ----------

def duck(rows, total):
    """音乐的音量曲线，每秒 100 个点：有人说话前 0.3 秒让开，说完 0.6 秒内回来。"""
    g = [0.0] * (int(total / FPS * 100) + 2)
    for r in rows:
        if r.get('sound') and r['section'] != 'teaser':
            a, b = heard_part(r)
            d = QUIET if r.get('quiet') else SOUND[r['sound']][1]
            for i in range(max(0, int(a * 100) - 30), min(len(g), int(b * 100) + 61)):
                x = i / 100
                k = min(1, (x - a + .3) / .3) if x < a else 1 if x <= b else max(0, 1 - (x - b) / .6)
                g[i] = max(g[i], d * k)
    end = total / FPS
    return [10 ** (-d / 20) * min(1, max(0, end - i / 100) / 1.6) for i, d in enumerate(g)]


def heard_part(r):
    a, b = r['start'] / FPS, r['end'] / FPS
    if r.get('keep'):
        return max(a, a + r['keep'][0] - .1), min(b, a + r['keep'][1] + TAIL)
    return a, b


def sdr_table(path):
    """手机 HLG → 普通视频的颜色表。亮度按苹果电脑自己转出来的样子走：人脸不发白，天空留得住层次。"""
    n, weight = 33, (.2126, .7152, .0722)
    xs = (0, .0006, .0076, .0191, .0336, .0534, .1068, .2311, .2927, .4171, .6033, .8, 1.0, 1.6)
    ys = (0, .0020, .0157, .0343, .0560, .0834, .1531, .2936, .3566, .4801, .6595, .84, .985, 1.0)

    def light(v):
        return v * v / 3 if v <= .5 else (math.exp((v - .55991073) / .17883277) + .28466892) / 12

    def curve(v):
        i = next((i for i in range(1, len(xs)) if v <= xs[i]), len(xs) - 1)
        return min(1.0, ys[i - 1] + (ys[i] - ys[i - 1]) * (v - xs[i - 1]) / (xs[i] - xs[i - 1]))
    with open(path, 'w') as f:
        f.write(f'LUT_3D_SIZE {n}\n')
        for i in range(n ** 3):
            r, g, b = (light(i // n ** k % n / (n - 1)) for k in range(3))
            c = (1.6605 * r - .5876 * g - .0728 * b, -.1246 * r + 1.1329 * g - .0083 * b, -.0182 * r - .1006 * g + 1.1187 * b)
            y = max(1e-6, sum(w * v for w, v in zip(weight, c)))
            z = curve(y)
            c = [v * z / y for v in c]
            hi, lo, k = max(c), min(c), 1.0                          # 装不下的鲜艳颜色，往灰里收一点，不硬切
            if hi > 1:
                k = min(k, (1 - z) / max(hi - z, 1e-6))
            if lo < 0:
                k = min(k, z / max(z - lo, 1e-6))
            c = [min(1.0, max(0.0, z + (v - z) * k)) for v in c]
            f.write(' '.join(f'{v * 12.92 if v < .0031308 else 1.055 * v ** (1 / 2.4) - .055:.5f}' for v in c) + '\n')


def one_picture(r, folder):
    n, o = r['end'] - r['start'], folder / f'{r["n"]:03d}.mp4'
    code = ['-frames:v', str(n), '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '19', '-r', str(FPS), '-pix_fmt', 'yuv420p',
            '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-video_track_timescale', '15360', str(o)]
    if r.get('black'):
        ff(['-f', 'lavfi', '-i', f'color=c=black:s={W}x{H}:r={FPS}'] + code)
        return o
    x, y = r.get('x', .5), r.get('y', .5)
    tone = f",scale=in_color_matrix=bt2020:in_range=tv,format=gbrp16le,lut3d=sdr.cube:interp=tetrahedral,scale=out_color_matrix=bt709:out_range=tv" if r['hdr'] else ''
    vf = f"fps={FPS},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}:(iw-ow)*{x}:(ih-oh)*{y}{tone},setsar=1,tpad=stop_mode=clone:stop_duration=0.2,format=yuv420p," \
         "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
    ff(['-ss', str(r['at']), '-t', f'{n / FPS + .2:.3f}', '-i', r['path'], '-an', '-vf', vf] + code, cwd=str(folder))
    return o


def one_sound(r):
    a, b = heard_part(r)
    sec, lead = b - a, a - r['start'] / FPS
    raw = ff(['-ss', f'{r["at"] + lead:.3f}', '-t', f'{sec:.3f}', '-i', r['path'], '-map', '0:a:0', '-ac', '1', '-ar', str(RATE),
              '-af', 'highpass=f=90', '-f', 's16le', '-'])
    d = array.array('h')
    d.frombytes(raw)
    rms = math.sqrt(sum(v * v for v in d[::4]) / max(1, len(d[::4]))) / 32768
    k = min(12.0, 10 ** (SOUND[r['sound']][0] / 20) / max(rms, 1e-5))
    fi, fo = (.06, .2) if r['sound'] == '对白' else (.08, .15)          # 前后都留了气口，慢慢进、慢慢出
    fi, fo, n = int(fi * RATE), int(fo * RATE), len(d)
    top = 30000
    for i in range(n):
        v = d[i] * k * min(1, i / fi, (n - i) / fo)
        d[i] = int(max(-top, min(top, v)))
    return round(a * RATE), d


def loudness(path):
    r = subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-nostats', '-i', str(path), '-af', 'ebur128', '-f', 'null', '-'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    m = re.findall(r'I:\s+(-?[\d.]+) LUFS', r.stderr.decode('utf-8', 'replace'))
    if not m or float(m[-1]) < -60:
        raise Problem('配好的声音几乎听不见，检查一下歌和现场声')
    return float(m[-1])


def cut(job, rows, total, out, music):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        if any(r['hdr'] for r in rows):
            sdr_table(tmp / 'sdr.cube')
        with ThreadPoolExecutor(3) as ex:
            pics = list(ex.map(lambda r: one_picture(r, tmp), rows))
            live = array.array('h', bytes(2 * (round(total / FPS * RATE) + RATE)))
            for at, d in ex.map(one_sound, [r for r in rows if r.get('sound') and r['section'] != 'teaser']):
                live[at:at + len(d)] = d
        (tmp / 'live.raw').write_bytes(live.tobytes())
        (tmp / 'duck.raw').write_bytes(array.array('f', duck(rows, total)).tobytes())
        (tmp / 'list.txt').write_text(''.join(f"file '{p.name}'\n" for p in pics), encoding='utf-8')
        first = float(job['music'].get('first_beat') or 0)
        sec = total / FPS
        mix = (f'[1:a]aresample={RATE},aformat=channel_layouts=stereo,volume=-9dB[m];[2:a]aresample={RATE},pan=stereo|c0=c0|c1=c0[g];[m][g]amultiply[k];'
               f'[3:a]pan=stereo|c0=c0|c1=c0[l];[k][l]amix=inputs=2:duration=longest:normalize=0,atrim=0:{sec:.3f}[a]')
        ff(['-f', 'concat', '-safe', '0', '-i', str(tmp / 'list.txt'), '-ss', f'{first:.3f}', '-t', f'{sec:.3f}', '-i', str(music),
            '-f', 'f32le', '-ar', '100', '-ac', '1', '-i', str(tmp / 'duck.raw'), '-f', 's16le', '-ar', str(RATE), '-ac', '1', '-i', str(tmp / 'live.raw'),
            '-filter_complex', mix, '-map', '[a]', '-c:a', 'pcm_f32le', str(tmp / 'mix.wav')])
        # 整条一起抬高或压低。不用自动响度，它会把让开的音乐又抬回来
        gain = -14 - loudness(tmp / 'mix.wav')
        ff(['-f', 'concat', '-safe', '0', '-i', str(tmp / 'list.txt'), '-i', str(tmp / 'mix.wav'), '-map', '0:v', '-map', '1:a', '-c:v', 'copy',
            '-af', f'volume={gain:.2f}dB,alimiter=limit=0.76:attack=4:release=60:level=disabled', '-c:a', 'aac', '-b:a', '192k', '-t', f'{sec:.3f}',
            '-movflags', '+faststart', str(out / '粗剪.mp4')])


# ---------- 命令 ----------

def work(a, make):
    src = Path(a.job).expanduser().resolve()
    job = json.loads(src.read_text(encoding='utf-8'))
    t = template(job.get('template', ''))
    seen = {}

    def full(f):
        p = Path(f).expanduser()
        return p if p.is_absolute() else src.parent / p

    def info(f):
        if f not in seen:
            seen[f] = probe(full(f)) if full(f).is_file() else None
        return seen[f]
    rows, total, warn = plan(job, t, info)
    for r in rows:
        r.update(path='' if r.get('black') else str(full(r['file'])), hdr=not r.get('black') and seen[r['file']]['hdr'])
    music = job['music'].get('file')
    if music:
        m = info(music)
        need = total / FPS + float(job['music'].get('first_beat') or 0)
        if not m or not m['audio']:
            raise Problem(f'打不开这首歌：{music}')
        if m['sec'] < need and m['sec']:
            raise Problem(f'歌只有 {m["sec"]:.0f} 秒，成片要 {need:.0f} 秒。换长一点的，或者把 length 改成 short')
    elif make:
        raise Problem('还没填歌：music.file')
    out = Path(a.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    (out / '时间表.md').write_text(table(job, t, rows, total, warn), encoding='utf-8')
    (out / '时间字幕.srt').write_text(srt(clocks(rows)), encoding='utf-8')
    (out / '字幕.srt').write_text(srt(captions(rows, job.get('title', ''))), encoding='utf-8')
    for w in warn:
        print('留意：' + w)
    if make:
        cut(job, rows, total, out, full(music))
    print(f'{len(rows)} 镜，{stamp(total)}，放在 {out}：' + '、'.join(['时间表.md', '字幕.srt', '时间字幕.srt'] + (['粗剪.mp4（画面上没有字，字幕另放）'] if make else [])))


def main():
    p = argparse.ArgumentParser(description='根据模板式剪辑')
    s = p.add_subparsers(dest='do', required=True)
    s.add_parser('list', help='有哪些模板')
    b = s.add_parser('beat', help='量一首歌的节拍')
    b.add_argument('song')
    n = s.add_parser('new', help='出一张空的选镜表')
    n.add_argument('template')
    n.add_argument('job')
    n.add_argument('--short', action='store_true', help='一分钟左右的短版')
    for k, h in (('plan', '检查并排时间'), ('cut', '排时间并出粗剪')):
        c = s.add_parser(k, help=h)
        c.add_argument('job')
        c.add_argument('--out', required=True)
    a = p.parse_args()
    try:
        if a.do == 'list':
            for f in sorted(HOME.glob('*.json')):
                t = json.loads(f.read_text(encoding='utf-8'))
                sec = [sum(x['bars'][k] for x in t['sections']) * t['beats_per_bar'] * 60 / (sum(t['music']['bpm']) / 2) for k in ('short', 'standard')]
                print(f'{t["id"]}  「{t["name"]}」 约 {sec[0]:.0f} 秒或 {sec[1]:.0f} 秒\n  {t["pitch"]}\n  配歌：{t["music"].get("song", "自己挑")}\n  适合：{"；".join(t["fit"])}\n  不适合：{"；".join(t["not_fit"])}')
        elif a.do == 'beat':
            bpm, first, sure = beat_of(Path(a.song).expanduser())
            print(json.dumps(dict(bpm=bpm, first_beat=first)))
            print(f'第一拍在 {first} 秒，每拍 {60 / bpm:.3f} 秒。' + ('' if sure > .15 else '这首不太好认，') +
                  f'跟着歌数一遍再用。听起来快一倍或慢一倍，就换成 {bpm / 2:g} 或 {bpm * 2:g}。')
        elif a.do == 'new':
            f = Path(a.job).expanduser()
            if f.exists():
                raise Problem(f'已经有这个文件了，换个名字：{f}')
            t = template(a.template)
            f.write_text(json.dumps(blank(t, a.short), ensure_ascii=False, indent=1), encoding='utf-8')
            print(f'空表写好了：{f}')
        else:
            work(a, a.do == 'cut')
    except Problem as e:
        sys.exit('先处理这些：\n' + '\n'.join('- ' + x for x in str(e).split('\n')))
    except FileNotFoundError as e:
        sys.exit('没有找到 ffmpeg，先装上' if e.filename in ('ffmpeg', 'ffprobe') else f'找不到文件：{e.filename}')


if __name__ == '__main__':
    main()
