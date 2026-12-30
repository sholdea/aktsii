#!/usr/bin/env python3
"""Тесты логики глубокого IPTV-скана без настоящего браузера.

Сетевые события браузера и проверка потоков замоканы: настоящий Chromium
локально не проверялся, первая проверка — ручной Run workflow на GitHub.
Запуск: python3 -m unittest test_deep_scan -v  (или python3 test_deep_scan.py)
"""
import unittest

import deep_scan as ds


def ok_checker(url, referer=None):
    return {"ok": True, "status": 200, "detail": "segment_ok",
            "referer": None, "user_agent": None}


def dead_checker(url, referer=None):
    return {"ok": False, "status": 403, "detail": "http_403",
            "referer": None, "user_agent": None}


class TestCapture(unittest.TestCase):
    def test_captures_hls_and_dash(self):
        c = ds.CandidateCollector()
        self.assertEqual(
            c.handle("https://cdn.example.com/live/master.m3u8"),
            "https://cdn.example.com/live/master.m3u8")
        self.assertEqual(
            c.handle("https://cdn.example.com/live/manifest.mpd"),
            "https://cdn.example.com/live/manifest.mpd")
        self.assertEqual(len(c.urls()), 2)

    def test_captures_manifest_by_content_type(self):
        c = ds.CandidateCollector()
        got = c.handle("https://cdn.example.com/live/stream",
                       "application/vnd.apple.mpegurl")
        self.assertEqual(got, "https://cdn.example.com/live/stream")

    def test_ignores_non_stream_requests(self):
        c = ds.CandidateCollector()
        self.assertIsNone(c.handle("https://example.com/app.js"))
        self.assertIsNone(c.handle("https://example.com/poster.jpg"))
        self.assertEqual(c.urls(), [])

    def test_rejects_ads_and_vod(self):
        c = ds.CandidateCollector()
        self.assertIsNone(c.handle(
            "https://googleads.g.doubleclick.net/ads/master.m3u8"))
        self.assertIsNone(c.handle("https://cdn.example.com/vod/movie.m3u8"))
        self.assertIsNone(c.handle(
            "https://cdn.example.com/news/2026/12/30/clip.m3u8"))
        self.assertEqual(c.stats["rejected"].get("ad_or_analytics"), 1)
        self.assertEqual(c.urls(), [])

    def test_dedup_same_url_with_rotated_token(self):
        c = ds.CandidateCollector()
        c.handle("https://cdn.example.com/live.m3u8?token=aaa")
        c.handle("https://cdn.example.com/live.m3u8?token=bbb")
        self.assertEqual(c.urls(), ["https://cdn.example.com/live.m3u8"])


class TestTokens(unittest.TestCase):
    def test_strips_token_params_keeps_normal(self):
        url = ("https://cdn.example.com/live.m3u8"
               "?token=secret123&expires=999&quality=hd")
        self.assertEqual(ds.strip_token_params(url),
                         "https://cdn.example.com/live.m3u8?quality=hd")

    def test_token_in_path_rejected(self):
        c = ds.CandidateCollector()
        self.assertIsNone(c.handle(
            "https://cdn.example.com/token/abc123/live.m3u8"))
        self.assertEqual(c.stats["rejected"].get("token_in_path"), 1)

    def test_signed_params_stripped(self):
        url = "https://cdn.example.com/live.m3u8?e=999&s=signature"
        self.assertEqual(ds.strip_token_params(url),
                         "https://cdn.example.com/live.m3u8")


class TestDrmAnd403(unittest.TestCase):
    def test_drm_dash_rejected(self):
        manifest = ('<MPD><Period><AdaptationSet>'
                    '<ContentProtection schemeIdUri="urn:uuid:edef8ba9-'
                    '79d6-4ace-a3c8-27dcd51d21ed"/></AdaptationSet>'
                    '</Period></MPD>')
        self.assertEqual(ds.manifest_drm_reason(manifest, "dash"), "drm_dash")

    def test_drm_hls_sample_aes_rejected(self):
        manifest = ('#EXTM3U\n#EXT-X-KEY:METHOD=SAMPLE-AES,'
                    'URI="skd://key"\nseg.ts\n')
        self.assertEqual(ds.manifest_drm_reason(manifest, "hls"), "drm_hls")

    def test_plain_aes128_not_drm(self):
        manifest = ('#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,'
                    'URI="https://example.com/key"\nseg.ts\n')
        self.assertIsNone(ds.manifest_drm_reason(manifest, "hls"))

    def test_403_candidate_removed_on_merge(self):
        data = {"channels": [{"name": "Jurnal TV", "country": "Молдова",
                              "streams": [], "status": "смотреть на сайте"}]}
        deep = {"channels": {ds.channel_key("Молдова", "Jurnal TV"): {
            "name": "Jurnal TV", "country": "Молдова",
            "stream": {"url": "https://cdn.example.com/jurnal.m3u8",
                       "alive": True, "format": "hls", "source": "deep"},
            "source_page": "https://www.jurnaltv.md/"}}}
        data, deep, stats = ds.merge_deep_into_data(
            data, deep, checker=dead_checker)
        self.assertEqual(deep["channels"], {})
        self.assertEqual(data["channels"][0]["streams"], [])
        self.assertEqual(stats["deep_dead_removed"], 1)


class TestSelectionAndDedup(unittest.TestCase):
    def test_selects_only_channels_without_stream(self):
        sources = {"channels": [
            {"name": "A", "country": "Молдова", "watch": "https://a.md/live"},
            {"name": "B", "country": "Молдова", "watch": "https://b.md/live"},
            {"name": "C", "country": "Румыния", "watch": "https://c.ro/live"},
        ]}
        data = {"channels": [
            {"name": "A", "country": "Молдова",
             "streams": [{"url": "https://cdn/a.m3u8", "alive": True}]},
            {"name": "B", "country": "Молдова", "streams": []},
        ]}
        selected = [c["name"] for c in ds.select_channels(sources, data)]
        self.assertEqual(selected, ["B", "C"])  # C нет в старом data.json

    def test_deep_channel_reselected_for_recheck(self):
        sources = {"channels": [
            {"name": "A", "country": "Молдова", "watch": "https://a.md/live"}]}
        data = {"channels": [
            {"name": "A", "country": "Молдова",
             "streams": [{"url": "https://cdn/a.m3u8", "alive": True}]}]}
        deep = {"channels": {ds.channel_key("Молдова", "A"): {"stream": {}}}}
        self.assertEqual(len(ds.select_channels(sources, data, deep)), 1)

    def test_dedup_global_one_url_one_channel(self):
        entry = {"url": "https://cdn.example.com/protv/live.m3u8",
                 "alive": True, "format": "hls"}
        found = [({"name": "Other TV", "country": "Румыния"}, dict(entry)),
                 ({"name": "ProTV", "country": "Румыния"}, dict(entry))]
        owners = ds.dedup_global(found)
        self.assertEqual(list(owners.keys()),
                         [ds.channel_key("Румыния", "ProTV")])

    def test_best_stream_prefers_hls_without_headers(self):
        entries = [
            {"url": "https://cdn/x.mpd", "alive": True, "format": "dash"},
            {"url": "https://cdn/x.m3u8", "alive": True, "format": "hls",
             "referer": "https://site/"},
            {"url": "https://cdn/y.m3u8", "alive": True, "format": "hls"},
        ]
        self.assertEqual(ds.best_stream(entries)["url"], "https://cdn/y.m3u8")


class TestMerge(unittest.TestCase):
    def _deep(self, name="TV8", country="Молдова",
              url="https://cdn.example.com/tv8.m3u8"):
        return {"channels": {ds.channel_key(country, name): {
            "name": name, "country": country,
            "stream": {"url": url, "alive": True, "format": "hls",
                       "source": "deep"},
            "source_page": "https://tv8.md/live"}}}

    def test_merge_adds_stream_to_channel_without_one(self):
        data = {"channels": [{"name": "TV8", "country": "Молдова",
                              "streams": [], "status": "смотреть на сайте"}]}
        data, deep, stats = ds.merge_deep_into_data(
            data, self._deep(), checker=ok_checker)
        self.assertEqual(len(data["channels"][0]["streams"]), 1)
        self.assertEqual(data["channels"][0]["streams"][0]["source"], "deep")
        self.assertEqual(stats["merged"], 1)
        self.assertEqual(data["with_stream"], 1)

    def test_merge_does_not_overwrite_light_stream(self):
        light = {"url": "https://cdn.example.com/light.m3u8", "alive": True,
                 "format": "hls"}
        data = {"channels": [{"name": "TV8", "country": "Молдова",
                              "streams": [light], "status": "поток найден"}]}
        data, deep, stats = ds.merge_deep_into_data(
            data, self._deep(), checker=ok_checker)
        self.assertEqual(data["channels"][0]["streams"], [light])
        self.assertEqual(stats["kept_light"], 1)
        self.assertEqual(deep["count"], 1)  # живой кандидат сохранён

    def test_merge_strips_tokens_from_candidate(self):
        data = {"channels": [{"name": "TV8", "country": "Молдова",
                              "streams": []}]}
        deep = self._deep(url="https://cdn.example.com/tv8.m3u8?token=abc")
        seen = {}

        def checker(url, referer=None):
            seen["url"] = url
            return ok_checker(url, referer)

        data, deep, _ = ds.merge_deep_into_data(data, deep, checker=checker)
        self.assertNotIn("token", seen["url"])
        self.assertNotIn("token",
                         data["channels"][0]["streams"][0]["url"])

    def test_merge_adds_missing_channel_from_sources(self):
        sources = {"channels": [{"name": "TV8", "country": "Молдова",
                                 "category": "Новости", "ads": "средне",
                                 "site": "https://tv8.md/",
                                 "watch": "https://tv8.md/live"}]}
        data, deep, stats = ds.merge_deep_into_data(
            {"channels": []}, self._deep(), sources=sources,
            checker=ok_checker)
        self.assertEqual(data["count"], 1)
        self.assertEqual(stats["merged"], 1)

    def test_unscanned_channel_keeps_old_candidate(self):
        previous = self._deep()
        deep = ds.apply_scan_results(previous, {}, "2027-01-03 01:30 UTC")
        self.assertEqual(deep["count"], 1)

    def test_scanned_without_stream_drops_old_candidate(self):
        previous = self._deep()
        key = ds.channel_key("Молдова", "TV8")
        results = {key: {"channel": {"name": "TV8", "country": "Молдова"},
                         "stream": None, "scanned": True,
                         "reason": "не найден", "debug": {}}}
        deep = ds.apply_scan_results(previous, results, "2027-01-03 01:30 UTC")
        self.assertEqual(deep["count"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
