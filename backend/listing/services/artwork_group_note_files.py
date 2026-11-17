"""One private workbook per artwork group; membership and access remain live."""
import hashlib

from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import defer

from listing.note_file_models import ArtworkGroupNoteFile
from listing.services.artwork_note_files import validate_file


def scope(engine, group_id):
    
    with engine.connect() as conn:
        rows = conn.execute(text("""SELECT g.id, g.designer, m.sku
            FROM listing_artwork_groups g JOIN listing_artwork_group_members m ON m.group_id=g.id
            WHERE g.id=:id AND g.status='active' ORDER BY m.sort_order,m.id"""),
            {"id": group_id}).mappings().all()
    if not rows:
        return None
    return {"id": int(rows[0]["id"]), "designer": rows[0]["designer"],
            "skus": list(dict.fromkeys(r["sku"] for r in rows))}


def group_for_sku(engine, sku):
    with engine.connect() as conn:
        
        if not inspect(conn).has_table("listing_artwork_group_members"):
            return None
        row = conn.execute(text("""SELECT g.id FROM listing_artwork_groups g
            JOIN listing_artwork_group_members m ON m.group_id=g.id
            WHERE m.sku=:sku AND g.status='active' ORDER BY g.id LIMIT 1"""), {"sku": sku}).first()
    return int(row[0]) if row else None


def metadata(row):
    path = f"/artwork-groups/{row.group_id}/note-files/{row.id}"
    return {"id": row.id, "groupId": row.group_id, "filename": row.filename,
            "size": row.size, "createdAt": row.created_at.isoformat(), "downloadPath": path}


def list_files(db, group_id):
    return [metadata(row) for row in db.query(ArtworkGroupNoteFile)
            .options(defer(ArtworkGroupNoteFile.content)).filter_by(group_id=group_id)
            .order_by(ArtworkGroupNoteFile.id).all()]


def save_file(db, group_id, filename, content, actor_id):
    name, mime = validate_file(filename, content)
    digest = hashlib.sha256(content).hexdigest()
    query = lambda: db.query(ArtworkGroupNoteFile).options(defer(ArtworkGroupNoteFile.content)).filter_by(
        group_id=group_id, sha256=digest).first()
    row = query()
    if row:
        return metadata(row)
    row = ArtworkGroupNoteFile(group_id=group_id, filename=name, mime=mime, size=len(content),
                               sha256=digest, content=content, uploaded_by=actor_id)
    try:
        db.add(row)
        db.commit()
    except IntegrityError:
        db.rollback()
        row = query()
        if row is None:
            raise
    return metadata(row)
