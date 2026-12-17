# EBCJ-1 Conformance Corpus

This directory is the language-neutral conformance target for EvidenceBound canonicalization version `EBCJ-1`.

`vectors.json` contains fixed source JSON values, the exact expected UTF-8 canonical JSON text, the corresponding byte-level hex representation, and SHA-256 digests for representative EvidenceBound domains. A conforming runtime can consume the JSON values independently and compare its output byte-for-byte with these vectors.

The digest rule is:

```text
SHA-256("evidencebound:<domain>:EBCJ-1\0" || canonical_bytes(value))
```

## Semantics represented

EBCJ-1 supports JSON `null`, booleans, integers, Unicode strings, arrays, and string-keyed objects. Object keys are sorted lexicographically, JSON separators are compact, and output is UTF-8 with non-ASCII characters preserved rather than ASCII-escaped.

EBCJ-1 performs **no Unicode normalization**. The `unicode-composed` and `unicode-decomposed` vectors are intentionally different byte sequences and digests even though they may render similarly.

EBCJ-1 is an EvidenceBound format. It is **not** a claim of RFC 8785/JCS compliance.

## Edge-case vectors

`vectors-edge.json` has the same format as `vectors.json` and adds edge cases that a second runtime is likely to get wrong. The file is ASCII-only: every non-ASCII character is a JSON `\u` escape, so invisible or normalizable characters survive editors and transports. It covers:

- empty strings, arrays, objects and keys, and nested empty containers;
- string escaping: `\b \t \n \f \r`, other C0 controls as `\u00XX` with lowercase hex, quote and backslash. Nothing else is escaped: U+007F, C1 controls, U+2028/U+2029, U+FEFF, noncharacters, `/` and all other non-ASCII characters are emitted raw as UTF-8;
- non-BMP characters as 4 UTF-8 bytes, never as a `😀` escape pair;
- key order. Keys are sorted by Unicode code point, which equals UTF-8 byte order. This is **not** the UTF-16 order used by RFC 8785/JCS: `key-order-codepoint-not-utf16` puts U+FF61 before U+1F600, which JCS would reverse. NFC and NFD forms of a key are distinct keys;
- 64 nested arrays and 32 nested objects;
- integers beyond IEEE-754 double precision (2^53+1, ±2^63, 2^64, 10^30). They must be emitted exactly. A runtime that cannot represent such an integer exactly must reject it, never round it.

New cases go in `vectors-edge.json` (or a later file); `vectors.json` is never edited.

## Language-neutral invalid inputs

`invalid-json.json` lists JSON texts that a conforming EBCJ-1 pipeline must reject. Each case names a `stage`:

- `parse`: a strict JSON parser rejects the text. This covers text that is not JSON, `NaN`/`Infinity`, and **duplicate object keys**, even with equal values;
- `canonicalize`: the text is JSON, but the value is outside EBCJ-1. This covers any number with a fraction or exponent, even an integral one (`1.0`, `1e2`, `1E400`), and lone or reversed UTF-16 surrogates in strings or keys.

The Python reference implementation canonicalizes values, not JSON text. When an integrator decodes untrusted JSON with the default stdlib `json.loads`, these are the observed outcomes, pinned in `tests/test_conformance.py`:

- Duplicate keys are **not** detected: `json.loads` keeps the last value. The integrator's parser must reject them.
- `NaN` and `Infinity` are accepted by `json.loads` and then fail as floats.
- Lone surrogates fail with `UnicodeEncodeError` from UTF-8 encoding, not with `CanonicalizationError`. Both are `ValueError` subclasses, so the call still fails closed.

## Standalone checker

`check_vectors.py` is an independent second implementation of EBCJ-1 that uses only the Python standard library and does not import `evidencebound`. It checks both vector files (canonical text, hex and every domain digest) and every invalid case (rejected at the expected stage, for the expected reason):

```text
python conformance/EBCJ-1/check_vectors.py
EBCJ1_VECTORS_PASS
```

A runtime in another language can port it directly. The test suite runs it from outside the repository, checks that it catches corrupted corpus copies, and checks on generated values that it agrees with the production implementation.

## Second runtime (Node.js)

`check_vectors.mjs` is the same checker for Node.js. It uses only Node built-in modules (`node:crypto`, `node:fs`, `node:path`, `node:url`), no npm packages, no Python and no `JSON.parse`. It checks the same files with the same rules and prints the same result:

```text
node conformance/EBCJ-1/check_vectors.mjs
EBCJ1_VECTORS_PASS
```

It avoids three JavaScript defaults that break EBCJ-1:

- `JSON.parse` rounds integers beyond 2^53 and keeps the last of two duplicate keys. The checker has its own strict parser, which reads integers as `BigInt` and rejects duplicate keys.
- `Array.prototype.sort()` orders strings by UTF-16 code unit. The checker sorts keys by code point.
- JavaScript strings can hold lone surrogates. The checker rejects them before UTF-8 encoding instead of replacing them with U+FFFD.

`tests/test_conformance_second_runtime.py` checks that the file imports only those built-ins. It runs the checker from outside the repository and checks that it catches corrupted corpus copies (a rounded 2^53+1, UTF-16 key order, an escaped U+2028, an escaped surrogate pair, a duplicate key resolved to the last value). It also checks that the checker accepts a corpus generated from the production implementation on random values, including integers beyond 2^53 and keys whose code-point and UTF-16 orders differ. The tests that run Node are skipped when no `node` executable is on `PATH`.

## Python-specific invalid cases

`invalid-python.json` documents values that cannot be represented directly as JSON fixtures but must fail the Python implementation, including floats, bytes, nested floats, and mappings with non-string keys. The test suite maps each case ID to an actual Python value and checks for `CanonicalizationError`.

## Stability

Changing any valid EBCJ-1 vector requires either fixing a demonstrable corpus error or changing the canonicalization version. Do not silently reinterpret historical EBCJ-1 records.

The corpus is conformance evidence, not formal verification and not a proof of SHA-256 collision resistance.
