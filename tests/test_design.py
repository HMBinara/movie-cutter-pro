import os, tempfile, unittest
from app.design import (Design, Layer, resolve, build_graph, active_at, video_box, video_window, drag_scale,
                        anchor_pct, center_snap, CANVASES)


class DesignTests(unittest.TestCase):
    def test_placeholders_and_override(self):
        d = Design()
        title = d.layers[3]                                   # "Episode {part02}"
        self.assertEqual(resolve(d, title, 2, 10), "Episode 03")
        d.overrides[f"{title.id}:2"] = "Episode {part02}\\nLast Part"
        self.assertEqual(resolve(d, title, 2, 10), "Episode 03\nLast Part")
        d.overrides[f"{title.id}:3"] = "none"
        self.assertIsNone(resolve(d, title, 3, 10))

    def test_time_window(self):
        l = Layer(9, start=2, end=5)
        self.assertFalse(active_at(l, 1)); self.assertTrue(active_at(l, 3)); self.assertFalse(active_at(l, 6))
        self.assertTrue(active_at(Layer(10, start=3, end=0), 99))

    def test_graph(self):
        d = Design()
        d.layers[3].start, d.layers[3].end = 2, 4
        with tempfile.TemporaryDirectory() as w:
            g = build_graph(d, 0, 5, w)
            self.assertIn("between(t,2,4)", g.filter)
            self.assertTrue(g.filter.endswith("[out]"))
            self.assertEqual(g.images, [])                    # logo has no file yet -> skipped
            W, H = CANVASES[d.canvas]
            self.assertIn(f"pad={W}:{H}", g.filter)
            g2 = build_graph(d, 0, 5, w, at_rel=0.5)          # preview mode: time test done in Python, no enable expr
            self.assertNotIn("between", g2.filter)

    def test_video_position_and_inputs(self):
        d = Design(); d.video_x, d.video_y, d.video_size = 25, 75, 50
        with tempfile.TemporaryDirectory() as w:
            g = build_graph(d, 0, 1, w)
            self.assertIn("pad=1080:1920:(ow-iw)*25/100:(oh-ih)*75/100", g.filter)
            self.assertTrue(g.filter.startswith("[0:v]scale=w=540:h=960"))
            img = os.path.join(w, "logo.png"); open(img, "wb").close()
            d.layers[0].path = img
            g2 = build_graph(d, 0, 1, w, vin="[pv]", img_base=3)        # program inputs come first
            self.assertTrue(g2.filter.startswith("[pv]scale="))
            self.assertIn("[3:v]format=rgba", g2.filter)
            self.assertIn("[1:v]format=rgba", build_graph(d, 0, 1, w).filter)    # default unchanged
        # the preview box uses the same maths: 16:9 video in a 540x960 box -> 540x304, x=(1080-540)*25%
        self.assertEqual(video_box(d, 1920, 1080), ((1080 - 540) * 0.25, (1920 - 304) * 0.75, 540, 304))

    def test_old_json_without_video_x(self):
        d = Design.from_json('{"canvas": "1:1 Square  1080x1080", "video_y": 30}')
        self.assertEqual((d.video_x, d.video_y), (50.0, 30.0))
        self.assertEqual(Design.from_json(Design(video_x=12).to_json()).video_x, 12)

    def test_json_roundtrip(self):
        d = Design(); d.overrides["1:0"] = "x"; d.layers[0].start = 1.5
        d2 = Design.from_json(d.to_json())
        self.assertEqual(d2.layers[0].start, 1.5); self.assertEqual(d2.overrides, {"1:0": "x"})


    def test_old_json_keeps_auto_video_and_image_aspect(self):
        d = Design.from_json('{"video_size": 80, "layers": [{"id": 1, "kind": "image", "size": 30}]}')
        self.assertEqual((d.video_w, d.video_h, d.video_fit, d.video_start, d.video_end), (0, 0, "fill", 0, 0))
        self.assertEqual(d.layers[0].height, 0)
        with tempfile.TemporaryDirectory() as w:
            self.assertTrue(build_graph(d, 0, 1, w).filter.startswith(
                "[0:v]scale=w=864:h=1536:force_original_aspect_ratio=decrease"))      # unchanged old maths

    def test_video_width_height_box(self):
        d = Design(); d.video_w, d.video_h, d.video_x, d.video_y = 50, 25, 0, 100
        self.assertEqual(video_box(d, 1920, 1080), (0, 1920 - 480, 540, 480))       # the box, any source size
        with tempfile.TemporaryDirectory() as w:
            f = build_graph(d, 0, 1, w).filter
            self.assertIn("scale=w=540:h=480:force_original_aspect_ratio=increase,setsar=1,crop=540:480", f)
            self.assertIn("pad=1080:1920:(ow-iw)*0/100:(oh-ih)*100/100", f)
            d.video_fit = "stretch"
            self.assertTrue(build_graph(d, 0, 1, w).filter.startswith("[0:v]scale=540:480,setsar=1,pad="))
            d.video_fit = "fit"
            self.assertIn("pad=540:480:(ow-iw)/2:(oh-ih)/2", build_graph(d, 0, 1, w).filter)
        d.video_h = 0                                       # only W set -> H falls back to video_size
        self.assertEqual(video_box(d, 1920, 1080)[2:], (540, 1920))
        self.assertEqual(Design.from_json(Design(video_w=40, video_h=30, video_fit="fit").to_json()).video_fit, "fit")

    def test_image_height(self):
        d = Design()
        with tempfile.TemporaryDirectory() as w:
            img = os.path.join(w, "logo.png"); open(img, "wb").close()
            d.layers[0].path = img
            self.assertIn("scale=w=259:h=-1", build_graph(d, 0, 1, w).filter)        # 24% wide, auto height
            d.layers[0].height = 10
            self.assertIn("scale=w=259:h=192", build_graph(d, 0, 1, w).filter)

    def test_resize_handles(self):
        box = (100, 200, 400, 200)
        self.assertEqual(drag_scale(box, "e", 100, 50), (1.25, 1.0))                 # edges: one axis only
        self.assertEqual(drag_scale(box, "w", 100, 0), (0.75, 1.0))
        self.assertEqual(drag_scale(box, "n", 0, -50), (1.0, 1.25))
        self.assertEqual(drag_scale(box, "se", 100, 10), (1.25, 1.25))              # corners keep the aspect
        self.assertEqual(drag_scale(box, "nw", 0, 100), (0.5, 0.5))
        # left handle: the right edge stays. 400 wide at left 100 on 1080 -> 300 wide, left 200
        x = anchor_pct(1080, 400, 300, 100 / (1080 - 400) * 100, from_start=True)
        self.assertAlmostEqual((1080 - 300) * x / 100, 200)
        x = anchor_pct(1080, 400, 300, 100 / (1080 - 400) * 100, from_start=False)  # right handle: left stays
        self.assertAlmostEqual((1080 - 300) * x / 100, 100)
        self.assertEqual(anchor_pct(1080, 1080, 540, 50, from_start=False, corner=True), 50)   # full width: keep %
        self.assertEqual(anchor_pct(1080, 1080, 540, 50, from_start=True), 100)                # w edge: right stays

    def test_center_snap(self):
        # 200 px wide item on 1080: den = 880; X=50 puts it at left 440 (centre 540)
        self.assertEqual(center_snap(440, 200, 1080, 880, 50, 51), (50, True))         # 4.4 px off -> snaps
        self.assertEqual(center_snap(440, 200, 1080, 880, 50, 60), (60, False))        # 88 px off -> free
        self.assertEqual(center_snap(0, 200, 1080, 880, 0, 49)[0], 50)                 # from the left edge
        self.assertEqual(center_snap(0, 1080, 1080, 0, 50, 50), (50, False))           # full width: no room
        # padded text box (pad 14) around a 172 px line: box centre == line centre, still X = 50
        self.assertAlmostEqual(center_snap((1080 - 172) * 0.30 - 14, 200, 1080, 1080 - 172, 30, 49)[0], 50)

    def test_video_track_window(self):
        d = Design()
        self.assertEqual(video_window(d, 60), (0, 60))
        d.video_start, d.video_end = 5, 20
        self.assertEqual(video_window(d, 60), (5, 20))
        self.assertEqual(video_window(d, 12), (5, 12))                               # short last part
        d.video_end = 0
        self.assertEqual(video_window(d, 60), (5, 60))
        # export skips 5 s, so layer times (part time) move back by 5; a layer that ended before is dropped
        d.layers = [Layer(1, text="a", start=8, end=12), Layer(2, text="b", start=0, end=3),
                    Layer(3, text="c", start=2, end=0)]
        with tempfile.TemporaryDirectory() as w:
            f = build_graph(d, 0, 1, w, t_offset=5).filter
            self.assertIn("between(t,3,7)", f)
            self.assertNotIn("t2_", f)                                               # layer 2 never shows
            self.assertNotIn("enable='gte", f)                                       # layer 3 visible from 0
            self.assertIn("between(t,8,12)", build_graph(d, 0, 1, w).filter)        # no offset = unchanged


if __name__ == "__main__":
    unittest.main()

class PreviewFitTests(unittest.TestCase):
    def test_preview_fits_like_timeline_export(self):
        """A joined clip timeline previews the frame fitted to the timeline size first (same as the export)."""
        from unittest import mock
        from app import design as dmod
        cmds = []

        def fake_run(cmd, **kw):
            cmds.append(cmd)
            open(cmd[-1], "w").close()
            return mock.Mock(returncode=0, stderr="")
        with tempfile.TemporaryDirectory() as t, mock.patch.object(dmod.subprocess, "run", side_effect=fake_run):
            dmod.render_preview("ffmpeg", "", 0, Design(), 0, 1, os.path.join(t, "a.png"), fit=(1280, 720))
            dmod.render_preview("ffmpeg", "", 0, Design(), 0, 1, os.path.join(t, "b.png"))
        fc = [c[c.index("-filter_complex") + 1] for c in cmds]
        self.assertTrue(fc[0].startswith("[0:v]scale=1280:720:force_original_aspect_ratio=decrease"))
        self.assertIn("[fit]scale=", fc[0])
        self.assertTrue(fc[1].startswith("[0:v]scale="))
        self.assertNotIn("[fit]", fc[1])
