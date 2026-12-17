import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import Term, { popupLeftPx, popupTopPx } from './Term';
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
    expect(popupLeftPx({ left: 29, right: 92.38 }, POPUP, 360)).toBe(29);
    expect(popupLeftPx({ left: 42, right: 129.38 }, POPUP, 1280)).toBe(42);
  });

  it('aligns to the term’s right edge when the left-aligned box would cross the right edge', () => {
    // 1280px: 1044.33 + 256 = 1300.33, 20px past the viewport — the measured
    // defect. Right-aligned it ends exactly at the term's right edge.
    const left = popupLeftPx({ left: 1044.33, right: 1117.3 }, POPUP, 1280);
    expect(left).toBeCloseTo(1117.3 - POPUP, 2);
    expect(left + POPUP).toBeLessThanOrEqual(1280 - 8);
  });

  it('keeps a 360px right-hand term inside both edges', () => {
    // Left-aligned this reached x=479 on a 360px screen; right-aligned it
    // starts at 39.97, which is still clear of the left margin.
    const left = popupLeftPx({ left: 223, right: 295.97 }, POPUP, 360);
    expect(left).toBeCloseTo(39.97, 2);
    expect(left + POPUP).toBeLessThanOrEqual(360 - 8);
  });

  it('never pushes the popup past the left edge when the right-aligned box would start off screen', () => {
    // A narrow term near the middle of a 300px screen. Aligning to its right
    // edge starts the box at 200 − 256 = −56, which is the overflow the flip
    // was removing — so the left clamp has to take over and sit it at the
    // 8px margin. Without that clamp the answer would be −56.
    expect(popupLeftPx({ left: 100, right: 200 }, POPUP, 300)).toBe(8);
  });

  it('sits the popup against the right limit when the term’s right edge is not enough', () => {
    // A term reaching the very edge of a 360px screen: the flip puts the box
    // at 360 − 256 = 104, which still ends at 360 — past the 352 limit. The
    // box is then placed against the limit itself, ending exactly at 352.
    const left = popupLeftPx({ left: 100, right: 360 }, POPUP, 360);
    expect(left).toBe(96);
    expect(left + POPUP).toBe(360 - 8);
  });

  it('stays at the default alignment while no size is known (server render, jsdom)', () => {
    expect(popupLeftPx({ left: 42, right: 129.38 }, 0, 1280)).toBe(42);
    expect(popupLeftPx({ left: 42, right: 129.38 }, POPUP, 0)).toBe(42);
  });
});

describe('용어 풀이 — 풍선의 세로 위치', () => {
  // A two-line explanation beside the 18px-tall term the gate measured.
  const POPUP = 72;

  it('opens below the term, the gap clear of it', () => {
    expect(popupTopPx({ top: 300, bottom: 318 }, POPUP, 900)).toBe(322);
  });

  it('flips above the term when the box would run past the bottom edge', () => {
    // Below is 860 + 4 + 72 = 936, past the 892 limit on a 900px viewport. A
    // `fixed` popup cannot be scrolled to, so below would simply be cut off.
    expect(popupTopPx({ top: 842, bottom: 860 }, POPUP, 900)).toBe(842 - 4 - 72);
  });

  it('keeps a popup that fits on neither side inside the viewport', () => {
    // A 320px sentence beside a term mid-way down a 360px-tall window: below
    // is 186 + 320, above is 164 − 324, both off screen — so it sits against
    // the bottom limit. Taller than the window itself, it sits at the top,
    // where the start of the sentence is at least readable.
    expect(popupTopPx({ top: 164, bottom: 182 }, 320, 360)).toBe(32);
    expect(popupTopPx({ top: 164, bottom: 182 }, 400, 360)).toBe(8);
  });

  it('opens below while no size is known (server render, jsdom)', () => {
    expect(popupTopPx({ top: 300, bottom: 318 }, 0, 900)).toBe(322);
    expect(popupTopPx({ top: 300, bottom: 318 }, POPUP, 0)).toBe(322);
  });
});

describe('용어 풀이 — 풍선이 잰 값을 쓴다', () => {
  interface Layout {
    rect: { left: number; right: number; top: number; bottom: number };
    viewport: { width: number; height: number };
    popup: { width: number; height: number };
  }

  const SIZE = { width: 256, height: 72 };
  /** The right-hand column term whose popup overflowed at 1280px. */
  const RIGHT_COLUMN: Layout = {
    rect: { left: 1044.33, right: 1117.3, top: 320, bottom: 338 },
    viewport: { width: 1280, height: 900 },
    popup: SIZE,
  };
  /** The same term after the window narrows to 360px. */
  const NARROWED: Layout = {
    rect: { left: 223, right: 295.97, top: 320, bottom: 338 },
    viewport: { width: 360, height: 800 },
    popup: SIZE,
  };
  /** A term with 256px to spare on its right — the default alignment holds. */
  const ROOMY: Layout = {
    rect: { left: 29, right: 92.38, top: 320, bottom: 338 },
    viewport: { width: 360, height: 800 },
    popup: SIZE,
  };

  let layout: Layout;
  // jsdom defines the offset sizes on the prototype itself, so deleting them
  // would leave every later suite in this worker without them. Put back
  // exactly what was there — and delete only if there was nothing.
  const saved = new Map<string, PropertyDescriptor | undefined>();

  // jsdom has no layout: give it the rect and the two sizes Term reads, from a
  // `layout` a test can swap mid-flight to stand for a resize or a scroll.
  beforeEach(() => {
    layout = RIGHT_COLUMN;
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(() => {
      const { left, right, top, bottom } = layout.rect;
      return {
        left, right, top, bottom, x: left, y: top,
        width: right - left, height: bottom - top, toJSON: () => ({}),
      } as DOMRect;
    });
    vi.spyOn(document.documentElement, 'clientWidth', 'get')
      .mockImplementation(() => layout.viewport.width);
    vi.spyOn(document.documentElement, 'clientHeight', 'get')
      .mockImplementation(() => layout.viewport.height);
    for (const property of ['offsetWidth', 'offsetHeight'] as const) {
      saved.set(property, Object.getOwnPropertyDescriptor(HTMLElement.prototype, property));
      Object.defineProperty(HTMLElement.prototype, property, {
        configurable: true,
        get: () =>
          property === 'offsetWidth' ? layout.popup.width : layout.popup.height,
      });
    }
  });

  afterEach(() => {
    vi.restoreAllMocks();
    for (const [property, descriptor] of saved) {
      if (descriptor) Object.defineProperty(HTMLElement.prototype, property, descriptor);
      else Reflect.deleteProperty(HTMLElement.prototype, property);
    }
    saved.clear();
  });

  /** A term inside the `overflow-x-auto` wrapper this page's tables use. */
  function renderInScrollBox() {
    return render(
      <div data-testid="scrollbox" className="min-w-0 lg:overflow-x-auto">
        <Term name="hi_vol" />
      </div>,
    );
  }

  it('places the popup at the measured viewport coordinates', async () => {
    render(<Term name="hi_vol" />);
    await userEvent.tab();
    const { style } = screen.getByRole('tooltip');
    // Right-aligned to the term, because left-aligned the 256px box ended at
    // 1300.33. Compared as numbers: the subtraction leaves float dust in the
    // serialized style string.
    expect(parseFloat(style.left)).toBeCloseTo(1117.3 - 256, 2);
    expect(parseFloat(style.top)).toBeCloseTo(342, 2);
    // Hidden only until measured — an unmeasured popup is out of the
    // accessibility tree, so it must not stay that way.
    expect(style.visibility).toBe('');
  });

  it('leaves a term with room to its right at the default alignment', async () => {
    layout = ROOMY;
    render(<Term name="hi_vol" />);
    await userEvent.tab();
    expect(screen.getByRole('tooltip')).toHaveStyle({ left: '29px', top: '342px' });
  });

  it('re-places a popup that is left open across a resize', async () => {
    // #1351(1): the popup was placed once, when it mounted. A popup opened by
    // a tap and left open through a rotation or a narrowing (1280px → 360px)
    // kept the old coordinates and could sit off screen until it was closed.
    // Hover- and focus-opened popups close themselves; a tap-opened one does
    // not, which is why this is reachable at all.
    render(<Term name="hi_vol" />);
    await userEvent.tab();
    expect(parseFloat(screen.getByRole('tooltip').style.left)).toBeCloseTo(861.3, 2);

    layout = NARROWED;
    fireEvent(window, new Event('resize'));
    const left = parseFloat(screen.getByRole('tooltip').style.left);
    expect(left).toBeCloseTo(39.97, 2);
    expect(left + 256).toBeLessThanOrEqual(360 - 8);
  });

  it('draws the popup outside the ancestor that would clip it', async () => {
    // #1351(2): half the terms on this page sit in a table wrapped in
    // `lg:overflow-x-auto`. An absolutely positioned popup was clipped by that
    // wrapper rather than by the screen, hiding the explanation on exactly the
    // wide layouts where the wrapper scrolls.
    renderInScrollBox();
    await userEvent.tab();
    const popup = screen.getByRole('tooltip');
    expect(screen.getByTestId('scrollbox')).not.toContainElement(popup);
    // Still this term's description, wherever it is drawn.
    expect(screen.getByText('변동성 충분')).toHaveAttribute('aria-describedby', popup.id);
  });

  it('re-places the popup when the box it is drawn over scrolls', async () => {
    // Drawn outside that box, the popup no longer moves with it — and `scroll`
    // does not bubble, so only a capturing listener hears a wrapper scroll at
    // all. Without one the term slides out from under its own explanation.
    renderInScrollBox();
    await userEvent.tab();
    expect(parseFloat(screen.getByRole('tooltip').style.left)).toBeCloseTo(861.3, 2);

    layout = ROOMY;
    fireEvent.scroll(screen.getByTestId('scrollbox'));
    expect(screen.getByRole('tooltip')).toHaveStyle({ left: '29px' });
  });
});
