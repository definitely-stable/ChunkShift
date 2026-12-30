"""Both a fallback folder and a different NuGet configuration invalidate a comparison."""
from copy import deepcopy
from pathlib import Path
import unittest

from packages import CONFIG, check_restore


class RestoreTests(unittest.TestCase):
    def test_require_the_single_declared_cache_and_configuration(self):
        cache = Path("isolated/cache")
        assets = {"packageFolders": {str(cache): {}},
                  "project": {"restore": {"configFilePaths": [str(CONFIG)]}}}
        check_restore(assets, cache)
        extra = deepcopy(assets)
        extra["packageFolders"]["VisualStudio/NuGetPackages"] = {}
        with self.assertRaisesRegex(ValueError, "cache"):
            check_restore(extra, cache)
        for key, value in (("fallbackFolders", ["VisualStudio/NuGetPackages"]),
                           ("configFilePaths", [str(CONFIG), "user.config"]),
                           ("configFilePaths", [])):
            with self.subTest(key=key, value=value):
                bad = deepcopy(assets)
                bad["project"]["restore"][key] = value
                with self.assertRaisesRegex(ValueError, "fallback|configuration"):
                    check_restore(bad, cache)
