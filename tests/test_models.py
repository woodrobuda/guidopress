from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from guidopress.models import UTCDateTime


def test_utc_datetime_type():  # type: ignore[no-untyped-def]
    t = UTCDateTime()
    plus2 = datetime(2026, 1, 1, 12, tzinfo=timezone(timedelta(hours=2)))
    assert t.process_bind_param(plus2, None) == datetime(2026, 1, 1, 10, tzinfo=UTC)  # type: ignore[arg-type]
    assert t.process_bind_param(None, None) is None  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        t.process_bind_param(datetime(2026, 1, 1), None)  # type: ignore[arg-type]
    assert t.process_result_value(datetime(2026, 1, 1), None).tzinfo is UTC  # type: ignore[arg-type,union-attr]
    assert t.process_result_value(plus2, None).hour == 10  # type: ignore[arg-type,union-attr]
    assert t.process_result_value(None, None) is None  # type: ignore[arg-type]
