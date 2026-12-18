"""Filtering and coordinate tests using an in-memory cached UIA tree."""

import os
from types import SimpleNamespace

from windfall import elements as el

VIEW = (-100, 50, 300, 250)
SIZE = (200, 80)


def node(name, rect=(0, 60, 20, 80), *, kind="Button", children=(), **props):
    l, t, r, b = rect
    item = SimpleNamespace(
        CachedName=name,
        CachedBoundingRectangle=SimpleNamespace(left=l, top=t, right=r, bottom=b),
        CachedControlType=getattr(el.uia, f"UIA_{kind}ControlTypeId"),
        CachedIsEnabled=True,
        CachedIsPassword=False,
        CachedIsOffscreen=False,
        CachedProcessId=-1,
        GetCachedChildren=lambda: SimpleNamespace(Length=len(children), GetElement=children.__getitem__),
        GetCachedPropertyValue=lambda prop: (42, 17),
    )
    vars(item).update(props)
    return item


def collect(*items):
    return el._collect(node("root", kind="Window", children=items), VIEW, SIZE, float("inf"))


def test_mapping_uses_screen_origin_and_each_axis():
    assert el._centre((-120, 40, -80, 60), VIEW, SIZE) == (0, 0)
    assert el._centre((298, 248, 301, 251), VIEW, SIZE) == (199, 79)
    assert el._centre((290, 60, 310, 80), VIEW, SIZE) is None
    assert el._centre((0, 60, 0, 80), VIEW, SIZE) is None
    assert el._centre((0, 80, 20, 60), VIEW, SIZE) is None


def test_filter_order_and_table():
    items = collect(
        node("later", (0, 70, 20, 90)),
        node("disabled", CachedIsEnabled=False),
        node("hidden", CachedIsOffscreen=True),
        node("outside", (310, 60, 350, 80)),
        node("label", kind="Text"),
        node("our own", CachedProcessId=os.getpid()),
        node('Add\n"note"'),
        node("left", (-10, 60, 10, 80), kind="CheckBox"),
    )
    assert el.table(items) == (
        '#1 checkbox "left" (50,8)\n#2 button "Add \\"note\\"" (55,8)\n#3 button "later" (55,12)'
    )
    assert el.table([]) == ""


def test_password_and_descendants_are_never_queried():
    def forbidden(*args):
        raise AssertionError("read protected data")

    child = node("child", kind="Edit", GetCurrentPropertyValue=forbidden)
    password = node(
        "secret", kind="Edit", children=[child], CachedIsPassword=True, GetCurrentPropertyValue=forbidden
    )
    assert collect(password) == []
    password.GetCachedChildren = forbidden
    assert collect(password) == []


def test_field_lengths_and_limit_after_sorting():
    field = node("n" * 90, kind="Edit", GetCurrentPropertyValue=lambda prop: "v" * 95)
    items = collect(*(node(str(y), (0, y, 10, y + 5)) for y in range(200, 100, -1)), field)
    assert len(items) == 80
    assert items[0] == el.Element(1, "edit", "n" * 60, "v" * 60, (0, 60, 20, 80), (55, 8), (42, 17))
    assert items[-1].id == 80 and items[-1].name == "179"


def test_cache_does_not_request_values_before_password_check():
    properties = []
    request = SimpleNamespace(AddProperty=properties.append)
    client = SimpleNamespace(CreateCacheRequest=lambda: request, RawViewCondition=object())
    assert el._request(client).TreeFilter is client.RawViewCondition
    assert el.uia.UIA_IsPasswordPropertyId in properties
    assert el.uia.UIA_ValueValuePropertyId not in properties


def test_revalidation_rejects_changes(monkeypatch):
    button = node("Add note")
    original = collect(button)[0]
    monkeypatch.setattr(el, "_eligible", lambda hwnd: True)
    monkeypatch.setattr(el, "_request", lambda client: None)
    client = SimpleNamespace(ElementFromHandleBuildCache=lambda hwnd, request: button)

    def valid():
        return el._valid(client, float("inf"), 123, original)

    button.CachedBoundingRectangle.left += 2
    assert valid()
    button.CachedBoundingRectangle.left += 8
    assert not valid()
    button.CachedBoundingRectangle.left = 0
    button.CachedName = "Delete note"
    assert not valid()
    button.CachedName = original.name
    button.GetCachedPropertyValue = lambda prop: (42, 18)
    assert not valid()


def test_open_menu_controls_are_marked_and_numbered_first():
    menu = el._collect(node("root", kind="Menu", children=(node("Copy", kind="MenuItem"),)), VIEW, SIZE,
                       float("inf"), 1, "menu")
    app = el._collect(node("root", kind="Window", children=(node("Copy"),)), VIEW, SIZE, float("inf"), len(menu) + 1)
    assert el.table(menu + app) == '#1 menuitem "Copy" (55,8) (in open menu)\n#2 button "Copy" (55,8)'
