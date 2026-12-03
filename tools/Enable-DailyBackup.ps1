param([string]$At = '19:00', [string]$Destination)
$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$pythonPath = Join-Path $project 'venv\Scripts\python.exe'
$taskArguments = '-B -m flask --app run backup-local'
if ($Destination) {
    if ($Destination.Contains('"')) { throw 'Invalid backup directory.' }
    $taskArguments += ' --destination "' + [IO.Path]::GetFullPath($Destination) + '"'
}
$action = New-ScheduledTaskAction -Execute $pythonPath -Argument $taskArguments -WorkingDirectory $project
$trigger = New-ScheduledTaskTrigger -Daily -At ([datetime]::ParseExact($At, 'HH:mm', $null))
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName 'RequestHub local backup' -Action $action -Trigger $trigger -Settings $settings -Description 'Back up RequestHub PostgreSQL and uploads while the current Windows user is signed in.' -Force
