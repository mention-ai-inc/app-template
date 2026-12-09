const { test } = require("node:test");
const assert = require("node:assert");
const { spawnSync } = require("node:child_process");
const { mkdtempSync, writeFileSync } = require("node:fs");
const { tmpdir } = require("node:os");
const { join } = require("node:path");

const script = join(__dirname, "mobile-version-raised.js");

function check(main, pullRequest) {
  const directory = mkdtempSync(join(tmpdir(), "mobile-version-"));
  const paths = [main, pullRequest].map((version, index) => {
    const path = join(directory, `${index}.json`);
    writeFileSync(path, JSON.stringify({ expo: { version } }));
    return path;
  });
  return spawnSync(process.execPath, [script, ...paths]).status;
}

test("a raised patch, minor or major version passes", () => {
  assert.strictEqual(check("1.1.1", "1.1.2"), 0);
  assert.strictEqual(check("1.1.9", "1.2.0"), 0);
  assert.strictEqual(check("1.9.9", "2.0.0"), 0);
  assert.strictEqual(check("1.1.9", "1.1.10"), 0);
});

test("the same or a lower version fails", () => {
  assert.strictEqual(check("1.1.1", "1.1.1"), 1);
  assert.strictEqual(check("1.2.0", "1.1.9"), 1);
  assert.strictEqual(check("1.1.10", "1.1.9"), 1);
});
