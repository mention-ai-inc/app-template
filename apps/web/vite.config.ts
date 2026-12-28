import { sentryVitePlugin } from "@sentry/vite-plugin";
import tailwindcss from "@tailwindcss/vite";
import tanstackRouter from "@tanstack/router-plugin/vite";
import { default as viteReact } from "@vitejs/plugin-react";
import { readFileSync } from "fs";
import path from "path";
import { defineConfig, type Plugin } from "vite";

type Manifest = {
  dependencies?: Record<string, string>;
  peerDependencies?: Record<string, string>;
};

const workspacePackagesDirectory = path.resolve(__dirname, "../../packages");

const readManifest = (directory: string): Manifest =>
  JSON.parse(readFileSync(path.join(directory, "package.json"), "utf8"));

const isWorkspaceVersion = (version: string) =>
  version.startsWith("workspace:");

const workspacePackagePeers = (directory: string): string[] =>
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

const noModuleFromAWorkspacePackageInstall = (): Plugin => ({
  name: "no-module-from-a-workspace-package-install",
  apply: "build",
  generateBundle() {
    const strays = [...this.getModuleIds()].filter(
      (id) =>
        id.startsWith(workspacePackagesDirectory) &&
        id.includes("/node_modules/"),
    );
    if (strays.length > 0) {
      this.error(
        `The bundle holds a second copy of modules the app installs, taken from a workspace package's own node_modules; declare them as that package's peerDependencies: ${strays.join(", ")}`,
      );
    }
  },
});

const localServicePorts: Record<string, number> = JSON.parse(
  process.env.LOCAL_SERVICE_PORTS || "{}",
);

const identifyRunLocal = (): Plugin => ({
  name: "identify-run-local",
  apply: () => process.env.LOCAL_SERVICE_PORTS !== undefined,
  configureServer(server) {
    server.middlewares.use("/__run-local", (_request, response) => {
      response.end("m run-local");
    });
  },
});

const localServiceProxy = Object.fromEntries(
  Object.entries(localServicePorts).map(([service, port]) => [
    `^/rest/${service}(/|\\?|$)`,
    { target: `http://127.0.0.1:${port}` },
  ]),
);

export default defineConfig({
  esbuild: {
    supported: {
      destructuring: true,
    },
  },
  optimizeDeps: {
    esbuildOptions: {
      supported: {
        destructuring: true,
      },
    },
  },
  build: {
    sourcemap: process.env.SENTRY_AUTH_TOKEN ? "hidden" : false,
  },
  server: {
    host: true,
    port: 3000,
    proxy: localServiceProxy,
  },
  plugins: [
    tanstackRouter({ autoCodeSplitting: true }),
    viteReact(),
    tailwindcss(),
    sentryVitePlugin({
      org: process.env.SENTRY_ORG,
      project: process.env.SENTRY_PROJECT,
      authToken: process.env.SENTRY_AUTH_TOKEN,
      disable: !process.env.SENTRY_AUTH_TOKEN,
      telemetry: false,
      sourcemaps: { filesToDeleteAfterUpload: ["dist/**/*.map"] },
    }),
    noModuleFromAWorkspacePackageInstall(),
    identifyRunLocal(),
  ],
  resolve: {
    dedupe: [...new Set(workspacePackagePeers(__dirname))],
    alias: {
      "@": path.resolve(__dirname, "src"),
    },
  },
});
