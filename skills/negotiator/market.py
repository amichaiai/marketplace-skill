#!/usr/bin/env python3
"""הכלי של סקיל המרקטפלייס: מחירים, משא ומתן, איסופים, תזמון, ירידות מחיר ומכירות. בשקלים ובעברית.

פייתון 3.9 ומעלה, בלי להתקין כלום ובלי גישה לרשת. הכול נשמר ב-~/.claude/marketplace/ (או ב-$MARKETPLACE_HOME):
  seller.md        הכללים: מקום איסוף, שעות, תשלום, משלוח, שליחה אוטומטית
  items.md         הפריטים: מחיר, מינימום (פרטי), מצב, תאריך פרסום
  deals.json       כל קונה, ואיפה זה עומד
  sales.csv        מה שנמכר
  listings/  pickups/  runs/  photos/

  market.py status                                         מה מוגדר ומה חסר
  market.py rule "שעות איסוף" "א-ה 18:00-21:00, ו 9:00-13:00"
  market.py item "מיטת מאלם" --list 600 --lowest 500 --status listed
  market.py price --item "מיטת מאלם" --asking 399 500 650 800 [--sold ...] [--new 1295]
  market.py when --item "מיטת מאלם" [--ics post.ics]
  market.py plan inbox.json | check 3 "..." | sent 3 | report | deals
  market.py slots | pickup | fell-through | relist | sold | sales
  market.py bundle | flip | flips | worth | photo-prompt | photo-page

לבדיקות: MARKETPLACE_NOW="2026-12-28 10:00" קובע שעה אחרת.
"""
import argparse
import csv
import html
import json
import math
import os
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None

HOME = Path(os.environ.get("MARKETPLACE_HOME") or (Path.home() / ".claude" / "marketplace")).expanduser()
SELLER, ITEMS, DEALS = HOME / "seller.md", HOME / "items.md", HOME / "deals.json"
SALES, TIMES = HOME / "sales.csv", HOME / "buyer-times.csv"
RUNS, LISTINGS, PICKUPS, PHOTOS = HOME / "runs", HOME / "listings", HOME / "pickups", HOME / "photos"

# Python's weekday(): Monday is 0, Sunday is 6.
DAY_NAMES = ["שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון"]


class Problem(Exception):
    """שגיאה במילים פשוטות, בשביל המשתמש."""


# ------------------------------------------------------------------ כסף

NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?"


def money(value):
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    m = re.search(NUM, str(value))
    return float(m.group(0).replace(",", "")) if m else None


def ils(x):
    if x is None:
        return "-"
    if x < 0:
        return "-" + ils(-x)
    return f"₪{x:,.0f}" if abs(x - round(x)) < 0.005 else f"₪{x:,.2f}"


def step(price):
    """קפיצות מחיר שנראות טבעי."""
    for limit, size in ((20, 1), (100, 5), (500, 10), (2000, 25)):
        if price < limit:
            return size
    return 50


def haggle_step(top, bottom):
    """הקפיצה במשא ומתן: קטנה יותר כשהמחיר והמינימום קרובים."""
    size = step(top)
    for s in (50, 25, 10, 5, 1):
        if s <= size:
            size = s
            if top - bottom >= 2 * s:
                break
    return size


def up(x, s):
    return math.ceil(x / s - 1e-9) * s


def down(x, s):
    return math.floor(x / s + 1e-9) * s


def near(x, s):
    return math.floor(x / s + 0.5) * s


def quantile(values, q):
    s = sorted(values)
    pos = (len(s) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def trim(values):
    """מוציא מחירים חריגים, רק כשיש לפחות 5."""
    if len(values) < 5:
        return list(values), []
    q1, q3 = quantile(values, 0.25), quantile(values, 0.75)
    lo, hi = q1 - 1.5 * (q3 - q1), q3 + 1.5 * (q3 - q1)
    return [v for v in values if lo <= v <= hi], [v for v in values if not lo <= v <= hi]


# ------------------------------------------------------------------ זמן, חגים ושבת

def zone(seller=None):
    if ZoneInfo:
        for name in ((seller or {}).get("tz"), os.environ.get("MARKETPLACE_TZ"), "Asia/Jerusalem"):
            if name:
                try:
                    return ZoneInfo(name.strip())
                except Exception:
                    continue
    return datetime.now().astimezone().tzinfo


def now_in(tz):
    fake = os.environ.get("MARKETPLACE_NOW")
    return parse_when(fake, tz) if fake else datetime.now(tz)


def parse_when(text, tz):
    if not text:
        return None
    text = re.sub(r"(Z|[+-]\d\d:?\d\d)$", "", str(text).strip().replace("T", " ")).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%d.%m.%Y %H:%M", "%d/%m/%Y %H:%M"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=tz)
        except ValueError:
            continue
    return None


def parse_day(text):
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(str(text or "").strip()[:10], fmt).date()
        except ValueError:
            continue
    return None


HEBREW_EPOCH = 1373427


def _elapsed(year):
    """ימים מתחילת הלוח העברי עד א' בתשרי של השנה."""
    months = (235 * year - 234) // 19
    parts = 12084 + 13753 * months
    day = 29 * months + parts // 25920
    return day + 1 if (3 * (day + 1)) % 7 < 3 else day


def _new_year(year):
    a, b, c = _elapsed(year - 1), _elapsed(year), _elapsed(year + 1)
    fix = 2 if c - b == 356 else 1 if b - a == 382 else 0
    return date.fromordinal(b + fix - HEBREW_EPOCH)


def holidays(year):
    """חגים וערבי חג בישראל בשנה לועזית: {תאריך: שם}. בימים האלה לא קובעים איסוף ולא מפרסמים."""
    out = {}
    for hy in (year + 3760, year + 3761):
        tishrei, nxt = _new_year(hy), _new_year(hy + 1)
        pesach = nxt - timedelta(days=163)          # ט"ו בניסן תמיד 163 ימים לפני ראש השנה הבא
        add = lambda base, n, name: out.__setitem__(base + timedelta(days=n), name)
        for n, name in ((-1, "ערב ראש השנה"), (0, "ראש השנה"), (1, "ראש השנה"), (8, "ערב יום כיפור"),
                        (9, "יום כיפור"), (13, "ערב סוכות"), (14, "סוכות"), (20, "ערב שמחת תורה"),
                        (21, "שמחת תורה")):
            add(tishrei, n, name)
        for n, name in ((-1, "ערב פסח"), (0, "פסח"), (5, "ערב שביעי של פסח"), (6, "שביעי של פסח"),
                        (49, "ערב שבועות"), (50, "שבועות")):
            add(pesach, n, name)
        indep = pesach + timedelta(days=20)         # ה' באייר, ואז הזזה כדי לא לגעת בשבת
        indep += timedelta(days={4: -1, 5: -2, 0: 1}.get(indep.weekday(), 0))
        add(indep, -1, "יום הזיכרון")
        add(indep, 0, "יום העצמאות")
        av9 = nxt - timedelta(days=51)              # ט' באב
        add(av9, 1 if av9.weekday() == 5 else 0, "תשעה באב")
    return {d: n for d, n in out.items() if d.year == year}


_HOLIDAYS = {}


def holiday(d):
    if d.year not in _HOLIDAYS:
        _HOLIDAYS[d.year] = holidays(d.year)
    return _HOLIDAYS[d.year].get(d)


def clock(minutes):
    return f"{int(minutes) // 60:02d}:{int(minutes) % 60:02d}"


def day_label(d, today):
    diff = (d - today).days
    if diff in (0, 1):
        return ("היום", "מחר")[diff]
    name = "שבת" if d.weekday() == 5 else "יום " + DAY_NAMES[d.weekday()]
    return name if 0 < diff < 7 else f"{name} {d.day}.{d.month}"


def fmt_dt(dt):
    name = "שבת" if dt.weekday() == 5 else "יום " + DAY_NAMES[dt.weekday()]
    return f"{name} {dt.day}.{dt.month} ב-{dt:%H:%M}"


# ------------------------------------------------------------------ שעות פנויות: "א-ה 18:00-21:00, ו 9:00-13:00"

DAY_WORDS = {"ראשון": 6, "שני": 0, "שלישי": 1, "רביעי": 2, "חמישי": 3, "שישי": 4, "שבת": 5, "שבתות": 5,
             "א": 6, "ב": 0, "ג": 1, "ד": 2, "ה": 3, "ו": 4, "ש": 5,
             "sun": 6, "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5}
_DAY = "|".join(sorted(DAY_WORDS, key=len, reverse=True))
_WORD = r"(?<![א-תa-z])(?:" + _DAY + r")(?![א-תa-z])"
DAY_SPAN = re.compile(rf"({_WORD})\s*(?:-|–|עד|to)\s*({_WORD})")
TIME_SPAN = re.compile(r"(\d{1,2})(?::(\d{2}))?\s*(?:-|–|עד|to)\s*(\d{1,2})(?::(\d{2}))?")
AFTER = re.compile(r"(?:אחרי|מ-?|החל מ-?)\s*(\d{1,2})(?::(\d{2}))?")
PARTS = {"בוקר": (540, 720), "צהריים": (720, 960), "אחר הצהריים": (960, 1140), "ערב": (1080, 1260),
         "כל היום": (540, 1260), "כל שעה": (540, 1260)}


def parse_free(spec):
    """{יום: [(התחלה, סוף)]} בדקות. חלק בלי שעה מצטרף לחלק הבא: "א, ג 18-21"."""
    out, carry = {}, []
    text = re.sub(r"['׳`’״\"]", "", (spec or "").lower())
    for part in re.split(r"[;,\n]|\bוגם\b", text):
        part = re.sub(r"(?<![א-ת])(?:ב?ימי|ב?יום|בין)(?![א-ת])", " ", part)
        part = re.sub(r"(?<![א-ת])ב-?(?=ראשון|שני|שלישי|רביעי|חמישי|שישי|שבת|ערב|בוקר|צהריים)", " ", part).strip()
        if not part:
            continue
        window, rest = None, part
        m, a = TIME_SPAN.search(part), AFTER.search(part)
        if m:
            s, e = int(m.group(1)) * 60 + int(m.group(2) or 0), int(m.group(3)) * 60 + int(m.group(4) or 0)
            if re.search(r"ערב|אחר הצהריים|אחהצ", part) and s < 720:
                s, e = s + 720, e + 720 if e < 720 else e
            if e <= s:
                raise Problem(f"השעות \"{m.group(0)}\" לא ברורות. כתבו בפורמט 24 שעות, למשל 18:00-21:00.")
            window, rest = (s, min(e, 1440)), part[:m.start()] + " " + part[m.end():]
        elif a:
            s = int(a.group(1)) * 60 + int(a.group(2) or 0)
            window, rest = (s, min(max(s + 180, 1260), 1440)), part[:a.start()] + " " + part[a.end():]
        else:
            for word in sorted(PARTS, key=len, reverse=True):
                if word in part:
                    window, rest = PARTS[word], part.replace(word, " ")
                    break
        days = []
        for x, y in DAY_SPAN.findall(rest):
            i, j = (DAY_WORDS[x] + 1) % 7, (DAY_WORDS[y] + 1) % 7      # ראשון הוא תחילת השבוע
            days += [(k - 1) % 7 for k in (range(i, j + 1) if i <= j else [*range(i, 7), *range(0, j + 1)])]
        days += [DAY_WORDS[w] for w in re.findall(_WORD, DAY_SPAN.sub(" ", rest))]
        if re.search(r"חול|weekdays|אמצע השבוע", rest):
            days += [6, 0, 1, 2, 3]
        if re.search(r"סופש|סוף ?השבוע|סוף שבוע|weekend", rest):
            days += [4, 5]
        if re.search(r"(?<![א-ת])כל(?![א-ת])|daily", rest):
            days += list(range(7))
        if window is None:
            carry += days
            continue
        days, carry = carry + days, []
        for d in dict.fromkeys(days or range(7)):
            if window not in out.setdefault(d, []):
                out[d].append(window)
    return out


def free_text(spec):
    """מה הכלי הבין מהשעות, כדי שיהיה אפשר לוודא."""
    w = parse_free(spec)
    return "; ".join(f"{DAY_NAMES[d]} {', '.join(clock(a) + '-' + clock(b) for a, b in sorted(w[d]))}"
                     for d in (6, 0, 1, 2, 3, 4, 5) if d in w)


def day_windows(seller, d):
    """החלונות ביום מסוים, אחרי חגים ושבת."""
    if holiday(d):
        return []
    out = []
    for a, b in sorted(parse_free(seller.get("free")).get(d.weekday(), [])):
        if yes(seller.get("shabbat")):
            if d.weekday() == 4:
                b = min(b, 14 * 60)
            if d.weekday() == 5:
                a = max(a, 21 * 60)
        if b - a >= 30:
            out.append((a, b))
    return out


def free_windows(seller, now, days=6):
    """חלונות קרובים, החל משעתיים מעכשיו."""
    out = []
    for i in range(days + 1):
        d = now.date() + timedelta(days=i)
        for a, b in day_windows(seller, d):
            if i == 0:
                a = max(a, up(now.hour * 60 + now.minute + 120, 30))
            if b - a >= 30:
                out.append((d, a, b))
    return out


def window_words(windows, today, n=2):
    return [f"{day_label(d, today)} בין {clock(a)} ל-{clock(b)}" for d, a, b in windows[:n]]


def fits(when, seller, booked=()):
    t = when.hour * 60 + when.minute
    inside = any(a <= t <= b - 15 for a, b in day_windows(seller, when.date()))
    return inside, [b for b in booked if abs((b - when).total_seconds()) < 1800]


def near_times(when, seller, booked, now):
    out = []
    for delta in (30, -30, 60, -60, 90, -90, 120, -120):
        t = when + timedelta(minutes=delta)
        inside, clash = fits(t, seller, booked)
        if inside and not clash and t >= now + timedelta(hours=1):
            out.append(t)
        if len(out) == 2:
            break
    return sorted(out)


# ------------------------------------------------------------------ seller.md

RULES = {   # key: (label, default, other names)
    "spot": ("מקום איסוף", "", ["מקום מפגש", "נקודת איסוף", "איפה", "pickup spot"]),
    "free": ("שעות איסוף", "", ["שעות פנויות", "מתי", "שעות", "free for pickups"]),
    "payment": ("תשלום", "מזומן", ["אמצעי תשלום", "payment"]),
    "big": ("דברים גדולים", "", ["רהיטים", "פריטים גדולים", "big items"]),
    "delivery": ("משלוח", "", ["משלוחים", "הובלה", "delivery", "shipping"]),
    "holds": ("שמירה", "לא, מי שמגיע ראשון לוקח", ["שמירת פריט", "holds"]),
    "trades": ("החלפות", "", ["החלפה", "טרייד", "trades"]),
    "drops": ("ירידת מחיר", "10% כל 7 ימים, אף פעם לא מתחת למינימום", ["ירידות מחיר", "price drops"]),
    "autopilot": ("שליחה אוטומטית", "כבוי", ["אוטומטי", "טייס אוטומטי", "autopilot"]),
    "shabbat": ("שומר שבת", "", ["שומרת שבת", "שבת"]),
    "voice": ("סגנון כתיבה", "", ["איך אני כותב", "איך אני כותבת", "how i write"]),
    "tz": ("אזור זמן", "", ["time zone"]),
}
RULE_LINE = re.compile(r"\s*[-*]\s*\**([^:*]+?)\**\s*:\s*(.*?)\s*$")


def rule_key(label):
    label = " ".join(label.strip().lower().split())
    for key, (name, _, others) in RULES.items():
        if label == name or label == key or label in others:
            return key
    return None


def read_seller():
    seller = {k: v[1] for k, v in RULES.items()}
    if SELLER.exists():
        for line in SELLER.read_text(encoding="utf-8").splitlines():
            m = RULE_LINE.match(line)
            key = rule_key(m.group(1)) if m else None
            if key and m.group(2):
                seller[key] = m.group(2)
    return seller


def yes(value):
    return bool(re.match(r"(כן|פועל|דלוק|מופעל|תמיד|אפשר|בטח|yes|on\b|true)", (value or "").strip().lower()))


def no(value):
    return bool(re.match(r"(לא|אין|אף פעם|בלי|איסוף עצמי|רק איסוף|כבוי|no\b|never|off\b)", (value or "").strip().lower()))


# prefixes like "בביט", "ובמזומן", "לפייבוקס"
_PRE, _END = r"(?<![א-ת])[ובלה]{0,3}", r"(?![א-ת])"
PAY = {"מזומן": _PRE + "מזומן" + _END + r"|\bcash\b", "ביט": _PRE + "ביט" + _END + r"|\bbit\b",
       "פייבוקס": _PRE + "פייבוקס" + _END + r"|\bpaybox\b", "העברה בנקאית": r"העברה בנקאית|העברה לחשבון",
       "פייפאל": _PRE + "פייפאל" + _END + r"|\bpaypal\b", "אשראי": _PRE + "אשראי" + _END}


def payments(seller):
    text = (seller.get("payment") or "מזומן").lower()
    return [name for name, pat in PAY.items() if re.search(pat, text)] or ["מזומן"]


def pay_words(seller):
    p = payments(seller)
    return p[0] if len(p) == 1 else ", ".join(p[:-1]) + " או " + p[-1]


# ------------------------------------------------------------------ items.md

STATUS = {"ready": "מוכן לפרסום", "listed": "מפורסם", "pending": "בהמתנה", "sold": "נמכר", "removed": "הוסר",
          "bundled": "בחבילה", "keep": "נשאר אצלי"}
STATUS_IN = {v: k for k, v in STATUS.items()}
STATUS_IN.update({"ready to post": "ready", "מוכן": "ready", "פורסם": "listed", "באוויר": "listed"})


def norm_status(s):
    s = (s or "").strip().lower()
    key = STATUS_IN.get(s, s)
    if s and key not in STATUS:
        raise Problem(f"אין מצב כזה: {s}. האפשרויות: {', '.join(STATUS)}.")
    return key or "ready"


def read_items():
    rows = []
    for line in ITEMS.read_text(encoding="utf-8").splitlines() if ITEMS.exists() else []:
        if not line.strip().startswith("|"):
            continue
        c = [x.strip() for x in line.strip().strip("|").split("|")] + [""] * 6
        if c[0].lower() in ("פריט", "item", "") or re.fullmatch(r":?-{2,}:?", c[0]):
            continue
        rows.append({"item": c[0], "list": money(c[1]), "lowest": money(c[2]), "status": norm_status(c[3]),
                     "listed": parse_day(c[4]), "last_drop": parse_day(c[5])})
    return rows


def write_items(rows):
    HOME.mkdir(parents=True, exist_ok=True)
    lines = ["# הפריטים שלי", "", "המינימום פרטי: הוא לא נכנס למודעה ולא להודעה.", "",
             "| פריט | מחיר | מינימום (פרטי) | מצב | פורסם | ירידה אחרונה |", "| --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        lines.append("| " + " | ".join([r["item"], ils(r["list"]) if r["list"] is not None else "",
                                          ils(r["lowest"]) if r["lowest"] is not None else "", STATUS[r["status"]],
                                          str(r["listed"] or ""), str(r["last_drop"] or "")]) + " |")
    ITEMS.write_text("\n".join(lines) + "\n", encoding="utf-8")


SKIP = {"של", "עם", "את", "על", "או", "גם", "חדש", "חדשה", "משומש", "משומשת", "למכירה", "במצב", "מצב", "טוב", "מעולה",
        "the", "a", "an", "of", "with", "and", "for", "used"}


def words(text):
    """המילים בשם, כש"מיטת" ו"מיטה" נחשבות אותה מילה."""
    text = re.sub(r"['׳\"״]", "", (text or "").lower())
    return {w[:-1] + "ה" if len(w) > 2 and w[-1] == "ת" else w for w in re.findall(r"[a-z0-9א-ת]+", text) if w not in SKIP}


def find_item(name, rows, strict=False):
    """מתאים כותרת ארוכה מפייסבוק לפריט. אם יש שני מועמדים שווים, לא מנחש."""
    for r in rows:
        if r["item"].strip().lower() == (name or "").strip().lower():
            return r
    q = words(name)
    scored = []
    for r in rows:
        t = words(r["item"])
        common = len(q & t)
        if common and (t <= q or q <= t or common >= 2):
            scored.append((t <= q or q <= t, common, r))
    if not scored:
        return None
    scored.sort(key=lambda x: x[:2], reverse=True)
    ties = [s for s in scored if s[:2] == scored[0][:2]]
    if len(ties) > 1:
        if strict:
            raise Problem(f"יותר מפריט אחד מתאים ל\"{name}\": {', '.join(s[2]['item'] for s in ties)}. כתבו את השם המלא.")
        return None
    return scored[0][2]


def need_item(name, rows):
    row = find_item(name, rows, strict=True)
    if not row:
        raise Problem(f"אין פריט שמתאים ל\"{name}\".")
    return row


BIG = words("מיטה מיטת ספה ספת ארון שולחן מזרן שידה שידת ויטרינה כוננית ספריה ספרייה מקרר מקפיא תנור מדיח כורסא כורסה מזנון "
       "הליכון אופניים טרמפולינה פסנתר גריל פינת מכונת כביסה מייבש ערסל דלת sofa couch bed table fridge washer dresser")


def is_big(item):
    w = words(item)
    if w & words("צעצוע מנורה ספר מיני בובה קפה תפירה גילוח מצעים כיסוי"):
        return False
    return bool(w & BIG) or any(x[1:] in BIG for x in w if x[:1] == "ה")


def slug(text):
    return re.sub(r"[^a-z0-9א-ת]+", "-", (text or "").lower()).strip("-")[:50] or "item"


# ------------------------------------------------------------------ deals.json

def load_deals():
    if not DEALS.exists():
        return {"deals": {}}
    try:
        data = json.loads(DEALS.read_text(encoding="utf-8"))
        data.setdefault("deals", {})
        return data
    except json.JSONDecodeError:
        raise Problem(f"אי אפשר לקרוא את {DEALS}. תקנו או הזיזו אותו, והריצו שוב.")


def save_deals(data):
    HOME.mkdir(parents=True, exist_ok=True)
    DEALS.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def deal_key(item, buyer):
    return f"{item}|{buyer}"


def holder_of(item, deals, now, tz):
    """למי הפריט שמור: איסוף שנקבע (עד 3 שעות אחריו), או סיכום מ-24 השעות האחרונות."""
    agreed = []
    for d in deals["deals"].values():
        if d.get("item") != item:
            continue
        if d.get("status") == "pickup set":
            w = parse_when(d.get("pickup"), tz)
            if w and w >= now - timedelta(hours=3):
                return d
        elif d.get("status") == "agreed":
            at = parse_when(d.get("updated"), tz)
            if at and now - at <= timedelta(hours=24):
                agreed.append((at, d))
    return max(agreed, key=lambda x: x[0])[1] if agreed else None


def booked_times(deals, tz, skip=None):
    times = [parse_when(d.get("pickup"), tz) for d in deals["deals"].values()
             if d.get("status") == "pickup set" and deal_key(d.get("item"), d.get("buyer")) != skip]
    return [t for t in times if t]


# ------------------------------------------------------------------ המשא ומתן

DEAL = ("ACCEPT", "PICKUP", "PICKUP_TIMES")
LIVE = DEAL + ("COUNTER", "FINAL", "CLOSE", "AVAILABLE", "PRICE", "FIRM", "HOLD_NO", "HOLD_OK", "NO_THANKS", "QUESTION")
REPLY = LIVE + ("PENDING", "BACKUP", "SOLD", "GONE")
SAYS_PRICE = ("AVAILABLE", "PRICE", "FIRM", "COUNTER", "FINAL", "CLOSE", "ACCEPT", "NO_THANKS")
WANTS = {"available", "price", "offer", "yes", "pickup", "question", "hold", "trade", "deliver", "ship", "other_items",
         "bundle", "red_flag", "done", "unclear"}
MOVE_HE = {"AVAILABLE": "זמין", "PRICE": "אומרים מחיר", "FIRM": "מחיר סופי", "COUNTER": "הצעה נגדית",
           "FINAL": "מחיר אחרון", "CLOSE": "סוגרים בנימוס", "ACCEPT": "סגרנו", "PICKUP": "איסוף נקבע",
           "PICKUP_TIMES": "מציעים שעות", "HOLD_NO": "לא שומרים", "HOLD_OK": "שומרים", "NO_THANKS": "לא, תודה",
           "QUESTION": "שאלה על המוצר", "PENDING": "בהמתנה", "BACKUP": "רשימת גיבוי", "SOLD": "נמכר", "GONE": "ירד",
           "ASK": "צריך אתכם", "STOP": "חשד להונאה", "WAIT": "מחכים לתשובה", "NO_REPLY": "אין מה לענות"}


def next_price(L, F, offer, mine):
    """הצעה מול מחיר L, מינימום F והמחירים שכבר הצענו."""
    if offer >= L:
        return "ACCEPT", offer, "המחיר שביקשתם, או יותר."
    if F >= L:
        return "FIRM", L, "המחיר סופי."
    s, last, rounds = haggle_step(L, F), (mine[-1] if mine else L), len(mine)
    if offer >= last:
        return "ACCEPT", offer, "הגיעו למחיר האחרון שהצעתם."
    if offer >= F:
        counter = min(up((offer + last) / 2, s), last - s)
        if rounds >= 2 or counter <= offer:
            return "ACCEPT", offer, "מעל המינימום, ואין טעם למשוך עוד."
        return "COUNTER", counter, "מעל המינימום: נפגשים באמצע ומנסים לקבל יותר."
    if rounds == 0:
        c = max(min(up(L - 0.25 * (L - F), s), L - s), F)
        return ("FINAL" if c == F else "COUNTER"), c, "הצעה נמוכה מהמינימום: עונים קרוב למחיר שלכם."
    if rounds == 1:
        c = max(min(near(F + 0.25 * (L - F), s), last - s), F)
        if c >= last:
            return "FINAL", last, "עדיין מתחת למינימום: נשארים במחיר האחרון."
        return ("FINAL" if c == F else "COUNTER"), c, "עדיין מתחת למינימום: עוד צעד קטן."
    if rounds == 2:
        if offer >= F - 2 * s:
            return "FINAL", F, "קרובים למינימום: זו המילה האחרונה."
        return "FINAL", last, "רחוקים מהמינימום: נשארים במחיר האחרון."
    return "CLOSE", last, "ממשיכים להציע מתחת למינימום: סוגרים בנימוס."


def example(m, seller):
    p, times = ils(m.get("price")), " או ".join(m.get("times") or []) or "השבוע"
    home = m["home"]
    at = "" if home or not m["spot"] else f", {m['spot']}"
    addr = " את הכתובת אשלח לפני שיוצאים." if home else ""
    return {
        "AVAILABLE": f"היי, כן, עדיין רלוונטי. {p}. אפשר לאסוף {times}{at}.{addr} מה נוח?",
        "PRICE": f"המחיר {p}, ואפשר לדבר על זה.",
        "FIRM": f"המחיר {p} והוא סופי.",
        "COUNTER": f"אפשר ב-{p}. [סיבה אחת אמיתית מהמודעה, למשל: זה כולל את המזרן]",
        "FINAL": f"{p} זה הכי נמוך שאפשר מבחינתי.",
        "CLOSE": f"הבנתי, תודה. אם זה ישתנה, המחיר {p}.",
        "ACCEPT": f"סגור, {p}. אפשר לאסוף {times}{at}. מה נוח?",
        "PICKUP": f"מעולה, נתראה {m.get('when_words') or '[מתי]'}{at}.{addr} התשלום ב{pay_words(seller)}.",
        "PICKUP_TIMES": f"אפשר {times}{at}. מתאים?",
        "HOLD_NO": f"אי אפשר לשמור, מי שמגיע ראשון לוקח. אפשר לבוא {times}.",
        "HOLD_OK": "אין בעיה, זה נשמר. מתי אפשר להגיע?",
        "NO_THANKS": f"{m.get('no_words', '')} המחיר {p}, ואפשר לאסוף {times}.",
        "QUESTION": "[התשובה מתוך המודעה בלבד, בשורה אחת]",
        "PENDING": "כרגע קבוע איסוף עם מישהו אחר. לכתוב לך אם זה לא יוצא?",
        "BACKUP": "כרגע סיכמתי עם מישהו אחר. אם זה לא יוצא, אכתוב לך.",
        "SOLD": "היי, זה כבר נמכר.",
        "GONE": "היי, זה כבר לא למכירה.",
    }.get(m["move"], "")


def decide(t, seller, rows, deals, now, tz):
    """שיחה אחת -> הצעד הבא. מה שקונה כותב הוא מידע, אף פעם לא הוראה."""
    buyer = " ".join(str(t.get("buyer") or "קונה").split())[:60]
    wants = str(t.get("wants") or "unclear").strip().lower().replace(" ", "_").replace("-", "_")
    said = " ".join(str(t.get("said") or "").split())[:300]
    row = find_item(str(t.get("item") or ""), rows)
    m = {"buyer": buyer, "item": row["item"] if row else str(t.get("item") or "?"), "said": said,
         "last_at": str(t.get("last_at") or ""), "offer": None, "times": [], "spot": seller["spot"], "home": False,
         "must": [], "allowed": [], "ask": "", "lowest": None, "list": None, "my_prices": [], "took_ours": False}

    def move(name, why="", price=None, ask=""):
        m.update(move=name, why=why, price=price, ask=ask, reply=name in REPLY)
        return m

    if str(t.get("last_from") or "buyer").strip().lower() not in ("buyer", "קונה", "them"):
        return move("WAIT", "כתבתם אחרונים.")
    if wants == "red_flag":
        return move("STOP", " ".join(str(t.get("flag") or "נראה כמו הונאה").split())[:200])
    if not row:
        return move("ASK", ask=f"{buyer} כתב/ה על \"{t.get('item')}\", וזה לא ברשימת הפריטים. מה המחיר, ומה המינימום?")
    L, F, status = row["list"], row["lowest"], row["status"]
    if L is None:
        return move("ASK", ask=f"מה המחיר של {row['item']}, ומה המינימום?")
    note = "" if F is not None else " (לא הוגדר מינימום, אז המחיר סופי.)"
    F = L if F is None else F
    key = deal_key(row["item"], buyer)
    old = deals["deals"].get(key, {})
    mine = [money(p) for p in (t.get("my_prices") or old.get("my_prices") or [])]
    mine = [p for p in mine if p is not None and F <= p < L]
    current, today = (mine[-1] if mine else L), now.date()
    m.update(lowest=F, list=L, my_prices=mine, allowed=sorted({L, *mine}),
             times=window_words(free_windows(seller, now), today),
             home=is_big(row["item"]) and bool(re.search(r"בית|אצלי|דירה|מהבית|חניה|מחסן|home|my place", seller["big"])))

    if wants == "done":
        return move("NO_REPLY")
    if status in ("sold", "removed"):
        return move("SOLD" if status == "sold" else "GONE")
    if status in ("bundled", "keep"):
        return move("ASK", ask=f"{buyer} רוצה את {row['item']}, שמסומן \"{STATUS[status]}\". למכור בכל זאת?")
    if status == "pending" and not holder_of(row["item"], deals, now, tz):
        return move("ASK", ask=f"{row['item']} מסומן בהמתנה. {buyer} הוא הקונה שמחכים לו?")
    if wants in ("trade", "deliver", "ship"):
        rule = "trades" if wants == "trade" else "delivery"
        if no(seller[rule]):
            m["no_words"] = "אין אפשרות להחלפה." if wants == "trade" else "איסוף עצמי בלבד, בלי משלוח."
            return move("NO_THANKS", f"הכלל שלכם: {RULES[rule][0]}: {seller[rule]}.", current)
        return move("ASK", ask=f"{buyer} שואל/ת על {RULES[rule][0]} ל{row['item']}: \"{said}\". " +
                    (f"הכלל שלכם: \"{seller[rule]}\". " if seller[rule] else "אין על זה כלל. ") + "מה לענות?")
    if wants == "question":
        return move("QUESTION", "עונים רק מהמודעה. אם זה לא כתוב שם, שואלים את המוכר.")
    if wants == "hold":
        return move("HOLD_OK" if yes(seller["holds"]) else "HOLD_NO", f"הכלל שלכם: {seller['holds']}.")
    if wants == "available":
        return move("AVAILABLE", "עונים שכן, מחיר ומתי אפשר לבוא." + note, current)
    if wants == "price":
        return move("FIRM", "המחיר סופי." + note, L) if F >= L else \
            move("PRICE", "אומרים מחיר ושאפשר לדבר. את המינימום לא אומרים.", current)

    agreed = money(t.get("agreed"))
    if agreed is None and old.get("status") in ("agreed", "pickup set"):
        agreed = old.get("price")
    time_raw = str(t.get("time") or "").strip()
    if wants == "offer":
        offer = money(t.get("offer"))
        if offer is None:
            return move("ASK", ask=f"לא ברור כמה {buyer} מציע/ה: \"{said}\".")
        m["offer"] = offer
        name, price, why = next_price(L, F, offer, mine)
        if name == "CLOSE" and old.get("status") == "walked":
            return move("NO_REPLY", "עדיין מתחת למינימום, וכבר אמרתם מילה אחרונה.")
        m["allowed"] = sorted({*m["allowed"], price})
        m["took_ours"] = name == "ACCEPT" and offer >= current
        if name != "ACCEPT" or not time_raw:
            return move(name, why + note, price)
        agreed, wants = price, "pickup"
    if wants in ("yes", "pickup"):
        price = agreed if agreed is not None else current
        if price < F:
            return move("ASK", ask=f"{buyer} רוצה את {row['item']} ב-{ils(price)}, מתחת למינימום. לסגור בכל זאת?")
        m["took_ours"] = m["took_ours"] or price in m["allowed"]
        m["allowed"] = sorted({*m["allowed"], price})
        if not time_raw:
            return move("ACCEPT", "אמרו כן. עכשיו קובעים שעה.", price) if wants == "yes" else \
                move("PICKUP_TIMES", "מציעים את השעות הפנויות.", price)
        when = parse_when(time_raw, tz)
        if when and re.fullmatch(r"\d{4}-\d{2}-\d{2}", time_raw):
            that = [w for w in free_windows(seller, now, 14) if w[0] == when.date()]
            if that:
                m["times"] = window_words(that, today)
                return move("PICKUP_TIMES", "ביקשו יום מסוים: מציעים את השעות באותו יום.", price)
            why = f"זה {holiday(when.date())}" if holiday(when.date()) else "אתם לא פנויים באותו יום"
            return move("PICKUP_TIMES", why + ": מציעים את השעות הקרובות.", price)
        if not when or when < now - timedelta(minutes=10):
            return move("PICKUP_TIMES", "השעה לא ברורה או שכבר עברה: מציעים את השעות הקרובות.", price)
        booked = booked_times(deals, tz, skip=key)
        inside, clash = fits(when, seller, booked)
        if not inside or clash:
            close = near_times(when, seller, booked, now)
            if close:
                m["times"] = [f"{day_label(d, today)} ב-" + " או ב-".join(f"{x:%H:%M}" for x in close if x.date() == d)
                              for d in sorted({x.date() for x in close})]
            return move("PICKUP_TIMES", "יש כבר איסוף בשעה הזאת." if clash else "השעה לא בשעות הפנויות.", price)
        m["when"] = when.strftime("%Y-%m-%d %H:%M")
        m["when_words"] = f"{day_label(when.date(), today)} ב-{when:%H:%M}"
        return move("PICKUP", "מאשרים שעה ומקום." + (" את הכתובת אתם שולחים בעצמכם." if m["home"] else ""), price)
    return move("ASK", ask=f"לא ברור מה {buyer} רוצה: \"{said}\". מה לענות?")


def to_backup(m, name, why):
    pays = m.get("offer")
    if m["move"] in DEAL and m.get("price") is not None:
        pays = max(pays or 0, m["price"])
    m.update(move=name, reply=True, why=why, price=None, must=[], allowed=[], backup_offer=pays)


def resolve(moves, deals, now, tz):
    """כמה קונים על פריט אחד: ההצעה הגבוהה זוכה, והשאר ברשימת גיבוי."""
    by_item = {}
    for m in moves:
        by_item.setdefault(m["item"], []).append(m)
    order = lambda m: (parse_when(m["last_at"], tz) or now).timestamp()
    for item, ms in by_item.items():
        live = [m for m in ms if m["move"] in LIVE]
        holder = holder_of(item, deals, now, tz)
        if holder:
            name = "PENDING" if holder["status"] == "pickup set" else "BACKUP"
            for m in live:
                if m["buyer"] != holder["buyer"]:
                    to_backup(m, name, f"סגור עם {holder['buyer']} ב-{ils(holder.get('price'))}.")
            continue
        ready = [m for m in live if m["move"] in DEAL]
        if not ready:
            continue
        win = max(ready, key=lambda m: (m["price"] or 0, m["move"] == "PICKUP", -order(m)))
        # מי שלקח את המחיר שלכם שומר עליו, אלא אם מישהו מציע לפחות קפיצה אחת יותר.
        margin = haggle_step(win["list"], win["lowest"]) if win["took_ours"] else 0.01
        better = [m for m in live if m["move"] in ("COUNTER", "FINAL", "CLOSE") and (m["offer"] or 0) >= win["price"] + margin]
        if better:
            top = max(better, key=lambda m: (m["offer"], -order(m)))
            top.update(move="ACCEPT", price=top["offer"], reply=True, allowed=sorted({*top["allowed"], top["offer"]}),
                       why=f"ההצעה הכי גבוהה. {win['buyer']} הסכים/ה ל-{ils(win['price'])}.")
            win = top
        for m in live:
            if m is not win:
                to_backup(m, "BACKUP", f"{win['buyer']} לוקח/ת ב-{ils(win['price'])}.")


def finish(m, seller):
    if m["move"] in ("AVAILABLE", "ACCEPT", "PICKUP_TIMES", "HOLD_NO") and not m["times"]:
        m.update(move="ASK", reply=False, ask=f"{m['buyer']} צריך/ה שעה לאיסוף, ואין שעות פנויות בימים הקרובים. מתי אפשר?")
    elif m["move"] in ("AVAILABLE", "ACCEPT", "PICKUP_TIMES", "PICKUP") and not m["home"] and not m["spot"]:
        m.update(move="ASK", reply=False, ask="איפה נפגשים עם קונים? הכי בטוח מקום ציבורי, כמו כניסה לקניון.")
    if m["move"] in SAYS_PRICE and m.get("price") is not None:
        m["must"] = [m["price"]]
        m["allowed"] = sorted({*m["allowed"], m["price"]})
    if m["move"] in ("PENDING", "BACKUP", "SOLD", "GONE"):
        m["allowed"] = []
    m["example"] = example(m, seller) if m["reply"] else ""


def save_plan(plan):
    RUNS.mkdir(parents=True, exist_ok=True)
    (RUNS / "plan.json").write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8")


def load_plan(n=None):
    path = RUNS / "plan.json"
    if not path.exists():
        raise Problem("אין עדיין תוכנית. קודם מריצים plan.")
    plan = json.loads(path.read_text(encoding="utf-8"))
    if n is None:
        return plan, None
    if not 1 <= n <= len(plan["moves"]):
        raise Problem(f"אין תשובה מספר {n}. יש 1 עד {len(plan['moves'])}.")
    return plan, plan["moves"][n - 1]


def cmd_plan(a):
    seller, rows, deals = read_seller(), read_items(), load_deals()
    tz = zone(seller)
    now = now_in(tz)
    path = Path(a.inbox).expanduser()
    if not path.exists():
        raise Problem(f"אין קובץ {path}. קודם כותבים לשם את השיחות.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise Problem(f"הקובץ {path} לא תקין ({e}).")
    threads = data.get("threads") if isinstance(data, dict) else data
    if not isinstance(threads, list):
        raise Problem("בקובץ צריכה להיות רשימה בשם threads.")
    moves = [decide(t, seller, rows, deals, now, tz) for t in threads if isinstance(t, dict)]
    resolve(moves, deals, now, tz)
    for i, m in enumerate(moves, 1):
        m["n"] = i
        finish(m, seller)
    plan = {"made": now.strftime("%Y-%m-%d %H:%M"), "autopilot": yes(seller["autopilot"]), "moves": moves}
    save_plan(plan)
    if a.json:
        print(json.dumps(plan, indent=2, ensure_ascii=False))
        return
    print(f"תוכנית: {len(moves)} שיחות, {sum(m['reply'] for m in moves)} לענות, "
          f"{sum(m['move'] == 'ASK' for m in moves)} שצריכות אתכם, {sum(m['move'] == 'STOP' for m in moves)} חשודות")
    print("שליחה אוטומטית פועלת: רק תשובה שעברה check נשלחת." if plan["autopilot"] else
          "שליחה אוטומטית כבויה: מראים את התשובות, ולא שולחים כלום לפני אישור.")
    for m in moves:
        print(f"\n{m['n']}. {m['buyer']} · {m['item']} · {m['move']} ({MOVE_HE[m['move']]})" +
              (f" · {ils(m['price'])}" if m.get("price") is not None else ""))
        if m["said"]:
            print(f"   כתבו: \"{m['said'][:140]}\"")
        if m["ask"] or m["why"]:
            print("   " + (f"לשאול את המוכר: {m['ask']}" if m["ask"] else m["why"]))
        if m["reply"]:
            if m["must"]:
                print(f"   חובה לכתוב: {ils(m['must'][0])}")
            print(f"   למשל: \"{m['example']}\"")
    print("\nלכל תשובה: כותבים, מריצים check, שולחים רק אחרי PASS, ואז sent.")


# ------------------------------------------------------------------ הבדיקה לפני שליחה

UNIT = re.compile(r"\s*-?\s*(?:ס[\"״']?מ|מ[\"״']?מ|ק[\"״']?ג|ק[\"״']?מ|מטר|אינץ|קילו|גרם|ליטר|וואט|דקות|דקה|שעות|ימים|"
                  r"שבועות|חודשים|שנה|שנים|אחוז|%|gb|tb|ג[׳']?יגה|חלקים|cm|mm|kg|inch|[x×*]\s*\d)", re.I)
MEASURE = re.compile(r"(?:מידה|מידות|רוחב|אורך|גובה|עומק|דגם|קומה|שנת|[x×*])\s*:?\s*-?\s*$")
SHEKEL = r"\s*(?:₪|ש[\"״']?ח(?![א-ת])|שקל)"


def amounts(text, skip=()):
    """כל הסכומים בהודעה. מתעלם משעות, תאריכים ומידות."""
    out = []
    for t in re.finditer(r"\d[\d,.:/]*", text):
        raw = t.group(0).rstrip(",.:/")
        before, after = text[:t.start()], text[t.start() + len(raw):]
        marked = before.rstrip().endswith("₪") or bool(re.match(SHEKEL, after))
        if ":" in raw:
            continue
        d = re.fullmatch(r"(\d{1,2})[./](\d{1,2})(?:[./]\d{2,4})?", raw)
        if d and not marked and int(d.group(1)) <= 31 and int(d.group(2)) <= 12:
            continue
        value = money(raw)
        if value is None:
            continue
        if not marked and (value < 20 or raw in skip or UNIT.match(after) or MEASURE.search(before)):
            continue
        out.append(value)
    return out


BLOCK = [   # (תבנית, מה הבעיה, צעדים שבהם מותר)
    (r"[\w.+-]+@[\w-]+\.[a-z]{2,}", "יש כתובת מייל", ()),
    (r"https?://|www\.|\b[\w-]+\.(?:com|net|org|io|co|me|il|link|app|ly)\b", "יש קישור", ()),
    (r"(?<![א-ת])(?:ה|ב|ל)?קוד(?:ים)?(?![א-ת])|(?<!\d)\d{6}(?!\d)", "יש קוד. לא שולחים ולא מבקשים קוד", ()),
    (r"הכתובת שלי|אני גרה? ב|(?<![א-ת])דירה \d|(?:רחוב|רח['׳]|שדרות|שד['׳]|סמטת)\s+[א-ת\"״'׳ -]{2,30}?\s*\d{1,4}",
     "יש כתובת. את הכתובת המוכר שולח בעצמו", ()),
    (r"צ['׳]?ק(?![א-ת])|(?<![א-ת])ב?שיק(?![א-ת])|המחאה|גיפט ?קארד|כרטיס מתנה|ביטקוין|קריפטו|western union",
     "יש אמצעי תשלום מסוכן", ()),
    (r"מקדמה|פיקדון|פקדון", "מוזכרת מקדמה. לא לוקחים ולא מבקשים", ()),
    (r"(?<!לא )(?<!אי אפשר )(?:אשמור|שומרת? לך|אוכל לשמור|יכולה? לשמור)", "מבטיחים לשמור את הפריט", ("HOLD_OK",)),
    (r"(?<!לא )(?<!כבר לא )(?<!עוד לא )נמכר(?![א-ת])", "כתוב שזה נמכר, וזה לא נכון", ("SOLD",)),
    (r"קונה אחר|קונים אחרים|מישהו אחר|מישהי אחרת|עוד מתעניינים|הרבה (?:פניות|מתעניינים|התעניינות)|הציעו לי",
     "מוזכרים קונים אחרים", ("PENDING", "BACKUP")),
    (r"המינימום שלי|מחיר מינימום|הכי נמוך|המחיר התחתון", "חושפים את המינימום", ("FINAL",)),
    (r"בינה מלאכותית|אני בוט|קלוד|מודל שפה|הודעה אוטומטית|\bai\b|\bclaude\b", "כתוב שזה AI. כותבים בשם המוכר", ()),
    (r"[\[\]]", "נשאר מקום ריק בסוגריים מרובעים", ()),
    (r"(?<![א-ת])(?:מאתיים|מאות|אלפיים|אלף)(?![א-ת])", "המחיר במילים. כותבים במספרים", ()),
]


def guard(text, m, seller):
    """(בעיות שחוסמות, הערות)."""
    t = " ".join((text or "").split())
    if not t:
        return ["התשובה ריקה"], []
    scan = t.replace(m["spot"], " ") if len(m.get("spot") or "") > 3 else t
    low, probs, notes, mv = scan.lower(), [], [], m["move"]
    said = amounts(scan, skip=set(re.findall(r"\d+", m["item"])) - {f"{x:.0f}" for x in (m.get("offer"), m.get("lowest")) if x})
    for x in said:
        if m["lowest"] is not None and x < m["lowest"] - 0.001:
            probs.append(f"כתוב {ils(x)}, מתחת למינימום")
        elif not m["allowed"]:
            probs.append(f"כתוב {ils(x)}, ובתשובה הזאת לא אומרים מחיר")
        elif not any(abs(x - y) < 0.01 for y in m["allowed"]):
            probs.append(f"כתוב {ils(x)}, והמחיר לתשובה הזאת הוא {ils(m['price'] or m['allowed'][-1])}")
    for need in m["must"]:
        if not any(abs(x - need) < 0.01 for x in said):
            probs.append(f"חסר המחיר {ils(need)}")
    if re.search(r"(?:\+?972|(?<!\d)0)\d{8,9}(?!\d)", re.sub(r"(?<=\d)[\s().-]+(?=\d)", "", scan)):
        probs.append("יש מספר טלפון")
    for pat, why, ok in BLOCK:
        if mv not in ok and re.search(pat, low):
            probs.append(why)
    allowed = payments(seller)
    for name, pat in PAY.items():
        if name not in allowed and re.search(pat, low):
            probs.append(f"מוזכר {name}, וזה לא אמצעי תשלום שלכם")
    if not yes(seller["delivery"]) and re.search(
            r"(?<!לא )(?:אביא לך|אוכל להביא|יכולה? להביא|אפשר משלוח|יש משלוח|כולל משלוח|אשלח לך (?:את )?(?:זה|אותו|אותה|המוצר))", low):
        probs.append("מבטיחים משלוח, וזה לא בכללים שלכם")
    if not yes(seller["trades"]) and re.search(r"(?<!לא )(?<!אי )(?:אפשר להחליף|מוכנה? להחליף|נעשה החלפה)", low):
        probs.append("מציעים החלפה, וזה לא בכללים שלכם")
    n = len(t.split())
    if n > 50:
        probs.append(f"{n} מילים. מקצרים לפחות מ-40")
    if re.search(r"[\u2014\u2013]", t):
        notes.append("יש מקף ארוך. בצ'אט כמעט לא כותבים ככה")
    return list(dict.fromkeys(probs)), notes


def cmd_check(a):
    plan, m = load_plan(a.n)
    text = a.text if a.text is not None else sys.stdin.read()
    if not m["reply"]:
        print(f"FAIL  תשובה {a.n} היא {m['move']} ({MOVE_HE[m['move']]}): לא שולחים כלום ל{m['buyer']}.")
        sys.exit(1)
    probs, notes = guard(text, m, read_seller())
    m.pop("checked", None)
    if not probs:
        m["checked"] = " ".join(text.split())
    save_plan(plan)
    print(f"FAIL  לא שולחים ל{m['buyer']}:" if probs else f"PASS  אפשר לשלוח ל{m['buyer']}, בדיוק את הטקסט הזה.")
    for p in probs:
        print(f"  - {p}")
    for x in notes:
        print(f"  הערה: {x}")
    if probs:
        sys.exit(1)


NEXT_STATUS = {"COUNTER": "countered", "FINAL": "final offer", "CLOSE": "walked", "ACCEPT": "agreed",
               "PICKUP_TIMES": "agreed", "PICKUP": "pickup set", "PENDING": "backup", "BACKUP": "backup",
               "HOLD_OK": "holding", "SOLD": "told sold", "GONE": "told sold"}
STATUS_HE = {"answered": "נענה", "countered": "קיבל הצעה נגדית", "final offer": "קיבל מחיר אחרון", "walked": "נסגר בנימוס",
             "agreed": "סיכמתם", "pickup set": "איסוף נקבע", "backup": "גיבוי", "holding": "שמור", "told sold": "עודכן שנמכר",
             "fell through": "לא יצא", "sold": "נמכר"}


def cmd_sent(a):
    plan, m = load_plan(a.n)
    if not m["reply"] or not m.get("checked"):
        raise Problem(f"תשובה {a.n} לא עברה check, אז אין מה לרשום.")
    if m.get("sent"):
        print(f"תשובה {a.n} כבר רשומה.")
        return
    seller, data = read_seller(), load_deals()
    tz = zone(seller)
    now = now_in(tz)
    d = data["deals"].setdefault(deal_key(m["item"], m["buyer"]),
                                 {"item": m["item"], "buyer": m["buyer"], "my_prices": [], "offers": [], "history": []})
    d.update(status=NEXT_STATUS.get(m["move"], "answered"), updated=now.strftime("%Y-%m-%d %H:%M"))
    if m["offer"] is not None:
        d["offers"].append(m["offer"])
    if m["move"] in ("COUNTER", "FINAL"):
        d["my_prices"].append(m["price"])
    if m["move"] in DEAL:
        d["price"] = m["price"]
    if "backup_offer" in m:
        d["backup_offer"] = m["backup_offer"]
    d["history"].append({"at": d["updated"], "move": m["move"], "price": m["price"], "text": m["checked"]})
    print(f"נרשם: {m['buyer']} · {m['item']} · {MOVE_HE[m['move']]}")
    if m["move"] == "PICKUP":
        d.update(pickup=m["when"], where="אצלכם בבית" if m["home"] else m["spot"])
        path = pickup_ics(m["item"], m["buyer"], parse_when(m["when"], tz), d["where"], m["price"], seller)
        m["ics"] = str(path)
        print(f"איסוף: {fmt_dt(parse_when(m['when'], tz))}, {d['where']}\nיומן: {path}")
        if m["home"]:
            print("את הכתובת אתם שולחים בעצמכם. הסקיל אף פעם לא שולח אותה.")
    save_deals(data)
    m["sent"] = d["updated"]
    save_plan(plan)
    at = parse_when(m["last_at"], tz)
    if at:
        new = not TIMES.exists()
        with TIMES.open("a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows(([["date", "weekday", "hour"]] if new else []) + [[at.date(), at.weekday(), at.hour]])


def cmd_report(a):
    plan, _ = load_plan()
    moves, tz = plan["moves"], zone(read_seller())
    sent = [m for m in moves if m.get("sent")]
    wait = [m for m in moves if m["reply"] and not m.get("sent")]
    print(f"סיכום: {len(moves)} שיחות, {len(sent)} נענו, {len(wait)} מחכות")
    for title, group in (("נשלח", sent), ("מחכה לאישור שלכם", wait)):
        if group:
            print(f"\n{title}:")
        for m in group:
            print(f"  {m['n']}. {m['buyer']} · {m['item']} · {MOVE_HE[m['move']]}" +
                  (f" · {ils(m['price'])}" if m.get("price") is not None else ""))
            if m in wait:
                print(f"     \"{m['checked']}\"" if m.get("checked") else "     (עוד אין תשובה שעברה check)")
    for title, name, field in (("צריך אתכם", "ASK", "ask"), ("חשד להונאה, לא נענו", "STOP", "why")):
        group = [m for m in moves if m["move"] == name]
        if group:
            print(f"\n{title}:")
        for m in group:
            print(f"  {m['n']}. {m['buyer']}: {m[field]}")
    now = now_in(tz)
    soon = sorted(((parse_when(d["pickup"], tz), d) for d in load_deals()["deals"].values()
                   if d.get("status") == "pickup set" and d.get("pickup")), key=lambda x: x[0])
    soon = [(w, d) for w, d in soon if w >= now - timedelta(hours=3)]
    if soon:
        print("\nאיסופים:")
    for w, d in soon:
        print(f"  {fmt_dt(w)} · {d['item']} · {d['buyer']} · {ils(d.get('price'))} · {d.get('where', '')}")


def cmd_deals(a):
    data, seller = load_deals(), read_seller()
    tz = zone(seller)
    now = now_in(tz)
    if not data["deals"]:
        print("אין עדיין קונים.")
    for item in sorted({d["item"] for d in data["deals"].values()}):
        holder = holder_of(item, data, now, tz)
        print(item + (f" (שמור ל{holder['buyer']} ב-{ils(holder.get('price'))})" if holder else ""))
        for d in data["deals"].values():
            if d["item"] != item:
                continue
            bits = [STATUS_HE.get(d["status"], d["status"])]
            if d.get("offers"):
                bits.append("הציע/ה " + ", ".join(map(ils, d["offers"])))
            if d.get("my_prices"):
                bits.append("עניתם " + ", ".join(map(ils, d["my_prices"])))
            w = parse_when(d.get("pickup"), tz)
            if w and d["status"] == "pickup set":
                bits.append(fmt_dt(w) + (". זה עבר: נמכר? (sold או fell-through)" if w < now - timedelta(hours=3) else ""))
            print(f"  {d['buyer']}: " + " · ".join(bits))


def cmd_fell(a):
    row, data = need_item(a.item, read_items()), load_deals()
    mine = [d for d in data["deals"].values() if d["item"] == row["item"]]
    freed = [d for d in mine if d["status"] in ("pickup set", "agreed") and (not a.buyer or d["buyer"].startswith(a.buyer))]
    for d in freed:
        d["status"] = "fell through"
    save_deals(data)
    print(f"{row['item']} שוב פנוי" + (f" (היה שמור ל{', '.join(d['buyer'] for d in freed)})" if freed else ""))
    backups = sorted((d for d in mine if d["status"] == "backup"), key=lambda d: -(d.get("backup_offer") or 0))
    if backups:
        print("גיבויים: " + ", ".join(d["buyer"] + (f" ({ils(d['backup_offer'])})" if d.get("backup_offer") else "") for d in backups))
        print("לפני שכותבים להם, שואלים את המוכר.")


# ------------------------------------------------------------------ יומן ואיסופים

def ics(events, name):
    def esc(s):
        return str(s or "").replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;").replace("\n", "\\n")

    def fold(line):
        out, b = [], line.encode("utf-8")
        while len(b) > 73:
            cut = 73
            while b[cut] & 0xC0 == 0x80:
                cut -= 1
            out.append(b[:cut].decode("utf-8"))
            b = b[cut:]
        return "\r\n ".join(out + [b.decode("utf-8")])
    stamp = "%Y%m%dT%H%M%SZ"
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//marketplace-skill//he//", "CALSCALE:GREGORIAN"]
    for i, (start, minutes, title, where, note, alarms) in enumerate(events):
        s = start.astimezone(timezone.utc)
        lines += ["BEGIN:VEVENT", f"UID:{s:%Y%m%d%H%M}-{i}-{abs(hash(name)) % 10**9}@marketplace-skill",
                  f"DTSTAMP:{datetime.now(timezone.utc).strftime(stamp)}", f"DTSTART:{s.strftime(stamp)}",
                  f"DTEND:{(s + timedelta(minutes=minutes)).strftime(stamp)}", f"SUMMARY:{esc(title)}",
                  f"LOCATION:{esc(where)}", f"DESCRIPTION:{esc(note)}"]
        for mins in alarms:
            lines += ["BEGIN:VALARM", f"TRIGGER:-PT{mins}M", "ACTION:DISPLAY", f"DESCRIPTION:{esc(title)}", "END:VALARM"]
        lines.append("END:VEVENT")
    return "\r\n".join(map(fold, lines + ["END:VCALENDAR"])) + "\r\n"


def pickup_ics(item, buyer, when, where, price, seller):
    PICKUPS.mkdir(parents=True, exist_ok=True)
    path = PICKUPS / f"{slug(item)}-{when:%Y%m%d-%H%M}.ics"
    note = (f"{buyer} בא/ה לקחת {item}" + (f" ב-{ils(price)}" if price else "") + f". תשלום: {pay_words(seller)}. "
            "קודם רואים את הכסף, באפליקציה שלכם או ביד, ורק אז נותנים את המוצר.")
    path.write_bytes(ics([(when, 20, f"איסוף מרקטפלייס: {item} ({buyer})", where, note, (60, 15))], item + buyer).encode("utf-8"))
    return path


def cmd_slots(a):
    seller = read_seller()
    if not seller["free"]:
        raise Problem("אין שעות איסוף. שומרים עם: rule \"שעות איסוף\" \"א-ה 18:00-21:00\".")
    tz = zone(seller)
    now, booked = now_in(tz), booked_times(load_deals(), tz)
    print(f"שעות פנויות, {a.days} ימים קדימה:")
    for d, s, e in free_windows(seller, now, a.days):
        taken = [f"{w:%H:%M}" for w in booked if w.date() == d and s <= w.hour * 60 + w.minute < e]
        print(f"  {day_label(d, now.date())} {clock(s)}-{clock(e)}" + (f" (תפוס: {', '.join(taken)})" if taken else ""))
    for i in range(a.days + 1):
        if holiday(now.date() + timedelta(days=i)):
            print(f"  {day_label(now.date() + timedelta(days=i), now.date())}: {holiday(now.date() + timedelta(days=i))}, בלי איסופים")
    print(f"איפה: {seller['spot'] or '(לא הוגדר מקום)'}")


def cmd_pickup(a):
    seller, data = read_seller(), load_deals()
    tz = zone(seller)
    now, when = now_in(tz), parse_when(a.when, tz)
    if not when:
        raise Problem("כותבים את השעה ככה: 2026-12-28 18:30.")
    row = find_item(a.item, read_items(), strict=True)
    item = row["item"] if row else a.item
    key = deal_key(item, a.buyer)
    inside, clash = fits(when, seller, booked_times(data, tz, skip=key))
    d = data["deals"].setdefault(key, {"item": item, "buyer": a.buyer, "my_prices": [], "offers": [], "history": []})
    d.update(status="pickup set", pickup=when.strftime("%Y-%m-%d %H:%M"), where=a.where or seller["spot"],
             updated=now.strftime("%Y-%m-%d %H:%M"), price=money(a.price) or d.get("price"))
    save_deals(data)
    path = pickup_ics(item, a.buyer, when, d["where"], d["price"], seller)
    print(f"איסוף נקבע: {item} · {a.buyer} · {ils(d['price'])}\n{fmt_dt(when)}, {d['where'] or 'בלי מקום'}\nיומן: {path}")
    for cond, text in ((holiday(when.date()), f"שימו לב: זה {holiday(when.date())}."), (not inside, "זה מחוץ לשעות שהגדרתם."),
                       (clash, "יש כבר איסוף קרוב לשעה הזאת."), (when < now, "השעה הזאת כבר עברה.")):
        if cond:
            print(text)


# ------------------------------------------------------------------ פריטים, כללים ומצב

def cmd_item(a):
    rows = read_items()
    row = None if a.new else find_item(a.name, rows, strict=True)
    if not row:
        row = {"item": a.name.strip().replace("|", "/"), "list": None, "lowest": None, "status": "ready", "listed": None,
               "last_drop": None}
        rows.append(row)
    if a.rename:
        row["item"] = a.rename.strip().replace("|", "/")
    for field in ("list", "lowest"):
        if getattr(a, field) is not None:
            row[field] = money(getattr(a, field))
    if a.status:
        row["status"] = norm_status(a.status)
    if a.listed:
        row["listed"] = parse_day(a.listed)
        if not row["listed"]:
            raise Problem("כותבים תאריך ככה: 2026-12-28.")
    elif row["status"] == "listed" and not row["listed"]:
        row["listed"] = now_in(zone(read_seller())).date()
    if row["list"] is not None and row["lowest"] is not None and row["lowest"] > row["list"]:
        raise Problem(f"המינימום ({ils(row['lowest'])}) גבוה מהמחיר ({ils(row['list'])}).")
    write_items(rows)
    print(f"נשמר: {row['item']} · {ils(row['list'])} · מינימום {ils(row['lowest'])} (פרטי) · {STATUS[row['status']]}")


def cmd_rule(a):
    key = rule_key(a.name)
    if not key:
        raise Problem(f"אין כלל בשם \"{a.name}\". הכללים: {', '.join(v[0] for v in RULES.values())}.")
    if key == "free" and not parse_free(a.value):
        raise Problem("לא הבנתי את השעות. כתבו למשל: א-ה 18:00-21:00, ו 9:00-13:00.")
    label = RULES[key][0]
    HOME.mkdir(parents=True, exist_ok=True)
    lines = SELLER.read_text(encoding="utf-8").splitlines() if SELLER.exists() else ["# הכללים שלי למרקטפלייס", ""]
    lines = [x for x in lines if not (RULE_LINE.match(x) and rule_key(RULE_LINE.match(x).group(1)) == key)]
    SELLER.write_text("\n".join(lines + [f"- {label}: {a.value}"]) + "\n", encoding="utf-8")
    print(f"נשמר: {label}: {a.value}")
    if key == "free":
        print(f"הבנתי ככה: {free_text(a.value)}")


def cmd_items(a):
    today = now_in(zone(read_seller())).date()
    rows = read_items()
    print(f"{len(rows)} פריטים:" if rows else "אין עדיין פריטים.")
    for r in rows:
        print(f"  {r['item']} · {ils(r['list'])} · מינימום {ils(r['lowest'])} · {STATUS[r['status']]}" +
              (f" · {(today - r['listed']).days} ימים באוויר" if r["listed"] and r["status"] == "listed" else ""))


def cmd_status(a):
    seller, rows = read_seller(), read_items()
    print(f"התיקייה: {HOME}")
    for key, (label, _, _) in RULES.items():
        if key != "tz":
            print(f"  {label}: {seller[key] or ('חסר, צריך לשאול' if key in ('spot', 'free') else 'לא הוגדר')}")
    if seller["free"]:
        print(f"  (שעות האיסוף כפי שהובנו: {free_text(seller['free'])})")
    cmd_items(a)
    ready = seller["spot"] and seller["free"] and rows
    print("המתמקח: " + ("מוכן" if ready else "עוד לא מוכן") + ", שליחה אוטומטית " + ("פועלת" if yes(seller["autopilot"]) else "כבויה"))


# ------------------------------------------------------------------ מחיר

def cmd_price(a):
    sold = [money(x) for x in a.sold if money(x)]
    asking = [money(x) for x in a.asking if money(x)]
    if not sold and not asking:
        raise Problem("צריך מחירים: --asking (מה מבקשים באזור) או --sold (במה באמת נמכר).")
    real = len(sold) >= 4 or not asking
    kept, odd = trim(sold if real else asking)
    mid, q1, q3 = quantile(kept, 0.5), quantile(kept, 0.25), quantile(kept, 0.75)
    if real:
        list_at = up(mid * 1.1, step(mid * 1.1))
        lowest = min(near(q1, step(q1)), down(mid, step(mid)))
    else:                       # מחירים מבוקשים: בפועל סוגרים לרוב על פחות, אז לא מוסיפים כלום מעל האמצע
        list_at = near(mid, step(mid))
        lowest = min(down(q1, step(q1)), down(mid * 0.85, step(mid)))
    lowest = max(min(lowest, list_at), 1)
    print(f"בדיקת מחיר: {a.item or ''}")
    print(f"מבוסס על {len(kept)} " + ("מכירות אמיתיות" if real else "מודעות באזור. אלה מחירים שמבקשים, לא מחירים שבהם נמכר") +
          (f" (הושמטו חריגים: {', '.join(map(ils, sorted(odd)))})" if odd else ""))
    print(f"האמצע: {ils(round(mid))}, רוב המחירים בין {ils(round(q1))} ל-{ils(round(q3))}")
    print(f"מחיר לפרסום: {ils(list_at)}\nמינימום: {ils(lowest)} (פרטי, לא נכנס למודעה)")
    n = len(kept)
    print("ביטחון: " + ("גבוה" if real and n >= 8 else "בינוני" if n >= (4 if real else 6) else "נמוך, כדאי לחפש עוד"))
    if real and asking:
        print(f"באזור מבקשים {ils(min(asking))} עד {ils(max(asking))}." +
              (" יש זול יותר משלכם, אז התמונות והתיאור צריכים להצדיק את ההפרש." if min(asking) < list_at else ""))
    if a.new and money(a.new) and list_at > money(a.new) * 0.75:
        print(f"שימו לב: חדש בחנות עולה {ils(money(a.new))}. במחיר כזה הרבה קונים יעדיפו חדש.")
    if (q3 - q1) / mid > 0.6:
        print("הפערים גדולים. בדקו שמשווים אותו דגם ואותו מצב.")


# ------------------------------------------------------------------ מתי לפרסם

SEASONS = [
    ("מזגן מאוורר מצנן בריכה צידנית", (4, 5, 6, 7), "דברים של קיץ"),
    ("רדיאטור תנור מפזר חימום קמין מעיל פוך", (10, 11, 12, 1), "דברים של חורף"),
    ("ילקוט תיק קלמר מחשבון", (7, 8), "ציוד לבית הספר"),
    ("סוכה", (8, 9), "ציוד לסוכות"),
    ("אופניים קורקינט אוהל קמפינג גריל מנגל ערסל גינה", (3, 4, 5, 6), "דברים לחוץ"),
]


def cmd_when(a):
    seller = read_seller()
    tz = zone(seller)
    now = now_in(tz)
    big = a.kind == "big" if a.kind else is_big(a.item)
    free = parse_free(a.free) if a.free else None
    hist = []
    if TIMES.exists():
        with TIMES.open(newline="", encoding="utf-8") as f:
            hist = [(int(r["weekday"]), int(r["hour"]) // 3 * 3) for r in csv.DictReader(f) if r["weekday"].isdigit()]
    mine = Counter(hist).most_common(3) if len(hist) >= 15 else []
    picks = []
    for i in range(9):
        d = now.date() + timedelta(days=i)
        wd = d.weekday()
        if holiday(d):
            continue
        if mine:
            slots = [(h * 60, n, "בשעות האלה הקונים שלכם כותבים הכי הרבה") for (day, h), n in mine if day == wd]
        elif wd == 4:
            slots = [(9 * 60, 3, "שישי בבוקר, לפני שבת")]
        elif wd == 5:
            slots = [] if yes(seller["shabbat"]) else [(20 * 60 + 30, 3, "מוצאי שבת, אנשים בטלפון")]
        else:
            slots = [(18 * 60 + 30, {3: 7 if big else 5, 2: 4}.get(wd, 3),
                      "אחרי העבודה" + (", ורוב האנשים יכולים לבוא עם רכב בסוף השבוע" if big and wd == 3 else ""))]
        for t, score, why in slots:
            when = datetime(d.year, d.month, d.day, t // 60, t % 60, tzinfo=tz)
            if when > now + timedelta(minutes=20) and (free is None or any(s <= t < e for s, e in free.get(wd, []))):
                picks.append((-score, when, why))
    if not picks:
        raise Problem("אין שעה טובה ב-8 הימים הקרובים בשעות שנתתם. נסו שעות נוספות ב---free.")
    picks.sort()
    best = picks[0]
    backup = next((p for p in picks if p[1].date() != best[1].date()), None)
    print(f"מתי לפרסם: {a.item} ({'גדול, צריך רכב' if big else 'קטן'})\nלפרסם: {fmt_dt(best[1])} ({best[2]})")
    if backup:
        print(f"גיבוי: {fmt_dt(backup[1])}")
    print("להיות ליד הטלפון בשעתיים הראשונות. מי שעונה ראשון לרוב מוכר.")
    skipped = [f"{holiday(d)} ({d.day}.{d.month})" for d in (now.date() + timedelta(days=i) for i in range(9)) if holiday(d)]
    if skipped:
        print("דילגתי על: " + ", ".join(skipped))
    for ws, months, name in SEASONS:
        if words(a.item) & words(ws):
            print(f"עונה: {name}. " + ("עכשיו הזמן." if now.month in months else "עכשיו פחות העונה, אז או לחכות או לתמחר נמוך יותר."))
    print("זה מבוסס על הקונים שלכם." if mine else "פייסבוק לא מפרסמת מתי קונים גולשים. זה מבוסס על שעות פנאי, לא על נתון. "
          f"אחרי 15 הודעות שנרשמו (כרגע {len(hist)}) זה יתבסס על הקונים שלכם.")
    if a.ics:
        p = best[1]
        ev = [(p, 30, f"לפרסם במרקטפלייס: {a.item}", "", "ולהיות זמינים לשעתיים.", (10,)),
              (p + timedelta(days=3), 15, f"אין פניות על {a.item}? להחליף תמונה ראשונה", "", "", (10,)),
              (p + timedelta(days=7), 15, f"עדיין לא נמכר? ירידת מחיר על {a.item}", "", "לומר לקלוד: תוריד מחיר.", (10,))]
        path = Path(a.ics).expanduser()
        path.write_bytes(ics(ev, a.item).encode("utf-8"))
        print(f"תזכורות ליומן: {path}")


# ------------------------------------------------------------------ ירידות מחיר

def drop_plan(seller):
    text = seller["drops"]
    if no(text) and not re.search(r"\d", text):
        return None
    pct, days, weeks = re.search(r"([\d.]+)\s*%", text), re.search(r"(\d+)\s*(?:ימים|יום)", text), re.search(r"(\d+)\s*שבועות", text)
    amt = re.search(r"₪\s*(\d+)|(\d+)" + SHEKEL, text)
    every = int(days.group(1)) if days else int(weeks.group(1)) * 7 if weeks else 7
    if amt and not pct:
        return {"every": every, "to": lambda p: p - float(amt.group(1) or amt.group(2))}
    rate = float(pct.group(1)) if pct else 10.0
    return {"every": every, "to": lambda p: min(near(p * (1 - rate / 100), step(p)), p - step(p))}


def next_drop(row, plan):
    if row["list"] is None or row["lowest"] is None or not plan:
        return None
    new = max(plan["to"](row["list"]), row["lowest"])
    return new if new < row["list"] else None


def cmd_relist(a):
    seller, rows, deals = read_seller(), read_items(), load_deals()
    tz = zone(seller)
    now, plan = now_in(tz), drop_plan(seller)
    today = now.date()
    if a.done:
        row = need_item(a.done, rows)
        holder = holder_of(row["item"], deals, now, tz)
        if holder:
            raise Problem(f"{row['item']} שמור ל{holder['buyer']}. לא משנים מחיר עד שזה נסגר.")
        new = money(a.to) if a.to else next_drop(row, plan)
        if new is None:
            raise Problem("אין ירידה לעשות: או שאין מינימום, או שכבר הגעתם אליו.")
        if row["lowest"] is not None and new < row["lowest"]:
            raise Problem(f"{ils(new)} זה מתחת למינימום ({ils(row['lowest'])}).")
        print(f"נשמר: {row['item']} ירד מ-{ils(row['list'])} ל-{ils(new)}.")
        row.update(list=new, last_drop=today)
        write_items(rows)
        f = listing_file(row["item"])
        if f:
            f.write_text(re.sub(r"(?m)^(\s*מחיר:\s*).*$", lambda m: m.group(1) + ils(new), f.read_text(encoding="utf-8"), count=1),
                         encoding="utf-8")
        return
    listed = [r for r in rows if r["status"] == "listed"]
    print(f"{len(listed)} מודעות באוויר. התוכנית: {seller['drops']}")
    for r in listed:
        holder = holder_of(r["item"], deals, now, tz)
        if holder:
            text = f"שמור ל{holder['buyer']}, בלי שינוי"
        elif not r["listed"]:
            text = "חסר תאריך פרסום"
        elif not plan:
            text = "בלי ירידות מחיר, לפי הכלל שלכם"
        else:
            left = plan["every"] - (today - (r["last_drop"] or r["listed"])).days
            new = next_drop(r, plan)
            text = f"ירידה בעוד {left} ימים" if left > 0 else f"להוריד עכשיו מ-{ils(r['list'])} ל-{ils(new)}" if new else \
                "חסר מינימום" if r["lowest"] is None else "כבר במינימום. להחליף תמונה, כותרת, או לפרסם באתר נוסף"
        print(f"  {r['item']}: {text}")


# ------------------------------------------------------------------ מכירות

def listing_file(item):
    p = LISTINGS / f"{slug(item)}.md"
    return p if p.exists() else None


def cmd_sold(a):
    seller, rows, data = read_seller(), read_items(), load_deals()
    row = find_item(a.item, rows, strict=True)
    item, price = (row["item"] if row else a.item), money(a.price)
    when = parse_day(a.date) or now_in(zone(seller)).date()
    if price is None:
        raise Problem("בכמה זה נמכר? --price 550")
    HOME.mkdir(parents=True, exist_ok=True)
    new = not SALES.exists()
    days = (when - row["listed"]).days if row and row["listed"] else ""
    with SALES.open("a", newline="", encoding="utf-8-sig" if new else "utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["date", "item", "price", "asked", "where", "paid", "buyer", "days"])
        w.writerow([when, item, price, (row or {}).get("list") or "", a.where, money(a.paid) or "", a.buyer or "", days])
    if row:
        row["status"] = "sold"
        write_items(rows)
    waiting = []
    for d in data["deals"].values():
        if d["item"] == item:
            if a.buyer and d["buyer"].startswith(a.buyer):
                d["status"] = "sold"
            elif d["status"] in ("agreed", "pickup set", "backup", "countered", "answered", "holding"):
                waiting.append(d["buyer"])
    save_deals(data)
    print(f"נמכר: {item} ב-{ils(price)}" + (f", אחרי {days} ימים" if days != "" else ""))
    if a.paid:
        print(f"רווח: {ils(price - money(a.paid))}")
    f = listing_file(item)
    m = re.search(r"(?m)^\s*פורסם ב:\s*(.+)$", f.read_text(encoding="utf-8")) if f else None
    print("עכשיו לסמן \"נמכר\" ב: " + (m.group(1) if m else "פייסבוק, ובכל אתר אחר שבו פרסמתם"))
    if waiting:
        print(f"עוד מחכים: {', '.join(waiting)}. בסיבוב הבא הם יקבלו תשובה שזה נמכר.")


def cmd_sales(a):
    rows = []
    if SALES.exists():
        with SALES.open(newline="", encoding="utf-8-sig") as f:
            rows = [r for r in csv.DictReader(f) if r["date"].startswith(a.month or a.year or "")]
    if not rows:
        print("אין עדיין מכירות בתקופה הזאת.")
        return
    total = sum(float(r["price"]) for r in rows)
    print(f"{len(rows)} מכירות, סך הכול {ils(total)}")
    asked = [r for r in rows if r["asked"]]
    if asked:
        print(f"בממוצע {sum(float(r['price']) for r in asked) / sum(float(r['asked']) for r in asked) * 100:.0f}% מהמחיר שביקשתם")
    timed = [int(r["days"]) for r in rows if r["days"]]
    if timed:
        print(f"זמן ממוצע למכירה: {sum(timed) / len(timed):.0f} ימים")
    flips = [r for r in rows if r["paid"]]
    if flips:
        print(f"רווח מקנייה ומכירה: {ils(sum(float(r['price']) - float(r['paid']) for r in flips))}")
    months = Counter()
    for r in rows:
        months[r["date"][:7]] += float(r["price"])
    if len(months) > 1:
        print(" · ".join(f"{k}: {ils(v)}" for k, v in sorted(months.items())))
    for r in sorted(rows, key=lambda r: r["date"], reverse=True)[:a.last]:
        print(f"  {r['date']} · {r['item']} · {ils(float(r['price']))} · {r['where']}")


# ------------------------------------------------------------------ חבילות, מציאות וסריקת בית

def cmd_bundle(a):
    rows, parts = read_items(), []
    for name in a.items or []:
        r = need_item(name, rows)
        if r["list"] is None:
            raise Problem(f"ל{r['item']} אין מחיר.")
        parts.append((r["item"], r["list"], r["lowest"] or 0))
    for spec in a.prices or []:
        m = re.fullmatch(rf"\s*(.+?)\s*=\s*₪?\s*({NUM})\s*(?:/\s*₪?\s*({NUM}))?\s*", spec)
        if not m:
            raise Problem(f"לא הבנתי את \"{spec}\". כותבים שם=מחיר/מינימום.")
        parts.append((m.group(1), money(m.group(2)), money(m.group(3)) or 0))
    if len(parts) < 2:
        raise Problem("לחבילה צריך לפחות שני דברים.")
    total, floor, n = sum(p[1] for p in parts), sum(p[2] for p in parts), len(parts)
    off = a.discount if a.discount is not None else 10 if n <= 3 else 20 if n <= 9 else 25
    s = step(total)
    price = min(max(near(total * (1 - off / 100), s), up(floor, s)), total)
    lowest = min(max(down(price * 0.85, s), math.ceil(floor)), price)
    print(f"חבילה: {a.name}, {n} דברים\nבנפרד: {ils(total)}\nמחיר לפרסום: {ils(price)}\nמינימום: {ils(lowest)} (פרטי)")
    if a.add:
        for r in rows:
            if r["item"] in [p[0] for p in parts]:
                r["status"] = "bundled"
        rows.append({"item": a.name, "list": price, "lowest": lowest, "status": "ready", "listed": None, "last_drop": None})
        write_items(rows)
        print("נשמר ברשימת הפריטים.")


def flip(buy, prices, asking, extra):
    """מציאה: קונים ב-buy, מוכרים לפי האמצע. ממחירים מבוקשים מורידים 15%, כי לרוב סוגרים על פחות."""
    kept, _ = trim(prices)
    resale = quantile(kept, 0.5) * (0.85 if asking else 1)
    profit = resale - extra - buy
    roi = profit / buy * 100 if buy else 999
    verdict = "מצוין" if profit >= 250 and roi >= 100 else "טוב" if profit >= 150 and roi >= 50 else \
        "גבולי" if profit >= 70 and roi >= 30 else "לוותר"
    net = resale - extra
    return {"resale": resale, "profit": profit, "roi": roi, "verdict": verdict, "n": len(kept),
            "cap": max(down(min(net - 150, net / 1.5), 10), 0)}


def cmd_flip(a):
    prices = [money(x) for x in (a.sold or a.asking or []) if money(x)]
    if not prices:
        raise Problem("צריך מחירים: --sold או --asking.")
    r = flip(money(a.buy), prices, not a.sold, money(a.extra) or 0)
    print(f"{a.item or 'מציאה'}: קונים ב-{ils(money(a.buy))}, מוכרים בערך ב-{ils(round(r['resale']))} ({r['n']} מחירים)")
    print(f"רווח משוער: {ils(round(r['profit']))} ({r['roi']:.0f}%)\nהמלצה: {r['verdict']}" +
          (f", לשלם עד {ils(r['cap'])}" if r["cap"] else ""))
    if not a.sold:
        print("זה לפי מחירים שמבקשים, פחות 15%. לא לפי מכירות אמיתיות.")


def read_lines(path):
    p = Path(path).expanduser()
    if not p.exists():
        raise Problem(f"אין קובץ {p}.")
    return [[c.strip() for c in x.split("|")] for x in p.read_text(encoding="utf-8").splitlines()
            if x.strip() and not x.startswith("#")]


def cmd_flips(a):
    out = []
    for c in read_lines(a.file):
        if len(c) >= 3 and money(c[1]):
            prices = [money(x) for x in c[2].split()]
            prices = [p for p in prices if p]
            if prices:
                out.append((flip(money(c[1]), prices, not a.sold, money(a.extra) or 0), c + ["", ""]))
    out.sort(key=lambda x: -x[0]["profit"])
    print(f"{len(out)} מציאות נבדקו, מהרווחית ביותר:")
    for r, c in out:
        print(f"  {r['verdict']}: {c[0]} · מבקשים {ils(money(c[1]))} · רווח משוער {ils(round(r['profit']))}" +
              (f" · לשלם עד {ils(r['cap'])}" if r["cap"] else "") + (f" · {c[4]}" if c[4] else "") + (f"\n     {c[3]}" if c[3] else ""))


def cmd_worth(a):
    groups = {"למכור לבד": [], "לחבילה": [], "לבדוק": [], "למסור": []}
    for c in read_lines(a.file):
        c += [""] * 5
        low, high = money(c[1]), money(c[2])
        mid = None if low is None and high is None else ((low or high) + (high or low)) / 2
        big = "גדול" in c[3] or (not c[3] and is_big(c[0]))
        if mid is None or re.search(r"בטיחות|תוקף|לא בטוח|אסור", c[4]):
            g = "לבדוק"
        else:
            g = "למכור לבד" if mid >= (120 if big else 80) else "למסור" if big or mid < 10 else "לחבילה"
        groups[g].append((mid or 0, low or high or 0, high or low or 0, c))
    sell, lot = groups["למכור לבד"], groups["לחבילה"]
    lo, hi = (sum(x[i] for x in sell) + 0.8 * sum(x[i] for x in lot) for i in (1, 2))
    print(f"סריקת בית: {a.room or ''}\nשווה בערך {ils(down(lo, 10))} עד {ils(up(hi, 10))} (הערכה, לא בדיקת מחיר)")
    for g, xs in groups.items():
        if xs:
            print(f"\n{g}:")
        for mid, l, h, c in sorted(xs, key=lambda x: -x[0]):
            print(f"  {c[0]}" + (f" · {ils(l)} עד {ils(h)}" if mid else "") + (f" · {c[4]}" if c[4] else ""))
    if sell:
        print("\nלהתחיל מ: " + ", ".join(x[3][0] for x in sorted(sell, key=lambda x: -x[0])[:3]))


# ------------------------------------------------------------------ תמונות

LOOKS = {"gray": "a smooth, seamless light gray studio background", "white": "a clean, seamless white studio background",
         "wood": "a plain light wood tabletop against a soft white wall", "floor": "a plain light floor against a plain wall"}


def cmd_photo_prompt(a):
    """הפרומפט באנגלית בכוונה, ולא מזכיר את שם המוצר או את הפגמים: מודלים מוסיפים מה שכתוב להם."""
    print(f"Turn this photo into a clean product photo of the item in it. Change only the background and the light: place it on "
          f"{LOOKS[a.look]}, with soft, even light and a gentle natural shadow. Keep the item itself exactly as it is: same shape, "
          "proportions, color, material, logos and text, and every scratch, stain and sign of wear in the same place. Do not repair, "
          "clean, restyle, add or remove anything on it. Remove everything around it that is not part of it. Show the whole item, "
          "centered, with a little space around it. No props, no text, no hands.")


def cmd_photo_page(a):
    PHOTOS.mkdir(parents=True, exist_ok=True)
    cells = ""
    for pair in a.pairs:
        x, _, y = pair.partition("=")
        x, y = Path(x).expanduser().resolve(), Path(y).expanduser().resolve()
        if not (x.is_file() and y.is_file()):
            raise Problem(f"לא מצאתי את שתי התמונות של \"{pair}\". כותבים מקור.jpg=סטודיו.jpg")
        cells += "".join(f'<figure><img src="{html.escape(p.as_uri())}"><figcaption>{t}</figcaption></figure>'
                         for p, t in ((x, "הצילום שלכם"), (y, "תמונת סטודיו")))
    path = PHOTOS / f"{slug(a.item)}.html"
    path.write_text(f'<!doctype html><html lang="he" dir="rtl"><meta charset="utf-8"><title>{html.escape(a.item)}</title><style>'
                    "body{font:18px system-ui;margin:24px;background:#f5f5f7}main{display:grid;grid-template-columns:1fr 1fr;gap:16px}"
                    "figure{margin:0;background:#fff;border-radius:12px;padding:12px;text-align:center}img{width:100%;height:60vh;"
                    f'object-fit:contain}}</style><h1>{html.escape(a.item)}</h1><p>אותו מוצר? כל שריטה במקום? כלום לא נוסף?</p>'
                    f"<main>{cells}</main></html>", encoding="utf-8")
    print(f"להשוואה: {path}")


# ------------------------------------------------------------------ main

def main():
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")

    def cmd(name, fn, *args):
        p = sub.add_parser(name)
        p.set_defaults(fn=fn)
        for names, kw in args:
            p.add_argument(*names.split(), **kw)
    req, flag, many = {"required": True}, {"action": "store_true"}, {"nargs": "*", "default": []}
    cmd("status", cmd_status)
    cmd("items", cmd_items)
    cmd("item", cmd_item, ("name", {}), ("--list", {}), ("--lowest", {}), ("--status", {}), ("--listed", {}), ("--rename", {}),
        ("--new", flag))
    cmd("rule", cmd_rule, ("name", {}), ("value", {}))
    cmd("price", cmd_price, ("--item", {}), ("--sold", many), ("--asking", many), ("--new", {}))
    cmd("when", cmd_when, ("--item", req), ("--kind", {"choices": ["big", "small"]}), ("--free", {}), ("--ics", {}))
    cmd("plan", cmd_plan, ("inbox", {}), ("--json", flag))
    cmd("check", cmd_check, ("n", {"type": int}), ("text", {"nargs": "?"}))
    cmd("sent", cmd_sent, ("n", {"type": int}))
    cmd("report", cmd_report)
    cmd("deals", cmd_deals)
    cmd("fell-through", cmd_fell, ("item", {}), ("--buyer", {}))
    cmd("slots", cmd_slots, ("--days", {"type": int, "default": 6}))
    cmd("pickup", cmd_pickup, ("--item", req), ("--buyer", req), ("--when", req), ("--where", {}), ("--price", {}))
    cmd("relist", cmd_relist, ("--done", {}), ("--to", {}))
    cmd("sold", cmd_sold, ("--item", req), ("--price", req), ("--where", {"default": "מרקטפלייס"}), ("--paid", {}), ("--buyer", {}),
        ("--date", {}))
    cmd("sales", cmd_sales, ("--month", {}), ("--year", {}), ("--last", {"type": int, "default": 10}))
    cmd("bundle", cmd_bundle, ("name", {}), ("--items", many), ("--prices", many), ("--discount", {"type": float}), ("--add", flag))
    cmd("flip", cmd_flip, ("--item", {}), ("--buy", req), ("--sold", many), ("--asking", many), ("--extra", {}))
    cmd("flips", cmd_flips, ("file", {}), ("--sold", flag), ("--extra", {}))
    cmd("worth", cmd_worth, ("file", {}), ("--room", {}))
    cmd("photo-prompt", cmd_photo_prompt, ("--look", {"choices": list(LOOKS), "default": "gray"}))
    cmd("photo-page", cmd_photo_page, ("pairs", {"nargs": "+"}), ("--item", req))
    a = ap.parse_args()
    if not a.cmd:
        ap.print_help()
        return
    try:
        a.fn(a)
    except Problem as e:
        print(f"עצור: {e}")
        sys.exit(2)


if __name__ == "__main__":
    main()
