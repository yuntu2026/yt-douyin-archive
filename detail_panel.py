"""Native, read-only detail dialog for a locally processed Douyin video."""
from datetime import datetime
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QProgressBar, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)


_STATES = {
    'queued': ('等待处理', 'neutral'), 'running': ('正在处理', 'blue'),
    'success': ('已写入飞书', 'mint'), 'failed': ('处理失败', 'rose'),
    'local': ('仅保存在本机', 'neutral'),
}
_STAGES = {'collect': '采集视频', 'transcribe': '本机转写', 'write': '写入飞书'}
_STYLE = """
QDialog#VideoDetail, QWidget#DetailBody { background: #F5F7FB; }
QDialog#VideoDetail { font: 14px 'Microsoft YaHei UI'; color: #182338; }
QLabel { background: transparent; color: #182338; }
QLabel[role='eyebrow'] { color: #385BEB; font-size: 12px; font-weight: 700; }
QLabel[role='title'] { font-size: 25px; font-weight: 700; }
QLabel[role='heading'] { font-size: 16px; font-weight: 700; }
QLabel[role='muted'] { color: #556680; font-size: 13px; }
QLabel[role='small'] { color: #556680; font-size: 12px; }
QLabel[role='stat'] { font-size: 19px; font-weight: 700; }
QLabel[role='reading'] { font-size: 14px; }
QLabel[role='error'] { color: #9A344B; }
QLabel[tone] { border-radius: 10px; padding: 4px 10px; font-size: 12px; font-weight: 700; }
QLabel[tone='neutral'] { background: #EDF1F7; color: #455873; }
QLabel[tone='blue'] { background: #EAF0FF; color: #2447BD; }
QLabel[tone='mint'] { background: #DEF5EB; color: #17634E; }
QLabel[tone='rose'] { background: #FCEAED; color: #9A344B; }
QFrame#DetailCard { background: white; border: 1px solid #E0E7F1; border-radius: 13px; }
QFrame#DetailStat { background: #F5F7FB; border: 1px solid #ECF0F6; border-radius: 8px; }
QFrame#DetailRule { background: #E7EDF5; max-height: 1px; }
QPushButton { color: #2447BD; background: #EDF2FF; border: 1px solid #DDE6FF;
              border-radius: 7px; padding: 6px 11px; font-weight: 600; }
QPushButton:hover { background: #DFE7FF; }
QPushButton:pressed { background: #D0DCFF; }
QPushButton:focus { border: 1px solid #385BEB; }
QPushButton:disabled { color: #7788A1; background: #F3F5F9; border-color: #E6ECF4; }
QPushButton#DetailClose { background: #385BEB; color: white; border-color: #385BEB; min-width: 66px; }
QPushButton#DetailClose:hover { background: #294BCC; }
QPushButton#DetailClose:focus { border: 1px solid #182338; }
QScrollArea#DetailScroll { border: 0; background: #F5F7FB; }
QScrollBar:vertical { background: #EDF1F7; width: 9px; margin: 4px 0; border-radius: 4px; }
QScrollBar::handle:vertical { background: #C5D1E3; min-height: 26px; border-radius: 4px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QProgressBar { border: 0; border-radius: 4px; background: #EAF0F8; max-height: 8px; }
QProgressBar::chunk { border-radius: 4px; background: #385BEB; }
"""


def _first(mapping, *keys):
    for key in keys:
        value = mapping.get(key)
        if value is not None and (not isinstance(value, str) or value.strip()):
            return value
    return None


def _txt(value, empty=''):
    if value is None or isinstance(value, (dict, list, bool)):
        return empty
    return str(value) if str(value).strip() else empty


def _number(value):
    if value is None or isinstance(value, bool):
        return '—'
    try:
        number = Decimal(str(value))
        if not number.is_finite() or abs(number) >= Decimal('1e30') or (number and number.adjusted() < -6):
            return '—'
        if number == number.to_integral_value():
            return format(number, ',.0f')
        return format(number, ',.2f').rstrip('0').rstrip('.')
    except (InvalidOperation, ValueError):
        return '—'


def _time(value):
    if value is None or value == '':
        return ''
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            stamp = value / 1000 if abs(value) >= 100_000_000_000 else value
            return datetime.fromtimestamp(stamp).astimezone().isoformat(sep=' ', timespec='seconds')
        stamp = datetime.fromisoformat(str(value))
        return stamp.isoformat(sep=' ', timespec='seconds') if 'T' in str(value) or ' ' in str(value) else str(value)
    except (OverflowError, ValueError, OSError):
        return _txt(value)


def _web(value):
    url = QUrl(_txt(value).strip(), QUrl.ParsingMode.StrictMode)
    return url if url.isValid() and url.scheme() in ('https', 'http') and url.host() and not url.userInfo() else None


class DetailDialog(QDialog):
    """Build a video detail view from a queue item and optional merged result data."""

    def __init__(self, item: dict, data: dict, parent=None):
        super().__init__(parent)
        self.item = item if isinstance(item, dict) else {}
        self.data = data if isinstance(data, dict) else {}
        self.setObjectName('VideoDetail')
        self.setWindowTitle('视频详情')
        self.setStyleSheet(_STYLE)
        self.setSizeGripEnabled(True)

        outer = QVBoxLayout(self)
        outer.setSpacing(0)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setObjectName('DetailScroll')
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName('DetailBody')
        self.sections = QVBoxLayout(body)
        self.sections.setContentsMargins(20, 20, 20, 20)
        self.sections.setSpacing(13)
        scroll.setWidget(body)
        self.scroll = scroll
        outer.addWidget(scroll, 1)

        self._header()
        self._metrics()
        self._paragraph('作品描述', _txt(self._value('description')), '暂无作品描述。')
        self._transcript()
        self._status()
        self.sections.addStretch()

        rule = QFrame()
        rule.setObjectName('DetailRule')
        rule.setFixedHeight(1)
        outer.addWidget(rule)
        footer = QWidget()
        footer.setStyleSheet('background: #FFFFFF;')
        controls = QHBoxLayout(footer)
        controls.setContentsMargins(20, 10, 20, 10)
        controls.addWidget(self._label('详情仅供查看，原文可复制。', 'small'), 1)
        close = self._button('关闭', self.accept)
        close.setObjectName('DetailClose')
        controls.addWidget(close)
        outer.addWidget(footer)

        owning_window = parent.windowHandle() if parent is not None else None
        screen = owning_window.screen() if owning_window is not None else None
        screen = screen or self.screen() or QGuiApplication.primaryScreen()
        available = screen.availableGeometry() if screen else None
        if available is not None:
            self.setMinimumSize(min(420, max(260, available.width() - 40)), min(420, max(250, available.height() - 64)))
            self.resize(min(680, max(260, available.width() - 40)), min(740, max(250, available.height() - 64)))
            if parent is None:
                self.move(available.center() - self.rect().center())
        else:
            self.resize(680, 740)

    def _value(self, *keys):
        value = _first(self.data, *keys)
        return _first(self.item, *keys) if value is None else value

    @staticmethod
    def _label(text, role='', selectable=False):
        label = QLabel()
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setText(text)
        label.setProperty('role', role)
        label.setWordWrap(True)
        policy = QSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        label.setSizePolicy(policy)
        if selectable:
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse |
                                          Qt.TextInteractionFlag.TextSelectableByKeyboard)
            label.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        return label

    @staticmethod
    def _button(label, handler):
        button = QPushButton(label)
        button.setAutoDefault(False)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(handler)
        return button

    @staticmethod
    def _hbox(parent=None):
        row = QHBoxLayout(parent) if parent is not None else QHBoxLayout()
        row.setSpacing(8)
        return row

    def _card(self):
        frame = QFrame()
        frame.setObjectName('DetailCard')
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)
        self.sections.addWidget(frame)
        return layout

    def _heading(self, title, layout):
        row = self._hbox()
        row.addWidget(self._label(title, 'heading'), 1)
        layout.addLayout(row)
        return row

    def _state(self):
        key = _txt(_first(self.item, 'status')).lower()
        if not key and self._value('record_id'):
            key = 'success'
        return key, _STATES.get(key, ('未记录状态', 'neutral'))

    def _open(self, url):
        if not QDesktopServices.openUrl(url):
            self.link_feedback.setText('无法打开浏览器，可复制下方显示的链接。')
            self.link_feedback.show()

    def _header(self):
        card = self._card()
        head = self._hbox()
        head.addWidget(self._label('抖音入库  /  视频详情', 'eyebrow'), 1)
        _, (state, tone) = self._state()
        badge = self._label(state)
        badge.setProperty('tone', tone)
        badge.setWordWrap(False)
        badge.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        head.addWidget(badge)
        card.addLayout(head)
        card.addWidget(self._label(_txt(self._value('title'), '未命名视频'), 'title', True))
        author = _txt(self._value('author', 'channel', 'uploader'), '未知作者')
        video = _txt(self._value('video_id'))
        published = _time(self._value('published_at'))
        duration = _number(self._value('duration'))
        meta = [author]
        if video:
            meta.append('视频 ID ' + video)
        if duration != '—':
            meta.append(duration + ' 秒')
        if published:
            meta.append('发布于 ' + published)
        card.addWidget(self._label('  ·  '.join(meta), 'muted', True))
        source = _web(self._value('url', 'share_url', 'webpage_url'))
        record = _web(self._value('record_url'))
        links = self._hbox()
        for title, url in (('打开原视频', source), ('打开飞书记录', record)):
            button = self._button(title, lambda checked=False, u=url: self._open(u))
            button.setEnabled(url is not None)
            button.setToolTip(url.toString() if url is not None else '暂无可打开的链接')
            links.addWidget(button)
        links.addStretch()
        card.addLayout(links)
        if source is not None:
            card.addWidget(self._label(source.toString(), 'small', True))
        if record is not None:
            card.addWidget(self._label(record.toString(), 'small', True))
        self.link_feedback = self._label('', 'error')
        self.link_feedback.hide()
        card.addWidget(self.link_feedback)

    def _metrics(self):
        card = self._card()
        self._heading('互动数据', card)
        grid = QGridLayout()
        grid.setHorizontalSpacing(7)
        grid.setVerticalSpacing(7)
        for index, (caption, keys) in enumerate((('点赞', ('like_count',)), ('评论', ('comment_count',)),
                                                ('收藏', ('save_count', 'collect_count')), ('分享', ('share_count', 'repost_count')),
                                                ('播放', ('view_count', 'play_count')))):
            tile = QFrame()
            tile.setObjectName('DetailStat')
            tilebox = QVBoxLayout(tile)
            tilebox.setContentsMargins(9, 7, 9, 7)
            tilebox.setSpacing(2)
            tilebox.addWidget(self._label(caption, 'small'))
            metric = self._label(_number(self._value(*keys)), 'stat', True)
            tilebox.addWidget(metric)
            grid.addWidget(tile, 0, index)
            grid.setColumnStretch(index, 1)
        card.addLayout(grid)
        card.addWidget(self._label('— 表示未取得数据；0 保留采集接口原值。', 'small'))

    def _paragraph(self, title, text, empty):
        card = self._card()
        self._heading(title, card)
        card.addWidget(self._label(text or empty, 'reading' if text else 'muted', bool(text)))

    def _transcript(self):
        card = self._card()
        header = self._heading('视频原文', card)
        raw = self.data.get('视频原文')
        if raw is None:
            raw = self._value('transcript')
        text = _txt(raw)
        copy = self._button('复制完整原文', lambda: self._copy(text, copy))
        header.addWidget(copy)
        copy.setEnabled(bool(text))
        empty = '未识别到语音，视频原文为空。' if self._value('transcription_status') == 'no_speech' else '暂无转写原文。'
        if text:
            card.addWidget(self._label(f'{len(text):,} 字符  ·  可选择文本', 'small'))
        card.addWidget(self._label(text or empty, 'reading' if text else 'muted', bool(text)))

    @staticmethod
    def _copy(text, button):
        QGuiApplication.clipboard().setText(text)
        button.setText('已复制完整原文')

    def _status(self):
        card = self._card()
        self._heading('处理状态', card)
        key, (state, _) = self._state()
        stage = _txt(_first(self.item, 'stage'))
        raw = _first(self.item, 'progress')
        try:
            progress = max(0, min(100, int(float(raw))))
        except (TypeError, OverflowError, ValueError):
            progress = None
        parts = [state]
        if stage:
            parts.append(_STAGES.get(stage, stage))
        if progress is not None:
            parts.append(f'{progress}%')
        card.addWidget(self._label('  ·  '.join(parts), 'muted', True))
        if progress is not None:
            bar = QProgressBar()
            bar.setAccessibleName('处理进度')
            bar.setRange(0, 100)
            bar.setValue(progress)
            bar.setTextVisible(False)
            card.addWidget(bar)
        for label, value in (
            ('任务创建', _time(_first(self.item, 'created_at'))),
            ('采集时间', _time(self._value('collected_at'))),
            ('更新 / 完成', _time(self._value('finished_at', 'updated_at', 'completed_at'))),
            ('飞书记录 ID', _txt(self._value('record_id'))),
        ):
            if value:
                card.addWidget(self._label(f'{label}：{value}', 'small', True))
        message = _txt(_first(self.item, 'message'))
        error = _txt(_first(self.item, 'error', 'error_message') or _first(self.data, 'error', 'error_message'))
        if message and message != error:
            card.addWidget(self._label(message, 'error' if key == 'failed' else 'muted', True))
        if error:
            card.addWidget(self._label(f'错误信息：{error}', 'error', True))
        elif key == 'failed' and not message:
            card.addWidget(self._label('未提供具体错误信息。', 'error'))
