"""هسته کمکی برنامه ساختمان یاس"""
try:
    import database as db
except ImportError:
    from . import database as db


def ensure_initialized():
    db.ensure_schema()
