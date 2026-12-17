"""Declarative module/page/capability routing for the wealth map."""
from __future__ import annotations

from dataclasses import dataclass, field
import platform
import sys
from typing import Callable


@dataclass(frozen=True)
class ModuleDefinition:
    module_id: str
    name: str
    version: str = "1.0"
    required_providers: tuple[str, ...] = ()
    required_capabilities: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ("financial_truth",)
    menu_group: str = "资产"
    release_scope: str = "WINDOWS_RC4"


class ModuleRegistry:
    def __init__(self):
        self._modules = {}

    def register(self, definition):
        if definition.module_id in self._modules:
            raise ValueError(f"模块已注册：{definition.module_id}")
        self._modules[definition.module_id] = definition

    def get(self, module_id):
        return self._modules.get(module_id)

    def all(self):
        return tuple(self._modules.values())


class PageRegistry:
    def __init__(self):
        self._factories: dict[str, Callable] = {}
        self._pages = {}

    def register(self, module_id, page_factory):
        self._factories[module_id] = page_factory

    def page(self, module_id):
        if module_id not in self._pages:
            factory = self._factories.get(module_id)
            if factory is None:
                raise KeyError(f"模块页面尚未注册：{module_id}")
            self._pages[module_id] = factory()
        return self._pages[module_id]


class CapabilityRegistry:
    def __init__(self, modules, packaged=False):
        self.modules = modules
        self.packaged = packaged

    def manifest(self):
        return [{
            "module_id": item.module_id, "installed": True,
            "packaged": self.packaged, "provider_ready": not item.required_providers,
            "readable": True, "operable": item.module_id not in {"insurance", "goal_education", "goal_retirement"},
            "source_only": False, "windows_available": platform.system() == "Windows",
            "release_scope": item.release_scope,
        } for item in self.modules.all()]


class WealthDetailRouter:
    def __init__(self, owner, modules, pages):
        self.owner, self.modules, self.pages = owner, modules, pages
        self.active_page = None

    def open(self, module_id, context=None):
        definition = self.modules.get(module_id)
        if definition is None:
            raise ValueError(f"未知模块：{module_id}")
        page = self.pages.page(module_id)
        if self.owner.pages.indexOf(page) < 0:
            self.owner.pages.addWidget(page)
        if hasattr(page, "refresh"):
            page.refresh(context or {})
        self.active_page = page
        self.owner.show_module_page(page, definition.name,
            "数据来自统一 Financial Truth 与模块证据；本页不重新计算家庭财务事实。")

    def refresh_active(self):
        if self.active_page is not None and hasattr(self.active_page, "refresh"):
            self.active_page.refresh({})


def create_default_router(owner):
    from src.ui.wealth_modules import FixedAssetsPage, PortfolioModuleDetailPage, WealthModuleDetailPage

    modules = ModuleRegistry()
    definitions = [
        ModuleDefinition("cash_management", "现金管理", menu_group="资产"),
        ModuleDefinition("insurance", "保险保障", menu_group="保障"),
        ModuleDefinition("goal_education", "教育金", menu_group="规划"),
        ModuleDefinition("goal_retirement", "退休生活", menu_group="规划"),
        ModuleDefinition("equity_portfolio", "权益基金", required_providers=("MARKET_DATA",)),
        ModuleDefinition("bond_portfolio", "债券投资", required_providers=("MARKET_DATA",)),
        ModuleDefinition("gold", "黄金配置", required_providers=("MARKET_DATA",)),
        ModuleDefinition("real_estate", "住宅", required_providers=("REAL_ESTATE_COMPARABLES",), menu_group="固定资产"),
        ModuleDefinition("vehicle", "车辆", required_providers=("USED_CAR_COMPARABLES",), menu_group="固定资产"),
        ModuleDefinition("camera_gear", "摄影器材", required_providers=("SECONDHAND_MARKET",), menu_group="固定资产"),
        ModuleDefinition("electronics", "电子产品", required_providers=("SECONDHAND_MARKET",), menu_group="固定资产"),
    ]
    pages = PageRegistry()
    fixed = {"real_estate", "vehicle", "camera_gear", "electronics"}
    portfolio = {"cash_management", "equity_portfolio", "bond_portfolio", "gold", "goal_retirement"}
    for definition in definitions:
        modules.register(definition)
        if definition.module_id in fixed:
            factory = lambda d=definition: FixedAssetsPage(owner, d)
        elif definition.module_id in portfolio:
            factory = lambda d=definition: PortfolioModuleDetailPage(owner, d)
        else:
            factory = lambda d=definition: WealthModuleDetailPage(owner, d)
        pages.register(definition.module_id, factory)
    owner.module_registry = modules
    owner.page_registry = pages
    owner.capability_registry = CapabilityRegistry(modules, packaged=bool(getattr(sys, "frozen", False)))
    return WealthDetailRouter(owner, modules, pages)
