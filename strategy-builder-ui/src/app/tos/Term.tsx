"use client";

import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { glossaryTerm } from '@/lib/dashboard/tosGlossary';

/** How close the popup may come to any edge of the layout viewport. */
const EDGE_MARGIN_PX = 8;

/** The gap between the term and its popup, on whichever side it opens. */
const POPUP_GAP_PX = 4;

/**
 * Where the popup's left edge goes, in viewport coordinates.
 *
 * The popup opens at the term's left edge by default. A term in a right-hand
 * grid column then puts a 256px box past the right edge: measured at 1280px the
 * page grew 20px, and at 360px the popup reached x=479 while the card was laid
 * out to 334 (UX Gate, 2026-12-08). Three steps, in order, because the second
 * one can itself overflow the other way:
 *
 * 1. align to the term's RIGHT edge when the left-aligned box would cross the
 *    right limit — the popup then points back at the word it explains;
 * 2. if that still crosses (a term wider than the space left), sit the box
 *    against the right limit;
 * 3. never past the left edge — at 360px step 1 can land a 256px box at a
 *    negative x, which is the overflow it was supposed to remove.
 *
 * Viewport width is the caller's to supply, and must be
 * `document.documentElement.clientWidth`: `window.innerWidth` grows with the
 * overflow under Chrome's mobile shrink-to-fit, so measuring against it reports
 * zero overflow for a popup that is in fact off screen.
 *
 * Falls back to the term's own left edge whenever a size is unknown (server
 * render, jsdom, a popup not yet laid out): that is the default alignment the
 * page had before.
 */
export function popupLeftPx(
  term: { left: number; right: number },
  popupWidth: number,
  viewportWidth: number,
): number {
  if (!(popupWidth > 0) || !(viewportWidth > 0)) return term.left;
  const rightLimit = viewportWidth - EDGE_MARGIN_PX;
  let left = term.left;
  if (left + popupWidth > rightLimit) left = term.right - popupWidth;
  if (left + popupWidth > rightLimit) left = rightLimit - popupWidth;
  if (left < EDGE_MARGIN_PX) left = EDGE_MARGIN_PX;
  return left;
}

/**
 * Where the popup's top edge goes, in viewport coordinates.
 *
 * Below the term, which is where it has always opened. A fixed popup cannot be
 * scrolled to the way the old in-flow one could, so a term low on screen would
 * otherwise have its explanation cut off by the viewport: flip above when the
 * box does not fit below. When neither side fits — a popup taller than the
 * space either way — keep it below but inside the viewport, so the top of the
 * sentence is readable rather than its middle.
 */
export function popupTopPx(
  term: { top: number; bottom: number },
  popupHeight: number,
  viewportHeight: number,
): number {
  const below = term.bottom + POPUP_GAP_PX;
  if (!(popupHeight > 0) || !(viewportHeight > 0)) return below;
  if (below + popupHeight <= viewportHeight - EDGE_MARGIN_PX) return below;
  const above = term.top - POPUP_GAP_PX - popupHeight;
  if (above >= EDGE_MARGIN_PX) return above;
  return Math.max(EDGE_MARGIN_PX, viewportHeight - EDGE_MARGIN_PX - popupHeight);
}

interface TermProps {
  /** The raw document string — a field name, rule id, halt code, flag letter. */
  name: string | null | undefined;
  /** What to show. Defaults to the glossary's plain-Korean label. */
  children?: ReactNode;
  className?: string;
}

/**
 * A term that carries its own explanation — the one disclosure primitive here.
 *
 * It is NOT a button. `/tos` is a read model, and an element with a button role
 * reads — to a screen reader and to the suite that guards this page — as
 * something that acts on the runtime. This is a focusable term with a
 * description instead.
 *
 * **Two descriptions, one text.** The explanation rides on `title` at all
 * times, which is the accessible description whenever nothing better is
 * present, and the styled popup is rendered — with `aria-describedby` pointing
 * at it, which takes precedence — exactly while the term is hovered, focused
 * or tapped. Since focus opens the popup synchronously, assistive technology
 * always reaches a described element; since the popup is absent when closed,
 * its sentence never leaks into the surrounding element's text, where it would
 * turn every table cell on the page into a paragraph.
 *
 * Touch has no hover, so a tap toggles the same popup a pointer reveals.
 *
 * **Drawn in a portal, positioned `fixed`.** Half the terms on this page sit in
 * tables wrapped in `lg:overflow-x-auto`; an absolutely positioned popup is
 * clipped by that wrapper rather than by the screen, which hid the explanation
 * on exactly the wide layouts where the wrapper scrolls. A portal to
 * `document.body` escapes every such ancestor while keeping the contract above:
 * the popup is still in the DOM only while open, and `aria-describedby` reaches
 * it by id wherever it is drawn. `createPortal` is only ever reached with
 * `open` true, which no server render can produce, so `document` is safe here.
 *
 * Viewport coordinates then have to be re-measured whenever the layout moves
 * under the popup, which is why the listeners below exist: a tap-opened popup
 * survives a rotation or a resize, and hover- and focus-opened ones survive a
 * scroll of the page or of the table they are drawn over.
 */
export default function Term({ name, children, className }: TermProps) {
  const term = glossaryTerm(name);
  const id = useId();
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState<{ left: number; top: number } | null>(null);
  const anchor = useRef<HTMLSpanElement>(null);
  const popup = useRef<HTMLSpanElement>(null);
  const shown = children ?? term?.label ?? name ?? '알 수 없음';

  // The popup is out of flow, so it contributes nothing to the anchor's own
  // box: the anchor's rect IS the term's.
  const measure = useCallback(() => {
    const box = anchor.current?.getBoundingClientRect();
    const node = popup.current;
    if (!box || !node) return;
    const view = document.documentElement;
    const left = popupLeftPx(box, node.offsetWidth, view.clientWidth);
    const top = popupTopPx(box, node.offsetHeight, view.clientHeight);
    // Scroll fires far more often than the popup actually moves; re-rendering
    // only on a changed position keeps a held scroll from re-rendering every
    // open term's popup on every frame.
    setAt((previous) =>
      previous && previous.left === left && previous.top === top ? previous : { left, top },
    );
  }, []);

  // Measured through a callback ref the moment the popup mounts — before
  // paint, and without a layout effect this component would also run on the
  // server. Cleared on unmount so a reopened popup is never painted for a
  // frame at wherever the term used to be.
  const place = useCallback(
    (node: HTMLSpanElement | null) => {
      popup.current = node;
      if (node) measure();
      else setAt(null);
    },
    [measure],
  );

  useEffect(() => {
    if (!open) return;
    // `scroll` does not bubble, so capture is what reaches a scroll inside the
    // `lg:overflow-x-auto` table wrapper a popup may be drawn over.
    window.addEventListener('resize', measure);
    window.addEventListener('scroll', measure, true);
    return () => {
      window.removeEventListener('resize', measure);
      window.removeEventListener('scroll', measure, true);
    };
  }, [open, measure]);

  // Nothing to explain: render the text plainly rather than a control that
  // opens an empty popup.
  if (!term) return <span className={className}>{shown}</span>;

  return (
    <span ref={anchor} className={`inline-block ${className ?? ''}`}>
      <span
        tabIndex={0}
        title={term.meaning}
        aria-describedby={open ? id : undefined}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        // Touch fires pointerenter immediately before the click it precedes,
        // so letting it open would leave the tap with nothing to do but close
        // again. Hover belongs to pointers that can leave; a tap toggles.
        onPointerEnter={(event) => {
          if (event.pointerType !== 'touch') setOpen(true);
        }}
        onPointerLeave={(event) => {
          if (event.pointerType !== 'touch') setOpen(false);
        }}
        onClick={() => setOpen((previous) => !previous)}
        onKeyDown={(event) => {
          if (event.key === 'Escape') setOpen(false);
        }}
        // The dotted underline is the ONLY mark that this word carries an
        // explanation, so it is a non-text mark under WCAG 2.2 1.4.11 and owes
        // 3:1. `slate-400` measured 2.63 against the card's white and 2.51
        // against its slate surface; `slate-500` is the same hue the dark
        // theme already passes with (3.74) and reaches 4.5+ on both light
        // surfaces, so one token carries both themes.
        className="cursor-help border-b border-dotted border-slate-500 outline-none focus-visible:rounded-sm focus-visible:ring-2 focus-visible:ring-slate-500"
      >
        {shown}
      </span>
      {open &&
        createPortal(
          <span
            ref={place}
            id={id}
            role="tooltip"
            // Hidden, not absent, until measured: `visibility` leaves the box
            // laid out, which is what `measure` reads to place it.
            style={{
              left: at?.left ?? 0,
              top: at?.top ?? 0,
              visibility: at ? undefined : 'hidden',
            }}
            // Above the sticky header (z-50) and the pinned theme toggle
            // (z-[60]): a popup that flips above a term just under the header
            // would otherwise be covered by it.
            className="fixed z-[70] w-64 max-w-[min(16rem,calc(100vw-2rem))] rounded-lg border border-slate-300 bg-white p-2 text-left text-xs font-normal leading-relaxed text-slate-700 shadow-lg dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200"
          >
            {term.meaning}
          </span>,
          document.body,
        )}
    </span>
  );
}
