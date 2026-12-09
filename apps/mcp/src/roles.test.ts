import { decodeOrgRole, roleFrom, roleOf } from "@/roles";
import { describe, expect, it } from "vitest";

function makeToken(payload: object): string {
  return `header.${Buffer.from(JSON.stringify(payload)).toString("base64url")}.signature`;
}

describe("decodeOrgRole", () => {
  it("reads org_role from a JWT payload", () => {
    expect(decodeOrgRole(makeToken({ org_role: "org:admin" }))).toBe(
      "org:admin",
    );
    expect(decodeOrgRole(makeToken({ org_role: "org:member" }))).toBe(
      "org:member",
    );
  });

  it("returns null when the claim is absent or not a string", () => {
    expect(decodeOrgRole(makeToken({ sub: "user_123" }))).toBeNull();
    expect(decodeOrgRole(makeToken({ org_role: 7 }))).toBeNull();
  });

  it("returns null for malformed tokens", () => {
    expect(decodeOrgRole("garbage")).toBeNull();
    expect(decodeOrgRole("a.%%%.c")).toBeNull();
    expect(
      decodeOrgRole(`a.${Buffer.from("[1,2]").toString("base64url")}.c`),
    ).toBeNull();
  });
});

describe("roleFrom", () => {
  it("makes an org admin an admin", () => {
    expect(roleFrom("org:admin")).toBe("admin");
  });

  it("treats members and unknown roles as members", () => {
    expect(roleFrom("org:member")).toBe("member");
    expect(roleFrom(null)).toBe("member");
  });
});

describe("roleOf", () => {
  it("reads the role from the token", () => {
    expect(roleOf(makeToken({ org_role: "org:admin" }))).toBe("admin");
    expect(roleOf("garbage")).toBe("member");
  });
});
