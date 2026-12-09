from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

DISCLOSURE = "Educational research, not investment advice. No returns are promised."


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Evidence(Frozen):
    id: str
    source: str
    url: str | None
    domain: str | None
    tier: Literal[1, 2, 3]
    fetched_at: datetime
    text: str
    content_hash: str


class Claim(Frozen):
    claim: str = Field(min_length=1, max_length=500)
    doc_id: str
    quote: str = Field(min_length=1, max_length=1500)
    span: tuple[int, int]

    @model_validator(mode="after")
    def valid_span(self):
        if not 0 <= self.span[0] < self.span[1]:
            raise ValueError("Invalid span")
        return self


MarketEvent = Literal["fraud", "probe", "default", "resignation", "raid", "downgrade"]


class Extraction(Frozen):
    ticker: str
    direction: Literal["positive", "negative", "neutral"]
    evidence: Claim
    event_kind: MarketEvent | None = None
    event_date: date | None = None
    event_reference: str | None = Field(default=None, min_length=3, max_length=60)


class JudgeDecisions(Frozen):
    allowed: list[StrictBool] = Field(max_length=15)


class Extractions(Frozen):
    claims: list[Extraction] = Field(max_length=30)


class Nudge(Frozen):
    points: float = Field(ge=-8, le=8)
    evidence: Claim


class Forecast(Frozen):
    ticker: str
    as_of: date
    issued_at: datetime
    horizon: Literal[20] = 20
    quant_probability: float = Field(ge=0, le=1)
    probability: float = Field(ge=0.35, le=0.65)
    history_source: str
    price_doc_ids: tuple[str, ...] = ()
    nudges: tuple[Nudge, ...] = ()
    disclosure: str = DISCLOSURE


class Allocation(Frozen):
    ticker: str
    sector: str
    weight: float


class Constraint(Frozen):
    name: str
    passed: bool
    detail: str


class Portfolio(Frozen):
    allocations: tuple[Allocation, ...]
    cash: float
    drawdown: float | None
    constraints: tuple[Constraint, ...]
    disclosure: str = DISCLOSURE
