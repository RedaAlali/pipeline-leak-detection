from datetime import datetime, timezone
from pathlib import Path

from ensemble_model import DATASET_PATH, DEFAULT_MODEL_PATH, save_artifact, train_ensemble_from_dataset


def main():
    repo_root = Path(__file__).resolve().parent.parent
    dataset_path = repo_root / DATASET_PATH
    model_path = Path(__file__).resolve().parent / DEFAULT_MODEL_PATH

    artifact = train_ensemble_from_dataset(str(dataset_path))
    artifact["trained_at"] = datetime.now(timezone.utc).isoformat()
    artifact["dataset_path"] = str(dataset_path.name)
    save_artifact(artifact, model_path)

    ensemble_metrics = artifact["metrics"]["ensemble_validation"]["operational"]
    decision_policy = artifact["decision_policy"]
    print(f"Saved ensemble artifact to {model_path}")
    print(
        "Operational validation metrics:"
        f" accuracy={ensemble_metrics['accuracy']}"
        f" precision={ensemble_metrics['precision']}"
        f" recall={ensemble_metrics['recall']}"
        f" f1={ensemble_metrics['f1']}"
        f" tpr={ensemble_metrics['tpr']}"
        f" fpr={ensemble_metrics['fpr']}"
        f" fnr={ensemble_metrics['fnr']}"
        f" threshold={ensemble_metrics['threshold']}"
    )
    print(
        "Deployment policy:"
        f" source={decision_policy['decision_source']}"
        f" threshold={decision_policy['threshold']}"
        f" compliance_gap={decision_policy['compliance_gap']}"
        f" reason={decision_policy['selection_reason']}"
    )


if __name__ == "__main__":
    main()
