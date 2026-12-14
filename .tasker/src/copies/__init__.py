"""Share workflow defaults and semantic outcomes across preparation and storage."""

DEFAULT = {
    'schema': 1, 'approval_threshold_bytes': 50_000_000_000,
    'chunk_max_tokens': 200_000, 'encoding': 'o200k_base', 'source_seconds': 600,
    'before_task_seconds': 600, 'worker_memory_bytes': 6 * 1024**3,
    'retry_transient': 1, 'modes': {'before-task': True, 'watch': False, 'schedule': False},
    'watch_interval_seconds': 60, 'schedule_time': '08:00', 'timezone': 'America/Chicago',
    'inclusion': {'notes': True, 'footnotes': True, 'comments': 'appendix',
                  'hidden': 'exclude-listed', 'tracked_changes': 'review'},
    'history': 'preserve-no-automatic-delete', 'ocr_language': 'en',
}
ACTIVITY_PATHS = ('originals', 'ai', 'ai/catalogs', 'ai/sources', '.runtime',
                  '.runtime/staging', '.runtime/logs', '.runtime/approvals')


class NonReady(Exception):
    """Require an operator action or another successful preparation."""


class Deferred(NonReady):
    """Preserve work after a bounded wait or resource deadline."""


class Busy(Deferred):
    """Preserve a lock owned by another invocation."""
