"""Respect first-source and second-receiving desk responsibilities."""
from typing import Annotated

from fastapi import APIRouter,Depends,Response
from pydantic import StringConstraints

from core.access import allow
from core.db import transaction
from core.errors import DomainError
from domain import excavation_registry as reg,joint_page,rubbing_catalog

Digest = Annotated[str,StringConstraints(pattern=r"^[0-9a-f]{64}$")]

router=APIRouter(prefix="/rubbings/{code}",tags=["Museum-to-museum provenance signatures"])
ledger_router=APIRouter(tags=["Reference-tray acceptance ledgers"])


@ledger_router.get("/provenance-ledger/{digest}")
def ledger(digest:Digest,_user=Depends(allow())):
    """All pages sealed against one reference-tray version, accepted as a batch."""
    with transaction() as conn:
        return joint_page.ledger(conn,digest)


@router.post("/source-signature")
def send(code:reg.Code,data:joint_page.SenderSign,response:Response,user=Depends(allow("operator"))):
    with transaction() as conn:
        result,created=joint_page.send(conn,rubbing_catalog.fetch(conn,code,write=True),data,user["username"])
    response.status_code=201 if created else 200
    return result


@router.post("/provenance")
def receive(code:reg.Code,data:joint_page.ReceiverSign,response:Response,user=Depends(allow("admin"))):
    with transaction() as conn:
        result,created=joint_page.receive(conn,rubbing_catalog.fetch(conn,code,write=True),data,user["username"])
    response.status_code=201 if created else 200
    return result


@router.get("/provenance")
def page(code:reg.Code,_user=Depends(allow())):
    with transaction() as conn:
        rubbing_catalog.fetch(conn,code)
        result=joint_page.inspect(conn,code)
        if result is None:
            raise DomainError(404,"Joint provenance page has not been countersigned")
        return result
