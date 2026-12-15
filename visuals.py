"""Original vector glyphs and progress artwork for the desktop dashboard."""
from pathlib import Path
from PySide6.QtCore import Qt, QRectF, QSize
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap, QLinearGradient, QPainterPath
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QWidget

BLUE = '#385BEB'
MARK = str(Path(__file__).with_name('yuntu.png'))
GLYPHS = {
    'grid': 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
    'clock': 'M3 10a9 9 0 1 1 2 8 M3 5v5h5 M12 7v5l4 2',
    'circle': 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M8 12l3 3 5-6',
    'error': 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 7.5v5 M12 16h.01',
    'folder': 'M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z M4 10h16',
    'local': 'M4 4h16v12H4z M9 20h6 M12 16v4',
    'send': 'M3 10L21 3 14 21l-3-8z M11 13L21 3',
    'search': 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0 M15 15l6 6',
    'video': 'M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z M10 9l5 3-5 3z',
    'timer': 'M20 13a8 8 0 1 1-16 0 8 8 0 1 1 16 0 M10 2h4 M12 13l3-4 M19 5l1 1',
    'paste': 'M8 5H5a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1V6a1 1 0 0 0-1-1h-3 M9 3h6v4H9z M8 12h8 M8 16h5',
    'date': 'M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z M7 3v4 M17 3v4 M3 10h18 M8 14h1 M14 14h1',
}


def icon(name, color='#61718b', size=19):
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="{GLYPHS[name]}" stroke="{color}" stroke-width="1.8" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    pm.setDevicePixelRatio(2)
    return QIcon(pm)


def crop_image(img, width=54, height=44):
    w, h = width * 2, height * 2
    pm = QPixmap(w, h)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    mask = QPainterPath()
    mask.addRoundedRect(QRectF(0, 0, w, h), 14, 14)
    p.setClipPath(mask)
    src = img.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    p.drawPixmap((w-src.width())//2, (h-src.height())//2, src)
    p.end()
    pm.setDevicePixelRatio(2)
    return pm


class Gauge(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumWidth(270)
        self.percent = 0
        self.title = '批次进度'
        self.step = '等待添加链接'
        self.caption = '提交后将依次处理每条视频'
        self.setAccessibleName('批次进度')

    def paintEvent(self, event):
        w, h = self.width(), self.height()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0, 0, w, h)
        path = QPainterPath()
        path.addRoundedRect(rect, 16, 16)
        p.setClipPath(path)
        gradient = QLinearGradient(0, 0, w, h)
        gradient.setColorAt(0, QColor('#192d76'))
        gradient.setColorAt(.67, QColor('#284bc7'))
        gradient.setColorAt(1, QColor('#4972f9'))
        p.fillRect(rect, gradient)
        p.setPen(QPen(QColor(168, 208, 255, 44), 1))
        for i in range(15):
            line = QPainterPath()
            line.moveTo(-12, h*.74 + i*6)
            line.cubicTo(w*.32, h*.63+i*6, w*.68, h*1.55-i*6, w+10, h*.34+i*4)
            p.drawPath(line)
        def text(label, x, y, width, size, color, bold=False, align=Qt.AlignLeft):
            font = QFont('Microsoft YaHei UI')
            font.setPixelSize(size)
            font.setBold(bold)
            p.setFont(font)
            p.setPen(QColor(color))
            p.drawText(QRectF(x, y, width, size+13), align | Qt.AlignVCenter,
                       p.fontMetrics().elidedText(label, Qt.ElideRight, max(1, int(width))))
        text(self.title, 22, 14, w-44, 15, 'white', True)
        ring = QRectF(26, 55, 76, 76)
        p.setPen(QPen(QColor(255, 255, 255, 53), 7))
        p.drawEllipse(ring)
        if self.percent:
            p.setPen(QPen(QColor('#89f1d8'), 7, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(ring, 90*16, round(-57.6*self.percent))
        text(f'{self.percent}%', 22, 77, 84, 19, 'white', True, Qt.AlignCenter)
        text(self.step, 125, 61, w-139, 16, 'white', True)
        text(self.caption, 125, 90, w-139, 12, '#dae6ff')
        p.end()
