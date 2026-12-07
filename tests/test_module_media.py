"""Photo names and connection-page parsing. No network."""

from __future__ import annotations

import unittest

import json

from ethercat_check.module_media import (
    _parse_sitemap,
    accept_sheet,
    connection_score,
    parse_connection_page,
    photo_urls,
    product_picture,
)

_EL1008 = """
<title>EL1008 - LEDs and connection</title>
<figure><img src="Images/gif/1630345739__Web.gif" alt="EL1008" /></figure>
<h2>EL1008 - LEDs</h2>
<table><thead><tr><th>LED</th><th>Colour</th><th>Meaning</th></tr></thead>
<tbody><tr><td>INPUT 1-8</td><td>green</td><td>on</td></tr></tbody></table>
<h2>EL1008 - Connection</h2>
<table><thead>
<tr><th colspan="2">Terminal point</th><th>Description</th></tr>
<tr><th>Name</th><th>No.</th></tr>
</thead><tbody>
<tr><td>Input 1</td><td>1</td><td>Input 1</td></tr>
<tr><td>Input 3</td><td>2</td><td>Input 3</td></tr>
</tbody></table>
"""


class PhotoUrlTests(unittest.TestCase):
    def test_terminal_uses_the_el_es_pair_first(self) -> None:
        urls = photo_urls("EL1008")
        self.assertTrue(urls[0].endswith("/el1008_es1008__web_preview.png"))
        self.assertTrue(any(url.endswith("/el1008__web_preview.png") for url in urls))

    def test_box_uses_the_full_order(self) -> None:
        urls = photo_urls("EP2339-0021")
        self.assertTrue(urls[0].endswith("/ep2339-0021__web_preview.png"))

    def test_product_view_and_shared_names(self) -> None:
        self.assertTrue(any(url.endswith("/ed1004_pv__web_preview.png") for url in photo_urls("ED1004")))
        self.assertTrue(any(url.endswith("/el2535__web_preview.png") for url in photo_urls("EL2535-0002")))
        self.assertTrue(any(url.endswith("/ekm1101-0000__web_preview.png") for url in photo_urls("EKM1101")))
        self.assertTrue(any(url.endswith("/el3014_el3114__web_preview.png") for url in photo_urls("EL3014")))
        self.assertTrue(any(url.endswith("/el9011__web_preview.png") for url in photo_urls("EL9012")))


class ConnectionPageTests(unittest.TestCase):
    def test_connection_page_outranks_an_introduction(self) -> None:
        connection = connection_score("EL1008", "EL1008 - LEDs and connection")
        introduction = connection_score("EL1008", "EL1008 - Introduction")
        mention = connection_score("EL1008", "EK3100 example with an EL1008")
        self.assertGreater(connection, introduction)
        self.assertGreater(connection, mention)
        self.assertLess(mention, 6)

    def test_spaced_order_still_matches(self) -> None:
        exact = connection_score("EP2339-0021", "EP2339 - 0021 , EP2349- 0021")
        other = connection_score("EP2339-0021", "EP2339 -0121")
        self.assertGreaterEqual(exact, 8)
        self.assertLess(other, 6)

    def test_variant_page_is_accepted_and_a_family_page_is_not(self) -> None:
        figures = {"figures": ["https://infosys.beckhoff.com/a.svg"], "points": []}
        self.assertTrue(accept_sheet("EP2339-0021", "EP2339-0021, EP2349-0021", figures))
        self.assertFalse(accept_sheet("EL6224", "EL6224-00x0 - IO-Link Terminal", figures))
        self.assertTrue(
            accept_sheet("EL6224", "EL6224, EL6224-0090 - LEDs and connection", figures)
        )
        self.assertFalse(accept_sheet("EL1008", "EL1008 - Introduction", figures))
        self.assertFalse(
            accept_sheet("BK1120", "BK1120, BK1150 - configuration overview", figures)
        )
        self.assertFalse(accept_sheet("ED1829", "ED1829", figures))
        self.assertTrue(
            accept_sheet(
                "ED1829",
                "Connection and LEDs",
                {"figures": ["https://infosys.beckhoff.com/a.svg"], "points": [{"name": "Ch 1", "number": "1", "description": "input 1"}]},
            )
        )
        self.assertGreater(
            connection_score(
                "ED1829",
                "Connection and LEDs",
                "https://infosys.beckhoff.com/content/1033/ed1829/21534148875.html",
            ),
            connection_score("ED1829", "ED1829"),
        )
        self.assertGreater(
            connection_score(
                "ED1839",
                "Connection and LEDs",
                "https://infosys.beckhoff.com/content/1033/ed183x/21512344331.html",
            ),
            connection_score("ED1839", "ED1839"),
        )
        self.assertEqual(
            connection_score(
                "EL1008",
                "Connection and LEDs",
                "https://infosys.beckhoff.com/content/1033/el10xx_el11xx/1.html",
            ),
            0,
        )
        self.assertTrue(
            accept_sheet(
                "BK1120",
                "BK1120 and BK1150 - Contact assignment",
                {"figures": ["https://infosys.beckhoff.com/a.png"], "points": [{"name": "X1", "number": "1", "description": ""}]},
            )
        )

    def test_connection_table_and_figure(self) -> None:
        page = "https://infosys.beckhoff.com/content/1033/el10xx_el11xx/1629658507.html"
        parsed = parse_connection_page(page, _EL1008)
        self.assertEqual(
            parsed["figures"],
            ["https://infosys.beckhoff.com/content/1033/el10xx_el11xx/Images/gif/1630345739__Web.gif"],
        )
        points = parsed["points"]
        self.assertEqual(points[0], {"name": "Input 1", "number": "1", "description": "Input 1"})
        self.assertEqual(points[1]["name"], "Input 3")
        self.assertEqual(len(points), 2)


class ProductPictureTests(unittest.TestCase):
    def test_labeled_functional_view_is_kept(self) -> None:
        gallery = [
            {
                "alt": "ED1808",
                "desktop": {
                    "height": 810,
                    "url": "https://multimedia.beckhoff.com/media/ed1808_pv__web.jpg.webp",
                    "width": 1440,
                },
                "labels": "",
            },
            {
                "alt": "ED1808",
                "desktop": {
                    "height": 641,
                    "url": "https://multimedia.beckhoff.com/media/ed1808_fv__web.jpg.webp",
                    "width": 1140,
                },
                "labels": (
                    '<div class="picture-legend-text" style="left:1px; top:197px; background:url(x)">'
                    "Ch. 1 digital input</div>"
                    '<img src="https://multimedia.beckhoff.com/media/arrows/black2.gif" width="247" height="5">'
                    '<img src="https://evil.example/x.gif">'
                    "<script>alert(1)</script>"
                ),
            },
        ]
        picture = product_picture(json.dumps(gallery), "ED1808")
        self.assertIsNotNone(picture)
        assert picture is not None
        self.assertEqual(picture["url"], "https://multimedia.beckhoff.com/media/ed1808_fv__web.jpg")
        self.assertEqual(picture["width"], 1140)
        self.assertIn("Ch. 1 digital input", str(picture["html"]))
        self.assertIn("arrows/black2.gif", str(picture["html"]))
        self.assertNotIn("evil", str(picture["html"]))
        self.assertNotIn("script", str(picture["html"]))
        self.assertNotIn("background", str(picture["html"]))

    def test_plain_product_photo_is_not_a_schematic(self) -> None:
        gallery = [
            {
                "alt": "EK1100",
                "desktop": {
                    "height": 810,
                    "url": "https://multimedia.beckhoff.com/media/ek1100__web.jpg.webp",
                    "width": 1440,
                },
                "labels": "",
            }
        ]
        self.assertIsNone(product_picture(json.dumps(gallery), "EK1100"))

    def test_sitemap_keeps_product_pages(self) -> None:
        xml = """
        <url><loc>https://www.beckhoff.com/en-us/products/i-o/ed1808.html</loc></url>
        <url><loc>https://www.beckhoff.com/en-us/news/ed1808.html</loc></url>
        <url><loc>https://example.com/products/ed1808.html</loc></url>
        """
        pages = _parse_sitemap(xml)
        self.assertEqual(pages, {"ed1808": "https://www.beckhoff.com/en-us/products/i-o/ed1808.html"})
