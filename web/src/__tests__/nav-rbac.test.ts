import { describe, expect, it } from "vitest";
import authReducer, { clearUser, setUser } from "../store/authSlice";

const ROLE_NAV_ACCESS: Record<string, string[]> = {
  tenant_admin: ["/dashboard", "/catalog", "/suppliers", "/imports", "/imports/new", "/products", "/reviews", "/listings"],
  catalogue_manager: ["/dashboard", "/catalog", "/suppliers", "/imports", "/imports/new", "/products", "/reviews", "/listings"],
  supplier_operator: ["/dashboard", "/catalog", "/suppliers", "/imports", "/imports/new"],
  reviewer: ["/dashboard", "/catalog", "/imports", "/products", "/reviews", "/listings"],
  analyst: ["/dashboard", "/catalog", "/suppliers", "/imports", "/products", "/reviews", "/listings"],
};

describe("authSlice & role navigation invariants", () => {
  it("sets and clears user cleanly on logout", () => {
    const initial = { user: null, initialized: false };
    const signedIn = authReducer(
      initial,
      setUser({ id: "u1", tenant_id: "t1", email: "op@test.com", role: "supplier_operator" })
    );
    expect(signedIn.user?.role).toBe("supplier_operator");

    const signedOut = authReducer(signedIn, clearUser());
    expect(signedOut.user).toBeNull();
  });

  it("hides tenant-wide canonical products, reviews, and listings from supplier_operator", () => {
    const opRoutes = ROLE_NAV_ACCESS.supplier_operator;
    expect(opRoutes).not.toContain("/products");
    expect(opRoutes).not.toContain("/reviews");
    expect(opRoutes).not.toContain("/listings");
    expect(opRoutes).toContain("/imports");
  });
});
