"""Complete ordered signatures at two institutions only after confirmed custody."""
from pydantic import BaseModel
from core.errors import DomainError
from domain import custody_book,excavation_registry as reg,projection_service


class SenderSign(BaseModel):
    note_ref:reg.Code


class ReceiverSign(SenderSign):
    page_ref:reg.Code


def requirements(conn,row):
    if row["state"]!="review":
        raise DomainError(409,"Graphic evidence must be ready and the provenance page unsealed")
    if row["transfer_ref"] is None:
        raise DomainError(409,"A findspot custody handover is required before desk signatures")
    transfer=custody_book.verify(conn,row,row["transfer_ref"])
    original=reg.source(conn,row["original"])
    classifier=projection_service.lookup(conn,row["code"])
    if classifier["predicted_group"]!=original["mark_group"] or classifier["confidence"]<.65:
        raise DomainError(409,"Compared graphical marks do not corroborate the recorded original")
    site=conn.execute("SELECT * FROM excavation_sites WHERE code=%s",(row["site"],)).fetchone()
    return transfer,original,classifier,site


def signature(conn,code,desk,institution,actor,note):
    return conn.execute(
        "INSERT INTO provenance_signatures(dossier,desk,institution,user_name,note_ref) "
        "VALUES (%s,%s,%s,%s,%s) RETURNING *",(code,desk,institution,actor,note),
    ).fetchone()


def send(conn,row,body,actor):
    code=row["code"]
    # Idempotent resume after an interruption: replay returns the desk's own
    # signature instead of creating a second one.
    already=conn.execute(
        "SELECT * FROM provenance_signatures WHERE dossier=%s AND desk='sender'",(code,),
    ).fetchone()
    if already is not None:
        if already["note_ref"]!=body.note_ref or already["user_name"]!=actor:
            raise DomainError(409,"Source desk signature already sealed with another note")
        return already,False
    _,_,_,site=requirements(conn,row)
    return signature(conn,code,"sender",site["sending_museum"],actor,body.note_ref),True


def receive(conn,row,body,actor):
    code=row["code"]
    existing=inspect(conn,code)
    if existing is not None:
        page=existing["page"]
        if page["page_ref"]!=body.page_ref:
            raise DomainError(409,"Joint provenance page already sealed with another page reference")
        return existing,False
    handover,original,projection,site=requirements(conn,row)
    author=conn.execute(
        "SELECT user_name FROM provenance_signatures WHERE dossier=%s AND desk='sender'",(code,),
    ).fetchone()
    if author is None or author["user_name"]==actor:
        raise DomainError(409,"Receiving desk needs an earlier independent source desk signature")
    signature(conn,code,"receiver",site["receiving_museum"],actor,body.note_ref)
    conn.execute(
        "INSERT INTO provenance_pages(dossier,page_ref,handover_ref,source_seal,descriptor_digest,"
        "descriptor_count,finalized_by) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s)",
        (code,body.page_ref,handover["ref"],original["source_seal"],
         projection["training_digest"],projection["reference_count"],actor),
    )
    conn.execute("UPDATE rubbing_dossiers SET state='signed' WHERE code=%s",(code,))
    return inspect(conn,code),True


def inspect(conn,code):
    page=conn.execute("SELECT * FROM provenance_pages WHERE dossier=%s",(code,)).fetchone()
    if page is None:
        return None
    signatures=conn.execute(
        "SELECT * FROM provenance_signatures WHERE dossier=%s ORDER BY CASE desk WHEN 'sender' THEN 0 ELSE 1 END",
        (code,),
    ).fetchall()
    return {"page":page,"signatures":signatures}


def ledger(conn,digest):
    """Pages sealed against one reference-tray version can be accepted together."""
    pages=conn.execute(
        "SELECT * FROM provenance_pages WHERE descriptor_digest=%s ORDER BY dossier",(digest,),
    ).fetchall()
    if not pages:
        raise DomainError(404,"No joint provenance page uses that reference tray version")
    return {"descriptor_digest":digest,"descriptor_count":pages[0]["descriptor_count"],
            "page_count":len(pages),"pages":pages}
