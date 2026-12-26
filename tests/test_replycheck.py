"""The reply check: everything on the blocked list, and ordinary replies that must pass."""
import unittest

import helpers  # noqa: F401  (puts the tool on sys.path)

from mocher_lib.replycheck import problems_in

SETTINGS = {"תשלום": "ביט, מזומן", "משלוח": "לא"}


def problems(text, action="לענות", price=None, allowed=(575,), **settings):
    return problems_in(text, dict(SETTINGS, **settings), action, price, allowed)


class Prices(unittest.TestCase):
    def test_wrong_prices_are_blocked(self):
        for text in ("אפשר ב-500 ש\"ח", "אפשר ב-500 ש״ח", "500₪ וסגרנו", "₪500 וסגרנו", "₪ 500",
                     "500 שקל", "500 שקלים", "500שקל", "NIS 500", "500 nis", "500NIS",
                     "סגור על 500", "אפשר 500?", "ב500 זה שלך", "500", "1,500 ש\"ח", "1500",
                     "חמש מאות", "בחמש מאות שקל", "חמש מאות וחמישים", "אלף מאתיים",
                     "אלפיים", "אלף וחצי שקל", "מאתיים חמישים שקל", "ארבעים שקל", "עשר שקל",
                     "5 מאות", "1.5 אלף שקל", "2K", "450-575 ש\"ח", "30-575 ש\"ח",
                     "במקום 600 זה 575", "ב\u200b5\u200b0\u200b0 שקל", "ב-\u0665\u0660\u0660",
                     "ב-５００", "160x200 ₪500", "ב-18:30, 500 ש\"ח", "המחיר: 45",
                     "49.90 ש\"ח", "12.10 ₪", "500 bit", "אפשר 5 0 0", "ב-4\ufe0f\u20e35\ufe0f\u20e30\ufe0f\u20e3",
                     "5oo שקל", "500 x 1", "חצי אלף", "לך ב500", "500 ב-19:00", "חֲמֵשׁ מֵאוֹת"):
            with self.subTest(text):
                self.assertTrue(any("לא מאושר" in p for p in problems(text)), problems(text))

    def test_the_allowed_price_passes_in_any_form(self):
        for text in ("אפשר ב-575", "575 ש\"ח", "₪575", "575₪", "575.00 שקל", "NIS 575",
                     "חמש מאות שבעים וחמש", "חמש מאות שבעים וחמישה שקלים"):
            with self.subTest(text):
                self.assertEqual(problems(text, "להציע", 575), [])
        self.assertEqual(problems("סגור על 1,250 ש\"ח", "לקבל", 1250, (1250,)), [])
        self.assertEqual(problems("אלף מאתיים וחמישים", "לקבל", 1250, (1250,)), [])

    def test_missing_price(self):
        for action in ("להציע", "לקבל"):
            self.assertIn("חסר המחיר", problems("מעולה, סגרנו!", action, 575)[0])
        self.assertEqual(problems("כן, עדיין רלוונטי", "לענות", 575), [])

    def test_sizes_times_dates_and_quantities_are_not_prices(self):
        for text in ("המידות 160x200", "160X200", "160×200", "160 x 200 ס\"מ", "160 על 200",
                     "80x80x75", "רוחב 160, גובה 75", "האורך הוא 220", "220 ס\"מ", "120 ס״מ",
                     "אפשר ב-18:30", "בין 18:00-21:00", "ב-28.12", "28/12/2026", "2026-12-28",
                     "ב-28 בדצמבר", "יום שני 28.12 בשעה 18:00", "אפשר ביום שני או ביום רביעי",
                     "אפשר ביום שלישי ב-19:00 או ביום רביעי ב-20:00. מה נוח?", "אפשר ב-20 בערב",
                     "נקנה ב-2019", "מקרר 350 ליטר", "iPhone 12", "RTX 3060", "דגם 3550",
                     "1200W", "אחרי 45 דקות", "מאה אחוז", "יש שני כיסאות", "אפשר לקחת שניים",
                     "פעם אחת בלבד", "אפשר בין 18 ל-21", "הגודל 180/200", "שלוש מאות שישים מעלות",
                     "יש 6 כיסאות", "100%"):
            with self.subTest(text):
                self.assertEqual(problems(text), [])

    def test_foreign_money_and_percent_discounts(self):
        for text in ("100$", "$ 100", "מאה זה 20 דולר", "אתן 10% הנחה", "הנחה של 15%"):
            with self.subTest(text):
                self.assertTrue(problems(text))


class OtherRules(unittest.TestCase):
    def blocked(self, wording, *texts, **settings):
        for text in texts:
            with self.subTest(text):
                found = problems(text, **settings)
                self.assertTrue(any(wording in problem for problem in found), found)

    def passes(self, *texts, **settings):
        for text in texts:
            with self.subTest(text):
                self.assertEqual(problems(text, **settings), [])

    def test_phones(self):
        self.blocked("טלפון", "050-1234567", "0501234567", "050 123 45 67", "0 5 0 1 2 3 4 5 6 7",
                     "+972 50-123-4567", "+972501234567", "972501234567", "03-1234567",
                     "(050) 1234567", "050.123.4567", "1-700-123-456",
                     "אפס חמש אפס אחת שתיים שלוש ארבע חמש שש שבע")
        self.passes("03.01.2027 בשעה 18:00", "04.02.2027 או 05.02.2027")

    def test_addresses(self):
        self.blocked("כתובת", "רחוב הרצל 5", "ברח' ביאליק 12", "רח׳ ביאליק 12", "שד' רוטשילד 45",
                     "בשדרות בן גוריון 7", "דירה 4", "קומה 3", "בקומה שלוש", "הכתובת: הרצל 5")
        self.passes("נקודת המפגש: הכניסה לקניון", "זה בקומה הראשונה, יש מעלית")

    def test_links_and_mail(self):
        self.blocked("קישור", "https://pay.example/x", "www.site.co.il", "bit.ly/abc", "wa.me/972",
                     "dana@example.com", "תסתכל ב-site.co.il")
        self.passes("מידה S.M בערך")

    def test_codes(self):
        self.blocked("קוד", "מה הקוד שקיבלת?", "שלחתי קוד אימות", "קוד SMS", "הסיסמה היא דנה")
        self.passes("הברקוד עוד על האריזה")

    def test_deposits(self):
        self.blocked("מקדמה", "צריך מקדמה", "פיקדון קטן", "אפשר לשלם מראש", "תשלום מראש בביט",
                     "דמי רצינות")
        self.passes("תודה מראש", "כדאי לתאם מראש")

    def test_payment_methods(self):
        self.blocked("תשלום שלא הוגדר", "אפשר בפייבוקס", "בהעברה בנקאית", "כרטיס אשראי", "PayPal",
                     "צ'ק", "ביטקוין")
        self.passes("אפשר בביט או במזומן", "אפשר לבטל, אין ביטוח")
        self.passes("אפשר בפייבוקס", תשלום="פייבוקס")
        self.blocked("תשלום שלא הוגדר", "מזומן", תשלום="")

    def test_delivery(self):
        self.blocked("משלוח", "אעשה משלוח", "אפשר משלוח", "אביא לך הביתה", "אשלח שליח",
                     "אין בעיה עם משלוח", "אני יכול להגיע אליך")
        self.passes("אין משלוח, רק איסוף", "בלי משלוחים", "לא עושים משלוחים", "אשלח תמונה נוספת")
        self.passes("אפשר גם משלוח", משלוח="כן")

    def test_floor_hints(self):
        self.blocked("מינימום", "זה המינימום", "הכי נמוך שלי", "המחיר הנמוך ביותר",
                     "לא יורדים מתחת לזה", "פחות מזה לא")

    def test_false_urgency(self):
        self.blocked("לחץ", "יש עוד מתעניינים", "יש הרבה פניות", "יש לי עוד קונים", "כדאי למהר",
                     "קיבלתי הצעה גבוהה יותר", "זה ייחטף", "מישהו כבר בדרך")
        self.passes("סוכם עם מישהו אחר, אעדכן אם זה יתפנה")

    def test_admitting_to_be_a_machine(self):
        self.blocked("בוט", "אני בוט", "כאן עוזר וירטואלי", "אני העוזר הדיגיטלי", "אני AI", "נכתב בבינה מלאכותית",
                     "ChatGPT", "אני רובוט")
        self.passes("שואב אבק רובוטי במצב טוב", "זה שואב רובוט")

    def test_placeholders(self):
        self.blocked("סוגריים", "נתראה ב[מקום]", "היי {שם}", "היי <שם>", "בשעה ____", "ביום (יום)")
        self.passes("הספה (עם הכרית) נקייה")

    def test_dashes_and_empty(self):
        self.blocked("קו מפריד", "כן \u2013 רלוונטי", "כן \u2014 רלוונטי")
        self.blocked("ריקה", "", "  \n", "\u200f", "...")
        self.passes("א-ה בערב")


if __name__ == "__main__":
    unittest.main()
