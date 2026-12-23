"""The whole app against a fake Plex server, through the real plexapi library."""
import json
import os
import time
import unittest

import helpers
from fake_plex import FakePlex, GB, demo, episode, movie, version

import config
import jobs as jobs_mod
import main
import plex as plex_mod
import store as store_mod

HEAD = {"X-DupeJanitor": "1"}
plex_mod.time = type("T", (), {"time": staticmethod(time.time), "sleep": staticmethod(lambda s: None)})


class Case(unittest.TestCase):
    items = staticmethod(demo)

    def setUp(self):
        self.fake = FakePlex(self.items()).start()
        self.addCleanup(self.fake.close)
        for f in os.listdir(helpers.CONFIG):
            if f != "secret.key":
                os.unlink(os.path.join(helpers.CONFIG, f))
        config.PLEX_URL = config.PLEX_WEB_URL = self.fake.url
        config.PLEX_TOKEN = "test-token"
        config.DRY_RUN, config.PAGE_SIZE = False, 5
        main.AUTH_ON = False
        main._fails.clear()
        main.store = store_mod.Store(helpers.CONFIG)
        main.plex = plex_mod.Plex()
        main.jobs = jobs_mod.Jobs(main.plex, main.store)
        self.c = main.app.test_client()

    def post(self, path, data=None, headers=HEAD):
        return self.c.post(path, json=data or {}, headers=headers)

    def scan(self, kind="duplicates"):
        self.assertEqual(self.post("/api/scan", {"kind": kind}).status_code, 200)
        state = helpers.wait(main.jobs)
        self.assertIsNone(state["error"])
        return {i["key"]: i for i in self.c.get(f"/api/items?kind={kind}").json["items"]}

    def remove(self, *rows, kind="duplicates"):
        r = self.post("/api/delete", {"kind": kind, "items": [{"key": k, "ids": ids} for k, ids in rows]})
        self.assertEqual(r.status_code, 200, r.json)
        return helpers.wait(main.jobs)


class Scan(Case):
    def test_duplicates(self):
        found = self.scan()
        self.assertEqual(set(found), {101, 102, 103, 104, 105, *range(201, 209), 220})
        a = found[101]
        self.assertEqual((a["keep"], a["suggest"], a["library"]), (1, [2, 3], "Movies"))
        self.assertEqual((a["versions"][0]["hdr"], a["versions"][0]["resolution"]), ("HDR10", "4K"))
        self.assertEqual(a["versions"][0]["audio_langs"], ["English", "French"])
        e = found[203]
        self.assertEqual((e["type"], e["show"], e["episode"], e["title"]), ("episode", "Signal House", "S01E03", "Chapter 3"))
        notes = {k: [n["code"] for n in found[k]["notes"]] for k in (102, 103, 104, 220)}
        self.assertEqual(notes, {102: ["runtime"], 103: ["audio"], 104: ["same_file"], 220: ["multi_episode", "runtime"]})

    def test_few_requests_and_no_token_leak(self):
        self.scan()
        details = [p for m, p in self.fake.requests if p.startswith("/library/metadata/")]
        self.assertLessEqual(len(details), 4, details)
        text = self.c.get("/api/items?kind=duplicates").text + self.c.get("/api/status").text + self.c.get("/api/plex").text
        self.assertNotIn("test-token", text)

    def test_samples(self):
        found = self.scan("samples")
        self.assertEqual({k: i["suggest"] for k, i in found.items()}, {105: [11], 106: []})

    def test_exact_page_multiple(self):
        config.PAGE_SIZE = 9                              # exactly the number of TV duplicates
        self.assertEqual(len(self.scan()), 14)

    def test_one_bad_item_is_skipped(self):
        self.fake.bad_keys = {102}
        found = self.scan()
        self.assertNotIn(102, found)
        self.assertIn(101, found)
        self.assertIn("Paper Lanterns", self.c.get("/api/items?kind=duplicates").json["problems"][0])

    def test_libraries(self):
        self.assertEqual(self.post("/api/settings", {"libraries": ["movies", "Nope"]}).status_code, 200)
        self.assertEqual(set(self.scan()), {101, 102, 103, 104, 105})
        self.assertEqual(self.c.get("/api/plex").json["missing"], ["Nope"])

    def test_plex_problems_are_explained(self):
        config.PLEX_TOKEN = "wrong"
        self.assertIn("token", self.c.get("/api/plex").json["error"])
        self.post("/api/scan", {"kind": "duplicates"})
        self.assertIn("token", helpers.wait(main.jobs)["error"])
        config.PLEX_URL = "http://127.0.0.1:1"
        main.plex._server = None
        self.assertIn("Can't reach", self.c.get("/api/plex").json["error"])
        config.PLEX_URL = ""
        self.assertIn("PLEX_BASE_URL", self.c.get("/api/plex").json["error"])

    def test_settings_apply_without_a_new_scan(self):
        self.scan()
        self.post("/api/settings", {"keep_order": ["smallest"]})
        found = {i["key"]: i for i in self.c.get("/api/items?kind=duplicates").json["items"]}
        self.assertEqual(found[101]["keep"], 3)


class Delete(Case):
    def test_delete_and_log(self):
        self.scan()
        state = self.remove((101, [2, 3]), (201, [103]))
        self.assertEqual((state["deleted"], state["errors"]), (3, []))
        self.assertEqual(self.fake.deleted, [(101, 2), (101, 3), (201, 103)])
        self.assertEqual(self.c.get("/api/status").json["saved"]["Movies"], 15 * GB)
        log = self.c.get("/api/history").json["items"]
        self.assertEqual((len(log), log[0]["title"], log[0]["result"]), (3, "Signal House S01E01 Chapter 1", "deleted"))
        left = {i["key"] for i in self.c.get("/api/items?kind=duplicates").json["items"]}
        self.assertFalse({101, 201} & left)

    def test_never_every_copy(self):
        state = self.remove((101, [1, 2, 3]))
        self.assertEqual((self.fake.deleted, state["deleted"], len(state["errors"])), ([], 0, 3))
        # the same item split over two rows must not slip past the check
        self.remove((102, [4]), (102, [5]))
        self.assertEqual(self.fake.deleted, [])

    def test_decided_on_fresh_data(self):
        self.scan()
        self.fake.items[101]["versions"][0]["exists"] = False
        self.fake.items[102]["versions"].pop()
        state = self.remove((101, [2, 3]), (102, [4]), (999, [1]))
        self.assertEqual((self.fake.deleted, len(state["errors"])), ([], 4))

    def test_one_failure_does_not_stop_the_rest(self):
        self.fake.fail_delete = {2}
        state = self.remove((101, [2, 3]), (201, [103]))
        self.assertEqual(self.fake.deleted, [(101, 3), (201, 103)])
        self.assertEqual((state["deleted"], len(state["errors"])), (2, 1))

    def test_plex_setting_off(self):
        self.fake.allow_delete = False
        self.assertFalse(self.c.get("/api/plex?fresh").json["delete_allowed"])
        self.assertIn("Allow media deletion", self.remove((101, [2]))["errors"][0])
        self.assertEqual(main.store.saved, {})

    def test_unconfirmed_delete_is_not_reported_as_done(self):
        self.fake.ghost_delete = True
        state = self.remove((101, [2]))
        self.assertEqual(state["deleted"], 0)
        self.assertIn("still lists", state["errors"][0])

    def test_dry_run(self):
        config.DRY_RUN = True
        self.assertEqual(self.remove((101, [2]))["deleted"], 1)
        self.assertEqual((self.fake.deleted, main.store.saved), ([], {}))
        self.assertEqual(self.c.get("/api/history").json["items"][0]["result"], "dry run")

    def test_ignored_and_skipped(self):
        self.post("/api/ignore", {"key": 101, "ignored": True})
        self.post("/api/settings", {"skip_folders": ["/media/tv"]})
        state = self.remove((101, [2]), (201, [103]))
        self.assertEqual((self.fake.deleted, len(state["errors"])), ([], 2))

    def test_library_not_chosen(self):
        self.post("/api/settings", {"libraries": ["TV Shows"]})
        self.remove((101, [2]))
        self.assertEqual(self.fake.deleted, [])

    def test_samples(self):
        self.remove((105, [11]), kind="samples")
        self.remove((106, [12]), kind="samples")          # the only copy: allowed when chosen by hand
        self.remove((105, [10]), kind="samples")          # a full film is not a sample
        self.assertEqual(self.fake.deleted, [(105, 11), (106, 12)])

    def test_bad_requests(self):
        for data in ({}, {"kind": "duplicates", "items": []}, {"kind": "x", "items": [{"key": 1, "ids": [1]}]},
                     {"kind": "duplicates", "items": [{"key": "1", "ids": [1]}]},
                     {"kind": "duplicates", "items": [{"key": 1, "ids": [True]}]}, {"kind": "duplicates", "items": [5]}):
            self.assertEqual(self.post("/api/delete", data).status_code, 400, data)


class Web(Case):
    def test_other_sites_are_refused(self):
        self.assertEqual(self.post("/api/delete", {}, headers={"Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(self.post("/api/stop", {}, headers={**HEAD, "Sec-Fetch-Site": "cross-site"}).status_code, 403)
        r = self.c.options("/api/delete", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
        self.assertNotIn("Access-Control-Allow-Origin", r.headers)

    def test_host_names_without_a_password(self):
        for host, code in (("192.168.1.5:5000", 200), ("tower:80", 200), ("tower.local", 200), ("[::1]:80", 200),
                           ("evil.example", 403), ("evil.example:5000", 403)):
            self.assertEqual(self.c.get("/api/status", headers={"Host": host}).status_code, code, host)
        main.ALLOWED_HOSTS.add("clean.example")
        self.addCleanup(main.ALLOWED_HOSTS.clear)
        self.assertEqual(self.c.get("/api/status", headers={"Host": "clean.example"}).status_code, 200)

    def test_sign_in(self):
        main.AUTH_ON, main.UI_PASS = True, "correct horse"
        self.assertEqual(self.c.get("/api/items?kind=duplicates").status_code, 401)
        self.assertEqual(self.c.get("/").status_code, 302)
        self.assertEqual(self.c.get("/health").status_code, 200)
        self.assertIn("e=bad", self.c.post("/login", data={"username": "admin", "password": "no"}).location)
        self.assertEqual(self.c.post("/login", data={"username": "Admin", "password": "correct horse"}).location, "/")
        self.assertEqual(self.c.get("/api/status").status_code, 200)
        main.UI_PASS = "changed"                          # a new password signs everyone out
        self.assertEqual(self.c.get("/api/status").status_code, 401)

    def test_lockout(self):
        main.AUTH_ON, main.UI_PASS = True, "correct horse"
        for _ in range(8):
            self.c.post("/login", data={"username": "admin", "password": "no"})
        r = self.c.post("/login", data={"username": "admin", "password": "correct horse"})
        self.assertIn("e=locked", r.location)

    def test_pages_and_posters(self):
        for path in ("/", "/static/app.js", "/static/style.css", "/static/web.css", "/static/ui-sdk/web.js"):
            with self.c.get(path) as r:
                self.assertEqual(r.status_code, 200, path)
        self.assertEqual(self.c.get("/api/thumb/101").status_code, 404)  # only after a scan found it
        self.scan()
        r = self.c.get("/api/thumb/101")
        self.assertEqual((r.status_code, r.mimetype), (200, "image/png"))
        self.assertEqual(self.c.get("/server/proxy?url=http://127.0.0.1/").status_code, 404)

    def test_export(self):
        self.fake.items[101]["title"] = "=HYPERLINK(1)"
        self.scan()
        text = self.c.get("/api/export.csv?kind=duplicates").text
        self.assertIn("'=HYPERLINK(1)", text)
        self.assertIn("Signal House,S01E01,Chapter 1", text)

    def test_settings_are_checked(self):
        for bad in ({"keep_order": []}, {"keep_order": ["x"]}, {"keep_order": ["largest", "smallest"]},
                    {"sample_minutes": 0}, {"sample_minutes": "5"}, {"skip_folders": ["/"]}, {"libraries": "Movies"}):
            self.assertEqual(self.post("/api/settings", bad).status_code, 400, bad)
        self.assertEqual(self.c.post("/api/settings", data="[]", headers=HEAD).status_code, 400)

    def test_one_job_at_a_time(self):
        main.jobs.state["running"] = True
        self.assertEqual(self.post("/api/scan", {"kind": "duplicates"}).status_code, 409)


class Files(Case):
    def test_original_database_is_carried_over(self):
        path = os.path.join(helpers.CONFIG, "db.json")
        with open(path, "w") as f:
            json.dump({"_default": {"1": {"Movies": 5 * GB}}, "ignored": {"1": {"key": "/library/metadata/101"}}}, f)
        s = store_mod.Store(helpers.CONFIG)
        self.assertEqual((s.saved, s.ignored), ({"Movies": 5 * GB}, {101}))
        s.set_ignored(102, True)
        self.assertEqual(store_mod.Store(helpers.CONFIG).ignored, {101, 102})
        self.assertTrue(os.path.exists(path))

    def test_damaged_file_is_kept_aside(self):
        with open(os.path.join(helpers.CONFIG, "state.json"), "w") as f:
            f.write("{oops")
        self.assertEqual(store_mod.Store(helpers.CONFIG).saved, {})
        self.assertTrue([f for f in os.listdir(helpers.CONFIG) if f.startswith("state.json.damaged-")])


class Large(Case):
    @staticmethod
    def items():
        return [movie(n, f"Film {n}", 2000, version(2 * n, f"/m/{n}a.mkv", GB), version(2 * n + 1, f"/m/{n}b.mkv", 2 * GB))
                for n in range(1, 2001)] + [episode(9000, "S", 1, 1, "E", version(9001, "/t/a.mkv", GB))]

    def test_large_library(self):
        config.PAGE_SIZE = 50
        start = time.time()
        self.assertEqual(len(self.scan()), 2000)
        self.assertLess(time.time() - start, 15)


if __name__ == "__main__":
    unittest.main()
