"""把字画成透明的图，粗剪时盖到画面上。

先用电脑上的浏览器画（Chrome、Edge、Chromium、Brave，字最好看），没有就用 Pillow，都没有就返回 None，
由粗剪把字幕作为可以开关的字幕轨放进视频里。不联网。
"""
import html
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BROWSERS = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/Applications/Chromium.app/Contents/MacOS/Chromium', '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser',
    r'C:\Program Files\Google\Chrome\Application\chrome.exe', r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
    r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe', r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
    'google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser', 'microsoft-edge', 'brave-browser']
FONTS = [
    '/System/Library/Fonts/Hiragino Sans GB.ttc', '/System/Library/Fonts/PingFang.ttc', '/System/Library/Fonts/STHeiti Medium.ttc',
    r'C:\Windows\Fonts\msyhbd.ttc', r'C:\Windows\Fonts\msyh.ttc', r'C:\Windows\Fonts\simhei.ttf',
    '/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc', '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
    '/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc', '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc']
SIZE = dict(say=54, word=84, title=122, bye=64, clock=36)      # 按 1080 宽算
TALL = 400                                                   # 每条字的图有多高，按 1080 宽算
PAGE = 32                                                    # 一页画几条


def browser():
    for b in [os.environ.get('VLOG_BROWSER', '')] + BROWSERS:
        if b and (os.path.isfile(b) or shutil.which(b)):
            return b if os.path.isfile(b) else shutil.which(b)
    return None


def pillow():
    try:
        import PIL  # noqa: F401
    except ImportError:
        return None
    return next((f for f in FONTS if os.path.isfile(f)), None)


def how():
    """这台电脑用什么画字：浏览器、Pillow 或 None。"""
    return '浏览器' if browser() else 'Pillow' if pillow() else None


def page(cues, w):
    k = w / 1080
    row = []
    for c in cues:
        kind = c.get('kind', 'say')
        clock = f'<i>● {html.escape(c["clock"])}</i>' if c.get('clock') else ''
        text = html.escape(c.get('line') or '')
        under = '' if c.get('under') is None else f'<u>{html.escape(c["under"]) or "&nbsp;"}</u>'       # 片名下面那句话，没有也占着位置
        row.append(f'<div class="{kind}">{clock}{"<b>" + text + "</b>" if text else ""}{under}</div>')
    return f'''<!doctype html><meta charset="utf-8"><style>
*{{margin:0;padding:0;box-sizing:border-box}}html,body{{background:transparent;width:{w}px;overflow:hidden}}
div{{width:{w}px;height:{round(TALL * k)}px;padding:0 {round(86 * k)}px;display:flex;flex-direction:column;justify-content:flex-end;align-items:flex-start;overflow:hidden;
font-family:"PingFang SC","Hiragino Sans GB","Microsoft YaHei","Noto Sans CJK SC","Source Han Sans SC",sans-serif;color:#fff;
text-shadow:0 {2 * k}px {4 * k}px rgba(0,0,0,.7),0 0 {14 * k}px rgba(0,0,0,.5),0 0 {36 * k}px rgba(0,0,0,.4)}}
i{{font-style:normal;font-weight:600;font-size:{SIZE["clock"] * k}px;letter-spacing:.06em;line-height:1.5;margin-bottom:{8 * k}px;font-variant-numeric:tabular-nums}}
b{{font-weight:600;font-size:{SIZE["say"] * k}px;line-height:1.36;letter-spacing:.01em;padding-bottom:{6 * k}px}}
u{{text-decoration:none;font-weight:600;font-size:{SIZE["say"] * k}px;line-height:1.36;margin-top:{26 * k}px;padding-bottom:{6 * k}px}}
.word b{{font-size:{SIZE["word"] * k}px;font-weight:700;letter-spacing:.04em}}
.title b{{font-size:{SIZE["title"] * k}px;font-weight:800;letter-spacing:.02em;line-height:1.16}}
.bye{{align-items:center;justify-content:center}}.bye b{{font-size:{SIZE["bye"] * k}px;font-weight:500;letter-spacing:.16em}}
</style>{"".join(row)}'''


def by_browser(cues, folder, w):
    exe, out, h = browser(), [], round(TALL * w / 1080)
    for p in range(0, len(cues), PAGE):
        part = cues[p:p + PAGE]
        (folder / f'ink{p}.html').write_text(page(part, w), encoding='utf-8')
        shot = folder / f'ink{p}.png'
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) if sys.version_info >= (3, 10) else tempfile.TemporaryDirectory() as home:
            cmd = [exe, '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check', '--disable-background-networking', '--hide-scrollbars',
                   '--force-device-scale-factor=1', '--default-background-color=00000000', f'--user-data-dir={home}', f'--window-size={w},{h * len(part)}',
                   f'--screenshot={shot}', (folder / f'ink{p}.html').resolve().as_uri()]
            if sys.platform.startswith('linux'):
                cmd.insert(1, '--no-sandbox')
            try:
                subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
            except (OSError, subprocess.TimeoutExpired):
                return None
        if not shot.is_file():
            return None
        for i in range(len(part)):
            f = folder / f'ink{p + i:04d}_.png'
            r = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', str(shot), '-vf', f'crop={w}:{h}:0:{i * h},format=rgba', '-frames:v', '1', '-update', '1', str(f)],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if r.returncode:
                return None
            out.append(f)
    return out


def by_pillow(cues, folder, w):
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    file, k, out = pillow(), w / 1080, []
    h, left = round(TALL * k), round(86 * k)

    def font(size):
        return ImageFont.truetype(file, max(8, round(size * k)))

    def wrap(text, f):
        lines = ['']
        for ch in text:
            if f.getlength(lines[-1] + ch) > w - 2 * left:
                lines.append('')
            lines[-1] += ch
        return lines
    for n, c in enumerate(cues):
        kind = c.get('kind', 'say')
        f, small = font(SIZE.get(kind, SIZE['say'])), font(SIZE['clock'])
        rows = [(x, f) for x in wrap(c['line'], f)] if c.get('line') else []
        if c.get('clock'):
            rows.insert(0, ('● ' + c['clock'], small))
        if c.get('under') is not None:                                       # 片名下面那句话，没有也占着位置
            rows += [(x, font(SIZE['say'])) for x in wrap(c['under'] or ' ', font(SIZE['say']))]
        high = [round(g.size * 1.36) for _, g in rows]
        y = (h - sum(high)) // 2 if kind == 'bye' else h - sum(high) - round(6 * k)
        ink = Image.new('L', (w, h), 0)
        d = ImageDraw.Draw(ink)
        for (text, g), t in zip(rows, high):
            d.text(((w - g.getlength(text)) / 2 if kind == 'bye' else left, y), text, font=g, fill=255)
            y += t
        dark = ink.filter(ImageFilter.GaussianBlur(max(1, 6 * k))).point(lambda v: min(150, v * 2))
        im = Image.new('RGBA', (w, h), (0, 0, 0, 0))
        im.putalpha(dark)
        im.paste(Image.new('RGBA', (w, h), (255, 255, 255, 255)), (0, 0), ink)
        o = folder / f'ink{n:04d}_.png'
        im.save(o)
        out.append(o)
    return out


def draw(cues, folder, w):
    """每条字一张透明的图，都一样大。画不了返回 None。"""
    folder = Path(folder)
    got = by_browser(cues, folder, w) if browser() else None
    return got or (by_pillow(cues, folder, w) if pillow() else None)


def track(cues, folder, w, total, fps):
    """给 ffmpeg 的字幕画面：一串图，每张从哪一帧开始写得死死的，没有字的时候是空图。

    返回 (图的文件名, 每张图从第几帧开始的算式, 每一刻放在哪个高度的算式)。
    """
    pics = draw(cues, folder, w)
    if not pics:
        return None
    folder, h = Path(folder), round(TALL * w / 1080)
    blank = folder / 'blank.png'
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'lavfi', '-i', f'color=black@0:s={w}x{h},format=rgba', '-frames:v', '1', '-update', '1', str(blank)], check=True)
    row = []                                                     # (从第几帧开始, 哪张图)
    tall = w * 16 / 9
    low, up, mid = tall * .775 - h, tall * .25 - h, tall * .5 - h / 2      # 字的下沿：下面让出平台按钮，上面让出顶栏
    where, now = [f'{low:.0f}'], 0
    for c, f in zip(cues, pics):
        if c['start'] > now or not row:
            row.append((now, blank))
        if row[-1][0] == c['start']:
            row.pop()
        row.append((c['start'], f))
        now = c['end']
        y = mid if c.get('kind') == 'bye' else up if c.get('up') else low
        if y != low:
            where.append(f'between(t,{(c["start"] - .5) / fps:.4f},{(c["end"] - .5) / fps:.4f})*({y - low:.0f})')
    if now < total:
        row.append((now, blank))
    row.append((total + fps, blank))                              # ffmpeg 会丢掉最后一张，垫一张空的在片子外面
    for i, (_, f) in enumerate(row):
        shutil.copyfile(f, folder / f'track{i:04d}.png')
    return folder / 'track%04d.png', '+'.join(f'eq(N,{i})*{n}' for i, (n, _) in enumerate(row)), '+'.join(where)


if __name__ == '__main__':
    print(json.dumps(dict(画字用=how(), 浏览器=browser(), 字体=pillow()), ensure_ascii=False))
