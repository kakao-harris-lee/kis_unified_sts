"use client";

import { useCallback, useId, useRef, useState, type ReactNode } from 'react';
import { glossaryTerm } from '@/lib/dashboard/tosGlossary';

/** How close the popup may come to either edge of the layout viewport. */
const EDGE_MARGIN_PX = 8;

/**
 * How far to shift the popup from the term's left edge, so it stays on screen.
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
 * `0` whenever a size is unknown (server render, jsdom, a popup not yet laid
 * out): the default left alignment is what the page had before.
 */
export function popupOffsetPx(
  term: { left: number; right: number },
  popupWidth: number,
  viewportWidth: number,
  margin: number = EDGE_MARGIN_PX,
): number {
  if (!(popupWidth > 0) || !(viewportWidth > 0)) return 0;
  const rightLimit = viewportWidth - margin;
  let left = term.left;
  if (left + popupWidth > rightLimit) left = term.right - popupWidth;
  if (left + popupWidth > rightLimit) left = rightLimit - popupWidth;
  if (left < margin) left = margin;
  return left - term.left;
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
 * The popup is placed by `popupOffsetPx`, measured through a callback ref the
 * moment it mounts — before paint, and without a layout effect this component
 * would also run on the server.
 */
export default function Term({ name, children, className }: TermProps) {
  const term = glossaryTerm(name);
  const id = useId();
  const [open, setOpen] = useState(false);
  const [offsetPx, setOffsetPx] = useState(0);
  const anchor = useRef<HTMLSpanElement>(null);
  const shown = children ?? term?.label ?? name ?? '알 수 없음';

  // The popup is absolutely positioned, so it contributes nothing to the
  // anchor's own box: the anchor's rect IS the term's, and it is also the
  // origin the returned offset is relative to.
  const place = useCallback((popup: HTMLSpanElement | null) => {
    const box = anchor.current?.getBoundingClientRect();
    if (!popup || !box) return;
    setOffsetPx(
      popupOffsetPx(box, popup.offsetWidth, document.documentElement.clientWidth),
    );
  }, []);

  // Nothing to explain: render the text plainly rather than a control that
  // opens an empty popup.
  if (!term) return <span className={className}>{shown}</span>;

  return (
    <span ref={anchor} className={`relative inline-block ${className ?? ''}`}>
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
      {open && (
        <span
          ref={place}
          id={id}
          role="tooltip"
          style={{ left: offsetPx }}
          className="absolute top-full z-20 mt-1 w-64 max-w-[min(16rem,calc(100vw-2rem))] rounded-lg border border-slate-300 bg-white p-2 text-xs font-normal leading-relaxed text-slate-700 shadow-lg dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200"
        >
          {term.meaning}
        </span>
      )}
    </span>
  );
}
