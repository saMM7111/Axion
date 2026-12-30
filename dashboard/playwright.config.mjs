import { defineConfig } from "@playwright/test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../", import.meta.url));
const python = join(root, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
const port = "8127";
const externalAddress = process.env.AXION_TEST_URL;
const address = externalAddress || `http://127.0.0.1:${port}`;

export default defineConfig({
  testDir: "./tests",
  timeout: 45_000,
  use: {
    baseURL: address,
    launchOptions: { executablePath: process.env.AXION_CHROMIUM_EXECUTABLE },
  },
  webServer: externalAddress ? undefined : {
    command: `"${python}" -m axion.api`,
    cwd: root,
    url: `${address}/health/ready`,
    env: { APP_HOST: "127.0.0.1", APP_PORT: port, AXION_RUN_DIR: mkdtempSync(join(tmpdir(), "axion-ui-")) },
  },
});
