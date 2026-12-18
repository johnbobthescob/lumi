"""Geometry and validation need neither a QApplication nor a real display."""

import pytest
from PySide6.QtCore import QPointF, QRect, QRectF

from windfall.ink import label_rect, prepare

SCREEN = QRect(0, 0, 800, 600)


@pytest.mark.parametrize("dpr", [1.0, 1.5, 2.0])
@pytest.mark.parametrize("origin", [(0, 0), (-1920, 120)])
def test_physical_to_local(dpr, origin):
    x, y = origin
    screen = QRect(x, y, 800, 600)
    start = dict(x=x + 300, y=y + 180)
    ring, arrow, box, label = prepare(
        [
            dict(kind="ring", **start, r=30),
            dict(kind="arrow", **start, x2=x + 90, y2=y + 120),
            dict(kind="box", **start, w=90, h=60),
            dict(kind="label", **start, text="  Pick\nthis "),
        ],
        screen,
        dpr,
    )
    expected = QPointF(300 / dpr, 180 / dpr)
    assert ring.bounds.center() == arrow.bounds.topLeft() == box.bounds.topLeft() == expected
    assert ring.bounds.width() == 60 / dpr
    assert arrow.bounds.bottomRight() == QPointF(90 / dpr, 120 / dpr)
    assert box.bounds == QRectF(expected.x(), expected.y(), 90 / dpr, 60 / dpr)
    assert label.bounds.topLeft() == expected
    assert label.label == "Pick this"


def test_clamp_and_limit():
    ring, arrow, box = prepare(
        [
            dict(kind="ring", x=-45, y=800, r=2000),
            dict(kind="arrow", x=999, y=-44, x2=-1, y2=1000),
            dict(kind="box", x=-20, y=120, w=80, h=700),
        ],
        SCREEN,
        1,
    )
    assert QRectF(SCREEN).contains(ring.bounds)
    assert arrow.bounds == QRectF(QPointF(796, 4), QPointF(4, 596))
    assert box.bounds == QRectF(4, 120, 56, 476)
    assert len(prepare([dict(kind="ring", x=80, y=80)] * 20, SCREEN, 1)) == 8


def test_pill_placement():
    anchor = QRectF(310, 200, 120, 60)
    pill = label_rect(anchor, 90, SCREEN)
    assert pill.center().x() == anchor.center().x()
    assert pill.bottom() < anchor.top()
    assert label_rect(anchor, 90, SCREEN, below=True).top() > anchor.bottom()
    assert label_rect(QRectF(0, 0, 5, 5), 90, SCREEN).top() > 5
    for x in (0, 800):
        for y in (0, 600):
            assert QRectF(SCREEN).contains(label_rect(QRectF(x, y, 0, 0), 2000, SCREEN))


@pytest.mark.parametrize(
    "item",
    [
        None,
        {},
        {"kind": "star"},
        {"kind": []},
        dict(kind="ring", r=-1),
        dict(kind="ring", r=float("nan")),
        dict(kind="ring", x=True),
        dict(kind="ring", y="42"),
        dict(kind="ring", label=4),
        dict(kind="arrow", x2=5),
        dict(kind="arrow", x2=10, y2=20),
        dict(kind="arrow", x2=float("inf"), y2=2),
        dict(kind="box", w=10, h=0),
        dict(kind="box", w=-2, h=1),
        dict(kind="label", text="  "),
        dict(kind="label", text=None),
    ],
)
def test_invalid(item):
    if isinstance(item, dict):
        item = {"x": 10, "y": 20, **item}
    assert prepare([item], SCREEN, 1) == []
