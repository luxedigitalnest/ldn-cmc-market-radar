import contextlib
import io
import json
import os
import pathlib
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import cmc_market_radar as radar
from test_cmc_radar import sample


class ProTests(unittest.TestCase):
    fake_key = "mock-credential-never-live"

    def response(self, data=None):
        data = sample() if data is None else data
        return contextlib.nullcontext(io.BytesIO(json.dumps(data).encode()))

    def test_pro_endpoint_and_header_only(self):
        requests = []
        def fetch(req, timeout):
            requests.append(req)
            fixture = sample()
            fixture["data"][0]["quote"].insert(0, {"symbol":"EUR","price":3,"market_cap":42})
            return self.response(fixture)
        with patch.dict(os.environ, {"CMC_PRO_API_KEY": self.fake_key}):
            payload = radar.get_pro_listings(10, fetcher=fetch)
        req = requests[0]
        self.assertEqual(req.full_url, "https://pro-api.coinmarketcap.com/v3/cryptocurrency/listings/latest?start=1&limit=10&convert=USD")
        self.assertEqual(dict((k.lower(), v) for k, v in req.header_items())["x-cmc_pro_api_key"], self.fake_key)
        self.assertNotIn(self.fake_key, req.full_url)
        self.assertEqual(radar.summarize(payload, radar.PRO_SOURCE)["assets"][0]["price_usd"], 60000)

    def test_missing_and_invalid_key_have_no_request(self):
        for key in ("", "value\r\nInjected: yes"):
            with patch.dict(os.environ, {"CMC_PRO_API_KEY": key}):
                with self.assertRaisesRegex(ValueError, "CMC_PRO_API_KEY"):
                    radar.get_pro_listings(fetcher=lambda *_args, **_kw: self.fail("attempted network"))

    def test_untrusted_failure_does_not_echo_key_or_retry_auth(self):
        def fetch(req, timeout):
            raise HTTPError(req.full_url, 401, self.fake_key, None, None)
        with patch.dict(os.environ, {"CMC_PRO_API_KEY": self.fake_key}):
            with patch.object(radar.time, "sleep") as sleep:
                with self.assertRaisesRegex(ValueError, "HTTP 401") as err:
                    radar.get_pro_listings(fetcher=fetch)
                self.assertNotIn(self.fake_key, str(err.exception))
                sleep.assert_not_called()
            for payload in ({"status":{"error_code":1001,"error_message":self.fake_key},"data":[]}, {}):
                with self.assertRaises(ValueError) as err:
                    radar.get_pro_listings(fetcher=lambda *_a, **_k: self.response(payload))
                self.assertNotIn(self.fake_key, str(err.exception))

    def test_success_is_labeled_and_never_uses_keyless(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "report.html"
            with patch.dict(os.environ, {"CMC_PRO_API_KEY": self.fake_key}),                  patch.object(radar, "get_pro_listings", return_value=sample()) as pro,                  patch.object(radar, "get_keyless_listings") as keyless,                  contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(radar.main(["--pro", "--limit", "10", "--out", str(out)]), 0)
                pro.assert_called_once_with(10)
                keyless.assert_not_called()
            html = out.read_text()
            report = json.loads(out.with_suffix(".json").read_text())
            self.assertIn("CoinMarketCap Pro API (authenticated)", html)
            self.assertIn(radar.PRO_URL, html)
            self.assertNotIn(self.fake_key, html)
            self.assertEqual(report["source_label"], "CoinMarketCap Pro API (authenticated)")
            self.assertNotIn(self.fake_key, json.dumps(report))

    def test_redirect_is_refused(self):
        with self.assertRaises(HTTPError):
            radar._NoRedirect().redirect_request(radar.urllib.request.Request(radar.PRO_URL), None, 302, "", None, "https://another.example/")

    def test_replay_does_not_claim_live_request(self):
        report = radar.render_html(radar.summarize(sample(), radar.REPLAY_SOURCE))
        self.assertIn("Offline replay; no live request was made.", report)
        self.assertNotIn(radar.PRO_URL, report)
