"""See the collaboration README for environment and data scope."""
from typing import List, Dict, Any, Optional

from sqlalchemy import text




def fetch_scheduler_summary(conn, days: int = 30) -> Dict[str, Any]:
    """近 days 天运行统计 + 按天序列。

    返回:
      total / success / failed / running / timeout : int(近 days 天计数)
      failed_24h            : int(近 24 小时失败数)
      avg_duration_ms       : float(近 days 天 success 记录的平均耗时,无则 0.0)
      daily : [{date:'YYYY-MM-DD', runs:int, failed:int}, ...] 近 days 天升序补 0
    """
    days = max(1, min(365, int(days)))

    
    rows = conn.execute(
        text(
            """
            SELECT status, COUNT(*) AS n
            FROM task_executions
            WHERE start_at >= DATE_SUB(NOW(), INTERVAL :days DAY)
            GROUP BY status
            """
        ),
        {"days": days},
    ).fetchall()
    counts = {"running": 0, "success": 0, "failed": 0, "timeout": 0}
    for r in rows:
        st = r[0]
        if st in counts:
            counts[st] = int(r[1] or 0)
    total = sum(counts.values())

    
    failed_24h = conn.execute(
        text(
            """
            SELECT COUNT(*)
            FROM task_executions
            WHERE status = 'failed'
              AND start_at >= DATE_SUB(NOW(), INTERVAL 24 HOUR)
            """
        )
    ).scalar() or 0

    
    avg_dur = conn.execute(
        text(
            """
            SELECT AVG(duration_ms)
            FROM task_executions
            WHERE status = 'success'
              AND duration_ms IS NOT NULL
              AND duration_ms > 0
              AND start_at >= DATE_SUB(NOW(), INTERVAL :days DAY)
            """
        ),
        {"days": days},
    ).scalar()

    
    daily_rows = conn.execute(
        text(
            """
            SELECT DATE(start_at) AS d,
                   COUNT(*) AS runs,
                   SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed
            FROM task_executions
            WHERE start_at >= DATE_SUB(CURDATE(), INTERVAL :span DAY)
            GROUP BY DATE(start_at)
            ORDER BY d ASC
            """
        ),
        
        {"span": days - 1},
    ).fetchall()
    daily_map = {
        str(r[0]): {"runs": int(r[1] or 0), "failed": int(r[2] or 0)}
        for r in daily_rows
    }

    
    from datetime import date, timedelta

    daily: List[Dict[str, Any]] = []
    today = date.today()
    for i in range(days - 1, -1, -1):
        d = today - timedelta(days=i)
        key = d.strftime("%Y-%m-%d")
        cell = daily_map.get(key, {"runs": 0, "failed": 0})
        daily.append(
            {"date": key, "runs": cell["runs"], "failed": cell["failed"]}
        )

    return {
        "days": days,
        "total": total,
        "success": counts["success"],
        "failed": counts["failed"],
        "running": counts["running"],
        "timeout": counts["timeout"],
        "failed_24h": int(failed_24h),
        "avg_duration_ms": round(float(avg_dur), 1) if avg_dur is not None else 0.0,
        "daily": daily,
    }




def fetch_task_last_runs(conn, days: int = 30) -> List[Dict[str, Any]]:
    """每个 task_name 的末次运行(近 days 天),按末次 start_at 倒序。

    口径同 mwkj2 /tasks 的自连接:先在近 days 天里取每个 task_name 的 MAX(start_at),
    再回连原表取该行明细。返回字段供前端列表直接渲染。
    """
    days = max(1, min(365, int(days)))
    rows = conn.execute(
        text(
            """
            SELECT t.task_name, t.status, t.start_at, t.end_at,
                   t.duration_ms, t.exit_code, t.source,
                   LEFT(COALESCE(t.error_msg, ''), 300) AS error_msg
            FROM task_executions t
            INNER JOIN (
                SELECT task_name, MAX(start_at) AS max_start
                FROM task_executions
                WHERE start_at >= DATE_SUB(NOW(), INTERVAL :days DAY)
                GROUP BY task_name
            ) m ON t.task_name = m.task_name AND t.start_at = m.max_start
            ORDER BY t.start_at DESC
            """
        ),
        {"days": days},
    ).fetchall()

    out: List[Dict[str, Any]] = []
    for r in rows:
        err = r[7] or ""
        out.append(
            {
                "task_name": r[0],
                "status": r[1],
                "start_at": r[2].isoformat(sep=" ") if r[2] else None,
                "end_at": r[3].isoformat(sep=" ") if r[3] else None,
                "duration_ms": int(r[4]) if r[4] is not None else None,
                "exit_code": int(r[5]) if r[5] is not None else None,
                "source": r[6],
                "error_msg": err or None,
            }
        )
    return out




def fetch_task_runs(conn, task: str, limit: int = 50) -> List[Dict[str, Any]]:
    """某 task_name 的运行历史,start_at 倒序,limit 钳位 [1,200]。"""
    limit = max(1, min(200, int(limit)))
    rows = conn.execute(
        text(
            """
            SELECT id, start_at, end_at, status, duration_ms,
                   exit_code, source, error_msg
            FROM task_executions
            WHERE task_name = :task
            ORDER BY start_at DESC
            LIMIT :lim
            """
        ),
        {"task": task, "lim": limit},
    ).fetchall()

    out: List[Dict[str, Any]] = []
    for r in rows:
        err = r[7]
        out.append(
            {
                "id": int(r[0]),
                "start_at": r[1].isoformat(sep=" ") if r[1] else None,
                "end_at": r[2].isoformat(sep=" ") if r[2] else None,
                "status": r[3],
                "duration_ms": int(r[4]) if r[4] is not None else None,
                "exit_code": int(r[5]) if r[5] is not None else None,
                "source": r[6],
                "error_msg": (str(err)[:1000] if err else None),
            }
        )
    return out
