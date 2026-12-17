from __future__ import annotations


class ConnectBlocked(Exception):
    """A connection or session was rejected. The category is safe to show to users."""

    def __init__(self, category: str):
        super().__init__(category)
        self.category = category
