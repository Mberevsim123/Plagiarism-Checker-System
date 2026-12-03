"""Semantic similarity engine: preprocessing, three scoring methods (lexical, TF-IDF, semantic) and sentence-level analysis."""
import re, numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.decomposition import TruncatedSVD
STOP = set("a an the of to in on at for from by with and or but not is are was were be been being this that these those it its as into than then so such can could may might will would should must has have had do does did their there they them he she his her we our you your i also more most very which who whom whose what when where while about over under between during after before".split())
SYN = """car vehicle automobile|big large huge enormous|small little tiny minor|buy purchase acquire|use utilise employ|show display demonstrate illustrate|help assist aid support|start begin commence|end finish conclude terminate|get obtain receive acquire|make create produce generate build|increase raise rise grow expand growth|decrease reduce lower lessen decline fewer|important essential vital crucial necessary significant required|fast quick rapid swift prompt quickly rapidly|problem issue difficulty challenge|idea thought concept notion|study research investigate examine analyse|good great excellent superior quality better|bad poor harmful|people individuals persons humans person human users citizens|child kid youngster|money funds finance financial capital cash currency|job work employment occupation labour|school college university academy education schooling teaching|student pupil learner scholar|teacher lecturer instructor tutor|child children|city town metropolitan urban|country nation state|often frequently regularly usually typically generally commonly|many numerous several multiple various|few limited|change alter modify transform|keep retain maintain preserve hold|give provide supply offer deliver|need require demand|want desire wish|think believe consider|say state declare mention|ask request enquire|answer reply respond|find discover locate detect identify|cause trigger lead produce result|effect impact influence consequence|danger risk hazard threat|illness disease sickness ailment infection disorder|health wellbeing wellness|exercise activity workout physical|stress tension strain pressure|anxiety worry fear|heat warmth warm|air atmosphere|earth planet world globe|climate weather|gas emission|fuel petrol coal oil|farm agriculture cultivation|farmer grower cultivator|crop harvest produce yield plantings|soil land ground|water liquid|computer machine device system|program software application app|data information records details facts|network grid web internet online|store keep save storage|password passcode secret|strong robust powerful|protect secure guard defend|attack breach|copy duplicate reproduce replicate plagiarism cheating|idea words work material|honesty integrity|rule regulation policy law|punish penalty punishment sanction|company firm business enterprise organisation corporation|plan blueprint roadmap strategy scheme|goal objective aim target|investor financier lender bank|profit gain benefit advantage|cost expense price charge|sell trade market commerce|road highway street route|traffic congestion jam|public mass communal|train teach educate instruct|learn discover understand|remember recall memory recollection|sleep rest slumber|body physical bodily|brain mind mental psychological|heart cardiac|doctor physician|medicine drug treatment immunisation vaccine vaccination inoculation|germ microbe bacteria pathogen virus|kill destroy eliminate wipe eradicate remove|history past|independence freedom liberty|rule control govern governance|colonial imperial|group community tribe ethnic|energy power electricity current|solar sun sunlight sunshine|clean pure safe|dirty polluted contaminated pollution contamination|house housing home accommodation|build construct erect|connect link join relate|share exchange distribute|speak talk say speech language tongue|word term phrase|test check verify verification|error bug mistake fault defect flaw|release launch deliver publish|user customer client consumer|cloud remote online|pay settle charge|rent lease hire|resource asset facility|tool instrument|algorithm method technique procedure approach|pattern regularity trend|predict forecast anticipate prediction|accurate precise correct exact|data example sample case|learn study|network connect|cheap inexpensive affordable|expensive costly|clearly obviously|always never|daily everyday|night evening|hour time|billion huge|work operate function run operation|clean clear|remove delete|require demand""".split("|")
def stem(w):
    for suf in ("ations","ation","ments","ment","ities","ity","ness","ingly","ings","ing","ies","ied","ers","er","ed","es","ly","s"):
        if w.endswith(suf) and len(w) - len(suf) >= 4: return w[:-len(suf)] + ("y" if suf in ("ies", "ied") else "")
    return w
CANON = {}
for g in SYN:
    ws = [stem(w) for w in g.split()]
    for w in ws: CANON.setdefault(w, ws[0])
def tokens(text, canon=False):
    t = [stem(w) for w in re.findall(r"[a-z']+", text.lower().replace("'s", "")) if w not in STOP and len(w) > 2]
    return [CANON.get(w, w) for w in t] if canon else t
def sentences(text):
    return [s.strip() for s in re.split(r'(?<=[.!?])\s+|\n+', text) if len(s.split()) >= 4]
def _cos(A, B):
    return A @ B.T
_SBERT = {}
def _load_sbert(name='all-MiniLM-L6-v2'):
    """Load Sentence-BERT once per process (None when sentence-transformers is not installed)."""
    if name not in _SBERT:
        try:
            from sentence_transformers import SentenceTransformer; _SBERT[name] = SentenceTransformer(name)
        except Exception: _SBERT[name] = None
    return _SBERT[name]
class Engine:
    """method: 'lexical' | 'tfidf' | 'semantic'. Semantic = synonym-normalised TF-IDF + LSA (or Sentence-BERT when installed)."""
    def __init__(self, method='semantic', background=()):
        self.canon = method != 'lsa'; self.method = 'semantic' if method in ('semantic', 'lsa') else method; self.background = list(background); self.sbert = None
        if method == 'semantic': self.sbert = _load_sbert()
    def fit(self, repo_sents):
        corpus = list(repo_sents) + self.background
        if self.method == 'lexical': return self
        if self.method == 'tfidf':
            self.vec = TfidfVectorizer(analyzer=lambda s: tokens(s)).fit(corpus); return self
        if self.sbert is not None: return self
        self.vec = TfidfVectorizer(analyzer=lambda s: tokens(s, self.canon), sublinear_tf=True).fit(corpus)
        X = self.vec.transform(corpus); k = max(2, min(120, X.shape[1] - 1, X.shape[0] - 1))
        self.svd = TruncatedSVD(k, random_state=42).fit(X); return self
    def embed(self, sents):
        if self.method == 'lexical': return [set(zip(*[tokens(s, False)[i:] for i in range(3)])) for s in sents]
        if self.method == 'tfidf': return self.vec.transform(sents)
        if self.sbert is not None: return self.sbert.encode(list(sents), normalize_embeddings=True)
        X = self.vec.transform(sents); Z = self.svd.transform(X); Z /= np.maximum(np.linalg.norm(Z, axis=1, keepdims=True), 1e-9)
        return np.hstack([X.toarray() * 0.7071, Z * 0.7071])   # blend of synonym-normalised TF-IDF and LSA concepts
    def sim_matrix(self, Q, R):
        if self.method == 'lexical':
            return np.array([[len(q & r) / max(1, len(q)) for r in R] for q in Q])
        if self.method == 'tfidf': return (Q @ R.T).toarray()
        Q, R = np.asarray(Q), np.asarray(R); return Q @ R.T
    @property
    def version(self):
        return 'sbert-minilm' if self.sbert is not None else ('lsa+syn' if self.method == 'semantic' else self.method)
def best_matches(engine, query_sents, matrix):
    """Dense semantic engine only. matrix: (n, d) stacked unit vectors. Returns (best_index, best_score) arrays,
    or index -1 / score 0 when the matrix is empty. Scores are clipped to [0, 1]."""
    n = len(query_sents)
    if n == 0 or matrix is None or len(matrix) == 0: return np.full(n, -1), np.zeros(n)
    S = np.asarray(engine.embed(query_sents)) @ np.asarray(matrix).T
    j = S.argmax(axis=1); return j, np.clip(S[np.arange(n), j], 0.0, 1.0)
def analyse(engine, text, repo):
    """repo: list of (doc_id, title, sentence, embedding). Returns per-sentence best match and overall score."""
    qs = sentences(text); out = []
    if not qs or not repo: return 0.0, out
    S = engine.sim_matrix(engine.embed(qs), engine_stack(engine, [r[3] for r in repo]))
    for i, q in enumerate(qs):
        j = int(S[i].argmax()); out.append(dict(sentence=q, score=float(S[i, j]), doc_id=repo[j][0], title=repo[j][1], source=repo[j][2]))
    return float(np.mean([o['score'] for o in out])), out
def engine_stack(engine, embs):
    if engine.method == 'lexical': return embs
    if engine.method == 'tfidf':
        from scipy.sparse import vstack; return vstack(embs)
    return np.vstack(embs)
