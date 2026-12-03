import { expect, test } from "@playwright/test";

test.describe("CatalogIQ AI End-to-End Flow", () => {
  test("login -> dashboard -> imports -> logout", async ({ page }) => {
    const email = process.env.E2E_EMAIL || "admin@example.com";
    const password = process.env.E2E_PASSWORD || "changeme123";

    await page.goto("/login");
    await page.getByLabel(/email/i).fill(email);
    await page.getByLabel(/password/i).fill(password);
    await page.getByRole("button", { name: /sign in/i }).click();

    await expect(page).toHaveURL(/\/dashboard/);
    await expect(page.getByText(/Operations Dashboard/i)).toBeVisible();

    await page.getByRole("link", { name: /^Imports$/i }).click();
    await expect(page).toHaveURL(/\/imports/);

    await page.getByRole("button", { name: /sign out/i }).click();
    await expect(page).toHaveURL(/\/login/);
  });
});
