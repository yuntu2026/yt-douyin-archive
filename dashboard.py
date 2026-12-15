"""Native dashboard for the persistent video ingestion queue."""
import sys
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import Qt, QTimer, QUrl, QSize, QLockFile, QStandardPaths
from PySide6.QtGui import QIcon, QPixmap, QFont, QDesktopServices, QKeySequence, QShortcut, QColor
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QVBoxLayout, QLabel, QLineEdit,
    QMainWindow, QPlainTextEdit, QPushButton, QProgressBar, QTableWidget, QTableWidgetItem,
    QHeaderView, QWidget, QSizePolicy, QMessageBox, QAbstractItemView)

import app
import batch
from visuals import BLUE, MARK, Gauge, icon, crop_image

STAGES = {'collect': '采集视频', 'transcribe': '本机转写', 'write': '写入飞书'}
STATE = {'queued': ('等待中', '#9a630c', '#fff6dc'), 'running': ('处理中', BLUE, '#edf2ff'),
         'success': ('已写入', '#057b5c', '#dff7ef'), 'failed': ('失败', '#c04253', '#ffebef'),
         'local': ('仅本地', '#62738b', '#eef2f8')}
STYLE = '''
QWidget { font-family: "Microsoft YaHei UI"; font-size: 13px; color: #182338; }
QMainWindow, QWidget#body { background: #f4f6fb; }
QFrame#sidebar {background: #ffffff; border-right: 1px solid #e4e9f1;}
QFrame#card {background: white; border: 1px solid #e3e8f2; border-radius: 16px;}
QPushButton {border: none; background:transparent; padding:6px 10px; font-weight: 500; border-radius: 8px; color:#526079;}
QPushButton:hover {color: #294ccd; background:#f1f5ff;}
QPushButton:pressed {background:#dae3ff;}
QPushButton#nav {text-align:left; padding: 11px 14px; font-size:14px;}
QPushButton#nav:checked {color:#3157df; background:#eaf0ff; font-weight:700;}
QPushButton#primary {background:#385beb; color:white; font-weight:700; padding:8px 18px; border-radius:9px;}
QPushButton#primary:hover {background:#2448d6;}
QPushButton#primary:pressed {background:#1738b7;}
QPushButton#primary:disabled {background:#bac6e1;}
QPlainTextEdit {border: 1px solid #dce3f0; border-radius:9px; background:#f8faff; padding:6px 9px; selection-background-color:#385beb;}
QPlainTextEdit:focus, QLineEdit:focus {border:1px solid #8199f5; background:white;}
QLineEdit {background: #f8f9fc; border:1px solid #e1e6ef; border-radius:8px; padding:5px 8px;}
QTableWidget {background:white; border:none; outline:none; border-bottom:1px solid #f0f2f6;}
QTableWidget::item {padding: 0 8px; border-bottom:1px solid #eff1f6;}
QTableWidget::item:hover {background:#f7faff;}
QTableWidget::item:selected {color:#24385c; background:#ecf2ff;}
QHeaderView::section {border:none; background:#f7f9fc; padding:8px; color:#6c7990; font-weight:500; font-size:12px;}
QTableCornerButton::section {border:none;}
QScrollBar:vertical {border:none; width:8px; background:transparent;}
QScrollBar::handle:vertical {background:#cbd4e4; border-radius:4px; min-height:26px;}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {height:0;}
QProgressBar {border:0; background:#e9eef7; border-radius:3px;}
QProgressBar::chunk {background:#385beb; border-radius:3px;}
QToolTip {background:#182338; color:white; padding:6px; border:0;}
'''


def box(widget=None, vertical=False, pad=0, spacing=0):
    layout = (QVBoxLayout if vertical else QHBoxLayout)(widget)
    layout.setContentsMargins(*(pad if isinstance(pad, tuple) else (pad,)*4))
    layout.setSpacing(spacing)
    return layout


def label(text, size=13, color='#182338', weight=400):
    item = QLabel(text)
    item.setTextFormat(Qt.PlainText)
    item.setStyleSheet(f'color:{color};font-size:{size}px;font-weight:{weight};background:transparent;')
    return item


def button(text, callback, glyph=None, name='', color='#64738c'):
    widget = QPushButton(text)
    widget.setObjectName(name)
    widget.setCursor(Qt.PointingHandCursor)
    if glyph:
        widget.setIcon(icon(glyph, color))
        widget.setIconSize(QSize(18, 18))
    widget.clicked.connect(callback)
    return widget


def card():
    panel = QFrame()
    panel.setObjectName('card')
    return panel


class Board(QMainWindow):
    def __init__(self, engine):
        super().__init__()
        self.engine = engine
        self.items, self.filtered = [], []
        self.nav, self.totals = {}, {}
        self.mode, self.page = 'all', 0
        self.page_size = 40
        self.images, self.requests = {}, set()
        self.network = QNetworkAccessManager(self)
        self.thumb_dir = app.DATA / 'thumbnails'
        self.thumb_dir.mkdir(exist_ok=True, parents=True)
        self.setWindowTitle('云途抖音入库工具')
        self.setWindowIcon(QIcon(MARK))
        self.setMinimumSize(960, 660)
        area = self.screen().availableGeometry()
        self.resize(min(1290, int(area.width()*.9)), min(880, int(area.height()*.9)))
        self.move(area.center() - self.rect().center())
        root = QWidget(objectName='body')
        self.setCentralWidget(root)
        row = box(root)
        row.addWidget(self.sidebar())
        main = box(vertical=True, pad=(28, 21, 28, 22), spacing=16)
        row.addLayout(main, 1)
        header = box()
        self.heading = label('入库看板', 25, weight=700)
        header.addWidget(self.heading)
        header.addStretch()
        header.addWidget(label(date.today().strftime('%Y 年 %m 月 %d 日'), 13, '#738098'))
        main.addLayout(header)
        self.metrics = box(spacing=14)
        for key, title, glyph, color, surface in (
            ('total','累计任务','video',BLUE,'#eaf0ff'), ('active','待处理','timer','#bd7e19','#fff3db'),
            ('success','写入成功','circle','#0c9976','#dcf8ef'), ('failed','处理失败','error','#e45366','#ffe9ed')):
            panel = card()
            panel.setFixedHeight(87)
            layout = box(panel, pad=(16,8,15,8), spacing=12)
            stamp = QLabel()
            stamp.setFixedSize(39,39)
            stamp.setAlignment(Qt.AlignCenter)
            stamp.setPixmap(icon(glyph, color, 22).pixmap(22,22))
            stamp.setStyleSheet(f'background:{surface};border-radius:12px;')
            layout.addWidget(stamp)
            stack = box(vertical=True)
            stack.addStretch()
            stack.addWidget(label(title, 12, '#66758c'))
            self.totals[key] = label('0', 24, weight=700)
            stack.addWidget(self.totals[key])
            stack.addStretch()
            layout.addLayout(stack,1)
            self.metrics.addWidget(panel,1)
        main.addLayout(self.metrics)
        self.composer = QWidget()
        compose = box(self.composer, spacing=15)
        self.composer.setFixedHeight(182)
        entry = card()
        inside = box(entry, True, (18,13,18,12), 7)
        head = box()
        head.addWidget(label('批量添加视频', 15, weight=700))
        head.addStretch()
        head.addWidget(button('粘贴剪贴板', self.paste, 'paste', color=BLUE))
        head.addWidget(button('清空', self.clear))
        inside.addLayout(head)
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText('粘贴多个抖音链接或整段分享文案，建议每条占一行…')
        self.input.setTabChangesFocus(True)
        self.input.setAccessibleName('批量抖音链接或分享文案')
        self.input.textChanged.connect(self.preview)
        inside.addWidget(self.input, 1)
        bottom = box()
        self.hint = label('自动去重   ·   Ctrl + Enter 提交', 12, '#748098')
        self.hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        bottom.addWidget(self.hint, 1)
        self.send = button(' 写入飞书', self.submit, 'send', 'primary', 'white')
        bottom.addWidget(self.send)
        inside.addLayout(bottom)
        compose.addWidget(entry, 7)
        self.gauge = Gauge()
        compose.addWidget(self.gauge, 4)
        main.addWidget(self.composer)
        self.listcard = card()
        main.addWidget(self.listcard, 1)
        self.build_list()
        self.shortcut = QShortcut(QKeySequence('Ctrl+Return'), self)
        self.shortcut.activated.connect(self.submit)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(500)
        self.select('all')
        self.refresh(force=True)
        self.input.setFocus()

    def sidebar(self):
        rail = QFrame(objectName='sidebar')
        rail.setFixedWidth(183)
        layer = box(rail, True, (14,24,14,17), 6)
        brand = box(pad=(6,0,0,0), spacing=9)
        logo = QLabel()
        logo.setPixmap(QIcon(MARK).pixmap(39,39))
        brand.addWidget(logo)
        wordmark = box(vertical=True, spacing=1)
        wordmark.addWidget(label('云途', 19, weight=700))
        wordmark.addWidget(label('抖音入库工具', 12, '#65758d', 600))
        brand.addLayout(wordmark)
        brand.addStretch()
        layer.addLayout(brand)
        layer.addSpacing(32)
        for key, text, glyph in [('all','入库看板','grid'),('history','全部历史','clock'),('success','写入成功','circle'),
                                  ('failed','处理失败','error'),('local','仅保存在本机','local')]:
            item = button('  '+text, lambda checked=False,k=key: self.select(k), glyph, 'nav')
            item.setCheckable(True)
            self.nav[key] = (item, text, glyph)
            layer.addWidget(item)
        layer.addStretch()
        layer.addWidget(button('  首次配置', self.settings, 'local', 'nav'))
        layer.addWidget(button('  关于与许可', self.about, 'circle', 'nav'))
        layer.addWidget(button('  打开数据目录', lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(app.DATA))), 'folder', 'nav'))
        layer.addSpacing(7)
        layer.addWidget(label('  音频与转写保存在本机', 11, '#79869c'))
        return rail

    def build_list(self):
        layer = box(self.listcard, True, (15,10,15,7), 6)
        toolbar = box(spacing=8)
        self.list_heading = label('任务记录', 16, weight=700)
        toolbar.addWidget(self.list_heading)
        self.count = label('',12,'#79869c')
        toolbar.addWidget(self.count)
        toolbar.addStretch()
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icon('search'), QLineEdit.LeadingPosition)
        self.search.setPlaceholderText('搜索标题、作者或 ID')
        self.search.setFixedWidth(207)
        self.search.textChanged.connect(self.filter_changed)
        toolbar.addWidget(self.search)
        layer.addLayout(toolbar)
        self.table = QTableWidget(0,5)
        table = self.table
        table.setHorizontalHeaderLabels(['视频 / 作者','处理状态','进度','添加时间','操作'])
        header = table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setSectionResizeMode(0,QHeaderView.Stretch)
        header.setMinimumSectionSize(66)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(67)
        table.setShowGrid(False)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        table.cellDoubleClicked.connect(lambda r,c: self.show_details(self.visible[r]))
        layer.addWidget(table,1)
        self.empty = label('还没有记录，粘贴链接开始吧。',14,'#71829b')
        self.empty.setAlignment(Qt.AlignCenter)
        layer.addWidget(self.empty,1)
        foot = box()
        self.note = label('双击任意记录查看详情',12,'#78859a')
        self.note.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        foot.addWidget(self.note,1)
        self.previous = button('上一页', lambda: self.turn(-1))
        self.page_text = label('',12,'#738098')
        self.next = button('下一页', lambda: self.turn(1))
        for item in (self.previous, self.page_text, self.next):
            foot.addWidget(item)
        layer.addLayout(foot)
        self.visible = []

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self,'table'):
            return
        compact = self.width()<1120
        self.table.setColumnHidden(3, compact)
        for i, width in enumerate([108, 126, 145, 130],1):
            self.table.setColumnWidth(i, width)
        self.composer.setFixedHeight(165 if self.height()<740 else 182)
        QTimer.singleShot(0, self.redraw)

    def paste(self):
        text = QApplication.clipboard().text().strip()
        if text:
            self.input.appendPlainText(text)
            self.input.setFocus()
        else:
            self.hint.setText('剪贴板里还没有文字')

    def clear(self):
        self.input.clear()
        self.input.setFocus()

    def preview(self):
        text = self.input.toPlainText().strip()
        count = len(batch.extract_links(text)) if text else 0
        self.hint.setText(f'识别到 {count} 条链接  ·  重复链接只处理一次' if count else
                          '未找到抖音链接，请检查文案' if text else '自动去重   ·   Ctrl + Enter 提交')
        self.send.setText(f' 写入飞书  ({count})' if count else ' 写入飞书')

    def settings(self):
        from setup_ui import open_settings
        if open_settings(self):
            self.hint.setText('已保存本机配置')

    def about(self):
        dialog = QMessageBox(self)
        dialog.setWindowTitle('关于与许可')
        dialog.setText('云途抖音入库工具   1.0.0')
        dialog.setInformativeText('© 2026 云途 · 非商业源码许可\n个人学习、研究和非商业使用免费。商业使用请先取得书面授权。\n第三方组件遵循各自许可。')
        view = dialog.addButton('查看许可', QMessageBox.ActionRole)
        dialog.addButton('关闭', QMessageBox.AcceptRole)
        dialog.exec()
        if dialog.clickedButton() == view:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(app.ROOT / 'LICENSE.txt')))

    def submit(self):
        if self.mode != 'all':
            return
        try:
            count = self.engine.submit(self.input.toPlainText())
        except Exception as exc:
            self.hint.setText(app.error_message(exc))
            return
        if not count:
            self.hint.setText('没有可添加的新链接，请检查输入或队列')
            self.input.setFocus()
            return
        self.input.clear()
        self.hint.setText(f'已添加 {count} 条任务，按顺序自动处理')
        self.search.clear()
        self.page = 0
        self.refresh(True)

    def select(self, mode):
        self.mode = mode
        for key,(item, text, glyph) in self.nav.items():
            item.setChecked(key==mode)
            item.setIcon(icon(glyph, BLUE if key==mode else '#6c7b93'))
        self.heading.setText(self.nav[mode][1])
        self.composer.setVisible(mode=='all')
        self.search.clear()
        self.filter_changed()

    def filter_changed(self):
        self.page = 0
        self.redraw()

    def turn(self, delta):
        self.page += delta
        self.redraw()

    def refresh(self, force=False):
        items = self.engine.snapshot()
        if items == self.items and not force:
            return
        self.items = items
        active = [i for i in items if i['status'] in ('running','queued')]
        for name, counter in self.totals.items():
            value = len(items) if name=='total' else len(active) if name=='active' else sum(i['status']==name for i in items)
            counter.setText(str(value))
        self.progress(active)
        self.redraw()

    def progress(self, active):
        current = next((i for i in active if i['status']=='running'),None)
        last = current or (active[-1] if active else next((i for i in self.items if i['batch']!='history'),None))
        g = self.gauge
        if not last and self.items:
            complete = sum(i['status']=='success' for i in self.items)
            g.title = '本机视频归档'
            g.percent = int(100*complete/len(self.items))
            g.step = f'{complete} 条已写入飞书'
            g.caption = f'另有 {len(self.items)-complete} 条仅保存在本机'
            g.update()
        if last:
            group = [i for i in self.items if i['batch']==last['batch']]
            done = sum(i['status'] in ('success','failed','local') for i in group)
            errors = sum(i['status']=='failed' for i in group)
            g.percent = int((100*done + sum(i['progress'] for i in group if i['status']=='running')) / len(group))
            g.title = '当前批次' if active else '最近批次'
            g.step = STAGES.get(current['stage'], '正在处理') if current else '等待开始' if active else '处理结束' if errors else '处理完成'
            g.caption = f'{done} / {len(group)} 已处理' + (f' · {errors} 失败' if errors else '')
            g.setToolTip(last.get('message') or g.caption)
            g.setAccessibleDescription(f'{g.percent}% {g.step} {g.caption}')
            g.update()
        self.note.setText(current['message'] if current else '双击任意记录查看详情')
        self.note.setToolTip(self.note.text())

    def redraw(self):
        search = self.search.text().strip().lower()
        filtered = [i for i in self.items if (self.mode in ('all','history') or i['status']==self.mode)
                    and search in ' '.join(str(i.get(k) or '') for k in ('title','author','url','video_id','message')).lower()]
        if self.mode=='all':
            filtered.sort(key=lambda i: (0 if i['status']=='running' else 1 if i['status']=='queued' else 2,
                                         i['id'] if i['status']=='queued' else -i['id']))
        pages = max(1, (len(filtered)+self.page_size-1)//self.page_size)
        self.page = max(0, min(pages-1, self.page))
        self.visible = filtered[self.page*self.page_size:(self.page+1)*self.page_size]
        self.page_text.setText(f'{self.page+1} / {pages}')
        self.previous.setEnabled(self.page>0)
        self.next.setEnabled(self.page<pages-1)
        for item in (self.previous, self.page_text,self.next):
            item.setVisible(pages>1)
        self.count.setText(f'{len(filtered)} 条')
        self.empty.setText('没有匹配的记录' if search else '暂无失败记录' if self.mode=='failed' else '暂无记录')
        self.empty.setVisible(not filtered)
        self.table.setVisible(bool(filtered))
        scroll = self.table.verticalScrollBar().value()
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(0)
        self.table.setRowCount(len(self.visible))
        for r,item in enumerate(self.visible):
            self.render_row(r, item)
        self.table.verticalScrollBar().setValue(scroll)
        self.table.setUpdatesEnabled(True)

    def render_row(self, r, item):
        table = self.table
        status = item['status']
        title = item.get('title') or item.get('url') or '等待获取视频信息'
        info = QWidget()
        line = box(info,pad=(7,4,6,4),spacing=11)
        cover = QLabel()
        cover.setFixedSize(54,44)
        cover.setAlignment(Qt.AlignCenter)
        cover.setStyleSheet('background:#eaf0fd; border-radius:7px;')
        cover.setPixmap(icon('video','#6985bd',23).pixmap(23,23))
        self.thumbnail(item, cover)
        line.addWidget(cover)
        lines = box(vertical=True,spacing=3)
        limit = max(75, table.columnWidth(0)-81)
        for text, size, color, weight in [(title,13,'#192844',600),
               (item.get('author') or item.get('video_id') or '等待解析',12,'#75849a',400)]:
            name = label('',size,color,weight)
            name.setText(name.fontMetrics().elidedText(text.replace('\n',' '), Qt.ElideRight, limit))
            name.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
            name.setToolTip(text)
            lines.addWidget(name)
        line.addLayout(lines,1)
        table.setCellWidget(r,0,info)
        caption, color, tint = STATE[status]
        if status=='running':
            caption = STAGES.get(item['stage'], caption)
        if status=='failed':
            caption = {'collect':'采集失败','transcribe':'转写失败','write':'写入失败'}.get(item['stage'],caption)
        chip = label(caption)
        chip.setStyleSheet(f'color:{color};background:{tint};border-radius:7px;padding:4px 9px;font-size:12px;font-weight:600;')
        chip.setToolTip(item.get('message') or '')
        state = QWidget()
        chips = box(state,pad=(6,0,0,0))
        chips.addWidget(chip,0,Qt.AlignVCenter)
        chips.addStretch()
        table.setCellWidget(r,1,state)
        task = QWidget()
        barline = box(task,pad=(7,0,6,0),spacing=7)
        meter = QProgressBar()
        meter.setTextVisible(False)
        meter.setFixedHeight(6)
        pct = min(100,max(0,int(item.get('progress') or 0)))
        meter.setValue(pct)
        meter.setStyleSheet(f'QProgressBar::chunk{{background:{color};border-radius:3px;}}')
        barline.addWidget(meter,1)
        barline.addWidget(label(f'{pct}%' if status!='local' else '本地',11,'#62718a'))
        task.setToolTip(item.get('message') or '')
        table.setCellWidget(r,2,task)
        stamp = QTableWidgetItem(str(item.get('created_at',''))[5:16])
        stamp.setToolTip(str(item.get('created_at','')))
        stamp.setForeground(QColor('#64738b'))
        table.setItem(r,3,stamp)
        ops = QWidget()
        actions = box(ops,spacing=1)
        show = button('详情',lambda checked=False, i=item: self.show_details(i))
        show.setStyleSheet('color:#355ae2;')
        actions.addWidget(show)
        if status in ('failed','local'):
            actions.addWidget(button('重试' if status=='failed' else '入库',lambda checked=False, i=item: self.retry(i)))
        actions.addStretch()
        table.setCellWidget(r,4,ops)

    def retry(self, item):
        try:
            result = self.engine.retry(item['id'])
        except Exception as exc:
            QMessageBox.warning(self,'无法添加任务',app.error_message(exc))
            return
        if result:
            self.select('all')
            self.refresh(True)
            self.hint.setText('已加入处理队列')
        else:
            self.note.setText('此任务已在队列中，或暂时不能重试')

    def show_details(self, item):
        from detail_panel import DetailDialog
        DetailDialog(item, self.engine.detail(item['id']), self).exec()

    def thumbnail(self, item, target):
        key = str(item.get('video_id') or '')
        if not key.isdecimal():
            return
        dest = self.thumb_dir / f'{key}.jpg'
        if key not in self.images and dest.is_file():
            self.images[key] = crop_image(QPixmap(str(dest)))
        if key in self.images:
            target.setPixmap(self.images[key])
            return
        url = item.get('cover_url') or ''
        parts = urlsplit(url)
        if key in self.requests or parts.scheme!='https' or not (parts.hostname or '').endswith('.douyinpic.com'):
            return
        self.requests.add(key)
        request = QNetworkRequest(QUrl(url))
        request.setTransferTimeout(10000)
        request.setAttribute(QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.ManualRedirectPolicy)
        reply = self.network.get(request)
        reply.downloadProgress.connect(lambda received,total: reply.abort() if received>5_000_000 else None)
        def ready():
            pm = QPixmap()
            if not reply.error().value and pm.loadFromData(reply.readAll()) and not pm.isNull():
                pm.scaled(240,240,Qt.KeepAspectRatio,Qt.SmoothTransformation).save(str(dest),'JPG',88)
                self.images[key] = crop_image(pm)
                QTimer.singleShot(0,self.redraw)
            reply.deleteLater()
        reply.finished.connect(ready)

    def closeEvent(self, event):
        if any(row['status']=='running' for row in self.engine.snapshot()):
            self.note.setText('任务正在处理，完成后即可关闭。可先最小化窗口。')
            self.showMinimized()
            event.ignore()
            return
        self.timer.stop()
        self.engine.close()
        event.accept()


def launch():
    gui = QApplication.instance() or QApplication(sys.argv)
    gui.setStyle('Fusion')
    gui.setStyleSheet(STYLE)
    gui.setWindowIcon(QIcon(MARK))
    app.DATA.mkdir(exist_ok=True, parents=True)
    lock = QLockFile(str(app.DATA/'dashboard.lock'))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        QMessageBox.information(None,'云途抖音入库工具','看板已打开，请从任务栏切换到现有窗口。')
        return
    try:
        window = Board(batch.Engine())
        window.show()
        if not app.LOCAL.exists():
            QTimer.singleShot(180, window.settings)
        gui.exec()
    except Exception as exc:
        QMessageBox.critical(None,'启动未完成',app.error_message(exc))
    finally:
        lock.unlock()
