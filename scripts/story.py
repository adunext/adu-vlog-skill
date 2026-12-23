#!/usr/bin/env python3
"""根据经验剪辑：挑好的对白 → 故事表 → 按四条规矩检查 → 时间表 → 一条粗剪。

  python3 story.py new 对白/对白.json 故事表.json --pick 1,2,4,5     把用户挑的句子排进一张故事表
  python3 story.py plan 故事表.json --out 成片                       检查，出 时间表.md 和 字幕.srt
  python3 story.py cut 故事表.json --out 成片                        同上，再出一条竖屏粗剪
                                                                   加 --preview 先出小尺寸，加 --no-text 画面上不放字

四条规矩写死在检查里：类型没跟用户确认过、对白没挑过、卡点超过三成、那两个问题没问过，都不往下走。
字幕里出现素材和用户都没说过的话，也不往下走。
"""
import argparse
import difflib
import json
import re
import sys
from datetime import timedelta
from pathlib import Path

sys.dont_write_bytecode = True
import template as T

FPS, split = T.FPS, T.split
PARTS = ('开场', '起因', '小事', '转折', '落点')
TYPES = T.TYPES
FIELDS = {'part', 'line', 'file', 'at', 'sec', 'why', 'cover', 'say', 'sound', 'quiet', 'pace', 'x', 'y', 'up', 'clock', 'note'}
CARD, GAP = .3, 8                                                        # 卡点最多占多少；两段卡点之间至少隔几秒
EMPTY = {
    '起因': '这次为什么出发？出发前以为会怎样？',
    '小事': '路上有没有搞砸的事？旁边的人说了什么、做了什么？',
    '转折': '哪一刻最意外？那一下之前，发生了什么？',
    '落点': '跟朋友说这趟，会说哪一句？'}
HELP = {
    'type': '旅行、日常、陪伴、运动，四选一。先说你的判断和依据', 'type_ok': '用户确认类型时的原话。没确认过就空着，plan 会拦',
    'story': '一句话讲完这条片子。写不出来，说明故事线还没理清', 'answers': '两个必问的问题，填用户的原话；他不想答就写「跳过」',
    'told': '用户另外说过的话，一句一条。没拍到的事，只能照这里的话写成字幕', 'asks_ok': '清单里那几处像有故事的空镜，用户怎么说的。问过了就写上，不再提醒',
    'shots': {
        'part': '开场、起因、小事、转折、落点。开场可以没有，其余四格不能空', 'line': '对白清单里的编号。写了它，素材、进出点、字幕、现场声都会自动带出来',
        'file、at、sec': '没有对白的镜头：哪条素材、从第几秒开始、停几秒。动作要做完，话要说完', 'why': '为什么选它。必填',
        'cover': '这句话太长、想盖别的画面，就写在这里：[{"file": "", "at": 0, "sec": 2}]。先看见说话的人，再盖',
        'say': '字幕。对白不用写，会自动带；用户改过错字，就写改过的', 'sound': '没有对白的镜头要留的现场声：回应、动作、环境。不留就空着',
        'quiet': '写 true，这一镜音乐停下来，只留现场声。转折那一刻用', 'pace': '写「卡点」，这一镜跟着拍子切，不留现场声。只给赶路、抵达、换天、运动、释放',
        'x、y': '横屏裁成竖屏时人在哪里，0 到 1，不填是正中间', 'up': '写 true，这一镜的字放到上面，下面有脸或者有手的时候用',
        'note': '没人说话的镜头，想写一句旁注就写这里，15 个字以内。只写画面里看得见的事，不写感受和情节',
        'clock': '写 true，这一镜开头出现拍摄时间，比如 ● 07:20。换了时候、换了地方才写。也可以自己写「傍晚」'}}


def plain(s):
    return re.sub(r'[\W_]+', '', str(s)).lower()


def said(text, pool):
    """这句话有没有人说过：整句在里面，或者只差几个错字。"""
    t = plain(text)
    if not t:
        return True
    for p in map(plain, pool):
        if not p:
            continue
        if t in p:
            return True
        m = difflib.SequenceMatcher(None, t, p, autojunk=False)
        if len(p) <= len(t) * 1.6 and m.ratio() >= .6:
            return True
        if len(p) > len(t) * 1.6 and sum(b.size for b in m.get_matching_blocks() if b.size > 1) >= len(t) * .8:
            return True
    return False


# ---------- 空的故事表 ----------

def numbers(s, data):
    if not s:
        return [x['n'] for x in data['lines'] if not x['doubt']]
    out = []
    for x in re.split(r'[,，、\s]+', s.strip()):
        a, _, b = x.partition('-')
        if not a.isdigit() or b and not b.isdigit():
            raise T.Problem(f'编号看不懂：{x}。写成 1,2,4 或者 3-6')
        out += range(int(a), int(b or a) + 1)
    have = {x['n'] for x in data['lines']}
    if set(out) - have:
        raise T.Problem('清单里没有这几句：' + '、'.join(map(str, sorted(set(out) - have))))
    return sorted(set(out))


def blank(data, picks, source, kind=''):
    by = {x['n']: x for x in data['lines']}
    shots = []
    for i, n in enumerate(picks):
        part = '起因' if i == 0 else '落点' if i == len(picks) - 1 else '小事'          # 只是按先后摆一下，转折要自己挑出来
        shots.append(dict(part=part, line=n, 原话=by[n]['text'], 几点=by[n]['clock'], why=''))
    if not shots:                                                            # 没人说话：先给四格空的，照着填画面
        shots = [dict(part=p, file='', at=0, sec=0, sound='', say='', why='') for p in PARTS[1:]]
    song = next(iter(T.songs()), None)
    return dict(怎么填=HELP, type=kind, type_ok='', story='', title='', goodbye='', answers={k: '' for k in T.ASK}, told=[], asks_ok='',
                music=dict(file='自带:' + song['id'], bpm=song['bpm'], first_beat=song['first_beat']) if song else dict(file='', bpm=0, first_beat=0),
                lines=source, shots=shots)


# ---------- 检查和排时间 ----------

def plan(job, data, info):
    """→ (画面, 声音, 总帧数, 提醒, 卡点占多少)。有不对的地方抛 Problem，一次说全。"""
    bad, warn, by = [], [], {x['n']: x for x in data['lines']}
    kind = job.get('type')
    bad += T.right_type(job)
    for k, q in T.ASK.items():
        if not str(job.get('answers', {}).get(k) or '').strip():
            bad.append(f'第四条：还没问用户「{q}」。问完把原话写进 answers.{k}；他不想答就写「{T.SKIP}」')
    if len(plain(job.get('story'))) < 6:
        bad.append('story 空着。用一句话讲出这条片子的故事，讲不出来就先别剪')
    if len(job.get('title') or '') > 10:
        bad.append('片名太长，10 个字以内')
    shots = job.get('shots') or []
    where = [PARTS.index(s['part']) if s.get('part') in PARTS else -1 for s in shots]
    for n, w in enumerate(where, 1):
        if w < 0:
            bad.append(f'第 {n} 镜的 part 只能写：' + '、'.join(PARTS))
    if where != sorted(where):
        bad.append('段落的先后不对，应该是 ' + ' → '.join(PARTS))
    for i, p in enumerate(PARTS[1:], 1):
        if i not in where:
            bad.append(f'「{p}」空着。不要自己编一句填上，去问用户：{EMPTY[p]}')
    pool = [x['text'] for x in data['lines']] + [str(v) for v in job.get('answers', {}).values()] + [str(x) for x in job.get('told') or []]
    music, no_why = job.get('music') or {}, []
    beat = 60 / float(music['bpm']) if music.get('file') and music.get('bpm') else 0
    notes = []
    pics, sounds, clocks, now, used, heard, newest = [], [], [], 0, {}, {}, None

    def look(f, me):
        m = info(f) if f else None
        if not m or not m['video']:
            bad.append(f'{me}' + (f'打不开：{f}' if f else '没写用哪条素材'))
            return None
        if m.get('pq'):
            warn.append(f'{me}是 HDR10（PQ），先转成普通视频再剪，不然颜色不对')
        return m

    def picture(s, n, f, at, sec, m, **more):
        nonlocal now
        k = max(1, round(sec * FPS))
        if (m['sec'] - at) * FPS + 1.5 < k:
            bad.append(f'第 {n} 镜从 {at:g} 秒起只剩 {max(0, m["sec"] - at):.1f} 秒，不够 {sec:.1f} 秒：{Path(f).name}')
        for a, b, other, part in used.setdefault(f, []):
            lap = min(b, at + sec) - max(a, at)
            if lap > .15 and not (part == '开场') ^ (s['part'] == '开场'):
                bad.append(f'第 {n} 镜和第 {other} 镜用了同一段素材：{Path(f).name} 的 {max(a, at):.1f} 到 {min(b, at + sec):.1f} 秒，重了 {lap:.1f} 秒')
        used[f].append((at, at + sec, n, s['part']))
        pics.append(dict(n=n, part=s['part'], file=f, at=at, start=now, end=now + k, x=s.get('x', .5), y=s.get('y', .5), up=bool(s.get('up')),
                         pace=s.get('pace') or '', why=s.get('why', ''), quiet=bool(s.get('quiet')), **more))
        now += k

    for n, s in enumerate(shots, 1):
        if T.strangers(s, FIELDS):
            bad.append(f'第 {n} 镜有不认识的栏位：{"、".join(T.strangers(s, FIELDS))}。是不是写错了')
        if s.get('part') not in PARTS:
            continue
        x = by.get(s.get('line')) if s.get('line') not in (None, '') else None
        me = f'第 {n} 镜（{s["part"]}）'
        if s.get('line') not in (None, '') and x is None:
            bad.append(f'{me}的 line 写错了，清单里没有 {s["line"]}')
            continue
        if not str(s.get('why') or '').strip():
            no_why.append(n)
        say = s.get('say')
        say = [t for t in ([say] if isinstance(say, str) else say or []) if str(t).strip()]
        note = str(s.get('note') or '').strip()
        if note:
            if x or say:
                bad.append(f'{me}已经有对白或者 say 了，note 是给没人说话的镜头用的')
            elif len(note) > 15:
                bad.append(f'{me}的旁注太长，15 个字以内：{note}')
            else:
                notes.append(note)
        if x:                                                               # 有对白：进出点跟着话走
            if s.get('pace') == '卡点':
                bad.append(f'{me}有人说话，不能卡点')
            if x['n'] in heard and '开场' not in (heard[x['n']], s['part']):
                bad.append(f'{me}又用了第 {x["n"]} 句，同一句不要放两遍')
            heard[x['n']] = s['part']
            m = look(x['file'], me)
            if not m:
                continue
            at = T.before(x, data)
            then = [float(y.get('at') or 0) for y in shots if y.get('file') == x['file'] and y.get('line') in (None, '') and float(y.get('at') or 0) >= x['b']]
            out = min([T.after(x, data, m['sec'])] + [max(y, x['b'] + .05) for y in then])        # 后面接着用同一条，就停在那之前
            tail, sec = out - x['b'], max(out - at, float(s.get('sec') or 0))
            if s.get('at'):
                warn.append(f'{me}写了 line，它的 at 不算数，按那句话的起止来。想多停一会儿，写 sec')
            if at + sec > m['sec']:
                sec = m['sec'] - at
            if say and not said(' '.join(say), pool):
                bad.append(f'{me}的字幕和原话对不上：「{" ".join(say)}」。第 {x["n"]} 句是「{x["text"]}」')
            text, start, cover, a0 = say or split(x['text']), now, s.get('cover') or [], at
            keep = [x['a'] - at, x['b'] - at]
            lead = sec - sum(float(c.get('sec') or 0) for c in cover)
            if cover and lead < .8:
                bad.append(f'{me}盖的画面太长，说话的人只露出 {max(0, lead):.1f} 秒。至少先看见他 0.8 秒')
                continue
            picture(s, n, x['file'], at, lead, m)
            for c in cover:
                mc = look(c.get('file'), me + '盖的画面')
                if mc:
                    picture(dict(s, x=c.get('x', .5), y=c.get('y', .5)), n, c['file'], float(c.get('at') or 0), float(c.get('sec') or 0), mc, cover=True)
            if not m['audio']:
                bad.append(f'{me}的素材没有声音')
            sounds.append(dict(n=n, part=s['part'], start=start, end=now, at=a0, path=x['file'], keep=keep, tail=tail, sound='对白', quiet=bool(s.get('quiet')), say=text, up=bool(s.get('up')), when=x))
            f, at = x['file'], a0
        else:
            f, at = s.get('file'), float(s.get('at') or 0)
            m = look(f, me)
            if not m:
                continue
            sec = float(s.get('sec') or min(TYPES.get(kind, 3.0), max(.5, m['sec'] - at)))
            card = s.get('pace') == '卡点'
            if card and beat:                                                # 切点落在拍子上，最近的那一拍
                sec = max(1, round((now / FPS + sec) / beat)) * beat - now / FPS
                sec = sec if sec >= .3 else sec + beat
            if card and s.get('quiet'):
                bad.append(f'{me}又要卡点又要音乐停，只能选一样')
            if s.get('quiet') and not s.get('sound'):
                bad.append(f'{me}写了 quiet，要同时写 sound：音乐停了，得有声音留下来')
            if s.get('sound') and s['sound'] not in T.SOUND or s.get('sound') == '对白':
                bad.append(f'{me}的 sound 写回应、动作、环境。要用对白，就写 line')
            elif s.get('sound') and not m['audio']:
                bad.append(f'{me}的素材没有声音，留不了{s["sound"]}')
            for t in say:
                if not said(t, pool):
                    bad.append(f'{me}的字幕「{t}」，素材里没人说过，用户也没说过。问过他，把原话写进 told；画面里看得见的事，写进 note；都不是，就删掉')
            start = now
            picture(s, n, f, at, sec, m)
            say = say or [note] * bool(note)
            if s.get('sound') in ('回应', '动作', '环境') or say:
                sounds.append(dict(n=n, part=s['part'], start=start, end=now, at=at, path=f, sound=s.get('sound') or '', quiet=bool(s.get('quiet')), say=say, up=bool(s.get('up'))))
        when, taken = m.get('when') if job.get('file_time', True) else None, None
        if when and s['part'] != '开场':                                      # 按时间往前走，开场可以提前放一句
            when += timedelta(seconds=at)
            taken = when
            if newest and newest - when > timedelta(minutes=T.SLACK):
                bad.append(f'{me}是 {when:%m-%d %H:%M} 拍的，放在了 {newest:%m-%d %H:%M} 的后面，时间倒着走了')
            newest = max(newest or when, when)
        c = s.get('clock')
        if c:
            taken = taken or when
            text = (x['clock'] if x else taken and f'{taken:%H:%M}') if c is True else str(c)
            k = T.minutes(text)
            if not text:
                bad.append(f'{me}读不出是几点拍的。clock 直接写时间，或者写「傍晚」')
            elif k is not None and taken and T.SLACK < abs(taken.hour * 60 + taken.minute - k) < 1440 - T.SLACK:
                bad.append(f'{me}写的是 {text}，文件是 {taken:%H:%M} 拍的。文件时间不准，就在表头写 "file_time": false')
            else:
                clocks.append((start, min(start + 2 * FPS, now), text))
    if no_why:
        bad.append(f'第 {"、".join(map(str, no_why))} 镜没写为什么选它。写不出理由的就别放')
    if pics:
        total = now
        runs = []                                                           # 第三条：故事线放前面，卡点最多三成
        for r in pics:
            if r['pace'] == '卡点':
                if runs and runs[-1][1] == r['start']:
                    runs[-1][1] = r['end']
                else:
                    runs.append([r['start'], r['end']])
        fast = sum(b - a for a, b in runs) / total
        if fast > CARD:
            bad.append(f'第三条：卡点占了 {fast:.0%}，最多三成。这样剪出来是电子相册，换成有人说话、有现场声的镜头')
        for (_, b), (a, _) in zip(runs, runs[1:]):
            if a - b < GAP * FPS:
                bad.append(f'第三条：两段卡点只隔了 {(a - b) / FPS:.1f} 秒（{T.stamp(b)} 到 {T.stamp(a)}），至少隔 {GAP} 秒的人声或安静段')
        if any(r['pace'] == '卡点' for r in pics if r['part'] == '转折'):
            bad.append('转折要从头讲完，中间不卡点')
        for r in runs and [r for r in pics if r['pace'] == '卡点' and r['end'] - r['start'] > 2.5 * FPS]:
            warn.append(f'第 {r["n"]} 镜写了卡点，停了 {(r["end"] - r["start"]) / FPS:.1f} 秒，算不上卡点')
        turn = [r for r in pics if r['part'] == '转折']
        if turn and sum(r['end'] - r['start'] for r in turn) < 4 * FPS:
            warn.append('转折不到 4 秒，观众还没反应过来。留住那句话、人的反应，再停一下')
        if not any(s['quiet'] for s in sounds):
            warn.append('音乐从头响到尾，一次都没停。转折那一镜加上 "quiet": true')
        talk = sum(s['end'] - s['start'] for s in sounds if s['sound'] == '对白') / total
        if not any(s['sound'] == '对白' for s in sounds):
            warn.append('整条片子没有一句对白。确认素材里真的没人说话，再往下剪')
        elif talk < .15:
            warn.append(f'对白只占 {talk:.0%}，故事可能立不住。再看一眼清单里没用上的')
        if pics[0]['end'] - pics[0]['start'] and not music.get('file') and not any(s['start'] == 0 for s in sounds):
            warn.append('第一秒没有声音')
        lengths = [sum(r['end'] - r['start'] for r in pics if r['part'] == p) for p in PARTS]
        if lengths[0] > 8 * FPS:
            warn.append(f'开场有 {lengths[0] / FPS:.0f} 秒，太长了，五秒左右就该进正题')
    if bad:
        raise T.Problem('\n'.join(dict.fromkeys(bad)))
    if job.get('goodbye'):
        k = round(1.2 * FPS)
        pics.append(dict(n=len(shots) + 1, part='落点', file='', at=0, start=now, end=now + k, black=True, pace='', why='黑底字，留一口气', quiet=False, up=False))
        now += k
    touched = {str(Path(f)) for f in used}
    asks = [] if str(job.get('asks_ok') or '').strip() else [x for x in data.get('asks', []) if not touched & {str(Path(f)) for f in x['files']}]
    return pics, sounds, now, warn, dict(fast=sum(b - a for a, b in runs) / now, asks=asks, clocks=clocks, notes=notes)


def words(pics, sounds, job):
    """画面上的字：对白跟着话走，长的那句多停一会儿；片名放在开场最后一镜，没有开场就放第一镜。"""
    out = []
    for s in sounds:
        say = s.get('say') or []
        if not say:
            continue
        a, b = (s['start'] + round(s['keep'][0] * FPS), min(s['end'], s['start'] + round((s['keep'][1] + s['tail']) * FPS))) if s.get('keep') else (s['start'], s['end'])
        size = [max(2, len(plain(t))) for t in say]
        x = a
        for i, t in enumerate(say):
            y = b if i == len(say) - 1 else a + round((b - a) * sum(size[:i + 1]) / sum(size))
            if y > x:
                out.append(dict(start=x, end=y, line=T.neat(t), clock='', kind='say', up=s['up']))
            x = y
    if job.get('title'):
        first = [r for r in pics if r['part'] == '开场'] or pics[:1]
        a, b = first[-1]['start'], min(first[-1]['end'], first[-1]['start'] + 3 * FPS)
        out.append(dict(start=a, end=b, line=job['title'], clock='', kind='title', up=any(c['up'] for c in out if c['start'] < b and c['end'] > a)))
    if pics[-1].get('black'):
        out.append(dict(start=pics[-1]['start'], end=pics[-1]['end'], line=job['goodbye'], clock='', kind='bye', up=False))
    return sorted(out, key=lambda c: c['start'])


def together(cues):
    """片名出现时正好有人说话：片名在上，那句话在下，一张图里两样都有。片名的位置从头到尾不动。"""
    name = next((c for c in cues if c['kind'] == 'title'), None)
    hit = [c for c in cues if name and c is not name and c['start'] < name['end'] and c['end'] > name['start']]
    if not hit:
        return cues
    cuts = sorted({name['start'], name['end']} | {x for c in hit for x in (c['start'], c['end']) if name['start'] < x < name['end']})
    out = [c for c in cues if c is not name and c not in hit]
    for a, b in zip(cuts, cuts[1:]):
        out.append(dict(name, start=a, end=b, under=next((c['line'] for c in hit if c['start'] <= a and c['end'] >= b), '')))
    for c in hit:                                                            # 片名收了，话还没说完
        out += [dict(c, start=a, end=b) for a, b in ((c['start'], min(c['end'], name['start'])), (max(c['start'], name['end']), c['end'])) if b > a]
    return sorted(out, key=lambda c: c['start'])


def spoken(cues):
    """字幕文件：同一时刻只有一条，片名撞上了说话，留说话的。"""
    talk = [c for c in cues if c['kind'] != 'title']
    return [c for c in cues if c['kind'] != 'title' or not any(d['start'] < c['end'] and d['end'] > c['start'] for d in talk)]


def table(job, pics, sounds, total, warn, more):
    L = [f'# {job.get("title") or "没起名"} · 时间表', '', f'**{job["story"]}**', '',
         f'{job["type"]} · {len(pics)} 个画面 · {T.stamp(total)} · 卡点占 {more["fast"]:.0%}', '',
         f'- 最意外：{job["answers"]["surprise"]}', f'- 最有感觉：{job["answers"]["feeling"]}', '']
    if warn:
        L += ['**留意**', ''] + [f'- {w}' for w in warn] + ['']
    if more['notes']:
        L += ['**这几句是旁注，没人说过，请用户看一眼对不对**', ''] + [f'- {x}' for x in more['notes']] + ['']
    if more['asks']:
        L += ['**这几处空镜一条都没用上，像是有故事，先问用户再删**', ''] + [f'- {x["day"]} {x["ask"]}（{"、".join(Path(f).name for f in x["files"][:6])}）' for x in more['asks']] + ['']
    for p in PARTS:
        g = [r for r in pics if r['part'] == p]
        if not g:
            continue
        L += [f'## {p} · {T.stamp(g[0]["start"])}–{T.stamp(g[-1]["end"])}', '', '| 镜 | 进 | 长 | 素材 | 从第几秒 | 声音 | 字 | 为什么 |', '|---|---|---|---|---|---|---|---|']
        for r in g:
            s = next((s for s in sounds if s['n'] == r['n']), {}) if not r.get('cover') and not r.get('black') else {}
            snd = s.get('sound') or ('卡点' if r['pace'] else '')
            snd += '，音乐停' if s.get('quiet') else f'，音乐让 {T.SOUND[snd][1]} 分贝' if snd in T.SOUND else ''
            c = next((c[2] for c in more['clocks'] if c[0] == r['start']), '')
            L.append(f'| {r["n"]}{"（盖）" if r.get("cover") else ""} | {T.stamp(r["start"])} | {(r["end"] - r["start"]) / FPS:.2f} | {Path(r["file"]).name or "黑底"} | {r["at"]:.1f} | {snd} '
                     f'| {"● " + c + " " if c else ""}{" / ".join(s.get("say") or []) or (job.get("goodbye", "") if r.get("black") else "")} | {r["why"]} |')
        L.append('')
    return '\n'.join(L)


# ---------- 命令 ----------

def work(a, make):
    src = Path(a.job).expanduser().resolve()
    job = json.loads(src.read_text(encoding='utf-8'))
    T.built_in(job.get('music') or {})
    listed = Path(job.get('lines') or '对白/对白.json').expanduser()
    listed = listed if listed.is_absolute() else src.parent / listed
    if not listed.is_file():
        raise T.Problem(f'第二条：先听对白。找不到 {listed}，先跑 listen.py')
    data, seen = json.loads(listed.read_text(encoding='utf-8')), {}

    def full(f):
        p = Path(f).expanduser()
        if p.is_absolute():
            return p
        return next((d / p for d in (src.parent, Path(data['folder'])) if (d / p).is_file()), src.parent / p)

    def info(f):
        if f not in seen:
            seen[f] = T.probe(full(f)) if full(f).is_file() else None
        return seen[f]
    for s in job.get('shots') or []:                                         # 路径先写全，同一条素材才认得出来
        for one in [s] + list(s.get('cover') or []):
            if one.get('file'):
                one['file'] = str(full(one['file']))
    pics, sounds, total, warn, more = plan(job, data, info)
    for r in pics:
        r.update(path=r['file'], hdr=not r.get('black') and seen[r['file']]['hdr'])
    sounds_on = [dict(s, path=str(full(s['path']))) for s in sounds if s['sound']]
    tune, left, music = None, None, job.get('music') or {}
    if music.get('file'):
        tune = T.song_path(music['file'], src.parent)
        m = T.probe(tune) if tune.is_file() else None
        if not m or not m['audio']:
            raise T.Problem(f'打不开这首歌：{music["file"]}')
        left = m['sec'] - float(music.get('first_beat') or 0)
        if left < total / FPS:
            warn.append(f'这首歌只够放 {left:.0f} 秒，成片 {total / FPS:.0f} 秒。后面没有音乐，换一首长的，或者就这样留现场声')
    out = Path(a.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    cues = words(pics, sounds, job)
    (out / '时间表.md').write_text(table(job, pics, sounds, total, warn, more), encoding='utf-8')
    (out / '字幕.srt').write_text(T.srt([(c['start'], c['end'], c['line']) for c in spoken(cues)]), encoding='utf-8')
    for w in warn:
        print('留意：' + w)
    if more['asks']:
        print(f'有 {len(more["asks"])} 处空镜像是有故事，一条都没用上，时间表里列出来了，先问用户再删。问过了，把他的话写进 asks_ok')
    note = ''
    if make:
        T.size(a.preview)
        for i, r in enumerate(pics):
            r['n'] = i                                                       # 一镜可能有好几个画面，文件名不能撞
        note = T.cut(job, pics, total, out, tune, [] if a.no_text else T.stack(together(cues), more['clocks'], [(r['start'], r['end']) for r in pics if r['up']]), sounds_on, left)
    print(f'{len(pics)} 个画面，{T.stamp(total)}，放在 {out}：' + '、'.join(['时间表.md', '字幕.srt'] + ([f'粗剪.mp4（{note}）', f'看片.jpg（{T.sheet(out / "粗剪.mp4", out / "看片.jpg", pics)} 格，每一镜都有，从左到右）'] if make else [])))


def main():
    p = argparse.ArgumentParser(description='根据经验剪辑')
    s = p.add_subparsers(dest='do', required=True)
    n = s.add_parser('new', help='把挑好的对白排进一张故事表')
    n.add_argument('lines')
    n.add_argument('job')
    n.add_argument('--pick', help='用户挑的编号，比如 1,2,4-6')
    n.add_argument('--type', default='', choices=[''] + list(TYPES))
    for k, h in (('plan', '检查并排时间'), ('cut', '排时间并出粗剪')):
        c = s.add_parser(k, help=h)
        c.add_argument('job')
        c.add_argument('--out', required=True)
        if k == 'cut':
            c.add_argument('--preview', action='store_true', help='先出 540×960 的小样，看节奏用')
            c.add_argument('--no-text', action='store_true', help='画面上不放字，字幕只出单独的文件')
    a = p.parse_args()
    try:
        if a.do == 'new':
            f, src = Path(a.job).expanduser().resolve(), Path(a.lines).expanduser().resolve()
            if f.exists():
                raise T.Problem(f'已经有这个文件了，换个名字：{f}')
            data = json.loads(src.read_text(encoding='utf-8'))
            f.write_text(json.dumps(blank(data, numbers(a.pick, data), str(src), a.type), ensure_ascii=False, indent=1), encoding='utf-8')
            print(f'故事表写好了：{f}\n' + ('起因、小事、落点只是按先后摆的。把最意外的那一句改成「转折」，再补没有对白的镜头。' if data['lines'] else '没有对白，四格都空着。一格可以放好几个镜头，写 file、at、sec 和为什么。'))
        else:
            work(a, a.do == 'cut')
    except T.Problem as e:
        sys.exit('先处理这些：\n' + '\n'.join('- ' + x for x in str(e).split('\n')))
    except FileNotFoundError as e:
        sys.exit('没有找到 ffmpeg，先装上' if e.filename in ('ffmpeg', 'ffprobe') else f'找不到文件：{e.filename}')


if __name__ == '__main__':
    main()
