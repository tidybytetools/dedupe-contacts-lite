<p>
  <a href="https://github.com/tidybytetools">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/tidybytetools/base64-lite/main/assets/tidybytetools-lockup-dark.png">
      <img alt="Tidy Byte Tools" src="https://raw.githubusercontent.com/tidybytetools/base64-lite/main/assets/tidybytetools-lockup-light.png" height="44">
    </picture>
  </a>
</p>

# dedupe-contacts-lite

[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](https://github.com/tidybytetools/dedupe-contacts-lite/blob/main/LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![Tests](https://github.com/tidybytetools/dedupe-contacts-lite/actions/workflows/tests.yml/badge.svg)](https://github.com/tidybytetools/dedupe-contacts-lite/actions/workflows/tests.yml)

Free tool that removes duplicate contacts from a CSV or JSON file and tells you why each row was merged. It knows that `ana.diaz+news@gmail.com` and `anadiaz@gmail.com` are the same inbox, and that `info@acme.com` is not a person, so two different people who share it are not merged.

Plain code, not AI, so the same input always gives the same output. Runs on your own computer, offline. Your files are never changed. No dependencies. MIT license. Python 3.10 and newer, on Windows, Mac and Linux.

This is the free twin of the [Dataset Merge & Dedupe](https://apify.com/tidybytetools/dataset-merge-dedupe?utm_source=github&utm_medium=readme&utm_campaign=dedupe-contacts-lite) Actor on Apify. Both use the same rules. The Actor runs in the cloud on big lists and Apify datasets, and costs $0.0002 per row kept.

## Install

```
pip install git+https://github.com/tidybytetools/dedupe-contacts-lite
```

Or use pipx, which keeps it in its own space: `pipx install git+https://github.com/tidybytetools/dedupe-contacts-lite`

Optional: `pip install "dedupe-contacts-lite[phones] @ git+https://github.com/tidybytetools/dedupe-contacts-lite"` adds the `phonenumbers` package for exact phone rules in every country. Without it, a small built-in parser covers the US, Canada and about 30 other countries.

## Example

A real run on the sample file in this repo (`samples/contacts.csv`):

```
$ dedupe-contacts-lite samples/contacts.csv
read 7, kept 4, removed 3; 1 shared-inbox row(s) kept apart (no second signal) -> samples/contacts_deduped.csv
```

| name | email | phone | _copies | _merge_reason |
|---|---|---|---|---|
| Ana Diaz | ana.diaz@gmail.com | (512) 422-6781 | 3 | input row 2: same email after Gmail rules (dots, +tag and googlemail.com ignored) \| input row 3: same email after Gmail rules (dots, +tag and googlemail.com ignored) |
| Bo Chen | info@acme.com | 646-688-3178 | 2 | input row 5: shared inbox info@acme.com + same phone +16466883178 |
| Cy Wu | info@acme.com | 415-555-0132 | 1 | |
| Dee Park | dee@globex.com | | 1 | |

Bo Chen and Cy Wu both write from `info@acme.com`, but their names and phones differ, so they stay two people.

## Use it

```
dedupe-contacts-lite leads.csv                                  # matches on the email column
dedupe-contacts-lite leads.csv --key email --key phone --keep merge
dedupe-contacts-lite jan.csv feb.csv -o all.csv --region GB     # merge several files, then dedupe
dedupe-contacts-lite leads.json -o clean.jsonl --report report.json
```

Run `dedupe-contacts-lite --help` to see every option. In Python:

```python
import dedupe_contacts_lite as d
result = d.dedupe(rows, keys=["email"], keep="first")
for group in result.groups:
    print(group.row, group.copies, d.reason_text(group))
```

## The rules

1. **Gmail.** Dots and `+tags` are ignored, and `googlemail.com` is `gmail.com`. Other domains are never changed, because `jo.hn@acme.com` and `john@acme.com` can be two people.
2. **Shared inboxes.** `info@`, `sales@`, `support@`, `admin@`, `contact@`, `hello@`, `team@`, `billing@`, `no-reply@` and similar are never a match on their own. Two rows with the same shared inbox merge only if the names are alike (Jaro-Winkler, word by word, accents and word order ignored, threshold 0.9) or the phone is the same. If the phone is the same but the names clearly differ, the rows stay apart. Two completely identical rows still merge.
3. **Phones.** Columns named phone, mobile, cell, tel and similar are compared as E.164. For numbers with no `+`, the country comes from a country column, a `00` prefix, a country-code email domain such as `.co.uk`, or `--region` (default US).
4. **Every merge is explained** in a `_merge_reason` column. `_copies` says how many rows each kept row stands for.
5. Rows with no value in the match fields are always kept.

Every rule can be turned off: `--no-gmail`, `--no-role-guard`, `--no-phones`.

## How well it works

On the [Tidy Byte Tools benchmark](https://github.com/tidybytetools/benchmarks) contacts case (292 rows, 160 real people, with case and spacing changes, Gmail dots and +tags, phone formats and shared inboxes):

| | Duplicates left | Different people merged |
|---|---|---|
| Match on lowercase email only | 4 | 6 |
| **dedupe-contacts-lite** | **0** | **1** |

The one left over is by design: two different people with the same name and the very same address cannot be told apart by anything except their phone. The test file `tests/fixtures/contacts.csv` is that case.

## Good to know

- It never changes your input. It writes a new file, and it will not replace a file that is already there unless you add `--overwrite`.
- New files are written to a temporary name first and then moved into place, so a crash never leaves a half-written file.
- Exit codes: `0` ok, `2` bad input or options.
- CSV delimiters (comma, semicolon, tab, pipe) are detected. UTF-8 and Windows-1252 files both work.

## Honest limits (this is the free version)

- It matches exactly on the fields you pick (after the rules above). It does not do fuzzy matching on addresses or company names.
- Everything is held in memory, so it stops at 1,000,000 rows. The Apify Actor keeps rows on disk and handles larger lists.
- It reads files, not Apify datasets.

## Tests

```
python -m unittest discover -s tests -v
```

## Benchmark

- On 292 contact rows (160 real people): dedupe-contacts-lite leaves 0 duplicates and wrongly merges 1 pair. recordlinkage: 0 left, 1 wrong merge (a tie). pandas with lowercased emails: 4 left, 6 wrong merges.

![Benchmark chart](https://tidybytetools.com/benchmarks/charts/dedupe-left.png)

All numbers, charts, losses and how to rerun it: [tidybytetools.com/benchmarks](https://tidybytetools.com/benchmarks/). Benchmark run: 2026-12-21 17:01 UTC.

## Links

- [Apify cloud version](https://apify.com/tidybytetools/dataset-merge-dedupe?utm_source=github&utm_medium=readme&utm_campaign=dedupe-contacts-lite)
- [Tidy Byte Tools](https://tidybytetools.com/?utm_source=github&utm_medium=readme&utm_campaign=dedupe-contacts-lite): more free and paid developer tools

Made by Tidy Byte Tools. If this helped, a star helps others find it.
