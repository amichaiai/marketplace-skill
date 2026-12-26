"""Hebrew holidays, Shabbat, pickup slots, posting times and calendar files."""
import re
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

from helpers import ToolCase

from mocher_lib import clock, hebcal
from mocher_lib.base import BadInput
from mocher_lib.schedule import parse_hours


class Holidays(unittest.TestCase):
    def test_known_dates(self):
        known = {"2026-09-12": "ראש השנה", "2027-10-02": "ראש השנה", "2028-09-21": "ראש השנה",
                 "2026-09-21": "יום כיפור", "2027-04-22": "פסח", "2028-04-11": "פסח",
                 "2027-06-11": "שבועות", "2027-05-12": "יום העצמאות",
                 "2027-05-11": "יום הזיכרון"}
        for day, name in known.items():
            with self.subTest(day):
                self.assertEqual(hebcal.closed_day(date.fromisoformat(day)), name)

    def test_more_new_years_from_the_printed_calendar(self):
        for year, day in ((5760, "1999-09-11"), (5765, "2004-09-16"), (5780, "2019-09-30"),
                          (5784, "2023-09-16"), (5785, "2024-10-03"), (5786, "2025-09-23")):
            self.assertEqual(hebcal.rosh_hashana(year).isoformat(), day)

    def test_every_year_has_a_legal_length_and_weekday(self):
        for year in range(5700, 5900):
            first, following = hebcal.rosh_hashana(year), hebcal.rosh_hashana(year + 1)
            self.assertIn((following - first).days, (353, 354, 355, 383, 384, 385))
            self.assertNotIn(first.weekday(), (6, 2, 4))  # Sunday, Wednesday, Friday

    def test_independence_day_moves(self):
        real = {5782: "2022-05-05", 5783: "2023-04-26", 5784: "2024-05-14", 5785: "2025-05-01",
                5786: "2026-04-22"}
        for year, day in real.items():
            self.assertEqual(hebcal.independence_day(year).isoformat(), day)

    def test_eves_are_closed_and_chol_hamoed_is_open(self):
        for day in ("2026-09-11", "2026-09-13", "2026-09-20", "2027-04-21", "2027-06-10",
                    "2026-09-25", "2026-10-03", "2027-04-28"):
            self.assertTrue(hebcal.closed_day(date.fromisoformat(day)), day)
        for day in ("2026-09-28", "2026-09-29", "2027-04-25", "2027-04-26", "2026-12-28"):
            self.assertIsNone(hebcal.closed_day(date.fromisoformat(day)), day)


class OpeningHours(unittest.TestCase):
    def test_formats(self):
        expected = [(d, 1080, 1260) for d in range(5)] + [(5, 540, 780)]
        for text in ("א-ה 18:00-21:00, ו 9:00-13:00", "א'-ה' 18-21 ו' 9-13",
                     "ימים א-ה 18:00 - 21:00; יום ו 09:00-13:00", "א,ב,ג,ד,ה 18:00-21:00, ו 9-13"):
            with self.subTest(text):
                self.assertEqual(parse_hours(text), expected)
        self.assertEqual(parse_hours("שבת 21:00-24:00"), [(6, 1260, 1440)])

    def test_nonsense_is_refused(self):
        for text in ("", "מתי שבא", "א-ה", "18:00-21:00", "א 21:00-18:00", "א 25:00-26:00",
                     "ה-א 9-10", "א 9:75-10:00", "א 9:00-10:00 בלה"):
            with self.subTest(text), self.assertRaises(BadInput):
                parse_hours(text)


class Slots(ToolCase):
    def test_inside_the_hours_one_hour_apart(self):
        self.full_setup()
        slots = self.json("free", "--days", "7")["slots"]
        self.assertEqual(slots[:4], ["2026-12-28 18:00", "2026-12-28 19:00", "2026-12-28 20:00",
                                     "2026-12-29 18:00"])
        self.assertIn("2027-01-01 09:00", slots)
        self.assertFalse([s for s in slots if s.startswith("2027-01-02")])

    def test_two_hours_notice(self):
        self.full_setup()
        self.at("2026-12-28 17:00")
        self.assertEqual(self.json("free", "--days", "1")["slots"][0], "2026-12-28 19:00")
        self.at("2026-12-28 17:01")
        self.assertEqual(self.json("free", "--days", "1")["slots"][0], "2026-12-28 20:00")

    def test_distance_from_another_booking(self):
        self.full_setup()
        self.product("ספה", 600, 500)
        self.product("ארון", 300, 200)
        self.json("book", "ספה", "דנה", "--when", "2026-12-29 18:40", "--price", "550")
        slots = self.json("free", "--days", "2")["slots"]
        self.assertNotIn("2026-12-29 18:00", slots)
        self.assertNotIn("2026-12-29 19:00", slots)
        self.assertIn("2026-12-29 20:00", slots)
        self.json("book", "ארון", "יוסי", "--when", "2026-12-29 19:24", "--price", "250", code=1)
        self.json("book", "ארון", "יוסי", "--when", "2026-12-29 19:25", "--price", "250")

    def test_holidays_and_shabbat(self):
        self.full_setup("שעות=א-ש 9:00-23:00")
        self.at("2027-04-18 08:00")  # Sunday before Pesach
        days = {slot[:10] for slot in self.json("free", "--days", "12")["slots"]}
        self.assertFalse(days & {"2027-04-21", "2027-04-22", "2027-04-27", "2027-04-28"})
        self.assertIn("2027-04-25", days)
        slots = self.json("free", "--days", "8")["slots"]
        self.assertIn("2027-04-23 13:00", slots)
        self.assertNotIn("2027-04-23 14:00", slots)
        self.assertNotIn("2027-04-24 19:00", slots)
        self.assertIn("2027-04-24 20:00", slots)
        self.text("setup", "שבת=לא")
        self.assertIn("2027-04-24 11:00", self.json("free", "--days", "8")["slots"])

    def test_pickup_may_not_run_into_shabbat(self):
        self.full_setup("שעות=ו 9:00-16:00")
        self.product()
        self.json("book", "ספה", "דנה", "--when", "2027-01-01 13:45", "--price", "550", code=1)
        self.json("book", "ספה", "דנה", "--when", "2027-01-01 13:30", "--price", "550")

    def test_refused_booking_times(self):
        self.full_setup()
        self.product()
        for when in ("2026-12-28 11:00", "2026-12-20 18:00", "2026-12-29 17:59",
                     "2026-12-29 20:45", "2027-01-02 18:00"):
            answer = self.json("book", "ספה", "דנה", "--when", when, "--price", "550", code=1)
            self.assertTrue(answer["slots"])
        self.json("book", "ספה", "דנה", "--when", "מחר בערב", "--price", "550", code=2)
        self.json("book", "ספה", "דנה", "--when", "2026-02-30 18:00", "--price", "550", code=2)

    def test_free_needs_hours_and_sane_days(self):
        self.text("free", code=1)
        self.full_setup()
        for days in ("0", "-3", "61", "שבוע"):
            self.text("free", "--days", days, code=2)


class CalendarFile(ToolCase):
    def booked(self, when="2026-12-29 19:00", name="ספה תלת מושבית אפורה עם כריות נוי ורגלי עץ"):
        self.full_setup("מקום=הכניסה הראשית, ליד הגינה")
        self.product(name)
        path = self.json("book", name, "דנה כהן", "--when", when, "--price", "550")["calendar"]
        return Path(path).read_bytes()

    def test_format(self):
        raw = self.booked()
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"))
        self.assertTrue(raw.endswith(b"END:VCALENDAR\r\n"))
        lines = raw.split(b"\r\n")
        self.assertLessEqual(max(map(len, lines)), 75)
        for line in lines:
            line.decode("utf-8")  # a split Hebrew letter would fail here
        whole = raw.decode("utf-8").replace("\r\n ", "")
        self.assertIn("SUMMARY:איסוף: ספה תלת מושבית אפורה עם כריות נוי ורגלי עץ (דנה כהן)", whole)
        self.assertIn("LOCATION:הכניסה הראשית\\, ליד הגינה", whole)
        self.assertIn("DTSTART:20261229T170000Z", whole)
        self.assertIn("DTEND:20261229T173000Z", whole)
        self.assertIn("TRIGGER:-PT1H", whole)
        self.assertNotRegex(whole, r"\b500\b")  # the private minimum

    def test_summer_time(self):
        self.at("2027-07-01 10:00")
        self.assertIn(b"DTSTART:20270705T160000Z", self.booked("2027-07-05 19:00"))

    def test_without_time_zone_data(self):
        moment = datetime(2026, 12, 29, 19, 0)
        with mock.patch.object(clock, "israel_zone", return_value=None):
            self.assertEqual(clock.to_utc(moment).timestamp(), moment.timestamp())
            self.assertIsNone(clock.now().tzinfo)


class PostingTimes(ToolCase):
    def times(self, *name):
        answer = self.json("post-time", *name)
        self.assertIn("כלל אצבע", answer["note"])
        return [(datetime.strptime(t["from"], "%Y-%m-%d %H:%M"),
                 datetime.strptime(t["to"], "%Y-%m-%d %H:%M")) for t in answer["times"]]

    def test_furniture_and_the_rest(self):
        for name in ("ארון שתי דלתות", "הספה האפורה", "שולחן אוכל", "פינת אוכל", "מיטת נוער"):
            self.assertLessEqual({start.weekday() for start, _ in self.times(name)}, {3, 4, 5})
        for name in ("אופני ילדים", "מנורת שולחן", "מצעים למיטה"):
            for start, end in self.times(name):
                self.assertIn(start.weekday(), {6, 0, 1, 2})
                self.assertEqual((start.strftime("%H:%M"), end.strftime("%H:%M")),
                                 ("19:30", "21:00"))

    def test_without_a_name_both_kinds_are_shown(self):
        kinds = {row["for"] for row in self.json("post-time")["times"]}
        self.assertEqual(kinds, {"רהיט גדול", "כל השאר"})

    def test_never_on_shabbat_or_a_holiday(self):
        self.full_setup()
        day = date(2026, 12, 28)
        for week in range(60):
            self.at("{} 10:00".format(day + timedelta(days=7 * week)))
            for name in ("ארון", "ספר"):
                for start, end in self.times(name):
                    self.assertIsNone(hebcal.closed_day(start.date()))
                    self.assertFalse(start.weekday() == 4 and end.hour >= 14)
                    self.assertFalse(start.weekday() == 5 and start.hour < 20)

    def test_a_window_already_open_starts_now(self):
        self.at("2026-12-28 20:00")
        self.assertEqual(self.times("ספר")[0][0], datetime(2026, 12, 28, 20, 0))
        self.at("2026-12-28 20:55")
        self.assertEqual(self.times("ספר")[0][0].day, 29)

    def test_reason_is_given(self):
        self.assertTrue(all(re.search(r"\w", t["reason"]) for t in self.json("post-time")["times"]))


class TishaBeav(unittest.TestCase):
    def test_kept_on_sunday_when_it_falls_on_shabbat(self):
        for day in ((2026, 7, 23), (2027, 8, 12), (2028, 8, 1), (2029, 7, 22)):
            self.assertEqual(hebcal.closed_day(date(*day)), "תשעה באב")
        self.assertIsNone(hebcal.closed_day(date(2029, 7, 21)))


if __name__ == "__main__":
    unittest.main()
