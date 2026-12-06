"""MiniLM library snapshot and feed-text vectors for the opt-in Today ranker."""
from __future__ import annotations

from collections import OrderedDict
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
import json
import logging
from threading import Lock
from typing import Any

import numpy as np

from zotero_summarizer.storage.corpus_read import _corpus_fingerprint
from zotero_summarizer.storage.corpus_types import _paper_identity

LOGGER = logging.getLogger(__name__)
MODEL = "sentence-transformers/all-MiniLM-L6-v2"
_DIM = 384
_BATCH = 64
_FEED_LIMIT = 8192


def _identity(title: str, doi: str | None) -> tuple[str, str]:
    # The frozen H12b input also recognizes the legacy HTTP dx.doi.org alias.
    return _paper_identity(title, (doi or "").strip().lower().removeprefix("http://dx.doi.org/"))


@dataclass(frozen=True)
class TodayLibrary:
    dates: np.ndarray
    titles: np.ndarray
    dois: np.ndarray
    matrix: np.ndarray

    def knn5(self, day: str, candidates: list[dict[str, Any]], vectors: dict[int, np.ndarray]) -> np.ndarray:
        """Mean of up to five eligible cosines; NaN when no neighbors exist."""
        stop = int(self.dates.searchsorted(day))  # strictly before the scoring day
        scores = np.full(len(candidates), np.nan)
        slots = [i for i in range(len(candidates)) if i in vectors]
        if not stop or not slots:
            return scores
        for start in range(0, len(slots), _BATCH):
            batch = slots[start:start + _BATCH]
            sims = np.stack([vectors[i] for i in batch]) @ self.matrix[:stop].T
            for i, row in zip(batch, sims):
                doi, title = _identity(candidates[i].get("title", ""), candidates[i].get("doi"))
                keep = row < 0.97
                if doi:
                    keep &= self.dois[:stop] != doi
                if title:
                    keep &= self.titles[:stop] != title
                eligible = row[keep]
                if eligible.size:
                    k = min(5, eligible.size)
                    scores[i] = np.partition(eligible, eligible.size - k)[-k:].mean()
        return scores


_LIBRARY_LOCK = Lock()
# One shared library per process. The file fingerprint avoids re-reading vectors
# on warm calls; a write to an unrelated table does not invalidate the content hash.
_library_cache: tuple[tuple, str, TodayLibrary] | None = None


def _normalize(vector: Any) -> np.ndarray | None:
    value = np.asarray(vector, dtype=np.float32)
    if value.shape != (_DIM,):
        return None
    norm = float(np.linalg.norm(value))
    return value / norm if np.isfinite(norm) and norm > 0 else None


def _is_minilm(encoder_id: str | None) -> bool:
    if not encoder_id:
        return False
    try:
        encoder = json.loads(encoder_id)
    except ValueError:
        LOGGER.warning("Ignoring invalid encoder identity in the Today library cache")
        return False
    return (isinstance(encoder, list) and len(encoder) == 3 and encoder[0] == "sentence-transformers"
            and encoder[2] == MODEL)


class CorpusTodayMixin:
    def today_library(self) -> TodayLibrary:
        """Snapshot of dated MiniLM corpus rows, with normalized vectors."""
        global _library_cache
        path = str(self.db_path)
        with _LIBRARY_LOCK:
            fingerprint = (path, *_corpus_fingerprint(path))
            cached = _library_cache
            if cached is not None and cached[0] == fingerprint:
                return cached[2]
            with closing(self._conn()) as conn:
                rows = conn.execute(
                    "SELECT date(created_at), title, doi, encoder_id, embedding_json "
                    "FROM corpus_embeddings WHERE date(created_at) IS NOT NULL ORDER BY date(created_at), item_id"
                ).fetchall()
            digest = sha256()
            for row in rows:
                digest.update(json.dumps(tuple(row), ensure_ascii=False).encode())
            content_hash = digest.hexdigest()
            library = cached[2] if cached is not None and cached[1] == content_hash else self._parse_library(rows)
            _library_cache = (fingerprint, content_hash, library)
            return library

    def _parse_library(self, rows) -> TodayLibrary:
        dates, titles, dois, vectors = [], [], [], []
        for day, title, doi, encoder_id, raw in rows:
            if not _is_minilm(encoder_id):
                continue
            try:
                vector = _normalize(self._parse_embedding(raw))
            except (TypeError, ValueError, OverflowError) as exc:
                LOGGER.warning("Ignoring invalid Today library vector: %s", exc)
                continue
            if vector is not None:
                doi, title = _identity(title, doi)
                dates.append(day)
                titles.append(title)
                dois.append(doi)
                vectors.append(vector)
        matrix = np.stack(vectors) if vectors else np.empty((0, _DIM), dtype=np.float32)
        return TodayLibrary(np.asarray(dates, dtype=str), np.asarray(titles, dtype=object),
                            np.asarray(dois, dtype=object), matrix)

    def today_feed_vectors(self, candidates: list[dict[str, Any]]) -> dict[int, np.ndarray]:
        """Reuse process-cached MiniLM vectors; batch only uncached feed text on the CPU."""
        if self.model_name != MODEL:
            return {}
        texts = {}
        for i, cand in enumerate(candidates):
            title, abstract = cand.get("title", "").strip(), cand.get("abstract", "").strip()
            if title or abstract:
                texts[i] = self._build_text(title, abstract) if abstract else title
        if not texts:
            return {}
        with self._embed_lock:
            cache: OrderedDict[bytes, np.ndarray] = self._today_feeds
            keys = {i: sha256(text.encode()).digest() for i, text in texts.items()}
            hits = {key: cache[key] for key in keys.values() if key in cache}
            missing = {key: texts[i] for i, key in keys.items() if key not in hits}
            if missing:
                hits.update(self._encode_today_feed(missing))
            cache.update(hits)
            for key in hits:
                cache.move_to_end(key)
            while len(cache) > _FEED_LIMIT:
                cache.popitem(last=False)
        return {i: hits[key] for i, key in keys.items() if key in hits}

    def _encode_today_feed(self, missing: dict[bytes, str]) -> dict[bytes, np.ndarray]:
        # Never fetch encoder weights from a Today request. Do not lose earlier
        # cache hits if local inference is unavailable.
        try:
            model = self._load_model(local_files_only=True)
            vectors = model.encode(list(missing.values()), batch_size=32, normalize_embeddings=True,
                                   show_progress_bar=False)
        except (OSError, RuntimeError, ValueError) as exc:
            LOGGER.warning("Today MiniLM vectors unavailable: %s", exc)
            return {}
        return {key: unit for key, vector in zip(missing, vectors) if (unit := _normalize(vector)) is not None}
