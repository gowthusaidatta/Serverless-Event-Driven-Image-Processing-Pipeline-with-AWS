import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[1]
BUILD_DIR = ROOT / "build"


def run(cmd: List[str], env: Dict[str, str] | None = None) -> None:
    print("$", " ".join(cmd))
    subprocess.run(cmd, check=True, env=env)


def run_capture(cmd: List[str], env: Dict[str, str] | None = None) -> str:
    print("$", " ".join(cmd))
    result = subprocess.run(cmd, check=True, capture_output=True, text=True, env=env)
    return result.stdout


def zip_directory(source_dir: Path, zip_path: Path) -> None:
    if zip_path.exists():
        zip_path.unlink()
    shutil.make_archive(str(zip_path.with_suffix("")), "zip", str(source_dir))


def docker_available() -> bool:
    try:
        subprocess.run(["docker", "version"], check=True, capture_output=True, text=True)
        return True
    except Exception:
        return False


def build_lambda_artifact(lambda_dir: Path, output_zip: Path) -> None:
    package_dir = BUILD_DIR / (lambda_dir.name + "_package")
    if package_dir.exists():
        shutil.rmtree(package_dir)
    package_dir.mkdir(parents=True, exist_ok=True)

    requirements = lambda_dir / "requirements.txt"
    app_file = lambda_dir / "app.py"

    if docker_available():
        run(
            [
                "docker",
                "run",
                "--rm",
                "-v",
                f"{ROOT}:/work",
                "-w",
                "/work",
                "python:3.11-slim",
                "python",
                "-m",
                "pip",
                "install",
                "--no-cache-dir",
                "-r",
                str(requirements.relative_to(ROOT)).replace("\\", "/"),
                "-t",
                str(package_dir.relative_to(ROOT)).replace("\\", "/"),
            ]
        )
    else:
        run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "-r",
                str(requirements),
                "-t",
                str(package_dir),
            ]
        )

    shutil.copy2(app_file, package_dir / "app.py")
    zip_directory(package_dir, output_zip)


def maybe_create_bucket(bucket_name: str, region: str, endpoint_url: str | None, env: Dict[str, str]) -> None:
    args = ["aws"]
    if endpoint_url:
        args.extend(["--endpoint-url", endpoint_url])
    args.extend(["s3api", "head-bucket", "--bucket", bucket_name])

    try:
        run(args, env=env)
        return
    except subprocess.CalledProcessError:
        pass

    create_cmd = ["aws"]
    if endpoint_url:
        create_cmd.extend(["--endpoint-url", endpoint_url])
    create_cmd.extend(["s3api", "create-bucket", "--bucket", bucket_name])

    if not endpoint_url and region != "us-east-1":
        create_cmd.extend(
            [
                "--create-bucket-configuration",
                json.dumps({"LocationConstraint": region}),
            ]
        )

    run(create_cmd, env=env)


def upload_file(bucket_name: str, key: str, file_path: Path, endpoint_url: str | None, env: Dict[str, str]) -> None:
    cmd = ["aws"]
    if endpoint_url:
        cmd.extend(["--endpoint-url", endpoint_url])
        cmd.extend(["s3api", "put-object", "--bucket", bucket_name, "--key", key, "--body", str(file_path)])
    else:
        cmd.extend(["s3", "cp", str(file_path), f"s3://{bucket_name}/{key}"])
    run(cmd, env=env)


def deploy_stack(
    stack_name: str,
    region: str,
    endpoint_url: str | None,
    unique_id: str,
    target_width: int,
    watermark_text: str,
    artifact_bucket: str,
    image_processor_key: str,
    metadata_updater_key: str,
    env: Dict[str, str],
) -> None:
    template_path = ROOT / "infra" / "main.yaml"

    cmd = ["aws"]
    if endpoint_url:
        cmd.extend(["--endpoint-url", endpoint_url])

    cmd.extend(
        [
            "cloudformation",
            "deploy",
            "--region",
            region,
            "--stack-name",
            stack_name,
            "--template-file",
            str(template_path),
            "--capabilities",
            "CAPABILITY_NAMED_IAM",
            "--no-fail-on-empty-changeset",
            "--parameter-overrides",
            f"UniqueId={unique_id}",
            f"TargetWidth={target_width}",
            f"WatermarkText={watermark_text}",
            f"ImageProcessorArtifactBucket={artifact_bucket}",
            f"ImageProcessorArtifactKey={image_processor_key}",
            f"MetadataUpdaterArtifactBucket={artifact_bucket}",
            f"MetadataUpdaterArtifactKey={metadata_updater_key}",
        ]
    )

    run(cmd, env=env)


def write_outputs(stack_name: str, region: str, endpoint_url: str | None, env: Dict[str, str]) -> None:
    cmd = ["aws"]
    if endpoint_url:
        cmd.extend(["--endpoint-url", endpoint_url])
    cmd.extend(
        [
            "cloudformation",
            "describe-stacks",
            "--region",
            region,
            "--stack-name",
            stack_name,
            "--query",
            "Stacks[0].Outputs",
            "--output",
            "json",
        ]
    )

    outputs_json = run_capture(cmd, env=env)
    outputs_path = ROOT / "infra" / "outputs.json"
    outputs_path.write_text(outputs_json, encoding="utf-8")
    print(f"Wrote stack outputs to {outputs_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build and deploy image pipeline stack")
    parser.add_argument("--target", choices=["local", "aws"], default="local")
    parser.add_argument("--stack-name", default="image-pipeline-dev")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--unique-id", required=True)
    parser.add_argument("--target-width", type=int, default=200)
    parser.add_argument("--watermark-text", default="(c) MyCompany")
    args = parser.parse_args()

    BUILD_DIR.mkdir(parents=True, exist_ok=True)

    image_zip = BUILD_DIR / "image_processor.zip"
    metadata_zip = BUILD_DIR / "metadata_updater.zip"

    build_lambda_artifact(ROOT / "src" / "image_processor", image_zip)
    build_lambda_artifact(ROOT / "src" / "metadata_updater", metadata_zip)

    endpoint_url = "http://localhost:4566" if args.target == "local" else None
    artifact_bucket = f"image-pipeline-artifacts-{args.unique_id}"

    env = os.environ.copy()
    if args.target == "local":
        env.setdefault("AWS_ACCESS_KEY_ID", "test")
        env.setdefault("AWS_SECRET_ACCESS_KEY", "test")

    maybe_create_bucket(artifact_bucket, args.region, endpoint_url, env)

    image_key = "artifacts/image_processor.zip"
    metadata_key = "artifacts/metadata_updater.zip"

    upload_file(artifact_bucket, image_key, image_zip, endpoint_url, env)
    upload_file(artifact_bucket, metadata_key, metadata_zip, endpoint_url, env)

    deploy_stack(
        stack_name=args.stack_name,
        region=args.region,
        endpoint_url=endpoint_url,
        unique_id=args.unique_id,
        target_width=args.target_width,
        watermark_text=args.watermark_text,
        artifact_bucket=artifact_bucket,
        image_processor_key=image_key,
        metadata_updater_key=metadata_key,
        env=env,
    )

    write_outputs(args.stack_name, args.region, endpoint_url, env)
    print("Deployment completed successfully.")


if __name__ == "__main__":
    main()
