"""Products, names, price drops, ad files, sales, and a whole sale from start to finish."""
import os
import unittest

from helpers import ToolCase

from mocher_lib.base import BadInput
from mocher_lib.names import pick, same_person


class Names(unittest.TestCase):
    def pick(self, query, *names):
        return pick(query, [{"name": name} for name in names])["name"]

    def test_loose_matches(self):
        for query, name in (("המיטה", "מיטה"), ("מיטת נוער", "מיטה נוער"), ("אוכל שולחן", "שולחן אוכל"),
                            ("השולחן של האוכל", "שולחן אוכל"), ("ספה", "ספה אפורה גדולה"),
                            ("הספה האפורה הגדולה מהסלון", "ספה אפורה גדולה"),
                            ("מסך 27", "מסך 27\""), ("IPHONE 12", "iPhone 12")):
            with self.subTest(query):
                self.assertEqual(self.pick(query, name, "אופניים"), name)

    def test_the_closest_wins(self):
        self.assertEqual(self.pick("שולחן", "שולחן", "שולחן אוכל"), "שולחן")
        self.assertEqual(self.pick("שולחן אוכל לבן", "שולחן", "שולחן אוכל"), "שולחן אוכל")

    def test_ambiguous_or_unknown(self):
        with self.assertRaises(BadInput) as caught:
            self.pick("שולחן", "שולחן אוכל", "שולחן כתיבה", "ספה")
        self.assertEqual(caught.exception.details["options"], ["שולחן אוכל", "שולחן כתיבה"])
        for query in ("מקרר", "iPhone 13", "שולחן עגול"):
            with self.assertRaises(BadInput):
                self.pick(query, "iPhone 12", "שולחן אוכל")

    def test_buyers_are_not_merged(self):
        self.assertTrue(same_person("דנה  כהן", "דנה כהן"))
        self.assertFalse(same_person("דנה", "דנה כהן"))


class Saving(ToolCase):
    def test_partial_update_keeps_everything_else(self):
        self.text("product", "save", "ספה אפורה", "--price", "600", "--floor", "500",
                  "--sites", "פייסבוק,יד2")
        self.text("product", "save", "ספה אפורה", "--state", "פורסם", "--posted", "2026-12-20")
        show = self.json("product", "show", "ספה אפורה")
        self.assertEqual((show["price"], show["floor"], show["state"], show["posted"],
                          show["sites"]), (600, 500, "פורסם", "2026-12-20", ["פייסבוק", "יד2"]))
        self.text("product", "save", "הספה", "--sites", "אגורה")
        show = self.json("product", "show", "ספה אפורה")
        self.assertEqual((show["price"], show["floor"], show["sites"]), (600, 500, ["אגורה"]))
        self.assertEqual(len(self.json("product", "list")["products"]), 1)

    def test_a_new_price_with_a_partial_name_is_a_new_product(self):
        self.product("שולחן אוכל", 600, 500)
        self.assertTrue(self.json("product", "save", "שולחן", "--price", "200")["created"])
        self.assertEqual(self.json("product", "show", "שולחן אוכל")["price"], 600)

    def test_floor_defaults_to_price(self):
        self.product(price=600, floor=None)
        self.assertEqual(self.json("product", "show", "ספה")["floor"], 600)

    def test_refused_values(self):
        for flags in (("--price", "500", "--floor", "600"), ("--floor", "100"), ("--price", "0"),
                      ("--price", "חמש"), ("--price", "-5"), ("--price", "5", "--state", "אבד"),
                      ("--posted", "28.12.2026"), ("--posted", "2027-01-01"), ("--price",)):
            with self.subTest(flags):
                self.text("product", "save", "ספה", *flags, code=2)
        self.text("product", "save", " ", "--price", "5", code=2)
        self.assertEqual(self.json("product", "list")["products"], [])
        self.product()
        self.text("product", "save", "ספה אפורה", "--price", "450", code=2)
        self.assertEqual(self.json("product", "show", "ספה")["price"], 600)

    def test_ambiguous_name(self):
        self.product("שולחן אוכל")
        self.product("שולחן כתיבה")
        answer = self.json("product", "show", "שולחן", code=2)
        self.assertEqual(answer["options"], ["שולחן אוכל", "שולחן כתיבה"])


class Drops(ToolCase):
    def ad(self, name, text):
        path = self.home / "ads" / (name + ".md")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def test_every_seven_days_until_the_floor(self):
        self.product("שולחן כתיבה", 600, 500)
        path = self.ad("שולחן כתיבה", "# שולחן\n\nמחיר: 600 ₪\nגובה 75, רוחב 120\n")
        self.at("2027-01-03 10:00")
        self.assertEqual(self.json("drops")["due"], [])
        self.json("drops", "--apply", "שולחן כתיבה", code=1)
        for day, price in (("2027-01-04", 550), ("2027-01-11", 500)):
            self.at(day + " 10:00")
            self.assertEqual(self.json("drops")["due"][0]["new_price"], price)
            self.assertEqual(self.json("drops", "--apply", "שולחן כתיבה")["new_price"], price)
            self.assertEqual(self.json("drops")["due"], [])
        self.at("2027-01-18 10:00")
        self.assertIsNone(self.json("drops")["due"][0]["new_price"])
        self.assertIn("תמונות חדשות", self.text("drops", "--apply", "שולחן כתיבה", code=1))
        self.assertEqual(path.read_text(encoding="utf-8"),
                         "# שולחן\n\nמחיר: 500 ₪\nגובה 75, רוחב 120\n")

    def test_ad_line_formats(self):
        self.product("ארון", 2600, 1000)
        path = self.ad("ארון", "כותרת\r\n**מחיר:** 2,600 ₪ (גמיש)\r\nסוף")
        self.at("2027-01-04 10:00")
        self.assertEqual(self.json("drops", "--apply", "ארון")["ad"], str(path))
        self.assertEqual(path.read_bytes().decode("utf-8"),
                         "כותרת\r\n**מחיר:** 2,350 ₪ (גמיש)\r\nסוף")

    def test_no_drop_while_agreed_or_without_an_ad(self):
        self.full_setup()
        self.product()
        self.at("2027-01-04 10:00")
        self.json("book", "ספה", "דנה", "--when", "2027-01-05 18:00", "--price", "550")
        self.assertEqual(self.json("drops")["due"], [])
        self.json("unbook", "ספה")
        self.assertIsNone(self.json("drops", "--apply", "ספה")["ad"])

    def test_names_cannot_escape_the_ads_folder(self):
        outside = self.home / "outside.md"
        self.home.mkdir(parents=True)
        outside.write_text("מחיר: 600 ₪", encoding="utf-8")
        for name in ("../outside", "/../outside", "..\\outside", "a/../../outside", "..", "."):
            self.at("2026-12-28 10:00")
            code = 2 if not name.strip("./\\") else 0
            saved = self.json("product", "save", name, "--price", "600", "--floor", "300",
                              "--state", "פורסם", code=code)
            if code:
                continue
            self.assertNotIn("/", saved["name"])
            self.at("2027-01-04 10:00")
            self.json("drops", "--apply", saved["name"])
        self.assertEqual(outside.read_text(encoding="utf-8"), "מחיר: 600 ₪")


class WholeSale(ToolCase):
    def test_from_first_message_to_income(self):
        self.full_setup()
        self.text("product", "save", "ספה תלת מושבית", "--price", "600", "--floor", "500",
                  "--state", "טיוטה")
        self.text("product", "save", "ספה תלת מושבית", "--state", "פורסם", "--posted",
                  "2026-12-28", "--sites", "פייסבוק")
        self.send(self.talk("ספה", "דנה כהן", "זמינות", text="עדיין רלוונטי?"))
        self.assertEqual(self.offer("ספה", "דנה כהן", 350)["price"], 575)
        self.assertEqual(self.offer("ספה", "יוסי", 480)["price"], 575)
        self.assertEqual(self.offer("ספה", "דנה כהן", 520)["price"], 550)
        agreed = self.talk("ספה", "דנה כהן", "הסכמה")
        self.assertEqual((agreed["action"], agreed["price"]), ("לקבל", 550))
        self.send(agreed)
        self.assertEqual(self.json("product", "show", "ספה")["state"], "שמור")
        backup = self.talk("ספה", "יוסי", "הצעה", offer=560)
        self.assertEqual(backup["action"], "גיבוי")
        self.send(backup)
        self.send(self.talk("ספה", "דנה כהן", "איסוף", when="2026-12-29 19:00"))
        self.json("book", "ספה", "דנה כהן", "--when", "2026-12-29 19:00", "--price", "550")
        self.at("2026-12-29 20:00")
        sale = self.json("sold", "ספה", "--price", "550", "--cost", "100")
        self.assertEqual((sale["buyer"], sale["profit"]), ("דנה כהן", 450))
        self.assertEqual(self.talk("ספה", "יוסי", "זמינות")["action"], "נמכר")
        self.json("sold", "ספה", "--price", "550", code=1)
        self.json("book", "ספה", "יוסי", "--when", "2026-12-30 19:00", "--price", "560", code=1)
        december = self.json("income", "--month", "2026-12")
        self.assertEqual((december["count"], december["revenue"], december["cost"],
                          december["profit"]), (1, 550, 100, 450))
        self.assertEqual(self.json("income", "--month", "2027-01")["count"], 0)
        self.text("income", "--month", "דצמבר", code=2)

    def test_booking_under_the_minimum_is_refused(self):
        self.full_setup()
        self.product()
        self.json("book", "ספה", "דנה", "--when", "2026-12-29 19:00", "--price", "499", code=1)


class AdFile(ToolCase):
    def test_save_and_show_say_where_the_ad_goes(self):
        for command in (("save", "מיטה זוגית", "--price", "600"), ("show", "מיטה זוגית")):
            data = self.json("product", *command)
            self.assertTrue(data["ad_file"].endswith("ads/מיטה זוגית.md"), data["ad_file"])
            self.assertTrue(os.path.isdir(os.path.dirname(data["ad_file"])))


if __name__ == "__main__":
    unittest.main()
