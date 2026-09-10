"""Runtime secret resolution for AWS-backed deployments."""

from __future__ import annotations


def resolve_secret_string(secret_arn: str, region_name: str) -> str:
    try:
        import boto3
    except ImportError as exc:
        raise RuntimeError("boto3 is required to resolve Secrets Manager values") from exc
    response = boto3.client("secretsmanager", region_name=region_name).get_secret_value(SecretId=secret_arn)
    secret_string = response.get("SecretString")
    if not secret_string:
        raise RuntimeError(f"secret {secret_arn} does not contain SecretString")
    return str(secret_string)
