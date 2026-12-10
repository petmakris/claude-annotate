// Tokens for the code blocks of a depth document: stdin is JSON [{"lang": "java", "text": "..."}], stdout the
// same list as lines of [text, colour] pairs, painted by Shiki with GitHub Dark Default (the house code look).
// Usage: node tools/depth_highlight.mjs [SHIKI_DIR]   (default: tools/shiki beside this file)
// Shiki comes from claude-annotate's own pinned copy, so nothing is fetched. Exit 3 when it is not installed
// (run `npm ci` in tools/shiki), so depth_code.py can say so plainly.
import { createRequire } from "node:module";
import { pathToFileURL, fileURLToPath } from "node:url";
import path from "node:path";
import fs from "node:fs";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(process.argv[2] || path.join(here, "shiki"));
if (!fs.existsSync(path.join(root, "node_modules", "shiki"))) {
  process.stderr.write(`shiki is not installed in ${root}: run npm ci there\n`);
  process.exit(3);
}
const require = createRequire(path.join(root, "package.json"));
const { codeToTokensBase } = await import(pathToFileURL(require.resolve("shiki")).href);

let input = "";
for await (const chunk of process.stdin) input += chunk;
const out = [];
for (const { lang, text } of JSON.parse(input)) {
  const lines = await codeToTokensBase(text, { lang, theme: "github-dark-default" });
  out.push(lines.map((line) => line.map((t) => [t.content, (t.color || "#e6edf3").toLowerCase()])));
}
process.stdout.write(JSON.stringify(out));
