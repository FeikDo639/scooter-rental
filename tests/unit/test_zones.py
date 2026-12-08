import pytest
from pydantic import ValidationError

from app.schemas.geo_zone import GeoZoneCreate
from app.services.zones import compute_bbox, point_in_polygon

SQUARE = [[0.0, 0.0], [0.0, 10.0], [10.0, 10.0], [10.0, 0.0], [0.0, 0.0]]
CONCAVE = [
    [0.0, 0.0],
    [0.0, 10.0],
    [10.0, 10.0],
    [10.0, 6.0],
    [4.0, 6.0],
    [4.0, 4.0],
    [10.0, 4.0],
    [10.0, 0.0],
    [0.0, 0.0],
]


def test_point_inside_and_outside_square():
    assert point_in_polygon(5.0, 5.0, SQUARE) is True
    assert point_in_polygon(15.0, 5.0, SQUARE) is False
    assert point_in_polygon(-1.0, 5.0, SQUARE) is False
    assert point_in_polygon(5.0, 5.0, [[0.0, 0.0], [1.0, 1.0]]) is False


def test_point_on_edge_and_vertex():
    assert point_in_polygon(0.0, 5.0, SQUARE) is True
    assert point_in_polygon(0.0, 0.0, SQUARE) is True
    assert point_in_polygon(10.0, 10.0, SQUARE) is True


def test_concave_polygon():
    assert point_in_polygon(2.0, 5.0, CONCAVE) is True
    assert point_in_polygon(8.0, 2.0, CONCAVE) is True
    assert point_in_polygon(8.0, 5.0, CONCAVE) is False


def test_compute_bbox_and_schema_validation():
    assert compute_bbox(SQUARE) == (0.0, 10.0, 0.0, 10.0)
    with pytest.raises(ValidationError):
        GeoZoneCreate(name="Short", type="PARKING", polygon=[[0.0, 0.0], [1.0, 1.0], [0.0, 0.0]])
    with pytest.raises(ValidationError):
        GeoZoneCreate(name="BadPt", type="PARKING", polygon=[[0.0], [0.0, 1.0], [1.0, 1.0], [0.0]])
    with pytest.raises(ValidationError):
        GeoZoneCreate(name="Degenerate", type="PARKING", polygon=[[0.0, 0.0], [1.0, 1.0], [0.0, 0.0], [0.0, 0.0]])
    with pytest.raises(ValidationError):
        GeoZoneCreate(name="SlowNoLimit", type="SLOW", polygon=SQUARE)