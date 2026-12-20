import logging


class StemFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.name = record.name.split(".")[-1]
        return True


def setup_logging(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler()
    handler.addFilter(StemFilter())
    handler.setFormatter(
        logging.Formatter(
            fmt="[%(asctime)s %(name)-12s%(levelname)-8s]: %(message)s",
            datefmt="%b %d, %Y %H:%M:%S",
        )
    )
    logging.basicConfig(level=level, handlers=[handler])
