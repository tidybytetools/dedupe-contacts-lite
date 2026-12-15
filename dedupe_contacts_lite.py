#!/usr/bin/env python3
"""dedupe-contacts-lite: remove duplicate contacts from a CSV or JSON file, and say why each one was merged.

  dedupe-contacts-lite leads.csv                      # match on the email column, writes leads_deduped.csv
  dedupe-contacts-lite leads.csv --key email --key phone --keep merge
  dedupe-contacts-lite a.csv b.csv -o all.csv --region GB

Rules (all on by default, all can be switched off):
  - Gmail: dots and +tags are ignored, googlemail.com is gmail.com.
  - Shared or role inboxes (info@, sales@, support@, admin@, contact@, hello@ ...) are never a match on their
    own. Two rows with the same shared inbox merge only if a second signal agrees: a similar name or the same phone.
  - Phones are compared as E.164 (+15125550142). The country is guessed from a country column, a + or 00 prefix,
    a country-code email domain such as .co.uk, or --region.
  - Names are compared word by word with a threshold (Jaro-Winkler), ignoring case, accents and word order.
  - Every merge is explained in a _merge_reason column.

Plain code, not AI: the same input always gives the same output. Offline. Free and open source (MIT).
Part of Tidy Byte Tools. The pay-per-use cloud version is the Dataset Merge & Dedupe Actor on Apify.
"""
import argparse
import csv
import io
import json
import logging
import os
import re
import sys
import tempfile
import unicodedata

__version__ = "1.0.0"
log = logging.getLogger("dedupe-contacts-lite")
MAX_ROWS = 1_000_000

WS = re.compile(r"\s+")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
GMAIL_DOMAINS = {"gmail.com", "googlemail.com"}

ROLE_WORDS = {
    "info", "information", "sales", "support", "admin", "administrator", "administration", "contact", "contacts",
    "contactus", "hello", "hi", "hey", "team", "office", "mail", "email", "enquiries", "enquiry", "inquiries", "inquiry",
    "service", "services", "help", "helpdesk", "desk", "billing", "accounts", "account", "accounting", "invoices",
    "invoice", "payments", "finance", "payroll", "hr", "jobs", "careers", "career", "recruiting", "recruitment",
    "press", "media", "pr", "marketing", "webmaster", "postmaster", "hostmaster", "abuse", "noreply", "donotreply",
    "no", "reply", "do", "not", "feedback", "orders", "order", "booking", "bookings", "reservations", "reservation",
    "general", "customer", "customers", "customerservice", "customercare", "care", "reception", "hq", "ops",
    "operations", "security", "legal", "privacy", "compliance", "partners", "partnerships", "partner", "newsletter",
    "subscribe", "unsubscribe", "community", "social", "studio", "shop", "store", "welcome", "mailer", "daemon",
    "root", "all", "everyone", "staff", "management", "manager", "enquire", "query", "queries", "tech", "it",
    "dev", "sysadmin", "supportteam", "salesteam", "dept", "department", "us", "uk", "eu", "global", "main",
}
ROLE_SPLIT = re.compile(r"[._\-]+")
PHONE_FIELD = re.compile(r"phone|mobile|(^|[^a-z])cell([^a-z]|$)|(^|[^a-z])tel([^a-z]|$)|telephone|whatsapp|msisdn", re.I)
PHONE_CHARS = re.compile(r"^[+\d\s().\-/#x]*(?:(?:ext|x)\.?\s*\d+)?$", re.I)
NAME_FIRST = ("first_name", "firstname", "first", "given_name", "givenname", "fname", "forename")
NAME_LAST = ("last_name", "lastname", "last", "surname", "family_name", "familyname", "lname")
NAME_FULL = ("name", "full_name", "fullname", "contact_name", "contactname", "contact", "person", "display_name",
             "displayname", "customer_name", "customername")
COUNTRY_FIELDS = ("country", "country_code", "countrycode", "country_iso", "nation")
COUNTRY_NAMES = {
    "united states": "US", "usa": "US", "united states of america": "US", "america": "US", "canada": "CA",
    "united kingdom": "GB", "uk": "GB", "great britain": "GB", "england": "GB", "scotland": "GB", "wales": "GB",
    "ireland": "IE", "germany": "DE", "deutschland": "DE", "france": "FR", "spain": "ES", "italy": "IT",
    "netherlands": "NL", "belgium": "BE", "switzerland": "CH", "austria": "AT", "sweden": "SE", "norway": "NO",
    "denmark": "DK", "finland": "FI", "poland": "PL", "portugal": "PT", "australia": "AU", "new zealand": "NZ",
    "mexico": "MX", "brazil": "BR", "argentina": "AR", "chile": "CL", "japan": "JP", "south korea": "KR",
    "korea": "KR", "india": "IN", "singapore": "SG", "south africa": "ZA",
}
# Country-code email domains that really mean "this country" (io, ai, co, me, tv ... are left out on purpose).
CCTLD_REGION = {"uk": "GB", "de": "DE", "fr": "FR", "es": "ES", "it": "IT", "nl": "NL", "be": "BE", "ch": "CH",
                "at": "AT", "se": "SE", "no": "NO", "dk": "DK", "fi": "FI", "pl": "PL", "pt": "PT", "ie": "IE",
                "au": "AU", "nz": "NZ", "ca": "CA", "mx": "MX", "br": "BR", "ar": "AR", "cl": "CL", "jp": "JP",
                "kr": "KR", "in": "IN", "sg": "SG", "za": "ZA", "us": "US"}
CALLING_CODE = {"US": "1", "CA": "1", "GB": "44", "IE": "353", "DE": "49", "FR": "33", "ES": "34", "IT": "39",
                "NL": "31", "BE": "32", "CH": "41", "AT": "43", "SE": "46", "NO": "47", "DK": "45", "FI": "358",
                "PL": "48", "PT": "351", "AU": "61", "NZ": "64", "MX": "52", "BR": "55", "AR": "54", "CL": "56",
                "JP": "81", "KR": "82", "IN": "91", "SG": "65", "ZA": "27"}
TITLES = {"mr", "mrs", "ms", "miss", "mx", "dr", "prof", "sir", "jr", "sr", "ii", "iii", "iv", "phd", "md"}
EMPTY = (None, "", [], {})


# ----------------------------------------------------------------- emails
def gmail_rules(s):
    """Gmail ignores dots and anything after a + in the name part. googlemail.com is gmail.com."""
    t = s.strip()
    if not EMAIL.match(t):
        return s
    local, _, domain = t.rpartition("@")
    if domain.lower() not in GMAIL_DOMAINS:
        return s
    local = local.split("+", 1)[0].replace(".", "")
    return (local + "@gmail.com") if local else s


def is_role_inbox(s):
    """True for shared or role mailboxes such as info@, sales@, support@, no-reply@, customer.service@."""
    if not isinstance(s, str) or not EMAIL.match(s.strip()):
        return False
    local = s.strip().rpartition("@")[0].split("+", 1)[0].casefold()
    flat = re.sub(r"[^a-z0-9]", "", local)
    if re.sub(r"\d+$", "", flat) in ROLE_WORDS:
        return True
    parts = [re.sub(r"\d+$", "", p) for p in ROLE_SPLIT.split(local) if p]
    return len(parts) >= 2 and all(p in ROLE_WORDS for p in parts)


# ----------------------------------------------------------------- phones
def phone_e164(s, region="US"):
    """E.164 form of a phone number, or None when s does not look like one.
    Uses the optional phonenumbers package when it is installed, a small built-in parser otherwise."""
    t = str(s).strip()
    if not t or not PHONE_CHARS.match(t):
        return None
    if t.startswith("00"):
        t = "+" + t[2:]
    try:
        import phonenumbers
    except ImportError:
        phonenumbers = None
    if phonenumbers is not None:
        try:
            n = phonenumbers.parse(t, None if t.startswith("+") else region)
        except phonenumbers.NumberParseException:
            return None
        if not phonenumbers.is_possible_number(n):
            return None
        return phonenumbers.format_number(n, phonenumbers.PhoneNumberFormat.E164)
    body = re.sub(r"(?i)\s*(ext\.?|x)\s*\d+\s*$", "", t)
    digits = re.sub(r"\D", "", body)
    if body.startswith("+"):
        return "+" + digits if 7 <= len(digits) <= 15 else None
    code = CALLING_CODE.get(region)
    if code is None:
        return None
    if code == "1":  # US and Canada
        if len(digits) == 11 and digits[0] == "1":
            digits = digits[1:]
        return "+1" + digits if len(digits) == 10 else None
    if digits.startswith(code) and len(digits) > len(code) + 6:
        return "+" + digits
    digits = digits[1:] if digits.startswith("0") else digits
    return "+" + code + digits if 6 <= len(digits) <= 12 else None


def phone_key(s, region="US"):
    """E.164 when it parses, otherwise just the digits (so 555-0100 still equals 5550100)."""
    p = phone_e164(s, region)
    if p:
        return p
    d = re.sub(r"\D", "", re.sub(r"(?i)(ext\.?|x)\s*\d+\s*$", "", str(s)))
    return d or None


def guess_region(row, default="US"):
    """Country for phones that have no + prefix: a country column, the email domain's country code, else default."""
    low = {str(k).strip().casefold(): v for k, v in row.items()}
    for f in COUNTRY_FIELDS:
        v = low.get(f)
        if isinstance(v, str) and v.strip():
            t = v.strip().casefold()
            if len(t) == 2 and t.isalpha():
                return t.upper()
            if t in COUNTRY_NAMES:
                return COUNTRY_NAMES[t]
    for k, v in low.items():
        if "email" in k and isinstance(v, str) and "@" in v:
            tld = v.strip().rpartition(".")[2].casefold()
            if tld in CCTLD_REGION:
                return CCTLD_REGION[tld]
            break
    return default


def phones_of(row, default="US"):
    out = set()
    region = guess_region(row, default)
    for k, v in row.items():
        if isinstance(v, (str, int)) and PHONE_FIELD.search(str(k)) and str(v).strip():
            p = phone_key(str(v), region)
            if p and len(re.sub(r"\D", "", p)) >= 7:
                out.add(p)
    return out


# ----------------------------------------------------------------- names
def jaro(a, b):
    if a == b:
        return 1.0
    la, lb = len(a), len(b)
    if not la or not lb:
        return 0.0
    win = max(max(la, lb) // 2 - 1, 0)
    ma, mb = [False] * la, [False] * lb
    m = 0
    for i, ch in enumerate(a):
        for j in range(max(0, i - win), min(lb, i + win + 1)):
            if not mb[j] and b[j] == ch:
                ma[i] = mb[j] = True
                m += 1
                break
    if not m:
        return 0.0
    t = k = 0
    for i in range(la):
        if ma[i]:
            while not mb[k]:
                k += 1
            if a[i] != b[k]:
                t += 1
            k += 1
    t /= 2
    return (m / la + m / lb + (m - t) / m) / 3


def jaro_winkler(a, b, p=0.1):
    j = jaro(a, b)
    pre = 0
    for x, y in zip(a[:4], b[:4]):
        if x != y:
            break
        pre += 1
    return j + pre * p * (1 - j)


def _strip_accents(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def name_of(row):
    """The contact name of a row as clean word tokens, or []. Reads first/last or full-name columns."""
    low = {str(k).strip().casefold(): v for k, v in row.items() if isinstance(v, (str, int, float))}

    def pick(names):
        for n in names:
            v = low.get(n)
            if v is not None and str(v).strip():
                return str(v).strip()
        return ""

    first, last = pick(NAME_FIRST), pick(NAME_LAST)
    if first or last:
        text = (first + " " + last).strip()
    else:
        text = pick(NAME_FULL)
        if text.count(",") == 1:  # "Diaz, Ana" means "Ana Diaz"
            a, b = [x.strip() for x in text.split(",")]
            if a and b:
                text = b + " " + a
    text = _strip_accents(unicodedata.normalize("NFKC", text)).casefold()
    text = re.sub(r"[^\w\s']", " ", text).replace("'", "")
    return [t for t in WS.split(text.strip()) if t and t not in TITLES]


def _tok_score(x, y):
    if x == y:
        return 1.0
    if len(x) == 1 or len(y) == 1:  # an initial: "j" matches "june"
        return 0.95 if x[0] == y[0] else 0.0
    return jaro_winkler(x, y)


def name_score(a, b):
    """0..1 similarity of two token lists, or None when one of them is empty. Word order may differ."""
    if not a or not b:
        return None
    if a == b:
        return 1.0

    def one(x, y):
        if len(x) >= 2 and len(y) >= 2:
            return min(_tok_score(x[0], y[0]), _tok_score(x[-1], y[-1]))
        return jaro_winkler(" ".join(x), " ".join(y))

    s = one(a, b)
    if len(a) >= 2 and len(b) >= 2:
        s = max(s, one(a, list(reversed(b))))
    return s


# ----------------------------------------------------------------- matching
class Rules:
    def __init__(self, gmail=True, role_guard=True, phones=True, region="US", name_threshold=0.9):
        self.gmail, self.role_guard, self.phones = bool(gmail), bool(role_guard), bool(phones)
        self.region = (region or "US").strip().upper()[:2] or "US"
        try:
            t = float(name_threshold)
        except (TypeError, ValueError):
            t = 0.9
        self.name_threshold = min(1.0, max(0.5, t))


def get_path(row, path):
    cur = row
    for part in str(path).split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
    return cur


def _loose(v):
    if isinstance(v, str):
        s = unicodedata.normalize("NFKC", v)
        s = WS.sub(" ", s).strip().casefold()
        if re.match(r"^https?://", s):
            s = re.sub(r"^https?://(www\.)?", "", s).rstrip("/")
        return s
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


def norm_value(v, field, rules, region):
    s = _loose(v)
    if isinstance(s, str):
        if rules.gmail:
            s = gmail_rules(s)
        if rules.phones and PHONE_FIELD.search(str(field).rsplit(".", 1)[-1]):
            p = phone_key(s, region)
            if p:
                s = p
    return s


def key_of(row, keys, rules):
    """(key tuple, [role inboxes among the key values]); key is None when the row has no key value at all."""
    region = guess_region(row, rules.region) if rules.phones else rules.region
    vals = [norm_value(get_path(row, k), k, rules, region) for k in keys]
    if all(v in EMPTY for v in vals):
        return None, []
    roles = [v for v in vals if rules.role_guard and isinstance(v, str) and is_role_inbox(v)]
    return tuple(json.dumps(v, ensure_ascii=False, default=str) for v in vals), roles


def second_signal(new, old, rules):
    """(text) when two rows that share an inbox also share a similar name or the same phone, else None."""
    na, nb = name_of(new), name_of(old)
    sc = name_score(na, nb)
    if sc is not None and sc >= rules.name_threshold:
        return f"same name {' '.join(na)}" if sc == 1.0 else f"similar name {' '.join(na)} ~ {' '.join(nb)} ({sc:.2f})"
    common = sorted(phones_of(new, rules.region) & phones_of(old, rules.region))
    if common and (sc is None or sc >= 0.6):  # the same phone, and the names do not clearly disagree
        return f"same phone {common[0]}"
    return None


def _canon(row):
    return json.dumps({k: _loose(v) for k, v in sorted(row.items()) if not str(k).startswith("_")},
                      sort_keys=True, ensure_ascii=False, default=str)


def _plain_reason(keys, new, old_raw, rules):
    bits = []
    for i, f in enumerate(keys):
        a, b = get_path(new, f), old_raw[i]
        if a in EMPTY and b in EMPTY:
            continue
        if a == b:
            bits.append(f"same {f}")
        elif _loose(a) == _loose(b):
            bits.append(f"same {f} (case/spacing ignored)")
        elif PHONE_FIELD.search(str(f)):
            bits.append(f"same {f} as E.164 ({norm_value(a, f, rules, rules.region)})")
        elif isinstance(a, str) and "@" in a:
            bits.append(f"same {f} after Gmail rules (dots, +tag and googlemail.com ignored)")
        else:
            bits.append(f"same {f} after normalising")
    return ", ".join(bits) or "same key"


def _filled(row):
    return sum(1 for v in row.values() if v not in EMPTY)


class Group:
    __slots__ = ("row", "source", "copies", "reasons", "raw")

    def __init__(self, row, source, raw):
        self.row, self.source, self.copies, self.reasons, self.raw = row, source, 1, [], raw


class Result:
    def __init__(self):
        self.groups = []
        self.read = 0
        self.nokey = 0
        self.kept_apart = 0   # shared-inbox rows kept apart because no second signal agreed
        self.by_reason = {}

    @property
    def rows(self):
        return [g.row for g in self.groups]

    @property
    def removed(self):
        return self.read - len(self.groups)


def reason_text(g):
    if not g.reasons:
        return ""
    out = " | ".join(g.reasons[:3])
    extra = g.copies - 1 - min(3, len(g.reasons))
    return out + (f" | +{extra} more" if extra > 0 else "")


def dedupe(rows, keys=("email",), keep="first", rules=None, source=""):
    """Remove duplicate contacts. rows: iterable of dicts. Returns a Result (result.groups in first-seen order)."""
    rules = rules or Rules()
    keys = [k for k in keys if str(k).strip()]
    if not keys:
        raise ValueError("give at least one key field")
    if keep not in ("first", "last", "most-complete", "merge"):
        raise ValueError("keep must be first, last, most-complete or merge")
    res = Result()
    by_key, weak = {}, {}
    for n, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            row = {"value": row}
        res.read += 1
        k, roles = key_of(row, keys, rules)
        if k is None:
            res.nokey += 1
            res.groups.append(Group(row, source, None))
            continue
        raw = [get_path(row, f) for f in keys]
        target, why = None, ""
        if roles:
            cands = weak.get(k, [])
            for g in cands:
                text = second_signal(row, g.row, rules)
                if text is None and _canon(row) == _canon(g.row):
                    target, why = g, f"identical row (shared inbox {roles[0]})"
                    break
                if text is not None:
                    target, why = g, f"shared inbox {roles[0]} + {text}"
                    break
            if target is None:
                if cands:
                    res.kept_apart += 1
                g = Group(row, source, raw)
                weak.setdefault(k, []).append(g)
                res.groups.append(g)
                continue
        else:
            target = by_key.get(k)
            if target is None:
                g = Group(row, source, raw)
                by_key[k] = g
                res.groups.append(g)
                continue
            why = _plain_reason(keys, row, target.raw, rules)
        # fold row into target
        kind = ("shared_inbox_plus_name" if "name" in why else "shared_inbox_plus_phone") if why.startswith("shared inbox") \
            else "identical_row" if why.startswith("identical") else "gmail_rules" if "Gmail" in why \
            else "phone_e164" if "E.164" in why else "same_key"
        res.by_reason[kind] = res.by_reason.get(kind, 0) + 1
        target.copies += 1
        if len(target.reasons) < 40:
            target.reasons.append(f"input row {n}: {why}")
        if keep == "last" or (keep == "most-complete" and _filled(row) > _filled(target.row)):
            target.row, target.source = row, source
        elif keep == "merge":
            merged = dict(target.row)
            for kk, vv in row.items():
                if merged.get(kk) in EMPTY and vv not in EMPTY:
                    merged[kk] = vv
            target.row = merged
    return res


# ----------------------------------------------------------------- files
def read_rows(path):
    """Rows (dicts) from a CSV, JSON or JSON Lines file. Use - for standard input."""
    if path == "-":
        data = sys.stdin.buffer.read()
    else:
        with open(path, "rb") as f:
            data = f.read()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    t = text.strip()
    if not t:
        return []
    if t[0] in "[{":
        try:
            d = json.loads(t)
            if isinstance(d, dict):
                for key in ("items", "data", "results", "rows", "records"):
                    if isinstance(d.get(key), list):
                        return d[key]
                return [d]
            return d if isinstance(d, list) else [{"value": d}]
        except json.JSONDecodeError:
            out = []
            for i, line in enumerate(t.splitlines(), 1):
                line = line.strip().rstrip(",")
                if not line or line in "[]":
                    continue
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError as e:
                    raise ValueError(f"{path}: line {i} is not valid JSON ({e.msg})") from None
            return out
    try:
        dialect = csv.Sniffer().sniff(t[:5000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return list(csv.DictReader(io.StringIO(t), dialect=dialect))


def _columns(rows):
    cols = []
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    return cols


def write_atomic(path, text):
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".dedupe-", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def render(rows, fmt):
    if fmt == "json":
        return json.dumps(rows, ensure_ascii=False, indent=2, default=str) + "\n"
    if fmt == "jsonl":
        return "".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in rows)
    buf = io.StringIO()
    cols = _columns(rows)
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v) for k, v in r.items()})
    return buf.getvalue()


def main(argv=None):
    p = argparse.ArgumentParser(prog="dedupe-contacts-lite",
                                description="Remove duplicate contacts from CSV or JSON files and explain every merge. Offline.")
    p.add_argument("files", nargs="+", help="CSV, JSON or JSON Lines files (several are merged first). Use - for stdin")
    p.add_argument("-o", "--output", help="file to write (default: <first file>_deduped.csv). Use - for stdout")
    p.add_argument("--key", action="append", metavar="FIELD",
                   help="field to match on; repeat or use commas (default: email). Dots reach nested JSON fields")
    p.add_argument("--keep", default="first", choices=["first", "last", "most-complete", "merge"],
                   help="which copy to keep (merge fills blanks from the other copies)")
    p.add_argument("--format", choices=["csv", "json", "jsonl"], help="output format (default: from the output name)")
    p.add_argument("--region", default="US", help="country for phone numbers with no + prefix (default US)")
    p.add_argument("--name-threshold", type=float, default=0.9, help="0.5 to 1; how alike names must be (default 0.9)")
    p.add_argument("--no-gmail", action="store_true", help="do not ignore Gmail dots, +tags and googlemail.com")
    p.add_argument("--no-role-guard", action="store_true", help="match shared inboxes (info@ ...) like any other value")
    p.add_argument("--no-phones", action="store_true", help="do not compare phone columns as E.164")
    p.add_argument("--no-meta", action="store_true", help="do not add the _copies and _merge_reason columns")
    p.add_argument("--report", help="also write a JSON report with the counts and every merge")
    p.add_argument("--overwrite", action="store_true", help="replace the output file if it is already there")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO if a.verbose else logging.WARNING, format="%(message)s")
    region = a.region.strip().upper()
    if len(region) != 2 or not region.isalpha():
        p.error("--region must be a 2-letter country code like US, GB or DE")
    rows = []
    for f in a.files:
        if f != "-" and not os.path.isfile(f):
            print(f"error: file not found: {f}", file=sys.stderr)
            return 2
        try:
            got = read_rows(f)
        except (ValueError, OSError, csv.Error) as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        for r in got:
            rows.append((f, r))
        if len(rows) > MAX_ROWS:
            print(f"error: more than {MAX_ROWS:,} rows. Split the file.", file=sys.stderr)
            return 2
    if not rows:
        print("error: no rows found", file=sys.stderr)
        return 2
    keys = [k.strip() for item in (a.key or []) for k in item.split(",") if k.strip()]
    if not keys:
        cols = _columns([r for _f, r in rows if isinstance(r, dict)])
        pick = [c for c in cols if c.strip().casefold() in ("email", "e-mail", "email_address", "emailaddress")] or \
               [c for c in cols if "mail" in c.casefold()]
        if not pick:
            print("error: no email column found. Say which fields to match on with --key.", file=sys.stderr)
            return 2
        keys = [pick[0]]
    rules = Rules(gmail=not a.no_gmail, role_guard=not a.no_role_guard, phones=not a.no_phones, region=region,
                  name_threshold=a.name_threshold)
    res = dedupe((r for _f, r in rows), keys, a.keep, rules)
    out_rows = []
    for g in res.groups:
        r = dict(g.row) if isinstance(g.row, dict) else {"value": g.row}
        if not a.no_meta:
            r["_copies"] = g.copies
            if g.reasons:
                r["_merge_reason"] = reason_text(g)
        out_rows.append(r)
    if not a.no_meta and any("_merge_reason" in r for r in out_rows):
        for r in out_rows:
            r.setdefault("_merge_reason", "")
    out = a.output or os.path.splitext(a.files[0] if a.files[0] != "-" else "contacts")[0] + "_deduped.csv"
    fmt = a.format or ("json" if out.endswith(".json") else "jsonl" if out.endswith((".jsonl", ".ndjson")) else "csv")
    body = render(out_rows, fmt)
    if out == "-":
        sys.stdout.write(body)
    else:
        if any(os.path.abspath(out) == os.path.abspath(f) for f in a.files if f != "-"):
            print("error: the output file is one of the input files. Pick another name.", file=sys.stderr)
            return 2
        if os.path.exists(out) and not a.overwrite:
            print(f"error: {out} already exists. Add --overwrite to replace it.", file=sys.stderr)
            return 2
        write_atomic(out, body)
    if a.report:
        if os.path.exists(a.report) and not a.overwrite:
            print(f"error: {a.report} already exists. Add --overwrite to replace it.", file=sys.stderr)
            return 2
        write_atomic(a.report, json.dumps({
            "rows_read": res.read, "rows_kept": len(res.groups), "duplicates_removed": res.removed,
            "rows_without_key": res.nokey, "shared_inbox_rows_kept_apart": res.kept_apart,
            "merges_by_reason": res.by_reason, "keys": keys, "keep": a.keep,
            "merges": [{"kept_row": g.row, "copies": g.copies, "reasons": g.reasons} for g in res.groups if g.reasons],
        }, ensure_ascii=False, indent=2, default=str) + "\n")
    msg = f"read {res.read}, kept {len(res.groups)}, removed {res.removed}"
    if res.kept_apart:
        msg += f"; {res.kept_apart} shared-inbox row(s) kept apart (no second signal)"
    print(msg + (f" -> {out}" if out != "-" else ""), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
