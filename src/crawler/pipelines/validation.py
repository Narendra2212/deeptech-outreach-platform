"""Validation pipeline for scraped items."""

from typing import Any

from scrapy.exceptions import DropItem

from src.utils.logging import get_logger
from src.utils.validators import normalize_email, validate_url

logger = get_logger(__name__)


class ValidationPipeline:
    """Validates scraped items before storage."""

    def process_item(self, item: dict[str, Any], spider) -> dict[str, Any]:
        """Validate and clean item."""
        # Validate required fields
        if not item.get("name"):
            logger.warning("Dropping item: missing name", spider=spider.name)
            raise DropItem("Missing required field: name")

        # Normalize URLs
        if item.get("website") and not validate_url(item["website"]):
            logger.warning("Invalid URL", url=item["website"])
            item["website"] = None

        # Normalize emails
        if item.get("email"):
            item["email"] = normalize_email(item["email"])

        # Clean text fields
        for field in ["description", "eligibility", "requirements", "notes"]:
            if item.get(field):
                item[field] = item[field][:5000]  # Limit length

        return item
