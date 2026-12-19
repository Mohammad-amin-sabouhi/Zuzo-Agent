"""Runtime facade wiring all Zuzo components together."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .accounts import AccountManager
from .agent import Agent
from .config import Config
from .local_models import LocalModelManager
from .providers import ProviderManager
from .skills import SkillManager
from .store import Store
from .updater import Updater


@dataclass
class ZuzoRuntime:
    cfg: Config
    store: Store
    pm: ProviderManager
    skills: SkillManager
    local_models: LocalModelManager
    accounts: AccountManager
    updater: Updater
    agent: Agent

    @classmethod
    def create(cls, cfg: Optional[Config] = None, *, home=None, source_dir=None) -> "ZuzoRuntime":
        cfg = cfg or Config(home=home)
        store = Store(cfg.db_path)
        pm = ProviderManager(cfg)
        skills = SkillManager(store=store, skills_dir=cfg.skills_dir)
        local = LocalModelManager(cfg, pm)
        accounts = AccountManager(cfg)
        updater = Updater(cfg, source_dir=source_dir)
        agent = Agent(cfg, store, pm, skills, local_models=local, accounts=accounts, updater=updater)
        return cls(cfg, store, pm, skills, local, accounts, updater, agent)

    def close(self) -> None:
        self.store.close()
