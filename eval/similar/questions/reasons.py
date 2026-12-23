"""Say why two places were matched, and point at the comments that show it.

A score here is a sum over pairs of posts, so the reason is the pairs that gave
most of it: the posts both were named under, or two posts asking much the same,
and the comments that named each place there.
"""

import numpy as np

from data import good_mention, lab

SHOW = 90


def comments(sub):
    """{(place, post): comment id}, the best comment naming that place there: one
    that recommends it first, then the higher score. A comment its author or a
    moderator removed later is never pointed at."""
    m = lab.load("mentions", sub, ["key", "thread_id", "comment_id", "is_negated", "avoid", "overall_level", "score"])
    c = lab.load("comments", sub, ["comment_id", "gone"])
    m = m[m.comment_id.isin(c.comment_id[~c.gone.astype(bool)])]
    m = m.assign(ok=good_mention(m)).sort_values(["ok", "score", "comment_id"], ascending=[False, False, True])
    m = m.drop_duplicates(["key", "thread_id"])
    return {(k, t): c for k, t, c in zip(m.key, m.thread_id, m.comment_id)}


def cut(title):
    t = " ".join(title.split())
    return t if len(t) <= SHOW else t[:SHOW].rsplit(" ", 1)[0] + "..."


class Reasons:
    def __init__(self, city):
        self.city, self.at = city, {k: i for i, k in enumerate(city.places.key)}
        self.said, self.k = comments(city.sub), city.k  # symmetric, so a row is also a column
        self.title, self.thread = city.posts.title.to_numpy(), city.posts.thread_id.to_numpy()
        self.places = city.posts.places.to_numpy()
        self.words = {c: w for w, c in city.word_ids.items()}
        self.heft = np.zeros(city.a.shape[1], np.float32)

    def pairs(self, seed, matches, n=3):
        """{match: [(seed's post, match's post), ...]}, the heaviest first, each
        post used once."""
        a, out = self.city.a, {}
        s = a[self.at[seed]]
        self.heft[s.indices] = s.data
        reach = s @ self.k
        near = np.zeros(a.shape[1], np.float32)
        near[reach.indices] = reach.data
        for m in matches:
            r = a[self.at[m]]
            gain, got, used = near[r.indices] * r.data, [], set()
            for j in np.argsort(-gain, kind="stable")[:n * 4]:
                c = r.indices[j]
                if gain[j] <= 0 or len(got) == n:
                    break
                lo, hi = self.k.indptr[c], self.k.indptr[c + 1]
                q = self.k.indices[lo:hi]
                p = q[np.argmax(self.heft[q] * self.k.data[lo:hi])]
                if p in used or c in used:
                    continue
                used |= {p, c}
                got.append((p, c))
            out[m] = got
        self.heft[s.indices] = 0
        return out

    def shared_words(self, seed, match, n=3):
        """What both are asked for, the most telling first."""
        x = self.city.asked[self.at[seed]].multiply(self.city.asked[self.at[match]]).tocoo()
        return [self.words[c] for c, v in sorted(zip(x.col, x.data), key=lambda t: (-t[1], t[0]))[:n] if v > 0.01]

    def explain(self, seed, matches):
        """{match: (reasons, comment ids)}"""
        out = {}
        for m, pairs in self.pairs(seed, matches).items():
            why, ids = [], []
            words = self.shared_words(seed, m)
            if words:
                why.append("Both come up when people ask for " + ", ".join(words))
            for p, c in pairs:
                why.append(f'Both named under "{cut(self.title[p])}"' if p == c else
                           f'One named under "{cut(self.title[p])}", the other under "{cut(self.title[c])}"')
                ids += [self.said.get((seed, self.thread[p])), self.said.get((m, self.thread[c]))]
            out[m] = why, list(dict.fromkeys(i for i in ids if i))
        return out
