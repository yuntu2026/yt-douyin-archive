"""Shared native Windows controls and Yuntu colour tokens."""
from PySide6.QtCore import Qt, QSize
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QLabel, QPushButton
from visuals import icon

INK, MUTED, ACCENT = '#26221f', '#70665e', '#70553e'
STYLE = """
QWidget { font:14px "Microsoft YaHei UI"; color:#26221f; }
QMainWindow, QDialog, #body, #setupBody, QScrollArea { background:#faf8f4; border:none; }
QLabel, QCheckBox {background:transparent;}
QFrame#bar { background:#191816; }
QFrame#section { background:#fffefa; border:1px solid #ded8cf; border-radius:14px; }
QFrame#divider { background:#e3ddd4; }
QLineEdit, QPlainTextEdit {background:#fffefa; padding:0 14px; border:1px solid #cbc2b7;
 border-radius:11px; selection-background-color:#70553e; min-height:34px;}
QPlainTextEdit {padding:8px 12px;}
QLineEdit:focus, QPlainTextEdit:focus { border:2px solid #927b66; }
QPushButton {background:#fffefa; border:1px solid #d4ccc2; padding:0 13px; border-radius:9px;}
QPushButton:hover {background:#eee8df;}
QPushButton:pressed {background:#e6dccf;}
QPushButton:focus {border:2px solid #927b66;}
QPushButton#primary {background:#302721; border:0; color:#fffaf5; font-weight:600; border-radius:11px; padding:0 20px;}
QPushButton#primary:hover {background:#574536;}
QPushButton#primary:pressed {background:#191816;}
QPushButton#primary:focus {border:2px solid #bf9873;}
QPushButton:disabled, QPushButton#primary:disabled { background:#ece7df; color:#83796e; }
QPushButton#nav {color:#faf6ed; background:transparent; border:1px solid transparent; padding:0 10px;}
QPushButton#nav:hover, QPushButton#nav:focus {background:#38312c; border-color:#665848;}
QPushButton#tab { font-size:16px; color:#70665e; border:0; border-radius:0; padding:0 0 5px; border-bottom:3px solid transparent; background:transparent;}
QPushButton#tab:hover, QPushButton#tab:focus {color:#41352c; border-bottom-color:#d6c6b8;}
QPushButton#tab:checked { color:#26221f; border-bottom-color:#927b66; font-weight:700;}
QFrame#segments {background:#ede8e0; border-radius:11px;}
QPushButton#choice {background:transparent; color:#62584e; border:1px solid transparent; padding:0 10px;}
QPushButton#choice:hover { background:#f7f3ed; }
QPushButton#choice:checked {background:#fffefa; color:#302721; font-weight:600; border-color:#d6cec4;}
QPushButton#choice:focus {border-color:#927b66;}
QPushButton#link {background:transparent; border:0; color:#70553e; padding:0 8px;}
QPushButton#link:hover, QPushButton#link:focus {background:#f1ebe2;}
QCheckBox { spacing:8px; font-size:13px; color:#62584e; }
QCheckBox::indicator {width:16px; height:16px; border:1px solid #998572; background:#fffefa; border-radius:4px;}
QCheckBox::indicator:checked {background:#70553e; border:4px solid #ddd0c1; width:10px; height:10px;}
QProgressBar {background:#e9e3da; border:0; border-radius:3px;}
QProgressBar::chunk {background:#927b66; border-radius:3px;}
QTableWidget {border:0; background:#fffefa; selection-background-color:#f4efe8; outline:0;}
QTableWidget::item {border-bottom:1px solid #eee9e1;}
QHeaderView, QHeaderView::section {background:#f3efe8; color:#655a50; border:0; font-size:12px; padding-left:5px; height:36px;}
QToolTip {color:#fffaf5; background:#302721; border:0; padding:6px;}
QScrollBar:vertical {width:10px; background:transparent;}
QScrollBar::handle:vertical {background:#d1c6b9; min-height:24px; border-radius:5px;}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {height:0;}
"""


def box(widget=None, vertical=False, pad=0, spacing=0):
    layout = (QVBoxLayout if vertical else QHBoxLayout)(widget)
    layout.setContentsMargins(*((pad,) * 4 if isinstance(pad, int) else pad))
    layout.setSpacing(spacing)
    return layout


def label(text, size=14, color=INK, weight=400):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    w.setStyleSheet(f'font-size:{size}px;color:{color};font-weight:{weight};')
    return w


def button(text, slot, glyph=None, name='', color='#ead8c5'):
    w = QPushButton(text, objectName=name)
    w.setFixedHeight(44 if name == 'primary' else 36)
    w.setCursor(Qt.PointingHandCursor)
    if glyph:
        w.setIcon(icon(glyph, color, 18))
        w.setIconSize(QSize(18, 18))
    w.clicked.connect(slot)
    return w
