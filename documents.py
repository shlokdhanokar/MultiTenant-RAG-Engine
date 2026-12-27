"""Listing, replacing and deleting the documents in a project's knowledge base."""
import logging

from bson import ObjectId
from gridfs import GridFS

from database import db

logger = logging.getLogger(__name__)


def list_documents(project_id):
    rows = db["chunks"].aggregate([
        {"$match": {"knowledge_base_id": project_id}},
        {"$group": {
            "_id": "$source_file_id",
            "fileName": {"$first": "$source_file"},
            "chunks": {"$sum": 1},
            "pages": {"$max": "$page_end"},
        }},
        {"$sort": {"fileName": 1}},
    ])
    return [{"documentId": r["_id"], "fileName": r["fileName"],
             "chunks": r["chunks"], "pages": r["pages"]} for r in rows]


def find_document_ids(project_id, file_name):
    return db["chunks"].distinct(
        "source_file_id", {"knowledge_base_id": project_id, "source_file": file_name}
    )


def delete_document(project_id, document_id):
    """
    Removes a document's chunks, then its stored original and images. Chunks go
    first: once they are gone the old content cannot be used in an answer, even
    if the file cleanup fails.
    """
    scope = {"knowledge_base_id": project_id, "source_file_id": document_id}
    image_ids = db["chunks"].distinct("associated_image_ids", scope)
    deleted = db["chunks"].delete_many(scope).deleted_count
    if not deleted:
        return 0

    fs = GridFS(db)
    for file_id in [document_id, *image_ids]:
        try:
            fs.delete(ObjectId(file_id))
        except Exception as e:
            logger.warning(f"Could not delete stored file {file_id}: {e}")
    return deleted
