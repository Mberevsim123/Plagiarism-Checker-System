"""Small SQL pagination helper used by list pages."""
from math import ceil

from flask import request

from .db import query, scalar


class Page:
    def __init__(self, items, page, per_page, total):
        self.items, self.page, self.per_page, self.total = items, page, per_page, total
        self.pages = max(1, ceil(total / per_page))
        self.has_prev, self.has_next = page > 1, page < self.pages
        self.first = (page - 1) * per_page + 1 if total else 0
        self.last = min(total, page * per_page)

    def window(self, size=2):
        """Page numbers to render, with None marking a gap."""
        out, prev = [], 0
        for p in range(1, self.pages + 1):
            if p in (1, self.pages) or abs(p - self.page) <= size:
                if prev and p - prev > 1:
                    out.append(None)
                out.append(p)
                prev = p
        return out


def paginate(sql, args=(), per_page=20):
    """`sql` must be a SELECT without LIMIT; ORDER BY is allowed."""
    try:
        page = max(1, int(request.args.get('page', 1)))
    except ValueError:
        page = 1
    total = scalar(f'SELECT COUNT(*) FROM ({sql})', args) or 0
    pages = max(1, ceil(total / per_page))
    page = min(page, pages)
    items = query(f'{sql} LIMIT ? OFFSET ?', (*args, per_page, (page - 1) * per_page))
    return Page(items, page, per_page, total)


def like(term):
    """Escape a user search term for a LIKE ... ESCAPE '\\' clause."""
    term = (term or '').strip().replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    return f'%{term}%'
