import sys
import unittest
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import footage as F


def clip(**k):
    v = dict(codec_type='video', width=1920, height=1080, avg_frame_rate='30/1', r_frame_rate='30/1')
    v.update(k.pop('video', {}))
    return dict(format=dict(duration='4.0', tags=k.pop('tags', {})), streams=[v] + k.pop('more', [dict(codec_type='audio')]))


class Footage(unittest.TestCase):
    def test_time(self):
        self.assertEqual(F.parse_time('2026-05-01T09:12:00+0800').utcoffset(), timedelta(hours=8))
        self.assertEqual(F.parse_time('2026-05-01T01:12:00.000000Z').hour, 1)
        for s in ('', None, 'hello', '1904-01-01T00:00:00Z'):
            self.assertIsNone(F.parse_time(s))

    def test_apple_time_wins(self):
        r = F.describe(clip(tags={'creation_time': '2026-06-09T00:00:00Z',
                                  'com.apple.quicktime.creationdate': '2026-05-01T09:12:00+0800'}), 0)
        self.assertEqual((r['when'].month, r['when'].hour), (5, 9))
        self.assertEqual(r['notes'], [])

    def test_notes(self):
        r = F.describe(clip(video=dict(avg_frame_rate='2900/100', color_transfer='arib-std-b67'), more=[]), 1.7e9)
        self.assertEqual(len(r['notes']), 4)

    def test_rotation(self):
        r = F.describe(clip(video=dict(side_data_list=[dict(rotation=-90)])), 1.7e9)
        self.assertEqual(r['size'], '1080×1920')

    def test_no_video(self):
        self.assertIsNone(F.describe(dict(format={}, streams=[dict(codec_type='audio')]), 0))

    def test_group(self):
        t = F.parse_time('2026-05-01T09:00:00+08:00')
        rows = [dict(when=t + timedelta(minutes=m), sec=5) for m in (0, 10, 200, 60 * 24)]
        self.assertEqual([len(g) for g in F.group(rows, 90)], [2, 1, 1])


if __name__ == '__main__':
    unittest.main()
