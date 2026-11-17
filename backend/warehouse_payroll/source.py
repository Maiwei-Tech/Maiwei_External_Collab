"""Read DingTalk attendance only. Credentials come exclusively from environment."""
import os

import requests

from warehouse_payroll.calculator import DEPARTMENT_ID

HTTP_TIMEOUT = (5, 20)
MAX_EMPLOYEES = 500


class SourceError(RuntimeError):
    pass


def configured():
    return all(os.environ.get(key, "").strip() for key in
               ("DINGTALK_PAYROLL_APP_KEY", "DINGTALK_PAYROLL_APP_SECRET"))


class DingTalkSource:
    def __init__(self):
        self.app_key = os.environ.get("DINGTALK_PAYROLL_APP_KEY", "").strip()
        self.app_secret = os.environ.get("DINGTALK_PAYROLL_APP_SECRET", "").strip()
        if not self.app_key or not self.app_secret:
            raise SourceError("钉钉临时工工资查询凭据尚未配置")
        self.session = requests.Session()
        self.session.trust_env = False
        self._token = None

    def close(self):
        self.session.close()

    def _call(self, method, path, *, params=None, body=None):
        try:
            response = self.session.request(method, f"https://oapi.dingtalk.com/{path}",
                                            params=params, json=body, timeout=HTTP_TIMEOUT)
            response.raise_for_status()
            data = response.json()
        except (requests.RequestException, ValueError) as exc:
            
            raise SourceError(f"钉钉数据源访问失败（{type(exc).__name__}）") from None
        if not isinstance(data, dict):
            raise SourceError("钉钉数据源返回格式异常")
        if data.get("errcode") != 0:
            code = str(data.get("errcode", "unknown"))
            code = code if code.lstrip("-").isdigit() else "unknown"
            raise SourceError(f"钉钉数据源返回错误（code={code}）")
        return data

    def _post(self, path, body):
        if self._token is None:
            data = self._call("GET", "gettoken", params={"appkey": self.app_key, "appsecret": self.app_secret})
            self._token = data.get("access_token")
            if not isinstance(self._token, str) or not self._token:
                raise SourceError("钉钉认证结果缺少访问令牌")
        return self._call("POST", path, params={"access_token": self._token}, body=body)

    def employee_ids(self):
        data = self._post("topapi/user/listid", {"dept_id": DEPARTMENT_ID})
        result = data.get("result")
        ids = result.get("userid_list") if isinstance(result, dict) else None
        if not isinstance(ids, list) or any(not isinstance(uid, str) or not uid.strip() for uid in ids):
            raise SourceError("钉钉部门人员名单格式异常")
        ids = list(dict.fromkeys(ids))
        if not ids:
            raise SourceError("钉钉临时工部门未返回人员，请核实部门配置和权限")
        if len(ids) > MAX_EMPLOYEES:
            raise SourceError("部门人数超过查询保护上限，请核实人员范围")
        return ids

    def employee_name(self, user_id):
        data = self._post("topapi/v2/user/get", {"userid": user_id, "language": "zh_CN"})
        result = data.get("result")
        name = result.get("name") if isinstance(result, dict) else None
        if not isinstance(name, str) or not name.strip():
            raise SourceError("钉钉人员姓名未返回")
        return name

    def day_records(self, user_id, work_date):
        data = self._post("topapi/attendance/getupdatedata", {"userid": user_id, "work_date": work_date.isoformat()})
        result = data.get("result")
        if not isinstance(result, dict):
            raise SourceError("钉钉日考勤结果缺失")
        records = result.get("check_record_list")
        if records is None:
            records = []
        if not isinstance(records, list):
            raise SourceError("钉钉日考勤记录格式异常")
        return [{"user_check_time": row.get("user_check_time") if isinstance(row, dict) else None}
                for row in records]
