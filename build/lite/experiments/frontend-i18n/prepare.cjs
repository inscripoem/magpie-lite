#!/usr/bin/env node
// Isolated, source-bound language-construction experiment. No production edits.
const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const child = require("node:child_process");

const args = process.argv.slice(2);
assert.equal(args.length, 3, "usage: prepare.cjs REPO ASSETS_ZIP NEW_OUTPUT");
const [repo, zip, output] = args.map((s) => path.resolve(s));
assert(!fs.existsSync(output), "use a new output directory");
const root = __dirname;
const pins = JSON.parse(fs.readFileSync(path.join(root, "source-pins.json"), "utf8"));
const digest = (body) => crypto.createHash("sha256").update(body).digest("hex");
for (const [name, sha] of Object.entries(pins.files)) {
  assert.equal(digest(fs.readFileSync(path.join(repo, name))), sha, "source differs in " + name);
}
assert.equal(digest(fs.readFileSync(zip)), pins.zip, "the measured packaged profile differs");
fs.mkdirSync(output);
child.execFileSync("python3", ["-c", [
  "from pathlib import Path, PurePosixPath",
  "import sys, zipfile",
  "target=Path(sys.argv[2])",
  "with zipfile.ZipFile(sys.argv[1]) as archive:",
  " for info in archive.infolist():",
  "  p=PurePosixPath(info.filename)",
  "  assert not p.is_absolute() and '..' not in p.parts and p.parts[0]=='assets'",
  " archive.extractall(target)",
].join("\n"), zip, path.join(output, "raw")]);
const raw = path.join(output, "raw/assets"), getter = path.join(output, "getter/assets");
fs.cpSync(raw, getter, { recursive: true });
const source = fs.readFileSync(path.join(raw, "i18n.js"), "utf8");
const start = source.indexOf("const I18N = {\n");
assert(start >= 0 && start === source.lastIndexOf("const I18N = {\n"));
const end = source.indexOf("\n};", start) + 3;
assert(end > start);
const statement = source.slice(start, end);
const context = vm.createContext({});
vm.runInContext(statement, context, { filename: "pinned-i18n-literal" });
const properties = vm.runInContext("Object.fromEntries(Object.entries(I18N).map(([lang, words]) => [lang, { plain: Object.getPrototypeOf(words) === Object.prototype, strings: Object.values(words).every((x) => typeof x === 'string'), keys: Object.keys(words).length }]))", context);
assert(Object.values(properties).every((row) => row.plain && row.strings));
assert.deepEqual(Object.keys(properties), ["zh", "zh-TW", "ja", "de"]);
const values = JSON.parse(vm.runInContext("JSON.stringify(I18N)", context));
const serialized = Object.fromEntries(Object.entries(values).map(([lang, words]) => [lang, JSON.stringify(words)]));
const helper = fs.readFileSync(path.join(root, "lazy-language.js.inc"), "utf8").trim();
const changed = source.slice(0, start) + "const I18N = " + helper + "(" + JSON.stringify(serialized) + ");" + source.slice(end);
fs.writeFileSync(path.join(getter, "i18n.js"), changed);

const html = fs.readFileSync(path.join(raw, "index.html"), "utf8");
const plugins = [...html.matchAll(/<script src="(plugins\/[^\"]+\/i18n\.js)"><\/script>/g)].map((m) => m[1]);
assert.equal(plugins.length, 6, "review a changed built-in word-script list");
function preparedContext(assetRoot) {
  const errors = [];
  const c = vm.createContext({ console: { error: (...xs) => errors.push(xs.join(" ")) }, structuredClone });
  // The real kernel performs no DOM work until its pages are registered/mounted.
  c.URLSearchParams = URLSearchParams;
  vm.runInContext("window = globalThis; document = { documentElement: {lang:''}, querySelectorAll:()=>[] }; navigator = {language:'en-US',platform:'Linux'}; params = new URLSearchParams();", c);
  vm.runInContext(fs.readFileSync(path.join(assetRoot, "i18n.js"), "utf8"), c, { filename: "i18n.js" });
  const initial = vm.runInContext("Object.fromEntries(Object.entries(Object.getOwnPropertyDescriptors(I18N)).map(([k,d])=>[k,{get:typeof d.get,enumerable:d.enumerable,configurable:d.configurable,writable:d.writable}]))", c);
  vm.runInContext(fs.readFileSync(path.join(assetRoot, "kernel.js"), "utf8"), c, { filename: "kernel.js" });
  for (const file of plugins) vm.runInContext(fs.readFileSync(path.join(assetRoot, file), "utf8"), c, { filename: file });
  const after = vm.runInContext("Object.fromEntries(Object.entries(Object.getOwnPropertyDescriptors(I18N)).map(([k,d])=>[k,{get:typeof d.get,enumerable:d.enumerable,configurable:d.configurable,writable:d.writable}]))", c);
  const lexicon = vm.runInContext("JSON.stringify(I18N)", c);
  const operations = vm.runInContext([
    "(() => {",
    "const words=I18N.zh; const known=Object.keys(words)[0];",
    "const keys=Object.keys(words); const found=known in words;",
    "const own=Object.hasOwn(words,known); const copy=Object.assign({},words);",
    "const clone=structuredClone(words);",
    "const descriptor=Object.getOwnPropertyDescriptor(words,known);",
    "Object.defineProperty(words,'fixture-defined',{value:'defined',writable:true,enumerable:true,configurable:true});",
    "const assigned=Object.assign(words,{'fixture-assigned':'assigned'});",
    "const removed=delete words['fixture-defined'];",
    "magpie.strings({zh:{[known]:'must-not-replace','fixture-plugin-added':'added'}});",
    "const calls=[];for(const lang of ['en','zh','zh-TW','ja','de']){setLocale(lang);calls.push([lang,locale,document.documentElement.lang,t(known),t('fixture-plugin-added')]);}",
    "return JSON.stringify({keys,found,own,copy,clone,descriptor,assigned:assigned['fixture-assigned'],removed,calls});",
    "})()",
  ].join("\n"), c);
  return { initial: JSON.parse(JSON.stringify(initial)), after: JSON.parse(JSON.stringify(after)), lexicon, operations, errors };
}
const original = preparedContext(raw), candidate = preparedContext(getter);
assert.equal(candidate.lexicon, original.lexicon, "every word and ordering must match after real kernel strings");
assert.equal(candidate.operations, original.operations, "common operations and synchronous language switches must match");
assert.deepEqual(candidate.errors, original.errors, "duplicate plugin words keep the original rejection");
assert.deepEqual(candidate.after, original.after, "all four languages materialize during real plugin registration");
assert.notDeepEqual(candidate.initial, original.initial, "initial descriptors are observably different");
const proxyProbe = vm.createContext({ structuredClone });
const clone = vm.runInContext("(()=>{const plain={hello:'world'};const p=new Proxy(plain,{});let error;try{structuredClone(p)}catch(e){error=e.name}return{plain:structuredClone(plain),proxyError:error}})()", proxyProbe);
assert.equal(clone.proxyError, "DataCloneError");
const gitHead = child.execFileSync("git", ["-C", repo, "rev-parse", "HEAD"], { encoding: "utf8" }).trim();
const report = {
  head: gitHead, sourcePins: pins, prototype: "first language access replaces its accessor with an ordinary data property and ordinary parsed dictionary",
  core: properties, plugins, raw: { bytes: Buffer.byteLength(source), sha256: digest(source) },
  getter: { bytes: Buffer.byteLength(changed), sha256: digest(changed) },
  initialDescriptors: { raw: original.initial, getter: candidate.initial },
  afterRealKernelAndBuiltinStrings: original.after,
  lexiconSHA256: digest(original.lexicon), commonOperationsSHA256: digest(original.operations),
  checks: { allWordsAndOrderingEqual: true, commonObjectOperationsEqual: true, synchronousFiveLanguageSwitchesEqual: true, duplicateDetectionEqual: true, allFourLanguagesMaterializedBeforeApp: true, initialDescriptorsDiffer: true },
  duplicateErrors: original.errors, proxyStructuredClone: clone,
};
fs.writeFileSync(path.join(output, "prepared.json"), JSON.stringify(report, null, 2) + "\n");
console.log("Prepared source-bound raw/getter assets; all four languages materialize during actual builtin strings registration.");
