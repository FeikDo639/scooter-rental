import pytest

from app.core.errors import AppError
from app.models.scooter import Scooter, ScooterStatus as S
from app.services.scooter_state import ALLOWED_TRANSITIONS, can_transition, transition


class FakeSession:
    def __init__(self):
        self.added = []

    def add(self, obj):
        self.added.append(obj)


def test_every_status_has_transition_rules():
    assert set(ALLOWED_TRANSITIONS) == set(S)


@pytest.mark.parametrize(
    ("src", "dst", "ok"),
    [
        (S.AVAILABLE, S.RESERVED, True),
        (S.RESERVED, S.IN_RIDE, True),
        (S.RESERVED, S.AVAILABLE, True),
        (S.IN_RIDE, S.AVAILABLE, True),
        (S.RESERVED, S.MAINTENANCE, False),
        (S.IN_RIDE, S.RESERVED, False),
        (S.MAINTENANCE, S.RESERVED, False),
        (S.OFFLINE, S.IN_RIDE, False),
        (S.AVAILABLE, S.AVAILABLE, False),
    ],
)
def test_can_transition(src, dst, ok):
    assert can_transition(src, dst) is ok


def test_transition_changes_status_and_writes_audit_log():
    db = FakeSession()
    sc = Scooter(serial_number="SC-1", model="m", status=S.AVAILABLE.value, battery_level=50, lat=0, lng=0)
    transition(db, sc, S.RESERVED, reason="reserved")
    assert sc.status == "RESERVED"
    assert len(db.added) == 1
    assert (db.added[0].from_status, db.added[0].to_status, db.added[0].reason) == ("AVAILABLE", "RESERVED", "reserved")


def test_illegal_transition_raises_409_and_keeps_status():
    db = FakeSession()
    sc = Scooter(serial_number="SC-1", model="m", status=S.IN_RIDE.value, battery_level=50, lat=0, lng=0)
    with pytest.raises(AppError) as exc:
        transition(db, sc, S.RESERVED, reason="x")
    assert exc.value.status_code == 409
    assert sc.status == "IN_RIDE"
    assert db.added == []
