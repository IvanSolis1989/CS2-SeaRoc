import importlib.util
import json
import unittest
from pathlib import Path

path = Path(__file__).resolve().parents[1] / 'traffic_report.py'
spec = importlib.util.spec_from_file_location('traffic_report', path)
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)


class TrafficReportTests(unittest.TestCase):
    def test_untrusted_input_stays_inside_json(self):
        data = {'schema_version': 1, 'kind': 'traffic_optimization',
                'identity': {'save_id': '</script><script>alert(1)</script>'},
                'intersections': [], 'corridors': []}
        html = report.render(data)
        payload = html.split('<script id="traffic-data" type="application/json">', 1)[1].split('</script>', 1)[0]
        self.assertEqual(json.loads(payload), data)
        self.assertNotIn('</script>', payload)

    def test_other_contract_is_rejected(self):
        with self.assertRaises(ValueError):
            report.render({'kind': 'other', 'schema_version': 1})


if __name__ == '__main__':
    unittest.main()
