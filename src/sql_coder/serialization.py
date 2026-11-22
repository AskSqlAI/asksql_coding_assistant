from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
import base64


def json_default(value):
    if isinstance(value,(datetime,date,time)):
        return value.isoformat()
    if isinstance(value,Decimal):
        return str(value)
    if isinstance(value,bytes):
        return {"encoding":"base64","value":base64.b64encode(value).decode("ascii")}
    if isinstance(value,(set,frozenset)):
        return list(value)
    if isinstance(value,Path):
        return str(value)
    raise TypeError(f"Unsupported JSON payload type: {type(value).__name__}")
