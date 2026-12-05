"""Trim / speed / join maths (app/timeline.py) and the ffmpeg command they produce - no ffmpeg needed."""
import unittest

from app.timeline import (parse_time, parse_speed, atempo_chain, make_layout, make_sequence, move_item, MediaItem,
                          layout_cues, build_program, Clip)
from app.ffmpeg_tools import build_command
from app.config import QUALITY_PRESETS
from app.subtitles import Cue

Q = QUALITY_PRESETS["720p - Facebook / YouTube"]


class Parsing(unittest.TestCase):
    def test_parse_time(self):
        self.assertEqual(parse_time(""), 0.0)
        self.assertEqual(parse_time("90"), 90.0)
        self.assertEqual(parse_time("1:30"), 90.0)
        self.assertEqual(parse_time("1:02:03,5"), 3723.5)
        for bad in ("abc", "1::2", "1:2:3:4", "-5"):
            with self.assertRaises(ValueError):
                parse_time(bad)

    def test_parse_speed(self):
        self.assertEqual(parse_speed("1.25x"), 1.25)
        self.assertEqual(parse_speed(" 2 "), 2.0)
        for bad in ("fast", "0.1", "5x"):
            with self.assertRaises(ValueError):
                parse_speed(bad)

    def test_atempo_chain(self):
        self.assertEqual(atempo_chain(1.5), "atempo=1.5")
        self.assertEqual(atempo_chain(4.0), "atempo=2,atempo=2")
        self.assertEqual(atempo_chain(3.0), "atempo=2,atempo=1.5")
        self.assertEqual(atempo_chain(0.25), "atempo=0.5,atempo=0.5")
        for s in (0.25, 0.75, 1.25, 3.0, 4.0):                       # product of the chain = the speed
            prod = 1.0
            for f in atempo_chain(s).split(","):
                v = float(f.split("=")[1]); self.assertTrue(0.5 <= v <= 2.0); prod *= v
            self.assertAlmostEqual(prod, s)


class Layouts(unittest.TestCase):
    def test_untouched_is_simple(self):
        lay = make_layout("film.mp4", 600)
        self.assertTrue(lay.simple)
        self.assertEqual(lay.duration, 600)
        self.assertEqual([(c.path, s, e) for c, s, e in lay.segments(300, 400)], [("film.mp4", 300, 400)])

    def test_trim_maps_times(self):
        lay = make_layout("film.mp4", 600, trim_start=60, trim_end=360)
        self.assertTrue(lay.simple)                                    # trim alone keeps the fast path
        self.assertEqual(lay.duration, 300)
        self.assertEqual([(s, e) for _, s, e in lay.segments(0, 100)], [(60, 160)])
        self.assertEqual(lay.source_at(250)[1], 310)
        self.assertEqual(make_layout("f", 100, trim_end=500).duration, 100)   # end past the film = to the end
        with self.assertRaises(ValueError):
            make_layout("film.mp4", 600, trim_start=300, trim_end=200)

    def test_speed(self):
        lay = make_layout("film.mp4", 600, speed=1.5)
        self.assertFalse(lay.simple)
        self.assertEqual(lay.duration, 400)
        self.assertEqual([(s, e) for _, s, e in lay.segments(100, 200)], [(150, 300)])

    def test_join_after_and_before(self):
        lay = make_layout("film.mp4", 100, trim_start=10, trim_end=40, speed=1.5, join_path="outro.mp4", join_dur=10)
        self.assertAlmostEqual(lay.duration, (30 + 10) / 1.5)
        self.assertEqual(lay.main_window(), (0, 20))
        segs = lay.segments(15, 25)                                    # crosses film -> outro
        self.assertEqual([c.path for c, _, _ in segs], ["film.mp4", "outro.mp4"])
        self.assertAlmostEqual(segs[0][1], 10 + 15 * 1.5); self.assertAlmostEqual(segs[0][2], 40)
        self.assertAlmostEqual(segs[1][1], 0); self.assertAlmostEqual(segs[1][2], 7.5)
        self.assertEqual(lay.source_at(21)[0].path, "outro.mp4")
        intro = make_layout("film.mp4", 100, join_path="intro.mp4", join_dur=5, join_before=True)
        self.assertEqual([c.path for c in intro.clips], ["intro.mp4", "film.mp4"])
        self.assertEqual(intro.main_window(), (5, 105))
        self.assertEqual(intro.source_at(7)[1], 2)

    def test_layout_cues(self):
        cues = [Cue(5, 8, "before trim"), Cue(12, 14, "inside"), Cue(39, 45, "crosses end"), Cue(50, 52, "after")]
        lay = make_layout("film.mp4", 100, trim_start=10, trim_end=40, speed=2.0, join_path="i.mp4", join_dur=4,
                          join_before=True)
        out = layout_cues(lay, cues)                     # intro 4s at 2x = 2s, so out = 2 + (t - 10) / 2
        self.assertEqual([(c.text, c.start, c.end) for c in out], [("inside", 3, 4), ("crosses end", 16.5, 17)])
        self.assertEqual(layout_cues(None, cues), cues)


    def test_sequence_of_many_clips(self):
        items = [MediaItem("a.mp4", 10), MediaItem("film.mp4", 100, main=True), MediaItem("b.mp4", 20, False)]
        lay = make_sequence(items, trim_start=10, trim_end=40)
        self.assertEqual([(c.path, c.start, c.end, c.has_audio) for c in lay.clips],
                         [("a.mp4", 0, 10, True), ("film.mp4", 10, 40, True), ("b.mp4", 0, 20, False)])
        self.assertEqual(lay.main_index, 1)
        self.assertEqual(lay.duration, 60)
        self.assertEqual(lay.main_window(), (10, 40))
        self.assertEqual([(c.path, a, b) for c, a, b in lay.pieces(35, 50)], [("film.mp4", 0, 5), ("b.mp4", 5, 15)])
        reordered = move_item(items, 2, 0)                                   # drag b.mp4 to the front
        self.assertEqual([i.path for i in reordered], ["b.mp4", "a.mp4", "film.mp4"])
        self.assertEqual([i.path for i in items], ["a.mp4", "film.mp4", "b.mp4"])     # original list untouched
        self.assertEqual(make_sequence(reordered).main_window(), (30, 130))
        with self.assertRaises(ValueError):
            make_sequence([MediaItem("a.mp4", 10)])                          # no main film
        p = build_program(make_sequence(items).segments(0, 130), 1.0, (1280, 720))
        self.assertEqual(p.n_inputs, 3)
        self.assertTrue(p.filter.endswith("concat=n=3:v=1:a=1[pv][pa]"))


class Commands(unittest.TestCase):
    def test_program_filter(self):
        segs = [(Clip("film.mp4", 0, 100, True), 10, 40), (Clip("outro.mp4", 0, 10, False), 0, 10)]
        p = build_program(segs, 1.5, (1280, 720), fps=25)
        self.assertEqual(p.n_inputs, 2)
        self.assertEqual(p.inputs, ["-ss", "10.000", "-t", "30.000", "-i", "film.mp4",
                                    "-ss", "0.000", "-t", "10.000", "-i", "outro.mp4"])
        self.assertIn("[0:v]setpts=(PTS-STARTPTS)/1.5", p.filter)
        self.assertIn("atempo=1.5", p.filter)
        self.assertIn("aevalsrc=0:c=stereo:s=48000:d=6.667", p.filter)   # silent outro gets silence
        self.assertIn("pad=1280:720", p.filter)
        self.assertIn("fps=25", p.filter)
        self.assertTrue(p.filter.endswith("[v0][a0][v1][a1]concat=n=2:v=1:a=1[pv][pa]"))

    def test_build_command_with_program(self):
        p = build_program([(Clip("film.mp4", 0, 100), 0, 30)], 2.0, (1280, 720))
        cmd = build_command("ffmpeg", "film.mp4", 0, 15, "out.mp4", mode="accurate", quality=Q, encoder=None,
                            program=p)
        fc = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("[pv]scale=-2:'min(720,ih)'[vout]", fc)
        self.assertEqual(cmd[cmd.index("-map") + 1], "[vout]")
        self.assertIn("[pa]", cmd)
        self.assertNotIn("0:a?", cmd)
        self.assertEqual(cmd.count("-i"), 1)
        with self.assertRaises(ValueError):                            # fast mode cannot re-time / join
            build_command("ffmpeg", "film.mp4", 0, 15, "o.mp4", mode="fast", quality=Q, encoder=None, program=p)


if __name__ == "__main__":
    unittest.main()
