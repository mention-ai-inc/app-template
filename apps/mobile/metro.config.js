const { getSentryExpoConfig } = require("@sentry/react-native/metro");
const { withNativeWind } = require("nativewind/metro");
const fs = require("fs");
const path = require("path");

const projectRoot = __dirname;
const workspaceRoot = path.resolve(projectRoot, "../..");
const workspacePackagesDirectory = path.join(workspaceRoot, "packages");

const readManifest = (directory) =>
  JSON.parse(fs.readFileSync(path.join(directory, "package.json"), "utf8"));

const isWorkspaceVersion = (version) => version.startsWith("workspace:");

const workspacePackagePeers = (directory) =>
  Object.entries(readManifest(directory).dependencies ?? {})
    .filter(([, version]) => isWorkspaceVersion(version))
    .flatMap(([name]) => {
      const packageDirectory = path.join(directory, "node_modules", name);
      const peers = Object.entries(
        readManifest(packageDirectory).peerDependencies ?? {},
      )
        .filter(([, version]) => !isWorkspaceVersion(version))
        .map(([peer]) => peer);
      return [...peers, ...workspacePackagePeers(packageDirectory)];
    });

const appResolvedModules = [...new Set(workspacePackagePeers(projectRoot))];
const appOrigin = path.join(projectRoot, "package.json");

const resolvesFromApp = (moduleName) =>
  appResolvedModules.some(
    (name) => moduleName === name || moduleName.startsWith(`${name}/`),
  );

const config = getSentryExpoConfig(projectRoot);

config.watchFolders = [...(config.watchFolders ?? []), workspaceRoot];
config.resolver.nodeModulesPaths = [
  path.resolve(projectRoot, "node_modules"),
  path.resolve(workspaceRoot, "node_modules"),
];

const isInAWorkspacePackageInstall = (filePath) =>
  filePath.startsWith(workspacePackagesDirectory) &&
  filePath.includes(`${path.sep}node_modules${path.sep}`);

const upstreamResolveRequest = config.resolver.resolveRequest;
config.resolver.resolveRequest = (context, moduleName, platform) => {
  const resolve = upstreamResolveRequest ?? context.resolveRequest;
  const origin = resolvesFromApp(moduleName)
    ? { ...context, originModulePath: appOrigin }
    : context;
  const resolution = resolve(origin, moduleName, platform);
  if (
    resolution.type === "sourceFile" &&
    isInAWorkspacePackageInstall(resolution.filePath)
  ) {
    throw new Error(
      `${moduleName} resolved to a second copy in a workspace package's own node_modules (${resolution.filePath}); declare it as that package's peerDependency`,
    );
  }
  return resolution;
};

module.exports = withNativeWind(config, { input: "./global.css" });
