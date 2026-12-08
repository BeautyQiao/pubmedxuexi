"""Deterministic round-robin selection across enabled journals."""

from __future__ import annotations

from collections import deque
from typing import Mapping, Sequence

from .models import Article, Journal


def select_round_robin(
    journals: Sequence[Journal],
    candidates: Mapping[str, Mapping[str, Article]],
    sent_pmids: set[str],
    limit: int,
) -> list[Article]:
    """Take at most one article per journal per cycle.

    Journals are visited by ``(priority, name)``; lower priority wins.  If
    there are fewer journals than the requested limit, a journal can contribute
    its next-newest article on the next cycle.  PMIDs in ``sent_pmids`` are
    skipped, as are duplicates across journals.
    """

    ordered = sorted(journals, key=lambda j: (j.priority, j.name.casefold()))
    queues: dict[str, deque[Article]] = {}
    for journal in ordered:
        articles = list(candidates.get(journal.name, {}).values())
        articles.sort(key=lambda article: article.sort_key(), reverse=True)
        queues[journal.name] = deque(articles)

    selected: list[Article] = []
    seen: set[str] = set(sent_pmids)
    while len(selected) < limit:
        progressed = False
        for journal in ordered:
            queue = queues[journal.name]
            while queue:
                article = queue.popleft()
                if article.pmid in seen:
                    continue
                selected.append(article)
                seen.add(article.pmid)
                progressed = True
                break
            if len(selected) >= limit:
                break
        if not progressed:
            break
    return selected
