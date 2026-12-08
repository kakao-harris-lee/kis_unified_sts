import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import Term, { popupOffsetPx } from './Term';
import { GLOSSARY } from '@/lib/dashboard/tosGlossary';

describe('용어 풀이', () => {
  it('shows the plain-Korean name in place of the raw code', () => {
    render(<Term name="STAGE_DENIED" />);
    expect(screen.getByText('단계에서 거절')).toBeInTheDocument();
  });

  it('carries its explanation even while closed, so nothing is ever unexplained', () => {
    render(<Term name="hi_vol" />);
    expect(screen.getByText('변동성 충분')).toHaveAttribute('title', GLOSSARY.hi_vol.meaning);
  });

  it('is focusable and describes itself once focused', async () => {
    render(<Term name="hi_vol" />);
    const term = screen.getByText('변동성 충분');
    expect(term).toHaveAttribute('tabindex', '0');
    await userEvent.tab();
    expect(term).toHaveFocus();
    // aria-describedby takes precedence over title, and points at the popup.
    const described = term.getAttribute('aria-describedby');
    expect(described).toBeTruthy();
    expect(screen.getByRole('tooltip')).toHaveAttribute('id', described as string);
  });

  it('opens and closes on tap, for a device with no hover', () => {
    render(<Term name="hi_vol" />);
    const term = screen.getByText('변동성 충분');
    // A tap fires pointerenter first. If that opened the popup, the click
    // behind it would immediately close it again and touch would never work.
    // jsdom implements no PointerEvent, so `pointerType` has to be set on the
    // event object by hand — fireEvent's init would otherwise be dropped and
    // the enter would read as a mouse.
    const tap = () => {
      const enter = new Event('pointerenter', { bubbles: false });
      Object.defineProperty(enter, 'pointerType', { value: 'touch' });
      fireEvent(term, enter);
      fireEvent.click(term);
    };
    tap();
    expect(screen.getByRole('tooltip')).toBeInTheDocument();
    tap();
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
  });

  it('opens on hover for a pointer that can leave again', async () => {
    render(<Term name="hi_vol" />);
    const term = screen.getByText('변동성 충분');
    await userEvent.hover(term);
    expect(screen.getByRole('tooltip')).toBeInTheDocument();
    await userEvent.unhover(term);
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
  });

  it('closes on Escape while keeping focus on the term', async () => {
    render(<Term name="hi_vol" />);
    await userEvent.tab();
    expect(screen.getByRole('tooltip')).toBeInTheDocument();
    await userEvent.keyboard('{Escape}');
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
    expect(screen.getByText('변동성 충분')).toHaveFocus();
  });

  it('keeps its sentence out of the surrounding text while closed', () => {
    // An always-rendered description would put a paragraph inside every table
    // cell on the page — and inside every text assertion over one.
    render(
      <p data-testid="row">
        마지막 차단 사유: <Term name="STAGE_DENIED" /> · 15:18
      </p>,
    );
    expect(screen.getByTestId('row')).toHaveTextContent('마지막 차단 사유: 단계에서 거절 · 15:18');
  });

  it('is not a button — this page commands nothing', () => {
    render(<Term name="STAGE_DENIED" />);
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('renders a term it has never seen as plain text, rather than hiding it', () => {
    render(<Term name="SOME_FUTURE_CODE" />);
    const shown = screen.getByText('SOME_FUTURE_CODE');
    expect(shown).not.toHaveAttribute('tabindex');
    expect(shown).not.toHaveAttribute('title');
  });

  it('lets a caller keep its own wording over the glossary label', () => {
    render(<Term name="TOS_LEDGER_FIFO_OPEN_LOTS">보유 (TOS 기준)</Term>);
    expect(screen.getByText('보유 (TOS 기준)')).toBeInTheDocument();
  });
});

/**
 * The placement decision alone, in plain numbers.
 *
 * jsdom lays nothing out, so the rects here are the ones the browser measured:
 * UX Gate 2026-12-08 read the popup at 256px, a right-column term at
 * left 1044.33 / right 1117.30 on a 1280px viewport, and the same term at
 * left 223 / right 295.97 on a 360px one.
 */
describe('용어 풀이 — 풍선의 가로 위치', () => {
  const POPUP = 256;

  it('leaves a popup that already fits where it is — aligned to the term’s left', () => {
    expect(popupOffsetPx({ left: 29, right: 92.38 }, POPUP, 360)).toBe(0);
    expect(popupOffsetPx({ left: 42, right: 129.38 }, POPUP, 1280)).toBe(0);
  });

  it('aligns to the term’s right edge when the left-aligned box would cross the right edge', () => {
    // 1280px: 1044.33 + 256 = 1300.33, 20px past the viewport — the measured
    // defect. Right-aligned it ends exactly at the term's right edge.
    const offset = popupOffsetPx({ left: 1044.33, right: 1117.3 }, POPUP, 1280);
    expect(1044.33 + offset).toBeCloseTo(1117.3 - POPUP, 2);
    expect(1044.33 + offset + POPUP).toBeLessThanOrEqual(1280 - 8);
  });

  it('keeps a 360px right-hand term inside both edges', () => {
    // Left-aligned this reached x=479 on a 360px screen; right-aligned it
    // starts at 39.97, which is still clear of the left margin.
    const offset = popupOffsetPx({ left: 223, right: 295.97 }, POPUP, 360);
    expect(223 + offset).toBeCloseTo(39.97, 2);
    expect(223 + offset + POPUP).toBeLessThanOrEqual(360 - 8);
  });

  it('never pushes the popup past the left edge when the right-aligned box would start off screen', () => {
    // A narrow term near the middle of a 300px screen. Aligning to its right
    // edge starts the box at 200 − 256 = −56, which is the overflow the flip
    // was removing — so the left clamp has to take over and sit it at the
    // 8px margin. −92 is the only answer that proves the clamp ran: without
    // it the offset would be −156.
    const offset = popupOffsetPx({ left: 100, right: 200 }, POPUP, 300);
    expect(offset).toBe(-92);
    expect(100 + offset).toBe(8);
  });

  it('sits the popup against the right limit when the term’s right edge is not enough', () => {
    // A term reaching the very edge of a 360px screen: the flip puts the box
    // at 360 − 256 = 104, which still ends at 360 — past the 352 limit. The
    // box is then placed against the limit itself, ending exactly at 352.
    const offset = popupOffsetPx({ left: 100, right: 360 }, POPUP, 360);
    expect(offset).toBe(-4);
    expect(100 + offset + POPUP).toBe(360 - 8);
  });

  it('stays at the default alignment while no size is known (server render, jsdom)', () => {
    expect(popupOffsetPx({ left: 0, right: 0 }, 0, 1280)).toBe(0);
    expect(popupOffsetPx({ left: 0, right: 0 }, POPUP, 0)).toBe(0);
  });
});

describe('용어 풀이 — 풍선이 잰 값을 쓴다', () => {
  // jsdom defines offsetWidth on the prototype itself, so deleting it would
  // leave every later suite in this worker without it. Put back exactly what
  // was there — and delete only if there was nothing.
  let offsetWidthDescriptor: PropertyDescriptor | undefined;

  afterEach(() => {
    vi.restoreAllMocks();
    if (offsetWidthDescriptor) {
      Object.defineProperty(HTMLElement.prototype, 'offsetWidth', offsetWidthDescriptor);
    } else {
      Reflect.deleteProperty(HTMLElement.prototype, 'offsetWidth');
    }
    offsetWidthDescriptor = undefined;
  });

  /** jsdom has no layout: give it the one rect and the one width Term reads. */
  function stubLayout({ left, right, viewport, popupWidth }: {
    left: number;
    right: number;
    viewport: number;
    popupWidth: number;
  }) {
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue({
      left, right, top: 0, bottom: 0, x: left, y: 0,
      width: right - left, height: 18, toJSON: () => ({}),
    } as DOMRect);
    vi.spyOn(document.documentElement, 'clientWidth', 'get').mockReturnValue(viewport);
    offsetWidthDescriptor = Object.getOwnPropertyDescriptor(
      HTMLElement.prototype,
      'offsetWidth',
    );
    Object.defineProperty(HTMLElement.prototype, 'offsetWidth', {
      configurable: true,
      get: () => popupWidth,
    });
  }

  it('shifts the popup left when the term sits in the right-hand column', async () => {
    stubLayout({ left: 1044.33, right: 1117.3, viewport: 1280, popupWidth: 256 });
    render(<Term name="hi_vol" />);
    await userEvent.tab();
    // −183.03: the distance from the term's left edge back to where a
    // right-aligned 256px box starts. Compared as a number, because the
    // subtraction leaves float dust in the serialized style string.
    const left = parseFloat(screen.getByRole('tooltip').style.left);
    expect(left).toBeCloseTo(-183.03, 2);
    expect(1044.33 + left + 256).toBeLessThanOrEqual(1280 - 8);
  });

  it('leaves a term with room to its right at the default alignment', async () => {
    stubLayout({ left: 29, right: 92.38, viewport: 360, popupWidth: 256 });
    render(<Term name="hi_vol" />);
    await userEvent.tab();
    expect(screen.getByRole('tooltip')).toHaveStyle({ left: '0px' });
  });
});
