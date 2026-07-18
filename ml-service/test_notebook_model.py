import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from notebook_model import build_window_features, load_model, new_segment_window, predict_window, reading_from_payload


class NotebookModelTests(unittest.TestCase):
    def test_window_features_match_notebook_model_columns(self):
        model = load_model()
        window = new_segment_window()
        payloads = [
            {"pressure_outlet": 2.65, "flow_rate": 0.42, "temperature": 24.2},
            {"pressure_outlet": 2.74, "flow_rate": 0.45, "temperature": 24.5},
            {"pressure_outlet": 2.89, "flow_rate": 0.49, "temperature": 24.9},
            {"pressure_outlet": 3.02, "flow_rate": 0.53, "temperature": 25.3},
            {"pressure_outlet": 3.16, "flow_rate": 0.58, "temperature": 25.8},
        ]

        for payload in payloads:
            window.append(reading_from_payload(payload))

        features = build_window_features(window)
        self.assertEqual(list(model.feature_names_in_), list(features.keys()))

    def test_predict_window_returns_probability_and_classification(self):
        model = load_model()
        window = new_segment_window()
        payloads = [
            {"pressure_outlet": 2.70, "flow_rate": 0.40, "temperature": 24.0},
            {"pressure_outlet": 2.75, "flow_rate": 0.41, "temperature": 24.1},
            {"pressure_outlet": 2.82, "flow_rate": 0.39, "temperature": 24.3},
        ]

        for payload in payloads:
            window.append(reading_from_payload(payload))

        result = predict_window(model, window)
        self.assertIn(result["classification"], {"normal", "abnormal"})
        self.assertGreaterEqual(result["probability"], 0.0)
        self.assertLessEqual(result["probability"], 1.0)


if __name__ == "__main__":
    unittest.main()
