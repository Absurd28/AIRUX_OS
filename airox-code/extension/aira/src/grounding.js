"use strict";
// AIRA's grounding rules in AIROX Code, applied to every chat answer in code (not in the prompt):
//  - every [path:line] citation must point at a file and line range that was in the CONTEXT;
//  - a quote from one line of the CONTEXT without a citation gets that line's citation;
//  - an answer that cites nothing is labelled "unverified" (unless it says "I'm not sure");
//  - edits are never applied without the user's accept, and are read back after applying.

const CITE_RE = /\[([^\]\s:]+(?:\/[^\]\s:]+)*\.[A-Za-z0-9]+):(\d+)(?:-(\d+))?\]/g;

function citations(text) {
  const out = [];
  let m;
  CITE_RE.lastIndex = 0;
  while ((m = CITE_RE.exec(text))) {
    out.push({ raw: m[0], path: m[1], start: +m[2], end: m[3] ? +m[3] : +m[2] });
  }
  return out;
}

// files: [{path, text, firstLine}]
// A small model often quotes the right line and forgets to say where it is. A quoted piece of code that stands
// on exactly one line of the context gets that line's citation from here; a lone name is no quote.
function cite(text, files) {
  if (citations(text).length) return text;
  const lines = files.flatMap((f) => f.text.split("\n").map((t, i) => ({ at: `[${f.path}:${(f.firstLine || 1) + i}]`, t: t.replace(/\s+/g, " ") })));
  const parts = text.split(/(```[\s\S]*?(?:```|$))/);          // code blocks are the model's own code, not quotes
  return parts.map((part, i) => i % 2 ? part : part.replace(/`([^`\n]+)`/g, (whole, code) => {
    const quote = code.replace(/\s+/g, " ").trim();
    if (quote.length < 8 || /^[\w.$]+(?:\(\))?$/.test(quote)) return whole;
    const on = lines.filter((l) => l.t.includes(quote));
    return on.length === 1 ? `${whole} ${on[0].at}` : whole;
  })).join("");
}

function checkAnswer(text, files) {
  const byPath = new Map(files.map((f) => {
    const first = f.firstLine || 1;
    return [f.path, { first, last: first + f.text.split("\n").length - 1 }];
  }));
  const found = citations(text);
  const bad = [];
  const good = [];
  for (const c of found) {
    const f = byPath.get(c.path) || [...byPath.entries()].find(([p]) => p.endsWith("/" + c.path))?.[1];
    if (!f || c.start < f.first || c.end > f.last || c.end < c.start) bad.push(c);
    else good.push(c);
  }
  const notSure = /\bI['’]m not sure\b|\bI couldn['’]t verify\b/i.test(text);
  let status = "verified";
  if (bad.length) status = "unverified";
  else if (!good.length && !notSure) status = files.length ? "unverified" : "general";
  if (notSure && !good.length) status = "not sure";
  return { status, good, bad };
}

module.exports = { citations, cite, checkAnswer };
