# 在 Windows 上启动 B/S 后端（真正的服务进程跑在 WSL 的 Ubuntu-24.04 里）
# 用法：  powershell -ExecutionPolicy Bypass -File scripts\start_app.ps1
#         powershell -ExecutionPolicy Bypass -File scripts\start_app.ps1 -Reload

param(
    [switch]$Reload
)

$ErrorActionPreference = 'Stop'
$distro = if ($env:DBLAB_WSL_DISTRO) { $env:DBLAB_WSL_DISTRO } else { 'Ubuntu-24.04' }

if ($Reload) { $env:DBLAB_RELOAD = '1' }

Write-Host "[db-lab] 启动 WSL($distro) 中的 FastAPI 服务 ..."
Write-Host "[db-lab] 启动后浏览器访问 http://localhost:8000"
wsl.exe -d $distro -u student -- bash /mnt/f/db-lab/scripts/run_app.sh
