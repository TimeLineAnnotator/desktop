from PySide6.QtWidgets import QGraphicsItem

from tests.ui.timelines.interact import click_timeline_ui_view


def get_hierarchy_item_center(element, item: QGraphicsItem | None = None):
    """View coordinates of the center of `item` (the body by default)."""
    item = item or element.body
    center = element.timeline_ui.view.mapFromScene(item.sceneBoundingRect().center())
    return center.x(), center.y()


def click_hierarchy_ui(element, item=None, button="left", modifier=None, double=False):
    """Clicks the center of `item` (the body by default) of a hierarchy ui."""
    item = item or element.body
    x, y = get_hierarchy_item_center(element, item)
    click_timeline_ui_view(
        element.timeline_ui.view, button, x, y, item, modifier, double
    )
