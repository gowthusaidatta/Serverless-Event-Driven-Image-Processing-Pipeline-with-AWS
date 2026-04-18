param(
    [string]$UniqueId,
    [string]$StackName = "image-pipeline-prod",
    [string]$Region = "us-east-1",
    [int]$TargetWidth = 200,
    [string]$WatermarkText = "(c) MyCompany"
)

if (-not $UniqueId) {
    throw "UniqueId is required. Example: .\\scripts\\deploy_aws.ps1 -UniqueId gowthusaidatta"
}

$repoRoot = Split-Path -Parent $PSScriptRoot
$venvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"

if (Test-Path $venvPython) {
    & $venvPython .\scripts\deploy.py --target aws --stack-name $StackName --region $Region --unique-id $UniqueId --target-width $TargetWidth --watermark-text $WatermarkText
}
elseif (Get-Command py -ErrorAction SilentlyContinue) {
    py .\scripts\deploy.py --target aws --stack-name $StackName --region $Region --unique-id $UniqueId --target-width $TargetWidth --watermark-text $WatermarkText
}
else {
    python .\scripts\deploy.py --target aws --stack-name $StackName --region $Region --unique-id $UniqueId --target-width $TargetWidth --watermark-text $WatermarkText
}
