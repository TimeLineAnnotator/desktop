from PySide6.QtCore import QEvent, QLineF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QGuiApplication,
    QMouseEvent,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsProxyWidget,
    QGraphicsScene,
    QGraphicsView,
    QSizePolicy,
)

from tilia.requests import Get, Post, get, listen, post
from tilia.settings import settings


class TimelineView(QGraphicsView):
    # The arrows are caught by keyPressEvent instead of registered as
    # shortcuts, which would take them from every widget in the window. What an
    # arrow does is up to each timeline kind: see TimelineUIs.on_arrow_press
    # and on_ctrl_arrow_press. The shortcuts sheet
    # (tilia/ui/shortcuts_sheet.py) lists these keys.
    ARROWS: dict[Qt.Key, str] = {
        Qt.Key.Key_Left: "left",
        Qt.Key.Key_Right: "right",
        Qt.Key.Key_Up: "up",
        Qt.Key.Key_Down: "down",
    }
    ARROW_POSTS: dict[str, Post] = {
        "left": Post.TIMELINE_KEY_PRESS_LEFT,
        "right": Post.TIMELINE_KEY_PRESS_RIGHT,
        "up": Post.TIMELINE_KEY_PRESS_UP,
        "down": Post.TIMELINE_KEY_PRESS_DOWN,
    }
    # With Ctrl held, whatever other modifiers are.
    CTRL_ARROW_POSTS: dict[str, Post] = {
        "up": Post.TIMELINE_KEY_PRESS_CTRL_UP,
        "down": Post.TIMELINE_KEY_PRESS_CTRL_DOWN,
    }

    HOVER_LINE_COLOR = "#78646464"  # translucent gray

    def __init__(self, scene: QGraphicsScene):
        super().__init__()
        self.setScene(scene)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft)

        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(int(scene.height()))
        self.setFixedWidth(int(get(Get.TIMELINE_WIDTH)))

        self.setFrameStyle(QFrame.Shape.NoFrame)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setBackgroundBrush(
            QBrush(QColor(settings.get("general", "timeline_background_color")))
        )
        # The hover guideline needs move events while no button is held.
        self.viewport().setMouseTracking(True)
        listen(
            self,
            Post.SETTINGS_UPDATED,
            self.on_settings_updated,
        )

        self.dragging = False
        # Where the hover guideline is drawn, in view coordinates.
        self.hover_x: int | None = None
        self.proxy = QGraphicsProxyWidget()  # will be set by TimelineUIs

    def on_settings_updated(self, updated_settings):
        if "general" in updated_settings:
            self.setBackgroundBrush(
                QBrush(QColor(settings.get("general", "timeline_background_color")))
            )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        def handle_left_click():
            self.dragging = True
            post(
                Post.TIMELINE_VIEW_LEFT_CLICK,
                self,
                event.pos().x(),
                event.pos().y(),
                self.itemAt(event.pos()),
                QGuiApplication.keyboardModifiers(),
                double=False,
            )

        def handle_right_click():
            items = [
                item
                for item in self.items(event.pos())
                if not getattr(item, "ignore_right_click", False)
            ]
            item = items[0] if items else None
            post(
                Post.TIMELINE_VIEW_RIGHT_CLICK,
                self,
                self.mapToGlobal(event.pos()).x(),
                self.mapToGlobal(event.pos()).y(),
                item,
                QGuiApplication.keyboardModifiers(),
                double=False,
            )

        if event.button() == Qt.MouseButton.LeftButton:
            handle_left_click()
        elif event.button() == Qt.MouseButton.RightButton:
            handle_right_click()

        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            post(
                Post.TIMELINE_VIEW_DOUBLE_LEFT_CLICK,
                self,
                event.pos().x(),
                event.pos().y(),
                self.itemAt(event.pos()),
                QGuiApplication.keyboardModifiers(),
                double=True,
            )

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self.dragging:
            self.dragging = False
            post(Post.TIMELINE_VIEW_LEFT_BUTTON_RELEASE)
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        # With mouse tracking on, moves arrive with no button held too:
        # those are hovers, not drags.
        if event.buttons() != Qt.MouseButton.NoButton:
            post(Post.TIMELINE_VIEW_LEFT_BUTTON_DRAG, event.pos().x(), event.pos().y())
        post(Post.TIMELINE_VIEW_HOVER, event.pos().x())

        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        post(Post.TIMELINE_VIEW_HOVER, None)
        super().leaveEvent(event)

    def set_hover_x(self, x: int | None) -> None:
        """Draws the hover guideline at `x`, or hides it if `x` is None."""
        if x == self.hover_x:
            return
        # The view repaints in full when its scene changes. The guideline is
        # drawn on top of the scene instead of being an item in it, so that
        # moving it repaints only the columns it leaves and enters.
        for column in (self.hover_x, x):
            if column is not None:
                self.viewport().update(column - 1, 0, 3, self.viewport().height())
        self.hover_x = x

    def drawForeground(self, painter: QPainter, rect: QRectF) -> None:
        super().drawForeground(painter, rect)
        if self.hover_x is None:
            return
        # Half a pixel in, so the line covers one column instead of
        # blurring over two.
        x = self.mapToScene(self.hover_x, 0).x() + 0.5
        pen = QPen(QColor(self.HOVER_LINE_COLOR))
        pen.setWidth(0)
        painter.setPen(pen)
        painter.drawLine(QLineF(x, rect.top(), x, rect.bottom()))

    def set_height(self, value):
        self.setFixedHeight(value)

    def set_is_visible(self, value):
        self.show() if value else self.hide()

    def keyPressEvent(self, event) -> None:
        ctrl = Qt.KeyboardModifier.ControlModifier in event.modifiers()
        direction = self.ARROWS.get(event.key())
        if ctrl and direction in self.CTRL_ARROW_POSTS:
            post(self.CTRL_ARROW_POSTS[direction])
        elif direction:
            post(self.ARROW_POSTS[direction])

        super().keyPressEvent(event)
