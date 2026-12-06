/** Deep link "#t-<8 hex>" → tip id ("t-<8 hex>", which is also the row's DOM id). */
export function tipIdFromHash(hash: string): string | null {
  const m = /^#(?:t-)?(t-[0-9a-f]{8})$/.exec(hash);
  return m ? m[1] : null;
}

/** Scraped source urls are only linked when they are plain http(s). */
export function safeHref(url: string): string | null {
  try {
    const u = new URL(url);
    return u.protocol === "https:" || u.protocol === "http:" ? u.href : null;
  } catch {
    return null;
  }
}
