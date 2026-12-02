"""Keep small text from silently returning on any mini-program page."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "微信小程序"

class SeniorTypographyTests(unittest.TestCase):
    def test_all_page_and_component_font_declarations_meet_floor(self):
        violations = []
        for path in ROOT.rglob("*.wxss"):
            source = re.sub(r"\.example-standard\s*\{[^}]*\}", "", path.read_text(encoding="utf-8"))
            source = re.sub(r"var\(--reading-[^,]+,\s*([\d.]+rpx)\)", r"\1", source)
            for value, unit in re.findall(r"font-size\s*:\s*([\d.]+)(rpx|px)", source):
                size = float(value)
                if size and size < (40 if unit == "rpx" else 20):
                    violations.append(f"{path.relative_to(ROOT)}: {value}{unit}")
        self.assertEqual(violations, [])

    def test_markdown_does_not_shrink_body_text(self):
        source = (ROOT / "utils/markdown.js").read_text(encoding="utf-8")
        sizes = re.findall(r"font-size:([\d.]+)em", source)
        self.assertTrue(sizes)
        self.assertTrue(all(float(size) >= 1 for size in sizes))

    def test_price_comparison_copy_removed_from_customer_pages(self):
        for path in ROOT.rglob("*.wxml"):
            self.assertNotRegex(path.read_text(encoding="utf-8"), "市场参考价|原价")
