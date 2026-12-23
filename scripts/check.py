#!/usr/bin/env python3
"""第一次用先跑它：看看这台电脑缺什么，缺了怎么装。

  python3 check.py          只看，不装任何东西
  python3 check.py --try    再用生成的画面和自带的歌走一遍，出一条十几秒的小样，确认真的能出片
"""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

if sys.version_info < (3, 8):
    sys.exit('Python 太旧了，要 3.8 以上：https://www.python.org/downloads/')

sys.dont_write_bytecode = True
import ink
import listen
import template as T

HOW = {'darwin': 'brew install ffmpeg', 'win32': 'winget install Gyan.FFmpeg'}.get(sys.platform, 'sudo apt install ffmpeg')


def look():
    """→ [(能不能用, 说明)]，前两项缺了就不能出片。"""
    out = [(True, f'Python {sys.version_info[0]}.{sys.version_info[1]}')]
    lost = [x for x in ('ffmpeg', 'ffprobe') if not shutil.which(x)]
    if lost:
        out.append((False, f'缺 {"、".join(lost)}。装上：{HOW}'))
    else:
        r = subprocess.run(['ffmpeg', '-hide_banner', '-encoders'], stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.decode('utf-8', 'replace')
        out.append(('libx264' in r, 'ffmpeg' if 'libx264' in r else f'这个 ffmpeg 不带 libx264，出不了片。换一个：{HOW}'))
    lost = [x['file'] for x in T.songs() if not (T.MUSIC / x['file']).is_file()]
    out.append((bool(T.songs()) and not lost, f'自带的歌：{"、".join(x["name"] for x in T.songs())}' if T.songs() and not lost else '自带的歌没下全，重新下载一次整个文件夹'))
    e = listen.engine()
    out.append((bool(e), f'听写：{e}' if e else '没有听写工具，听不了对白。装一个：python3 -m pip install -U openai-whisper；或者用别的工具出好字幕，加 --from'))
    h = ink.how()
    out.append((bool(h), f'字能直接放到画面上（用{" Chrome 或 Edge 这类" if h == "浏览器" else " "}{h}画）' if h else '画不了字，粗剪的字幕会放成可以开关的字幕轨。想直接看到字：装 Chrome 或 Edge，或者 python3 -m pip install pillow'))
    return out


def attempt():
    """不用真素材，走一遍经验方向，从故事表到成片。"""
    import story
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        for i, c in enumerate(('0x35524a', '0x6b4a3a', '0x2f4560', '0x5a5a48')):
            T.ff(['-f', 'lavfi', '-i', f'color={c}:s=540x960:r=30:d=6', '-f', 'lavfi', '-i', f'sine={220 + 60 * i}:d=6', '-shortest', '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
                  '-metadata', f'creation_time=2026-01-01T0{i + 1}:00:00Z', str(d / f'{i}.mp4')])
        say = ('我们先试一下', '好像可以了', '真的出来了', '收工')
        lines = [dict(n=i + 1, clip=f'c{i}', file=str(d / f'{i}.mp4'), a=1.0, b=3.0, text=t, day='', clock='', part='', doubt=False) for i, t in enumerate(say)]
        (d / '对白.json').write_text(json.dumps(dict(folder=str(d), clips=[], lines=lines)), encoding='utf-8')
        song = T.songs()[0]
        job = dict(type='日常', type_ok='试一下', story='装好以后试着出一条片子', title='试一下', goodbye='能用了', answers=dict(surprise='跳过', feeling='跳过'),
                   music=dict(file='自带:' + song['id'], bpm=song['bpm'], first_beat=song['first_beat']), lines='对白.json',
                   shots=[dict(part=p, line=i + 1, why='试') for i, p in enumerate(story.PARTS[1:])])
        job['shots'][2].update(quiet=True, sec=4.5)
        (d / '表.json').write_text(json.dumps(job), encoding='utf-8')
        out = Path('vlog-试片').resolve()
        story.work(type('A', (), dict(job=str(d / '表.json'), out=str(out), preview=True, no_text=False))(), True)
        return out / '粗剪.mp4'


def main():
    p = argparse.ArgumentParser(description='看看这台电脑缺什么，缺了怎么装。只看，不装任何东西')
    p.add_argument('--try', dest='trial', action='store_true', help='再出一条十几秒的小样，放在当前文件夹的 vlog-试片 里，看完可以删')
    a = p.parse_args()
    got = look()
    for ok, text in got:
        print(('✓ ' if ok else '✗ ') + text)
    if not (got[0][0] and got[1][0]):
        sys.exit('\n先把 ffmpeg 装好，再跑一次。')
    if a.trial:
        print()
        try:
            print(f'\n试片出来了，打开看看有没有画面、声音和字：{attempt()}')
        except T.Problem as e:
            sys.exit(f'试片没出来：{e}')
    else:
        print('\n能出片。' + ('' if all(x[0] for x in got) else '打 ✗ 的不装也行，只是那一步要换别的办法。') + '想试一遍：在后面加 --try')


if __name__ == '__main__':
    main()
