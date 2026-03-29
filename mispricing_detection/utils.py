from __future__ import annotations

try:
    from ..trading.utils import send_email
except ImportError:
    from trading.utils import send_email

__all__ = ["send_email"]
