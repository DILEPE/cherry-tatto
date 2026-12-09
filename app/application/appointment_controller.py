from __future__ import annotations

from typing import Optional

from litestar import Controller, patch, get, post, status_codes
from litestar.datastructures import State
from litestar.exceptions import HTTPException
from litestar.params import Parameter
from litestar.response import Response

from app.schemas.appointment import (
    AppointmentCreateRequest,
    AppointmentFinancialUpdateRequest,
    AppointmentListItem,
    AppointmentPaymentCreateRequest,
    AppointmentPaymentItem,
    AppointmentPaymentPatchRequest,
    AppointmentPaymentReceiptListItem,
    AppointmentReceiptResendRequest,
    AppointmentPaymentVerifyRequest,
    AppointmentClockRequest,
    AppointmentRescheduleRequest,
    AppointmentMetaPatchRequest,
    AppointmentSearchResponse,
    AppointmentSigningOtResponse,
    AppointmentStatusUpdateRequest,
    appointment_request_to_domain,
)
from app.domain.payment_receipt_pdf import receipt_pdf_to_escpos, receipt_pdf_to_png
from app.schemas.common import (
    AppointmentCreatedResponse,
    AppointmentPaymentCreatedResponse,
    MessageResponse,
)


def _query_flag(raw: str | None, *, default: bool) -> bool:
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() not in {"0", "false", "no", "off"}


class AppointmentController(Controller):
    path = "/api/appointments"

    @staticmethod
    def _optional_from_date(value: Optional[str]) -> Optional[str]:
        raw = (value or "").strip()
        if not raw:
            return None
        # YYYY-MM-DD
        if len(raw) != 10 or raw[4] != "-" or raw[7] != "-":
            raise HTTPException(
                detail="from_date debe ser YYYY-MM-DD",
                status_code=400,
            )
        year_s, month_s, day_s = raw.split("-")
        try:
            y, m, d = int(year_s), int(month_s), int(day_s)
            if not (1 <= m <= 12 and 1 <= d <= 31):
                raise ValueError("out of range")
        except ValueError as e:
            raise HTTPException(
                detail="from_date debe ser YYYY-MM-DD",
                status_code=400,
            ) from e
        return f"{y:04d}-{m:02d}-{d:02d}"

    @get()
    async def list_all(
        self,
        state: State,
        assigned_panel_user_id: Optional[int] = Parameter(
            default=None, ge=1, query="assigned_panel_user_id"
        ),
        from_date: Optional[str] = Parameter(
            default=None,
            query="from_date",
            description="Solo citas con fecha de cita >= este día (YYYY-MM-DD).",
        ),
        assigned_store_id: Optional[int] = Parameter(
            default=None, ge=1, query="assigned_store_id"
        ),
    ) -> list[AppointmentListItem]:
        """Lista citas; opcionalmente solo las asignadas a un profesional del panel."""
        try:
            return await state.service.list_appointments(
                assigned_panel_user_id=assigned_panel_user_id,
                from_date=self._optional_from_date(from_date),
                assigned_store_id=assigned_store_id,
            )
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(detail=f"Error al obtener citas: {str(e)}", status_code=500)

    @get("/search")
    async def search_appointments(
        self,
        state: State,
        field: str = Parameter(
            default="name",
            query="field",
            description="name | receipt | document",
        ),
        q: str = Parameter(min_length=1, max_length=120, query="q"),
        limit: int = Parameter(default=10, ge=1, le=50, query="limit"),
        offset: int = Parameter(default=0, ge=0, query="offset"),
        assigned_panel_user_id: Optional[int] = Parameter(
            default=None, ge=1, query="assigned_panel_user_id"
        ),
        from_date: Optional[str] = Parameter(
            default=None,
            query="from_date",
            description="Solo citas con fecha de cita >= este día (YYYY-MM-DD).",
        ),
        assigned_store_id: Optional[int] = Parameter(
            default=None, ge=1, query="assigned_store_id"
        ),
    ) -> AppointmentSearchResponse:
        try:
            return await state.service.search_appointments(
                field=field.strip().lower(),
                term=q.strip(),
                limit=limit,
                offset=offset,
                assigned_panel_user_id=assigned_panel_user_id,
                from_date=self._optional_from_date(from_date),
                assigned_store_id=assigned_store_id,
            )
        except HTTPException:
            raise
        except ValueError as e:
            if str(e) in ("SEARCH_TERM_EMPTY", "SEARCH_FIELD_INVALID"):
                raise HTTPException(detail=str(e), status_code=400) from e
            raise HTTPException(detail=str(e), status_code=400) from e
        except Exception as e:
            raise HTTPException(
                detail=f"Error al buscar citas: {str(e)}",
                status_code=500,
            ) from e

    @get("/work-performed-labels")
    async def work_performed_labels(
        self,
        state: State,
        ids: str = Parameter(
            default="",
            query="ids",
            description="IDs de citas separados por coma (solo se consulta encuesta de tipo de perforación).",
        ),
    ) -> dict[str, str]:
        """Mapa appointment_id → texto (perforación en encuesta), para reportes financieros."""
        parsed: list[int] = []
        for part in (ids or "").split(","):
            part = part.strip()
            if not part:
                continue
            try:
                n = int(part)
            except ValueError:
                continue
            if n > 0:
                parsed.append(n)
        try:
            labels = await state.service.work_performed_labels_for_appointments(parsed)
            return {str(k): v for k, v in labels.items()}
        except Exception as e:
            raise HTTPException(
                detail=f"Error al obtener tipos de trabajo: {str(e)}",
                status_code=500,
            ) from e

    @get("/{appointment_id:int}")
    async def get_one(self, appointment_id: int, state: State) -> AppointmentListItem:
        """Detalle de una cita (mismo formato que el listado)."""
        try:
            return await state.service.get_appointment_detail(appointment_id)
        except ValueError as e:
            raise HTTPException(detail=str(e), status_code=404) from e
        except Exception as e:
            raise HTTPException(detail=f"Error al obtener cita: {str(e)}", status_code=500) from e

    @post(status_code=status_codes.HTTP_201_CREATED)
    async def create(self, data: AppointmentCreateRequest, state: State) -> AppointmentCreatedResponse:
        """
        Crea una nueva cita.
        Si el vendedor la crea desde la tablet, se dispara la confirmación en n8n.

        **Cliente embebido (`customer`):** si el documento aún no existe, puede enviarse el alta sin fecha de nacimiento
        real usando el sentinela documentado en el esquema `CustomerCreate` (`birth_date` de nacimiento pendiente,
        `is_minor=false`, sin expedición de documento). Los datos se completan después con `PUT /api/customers/{id}`.
        """
        try:
            service = state.service
            new_id, customer_id = await service.register_appointment(appointment_request_to_domain(data))
            return AppointmentCreatedResponse(
                id=new_id,
                status="success",
                message="Cita creada y notificación enviada a n8n",
                customer_id=customer_id,
            )
        except ValueError as e:
            raise HTTPException(detail=str(e), status_code=400) from e
        except Exception as e:
            raise HTTPException(detail=f"Error al crear cita: {str(e)}", status_code=400) from e

    @patch("/{appointment_id:int}/status")
    async def update_status(
        self,
        appointment_id: int,
        data: AppointmentStatusUpdateRequest,
        state: State,
    ) -> MessageResponse:
        try:
            await state.service.update_appointment_status(
                appointment_id,
                data.status,
                data.on_cancel_abono if data.status == "Cancelada" else None,
            )
            return MessageResponse(status="success", message=f"Estado actualizado a {data.status}")
        except ValueError as e:
            raise HTTPException(detail=str(e), status_code=404) from e
        except Exception as e:
            raise HTTPException(detail=f"Error al actualizar estado: {str(e)}", status_code=400) from e

    @patch("/{appointment_id:int}/clock")
    async def stamp_clock(
        self,
        appointment_id: int,
        data: AppointmentClockRequest,
        state: State,
    ) -> MessageResponse:
        try:
            await state.service.stamp_appointment_clock(appointment_id, data.date)
            return MessageResponse(status="success", message="Hora de la cita actualizada.")
        except ValueError as e:
            raise HTTPException(detail=str(e), status_code=400) from e
        except Exception as e:
            raise HTTPException(detail=f"Error al actualizar la hora: {str(e)}", status_code=400) from e

    @patch("/{appointment_id:int}/reschedule")
    async def reprogram(
        self,
        appointment_id: int,
        data: AppointmentRescheduleRequest,
        state: State,
    ) -> MessageResponse:
        try:
            await state.service.reprogram_appointment(
                appointment_id,
                data.date,
                data.detail,
                design_description=data.design_description,
                observations=data.observations,
            )
            return MessageResponse(status="success", message="Cita reprogramada correctamente")
        except ValueError as e:
            raise HTTPException(detail=str(e), status_code=404) from e
        except Exception as e:
            raise HTTPException(detail=f"Error al reprogramar cita: {str(e)}", status_code=400) from e

    @patch("/{appointment_id:int}/meta")
    async def patch_meta(
        self,
        appointment_id: int,
        data: AppointmentMetaPatchRequest,
        state: State,
    ) -> MessageResponse:
        try:
            await state.service.patch_appointment_meta_details(
                appointment_id,
                assigned_panel_user_id=data.assigned_panel_user_id,
                is_priority=bool(data.is_priority),
                detail=data.detail,
                design_description=data.design_description,
                observations=data.observations,
            )
            return MessageResponse(status="success", message="Datos de la cita actualizados.")
        except ValueError as e:
            raise HTTPException(detail=str(e), status_code=400) from e
        except Exception as e:
            raise HTTPException(detail=f"Error al actualizar datos: {str(e)}", status_code=400) from e

    @patch("/{appointment_id:int}/financials")
    async def update_financials(
        self,
        appointment_id: int,
        data: AppointmentFinancialUpdateRequest,
        state: State,
    ) -> MessageResponse:
        try:
            await state.service.update_appointment_financials(
                appointment_id,
                data.total_amount,
                data.deposit,
                data.pending_balance,
                quoted_transfer_amount=data.quoted_transfer_amount,
                quoted_cash_amount=data.quoted_cash_amount,
            )
            return MessageResponse(status="success", message="Montos actualizados correctamente")
        except ValueError as e:
            raise HTTPException(detail=str(e), status_code=400) from e
        except Exception as e:
            raise HTTPException(detail=f"Error al actualizar montos: {str(e)}", status_code=400) from e

    @get("/{appointment_id:int}/payments")
    async def list_payments(self, appointment_id: int, state: State) -> list[AppointmentPaymentItem]:
        try:
            rows = await state.service.list_appointment_payments(appointment_id)
            return [AppointmentPaymentItem.model_validate(r) for r in rows]
        except ValueError as e:
            raise HTTPException(detail=str(e), status_code=404) from e
        except Exception as e:
            raise HTTPException(detail=f"Error al obtener historial de abonos: {str(e)}", status_code=400) from e

    @post("/{appointment_id:int}/payments")
    async def add_payment(
        self,
        appointment_id: int,
        data: AppointmentPaymentCreateRequest,
        state: State,
    ) -> AppointmentPaymentCreatedResponse:
        try:
            pid = await state.service.add_appointment_payment(
                appointment_id,
                data.amount,
                data.note,
                data.paid_on,
                data.transfer_amount,
                data.cash_amount,
            )
            return AppointmentPaymentCreatedResponse(
                status="success",
                message="Abono registrado correctamente",
                payment_id=pid,
            )
        except ValueError as e:
            raise HTTPException(detail=str(e), status_code=400) from e
        except Exception as e:
            raise HTTPException(detail=f"Error al registrar abono: {str(e)}", status_code=400) from e

    @patch("/{appointment_id:int}/payments/{payment_id:int}")
    async def patch_payment(
        self,
        appointment_id: int,
        payment_id: int,
        data: AppointmentPaymentPatchRequest,
        state: State,
    ) -> MessageResponse:
        try:
            await state.service.patch_appointment_payment_row(appointment_id, payment_id, data)
            return MessageResponse(status="success", message="Abono actualizado.")
        except ValueError as e:
            raise HTTPException(detail=str(e), status_code=400) from e
        except Exception as e:
            raise HTTPException(detail=f"Error al actualizar el abono: {str(e)}", status_code=400) from e

    @post("/{appointment_id:int}/payments/{payment_id:int}/verify")
    async def verify_payment(
        self,
        appointment_id: int,
        payment_id: int,
        data: AppointmentPaymentVerifyRequest,
        state: State,
    ) -> MessageResponse:
        try:
            await state.service.verify_appointment_payment(
                appointment_id,
                payment_id,
                data.verified_by,
                transfer_verified=data.transfer_verified,
                cash_verified=data.cash_verified,
            )
            return MessageResponse(
                status="success",
                message="Abono verificado: se confirma que el abono ha sido realizado.",
            )
        except ValueError as e:
            raise HTTPException(detail=str(e), status_code=400) from e
        except Exception as e:
            raise HTTPException(detail=f"Error al verificar el abono: {str(e)}", status_code=400) from e

    @get("/{appointment_id:int}/signing-otp")
    async def get_signing_ot(
        self,
        appointment_id: int,
        state: State,
    ) -> AppointmentSigningOtResponse:
        try:
            row = await state.service.get_appointment_signing_ot(appointment_id)
            return AppointmentSigningOtResponse.model_validate(row)
        except ValueError as e:
            raise HTTPException(detail=str(e), status_code=404) from e
        except Exception as e:
            raise HTTPException(detail=f"Error al consultar el código OTP: {str(e)}", status_code=400) from e

    @post("/{appointment_id:int}/signing-otp")
    async def generate_signing_ot(
        self,
        appointment_id: int,
        state: State,
    ) -> AppointmentSigningOtResponse:
        try:
            row = await state.service.generate_appointment_signing_ot(appointment_id)
            return AppointmentSigningOtResponse.model_validate(row)
        except ValueError as e:
            msg = str(e)
            code = 404 if "no encontrada" in msg.lower() else 400
            raise HTTPException(detail=msg, status_code=code) from e
        except Exception as e:
            raise HTTPException(detail=f"Error al generar el código OTP: {str(e)}", status_code=400) from e

    @get("/{appointment_id:int}/receipts")
    async def list_receipts(
        self,
        appointment_id: int,
        state: State,
    ) -> list[AppointmentPaymentReceiptListItem]:
        try:
            rows = await state.service.list_appointment_payment_receipts(appointment_id)
            return [AppointmentPaymentReceiptListItem.model_validate(r) for r in rows]
        except ValueError as e:
            raise HTTPException(detail=str(e), status_code=404) from e
        except Exception as e:
            raise HTTPException(detail=f"Error al listar recibos: {str(e)}", status_code=400) from e

    @get("/{appointment_id:int}/receipts/{receipt_id:int}/pdf")
    async def download_receipt_pdf(
        self,
        appointment_id: int,
        receipt_id: int,
        state: State,
        include_abono_amounts: str | None = Parameter(query="include_abono_amounts", default=None),
        format: str | None = Parameter(query="format", default=None),
    ) -> Response:
        try:
            include_amounts = _query_flag(include_abono_amounts, default=True)
            pdf_bytes, filename = await state.service.get_appointment_receipt_pdf(
                appointment_id,
                receipt_id,
                include_abono_amounts=include_amounts,
            )
            fmt = (format or "pdf").strip().lower()
            if fmt in {"png", "image", "image/png"}:
                png_bytes = receipt_pdf_to_png(pdf_bytes)
                return Response(
                    content=png_bytes,
                    media_type="image/png",
                    headers={"Content-Disposition": 'inline; filename="ORDEN DE TRABAJO.png"'},
                )
            if fmt in {"escpos", "raw", "bin"}:
                raw = receipt_pdf_to_escpos(pdf_bytes)
                return Response(
                    content=raw,
                    media_type="application/octet-stream",
                    headers={"Content-Disposition": 'inline; filename="ORDEN-DE-TRABAJO.bin"'},
                )
            safe_name = filename.replace('"', "").replace("\r", "").replace("\n", "") or "recibo.pdf"
            return Response(
                content=pdf_bytes,
                media_type="application/pdf",
                headers={"Content-Disposition": f'inline; filename="{safe_name}"'},
            )
        except ValueError as e:
            raise HTTPException(detail=str(e), status_code=404) from e
        except Exception as e:
            raise HTTPException(detail=f"Error al descargar recibo: {str(e)}", status_code=400) from e

    @post("/{appointment_id:int}/receipts/{receipt_id:int}/resend")
    async def resend_receipt_pdf(
        self,
        appointment_id: int,
        receipt_id: int,
        state: State,
        data: AppointmentReceiptResendRequest,
    ) -> MessageResponse:
        try:
            include_amounts = bool(data.include_abono_amounts)
            await state.service.resend_appointment_payment_receipt(
                appointment_id,
                receipt_id,
                include_abono_amounts=include_amounts,
            )
            suffix = "con valor de abono" if include_amounts else "sin valor de abono"
            return MessageResponse(status="success", message=f"Recibo reenviado a n8n ({suffix}).")
        except ValueError as e:
            msg = str(e)
            code = 502 if "n8n" in msg.lower() else 404
            raise HTTPException(detail=msg, status_code=code) from e
        except Exception as e:
            raise HTTPException(detail=f"Error al reenviar recibo: {str(e)}", status_code=400) from e
