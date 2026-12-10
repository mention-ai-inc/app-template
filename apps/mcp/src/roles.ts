import type { Role } from "@packages/acme-tools";

const ADMIN_ORG_ROLE = "org:admin";

export function decodeOrgRole(token: string): string | null {
  const segments = token.split(".");
  if (segments.length < 2) {
    return null;
  }
  try {
    const payload: unknown = JSON.parse(
      Buffer.from(segments[1]!, "base64url").toString("utf8"),
    );
    if (typeof payload !== "object" || payload === null) {
      return null;
    }
    const orgRole = (payload as Record<string, unknown>).org_role;
    return typeof orgRole === "string" ? orgRole : null;
  } catch {
    return null;
  }
}

export function roleFrom(orgRole: string | null): Role {
  return orgRole === ADMIN_ORG_ROLE ? "admin" : "member";
}

export function roleOf(token: string): Role {
  return roleFrom(decodeOrgRole(token));
}
