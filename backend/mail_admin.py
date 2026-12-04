"""Administrator-only controls for Stalwart's outbound mail queue."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from . import stalwart
from .models import audit, get_db
from .providers import ProviderError
from .security import Principal, admin, current

router = APIRouter()


class RelayInput(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    address: str = Field(min_length=1, max_length=253)
    port: int = Field(ge=1, le=65535)
    username: str | None = Field(default=None, max_length=256)
    password: str | None = Field(default=None, max_length=2048)
    protocol: str = "smtp"
    implicit_tls: bool = False
    description: str = Field(default="", max_length=512)


class RelayAssignmentInput(BaseModel):
    domain: str = Field(min_length=1, max_length=253)
    relay: str | None = Field(default=None, max_length=64)


@router.get("/api/admin/mail/relays")
def get_mail_relays(p: Principal = Depends(current)):
    admin(p)
    try:
        return {"routes": stalwart.relay_routes(), "assignments": stalwart.relay_assignments()}
    except ProviderError as ex:
        raise HTTPException(502, str(ex)) from ex


@router.post("/api/admin/mail/relays")
def save_mail_relay(data: RelayInput, p: Principal = Depends(current), db: Session = Depends(get_db)):
    admin(p)
    try:
        route_id = stalwart.save_relay_route(
            data.name, data.address, data.port, data.username, data.password,
            data.protocol, data.implicit_tls, data.description,
        )
    except ProviderError as ex:
        raise HTTPException(400, str(ex)) from ex
    audit(db, p.user.email, "mail.relay_saved", route_id)
    db.commit()
    return {"ok": True, "id": route_id}


@router.delete("/api/admin/mail/relays/{route_id}")
def delete_mail_relay(route_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)):
    admin(p)
    try:
        stalwart.delete_relay_route(route_id)
    except ProviderError as ex:
        raise HTTPException(409, str(ex)) from ex
    audit(db, p.user.email, "mail.relay_deleted", route_id)
    db.commit()
    return {"ok": True, "id": route_id}


@router.post("/api/admin/mail/relay-assignments")
def assign_mail_relay(data: RelayAssignmentInput, p: Principal = Depends(current), db: Session = Depends(get_db)):
    admin(p)
    try:
        stalwart.assign_relay(data.domain, data.relay)
    except ProviderError as ex:
        raise HTTPException(400, str(ex)) from ex
    audit(db, p.user.email, "mail.relay_assigned" if data.relay else "mail.relay_unassigned", data.domain)
    db.commit()
    return {"ok": True, "domain": data.domain, "relay": data.relay}


@router.get("/api/admin/mail/queue")
def get_mail_queue(
    p: Principal = Depends(current), db: Session = Depends(get_db)
):
    admin(p)
    try:
        return stalwart.queued_messages()
    except ProviderError as ex:
        raise HTTPException(502, str(ex)) from ex


@router.post("/api/admin/mail/queue/{message_id}/retry")
def retry_mail_queue_message(
    message_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)
):
    admin(p)
    try:
        stalwart.retry_queued_message(message_id)
    except ProviderError as ex:
        raise HTTPException(502, str(ex)) from ex
    audit(db, p.user.email, "mail.queue_retry", message_id)
    db.commit()
    return {"ok": True, "id": message_id}


@router.delete("/api/admin/mail/queue/{message_id}")
def cancel_mail_queue_message(
    message_id: str, p: Principal = Depends(current), db: Session = Depends(get_db)
):
    admin(p)
    try:
        stalwart.cancel_queued_message(message_id)
    except ProviderError as ex:
        raise HTTPException(502, str(ex)) from ex
    audit(db, p.user.email, "mail.queue_cancelled", message_id)
    db.commit()
    return {"ok": True, "id": message_id}
