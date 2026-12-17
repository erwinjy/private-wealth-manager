from dataclasses import dataclass


@dataclass(frozen=True)
class InvestmentCase:
    case_id: str
    entity: str
    period: str
    kind: str
    strategy: str
    verified_results: dict
    core_principles: tuple
    what_is_replicable: tuple
    what_is_not_replicable: tuple
    failure_modes: tuple
    primary_sources: tuple
    last_verified_at: str
    available_at: str

    def __post_init__(self):
        if self.kind not in {'SUCCESS','FAILURE'} or not self.primary_sources or not self.failure_modes:
            raise ValueError('Cases require provenance and failure modes')
