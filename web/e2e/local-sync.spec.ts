import { expect, test } from "./fixtures";

test("Settings composes what Drive keeps local and warns before keeping everything", async ({ page, enter }) => {
  await enter();
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Settings" }).click();
  const modes = page.getByRole("group", { name: "Keep files local" });
  await expect(modes.getByRole("button", { name: "Remote only" })).toHaveAttribute("aria-pressed", "true");
  const estimate = page.getByTestId("local-sync-estimate");
  await expect(estimate).toHaveText("Nothing is kept local. Files download when you open them.");
  await expect(page.getByText("~/Triptych/vault (default)")).toBeVisible();

  await modes.getByRole("button", { name: "Keep selected local" }).click();
  const favorites = page.getByRole("region", { name: "Google Drive" }).getByRole("button", { name: "Favorites" });
  await expect(favorites).toHaveAttribute("aria-pressed", "false");
  await favorites.click();
  await expect(favorites).toHaveAttribute("aria-pressed", "true");
  await expect(estimate).toContainText("Archive left out");
  const archive = page.getByRole("checkbox", { name: "Include Archive" });
  await archive.check();
  await expect(estimate).toContainText("Archive included");
  await archive.uncheck();

  await modes.getByRole("button", { name: "Keep everything local" }).click();
  const warning = page.getByRole("alert");
  await expect(warning).toContainText("This downloads all of My Drive");
  await expect(estimate).toContainText(/to download/);
  await warning.getByRole("button", { name: "Cancel" }).click();
  await expect(warning).toHaveCount(0);
  await expect(modes.getByRole("button", { name: "Keep selected local" })).toHaveAttribute("aria-pressed", "true");

  await modes.getByRole("button", { name: "Remote only" }).click();
  await expect(estimate).toHaveText("Nothing is kept local. Files download when you open them.");
  await page.reload();
  await expect(page.getByRole("group", { name: "Keep files local" }).getByRole("button", { name: "Remote only" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
});

test("the performance setting switches between reserve and throughput", async ({ page, enter }) => {
  await enter();
  await page.getByRole("navigation", { name: "Library" }).getByRole("button", { name: "Settings" }).click();
  const group = page.getByRole("group", { name: "Background work" });
  await expect(group.getByRole("button", { name: "Leave a reserve" })).toHaveAttribute("aria-pressed", "true");
  await group.getByRole("button", { name: "Prefer throughput" }).click();
  await expect(group.getByRole("button", { name: "Prefer throughput" })).toHaveAttribute("aria-pressed", "true");
  await page.reload();
  await expect(
    page.getByRole("group", { name: "Background work" }).getByRole("button", { name: "Prefer throughput" }),
  ).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("group", { name: "Background work" }).getByRole("button", { name: "Leave a reserve" }).click();
  await expect(group.getByRole("button", { name: "Leave a reserve" })).toHaveAttribute("aria-pressed", "true");
});
