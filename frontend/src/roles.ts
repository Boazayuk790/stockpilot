import type { Role } from "./api";

const ORDER: Role[] = ["viewer", "staff", "manager", "owner"];

/** UI convenience only. The server enforces every permission. */
export function atLeast(role: Role, minimum: Role): boolean {
  return ORDER.indexOf(role) >= ORDER.indexOf(minimum);
}