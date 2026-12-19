from __future__ import annotations

from urllib.parse import urlparse

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QStyle,
    QStyleOptionTab,
    QStylePainter,
    QTabBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from config import (
    EmbeddingSettings,
    ModelProviderSettings,
    delete_model_provider_setting,
    import_mcp_service_setting,
    import_model_provider_setting,
    list_mcp_service_settings,
    list_model_provider_settings,
    load_embedding_settings,
    load_settings,
    rollback_model_provider_settings,
    save_embedding_settings,
)
from gui.workers import ModelProbeWorker, ModelRefreshWorker
from llm.model_sync import ModelRefreshResult


class HorizontalSettingsTabBar(QTabBar):
    """Keep a west-side settings menu while painting labels left-to-right."""

    def tabSizeHint(self, index: int) -> QSize:
        size = super().tabSizeHint(index)
        return QSize(max(112, size.height()), max(40, size.width()))

    def paintEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        painter = QStylePainter(self)
        for index in range(self.count()):
            option = QStyleOptionTab()
            self.initStyleOption(option, index)
            option.shape = QTabBar.Shape.RoundedNorth
            painter.drawControl(QStyle.ControlElement.CE_TabBarTab, option)


class SettingsDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.current_model_value = QLabel()
        self.current_model_source = QLabel()
        self.model_name_input = QLineEdit()
        self.model_url_input = QLineEdit()
        self.model_id_input = QLineEdit()
        self.model_api_key_input = QLineEdit()
        self.model_provider_input = QLineEdit("openai-compatible")
        self.embedding_model_input = QLineEdit()
        self.embedding_backend_combo = QComboBox()
        self.available_models_combo = QComboBox()
        self.probe_models_button = QPushButton("探测模型")
        self.refresh_model_button = QPushButton("更新上游模型")
        self.rollback_model_button = QPushButton("回滚上次更新")
        self.manual_model_button = QPushButton("手动填写模型名")
        self.import_model_button = QPushButton("保存模型")
        self.delete_model_button = QPushButton("删除模型")
        self.model_providers = QListWidget()
        self.mcp_name_input = QLineEdit()
        self.mcp_url_input = QLineEdit()
        self.mcp_transport_input = QComboBox()
        self.mcp_command_input = QLineEdit()
        self.mcp_args_input = QLineEdit()
        self.import_mcp_button = QPushButton("导入外部 MCP")
        self.mcp_services = QListWidget()
        self.tabs = QTabWidget()
        self.setObjectName("SettingsDialog")
        self.tabs.setObjectName("SettingsTabs")
        self.tabs.setTabBar(HorizontalSettingsTabBar())
        self.tabs.setTabPosition(QTabWidget.TabPosition.West)
        self.tabs.setDocumentMode(True)
        self.model_providers.setObjectName("ModelProviderList")
        self.mcp_services.setObjectName("McpServiceList")
        for field in (
            self.model_name_input,
            self.model_url_input,
            self.model_id_input,
            self.model_api_key_input,
            self.model_provider_input,
            self.embedding_model_input,
            self.mcp_name_input,
            self.mcp_url_input,
            self.mcp_command_input,
            self.mcp_args_input,
        ):
            field.setObjectName("SettingsInput")
        self.mcp_transport_input.setObjectName("SettingsCombo")
        self.available_models_combo.setObjectName("SettingsCombo")
        self.embedding_backend_combo.setObjectName("SettingsCombo")
        self.probe_models_button.setObjectName("DialogSecondaryButton")
        self.refresh_model_button.setObjectName("DialogSecondaryButton")
        self.rollback_model_button.setObjectName("DialogSecondaryButton")
        self.manual_model_button.setObjectName("DialogSecondaryButton")
        self.import_model_button.setObjectName("DialogPrimaryButton")
        self.delete_model_button.setObjectName("DialogSecondaryButton")
        self.import_mcp_button.setObjectName("DialogPrimaryButton")

        self.setWindowTitle("设置")
        self.setModal(False)
        self.resize(720, 520)

        self._build_ui()
        self.refresh()
        self._model_refresh_worker: ModelRefreshWorker | None = None
        self._probe_worker: ModelProbeWorker | None = None
        self.probe_models_button.clicked.connect(self._probe_models)
        self.refresh_model_button.clicked.connect(self._refresh_selected_model_provider)
        self.rollback_model_button.clicked.connect(self._rollback_model_settings)
        self.manual_model_button.clicked.connect(lambda checked=False: self._show_manual_model_input(True))
        self.available_models_combo.currentTextChanged.connect(self._apply_probed_model)
        self.import_model_button.clicked.connect(self._import_model)
        self.delete_model_button.clicked.connect(self._delete_model)
        self.import_mcp_button.clicked.connect(self._import_mcp_service)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        title = QLabel("设置")
        title.setObjectName("DialogTitle")
        subtitle = QLabel("模型、外部 MCP 与运行入口统一收纳")
        subtitle.setObjectName("DialogSubtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        model_status = QFrame()
        model_status.setObjectName("SettingsStatus")
        model_status_layout = QHBoxLayout(model_status)
        model_status_layout.setContentsMargins(12, 8, 12, 8)
        model_status_layout.setSpacing(10)
        status_text = QLabel("当前模型")
        status_text.setObjectName("SectionTitle")
        status_column = QVBoxLayout()
        status_column.setContentsMargins(0, 0, 0, 0)
        status_column.setSpacing(2)
        status_column.addWidget(self.current_model_value)
        status_column.addWidget(self.current_model_source)
        model_status_layout.addWidget(status_text)
        model_status_layout.addLayout(status_column)
        model_status_layout.addStretch()
        root.addWidget(model_status)

        model_tab = QWidget()
        model_layout = QVBoxLayout(model_tab)
        model_layout.setContentsMargins(0, 0, 0, 0)
        model_layout.setSpacing(6)

        model_form = QFrame()
        model_form_layout = QFormLayout(model_form)
        model_form_layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        model_form_layout.setFormAlignment(Qt.AlignmentFlag.AlignTop)
        self.model_name_input.setPlaceholderText("显示名称，例如 Local Qwen")
        self.model_url_input.setPlaceholderText("URL，例如 http://127.0.0.1:11434/v1")
        self.model_id_input.setPlaceholderText("模型名字，例如 qwen2.5:7b 或 gpt-4.1-mini")
        self.model_api_key_input.setPlaceholderText("API Key，可留空")
        self.model_api_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.model_provider_input.setPlaceholderText("提供方类型，例如 openai-compatible")
        self.embedding_model_input.setPlaceholderText("向量模型，可留空，例如 text-embedding-3-small")
        model_form_layout.addRow("名称", self.model_name_input)
        model_form_layout.addRow("URL", self.model_url_input)
        model_form_layout.addRow("API Key", self.model_api_key_input)
        model_form_layout.addRow("提供方", self.model_provider_input)
        model_form_layout.addRow("可用模型", self.available_models_combo)
        model_form_layout.addRow("模型", self.model_id_input)
        self.embedding_backend_combo.addItem("本地模型（bge-small-zh-v1.5-int8）", "local")
        self.embedding_backend_combo.addItem("远程 API（使用模型配置里的向量模型）", "remote")
        self.embedding_backend_combo.currentIndexChanged.connect(self._save_embedding_backend)
        model_form_layout.addRow("向量来源", self.embedding_backend_combo)
        model_form_layout.addRow("向量模型", self.embedding_model_input)
        self._set_form_field_hidden(model_form_layout, self.model_name_input, True)
        self._set_form_field_hidden(model_form_layout, self.model_provider_input, True)
        self._set_form_field_hidden(model_form_layout, self.available_models_combo, True)
        self._set_form_field_hidden(model_form_layout, self.model_id_input, True)
        model_layout.addWidget(model_form)
        model_layout.addWidget(self.probe_models_button)
        model_layout.addWidget(self.refresh_model_button)
        model_layout.addWidget(self.rollback_model_button)
        model_layout.addWidget(self.manual_model_button)
        model_layout.addWidget(self.import_model_button)
        model_layout.addWidget(self.delete_model_button)
        self.model_providers.setMinimumHeight(140)
        model_layout.addWidget(self.model_providers, stretch=1)

        mcp_tab = QWidget()
        mcp_layout = QVBoxLayout(mcp_tab)
        mcp_layout.setContentsMargins(0, 0, 0, 0)
        mcp_layout.setSpacing(6)

        mcp_form = QFrame()
        mcp_form_layout = QFormLayout(mcp_form)
        mcp_form_layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        mcp_form_layout.setFormAlignment(Qt.AlignmentFlag.AlignTop)
        self.mcp_name_input.setPlaceholderText("服务名称，例如 Filesystem MCP")
        self.mcp_url_input.setPlaceholderText("URL 或 endpoint，例如 http://127.0.0.1:3000/mcp")
        self.mcp_transport_input.addItems(["stdio", "http"])
        self.mcp_command_input.setPlaceholderText("命令，可留空，例如 npx")
        self.mcp_args_input.setPlaceholderText("参数，可留空，用空格分隔")
        mcp_form_layout.addRow("名称", self.mcp_name_input)
        mcp_form_layout.addRow("URL", self.mcp_url_input)
        mcp_form_layout.addRow("传输", self.mcp_transport_input)
        mcp_form_layout.addRow("命令", self.mcp_command_input)
        mcp_form_layout.addRow("参数", self.mcp_args_input)
        mcp_layout.addWidget(mcp_form)
        mcp_layout.addWidget(self.import_mcp_button)
        self.mcp_services.setMaximumHeight(88)
        mcp_layout.addWidget(self.mcp_services)

        self.tabs.addTab(model_tab, "模型")
        self.tabs.addTab(mcp_tab, "MCP")
        root.addWidget(self.tabs, stretch=1)

        footer = QHBoxLayout()
        footer.addStretch()
        close_button = QPushButton("关闭")
        close_button.setObjectName("DialogSecondaryButton")
        close_button.clicked.connect(self.close)
        footer.addWidget(close_button)
        root.addLayout(footer)

    def _set_form_field_hidden(self, form: QFormLayout, field: QWidget, hidden: bool) -> None:
        label = form.labelForField(field)
        if label is not None:
            label.setHidden(hidden)
        field.setHidden(hidden)

    def refresh(self) -> None:
        settings = load_settings()
        self.current_model_value.setObjectName("CurrentModelValue")
        self.current_model_source.setObjectName("ModelSourceValue")
        self.current_model_value.setText(f"当前模型: {settings.model_name}")
        self.current_model_source.setText(
            f"配置值: {settings.configured_model_name} · 来源: {settings.model.source}"
        )
        self.tabs.setCurrentIndex(min(self.tabs.currentIndex(), self.tabs.count() - 1))
        embedding_settings = load_embedding_settings()
        self.embedding_backend_combo.blockSignals(True)
        backend_index = self.embedding_backend_combo.findData(embedding_settings.backend)
        self.embedding_backend_combo.setCurrentIndex(backend_index if backend_index >= 0 else 0)
        self.embedding_backend_combo.blockSignals(False)
        self._refresh_model_providers()
        self._refresh_mcp_services()

    def _save_embedding_backend(self, *_args: object) -> None:
        backend = self.embedding_backend_combo.currentData()
        if not isinstance(backend, str):
            return
        current = load_embedding_settings()
        save_embedding_settings(
            EmbeddingSettings(
                backend=backend,
                local_model_dir=current.local_model_dir,
            )
        )

    def _refresh_model_providers(self) -> None:
        self.model_providers.clear()
        providers = list_model_provider_settings()
        if not providers:
            item = QListWidgetItem("暂无已导入模型")
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.model_providers.addItem(item)
            return
        for provider in providers:
            suffix = f" · {len(provider.available_models)} 个可用模型" if provider.available_models else ""
            item = QListWidgetItem(f"{provider.name} · {provider.model_name} · {provider.base_url}{suffix}")
            item.setData(Qt.ItemDataRole.UserRole, provider.name)
            self.model_providers.addItem(item)

    def _refresh_mcp_services(self) -> None:
        self.mcp_services.clear()
        services = list_mcp_service_settings()
        if not services:
            self.mcp_services.addItem("暂无已导入的 MCP 服务")
            return
        for service in services:
            self.mcp_services.addItem(f"{service.name} · {service.transport} · {service.endpoint}")

    def _import_model(self) -> None:
        base_url = self.model_url_input.text().strip()
        model_name = self.model_id_input.text().strip()
        if not base_url or not model_name:
            return
        available_models = self._available_model_items()
        if model_name not in available_models:
            available_models = (*available_models, model_name)
        import_model_provider_setting(
            name=self.model_name_input.text().strip() or self._default_model_provider_name(base_url, model_name),
            base_url=base_url,
            model_name=model_name,
            api_key=self.model_api_key_input.text().strip(),
            provider=self.model_provider_input.text().strip() or "openai-compatible",
            available_models=available_models,
            embedding_model=self.embedding_model_input.text().strip(),
        )
        for field in (
            self.model_name_input,
            self.model_url_input,
            self.model_id_input,
            self.model_api_key_input,
            self.embedding_model_input,
        ):
            field.clear()
        self.available_models_combo.clear()
        self._show_manual_model_input(False)
        self._show_available_models(False)
        self.refresh()
        parent = self.parent()
        if hasattr(parent, "_refresh_model_selector"):
            parent._refresh_model_selector()

    def _delete_model(self) -> None:
        item = self.model_providers.currentItem()
        if item is None:
            return
        provider_name = item.data(Qt.ItemDataRole.UserRole)
        if not provider_name:
            return
        result = QMessageBox.question(
            self,
            "删除模型",
            f"确定删除模型配置“{provider_name}”吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if result != QMessageBox.StandardButton.Yes:
            return
        delete_model_provider_setting(str(provider_name))
        self.refresh()
        parent = self.parent()
        if hasattr(parent, "_refresh_model_selector"):
            parent._refresh_model_selector()

    def _refresh_selected_model_provider(self) -> None:
        item = self.model_providers.currentItem()
        provider_name = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if not provider_name:
            QMessageBox.warning(self, "更新失败", "请先选择一个已保存的模型配置。")
            return
        if self._model_refresh_worker is not None and self._model_refresh_worker.isRunning():
            return
        self.refresh_model_button.setEnabled(False)
        worker = ModelRefreshWorker(str(provider_name), self)
        self._model_refresh_worker = worker
        worker.completed.connect(self._on_model_refresh_completed)
        worker.failed.connect(self._on_model_refresh_failed)
        worker.finished.connect(lambda: worker.deleteLater())
        worker.start()

    def _on_model_refresh_completed(self, result: ModelRefreshResult) -> None:
        self.refresh_model_button.setEnabled(True)
        self._model_refresh_worker = None
        self.refresh()
        parent = self.parent()
        if hasattr(parent, "_refresh_model_selector"):
            parent._refresh_model_selector()
        if result.current_model_available:
            QMessageBox.information(self, "更新完成", f"已更新 {result.provider.name}，发现 {len(result.models)} 个模型。")
        else:
            detail = result.validation_error or "当前模型不在上游模型列表中。"
            QMessageBox.warning(self, "当前模型不可用", f"已更新 {result.provider.name}，但当前模型不可用：{detail}")

    def _on_model_refresh_failed(self, message: str) -> None:
        self.refresh_model_button.setEnabled(True)
        self._model_refresh_worker = None
        QMessageBox.warning(self, "更新失败", message)

    def _rollback_model_settings(self) -> None:
        result = QMessageBox.question(
            self,
            "回滚模型配置",
            "确定恢复上一次模型配置吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if result != QMessageBox.StandardButton.Yes:
            return
        try:
            restored = rollback_model_provider_settings()
        except Exception as exc:
            QMessageBox.warning(self, "回滚失败", str(exc))
            return
        self.refresh()
        parent = self.parent()
        if hasattr(parent, "_refresh_model_selector"):
            parent._refresh_model_selector()
        QMessageBox.information(self, "回滚完成", f"已恢复 {len(restored)} 个模型配置。")

    def _probe_models(self) -> None:
        name = self.model_name_input.text().strip() or "probe"
        base_url = self.model_url_input.text().strip()
        if not base_url:
            QMessageBox.warning(self, "探测失败", "请先填写模型 URL。")
            return
        if self._probe_worker is not None and self._probe_worker.isRunning():
            return
        provider = ModelProviderSettings(
            name=name,
            base_url=base_url,
            model_name=self.model_id_input.text().strip() or "probe",
            api_key=self.model_api_key_input.text().strip(),
            provider=self.model_provider_input.text().strip() or "openai-compatible",
        )
        self.probe_models_button.setEnabled(False)
        worker = ModelProbeWorker(provider, self)
        self._probe_worker = worker
        worker.completed.connect(self._on_probe_completed)
        worker.failed.connect(self._on_probe_failed)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _on_probe_completed(self, models: list[str]) -> None:
        self.probe_models_button.setEnabled(True)
        self._probe_worker = None
        self.available_models_combo.clear()
        if not models:
            self._show_available_models(False)
            self._show_manual_model_input(True)
            return
        self.available_models_combo.addItems(list(models))
        self._show_available_models(True)
        self.model_id_input.setText(models[0])
        self._show_manual_model_input(False)

    def _on_probe_failed(self, message: str) -> None:
        self.probe_models_button.setEnabled(True)
        self._probe_worker = None
        self.available_models_combo.clear()
        self._show_available_models(False)
        self._show_manual_model_input(True)
        QMessageBox.warning(self, "探测失败", message)

    def _apply_probed_model(self, model_name: str) -> None:
        if model_name:
            self.model_id_input.setText(model_name)

    def _available_model_items(self) -> tuple[str, ...]:
        models: list[str] = []
        for index in range(self.available_models_combo.count()):
            model = self.available_models_combo.itemText(index).strip()
            if model and model not in models:
                models.append(model)
        return tuple(models)

    def _show_available_models(self, visible: bool) -> None:
        form = self.available_models_combo.parent().layout()
        if isinstance(form, QFormLayout):
            self._set_form_field_hidden(form, self.available_models_combo, not visible)

    def _show_manual_model_input(self, visible: bool = True) -> None:
        form = self.model_id_input.parent().layout()
        if isinstance(form, QFormLayout):
            self._set_form_field_hidden(form, self.model_id_input, not visible)

    @staticmethod
    def _default_model_provider_name(base_url: str, model_name: str) -> str:
        host = urlparse(base_url).hostname or base_url.split("/")[0] or "model"
        return f"{host} · {model_name}"

    def closeEvent(self, event) -> None:
        for worker in (self._model_refresh_worker, self._probe_worker):
            if worker is not None and worker.isRunning() and not worker.wait(3000):
                event.ignore()
                return
        event.accept()

    def _import_mcp_service(self) -> None:
        name = self.mcp_name_input.text().strip()
        endpoint = self.mcp_url_input.text().strip()
        if not name or not endpoint:
            return
        args = tuple(part for part in self.mcp_args_input.text().split() if part)
        import_mcp_service_setting(
            endpoint,
            name=name,
            transport=self.mcp_transport_input.currentText(),
            command=self.mcp_command_input.text().strip(),
            args=args,
        )
        for field in (
            self.mcp_name_input,
            self.mcp_url_input,
            self.mcp_command_input,
            self.mcp_args_input,
        ):
            field.clear()
        self.refresh()
