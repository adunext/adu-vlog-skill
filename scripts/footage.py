#!/usr/bin/env python3
"""清点一个文件夹里的 Vlog 素材：按真实拍摄时间排好，分出天和时段，标出要注意的地方。

用法：python3 footage.py <素材文件夹> [--out 素材清单.md] [--pictures 看素材] [--gap 90]
      python3 footage.py <素材文件夹> --pictures 细看 --only c012,c015     这几条一秒一格
需要 Python 3.8+ 和 ffmpeg（用到 ffprobe）。只读素材，不改动、不上传；不输出地点坐标。
"""
import argparse
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone  # noqa: F401  （timedelta 给 listen.py 用）
from pathlib import Path

for _s in (sys.stdout, sys.stderr):                                        # Windows 的命令行默认写不出中文
    if hasattr(_s, 'reconfigure') and (_s.encoding or '').lower().replace('-', '') != 'utf8':
        _s.reconfigure(encoding='utf-8', errors='replace')

VIDEO = {'.mov', '.mp4', '.m4v', '.mts', '.m2ts', '.avi', '.mkv', '.webm', '.insv', '.3gp'}


def ratio(s):
    try:
        a, _, b = str(s).partition('/')
        return float(a) / float(b or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0


def parse_time(s):
    """拍摄时间 → 带时区的时间；读不出来返回 None。"""
    if not s:
        return None
    s = s.strip().replace('Z', '+00:00')
    if len(s) > 5 and s[-5] in '+-' and s[-3] != ':':      # +0800 → +08:00
        s = s[:-2] + ':' + s[-2:]
    try:
        t = datetime.fromisoformat(s)
    except ValueError:
        return None
    if t.year < 1990:                                       # 相机没设时间时常见 1904 / 1970
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def describe(info, mtime):
    """ffprobe 的结果 → 一行素材信息。"""
    fmt = info.get('format', {})
    tags = {k.lower(): v for k, v in fmt.get('tags', {}).items()}
    streams = info.get('streams', [])
    v = next((s for s in streams if s.get('codec_type') == 'video'
              and not s.get('disposition', {}).get('attached_pic')), None)
    if v is None:
        return None
    notes = []
    when = parse_time(tags.get('com.apple.quicktime.creationdate'))
    local = when is not None
    if when is None:
        when = parse_time(tags.get('creation_time') or v.get('tags', {}).get('creation_time'))
    if when is None:
        when = datetime.fromtimestamp(mtime, timezone.utc)
        notes.append('没有拍摄时间，用的是文件时间，不可信')
    when = when if local else when.astimezone()
    w, h = int(v.get('width', 0)), int(v.get('height', 0))
    turn = next((d.get('rotation') for d in v.get('side_data_list', []) if 'rotation' in d),
                v.get('tags', {}).get('rotate', 0))
    if abs(int(float(turn or 0))) % 180 == 90:
        w, h = h, w
    fps, top = ratio(v.get('avg_frame_rate')), ratio(v.get('r_frame_rate'))
    if fps and top and abs(top - fps) / top > .01:
        notes.append('帧率不固定')
    if v.get('color_transfer') in ('arib-std-b67', 'smpte2084'):
        notes.append('HDR10，先转成普通视频' if v.get('color_transfer') == 'smpte2084' else 'HDR')
    if not any(s.get('codec_type') == 'audio' for s in streams):
        notes.append('没有声音')
    sec = float(fmt.get('duration') or v.get('duration') or 0)
    if 0 < sec < 1:
        notes.append('不到 1 秒，可能是误拍')
    return dict(when=when, sec=sec, size=f'{w}×{h}', fps=round(fps, 2), notes=notes)


def probe(path):
    r = subprocess.run(['ffprobe', '-v', 'error', '-show_format', '-show_streams', '-of', 'json', str(path)],
                       capture_output=True, encoding='utf-8', errors='replace')
    try:
        row = describe(json.loads(r.stdout or '{}'), path.stat().st_mtime)
    except (ValueError, KeyError):
        row = None
    return path, row


def group(rows, gap):
    """按天分，再按停拍超过 gap 分钟分时段。"""
    out = []
    for r in rows:
        last = out[-1][-1] if out else None
        if last is None or r['when'].date() != last['when'].date() \
                or (r['when'] - last['when']).total_seconds() - last['sec'] > gap * 60:
            out.append([])
        out[-1].append(r)
    return out


def part_of_day(t):
    h = t.hour
    return '凌晨' if h < 5 else '早上' if h < 9 else '上午' if h < 12 else '中午' if h < 14 else '下午' if h < 18 else '晚上'


def clock(sec):
    return f'{int(sec // 60)}:{sec % 60:04.1f}'


def report(rows, bad, gap):
    days = sorted({r['when'].date() for r in rows})
    L = ['# 素材清单', '',
         f'{len(rows)} 段视频，共 {clock(sum(r["sec"] for r in rows))}，拍了 {len(days)} 天。', '']
    for i, g in enumerate(group(rows, gap), 1):
        a, b = g[0]['when'], g[-1]['when']
        L += [f'## 第 {days.index(a.date()) + 1} 天 · 时段 {i} · {a:%m-%d %H:%M}–{b:%H:%M} · {len(g)} 段', '',
              '| 编号 | 时间 | 时长 | 画面 | 帧率 | 注意 | 文件 |', '|---|---|---|---|---|---|---|']
        L += [f'| {r["id"]} | {r["when"]:%H:%M:%S} | {clock(r["sec"])} | {r["size"]} | {r["fps"]:g} '
              f'| {"；".join(r["notes"])} | {r["file"]} |' for r in g]
        L.append('')
    if bad:
        L += ['## 打不开的文件', ''] + [f'- {b}' for b in bad] + ['']
    L += ['有没有人说话，这份清单看不出来。下一步跑 listen.py，把对白听写出来。', '']
    return '\n'.join(L)


def scan(root):
    """→ (按拍摄时间排好、编了号的素材, 打不开的文件)。"""
    files = sorted(f for f in root.rglob('*') if f.suffix.lower() in VIDEO and not f.name.startswith('.'))
    try:
        with ThreadPoolExecutor(4) as ex:
            got = list(ex.map(probe, files))
    except FileNotFoundError:
        sys.exit('没有找到 ffprobe，先装 ffmpeg')
    rows = sorted((dict(r, file=str(f.relative_to(root))) for f, r in got if r), key=lambda r: r['when'])
    for i, r in enumerate(rows, 1):
        r['id'] = f'c{i:03d}'
    return rows, [str(f.relative_to(root)) for f, r in got if not r]


LOOK, PAGE = 5, 8                # 看素材的图：一条截几张，一张图放几条


def shoot(jobs, folder, w, h):
    """每个 (文件, 第几秒) 截一张，存成 00000.png、00001.png……截不到的留一格空的。"""
    fast = ['-hwaccel', 'videotoolbox'] if sys.platform == 'darwin' else []
    vf = f'scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=0x202020,setsar=1,format=yuv420p'

    def one(job):
        i, (f, sec) = job
        to = folder / f'{i:05d}.png'
        for at in (sec, max(0, sec - .3), 0):
            subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y'] + fast + ['-ss', f'{at:.2f}', '-i', str(f), '-frames:v', '1', '-vf', vf, '-update', '1', str(to)],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if to.is_file():
                return
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'lavfi', '-i', f'color=0x202020:s={w}x{h}', '-frames:v', '1', '-update', '1', str(to)], check=True)
    with ThreadPoolExecutor(4) as ex:
        list(ex.map(one, enumerate(jobs)))


def tile(folder, first, across, down, to):
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-start_number', str(first), '-i', str(folder / '%05d.png'), '-frames:v', '1',
                    '-vf', f'tile={across}x{down}:padding=4', '-update', '1', '-q:v', '4', str(to)], check=True)


def cell(rows):
    """都是竖屏，格子就用竖的，不浪费地方。"""
    tall = all(int(h) > int(w) for w, h in (r['size'].split('×') for r in rows))
    return (168, 300) if tall else (240, 240)


def pictures(root, rows, out):
    """每条素材均匀截 5 张，8 条拼成一张图。挑空镜、看动作，看图比一条条打开快。"""
    out.mkdir(parents=True, exist_ok=True)
    said = []
    with tempfile.TemporaryDirectory() as d:
        shoot([(root / r['file'], r['sec'] * (k + .5) / LOOK) for r in rows for k in range(LOOK)], Path(d), *cell(rows))
        for p in range(0, len(rows), PAGE):
            part = rows[p:p + PAGE]
            said.append(f'{part[0]["id"]}-{part[-1]["id"]}.jpg')
            tile(Path(d), p * LOOK, LOOK, len(part), out / said[-1])
    return said


def closer(root, rows, out):
    """挑中的几条细看：一秒一格，一条一张图。第一格是第 0 秒，第几格就是第几秒，拿来填 at。"""
    out.mkdir(parents=True, exist_ok=True)
    said = []
    for r in rows:
        n = max(1, int(r['sec']) + 1)
        step = max(1, -(-n // 60))                                      # 太长的，隔几秒一格
        at = list(range(0, n, step))
        with tempfile.TemporaryDirectory() as d:
            shoot([(root / r['file'], min(x, max(0, r['sec'] - .1))) for x in at], Path(d), *cell([r]))
            f = out / f'{r["id"]}{"" if step == 1 else f"_隔{step}秒"}.jpg'
            tile(Path(d), 0, 10, -(-len(at) // 10), f)
        said.append(f.name)
    return said


def main():
    p = argparse.ArgumentParser(description='按拍摄时间清点 Vlog 素材')
    p.add_argument('folder')
    p.add_argument('--out', help='写到这个文件；不写就直接打印')
    p.add_argument('--pictures', help='每条素材截 5 张，拼成图放进这个文件夹，用来挑空镜')
    p.add_argument('--only', help='和 --pictures 一起用：只看这几条，一秒一格，用来定从第几秒开始。写编号或文件名，逗号隔开')
    p.add_argument('--gap', type=float, default=90, help='停拍超过多少分钟算新的时段，默认 90')
    a = p.parse_args()
    root = Path(a.folder).expanduser()
    if not root.is_dir():
        sys.exit(f'找不到文件夹：{root}')
    rows, bad = scan(root)
    if not rows and not bad:
        sys.exit('这个文件夹里没有视频')
    if a.only:
        want = {x.strip().lower() for x in a.only.replace('，', ',').split(',') if x.strip()}
        rows = [r for r in rows if want & {r['id'], Path(r['file']).name.lower(), Path(r['file']).stem.lower()}]
        if not rows:
            sys.exit('没有这几条素材，看看编号写对没有')
        got = closer(root, rows, Path(a.pictures or '细看').expanduser())
        print(f'放在 {a.pictures or "细看"}：{"、".join(got)}。一秒一格，从左到右、从上到下，第一格是第 0 秒')
        return
    text = report(rows, bad, a.gap)
    if a.pictures and rows:
        got = pictures(root, rows, Path(a.pictures).expanduser())
        text += f'\n看素材的图在 {a.pictures}：{"、".join(got)}。文件名是编号，一行一条，从上往下排；一行 {LOOK} 张，是这条素材的 10%、30%、50%、70%、90% 处。\n'
        print(f'看素材的图：{len(got)} 张，放在 {a.pictures}。一行一条，从上往下按编号排')
    if a.out:
        Path(a.out).write_text(text, encoding='utf-8')
        print(f'{len(rows)} 段，写好了：{a.out}')
    else:
        print(text)


if __name__ == '__main__':
    main()
