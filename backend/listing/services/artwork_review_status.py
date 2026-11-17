"""Read delivery confirmation separately from the historical uploaded flag."""
from sqlalchemy import or_

from listing.sets_review_models import ArtworkSetsReview as Review


def overlay(response, db):
    
    result = response.model_copy(deep=True)
    if not result.items:
        return result
    skus = {item.sku for item in result.items}
    groups = {item.groupId for item in result.items if item.groupId}
    for item in result.items:
        skus.update(member.get("sku") for member in item.familyMembers if member.get("sku"))
    rows = db.query(Review.id, Review.sku, Review.group_id, Review.designer_name,
                    Review.status).filter(
        or_(Review.sku.in_(skus), Review.group_id.in_(groups)),
        Review.status.in_(("pending", "rejected", "approved", "completed")),
    ).all()
    by_subject = {}
    for row in rows:
        key = (row.group_id, "" if row.group_id else row.sku, row.designer_name)
        by_subject.setdefault(key, []).append(row)
    rank = {"approved": 0, "completed": 0, "pending": 1, "rejected": 2}
    for item in result.items:
        keys = [(item.groupId, "", item.designer)] if item.groupId else [
            (None, sku, item.designer) for sku in
            {item.sku, *(m.get("sku") for m in item.familyMembers if m.get("sku"))}
        ]
        reviews = [row for key in keys for row in by_subject.get(key, [])]
        if not reviews:
            continue
        current = max(reviews, key=lambda row: (rank[row.status], row.id))
        item.reviewStatus = current.status
        item.reviewId = current.id
        item.reviewSku = current.sku
        if item.isDone:
            item.imageStatus = {"pending": "待主管确认", "rejected": "主管退回",
                                "approved": "已完成", "completed": "已完成"}[current.status]
    return result
