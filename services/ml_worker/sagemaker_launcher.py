"""Submit an asynchronous SageMaker churn training job."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import Any


def launch_training_job(
    client: Any,
    *,
    job_name: str,
    role_arn: str,
    image_uri: str,
    source_s3_uri: str,
    input_s3_uri: str,
    output_s3_uri: str,
    instance_type: str = "ml.t2.medium",
) -> str:
    """Submit a script-mode sklearn training job and return its name."""

    client.create_training_job(
        TrainingJobName=job_name,
        RoleArn=role_arn,
        AlgorithmSpecification={
            "TrainingImage": image_uri,
            "TrainingInputMode": "File",
        },
        InputDataConfig=[
            {
                "ChannelName": "train",
                "DataSource": {
                    "S3DataSource": {
                        "S3DataType": "S3Prefix",
                        "S3Uri": input_s3_uri,
                        "S3DataDistributionType": "FullyReplicated",
                    }
                },
                "ContentType": "text/csv",
                "InputMode": "File",
            }
        ],
        OutputDataConfig={"S3OutputPath": output_s3_uri},
        ResourceConfig={
            "InstanceType": instance_type,
            "InstanceCount": 1,
            "VolumeSizeInGB": 30,
        },
        StoppingCondition={"MaxRuntimeInSeconds": 1800},
        HyperParameters={
            "sagemaker_program": "train.py",
            "sagemaker_submit_directory": source_s3_uri,
            "sagemaker_container_log_level": "20",
        },
        EnableManagedSpotTraining=False,
    )
    return job_name


def handler(event: dict[str, Any] | None, context: Any) -> dict[str, str]:
    """Lambda entry point used by EventBridge or an on-demand invocation."""

    del event, context
    import boto3

    prefix = os.environ.get("SAGEMAKER_TRAINING_JOB_PREFIX", "predictive-churn")
    timestamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    job_name = f"{prefix}-{timestamp}"[:63].rstrip("-")
    launch_training_job(
        boto3.client("sagemaker", region_name=os.environ["AWS_REGION"]),
        job_name=job_name,
        role_arn=os.environ["SAGEMAKER_TRAINING_ROLE_ARN"],
        image_uri=os.environ["SAGEMAKER_TRAINING_IMAGE_URI"],
        source_s3_uri=os.environ["SAGEMAKER_TRAINING_SOURCE_S3_URI"],
        input_s3_uri=os.environ["SAGEMAKER_TRAINING_INPUT_S3_URI"],
        output_s3_uri=os.environ["SAGEMAKER_TRAINING_OUTPUT_S3_URI"],
        instance_type=os.environ.get("SAGEMAKER_TRAINING_INSTANCE_TYPE", "ml.t2.medium"),
    )
    return {"status": "submitted", "training_job_name": job_name}
