import os, tempfile, unittest
from app.design import Design, Layer, resolve, build_graph, active_at, video_box, CANVASES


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


if __name__ == "__main__":
    unittest.main()