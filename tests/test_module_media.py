"""Photo names and connection-page parsing. No network."""

from __future__ import annotations

import unittest

from ethercat_check.module_media import accept_sheet, connection_score, parse_connection_page, photo_urls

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
