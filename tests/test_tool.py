"""Settings, money helpers, photos, the store file, and the program run as a real process."""
import json
import os
import subprocess
import sys
import threading
import unittest

from helpers import LONG_DASHES, TOOL, ToolCase


class Settings(ToolCase):
    def test_missing_then_saved(self):
        first = self.json("setup")
        self.assertEqual(first["settings"]["שליחה"], "ידנית")
        self.assertIn("שעות", first["missing"])
        self.assertFalse((self.home / "store.json").exists())
        self.full_setup("אזור=רמת גן", "שליחה=אוטומטית")
        second = self.json("setup")
        self.assertEqual(second["missing"], [])
        self.assertEqual(second["settings"]["תשלום"], "ביט, מזומן")

    def test_bad_values_save_nothing(self):
        for pair in ("צבע=כחול", "שעות=מתי שבא", "תשלום=ביט, אשראי", "תשלום=,", "משלוח=אולי",
                     "שליחה=מהר", "מקום=", "משלוח", "מקום=רחוב הרצל 5", "מקום=050-1234567",
                     "מקום=[למלא]", "=כן"):
            with self.subTest(pair):
                self.text("setup", "שבת=כן", pair, code=2)
        self.assertIn("שבת", self.json("setup")["missing"])


class Money(ToolCase):
    def test_price_range(self):
        few = self.json("price-range", "500", "600")
        self.assertIsNone(few["price"])
        self.assertIn("מעט מדי", self.text("price-range", "500", "600"))
        result = self.json("price-range", "500", "650", "600", "700", "50", "9000")
        self.assertEqual(sorted(result["dropped"]), [50, 9000])
        self.assertEqual((result["price"], result["floor"]), (625, 525))
        self.assertIn("מבוקשים", result["note"])

    def test_price_range_edges_of_the_band_are_kept(self):
        self.assertEqual(self.json("price-range", "200", "500", "1250")["dropped"], [])
        self.assertEqual(self.json("price-range", "199", "500", "1251")["dropped"], [199, 1251])

    def test_never_above_seventy_percent_of_new(self):
        for new in (500, 700, 810, 1000, 3000):
            price = self.json("price-range", "500", "650", "600", "--new", str(new))["price"]
            self.assertLessEqual(price * 10, new * 7)
        self.assertEqual(price, 600)

    def test_lot(self):
        def lot(*parts):
            return self.json("lot", "חבילה", "--parts", *parts)["price"]
        self.assertEqual(lot("א=100", "ב=100"), 180)
        self.assertEqual(lot(*["א=100"] * 4), 350)
        self.assertEqual(lot(*["א=100"] * 8), 650)
        self.assertEqual(lot("א=80/60", "ב=50"), 120)
        self.assertEqual(lot("א=100/95", "ב=100/98"), 200)
        self.assertGreaterEqual(lot("א=100/96", "ב=60/50"), 146)

    def test_lot_flags_and_saving(self):
        self.json("lot", "חבילת מטבח", "--parts", "סיר=80/60", "--parts", "מחבת=50/40", "--save")
        show = self.json("product", "show", "חבילת מטבח")
        self.assertEqual((show["price"], show["floor"]), (120, 100))
        self.json("lot", "חבילת ספרים", "--save", "--parts", "א=80/60", "ב=50")
        self.assertEqual(self.json("product", "show", "חבילת ספרים")["floor"], 120)
        for parts in (("א=80",), ("א=80", "ב"), ("א=80", "=50"), ("א=80", "ב=50/60"),
                      ("א=80", "ב=50/")):
            self.text("lot", "חבילה", "--parts", *parts, code=2)

    def test_resale(self):
        good = self.json("resale", "--buy", "200", "--asks", "450", "500", "520", "--extra", "80")
        self.assertEqual((good["value"], good["profit"], good["worth_it"]), (425, 145, True))
        for buy in (good["max_buy"], good["max_buy"] + 1):
            again = self.json("resale", "--asks", "450", "500", "520", "--extra", "80",
                              "--buy", str(buy))
            self.assertEqual(again["worth_it"], buy == good["max_buy"])
        self.assertIsNone(self.json("resale", "--buy", "10", "--asks", "50")["max_buy"])
        self.assertIn("הערכה", good["note"])

    def test_sort_home(self):
        path = self.home.parent / "home.txt"
        path.write_text(
            "שם;נמוך;גבוה;גודל;הערה\nמנורה;70;90;קטן;\nספר;10;20;קטן;ישן\nארון;100;138;גדול;\n"
            "ספה;100;140;גדול;\nכיסא בטיחות;200;300;בינוני;לבדוק תוקף\nכורסה;;;גדול;הערה\n"
            "שידה;הרבה;;גדול\n\nסתם\n", encoding="utf-8")
        groups = self.json("sort-home", str(path))["groups"]
        self.assertEqual({group: [item["name"] for item in items]
                          for group, items in groups.items()},
                         {"למכור לבד": ["ספה", "מנורה"], "לחבילה": ["ספר"],
                          "למסירה באגורה": ["ארון"],
                          "לבדוק": ["כיסא בטיחות", "כורסה", "שידה", "סתם"]})
        self.text("sort-home", str(path) + "x", code=2)
        self.text("sort-home", str(self.home.parent), code=2)


class Photos(ToolCase):
    def test_prompt(self):
        for scene in ("רצפה", "שולחן", "אפור", "לבן"):
            prompt = self.text("photo-text", "--scene", scene)
            self.assertTrue(prompt.isascii())
            self.assertIn("scratch", prompt)
        self.text("photo-text", "--scene", "ים", code=2)

    def test_compare_page(self):
        before, after = (self.home.parent / name for name in ("a \"1\".jpg", "b.png"))
        before.write_bytes(b"x")
        after.write_bytes(b"y")
        path = self.json("photo-compare", "<script>ספה", str(before), str(after))["page"]
        with open(path, encoding="utf-8") as stream:
            page = stream.read()
        self.assertNotIn("<script>", page)
        self.assertIn("a%20%221%22.jpg", page)
        self.assertIn("b.png", page)
        self.text("photo-compare", "ספה", str(before), "/no/such.jpg", code=2)
        self.text("photo-compare", "ספה", str(before), str(TOOL), code=2)


class StoreFile(ToolCase):
    def test_corrupted_store_is_reported_and_left_alone(self):
        self.product()
        path = self.home / "store.json"
        good = path.read_text(encoding="utf-8")
        for broken in (good[:len(good) // 2], "", "[]", "{}", "\x00\xff", "[" * 100_000,
                       good.replace('"price": 600', '"price": "x"'),
                       good.replace('"products"', '"things"')):
            path.write_text(broken, encoding="utf-8")
            for command in (("product", "list"), ("talks",), ("setup", "שבת=כן"),
                            ("sold", "ספה", "--price", "5")):
                self.assertIn("פגום", self.text(*command, code=2))
            self.assertEqual(path.read_text(encoding="utf-8"), broken)

    def test_previous_version_is_kept_and_nothing_is_left_behind(self):
        self.product()
        self.text("product", "save", "ספה אפורה", "--price", "700")
        backup = json.loads((self.home / "store.backup.json").read_text(encoding="utf-8"))
        self.assertEqual(backup["products"][0]["price"], 600)
        self.assertEqual(sorted(p.name for p in self.home.iterdir()),
                         ["ads", "store.backup.json", "store.json", "store.lock"])

    def test_failed_write_keeps_the_old_file(self):
        from unittest import mock
        self.product()
        before = (self.home / "store.json").read_bytes()
        with mock.patch("mocher_lib.storage.os.replace", side_effect=OSError("disk")):
            self.text("product", "save", "ספה אפורה", "--price", "700", code=2)
        self.assertEqual((self.home / "store.json").read_bytes(), before)
        self.assertFalse([p for p in self.home.iterdir() if p.name.startswith(".tmp")])


class RealProcess(ToolCase):
    """The program as the skills run it: python3 -I <path>/mocher.py, from any folder."""

    def run_tool(self, *arguments, stdin=b""):
        environment = dict(os.environ, LC_ALL="C")
        return subprocess.run([sys.executable, "-I", str(TOOL)] + list(arguments), input=stdin,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=environment,
                              cwd=str(self.home.parent), timeout=30)

    def test_a_reply_goes_through_stdin(self):
        self.assertEqual(self.run_tool("product", "save", "ספה", "--price", "600").returncode, 0)
        answer = json.loads(self.run_tool("talk", "ספה", "דנה", "--kind", "מחיר", "--text",
                                          "--json", "--json").stdout.decode("utf-8"))
        good = self.run_tool("talk-check", answer["id"], stdin="המחיר 600 ₪\n".encode("utf-8"))
        self.assertEqual((good.returncode, good.stdout.decode("utf-8")), (0, "תקין\n"))
        bad = self.run_tool("talk-check", answer["id"], stdin="רק 100 ₪".encode("utf-8"))
        self.assertEqual(bad.returncode, 1)
        self.assertEqual(self.run_tool("talk-check", answer["id"], stdin=b"\xff\xfe").returncode, 1)

    def test_errors_are_hebrew_without_a_traceback(self):
        for arguments in (["nonsense"], ["talk"], ["product"], ["free", "--days"], ["--bad"],
                          ["setup", "בלה"], ["price-range"], ["income", "--month", "x", "--json"]):
            result = self.run_tool(*arguments)
            output = (result.stdout + result.stderr).decode("utf-8")
            self.assertEqual(result.returncode, 2, arguments)
            self.assertRegex(output, "[א-ת]")
            self.assertNotIn("Traceback", output)
            self.assertNotIn("usage", output)
        self.assertIn("error", json.loads(result.stdout.decode("utf-8")))

    def test_bad_clock_and_bad_folder(self):
        self.at("אתמול")
        self.assertEqual(self.run_tool("drops").returncode, 2)
        self.at("2026-12-28 10:00")
        blocked = self.home.parent / "file"
        blocked.write_text("x")
        os.environ["MOCHER_HOME"] = str(blocked)
        result = self.run_tool("setup", "שבת=כן")
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(b"Traceback", result.stderr)

    def test_help(self):
        for arguments in ([], ["--help"], ["talk", "--help"]):
            result = self.run_tool(*arguments)
            self.assertEqual(result.returncode, 0)
            self.assertIn("talk-check", result.stdout.decode("utf-8"))

    def test_parallel_writers_do_not_lose_each_other(self):
        threads = [threading.Thread(target=self.run_tool,
                                    args=("product", "save", "פריט {}".format(n), "--price", "50"))
                   for n in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(self.json("product", "list")["products"]), 8)


class Interface(ToolCase):
    def test_json_at_the_end_of_every_command(self):
        self.full_setup()
        self.product()
        photo = self.home.parent / "a.jpg"
        photo.write_bytes(b"x")
        items = self.home.parent / "home.txt"
        items.write_text("ספר;5;10;קטן;", encoding="utf-8")
        answer = self.talk("ספה", "דנה", "מחיר")
        self.json("talk-check", answer["id"], stdin=answer["draft"])
        for arguments in (["setup"], ["product", "list"], ["product", "show", "ספה"],
                          ["talk-sent", answer["id"]], ["talks"], ["free"],
                          ["price-range", "5", "6", "7"], ["post-time"], ["drops"], ["income"],
                          ["lot", "חבילה", "--parts", "א=80/60", "ב=50"],
                          ["resale", "--buy", "5", "--asks", "50", "60"],
                          ["sort-home", str(items)], ["photo-text"],
                          ["photo-compare", "ספה", str(photo), str(photo)],
                          ["book", "ספה", "דנה", "--when", "2026-12-29 18:00", "--price", "550"],
                          ["unbook", "ספה"], ["sold", "ספה", "--price", "5"]):
            with self.subTest(arguments):
                self.assertIsInstance(self.json(*arguments), dict)

    def test_source_has_no_long_dashes_and_no_network(self):
        for path in list(TOOL.parent.glob("mocher_lib/*.py")) + [TOOL]:
            source = path.read_text(encoding="utf-8")
            self.assertFalse(set(source) & set(LONG_DASHES), path.name)
            for module in ("urllib", "socket", "http.client", "requests"):
                self.assertNotIn("import " + module, source)


if __name__ == "__main__":
    unittest.main()
