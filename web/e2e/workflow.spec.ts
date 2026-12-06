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

  test("supplier -> 6-step csv import wizard -> reviews -> products -> admin outbox/dlq", async ({
    page,
  }) => {
    const email = process.env.E2E_EMAIL || "admin@example.com";
    const password = process.env.E2E_PASSWORD || "changeme123";
    const supplierName = `E2E Supplier ${Date.now()}`;

    await page.goto("/login");
    await page.getByLabel(/email/i).fill(email);
    await page.getByLabel(/password/i).fill(password);
    await page.getByRole("button", { name: /sign in/i }).click();
    await expect(page).toHaveURL(/\/dashboard/);

    // 1. Create Supplier
    await page.getByRole("link", { name: /^Suppliers$/i }).click();
    await expect(page).toHaveURL(/\/suppliers/);
    await page.getByRole("button", { name: /New Supplier/i }).click();
    await page.getByPlaceholder("Supplier name").fill(supplierName);
    await page.getByRole("button", { name: /^Create$/i }).click();
    await expect(page.getByText(supplierName)).toBeVisible();

    // 2. Walk through 6-step CSV Import Wizard
    await page.getByRole("link", { name: /^New Import$/i }).click();
    await expect(page).toHaveURL(/\/imports\/new/);
    await page.getByLabel("Supplier").click();
    await page.getByRole("option", { name: supplierName }).click();

    const csvPayload = [
      "supplier_sku,title,brand,price,currency",
      "E2E-100,E2E Mechanical Keyboard,Keychron,119.00,USD",
      "E2E-101,E2E Missing Brand Cable,,19.50,USD",
    ].join("\n");
    await page.locator("input#file").setInputFiles({
      name: "e2e-catalog.csv",
      mimeType: "text/csv",
      buffer: Buffer.from(csvPayload, "utf-8"),
    });

    await page.getByRole("button", { name: /Analyze & Continue/i }).click();
    await expect(page.getByText(/2\. Preprocessing/i)).toBeVisible();

    await page.getByRole("button", { name: /Continue to AutoMapping/i }).click();
    await expect(page.getByText(/3\. AutoMapping Suggestions/i)).toBeVisible();

    await page.getByRole("button", { name: /Validate & Continue to Cleanup/i }).click();
    await expect(page.getByText(/4\. Cleanup/i)).toBeVisible();

    await page.getByRole("button", { name: /Continue to Review/i }).click();
    await expect(page.getByText(/5\. Review & Save Profile/i)).toBeVisible();

    await page.getByRole("button", { name: /Continue to Submit/i }).click();
    await expect(page.getByText(/6\. Submit Import Job/i)).toBeVisible();

    await page.getByRole("button", { name: /Approve Mapping & Start Import/i }).click();
    await expect(page).toHaveURL(/\/imports\/[0-9a-f-]+/i);

    // 3. Visit Review Queue, Products, Listings, and Admin (DLQ + Outbox)
    await page.getByRole("link", { name: /^Reviews$/i }).click();
    await expect(page).toHaveURL(/\/reviews/);

    await page.getByRole("link", { name: /^Products$/i }).click();
    await expect(page).toHaveURL(/\/products/);

    await page.getByRole("link", { name: /^Listings$/i }).click();
    await expect(page).toHaveURL(/\/listings/);

    await page.getByRole("link", { name: /Admin & DLQ/i }).click();
    await expect(page).toHaveURL(/\/admin/);
    await expect(page.getByText(/Dead-Letter Queue/i)).toBeVisible();
    await expect(page.getByText(/Transactional Outbox/i)).toBeVisible();

    // 4. Logout
    await page.getByRole("button", { name: /sign out/i }).click();
    await expect(page).toHaveURL(/\/login/);
  });
});
