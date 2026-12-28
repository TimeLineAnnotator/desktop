from typing import Literal

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QGraphicsItem, QGraphicsView

from tilia.requests import Get, Post, get, post
from tilia.ui.coords import time_x_converter
from tilia.ui.timelines.base.element import TimelineUIElement

Button = Literal["left", "right"]
Modifier = Literal["alt", "ctrl", "shift"]

BUTTONS: dict[Button, Qt.MouseButton] = {
    "left": Qt.MouseButton.LeftButton,
    "right": Qt.MouseButton.RightButton,
}
MODIFIERS: dict[Modifier, Qt.KeyboardModifier] = {
    "alt": Qt.KeyboardModifier.AltModifier,
    "ctrl": Qt.KeyboardModifier.ControlModifier,
    "shift": Qt.KeyboardModifier.ShiftModifier,
}


def _to_qt_modifiers(
    modifier: Modifier | list[Modifier] | None,
) -> Qt.KeyboardModifier:
    names = modifier if isinstance(modifier, list) else [modifier]
    result = Qt.KeyboardModifier.NoModifier
    for name in names:
        if name is not None:
            result |= MODIFIERS[name]
    return result


def _to_view_point(x: float, y: float) -> QPoint:
    point = QPoint(int(x), int(y))
    # QTest takes a null point as "no position given" and uses the center.
    assert not point.isNull(), "QTest can't click at (0, 0)"
    return point


def press_timeline_view(
    view: QGraphicsView,
    x: float,
    y: float,
    button: Button = "left",
    modifier: Modifier | list[Modifier] | None = None,
):
    """
    Presses a mouse button on the view. This and the helpers below send mouse
    events to the view, so that TimelineView's own handlers run and find the
    item under the mouse. (QTest also sets the modifiers that Qt reports as
    held, which TimelineView reads; QApplication.sendEvent doesn't.)
    """
    QTest.mousePress(
        view.viewport(),
        BUTTONS[button],
        _to_qt_modifiers(modifier),
        _to_view_point(x, y),
    )


def release_timeline_view(
    view: QGraphicsView, x: float, y: float, button: Button = "left"
):
    QTest.mouseRelease(
        view.viewport(),
        BUTTONS[button],
        Qt.KeyboardModifier.NoModifier,
        _to_view_point(x, y),
    )


def hover_timeline_view(
    view: QGraphicsView,
    x: float,
    y: float = 0,
    buttons: Qt.MouseButton = Qt.MouseButton.NoButton,
):
    """Moves the mouse over the view, holding `buttons`."""
    # Not QTest.mouseMove: it delivers the move later, from the event loop.
    pos = QPointF(x, y)
    event = QMouseEvent(
        QEvent.Type.MouseMove,
        pos,
        view.viewport().mapToGlobal(pos),
        Qt.MouseButton.NoButton,
        buttons,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(view.viewport(), event)


def leave_timeline_view(view: QGraphicsView):
    QApplication.sendEvent(view, QEvent(QEvent.Type.Leave))


def click_timeline_ui_view(
    view: QGraphicsView,
    button: Button,
    x: float,
    y: float,
    modifier: Modifier | list[Modifier] | None = None,
    double: bool = False,
):
    """
    Clicks whatever is at `x`, `y`. The left button isn't released, so that
    drag_mouse_in_timeline_view can follow; the release_mouse_buttons fixture
    releases it after the test.
    """
    press_timeline_view(view, x, y, button, modifier)
    if button == "right":
        release_timeline_view(view, x, y, button)
    if double:
        release_timeline_view(view, x, y, button)
        QTest.mouseDClick(
            view.viewport(),
            BUTTONS[button],
            _to_qt_modifiers(modifier),
            _to_view_point(x, y),
        )


def click_timeline_ui(
    timeline_ui, time, y=None, button="left", modifier=None, double=False
):
    x = time_x_converter.get_x_by_time(time)
    y = y or timeline_ui.get_data("height") / 2
    click_timeline_ui_view(timeline_ui.view, button, x, y, modifier, double)


def get_item_center(view: QGraphicsView, item: QGraphicsItem) -> tuple[int, int]:
    """The center of `item`, in view coordinates."""
    center = view.mapFromScene(item.sceneBoundingRect()).boundingRect().center()
    return center.x(), center.y()


def _get_click_point(
    view: QGraphicsView, item: QGraphicsItem, targets: list[QGraphicsItem]
) -> tuple[int, int]:
    """
    The point of `item` closest to its center where a click hits one of
    `targets`, instead of something drawn over them.
    """
    rect = view.mapFromScene(item.sceneBoundingRect()).boundingRect()
    center = rect.center()
    if view.itemAt(center) in targets:
        return center.x(), center.y()

    points = [
        QPoint(x, y)
        for x in range(rect.left(), rect.right() + 1)
        for y in range(rect.top(), rect.bottom() + 1)
    ]
    points.sort(key=lambda p: (p - center).manhattanLength())
    for point in points:
        if view.itemAt(point) in targets:
            return point.x(), point.y()

    raise AssertionError(f"{item} is hidden or covered: a user can't click it")


def click_timeline_ui_item(
    element: TimelineUIElement,
    item: QGraphicsItem,
    button: Button = "left",
    modifier: Modifier | list[Modifier] | None = None,
    double: bool = False,
):
    """Clicks `item`, one of the items that draw `element` (e.g. a handle)."""
    view = element.timeline_ui.view
    x, y = _get_click_point(view, item, [item])
    click_timeline_ui_view(view, button, x, y, modifier, double)


def click_timeline_ui_element_body(
    element: TimelineUIElement,
    button: Button = "left",
    modifier: Modifier | list[Modifier] | None = None,
    double: bool = False,
):
    """
    Clicks the body of `element`. If the body is covered everywhere, as a PDF
    marker's is by its label, clicks what covers it, provided that it selects
    the element too.
    """
    view = element.timeline_ui.view
    try:
        x, y = _get_click_point(view, element.body, [element.body])
    except AssertionError:
        x, y = _get_click_point(view, element.body, element.selection_triggers())
    click_timeline_ui_view(view, button, x, y, modifier, double)


def drag_mouse_in_timeline_view(x, y, release=True):
    # assumes timeline view has already been clicked
    post(Post.TIMELINE_VIEW_LEFT_BUTTON_DRAG, int(x), int(y))
    if release:
        post(Post.TIMELINE_VIEW_LEFT_BUTTON_RELEASE)


def get_focused_widget():
    get(Get.MAIN_WINDOW).show()
    QApplication.processEvents()
    return QApplication.focusWidget()


def press_key(key: str, modifier: Qt.KeyboardModifier | None = None):
    if len(key) > 1:
        try:
            key = getattr(Qt.Key, f"Key_{key}")
        except AttributeError as e:
            raise ValueError(f"Unknown key: {key}") from e

    QTest.keyClick(
        get_focused_widget(), key, modifier=modifier or Qt.KeyboardModifier.NoModifier
    )


def type_string(text: str):
    QTest.keyClicks(get_focused_widget(), text)
