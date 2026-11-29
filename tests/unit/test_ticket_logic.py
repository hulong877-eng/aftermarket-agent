from services.ticket.app import TRANSITIONS
from shared.idempotency import fingerprint


def test_transition_table_is_consistent():
    for src, dst in TRANSITIONS:
        assert src in {"PENDING", "WAIT_APPROVAL", "APPROVED", "EXECUTING", "REFUND_FAILED", "REFUNDED"}
        assert dst in {"WAIT_APPROVAL", "APPROVED", "REJECTED", "EXECUTING", "REFUNDED", "REFUND_FAILED", "CLOSED"}


def test_no_direct_jump_from_pending_to_refunded():
    assert ("PENDING", "REFUNDED") not in TRANSITIONS


def test_fingerprint_is_order_insensitive():
    a = fingerprint({"order_no": "A1", "type": "refund"})
    b = fingerprint({"type": "refund", "order_no": "A1"})
    assert a == b


def test_fingerprint_changes_with_value():
    assert fingerprint({"amount": 1}) != fingerprint({"amount": 2})
