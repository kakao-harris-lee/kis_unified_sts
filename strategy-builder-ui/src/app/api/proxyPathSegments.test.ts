import { describe, expect, it, vi, afterEach } from "vitest";
import type { NextRequest } from "next/server";

import { GET } from "./[...path]/route";
import { isSafePathSegment, matchesPathPattern, targetPathFor } from "./proxyRouting";

// ---------------------------------------------------------------------------
// The allowlist's `*` stands for ONE caller-supplied segment. Before this file
// it stood for one *array element*, which is not the same thing: the upstream
// URL is built by joining the segments and resolving the result against
// `KIS_BUILDER_API_BASE` with `new URL()`, and `new URL()` normalizes `.` and
// `..`. So a single element that still contained a separator matched
// `tos/sessions/*/bars` on length and then escaped the shape it had been
// matched against:
//
//   ["tos", "sessions", "../..", "bars"]
//     -> "/api/tos/sessions/../../bars"
//     -> http://localhost:5081/bars   (with the server-side dashboard key)
//
// Whether a request can produce such an element depends on how the framework
// decodes `%2F` inside a `[...path]` segment — which Next 16.3 changed. These
// cases therefore assert the proxy's own behaviour for the segment array,
// independent of that: the matcher refuses the dangerous segment shapes itself,
// so the question "does this Next version decode it" stops being load-bearing.
// ---------------------------------------------------------------------------

function requestFor(path: string): NextRequest {
  return {
    method: "GET",
    headers: new Headers(),
    nextUrl: new URL(`http://localhost:3100${path}`),
  } as NextRequest;
}

function contextFor(path: string[]) {
  return { params: { path } };
}

/** Every path the proxy forwards today, taken from catchall-route.test.ts. */
const ALLOWED: ReadonlyArray<readonly [string[], string]> = [
  [["tos", "days"], "/api/tos/days"],
  [["tos", "projection"], "/api/tos/projection"],
  [["tos", "sessions"], "/api/tos/sessions"],
  [["tos", "status"], "/api/tos/status"],
  [["tos", "symbols", "today"], "/api/tos/symbols/today"],
  // The one pattern path, with the ids the dashboard's own positive pattern
  // (`^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`, services/dashboard/routes/tos_bars.py)
  // accepts: a real session, the `latest` sentinel, the shortest id, an id made
  // of every allowed character class, and one at the 64-character limit.
  [
    ["tos", "sessions", "stock-r1-20261125", "bars"],
    "/api/tos/sessions/stock-r1-20261125/bars",
  ],
  [["tos", "sessions", "latest", "bars"], "/api/tos/sessions/latest/bars"],
  [["tos", "sessions", "a", "bars"], "/api/tos/sessions/a/bars"],
  [["tos", "sessions", "A0_-z", "bars"], "/api/tos/sessions/A0_-z/bars"],
  [
    ["tos", "sessions", `s${"9".repeat(63)}`, "bars"],
    `/api/tos/sessions/s${"9".repeat(63)}/bars`,
  ],
];

/**
 * Segment arrays the proxy must refuse before any pattern comparison. Each
 * resolves to null rather than to an upstream URL, so none of them reaches
 * `new URL()` at all.
 */
const DENIED: ReadonlyArray<readonly [string, string[]]> = [
  // `..` and `.` as a whole segment — what `new URL()` would normalize away.
  ["parent segment in the wildcard position", ["tos", "sessions", "..", "bars"]],
  ["current segment in the wildcard position", ["tos", "sessions", ".", "bars"]],
  ["parent segment under the root", ["tos", "..", "projection"]],
  ["parent segment as the whole path", [".."]],
  ["current segment as the whole path", ["."]],
  // A separator inside one segment: what a decoded `%2F` / `%2f` looks like by
  // the time the route handler sees it. This is the escape shape above.
  ["decoded encoded slash climbing out of /api", ["tos", "sessions", "../..", "bars"]],
  ["decoded encoded slash reaching a sibling", ["tos", "sessions", "../status", "bars"]],
  ["raw slash inside a segment", ["tos", "sessions", "sub/dir", "bars"]],
  ["raw slash in an exact path's last segment", ["tos", "symbols", "today/.."]],
  ["leading slash inside a segment", ["tos", "sessions", "/etc", "bars"]],
  // Still-encoded or double-encoded input: a `%` in a segment means the proxy
  // is looking at something that has not finished decoding, so it must not
  // guess what the next hop will make of it.
  ["still-encoded slash (%2F)", ["tos", "sessions", "..%2F..", "bars"]],
  ["still-encoded slash, lowercase (%2f)", ["tos", "sessions", "..%2f..", "bars"]],
  ["double-encoded slash (%252F)", ["tos", "sessions", "..%252F..", "bars"]],
  ["still-encoded backslash (%5C)", ["tos", "sessions", "..%5C..", "bars"]],
  ["bare percent", ["tos", "sessions", "100%", "bars"]],
  ["percent in an exact path", ["tos", "projection%2F.."]],
  // Backslash: a separator on the other family of path parsers, and not part
  // of any id the dashboard accepts.
  ["backslash inside a segment", ["tos", "sessions", "..\\..", "bars"]],
  // Empty segments — `a//b`, a trailing slash, a leading slash.
  ["empty segment in the wildcard position", ["tos", "sessions", "", "bars"]],
  ["empty trailing segment", ["tos", "projection", ""]],
  ["empty leading segment", ["", "tos", "projection"]],
  ["empty segment under the root", ["tos", "", "projection"]],
  ["no segments at all", []],
  // Control characters: a newline would be a request-splitting attempt if the
  // segment ever reached a header or a log line verbatim.
  ["NUL in a segment", ["tos", "sessions", "a\u0000b", "bars"]],
  ["newline in a segment", ["tos", "sessions", "a\nb", "bars"]],
  ["carriage return in a segment", ["tos", "sessions", "a\rb", "bars"]],
  ["DEL in a segment", ["tos", "sessions", "a\u007fb", "bars"]],
];

describe("one allowlist segment is one safe segment", () => {
  it.each(ALLOWED)("still resolves %s", (path, expected) => {
    expect(targetPathFor([...path])).toBe(expected);
  });

  it.each(DENIED)("refuses %s", (_label, path) => {
    expect(targetPathFor([...path])).toBeNull();
  });

  it.each(DENIED)("refuses %s in the pattern matcher itself", (_label, path) => {
    // targetPathFor() also consults the exact-path allowlist, which would
    // refuse several of these on the joined string alone. Assert the matcher
    // directly so the guard is pinned at the place the `*` is interpreted.
    expect(matchesPathPattern([...path], "tos/sessions/*/bars")).toBe(false);
  });

  it.each([
    ["stock-r1-20261125", true],
    ["latest", true],
    ["a", true],
    ["A0_-z", true],
    ["", false],
    [".", false],
    ["..", false],
    ["a/b", false],
    ["a\\b", false],
    ["a%2Fb", false],
    ["%", false],
    ["a\u0000b", false],
    ["a\nb", false],
  ])("classifies the segment %j as safe=%s", (segment, safe) => {
    expect(isSafePathSegment(segment)).toBe(safe);
  });
});

describe("no refused segment reaches the dashboard", () => {
  afterEach(() => vi.restoreAllMocks());

  it.each(DENIED)("answers 404 for %s without calling fetch", async (_label, path) => {
    const fetchMock = vi.spyOn(globalThis, "fetch");

    const response = await GET(
      requestFor(`/api/${path.join("/")}`),
      contextFor([...path]),
    );

    expect(response.status).toBe(404);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("does not resolve the traversal that reached http://localhost:5081/bars", async () => {
    // The regression this file exists for, named rather than described: before
    // the segment guard this exact array produced
    // `new URL("/api/tos/sessions/../../bars", "http://localhost:5081")`, i.e.
    // an upstream GET of `/bars` carrying the server-side dashboard key.
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json({}));

    const response = await GET(
      requestFor("/api/tos/sessions/..%2F..%2Fbars/bars"),
      contextFor(["tos", "sessions", "../..", "bars"]),
    );

    expect(response.status).toBe(404);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("keeps an odd but safe id inside the allowlisted path shape", async () => {
    // A segment this guard lets through must still not be able to shorten the
    // upstream path: `?` and `#` would otherwise end it early. The dashboard's
    // own positive pattern refuses this id — the point is that it is the one
    // answering, at the path the pattern authorized.
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json({}));

    await GET(
      requestFor("/api/tos/sessions/a%3Fb/bars"),
      contextFor(["tos", "sessions", "a?b", "bars"]),
    );

    expect(String(fetchMock.mock.calls[0][0])).toBe(
      "http://localhost:5081/api/tos/sessions/a%3Fb/bars",
    );
  });
});
