import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import ink
import listen as L
import story as S
import template as T

DAY = datetime(2026, 5, 1, 8, 0).astimezone()
SAY = ['好大的雪', '雪山下面吃泡面', '那是牦牛吗', '真的是牦牛！', '那上面有雪', '今天值了']


def data():
    lines = [dict(n=i + 1, clip=f'c{i}', file=f'{i}.mov', a=1.0, b=4.0, text=t, day='05-01', clock='', part='', doubt=False) for i, t in enumerate(SAY)]
    return dict(folder='.', lines=lines, clips=[], asks=[dict(files=['9.mov', '10.mov'], day='05-01', clock='17:10', ask='17:10 到 17:28 连着拍了 5 段，都没说话。当时在等什么？')])


def info(f):
    n = int(''.join(c for c in Path(f).stem if c.isdigit()) or 0)
    return dict(sec=20.0, video=True, audio='静音' not in f, hdr=False, pq=False, when=DAY + timedelta(hours=n))


def job():
    say = [dict(part=p, line=n, why='故事要用') for p, n in (('起因', 1), ('小事', 2), ('转折', 3), ('转折', 4), ('落点', 5))]
    say[3]['quiet'] = True
    return dict(type='旅行', type_ok='对，就是旅行', story='顶着大雪出门，第一次亲眼看到牦牛', title='看牦牛', goodbye='',
                answers=dict(surprise='突然看到一群牦牛', feeling='跳过'), told=['腿一直在抖'], music=dict(file='自带:funky-pop', bpm=120, first_beat=0), lines='对白.json', shots=say)


def quick(part, n, sec=1.0):
    return dict(part=part, file=f'{n}.mov', at=8, sec=sec, pace='卡点', why='赶路')


class Story(unittest.TestCase):
    def wrong(self, j, text, look=info):
        with self.assertRaises(T.Problem) as e:
            S.plan(j, data(), look)
        self.assertIn(text, str(e.exception))

    def test_a_good_one_passes(self):
        pics, sounds, total, warn, more = S.plan(job(), data(), info)
        self.assertEqual(pics[0]['start'], 0)
        self.assertEqual(pics[-1]['end'], total)
        for a, b in zip(pics, pics[1:]):
            self.assertEqual(a['end'], b['start'])
        self.assertEqual(len(sounds), 5)
        self.assertEqual(more['asks'][0]['files'][0], '9.mov')

    def test_the_four_rules(self):
        """片子里讲的四条，一条一条都要拦得住。"""
        def case(text, change):
            j = job()
            change(j)
            with self.subTest(text):
                self.wrong(j, text)
        case('先认清类型', lambda j: j.update(type=''))
        case('类型还没跟用户确认', lambda j: j.update(type_ok=''))
        case('清单里没有 99', lambda j: j['shots'][0].update(line=99))
        case('最多三成', lambda j: j['shots'].insert(1, quick('起因', 0, 9)))
        case('哪一刻最意外？', lambda j: j['answers'].update(surprise=''))
        case('哪一刻最有感觉？', lambda j: j['answers'].update(feeling=''))
        case('素材里没人说过', lambda j: j['shots'].insert(1, dict(part='起因', file='0.mov', at=8, sec=2, why='空镜', say='这趟旅行让我们收获了友谊')))

    def test_mistakes(self):
        def case(text, change):
            j = job()
            change(j)
            with self.subTest(text):
                self.wrong(j, text)
        case('「转折」空着', lambda j: j.update(shots=[s for s in j['shots'] if s['part'] != '转折']))
        case('story 空着', lambda j: j.update(story=''))
        case('没写为什么', lambda j: j['shots'][0].update(why=''))
        case('时间倒着走', lambda j: j['shots'][0].update(line=6))
        case('同一句不要放两遍', lambda j: j['shots'].insert(1, copy.deepcopy(j['shots'][0])))
        case('不能卡点', lambda j: j['shots'][0].update(pace='卡点'))
        case('中间不卡点', lambda j: j['shots'].insert(3, quick('转折', 2)))
        case('先后不对', lambda j: j['shots'].reverse())
        case('对不上', lambda j: j['shots'][0].update(say='我们的友谊地久天长'))
        case('同一段素材', lambda j: j['shots'].insert(1, dict(part='起因', file='0.mov', at=2, sec=2, why='空镜')))
        case('只剩', lambda j: j['shots'].insert(1, dict(part='起因', file='0.mov', at=19, sec=4, why='空镜')))
        case('要同时写 sound', lambda j: j['shots'].insert(1, dict(part='起因', file='0.mov', at=8, sec=2, why='空镜', quiet=True)))
        case('至少先看见他', lambda j: j['shots'][0].update(cover=[dict(file='0.mov', at=9, sec=3.2)]))
        case('没写用哪条素材', lambda j: j['shots'].insert(1, dict(part='起因', why='空镜')))

    def test_what_the_user_said_may_be_written(self):
        j = job()
        j['shots'].insert(1, dict(part='起因', file='0.mov', at=8, sec=2, why='他说的', say='腿一直在抖', sound='环境'))
        S.plan(j, data(), info)
        j['shots'][0]['say'] = '好大的雪啊'                          # 用户改了一个字
        S.plan(j, data(), info)

    def test_beat_cuts_keep_apart(self):
        long = data()
        for x in long['lines']:
            x['b'] = 9.0
        j = job()
        j['shots'].insert(1, dict(quick('起因', 0, .5), at=12))
        j['shots'].insert(3, dict(quick('小事', 1, .5), at=12))
        pics, *_ = S.plan(j, long, info)
        for r in [r for r in pics if r['pace']]:
            self.assertLess(abs(r['end'] / 30 / .5 - round(r['end'] / 30 / .5)) * .5, 1.01 / 30)          # 切在拍子上
        for x in long['lines']:
            x['b'] = 4.0
        with self.assertRaises(T.Problem) as e:
            S.plan(j, long, info)
        self.assertIn('两段卡点只隔了', str(e.exception))

    def test_a_line_is_never_cut(self):
        pics, sounds, *_ = S.plan(job(), data(), info)
        for s in sounds:
            self.assertAlmostEqual(s['keep'][0], T.BEFORE, places=2)
            self.assertGreaterEqual((s['end'] - s['start']) / 30, s['keep'][1] + T.TAIL - .04)

    def test_neighbours_do_not_leak_in(self):
        d = data()
        d['lines'][1].update(file='0.mov', a=4.1, b=6.0)
        pics, sounds, *_ = S.plan(job(), d, lambda f: dict(info(f), when=DAY))
        self.assertLessEqual(sounds[0]['at'] + (sounds[0]['end'] - sounds[0]['start']) / 30, 4.1 + .02)

    def test_cover_keeps_the_voice(self):
        j = job()
        j['shots'][0]['cover'] = [dict(file='0.mov', at=12, sec=1.5)]
        pics, sounds, total, *_ = S.plan(j, data(), info)
        self.assertEqual([p.get('cover', False) for p in pics[:2]], [False, True])
        self.assertEqual((sounds[0]['start'], sounds[0]['end']), (pics[0]['start'], pics[1]['end']))

    def test_opening_may_borrow_a_line(self):
        j = job()
        j['shots'].insert(0, dict(part='开场', line=4, why='先听见这一句'))
        S.plan(j, data(), info)

    def test_words_do_not_overlap(self):
        j = job()
        j['goodbye'] = '到家了'
        pics, sounds, total, *_ = S.plan(j, data(), info)
        raw = S.words(pics, sounds, j)
        w, sub = S.together(raw), S.spoken(raw)
        for x in (w, sub):
            self.assertTrue(all(a['end'] <= b['start'] for a, b in zip(x, x[1:])))
            self.assertEqual((x[-1]['line'], x[-1]['end']), ('到家了', total))
        self.assertEqual(w[0]['kind'], 'title')

    def test_title_does_not_swallow_the_first_line(self):
        """片名出现的时候有人在说话，那句话画面上要有，字幕文件里也要有。"""
        pics, sounds, *_ = S.plan(job(), data(), info)
        raw = S.words(pics, sounds, job())
        first = next(c for c in raw if c['line'] == SAY[0])
        shown = [c for c in S.together(raw) if SAY[0] in (c['line'], c.get('under'))]
        self.assertEqual((shown[0]['start'], shown[-1]['end']), (first['start'], first['end']))
        self.assertEqual(sum(c['end'] - c['start'] for c in shown), first['end'] - first['start'])
        self.assertIn(SAY[0], [c['line'] for c in S.spoken(raw)])
        self.assertTrue(all(c.get('under') is not None for c in S.together(raw) if c['kind'] == 'title'))

    def test_two_lines_in_a_row(self):
        """一问一答挨得很近，两句都能用，声音不重、不漏。"""
        for gap in (0, .05, .3, .6, 2):
            d = data()
            d['lines'][1].update(file='0.mov', a=4.0 + gap, b=6.0 + gap)
            j = job()
            j['shots'][1]['part'] = '起因'
            j['shots'].insert(2, dict(part='小事', file='7.mov', at=1, sec=3, why='空镜'))
            j['file_time'] = False
            pics, *_ = S.plan(j, d, info)
            a, b = pics[0], pics[1]
            self.assertLess(a['at'] + (a['end'] - a['start']) / T.FPS - b['at'], .15, gap)
        d['lines'][1].update(file='0.mov', a=5.0, b=7.0)
        j['shots'].insert(1, dict(part='起因', file='0.mov', at=4.1, sec=.6, why='说完接着看他'))
        S.plan(j, d, info)                                                                       # 说完马上接同一条的画面，尾巴自己收短

    def test_clock_on_the_picture(self):
        j = job()
        j['shots'][0]['clock'] = True
        d = data()
        d['lines'][0]['clock'] = '08:00'
        *_, more = S.plan(j, d, info)
        self.assertEqual(more['clocks'], [(0, 60, '08:00')])
        j['shots'][0]['clock'] = '傍晚'
        self.assertEqual(S.plan(j, d, info)[-1]['clocks'][0][2], '傍晚')
        j['shots'][0]['clock'] = '12:30'
        self.wrong(j, '文件是 08:00 拍的')

    def test_small_things(self):
        j = job()
        j['asks_ok'] = '跳过'
        self.assertEqual(S.plan(j, data(), info)[-1]['asks'], [])                                  # 问过了就不再提醒
        j['shots'][0]['quite'] = True
        self.wrong(j, '不认识的栏位：quite')

    def test_new_table(self):
        d = data()
        self.assertEqual(S.numbers('1,3-5、6', d), [1, 3, 4, 5, 6])
        with self.assertRaises(T.Problem):
            S.numbers('1,44', d)
        b = S.blank(d, [1, 2, 6], '对白.json')
        self.assertEqual([s['part'] for s in b['shots']], ['起因', '小事', '落点'])
        with self.assertRaises(T.Problem) as e:
            S.plan(b, d, info)
        for x in ('第一条', '第四条', '「转折」空着', 'story'):
            self.assertIn(x, str(e.exception))

    def test_nobody_talks(self):
        """没人说话也能剪：给四格空的，字只能用用户说过的话。"""
        d = dict(folder='.', lines=[], clips=[], asks=[])
        j = S.blank(d, [], '对白.json')
        self.assertEqual([s['part'] for s in j['shots']], list(S.PARTS[1:]))
        j.update(type='旅行', type_ok='对', story='走了一天看到雪山', answers=dict(surprise='云突然散开了', feeling='跳过'))
        for i, s in enumerate(j['shots']):
            s.update(file=f'{i}.mov', sec=4, why='看得清', sound='环境')
        j['shots'][2].update(say='云突然散开了', quiet=True)
        *_, warn, more = S.plan(j, d, info)
        self.assertIn('没有一句对白', ''.join(warn))
        j['shots'][0]['note'] = '手里抓到一把雪'                                              # 看得见的事可以写旁注，但要请用户看一眼
        pics, sounds, *_, more = S.plan(j, d, info)
        self.assertEqual(more['notes'], ['手里抓到一把雪'])
        self.assertIn('手里抓到一把雪', [c['line'] for c in S.words(pics, sounds, j)])
        j['shots'][1]['say'] = ['']
        self.assertTrue(all(c['line'] for c in S.words(*S.plan(j, d, info)[:2], j)))             # 空着的字幕不写进文件

    def test_long_lines_break(self):
        self.assertEqual(S.split('好大的雪'), ['好大的雪'])
        for t in ('我们本来什么都没有指望，结果第一次亲眼看到了一大群牦牛从山上走下来', 'I did not expect to see the yaks walking down from the mountain'):
            got = S.split(t)
            self.assertGreater(len(got), 1)
            self.assertEqual(S.plain(''.join(got)), S.plain(t))
        self.assertTrue(all(len(x) <= 15 for x in S.split('我们本来什么都没有指望，结果第一次亲眼看到了一大群牦牛从山上走下来')))


class Listen(unittest.TestCase):
    def test_reads_srt_and_vtt(self):
        srt = '1\n00:00:01,200 --> 00:00:02,500\n好大的雪\n\n2\n00:01:03,000 --> 00:01:04,000\n<i>走</i>\n吧\n'
        self.assertEqual(L.read_subs(srt), [(1.2, 2.5, '好大的雪'), (63.0, 64.0, '走 吧')])
        self.assertEqual(L.read_subs('WEBVTT\n\nNOTE x\n\n00:01.200 --> 00:02.500 align:start\n好大的雪\n'), [(1.2, 2.5, '好大的雪')])

    def test_drops_what_the_tool_made_up(self):
        db = [-60.0] * 50 + [-20.0] * 100 + [-60.0] * 850
        got = L.tidy([(1.0, 3.0, '好大的雪'), (5, 6, '谢谢观看'), (7, 8, '字幕由志愿者提供'), (9, 10, '，。')], db)
        self.assertEqual([x[2] for x in got], ['好大的雪'])
        self.assertFalse(got[0][3])
        self.assertTrue(L.tidy([(8, 9, '好像有人')], db)[0][3])              # 那里很安静，标成没把握
        self.assertEqual(len(L.tidy([(i, i + 1, '嗯嗯嗯嗯') for i in range(6)], [])), 2)

    def test_soft_first_word_is_kept(self):
        db = [-60.0] * 40 + [-38.0] * 10 + [-18.0] * 60 + [-60.0] * 60           # 0.8 秒起有一个很轻的字头，听写说 1.0 秒才开始
        a, b, *_ = L.tidy([(1.0, 2.1, '不是这样')], db)[0]
        self.assertLessEqual(a, .82)
        self.assertGreaterEqual(b, 2.18)

    def test_long_segments_are_cut_into_lines(self):
        """听写工具把三句并成一段、开头报早了 1.5 秒：断成三句，开头收到真正出声的地方。"""
        w = [(0.0, 1.9, ' We'), (1.9, 2.3, ' made'), (2.3, 2.6, ' it.'), (2.7, 3.0, ' No.'), (3.1, 3.4, '我'), (3.4, 3.6, '们'), (4.6, 4.8, '走'), (4.8, 5.0, '吧')]
        got = L.by_word([dict(start=0, end=5, text='', words=[dict(start=a, end=b, word=x) for a, b, x in w])])
        self.assertEqual([x[2] for x in got], ['We made it.', 'No.', '我们', '走吧'])
        self.assertEqual(L.by_word([dict(start=0, end=5, text=' 走吧 ')]), [(0, 5, '走吧')])
        db = [-70.0] * 80 + [-20.0] * 100 + [-70.0] * 100                                         # 1.6 秒才出声，3.6 秒说完
        a, b, *_ = L.tidy([(0.0, 5.0, '我们走吧')], db)[0]
        self.assertTrue(1.2 < a < 1.62 and 3.58 < b < 4.1, (a, b))
        noisy = [-35.0 + (i % 3) for i in range(280)]                                             # 一直很吵，分不出来，就不动
        self.assertEqual(L.tighten(1.0, 4.0, noisy, -35.0), (1.0, 4.0))

    def test_asks_about_silent_clips(self):
        def clip(i, minute, sec=5, lines=0):
            return dict(file=f'{i}.mov', id=f'c{i}', sec=sec, day='05-01', clock=f'{minute // 60:02d}:{minute % 60:02d}', minute=minute, lines=lines)
        got = L.maybe_story([clip(0, 720), clip(1, 800, lines=1)] + [clip(i, 990 + i) for i in range(2, 6)] + [clip(6, 1000, lines=2)])
        self.assertEqual([x['files'] for x in got], [['2.mov', '3.mov', '4.mov', '5.mov']])          # 四段并成一问
        self.assertIn('拍了 4 段', got[0]['ask'])
        many = [clip(i, 500 + i * 3, lines=int(i % 5 == 4)) for i in range(60)]
        self.assertEqual(len(L.maybe_story(many)), 3)                                             # 素材再多，也只问三个
        self.assertIn('等哪一下', L.maybe_story([clip(0, 720, sec=65)])[0]['ask'])


@unittest.skipUnless(shutil.which('ffmpeg'), '没有 ffmpeg')
class WholeWay(unittest.TestCase):
    def test_from_folder_to_film(self):
        """素材文件夹 + 同名字幕 → 对白清单 → 故事表 → 粗剪，命令行一路走到底。"""
        with tempfile.TemporaryDirectory() as d:
            d, here = Path(d), Path(__file__).resolve().parents[1] / 'scripts'
            (d / '素材').mkdir()
            (d / '字幕').mkdir()
            for i in range(5):
                T.ff(['-f', 'lavfi', '-i', 'testsrc2=s=192x108:r=30:d=7', '-f', 'lavfi', '-i', f"sine={300 + 40 * i}:d=7,volume='if(between(t,1,4),1,0.002)':eval=frame", '-shortest', '-c:v', 'libx264', '-preset',
                      'ultrafast', '-metadata', f'creation_time=2026-05-01T0{i + 1}:00:00Z', str(d / '素材' / f'IMG {i}.mp4')])
                (d / '字幕' / f'IMG {i}.srt').write_text(f'1\n00:00:01,000 --> 00:00:04,000\n{SAY[i]}\n', encoding='utf-8')

            def run(*a):
                r = subprocess.run([sys.executable, *map(str, a)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(d))
                return r.returncode, (r.stdout + r.stderr).decode('utf-8', 'replace')
            code, text = run(here / 'listen.py', '素材', '--out', '对白', '--from', '字幕')
            self.assertEqual(code, 0, text)
            self.assertIn('好大的雪', (d / '对白' / '对白清单.md').read_text(encoding='utf-8'))
            code, text = run(here / 'footage.py', '素材', '--out', '清单.md', '--pictures', '看素材')
            self.assertEqual(code, 0, text)
            self.assertTrue((d / '看素材' / 'c001-c005.jpg').is_file())
            code, text = run(here / 'footage.py', '素材', '--pictures', '细看', '--only', 'c002,IMG 3')
            self.assertEqual((code, sorted(f.name for f in (d / '细看').iterdir())), (0, ['c002.jpg', 'c004.jpg']), text)
            code, text = run(here / 'story.py', 'new', '对白/对白.json', '故事表.json', '--pick', '1-5')
            self.assertEqual(code, 0, text)
            code, text = run(here / 'story.py', 'cut', '故事表.json', '--out', '成片')
            self.assertNotEqual(code, 0)
            self.assertIn('类型还没跟用户确认', text)
            j = json.loads((d / '故事表.json').read_text(encoding='utf-8'))
            j.update(type='旅行', type_ok='对', story='顶着大雪出门看到牦牛', title='看牦牛', goodbye='到家了', answers=dict(surprise='牦牛', feeling='跳过'))
            for s in j['shots']:
                s['why'] = '故事要用'
            j['shots'][3].update(part='转折', quiet=True)
            (d / '故事表.json').write_text(json.dumps(j, ensure_ascii=False), encoding='utf-8')
            code, text = run(here / 'story.py', 'cut', '故事表.json', '--out', '成片', '--preview')
            self.assertEqual(code, 0, text)
            film = d / '成片' / '粗剪.mp4'
            m = T.probe(film)
            self.assertTrue(m['video'] and m['audio'])
            self.assertAlmostEqual(T.loudness(film), -14, delta=1.5)
            self.assertTrue((d / '成片' / '看片.jpg').stat().st_size > 2000)
            self.assertFalse((here / '__pycache__').exists() and any((here / '__pycache__').glob('story.*')))
            if ink.how():                                              # 字真的画上去了：黑底那一屏不全是黑的
                raw = T.ff(['-ss', f'{m["sec"] - .5:.2f}', '-i', str(film), '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'gray', '-'])
                self.assertGreater(max(raw), 180)


if __name__ == '__main__':
    unittest.main()
