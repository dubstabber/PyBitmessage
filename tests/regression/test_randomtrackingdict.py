"""
Regression tests for :class:`randomtrackingdict.RandomTrackingDict`.

This structure backs object download scheduling: it hands out random subsets of
outstanding object hashes to request from peers and tracks which are "pending"
(already requested, awaiting delivery). It imports and works on Python 3.14, so
these are green-now guards for behavior the download scheduler relies on.
"""
import randomtrackingdict as rtd


def _filled(n):
    d = rtd.RandomTrackingDict()
    for i in range(n):
        d[bytes([i])] = b"value"
    return d


def test_len_and_membership():
    d = _filled(5)
    assert len(d) == 5
    assert bytes([0]) in d
    assert bytes([99]) not in d


def test_setitem_getitem_delitem():
    d = rtd.RandomTrackingDict()
    d[b"key"] = b"payload"
    assert d[b"key"] == b"payload"
    del d[b"key"]
    assert len(d) == 0
    assert b"key" not in d


def test_random_keys_returns_subset_of_requested_size():
    d = _filled(5)
    keys = d.randomKeys(3)
    assert len(keys) == 3
    for k in keys:
        assert k in d  # keys stay present (they become pending, not removed)


def test_random_keys_capped_by_available():
    d = _filled(2)
    keys = d.randomKeys(10)
    assert len(keys) <= 2


def test_random_keys_marks_pending():
    """Handed-out keys are tracked as pending so they aren't re-requested."""
    d = _filled(5)
    assert d.pendingLen == 0
    d.randomKeys(3)
    assert d.pendingLen == 3


def test_random_keys_on_empty_raises_keyerror():
    """
    Real contract: an empty (or fully-pending) dict raises ``KeyError`` rather
    than returning an empty list. The download scheduler relies on this to
    signal "nothing to request right now"; a port must preserve it.
    """
    import pytest

    d = rtd.RandomTrackingDict()
    with pytest.raises(KeyError):
        d.randomKeys(5)
