import { Component, lazy, Suspense, useMemo, useState, type ReactNode } from "react";

const loadFlow = () => import("./AskFlow");

/** The dev view's account of one answer (AskFlow), loaded on demand and
 *  fenced off: a chunk that will not load (a tab open across a deploy) or
 *  anything the view throws while drawing is one line with a way to try
 *  again, and the answer stays as it is. Trying again loads the chunk
 *  afresh, since React keeps a lazy component's failure. */
export function FlowPanel({ trace }: { trace: unknown }) {
  const [attempt, setAttempt] = useState(0);
  const Flow = useMemo(() => lazy(loadFlow), [attempt]);
  return (
    <Fence key={attempt} onRetry={() => setAttempt((n) => n + 1)}>
      <Suspense fallback={<p className="turn-small">Loading the flow…</p>}>
        <Flow trace={trace} />
      </Suspense>
    </Fence>
  );
}

class Fence extends Component<{ children: ReactNode; onRetry: () => void }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: unknown) {
    console.error("ask: the flow view failed", error);
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <p className="turn-small" role="alert">
        The flow could not be shown. <button type="button" className="textlink" onClick={this.props.onRetry}>Try again</button>
      </p>
    );
  }
}
