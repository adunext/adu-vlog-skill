import copy
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import ink
import template as T

ONE = T.template('one-day')


def info(f):
    return dict(sec=30.0, video=True, audio='静音' not in f, hdr=False, pq=False)


def filled(short=True):
    """一张填好的表：每一镜用不同的素材，时间往前走。"""
    job = T.blank(ONE, short)
    job.update(title='第一次做碗', type='日常', type_ok='对', answers=dict(surprise='碗塌了', feeling='跳过'), music=dict(file='歌.mp3', bpm=128, first_beat=0))
    for i, s in enumerate(job['shots']):
        s.update(file=f'{i}.mov', at=1, why='看得清', event=f'事{i % 4}')
        if s['section'] != 'teaser':
            s['clock'] = f'{10 + i // 6}:{i % 6 * 10:02d}'
    for name, n in (('into', 0), ('slow', 0), ('end', 0)):
        s = [x for x in job['shots'] if x['section'] == name][n]
        s.update(sound='对白', say=['我们先去吃饭'], keep=[.2, 2.0])
    return job


def shots(job, name):
    return [s for s in job['shots'] if s['section'] == name]


class Template(unittest.TestCase):
    def wrong(self, job, text):
        with self.assertRaises(T.Problem) as e:
            T.plan(job, ONE, info)
        self.assertIn(text, str(e.exception))

    def test_every_template_is_complete(self):
        for f in T.HOME.glob('*.json'):
            t = json.loads(f.read_text(encoding='utf-8'))
            self.assertEqual(t['id'], f.stem)
            self.assertEqual(len({s['id'] for s in t['sections']}), len(t['sections']))
            slow_beat = 60 / t['music']['bpm'][0]
            for s in t['sections']:
                self.assertIn(s['cut'], ('beat', 'action', 'speech'))
                self.assertLessEqual(len(s['roles']), s['shots'][1])
                self.assertTrue(s['do'] and s['sound'] and s['missing'])
                for k in ('standard', 'short'):
                    self.assertLessEqual(s['shots'][0] * s['seconds'][0], s['bars'][k] * t['beats_per_bar'] * slow_beat, s['name'])
                    self.assertGreater(s['shots'][1] * s['seconds'][1], s['bars'][k] * t['beats_per_bar'] * slow_beat, s['name'])

    def test_plan_fills_the_music(self):
        for short, bars in ((True, 34), (False, 68)):
            job = filled(short)
            rows, total, _ = T.plan(job, ONE, info)
            self.assertEqual(total, round(bars * 4 * 60 / 128 * T.FPS))
            self.assertEqual(rows[0]['start'], 0)
            for a, b in zip(rows, rows[1:]):
                self.assertEqual(a['end'], b['start'])
                self.assertLess(a['start'], a['end'])
            for r in rows:
                if r.get('keep'):
                    self.assertGreaterEqual(r['end'] - r['start'], r['keep'][1] * T.FPS - 1e-6)

    def test_teaser_cuts_on_the_beat(self):
        rows, _, _ = T.plan(filled(), ONE, info)
        for r in [r for r in rows if r['section'] == 'teaser'][1:]:
            beats = r['start'] / T.FPS / (60 / 128)
            self.assertLess(abs(beats - round(beats)) * 60 / 128, 1 / T.FPS)

    def test_asks_before_cutting(self):
        job = filled()
        job['answers']['surprise'] = ''
        self.wrong(job, '哪一刻最意外？')
        job['answers']['surprise'] = '跳过'
        T.plan(job, ONE, info)

    def test_tells_everything_at_once(self):
        job = T.blank(ONE)
        job['music']['bpm'] = 128
        with self.assertRaises(T.Problem) as e:
            T.plan(job, ONE, info)
        self.assertGreater(len(str(e.exception).split('\n')), 20)

    def test_mistakes(self):
        def case(text, change):
            job = filled()
            change(job)
            with self.subTest(text):
                self.wrong(job, text)
        case('时间倒着走', lambda j: shots(j, 'end')[-1].update(clock='06:00'))
        case('先认清类型', lambda j: j.update(type=''))
        case('类型还没跟用户确认', lambda j: j.update(type_ok=''))
        case('不认识的栏位：sond', lambda j: shots(j, 'main')[0].update(sond='动作'))
        case('没写时间', lambda j: shots(j, 'start')[0].update(clock=''))
        case('用了同一段素材', lambda j: shots(j, 'main')[1].update(file=shots(j, 'main')[0]['file']))
        case('预告里有、正片里没有', lambda j: shots(j, 'teaser')[0].update(event='没拍的事'))
        case('写上 keep', lambda j: shots(j, 'into')[0].pop('keep'))
        case('要同时写 sound', lambda j: shots(j, 'pack')[0].update(quiet=True))
        case('没有声音', lambda j: shots(j, 'into')[0].update(file='静音.mov'))
        case('没写为什么', lambda j: shots(j, 'pack')[0].update(why=''))
        case('缺：完成', lambda j: [s for s in shots(j, 'main') if s['role'] == '完成'][0].update(role='过程'))
        case('先后不对', lambda j: (shots(j, 'ready')[0].update(role='就绪'), shots(j, 'ready')[-1].update(role='准备')))
        case('只有', lambda j: shots(j, 'end')[0].update(keep=[0, 20.0]))
        case('先量节拍', lambda j: j['music'].update(bpm=0))
        case('这一段不能少', lambda j: j.update(shots=[s for s in j['shots'] if s['section'] != 'main']))
        case('都删掉', lambda j: [s.update(file='') for s in shots(j, 'shift')])
        case('秒，多了', lambda j: shots(j, 'end')[0].update(keep=[0, 20.0]))
        case('同一段素材', lambda j: shots(j, 'teaser')[1].update(file=shots(j, 'teaser')[0]['file']))
        case('10 个字以内', lambda j: j.update(title='一个特别特别特别长的片名'))

    def test_uses_the_real_shooting_time(self):
        day = datetime(2026, 5, 1, 10, 0).astimezone()

        def dated(change=lambda n: timedelta()):
            def look(f):
                n = int(f.split('.')[0])
                return dict(info(f), when=day + timedelta(minutes=10 * n) + change(n))
            return look

        def case(text, job, look):
            with self.subTest(text), self.assertRaises(T.Problem) as e:
                T.plan(job, ONE, look)
            self.assertIn(text, str(e.exception))
        job = filled()
        for i, s in enumerate(job['shots']):
            if s['section'] != 'teaser':
                s['clock'] = f'{day + timedelta(minutes=10 * i):%H:%M}'
        T.plan(job, ONE, dated())
        k = len(job['shots']) - 1
        case('素材跨了 2 天', job, dated(lambda n: timedelta(days=n == k)))
        case('文件是', job, dated(lambda n: timedelta(hours=2 * (n > 20))))
        late = copy.deepcopy(job)
        for s in late['shots'][-3:]:
            s['clock'] = '后来'                                # 换个说法，也不能倒放
        case('时间倒着走', late, dated(lambda n: timedelta(hours=-3 * (n == k))))
        late['file_time'] = False
        T.plan(late, ONE, dated(lambda n: timedelta(hours=-3 * (n == k))))

    def test_past_midnight_is_the_same_day(self):
        job = filled()
        for s in job['shots']:
            if s['section'] != 'teaser':
                s['clock'] = ''
        shots(job, 'start')[0]['clock'], shots(job, 'end')[0]['clock'] = '22:10', '00:20'
        rows, _, _ = T.plan(job, ONE, info)
        self.assertEqual([c[2] for c in T.clocks(rows)], ['22:10', '00:20'])

    def test_missing_parts_can_go(self):
        job = filled()
        job['shots'] = [s for s in job['shots'] if s['section'] not in ('ready', 'shift', 'pack')]
        rows, total, warn = T.plan(job, ONE, info)
        self.assertEqual(total, round((34 - 2 - 2 - 2) * 4 * 60 / 128 * T.FPS))
        self.assertEqual(sum('整段拿掉' in w for w in warn), 3)
        for a, b in zip(rows, rows[1:]):
            self.assertEqual(a['end'], b['start'])

    def test_speech_keeps_a_breath(self):
        rows, _, _ = T.plan(filled(), ONE, info)
        for r in [r for r in rows if r.get('keep')]:
            self.assertGreaterEqual(r['end'] - r['start'], (r['keep'][1] + T.TAIL) * T.FPS - 1e-6)
            a, b = T.heard_part(r)
            self.assertAlmostEqual(b, r['start'] / T.FPS + r['keep'][1] + T.TAIL, places=2)
            self.assertLess(a, r['start'] / T.FPS + r['keep'][0])

    def test_title_stays_two_beats(self):
        for short in (True, False):
            rows, _, _ = T.plan(filled(short), ONE, info)
            r = next(r for r in rows if r['role'] == '点题')
            self.assertGreaterEqual(r['end'] - r['start'], round(2 * 60 / 128 * T.FPS) - 1)

    def test_no_teaser_is_fine(self):
        job = filled()
        job['shots'] = [s for s in job['shots'] if s['section'] != 'teaser']
        rows, _, warn = T.plan(job, ONE, info)
        self.assertEqual((rows[0]['section'], rows[0]['start']), ('start', 0))
        self.assertTrue(any('没有选镜头' in w for w in warn))

    def test_goodbye_and_captions(self):
        job = filled()
        job['goodbye'] = '明天见'
        rows, total, _ = T.plan(job, ONE, info)
        self.assertTrue(rows[-1]['black'])
        self.assertEqual(rows[-1]['end'], total)
        cues = T.captions(rows, job['title'])
        self.assertIn('第一次做碗', [c[2] for c in cues])
        self.assertEqual(cues[-1][2], '明天见')
        self.assertTrue(all(a < b <= total for a, b, _ in cues))
        clock = T.clocks(rows)
        self.assertTrue(all(a[1] <= b[0] for a, b in zip(clock, clock[1:])))
        self.assertTrue(all(b - a <= 2 * T.FPS for a, b, _ in clock))
        self.assertGreaterEqual(clock[0][0], shots(dict(shots=rows), 'start')[0]['start'])

    def test_music_steps_back_for_speech(self):
        rows, total, _ = T.plan(filled(), ONE, info)
        g = T.duck(rows, total)
        r = next(r for r in rows if r.get('sound') == '对白')
        middle = r['start'] / T.FPS + 1.0
        self.assertAlmostEqual(20 * math.log10(g[int(middle * 100)]), -16, places=1)
        self.assertEqual(g[100], 1)
        r['quiet'] = True
        self.assertLess(T.duck(rows, total)[int(middle * 100)], .02)
        self.assertLess(g[-1], .01)

    def test_beat_finder(self):
        random.seed(3)
        for bpm, first in ((128, .31), (96, .12), (120.5, .2)):
            on = [random.random() * .2 for _ in range(6000)]
            k = 0
            while (first + k * 60 / bpm) * 100 < 5998:
                on[int((first + k * 60 / bpm) * 100)] += 5 if k % 2 == 0 else 4
                k += 1
            got, at, _ = T.find_beat(on)
            step = 60 / got
            off = (at - first) % step
            self.assertAlmostEqual(got, bpm, delta=.1)
            self.assertLess(min(off, step - off), .03)

    def test_colour_table(self):
        with tempfile.TemporaryDirectory() as d:
            T.sdr_table(Path(d) / 'a.cube')
            rows = [[float(v) for v in x.split()] for x in (Path(d) / 'a.cube').read_text().split('\n')[1:] if x]
        self.assertEqual(len(rows), 33 ** 3)
        self.assertTrue(all(0 <= v <= 1 for r in rows for v in r))
        grey = [rows[i * (1 + 33 + 33 * 33)] for i in range(33)]
        self.assertTrue(all(max(r) - min(r) < .01 for r in grey))
        self.assertTrue(all(a[1] <= b[1] for a, b in zip(grey, grey[1:])))
        self.assertLess(grey[24][1], .7)                       # 参考白不能顶到最亮


class Music(unittest.TestCase):
    def test_built_in_songs_are_really_there(self):
        """自带的歌：文件在、能随便用、来源写清楚、够标准版用、拍子在模板要的范围里。"""
        lo, hi = ONE['music']['bpm']
        self.assertGreaterEqual(len(T.songs()), 2)
        for s in T.songs():
            f = T.song_path('自带:' + s['id'], '/没有这个地方')
            self.assertTrue(f.is_file(), s['id'])
            self.assertTrue(s['license'].startswith('CC0') and s['source'].startswith('https://') and s['artist'])
            self.assertTrue(lo <= s['bpm'] <= hi)
            self.assertGreater(s['sec'] - s['first_beat'], sum(x['bars']['standard'] for x in ONE['sections']) * ONE['beats_per_bar'] * 60 / s['bpm'])
        self.assertEqual({f.name for f in T.MUSIC.glob('*.mp3')} - {s['file'] for s in T.songs()}, set())
        with self.assertRaises(T.Problem):
            T.song_path('自带:没有', '.')

    def test_new_table_has_a_song(self):
        m = T.blank(ONE)['music']
        self.assertTrue(T.song_path(m['file'], '.').is_file())
        self.assertTrue(m['bpm'])

    def test_the_original_song_is_picked_up(self):
        """把模板原来那首歌放进 music/我的/，出表的时候就用它；仓库里不带它。"""
        here = T.MINE
        with tempfile.TemporaryDirectory() as d:
            T.MINE = Path(d)
            try:
                self.assertIsNone(T.right_song(ONE))
                (Path(d) / '别的歌.mp3').write_bytes(b'x')
                self.assertIsNone(T.right_song(ONE))
                (Path(d) / 'Brown Eyed Girls - Abra_cadabra.m4a').write_bytes(b'x')
                self.assertEqual(T.right_song(ONE).name, 'Brown Eyed Girls - Abra_cadabra.m4a')
            finally:
                T.MINE = here
        job = dict(music=dict(file='自带:happy-dance', bpm=1, first_beat=9))
        T.built_in(job['music'])
        self.assertAlmostEqual(job['music']['bpm'], 120, delta=.1)                 # 换自带的歌，只改名字就行
        self.assertLess(job['music']['first_beat'], .1)
        self.assertIn('music/我的/', (T.MUSIC.parent / '.gitignore').read_text(encoding='utf-8'))

    def test_your_own_song_comes_first(self):
        with tempfile.TemporaryDirectory() as d:
            one = T.songs()[0]['file']
            self.assertEqual(T.song_path(one, d), T.MUSIC / one)
            (Path(d) / one).write_bytes(b'x')
            self.assertEqual(T.song_path(one, d), Path(d) / one)

    @unittest.skipUnless(shutil.which('ffmpeg'), '没有 ffmpeg')
    def test_beat_numbers_match_the_files(self):
        for s in T.songs():
            bpm, first, _ = T.beat_of(T.MUSIC / s['file'])
            self.assertAlmostEqual(bpm, s['bpm'], delta=.05)
            step = 60 / bpm
            off = abs(first - s['first_beat']) % step
            self.assertLess(min(off, step - off), .03)


class RealLife(unittest.TestCase):
    """拿真实素材试剪时碰到的事。"""

    def test_looking_back_a_few_minutes_is_fine(self):
        job = filled()
        a, b = shots(job, 'pack')[-1], shots(job, 'end')[0]
        a['clock'], b['clock'] = '23:08', '23:01'
        for s in shots(job, 'end')[1:]:
            s['clock'] = ''
        T.plan(job, ONE, info)

    def test_dialogue_by_number(self):
        """只写对白编号，素材、进出点、字幕、时间都带出来；前一句的尾巴不带进来。"""
        say = [(1, 'a.mov', 2.0, 4.0, '你想做什么呀'), (2, 'a.mov', 4.02, 6.0, '我想做一个小碗'), (3, 'b.mov', 1.0, 2.0, '走吧')]
        data = dict(lines=[dict(n=n, file=f, a=a, b=b, text=x, clock='20:24') for n, f, a, b, x in say])
        job = dict(shots=[dict(line=[1, 2]), dict(line=2, say=['我想做小碗']), dict(line='', file='c.mov')])
        T.from_lines(job, data)
        a, b, c = job['shots']
        self.assertEqual((a['file'], a['at'], a['keep'], a['sound'], a['clock']), ('a.mov', 1.8, [.2, 4.2], '对白', '20:24'))
        self.assertEqual([(x['text'], x['at']) for x in a['say']], [('你想做什么呀', .2), ('我想做一个小碗', 2.22)])
        self.assertGreaterEqual(b['at'], 3.96)
        self.assertLess(T.heard_part(dict(start=0, end=300, at=1.8, keep=a['keep'], tail=a['tail']))[1], 4.6)
        one = dict(shots=[dict(line=1, at=5)])
        self.assertIn('不算数', T.from_lines(one, data)[0])
        self.assertLess(one['shots'][0]['tail'], .06)                          # 下一句紧跟着，尾巴只留一点点，不漏进它的头一个字
        self.assertEqual((b['say'], c['file']), (['我想做小碗'], 'c.mov'))
        for bad, text in (([1, 3], '拆成几镜'), (9, '清单里没有 9')):
            with self.assertRaises(T.Problem) as e:
                T.from_lines(dict(shots=[dict(line=bad)]), data)
            self.assertIn(text, str(e.exception))

    def test_a_little_short_is_fine(self):
        """差零点几秒，每镜多停一会儿补上，不来回折腾；差得多才说，而且不说「差 0.0 秒」。"""
        job, sec = filled(), next(s for s in ONE['sections'] if s['id'] == 'pack')
        need = sec['bars']['short'] * 4 * 60 / 128
        g = shots(job, 'pack')
        for s in g[2:]:
            job['shots'].remove(s)
        self.assertLess(2 * sec['seconds'][1] * .6, need)
        T.plan(job, ONE, info)
        self.assertEqual((T.up1(.004), T.up1(.2), T.up1(1.31)), ('0.1', '0.2', '1.4'))

    def test_sections_can_be_longer_or_shorter(self):
        job = filled()
        shots(job, 'end')[0].update(keep=[0, 9.0])
        with self.assertRaises(T.Problem) as e:
            T.plan(job, ONE, info)
        self.assertIn('"bars": {"end":', str(e.exception))
        job['bars'] = dict(end=8)
        rows, total, _ = T.plan(job, ONE, info)
        self.assertEqual(total, round((34 + 4) * 4 * 60 / 128 * T.FPS))
        s = next(s for s in shots(job, 'main') if not s.get('sound'))
        s['most'] = .9
        r = next(r for r in T.plan(job, ONE, info)[0] if r['n'] == job['shots'].index(s) + 1)
        self.assertLessEqual(r['end'] - r['start'], 27)

    def test_clock_comes_with_the_words(self):
        """时间和那句话一起出来，不会先在下面、再被顶上去。"""
        say = [dict(start=6, end=80, line='走吧', kind='say', up=False)]
        w = T.stack(say, [(0, 60, '07:20')])
        self.assertEqual([(c['start'], c['line'], c['clock']) for c in w], [(6, '走吧', '07:20'), (66, '走吧', '')])
        w = T.stack([dict(say[0], start=45)], [(0, 60, '07:20')])
        self.assertEqual([(c['start'], c['end'], c['line'], c['clock']) for c in w], [(0, 45, '', '07:20'), (45, 80, '走吧', '')])

    def test_stops_before_the_same_clip_is_used_again(self):
        """同一条素材接着用两次，前一镜自己停在后一镜开始的地方。"""
        job = filled()
        a, b = shots(job, 'main')[:2]
        b.update(file=a['file'], at=a['at'] + 2.0)
        rows, *_ = T.plan(job, ONE, info)
        x = next(r for r in rows if r['file'] == a['file'] and r['at'] == a['at'] and r['section'] == 'main')
        self.assertLessEqual((x['end'] - x['start']) / T.FPS, 2.05)


class Words(unittest.TestCase):
    def test_words_on_the_picture(self):
        """画面上的字不重叠，每一句都在，片名、时间、告别都有。"""
        job = filled()
        job['goodbye'] = '明天见'
        rows, total, _ = T.plan(job, ONE, info)
        w = T.on_screen(rows, job['title'])
        self.assertTrue(all(a['end'] <= b['start'] for a, b in zip(w, w[1:])))
        self.assertEqual((w[-1]['kind'], w[-1]['line'], w[-1]['end']), ('bye', '明天见', total))
        self.assertIn(('title', '第一次做碗'), {(c['kind'], c['line']) for c in w})
        self.assertTrue(any(c['clock'] for c in w))
        self.assertEqual({x[2] for x in T.captions(rows, job['title'])}, {c['line'] for c in w} - {''})


@unittest.skipUnless(shutil.which('ffmpeg'), '没有 ffmpeg')
class Cut(unittest.TestCase):
    @unittest.skipUnless(ink.how(), '这台电脑画不了字')
    def test_words_change_on_the_exact_frame(self):
        """紧挨着的两句字幕，换镜头那一帧就要换过来，不能上一句多挂一帧。"""
        here, long = (T.W, T.H), '国国国国国国国国国国'
        cues = [dict(start=7, end=20, line='国国'), dict(start=20, end=33, line=long), dict(start=47, end=61, line='国国'), dict(start=61, end=83, line=long, up=True), dict(start=83, end=90, line='国国')]
        with tempfile.TemporaryDirectory() as d:
            T.W, T.H = 270, 480
            try:
                T.cut(dict(music=dict(first_beat=0)), [dict(n=0, black=True, start=0, end=90)], 90, Path(d), T.song_path('自带:funky-pop', d), [dict(dict(clock='', kind='say', up=False), **c) for c in cues])
            finally:
                T.W, T.H = here
            raw = T.ff(['-i', str(Path(d) / '粗剪.mp4'), '-f', 'rawvideo', '-pix_fmt', 'gray', '-'])
        n = 270 * 480
        light = [sum(v > 128 for v in raw[i * n:(i + 1) * n]) for i in range(len(raw) // n)]
        self.assertEqual(len(light), 90)
        edge = [i for i in range(1, 90) if abs(light[i] - light[i - 1]) > 40]
        self.assertEqual(edge, [7, 20, 33, 47, 61, 83])

    def test_rough_cut(self):
        """用生成的画面和声音走一遍：没有预告和告别以外的假设，出来的长度、尺寸、响度都要对。"""
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)

            def make(*a):
                subprocess.run(['ffmpeg', '-v', 'error', '-y', *a], check=True)
            make('-f', 'lavfi', '-i', 'testsrc2=s=192x108:r=30:d=12', '-f', 'lavfi', '-i', 'sine=440:d=12', '-shortest', '-c:v', 'libx264', '-preset', 'ultrafast', str(d / 'a.mp4'))
            make('-f', 'lavfi', '-i', 'sine=110:d=70', '-af', 'tremolo=f=2.1333:d=0.9', str(d / '歌.wav'))
            job = filled()
            job['goodbye'] = '明天见'
            for i, s in enumerate(job['shots']):
                s['file'] = f'{i}.mp4'
                os.link(d / 'a.mp4', d / s['file'])
            job['music']['file'] = '歌.wav'
            (d / '表.json').write_text(json.dumps(job, ensure_ascii=False), encoding='utf-8')
            before = (d / 'a.mp4').read_bytes()
            here = (T.W, T.H)
            T.W, T.H = 108, 192
            try:
                T.work(type('A', (), dict(job=str(d / '表.json'), out=str(d / '出')))(), True)
            finally:
                T.W, T.H = here
            self.assertEqual(before, (d / 'a.mp4').read_bytes())
            p = json.loads(subprocess.run(['ffprobe', '-v', 'error', '-count_packets', '-show_streams', '-of', 'json', str(d / '出' / '粗剪.mp4')], stdout=subprocess.PIPE).stdout)['streams']
            _, total, _ = T.plan(job, ONE, info)
            v = next(s for s in p if s['codec_type'] == 'video')
            self.assertEqual((v['width'], v['height'], int(v['nb_read_packets'])), (108, 192, total))
            self.assertTrue(any(s['codec_type'] == 'audio' for s in p))
            self.assertAlmostEqual(T.loudness(d / '出' / '粗剪.mp4'), -14, delta=1)
            for f in ('字幕.srt', '时间字幕.srt'):
                self.assertTrue(re.match(r'1\n00:00:\d\d,\d{3} --> ', (d / '出' / f).read_text(encoding='utf-8')))


if __name__ == '__main__':
    unittest.main()
