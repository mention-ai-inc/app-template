const { readFileSync } = require("node:fs");

const versionIn = (path) => JSON.parse(readFileSync(path, "utf8")).expo.version;
const parts = (version) => version.split(".").map(Number);

const [mainPath, pullRequestPath] = process.argv.slice(2);
const main = versionIn(mainPath);
const pullRequest = versionIn(pullRequestPath);

const [ours, theirs] = [parts(pullRequest), parts(main)];
const firstDifference = [0, 1, 2]
  .map((i) => (ours[i] ?? 0) - (theirs[i] ?? 0))
  .find((difference) => difference !== 0);

if (!(firstDifference > 0)) {
  console.log(
    `::error file=apps/mobile/app.json::A pull request labelled mobile ships a new App Store build, so expo.version must be higher than main's ${main}; it is ${pullRequest}.`,
  );
  process.exit(1);
}
console.log(`expo.version ${pullRequest} is higher than main's ${main}.`);
