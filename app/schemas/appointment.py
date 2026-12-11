"""Esquemas Pydantic: citas."""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Literal, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domain.models import AppointmentCreate
from app.domain.phone_numbers import normalize_customer_phone
from app.schemas.customer import CUSTOMER_EMBEDDED_IN_APPOINTMENT_DESCRIPTION, CustomerCreate

_DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DESIGN_LABEL = "Descripción del diseño"
_OBSERVATIONS_LABEL = "Observaciones"
_DESIGN_SECTION_RE = re.compile(
    rf"(?:^|\n){re.escape(_DESIGN_LABEL)}:\s*(.*?)(?=\n{re.escape(_OBSERVATIONS_LABEL)}:|\Z)",
    re.IGNORECASE | re.DOTALL,
)
_OBSERVATIONS_SECTION_RE = re.compile(
    rf"(?:^|\n){re.escape(_OBSERVATIONS_LABEL)}:\s*(.*)\Z",
    re.IGNORECASE | re.DOTALL,
)


def split_appointment_detail(detail: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """Extrae descripción y observaciones desde el campo legacy `detail`."""
    raw = (detail or "").strip()
    if not raw:
        return None, None

    design_match = _DESIGN_SECTION_RE.search(raw)
    observations_match = _OBSERVATIONS_SECTION_RE.search(raw)
    if design_match or observations_match:
        design = design_match.group(1).strip() if design_match else ""
        observations = observations_match.group(1).strip() if observations_match else ""
        return design or None, observations or None

    return raw, None


def compose_appointment_detail(
    detail: Optional[str] = None,
    design_description: Optional[str] = None,
    observations: Optional[str] = None,
) -> Optional[str]:
    """Combina campos nuevos en `detail` sin romper clientes legacy."""
    design = (design_description or "").strip()
    obs = (observations or "").strip()
    legacy = (detail or "").strip()

    if not design and not obs:
        return legacy or None

    parts: list[str] = []
    if design:
        parts.append(f"{_DESIGN_LABEL}: {design}")
    elif legacy:
        parts.append(f"{_DESIGN_LABEL}: {legacy}")
    if obs:
        parts.append(f"{_OBSERVATIONS_LABEL}: {obs}")
    return "\n".join(parts) or None


def normalize_appointment_datetime_string(v: str) -> str:
    """
    Normaliza a 'YYYY-MM-DD HH:MM:00' para MySQL DATETIME.
    Acepta YYYY-MM-DD (legacy → 09:00), YYYY-MM-DD HH:MM, YYYY-MM-DD HH:MM:SS o ISO con T.
    """
    raw = (v or "").strip().replace("T", " ")
    if not raw:
        raise ValueError("La fecha/hora de la cita no puede estar vacía.")
    if _DATE_ONLY.match(raw) and len(raw) == 10:
        datetime.strptime(raw, "%Y-%m-%d")
        return f"{raw} 09:00:00"
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            dt = datetime.strptime(raw, fmt)
            return dt.strftime("%Y-%m-%d %H:%M:00")
        except ValueError:
            continue
    raise ValueError("Usa AAAA-MM-DD o AAAA-MM-DD HH:MM (hora local de la cita).")


class AppointmentCreateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, populate_by_name=True)

    name: str = Field(..., min_length=1, max_length=200)
    phone: str = Field(..., min_length=5, max_length=40)
    service: str = Field(..., min_length=1, max_length=120)
    date: str = Field(
        ...,
        description="YYYY-MM-DD o YYYY-MM-DD HH:MM (se guarda como DATETIME).",
    )
    detail: Optional[str] = Field(None, max_length=5000)
    design_description: Optional[str] = Field(
        default=None,
        max_length=5000,
        validation_alias=AliasChoices(
            "design_description",
            "designDescription",
            "descripcion_diseno",
            "description",
        ),
    )
    observations: Optional[str] = Field(
        default=None,
        max_length=5000,
        validation_alias=AliasChoices("observations", "observaciones", "notes"),
    )
    deposit: float = Field(ge=0, default=0)
    total_amount: float = Field(ge=0, default=0)
    pending_balance: float = Field(ge=0, default=0)
    transfer_amount: float = Field(ge=0, default=0)
    cash_amount: float = Field(ge=0, default=0)
    quoted_transfer_amount: float = Field(
        ge=0,
        default=0,
        description="Cotización en transferencia (no es abono ni resta saldo).",
    )
    quoted_cash_amount: float = Field(
        ge=0,
        default=0,
        description="Cotización en efectivo (no es abono ni resta saldo).",
    )
    is_priority: bool = Field(default=False, description="Cita prioritaria (etiqueta roja en agenda).")
    assigned_panel_user_id: int = Field(
        ...,
        ge=1,
        description="Usuario del panel (tatuador o perforador) al que se asigna el horario de la cita.",
    )
    customer_id: Optional[int] = Field(default=None, ge=1)
    customer: Optional[CustomerCreate] = Field(
        default=None,
        description=CUSTOMER_EMBEDDED_IN_APPOINTMENT_DESCRIPTION,
    )

    @field_validator("date")
    @classmethod
    def date_ok(cls, v: str) -> str:
        return normalize_appointment_datetime_string(v)

    @field_validator("phone", mode="before")
    @classmethod
    def phone_ok(cls, v: object) -> str:
        return normalize_customer_phone(None if v is None else str(v), required=True) or ""

    @model_validator(mode="after")
    def abono_split_matches_deposit(self):
        dep = round(float(self.deposit or 0), 2)
        tr = round(float(self.transfer_amount or 0), 2)
        cash = round(float(self.cash_amount or 0), 2)
        if dep <= 0.009:
            object.__setattr__(self, "transfer_amount", 0.0)
            object.__setattr__(self, "cash_amount", 0.0)
            return self
        if tr <= 0.009 and cash <= 0.009:
            object.__setattr__(self, "cash_amount", dep)
            object.__setattr__(self, "transfer_amount", 0.0)
            return self
        if round(tr + cash, 2) != dep:
            raise ValueError("Transferencia + efectivo debe ser igual al valor del abono.")
        return self


def appointment_request_to_domain(req: AppointmentCreateRequest) -> AppointmentCreate:
    """Convierte el cuerpo validado de la API al dataclass de persistencia."""
    return AppointmentCreate(
        name=req.name,
        phone=req.phone,
        service=req.service,
        date=req.date,
        detail=compose_appointment_detail(req.detail, req.design_description, req.observations),
        deposit=req.deposit,
        total_amount=req.total_amount,
        pending_balance=req.pending_balance,
        transfer_amount=float(req.transfer_amount or 0),
        cash_amount=float(req.cash_amount or 0),
        quoted_transfer_amount=float(req.quoted_transfer_amount or 0),
        quoted_cash_amount=float(req.quoted_cash_amount or 0),
        is_priority=bool(req.is_priority),
        customer_id=req.customer_id,
        customer=req.customer.model_dump(mode="json") if req.customer is not None else None,
        assigned_panel_user_id=int(req.assigned_panel_user_id),
    )


class AppointmentListItem(BaseModel):
    """Fila típica de `SELECT * FROM appointments` (campos opcionales por versiones de esquema)."""
    model_config = ConfigDict(extra="ignore")

    id: int
    customer_name: Optional[str] = None
    phone: Optional[str] = None
    service_type: Optional[str] = None
    detail: Optional[str] = None
    design_description: Optional[str] = None
    designDescription: Optional[str] = None
    descripcion_diseno: Optional[str] = None
    description: Optional[str] = None
    observations: Optional[str] = None
    observaciones: Optional[str] = None
    notes: Optional[str] = None
    appointment_date: Optional[date | datetime | str] = None
    deposit: Optional[float] = None
    total_amount: Optional[float] = None
    pending_balance: Optional[float] = None
    quoted_transfer_amount: Optional[float] = None
    quoted_cash_amount: Optional[float] = None
    customer_credit: Optional[float] = None
    status: Optional[str] = None
    is_priority: Optional[bool] = None
    customer_id: Optional[int] = None
    created_at: Optional[datetime | str] = None
    has_signed_contract: bool = Field(default=False, description="True si existe fila en contracts para esta cita.")
    contract_pending_artist_signature: bool = Field(
        default=False,
        description="True si hay contrato pero falta una firma válida del profesional (tatuador/perforador).",
    )
    assigned_panel_user_id: Optional[int] = None
    assigned_username: Optional[str] = None
    assigned_first_name: Optional[str] = None
    assigned_last_name: Optional[str] = None
    assigned_role: Optional[str] = None
    assigned_store_id: Optional[int] = None

    @model_validator(mode="after")
    def fill_split_detail_fields(self):
        design, observations = split_appointment_detail(self.detail)
        if self.design_description is None:
            object.__setattr__(self, "design_description", design)
        canonical_design = self.design_description
        for attr in ("designDescription", "descripcion_diseno", "description"):
            if getattr(self, attr) is None:
                object.__setattr__(self, attr, canonical_design)
        if self.observations is None:
            object.__setattr__(self, "observations", observations)
        canonical_observations = self.observations
        for attr in ("observaciones", "notes"):
            if getattr(self, attr) is None:
                object.__setattr__(self, attr, canonical_observations)
        return self


class AppointmentStatusUpdateRequest(BaseModel):
    """Si `status` es Cancelada, `on_cancel_abono` decide qué hacer con el abono de la fila."""

    model_config = ConfigDict(str_strip_whitespace=True)

    status: str = Field(..., min_length=1, max_length=30)
    on_cancel_abono: Optional[Literal["credito_cliente", "devolucion"]] = Field(
        default=None,
        description="Cancelada: registrar abono como crédito interno para el cliente, o darlo por devuelto (sin crédito).",
    )

    @field_validator("status")
    @classmethod
    def status_ok(cls, v: str) -> str:
        valid = {"Agendada", "Reprogramada", "Cancelada", "Finalizada"}
        if v not in valid:
            raise ValueError("status inválido")
        return v

    @model_validator(mode="after")
    def default_cancel_abono(self):
        """Compatibilidad: si no llega modo y se cancela, se usa crédito al cliente como antes."""
        if self.status == "Cancelada" and self.on_cancel_abono is None:
            object.__setattr__(self, "on_cancel_abono", "credito_cliente")
        return self


class AppointmentRescheduleRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, populate_by_name=True)

    date: str = Field(..., description="YYYY-MM-DD o YYYY-MM-DD HH:MM")
    detail: Optional[str] = Field(None, max_length=5000)
    design_description: Optional[str] = Field(
        default=None,
        max_length=5000,
        validation_alias=AliasChoices(
            "design_description",
            "designDescription",
            "descripcion_diseno",
            "description",
        ),
    )
    observations: Optional[str] = Field(
        default=None,
        max_length=5000,
        validation_alias=AliasChoices("observations", "observaciones", "notes"),
    )

    @field_validator("date")
    @classmethod
    def date_ok(cls, v: str) -> str:
        return normalize_appointment_datetime_string(v)


class AppointmentClockRequest(BaseModel):
    """Hora de la cita al firmar, sin marcarla como reprogramada."""

    model_config = ConfigDict(str_strip_whitespace=True)

    date: str = Field(..., description="YYYY-MM-DD HH:MM")

    @field_validator("date")
    @classmethod
    def date_ok(cls, v: str) -> str:
        return normalize_appointment_datetime_string(v)


class AppointmentMetaPatchRequest(BaseModel):
    """Actualiza profesional asignado, prioridad y/o texto de detalle (sin fecha/hora)."""

    model_config = ConfigDict(str_strip_whitespace=True, populate_by_name=True)

    assigned_panel_user_id: Optional[int] = Field(default=None, ge=1)
    is_priority: bool = False
    detail: Optional[str] = Field(default=None, max_length=5000)
    design_description: Optional[str] = Field(
        default=None,
        max_length=5000,
        validation_alias=AliasChoices(
            "design_description",
            "designDescription",
            "descripcion_diseno",
            "description",
        ),
    )
    observations: Optional[str] = Field(
        default=None,
        max_length=5000,
        validation_alias=AliasChoices("observations", "observaciones", "notes"),
    )


class AppointmentFinancialUpdateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    total_amount: float = Field(ge=0)
    deposit: float = Field(ge=0)
    pending_balance: float = Field(ge=0)
    quoted_transfer_amount: Optional[float] = Field(default=None, ge=0)
    quoted_cash_amount: Optional[float] = Field(default=None, ge=0)

    @field_validator("pending_balance")
    @classmethod
    def pending_must_match(cls, v: float, info) -> float:
        total = float(info.data.get("total_amount", 0))
        deposit = float(info.data.get("deposit", 0))
        expected = round(total - deposit, 2)
        if expected < 0:
            if round(v, 2) != 0:
                raise ValueError("Si el abono supera el valor del trabajo, el pendiente debe ser 0")
            return v
        if round(v, 2) != expected:
            raise ValueError("pending_balance debe ser total_amount - deposit")
        return v


class AppointmentPaymentCreateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    amount: float = Field(gt=0)
    transfer_amount: float = Field(ge=0, default=0)
    cash_amount: float = Field(ge=0, default=0)
    note: Optional[str] = Field(default=None, max_length=300)
    paid_on: Optional[date] = Field(
        default=None,
        description="Día efectivo del abono (no antes de la fecha actual, según reglas del panel).",
    )

    @field_validator("paid_on")
    @classmethod
    def paid_on_allowed(cls, v: Optional[date]) -> Optional[date]:
        if v is None:
            return None
        if v < date.today():
            raise ValueError("La fecha del abono no puede ser anterior a la fecha actual.")
        return v

    @model_validator(mode="after")
    def split_matches_amount(self):
        amt = round(float(self.amount), 2)
        tr = round(float(self.transfer_amount or 0), 2)
        cash = round(float(self.cash_amount or 0), 2)
        if tr <= 0.009 and cash <= 0.009:
            object.__setattr__(self, "cash_amount", amt)
            object.__setattr__(self, "transfer_amount", 0.0)
            return self
        if round(tr + cash, 2) != amt:
            raise ValueError("Transferencia + efectivo debe ser igual al valor del abono.")
        return self


class AppointmentPaymentPatchRequest(BaseModel):
    """Actualización parcial de un abono registrado (solo administrador; no si verificado)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    amount: Optional[float] = Field(default=None, gt=0)
    transfer_amount: Optional[float] = Field(default=None, ge=0)
    cash_amount: Optional[float] = Field(default=None, ge=0)
    note: Optional[str] = Field(default=None, max_length=300)
    paid_on: Optional[date] = None
    edited_by: int = Field(..., ge=1, description="ID del usuario panel (administrador).")

    @field_validator("paid_on")
    @classmethod
    def paid_on_allowed(cls, v: Optional[date]) -> Optional[date]:
        if v is None:
            return None
        if v < date.today():
            raise ValueError("La fecha del abono no puede ser anterior a la fecha actual.")
        return v

    @model_validator(mode="after")
    def at_least_one(self):
        if (
            self.amount is None
            and self.transfer_amount is None
            and self.cash_amount is None
            and self.note is None
            and self.paid_on is None
        ):
            raise ValueError("Debes enviar al menos un campo a modificar.")
        return self


class AppointmentPaymentItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    appointment_id: int
    amount: float
    transfer_amount: float = 0
    cash_amount: float = 0
    note: Optional[str] = None
    paid_on: Optional[date] = None
    created_at: Optional[datetime | str] = None
    is_verified: bool = False
    verified_at: Optional[datetime | str] = None
    verified_by: Optional[int] = None
    transfer_verified: bool = False
    cash_verified: bool = False


class AppointmentPaymentVerifyRequest(BaseModel):
    """Confirmación de abono por un administrador del panel."""

    model_config = ConfigDict(str_strip_whitespace=True)

    verified_by: int = Field(..., ge=1, description="ID del usuario panel (administrador).")
    transfer_verified: bool = False
    cash_verified: bool = False

    @model_validator(mode="after")
    def at_least_one_medium(self):
        if not self.transfer_verified and not self.cash_verified:
            raise ValueError("Marca si confirmas transferencia, efectivo o ambos.")
        return self


class AppointmentSearchHit(BaseModel):
    """Resultado de búsqueda global de citas (fila lista + etiqueta de recibo)."""

    model_config = ConfigDict(extra="ignore")

    id: int
    customer_name: Optional[str] = None
    appointment_date: Optional[date | datetime | str] = None
    receipt_label: Optional[str] = None
    assigned_username: Optional[str] = None
    assigned_first_name: Optional[str] = None
    assigned_last_name: Optional[str] = None
    assigned_role: Optional[str] = None
    assigned_panel_user_id: Optional[int] = None
    assigned_store_id: Optional[int] = None
    service_type: Optional[str] = None
    detail: Optional[str] = None
    status: Optional[str] = None
    has_signed_contract: bool = False
    contract_pending_artist_signature: bool = False


class AppointmentSearchResponse(BaseModel):
    items: list[AppointmentSearchHit]
    total: int
    limit: int
    offset: int


class AppointmentSigningOtResponse(BaseModel):
    """Código OT activo (o recién generado) para firma del cliente."""

    model_config = ConfigDict(extra="ignore")

    appointment_id: int
    customer_id: Optional[int] = None
    customer_name: Optional[str] = None
    code: Optional[str] = None


class AppointmentReceiptResendRequest(BaseModel):
    """Opciones al reenviar el recibo por WhatsApp / n8n."""

    model_config = ConfigDict(extra="ignore")

    include_abono_amounts: bool = Field(
        default=True,
        description="True: PDF con cajas PRECIO y ABONO. False: oculta esas cajas.",
    )


class AppointmentPaymentReceiptListItem(BaseModel):
    """Metadatos de un recibo PDF (sin el binario)."""

    model_config = ConfigDict(extra="ignore")

    id: int
    appointment_id: int
    customer_id: Optional[int] = None
    appointment_payment_id: Optional[int] = None
    kind: str
    amount: float
    total_amount_snapshot: float
    deposit_after: float
    pending_after: float
    note: Optional[str] = None
    file_name: str
    created_at: Optional[datetime | str] = None
