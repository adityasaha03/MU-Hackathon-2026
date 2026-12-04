const BST_OFFSET_MS = 6 * 60 * 60 * 1000;

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

/**
 * Format an ISO 8601 UTC/offset timestamp into Bangladesh Standard Time (UTC+06:00).
 * Example: "2026-12-02T20:01:00Z" -> "2026-12-03 02:01:00 BST (+06:00)"
 */
export function formatBstTimestamp(isoInput: string): string {
  const parsed = new Date(isoInput);
  if (Number.isNaN(parsed.getTime())) {
    return "Invalid timestamp";
  }
  const bst = new Date(parsed.getTime() + BST_OFFSET_MS);
  const year = bst.getUTCFullYear();
  const month = pad2(bst.getUTCMonth() + 1);
  const day = pad2(bst.getUTCDate());
  const hours = pad2(bst.getUTCHours());
  const minutes = pad2(bst.getUTCMinutes());
  const seconds = pad2(bst.getUTCSeconds());
  return `${year}-${month}-${day} ${hours}:${minutes}:${seconds} BST (+06:00)`;
}
