#!/usr/bin/env python3
"""根据模板式剪辑：量歌的节拍 → 出一张空的选镜表 → 检查并排出每一镜的时间 → 出一条粗剪。

  python3 template.py list                                  有哪些模板，自带哪几首歌
  python3 template.py beat 歌.mp3                            量 BPM 和第一拍
  python3 template.py new one-day 选镜表.json [--short]       出一张空表，照着填
  python3 template.py plan 选镜表.json --out 文件夹            检查，排时间，出 时间表.md 和 字幕.srt
  python3 template.py cut 选镜表.json --out 文件夹             同上，再出一条竖屏粗剪，配好音乐和字
                                                           加 --preview 先出小尺寸看节奏，加 --no-text 画面上不放字

需要 Python 3.8+ 和 ffmpeg。只在本机读素材，不改动、不上传。自带的歌可以随便用；换成你自己的歌，发布前确认能用。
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

sys.dont_write_bytecode = True                         # 不在 Skill 文件夹里留缓存
import ink
from footage import parse_time

MUSIC = Path(__file__).resolve().parents[1] / 'music'
MINE = MUSIC / '我的'                                     # 用户自己的歌放这里，不进仓库
HOME = Path(__file__).resolve().parents[1] / 'templates'
FPS, RATE, W, H = 30, 48000, 1080, 1920
SOUND = {                 # 声音类型：这一条的目标响度，音乐让开多少分贝
    '对白': (-18, 16), '回应': (-20, 12), '动作': (-23, 12), '环境': (-29, 6)}
TYPES = {'旅行': 3.0, '日常': 4.0, '陪伴': 4.0, '运动': 1.5}      # 没说话的镜头，没写停几秒时停多久
ASK = {'surprise': '哪一刻最意外？', 'feeling': '哪一刻最有感觉？'}
SKIP = '跳过'
SONG = -17                  # 没人说话时音乐多响。歌有响有轻，先量再压到这里，和人声的比例才稳
QUIET = 40                 # 写了 quiet 的那一镜，音乐退到几乎听不见
BEFORE = .2                # 开口前留多久
TAIL = .3                  # 一句话说完以后，再留这么久
FAST = ['-hwaccel', 'videotoolbox'] if sys.platform == 'darwin' else []        # 苹果电脑用显卡解码，画面一模一样，处理器少忙好几倍
SLACK = 30                 # 分钟。主事拍完再回头看近处，差这么多不算倒着走
HELP = {
    'line': '对白清单里的编号，一镜里连着几句就写 [4, 5, 6]。写了它，file、at、keep、sound、say、clock 都不用填', 'file': '哪条素材。写全路径，或者从这张表所在的文件夹算起', 'at': '从素材的第几秒开始用', 'event': '这是哪件事，两三个字。必填',
    'why': '为什么选它。必填', 'clock': '几点，比如 07:20。正片第一镜必填；空着就是和上一镜同一个时间', 'sound': '要留的现场声：对白、回应、动作、环境。不留就空着',
    'keep': '那句话在这一镜里从第几秒到第几秒，比如 [0.2, 2.6]，从 at 算起。对白必填', 'hold': '这一镜最少停几秒，动作慢的填上。不填就由脚本分', 'most': '这一镜最多停几秒，后面有遮挡、晃动的填上',
    'bars': '写在表头。某一段装不下或者撑不满，改这一段几小节，比如 {"end": 3}',
    'say': '字幕，一句一条，15 个字以内', 'text': '预告里那个瞬间的字，两到四个字。「点题」那一镜不用写，会放片名', 'quiet': '写 true，这一镜音乐停下来，全片一两次。别给最后一镜，后面没有时间让音乐回来', 'up': '写 true，这一镜的字挪到上面。下面有脸或者有手的时候用', 'x、y': '横屏裁成竖屏时人在哪里，0 到 1，不填是正中间'}


FIELDS = {'section', 'role', 'line', 'file', 'at', 'event', 'why', 'clock', 'sound', 'keep', 'tail', 'hold', 'most', 'say', 'text', 'quiet', 'up', 'x', 'y'}


class Problem(Exception):
    pass


def up1(x):
    """说「还差几秒」时往上取，不说「差 0.0 秒」。"""
    return f'{math.ceil(round(x, 4) * 10) / 10:.1f}'


def strangers(s, known):
    """栏位名写错了要说，不然写了等于没写。中文名的栏位当备注，不管。"""
    return [k for k in s if k.isascii() and k not in known]


def right_type(job):
    """先认清类型，还要用户点过头。"""
    if job.get('type') not in TYPES:
        yield '第一条：先认清类型。type 写旅行、日常、陪伴、运动里的一个'
    if not str(job.get('type_ok') or '').strip():
        yield '第一条：类型还没跟用户确认。说出你的判断和依据，把他的原话写进 type_ok'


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


def songs():
    f = MUSIC / 'songs.json'
    return json.loads(f.read_text(encoding='utf-8')) if f.is_file() else []


def song_path(name, base):
    """歌写成「自带:funky-pop」「我的/歌.mp3」就用 music 文件夹里的；别的当路径，从表所在的文件夹算起。"""
    if name.startswith(('自带:', '自带：')):
        one = next((x for x in songs() if x['id'] == name[3:].strip()), None)
        if one is None:
            raise Problem(f'没有叫 {name[3:]} 的自带歌。现有：' + '、'.join(x['id'] for x in songs()))
        return MUSIC / one['file']
    p = Path(name).expanduser()
    p = p if p.is_absolute() else Path(base) / p
    return next((q for q in (p, MUSIC / name, MUSIC / p.name) if q.is_file()), p)


def built_in(music):
    """自带的歌，拍子量好了，不用用户抄。"""
    if str(music.get('file') or '').startswith(('自带:', '自带：')):
        one = next((x for x in songs() if x['id'] == music['file'][3:].strip()), None)
        if one:
            music.update(bpm=one['bpm'], first_beat=one['first_beat'])


def my_songs():
    return sorted(f for f in MINE.iterdir() if f.suffix.lower() in ('.mp3', '.m4a', '.wav', '.flac', '.aac', '.ogg')) if MINE.is_dir() else []


def right_song(t):
    """模板原来配的那首歌，用户自己有就找出来。认文件名。"""
    key = t['music'].get('match', '')
    return next((f for f in my_songs() if key and key in re.sub(r'[\W_]+', '', f.stem.lower())), None)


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
    mine = next((x for x in songs() if t['music']['bpm'][0] <= x['bpm'] <= t['music']['bpm'][1]), None)
    shots, tips, beat = [], [], 60 / (sum(t['music']['bpm']) / 2)
    for s in t['sections']:
        roles = list(s['roles'])
        long = s['bars']['short' if short else 'standard'] * t['beats_per_bar'] * 60 / t['music']['bpm'][0]
        rows = min(s['shots'][1], max(s['shots'][0], len(roles), math.ceil(long / (s['seconds'][1] * .7))))      # 照着填满，就撑得满这一段
        while len(roles) < rows:
            roles.insert(len(s['roles']) // 2, '过程')
        tips.append(f'{s["name"]}（{s["id"]}）：{s["shots"][0]}–{s["shots"][1]} 镜，一共 {s["bars"]["short" if short else "standard"] * t["beats_per_bar"] * beat:.1f} 秒左右{"（写了 goodbye 的话，其中 0.9 秒留给黑底字）" if s["id"] == "end" else ""}，单镜 {s["seconds"][0]:g}–{s["seconds"][1]:g} 秒，' +
                    ('这一段不能少' if s.get('must') else '没拍到就把这几行都删掉'))
        for r in roles:
            one = dict(section=s['id'], role=r, file='', at=0, event='', why='')
            if s['id'] == 'teaser':
                one['text'] = ''
            else:
                one = dict(section=s['id'], role=r, line='', file='', at=0, event='', why='')
                one.update(clock='', sound='', keep=[], hold=0, say=[])
            shots.append(one)
    return dict(怎么填=HELP, 配歌=f'{t["music"].get("song", "")} {t["music"]["note"]}'.strip(), 每段多长=tips, template=t['id'], type='', type_ok='', length='short' if short else 'standard', title='', goodbye='',
                answers={k: '' for k in ASK}, lines='对白/对白.json', music=dict(file='自带:' + mine['id'], bpm=mine['bpm'], first_beat=mine['first_beat']) if mine else dict(file='', bpm=0, first_beat=0), shots=shots)


# ---------- 对白 ----------

def before(x, data):
    """这一句从第几秒进：开口前留一点，但不带上前一句的尾巴。"""
    last = max([y['b'] for y in data['lines'] if y['file'] == x['file'] and y['n'] != x['n'] and y['b'] <= x['a'] + .05] or [-9])
    return round(max(0, x['a'] - BEFORE, min((last + x['a']) / 2, x['a'] - .05)), 2)


def after(x, data, end):
    """这一句到第几秒出：说完多留一点，但不带进下一句。两句挨得近，就在中间断开。"""
    first = min([y['a'] for y in data['lines'] if y['file'] == x['file'] and y['n'] != x['n'] and y['a'] >= x['b'] - .05] or [9e9])
    return round(min(end, x['b'] + TAIL, max((first + x['b']) / 2, x['b'] + .05)), 2)


def neat(text):
    """画面上的字：逗号句号换成空一格，问号叹号留着。"""
    return re.sub(r'\s*[，。；]\s*', ' ', str(text)).strip()


def split(text, most=15):
    """一句太长就按停顿断开，一屏一行。"""
    out = []
    for piece in [p for p in re.split(r'(?<=[，。！？,!?；;])\s*', text) if p.strip()]:
        piece = piece.strip().rstrip('，。,；;')
        if re.search(r'[\u4e00-\u9fff]', piece):
            k = -(-len(piece) // most)
            size = -(-len(piece) // max(1, k))
            new = [piece[i:i + size] for i in range(0, len(piece), size)]
        else:
            new, line = [], ''
            for w in piece.split():
                if line and len(line) + len(w) > most * 2:
                    new.append(line)
                    line = ''
                line = (line + ' ' + w).strip()
            new.append(line)
        for t in new:
            if out and len(out[-1]) + len(t) + 1 <= most and re.search(r'[\u4e00-\u9fff]', t):
                out[-1] += ('' if out[-1][-1] in '！？!?' else ' ') + t
            else:
                out.append(t)
    return out or [text]


def from_lines(job, data):
    """镜头里写了 line（对白清单的编号，可以一次写几句），素材、进出点、字幕、时间都从对白.json 里带出来。"""
    by, bad, warn = {x['n']: x for x in data['lines']}, [], []
    for n, s in enumerate(job['shots'], 1):
        want = s.get('line')
        if want in (None, '', []):
            continue
        want = want if isinstance(want, list) else [want]
        if [k for k in want if k not in by]:
            bad.append(f'第 {n} 镜的 line 写错了，清单里没有 ' + '、'.join(str(k) for k in want if k not in by))
            continue
        xs = sorted((by[k] for k in want), key=lambda x: x['a'])
        if len({x['file'] for x in xs}) > 1:
            bad.append(f'第 {n} 镜的几句话不在同一条素材里，拆成几镜')
            continue
        at = before(xs[0], data)
        if s.get('at') or s.get('keep'):
            warn.append(f'第 {n} 镜写了 line，它的 at、keep 不算数，按那句话的起止来。想自己定，就把 line 去掉，写 file')
        s.update(tail=round(after(xs[-1], data, 9e9) - xs[-1]['b'], 2), file=xs[0]['file'], at=at, keep=[round(xs[0]['a'] - at, 2), round(xs[-1]['b'] - at, 2)], sound='对白', clock=s.get('clock') or xs[0]['clock'])
        if not s.get('say'):
            s['say'] = []
            for x in xs:
                part = split(x['text'])
                for i, p in enumerate(part):
                    s['say'].append(dict(text=p, at=round(x['a'] - at + (x['b'] - x['a']) * i / len(part), 2)))
    if bad:
        raise Problem('\n'.join(bad))
    return warn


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
    bad, warn, rows = list(right_type(job)), [], []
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
        if strangers(s, FIELDS):
            bad.append(f'第 {n} 镜有不认识的栏位：{"、".join(strangers(s, FIELDS))}。是不是写错了')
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
        own = (job.get('bars') or {}).get(sec['id'])
        many = int(own or sec['bars'][length])
        if own and not 1 <= many <= 32:
            bad.append(f'表头的 bars 里，{name}写 1 到 32 小节')
            many = sec['bars'][length]
        bars += many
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
        low, high, most, heavy, ok = [], [], [], [], True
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
            nxt = [float(x.get('at') or 0) for x in job['shots'] if x is not s and x.get('file') == f and (x.get('section') == 'teaser') == (sec['id'] == 'teaser')]
            room = min([have] + [int((x - at) * FPS + 1e-6) for x in nxt if x > at + .05])      # 同一条素材后面还要用，停在那之前
            need = float(s.get('hold') or 0)
            lines = [dict(text=x) if isinstance(x, str) else x for x in s.get('say') or []]
            keep = s.get('keep')
            if keep:
                if not 0 <= keep[0] < keep[1]:
                    bad.append(f'{me}的 keep 写反了')
                need = max(need, keep[1], min(keep[1] + s.get('tail', TAIL), room / FPS))
                if s.get('sound') == '对白' and keep[0] < .15 and at >= .2 and not s.get('line'):
                    warn.append(f'{me}一开头就在说话，听着会像少了半个字。at 往前挪 0.2 秒，keep 跟着加 0.2')
            elif s.get('sound') == '对白':
                bad.append(f'{me}是对白，写上 keep：这句话在镜头里从第几秒到第几秒，免得把话剪断')
            l = max(round(sec['seconds'][0] * FPS), math.ceil(need * FPS - 1e-6))
            h = max(l, min(room, round(sec['seconds'][1] * FPS)))
            if sec['id'] == 'teaser' and s.get('role') == '点题':     # 片名至少看两拍
                l = max(l, round(2 * beat * FPS))
                h = max(l, h)
            if have < l:
                bad.append(f'{me}从 {at:g} 秒起只剩 {max(0, have) / FPS:.1f} 秒，要 {l / FPS:.1f} 秒，差 {(l - have) / FPS:.1f} 秒')
                ok = False
            if s.get('most'):
                room = min(room, max(l, round(float(s['most']) * FPS)))
                h = min(h, room)
            low.append(l)
            high.append(h)
            most.append(max(l, min(room, round(h * 1.25))))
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
                    if k < last - SLACK and not when:                            # 文件里有时间的，下面按文件的查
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
        if sum(high) < b - a:                                                   # 差一点点，每镜多停一会儿就够了
            high = most
        got = share(b - a, low, high, heavy)
        if got is None:
            if sum(low) > b - a:
                bad.append(f'{name}只有 {(b - a) / FPS:.1f} 秒，选的话和动作要 {sum(low) / FPS:.1f} 秒，多了 {up1((sum(low) - b + a) / FPS)} 秒。拿掉一镜，把一句话挪到别的段，或者在表头写 "bars": {{"{sec["id"]}": {many + math.ceil((sum(low) - b + a) / FPS / beat / t["beats_per_bar"])}}}，让这一段长一点')
            else:
                bad.append(f'{name}有 {(b - a) / FPS:.1f} 秒，现在的镜头最多撑 {sum(high) / FPS:.1f} 秒，还差 {up1((b - a - sum(high)) / FPS)} 秒。再补一两镜，换长一点的，或者在表头写 "bars": {{"{sec["id"]}": {max(1, many - math.ceil((b - a - sum(high)) / FPS / beat / t["beats_per_bar"]))}}}，让这一段短一点')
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


def lines(rows, title):
    return [dict(x, line=neat(x['line'])) for x in all_lines(rows, title)]


def all_lines(rows, title):
    """每一句字：从第几帧到第几帧、写什么、是哪一种（正文、预告的词、片名、告别）、放不放上面。"""
    out = []
    for r in rows:
        a, b = r['start'], r['end']
        kind = 'bye' if r.get('black') else 'say'
        if r['section'] == 'teaser':
            big = r['role'] == '点题'
            text = title if big else r.get('text', '')
            if text:
                out.append(dict(start=a, end=b, line=text, kind='title' if big else 'word', up=bool(r.get('up'))))
            continue
        say = [dict(text=x) if isinstance(x, str) else x for x in r.get('say') or []]
        if not say and r.get('text'):
            say = [dict(text=r['text'])]
        for i, x in enumerate(say):
            p = a + round(x.get('at', (r.get('keep') or [0])[0] if i == 0 else (b - a) / FPS * i / len(say)) * FPS)
            q = a + round(say[i + 1]['at'] * FPS) if i + 1 < len(say) and 'at' in say[i + 1] else \
                a + round((b - a) * (i + 1) / len(say)) if i + 1 < len(say) else b
            out.append(dict(start=max(a, min(p, b - 1)), end=min(max(q, p + 1), b), line=x['text'], kind=kind, up=bool(r.get('up'))))
    return out


def captions(rows, title):
    return [(x['start'], x['end'], x['line']) for x in lines(rows, title)]


def on_screen(rows, title):
    """画面上每一刻的字：正文和时间叠在一起，按先后排好，不重叠。"""
    ups = [(r['start'], r['end']) for r in rows if r.get('up')]
    return stack(lines(rows, title), clocks(rows), ups)


def stack(say, when, ups=()):
    """把时间叠到字的上面。时间和那句话一起出来，免得时间先在下面，话一出来又被顶上去。"""
    say, on = sorted(say, key=lambda x: x['start']), []
    for a, b, t in when:
        now = next((x for x in say if x['start'] <= a < x['end']), None)
        soon = next((x for x in say if a < x['start'] < b), None)
        if now is None and soon:
            a, b = (a, soon['start']) if soon['start'] - a >= FPS else (soon['start'], min(soon['end'], soon['start'] + b - a))
        elif now and now['end'] < b and not any(x['start'] == now['end'] for x in say) and now['end'] - a >= FPS * .8:
            b = now['end']
        if on:
            on[-1] = (on[-1][0], min(on[-1][1], a), on[-1][2])
        on.append((a, b, t))
    when = on
    cuts = sorted({x[k] for x in say for k in ('start', 'end')} | {t for c in when for t in c[:2]})
    out = []
    for a, b in zip(cuts, cuts[1:]):
        x = next((x for x in say if x['start'] <= a and b <= x['end']), None)
        c = next((c[2] for c in when if c[0] <= a and b <= c[1]), '')
        if not x and not c:
            continue
        one = dict(x or dict(line='', kind='say', up=any(p <= a < q for p, q in ups)), start=a, end=b, clock=c)
        if out and out[-1]['end'] == a and all(out[-1].get(k) == one.get(k) for k in ('line', 'clock', 'kind', 'up', 'under')):
            out[-1]['end'] = b
        else:
            out.append(one)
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

def duck(rows, total, song=None):
    """音乐的音量曲线，每秒 100 个点：有人说话前 0.3 秒让开，说完 0.6 秒内回来。song 是这首歌还能放几秒。"""
    g = [0.0] * (int(total / FPS * 100) + 2)
    for r in rows:
        if r.get('sound') and r.get('section') != 'teaser':
            a, b = heard_part(r)
            d = QUIET if r.get('quiet') else SOUND[r['sound']][1]
            for i in range(max(0, int(a * 100) - 30), min(len(g), int(b * 100) + 61)):
                x = i / 100
                k = min(1, (x - a + .3) / .3) if x < a else 1 if x <= b else max(0, 1 - (x - b) / .6)
                g[i] = max(g[i], d * k)
    end = min(total / FPS, song or 1e9)
    return [10 ** (-d / 20) * min(1, max(0, end - i / 100) / 1.6) for i, d in enumerate(g)]


def heard_part(r):
    a, b = r['start'] / FPS, r['end'] / FPS
    if r.get('keep'):
        return max(a, a + r['keep'][0] - .1), min(b, a + r['keep'][1] + r.get('tail', TAIL))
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
    ff(FAST + ['-ss', str(r['at']), '-t', f'{n / FPS + .2:.3f}', '-i', r['path'], '-an', '-vf', vf] + code, cwd=str(folder))
    return o


def one_sound(r):
    a, b = heard_part(r)
    sec, lead = b - a, a - r['start'] / FPS
    path, at = r.get('voice') or (r['path'], r['at'])                       # 声音可以来自另一条素材
    raw = ff(['-ss', f'{at + lead:.3f}', '-t', f'{sec:.3f}', '-i', path, '-map', '0:a:0', '-ac', '1', '-ar', str(RATE),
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


def sheet(film, out, rows):
    """成片每一镜截一张，长的截两三张，拼成一张图。字有没有挡脸、画面对不对，看这一张就知道大概。"""
    at = []
    for r in rows:
        n = r['end'] - r['start']
        k = min(3, 1 + n // (3 * FPS))
        at += [r['start'] + int(n * (i + .5) / k) for i in range(k)]
    ff(['-i', str(film), '-vf', f"select='{'+'.join(f'eq(n,{x})' for x in at)}',setpts=N/{FPS}/TB,scale=180:-2,tile=10x{-(-len(at) // 10)}:padding=4", '-frames:v', '1', '-update', '1', '-q:v', '4', str(out)])
    return len(at)


def cut(job, rows, total, out, music, cues=(), sounds=None, song=None):
    """rows 是画面，sounds 是要留的声音（不给就从 rows 里找），cues 是画面上的字。返回字是怎么放上去的。"""
    sounds = [r for r in rows if r.get('sound') and r.get('section') != 'teaser'] if sounds is None else sounds
    film = out / '粗剪.mp4'
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        if any(r.get('hdr') for r in rows):
            sdr_table(tmp / 'sdr.cube')
        with ThreadPoolExecutor(3) as ex:
            pics = list(ex.map(lambda r: one_picture(r, tmp), rows))
            live = array.array('h', bytes(2 * (round(total / FPS * RATE) + RATE)))
            for at, d in ex.map(one_sound, sounds):                          # 两句挨得近，声音叠在一起，不互相盖掉
                for i in range(min(len(d), len(live) - at)):
                    v = live[at + i]
                    live[at + i] = d[i] if not v else max(-32000, min(32000, v + d[i]))
        (tmp / 'live.raw').write_bytes(live.tobytes())
        (tmp / 'duck.raw').write_bytes(array.array('f', duck(sounds, total, song)).tobytes())
        (tmp / 'list.txt').write_text(''.join(f"file '{p.name}'\n" for p in pics), encoding='utf-8')
        first = float(job['music'].get('first_beat') or 0) if music else 0
        sec, level = total / FPS, SONG - loudness(music) if music else 0
        tune = ['-ss', f'{first:.3f}', '-t', f'{sec:.3f}', '-i', str(music)] if music else ['-f', 'lavfi', '-t', f'{sec:.3f}', '-i', f'anullsrc=r={RATE}:cl=stereo']
        mix = (f'[0:a]aresample={RATE},aformat=channel_layouts=stereo,volume={level:.2f}dB,apad=whole_dur={sec:.3f}[m];[1:a]aresample={RATE},pan=stereo|c0=c0|c1=c0[g];[m][g]amultiply[k];'
               f'[2:a]pan=stereo|c0=c0|c1=c0[l];[k][l]amix=inputs=2:duration=longest:normalize=0,atrim=0:{sec:.3f}[a]')
        ff(tune + ['-f', 'f32le', '-ar', '100', '-ac', '1', '-i', str(tmp / 'duck.raw'), '-f', 's16le', '-ar', str(RATE), '-ac', '1', '-i', str(tmp / 'live.raw'),
                   '-filter_complex', mix, '-map', '[a]', '-c:a', 'pcm_f32le', str(tmp / 'mix.wav')])
        # 整条一起抬高或压低。不用自动响度，它会把让开的音乐又抬回来
        gain = -14 - loudness(tmp / 'mix.wav')
        sound = ['-c:a', 'aac', '-b:a', '192k', '-t', f'{sec:.3f}', '-movflags', '+faststart', str(film)]
        level = f'volume={gain:.2f}dB,alimiter=limit=0.76:attack=4:release=60:level=disabled'
        base = ['-f', 'concat', '-safe', '0', '-i', str(tmp / 'list.txt'), '-i', str(tmp / 'mix.wav')]
        text = ink.track(cues, tmp, W, total, FPS) if cues else None
        if text:
            ff(base + ['-framerate', '1', '-start_number', '0', '-i', str(text[0]), '-filter_complex',
                       f"[2:v]settb=1/{FPS},setpts='{text[1]}',fps={FPS}:start_time=0,format=rgba[t];[0:v][t]overlay=x=0:y='{text[2]}':eof_action=repeat:format=yuv420,format=yuv420p[v];[1:a]{level}[a]",
                       '-map', '[v]', '-map', '[a]', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-r', str(FPS), '-colorspace', 'bt709',
                       '-color_primaries', 'bt709', '-color_trc', 'bt709', '-frames:v', str(total)] + sound)
            return '字已经在画面上'
        if cues:                                                             # 画不了字：放成可以开关的字幕轨
            both = [(c['start'], c['end'], '\n'.join(x for x in ('● ' + c['clock'] if c['clock'] else '', c['line']) if x)) for c in cues]
            (tmp / 'all.srt').write_text(srt(both), encoding='utf-8')
            ff(base + ['-i', str(tmp / 'all.srt'), '-map', '0:v', '-map', '1:a', '-map', '2:s', '-c:v', 'copy', '-c:s', 'mov_text', '-disposition:s:0', 'default', '-af', level] + sound)
            return '这台电脑画不了字（没有 Chrome、Edge，也没有 Pillow），字放成了可以开关的字幕轨，要在播放器里打开'
        ff(base + ['-map', '0:v', '-map', '1:a', '-c:v', 'copy', '-af', level] + sound)
        return '画面上没有字'


# ---------- 命令 ----------

def size(small):
    """先看节奏的时候出一半大小，快三四倍。"""
    global W, H
    if small:
        W, H = 540, 960


def work(a, make):
    src = Path(a.job).expanduser().resolve()
    job = json.loads(src.read_text(encoding='utf-8'))
    t = template(job.get('template', ''))
    built_in(job['music'])
    seen = {}

    def full(f):
        p = Path(f).expanduser()
        return p if p.is_absolute() else src.parent / p

    def info(f):
        if f not in seen:
            seen[f] = probe(full(f)) if full(f).is_file() else None
        return seen[f]
    more = []
    if any(s.get('line') not in (None, '', []) for s in job['shots']):
        listed = Path(job.get('lines') or '对白/对白.json').expanduser()
        listed = listed if listed.is_absolute() else src.parent / listed
        if not listed.is_file():
            raise Problem(f'镜头里写了 line，可是找不到 {listed}。先跑 listen.py，再把它的位置写进 lines')
        more = from_lines(job, json.loads(listed.read_text(encoding='utf-8')))
    rows, total, warn = plan(job, t, info)
    warn = more + warn
    for r in rows:
        r.update(path='' if r.get('black') else str(full(r['file'])), hdr=not r.get('black') and seen[r['file']]['hdr'])
    music = job['music'].get('file')
    if music:
        tune = song_path(music, src.parent)
        m = probe(tune) if tune.is_file() else None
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
    note = ''
    if make:
        size(getattr(a, 'preview', False))
        note = cut(job, rows, total, out, tune, [] if getattr(a, 'no_text', False) else on_screen(rows, job.get('title', '')))
    print(f'{len(rows)} 镜，{stamp(total)}，放在 {out}：' + '、'.join(['时间表.md', '字幕.srt', '时间字幕.srt'] + ([f'粗剪.mp4（{note}）', f'看片.jpg（{sheet(out / "粗剪.mp4", out / "看片.jpg", rows)} 格，每一镜都有，从左到右）'] if make else [])))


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
        if k == 'cut':
            c.add_argument('--preview', action='store_true', help='先出 540×960 的小样，看节奏用')
            c.add_argument('--no-text', action='store_true', help='画面上不放字，字幕只出单独的文件')
    a = p.parse_args()
    try:
        if a.do == 'list':
            for f in sorted(HOME.glob('*.json')):
                t = json.loads(f.read_text(encoding='utf-8'))
                sec = [sum(x['bars'][k] for x in t['sections']) * t['beats_per_bar'] * 60 / (sum(t['music']['bpm']) / 2) for k in ('short', 'standard')]
                print(f'{t["id"]}  「{t["name"]}」 约 {sec[0]:.0f} 秒或 {sec[1]:.0f} 秒\n  {t["pitch"]}\n  配歌：{t["music"].get("song", "自己挑")}\n  适合：{"；".join(t["fit"])}\n  不适合：{"；".join(t["not_fit"])}')
            if songs():
                print('自带的歌（随便用，不用署名）。换歌只改 music.file，拍子会自动带上：')
                for x in songs():
                    print(f'  自带:{x["id"]}  {x["name"]} · {x["artist"]} · {x["bpm"]:g} BPM · {x["sec"]:.0f} 秒 · {x["genre"]}')
            print('你自己的歌：' + ('、'.join('我的/' + f.name for f in my_songs()) or f'还没有。放进 {MINE} 就能用'))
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
            job, own = blank(t, a.short), right_song(t)
            if own:
                bpm, first, _ = beat_of(own)
                job['music'] = dict(file='我的/' + own.name, bpm=bpm, first_beat=first)
            f.write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding='utf-8')
            print(f'空表写好了：{f}\n配的歌：{job["music"]["file"] or "还没有"}' + ('，就是这个模板原来那首' if own else f'。原来那首是 {t["music"]["song"]}，你有的话放进 {MINE}，再出一次表' if t['music'].get('song') else ''))
        else:
            work(a, a.do == 'cut')
    except Problem as e:
        sys.exit('先处理这些：\n' + '\n'.join('- ' + x for x in str(e).split('\n')))
    except FileNotFoundError as e:
        sys.exit('没有找到 ffmpeg，先装上' if e.filename in ('ffmpeg', 'ffprobe') else f'找不到文件：{e.filename}')


if __name__ == '__main__':
    main()
