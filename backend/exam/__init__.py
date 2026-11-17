"""跨境运营面试考试系统。

数据流:
  POST /api/exam/start  → 候选人填姓名手机 → 后端建 attempt + 乱序题 + token
  POST /api/exam/.../answer  → 暂存单题(支持续答)
  POST /api/exam/.../submit  → 自动判客观题 → 返回客观分

  管理后台:
    /api/exam-admin/questions  题库 CRUD + 图片上传
    /api/exam-admin/attempts   答题记录 + 人工判主观
"""
