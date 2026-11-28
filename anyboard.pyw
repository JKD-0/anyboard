#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""随记白板 —— 一块可以无限平移缩放的画布，随手写字、画线、贴图。

操作
----
Ctrl + 滚轮                缩放（以鼠标位置为中心）
滚轮                      在工具之间切换
空格 + 左键拖动 / 中键拖动  平移画布
左键拖动空白处             框选
选中后拖角上的方块          缩放选中内容
双击空白                   写字（文字工具下单击也可以）
Ctrl + V                  粘贴剪贴板里的图片
把图片文件拖进窗口         直接贴到画布上
画布上右键                 给选中的矩形/椭圆加"标准图形"属性（变正方形/圆，缩放锁 1:1）
Delete                    删除选中
Ctrl + Z / Ctrl + Y       撤销 / 重做
Ctrl + S                  保存为 .board 文件
"""

from __future__ import annotations

import base64
import ctypes
import json
import math
import sys
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import (
    QBuffer, QIODevice, QPoint, QPointF, QRect, QRectF, QSettings, QSize, Qt, QTimer,
)
from PySide6.QtGui import (
    QAction, QColor, QCursor, QFont, QIcon, QImage, QKeySequence, QPainter,
    QPainterPath, QPainterPathStroker, QPalette, QPen, QPixmap,
    QTextCursor, QTransform,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QColorDialog, QDialog,
    QFileDialog, QFrame, QGraphicsItem, QGraphicsPathItem, QGraphicsPixmapItem,
    QGraphicsScene, QGraphicsTextItem, QGraphicsView, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPushButton,
    QSpinBox, QStatusBar, QStyle, QStyleOptionGraphicsItem, QToolBar,
    QToolButton, QVBoxLayout, QWidget,
)

APP_TITLE = "随记白板"
APP_ID = "anyboard"

TOOL_META = {
    "select": ("选择", "V"),
    "text": ("文字", "T"),
    "pen": ("画笔", "P"),
    "line": ("直线", "L"),
    "arrow": ("箭头", "A"),
    "rect": ("矩形", "R"),
    "ellipse": ("椭圆", "O"),
    "eraser": ("橡皮", "E"),
}
DEFAULT_TOOL_ORDER = ["select", "text", "pen", "line", "arrow", "rect", "ellipse", "eraser"]

FONT_FAMILY = "Microsoft YaHei UI"
DEFAULT_COLOR = "#e8e8e8"

BG_COLOR = QColor("#1b1c1f")
DOT_COLOR = QColor(255, 255, 255, 18)
ACCENT = QColor("#5b8cff")

FLAG_SELECTABLE = QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
FLAG_MOVABLE = QGraphicsItem.GraphicsItemFlag.ItemIsMovable
FLAG_FOCUSABLE = QGraphicsItem.GraphicsItemFlag.ItemIsFocusable

HANDLE_PX = 10          # 缩放手柄在屏幕上的边长
HANDLE_HIT_PX = 9       # 手柄命中半径
MIN_SIZE = 12.0         # 缩放时内容包围盒的最小边长（场景单位）
ZOOM_MIN = 0.04
ZOOM_MAX = 8.0


# --------------------------------------------------------------------------
# 通用小工具
# --------------------------------------------------------------------------

def qtransform_to_list(t: QTransform) -> list[float]:
    return [t.m11(), t.m12(), t.m21(), t.m22(), t.dx(), t.dy()]


def qtransform_from_list(v) -> QTransform:
    return QTransform(v[0], v[1], v[2], v[3], v[4], v[5])


def scaled_transform(t: QTransform, sx: float, sy: float) -> QTransform:
    """返回 diag(sx, sy) · t（先 t 后缩放）。"""
    return QTransform(t.m11() * sx, t.m12() * sy, t.m21() * sx, t.m22() * sy, 0.0, 0.0)


def build_smooth_path(points: list[QPointF]) -> QPainterPath:
    path = QPainterPath()
    if not points:
        return path
    path.moveTo(points[0])
    if len(points) == 1:
        path.lineTo(points[0].x() + 0.01, points[0].y() + 0.01)
        return path
    if len(points) == 2:
        path.lineTo(points[1])
        return path
    for i in range(1, len(points) - 1):
        mid = QPointF((points[i].x() + points[i + 1].x()) / 2,
                      (points[i].y() + points[i + 1].y()) / 2)
        path.quadTo(points[i], mid)
    path.lineTo(points[-1])
    return path


def make_icon(kind: str, size: int = 20, color: str = "#d9dde4") -> QIcon:
    """用 QPainter 画 20x20 的线条图标，避免依赖外部图标资源。"""
    ratio = 3
    pm = QPixmap(size * ratio, size * ratio)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.scale(ratio, ratio)

    pen = QPen(QColor(color), 1.7)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    def fill_path(path: QPainterPath):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        p.drawPath(path)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(pen)

    if kind == "select":
        path = QPainterPath()
        path.moveTo(4.6, 3.0)
        path.lineTo(4.6, 16.6)
        path.lineTo(8.5, 12.7)
        path.lineTo(10.9, 17.4)
        path.lineTo(13.3, 16.2)
        path.lineTo(10.9, 11.6)
        path.lineTo(16.4, 11.6)
        path.closeSubpath()
        fill_path(path)
    elif kind == "text":
        p.drawLine(QPointF(4.6, 4.4), QPointF(15.4, 4.4))
        p.drawLine(QPointF(10.0, 4.4), QPointF(10.0, 16.0))
        p.drawLine(QPointF(7.2, 16.0), QPointF(12.8, 16.0))
    elif kind == "pen":
        p.drawLine(QPointF(14.8, 4.6), QPointF(8.2, 11.2))
        path = QPainterPath()
        path.moveTo(7.8, 11.0)
        path.lineTo(4.2, 16.6)
        path.lineTo(9.8, 13.2)
        path.closeSubpath()
        fill_path(path)
    elif kind == "line":
        p.drawLine(QPointF(5.4, 14.6), QPointF(14.6, 5.4))
        p.setBrush(QColor(color))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(5.4, 14.6), 2.0, 2.0)
        p.drawEllipse(QPointF(14.6, 5.4), 2.0, 2.0)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(pen)
    elif kind == "arrow":
        p.drawLine(QPointF(4.4, 15.6), QPointF(14.2, 5.8))
        p.drawLine(QPointF(14.2, 5.8), QPointF(9.0, 6.8))
        p.drawLine(QPointF(14.2, 5.8), QPointF(13.2, 11.0))
    elif kind == "rect":
        p.drawRoundedRect(QRectF(3.6, 5.0, 12.8, 10.0), 1.4, 1.4)
    elif kind == "ellipse":
        p.drawEllipse(QRectF(3.6, 5.0, 12.8, 10.0))
    elif kind == "eraser":
        p.save()
        p.translate(10.0, 10.0)
        p.rotate(42.0)
        p.drawRoundedRect(QRectF(-3.4, -6.4, 6.8, 12.8), 1.2, 1.2)
        p.drawLine(QPointF(-3.4, 1.2), QPointF(3.4, 1.2))
        p.restore()
    elif kind == "image":
        p.drawRoundedRect(QRectF(3.4, 4.6, 13.2, 10.8), 1.4, 1.4)
        p.setBrush(QColor(color))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(7.8, 8.0), 1.25, 1.25)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(pen)
        path = QPainterPath()
        path.moveTo(4.4, 14.2)
        path.lineTo(8.4, 10.6)
        path.lineTo(11.0, 12.8)
        path.lineTo(13.8, 9.8)
        path.lineTo(15.8, 12.4)
        p.drawPath(path)
    elif kind in ("undo", "redo"):
        p.save()
        if kind == "redo":
            p.translate(20.0, 0.0)
            p.scale(-1.0, 1.0)
        path = QPainterPath()
        path.moveTo(15.6, 15.4)
        path.cubicTo(15.8, 7.2, 5.6, 6.6, 4.8, 12.2)
        p.drawPath(path)
        arrow = QPainterPath()
        arrow.moveTo(2.6, 9.4)
        arrow.lineTo(4.9, 12.6)
        arrow.lineTo(7.6, 10.2)
        fill_path(arrow)
        p.restore()
    elif kind == "save":
        p.drawRoundedRect(QRectF(4.0, 4.0, 12.0, 12.0), 1.5, 1.5)
        p.drawRect(QRectF(7.0, 4.0, 6.0, 4.2))
        p.drawRect(QRectF(6.6, 11.4, 6.8, 4.6))
    elif kind == "open":
        path = QPainterPath()
        path.moveTo(3.4, 15.4)
        path.lineTo(3.4, 5.6)
        path.lineTo(8.0, 5.6)
        path.lineTo(9.6, 7.8)
        path.lineTo(16.2, 7.8)
        path.lineTo(16.6, 15.4)
        path.closeSubpath()
        p.drawPath(path)
    elif kind == "new":
        path = QPainterPath()
        path.moveTo(5.4, 3.6)
        path.lineTo(12.2, 3.6)
        path.lineTo(15.4, 6.8)
        path.lineTo(15.4, 16.4)
        path.lineTo(5.4, 16.4)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(10.4, 8.6), QPointF(10.4, 14.0))
        p.drawLine(QPointF(7.8, 11.3), QPointF(13.0, 11.3))
    elif kind == "export":
        p.drawLine(QPointF(10.0, 3.6), QPointF(10.0, 12.2))
        p.drawLine(QPointF(6.6, 9.0), QPointF(10.0, 12.4))
        p.drawLine(QPointF(13.4, 9.0), QPointF(10.0, 12.4))
        p.drawLine(QPointF(4.2, 13.2), QPointF(4.2, 16.2))
        p.drawLine(QPointF(4.2, 16.2), QPointF(15.8, 16.2))
        p.drawLine(QPointF(15.8, 16.2), QPointF(15.8, 13.2))
    elif kind == "fit":
        for sx, sy in ((4.0, 4.0), (16.0, 4.0), (4.0, 16.0), (16.0, 16.0)):
            hx = 2.2 if sx < 10 else -2.2
            hy = 2.2 if sy < 10 else -2.2
            p.drawLine(QPointF(sx, sy), QPointF(sx + hx, sy))
            p.drawLine(QPointF(sx, sy), QPointF(sx, sy + hy))
    elif kind == "pin":
        p.drawLine(QPointF(4.2, 4.2), QPointF(15.8, 4.2))
        p.drawLine(QPointF(10.0, 5.4), QPointF(10.0, 16.2))
        p.drawLine(QPointF(6.6, 8.8), QPointF(10.0, 5.4))
        p.drawLine(QPointF(13.4, 8.8), QPointF(10.0, 5.4))
    elif kind == "min":
        p.drawLine(QPointF(5.6, 14.0), QPointF(14.4, 14.0))
    elif kind == "max":
        p.drawRect(QRectF(6.2, 6.2, 7.6, 7.6))
    elif kind == "restore":
        p.drawRect(QRectF(4.6, 7.4, 7.8, 7.8))
        p.drawLine(QPointF(7.6, 7.4), QPointF(7.6, 4.4))
        p.drawLine(QPointF(7.6, 4.4), QPointF(15.4, 4.4))
        p.drawLine(QPointF(15.4, 4.4), QPointF(15.4, 12.2))
        p.drawLine(QPointF(15.4, 12.2), QPointF(12.4, 12.2))
    elif kind == "sort":
        p.drawLine(QPointF(5.0, 6.5), QPointF(15.0, 6.5))
        p.drawLine(QPointF(5.0, 10.0), QPointF(12.4, 10.0))
        p.drawLine(QPointF(5.0, 13.5), QPointF(15.0, 13.5))
    elif kind == "close":
        p.drawLine(QPointF(6.2, 6.2), QPointF(13.8, 13.8))
        p.drawLine(QPointF(13.8, 6.2), QPointF(6.2, 13.8))
    elif kind == "minus":
        p.drawLine(QPointF(5.0, 10.0), QPointF(15.0, 10.0))
    elif kind == "plus":
        p.drawLine(QPointF(5.0, 10.0), QPointF(15.0, 10.0))
        p.drawLine(QPointF(10.0, 5.0), QPointF(10.0, 15.0))
    p.end()
    return QIcon(pm)


def color_icon(color: QColor, size: int = 20) -> QIcon:
    ratio = 3
    pm = QPixmap(size * ratio, size * ratio)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.scale(ratio, ratio)
    p.setPen(QPen(QColor("#71798a"), 1.6))
    p.setBrush(color)
    p.drawEllipse(QRectF(3.2, 3.2, size - 6.4, size - 6.4))
    p.end()
    return QIcon(pm)


def app_icon() -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#22252b"))
    p.drawRoundedRect(QRectF(2, 2, 60, 60), 14, 14)
    p.setBrush(QColor("#e8e8e8"))
    p.drawRoundedRect(QRectF(14, 14, 22, 4), 2, 2)          # 笔迹
    p.setBrush(QColor("#5b8cff"))
    p.drawEllipse(QPointF(46, 44), 7, 7)                     # 一个"点"
    p.setPen(QPen(QColor("#e8e8e8"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(14, 32), QPointF(38, 32))
    p.drawLine(QPointF(14, 42), QPointF(30, 42))
    p.end()
    return QIcon(pm)


def apply_dark_title_bar(widget: QWidget) -> None:
    if sys.platform != "win32":
        return
    try:
        hwnd = ctypes.c_void_p(int(widget.winId()))
        value = ctypes.c_int(1)
        dwm = ctypes.windll.dwmapi
        dwm.DwmSetWindowAttribute.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE（新/旧）
            if dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value),
                                         ctypes.sizeof(value)) == 0:
                break
    except Exception:
        pass


def dark_palette() -> QPalette:
    p = QPalette()
    roles = {
        QPalette.ColorRole.Window: "#1e1f22",
        QPalette.ColorRole.WindowText: "#e6e8ec",
        QPalette.ColorRole.Base: "#18191c",
        QPalette.ColorRole.AlternateBase: "#232529",
        QPalette.ColorRole.Text: "#e6e8ec",
        QPalette.ColorRole.Button: "#2a2d33",
        QPalette.ColorRole.ButtonText: "#e6e8ec",
        QPalette.ColorRole.BrightText: "#ffffff",
        QPalette.ColorRole.Highlight: "#4f7cff",
        QPalette.ColorRole.HighlightedText: "#ffffff",
        QPalette.ColorRole.ToolTipBase: "#2a2d33",
        QPalette.ColorRole.ToolTipText: "#e6e8ec",
        QPalette.ColorRole.PlaceholderText: "#7a808c",
        QPalette.ColorRole.Link: "#7aa2ff",
    }
    for role, col in roles.items():
        p.setColor(role, QColor(col))
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor("#5f6570"))
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor("#5f6570"))
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor("#5f6570"))
    return p


STYLE_SHEET = """
QMainWindow { background: #1e1f22; }
QToolBar#mainToolbar {
    background: #26282d;
    border: none;
    border-bottom: 1px solid #303338;
    padding: 5px 8px;
    spacing: 2px;
}
QToolBar#mainToolbar::separator { background: #3a3e45; width: 1px; margin: 5px 7px; }
QToolButton {
    background: transparent;
    border: none;
    border-radius: 7px;
    padding: 4px;
    color: #d7dbe2;
}
QToolButton:hover { background: #35383f; }
QToolButton:pressed { background: #3f434b; }
QToolButton:checked { background: #3050d8; }
QToolButton:checked:hover { background: #3a5cf0; }
QSpinBox {
    background: #1b1c1f;
    color: #e6e8ec;
    border: 1px solid #3a3d44;
    border-radius: 6px;
    padding: 3px 4px;
    selection-background-color: #4f7cff;
}
QSpinBox:focus { border: 1px solid #4f7cff; }
QSpinBox::up-button, QSpinBox::down-button { width: 12px; background: transparent; border: none; }
QStatusBar { background: #202226; color: #8b919c; border-top: 1px solid #2c2f34; }
QStatusBar QLabel { color: #8b919c; padding: 0 6px; }
QLabel#zoomLabel { color: #b9c0cb; }
QWidget#titleBar {
    background: #212429;
    border-bottom: 1px solid #2c2f34;
}
QLabel#titleLabel {
    color: #c9ced6;
    font: 12px "Microsoft YaHei UI";
    padding-left: 2px;
}
QToolButton#titleButton, QToolButton#closeButton {
    background: transparent;
    border: none;
    border-radius: 5px;
    padding: 2px;
}
QToolButton#titleButton:hover { background: #35383f; }
QToolButton#titleButton:pressed { background: #3f434b; }
QToolButton#titleButton:checked { background: #3050d8; }
QToolButton#titleButton:checked:hover { background: #3a5cf0; }
QToolButton#closeButton:hover { background: #e81123; }
QToolButton#closeButton:pressed { background: #c50f1f; }
QMessageBox { background: #22252a; }
QMessageBox QLabel { color: #e6e8ec; }
QToolTip { background: #2a2d33; color: #e6e8ec; border: 1px solid #3a3d44; padding: 4px 6px; }
QDialog { background: #22252a; }
QDialog QLabel { color: #c9ced6; }
QListWidget {
    background: #1b1c1f;
    color: #e6e8ec;
    border: 1px solid #3a3d44;
    border-radius: 6px;
    outline: none;
    padding: 4px;
}
QListWidget::item { padding: 5px 8px; border-radius: 4px; }
QListWidget::item:selected { background: #3050d8; color: #ffffff; }
QPushButton {
    background: #2f3238;
    color: #e6e8ec;
    border: 1px solid #3f434b;
    border-radius: 6px;
    padding: 5px 14px;
}
QPushButton:hover { background: #3a3d44; }
QPushButton:pressed { background: #303338; }
QPushButton:default { background: #3050d8; border-color: #3050d8; }
"""


# --------------------------------------------------------------------------
# 画布上的各种内容
# --------------------------------------------------------------------------

class NoSelectionOutline:
    """去掉 Qt 自带的选中虚线框——选中样式统一由 BoardView 绘制。"""

    def paint(self, painter, option, widget=None):
        opt = QStyleOptionGraphicsItem(option)
        opt.state = opt.state & ~QStyle.StateFlag.State_Selected
        super().paint(painter, opt, widget)


class TextItem(NoSelectionOutline, QGraphicsTextItem):
    TYPE = "text"

    def __init__(self, text: str = "", color: str = DEFAULT_COLOR, font_px: int = 24):
        super().__init__()
        self._editing = False
        self._text_before_edit = ""
        self.setDefaultTextColor(QColor(color))
        self._apply_font(font_px)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.setFlags(FLAG_SELECTABLE | FLAG_MOVABLE | FLAG_FOCUSABLE)
        self.setAcceptHoverEvents(True)
        self.setPlainText(text)

    def _apply_font(self, px: int):
        font = QFont(FONT_FAMILY)
        font.setPixelSize(max(6, int(px)))
        self.setFont(font)

    def enter_edit(self, select_all: bool = False):
        if self._editing:
            return
        self._text_before_edit = self.toPlainText()
        # 先切交互模式再置编辑标志：换模式时 Qt 可能先发 focusOut，不能让它把状态打回去
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextEditorInteraction)
        self._editing = True
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        if self.scene() is not None:
            self.scene().notify_text_editing(True)
        if select_all:
            cur = self.textCursor()
            cur.select(QTextCursor.SelectionType.Document)
            self.setTextCursor(cur)

    def leave_edit(self):
        if not self._editing:
            return
        self._editing = False
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        if self.scene() is not None:
            self.scene().notify_text_editing(False)

    def focusOutEvent(self, event):
        if self._editing and not self.hasFocus():
            self.leave_edit()
            QTimer.singleShot(0, self._finalize_edit)
        super().focusOutEvent(event)

    def _finalize_edit(self):
        scene = self.scene()
        if scene is None:
            return
        if not self.toPlainText().strip():
            scene.removeItem(self)
            scene.notify_changed()
            return
        if self.toPlainText() != self._text_before_edit:
            scene.notify_changed()

    def to_state(self) -> dict:
        return {
            "type": "text",
            "pos": [self.pos().x(), self.pos().y()],
            "transform": qtransform_to_list(self.transform()),
            "text": self.toPlainText(),
            "color": self.defaultTextColor().name(),
            "font_px": self.font().pixelSize(),
        }


class ImageItem(NoSelectionOutline, QGraphicsPixmapItem):
    TYPE = "image"

    def __init__(self, pixmap: QPixmap):
        super().__init__(pixmap)
        self._b64 = None
        self.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.setFlags(FLAG_SELECTABLE | FLAG_MOVABLE)
        self.setAcceptHoverEvents(True)

    def to_state(self) -> dict:
        if self._b64 is None:
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            self.pixmap().save(buf, "PNG")
            self._b64 = base64.b64encode(bytes(buf.data())).decode("ascii")
            buf.close()
        return {
            "type": "image",
            "pos": [self.pos().x(), self.pos().y()],
            "transform": qtransform_to_list(self.transform()),
            "png": self._b64,
        }


class StrokeItem(NoSelectionOutline, QGraphicsPathItem):
    TYPE = "stroke"

    def __init__(self, points: list[QPointF], color: str, width: float):
        super().__init__()
        self.points = [QPointF(p) for p in points]
        self.color = color.name() if isinstance(color, QColor) else str(color)
        self.width = float(width)
        pen = QPen(QColor(self.color), max(0.6, self.width))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        self.setPen(pen)
        self.setBrush(Qt.BrushStyle.NoBrush)
        self.setFlags(FLAG_SELECTABLE | FLAG_MOVABLE | FLAG_FOCUSABLE)
        self.setAcceptHoverEvents(True)
        self.refresh()

    def refresh(self):
        self.setPath(build_smooth_path(self.points))

    def add_point(self, pt: QPointF):
        self.points.append(QPointF(pt))
        self.refresh()

    def hit_test(self, scene_pt: QPointF, tol: float) -> bool:
        stroker = QPainterPathStroker()
        stroker.setWidth(max(self.width, 1.0) + max(tol, 2.0) * 2.0)
        stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
        stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        return stroker.createStroke(self.path()).contains(self.mapFromScene(scene_pt))

    def to_state(self) -> dict:
        return {
            "type": "stroke",
            "pos": [self.pos().x(), self.pos().y()],
            "transform": qtransform_to_list(self.transform()),
            "points": [[p.x(), p.y()] for p in self.points],
            "color": self.color,
            "width": self.width,
        }


class ShapeItem(NoSelectionOutline, QGraphicsPathItem):
    TYPE = "shape"

    def __init__(self, kind: str, start: QPointF, end: QPointF, color: str, width: float):
        super().__init__()
        self.shape_kind = kind
        self.start = QPointF(start)
        self.end = QPointF(end)
        self.color = color.name() if isinstance(color, QColor) else str(color)
        self.width = float(width)
        self.standard = False       # 标准图形：缩放时锁 1:1（正方形 / 圆）
        pen = QPen(QColor(self.color), max(0.6, self.width))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        self.setPen(pen)
        self.setBrush(Qt.BrushStyle.NoBrush)
        self.setFlags(FLAG_SELECTABLE | FLAG_MOVABLE | FLAG_FOCUSABLE)
        self.setAcceptHoverEvents(True)
        self.refresh()

    @property
    def rect(self) -> QRectF:
        return QRectF(self.start, self.end).normalized()

    def refresh(self):
        path = QPainterPath()
        if self.shape_kind == "line":
            path.moveTo(self.start)
            path.lineTo(self.end)
        elif self.shape_kind == "arrow":
            path = self._arrow_path()
        elif self.shape_kind == "ellipse":
            path.addEllipse(self.rect)
        else:
            path.addRect(self.rect)
        self.setPath(path)

    def _arrow_path(self) -> QPainterPath:
        path = QPainterPath()
        path.moveTo(self.start)
        path.lineTo(self.end)
        dx = self.end.x() - self.start.x()
        dy = self.end.y() - self.start.y()
        length = math.hypot(dx, dy)
        if length < 1e-3:
            return path
        ux, uy = dx / length, dy / length
        size = max(9.0, min(length * 0.32, 8.0 + self.width * 3.0))
        angle = math.radians(26.0)
        ca, sa = math.cos(angle), math.sin(angle)
        for sign in (1.0, -1.0):
            vx = -ux * ca + uy * sa * sign
            vy = -ux * sa * sign - uy * ca
            path.moveTo(self.end)
            path.lineTo(self.end.x() + vx * size, self.end.y() + vy * size)
        return path

    def set_end(self, pt: QPointF):
        self.end = QPointF(pt)
        self.refresh()

    def set_rect(self, rect: QRectF):
        self.start = rect.topLeft()
        self.end = rect.bottomRight()
        self.refresh()

    def shape(self) -> QPainterPath:
        if self.shape_kind in ("rect", "ellipse"):
            path = self.path()
            stroker = QPainterPathStroker()
            stroker.setWidth(max(self.width, 1.0) + 6.0)
            return stroker.createStroke(path).united(path)
        return super().shape()

    def to_state(self) -> dict:
        return {
            "type": "shape",
            "pos": [self.pos().x(), self.pos().y()],
            "transform": qtransform_to_list(self.transform()),
            "shape_kind": self.shape_kind,
            "start": [self.start.x(), self.start.y()],
            "end": [self.end.x(), self.end.y()],
            "color": self.color,
            "width": self.width,
            "standard": bool(self.standard),
        }


def item_from_state(d: dict):
    kind = d.get("type")
    if kind == "text":
        it = TextItem(d.get("text", ""), d.get("color", DEFAULT_COLOR),
                      int(d.get("font_px", 24)))
    elif kind == "image":
        pix = QPixmap()
        pix.loadFromData(base64.b64decode(d.get("png", "")), "PNG")
        if pix.isNull():
            return None
        it = ImageItem(pix)
    elif kind == "stroke":
        pts = [QPointF(p[0], p[1]) for p in d.get("points", [])]
        if not pts:
            return None
        it = StrokeItem(pts, d.get("color", DEFAULT_COLOR), float(d.get("width", 4)))
    elif kind == "shape":
        it = ShapeItem(d.get("shape_kind", "rect"),
                       QPointF(*d.get("start", [0, 0])),
                       QPointF(*d.get("end", [0, 0])),
                       d.get("color", DEFAULT_COLOR),
                       float(d.get("width", 4)))
        it.standard = bool(d.get("standard", False))
    else:
        return None
    it.setPos(QPointF(*d.get("pos", [0, 0])))
    it.setTransform(qtransform_from_list(d.get("transform", [1, 0, 0, 1, 0, 0])))
    return it


def content_items(scene: QGraphicsScene) -> list:
    return [it for it in scene.items() if hasattr(it, "TYPE")]


# --------------------------------------------------------------------------
# 场景
# --------------------------------------------------------------------------

class BoardScene(QGraphicsScene):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSceneRect(QRectF(-500000, -500000, 1000000, 1000000))
        self.owner = None

    def notify_changed(self):
        if self.owner is not None:
            self.owner.on_content_changed()

    def notify_text_editing(self, on: bool):
        if self.owner is not None:
            self.owner.set_text_editing(on)


# --------------------------------------------------------------------------
# 视图：平移、缩放、框选、手柄缩放、画笔、橡皮、形状
# --------------------------------------------------------------------------

class BoardView(QGraphicsView):
    def __init__(self, scene: BoardScene, main: "MainWindow"):
        super().__init__(scene)
        self.main = main
        self.tool = "select"
        self._space = False
        self._panning = False
        self._pan_last = QPoint()
        self._move_watch = None
        self._resize = None
        self._drawing = None
        self._draft = None
        self._draw_points = None
        self._shape_start = None
        self._erasing = False
        self._erased = False
        self._wheel_accum = 0

        self.setRenderHints(QPainter.RenderHint.Antialiasing
                            | QPainter.RenderHint.SmoothPixmapTransform
                            | QPainter.RenderHint.TextAntialiasing)
        # 全视口重绘：拖动/平移时脏区域算漏一点就会留残影，白板的开销不值得为它省
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        self.badge = ToolBadge(self.viewport())
        # 徽标只在切换工具时闪现一下，所以不需要轮询
        self._badge_hide_timer = QTimer(self)
        self._badge_hide_timer.setSingleShot(True)
        self._badge_hide_timer.timeout.connect(self.badge.hide)

    # ---- 基础 ----

    def current_scale(self) -> float:
        return self.transform().m11()

    def scene_view_center(self) -> QPointF:
        return self.mapToScene(self.viewport().rect().center())

    def set_tool(self, key: str):
        self.tool = key
        if key == "select":
            self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        else:
            self.setDragMode(QGraphicsView.DragMode.NoDrag)
        if hasattr(self, "badge"):
            self.badge.set_tool(key)
            self._flash_badge()
        self._update_cursor()

    def _badge_spot(self, pos: QPoint) -> QPoint:
        vp = self.viewport()
        return QPoint(max(0, min(pos.x() + 14, vp.width() - 32)),
                      max(0, min(pos.y() + 14, vp.height() - 32)))

    def _flash_badge(self):
        """切换工具时在光标旁闪现一会儿，之后自己消失，不挡视线。"""
        vp = self.viewport()
        local = vp.mapFromGlobal(QCursor.pos())
        if not vp.rect().contains(local):
            self.badge.hide()
            return
        self.badge.move(self._badge_spot(local))
        self.badge.show()
        self.badge.raise_()
        self._badge_hide_timer.start(1200)

    def leaveEvent(self, event):
        if hasattr(self, "badge"):
            self.badge.hide()
        super().leaveEvent(event)

    def _update_cursor(self):
        if self._panning:
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        elif self._space:
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        elif self.tool == "text":
            self.viewport().setCursor(Qt.CursorShape.IBeamCursor)
        elif self.tool == "select":
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        else:
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)

    # ---- 平移 / 缩放 ----

    def zoom_by(self, factor: float, at_cursor: bool = True):
        cur = self.current_scale()
        target = min(max(cur * factor, ZOOM_MIN), ZOOM_MAX)
        f = target / cur
        if abs(f - 1.0) < 1e-6:
            return
        self.setTransformationAnchor(
            QGraphicsView.ViewportAnchor.AnchorUnderMouse if at_cursor
            else QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.scale(f, f)
        self.main.update_zoom_label()

    def zoom_to(self, ratio: float):
        cur = self.current_scale()
        target = min(max(ratio, ZOOM_MIN), ZOOM_MAX)
        self.scale(target / cur, target / cur)
        self.main.update_zoom_label()

    def fit_content(self):
        items = content_items(self.scene())
        if not items:
            self.reset_view()
            return
        r = items[0].sceneBoundingRect()
        for it in items[1:]:
            r = r.united(it.sceneBoundingRect())
        if r.width() < 1 or r.height() < 1:
            r = r.adjusted(-100, -100, 100, 100)
        r = r.adjusted(-60, -60, 60, 60)
        self.fitInView(r, Qt.AspectRatioMode.KeepAspectRatio)
        if self.current_scale() > 1.5:
            cur = self.current_scale()
            self.scale(1.5 / cur, 1.5 / cur)
        self.main.update_zoom_label()

    def reset_view(self):
        self.resetTransform()
        self.centerOn(QPointF(0, 0))
        self.main.update_zoom_label()

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta == 0:
            super().wheelEvent(event)
            return
        if self._drawing is not None or self._resize is not None:
            event.ignore()
            return
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom_by(1.18 ** (delta / 120.0), at_cursor=True)
            event.accept()
            return
        focus = self.scene().focusItem()
        if isinstance(focus, TextItem) and focus._editing:
            event.ignore()
            return
        # 普通滚轮切换工具：累积到一格再切，免得触控板乱跳
        self._wheel_accum += delta
        while self._wheel_accum >= 120:
            self._wheel_accum -= 120
            self.main.cycle_tool(-1)
        while self._wheel_accum <= -120:
            self._wheel_accum += 120
            self.main.cycle_tool(1)
        event.accept()

    def contextMenuEvent(self, event):
        focus = self.scene().focusItem()
        if isinstance(focus, TextItem) and focus._editing:
            super().contextMenuEvent(event)
            return
        # 右键直接点在矩形/椭圆上时顺手选中它，省得先左键点一下
        scene_pos = self.mapToScene(self.viewport().mapFromGlobal(event.globalPos()))
        hit = self.scene().itemAt(scene_pos, self.transform())
        if (isinstance(hit, ShapeItem) and hit.shape_kind in ("rect", "ellipse")
                and not hit.isSelected()):
            self.scene().clearSelection()
            hit.setSelected(True)
        targets = self.main.standard_targets()
        menu = QMenu(self)
        act = menu.addAction("固定为标准图形")
        act.setCheckable(True)
        if targets:
            act.setChecked(all(it.standard for it in targets))
            act.toggled.connect(self.main.set_standard)
        else:
            act.setText("固定为标准图形（先选中矩形或椭圆）")
            act.setEnabled(False)
        menu.exec(event.globalPos())
        event.accept()

    # ---- 选中框和手柄 ----

    def selection_items(self) -> list:
        return [it for it in self.scene().selectedItems() if hasattr(it, "TYPE")]

    def selection_bbox(self):
        items = self.selection_items()
        if not items:
            return None
        r = items[0].sceneBoundingRect()
        for it in items[1:]:
            r = r.united(it.sceneBoundingRect())
        return r

    @staticmethod
    def handle_points(bbox: QRectF) -> dict[str, QPointF]:
        x0, y0, x1, y1 = bbox.left(), bbox.top(), bbox.right(), bbox.bottom()
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        return {
            "nw": QPointF(x0, y0), "n": QPointF(cx, y0), "ne": QPointF(x1, y0),
            "e": QPointF(x1, cy), "se": QPointF(x1, y1), "s": QPointF(cx, y1),
            "sw": QPointF(x0, y1), "w": QPointF(x0, cy),
        }

    def handle_at(self, view_pos: QPoint):
        bbox = self.selection_bbox()
        if bbox is None:
            return None
        for name, pt in self.handle_points(bbox).items():
            if (self.mapFromScene(pt) - view_pos).manhattanLength() <= HANDLE_HIT_PX:
                return name
        return None

    def drawForeground(self, painter: QPainter, rect: QRectF):
        super().drawForeground(painter, rect)
        bbox = self.selection_bbox()
        if bbox is None:
            return
        painter.save()
        pen = QPen(ACCENT)
        pen.setCosmetic(True)
        pen.setStyle(Qt.PenStyle.DashLine)
        pen.setDashPattern([4.0, 4.0])
        pen.setWidthF(1.3)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(bbox)

        size = HANDLE_PX / max(self.current_scale(), 1e-6)
        painter.setPen(QPen(ACCENT, 0))
        painter.setBrush(QColor("#ffffff"))
        for pt in self.handle_points(bbox).values():
            painter.drawRect(QRectF(pt.x() - size / 2, pt.y() - size / 2, size, size))
        painter.restore()

    # ---- 缩放选中内容 ----

    def _begin_resize(self, handle: str, scene_pos: QPointF):
        items = self.selection_items()
        bbox = self.selection_bbox()
        if not items or bbox is None:
            return
        self._resize = {
            "handle": handle,
            "bbox0": QRectF(bbox),
            "items": [(it, it.pos(), it.transform()) for it in items],
        }

    def _apply_resize(self, scene_pos: QPointF):
        data = self._resize
        b0: QRectF = data["bbox0"]
        handle = data["handle"]
        left, top, right, bottom = b0.left(), b0.top(), b0.right(), b0.bottom()
        min_size = MIN_SIZE / max(self.current_scale(), 1e-6) * 0.3
        if "w" in handle:
            left = min(scene_pos.x(), right - min_size)
        if "e" in handle:
            right = max(scene_pos.x(), left + min_size)
        if "n" in handle:
            top = min(scene_pos.y(), bottom - min_size)
        if "s" in handle:
            bottom = max(scene_pos.y(), top + min_size)
        w0, h0 = b0.width(), b0.height()
        sx = (right - left) / w0 if w0 > 1e-9 else 1.0
        sy = (bottom - top) / h0 if h0 > 1e-9 else 1.0
        if any(getattr(it, "standard", False) for it, _, _ in data["items"]):
            # 组里有标准图形就不能变形，整组等比缩放
            s = max(sx, sy)
            sx = sy = s
        ox, oy = b0.left(), b0.top()
        for it, pos0, m0 in data["items"]:
            it.setPos(ox + (pos0.x() - ox) * sx, oy + (pos0.y() - oy) * sy)
            it.setTransform(scaled_transform(m0, sx, sy))

    def _end_resize(self):
        data = self._resize
        self._resize = None
        if data is None:
            return
        changed = any(it.pos() != p0 or it.transform() != m0
                      for it, p0, m0 in data["items"])
        if changed:
            self.scene().notify_changed()

    # ---- 画布工具 ----

    def _start_tool(self, scene_pos: QPointF):
        color = self.main.current_color
        width = self.main.current_width
        if self.tool == "text":
            self.main.create_text(scene_pos)
        elif self.tool == "pen":
            self._drawing = "pen"
            self._draw_points = [scene_pos]
            self._draft = StrokeItem([scene_pos, scene_pos], color, width)
            self.scene().addItem(self._draft)
        elif self.tool in ("line", "arrow", "rect", "ellipse"):
            self._drawing = self.tool
            self._shape_start = QPointF(scene_pos)
            self._draft = ShapeItem(self.tool, scene_pos, scene_pos, color, width)
            self.scene().addItem(self._draft)
        elif self.tool == "eraser":
            self._erasing = True
            self._erased = False
            self._erase_at(scene_pos)

    def _move_tool(self, scene_pos: QPointF, shift: bool = False):
        if self._drawing == "pen":
            last = self._draw_points[-1]
            if (scene_pos - last).manhattanLength() > 1.2 / max(self.current_scale(), 1e-6):
                self._draw_points.append(QPointF(scene_pos))
                self._draft.add_point(scene_pos)
        elif self._drawing in ("line", "arrow", "rect", "ellipse"):
            if self._drawing in ("rect", "ellipse") and shift:
                dx = scene_pos.x() - self._shape_start.x()
                dy = scene_pos.y() - self._shape_start.y()
                side = max(abs(dx), abs(dy))
                self._draft.set_end(QPointF(
                    self._shape_start.x() + (side if dx >= 0 else -side),
                    self._shape_start.y() + (side if dy >= 0 else -side)))
            else:
                self._draft.set_end(scene_pos)
        elif self._erasing:
            self._erase_at(scene_pos)

    def _end_tool(self):
        if self._drawing == "pen":
            self._drawing = None
            item = self._draft
            self._draft = None
            self._draw_points = None
            if item is not None:
                if len(item.points) < 2 or item.path().length() < 2.0:
                    self.scene().removeItem(item)
                else:
                    self.scene().notify_changed()
        elif self._drawing in ("line", "arrow", "rect", "ellipse"):
            kind = self._drawing
            self._drawing = None
            item = self._draft
            self._draft = None
            if item is not None:
                r = item.rect
                tiny = r.width() < 4 and r.height() < 4
                if tiny:
                    self.scene().removeItem(item)
                else:
                    self.scene().clearSelection()
                    item.setSelected(True)
                    self.scene().notify_changed()
        elif self._erasing:
            self._erasing = False
            if self._erased:
                self.scene().notify_changed()

    def _erase_at(self, scene_pos: QPointF):
        tol = 7.0 / max(self.current_scale(), 1e-6)
        for it in content_items(self.scene()):
            if isinstance(it, (StrokeItem, ShapeItem)):
                hit = False
                if isinstance(it, StrokeItem):
                    hit = it.hit_test(scene_pos, tol)
                else:
                    stroker = QPainterPathStroker()
                    stroker.setWidth(max(it.width, 1.0) + tol * 2)
                    hit = stroker.createStroke(it.path()).contains(it.mapFromScene(scene_pos))
                if hit:
                    self.scene().removeItem(it)
                    self._erased = True

    # ---- 鼠标事件 ----

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        if event.button() == Qt.MouseButton.MiddleButton or (
                self._space and event.button() == Qt.MouseButton.LeftButton):
            self._panning = True
            self._pan_last = pos
            self._update_cursor()
            event.accept()
            return

        if event.button() == Qt.MouseButton.LeftButton:
            scene_pos = self.mapToScene(pos)
            if self.tool == "select":
                handle = self.handle_at(pos)
                if handle:
                    self._begin_resize(handle, scene_pos)
                    event.accept()
                    return
            else:
                self._start_tool(scene_pos)
                event.accept()
                return
            self._move_watch = [(it, it.pos(), it.transform())
                                for it in self.selection_items()]
            hit = self.itemAt(pos)
            if hit is not None and hit not in self.selection_items():
                self._move_watch.append((hit, hit.pos(), hit.transform()))
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        if self._panning:
            delta = pos - self._pan_last
            self._pan_last = pos
            # 直接平移视图变换，而不是挪滚动条：滚动条会先 blit 旧画面再补画，
            # 高 DPI 下对不齐，拖动时就会看到残影。
            self.translate(delta.x(), delta.y())
            self.viewport().update()
            event.accept()
            return

        scene_pos = self.mapToScene(pos)
        if self._resize is not None:
            self._apply_resize(scene_pos)
            event.accept()
            return
        if self._drawing is not None or self._erasing:
            self._move_tool(scene_pos,
                            bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            event.accept()
            return

        if self.tool == "select":
            handle = self.handle_at(pos)
            if handle:
                cursors = {
                    "nw": Qt.CursorShape.SizeFDiagCursor, "se": Qt.CursorShape.SizeFDiagCursor,
                    "ne": Qt.CursorShape.SizeBDiagCursor, "sw": Qt.CursorShape.SizeBDiagCursor,
                    "n": Qt.CursorShape.SizeVerCursor, "s": Qt.CursorShape.SizeVerCursor,
                    "e": Qt.CursorShape.SizeHorCursor, "w": Qt.CursorShape.SizeHorCursor,
                }
                self.viewport().setCursor(cursors.get(handle, Qt.CursorShape.ArrowCursor))
            elif self._space:
                self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
            else:
                self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._panning and event.button() in (Qt.MouseButton.MiddleButton,
                                                Qt.MouseButton.LeftButton):
            self._panning = False
            self._update_cursor()
            event.accept()
            return
        if self._resize is not None and event.button() == Qt.MouseButton.LeftButton:
            self._end_resize()
            event.accept()
            return
        if (self._drawing is not None or self._erasing) and \
                event.button() == Qt.MouseButton.LeftButton:
            self._end_tool()
            event.accept()
            return

        super().mouseReleaseEvent(event)

        if self._move_watch is not None and event.button() == Qt.MouseButton.LeftButton:
            moved = any(it.pos() != p0 or it.transform() != m0
                        for it, p0, m0 in self._move_watch)
            self._move_watch = None
            if moved:
                self.scene().notify_changed()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.tool == "select":
            pos = event.position().toPoint()
            item = self.itemAt(pos)
            if item is None:
                self.main.create_text(self.mapToScene(pos))
                event.accept()
                return
            if isinstance(item, TextItem):
                self.scene().clearSelection()
                item.setSelected(True)
                item.enter_edit(select_all=False)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    # ---- 键盘 ----

    def keyPressEvent(self, event):
        focus = self.scene().focusItem()
        if isinstance(focus, TextItem) and focus._editing:
            if event.key() == Qt.Key.Key_Escape:
                focus.clearFocus()
                event.accept()
                return
            super().keyPressEvent(event)
            return

        key = event.key()
        if key == Qt.Key.Key_Space:
            if not event.isAutoRepeat():
                self._space = True
                self._update_cursor()
            event.accept()
            return
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.main.delete_selected()
            event.accept()
            return
        if key == Qt.Key.Key_Escape:
            self.scene().clearSelection()
            self.main.set_tool("select")
            event.accept()
            return
        if key in (Qt.Key.Key_V, Qt.Key.Key_T, Qt.Key.Key_P, Qt.Key.Key_L,
                   Qt.Key.Key_A, Qt.Key.Key_R, Qt.Key.Key_O, Qt.Key.Key_E):
            if not (event.modifiers() & (Qt.KeyboardModifier.ControlModifier
                                         | Qt.KeyboardModifier.AltModifier)):
                mapping = {
                    Qt.Key.Key_V: "select", Qt.Key.Key_T: "text", Qt.Key.Key_P: "pen",
                    Qt.Key.Key_L: "line", Qt.Key.Key_A: "arrow", Qt.Key.Key_R: "rect",
                    Qt.Key.Key_O: "ellipse", Qt.Key.Key_E: "eraser",
                }
                self.main.set_tool(mapping[key])
                event.accept()
                return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space = False
            self._panning = False
            self._update_cursor()
            event.accept()
            return
        super().keyReleaseEvent(event)

    # ---- 拖放图片 ----

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event):
        if not event.mimeData().hasUrls():
            super().dropEvent(event)
            return
        scene_pos = self.mapToScene(event.position().toPoint())
        added = 0
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if not path:
                continue
            pix = QPixmap(path)
            if pix.isNull():
                continue
            self.main.add_image(pix, scene_pos)
            added += 1
        if added:
            event.acceptProposedAction()
            self.scene().notify_changed()
        else:
            event.ignore()

    # ---- 空画布提示 ----

    def drawBackground(self, painter: QPainter, rect: QRectF):
        painter.fillRect(rect, BG_COLOR)
        scale = max(self.current_scale(), 1e-6)
        step = 40.0
        while step * scale < 14.0:
            step *= 2.0
        while step * scale > 220.0:
            step /= 2.0
        left = rect.left() - (rect.left() % step)
        top = rect.top() - (rect.top() % step)
        dots = []
        x = left
        while x < rect.right():
            y = top
            while y < rect.bottom():
                dots.append(QPointF(x, y))
                y += step
            x += step
        if dots:
            pen = QPen(DOT_COLOR)
            pen.setCosmetic(True)
            pen.setWidth(2)
            painter.setPen(pen)
            painter.drawPoints(dots)


# --------------------------------------------------------------------------
# 光标旁的工具徽标 / 自绘标题栏
# --------------------------------------------------------------------------

class ToolBadge(QWidget):
    """跟着鼠标走的小方块，右下角显示当前工具，一眼知道现在在用什么。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFixedSize(30, 30)
        self._icon = make_icon("select", 18)
        self.hide()

    def set_tool(self, kind: str):
        self._icon = make_icon(kind, 18)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(18, 19, 22, 205))
        painter.drawRoundedRect(QRectF(1.0, 1.0, 28.0, 28.0), 7.0, 7.0)
        if self._icon is not None:
            self._icon.paint(painter, QRect(6, 6, 18, 18))


class TitleBar(QWidget):
    """自绘标题栏：左边标题，右上角置顶 / 最小化 / 最大化 / 关闭。"""

    def __init__(self, main: "MainWindow"):
        super().__init__(main)
        self.main = main
        self._dragging = False
        self._drag_offset = QPoint()
        self.setObjectName("titleBar")
        self.setFixedHeight(40)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 8, 0)
        lay.setSpacing(2)

        icon = QLabel()
        icon.setFixedSize(20, 20)
        icon.setPixmap(app_icon().pixmap(20, 20))
        lay.addWidget(icon)

        self.title_label = QLabel("未命名")
        self.title_label.setObjectName("titleLabel")
        lay.addWidget(self.title_label)
        lay.addStretch(1)

        self.btn_pin = self._make_button("pin", "窗口置顶：白板一直浮在别的窗口上面")
        self.btn_pin.setCheckable(True)
        self.btn_pin.clicked.connect(main._on_pin_clicked)
        lay.addWidget(self.btn_pin)

        self.btn_min = self._make_button("min", "最小化")
        self.btn_min.clicked.connect(main.showMinimized)
        lay.addWidget(self.btn_min)

        self.btn_max = self._make_button("max", "最大化")
        self.btn_max.clicked.connect(main.toggle_maximize)
        lay.addWidget(self.btn_max)

        self.btn_close = self._make_button("close", "关闭", close=True)
        self.btn_close.clicked.connect(main.close)
        lay.addWidget(self.btn_close)

    def _make_button(self, kind: str, tip: str, close: bool = False) -> QToolButton:
        btn = QToolButton(self)
        btn.setObjectName("closeButton" if close else "titleButton")
        btn.setIcon(make_icon(kind, 18))
        btn.setIconSize(QSize(16, 16))
        btn.setFixedSize(42, 32)
        btn.setAutoRaise(True)
        btn.setToolTip(tip)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        return btn

    def set_maximized_icon(self, maximized: bool):
        self.btn_max.setIcon(make_icon("restore" if maximized else "max", 18))
        self.btn_max.setToolTip("还原" if maximized else "最大化")

    # ---- 拖动窗口 ----

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_offset = (event.globalPosition().toPoint()
                                 - self.main.frameGeometry().topLeft())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging and (event.buttons() & Qt.MouseButton.LeftButton):
            if not self.main._is_maximized:
                self.main.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.main.toggle_maximize()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class ToolOrderDialog(QDialog):
    """调整工具按钮顺序的小窗口。"""

    def __init__(self, order: list, parent=None):
        super().__init__(parent)
        self.setWindowTitle("调整工具顺序")
        self.setModal(True)
        self.setMinimumSize(340, 430)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 12)
        lay.setSpacing(10)

        tip = QLabel("拖动条目，或用下面两个按钮调整。越靠上，工具栏里越靠左。")
        tip.setWordWrap(True)
        lay.addWidget(tip)

        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list.setIconSize(QSize(20, 20))
        self._fill(order)
        lay.addWidget(self.list, 1)

        row = QHBoxLayout()
        self.btn_up = QPushButton("上移")
        self.btn_down = QPushButton("下移")
        self.btn_reset = QPushButton("恢复默认")
        self.btn_up.clicked.connect(lambda: self._move(-1))
        self.btn_down.clicked.connect(lambda: self._move(1))
        self.btn_reset.clicked.connect(lambda: self._fill(DEFAULT_TOOL_ORDER))
        row.addWidget(self.btn_up)
        row.addWidget(self.btn_down)
        row.addWidget(self.btn_reset)
        row.addStretch(1)
        lay.addLayout(row)

        bottom = QHBoxLayout()
        cancel = QPushButton("取消")
        ok = QPushButton("确定")
        ok.setDefault(True)
        cancel.clicked.connect(self.reject)
        ok.clicked.connect(self.accept)
        bottom.addStretch(1)
        bottom.addWidget(cancel)
        bottom.addWidget(ok)
        lay.addLayout(bottom)

    def _fill(self, order):
        self.list.clear()
        for key in order:
            label, hotkey = TOOL_META[key]
            item = QListWidgetItem(make_icon(key, 20), f"{label}    {hotkey}")
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setSizeHint(QSize(0, 36))
            self.list.addItem(item)
        self.list.setCurrentRow(0)

    def _move(self, delta: int):
        row = self.list.currentRow()
        if row < 0:
            return
        new_row = row + delta
        if not (0 <= new_row < self.list.count()):
            return
        item = self.list.takeItem(row)
        self.list.insertItem(new_row, item)
        self.list.setCurrentRow(new_row)

    def order(self) -> list:
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole)
                for i in range(self.list.count())]


# --------------------------------------------------------------------------
# 主窗口
# --------------------------------------------------------------------------

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setWindowTitle(APP_TITLE)
        self.setWindowIcon(app_icon())
        self.resize(1440, 920)
        self.setMinimumSize(880, 560)
        self._is_maximized = False
        self._normal_geom = None

        self.settings = QSettings(APP_ID, "anyboard")
        self.current_color = QColor(DEFAULT_COLOR)
        self.current_width = 4.0
        self.current_font_px = 24
        self.current_path: Path | None = None
        self.modified = False
        self.history: list = []
        self.redo_stack: list = []
        self._text_editing = False
        self._pinned = bool(self.settings.value("pinned", False, type=bool))
        self.tool_order = self._load_tool_order()

        self.scene = BoardScene()
        self.scene.owner = self
        self.scene.selectionChanged.connect(self._on_selection_changed)
        self.scene.changed.connect(self._on_scene_changed)

        self.view = BoardView(self.scene, self)
        self.setCentralWidget(self.view)

        self.title_bar = TitleBar(self)
        self.setMenuWidget(self.title_bar)

        self._build_actions()
        self._build_toolbar()
        self._build_statusbar()
        self._build_hint()
        self.set_tool("select")
        self._refresh_aspect_button()

        self.history = [self.capture()]
        self._refresh_title()
        self._refresh_undo_actions()

        scr = QApplication.primaryScreen().availableGeometry()
        self.move(scr.center() - self.rect().center())

        QTimer.singleShot(0, self._init_pin)
        QTimer.singleShot(60, self._update_hint)

    # ---- 状态 ----

    def capture(self) -> list:
        items = sorted(content_items(self.scene), key=lambda it: it.zValue())
        return [it.to_state() for it in items]

    def restore(self, state: list):
        for it in content_items(self.scene):
            self.scene.removeItem(it)
        for d in state:
            it = item_from_state(d)
            if it is not None:
                self.scene.addItem(it)
        self._refresh_title()

    def push_history(self):
        snap = self.capture()
        self.history.append(snap)
        if len(self.history) > 80:
            del self.history[0]
        self.redo_stack.clear()
        self._refresh_undo_actions()

    def on_content_changed(self):
        self.push_history()
        self.modified = True
        self._refresh_title()
        self._refresh_aspect_button()
        self._refresh_selection_hint()
        self._update_hint()

    def _on_scene_changed(self, *_):
        self._update_hint()

    def undo(self):
        if len(self.history) <= 1:
            return
        self.redo_stack.append(self.history.pop())
        self.restore(self.history[-1])
        self.modified = True
        self._refresh_title()
        self._refresh_undo_actions()

    def redo(self):
        if not self.redo_stack:
            return
        state = self.redo_stack.pop()
        self.history.append(state)
        self.restore(state)
        self.modified = True
        self._refresh_title()
        self._refresh_undo_actions()

    def set_text_editing(self, on: bool):
        self._text_editing = on
        self.act_undo.setEnabled(not on and len(self.history) > 1)
        self.act_redo.setEnabled(not on and bool(self.redo_stack))

    # ---- 构建界面 ----

    def _build_actions(self):
        self.act_undo = QAction(make_icon("undo"), "撤销", self)
        self.act_undo.setShortcut(QKeySequence.StandardKey.Undo)
        self.act_undo.triggered.connect(self.undo)

        self.act_redo = QAction(make_icon("redo"), "重做", self)
        self.act_redo.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        self.act_redo.triggered.connect(self.redo)

        self.act_new = QAction(make_icon("new"), "新建", self)
        self.act_new.setShortcut(QKeySequence.StandardKey.New)
        self.act_new.triggered.connect(self.new_board)

        self.act_open = QAction(make_icon("open"), "打开", self)
        self.act_open.setShortcut(QKeySequence.StandardKey.Open)
        self.act_open.triggered.connect(self.open_board)

        self.act_save = QAction(make_icon("save"), "保存", self)
        self.act_save.setShortcut(QKeySequence.StandardKey.Save)
        self.act_save.triggered.connect(self.save_board)

        self.act_save_as = QAction("另存为…", self)
        self.act_save_as.setShortcut(QKeySequence.StandardKey.SaveAs)
        self.act_save_as.triggered.connect(lambda: self.save_board(save_as=True))

        self.act_export = QAction(make_icon("export"), "导出图片", self)
        self.act_export.setShortcut(QKeySequence("Ctrl+Shift+E"))
        self.act_export.triggered.connect(self.export_png)

        self.act_select_all = QAction("全选", self)
        self.act_select_all.setShortcut(QKeySequence.StandardKey.SelectAll)
        self.act_select_all.triggered.connect(self.select_all)

        self.act_delete = QAction("删除", self)
        self.act_delete.triggered.connect(self.delete_selected)

        for act in (self.act_undo, self.act_redo, self.act_new, self.act_open,
                    self.act_save, self.act_save_as, self.act_export,
                    self.act_select_all, self.act_delete):
            self.addAction(act)

    def _build_toolbar(self):
        tb = QToolBar("工具栏", self)
        tb.setObjectName("mainToolbar")
        tb.setMovable(False)
        tb.setFloatable(False)
        tb.setIconSize(QSize(20, 20))
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, tb)
        self.toolbar = tb

        self.tool_group = QButtonGroup(self)
        self.tool_group.setExclusive(True)
        self.tools_host = QWidget()
        self.tools_layout = QHBoxLayout(self.tools_host)
        self.tools_layout.setContentsMargins(0, 0, 0, 0)
        self.tools_layout.setSpacing(2)
        tb.addWidget(self.tools_host)
        self._rebuild_tool_buttons()

        tb.addSeparator()

        self.color_btn = QToolButton()
        self.color_btn.setIcon(color_icon(self.current_color))
        self.color_btn.setIconSize(QSize(20, 20))
        self.color_btn.setFixedSize(34, 30)
        self.color_btn.setToolTip("颜色")
        self.color_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.color_btn.clicked.connect(self.pick_color)
        tb.addWidget(self.color_btn)

        self.width_spin = QSpinBox()
        self.width_spin.setRange(1, 40)
        self.width_spin.setValue(int(self.current_width))
        self.width_spin.setFixedWidth(54)
        self.width_spin.setToolTip("线宽")
        self.width_spin.valueChanged.connect(self._on_width_changed)
        tb.addWidget(self.width_spin)

        self.font_spin = QSpinBox()
        self.font_spin.setRange(8, 160)
        self.font_spin.setValue(self.current_font_px)
        self.font_spin.setFixedWidth(56)
        self.font_spin.setToolTip("字号")
        self.font_spin.valueChanged.connect(self._on_font_changed)
        tb.addWidget(self.font_spin)

        tb.addSeparator()

        img_btn = QToolButton()
        img_btn.setIcon(make_icon("image"))
        img_btn.setIconSize(QSize(20, 20))
        img_btn.setFixedSize(34, 30)
        img_btn.setToolTip("插入图片  (也可以 Ctrl+V 粘贴或直接拖进来)")
        img_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        img_btn.clicked.connect(self.insert_image_dialog)
        tb.addWidget(img_btn)

        tb.addSeparator()

        for act in (self.act_undo, self.act_redo):
            btn = QToolButton()
            btn.setDefaultAction(act)
            btn.setFixedSize(34, 30)
            btn.setIconSize(QSize(20, 20))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            tb.addWidget(btn)

        tb.addSeparator()

        for act in (self.act_new, self.act_open, self.act_save, self.act_export):
            btn = QToolButton()
            btn.setDefaultAction(act)
            btn.setFixedSize(34, 30)
            btn.setIconSize(QSize(20, 20))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            tb.addWidget(btn)

        tb.addSeparator()

        self._zoom_buttons(tb)

        tb.addSeparator()

        self.btn_aspect = QToolButton()
        self.btn_aspect.setText("1:1")
        self.btn_aspect.setToolTip("还原原始长宽比：把被拉变形的对象拉回原来的比例，中心不动")
        self.btn_aspect.setFixedSize(38, 30)
        self.btn_aspect.setEnabled(False)
        aspect_font = QFont(FONT_FAMILY)
        aspect_font.setPixelSize(12)
        aspect_font.setBold(True)
        self.btn_aspect.setFont(aspect_font)
        self.btn_aspect.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_aspect.clicked.connect(self.restore_aspect)
        tb.addWidget(self.btn_aspect)

        tb.addSeparator()

        order_btn = QToolButton()
        order_btn.setIcon(make_icon("sort"))
        order_btn.setIconSize(QSize(20, 20))
        order_btn.setFixedSize(34, 30)
        order_btn.setToolTip("调整工具顺序")
        order_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        order_btn.clicked.connect(self.open_tool_order_dialog)
        tb.addWidget(order_btn)

    # ---- 工具顺序 ----

    def _load_tool_order(self) -> list:
        raw = self.settings.value("toolOrder", "", type=str)
        order = [k for k in raw.split(",") if k in TOOL_META] if raw else []
        for key in DEFAULT_TOOL_ORDER:
            if key not in order:
                order.append(key)
        return order or list(DEFAULT_TOOL_ORDER)

    def _rebuild_tool_buttons(self):
        while self.tools_layout.count():
            item = self.tools_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        for btn in list(self.tool_group.buttons()):
            self.tool_group.removeButton(btn)
        for key in self.tool_order:
            label, hotkey = TOOL_META[key]
            btn = QToolButton()
            btn.setIcon(make_icon(key))
            btn.setToolTip(f"{label}  {hotkey}")
            btn.setCheckable(True)
            btn.setAutoRaise(True)
            btn.setFixedSize(34, 30)
            btn.setIconSize(QSize(20, 20))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("toolKey", key)
            btn.clicked.connect(lambda checked=False, k=key: self.set_tool(k))
            self.tool_group.addButton(btn)
            self.tools_layout.addWidget(btn)
            setattr(self, f"btn_{key}", btn)

    def open_tool_order_dialog(self):
        dlg = ToolOrderDialog(list(self.tool_order), self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.tool_order = dlg.order()
            self.settings.setValue("toolOrder", ",".join(self.tool_order))
            self._rebuild_tool_buttons()
            self.set_tool(self.view.tool)
            self.statusBar().showMessage("工具顺序已更新", 2000)

    def _zoom_buttons(self, tb: QToolBar):
        def mini(kind, tip, slot):
            b = QToolButton()
            b.setIcon(make_icon(kind))
            b.setIconSize(QSize(18, 18))
            b.setFixedSize(28, 30)
            b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(slot)
            tb.addWidget(b)
            return b

        mini("minus", "缩小  Ctrl+-", lambda: self.view.zoom_by(1 / 1.25))
        self.zoom_btn = QToolButton()
        self.zoom_btn.setText("100%")
        self.zoom_btn.setFixedSize(58, 30)
        self.zoom_btn.setToolTip("点击恢复 100%")
        self.zoom_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.zoom_btn.clicked.connect(lambda: self.view.zoom_to(1.0))
        tb.addWidget(self.zoom_btn)
        mini("plus", "放大  Ctrl+=", lambda: self.view.zoom_by(1.25))
        mini("fit", "适应全部内容  F", self.view.fit_content)

    def _build_statusbar(self):
        bar = QStatusBar(self)
        bar.setSizeGripEnabled(False)
        self.setStatusBar(bar)
        self.hint_label = QLabel("")
        bar.addWidget(self.hint_label)
        self.zoom_label = QLabel("100%")
        self.zoom_label.setObjectName("zoomLabel")
        bar.addPermanentWidget(self.zoom_label)

    def _build_hint(self):
        self.hint = QLabel(self.view.viewport())
        self.hint.setText(
            "<div style='line-height:170%'>"
            "<span style='font-size:15px;color:#8b93a3'>画布是空的</span><br>"
            "<span style='color:#737b8a'>双击空白处写字 &nbsp;·&nbsp; "
            "Ctrl+V 粘贴图片 &nbsp;·&nbsp; 图片文件直接拖进来<br>"
            "滚轮缩放 &nbsp;·&nbsp; 空格或中键拖动平移 &nbsp;·&nbsp; "
            "空白处拖动框选 &nbsp;·&nbsp; 拖角上的方块缩放</span></div>")
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.hint.adjustSize()
        self._place_hint()

    def _place_hint(self):
        vp = self.view.viewport()
        self.hint.move((vp.width() - self.hint.width()) // 2,
                       (vp.height() - self.hint.height()) // 2)

    def _update_hint(self):
        has = bool(content_items(self.scene))
        self.hint.setVisible(not has)
        if not has:
            self._place_hint()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "hint"):
            self._place_hint()

    # ---- 工具与样式 ----

    def set_tool(self, key: str):
        self.view.set_tool(key)
        btn = getattr(self, f"btn_{key}", None)
        if btn is not None and not btn.isChecked():
            btn.setChecked(True)
        hints = {
            "select": "拖动框选 · 拖角缩放 · Delete 删除",
            "text": "点击画布放置文字，双击已有文字编辑",
            "pen": "按住左键自由书写",
            "line": "拖出一条直线",
            "arrow": "拖出一条箭头",
            "rect": "拖出矩形 · 选中后右键可固定为标准图形（正方形）",
            "ellipse": "拖出椭圆 · 选中后右键可固定为标准图形（圆）",
            "eraser": "按住左键划掉笔迹",
        }
        if key == "select":
            self._refresh_selection_hint()
        else:
            self.hint_label.setText(hints.get(key, ""))

    def cycle_tool(self, step: int = 1):
        try:
            idx = self.tool_order.index(self.view.tool)
        except ValueError:
            idx = 0
        self.set_tool(self.tool_order[(idx + step) % len(self.tool_order)])

    def pick_color(self):
        col = QColorDialog.getColor(self.current_color, self, "选择颜色")
        if col.isValid():
            self.current_color = col
            self.color_btn.setIcon(color_icon(col))
            self._apply_color_to_selection(col)

    def _apply_color_to_selection(self, col: QColor):
        changed = False
        for it in self.view.selection_items():
            if isinstance(it, TextItem):
                it.setDefaultTextColor(col)
                changed = True
            elif isinstance(it, (StrokeItem, ShapeItem)):
                it.color = col.name()
                pen = it.pen()
                pen.setColor(col)
                it.setPen(pen)
                changed = True
            elif isinstance(it, ImageItem):
                continue
        if changed:
            self.scene.notify_changed()

    def _on_width_changed(self, value: int):
        self.current_width = float(value)
        changed = False
        for it in self.view.selection_items():
            if isinstance(it, (StrokeItem, ShapeItem)):
                it.width = float(value)
                pen = it.pen()
                pen.setWidthF(float(value))
                it.setPen(pen)
                changed = True
        if changed:
            self.scene.notify_changed()

    def _on_font_changed(self, value: int):
        self.current_font_px = int(value)
        changed = False
        for it in self.view.selection_items():
            if isinstance(it, TextItem):
                it._apply_font(value)
                changed = True
        if changed:
            self.scene.notify_changed()

    # ---- 内容创建 ----

    def create_text(self, scene_pos: QPointF):
        item = TextItem("", self.current_color.name(), self.current_font_px)
        item.setPos(scene_pos)
        self.scene.addItem(item)
        self.scene.clearSelection()
        item.setSelected(True)
        item.enter_edit(select_all=True)

    def add_image(self, pixmap: QPixmap, center: QPointF):
        vp = self.view.viewport()
        max_w = vp.width() * 0.75 / max(self.view.current_scale(), 1e-6)
        max_h = vp.height() * 0.75 / max(self.view.current_scale(), 1e-6)
        if pixmap.width() > max_w or pixmap.height() > max_h:
            pixmap = pixmap.scaled(int(max_w), int(max_h),
                                   Qt.AspectRatioMode.KeepAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)
        item = ImageItem(pixmap)
        item.setPos(center.x() - pixmap.width() / 2.0,
                    center.y() - pixmap.height() / 2.0)
        self.scene.addItem(item)
        self.scene.clearSelection()
        item.setSelected(True)

    def insert_image_dialog(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "插入图片", str(self._last_dir()),
            "图片 (*.png *.jpg *.jpeg *.bmp *.gif *.webp);;所有文件 (*)")
        if not path:
            return
        pix = QPixmap(path)
        if pix.isNull():
            QMessageBox.warning(self, APP_TITLE, "这个文件读不出图片内容。")
            return
        self.add_image(pix, self.view.scene_view_center())
        self.scene.notify_changed()

    def paste_image(self):
        cb = QApplication.clipboard()
        img = cb.image()
        if img.isNull():
            mime = cb.mimeData()
            if mime.hasUrls():
                for url in mime.urls():
                    pix = QPixmap(url.toLocalFile())
                    if not pix.isNull():
                        self.add_image(pix, self.view.scene_view_center())
                        self.scene.notify_changed()
                        return
            return False
        pix = QPixmap.fromImage(img)
        self.add_image(pix, self.view.scene_view_center())
        self.scene.notify_changed()
        return True

    def delete_selected(self):
        items = self.view.selection_items()
        if not items:
            return
        for it in items:
            self.scene.removeItem(it)
        self.scene.notify_changed()

    def select_all(self):
        for it in content_items(self.scene):
            it.setSelected(True)

    def _refresh_selection_hint(self):
        if not hasattr(self, "hint_label"):
            return
        if self.view.tool != "select":
            return
        if self.stretched_items():
            self.hint_label.setText("选中内容被拉伸变形了 · 点工具栏的 1:1 还原原比例")
        else:
            self.hint_label.setText("拖动框选 · 拖角缩放 · Delete 删除")

    def _on_selection_changed(self):
        self._refresh_aspect_button()
        self._refresh_selection_hint()
        items = self.view.selection_items()
        if len(items) != 1:
            return
        it = items[0]
        if isinstance(it, TextItem):
            self.font_spin.blockSignals(True)
            self.font_spin.setValue(it.font().pixelSize())
            self.font_spin.blockSignals(False)
        elif isinstance(it, (StrokeItem, ShapeItem)):
            self.width_spin.blockSignals(True)
            self.width_spin.setValue(int(round(it.width)))
            self.width_spin.blockSignals(False)

    # ---- 文件 ----

    def _last_dir(self) -> Path:
        d = self.settings.value("lastDir", str(Path.home() / "Desktop"))
        return Path(d) if Path(d).is_dir() else Path.home()

    def _remember_dir(self, path: Path):
        self.settings.setValue("lastDir", str(path.parent))

    def maybe_save(self) -> bool:
        if not self.modified:
            return True
        res = QMessageBox.question(
            self, APP_TITLE, "当前画布还没保存，先保存吗？",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save)
        if res == QMessageBox.StandardButton.Cancel:
            return False
        if res == QMessageBox.StandardButton.Save:
            return self.save_board()
        return True

    def new_board(self):
        if not self.maybe_save():
            return
        for it in content_items(self.scene):
            self.scene.removeItem(it)
        self.current_path = None
        self.modified = False
        self.history = [self.capture()]
        self.redo_stack = []
        self.view.reset_view()
        self._refresh_title()
        self._refresh_undo_actions()
        self._update_hint()

    def open_board(self):
        if not self.maybe_save():
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "打开画布", str(self._last_dir()), "随记白板 (*.board);;所有文件 (*)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                doc = json.load(f)
            state = doc.get("items", [])
        except Exception as exc:
            QMessageBox.critical(self, APP_TITLE, f"打开失败：{exc}")
            return
        for it in content_items(self.scene):
            self.scene.removeItem(it)
        for d in state:
            it = item_from_state(d)
            if it is not None:
                self.scene.addItem(it)
        self.current_path = Path(path)
        self._remember_dir(self.current_path)
        self.modified = False
        self.history = [self.capture()]
        self.redo_stack = []
        self.view.fit_content()
        self._refresh_title()
        self._refresh_undo_actions()
        self._update_hint()

    def save_board(self, save_as: bool = False) -> bool:
        path = self.current_path
        if save_as or path is None:
            suggested = str(self._last_dir() / "随手记_ai.board")
            chosen, _ = QFileDialog.getSaveFileName(
                self, "保存画布", suggested, "随记白板 (*.board)")
            if not chosen:
                return False
            path = Path(chosen)
            if path.suffix.lower() != ".board":
                path = path.with_suffix(".board")
        try:
            doc = {"app": APP_ID, "version": 1, "items": self.capture()}
            tmp = path.with_suffix(path.suffix + ".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False)
            tmp.replace(path)
        except Exception as exc:
            QMessageBox.critical(self, APP_TITLE, f"保存失败：{exc}")
            return False
        self.current_path = path
        self._remember_dir(path)
        self.modified = False
        self._refresh_title()
        self.statusBar().showMessage(f"已保存  {path}", 4000)
        return True

    def export_png(self):
        items = content_items(self.scene)
        if not items:
            QMessageBox.information(self, APP_TITLE, "画布上还没有内容。")
            return
        r = items[0].sceneBoundingRect()
        for it in items[1:]:
            r = r.united(it.sceneBoundingRect())
        r = r.adjusted(-24, -24, 24, 24)
        if r.width() < 1 or r.height() < 1:
            return
        scale = min(2.0, max(1.0, 3000.0 / max(r.width(), r.height())))
        w = max(1, int(r.width() * scale))
        h = max(1, int(r.height() * scale))
        img = QImage(w, h, QImage.Format.Format_ARGB32)
        img.fill(BG_COLOR)
        painter = QPainter(img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        self.scene.render(painter, QRectF(0, 0, w, h), r)
        painter.end()

        suggested = str(self._last_dir() / (
            (self.current_path.stem if self.current_path else "随记白板") + "_ai.png"))
        chosen, _ = QFileDialog.getSaveFileName(self, "导出图片", suggested, "PNG 图片 (*.png)")
        if not chosen:
            return
        path = Path(chosen)
        if path.suffix.lower() != ".png":
            path = path.with_suffix(".png")
        if img.save(str(path), "PNG"):
            self.statusBar().showMessage(f"已导出  {path}", 4000)
        else:
            QMessageBox.critical(self, APP_TITLE, "导出失败。")

    # ---- 标准图形（右键给已有矩形/椭圆加的属性）----

    def standard_targets(self) -> list:
        return [it for it in self.view.selection_items()
                if isinstance(it, ShapeItem) and it.shape_kind in ("rect", "ellipse")]

    def set_standard(self, on: bool):
        targets = self.standard_targets()
        if not targets:
            return
        for it in targets:
            if on:
                self._normalize_standard(it)
            it.standard = bool(on)
        self.scene.notify_changed()
        if on:
            self.statusBar().showMessage(
                f"已把 {len(targets)} 个图形固定为标准图形：边长取原图最长边，缩放时保持正方形 / 圆", 4000)
        else:
            self.statusBar().showMessage(f"已取消 {len(targets)} 个图形的标准形状", 3000)

    @staticmethod
    def _normalize_standard(it):
        """以画这一笔时的第一个落点为基准角，朝原来的对角方向扩成正方形 / 圆。"""
        p0 = it.mapToScene(it.start)          # 基准点：第一个落点
        p1 = it.mapToScene(it.end)            # 原本的对角点
        dx, dy = p1.x() - p0.x(), p1.y() - p0.y()
        if abs(dx) < 1e-6 and abs(dy) < 1e-6:
            return
        side = max(abs(dx), abs(dy))          # 边长取原图最长边
        sx = 1.0 if dx >= 0 else -1.0
        sy = 1.0 if dy >= 0 else -1.0
        r = QRectF(p0, QPointF(p0.x() + sx * side, p0.y() + sy * side)).normalized()
        it.setTransform(QTransform())
        it.setPos(r.topLeft())
        it.set_rect(QRectF(0.0, 0.0, r.width(), r.height()))

    # ---- 还原长宽比 ----

    def stretched_items(self) -> list:
        """选中项里被非等比拉伸过的那些（transform 的 x/y 缩放不相等）。"""
        out = []
        for it in self.view.selection_items():
            t = it.transform()
            sx = math.hypot(t.m11(), t.m12())
            sy = math.hypot(t.m21(), t.m22())
            big = max(sx, sy)
            if big > 1e-6 and abs(sx - sy) / big > 0.005:
                out.append(it)
        return out

    def restore_aspect(self):
        items = self.stretched_items()
        if not items:
            self.statusBar().showMessage("选中的内容本来就是原比例", 2500)
            return
        for it in items:
            t = it.transform()
            sx = math.hypot(t.m11(), t.m12())
            sy = math.hypot(t.m21(), t.m22())
            s = math.sqrt(sx * sy)          # 几何平均：面积不变，视觉上最不突兀
            rect = it.boundingRect()
            center_scene = it.mapToScene(rect.center())
            new_t = QTransform(s, 0.0, 0.0, s, 0.0, 0.0)
            it.setTransform(new_t)
            it.setPos(center_scene - new_t.map(rect.center()))
            it.update()
        self.scene.notify_changed()
        self.statusBar().showMessage(f"已还原 {len(items)} 个对象的原始长宽比", 2500)
        self._refresh_selection_hint()

    def _refresh_aspect_button(self):
        if hasattr(self, "btn_aspect"):
            self.btn_aspect.setEnabled(bool(self.stretched_items()))

    # ---- 无边框窗口：圆角、阴影、边缘缩放 ----

    def _setup_frameless_visuals(self):
        if sys.platform != "win32":
            return
        try:
            hwnd = ctypes.c_void_p(int(self.winId()))
            dwm = ctypes.windll.dwmapi
            dwm.DwmSetWindowAttribute.argtypes = [
                ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
            corner = ctypes.c_int(2)                  # DWMWCP_ROUND
            dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner), 4)

            class MARGINS(ctypes.Structure):
                _fields_ = [("l", ctypes.c_int), ("r", ctypes.c_int),
                            ("t", ctypes.c_int), ("b", ctypes.c_int)]

            margins = MARGINS(1, 1, 1, 1)
            dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(margins))
        except Exception:
            pass

    def nativeEvent(self, eventType, message):
        # 无边框窗口自己处理边缘拖拽缩放（交给系统做，最稳）
        if eventType == b"windows_generic_MSG" and not self._is_maximized:
            try:
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == 0x0084:             # WM_NCHITTEST
                    x = ctypes.c_short(msg.lParam & 0xFFFF).value
                    y = ctypes.c_short((msg.lParam >> 16) & 0xFFFF).value
                    # lParam 是物理像素，Qt 的坐标是逻辑像素，必须换算，否则高 DPI 下全判成边缘
                    dpr = self.devicePixelRatioF() or 1.0
                    pos = self.mapFromGlobal(QPoint(round(x / dpr), round(y / dpr)))
                    b = 5
                    w, h = self.width(), self.height()
                    left = pos.x() < b
                    right = pos.x() >= w - b
                    top = pos.y() < b
                    bottom = pos.y() >= h - b
                    hit = 0
                    if left and top:
                        hit = 13                         # HTTOPLEFT
                    elif right and top:
                        hit = 14                         # HTTOPRIGHT
                    elif left and bottom:
                        hit = 16                         # HTBOTTOMLEFT
                    elif right and bottom:
                        hit = 17                         # HTBOTTOMRIGHT
                    elif left:
                        hit = 10                         # HTLEFT
                    elif right:
                        hit = 11                         # HTRIGHT
                    elif top:
                        hit = 12                         # HTTOP
                    elif bottom:
                        hit = 15                         # HTBOTTOM
                    if hit:
                        return True, hit
            except Exception:
                pass
        return super().nativeEvent(eventType, message)

    def toggle_maximize(self):
        if self._is_maximized:
            if self._normal_geom is not None:
                self.setGeometry(self._normal_geom)
            self._is_maximized = False
        else:
            self._normal_geom = self.geometry()
            screen = self.screen() or QApplication.primaryScreen()
            self.setGeometry(screen.availableGeometry())
            self._is_maximized = True
        self.title_bar.set_maximized_icon(self._is_maximized)

    # ---- 窗口置顶 ----

    def _init_pin(self):
        self._setup_frameless_visuals()
        self._apply_window_pin(self._pinned)
        self.title_bar.btn_pin.blockSignals(True)
        self.title_bar.btn_pin.setChecked(self._pinned)
        self.title_bar.btn_pin.blockSignals(False)

    def _on_pin_clicked(self, checked: bool):
        self._apply_window_pin(checked)
        self.settings.setValue("pinned", checked)
        self.statusBar().showMessage(
            "已置顶：白板会一直浮在别的窗口上面" if checked else "已取消置顶", 2500)

    def _apply_window_pin(self, on: bool):
        self._pinned = on
        if sys.platform == "win32":
            try:
                user32 = ctypes.windll.user32
                user32.SetWindowPos.argtypes = [
                    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                    ctypes.c_int, ctypes.c_int, ctypes.c_uint]
                user32.SetWindowPos.restype = ctypes.c_bool
                hwnd = ctypes.c_void_p(int(self.winId()))
                # HWND_TOPMOST = -1, HWND_NOTOPMOST = -2
                insert_after = ctypes.c_void_p(-1 if on else -2)
                # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
                user32.SetWindowPos(hwnd, insert_after, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
                return
            except Exception:
                pass
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        self.show()

    # ---- 窗口 ----

    def update_zoom_label(self):
        z = self.view.current_scale() * 100.0
        text = f"{z:.0f}%"
        self.zoom_label.setText(text)
        self.zoom_btn.setText(text)

    def _refresh_title(self):
        name = self.current_path.name if self.current_path else "未命名"
        star = " •" if self.modified else ""
        text = f"{name}{star}  —  {APP_TITLE}"
        self.setWindowTitle(text)
        if hasattr(self, "title_bar"):
            self.title_bar.title_label.setText(text)

    def _refresh_undo_actions(self):
        can_undo = len(self.history) > 1 and not self._text_editing
        can_redo = bool(self.redo_stack) and not self._text_editing
        self.act_undo.setEnabled(can_undo)
        self.act_redo.setEnabled(can_redo)

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Paste):
            focus = self.scene.focusItem()
            if isinstance(focus, TextItem) and focus._editing:
                super().keyPressEvent(event)
                return
            if self.paste_image():
                event.accept()
                return
        if event.modifiers() == Qt.KeyboardModifier.ControlModifier:
            if event.key() == Qt.Key.Key_Equal:
                self.view.zoom_by(1.25)
                event.accept()
                return
            if event.key() == Qt.Key.Key_Minus:
                self.view.zoom_by(1 / 1.25)
                event.accept()
                return
            if event.key() == Qt.Key.Key_0:
                self.view.zoom_to(1.0)
                event.accept()
                return
        if event.key() == Qt.Key.Key_F and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            self.view.fit_content()
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        if self.maybe_save():
            event.accept()
        else:
            event.ignore()


# --------------------------------------------------------------------------
# 入口
# --------------------------------------------------------------------------

def main() -> int:
    QApplication.setApplicationName(APP_TITLE)
    QApplication.setOrganizationName("anyboard")
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setPalette(dark_palette())
    app.setStyleSheet(STYLE_SHEET)

    shot_path = None
    if "--shot" in sys.argv:
        idx = sys.argv.index("--shot")
        if idx + 1 < len(sys.argv):
            shot_path = sys.argv[idx + 1]

    win = MainWindow()
    win.show()

    if shot_path:
        def grab_and_quit():
            win.grab().save(shot_path, "PNG")
            app.quit()
        QTimer.singleShot(900, grab_and_quit)

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
