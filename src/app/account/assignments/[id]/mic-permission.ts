const DEFAULT_GRACE_MS = 1000;

let pendingCount = 0;
let graceUntilMs = 0;

export function beginMicPermissionRequest(): void {
  pendingCount += 1;
}

export function endMicPermissionRequest(graceMs = DEFAULT_GRACE_MS): void {
  pendingCount = Math.max(0, pendingCount - 1);
  if (pendingCount === 0 && graceMs > 0) {
    graceUntilMs = Math.max(graceUntilMs, Date.now() + graceMs);
  }
}

export function isMicPermissionPending(): boolean {
  return pendingCount > 0 || Date.now() < graceUntilMs;
}
