import csv
import io
import json
import os
import sys
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import dedupe_contacts_lite as d  # noqa: E402

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def rd(path, mode="r"):
    with open(path, mode, **({} if "b" in mode else {"encoding": "utf-8"})) as f:
        return f.read()


def wr(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def csv_rows(path):
    return list(csv.DictReader(io.StringIO(rd(path))))


def run(rows, keys=("email",), keep="first", **rules):
    return d.dedupe(rows, keys, keep, d.Rules(**rules))


def reasons(res):
    return [d.reason_text(g) for g in res.groups]


class Gmail(unittest.TestCase):
    def test_dots_plus_and_googlemail(self):
        rows = [{"email": "Ana.Diaz@Gmail.Com"}, {"email": "anadiaz@gmail.com"}, {"email": "ana.diaz+news@gmail.com"},
                {"email": "a.n.a.d.i.a.z@googlemail.com"}]
        res = run(rows)
        self.assertEqual(len(res.groups), 1)
        self.assertEqual(res.removed, 3)
        self.assertIn("Gmail", reasons(res)[0])

    def test_other_domains_are_never_changed(self):
        self.assertEqual(len(run([{"email": "jo.hn@acme.com"}, {"email": "john@acme.com"}, {"email": "john+x@acme.com"}]).groups), 3)

    def test_can_be_switched_off(self):
        self.assertEqual(len(run([{"email": "a.b@gmail.com"}, {"email": "ab@gmail.com"}], gmail=False).groups), 2)

    def test_case_and_spaces(self):
        res = run([{"email": "Bo@Acme.com"}, {"email": "  bo@acme.com "}])
        self.assertEqual(len(res.groups), 1)
        self.assertIn("same email", reasons(res)[0])
        self.assertNotIn("Gmail", reasons(res)[0])


class SharedInboxes(unittest.TestCase):
    def test_detection(self):
        for loc in ["info", "sales", "support", "admin", "contact", "hello", "Office", "no-reply", "customer.service",
                    "help", "billing", "team", "info+web"]:
            self.assertTrue(d.is_role_inbox(loc + "@acme.com"), loc)
        for loc in ["john.smith", "ana", "j.diaz", "sales.emea", "informant", "supporter", "maria"]:
            self.assertFalse(d.is_role_inbox(loc + "@acme.com"), loc)

    def test_never_merged_on_its_own(self):
        rows = [{"first_name": "Ana", "last_name": "Diaz", "email": "info@acme.com", "phone": "512-422-6781"},
                {"first_name": "Bo", "last_name": "Chen", "email": "INFO@acme.com", "phone": "646-688-3178"}]
        res = run(rows)
        self.assertEqual(len(res.groups), 2)
        self.assertEqual(res.kept_apart, 1)

    def test_no_second_signal_means_apart(self):
        self.assertEqual(len(run([{"email": "sales@acme.com", "city": "Austin"}, {"email": "sales@acme.com", "city": "Boston"}]).groups), 2)

    def test_merges_with_matching_name(self):
        rows = [{"first_name": "June", "last_name": "Ito", "email": "support@globex.com", "phone": "718-770-4867"},
                {"first_name": "JUNE", "last_name": "ITO", "email": "Support@Globex.com", "phone": "000"}]
        res = run(rows)
        self.assertEqual(len(res.groups), 1)
        self.assertIn("shared inbox support@globex.com", reasons(res)[0])
        self.assertIn("name", reasons(res)[0])

    def test_merges_with_same_phone_in_another_format(self):
        rows = [{"name": "Acme Desk", "email": "info@acme.com", "phone": "(512) 422-6781"},
                {"name": "", "email": "info@acme.com", "phone": "+1 512-422-6781"}]
        res = run(rows)
        self.assertEqual(len(res.groups), 1)
        self.assertIn("same phone +15124226781", reasons(res)[0])

    def test_same_phone_but_clearly_different_names_stays_apart(self):
        rows = [{"first_name": "Ana", "last_name": "Diaz", "email": "info@acme.com", "phone": "512-422-6781"},
                {"first_name": "Bo", "last_name": "Chen", "email": "info@acme.com", "phone": "512-422-6781"}]
        self.assertEqual(len(run(rows).groups), 2)

    def test_identical_rows_still_merge(self):
        r = {"email": "info@acme.com", "note": "x"}
        res = run([r, dict(r)])
        self.assertEqual(len(res.groups), 1)
        self.assertIn("identical row", reasons(res)[0])

    def test_guard_can_be_switched_off(self):
        rows = [{"name": "Ana Diaz", "email": "info@acme.com"}, {"name": "Bo Chen", "email": "info@acme.com"}]
        self.assertEqual(len(run(rows, role_guard=False).groups), 1)

    def test_composite_key(self):
        rows = [{"name": "Ana Diaz", "company": "Acme", "email": "info@acme.com"},
                {"name": "Bo Chen", "company": "Acme", "email": "info@acme.com"}]
        self.assertEqual(len(run(rows, keys=("email", "company")).groups), 2)

    def test_personal_inbox_merges_on_email_alone(self):
        self.assertEqual(len(run([{"name": "Ana Diaz", "email": "ana@acme.com"}, {"name": "A. Diaz Jr", "email": "ANA@acme.com"}]).groups), 1)

    def test_two_people_one_inbox(self):
        rows = [{"name": "Ana Diaz", "email": "info@acme.com"}, {"name": "Bo Chen", "email": "info@acme.com"},
                {"name": "ana  diaz", "email": "INFO@acme.com"}]
        res = run(rows)
        self.assertEqual([g.copies for g in res.groups], [2, 1])


class Names(unittest.TestCase):
    def s(self, a, b):
        return d.name_score(d.name_of({"name": a}), d.name_of({"name": b}))

    def test_scores(self):
        self.assertGreaterEqual(self.s("Jon Smith", "John Smith"), 0.9)
        self.assertEqual(self.s("Diaz, Ana", "Ana Diaz"), 1.0)
        self.assertEqual(self.s("José García", "Jose Garcia"), 1.0)
        self.assertGreaterEqual(self.s("J. Smith", "John Smith"), 0.9)
        self.assertLess(self.s("June Ito", "Jane Ito"), 0.9)
        self.assertLess(self.s("Ana Diaz", "Bo Chen"), 0.6)
        self.assertIsNone(self.s("", "Bo Chen"))

    def test_threshold_option(self):
        rows = [{"name": "Jon Smith", "email": "info@acme.com"}, {"name": "John Smith", "email": "info@acme.com"}]
        self.assertEqual(len(run(rows).groups), 1)
        self.assertEqual(len(run(rows, name_threshold=1.0).groups), 2)


class Phones(unittest.TestCase):
    def test_e164_key(self):
        rows = [{"phone": "718-770-4867 ext. 12"}, {"phone": "(718) 770 4867"}, {"phone": "1.718.770.4867"}, {"phone": "+17187704867"}]
        res = run(rows, keys=("phone",))
        self.assertEqual(len(res.groups), 1)
        self.assertIn("E.164", reasons(res)[0])

    def test_country_guess(self):
        rows = [{"phone": "020 7946 0958", "country": "GB"}, {"phone": "+44 20 7946 0958", "country": ""},
                {"phone": "0044 20 7946 0958"}, {"phone": "(212) 555-0147", "country": "United States"}]
        self.assertEqual([g.copies for g in run(rows, keys=("phone",)).groups], [3, 1])

    def test_country_from_email_domain(self):
        self.assertEqual(d.guess_region({"email": "x@firm.co.uk"}), "GB")
        self.assertEqual(d.guess_region({"email": "x@startup.io"}), "US")
        self.assertEqual(d.guess_region({"email": "x@startup.io", "country": "Germany"}), "DE")

    def test_other_columns_untouched(self):
        self.assertEqual(len(run([{"zip": "78701-1234"}, {"zip": "787011234"}], keys=("zip",)).groups), 2)

    def test_switch_off(self):
        self.assertEqual(len(run([{"phone": "718-770-4867"}, {"phone": "7187704867"}], keys=("phone",), phones=False).groups), 2)


class Reasons(unittest.TestCase):
    def test_only_merged_rows_have_one(self):
        res = run([{"email": "a@x.com"}, {"email": "A@x.com"}, {"email": "b@x.com"}])
        self.assertTrue(res.groups[0].reasons)
        self.assertFalse(res.groups[1].reasons)

    def test_more_than_three(self):
        res = run([{"email": "a@x.com"}] * 6)
        text = d.reason_text(res.groups[0])
        self.assertEqual(text.count("input row"), 3)
        self.assertTrue(text.endswith("+2 more"))


class BenchmarkContacts(unittest.TestCase):
    """292 rows, 160 real people (synthetic, from the Tidy Byte Tools benchmark)."""

    @classmethod
    def setUpClass(cls):
        cls.rows = csv_rows(os.path.join(FIX, "contacts.csv"))
        cls.truth = json.loads(rd(os.path.join(FIX, "truth.json")))

    def score(self, res):
        ents = Counter(self.truth["rows"][g.row["rid"]]["entity"] for g in res.groups)
        return len(res.groups) - len(ents), self.truth["entities"] - len(ents)

    def test_rules_off_is_plain_email_matching(self):
        res = run(self.rows, gmail=False, role_guard=False, phones=False)
        self.assertEqual(self.score(res), (4, 6))  # 4 duplicates left, 6 people merged by mistake

    def test_with_rules(self):
        res = run(self.rows)
        left, lost = self.score(res)
        self.assertEqual(left, 0)
        # one left over by design: two different people are both "Zoe Diaz" with the very same address
        self.assertEqual(lost, 1)
        self.assertEqual(len(res.groups), 159)
        self.assertEqual(res.kept_apart, 5)

    def test_every_merged_row_is_explained(self):
        for g in run(self.rows).groups:
            self.assertEqual(g.copies > 1, bool(g.reasons))


class Cli(unittest.TestCase):
    def call(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = d.main(list(argv))
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.src = os.path.join(self.tmp.name, "leads.csv")
        with open(self.src, "w", encoding="utf-8", newline="") as f:
            f.write("name,email,phone\nAna Diaz,ana.diaz@gmail.com,512-422-6781\nANA DIAZ,anadiaz+x@gmail.com,\n"
                    "Bo,info@acme.com,111-222-3333\nCy,info@acme.com,444-555-6666\n")

    def test_default_run(self):
        code, _o, err = self.call(self.src)
        self.assertEqual(code, 0)
        out = os.path.join(self.tmp.name, "leads_deduped.csv")
        rows = csv_rows(out)
        self.assertEqual(len(rows), 3)
        self.assertIn("Gmail", rows[0]["_merge_reason"])
        self.assertIn("kept 3", err)
        self.assertIn("kept apart", err)

    def test_never_overwrites(self):
        self.call(self.src)
        code, _o, err = self.call(self.src)
        self.assertEqual(code, 2)
        self.assertIn("already exists", err)
        self.assertEqual(self.call(self.src, "--overwrite")[0], 0)

    def test_input_is_not_changed(self):
        before = rd(self.src, "rb")
        self.call(self.src)
        self.assertEqual(rd(self.src, "rb"), before)

    def test_json_output_and_stdout(self):
        code, out, _e = self.call(self.src, "-o", "-", "--format", "json", "--no-meta")
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)), 3)
        self.assertNotIn("_copies", out)

    def test_report(self):
        rep = os.path.join(self.tmp.name, "r.json")
        self.assertEqual(self.call(self.src, "--report", rep)[0], 0)
        data = json.loads(rd(rep))
        self.assertEqual((data["rows_read"], data["rows_kept"], data["shared_inbox_rows_kept_apart"]), (4, 3, 1))

    def test_missing_file_and_no_email_column(self):
        self.assertEqual(self.call(os.path.join(self.tmp.name, "nope.csv"))[0], 2)
        p = os.path.join(self.tmp.name, "x.csv")
        wr(p, "a,b\n1,2\n")
        code, _o, err = self.call(p)
        self.assertEqual(code, 2)
        self.assertIn("--key", err)

    def test_keep_merge_fills_blanks(self):
        out = os.path.join(self.tmp.name, "m.csv")
        self.call(self.src, "-o", out, "--keep", "merge")
        rows = csv_rows(out)
        self.assertEqual(rows[0]["phone"], "512-422-6781")

    def test_two_files_are_merged(self):
        other = os.path.join(self.tmp.name, "b.csv")
        wr(other, "name,email\nAna D,A.N.A.DIAZ@gmail.com\n")
        out = os.path.join(self.tmp.name, "all.csv")
        self.assertEqual(self.call(self.src, other, "-o", out)[0], 0)
        self.assertEqual(len(csv_rows(out)), 3)


if __name__ == "__main__":
    unittest.main()
