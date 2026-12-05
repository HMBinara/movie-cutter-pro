"""Mode-aware completion message: what the 'finished' card says for Cut / Cut & Save / Design (pure, no Tk)."""
import unittest

from app.job import completion_summary, part_ranges


class PartRanges(unittest.TestCase):
    def test_ranges(self):
        self.assertEqual(part_ranges([0, 1, 2, 4, 7, 8]), "1–3, 5, 8–9")
        self.assertEqual(part_ranges([3]), "4")
        self.assertEqual(part_ranges([2, 0, 1, 1]), "1–3")          # unsorted / duplicates
        self.assertEqual(part_ranges([]), "")


class CompletionSummary(unittest.TestCase):
    def rows(self, c):
        return dict(c.details)

    def test_cut_only(self):
        c = completion_summary("cut", [0, 1, 2], "D:/out/film_parts", total=5, mode="fast", sub_mode="srt",
                               quality="720p")
        self.assertEqual((c.kind, c.title, c.headline), ("cut", "Cut finished", "3 parts cut from the film"))
        r = self.rows(c)
        self.assertEqual(r["Parts"], "Part 1–3 of 5")
        self.assertEqual(r["Mode"], "Fast (stream copy)")
        self.assertEqual(r["Subtitles"], "Separate .srt per part")
        self.assertEqual(r["Saved to"], "D:/out/film_parts")
        self.assertEqual(r["Originals"], "Untouched")
        self.assertNotIn("Canvas", r)
        self.assertEqual(c.folder, "D:/out/film_parts")

    def test_cut_and_save(self):
        c = completion_summary("cut_design", [0, 2], "out", total=3, sub_mode="burn",
                               canvas="9:16 Reel  1080x1920")
        self.assertEqual((c.title, c.headline), ("Cut & Save finished", "2 parts cut and designed"))
        r = self.rows(c)
        self.assertEqual(r["Parts"], "Part 1, 3 of 3")              # real part numbers, not list positions
        self.assertEqual(r["Subtitles"], "Burned into the video")
        self.assertEqual(r["Canvas"], "9:16 Reel 1080x1920")
        self.assertIn("Numbering", r)
        self.assertNotIn("Mode", r)                                  # always accurate: not worth a row

    def test_design_batch(self):
        c = completion_summary("design", [1, 2], "parts/Design", total=3, canvas="1:1 Square  1080x1080",
                               srt_count=2)
        self.assertEqual((c.title, c.headline), ("Design export finished", "2 parts designed"))
        r = self.rows(c)
        self.assertEqual(r["Parts"], "Part 2–3 of 3")
        self.assertEqual(r["Subtitles"], "2 .srt files saved beside the parts")
        self.assertEqual(r["Saved to"], "parts/Design")

    def test_design_single_clip(self):
        out = "D:/clips/Part_02_edited.mp4"
        c = completion_summary("design", [1], file=out, clip="Part 02", canvas="9:16 Reel  720x1280")
        self.assertEqual(c.headline, "Edited clip saved")
        r = self.rows(c)
        self.assertEqual(r["Clip"], "Part 02")
        self.assertNotIn("Parts", r)
        self.assertEqual(r["Saved to"], out)
        self.assertEqual((c.file, c.folder), (out, "D:/clips"))      # Open folder opens the file's folder

    def test_singular_and_unknown(self):
        self.assertEqual(completion_summary("cut", [4], "x").headline, "1 part cut from the film")
        with self.assertRaises(ValueError):
            completion_summary("upload", [0], "x")


if __name__ == "__main__":
    unittest.main()
