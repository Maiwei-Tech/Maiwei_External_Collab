"""仅用于完整、纯数据库事务；不得包裹 Amazon 或飞书调用。"""
from functools import wraps
import random
import time

from sqlalchemy.exc import OperationalError


def retry_deadlock(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        for attempt in range(5):
            try:
                return function(*args, **kwargs)
            except OperationalError as error:
                
                if not error.orig.args or error.orig.args[0] != 1213 or attempt == 4:
                    raise
                time.sleep(0.05 * (2 ** attempt) + random.uniform(0, 0.05))
    return wrapped
