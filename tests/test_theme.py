"""frontend/theme.py: design tokens from frontend/style.css (no Tk needed)."""
import os, re, tempfile, unittest

from frontend import theme


class ThemeTests(unittest.TestCase):
    def test_parse_tokens(self):
        css = """/* --ignored: #000000; */
        :root { --bg: #0e1016;  --font: "Segoe UI"; --rail-width: 78px }"""
        self.assertEqual(theme.parse_tokens(css), {"bg": "#0e1016", "font": "Segoe UI", "rail-width": "78px"})

    def test_style_css_defines_every_token(self):
        with open(theme.STYLE_CSS, encoding="utf-8") as f:
            found = theme.parse_tokens(f.read())
        self.assertEqual(set(theme.DEFAULTS) - set(found), set())
        for k, v in theme.TOKENS.items():
            if theme.DEFAULTS[k].startswith("#"):
                self.assertRegex(v, r"^#[0-9a-fA-F]{6}$", k)          # Tk needs plain hex colours

    def test_bad_values_and_missing_file_fall_back(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "style.css")
            with open(p, "w", encoding="utf-8") as f:
                f.write(":root { --accent: rebeccapurple; --bg: #101010; --new-token: 4px; }")
            t = theme.load_tokens(p)
            self.assertEqual(t["accent"], theme.DEFAULTS["accent"])       # not hex -> default kept
            self.assertEqual(t["bg"], "#101010")
            self.assertEqual(t["new-token"], "4px")
            self.assertEqual(theme.load_tokens(os.path.join(d, "missing.css")), theme.DEFAULTS)

    def test_size(self):
        self.assertEqual(theme.size("78px"), 78)
        self.assertEqual(theme.size(" 12.6 "), 13)
        self.assertEqual(theme.size("auto", 5), 5)

    def test_config_uses_tokens(self):
        from app import config
        self.assertEqual(config.BG, theme.TOKENS["bg"])
        self.assertEqual(config.ACCENT, theme.TOKENS["accent"])

    def test_core_modules_import_without_tk(self):
        """frontend.theme / app.config / core logic must not pull in tkinter."""
        import subprocess, sys
        code = ("import sys; import app.config, app.job, app.design, app.subtitles, app.splitter, app.ffmpeg_tools,"
                " app.timeline, frontend.theme; print('tkinter' in sys.modules)")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                             cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.assertEqual(out.stdout.strip(), "False", out.stderr)
