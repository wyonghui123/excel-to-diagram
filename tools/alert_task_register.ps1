# alert_task_register.ps1 - A5: 重建失效的 \yonaa_alert_monitor 计划任务 + 独立反向告警任务
# 路径全部按当前仓库 ($PSScriptRoot) 校正; 参数含主脚本/配置/日志/心跳路径.
# 用法: powershell -ExecutionPolicy Bypass -File tools\alert_task_register.ps1 [-DryRun]

param([switch]$DryRun)

$ErrorActionPreference = 'Stop'
$toolsDir = $PSScriptRoot
$bat = Join-Path $toolsDir 'alert_monitor_v0760.bat'
$script = Join-Path $toolsDir 'alert_monitor_v0760.py'
$config = Join-Path $toolsDir 'alert_monitor_config.json'
$log = Join-Path $toolsDir 'alert_monitor_v0760.log'
$heartbeat = Join-Path $toolsDir 'alert_monitor_heartbeat.json'
$reverseScript = Join-Path $toolsDir 'check_alert_monitor_health.py'
$templateXml = Join-Path $toolsDir 'alert_task_register.xml'

foreach ($p in @($bat, $script, $config, $reverseScript, $templateXml)) {
    if (-not (Test-Path $p)) { throw "缺少文件: $p" }
}

$python = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
if (-not $python) { throw '未找到 python.exe' }

$xmlText = Get-Content -Raw -Encoding Unicode $templateXml
# 若脚本被移动/复制到其它 checkout, 以当前 tools 目录覆盖模板中的绝对路径
$xmlText = $xmlText -replace 'D:\\filework\\excel-to-diagram\\tools', ($toolsDir -replace '\\', '\\')
$monitorXml = Join-Path $env:TEMP 'yonaa_alert_monitor.xml'
Set-Content -Path $monitorXml -Value $xmlText -Encoding Unicode

$reverseArgs = "`"$reverseScript`" --heartbeat `"$heartbeat`" --config `"$config`""

$monitorCmd = "schtasks /Create /TN \yonaa_alert_monitor /XML `"$monitorXml`" /F"
$reverseCmd = "schtasks /Create /TN \yonaa_alert_reverse /SC MINUTE /MO 5 /TR `"$python $reverseArgs`" /F"

if ($DryRun) {
    Write-Output "[DRY-RUN] $monitorCmd"
    Write-Output "[DRY-RUN] $reverseCmd"
    exit 0
}

foreach ($cmd in @($monitorCmd, $reverseCmd)) {
    Write-Output "RUN: $cmd"
    $out = Invoke-Expression $cmd 2>&1
    Write-Output ($out | Out-String)
    if ($LASTEXITCODE -ne 0) { throw "计划任务注册失败 (exit $LASTEXITCODE): $cmd" }
}

Write-Output '[OK] 计划任务已重建: \yonaa_alert_monitor + \yonaa_alert_reverse'
