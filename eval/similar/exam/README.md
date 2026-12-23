# The held-out exam

Written before any label existed.

- **Seeds:** the 84 in `lab.reserved`: 5 popular, 4 known and 3 thin places in each
  of seven cities, drawn by hash. No method was developed on them.
- **Compared:** the five single methods, `combined/final` (profile's ranking with
  two repairs, plus questions) and `combined/simple` (the same without questions).
  Closed places are left in for all of them.
- **Judges:** two, who built none of the methods. Each labels every pair, without
  being told which method suggested it and without seeing the other's labels.
- **Measure:** good@5, averaged over the two judges.
- **The choice:** `simple`, unless `final` beats it with a 95% paired interval above
  zero under both judges. If a single method beats `simple` that clearly, it is that
  method. `simple` was picked after its author had seen fresh scores, so
  this is its first clean test.

# The result

good@5, averaged over the two judges, who agreed on good or bad for 95.9% of the
1,415 pairs. Everything per judge, tier and city is in `scores.txt`.

| method | good@5 | against `simple` |
|---|---|---|
| combined/final | .936 | +.020 [+.001, +.043] |
| **combined/simple** | **.915** | |
| profile | .898 | -.018 [-.036, +.001] |
| terms | .801 | -.114 [-.167, -.065] |
| questions | .767 | -.149 [-.217, -.085] |
| fans | .556 | -.360 [-.436, -.283] |
| comparisons | .432 | -.483 [-.563, -.405] |

**The choice is `simple`.** `final` had to beat it with an interval above zero
under both judges, and did under one: judge a +.017 [-.002, +.038], judge b +.024
[+.002, +.050]. That is close. `final` is probably a little better, by about one
suggestion in fifty, most of it on thin places (.90 against .86), and the price is
a second pipeline and post vectors kept up to date in every city.

Worth knowing when reading the numbers:

- 84 seeds is few for one city (12) or one tier in it; read only the totals closely.
- A place listed twice for one seed under two spellings counts twice, for every method.
- The seeds are not drawn in proportion: thin places are 60% of the board and a
  quarter of the exam.
- Both judges could see recent commit messages with general remarks about the
  methods. The sheets do not say which method made a suggestion.
- Judge a grew slightly more lenient over the sheets. A seed's suggestions from all
  methods sit on one sheet, so this favours none of them.
- `pegasus` in Chicago is two places under one name, and neither judge could settle it.
