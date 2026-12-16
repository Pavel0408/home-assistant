"""Check the expected Zigbee2MQTT state payload contract before allowing OFF."""

from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import unittest

source = Path(__file__).parents[1] / "custom_components/two_zone_heating/provenance.py"
spec = spec_from_file_location("pump_provenance", source)
assert spec and spec.loader
provenance = module_from_spec(spec)
spec.loader.exec_module(provenance)


class ProvenanceTest(unittest.TestCase):
    temperature = ("sensor_1", "sensor_2")
    outlets = ("socket_1", "socket_2")
    outlet_options = {
        "filtered_cache": [provenance.OUTLET_READ_CACHE_FILTER],
        "filtered_optimistic": ["state"],
        "optimistic": True,
    }
    sample = {
        "config": {
            "advanced": {"cache_state_send_on_startup": False},
            "devices": {
                "d1": {"friendly_name": "sensor_1", "filtered_cache": ["temperature"]},
                "d2": {"friendly_name": "sensor_2", "filtered_cache": ["temperature"]},
                "d3": {"friendly_name": "socket_1", **outlet_options},
                "d4": {"friendly_name": "socket_2", **outlet_options},
            },
        },
    }

    def test_exact_configuration(self):
        self.assertTrue(provenance.current_field_contract(self.sample, self.temperature, self.outlets))

    def test_uuid_reads_require_json_only_output(self):
        for output, allowed in (("json", True), ("attribute_and_json", False), ("attribute", False)):
            with self.subTest(output=output):
                configuration = deepcopy(self.sample)
                configuration["config"]["advanced"]["output"] = output
                self.assertEqual(
                    provenance.current_field_contract(configuration, self.temperature, self.outlets),
                    allowed,
                )

    def test_retained_cached_and_optimistic_sources_are_refused(self):
        for setting in (
            "startup_cache", "retain", "missing_field_filter", "optimistic",
            "missing_outlet", "state_cache_filter", "missing_optimistic_filter",
        ):
            with self.subTest(setting=setting):
                corrupted = deepcopy(self.sample)
                config = corrupted["config"]
                if setting == "startup_cache":
                    config["advanced"]["cache_state_send_on_startup"] = True
                elif setting == "retain":
                    config["devices"]["d1"]["retain"] = True
                elif setting == "missing_field_filter":
                    config["devices"]["d2"]["filtered_cache"] = []
                elif setting == "optimistic":
                    config["devices"]["d3"]["optimistic"] = False
                elif setting == "state_cache_filter":
                    config["devices"]["d3"]["filtered_cache"].append("state")
                elif setting == "missing_optimistic_filter":
                    config["devices"]["d3"].pop("filtered_optimistic")
                else:
                    config["devices"].pop("d4")
                self.assertFalse(provenance.current_field_contract(corrupted, self.temperature, self.outlets))
