# Local imports
from fetchly.links.models import Link
from fetchly.links.normalize import parse_link
from fetchly.links.platform import detect_platform

__all__ = ["Link", "detect_platform", "parse_link"]
