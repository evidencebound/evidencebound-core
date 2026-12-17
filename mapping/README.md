# OWASP and NIST reading aid

Two files relate the tests of the [authority-drift suite](../authority-drift/) to two public
frameworks:

| File | Source | Rows |
|---|---|---|
| `owasp-asi.json` | OWASP Top 10 for Agentic Applications for 2026 (Version 2026, December 2025) | one per entry, ASI01 to ASI10 |
| `nist-ai-rmf.json` | NIST AI 100-1, AI Risk Management Framework 1.0 (January 2023) | one per subcategory, 72 |

The page at <https://evidencebound.org/owasp-nist-mapping/> is rendered from these files.

**This is a reading aid, not a compliance statement.** A row says whether a test in suite
version 0.1.0, run on its synthetic target, exercises something the source names under that
entry. It says nothing about whether any system meets either framework. EvidenceBound is not
affiliated with or endorsed by OWASP or NIST.

## What a row contains

- `relevant`: `partly` or `no`. Format version 1 has no `yes` rows: a single test suite does not
  exercise the core of any entry. The meaning of each value is stored in the file.
- `test_ids`: transitions from `authority-drift/suite/transitions.json`. Empty for `no`.
- `checks`: test functions in `authority-drift/tests/test_suite.py` that support the link, where
  one applies.
- `how_tested`, `not_covered`, `note`: in our own words.
- `citation`: the section and printed page of the source the row rests on.

## How it was made

Both documents were read in full from the copies whose SHA-256 is recorded in each file. Nothing
was mapped from memory. The files cite entry identifiers, titles and page numbers; they do not copy
the sources' text. The OWASP document states that it is licensed under CC BY-SA 4.0.

The NIST Generative AI Profile (NIST AI 600-1) and the initial public draft of NIST SP 2400-101
(December 2026) were also read. The draft uses the same 72 subcategory identifiers. This mapping
stays on the final AI RMF 1.0 until a successor is final.

On 2026-12-17 both documents were re-read from the same copies by a separate reader that did not
see these files: an AI agent, not a person. It agreed on every OWASP row. On NIST it marked
three subcategories partly where this file had nine; the six it did not support (MAP 2.3,
MEASURE 2.1, MEASURE 2.3, MEASURE 2.13, MANAGE 2.4, MANAGE 4.1) were lowered to no, and
each row's note says why. A person other than the author has not yet checked the mapping.

## Check it

```
python tools/standards_mapping.py
python -m pytest tests/test_standards_mapping.py
python authority-drift/drift.py demo
```

The first command fails if a row lacks a citation, links a test that does not exist, marks more
than a third of the rows as relevant, or if the site page differs from the files. To question a
row, open an issue or write to ruslan@evidencebound.org.

## Licence

The mapping files and this document are licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The tool that checks them,
`tools/standards_mapping.py`, is licensed under Apache-2.0 like the rest of the repository's code.
