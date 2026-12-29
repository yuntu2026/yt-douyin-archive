"""Native workspace for author and video imports."""
import sys

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QIcon, QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QButtonGroup, QCheckBox, QFrame, QHeaderView,
    QLabel, QLineEdit, QMainWindow, QMessageBox, QProgressBar, QSizePolicy,
    QTableWidget, QWidget,
)

import app
import auto_pipeline
from theme import STYLE, ACCENT, MUTED, box, button, label
from visuals import MARK, icon

STAGES = dict(detail='读取详情', audio='下载音频', asr='本机转写', cover='上传封面',
              feishu='写入飞书', counts='更新数据', dedupe='查重', cleanup='清理文件')
STATES = dict(pending=('等待中', MUTED), running=('处理中', ACCENT),
              success=('已完成', '#286849'), failed=('失败', '#a4382d'))


def active(task):
    return bool(task and task['status'] in auto_pipeline.ACTIVE_TASK)


def open_path(path):
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def flexible(w):
    w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    return w


class AutoBoard(QMainWindow):
    content_schema = True

    def __init__(self, engine):
        super().__init__()
        self.engine = engine
        self.task_id = None
        self.page, self.page_size = 0, 40
        self.rows = []
        self.signature = None
        self.drafts = ['', '']
        self.mode = 0
        self.setWindowTitle('云途抖音入库工具')
        self.setWindowIcon(QIcon(MARK))
        self.setMinimumSize(800, 540)
        area = self.screen().availableGeometry()
        self.resize(min(1180, int(area.width() * .82)), min(820, int(area.height() * .82)))
        self.move(area.center() - self.rect().center())
        root = QWidget(objectName='body')
        self.setCentralWidget(root)
        stack = box(root, True)
        bar = QFrame(objectName='bar')
        header = box(bar, pad=(28, 14, 24, 14), spacing=12)
        owl = QLabel()
        owl.setPixmap(QIcon(MARK).pixmap(36, 36))
        header.addWidget(owl)
        header.addWidget(label('云途抖音入库', 19, '#faf6ed', 700))
        header.addStretch()
        header.addWidget(button(' 飞书表格', self.open_feishu, 'send', 'nav'))
        header.addWidget(button(' 本地文件', lambda: open_path(self.engine.data), 'folder', 'nav'))
        self.configure = button(' 设置', self.settings, 'local', 'nav')
        header.addWidget(self.configure)
        header.addWidget(button('关于', self.about, name='nav'))
        stack.addWidget(bar)
        main = box(vertical=True, pad=(28, 22, 28, 20), spacing=12)
        stack.addLayout(main, 1)
        sources = box(spacing=24)
        self.tabs = QButtonGroup(self)
        for index, title in enumerate(('作者主页', '视频链接')):
            tab = button(title, lambda _, i=index: self.switch(i), name='tab')
            tab.setCheckable(True)
            self.tabs.addButton(tab, index)
            sources.addWidget(tab)
        sources.addStretch()
        main.addLayout(sources)
        controls = box(spacing=12)
        self.input = QLineEdit()
        self.input.setFixedHeight(44)
        self.input.setClearButtonEnabled(True)
        self.input.textChanged.connect(lambda: self.feedback(''))
        self.input.returnPressed.connect(self.start)
        controls.addWidget(self.input, 1)
        self.options = QFrame(objectName='segments')
        choices = box(self.options, pad=4, spacing=2)
        self.quantity = QButtonGroup(self)
        for i, (title, key) in enumerate((('5 条', '5'), ('10 条', '10'), ('全部', 'all'))):
            opt = button(title, lambda: None, name='choice')
            opt.setCheckable(True)
            opt.setProperty('value', key)
            opt.setAccessibleName('采集数量 ' + title)
            opt.setChecked(i == 0)
            self.quantity.addButton(opt, i)
            choices.addWidget(opt)
        self.quantity.button(2).setToolTip('处理该作者当前可访问的所有视频，可能耗时很长。')
        controls.addWidget(self.options)
        self.start_button = button(' 开始入库', self.start, 'send', 'primary', '#faf6ed')
        controls.addWidget(self.start_button)
        main.addLayout(controls)
        details = box(spacing=12)
        self.cleanup = QCheckBox('写入成功后清理音视频')
        self.cleanup.setToolTip('仅删除本次成功作品的临时源文件和音频，保留封面与转写结果。')
        self.hint = flexible(label('', 13, '#a4382d'))
        self.caption = flexible(label('', 13, MUTED))
        details.addWidget(self.caption, 1)
        self.hint.setVisible(False)
        details.addWidget(self.hint, 1)
        self.hint.setText('')
        details.addWidget(self.cleanup)
        main.addLayout(details)
        self.switch(0)
        main.addSpacing(1)

        panel = QFrame(objectName='section')
        layer = box(panel, True, (20, 14, 20, 14), 10)
        main.addWidget(panel, 1)
        title = box(spacing=12)
        self.task_title = label('入库记录', 16, weight=700)
        title.addWidget(self.task_title)
        self.stats = flexible(label('', 13, MUTED))
        title.addWidget(self.stats, 1)
        self.retry_all = button('重试失败项', self.retry, name='link')
        title.addWidget(self.retry_all)
        self.pct = label('', 16, ACCENT, 600)
        title.addWidget(self.pct)
        layer.addLayout(title)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        layer.addWidget(self.progress)
        self.task_note = flexible(label('', 13, MUTED))
        self.task_note.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layer.addWidget(self.task_note)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(['视频 / 作者', '飞书操作', '状态', '处理说明', '操作'])
        h = self.table.horizontalHeader()
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        h.setSectionResizeMode(QHeaderView.Fixed)
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(64)
        self.table.setShowGrid(False)
        self.table.cellDoubleClicked.connect(lambda row, col: self.detail(self.rows[row]))
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layer.addWidget(self.table, 1)
        self.empty = QWidget()
        empty = box(self.empty, True, spacing=10)
        empty.addStretch()
        illustration = QLabel()
        illustration.setPixmap(icon('folder', '#927b66', 44).pixmap(44, 44))
        empty.addWidget(illustration, 0, Qt.AlignCenter)
        self.empty_title = label('', 16, weight=600)
        empty.addWidget(self.empty_title, 0, Qt.AlignCenter)
        self.empty_note = label('', 13, MUTED)
        empty.addWidget(self.empty_note, 0, Qt.AlignCenter)
        empty.addStretch()
        layer.addWidget(self.empty, 1)
        self.footer = QWidget()
        foot = box(self.footer, spacing=12)
        self.page_text = label('', 13, MUTED)
        foot.addWidget(self.page_text)
        foot.addStretch()
        self.previous = button('上一页', lambda: self.turn(-1))
        self.next = button('下一页', lambda: self.turn(1))
        foot.addWidget(self.previous)
        foot.addWidget(self.next)
        layer.addWidget(self.footer)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(700)
        self.refresh()

    def switch(self, index):
        self.drafts[self.mode] = self.input.text()
        self.mode = index
        self.tabs.button(index).setChecked(True)
        self.options.setVisible(index == 0)
        self.input.setAccessibleName(('作者主页链接', '视频链接')[index])
        self.input.setPlaceholderText(('粘贴抖音作者主页链接，例如 https://www.douyin.com/user/…',
                                       '粘贴一个或多个视频链接，支持分享文案和换行')[index])
        self.input.setText(self.drafts[index])
        self.caption.setText(('按主页顺序采集，已有视频只更新互动数据和采集时间。' if not index else
                              '自动合并重复链接，已有视频只更新互动数据和采集时间。'))
        self.feedback('')
        self.input.setFocus()

    def feedback(self, message):
        self.hint.setText(message)
        self.hint.setToolTip(message)
        self.hint.setVisible(bool(message))
        self.caption.setVisible(not message)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'table'):
            for i, width in enumerate((92, 100, min(370, self.width() // 4), 86), 1):
                self.table.setColumnWidth(i, width)
            self.redraw()

    def open_feishu(self):
        try:
            t = auto_pipeline._content_target(app.config())
        except Exception as exc:
            QMessageBox.information(self, '飞书表格未配置', app.error_message(exc))
            return
        view = f"&view={t['view_id']}" if t.get('view_id') else ''
        QDesktopServices.openUrl(QUrl(f"https://my.feishu.cn/base/{t['app_token']}?table={t['table_id']}{view}"))

    def settings(self):
        from setup_ui import open_settings
        if open_settings(self):
            self.feedback('')

    def about(self):
        dialog = QMessageBox(self)
        dialog.setWindowTitle('关于与许可')
        dialog.setText('云途抖音入库工具  1.1.0')
        dialog.setInformativeText('© 2026 云途 · MIT License\n分发时请保留版权声明和许可全文。第三方组件遵循各自许可。')
        view = dialog.addButton('查看许可', QMessageBox.ActionRole)
        dialog.addButton('关闭', QMessageBox.AcceptRole)
        dialog.exec()
        if dialog.clickedButton() == view:
            open_path(app.ROOT / 'LICENSE.txt')

    def start(self):
        if not self.start_button.isEnabled():
            return
        try:
            text = self.input.text().strip()
            quantity = 'links' if self.mode else self.quantity.checkedButton().property('value')
            if self.mode:
                auto_pipeline.video_links(text)
            else:
                auto_pipeline.author_url(text)
            auto_pipeline._content_target(app.config())
            if quantity == 'all' and QMessageBox.question(
                    self, '确认入库范围', '将处理该作者所有可访问的视频并写入飞书，可能需要较长时间。继续吗？',
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            self.engine.start_task(text, quantity, self.cleanup.isChecked())
        except Exception as exc:
            self.feedback(app.error_message(exc))
            return
        self.feedback('')
        self.refresh()

    def turn(self, delta):
        self.page = max(0, self.page + delta)
        self.refresh()

    def retry(self, checked=False, row_id=None):
        try:
            self.engine.retry_failed(self.task_id, row_id)
            self.refresh()
        except Exception as exc:
            self.feedback(app.error_message(exc))

    def refresh(self):
        task = self.engine.current_task()
        busy = active(task)
        for w in [self.start_button, self.input, self.options, self.cleanup, self.configure, *self.tabs.buttons()]:
            w.setEnabled(not busy)
        self.start_button.setText(' 入库中' if busy else ' 开始入库')
        if task and self.task_id != task['id']:
            self.task_id, self.page = task['id'], 0
            self.switch(int(task['quantity'] == 'links'))
            self.input.setText(task['author_url'].replace('\n', ' '))
            self.input.setCursorPosition(0)
            if not self.mode:
                self.quantity.button({'5': 0, '10': 1, 'all': 2}[task['quantity']]).setChecked(True)
            self.cleanup.setChecked(bool(task['cleanup']))
        stats = self.engine.task_stats(self.task_id)
        total, done = stats['total'], stats['completed']
        failed = task and task['status'] == 'failed'
        self.task_title.setText('任务中断' if failed else '正在入库' if busy else '入库记录')
        self.stats.setText(('完成 {completed}/{total}    成功 {success}    失败 {failed}    新增 {feishu_created}    更新 {feishu_updated}'.format(**stats)) if total else '')
        pct = int(done * 100 / total) if total else 0
        self.pct.setText(f'{pct}%' if total else '')
        self.progress.setValue(pct)
        self.progress.setVisible(bool(total))
        msg = task['message'] if task else ''
        self.task_note.setVisible(bool(busy or failed))
        self.task_note.setToolTip(msg)
        self.task_note.setText(self.task_note.fontMetrics().elidedText(msg.replace('\n', ' '), Qt.ElideRight, self.width()-115))
        self.retry_all.setVisible(bool(stats['failed'] and not busy))
        self.rows, count = self.engine.videos_page(self.task_id, self.page, self.page_size)
        pages = max(1, (count + self.page_size - 1) // self.page_size)
        self.footer.setVisible(pages > 1)
        self.page_text.setText(f'第 {self.page+1} / {pages} 页')
        self.previous.setEnabled(self.page > 0)
        self.next.setEnabled(self.page + 1 < pages)
        self.table.setVisible(bool(self.rows))
        self.empty.setVisible(not self.rows)
        self.empty_title.setText('未能取得视频列表' if failed else '正在读取视频列表' if busy else '还没有入库记录')
        self.empty_note.setText('请核对链接和登录状态后重试' if failed else '获取后会逐条显示进度' if busy else
                                '新视频会保存封面、互动数据和本机转写的原文')
        signature = (self.rows, busy)
        if signature != self.signature:
            self.signature = signature
            self.redraw()

    def redraw(self):
        t = self.table
        t.setUpdatesEnabled(False)
        scroll = t.verticalScrollBar().value()
        t.setRowCount(0)
        t.setRowCount(len(self.rows))
        for r, item in enumerate(self.rows):
            def cell(col):
                w = QWidget()
                t.setCellWidget(r, col, w)
                return box(w, True, (10, 6, 4, 6), 1)

            def clip(text, col, size=14, color=MUTED, weight=400):
                w = flexible(label('', size, color, weight))
                w.setText(w.fontMetrics().elidedText(text.replace('\n', ' '), Qt.ElideRight, max(30, t.columnWidth(col)-20)))
                w.setToolTip(text)
                return w

            heading = cell(0)
            heading.addWidget(clip(item['title'] or item['video_id'], 0, 14, '#26221f', 600))
            heading.addWidget(clip(' · '.join(filter(None, [item['author'], item['video_id']])), 0, 12))
            cell(1).addWidget(label({'create': '新增', 'update': '更新'}.get(item['action'], '待定'), 13, MUTED))
            state, color = STATES[item['status']]
            if item['status'] == 'running':
                state = STAGES.get(item['stage'], state)
            cell(2).addWidget(label(state, 13, color, 600))
            cell(3).addWidget(clip(item['message'] or '—', 3, 13))
            actions = cell(4)
            if item['status'] == 'failed' and self.start_button.isEnabled():
                actions.addWidget(button('重试', lambda _, i=item['id']: self.retry(row_id=i), name='link'))
            else:
                actions.addWidget(button('详情', lambda _, row=item: self.detail(row), name='link'))
        t.verticalScrollBar().setValue(scroll)
        t.setUpdatesEnabled(True)

    def detail(self, row):
        d = QMessageBox(self)
        d.setTextFormat(Qt.PlainText)
        d.setWindowTitle('视频详情')
        d.setText(row['title'] or row['video_id'])
        d.setInformativeText(f"{row['author']}  ·  {row['video_id']}\n{row['message']}")
        folder = self.engine.data / 'videos' / row['video_id']
        transcript = folder / 'transcript.txt'
        file = d.addButton('查看原文', QMessageBox.ActionRole) if transcript.is_file() else None
        link = d.addButton('打开视频', QMessageBox.ActionRole)
        d.addButton('关闭', QMessageBox.AcceptRole)
        d.exec()
        if file and d.clickedButton() == file:
            open_path(transcript)
        elif d.clickedButton() == link:
            QDesktopServices.openUrl(QUrl('https://www.douyin.com/video/' + row['video_id']))

    def closeEvent(self, event):
        if active(self.engine.current_task()) and QMessageBox.question(
                self, '任务进行中', '关闭后会保存进度，下次打开时自动继续。确定关闭吗？',
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return event.ignore()
        self.timer.stop()
        self.engine.close()
        event.accept()


def launch():
    gui = QApplication.instance() or QApplication(sys.argv)
    gui.setStyle('Fusion')
    gui.setStyleSheet(STYLE)
    gui.setWindowIcon(QIcon(MARK))
    engine = None
    try:
        engine = auto_pipeline.AutoEngine()
        window = AutoBoard(engine)
        window.show()
        if not app.LOCAL.exists() and not active(engine.current_task()):
            QTimer.singleShot(180, window.settings)
        gui.exec()
    except Exception as exc:
        QMessageBox.critical(None, '启动未完成', app.error_message(exc))
    finally:
        if engine is not None:
            engine.close()
