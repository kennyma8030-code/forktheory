import type { Facets, HoodGroup } from "../../api/types";
import type { Near } from "../../hooks/useAhead";
import { GOODS, NEEDS, PRICES } from "../../state/filters";
import { flawLabel, toggle, type Route } from "../../state/route";
import { Icon } from "../Icon";
import { Dropdown, Option } from "../ui/Dropdown";

interface Props {
  route: Route;
  go: (patch: Partial<Route>) => void;
  facets: Facets | null;
  hoods: HoodGroup[];
  /** Reads ahead the list a patch would give (hooks/useAhead.ts useNear). */
  near: (patch: Partial<Route>) => Near;
}

export const NOTHING: Partial<Route> = { topic: "", cuisine: "", borough: "", hood: "", price: "", openNow: false, goods: [], needs: [], flaws: [] };

/** What narrows the ranking besides its cuisine: a bubble each, over as many
 *  rows as they need, so that all of them are in sight. */
export function Filters({ route, go, facets, hoods, near }: Props) {
  const ask = (patch: Partial<Route>) => ({ onPick: () => go(patch), near: near(patch) });
  const area = route.hood || route.borough;
  const areaWord = hoods.length ? "Neighborhood" : "Area";
  // Every borough is offered, under its neighborhoods' heading or by itself.
  const loose = (facets?.boroughs ?? []).filter((b) => !hoods.some((g) => g.area === b.name));

  return (
    <div className="tools" role="group" aria-label="Filters">
      <Dropdown
        label={areaWord} className={area ? "chip on" : "chip"} find={hoods.length ? "Find a neighborhood" : undefined}
        button={<><span>{area || areaWord}</span><Icon name="down" size={14} /></>}
      >
        {(typed) => {
          const has = (name: string) => name.toLowerCase().includes(typed);
          const groups = hoods.map((g) => ({ ...g, hoods: g.hoods.filter((h) => has(h.name) || has(g.area)) })).filter((g) => g.hoods.length);
          const wide = loose.filter((b) => has(b.name));
          return (
            <>
              {!typed && <Option chosen={!area} {...ask({ hood: "", borough: "" })}>Any</Option>}
              {groups.map((g) => (
                <div key={g.area} className="dd-group">
                  {g.area && <Option className="head" chosen={route.borough === g.area} {...ask({ borough: g.area })}>{g.area}</Option>}
                  {g.hoods.map((h) => <Option key={h.name} chosen={route.hood === h.name} {...ask({ hood: h.name })}>{h.name}</Option>)}
                </div>
              ))}
              {wide.map((b) => <Option key={b.name} chosen={route.borough === b.name} {...ask({ borough: b.name })}>{b.name}</Option>)}
              {!groups.length && !wide.length && <p className="dd-none">{typed || facets ? "No match" : "Loading"}</p>}
            </>
          );
        }}
      </Dropdown>
      <Dropdown
        label="Price" className={route.price ? "chip on" : "chip"} menuClass="prices"
        button={<><span>{route.price || "Price"}</span><Icon name="down" size={14} /></>}
      >
        {() => (
          <>
            <Option chosen={!route.price} {...ask({ price: "" })}>Any</Option>
            {PRICES.map((p) => <Option key={p} chosen={route.price === p} {...ask({ price: p })}>{p}</Option>)}
          </>
        )}
      </Dropdown>
      <Bubble on={route.openNow} {...ask({ openNow: !route.openNow })}>Open now</Bubble>
      {NEEDS.map((n) => <Bubble key={n.k} on={route.needs.includes(n.k)} {...ask({ needs: toggle(route.needs, n.k) })}>{n.label}</Bubble>)}
      {GOODS.map((g) => <Bubble key={g.k} on={route.goods.includes(g.k)} {...ask({ goods: toggle(route.goods, g.k) })}>{g.label}</Bubble>)}
      {/* A link can still name a topic or a complaint. It is said, so that it can be taken off. */}
      {route.topic && <Told label={route.topic} onDrop={() => go({ topic: "" })} />}
      {route.flaws.map((f) => <Told key={f} label={flawLabel(f)} onDrop={() => go({ flaws: route.flaws.filter((x) => x !== f) })} />)}
      <span className="tools-end" aria-hidden="true" />
    </div>
  );
}

function Bubble({ on, onPick, near, children }: { on: boolean; onPick: () => void; near: Near; children: string }) {
  return <button type="button" className="chip bub" aria-pressed={on} onClick={onPick} {...near}>{children}</button>;
}

function Told({ label, onDrop }: { label: string; onDrop: () => void }) {
  return (
    <button type="button" className="chip on told-chip" aria-label={`Remove ${label}`} onClick={onDrop}><span>{label}</span><Icon name="close" size={13} /></button>
  );
}
