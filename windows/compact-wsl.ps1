# compact-wsl.ps1 -- give the space freed inside WSL back to C:.
#   compact-wsl.ps1            compact now (asks for admin; shuts WSL down)
#   compact-wsl.ps1 -DryRun    show the disk files and stop
#   compact-wsl.ps1 -Register  also install the on-demand task "CompactWSL"
# Docker Desktop is closed too, and not started again: its disk file is
# compacted as well. Containers stop with it.
# Log: %LOCALAPPDATA%\compact-wsl.log
param([switch]$DryRun, [switch]$Register, [switch]$Task)
$ErrorActionPreference = 'Stop'
$log = Join-Path $env:LOCALAPPDATA 'compact-wsl.log'
function Say($m) { $l = "{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $m; Write-Host $l; Add-Content -Path $log -Value $l }
function Finish($code) { if (-not $Task -and -not $DryRun) { Read-Host 'Press Enter to close' | Out-Null }; exit $code }
function Test-Free($p) {
  try { $f = [IO.File]::Open($p, 'Open', 'ReadWrite', 'None'); $f.Close(); $true } catch { $false }
}
$disks = @(Get-ChildItem "$env:LOCALAPPDATA\wsl\*\ext4.vhdx", "$env:LOCALAPPDATA\Docker\wsl\DockerDesktopWSL\disk\docker_data.vhdx" -ErrorAction SilentlyContinue)
if (-not $disks) { Say 'No WSL disk files found.'; Finish 1 }
if ($DryRun) {
  $disks | ForEach-Object { "{0,7:N1} GB  in use: {1}  {2}" -f ($_.Length / 1GB), (-not (Test-Free $_.FullName)), $_.FullName }
  exit 0
}
$me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  $a = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
  if ($Register) { $a += ' -Register' }
  Start-Process powershell.exe -Verb RunAs -ArgumentList $a
  exit 0
}
try {
  if ($Register) {
    # The elevated task runs a copy only an admin can change.
    $dir = Join-Path $env:ProgramFiles 'compact-wsl'
    New-Item -ItemType Directory -Force $dir | Out-Null
    Copy-Item $PSCommandPath (Join-Path $dir 'compact-wsl.ps1') -Force
    $act = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$dir\compact-wsl.ps1`" -Task"
    $who = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Highest
    $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 3)
    Register-ScheduledTask -TaskName 'CompactWSL' -Action $act -Principal $who -Settings $set -Force | Out-Null
    Say 'Installed the on-demand task CompactWSL.'
  }
  $before = (Get-PSDrive C).Free
  Say ("C: has {0:N1} GB free before." -f ($before / 1GB))
  $dd = @(Get-Process 'Docker Desktop' -ErrorAction SilentlyContinue)
  if ($dd) {
    Say 'Closing Docker Desktop. It is not started again afterwards.'
    $cli = Join-Path $env:ProgramFiles 'Docker\Docker\DockerCli.exe'
    if (Test-Path $cli) { Start-Process $cli -ArgumentList '-Shutdown' -WindowStyle Hidden }
    foreach ($i in 1..60) {
      if (-not (Test-Path $cli) -or -not (Get-Process 'Docker Desktop' -ErrorAction SilentlyContinue)) { break }
      Start-Sleep 1
    }
    $left = @(Get-Process 'Docker Desktop' -ErrorAction SilentlyContinue)
    if ($left) { Say '  it did not quit when asked; ending it.'; $left | Stop-Process -Force -ErrorAction SilentlyContinue; Start-Sleep 5 }
  }
  Say 'Trimming free space inside WSL.'
  $ErrorActionPreference = 'Continue'
  & wsl.exe -u root -- fstrim -v / 2>&1 | ForEach-Object { Say "  $_" }
  $ErrorActionPreference = 'Stop'
  $failed = 0
  foreach ($d in $disks) {
    $ok = $false
    foreach ($try in 1..8) {
      Say ("{0:N1} GB  {1}  (attempt {2})" -f ((Get-Item $d.FullName).Length / 1GB), $d.FullName, $try)
      & wsl.exe --shutdown
      foreach ($i in 1..60) { if (Test-Free $d.FullName) { break }; Start-Sleep -Milliseconds 500 }
      try { Optimize-VHD -Path $d.FullName -Mode Full; $ok = $true; break }
      catch { Say "  not yet: $($_.Exception.Message)"; Start-Sleep 3 }
    }
    if ($ok) { Say ("  now {0:N1} GB" -f ((Get-Item $d.FullName).Length / 1GB)) }
    else { $failed++; Say '  FAILED. Quit the Claude app and any WSL windows, then run this again.' }
  }
  $after = (Get-PSDrive C).Free
  Say ("C: has {0:N1} GB free after, {1:N1} GB gained." -f ($after / 1GB), (($after - $before) / 1GB))
  Finish $failed
} catch { Say "FAILED: $($_.Exception.Message)"; Finish 1 }
