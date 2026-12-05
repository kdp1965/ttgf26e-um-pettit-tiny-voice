"""rate_perword.py   Thresholds per word, chosen on dev-set speakers, for the chip as
it is (a decision every 160 ms) and for a decision every 80 ms; judged on test-set
speakers.  The rule for each word: the lowest threshold at which its own false
accepts on the dev sequences are no more than 1/N of the times it is said."""
import sys, os
sys.argv = sys.argv[:1] + ["--n=60"]
import numpy as np
import rate_test as R
from tv import data

T = R.T
n = R.n_seq


def per_class(sc, times, orders, thr):
    ev = T.accepts(sc, thr)
    heard, false = np.zeros(16, int), np.zeros(16, int)
    for s, order in enumerate(orders):
        events = [(times[t], int(k)) for t, k in enumerate(ev[s]) if k]
        used = set()
        for i, c in enumerate(order):
            if c < 2:
                continue
            for j, (t, k) in enumerate(events):
                if k == c and i * R.gap + 0.4 <= t < i * R.gap + 1.6 and j not in used:
                    heard[c] += 1
                    used.add(j)
                    break
        for j, (t, k) in enumerate(events):
            if j not in used:
                false[k] += 1
    return heard, false


dev_f, dev_o = R.audio("dev", 21)
test_f, test_o = R.audio("test", 22)
print("%-12s %-8s %s" % ("decisions", "budget", "test: heard, false accepts   (thresholds red green blue yellow white on off)"))
for name, lay, sh, mul in R.VARIANTS[:2]:
    dsc, dt = R.scores(dev_f, lay, sh)
    tsc, tt = R.scores(test_f, lay, sh)
    for budget in (20, 12, 8):
        thr = np.full(16, 6144)
        for c in range(2, 9):
            for v in range(1024, 30001, 512):
                t = thr.copy(); t[c] = v
                if per_class(dsc, dt, dev_o, t)[1][c] <= n / float(budget):
                    break
            thr[c] = v
        h, f = per_class(tsc, tt, test_o, thr)
        print("%-12s 1/%-6d %3.0f%%, %3d   (%s)" % (name, budget, 100.0 * h.sum() / (7 * n), f.sum(), " ".join(str(thr[c]) for c in range(2, 9))), flush=True)
