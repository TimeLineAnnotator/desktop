from PySide6.QtWidgets import QGraphicsItem

from tests.ui.timelines.interact import (
    click_timeline_ui_element_body,
    click_timeline_ui_item,
    get_item_center,
)


def get_hierarchy_item_center(element, item: QGraphicsItem | None = None):
    """View coordinates of the center of `item` (the body by default)."""
    return get_item_center(element.timeline_ui.view, item or element.body)


def click_hierarchy_ui(element, item=None, button="left", modifier=None, double=False):
    """Clicks `item` (the body by default) of a hierarchy ui."""
    if item is None:
        click_timeline_ui_element_body(element, button, modifier, double)
    else:
        click_timeline_ui_item(element, item, button, modifier, double)
