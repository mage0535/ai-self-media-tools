"""No Studio test may search a real library with a key that happens to be on this machine."""
from unittest.mock import patch

import pytest

from content_platform import image_provider


@pytest.fixture(autouse=True)
def _no_stock_library():
    with patch.object(image_provider, "stock_video_providers", return_value=[]):
        yield
