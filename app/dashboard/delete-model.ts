// Operator deletions (docs/deletion.md): endpoint paths, the POST call with
// its 409 reason mapping, and the popover placement. No React and no
// imports, so `node --test` runs it without a bundler
// (app/dashboard/delete-model.test.ts).
//
// The backend decides per item whether it may be deleted (the `deletion`
// field on every list item) and re-checks inside the deleting transaction;
// the dashboard only shows that decision and never deletes on its own.

/** The `deletion` field on a list item; absent on older API payloads. */
export type Deletion = { allowed: boolean; reason: string | null };

/** Stable reason codes from the contract. */
export const DELETION_REASONS = [
  "running",
  "in_validation",
  "validated",
  "is_challenger",
  "is_champion",
  "has_dependent_tests",
  "not_owner",
] as const;
export type DeletionReason = (typeof DELETION_REASONS)[number];

/** The texts deleteRequest needs (t.common.delete). */
export type DeleteMessages = {
  /** "Could not delete (HTTP {status})." */
  failed: string;
  /** The request never reached the API. */
  network: string;
  reasons: Readonly<Record<string, string>>;
};

const id = (value: string) => encodeURIComponent(value);

export const sourceDeletePath = (sourceId: string) => `/v1/research/sources/${id(sourceId)}/delete`;
export const queueDeletePath = (entryId: string) => `/v1/research/queue/${id(entryId)}/delete`;
export const strategyDeletePath = (strategyId: string) => `/v1/research/strategies/${id(strategyId)}/delete`;
export const proposalDeletePath = (proposalId: string) => `/v1/strategy-lab/proposals/${id(proposalId)}/delete`;

/** Translated reason for a code, or null when the code is unknown/empty. */
export function deletionReasonText(reason: string | null | undefined, reasons: DeleteMessages["reasons"]): string | null {
  if (!reason) return null;
  return reasons[reason] ?? null;
}

/** The message for a failed delete response (status + parsed JSON body). */
export function deleteErrorMessage(status: number, body: unknown, messages: DeleteMessages): string {
  const generic = messages.failed.replace("{status}", String(status));
  if (status !== 409) return generic;
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (detail && typeof detail === "object") {
    const { reason, message } = detail as { reason?: unknown; message?: unknown };
    const translated = typeof reason === "string" ? deletionReasonText(reason, messages.reasons) : null;
    if (translated) return translated;
    if (typeof message === "string" && message.trim()) return message;
  }
  return generic;
}

export function deleteInit(token: string): RequestInit {
  return {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: "{}",
    cache: "no-store",
  };
}

/**
 * POST a delete endpoint. Resolves with the response JSON on 2xx; otherwise
 * throws an Error whose message is ready to show (translated 409 reason, the
 * backend message, or the generic failure text).
 */
export async function deleteRequest(
  url: string,
  token: string,
  messages: DeleteMessages,
  fetchImpl: typeof fetch = fetch,
): Promise<unknown> {
  let res: Response;
  try {
    res = await fetchImpl(url, deleteInit(token));
  } catch {
    throw new Error(messages.network);
  }
  const body: unknown = await res.json().catch(() => null);
  if (!res.ok) throw new Error(deleteErrorMessage(res.status, body, messages));
  return body;
}

export type Rect = { top: number; bottom: number; left: number; right: number };

/**
 * Viewport position (position: fixed) for the confirm popover: below the
 * trigger, left-aligned with it; right-aligned with it when that would run
 * past the right edge; always inside the side gutters. Opens upwards when
 * there is no room below but room above.
 */
export function popoverPosition(
  anchor: Rect,
  size: { width: number; height: number },
  viewport: { width: number; height: number },
  gap = 4,
  gutter = 8,
): { top: number; left: number } {
  let left = anchor.left;
  if (left + size.width > viewport.width - gutter) left = anchor.right - size.width;
  left = Math.max(gutter, Math.min(left, viewport.width - gutter - size.width));
  let top = anchor.bottom + gap;
  const above = anchor.top - gap - size.height;
  if (top + size.height > viewport.height - gutter && above >= gutter) top = above;
  return { top, left };
}
