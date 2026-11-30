"""Launch switch for Solid 5.5. Solid 5.5 runs on the K3 engine; Solid 5 moves to K2.5 and stays selectable."""
import os
from datetime import datetime, timezone

# Madrid, explicitly offset so every region launches together (CET in November).
SOLID55_AT = '2026-11-07T00:00:00+01:00'


def solid55_enabled(now=None):
    override = os.getenv('SOLID55')
    if override is not None:
        return override.strip() == '1'
    try:
        at = datetime.fromisoformat(os.getenv('SOLID55_AT', SOLID55_AT))
        if at.tzinfo is None:
            return False
        current = now if now is not None else datetime.now(timezone.utc)
        return current >= at
    except (TypeError, ValueError):
        return False
