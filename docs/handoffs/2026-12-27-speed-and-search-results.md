# Speed and search: what was measured on December 27, 2026

What the release in `release-scores.md` is worth, and how that was found out,
so that the next change can be held against the same numbers. "Before" is
`9a0bb0d`, the code that was live that day. Both ran on a copy of production,
on one machine, with 1 GB for Postgres and 1 GB for the site, a disk held to
80 MB/s, and nothing in memory at the start. These are not timings of the live
site: that adds the way to the server and back, 140 ms from the east coast.

## Speed

| | Before | After |
|---|---|---|
| First page, everything it asks for | 6.9 s | 0.14 s |
| First place opened (Katz's) | 5.7 s | 0.13 s |
| Another city's list, first time | 2.8 to 4.8 s | 0.01 to 0.02 s |
| 60 searches, one at a time | 22 failed, median 10.1 s, p95 26 s | none failed, median 0.12 s, p95 0.47 s |
| 20 visitors at once | 42.5% of requests failed | none |
| 50 visitors at once | 63.8% failed | none of 3,688, p95 35 ms or less |
| 200 visitors at once | not tried | none of 14,592 |
| The daily refresh of all cities | 13 to 27 minutes | 2 minutes, none of 15,170 requests failed meanwhile |
| Postgres silent for 20 s | not tried | lists and pins go on; a place nobody opened before is a 503 |

The hourly alert function matters as much as any of this. The old one
(its queries read far more than they need) failed 20.8% of 50 visitors' requests for the
50 seconds it ran, with the new site too. `ops/pipeline_alerts.ts` ran 12
seconds and failed none.

Over 2 seconds still: a first visit on a slow line (1.6 Mbps), list 2.8 to 3.3
s and first pin 4.6 to 5.2 s. That is the map library's size, not the server.

## Search quality

Two exams written before the code was run on them, 160 and 120 queries over
seven cities, in the second about half of them taken from what people really
asked in threads. Every place in any
version's first ten was graded 0 to 3 by judges (models) who did not know which
version had returned it; one pair in six was graded twice, 87 and 88% the same.
nDCG@10, 1.0 being the best order possible. "Before" had its time limits lifted
for this, or a third of its searches would have failed and scored nothing.

| | Before | After |
|---|---|---|
| Exam 1 (129 searches, first version) | .513 | .746 |
| Exam 2 (109 searches, what is released) | .398 | .735 |
| Exam 2, first place is a good one | 45% | 78% |
| Exam 2, no place breaks a hard wish | 41% | 67% |

The second round of work was worth +.039 [+.006, +.074] on exam 2. The third
was worth nothing there, -.001 [-.007, +.005], and is in because a place that
stands in the data under two names no longer takes two rows (10 in 109
searches, now none).

Weak still, by nDCG on exam 2: "like X" .54, moods .56, several wishes at once
.69. Limits of the data and not of the search: hours or prices are known for
11 to 24% of places, and 1,783 pairs of names look like one place each
(`python -m app.doubles FILE` writes them; merging them is a decision to make).

The exams, grades and scorers are in `foodnyc-data/search-exam` and
`search-exam2` on the owner's computer, not here: they hold comments. They have
been read now, so the next change to search needs new queries.

## Memory

The site's process held 300 MB of its own at most, the container about 440 MB
with the files it keeps open; Postgres stayed under its gigabyte. Two limits of
1 GB are at most $20 a month at $10 per GB, and Railway bills what is used.
