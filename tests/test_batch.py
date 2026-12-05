"""Cut -> Design batch template: per-part {part} / {part02} / {total}, "Part 1" auto-numbering,
exported_parts() for Add Design, and Save All Parts jobs (design_batch_jobs / run_design_batch) without ffmpeg."""
import os, tempfile, unittest
from unittest import mock

from app import job
from app.config import QUALITY_PRESETS
from app.design import (Design, Layer, resolve, build_graph, part_number_from_name, templatize_parts,
                        normalize_part_labels)
from app.ffmpeg_tools import JobControl
from app.subtitles import Cue, write_srt

Q = QUALITY_PRESETS["720p - Facebook / YouTube"]


def text_design(*texts):
    d = Design(layers=[])
    for k, t in enumerate(texts):
        d.layers.append(Layer(d.new_id(), "text", f"T{k}", text=t))
    return d


class TemplatePerPart(unittest.TestCase):
    def test_placeholders_resolve_for_every_part(self):
        d = text_design("Part {part}", "Episode {part02} / {total}")
        a, b = d.layers
        self.assertEqual([resolve(d, a, i, 3) for i in range(3)], ["Part 1", "Part 2", "Part 3"])
        self.assertEqual([resolve(d, b, i, 3) for i in range(3)], ["Episode 01 / 3", "Episode 02 / 3", "Episode 03 / 3"])

    def test_export_graph_writes_each_parts_own_text(self):
        """build_graph (shared by preview + export) writes 'Part N of 3' into the drawtext file of part N."""
        d = text_design("Part {part} of {total}")
        lid = d.layers[0].id
        with tempfile.TemporaryDirectory() as w:
            for i in range(3):
                build_graph(d, i, 3, w)
                with open(os.path.join(w, f"t{lid}_{i}_0.txt"), encoding="utf-8") as f:
                    self.assertEqual(f.read(), f"Part {i + 1} of 3")

    def test_templatize_parts(self):
        self.assertEqual(templatize_parts("Part 1", 0), "Part {part}")
        self.assertEqual(templatize_parts("EPISODE 01 of 3", 0, 3), "EPISODE {part02} of {total}")
        self.assertEqual(templatize_parts("Ep.3/10", 2, 10), "Ep.{part}/{total}")
        self.assertEqual(templatize_parts("Part 10", 9), "Part {part}")
        self.assertEqual(templatize_parts("Part 2", 0), "Part 2")                 # another part's number: kept
        self.assertEqual(templatize_parts("Part 1 of 9", 0, 3), "Part {part} of {total}")    # old film's count
        self.assertEqual(templatize_parts("Part 3 of 2", 2), "Part {part} of 2")             # not a count
        self.assertEqual(templatize_parts("Apartment 1 · Part {part}", 0), "Apartment 1 · Part {part}")

    def test_normalized_template_numbers_all_parts(self):
        """A template saved with a typed 'Part 1' label shows Part 1, Part 2, Part 3 after loading."""
        saved = text_design("Movie - Part 1", "Episode 01 of 3", "Channel").to_json()
        d = Design.from_json(saved)
        self.assertEqual(normalize_part_labels(d, 0, 3), 2)
        a, b, c = d.layers
        self.assertEqual([resolve(d, a, i, 3) for i in range(3)], ["Movie - Part 1", "Movie - Part 2", "Movie - Part 3"])
        self.assertEqual(resolve(d, b, 2, 3), "Episode 03 of 3")
        self.assertEqual(c.text, "Channel")
        self.assertEqual(normalize_part_labels(d, 0, 3), 0)                        # already placeholders

    def test_part_number_from_name(self):
        self.assertEqual(part_number_from_name(r"C:\x\film_parts\Part_03.mp4"), 3)
        self.assertEqual(part_number_from_name("film_part12_edited.mp4"), 12)
        self.assertEqual(part_number_from_name("EP 7.mkv"), 7)
        self.assertIsNone(part_number_from_name("intro.mp4"))
        self.assertIsNone(part_number_from_name("apartment.mp4"))


class BatchJobs(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.parts = os.path.join(self.dir.name, "film_parts")
        os.makedirs(self.parts)
        self.clips = []
        for i in range(3):
            p = os.path.join(self.parts, f"Part_{i + 1:02d}.mp4")
            with open(p, "w") as f:
                f.write(f"ORIGINAL{i}")
            self.clips.append(job.PartClip(p, 300.0 - i, i, 3))
        self.out = os.path.join(self.parts, "Design")
        self.base = job.JobOptions("ffmpeg", self.clips[0].path, [(0, 1)], self.out, quality=Q,
                                   design=text_design("Part {part02} / {total}"), mode="fast",
                                   cues=[Cue(1, 2, "film cue")], sub_mode="burn", sub_offset=3.0)
        self.cmds = []

    def tearDown(self):
        self.dir.cleanup()

    def test_exported_parts_for_add_design(self):
        o = job.JobOptions("ffmpeg", os.path.join(self.dir.name, "film.mkv"), [(0, 300), (300, 600), (600, 660)],
                           self.parts, mode="fast", selected=[0, 2], cues=[Cue(1, 2, "x")], sub_mode="srt")
        got = job.exported_parts(o)
        self.assertEqual([(c.index, c.total, c.duration) for c in got], [(0, 3, 300), (2, 3, 60)])
        self.assertEqual([os.path.basename(c.path) for c in got], ["Part_01.mkv", "Part_03.mkv"])   # run_job names
        self.assertEqual(os.path.basename(got[1].srt), "Part_03.srt")
        o.mode, o.sub_mode = "accurate", "burn"
        got = job.exported_parts(o)
        self.assertEqual(os.path.basename(got[0].path), "Part_01.mp4")
        self.assertEqual(got[0].srt, "")

    def test_design_batch_jobs(self):
        srt = os.path.join(self.parts, "Part_02.srt")
        write_srt([Cue(5, 7, "hello")], srt)
        self.clips[1].srt = srt
        jobs = job.design_batch_jobs(self.base, list(reversed(self.clips)), self.out)
        self.assertEqual([os.path.basename(out) for _, out in jobs], ["Part_01.mp4", "Part_02.mp4", "Part_03.mp4"])
        for k, (o, out) in enumerate(jobs):
            self.assertEqual((o.part_label, o.part_total), (k, 3))
            self.assertEqual(o.video, self.clips[k].path)
            self.assertEqual(o.parts, [(0.0, self.clips[k].duration)])
            self.assertEqual(o.mode, "accurate")
            self.assertIsNone(o.layout)
            self.assertEqual(os.path.dirname(out), os.path.normpath(self.out))
        self.assertEqual((jobs[0][0].cues, jobs[0][0].sub_mode), (None, "none"))      # film cues not re-applied
        self.assertEqual(jobs[1][0].sub_mode, "srt")
        self.assertEqual([c.text for c in jobs[1][0].cues], ["hello"])
        self.assertEqual(self.base.mode, "fast")                                       # base not changed
        dup = job.design_batch_jobs(self.base, [self.clips[0], self.clips[0]], self.out)
        self.assertEqual([os.path.basename(o) for _, o in dup], ["Part_01.mp4", "Part_01 (2).mp4"])

    def fake_ok(self, cmd, dur, on_frac, cwd, ctl):
        self.cmds.append(cmd)
        self.assertNotIn(os.path.abspath(cmd[-1]), [os.path.abspath(c.path) for c in self.clips])
        with open(cmd[-1], "w") as f:
            f.write("DESIGNED")
        on_frac(1.0)
        return 0, []

    def test_run_design_batch(self):
        srt = os.path.join(self.parts, "Part_03.srt")
        write_srt([Cue(5, 7, "last")], srt)
        self.clips[2].srt = srt
        jobs = job.design_batch_jobs(self.base, self.clips, self.out)
        progress = []
        with mock.patch.object(job.ffmpeg_tools, "run_ffmpeg", side_effect=self.fake_ok), \
                mock.patch.object(job, "build_graph", wraps=job.build_graph) as bg:
            r = job.run_design_batch(jobs, JobControl(), lambda p, t: progress.append((p, t)), lambda t: None)
        self.assertEqual(r, "done")
        self.assertEqual([c[0][1:3] for c in bg.call_args_list], [(0, 3), (1, 3), (2, 3)])   # {part} per part
        self.assertEqual(sorted(os.listdir(self.out)), ["Part_01.mp4", "Part_02.mp4", "Part_03.mp4", "Part_03.srt"])
        for i, c in enumerate(self.clips):
            with open(c.path) as f:
                self.assertEqual(f.read(), f"ORIGINAL{i}")                             # originals untouched
        self.assertTrue(all("-filter_complex" in c for c in self.cmds))
        self.assertAlmostEqual(progress[-1][0], 100.0)
        self.assertIn("part 3", progress[-1][1])

    def test_cancel_stops_the_batch(self):
        jobs = job.design_batch_jobs(self.base, self.clips, self.out)
        ctl = JobControl()

        def first_then_cancel(cmd, *a):
            self.cmds.append(cmd)
            open(cmd[-1], "w").close()
            ctl.cancelled = True
            return 255, []
        with mock.patch.object(job.ffmpeg_tools, "run_ffmpeg", side_effect=first_then_cancel):
            self.assertEqual(job.run_design_batch(jobs, ctl, lambda p, t: None, lambda t: None), "cancelled")
        self.assertEqual(len(self.cmds), 1)
        self.assertEqual(os.listdir(self.out), [])                                    # no half-written part

    def test_failure_names_the_part(self):
        jobs = job.design_batch_jobs(self.base, self.clips[1:2], self.out)
        with mock.patch.object(job.ffmpeg_tools, "run_ffmpeg", return_value=(1, ["boom"])):
            with self.assertRaises(RuntimeError) as cm:
                job.run_design_batch(jobs, JobControl(), lambda p, t: None, lambda t: None)
        self.assertIn("Part 2", str(cm.exception))


class CutAndSave(unittest.TestCase):
    """Cut & Save: run_job cuts every part from the film (with subtitles) and draws the design on it in the
    same pass; each part gets its own Part 1 / Part 2 / Part 3 - including labels typed as plain 'Part 1'."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.film = os.path.join(self.dir.name, "film.mp4")
        with open(self.film, "w") as f:
            f.write("FILM")
        self.folder = os.path.join(self.dir.name, "film_parts")
        os.makedirs(self.folder)
        self.design = text_design("Movie - Part 1 of 3", "Episode {part02}")
        self.cues = [Cue(2, 4, "one"), Cue(320, 322, "two"), Cue(610, 612, "three")]
        self.cmds, self.texts = [], {}

    def tearDown(self):
        self.dir.cleanup()

    def opts(self, selected=(0, 1, 2), **kw):
        o = job.JobOptions("ffmpeg", self.film, [(0, 300), (300, 600), (600, 660)], self.folder, mode="fast",
                           quality=Q, cues=self.cues, sub_mode="burn", selected=list(selected), **kw)
        return job.cut_and_save_options(o, self.design)

    def fake_ffmpeg(self, cmd, dur, on_frac, cwd, ctl):
        self.cmds.append(cmd)
        with open(cmd[-1], "w") as f:
            f.write("PART")
        on_frac(1.0)
        return 0, []

    def run_cut(self, o):
        real = job.build_graph

        def graph(design, part_index, total, workdir, **kw):        # the real graph + what each part draws
            g = real(design, part_index, total, workdir, **kw)
            names = sorted(n for n in os.listdir(workdir) if n.startswith("t") and n.endswith(f"_{part_index}_0.txt"))
            texts = []
            for n in names:
                with open(os.path.join(workdir, n), encoding="utf-8") as f:
                    texts.append(f.read())
            self.texts[part_index] = (texts, total, kw.get("sub_filter"))
            return g
        with mock.patch.object(job.ffmpeg_tools, "run_ffmpeg", side_effect=self.fake_ffmpeg), \
                mock.patch.object(job, "build_graph", side_effect=graph):
            return job.run_job(o, JobControl(), lambda p, t: None, lambda t: None)

    def test_options(self):
        o = self.opts()
        self.assertEqual(o.mode, "accurate")
        self.assertTrue(o.design.enabled)
        self.assertEqual([l.text for l in o.design.layers], ["Movie - Part {part} of {total}", "Episode {part02}"])
        self.assertEqual(self.design.layers[0].text, "Movie - Part 1 of 3")          # caller's design untouched

    def test_cut_and_save_all_parts(self):
        self.assertEqual(self.run_cut(self.opts()), "done")
        self.assertEqual({i: t[0] for i, t in self.texts.items()}, {
            0: ["Movie - Part 1 of 3", "Episode 01"],
            1: ["Movie - Part 2 of 3", "Episode 02"],
            2: ["Movie - Part 3 of 3", "Episode 03"]})
        self.assertTrue(all(t[1] == 3 for t in self.texts.values()))
        self.assertTrue(all(t[2] and "subtitles" in t[2] for t in self.texts.values()))   # burned in the same pass
        self.assertEqual(sorted(os.listdir(self.folder)), ["Part_01.mp4", "Part_02.mp4", "Part_03.mp4"])
        for cmd in self.cmds:
            self.assertIn("-filter_complex", cmd)
            self.assertIn(os.path.normpath(self.film), cmd)                          # cut from the film itself
            self.assertNotEqual(os.path.abspath(cmd[-1]), os.path.abspath(self.film))
        with open(self.film) as f:
            self.assertEqual(f.read(), "FILM")

    def test_selected_parts_keep_real_numbers(self):
        self.run_cut(self.opts(selected=(0, 2)))
        self.assertEqual(sorted(self.texts), [0, 2])
        self.assertEqual(self.texts[2][0], ["Movie - Part 3 of 3", "Episode 03"])
        self.assertEqual(sorted(os.listdir(self.folder)), ["Part_01.mp4", "Part_03.mp4"])

    def test_separate_srt_with_design(self):
        o = job.JobOptions("ffmpeg", self.film, [(0, 300), (300, 600)], self.folder, quality=Q, cues=self.cues,
                           sub_mode="srt", selected=[0, 1])
        self.run_cut(job.cut_and_save_options(o, self.design))
        self.assertEqual(sorted(os.listdir(self.folder)), ["Part_01.mp4", "Part_01.srt", "Part_02.mp4", "Part_02.srt"])
        self.assertEqual(self.texts[1][0][0], "Movie - Part 2 of 2")       # template made for 3 parts, film has 2
        parts = job.exported_parts(job.cut_and_save_options(o, self.design))
        self.assertEqual([(c.index, c.total) for c in parts], [(0, 2), (1, 2)])


if __name__ == "__main__":
    unittest.main()
