"""Theme-aware push button with a clipped HUD silhouette in Cyberpunk mode."""
from PySide6.QtCore import QPointF, QRect, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QPushButton


class CyberButton(QPushButton):
    def sizeHint(self):
        hint = super().sizeHint()
        app = QApplication.instance()
        if app and app.property("meeting2txt_theme") == "cyberpunk":
            hint.setWidth(hint.width() + (24 if self.text() else 12))
            hint.setHeight(max(hint.height(), 38))
        return hint

    def paintEvent(self, event):
        app = QApplication.instance()
        if not app or app.property("meeting2txt_theme") != "cyberpunk":
            super().paintEvent(event)
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width, height = self.width(), self.height()
        if width < 8 or height < 8:
            return
        cut = min(9, height // 4)
        outline = QPainterPath()
        outline.moveTo(cut + .5, 1.5)
        outline.lineTo(width - 1.5, 1.5)
        outline.lineTo(width - 1.5, height - cut - 1.5)
        outline.lineTo(width - cut - 1.5, height - 1.5)
        outline.lineTo(1.5, height - 1.5)
        outline.lineTo(1.5, cut + 1.5)
        outline.closeSubpath()

        enabled = self.isEnabled()
        recording = self.objectName() == "recordActive"
        primary = self.objectName() in ("record", "primary")
        hovered = self.underMouse()
        pressed = self.isDown()
        if recording:
            fill = QColor(("#a51616" if hovered else "#b91c1c") if enabled else "#802626")
            border, ink = QColor("#ef4444"), QColor("#ffffff")
        elif not enabled:
            fill, border, ink = QColor("#13242d"), QColor("#45616c"), QColor("#a7bdc4")
        elif primary:
            fill = QColor("#67e8f9" if hovered else "#22d3ee")
            border, ink = QColor("#9df4ff"), QColor("#001018")
        else:
            fill = QColor("#0e3545" if hovered or pressed or self.isChecked() else "#020617")
            border = QColor("#67e8f9" if hovered or self.isChecked() else "#0e9abb")
            ink = QColor("#d1fae5")
        if pressed and enabled:
            fill = fill.darker(125)

        painter.fillPath(outline, fill)
        painter.setPen(QPen(border, 1.5))
        painter.drawPath(outline)
        if enabled and hovered:
            glow = QColor("#fca5a5" if recording else "#22d3ee")
            glow.setAlpha(65)
            painter.setPen(QPen(glow, 3))
            painter.drawLine(QPointF(cut + 3, 3), QPointF(width - 6, 3))
        if enabled and self.hasFocus():
            painter.setPen(QPen(QColor("#a855f7"), 1, Qt.PenStyle.DashLine))
            painter.drawRect(QRect(5, 5, width - 11, height - 11))

        icon = self.icon()
        label = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight,
                                              max(0, width - 30 - (22 if not icon.isNull() else 0)))
        text_width = self.fontMetrics().horizontalAdvance(label)
        group_width = text_width + (22 if not icon.isNull() else 0)
        left = max(12, (width - group_width) // 2)
        if not icon.isNull():
            mode = icon.Mode.Normal if enabled else icon.Mode.Disabled
            pixmap = icon.pixmap(QSize(16, 16), mode)
            painter.drawPixmap(left, (height - 16) // 2, pixmap)
            left += 22
        painter.setPen(ink)
        painter.drawText(QRect(left, 0, width - left - 8, height),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label)
