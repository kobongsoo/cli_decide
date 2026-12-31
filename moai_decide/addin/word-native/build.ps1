#----------------------------------------------------------------------
# MD-049 빌드 : 추가 기능 DLL → 시험 → MSI   (윈도우에서 실행. 내려받는 것 없음)
# - 필요한 것 : .NET SDK, .NET Framework 4.8 참조 어셈블리(Visual Studio 에 들어 있음), 파이썬 3.12, WebView2 SDK 의 DLL
# - 실행 : powershell -ExecutionPolicy Bypass -File build.ps1 -Python C:\py312\python.exe -WebView2Dir <폴더> -OutDir <폴더>
#     WebView2Dir = Microsoft.Web.WebView2 NuGet 묶음을 푼 폴더에서 모은 것 :
#       Microsoft.Web.WebView2.Core.dll · LICENSE.txt · native\{x64,x86,arm64}\WebView2Loader.dll
# - [bong][2026-12-31] MD-040 : -AgentPython <PyInstaller 가 있는 파이썬> 을 주면 PC 문서 에이전트(moai_decide\agent)도 빌드해 MSI 에 넣음
#----------------------------------------------------------------------
param([Parameter(Mandatory)][string]$Python, [Parameter(Mandatory)][string]$WebView2Dir, [Parameter(Mandatory)][string]$OutDir, [string]$Version = "1.0.0", [string]$AgentPython = "")
$ErrorActionPreference = "Stop"
function Run([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program 실패 ($LASTEXITCODE)" }
}
# 네트워크 폴더에서도 되도록 소스를 임시 폴더로 옮겨 빌드
$work = Join-Path $env:TEMP ("moai_build_" + [guid]::NewGuid().ToString("N"))
Copy-Item $PSScriptRoot $work -Recurse
New-Item -ItemType Directory -Force $OutDir | Out-Null
$env:DOTNET_CLI_TELEMETRY_OPTOUT = "1"                 # 빌드 도구가 사용 통계를 보내지 않게
$common = @("-c", "Release", "-p:WebView2Dir=$WebView2Dir", "-p:Version=$Version", "-p:AssemblyVersion=$Version.0", "-p:RestoreSources=$work", "--nologo", "-v", "quiet")

Run dotnet (@("build", "$work\MoaiWordAddin.Tests") + $common + @("-o", "$work\out_tests"))
Run "$work\out_tests\MoaiWordAddin.Tests.exe" @()

$payload = "$work\payload"
New-Item -ItemType Directory -Force $payload | Out-Null
Copy-Item "$work\out_tests\MoaiWordAddin.dll", "$WebView2Dir\Microsoft.Web.WebView2.Core.dll" $payload
Copy-Item "$WebView2Dir\native" $payload -Recurse
Copy-Item "$WebView2Dir\LICENSE.txt" "$payload\LICENSE-WebView2.txt"
$agentArguments = @()
if ($AgentPython) {
    $agentSource = Join-Path $PSScriptRoot "..\..\agent"
    New-Item -ItemType Directory -Force "$work\agent" | Out-Null
    Copy-Item "$agentSource\__init__.py", "$agentSource\launcher.py", "$agentSource\build.spec", "$agentSource\moai_agent", "$agentSource\install" "$work\agent" -Recurse
    # PyInstaller 는 진행 글을 오류 통로로 내보내 cmd 로 합침 (파워셸이 실패로 보지 않게)
    cmd /c "`"$AgentPython`" -m PyInstaller `"$work\agent\build.spec`" --noconfirm --log-level WARN --distpath `"$work\agent_dist`" --workpath `"$work\agent_build`" 2>&1"
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 실패 ($LASTEXITCODE)" }
    Copy-Item "$work\agent_dist\moai_agent.exe" $OutDir -Force          # MSI 안에 든 것과 같은 파일
    $agentArguments = @("--agent", "$work\agent_dist\moai_agent.exe", "--agent-task", "$work\agent\install\pc_agent_task.xml")
}
Run $Python (@("-W", "ignore::DeprecationWarning", "$work\installer\build_msi.py", "--source", $payload, "--out", "$OutDir\MoaiWordAddin.msi", "--version", $Version) + $agentArguments)

foreach ($platform in "x64", "x86") {
    Run dotnet (@("build", "$work\FakeWord") + $common + @("-p:FakeWordPlatform=$platform", "--no-incremental", "-o", "$OutDir\FakeWord_$platform"))
}
Get-FileHash "$OutDir\MoaiWordAddin.msi" -Algorithm SHA256 | Format-List Path, Hash
Remove-Item $work -Recurse -Force
