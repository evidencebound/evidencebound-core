// Standalone EBCJ-1 corpus checker for Node.js (built-in modules only).
//
// This is a second, non-Python runtime for EBCJ-1. It does not use
// `evidencebound`, Python, npm packages or `JSON.parse`. It re-implements the
// rules in README.md by hand and checks every file in this directory, exactly
// like check_vectors.py:
//
// * vectors.json and vectors-edge.json: the canonical UTF-8 text, the hex
//   bytes and every domain digest must match exactly;
// * invalid-json.json: every JSON text must be rejected at the expected stage
//   (`parse` or `canonicalize`) for the expected reason.
//
// JavaScript traps this file avoids on purpose:
// * `JSON.parse` rounds integers beyond 2^53 and keeps the last duplicate key,
//   so a strict parser below reads integers as BigInt and rejects duplicates;
// * `Array.prototype.sort()` orders strings by UTF-16 code unit, which is not
//   EBCJ-1 key order (Unicode code point), so keys use a code-point comparator;
// * JavaScript strings can hold lone surrogates, so they are rejected before
//   UTF-8 encoding instead of being replaced with U+FFFD.
//
// Run it as:
//
//     node conformance/EBCJ-1/check_vectors.mjs
//
// It prints EBCJ1_VECTORS_PASS and exits 0 on success, or lists every failure,
// prints EBCJ1_VECTORS_FAIL and exits 1.

import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const VERSION = "EBCJ-1";
const VECTOR_FILES = ["vectors.json", "vectors-edge.json"];
const INVALID_FILE = "invalid-json.json";

const SHORT_ESCAPES = new Map([
  [0x22, '\\"'],
  [0x5c, "\\\\"],
  [0x08, "\\b"],
  [0x0c, "\\f"],
  [0x0a, "\\n"],
  [0x0d, "\\r"],
  [0x09, "\\t"],
]);

class Rejected extends Error {
  constructor(stage, reason) {
    super(`${stage}: ${reason}`);
    this.stage = stage;
    this.reason = reason;
  }
}

// A JSON number with a fraction or exponent, kept verbatim and never rounded.
// Such numbers are outside EBCJ-1 even when integral (1.0, 1e2).
class NonIntegerNumber {
  constructor(text) {
    this.text = text;
  }
}

// ---------------------------------------------------------------- parser ---
// Values: null, true, false, BigInt, NonIntegerNumber, string, Array, Map.

const WS = new Set([" ", "\t", "\n", "\r"]);
const SIMPLE_ESCAPES = new Map([
  ['"', '"'],
  ["\\", "\\"],
  ["/", "/"],
  ["b", "\b"],
  ["f", "\f"],
  ["n", "\n"],
  ["r", "\r"],
  ["t", "\t"],
]);
const NUMBER = /-?(?:0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?/y;
const HEX4 = /^[0-9a-fA-F]{4}$/;

function invalid() {
  return new Rejected("parse", "invalid-json");
}

function strictLoads(text) {
  let pos = 0;

  const skipWs = () => {
    while (pos < text.length && WS.has(text[pos])) pos += 1;
  };

  const parseString = () => {
    // text[pos] is the opening quote.
    pos += 1;
    let out = "";
    for (;;) {
      if (pos >= text.length) throw invalid();
      const ch = text[pos];
      if (ch === '"') {
        pos += 1;
        return out;
      }
      if (ch.charCodeAt(0) < 0x20) throw invalid();
      if (ch !== "\\") {
        out += ch;
        pos += 1;
        continue;
      }
      const esc = text[pos + 1];
      if (esc === undefined) throw invalid();
      if (SIMPLE_ESCAPES.has(esc)) {
        out += SIMPLE_ESCAPES.get(esc);
        pos += 2;
      } else if (esc === "u") {
        const hex = text.slice(pos + 2, pos + 6);
        if (!HEX4.test(hex)) throw invalid();
        // May produce a lone surrogate; the canonicalize stage rejects it.
        out += String.fromCharCode(parseInt(hex, 16));
        pos += 6;
      } else {
        throw invalid();
      }
    }
  };

  const parseValue = (depth) => {
    if (depth > 10000) throw invalid();
    skipWs();
    if (pos >= text.length) throw invalid();
    const ch = text[pos];
    if (ch === "{") {
      pos += 1;
      const result = new Map();
      skipWs();
      if (text[pos] === "}") {
        pos += 1;
        return result;
      }
      for (;;) {
        skipWs();
        if (text[pos] !== '"') throw invalid();
        const key = parseString();
        skipWs();
        if (text[pos] !== ":") throw invalid();
        pos += 1;
        const item = parseValue(depth + 1);
        if (result.has(key)) throw new Rejected("parse", "duplicate-key");
        result.set(key, item);
        skipWs();
        if (text[pos] === ",") {
          pos += 1;
        } else if (text[pos] === "}") {
          pos += 1;
          return result;
        } else {
          throw invalid();
        }
      }
    }
    if (ch === "[") {
      pos += 1;
      const result = [];
      skipWs();
      if (text[pos] === "]") {
        pos += 1;
        return result;
      }
      for (;;) {
        result.push(parseValue(depth + 1));
        skipWs();
        if (text[pos] === ",") {
          pos += 1;
        } else if (text[pos] === "]") {
          pos += 1;
          return result;
        } else {
          throw invalid();
        }
      }
    }
    if (ch === '"') return parseString();
    for (const [word, value] of [
      ["null", null],
      ["true", true],
      ["false", false],
    ]) {
      if (text.startsWith(word, pos)) {
        pos += word.length;
        return value;
      }
    }
    for (const word of ["NaN", "Infinity", "-Infinity"]) {
      if (text.startsWith(word, pos)) throw new Rejected("parse", "non-json-constant");
    }
    NUMBER.lastIndex = pos;
    const match = NUMBER.exec(text);
    if (match === null) throw invalid();
    pos = NUMBER.lastIndex;
    if (match[1] !== undefined || match[2] !== undefined) return new NonIntegerNumber(match[0]);
    return BigInt(match[0]);
  };

  const value = parseValue(0);
  skipWs();
  if (pos !== text.length) throw invalid();
  return value;
}

// --------------------------------------------------------- canonicalizer ---

// Code points of a string; throws on a lone or reversed surrogate.
function codePoints(text) {
  const points = [];
  for (let i = 0; i < text.length; i += 1) {
    const unit = text.charCodeAt(i);
    if (unit >= 0xd800 && unit <= 0xdbff) {
      const next = i + 1 < text.length ? text.charCodeAt(i + 1) : -1;
      if (next < 0xdc00 || next > 0xdfff) throw new Rejected("canonicalize", "lone-surrogate");
      points.push(0x10000 + ((unit - 0xd800) << 10) + (next - 0xdc00));
      i += 1;
    } else if (unit >= 0xdc00 && unit <= 0xdfff) {
      throw new Rejected("canonicalize", "lone-surrogate");
    } else {
      points.push(unit);
    }
  }
  return points;
}

function canonicalString(text) {
  let out = '"';
  for (const code of codePoints(text)) {
    if (SHORT_ESCAPES.has(code)) out += SHORT_ESCAPES.get(code);
    else if (code < 0x20) out += `\\u${code.toString(16).padStart(4, "0")}`;
    else out += String.fromCodePoint(code);
  }
  return out + '"';
}

// Unicode code point order (equals UTF-8 byte order), NOT UTF-16 order.
function compareCodePoints(a, b) {
  const pa = codePoints(a);
  const pb = codePoints(b);
  const n = Math.min(pa.length, pb.length);
  for (let i = 0; i < n; i += 1) {
    if (pa[i] !== pb[i]) return pa[i] - pb[i];
  }
  return pa.length - pb.length;
}

function canonicalText(value) {
  if (value === null) return "null";
  if (value === true) return "true";
  if (value === false) return "false";
  if (typeof value === "bigint") return value.toString();
  if (value instanceof NonIntegerNumber || typeof value === "number") {
    throw new Rejected("canonicalize", "non-integer-number");
  }
  if (typeof value === "string") return canonicalString(value);
  if (Array.isArray(value)) return `[${value.map(canonicalText).join(",")}]`;
  if (value instanceof Map) {
    for (const key of value.keys()) codePoints(key);
    const keys = [...value.keys()].sort(compareCodePoints);
    return `{${keys.map((key) => `${canonicalString(key)}:${canonicalText(value.get(key))}`).join(",")}}`;
  }
  throw new Rejected("canonicalize", `unsupported-type:${typeof value}`);
}

function canonicalBytes(value) {
  return Buffer.from(canonicalText(value), "utf8");
}

function domainDigest(value, domain) {
  const prefix = Buffer.from(`evidencebound:${domain}:${VERSION}\0`, "utf8");
  return createHash("sha256").update(prefix).update(canonicalBytes(value)).digest("hex");
}

// --------------------------------------------------------------- checker ---

const UTF8 = new TextDecoder("utf-8", { fatal: true });

function loadCorpus(name) {
  return strictLoads(UTF8.decode(readFileSync(join(HERE, name))));
}

function field(map, key, fallback) {
  return map instanceof Map && map.has(key) ? map.get(key) : fallback;
}

function checkVectors(name) {
  const failures = [];
  const corpus = loadCorpus(name);
  if (field(corpus, "canonicalization_version") !== VERSION) {
    failures.push(`${name}: canonicalization_version is not ${VERSION}`);
  }
  if (field(corpus, "digest_algorithm") !== "SHA-256") {
    failures.push(`${name}: digest_algorithm is not SHA-256`);
  }
  const domains = field(corpus, "domains", []);
  if (domains.length === 0) failures.push(`${name}: no domains`);
  const seen = new Set();
  for (const vector of field(corpus, "vectors", [])) {
    const vid = field(vector, "id", "<missing id>");
    if (seen.has(vid)) failures.push(`${name}:${vid}: duplicate id`);
    seen.add(vid);
    let encoded;
    try {
      encoded = canonicalBytes(field(vector, "value"));
    } catch (exc) {
      if (!(exc instanceof Rejected)) throw exc;
      failures.push(`${name}:${vid}: value rejected (${exc.message})`);
      continue;
    }
    const expectedText = field(vector, "canonical_utf8");
    const expectedHex = field(vector, "canonical_hex");
    if (encoded.toString("utf8") !== expectedText) {
      failures.push(`${name}:${vid}: canonical_utf8 mismatch`);
    }
    if (encoded.toString("hex") !== expectedHex) {
      failures.push(`${name}:${vid}: canonical_hex mismatch`);
    }
    let hexText = null;
    try {
      hexText = UTF8.decode(Buffer.from(expectedHex, "hex"));
    } catch {
      hexText = null;
    }
    if (hexText !== expectedText) {
      failures.push(`${name}:${vid}: canonical_hex and canonical_utf8 disagree`);
    }
    // The canonical text must itself parse back to the same value.
    let roundTrip = null;
    try {
      roundTrip = canonicalBytes(strictLoads(expectedText));
    } catch (exc) {
      if (!(exc instanceof Rejected)) throw exc;
    }
    if (roundTrip === null || !roundTrip.equals(encoded)) {
      failures.push(`${name}:${vid}: canonical text does not round-trip`);
    }
    const digests = field(vector, "digests", new Map());
    const digestDomains = [...digests.keys()].sort();
    if (digestDomains.join("\0") !== [...new Set(domains)].sort().join("\0")) {
      failures.push(`${name}:${vid}: digest domains differ from corpus domains`);
    }
    for (const domain of domains) {
      if (domainDigest(field(vector, "value"), domain) !== field(digests, domain)) {
        failures.push(`${name}:${vid}: ${domain} digest mismatch`);
      }
    }
  }
  if (seen.size === 0) failures.push(`${name}: no vectors`);
  return failures;
}

function checkInvalid(name) {
  const failures = [];
  const corpus = loadCorpus(name);
  const seen = new Set();
  for (const testCase of field(corpus, "cases", [])) {
    const cid = field(testCase, "id", "<missing id>");
    if (seen.has(cid)) failures.push(`${name}:${cid}: duplicate id`);
    seen.add(cid);
    try {
      canonicalBytes(strictLoads(field(testCase, "json_text")));
    } catch (exc) {
      if (!(exc instanceof Rejected)) throw exc;
      const where = `${name}:${cid}`;
      if (exc.stage !== field(testCase, "stage")) {
        failures.push(`${where}: rejected at ${exc.stage}, expected ${field(testCase, "stage")}`);
      } else if (exc.reason !== field(testCase, "reason")) {
        failures.push(`${where}: reason ${exc.reason}, expected ${field(testCase, "reason")}`);
      }
      continue;
    }
    failures.push(`${name}:${cid}: accepted, but must be rejected`);
  }
  if (seen.size === 0) failures.push(`${name}: no cases`);
  return failures;
}

function main() {
  const failures = [];
  for (const name of VECTOR_FILES) failures.push(...checkVectors(name));
  failures.push(...checkInvalid(INVALID_FILE));
  if (failures.length > 0) {
    for (const failure of failures) console.log(`FAIL ${failure}`);
    console.log("EBCJ1_VECTORS_FAIL");
    return 1;
  }
  console.log("EBCJ1_VECTORS_PASS");
  return 0;
}

process.exitCode = main();
