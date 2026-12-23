import unittest

import helpers  # noqa: F401
import rules

GB = 1024 ** 3
BASE = {"keep_order": ["resolution", "hdr", "bitrate", "largest"], "skip_folders": [], "sample_minutes": 5}


def v(id, file=None, size=GB, minutes=100, rank=1080, **kw):
    return {"id": id, "files": [file or f"/m/{id}.mkv"], "size": size, "duration": minutes and minutes * 60000,
            "res_rank": rank, "hdr": "", "video_codec": "h264", "bitrate": 5000, "audio_channels": 6,
            "audio_langs": ["English"], "optimized": False, "available": True, **kw}


def item(*versions, kind="duplicates"):
    return {"key": 1, "kind": kind, "versions": list(versions)}


def codes(r):
    return [n["code"] for n in r["notes"]]


class Keep(unittest.TestCase):
    def test_order_of_rules(self):
        a, b = v(1, size=9 * GB, rank=1080), v(2, size=4 * GB, rank=2160)
        self.assertEqual(rules.review(item(a, b), BASE)["keep"], 2)
        r = rules.review(item(a, b), {**BASE, "keep_order": ["largest"]})
        self.assertEqual((r["keep"], r["suggest"], r["reclaim"]), (1, [2], 4 * GB))
        self.assertEqual(rules.review(item(a, b), {**BASE, "keep_order": ["smallest"]})["keep"], 2)

    def test_full_tie_is_stable(self):
        self.assertEqual(rules.review(item(v(7), v(3)), BASE)["keep"], 3)

    def test_wide_crop_is_not_a_lower_resolution(self):
        self.assertEqual(rules.resolution(None, 1920, 800), (1080, "1080p"))
        self.assertEqual(rules.resolution("4k", 3840, 1600), (2160, "4K"))
        self.assertEqual(rules.resolution("sd", 720, 480), (480, "SD"))
        self.assertEqual(rules.resolution(None, None, None), (0, ""))

    def test_unknown_size_never_wins_smallest(self):
        r = rules.review(item(v(1, size=0), v(2)), {**BASE, "keep_order": ["smallest"]})
        self.assertEqual(r["keep"], 2)

    def test_missing_file_is_never_kept(self):
        r = rules.review(item(v(1, rank=2160, available=False), v(2)), BASE)
        self.assertEqual((r["keep"], r["suggest"], codes(r)), (2, [], ["missing"]))

    def test_sample_is_never_kept(self):
        r = rules.review(item(v(1, rank=2160, minutes=1), v(2)), BASE)
        self.assertEqual((r["keep"], r["suggest"], r["notes"]), (2, [1], []))

    def test_optimized_versions_are_left_out(self):
        self.assertIsNone(rules.review(item(v(1), v(2, optimized=True)), BASE))


class Warn(unittest.TestCase):
    def check(self, code, *versions, shared=()):
        r = rules.review(item(*versions), BASE, shared)
        self.assertIn(code, codes(r))
        self.assertEqual(r["suggest"], [], "anything with a warning must not be suggested")

    def test_warnings(self):
        self.check("same_file", v(1, "/a/x.mkv"), v(2, "/a/x.mkv"))
        self.check("same_file", v(1, "/a/x.mkv"), v(2, "/b/x.mkv"))
        self.check("runtime", v(1, minutes=98), v(2, minutes=127))
        self.check("unknown", v(1), v(2, rank=0))
        self.check("audio", v(1, rank=2160), v(2, audio_langs=["English", "French"]))
        self.check("multi_episode", v(1, "/tv/Show S01E01-E02.mkv"), v(2, "/tv/Show S01E01.mkv"))
        self.check("multi_episode", v(1, "/tv/a.mkv"), v(2, "/tv/b.mkv"), shared={"/tv/a.mkv"})

    def test_ordinary_names_are_not_multi_episode(self):
        for name in ("S01E01-1080p.mkv", "S01E01-720p", "S01E01 - 12 Angry", "S01E01-10bit.mkv", "s01e01.x265-GRP"):
            self.assertIsNone(rules._MULTI.search(name.lower()), name)
        for name in ("s01e01e02", "s01e01-e02", "s01e01-02.mkv", "s1e1.e2"):
            self.assertIsNotNone(rules._MULTI.search(name), name)

    def test_small_length_difference_is_fine(self):
        self.assertEqual(rules.review(item(v(1, minutes=100), v(2, minutes=101)), BASE)["notes"], [])


class Folders(unittest.TestCase):
    def test_skip_folder(self):
        s = {**BASE, "skip_folders": ["/m/4k/"]}
        self.assertIsNone(rules.review(item(v(1, "/m/4k/a.mkv"), v(2, "/m/hd/a.mkv")), s))
        self.assertIsNotNone(rules.review(item(v(1, "/m/4k-old/a.mkv"), v(2, "/m/hd/a.mkv")), s))
        self.assertTrue(rules.in_folder(r"D:\Media\4K\a.mkv", [r"D:\Media\4K"]))


class Samples(unittest.TestCase):
    def test_samples(self):
        r = rules.review(item(v(1), v(2, minutes=1), kind="samples"), BASE)
        self.assertEqual(([x["id"] for x in r["versions"]], r["suggest"]), ([2], [2]))
        only = rules.review(item(v(1, minutes=3), kind="samples"), BASE)
        self.assertEqual((codes(only), only["suggest"]), (["only_copy"], []))

    def test_unknown_length_needs_the_name(self):
        self.assertFalse(rules.is_sample(v(1, "/m/Long Film.mkv", minutes=None), 5))
        self.assertFalse(rules.is_sample(v(1, "/m/Samples of Life.mkv", minutes=None), 5))
        self.assertTrue(rules.is_sample(v(1, "/m/film-sample.mkv", minutes=None), 5))


class Refuse(unittest.TestCase):
    def test_refuse(self):
        a, b, c = v(1), v(2), v(3)
        self.assertIsNone(rules.refuse(item(a, b, c), {1, 2}, BASE))
        self.assertIn("must stay", rules.refuse(item(a, b, c), {1, 2, 3}, BASE))
        self.assertIn("no longer", rules.refuse(item(a, b), {9}, BASE))
        self.assertIn("must stay", rules.refuse(item(a, v(2, available=False)), {1}, BASE))
        self.assertIn("must stay", rules.refuse(item(a, v(2, optimized=True)), {1}, BASE))
        self.assertIn("same file", rules.refuse(item(v(1, "/a"), v(2, "/a")), {1}, BASE))
        self.assertIn("leave alone", rules.refuse(item(a, b), {1}, {**BASE, "skip_folders": ["/m"]}))
        self.assertIn("Nothing", rules.refuse(item(a, b), set(), BASE))

    def test_refuse_samples(self):
        self.assertIsNone(rules.refuse(item(v(1, minutes=1), kind="samples"), {1}, BASE))
        self.assertIn("no longer a sample", rules.refuse(item(v(1), v(2), kind="samples"), {1}, BASE))


if __name__ == "__main__":
    unittest.main()
