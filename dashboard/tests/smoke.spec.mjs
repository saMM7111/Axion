import { expect, test } from "@playwright/test";

test("sets demand, starts a simulation, and recovers results after reload", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Traffic command center" })).toBeVisible();
  await expect(page.getByText("API ready")).toBeVisible();
  await page.getByLabel("Demand multiplier").fill("1.5");
  await page.getByRole("button", { name: "Start simulation" }).click();
  await expect(page.locator("#lab").getByText("Completed", { exact: true })).toBeVisible();
  await expect(page.locator(".decision-list li").first()).toBeVisible();
  await expect(page.getByRole("img", { name: /Mean wait per completed trip/ })).toBeVisible();
  await expect(page.locator(".history tbody")).toContainText("1.5×");

  await page.reload();
  await expect(page.locator("#lab").getByText("Completed", { exact: true })).toBeVisible();
  await expect(page.locator(".history tbody")).toContainText("Adaptive");
  await expect(page.locator(".decision-list li").first()).toBeVisible();
});

test("opens and scrubs recorded observations at a mobile viewport", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await page.getByLabel("Open observations CSV").setInputFiles({
    name: "observations.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(
      "time_seconds,junction,approach,vehicles,queued,wait_seconds,source,quality\n"
      + "0,sample,south,3,2,9,recorded_video,0.8\n1,sample,south,4,3,17,recorded_video,0.8\n",
    ),
  });
  const replay = page.locator("#replay");
  await expect(replay.getByText("Recorded video", { exact: true })).toBeVisible();
  await expect(replay.locator("tbody")).toContainText("9.0 s");
  await replay.getByRole("slider").fill("1");
  await expect(replay.locator("tbody")).toContainText("17.0 s");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});

test("runs the grid and shows each intersection and its decisions", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("API ready")).toBeVisible();
  await page.getByLabel("Network").selectOption("grid");
  await page.getByLabel("Traffic profile").selectOption("obstruction");
  await page.getByRole("button", { name: "Start simulation" }).click();
  await expect(page.locator("#lab").getByText("Completed", { exact: true })).toBeVisible({ timeout: 15_000 });
  for (const name of ["Northwest", "Northeast", "Southwest", "Southeast"]) {
    const junction = page.getByRole("article", { name });
    await expect(junction).toBeVisible();
    await expect(junction.locator(".signal.red, .signal.yellow, .signal.green")).toHaveCount(4);
  }
  await page.getByLabel("Decision junction").selectOption("nw");
  await expect(page.locator(".decision-list li").first()).toContainText("Northwest");
  await expect(page.locator(".decision-list")).not.toContainText("Southeast");
  await page.reload();
  await expect(page.getByRole("article", { name: "Southeast" })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});

test("shows a completed ambulance trip and lets the user disable priority", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("API ready")).toBeVisible();
  await page.getByLabel("Network").selectOption("grid");
  await page.getByLabel("Traffic profile").selectOption("emergency");
  await page.getByLabel("Duration (s)").fill("240");
  await page.getByLabel("Disable ambulance priority").check();
  await page.getByRole("button", { name: "Start simulation" }).click();
  await expect(page.locator("#lab").getByText(/Ambulance travel · \d/)).toBeVisible({ timeout: 15_000 });
  await expect(page.locator(".history tbody")).toContainText("Adaptive (priority off)");
});

test("shows sensor fallback and recovery after the outage", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("API ready")).toBeVisible();
  await page.getByLabel("Network").selectOption("grid");
  await page.getByLabel("Traffic profile").selectOption("outage");
  await page.getByLabel("Sensor fault").selectOption("frozen");
  await page.getByLabel("Duration (s)").fill("180");
  await page.getByRole("button", { name: "Start simulation" }).click();
  const timeline = page.getByRole("list", { name: "Sensor timeline" });
  await expect(timeline).toContainText("Fallback", { timeout: 15_000 });
  await expect(timeline).toContainText("Recovering");
  await expect(timeline).toContainText("Fresh readings restored");
  await page.reload();
  await expect(timeline).toContainText("Fresh readings restored");
});
