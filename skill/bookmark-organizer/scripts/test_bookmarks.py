"""Run: python3 -m unittest scripts/test_bookmarks.py (from the skill folder)."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bookmarks as bm  # noqa: E402

EXPORT = """<!DOCTYPE NETSCAPE-Bookmark-file-1>
<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">
<TITLE>Bookmarks</TITLE>
<H1>Bookmarks</H1>
<DL><p>
    <DT><H3 ADD_DATE="1" PERSONAL_TOOLBAR_FOLDER="true">Bookmarks Bar</H3>
    <DL><p>
        <DT><A HREF="https://www.amazon.com/Some-Thing/dp/B000000001/ref=sr_1_1?tag=x-20" ADD_DATE="5">Bar copy</A>
        <DT><H3 ADD_DATE="1">Quick</H3>
        <DL><p>
            <DT><A HREF="https://bank.example/login" ADD_DATE="5">Bank</A>
        </DL><p>
    </DL><p>
    <DT><H3 ADD_DATE="1">Tech</H3>
    <DL><p>
        <DT><A HREF="https://www.amazon.com/dp/B000000001?th=1" ADD_DATE="9" ICON="data:image/png;base64,AAAA">Amazon.com: Widget &amp; Co</A>
        <DT><A HREF="http://example.com/page/?utm_source=a&amp;b=2&amp;a=1#top" ADD_DATE="3">Page</A>
        <DT><A HREF="https://shop.example/p?variant=1&country=US&currency=USD&utm_medium=x" ADD_DATE="3">Currency quirk</A>
        <DT><A HREF="https://example.com/Chair" ADD_DATE="3">Camp chair</A>
    </DL><p>
    <DT><H3 ADD_DATE="1">Misc</H3>
    <DL><p>
        <DT><A HREF="https://example.com/page?a=1&amp;b=2" ADD_DATE="2">Page again</A>
        <DT><A HREF="https://youtu.be/abcdefghijk?si=zzz" ADD_DATE="2">Video</A>
        <DT><A HREF="https://example.com/chair" ADD_DATE="2">Lowercase chair</A>
    </DL><p>
    <DT><H3 ADD_DATE="1">Home</H3>
    <DL><p>
        <DT><A HREF="https://www.youtube.com/watch?v=abcdefghijk&amp;t=10s" ADD_DATE="1">Video dup</A>
    </DL><p>
</DL><p>
"""


class KeyTests(unittest.TestCase):
    def test_site_keys(self):
        self.assertEqual(bm.url_key("https://www.amazon.com/X/dp/B000000001/ref=a?tag=b"), "amazon.com:B000000001")
        self.assertEqual(bm.url_key("https://smile.amazon.com/gp/product/B000000001"), "amazon.com:B000000001")
        self.assertNotEqual(bm.url_key("https://www.amazon.ca/dp/B000000001"), bm.url_key("https://www.amazon.com/dp/B000000001"))
        self.assertEqual(bm.url_key("https://youtu.be/abcdefghijk?si=1"), bm.url_key("https://www.youtube.com/watch?v=abcdefghijk&t=5"))
        self.assertEqual(bm.url_key("https://www.youtube.com/shorts/abcdefghijk"), "yt:abcdefghijk")
        self.assertEqual(bm.url_key("https://GitHub.com/Foo/Bar"), "gh:foo/bar")
        self.assertNotEqual(bm.url_key("https://github.com/foo/bar/issues/1"), "gh:foo/bar")
        self.assertEqual(bm.url_key("https://www.google.com/search?q=Best+Watch&oq=x&sourceid=chrome"), "gsearch:best watch")

    def test_safe_normalisation(self):
        a = bm.url_key("http://www.example.com/page/?utm_source=a&b=2&a=1#top")
        b = bm.url_key("https://example.com/page?a=1&b=2")
        self.assertEqual(a, b)
        self.assertNotEqual(bm.url_key("https://example.com/p?id=1"), bm.url_key("https://example.com/p?id=2"))
        self.assertNotEqual(bm.url_key("https://example.com/p?ref=1"), bm.url_key("https://example.com/p"))  # ref is not global noise
        self.assertNotEqual(bm.url_key("https://app.example/#/a"), bm.url_key("https://app.example/#/b"))  # SPA routes kept

    def test_case_is_review_only(self):
        self.assertNotEqual(bm.url_key("https://example.com/Chair"), bm.url_key("https://example.com/chair"))
        self.assertEqual(bm.url_key("https://example.com/Chair", loose=True), bm.url_key("https://m.example.com/chair/index.html", loose=True))

    def test_non_web_untouched(self):
        self.assertEqual(bm.url_key("chrome://bookmarks/#1"), "chrome://bookmarks/#1")
        self.assertEqual(bm.clean_url("file:///a/b.pdf?utm_source=x"), "file:///a/b.pdf?utm_source=x")

    def test_clean_url(self):
        self.assertEqual(bm.clean_url("https://www.amazon.com/X/dp/B000000001/ref=sr?tag=a&th=1"), "https://www.amazon.com/dp/B000000001")
        self.assertEqual(bm.clean_url("https://e.com/p?id=7&utm_source=x&fbclid=y"), "https://e.com/p?id=7")
        self.assertEqual(bm.clean_url("https://e.com/p?id=7"), "https://e.com/p?id=7")

    def test_status_classification(self):
        self.assertEqual(bm.classify_status(404), "dead")
        self.assertEqual(bm.classify_status(403), "blocked-or-busy")
        self.assertEqual(bm.classify_status(503), "blocked-or-busy")
        self.assertEqual(bm.classify_status(200), "ok")
        self.assertEqual(bm.classify_status(0, "timed out"), "unknown")
        self.assertEqual(bm.classify_status(0, "[Errno -2] Name or service not known"), "dead-domain")


class AttrUnescapeTests(unittest.TestCase):
    def test_query_parameters_that_start_like_entities_stay_intact(self):
        for raw in ["a?x=1&currency=USD", "a?x=1&copy=2", "a?x=1&amp=3", "a?x=1&notit=4", "a?x=1&para9"]:
            self.assertEqual(bm._unescape_attr(raw), raw)

    def test_real_references_are_decoded(self):
        self.assertEqual(bm._unescape_attr("a?x=1&amp;y=2"), "a?x=1&y=2")
        self.assertEqual(bm._unescape_attr("a?q=&#38;&#x26;"), "a?q=&&")
        self.assertEqual(bm._unescape_attr("Fish &amp chips"), "Fish & chips")
        self.assertEqual(bm._unescape_attr("&copy 2026"), "\u00a9 2026")


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.src = os.path.join(self.d, "in.html")
        with open(self.src, "w", encoding="utf-8") as fh:
            fh.write(EXPORT)
        self.out = os.path.join(self.d, "out.html")
        self.cache = os.path.join(self.d, "cache.json")
        self.log = os.path.join(self.d, "log.csv")

    def moves(self, rows):
        p = os.path.join(self.d, "moves.json")
        with open(p, "w") as fh:
            json.dump(rows, fh)
        return p

    def build(self, rows, *extra):
        return bm.main(["build", self.src, "--out", self.out, "--moves", self.moves(rows), "--cache", self.cache,
                        "--log", self.log, "--clean-urls", *extra])

    def folder_of(self, title):
        return [it["folder"] for it in bm.parse(self.out)[0] if it["title"] == title]

    def test_parse(self):
        items, folders, bal = bm.parse(self.src)
        self.assertEqual(len(items), 10)
        self.assertEqual(bal, 0)
        self.assertEqual(bm.default_zones(folders), ["Bookmarks Bar"])
        self.assertEqual(items[2]["title"], "Amazon.com: Widget & Co")
        self.assertIn("icon", items[2]["attrs"])
        self.assertIn("&currency=USD", items[4]["url"])  # must not decay to the currency sign

    def test_build_moves_dedupe_and_verify(self):
        rc = self.build([
            {"id": 5, "to": "Home", "why": "furniture"},            # valid move
            {"id": 1, "to": "Tech", "why": "x"},                    # toolbar -> library: rejected
            {"id": 3, "to": "Nowhere", "why": "x"},                 # unknown folder: rejected
            {"id": 7, "to": "NEW: Tech / Videos", "why": "x"},      # new folder with 1 link: rejected
            {"id": 999, "to": "Home"},                              # bad id
        ])
        self.assertEqual(rc, 0)
        self.assertEqual(self.folder_of("Camp chair"), ["Home"])
        self.assertEqual(self.folder_of("Bank"), ["Bookmarks Bar / Quick"])
        # toolbar copy and library copy both survive (different zones)
        self.assertEqual(self.folder_of("Bar copy"), ["Bookmarks Bar"])
        self.assertEqual(self.folder_of("Widget & Co"), ["Tech"])
        # duplicate in Misc set aside, the copy in a real folder kept
        self.assertEqual(self.folder_of("Page again"), [bm.REVIEW_DEFAULT + " / Duplicates (kept elsewhere)"])
        self.assertEqual(self.folder_of("Page"), ["Tech"])
        self.assertEqual(self.folder_of("Video"), [bm.REVIEW_DEFAULT + " / Duplicates (kept elsewhere)"])
        # case-only difference is reported, not merged
        self.assertEqual(self.folder_of("Lowercase chair"), ["Misc"])
        log = open(self.log, encoding="utf-8").read()
        self.assertIn("Possible duplicate (not changed)", log)
        self.assertEqual(log.count("Rejected proposal"), 4)
        out = bm.parse(self.out)[0]
        urls = {it["title"]: it["url"] for it in out}
        self.assertEqual(urls["Widget & Co"], "https://www.amazon.com/dp/B000000001")
        self.assertEqual(urls["Currency quirk"], "https://shop.example/p?variant=1&country=US&currency=USD")
        self.assertTrue(any("icon" in it["attrs"] for it in out))
        self.assertEqual(bm.main(["verify", self.src, self.out]), 0)

    def test_verify_fails_when_a_link_is_lost(self):
        self.build([])
        text = open(self.out, encoding="utf-8").read()
        text = text.replace('<DT><A HREF="https://bank.example/login"', '<DT><A HREF="https://other.example/"')
        with open(self.out, "w", encoding="utf-8") as fh:
            fh.write(text)
        self.assertEqual(bm.main(["verify", self.src, self.out]), 1)

    def test_cache_makes_reruns_incremental_and_pins_stick(self):
        self.build([{"id": 5, "to": "Home"}])
        bdir = os.path.join(self.d, "b")
        bm.main(["batches", self.out, "--out", bdir, "--cache", self.cache])
        self.assertEqual([f for f in os.listdir(bdir) if f.startswith("batch_")], [])  # nothing new to review
        bm.main(["pin", "--cache", self.cache, "--url", "https://example.com/Chair", "--folder", "Tech"])
        self.build([{"id": 5, "to": "Home"}])  # agent disagrees with the user's pin; the pin wins
        self.assertEqual(self.folder_of("Camp chair"), ["Tech"])
        bm.main(["pin", "--cache", self.cache, "--host", "example.com", "--folder", "Home"])
        self.build([])
        self.assertEqual(self.folder_of("Lowercase chair"), ["Home"])  # host pin rehomes catch-all items only
        self.assertEqual(self.folder_of("Currency quirk"), ["Tech"])  # links already in a real folder are not touched by host pins

    def test_lock_and_rename_and_merge(self):
        extra = os.path.join(self.d, "extra.html")
        with open(extra, "w", encoding="utf-8") as fh:
            fh.write('<DL><p><DT><H3>Picks</H3><DL><p>'
                     '<DT><A HREF="https://example.com/Chair?utm_source=z">Chair pick</A>'
                     '<DT><A HREF="https://new.example/x">Brand new</A></DL><p></DL><p>')
        self.build([{"id": 5, "to": "Home"}], "--lock", "Tech", "--rename", "Home=>House", "--merge", extra + "=>House")
        self.assertEqual(self.folder_of("Camp chair"), ["Tech"])           # locked folder ignores moves and merges
        self.assertEqual(self.folder_of("Brand new"), ["House / Picks"])
        self.assertEqual(self.folder_of("Video dup"), ["House"])
        self.assertEqual(bm.main(["verify", self.src, self.out, "--merged", extra]), 0)

    def test_batches_and_profile(self):
        bdir = os.path.join(self.d, "b")
        self.assertEqual(bm.main(["batches", self.src, "--out", bdir, "--scope", "catchall"]), 0)
        text = open(os.path.join(bdir, "batch_01.md"), encoding="utf-8").read()
        self.assertIn("## Misc (3)", text)
        self.assertNotIn("Camp chair", text)
        self.assertIn("[zone: Bookmarks Bar]", open(os.path.join(bdir, "FOLDERS.txt"), encoding="utf-8").read())
        rep = os.path.join(self.d, "p.json")
        self.assertEqual(bm.main(["profile", self.src, "--out", rep]), 0)
        r = json.load(open(rep))
        self.assertEqual(r["duplicate_extra_copies"], 2)
        self.assertEqual(r["possible_duplicate_clusters_review_only"], 1)


if __name__ == "__main__":
    unittest.main()
