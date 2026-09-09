"""Export pipeline for CSV output."""

import csv
import os
from datetime import datetime
from typing import Any

from src.config.settings import get_settings
from src.utils.logging import get_logger

logger = get_logger(__name__)
settings = get_settings()


class ExportPipeline:
    """Exports scraped items to CSV files."""

    def __init__(self):
        self.output_dir = settings.output_dir
        self.files = {}
        self.writers = {}

    def open_spider(self, spider):
        """Open output files when spider starts."""
        filename = f"{spider.name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        filepath = os.path.join(self.output_dir, filename)

        self.files[spider.name] = (
            open(  # noqa: SIM115 -- file handle lifetime spans open_spider/close_spider
                filepath, "w", newline="", encoding="utf-8"
            )
        )
        logger.info("Export file opened", filepath=filepath)

    def close_spider(self, spider):
        """Close output files when spider finishes."""
        if spider.name in self.files:
            self.files[spider.name].close()
            del self.files[spider.name]
            logger.info("Export file closed", spider=spider.name)

    def process_item(self, item: dict[str, Any], spider) -> dict[str, Any]:
        """Write item to CSV."""
        if spider.name not in self.writers and spider.name in self.files:
            fieldnames = list(item.keys())
            self.writers[spider.name] = csv.DictWriter(
                self.files[spider.name],
                fieldnames=fieldnames,
            )
            self.writers[spider.name].writeheader()

        if spider.name in self.writers:
            self.writers[spider.name].writerow(item)

        return item
