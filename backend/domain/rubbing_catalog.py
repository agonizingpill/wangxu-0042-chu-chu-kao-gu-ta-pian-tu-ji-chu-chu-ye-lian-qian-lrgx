"""A recorded rubbing follows its provenance anchor while awaiting a custody receipt."""
from typing import Annotated
from pydantic import BaseModel,Field,StringConstraints
from core.errors import DomainError
from core.jobs import enqueue
from domain import custody_book,excavation_registry as reg,mark_library


class RubbingInput(mark_library.Glyph):
    code:reg.Code
    original:reg.Code
    site:reg.Code
    findspot:reg.Code
    cabinet_ref:reg.Code
    photo_digest:Annotated[str,StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    # Magnification printed on the cabinet label (1 = original size, 10 = tenfold).
    # The spacing below is the raw millimetre gap measured on that paper sample.
    scale_factor:float=Field(gt=0,le=100)
    spacing_mm:float=Field(gt=0,le=2000)


class BindInput(BaseModel):
    transfer_ref:reg.Code


def fetch(conn,code,*,write=False):
    lock=" FOR UPDATE" if write else " FOR SHARE"
    row=conn.execute("SELECT * FROM rubbing_dossiers WHERE code=%s"+lock,(code,)).fetchone()
    if row is None:
        raise DomainError(404,"Rubbing dossier not recorded")
    return row


def submit(conn,data):
    shape=reg.source(conn,data.original)
    reg.ensure_origin(shape,data.site,data.findspot)
    # A rubbing may be queued before the reference tray is complete; the worker
    # leaves it in 'classifying' and an operator retries once descriptors arrive.
    row=conn.execute(
        "INSERT INTO rubbing_dossiers(code,original,site,findspot,cabinet_ref,photo_digest,"
        "strokes,roundness,spacing_mm,forks,scale_factor) VALUES (%(code)s,%(original)s,%(site)s,"
        "%(findspot)s,%(cabinet_ref)s,%(photo_digest)s,%(strokes)s,%(roundness)s,%(spacing_mm)s,"
        "%(forks)s,%(scale_factor)s) RETURNING *",data.model_dump(),
    ).fetchone()
    return {"rubbing":row,"job":enqueue(conn,"project_rubbing_glyph",{"code":data.code})}


def retry(conn,code):
    """Re-drive a still-classifying rubbing; an existing verdict is never recomputed."""
    dossier=fetch(conn,code,write=True)
    existing=conn.execute(
        "SELECT 1 FROM provenance_predictions WHERE dossier=%s",(code,),
    ).fetchone()
    if existing is not None or dossier["state"]!="classifying":
        raise DomainError(409,"Rubbing already carries a graphic comparison verdict")
    return {"rubbing":dossier,"job":enqueue(conn,"project_rubbing_glyph",{"code":code})}


def link(conn,dossier,data):
    if conn.execute("SELECT 1 FROM provenance_signatures WHERE dossier=%s",(dossier["code"],)).fetchone():
        raise DomainError(409,"Preserve the handover after either provenance desk signs")
    custody_book.verify(conn,dossier,data.transfer_ref)
    return conn.execute("UPDATE rubbing_dossiers SET transfer_ref=%s WHERE code=%s RETURNING *",
                        (data.transfer_ref,dossier["code"])).fetchone()
