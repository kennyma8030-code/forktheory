import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import type { Facets, HoodGroup } from "../../api/types";
import { useEdges } from "../../hooks/useEdges";
import { EASE, calm } from "../../lib/motion";
import type { MineView } from "../../lib/mine";
import { GOODS, NEEDS, PRICES } from "../../state/filters";
import { filterCount, flawLabel, toggle, type Route } from "../../state/route";
import { Icon } from "../Icon";
import { Dropdown, Option } from "../ui/Dropdown";

interface Props {
  route: Route;
  go: (patch: Partial<Route>) => void;
  facets: Facets | null;
  hoods: HoodGroup[];
  signedIn: boolean;
}

export const NOTHING: Partial<Route> = { topic: "", cuisine: "", borough: "", hood: "", price: "", openNow: false, goods: [], needs: [], flaws: [] };

/** What narrows the ranking besides its cuisine: a bubble each, in one row
 *  that slides as the cuisines do. The ones that are on stand first, or a
 *  short list could be the work of a bubble out of sight. The way back out
 *  stands still at the row's end. */
export function Filters({ route, go: move, facets, hoods, signedIn }: Props) {
  const rail = useRef<HTMLDivElement>(null);
  // The menus hang from the row's frame: inside the row its ends would cut them off.
  const [frame, setFrame] = useState<HTMLElement | null>(null);
  // Where each bubble stood when one was pressed.
  const was = useRef(new Map<Element, number>());
  const go = (patch: Partial<Route>) => {
    was.current = new Map([...(rail.current?.children ?? [])].map((b) => [b, b.getBoundingClientRect().left]));
    move(patch);
  };
  const filtered = filterCount(route) > 0;
  const area = route.hood || route.borough;
  const areaWord = hoods.length ? "Neighborhood" : "Area";
  // Every borough is offered, under its neighborhoods' heading or by itself.
  const loose = (facets?.boroughs ?? []).filter((b) => !hoods.some((g) => g.area === b.name));

  const all: { k: string; on: boolean; node: ReactNode }[] = [
    // A link can still name a topic or a complaint. It is said, so that it can be taken off.
    ...(route.topic ? [{ k: "topic", on: true, node: <Told label={route.topic} onDrop={() => go({ topic: "" })} /> }] : []),
    ...route.flaws.map((f) => ({ k: `flaw-${f}`, on: true, node: <Told label={flawLabel(f)} onDrop={() => go({ flaws: route.flaws.filter((x) => x !== f) })} /> })),
    {
      k: "area", on: area !== "", node: (
        <Dropdown
          label={areaWord} className={area ? "chip on" : "chip"} find={hoods.length ? "Find a neighborhood" : undefined} frame={frame}
          button={<><span>{area || areaWord}</span><Icon name="down" size={14} /></>}
        >
          {(typed) => {
            const has = (name: string) => name.toLowerCase().includes(typed);
            const groups = hoods.map((g) => ({ ...g, hoods: g.hoods.filter((h) => has(h.name) || has(g.area)) })).filter((g) => g.hoods.length);
            const wide = loose.filter((b) => has(b.name));
            return (
              <>
                {!typed && <Option chosen={!area} onPick={() => go({ hood: "", borough: "" })}>Any</Option>}
                {groups.map((g) => (
                  <div key={g.area} className="dd-group">
                    {g.area && <Option className="head" chosen={route.borough === g.area} onPick={() => go({ borough: g.area })}>{g.area}</Option>}
                    {g.hoods.map((h) => <Option key={h.name} chosen={route.hood === h.name} onPick={() => go({ hood: h.name })}>{h.name}</Option>)}
                  </div>
                ))}
                {wide.map((b) => <Option key={b.name} chosen={route.borough === b.name} onPick={() => go({ borough: b.name })}>{b.name}</Option>)}
                {!groups.length && !wide.length && <p className="dd-none">{typed || facets ? "No match" : "Loading"}</p>}
              </>
            );
          }}
        </Dropdown>
      ),
    },
    {
      k: "price", on: route.price !== "", node: (
        <Dropdown
          label="Price" className={route.price ? "chip on" : "chip"} menuClass="prices" frame={frame}
          button={<><span>{route.price || "Price"}</span><Icon name="down" size={14} /></>}
        >
          {() => (
            <>
              <Option chosen={!route.price} onPick={() => go({ price: "" })}>Any</Option>
              {PRICES.map((p) => <Option key={p} chosen={route.price === p} onPick={() => go({ price: p })}>{p}</Option>)}
            </>
          )}
        </Dropdown>
      ),
    },
    { k: "open", on: route.openNow, node: <Bubble on={route.openNow} onFlip={() => go({ openNow: !route.openNow })}>Open now</Bubble> },
    ...NEEDS.map((n) => {
      const on = route.needs.includes(n.k);
      return { k: `need-${n.k}`, on, node: <Bubble on={on} onFlip={() => go({ needs: toggle(route.needs, n.k) })}>{n.label}</Bubble> };
    }),
    ...GOODS.map((g) => {
      const on = route.goods.includes(g.k);
      return { k: `good-${g.k}`, on, node: <Bubble on={on} onFlip={() => go({ goods: toggle(route.goods, g.k) })}>{g.label}</Bubble> };
    }),
  ];
  const row = [...all.filter((b) => b.on), ...all.filter((b) => !b.on)];
  const order = row.map((b) => b.k).join("|");
  const { edge, slide } = useEdges(rail, order, true);

  // Each bubble glides from where it was to where the new order puts it, and
  // the row goes back to its start, where the ones that are on now stand.
  useLayoutEffect(() => {
    const el = rail.current;
    if (!el) return;
    el.scrollLeft = 0;
    if (!calm()) {
      for (const [b, x] of was.current) {
        const by = b.isConnected ? x - b.getBoundingClientRect().left : 0;
        if (by) b.animate([{ transform: `translateX(${by}px)` }, { transform: "none" }], { duration: 420, easing: EASE });
      }
    }
    was.current.clear();
  }, [order]);

  return (
    <div className="tools" ref={setFrame}>
      <div className={`rail-in${edge.l ? " l" : ""}${edge.r ? " r" : ""}`}>
        <div className="rail" role="group" aria-label="Filters" ref={rail}>
          {row.map((b) => <span key={b.k} className="bub" data-key={b.k}>{b.node}</span>)}
        </div>
        <button type="button" className="rail-b left" tabIndex={-1} aria-label="Back" onClick={() => slide(-1)}><Icon name="left" /></button>
        <button type="button" className="rail-b right" tabIndex={-1} aria-label="More filters" onClick={() => slide(1)}><Icon name="right" /></button>
      </div>
      {signedIn && <HideVisited view={route.mine} onChange={(mine) => go({ mine })} />}
      <button
        type="button" className={filtered ? "reset on" : "reset"} aria-label="Clear filters" data-tip="Clear filters" tabIndex={filtered ? 0 : -1}
        onClick={() => go(NOTHING)}
      >
        <Icon name="close" size={15} />
      </button>
    </div>
  );
}

function Bubble({ on, onFlip, children }: { on: boolean; onFlip: () => void; children: string }) {
  return <button type="button" className="chip" aria-pressed={on} onClick={onFlip}>{children}</button>;
}

function Told({ label, onDrop }: { label: string; onDrop: () => void }) {
  return (
    <button type="button" className="chip on told-chip" aria-label={`Remove ${label}`} onClick={onDrop}><span>{label}</span><Icon name="close" size={13} /></button>
  );
}

function HideVisited({ view, onChange }: { view: MineView; onChange: (v: MineView) => void }) {
  const on = view === "hide", word = on ? "Show visited" : "Hide visited";
  return (
    <button type="button" className="chip eye" aria-pressed={on} aria-label="Hide visited" data-tip={word} onClick={() => onChange(on ? "" : "hide")}>
      <Icon name="eyeoff" size={16} />
    </button>
  );
}
