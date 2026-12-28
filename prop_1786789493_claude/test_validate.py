"""Tests for validate.py. Run: python -B -m unittest test_validate.py  (or python -B test_validate.py)."""
import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import validate as v

HERE = Path(__file__).resolve().parent
DECK = json.loads((HERE / "contacts.json").read_text(encoding="utf-8"))


def errs_for(mutate):
    d = copy.deepcopy(DECK)
    mutate(d)
    return v.validate_deck(d, 40)


class ShippedDeck(unittest.TestCase):
    def test_deck_is_valid_with_40_cards(self):
        self.assertEqual(v.validate_deck(DECK, 40), [])
        self.assertEqual(len(DECK["cards"]), 40)

    def test_cards_md_in_sync(self):
        self.assertEqual((HERE / "cards.md").read_text(encoding="utf-8"), v.render_deck(DECK))

    def test_every_card_rendered_with_anchor(self):
        md = (HERE / "cards.md").read_text(encoding="utf-8")
        for c in DECK["cards"]:
            self.assertIn(f'<a id="{c["id"]}"></a>', md)

    def test_published_windows_are_quoted_and_sourced(self):
        for c in DECK["cards"]:
            rw = c["response_window"]
            if rw["kind"] != "not_published":
                self.assertTrue(rw["quote"], c["id"])
                self.assertIn(rw["source_url"], c["sources"], c["id"])

    def test_cli_validate_exit_zero(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = v.main(["validate"])
        self.assertEqual(rc, 0)
        self.assertIn("OK 40 cards valid", buf.getvalue())


class Rejections(unittest.TestCase):
    def test_wrong_count(self):
        self.assertTrue(any("expected 40" in e for e in errs_for(lambda d: d["cards"].pop())))

    def test_duplicate_id(self):
        def m(d):
            d["cards"][1]["id"] = d["cards"][0]["id"]
        self.assertTrue(any("duplicate id" in e for e in errs_for(m)))

    def test_missing_field(self):
        self.assertTrue(any("missing field 'scope'" in e for e in errs_for(lambda d: d["cards"][0].pop("scope"))))

    def test_bad_category_and_issue(self):
        def m(d):
            d["cards"][0]["category"] = "police"
            d["cards"][0]["issues"] = ["vibes"]
        e = errs_for(m)
        self.assertTrue(any("category" in x for x in e))
        self.assertTrue(any("unknown issue" in x for x in e))

    def test_http_url_rejected(self):
        def m(d):
            d["cards"][0]["intake_channels"][0]["value"] = "http://example.org/form"
        self.assertTrue(any("https" in e for e in errs_for(m)))

    def test_two_primary_channels(self):
        def m(d):
            for ch in d["cards"][0]["intake_channels"]:
                if ch["type"].startswith("web"):
                    ch["primary"] = True
            d["cards"][0]["intake_channels"].append({"type": "web_page", "value": "https://example.org/x", "primary": True})
        self.assertTrue(any("exactly one intake channel" in e for e in errs_for(m)))

    def test_published_window_without_quote(self):
        def m(d):
            c = next(c for c in d["cards"] if c["response_window"]["kind"] != "not_published")
            c["response_window"].pop("quote")
        self.assertTrue(any("verbatim 'quote'" in e for e in errs_for(m)))

    def test_not_published_with_days(self):
        def m(d):
            c = next(c for c in d["cards"] if c["response_window"]["kind"] == "not_published")
            c["response_window"]["max_days"] = 30
        self.assertTrue(any("max_days null" in e for e in errs_for(m)))

    def test_window_source_must_be_listed(self):
        def m(d):
            c = next(c for c in d["cards"] if c["response_window"]["kind"] != "not_published")
            c["response_window"]["source_url"] = "https://example.org/elsewhere"
        self.assertTrue(any("also be listed in sources" in e for e in errs_for(m)))

    def test_subdivision_mismatch(self):
        def m(d):
            c = next(c for c in d["cards"] if c["jurisdiction"]["level"] == "subnational")
            c["jurisdiction"]["subdivision"] = "GB-ENG"
        self.assertTrue(any("does not belong" in e for e in errs_for(m)))

    def test_bad_email_and_date(self):
        def m(d):
            d["cards"][0]["intake_channels"].append({"type": "email", "value": "not-an-email"})
            d["cards"][0]["last_verified"] = "2026-02-30"
        e = errs_for(m)
        self.assertTrue(any("not an email" in x for x in e))
        self.assertTrue(any("not a real date" in x for x in e))

    def test_stale_cards_md_detected(self):
        with tempfile.TemporaryDirectory() as t:
            cards = Path(t) / "cards.md"
            cards.write_text("stale", encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                rc = v.main(["--cards", str(cards), "validate"])
            self.assertEqual(rc, 1)


class Query(unittest.TestCase):
    def ids(self, **kw):
        return {c["id"] for c in v.query(DECK, **kw)}

    def test_us_wages_national_only(self):
        ids = self.ids(country="US", issue="wages_pay")
        self.assertIn("us-dol-whd", ids)
        self.assertNotIn("us-ca-dlse", ids)

    def test_subdivision_adds_state_bodies(self):
        ids = self.ids(subdivision="US-CA", issue="wages_pay")
        self.assertIn("us-ca-dlse", ids)
        self.assertIn("us-dol-whd", ids)
        self.assertNotIn("us-ny-dol", ids)
        self.assertNotIn("gb-pay-work-rights", ids)

    def test_eu_member_gets_eu_bodies(self):
        ids = self.ids(country="FR", issue="data_protection")
        self.assertIn("fr-cnil", ids)
        self.assertIn("eu-edps", ids)
        self.assertNotIn("ie-dpc", ids)

    def test_non_eu_excludes_eu_bodies(self):
        self.assertNotIn("eu-edps", self.ids(country="NO", issue="data_protection"))

    def test_split_render_writes_40_files(self):
        with tempfile.TemporaryDirectory() as t:
            with redirect_stdout(io.StringIO()):
                rc = v.main(["--cards", str(Path(t) / "cards.md"), "render", "--split", str(Path(t) / "cards")])
            self.assertEqual(rc, 0)
            self.assertEqual(len(list((Path(t) / "cards").glob("*.md"))), 40)


if __name__ == "__main__":
    unittest.main()
