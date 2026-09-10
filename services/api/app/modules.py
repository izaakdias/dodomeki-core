from dataclasses import dataclass
from typing import Literal

ModuleAvailability = Literal["active", "available", "beta", "locked"]


@dataclass(frozen=True, slots=True)
class ModuleDefinition:
    key: str
    name: str
    description: str
    availability: ModuleAvailability
    default_enabled: bool
    prerequisites: tuple[str, ...]
    parameters: tuple[str, ...]


MODULE_CATALOG: tuple[ModuleDefinition, ...] = (
    ModuleDefinition(
        key="churn",
        name="Churn",
        description="Identifica usuários em risco e explica os sinais que mais contribuíram.",
        availability="active",
        default_enabled=True,
        prerequisites=("events",),
        parameters=("positive_event", "prediction_window_days", "minimum_activity_days"),
    ),
    ModuleDefinition(
        key="event_discovery",
        name="Event Discovery",
        description="Encontra eventos instrumentados na codebase com consentimento read-only.",
        availability="available",
        default_enabled=False,
        prerequisites=("read_only_repository_consent",),
        parameters=("repository_url", "ref", "include_paths"),
    ),
    ModuleDefinition(
        key="conversion",
        name="Conversão",
        description="Prioriza usuários com maior intenção de conversão e sugere a próxima ação.",
        availability="available",
        default_enabled=False,
        prerequisites=("conversion_event",),
        parameters=("positive_event", "prediction_window_days", "action_by_intent"),
    ),
    ModuleDefinition(
        key="ltv",
        name="LTV",
        description="Estima valor futuro por usuário a partir de receita e horizonte configurados.",
        availability="beta",
        default_enabled=False,
        prerequisites=("revenue_mapping",),
        parameters=("revenue_event", "revenue_property", "horizon_days", "currency"),
    ),
    ModuleDefinition(
        key="actions",
        name="Next Best Action",
        description="Transforma sinais de risco e intenção em recomendações operacionais.",
        availability="beta",
        default_enabled=False,
        prerequisites=("churn_or_conversion_signal",),
        parameters=("actions", "execution_mode", "cooldown_minutes"),
    ),
    ModuleDefinition(
        key="anomalies",
        name="Anomalias",
        description="Aponta comportamentos fora do padrão por coorte e feature.",
        availability="beta",
        default_enabled=False,
        prerequisites=("cohort_events",),
        parameters=("minimum_cohort_size", "z_score_threshold", "lookback_days"),
    ),
    ModuleDefinition(
        key="ranking",
        name="Ranking",
        description="Ordena candidatos com feedback e exploração controlada.",
        availability="locked",
        default_enabled=False,
        prerequisites=("candidate_feedback",),
        parameters=("limit", "exploration_epsilon"),
    ),
)


def get_module_definition(module_key: str) -> ModuleDefinition | None:
    return next((module for module in MODULE_CATALOG if module.key == module_key), None)
