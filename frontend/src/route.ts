import { useSyncExternalStore } from "react";

function subscribe(onChange: () => void): () => void {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
}

function decode(part: string): string {
  try {
    return decodeURIComponent(part);
  } catch {
    return part; // malformed escape in a hand-edited URL
  }
}

/** Path segments from the URL hash: "#/purchasing/abc" gives ["purchasing", "abc"]. */
export function useRoute(): string[] {
  const hash = useSyncExternalStore(subscribe, () => window.location.hash);
  return hash.replace(/^#\/?/, "").split("/").filter(Boolean).map(decode);
}

/** Adds a history entry, so the browser Back button returns to the previous screen. */
export function navigate(...segments: string[]): void {
  window.location.hash = "/" + segments.map(encodeURIComponent).join("/");
}