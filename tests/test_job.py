"""Save / Save Copy logic (export_single_clip) without real ffmpeg: run_ffmpeg is replaced by a fake."""
import os, tempfile, unittest
from unittest import mock

from app import job
from app.config import QUALITY_PRESETS
from app.design import Design
from app.ffmpeg_tools import JobControl


def opts(video, design=None, mode="accurate", parts=((0, 10),)):
    return job.JobOptions("ffmpeg", video, list(parts), os.path.dirname(video), mode=mode,
                          quality=QUALITY_PRESETS["720p - Facebook / YouTube"], design=design)


class SaveClipTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.src = os.path.join(self.dir.name, "clip.mp4")
        with open(self.src, "w") as f:
            f.write("ORIGINAL")
        self.cmds = []

    def tearDown(self):
        self.dir.cleanup()

    def fake_ok(self, cmd, dur, on_frac, cwd, ctl):
        self.cmds.append(cmd)
        self.assertNotEqual(os.path.abspath(cmd[-1]), os.path.abspath(self.src))   # never writes the input
        with open(cmd[-1], "w") as f:
            f.write("EDITED")
        on_frac(1.0)
        return 0, []

    def run_export(self, o, out, fake, ctl=None):
        with mock.patch.object(job.ffmpeg_tools, "run_ffmpeg", side_effect=fake):
            return job.export_single_clip(o, 0, out, ctl or JobControl(), lambda p, t: None, lambda t: None)

    def files(self):
        return sorted(os.listdir(self.dir.name))

    def test_overwrite_source_uses_temp_then_replace(self):
        self.assertEqual(self.run_export(opts(self.src), self.src, self.fake_ok), "done")
        with open(self.src) as f:
            self.assertEqual(f.read(), "EDITED")
        self.assertEqual(self.files(), ["clip.mp4"])                    # temp file gone

    def test_save_copy_keeps_source(self):
        out = os.path.join(self.dir.name, "sub", "clip_edited.mp4")
        self.run_export(opts(self.src), out, self.fake_ok)
        with open(self.src) as f:
            self.assertEqual(f.read(), "ORIGINAL")
        self.assertTrue(os.path.isfile(out))

    def test_failure_and_cancel_leave_source_untouched(self):
        def fail(cmd, *a):
            open(cmd[-1], "w").close()
            return 1, ["boom"]
        with self.assertRaises(RuntimeError):
            self.run_export(opts(self.src), self.src, fail)
        ctl = JobControl()

        def cancelled(cmd, *a):
            open(cmd[-1], "w").close(); ctl.cancelled = True
            return 255, []
        self.assertEqual(self.run_export(opts(self.src), self.src, cancelled, ctl), "cancelled")
        with open(self.src) as f:
            self.assertEqual(f.read(), "ORIGINAL")
        self.assertEqual(self.files(), ["clip.mp4"])

    def test_protect_source_refuses_original(self):
        with self.assertRaises(RuntimeError):
            job.export_single_clip(opts(self.src), 0, self.src, JobControl(), lambda p, t: None, lambda t: None,
                                   protect_source=True)
        with open(self.src) as f:
            self.assertEqual(f.read(), "ORIGINAL")
        self.assertEqual(self.files(), ["clip.mp4"])

    def test_design_clip_part_label(self):
        """A Design-tab clip (2nd of 5 uploaded) uses part_label / part_total for {part} / {total}."""
        o = opts(self.src, design=Design())
        o.part_label, o.part_total = 1, 5
        with mock.patch.object(job, "build_graph", wraps=job.build_graph) as bg:
            self.run_export(o, os.path.join(self.dir.name, "x.mp4"), self.fake_ok)
        self.assertEqual(bg.call_args[0][1:3], (1, 5))
        o2 = opts(self.src, design=Design())                             # default: real part index / count
        with mock.patch.object(job, "build_graph", wraps=job.build_graph) as bg:
            self.run_export(o2, os.path.join(self.dir.name, "y.mp4"), self.fake_ok)
        self.assertEqual(bg.call_args[0][1:3], (0, 1))

    def test_timeline_export_never_writes_a_clip(self):
        """Save Copy of a placed-clips timeline may not overwrite ANY of its clips (not only the first)."""
        from app.timeline import MediaItem, join_clips
        other = os.path.join(self.dir.name, "other.mp4")
        with open(other, "w") as f:
            f.write("ORIGINAL2")
        lay = join_clips([MediaItem(self.src, 10), MediaItem(other, 5)])
        o = opts(self.src, design=Design(), parts=((0, lay.duration),))
        o.layout = lay
        for target in (self.src, other):
            with self.assertRaises(RuntimeError):
                job.export_single_clip(o, 0, target, JobControl(), lambda p, t: None, lambda t: None,
                                       protect_source=True)
        out = os.path.join(self.dir.name, "timeline_edited.mp4")
        self.assertEqual(self.run_export(o, out, self.fake_ok), "done")
        self.assertIn("concat=n=2:v=1:a=1[pv][pa]", " ".join(self.cmds[-1]))
        with open(other) as f:
            self.assertEqual(f.read(), "ORIGINAL2")

    def test_design_forces_accurate(self):
        o = opts(self.src, design=Design(), mode="fast")
        self.run_export(o, os.path.join(self.dir.name, "x.mp4"), self.fake_ok)
        self.assertIn("-filter_complex", self.cmds[0])
        self.assertNotIn("copy", self.cmds[0])
        self.assertEqual(o.mode, "fast")                               # caller's options not changed

    def test_subtitle_timing_reaches_srt_files(self):
        from app.subtitles import Cue, parse_srt
        cues = [Cue(1.0, 2.0, "drop me"), Cue(5.0, 7.0, "hello"), Cue(14.0, 16.0, "part two")]
        o = job.JobOptions("ffmpeg", self.src, [(0, 10), (10, 20)], self.dir.name, quality=opts(self.src).quality,
                           cues=cues, sub_mode="srt", sub_offset=-3.0)
        with mock.patch.object(job.ffmpeg_tools, "run_ffmpeg", side_effect=self.fake_ok):
            self.assertEqual(job.run_job(o, JobControl(), lambda p, t: None, lambda t: None), "done")
        p1 = parse_srt(os.path.join(self.dir.name, "Part_01.srt"))
        p2 = parse_srt(os.path.join(self.dir.name, "Part_02.srt"))
        self.assertEqual([(c.text, c.start, c.end) for c in p1], [("hello", 2.0, 4.0)])     # 5-3; 1-3 dropped
        self.assertEqual([(c.text, c.start) for c in p2], [("part two", 1.0)])             # 14-3-10
        self.assertEqual(o.cues[1].start, 5.0)                                             # caller's cues untouched
        out = os.path.join(self.dir.name, "single.mp4")                                    # Save path too
        o2 = job.JobOptions("ffmpeg", self.src, [(0, 10)], self.dir.name, quality=o.quality, cues=cues,
                            sub_mode="srt", sub_offset=1.0, sub_rate=2.0)
        self.run_export(o2, out, self.fake_ok)
        self.assertEqual([(c.text, c.start) for c in parse_srt(os.path.join(self.dir.name, "single.srt"))],
                         [("drop me", 3.0)])                                               # 1*2+1; 5*2+1 > 10

    def test_layout_join_speed_trim(self):
        from app.timeline import make_layout
        outro = os.path.join(self.dir.name, "outro.mp4"); open(outro, "w").close()
        lay = make_layout(self.src, 60, trim_start=10, trim_end=40, speed=1.5, join_path=outro, join_dur=10)
        o = job.JobOptions("ffmpeg", self.src, [(0, 15), (15, lay.duration)], self.dir.name, mode="fast",
                           quality=opts(self.src).quality, layout=lay, design=Design())
        with mock.patch.object(job.ffmpeg_tools, "run_ffmpeg", side_effect=self.fake_ok):
            self.assertEqual(job.run_job(o, JobControl(), lambda p, t: None, lambda t: None), "done")
        p1, p2 = self.cmds
        self.assertEqual(p1.count("-i"), 1)                           # part 1 = one film piece (logo has no file)
        self.assertEqual(p2[p2.index("-i") + 1], self.src)            # part 2 = end of film + outro
        self.assertIn(outro, p2)
        fc = p2[p2.index("-filter_complex") + 1]
        self.assertIn("concat=n=2:v=1:a=1[pv][pa]", fc)
        self.assertIn("[pv]scale=w=", fc)                              # the design graph reads the program video
        self.assertIn("[pa]", p2)
        self.assertNotIn("copy", p2)                                   # fast mode was forced to accurate
        # trim only (no speed / join): the old -ss path is kept, start moved by the trim
        self.cmds.clear()
        o2 = job.JobOptions("ffmpeg", self.src, [(0, 5)], self.dir.name, mode="fast",
                            quality=o.quality, layout=make_layout(self.src, 60, trim_start=20))
        with mock.patch.object(job.ffmpeg_tools, "run_ffmpeg", side_effect=self.fake_ok):
            job.run_job(o2, JobControl(), lambda p, t: None, lambda t: None)
        c = self.cmds[0]
        self.assertEqual(c[c.index("-ss") + 1], "20.000")
        self.assertIn("copy", c)                                       # stream copy still allowed

    def test_video_track_window_cuts_each_part(self):
        from app.subtitles import Cue, parse_srt
        d = Design(); d.video_start, d.video_end = 2, 8                     # keep 2..8 s of every part
        o = job.JobOptions("ffmpeg", self.src, [(0, 10), (10, 20)], self.dir.name, quality=opts(self.src).quality,
                           design=d, cues=[Cue(3, 4, "in"), Cue(12.5, 13, "two"), Cue(19, 19.5, "cut")],
                           sub_mode="srt")
        with mock.patch.object(job.ffmpeg_tools, "run_ffmpeg", side_effect=self.fake_ok):
            job.run_job(o, JobControl(), lambda p, t: None, lambda t: None)
        c1, c2 = self.cmds
        self.assertEqual((c1[c1.index("-ss") + 1], c1[c1.index("-t") + 1]), ("2.000", "6.000"))
        self.assertEqual(c2[c2.index("-ss") + 1], "12.000")
        self.assertEqual([(c.text, c.start) for c in parse_srt(os.path.join(self.dir.name, "Part_01.srt"))],
                         [("in", 1.0)])
        self.assertEqual([c.text for c in parse_srt(os.path.join(self.dir.name, "Part_02.srt"))], ["two"])
        self.cmds.clear()                                                     # no design -> whole part as before
        o2 = job.JobOptions("ffmpeg", self.src, [(0, 10)], self.dir.name, quality=o.quality)
        with mock.patch.object(job.ffmpeg_tools, "run_ffmpeg", side_effect=self.fake_ok):
            job.run_job(o2, JobControl(), lambda p, t: None, lambda t: None)
        self.assertEqual(self.cmds[0][self.cmds[0].index("-t") + 1], "10.000")

    def test_missing_join_clip(self):
        from app.timeline import make_layout
        lay = make_layout(self.src, 60, join_path=os.path.join(self.dir.name, "gone.mp4"), join_dur=5)
        o = job.JobOptions("ffmpeg", self.src, [(0, 10)], self.dir.name, quality=opts(self.src).quality, layout=lay)
        with self.assertRaises(RuntimeError):
            job.run_job(o, JobControl(), lambda p, t: None, lambda t: None)

    def test_names(self):
        self.assertEqual(job.edited_name("C:/v/My Clip.mkv", 0, 1), "My Clip_edited.mp4")
        self.assertEqual(job.edited_name("C:/v/Film.mp4", 2, 9), "Film_part03_edited.mp4")
        p = os.path.join(self.dir.name, "clip.mp4")
        self.assertEqual(os.path.basename(job.unique_path(p)), "clip (2).mp4")
        self.assertTrue(job.same_file(self.src, os.path.join(self.dir.name, ".", "clip.mp4")))
        self.assertFalse(job.same_file(self.src, os.path.join(self.dir.name, "other.mp4")))


if __name__ == "__main__":
    unittest.main()
