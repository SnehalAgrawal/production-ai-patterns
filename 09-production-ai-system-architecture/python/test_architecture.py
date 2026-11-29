"""The boundaries as tests: which application modules may import providers and billing, and read
provider configuration. The run harness and the tests are not application code and are not checked.

    python -m unittest test_architecture
"""

import unittest

from architecture import importers, reads_env


class Boundaries(unittest.TestCase):
    def test_only_the_gateway_imports_providers(self):
        # sidedoor.py is the deliberate side door of scenario F3: the check names it.
        self.assertEqual(importers("providers"), ["gateway", "sidedoor"])

    def test_only_the_tool_layer_imports_billing(self):
        self.assertEqual(importers("billing"), ["tools"])

    def test_only_the_gateway_reads_provider_configuration(self):
        self.assertEqual(reads_env(), ["gateway"])

    def test_the_edge_reaches_nothing_but_the_service(self):
        from architecture import PYTHON, imports
        reached = imports(PYTHON / "edge.py") & {"providers", "billing", "gateway", "tools", "retrieval", "orchestration"}
        self.assertEqual(reached, set())


if __name__ == "__main__":
    unittest.main()
