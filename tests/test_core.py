import os, tempfile, unittest
from app.splitter import make_parts
from app.utils import natural_key
from app.subtitles import (parse_srt, cut_cues, write_srt, adjust_cues, parse_rate, short_time, Cue,
                           SYNC_PRESETS, FPS_23976)

SRT = """1
00:00:01,000 --> 00:00:03,000
First

2
00:04:50,000 --> 00:05:10,000
Crosses the 5 min boundary

3
00:07:00,500 --> 00:07:02,000
Second part
"""


class Core(unittest.TestCase):
    def test_natural_key(self):
        names = ["Part_10.mp4", "part_2.mp4", "Part_01.mp4", "intro.mp4"]
        self.assertEqual(sorted(names, key=natural_key), ["intro.mp4", "Part_01.mp4", "part_2.mp4", "Part_10.mp4"])

    def test_parts(self):
        self.assertEqual(make_parts(660, 5), [(0, 300), (300, 600), (600, 660)])
        self.assertEqual(make_parts(601, 5), [(0, 300), (300, 601)])   # tiny leftover merged

    def test_cut_and_shift(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.srt"); _f = open(p, "w", encoding="utf-8"); _f.write(SRT); _f.close()
            cues = parse_srt(p)
            self.assertEqual(len(cues), 3)
            p1, p2 = cut_cues(cues, 0, 300), cut_cues(cues, 300, 600)
            self.assertEqual([c.text for c in p1], ["First", "Crosses the 5 min boundary"])
            self.assertAlmostEqual(p1[1].end, 300)                      # clipped at the part end
            self.assertAlmostEqual(p2[0].start, 0)                      # boundary cue restarts at 0
            self.assertAlmostEqual(p2[0].end, 10)
            self.assertAlmostEqual(p2[1].start, 120.5)                  # 7:00.5 - 5:00
            out = os.path.join(d, "o.srt"); write_srt(p2, out)
            self.assertEqual(len(parse_srt(out)), 2)


class SubtitleTiming(unittest.TestCase):
    CUES = [Cue(1.0, 3.0, "a"), Cue(4.2, 6.0, "b"), Cue(100.0, 102.0, "c")]

    def test_positive_offset_delays(self):
        out = adjust_cues(self.CUES, offset_sec=2.0)
        self.assertEqual([(c.start, c.end) for c in out], [(3.0, 5.0), (6.2, 8.0), (102.0, 104.0)])
        self.assertEqual(self.CUES[0].start, 1.0)                       # originals untouched

    def test_negative_offset_advances_and_clamps(self):
        out = adjust_cues(self.CUES, offset_sec=-1.5)
        self.assertAlmostEqual(out[0].start, 0.0)                       # 1.0-1.5 < 0 -> clamped to 0
        self.assertAlmostEqual(out[0].end, 1.5)
        self.assertAlmostEqual(out[1].start, 2.7)                       # 0:04.2 -> 0:02.7
        out = adjust_cues(self.CUES, offset_sec=-3.0)                   # first cue ends exactly at 0
        self.assertEqual([c.text for c in out], ["b", "c"])
        self.assertTrue(all(c.start >= 0 and c.end > 0 for c in adjust_cues(self.CUES, -50)))

    def test_rate_fps_scaling(self):
        r = parse_rate("23.976 → 25")
        self.assertAlmostEqual(r, FPS_23976 / 25)
        out = adjust_cues(self.CUES, rate=r)
        self.assertAlmostEqual(out[2].start, 100 * 0.95904, places=3)  # drift grows with time
        self.assertAlmostEqual(out[0].start, 1.0 * r)
        out = adjust_cues(self.CUES, offset_sec=1.0, rate=2.0)          # scale first, then shift
        self.assertAlmostEqual(out[1].start, 9.4)

    def test_parse_rate_and_identity(self):
        self.assertEqual(parse_rate(next(iter(SYNC_PRESETS))), 1.0)
        self.assertEqual(parse_rate(" 1.001 "), 1.001)
        self.assertEqual(parse_rate(""), 1.0)
        for bad in ("abc", "0", "5"):
            with self.assertRaises(ValueError):
                parse_rate(bad)
        with self.assertRaises(ValueError):
            adjust_cues(self.CUES, rate=0)
        self.assertEqual(adjust_cues(self.CUES), self.CUES)

    def test_adjusted_then_cut(self):
        cues = adjust_cues(self.CUES, offset_sec=-2.0)                  # b: 2.2-4.0, c: 98-100
        part = cut_cues(cues, 0, 99)
        self.assertEqual([c.text for c in part], ["a", "b", "c"])
        self.assertAlmostEqual(part[2].end, 99)                         # still clipped at the part end
        self.assertEqual([(c.text, c.start) for c in cut_cues(cues, 99, 200)], [("c", 0.0)])

    def test_short_time(self):
        self.assertEqual(short_time(4.2), "0:04.2")
        self.assertEqual(short_time(3723.5), "1:02:03.5")
        self.assertEqual(short_time(-1.5), "-0:01.5")


if __name__ == "__main__":
    unittest.main()
