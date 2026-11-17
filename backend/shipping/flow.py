"""See the collaboration README for environment and data scope."""
from datetime import datetime
from typing import List

from sqlalchemy.orm import Session

from shipping.models import ShippingOrder, ShippingNode

SUBMIT, CC, APPROVE, END = "submit", "cc", "approve", "end"
DONE_RESULTS = {"已提交", "已同意", "已抄送", "已驳回"}



STAGE_GROUPS = {
    "pick": ["演示人员069", "演示人员070", "演示人员017", "演示人员013", "演示人员004"],  
    "pack": ["演示人员064", "演示人员065", "演示人员040", "演示人员016"],            
    "logi": ["演示人员062"],                                          
}



FLOW = [
    ("submit",  "提交",         SUBMIT,  "creator"),
    ("cc1",     "抄送",         CC,      None),
    ("pick",    "仓库配货审批",  APPROVE, "pick"),
    ("cc2",     "抄送",         CC,      None),
    ("pack",    "仓库打包审批",  APPROVE, "pack"),
    ("cc3",     "抄送",         CC,      None),
    ("invoice", "提交发票附件",  APPROVE, "creator"),
    ("logi",    "仓库物流审批",  APPROVE, "logi"),
    ("end",     "结束",         END,     None),
]

NODE_STAGE_FIELDS = {
    "pick": ("picker_uid", "pick_date"),
    "pack": ("packer_uid", "pack_date"),
    "logi": ("logistics_uid", "logi_date"),
}


def _resolve_group(db: Session, names) -> List[int]:
    if not names:
        return []
    from auth.models import User
    rows = db.query(User.id).filter(User.full_name.in_(names), User.is_active == True).all()  # noqa: E712
    return [r[0] for r in rows]


def build_nodes(order: ShippingOrder, db: Session) -> List[ShippingNode]:
    """按 FLOW 预建全部节点。提交节点直接标「已提交」(发起人本人);审批节点写候选组。"""
    nodes: List[ShippingNode] = []
    for seq, (key, name, ntype, who) in enumerate(FLOW):
        if who == "creator":
            candidates = [order.creator_uid] if order.creator_uid else []
        elif who in STAGE_GROUPS:
            candidates = _resolve_group(db, STAGE_GROUPS[who])
        else:
            candidates = []
        nodes.append(ShippingNode(
            seq=seq, node_key=key, node_name=name, node_type=ntype,
            candidate_uids=candidates or None,
            assignee_uid=(order.creator_uid if ntype == SUBMIT else None),  
            result="已提交" if ntype == SUBMIT else "未开始",
            acted_at=datetime.now() if ntype == SUBMIT else None,
        ))
    return nodes


def advance(order: ShippingOrder, db: Session) -> None:
    """从头扫节点:跳过已了结;自动通过 cc(已抄送);把第一个待办 approve 置「待处理」并设为
    当前节点;走到 end → 流程「已通过」。"""
    nodes = (
        db.query(ShippingNode)
        .filter(ShippingNode.order_id == order.id)
        .order_by(ShippingNode.seq)
        .all()
    )
    for n in nodes:
        if n.result in DONE_RESULTS:
            continue
        if n.node_type == CC:
            n.result = "已抄送"
            n.acted_at = datetime.now()
            
            continue
        if n.node_type == END:
            n.result = "已同意"
            n.acted_at = datetime.now()
            order.status = "已通过"
            order.current_node_id = None
            return
        n.result = "待处理"          
        order.current_node_id = n.id
        order.status = "审批中"
        return
    order.current_node_id = None
    order.status = "已通过"


def act(order: ShippingOrder, node: ShippingNode, *, approve: bool,
        opinion: str, attachments, actor_uid: int, db: Session) -> None:
    """组里某人认领并「同意/驳回」。记录实际操作人;同意→回填单据+推进;驳回→终止。"""
    node.result = "已同意" if approve else "已驳回"
    node.opinion = (opinion or "").strip() or None
    node.attachments = attachments or None
    node.assignee_uid = actor_uid        
    node.acted_at = datetime.now()
    if approve:
        sf = NODE_STAGE_FIELDS.get(node.node_key)
        if sf:
            setattr(order, sf[0], actor_uid)     
            setattr(order, sf[1], datetime.now())
        advance(order, db)
    else:
        order.status = "已驳回"
        order.current_node_id = None
