// The order in which cities' default rankings are read ahead while the
// visitor is on the landing page, one request at a time. Pure and free of
// the API client so it can be tested on its own (frontend/tests).

/** The next city to read: the highlighted one if it has not been tried,
 *  otherwise the first untried in list order. Null when nothing is left. */
export function nextCity(cities: readonly string[], active: string | null, tried: ReadonlySet<string>): string | null {
  if (active !== null && cities.includes(active) && !tried.has(active)) return active;
  return cities.find((c) => !tried.has(c)) ?? null;
}

/** Whether to read ahead at all: not for a visitor who asked the browser to
 *  save data, which is spending theirs on pages they may never open. */
export const mayPrefetch = (connection: { saveData?: boolean } | undefined): boolean => !connection?.saveData;

/**
 * How much may be read for a reader who only looks as if they might ask for
 * it. The server counts what one caller reads (app/ratelimit.py), and a
 * pointer drawn slowly down a menu of neighborhoods would spend it all, so
 * that the one finally chosen is refused. So reads ahead have a purse of their
 * own, a third of that, which fills again far slower than a pointer moves.
 */
export class Purse {
  private left: number;
  private at: number;
  private most: number;
  private perSecond: number;
  private clock: () => number;

  constructor(most: number, perSecond: number, clock: () => number = Date.now) {
    [this.most, this.perSecond, this.clock] = [most, perSecond, clock];
    [this.left, this.at] = [most, clock()];
  }

  /** Whether `n` more may be read now; if so they are spent. */
  take(n = 1): boolean {
    const now = this.clock();
    this.left = Math.min(this.most, this.left + (Math.max(0, now - this.at) / 1000) * this.perSecond);
    this.at = now;
    if (this.left < n) return false;
    this.left -= n;
    return true;
  }
}

/**
 * Reads one city at a time through `run`, highlighted city first.
 *
 * Each city is tried once per visit, whether it worked or not: a failure is
 * left for the city view's own request (and its retry button) rather than
 * repeated here. Turning it off only stops new reads from starting; one in
 * flight finishes, and turning it on again carries on with the cities not
 * yet tried.
 */
export class Prefetcher {
  private cities: readonly string[] = [];
  private active: string | null = null;
  private on = false;
  private busy = false;
  private tried = new Set<string>();

  private run: (city: string) => Promise<unknown>;

  // Not a parameter property: node's type stripping (npm test) cannot run those.
  constructor(run: (city: string) => Promise<unknown>) {
    this.run = run;
  }

  update(o: { cities?: readonly string[]; active?: string | null; on?: boolean }): void {
    if (o.cities !== undefined) this.cities = o.cities;
    if (o.active !== undefined) this.active = o.active;
    if (o.on !== undefined) this.on = o.on;
    this.pump();
  }

  private pump(): void {
    if (!this.on || this.busy) return;
    const city = nextCity(this.cities, this.active, this.tried);
    if (city === null) return;
    this.tried.add(city);
    this.busy = true;
    // `run` may throw before it returns a promise; either way it is silent.
    new Promise((resolve) => resolve(this.run(city))).then(
      () => this.done(),
      () => this.done(),
    );
  }

  private done(): void {
    this.busy = false;
    this.pump();
  }
}
