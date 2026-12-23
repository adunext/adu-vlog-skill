#!/usr/bin/env python3
"""先听对白：把一个文件夹里的素材听写成带编号的清单，给人挑。

  python3 listen.py 素材文件夹 --out 对白                     用电脑上装好的听写工具
  python3 listen.py 素材文件夹 --out 对白 --from 字幕文件夹     已经用别的工具听写过，把和素材同名的 .srt / .vtt 放一起
  python3 listen.py 素材文件夹 --out 对白 --only IMG_01,IMG_07  先挑几条听，心里有数
  python3 listen.py 素材文件夹 --out 对白 --silent             确定没人说话，不听写，直接出清单

写出两份：对白清单.md 给人看，对白.json 给 story.py 用。
听写工具认这几个，有哪个用哪个：whisper、faster-whisper、mlx-whisper、whisper.cpp。都在本机跑，不上传。
"""
import argparse
import array
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
import footage

NOISE = re.compile(r'字幕(由|制作|提供|志愿)|谢谢(观看|收看|大家观看)|请不吝|点赞.{0,4}订阅|订阅.{0,6}(频道|转发)|明镜|Amara|Thank(s| you) for watching|Subtitles? by', re.I)
STEP = .02                                                      # 音量每 20 毫秒看一次
SETUP = '''没有找到听写工具。三个办法，选一个：
  1. 装一个（免费，在本机跑）：python3 -m pip install -U openai-whisper
  2. 已经有字幕：把和素材同名的 .srt 或 .vtt 放进一个文件夹，加 --from 那个文件夹。剪映、CapCut 导出的也行
  3. 你的 AI 助手自己能听写：让它给每条素材出一份同名的 .srt，再走第 2 条'''


def has(module):
    try:
        import importlib.util
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def engine():
    """这台电脑能用哪个听写工具。"""
    if has('mlx_whisper'):
        return 'mlx-whisper'
    if has('faster_whisper'):
        return 'faster-whisper'
    if has('whisper') or shutil.which('whisper'):
        return 'whisper'
    if (shutil.which('whisper-cli') or shutil.which('whisper-cpp')) and cpp_model():
        return 'whisper.cpp'
    return None


def cpp_model(name=''):
    for d in (os.environ.get('WHISPER_MODEL', ''), '~/.cache/whisper.cpp', '/opt/homebrew/share/whisper-cpp', '/usr/local/share/whisper-cpp', '~/whisper.cpp/models', './models'):
        p = Path(d).expanduser() if d else None
        if p and p.is_file():
            return str(p)
        got = sorted(p.glob(f'ggml-*{name}*.bin'), key=lambda f: f.stat().st_size) if p and p.is_dir() else []
        got = [g for g in got if 'for-tests' not in g.name]
        if got:
            return str(got[-1])
    return None


def seconds(s):
    s = s.strip().replace(',', '.').split(':')
    return sum(float(x) * 60 ** i for i, x in enumerate(reversed(s)))


def read_subs(text):
    """SRT 或 VTT → [(起, 止, 文字)]。"""
    out = []
    for block in re.split(r'\n\s*\n', text.replace('\r', '').lstrip('\ufeff')):
        rows = block.strip().split('\n')
        k = next((i for i, x in enumerate(rows) if '-->' in x), None)
        if k is None:
            continue
        a, b = rows[k].split('-->')
        words = ' '.join(re.sub(r'<[^>]+>|\{[^}]*\}', '', x).strip() for x in rows[k + 1:]).strip()
        if words:
            out.append((seconds(a), seconds(b.strip().split()[0]), words))
    return out


def phrases(words):
    """逐字的时间 → 一句一条。听写工具爱把好几句并成一大段，挑的时候没法只挑一句；在句号和停顿的地方断开。"""
    out = []
    for a, b, w in words:
        if not w.strip():
            continue
        new = not out or out[-1][2].rstrip()[-1:] in '。！？!?.…' or a - out[-1][1] > .5
        if new:
            out.append([a, b, w.strip()])
        else:
            out[-1][1:] = [b, out[-1][2] + w]
    return [(a, b, t.strip()) for a, b, t in out]


def by_word(segments):
    """每一段有逐字时间就断成句，没有就用整段的。"""
    out, run = [], []
    for s in segments:
        if s.get('words'):
            run += [(w['start'], w['end'], w['word']) for w in s['words']]
        else:
            out += phrases(run) + [(s['start'], s['end'], s['text'].strip())]
            run = []
    return out + phrases(run)


def hear(wav, tool, model, language):
    if tool == 'faster-whisper':
        global _fast
        if _fast is None:
            from faster_whisper import WhisperModel
            _fast = WhisperModel(model, compute_type='int8')
        import wave                                                          # 自己读声音再交给它：它读文件的那一步，碰上新版的依赖会出错
        import numpy
        with wave.open(str(wav)) as w:
            voice = numpy.frombuffer(w.readframes(w.getnframes()), dtype=numpy.int16).astype(numpy.float32) / 32768
        got, _ = _fast.transcribe(voice, language=language, vad_filter=True, condition_on_previous_text=False, word_timestamps=True)
        return by_word([dict(start=s.start, end=s.end, text=s.text, words=[dict(start=w.start, end=w.end, word=w.word) for w in s.words or []]) for s in got])
    if tool == 'mlx-whisper':
        import mlx_whisper
        repo = model if '/' in model else f'mlx-community/whisper-{model}-mlx'
        got = mlx_whisper.transcribe(str(wav), path_or_hf_repo=repo, language=language, condition_on_previous_text=False, word_timestamps=True)
        return by_word(got['segments'])
    out = wav.parent
    if tool == 'whisper':
        cmd = ([shutil.which('whisper')] if shutil.which('whisper') else [sys.executable, '-m', 'whisper']) + \
            [str(wav), '--model', model, '--output_format', 'json', '--output_dir', str(out), '--word_timestamps', 'True', '--condition_on_previous_text', 'False', '--verbose', 'False'] + \
            (['--language', language] if language else [])
    else:
        cmd = [shutil.which('whisper-cli') or shutil.which('whisper-cpp'), '-m', cpp_model(model) or cpp_model(), '-f', str(wav), '-osrt', '-of', str(wav.with_suffix('')), '-l', language or 'auto', '-np']
    env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUTF8='1')
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    f = wav.with_suffix('.json' if tool == 'whisper' else '.srt')
    if r.returncode or not f.is_file():
        sys.exit(f'{tool} 没听成：' + r.stderr.decode('utf-8', 'replace').strip()[-500:])
    text = f.read_text(encoding='utf-8')
    return by_word(json.loads(text)['segments']) if tool == 'whisper' else read_subs(text)


_fast = None


def loud(path):
    """→ 每 20 毫秒一个音量（分贝）。没有声音返回空。"""
    r = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(path), '-map', '0:a:0?', '-ac', '1', '-ar', '8000', '-af', 'highpass=f=120,lowpass=f=3400', '-f', 's16le', '-'],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    a = array.array('h')
    a.frombytes(r.stdout[:len(r.stdout) // 2 * 2])
    n = int(8000 * STEP)
    return [10 * math.log10(sum(v * v for v in a[i:i + n]) / n / 32768 ** 2 + 1e-9) for i in range(0, len(a) - n, n)]


def tighten(a, b, db, floor):
    """听写常把一句的开头报早一两秒，结尾报晚一两秒。中间那段真的没声音，就收回来；有一点点声音都不动。"""
    part = db[int(a / STEP):int(b / STEP) + 1]
    if len(part) < 10:
        return a, b
    line = max(floor + 6, sorted(part)[-max(1, len(part) // 10)] - 30)
    loud_at = [k for k in range(1, len(part) - 1) if min(part[k - 1:k + 2]) > line]
    if not loud_at:
        return a, b
    first, last = a + loud_at[0] * STEP, a + loud_at[-1] * STEP
    return (first - .15 if first - a > .35 else a), (last + .2 if b - last > .55 else b)


def edges(a, b, db, before, after):
    """听写给的起止常常差一点。往外找真正安静的地方，免得切掉「不」「我」这种轻的字头，也不带上下一句。"""
    def quiet(lo, hi, want):
        i, j = max(0, int(lo / STEP)), min(len(db), int(hi / STEP) + 1)
        if j - i < 3:
            return want
        smooth = [sum(db[max(0, k - 1):k + 2]) / len(db[max(0, k - 1):k + 2]) for k in range(i, j)]
        floor = min(smooth)
        near = [k for k, v in enumerate(smooth) if v < floor + 3]
        return (i + min(near, key=lambda k: abs((i + k) * STEP - want))) * STEP
    end = len(db) * STEP
    x = quiet(max(before, a - .35), a + .08, a) if db else a
    y = quiet(b - .08, min(after, b + .45, end), b) if db else b
    return round(max(0, min(x, a + .08)), 2), round(max(y, x + .2), 2)


def tidy(got, db):
    """去掉听写工具编出来的话，留下时间准的。"""
    out, seen = [], {}
    floor = sorted(db)[len(db) // 10] if db else -90
    for a, b, t in got:
        t = re.sub(r'\s+', ' ', t).strip(' ,，。')
        if not re.search(r'\w', t) or NOISE.search(t):
            continue
        seen[t] = seen.get(t, 0) + 1
        if seen[t] > 2 and len(t) > 2:                              # 同一句逐字重复，多半是水声风声
            continue
        a, b = tighten(a, b, db, floor)
        part = db[int(a / STEP):int(b / STEP) + 1]
        top = sorted(part)[-max(1, len(part) // 5)] if part else -90
        doubt = bool(db) and (top < -52 or top - floor < 4)            # 太小声，或者和底噪差不多
        out.append([a, max(b, a + .2), t, doubt])
    n = len(out)
    for i, x in enumerate(out):
        x[0], x[1] = edges(x[0], x[1], db, out[i - 1][1] if i else 0, out[i + 1][0] if i + 1 < n else 1e9)
    return [x for x in out if x[1] > x[0]]


def listing(data):
    L = ['# 对白清单', '', f'{len(data["clips"])} 段素材，{sum(1 for c in data["clips"] if c["lines"])} 段有人说话，一共 {len(data["lines"])} 句。',
         '', '想留哪几句？直接回编号，比如「1、2、4、5」。有听错的字也告诉我，改过的就是最后的字幕。', '']
    now = None
    for x in data['lines']:
        head = (x['day'], x['part'])
        if head != now:
            L += ['', f'## {x["day"]} {x["part"]}', '']
            now = head
        L.append(f'{x["n"]}. `{x["clock"]}` {x["text"]}' + ('　（没把握，听一下）' if x['doubt'] else '') + f'　— {x["clip"]} {x["a"]:.1f}–{x["b"]:.1f} 秒')
    lost = [c for c in data['clips'] if c.get('lost')]
    if lost:
        L += ['', '## 有声音，但没有字幕', '', '不知道里面有没有人说话。有的话，补一份同名字幕再来一次。', '']
        L += [f'- `{c["clock"]}` {c["id"]} {Path(c["file"]).name} · {c["sec"]:.0f} 秒' for c in lost]
    mute = [c for c in data['clips'] if not c['lines']]
    if mute:
        name = {c['file']: c['id'] for c in mute}
        if data['asks']:
            L += ['', '## 这几处没人说话，像是有故事', '', '先别当废片，想起什么就说一句。', '']
            L += [f'- {x["day"]} {x["ask"]}（{"、".join(name[f] for f in x["files"])}）' for x in data['asks']]
        mute = [c for c in mute if not c.get('lost')]
    if mute:
        L += ['', '## 没有人说话的素材', '']
        L += [f'- `{c["clock"]}` {c["id"]} {Path(c["file"]).name} · {c["sec"]:.0f} 秒' for c in mute]
    return '\n'.join(L) + '\n'


def maybe_story(clips):
    """没人说话、但看着像有故事的空镜，挑出来问，最多三个问题。问多了没人答。

    两句对白之间连着拍了好几段、都没说话，并成一组只问一次；一口气拍很久的，单独问。
    """
    runs = [[]]
    for c in clips:                                                          # 已经按时间排好
        if c['lines']:
            runs.append([])
        elif c['sec'] >= 1.5:
            if runs[-1] and (c['day'] != runs[-1][-1]['day'] or c['minute'] - runs[-1][-1]['minute'] > 10):
                runs.append([])
            runs[-1].append(c)
    asks = []
    for r in runs:
        for c in [c for c in r if c['sec'] >= 40]:
            asks.append(dict(weight=c['sec'] / 8, clock=c['clock'], day=c['day'], files=[c['file']], ask=f'一口气拍了 {c["sec"]:.0f} 秒，没人说话。是在等哪一下？'))
        if len(r) >= 3:
            asks.append(dict(weight=len(r), clock=r[0]['clock'], day=r[0]['day'], files=[c['file'] for c in r],
                             ask=f'{r[0]["clock"]} 到 {r[-1]["clock"]} 连着拍了 {len(r)} 段，{"都没有字幕" if any(c.get("lost") for c in r) else "都没说话"}。当时在做什么，还是在等什么？'))
        elif r and (r[0]['minute'] < 6 * 60 or r[0]['minute'] >= 23 * 60):
            asks.append(dict(weight=2.5, clock=r[0]['clock'], day=r[0]['day'], files=[c['file'] for c in r], ask=f'{r[0]["clock"]} 还在拍，那会儿怎么了？'))
    best = sorted(asks, key=lambda x: -x['weight'])[:3]
    return [{k: v for k, v in x.items() if k != 'weight'} for x in sorted(best, key=lambda x: (x['day'], x['clock']))]


def main():
    p = argparse.ArgumentParser(description='把素材里的对白听写成带编号的清单')
    p.add_argument('folder')
    p.add_argument('--out', required=True)
    p.add_argument('--from', dest='subs', help='已经有字幕的文件夹，文件名和素材一样')
    p.add_argument('--silent', action='store_true', help='确定素材里没人说话：不听写，直接出清单')
    p.add_argument('--only', help='只听这几条，写文件名，逗号隔开')
    p.add_argument('--model', default='small', help='听写模型，默认 small；中文听不准就换 medium 或 large-v3')
    p.add_argument('--language', help='zh、en……不写就自动认')
    a = p.parse_args()
    root = Path(a.folder).expanduser().resolve()
    if not root.is_dir():
        sys.exit(f'找不到文件夹：{root}')
    if not shutil.which('ffmpeg'):
        sys.exit('没有找到 ffmpeg，先装上')
    rows, bad = footage.scan(root)
    if a.only:
        want = [x.strip().lower() for x in re.split('[,，]', a.only) if x.strip()]
        rows = [r for r in rows if any(w in (Path(r['file']).stem.lower(), Path(r['file']).name.lower(), r['id']) for w in want)]
    if not rows:
        sys.exit('这个文件夹里没有能用的视频')
    tool = None if a.subs or a.silent else engine()
    if not a.subs and not a.silent and not tool:
        sys.exit(SETUP)
    subs = {}
    if a.subs:
        for f in Path(a.subs).expanduser().rglob('*'):
            if f.suffix.lower() in ('.srt', '.vtt'):
                subs.setdefault(f.stem.lower(), f)
        if not subs:
            sys.exit(f'这个文件夹里没有 .srt 或 .vtt：{a.subs}')
    clips, lines, lost = [], [], []
    with tempfile.TemporaryDirectory() as tmp:
        for k, r in enumerate(rows, 1):
            f, got, gone = root / r['file'], [], False
            db = loud(f)
            if a.subs:
                s = subs.get(f.stem.lower()) or subs.get(f.name.lower())
                if s:
                    got = read_subs(s.read_text(encoding='utf-8', errors='replace'))
                elif db:
                    lost.append(f.name)
                    gone = True
            elif db and max(db) > -50 and not a.silent:
                wav = Path(tmp) / f'{k}.wav'
                subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', str(f), '-map', '0:a:0', '-ac', '1', '-ar', '16000', str(wav)], check=True)
                got = hear(wav, tool, a.model, a.language)
                wav.unlink()
                print(f'{k}/{len(rows)} {f.name}：{len(got)} 句', flush=True)
            got = tidy([(x, min(y, r['sec']), t) for x, y, t in got if x < r['sec']], db)
            w = r['when']
            clips.append(dict(id=r['id'], file=str(f), sec=round(r['sec'], 2), day=f'{w:%m-%d}', clock=f'{w:%H:%M}', minute=w.hour * 60 + w.minute, lines=len(got), lost=gone))
            for x, y, t, doubt in got:
                at = w + footage.timedelta(seconds=x)
                lines.append(dict(n=len(lines) + 1, clip=r['id'], file=str(f), a=x, b=y, text=t, day=f'{at:%m-%d}', clock=f'{at:%H:%M}', part=footage.part_of_day(at), doubt=doubt))
    data = dict(folder=str(root), clips=clips, lines=lines, asks=maybe_story(clips))
    out = Path(a.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    (out / '对白.json').write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    (out / '对白清单.md').write_text(listing(data), encoding='utf-8')
    if lost:
        print(f'有 {len(lost)} 条有声音、没有同名的字幕，清单里单独列出来了。确实没人说话的，不用管')
    if bad:
        print('留意：打不开 ' + '、'.join(bad[:8]))
    if not lines and not a.silent:
        print('一句话都没听到。确认素材里真的没人说话；要是有，换个大一点的模型：--model medium')
    print(f'{len(clips)} 段素材，{len(lines)} 句话，放在 {out}：对白清单.md、对白.json')


if __name__ == '__main__':
    main()
