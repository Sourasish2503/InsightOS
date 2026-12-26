"""Business context search over a few short documents (TF-IDF, no embeddings:
with this little text a vector database would add nothing)."""
from __future__ import annotations

from pathlib import Path

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import linear_kernel

CONTEXT_DIR = Path(__file__).with_name("context")


class ContextStore:
    def __init__(self, folder: Path = CONTEXT_DIR):
        self.docs = {p.stem: p.read_text(encoding="utf-8") for p in sorted(folder.glob("*.md"))}
        self.names = list(self.docs)
        self.vectorizer = TfidfVectorizer(stop_words="english")
        self.matrix = self.vectorizer.fit_transform(self.docs.values())

    def search(self, query: str, k: int = 2) -> str:
        scores = linear_kernel(self.vectorizer.transform([query]), self.matrix)[0]
        best = [i for i in scores.argsort()[::-1][:k] if scores[i] > 0]
        if not best:
            return "no matching document"
        return "\n\n".join(self.docs[self.names[i]] for i in best)
