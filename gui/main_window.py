from __future__ import annotations

import json
from pathlib import Path

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from config import list_model_provider_settings, load_settings, select_model_provider_model
from gui.memory_graph import MemoryGraphPanel
from gui.settings_dialog import SettingsDialog
from gui.skills_dialog import SkillChip, SkillPickerDialog
from gui.theme import WORKBENCH_QSS, apply_workbench_theme, fluent_icon
from gui.view_model import ChatMessage, RunSummary, WorkbenchViewModel
from gui.widgets import (
    AnimatedGradientFrame,
    ChatListWidget,
    ChatMessageWidget,
    ExecutionStepWidget,
)
from gui.workers import ChatWorker
from agent.service import ChatRunResult
from skills.catalog import SkillCatalog, SkillRecord
from skills.runtime import SkillExecutionError, SkillRuntime
from skills.state import SkillState


THINKING_MESSAGE = "管家正在思考问题..."
PENDING_RESPONSE_DELAY_MS = 60

STEP_KIND_LABELS = {
    "thought": "思考",
    "tool_call": "调用工具",
    "tool_result": "观察结果",
    "final": "最终回答",
    "error": "错误",
}
PHASE_LABELS = {
    "agent_step": "思考",
    "execute_tools": "调用工具",
    "approval": "等待审批",
}


def step_display_title(step: dict) -> str:
    kind = step.get("kind", "")
    label = STEP_KIND_LABELS.get(kind, kind)
    tool_name = step.get("tool_name")
    if kind in {"tool_call", "tool_result"} and tool_name:
        return f"{label} · {tool_name}"
    return label


def step_display_meta(step: dict) -> str:
    kind = step.get("kind")
    if kind == "tool_result":
        return "成功" if step.get("ok") else "失败"
    return f"第 {step.get('iteration', 1)} 轮"


def step_display_detail(step: dict) -> str:
    if step.get("kind") == "tool_call":
        arguments = step.get("arguments")
        return json.dumps(arguments, ensure_ascii=False) if arguments else ""
    return str(step.get("text") or "")


class MainWindow(QMainWindow):
    def __init__(
        self,
        view_model: WorkbenchViewModel | None = None,
        *,
        skill_catalog: SkillCatalog | None = None,
        skill_state: SkillState | None = None,
        skill_runtime: SkillRuntime | None = None,
    ) -> None:
        super().__init__()
        self.view_model = view_model or WorkbenchViewModel()
        self.workspace = Path.cwd()
        self.skill_catalog = skill_catalog or SkillCatalog()
        self.skill_state = skill_state or SkillState(workspace=self.workspace)
        self.skill_runtime = skill_runtime or SkillRuntime(self.workspace)
        self._skill_records: dict[str, SkillRecord] = {}
        self.temporary_skill_ids: list[str] = []
        self._manual_skill_context: dict[str, str] = {}
        self.setWindowTitle("Copy_Myself")
        self.resize(1260, 800)

        self.nav_buttons: dict[str, QPushButton] = {}
        self.tool_buttons: dict[str, QToolButton] = {}
        self.settings_dialog: SettingsDialog | None = None
        self._stream_timer = QTimer(self)
        self._stream_timer.setInterval(18)
        self._stream_timer.timeout.connect(self._advance_response_stream)
        self._stream_text = ""
        self._stream_index = 0
        self._pending_message: str | None = None
        self._pending_skill_context = ""
        self._pending_after_send_records: tuple[SkillRecord, ...] = ()
        self._chat_worker: ChatWorker | None = None
        self._approval_dialog: QMessageBox | None = None
        self._refreshing_model_selector = False
        self._live_steps: list[dict] = []

        self.chat_list = ChatListWidget()
        self.model_selector = QComboBox()
        self.input_box = QLineEdit()
        self.add_button = QToolButton()
        self.skill_chip_bar = QFrame()
        self.skill_chip_layout = QHBoxLayout(self.skill_chip_bar)
        self.send_button = QPushButton("发送")
        self.status_dot = QLabel()
        self.status_dot.setObjectName("StatusDot")
        self.status_dot.setFixedSize(8, 8)
        self.status_value = QLabel("agent就绪")
        self.status_value.setObjectName("StatusValue")
        self.status_badge: QFrame | None = None
        self.execution_list = QListWidget()
        self.execution_list.setObjectName("StageList")
        self.intent_value = QLabel("standby")
        self.memory_graph_panel = MemoryGraphPanel(self.view_model.memory)
        self.main_stack: QStackedWidget | None = None
        self.inspector_panel: QWidget | None = None

        self._refresh_skill_catalog()
        self._build_ui()
        self._connect_events()
        self._refresh_model_selector()
        self._refresh_messages()
        self._refresh_skill_chips()
        self._refresh_inspector(None)
        self._set_status("agent就绪", ready=True)

    def _build_ui(self) -> None:
        root = AnimatedGradientFrame()
        root.setObjectName("WorkbenchRoot")
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        root_layout.addWidget(self._build_header())

        content = QHBoxLayout()
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(0)

        self.main_stack = QStackedWidget()
        self.main_stack.setObjectName("MainStack")
        self.main_stack.addWidget(self._build_center_panel())
        self.main_stack.addWidget(self._build_memory_workspace())
        content.addWidget(self.main_stack, stretch=1)
        self.inspector_panel = self._build_inspector()
        content.addWidget(self.inspector_panel)
        root_layout.addLayout(content, stretch=1)

        self.setCentralWidget(root)
        apply_workbench_theme(self)

    def _build_header(self) -> QWidget:
        header = QFrame()
        header.setObjectName("MinimalHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(30, 18, 30, 16)
        header_layout.setSpacing(8)

        brand_column = QVBoxLayout()
        brand_column.setContentsMargins(0, 0, 0, 0)
        brand_column.setSpacing(2)
        brand = QLabel("Copy_Myself")
        brand.setObjectName("Brand")
        caption = QLabel("个人智能工作台")
        caption.setObjectName("BrandCaption")
        brand_column.addWidget(brand)
        brand_column.addWidget(caption)
        header_layout.addLayout(brand_column)
        header_layout.addStretch()

        header_layout.addWidget(self._nav_button("工作台", "HOME", checked=True))
        header_layout.addWidget(self._nav_button("记忆图", "LIBRARY"))
        header_layout.addWidget(self._nav_button("设置", "SETTING"))
        return header

    def _build_memory_workspace(self) -> QWidget:
        page = QWidget()
        page.setObjectName("MemoryWorkspace")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(30, 0, 30, 28)
        layout.setSpacing(16)

        header = QFrame()
        header.setObjectName("MemoryWorkspaceHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 18, 0, 16)
        title_column = QVBoxLayout()
        title_column.setContentsMargins(0, 0, 0, 0)
        title_column.setSpacing(2)
        title = QLabel("记忆图")
        title.setObjectName("MemoryWorkspaceTitle")
        subtitle = QLabel("浏览已保存的上下文与关联节点")
        subtitle.setObjectName("MemoryWorkspaceSubtitle")
        title_column.addWidget(title)
        title_column.addWidget(subtitle)
        header_layout.addLayout(title_column)
        header_layout.addStretch()
        layout.addWidget(header)

        self.memory_graph_panel.setMinimumWidth(0)
        self.memory_graph_panel.setMaximumWidth(16777215)
        self.memory_graph_panel.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        layout.addWidget(self.memory_graph_panel, stretch=1)
        return page

    def _build_center_panel(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("CenterPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(30, 0, 30, 28)
        layout.setSpacing(16)

        welcome = QFrame()
        welcome.setObjectName("WelcomeBand")
        welcome_layout = QVBoxLayout(welcome)
        welcome_layout.setContentsMargins(4, 12, 4, 8)
        welcome_layout.setSpacing(5)
        eyebrow = QLabel("PERSONAL BUTLER")
        eyebrow.setObjectName("Eyebrow")
        welcome_title = QLabel("今天想一起处理什么？")
        welcome_title.setObjectName("WelcomeTitle")
        welcome_note = QLabel("把问题交给 Copy_Myself。它会记住上下文，调用合适的工具，再把结果整理成清晰的一步。")
        welcome_note.setObjectName("WelcomeNote")
        welcome_note.setWordWrap(True)
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.addWidget(welcome_title)
        title_row.addStretch()
        self.status_badge = QFrame()
        self.status_badge.setObjectName("AgentStatus")
        status_layout = QHBoxLayout(self.status_badge)
        status_layout.setContentsMargins(10, 5, 10, 5)
        status_layout.setSpacing(6)
        status_layout.addWidget(self.status_dot)
        status_layout.addWidget(self.status_value)
        title_row.addWidget(self.status_badge)
        welcome_layout.addWidget(eyebrow)
        welcome_layout.addLayout(title_row)
        welcome_layout.addWidget(welcome_note)
        layout.addWidget(welcome)

        self.chat_list.setObjectName("ChatList")
        self.chat_list.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout.addWidget(self.chat_list, stretch=1)

        composer = QFrame()
        composer.setObjectName("Composer")
        composer_layout = QVBoxLayout(composer)
        composer_layout.setContentsMargins(14, 14, 14, 14)
        composer_layout.setSpacing(10)
        self.input_box.setPlaceholderText("告诉 Copy_Myself 你想处理什么...")
        self.input_box.setObjectName("ComposerInput")
        self.input_box.setFixedHeight(42)
        self.model_selector.setObjectName("ComposerModelSelector")
        self.model_selector.setFixedHeight(42)
        self.model_selector.setMinimumWidth(180)
        self.send_button.setObjectName("PrimaryButton")
        self.send_button.setText("发送")
        self.send_button.setFixedHeight(42)
        self.send_button.setIcon(fluent_icon("SEND"))
        self.skill_chip_bar.setObjectName("SkillChipBar")
        self.skill_chip_layout.setContentsMargins(0, 0, 0, 0)
        self.skill_chip_layout.setSpacing(6)
        composer_layout.addWidget(self.skill_chip_bar)
        bottom_row = QHBoxLayout()
        bottom_row.setContentsMargins(0, 0, 0, 0)
        bottom_row.setSpacing(8)
        self.add_button.setObjectName("ComposerGhostButton")
        self.add_button.setIcon(fluent_icon("ADD"))
        self.add_button.setAccessibleName("添加")
        self.add_button.setToolTip("添加")
        self.add_button.setFixedSize(34, 34)
        self.add_button.setText("")
        self.add_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.skill_menu = QMenu(self.add_button)
        self.skill_menu.setObjectName("ComposerAddMenu")
        self.skill_action = self.skill_menu.addAction("Skill")
        self.skill_submenu = QMenu("Skill", self.skill_menu)
        self.skill_submenu.setObjectName("SkillSubmenu")
        self.skill_submenu.aboutToShow.connect(self._refresh_skill_menu)
        self.skill_action.setMenu(self.skill_submenu)
        self.add_button.setMenu(self.skill_menu)
        bottom_row.addWidget(self.add_button)
        bottom_row.addStretch()
        bottom_row.addWidget(self.model_selector)
        bottom_row.addWidget(self.send_button)
        composer_layout.addWidget(self.input_box)
        composer_layout.addLayout(bottom_row)
        layout.addWidget(composer)

        return panel

    def _nav_button(self, name: str, icon_name: str, *, checked: bool = False) -> QToolButton:
        button = QToolButton()
        button.setObjectName("NavButton")
        button.setText(name)
        button.setIcon(fluent_icon(icon_name))
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        button.setCheckable(True)
        button.setChecked(checked)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(lambda checked=False, nav_name=name: self._handle_nav_click(nav_name))
        self.nav_buttons[name] = button
        return button

    def _show_memory_graph(self) -> None:
        if self.main_stack is not None:
            self.main_stack.setCurrentIndex(1)
        if self.inspector_panel is not None:
            self.inspector_panel.setVisible(False)
        self.memory_graph_panel.refresh()
        self._set_nav_checked("记忆图")

    def _show_workbench(self) -> None:
        if self.main_stack is not None:
            self.main_stack.setCurrentIndex(0)
        if self.inspector_panel is not None:
            self.inspector_panel.setVisible(True)
        self._set_nav_checked("工作台")

    def _set_nav_checked(self, name: str) -> None:
        for button_name, button in self.nav_buttons.items():
            button.setChecked(button_name == name)

    def _set_status(self, text: str, *, ready: bool = False) -> None:
        self.status_value.setText(text)
        self.status_value.setProperty("ready", ready)
        self.status_dot.setProperty("ready", ready)
        self.status_value.style().unpolish(self.status_value)
        self.status_value.style().polish(self.status_value)
        self.status_dot.style().unpolish(self.status_dot)
        self.status_dot.style().polish(self.status_dot)

    def _show_progress(self, step_name: str) -> None:
        self._set_status(f"正在{PHASE_LABELS.get(step_name, step_name)}")
        self.status_value.repaint()
        self.execution_list.viewport().repaint()

    def _on_step_added(self, step: object) -> None:
        if not isinstance(step, dict):
            return
        self._live_steps.append(step)
        self._refresh_inspector(None, live_steps=self._live_steps)

    def _build_inspector(self) -> QWidget:
        inspector = QFrame()
        inspector.setObjectName("Inspector")
        inspector.setFixedWidth(320)
        layout = QVBoxLayout(inspector)
        layout.setContentsMargins(18, 20, 18, 20)
        layout.setSpacing(14)

        execution_header = QHBoxLayout()
        execution_header.addWidget(self._section_title("执行阶段"))
        execution_header.addStretch()
        layout.addLayout(execution_header)
        self.execution_list.setObjectName("StageList")
        self.execution_list.setMinimumHeight(170)
        layout.addWidget(self.execution_list)

        intent_card = QFrame()
        intent_card.setObjectName("IntentCard")
        intent_layout = QVBoxLayout(intent_card)
        intent_layout.setContentsMargins(14, 14, 14, 14)
        intent_layout.setSpacing(8)
        intent_eyebrow = QLabel("任务理解")
        intent_eyebrow.setObjectName("IntentEyebrow")
        intent_title = self._section_title("我理解你想做的是……")
        intent_title.setObjectName("IntentTitle")
        intent_layout.addWidget(intent_eyebrow)
        intent_layout.addWidget(intent_title)
        self.intent_value.setObjectName("IntentValue")
        self.intent_value.setWordWrap(True)
        intent_layout.addWidget(self.intent_value)
        layout.addWidget(intent_card)

        layout.addStretch()
        return inspector

    def _section_title(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("PanelTitle")
        return label

    def _connect_events(self) -> None:
        self.send_button.clicked.connect(self._send_message)
        self.input_box.returnPressed.connect(self._send_message)
        self.model_selector.currentIndexChanged.connect(self._select_chat_model)

    def _handle_nav_click(self, name: str) -> None:
        self._set_nav_checked(name)
        if name == "工作台":
            self._show_workbench()
            return
        if name == "记忆图":
            self._show_memory_graph()
            return
        if name == "设置":
            self._open_settings_dialog()

    def _refresh_model_selector(self) -> None:
        self._refreshing_model_selector = True
        self.model_selector.clear()
        providers = [provider for provider in list_model_provider_settings() if provider.enabled]
        for provider in providers:
            models = list(provider.available_models or (provider.model_name,))
            if provider.model_name not in models:
                models.insert(0, provider.model_name)
            for model in models:
                self.model_selector.addItem(model, (provider.name, model))
        if self.model_selector.count() == 0:
            settings = load_settings()
            self.model_selector.addItem(settings.model_name, ("", settings.model_name))
            self.model_selector.setEnabled(False)
        else:
            self.model_selector.setEnabled(True)
        self._refreshing_model_selector = False

    def _select_chat_model(self) -> None:
        if self._refreshing_model_selector:
            return
        data = self.model_selector.currentData()
        if not data:
            return
        provider_name, model_name = data
        if not provider_name:
            return
        try:
            select_model_provider_model(provider_name, model_name)
        except Exception as exc:
            QMessageBox.warning(self, "模型切换失败", str(exc))
            self._refresh_model_selector()
            return
        if self.settings_dialog is not None:
            self.settings_dialog.refresh()

    def _refresh_skill_catalog(self) -> None:
        self._skill_records = {
            record.skill_id: record
            for record in self.skill_catalog.scan()
            if record.available
        }

    def _refresh_skill_menu(self) -> None:
        self._refresh_skill_catalog()
        self.skill_submenu.clear()
        records = tuple(self._skill_records.values())
        if records:
            for record in records:
                label = record.name
                if record.description:
                    label = f"{label}  ·  {record.description}"
                action = self.skill_submenu.addAction(fluent_icon("APPLICATION"), label)
                action.setData(record.skill_id)
                action.setToolTip(record.description or record.name)
                action.triggered.connect(
                    lambda checked=False, skill_id=record.skill_id: self._attach_skill(skill_id, persistent=False)
                )
        else:
            empty_action = self.skill_submenu.addAction("暂无可用 Skill")
            empty_action.setEnabled(False)
        self.skill_submenu.addSeparator()
        manage_action = self.skill_submenu.addAction("管理 Skill...")
        manage_action.triggered.connect(self._open_skill_picker)

    def _selected_skill_records(self) -> tuple[tuple[SkillRecord, ...], tuple[SkillRecord, ...]]:
        persistent = tuple(
            self._skill_records[skill_id]
            for skill_id in self.skill_state.active_ids()
            if skill_id in self._skill_records
        )
        persistent_ids = {record.skill_id for record in persistent}
        temporary = tuple(
            self._skill_records[skill_id]
            for skill_id in self.temporary_skill_ids
            if skill_id in self._skill_records and skill_id not in persistent_ids
        )
        return persistent, temporary

    def _open_skill_picker(self) -> None:
        dialog = SkillPickerDialog(self.skill_catalog, self, state=self.skill_state)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.selected_skill_id is None:
            return
        self._refresh_skill_catalog()
        if dialog.request_kind == "on_demand":
            self._run_on_demand_skill(dialog.selected_skill_id, dialog.persistent)
            return
        self._attach_skill(dialog.selected_skill_id, persistent=dialog.persistent)

    def _attach_skill(self, skill_id: str, *, persistent: bool) -> None:
        if skill_id not in self._skill_records:
            return
        if persistent:
            self.skill_state.set_active(skill_id, True)
            self.temporary_skill_ids = [item for item in self.temporary_skill_ids if item != skill_id]
        elif skill_id not in self.skill_state.active_ids() and skill_id not in self.temporary_skill_ids:
            self.temporary_skill_ids.append(skill_id)
        self._refresh_skill_chips()

    def _remove_skill(self, skill_id: str, *, persistent: bool) -> None:
        if persistent:
            self.skill_state.set_active(skill_id, False)
        else:
            self.temporary_skill_ids = [item for item in self.temporary_skill_ids if item != skill_id]
        self._manual_skill_context.pop(skill_id, None)
        self._refresh_skill_chips()

    def _refresh_skill_chips(self) -> None:
        while self.skill_chip_layout.count():
            item = self.skill_chip_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        persistent, temporary = self._selected_skill_records()
        for is_persistent, records in ((True, persistent), (False, temporary)):
            for record in records:
                chip = SkillChip(
                    record,
                    persistent=is_persistent,
                    remove=lambda skill_id=record.skill_id, value=is_persistent: self._remove_skill(skill_id, persistent=value),
                )
                self.skill_chip_layout.addWidget(chip)
        self.skill_chip_bar.setVisible(self.skill_chip_layout.count() > 0)

    def _authorize_skill_scripts(self, records: tuple[SkillRecord, ...]) -> bool:
        for record in records:
            if not record.has_scripts or self.skill_state.is_authorized(record):
                continue
            detail = f"{record.name} v{record.version}\n\n{record.directory}\n\n此 Skill 包含 Python 脚本，是否授权运行？"
            choice = QMessageBox.question(
                self,
                "授权 Skill 脚本",
                detail,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if choice != QMessageBox.StandardButton.Yes:
                return False
            self.skill_state.authorize(record)
        return True

    def _run_on_demand_skill(self, skill_id: str, persistent: bool) -> None:
        record = self._skill_records.get(skill_id)
        if record is None or "on_demand" not in record.hooks:
            return
        if not self._authorize_skill_scripts((record,)):
            return
        try:
            output = self.skill_runtime.run_hook(record, "on_demand", self.input_box.text().strip())
        except SkillExecutionError as exc:
            QMessageBox.warning(self, "Skill 脚本失败", str(exc))
            return
        self._attach_skill(skill_id, persistent=persistent)
        if output:
            self._manual_skill_context[skill_id] = output
        self._set_status(f"{record.name} 上下文已准备", ready=True)

    def _prepare_skill_context(self, message: str) -> tuple[str, tuple[SkillRecord, ...]] | None:
        self._refresh_skill_catalog()
        persistent, temporary = self._selected_skill_records()
        selected = (*persistent, *temporary)
        if not selected:
            return "", ()
        if not self._authorize_skill_scripts(selected):
            return None
        hook_context: list[tuple[SkillRecord, str]] = []
        try:
            for record in selected:
                output = self.skill_runtime.run_hook(record, "before_send", message)
                if output:
                    hook_context.append((record, output))
        except SkillExecutionError as exc:
            QMessageBox.warning(self, "Skill 脚本失败", str(exc))
            return None
        manual_context = [
            (self._skill_records[skill_id], output)
            for skill_id, output in self._manual_skill_context.items()
            if skill_id in self._skill_records
        ]
        context = self.skill_runtime.compile_message(message, persistent, temporary, [*hook_context, *manual_context])
        return context, tuple(record for record in selected if "after_send" in record.hooks)

    def _show_after_skill_error(self, message: str) -> None:
        QMessageBox.warning(self, "Skill 脚本失败", message)

    def _send_message(self) -> None:
        self._finish_response_stream()
        clean_message = self.input_box.text().strip()
        if not clean_message or self._pending_message is not None:
            return
        prepared = self._prepare_skill_context(clean_message)
        if prepared is None:
            return
        self._pending_skill_context, self._pending_after_send_records = prepared
        self.input_box.clear()
        self._pending_message = clean_message
        self._live_steps = []
        self.view_model.messages.append(ChatMessage(role="user", content=clean_message))
        self.view_model.messages.append(ChatMessage(role="assistant", content=THINKING_MESSAGE))
        self._show_progress("agent_step")
        self._refresh_inspector(None, live_steps=self._live_steps)
        self.send_button.setEnabled(False)
        self.input_box.setEnabled(False)
        self._refresh_messages()
        self.chat_list.viewport().repaint()
        QTimer.singleShot(PENDING_RESPONSE_DELAY_MS, self._complete_pending_message)

    def _complete_pending_message(self) -> None:
        pending_message = self._pending_message
        if pending_message is None:
            return
        worker = ChatWorker(
            pending_message,
            skill_context=self._pending_skill_context,
            after_send_records=self._pending_after_send_records,
            skill_runtime=self.skill_runtime,
            parent=self,
        )
        self._chat_worker = worker
        worker.completed.connect(self._complete_worker_result)
        worker.approval_required.connect(self._show_approval_dialog)
        worker.failed.connect(self._complete_worker_error)
        worker.progress.connect(self._show_progress)
        worker.step_added.connect(self._on_step_added)
        worker.after_skill_hook_failed.connect(self._show_after_skill_error)
        worker.finished.connect(self._on_chat_worker_finished)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _on_chat_worker_finished(self) -> None:
        if self._chat_worker is self.sender():
            self._chat_worker = None

    def closeEvent(self, event) -> None:
        worker = self._chat_worker
        if worker is not None and worker.isRunning():
            worker.decide(False)
            if not worker.wait(3000):
                self._set_status("后台任务仍在收尾，请稍候再关闭")
                event.ignore()
                return
        if self.settings_dialog is not None and self.settings_dialog.isVisible():
            if not self.settings_dialog.close():
                event.ignore()
                return
        event.accept()

    def _complete_worker_result(self, result: ChatRunResult) -> None:
        pending_message = self._pending_message or result.message
        self._pending_message = None
        self._live_steps = []
        self.temporary_skill_ids.clear()
        self._pending_skill_context = ""
        self._pending_after_send_records = ()
        self._manual_skill_context.clear()
        summary = RunSummary(
            message=pending_message,
            response=result.response,
            plan_summary=result.plan_summary,
            stage_label="agent就绪",
            tool_result=result.tool_result,
            memory_context=result.memory_context,
            steps=result.steps,
        )
        self.view_model.latest_run = summary
        if self.view_model.messages and self.view_model.messages[-1].content == THINKING_MESSAGE:
            self.view_model.messages[-1] = ChatMessage(role="assistant", content=summary.response)
        else:
            self.view_model.messages.append(ChatMessage(role="assistant", content=summary.response))
        self.send_button.setEnabled(True)
        self.input_box.setEnabled(True)
        self.memory_graph_panel.refresh()
        self._refresh_inspector(summary)
        self._set_status(summary.stage_label, ready=True)
        self._start_response_stream(summary.response)

    def _complete_worker_error(self, message: str) -> None:
        self._pending_message = None
        self._live_steps = []
        self.temporary_skill_ids.clear()
        self._pending_skill_context = ""
        self._pending_after_send_records = ()
        self._refresh_inspector(None, live_steps=[])
        if self.view_model.messages and self.view_model.messages[-1].content == THINKING_MESSAGE:
            self.view_model.messages[-1] = ChatMessage(role="assistant", content=message)
        self.send_button.setEnabled(True)
        self.input_box.setEnabled(True)
        self._set_status("链路失败，请检查模型或工具配置")
        self._refresh_messages()

    def _show_approval_dialog(self, pending) -> None:
        dialog = QMessageBox(QMessageBox.Icon.Warning, "Tool approval", f"{pending.service_id} / {pending.tool}\n\n{pending.summary}", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.finished.connect(lambda result: self._resolve_approval(result == QMessageBox.StandardButton.Yes.value))
        self._approval_dialog = dialog
        dialog.open()

    def _resolve_approval(self, approved: bool) -> None:
        if self._chat_worker is not None:
            self._chat_worker.decide(approved)
        self._approval_dialog = None

    def _refresh_messages(self, follow_latest_body: bool = False) -> None:
        self.chat_list.clear()
        for message in self.view_model.messages:
            item = QListWidgetItem()
            widget = ChatMessageWidget(message)
            self.chat_list.addItem(item)
            self.chat_list.setItemWidget(item, widget)
            item.setSizeHint(widget.sizeHint())
        self.chat_list.resize_message_widgets()
        if follow_latest_body:
            self.chat_list.scroll_last_message_body_to_bottom()
        self.chat_list.scrollToBottom()

    def _start_response_stream(self, response: str) -> None:
        self._finish_response_stream()
        if not self.view_model.messages:
            return
        self._stream_text = response
        self._stream_index = 0
        self.view_model.messages[-1] = ChatMessage(role="assistant", content="")
        self._refresh_messages(follow_latest_body=True)
        if response:
            self._stream_timer.start()

    def _advance_response_stream(self) -> None:
        self._stream_index = min(self._stream_index + 2, len(self._stream_text))
        self.view_model.messages[-1] = ChatMessage(
            role="assistant",
            content=self._stream_text[: self._stream_index],
        )
        self._refresh_messages(follow_latest_body=True)
        if self._stream_index >= len(self._stream_text):
            self._finish_response_stream()

    def _finish_response_stream(self) -> None:
        if self._stream_timer.isActive():
            self._stream_timer.stop()
        if self._stream_text and self.view_model.messages:
            self.view_model.messages[-1] = ChatMessage(
                role="assistant",
                content=self._stream_text,
            )
            self._refresh_messages(follow_latest_body=True)
        self._stream_text = ""
        self._stream_index = 0

    def _refresh_inspector(
        self,
        summary: RunSummary | None,
        *,
        live_steps: list[dict] | None = None,
    ) -> None:
        self.execution_list.clear()
        steps = list(summary.steps if summary else (live_steps or []))
        for index, step in enumerate(steps, start=1):
            item = QListWidgetItem()
            widget = ExecutionStepWidget(
                index,
                step_display_title(step),
                meta_text=step_display_meta(step),
                detail=step_display_detail(step),
            )
            self.execution_list.addItem(item)
            self.execution_list.setItemWidget(item, widget)
            item.setSizeHint(widget.sizeHint())
        if summary is not None:
            plan_text = summary.plan_summary or "暂无任务"
        elif steps:
            plan_text = next((str(step.get("text") or "") for step in steps if step.get("kind") in {"thought", "final"} and step.get("text")), "思考中…")
        else:
            plan_text = "暂无任务"
        self.intent_value.setText(plan_text)

    def _open_settings_dialog(self) -> None:
        if self.settings_dialog is None:
            self.settings_dialog = SettingsDialog(self)
        self.settings_dialog.refresh()
        self.settings_dialog.show()
        self.settings_dialog.raise_()
        self.settings_dialog.activateWindow()

STYLESHEET = WORKBENCH_QSS
