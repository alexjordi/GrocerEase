import logging

class _RequestIdFormatter(logging.Formatter):
    def format(self, record):
        if not hasattr(record, 'request_id'):
            record.request_id = '-'
        return super().format(record)

_handler = logging.StreamHandler()
_handler.setFormatter(_RequestIdFormatter("%(asctime)s [%(levelname)s] [%(request_id)s] %(message)s"))
logging.basicConfig(level=logging.INFO, handlers=[_handler])
logger = logging.getLogger(__name__)

def make_logger(request_id: str) -> logging.LoggerAdapter:
    return logging.LoggerAdapter(logger, {"request_id": request_id})