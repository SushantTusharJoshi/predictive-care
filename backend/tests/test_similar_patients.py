"""The similarity index must build when sign-up patients have no demographics yet."""
from app.ml.similar_patients import build_knn_payload, find_similar_patients


def _patient(i, **over):
    row = {"patient_id": f"p{i}", "first_name": "A", "last_name": str(i), "age": 40 + i,
           "gender": "M" if i % 2 else "F", "bmi": 24 + i % 5, "race": "white",
           "insurance_type": "private", "n_sdoh_risks": i % 3, "adherence_archetype": "moderate"}
    row.update(over)
    return row


def test_signup_row_without_demographics_is_left_out():
    rows = [_patient(i) for i in range(15)]
    rows.append({"patient_id": "signup-1", "first_name": "New", "last_name": "Person", "age": None,
                 "gender": None, "bmi": None, "race": None, "insurance_type": None,
                 "n_sdoh_risks": None, "adherence_archetype": None})
    payload = build_knn_payload(rows)
    assert "signup-1" not in payload["patient_ids"]
    assert len(payload["patient_ids"]) == 15
    assert find_similar_patients("signup-1", knn_data=payload) == []
    assert len(find_similar_patients("p3", k=5, knn_data=payload)) == 5
