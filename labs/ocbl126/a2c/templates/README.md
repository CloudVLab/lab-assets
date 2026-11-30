# Actor-Critic Hyperparameter Tuning on Vertex AI

This folder contains the Actor-Critic (A2C) training templates (`model.py` and `trainer.py`) and a reference Vertex AI hyperparameter tuning configuration (`hyperparam.yaml`) used by `a2c_on_gcp.ipynb`.

To submit a hyperparameter tuning job manually from the `a2c` directory:

1. Upload `model.py` and `trainer.py` to your Cloud Storage bucket:

    ```bash
    BUCKET=<your-bucket-here>
    JOB_NAME=pg_on_gcp_$(date -u +%y%m%d_%H%M%S)
    REGION=<your-region-here>

    gcloud storage cp templates/model.py templates/trainer.py gs://${BUCKET}/${JOB_NAME}/trainer/
    ```

2. Update `<your-bucket-here>` and `<job-name>` in `templates/hyperparam.yaml` (or run the Setup cell in `a2c_on_gcp.ipynb`, which generates `templates/vertex_hyperparam.yaml` automatically).

3. Submit the job to Vertex AI:

    ```bash
    gcloud ai hp-tuning-jobs create \
        --region=$REGION \
        --display-name=$JOB_NAME \
        --config=templates/hyperparam.yaml
    ```
