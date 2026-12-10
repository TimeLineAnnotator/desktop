from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QPen
from PySide6.QtWidgets import QGraphicsRectItem, QGraphicsScene

from tilia.requests import Post, listen
from tilia.settings import settings
from tilia.ui.timelines.labels import elide_text, get_font


class TimelineScene(QGraphicsScene):
    LABEL_Y_MARGIN = 3
    LABEL_RIGHT_MARGIN = 10
    LOOP_BOX_Z = -100

    def __init__(
        self,
        id: int,
        width: int,
        height: int,
        left_margin: int,
        text: str,
    ):
        self.id = id
        super().__init__(0, 0, width, height)

        self._setup_text_bg(left_margin)
        self._setup_text(text)
        self._setup_playback_line(left_margin)
        self._setup_loop_box(left_margin, left_margin)
        listen(
            self,
            Post.SETTINGS_UPDATED,
            self.on_settings_updated,
        )

    def _setup_text(self, text: str):
        self.full_text = ""
        self.text = self.addText("", self.text_font)
        self.text.setDefaultTextColor(QColor("black"))
        self.set_text(text)

    @property
    def text_font(self) -> QFont:
        return get_font("general", "timeline_name", self.font().family())

    def update_text_font(self) -> None:
        self.text.setFont(self.text_font)
        self._update_displayed_text()

    @property
    def _text_padding(self) -> float:
        """Horizontal space the margin keeps around the name's glyphs."""
        return (
            self.LABEL_Y_MARGIN
            + 2 * self.text.document().documentMargin()
            + self.LABEL_RIGHT_MARGIN
        )

    @property
    def text_width(self) -> float:
        """Width the left margin needs to show the whole name."""
        if not self.full_text:
            return 0
        return (
            QFontMetricsF(self.text.font()).horizontalAdvance(self.full_text)
            + self._text_padding
        )

    def set_left_margin(self, value: int) -> None:
        self.text_bg.setRect(0, 0, value, self.height())
        self._update_displayed_text()

    def _update_displayed_text(self) -> None:
        """Shows the name, elided if it is too long for the margin."""
        available = self.text_bg.rect().width() - self._text_padding
        self.text.setPlainText(elide_text(self.full_text, self.text.font(), available))
        self.text.setPos(*self.text_pos)

    def _setup_text_bg(self, width):
        pen = QPen()
        pen.setStyle(Qt.PenStyle.NoPen)
        self.text_bg = self.addRect(0, 0, width, self.height(), pen)
        self.text_bg.setBrush(
            QBrush(QColor(settings.get("general", "timeline_background_color")))
        )

    def _setup_playback_line(self, x):
        pen = QPen()
        pen.setStyle(Qt.PenStyle.DashLine)
        pen.setColor(QColor("gray"))
        pen.setDashPattern([4, 4])
        pen.setWidth(0)
        self.playback_line = self.addLine(x, 0, x, self.height(), pen)

    def on_settings_updated(self, updated_settings):
        if "general" in updated_settings:
            self.text_bg.setBrush(
                QBrush(QColor(settings.get("general", "timeline_background_color")))
            )
            self.set_loop_box_color(QColor(settings.get("general", "loop_box_shade")))

    def set_playback_line_pos(self, x):
        self.playback_line.setLine(x, 0, x, self.height())

    def _setup_loop_box(self, x_start, x_end):
        self.loop_box = QGraphicsRectItem(x_start, 0, x_end - x_start, self.height())
        self.set_loop_box_color(QColor(settings.get("general", "loop_box_shade")))
        self.loop_box.setVisible(False)
        self.addItem(self.loop_box)
        self.loop_box.setZValue(self.LOOP_BOX_Z)

    def set_loop_box_color(self, color):
        pen = QPen()
        pen.setColor(color)
        pen.setWidth(0)

        brush = QBrush(color)

        self.loop_box.setBrush(brush)
        self.loop_box.setPen(pen)

    def set_loop_box_position(self, x_start, x_end):
        if x_end - x_start > 0:
            self.loop_box.setRect(x_start, 0, x_end - x_start, self.height())
            self.loop_box.setVisible(True)

        else:
            self.loop_box.setVisible(False)

    def set_height(self, value):
        x, y, w, _ = self.sceneRect().getRect()
        self.setSceneRect(x, y, w, value)
        self.text.setPos(*self.text_pos)

    def set_width(self, value):
        x, y, _, h = self.sceneRect().getRect()
        self.setSceneRect(x, y, value, h)
        self.text.setPos(*self.text_pos)

    def set_text(self, value: str) -> None:
        self.full_text = value
        self._update_displayed_text()

    @property
    def text_pos(self) -> tuple[float, float]:
        # The name is aligned within the margin, between the same paddings
        # that text_width reserves around it.
        left = self.LABEL_Y_MARGIN
        right = self.text_bg.rect().width() - self.LABEL_RIGHT_MARGIN
        text_width = self.text.boundingRect().width()
        alignment = settings.get("general", "timeline_name_alignment")
        if alignment == "center":
            x = max((left + right - text_width) / 2, left)
        elif alignment == "right":
            x = max(right - text_width, left)
        else:
            x = left
        return (
            x,
            self.height() / 2 - self.text.boundingRect().height() / 2,
        )

    def destroy(self):
        self.deleteLater()
