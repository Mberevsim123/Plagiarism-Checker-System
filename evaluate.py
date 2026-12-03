"""Evaluates the lexical baseline, TF-IDF baseline, LSA-only and the proposed semantic engine on a labelled passage set."""
import os, sys, json, time, numpy as np, matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot as plt
HERE = os.path.dirname(os.path.abspath(__file__)); os.chdir(HERE)      # paths below are relative to the project root
try:
    import seaborn as sns
except ImportError:                                                     # charts degrade gracefully without seaborn
    sns = None
sys.path.insert(0, 'data'); from passages import P, O
from engine import *
from sklearn.metrics import roc_auc_score, roc_curve
bg = open('data/background.txt', encoding='utf-8').read().split('\n')
if sns: sns.set_theme(style='whitegrid')
CATS = ['Exact copy', 'Synonym substitution', 'Sentence restructuring', 'Heavy paraphrase']
def repo_of(docs, eng):
    sents = [(i, P[i][0], s) for i in docs for s in sentences(P[i][1])]
    eng.fit([s[2] for s in sents]); E = eng.embed([s[2] for s in sents])
    return [(a, b, c, (E[k] if eng.method != 'tfidf' else E[k])) for k, (a, b, c) in enumerate(sents)]
def run(method):
    eng = Engine(method, bg); full = repo_of(range(len(P)), eng); rows = []; t0 = time.time(); nq = 0
    for i, p in enumerate(P):
        for c in range(4):                                  # 1 original text + 3 variants against the full repository
            sc, res = analyse(eng, p[1] if c == 0 else p[c + 1], full); nq += 1
            top = max(set(r['doc_id'] for r in res), key=[r['doc_id'] for r in res].count)
            rows.append(dict(i=i, cat=c, label=1, score=sc, hit=int(top == i)))
    qtime = (time.time() - t0) / nq
    for i, p in enumerate(P):                               # negatives: passage i against a repository that does not contain it
        e2 = Engine(method, bg); r2 = repo_of([j for j in range(len(P)) if j != i], e2); sc, _ = analyse(e2, p[1], r2); rows.append(dict(i=i, cat=-1, label=0, score=sc, hit=0))
    for k, o in enumerate(O):
        sc, _ = analyse(eng, o, full); rows.append(dict(i=100 + k, cat=-1, label=0, score=sc, hit=0))
    return rows, qtime
def best_thr(rows):
    y = np.array([r['label'] for r in rows]); s = np.array([r['score'] for r in rows]); best = (0, .5)
    u = np.unique(s); cand = (u[:-1] + u[1:]) / 2
    for t in cand:
        p = s >= t; tp = (p & (y == 1)).sum(); fp = (p & (y == 0)).sum(); fn = ((~p) & (y == 1)).sum(); f = 2 * tp / max(1, 2 * tp + fp + fn)
        if f > best[0]: best = (f, t)
    return best[1]
res = {}; allrows = {}; names = {'lexical': 'Lexical n-gram matching', 'tfidf': 'TF-IDF cosine', 'lsa': 'LSA only (no synonym lexicon)', 'semantic': 'Proposed semantic engine'}
for m in names:
    rows, qt = run(m); allrows[m] = rows
    val = [r for r in rows if r['i'] % 2 == 0]; test = [r for r in rows if r['i'] % 2 == 1]; thr = best_thr(val)
    y = np.array([r['label'] for r in test]); s = np.array([r['score'] for r in test]); p = s >= thr
    tp = int((p & (y == 1)).sum()); fp = int((p & (y == 0)).sum()); fn = int(((~p) & (y == 1)).sum()); tn = int(((~p) & (y == 0)).sum())
    pr = tp / max(1, tp + fp); rc = tp / max(1, tp + fn)
    res[m] = dict(name=names[m], threshold=float(thr), accuracy=(tp + tn) / len(y), precision=pr, recall=rc, f1=2 * pr * rc / max(1e-9, pr + rc), auc=float(roc_auc_score(y, s)),
        tp=tp, fp=fp, fn=fn, tn=tn, n_test=len(y), n_pos=int(y.sum()), n_neg=int((1 - y).sum()), query_ms=qt * 1000,
        cat_recall={CATS[c]: float(np.mean([x >= thr for x in [r['score'] for r in test if r['cat'] == c]])) for c in range(4)},
        top1=float(np.mean([r['hit'] for r in rows if r['label'] == 1])), mean_pos=float(np.mean([r['score'] for r in rows if r['label']])), mean_neg=float(np.mean([r['score'] for r in rows if not r['label']])))
    print(m, {k: round(v, 3) for k, v in res[m].items() if isinstance(v, float)})
json.dump(res, open('data/eval_results.json', 'w'), indent=1)
O_ = 'data/'; plt.figure(figsize=(6, 4.4))
for m in names:
    y = [r['label'] for r in allrows[m]]; s = [r['score'] for r in allrows[m]]; f, t, _ = roc_curve(y, s); plt.plot(f, t, label=f"{names[m]} (AUC {roc_auc_score(y, s):.2f})")
plt.plot([0, 1], [0, 1], 'k--', lw=1); plt.legend(fontsize=7); plt.xlabel('False positive rate'); plt.ylabel('True positive rate'); plt.title('ROC curves (all 127 labelled passages)'); plt.tight_layout(); plt.savefig(O_ + 'roc.png', dpi=130); plt.close()
fig, ax = plt.subplots(figsize=(8, 4)); w = .2
for k, m in enumerate(names): ax.bar(np.arange(4) + k * w, [res[m]['cat_recall'][c] * 100 for c in CATS], w, label=names[m])
ax.set_xticks(np.arange(4) + 1.5 * w); ax.set_xticklabels(CATS, fontsize=8); ax.set_ylabel('Detection rate (%)'); ax.set_ylim(0, 110); ax.legend(fontsize=7, loc='lower left'); ax.set_title('Detection rate by type of plagiarism (test split)'); plt.tight_layout(); plt.savefig(O_ + 'bytype.png', dpi=130); plt.close()
if sns is None: print('seaborn not installed: skipped scores.png'); sys.exit(0)
import pandas as pd
df = pd.DataFrame([dict(method=names[m], type=(CATS[r['cat']] if r['cat'] >= 0 else 'Original'), score=r['score']) for m in names for r in allrows[m]])
plt.figure(figsize=(9, 4)); sns.boxplot(data=df[df.method.isin([names['lexical'], names['semantic']])], x='type', y='score', hue='method', order=CATS + ['Original']); plt.legend(fontsize=7); plt.xticks(fontsize=8); plt.title('Similarity scores by type of passage'); plt.tight_layout(); plt.savefig(O_ + 'scores.png', dpi=130); plt.close()
