// Routing table for the /api catch-all proxy (./[...path]/route.ts).
//
// It lives beside the route rather than inside it because a Next.js route
// module may export only the HTTP handlers and a fixed set of config keys —
// `next build` type-checks that shape (next-types-plugin's `checkFields<Diff<…>>`),
// so an extra named export there is a build error. Keeping the table here makes
// it importable by tests without that constraint, and makes targetPathFor()
// unit-testable on its own.
//
// One root is left. `compatRoots` — the legacy upstream-Builder roots (auth,
// account, orders, market, files, symbols, experiments) rewritten to
// /api/kis-builder/<path> — went with the dashboard handlers behind them
// (legacy removal L4) and the pages that called them (L5).

// STS-native roots, forwarded at their own path.
//
// Membership here, not in Caddy's `@to_dashboard` matcher, is what makes a root
// reachable from every entry point: Caddy's `handle {}` fallback sends
// everything unmatched to this proxy, and `next dev` (no Caddy) only ever
// reaches this proxy. A root served by Caddy alone 404s here — so a UI call
// site whose root is missing from this set is a 404 the backend never sees
// (commit 1a614f09, for market-risk/portfolio). uiCallSiteRoots.test.ts holds
// the two sides together.
export const directRoots = new Set(["tos"]);

// Roots whose surface is an exact allowlist rather than a whole subtree.
// Anything else under the root is refused here instead of being forwarded, so
// adding a route to the dashboard never silently widens this proxy.
//
// `tos` used to be a dedicated early return in targetPathFor(), outside both
// routing sets — which meant isDirectPath() answered `false` for a path
// targetPathFor() was in fact sending to the direct `/api/<path>` form
// (#861 review note c). Latent, because targetPathFor() short-circuited before
// consulting isDirectPath(); the hazard was the next edit that trusted
// isDirectPath() and rewrote /api/tos/projection to /api/kis-builder/....
export const exactPathRoots = new Map<string, ReadonlySet<string>>([
  // `tos/symbols/today` is an exact path, not a pattern: the symbols document's
  // name is fixed on the exporter side (export_symbols.DOCUMENT_NAME), so this
  // surface carries no caller-supplied segment at all and must not be widened
  // into one. Compare `tos/sessions/*/bars` below, which does carry one.
  //
  // `tos/sessions` is the bars picker's listing. Exact, so it stays two
  // segments: the proxy must not start forwarding `tos/sessions/<id>` — a path
  // the dashboard does not serve — just because the listing shares the prefix.
  //
  // `tos/status` is the one-page status board (export_status.DOCUMENT_NAME is
  // fixed too), so it is exact for the same reason `tos/symbols/today` is.
  //
  // `tos/days` is the multi-day trading journal — the document's name is fixed
  // on the exporter side (routes/tos_days.py._DOCUMENT_NAME), so like
  // `tos/symbols/today` it carries no caller-supplied segment at all.
  [
    "tos",
    new Set([
      "tos/days",
      "tos/projection",
      "tos/sessions",
      "tos/status",
      "tos/symbols/today",
    ]),
  ],
]);

// The same allowlist discipline for a surface that carries one caller-supplied
// segment. `*` matches EXACTLY ONE non-empty segment, so the pattern widens the
// proxy by one path shape and nothing else: `tos/sessions/<id>/bars` resolves,
// while `tos/sessions/<id>`, `tos/sessions/<id>/bars/extra` and
// `tos/sessions//bars` all still reach null. (`tos/sessions` itself resolves —
// through the exact allowlist above, as its own two-segment listing, not
// through this pattern.)
//
// A pattern rather than a prefix on purpose. `startsWith("tos/sessions/")`
// would forward every future path under that prefix the moment the dashboard
// grew one, which is the silent widening `exactPathRoots` exists to prevent.
// The segment is also validated on the other side
// (services/dashboard/routes/tos_bars.py matches it against a positive
// pattern), so a traversal attempt fails twice rather than once — and from
// here on it fails before the pattern is consulted at all, because `*` now
// stands for one SAFE segment (see isSafePathSegment below, which is where the
// traversal that matched this pattern on length used to get through).
export const patternPathRoots = new Map<string, readonly string[]>([
  ["tos", ["tos/sessions/*/bars"]],
]);

// Characters that make a segment something other than one path segment: the two
// separators, a still-undecoded `%`, and the C0/DEL control range.
const UNSAFE_SEGMENT_CHARS = /[/\\%\u0000-\u001f\u007f]/;

/**
 * Whether `segment` is one ordinary path segment, safe to put back into a URL.
 *
 * `*` in a pattern stands for one caller-supplied segment, but what the route
 * handler receives is one *array element*, which is not the same thing. The
 * upstream URL is built by joining the elements and resolving the result
 * against `KIS_BUILDER_API_BASE` with `new URL()`, and `new URL()` normalizes
 * `.` and `..`. So an element that still contains a separator matched the
 * `tos/sessions` bars pattern on length and then escaped the shape it had just
 * been matched against — measured on `next start`, Next 16.4.6, which decodes
 * `%2F` inside a `[...path]` segment and hands it over as one element:
 *
 *   GET /api/tos/sessions/..%2F..%2F..%2Fopenapi.json/bars
 *     -> ["tos", "sessions", "../../../openapi.json", "bars"]
 *     -> "/api/tos/sessions/../../../openapi.json/bars"
 *     -> http://<dashboard>/openapi.json/bars, with the server-side key attached
 *
 * `..%2F..%2F..%2Fhealth%3F` dropped the trailing `/bars` too (the `?` ends the
 * path and the handler then overwrites `search`), i.e. an arbitrary GET on the
 * upstream origin. Next 16.3 changed how an encoded separator in a `[...path]`
 * segment is decoded, so this does not rely on the framework's behaviour at
 * all: the dangerous shapes are refused here, before any pattern comparison.
 *
 * SAFETY: a segment that reaches the upstream URL must not be able to change
 * that URL's shape — refuse the separators, the relative segments and any
 * still-encoded `%` rather than trusting `new URL()` to keep them inert.
 */
export function isSafePathSegment(segment: string): boolean {
  if (segment.length === 0) return false;
  if (segment === "." || segment === "..") return false;
  return !UNSAFE_SEGMENT_CHARS.test(segment);
}

/** Whether every element of `path` is one safe segment, and there is at least one. */
export function hasOnlySafeSegments(path: readonly string[]): boolean {
  return path.length > 0 && path.every(isSafePathSegment);
}

/** Whether `path` matches `pattern`, with `*` standing for one safe segment. */
export function matchesPathPattern(path: string[], pattern: string): boolean {
  if (!hasOnlySafeSegments(path)) return false;
  const parts = pattern.split("/");
  if (parts.length !== path.length) return false;
  return parts.every((part, index) =>
    part === "*" ? isSafePathSegment(path[index]) : part === path[index],
  );
}

// Roots this proxy forwards only as GET. The dashboard's TOS surface is
// read-only: services/dashboard/routes/tos_projection.py declares
// `@router.get("/projection")`, tos_bars.py declares
// `@router.get("/sessions/{session_id}/bars")` and `@router.get("/sessions")`,
// tos_symbols.py declares
// `@router.get("/symbols/today")`, tos_days.py declares `@router.get("/days")`
// and tos_status.py declares
// `@router.get("/status")`, and nothing else, and
// FastAPI's APIRoute — unlike
// Starlette's Route — does not add HEAD to a GET route, so the dashboard itself
// answers 405 to HEAD and to every mutating method there. Refusing them here
// keeps the proxy's answer identical to the dashboard's instead of relaying a
// round trip that is guaranteed to fail.
export const getOnlyRoots = new Set(["tos"]);

export function isDirectPath(path: string[]): boolean {
  const root = path[0];
  if (!root) return false;
  return directRoots.has(root);
}

export function targetPathFor(path: string[]): string | null {
  // Before anything else, and for every root rather than only the one that
  // carries a caller-supplied segment: a path containing an unsafe segment is
  // refused outright, so nothing downstream — the exact allowlist, the pattern
  // matcher, `directRoots`, the upstream URL — ever sees one.
  if (!hasOnlySafeSegments(path)) return null;
  const root = path[0];
  if (!root) return null;
  // The allowlist is consulted first, before any per-root handling. Ordering
  // was load-bearing while `strategies` had its own early return below: an
  // entry here for that root was silently ignored (#868 review finding 1), the
  // same root-specific short-circuit this module removed from `tos`. The early
  // return is gone with the compat roots, and the lookup stays first so the
  // next one added cannot reintroduce it. Compare the whole joined path, not a
  // prefix, so a trailing empty segment, a deeper path, or a differently cased
  // segment all fall through to null rather than reaching the dashboard.
  const allowedPaths = exactPathRoots.get(root);
  const allowedPatterns = patternPathRoots.get(root);
  if (allowedPaths || allowedPatterns) {
    const joined = path.join("/");
    const allowed =
      (allowedPaths?.has(joined) ?? false) ||
      (allowedPatterns?.some((pattern) => matchesPathPattern(path, pattern)) ?? false);
    if (!allowed) return null;
  }
  if (!isDirectPath(path)) {
    return null;
  }
  // Built from the segments that passed `hasOnlySafeSegments`, each
  // percent-encoded so it stays one segment in the resolved URL. The encoding
  // is a no-op for every path this proxy forwards — the allowlisted literals
  // and the session ids the dashboard accepts
  // (`^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`) are unreserved characters — and it
  // keeps a segment that is safe but odd (`?`, `#`, a space) from ending the
  // path early, which would send the request to a shorter path than the
  // allowlist authorized.
  return `/api/${path.map(encodeURIComponent).join("/")}`;
}
