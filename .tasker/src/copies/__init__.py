class NonReady(Exception):
    """An operator must resolve a local issue."""


class Deferred(NonReady):
    """A retry can use the preserved progress."""


class Busy(Deferred):
    """Another process owns the operation."""
