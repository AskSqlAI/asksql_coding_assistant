from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
import base64


def json_default(value):
    if isinstance(value,(datetime,date,time)):
        return value.isoformat()
    # MySQL TIME columns arrive as timedelta; sample rows travel through the session context, so
    # this has to be serializable or every table with a TIME column crashes the run.
    if isinstance(value,timedelta):
        return str(value)
    if isinstance(value,Decimal):
        return str(value)
    if isinstance(value,bytes):
        return {"encoding":"base64","value":base64.b64encode(value).decode("ascii")}
    if isinstance(value,(set,frozenset)):
        return list(value)
    if isinstance(value,Path):
        return str(value)
    raise TypeError(f"Unsupported JSON payload type: {type(value).__name__}")
