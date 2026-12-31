#----------------------------------------------------------------------
# Word 등급 확인 애드인을 이 윈도우 사용자에게 설치 · 제거 (MD-046)
# - 실행 : 같은 폴더의 '설치.bat' · '제거.bat' 를 더블클릭 (직접 : powershell -ExecutionPolicy Bypass -File moai_addin_setup.ps1 -Action install)
# - 필요 : 같은 폴더의 manifest.xml. 시험용 인증서를 쓰면 *.cer 하나 (사내 인증서면 없어도 됨)
# - 출처 : cli_decide/specs/MD-046-office-grade-addin
# => 관리자 권한이 필요 없다. 지금 로그인한 사용자에게만 설치한다
# => Word 등록은 Microsoft 의 개발 · 시험용 등록 자리(WEF\Developer)를 쓴다. 정식 배포는 관리 센터나 별도 설치 프로그램으로
#----------------------------------------------------------------------
# -in : Action = 'install' | 'remove'
# -out: 끝 코드 0=성공, 1=실패, 2=설치했지만 서버에 연결하지 못함
#----------------------------------------------------------------------
param([ValidateSet('install', 'remove')][string]$Action = 'install')

$ErrorActionPreference = 'Stop'
$SourceDir    = Split-Path -Parent $MyInvocation.MyCommand.Path
$InstallDir   = Join-Path $env:LOCALAPPDATA 'MoaiAddin'
$ManifestPath = Join-Path $InstallDir 'manifest.xml'
$RecordPath   = Join-Path $InstallDir 'certificate.txt'      # 이 파일이 설치한 인증서의 지문. 제거할 때 이것만 지움
$RegistryPath = 'HKCU:\Software\Microsoft\Office\16.0\WEF\Developer'
$ValueName    = 'MoaiAddin'

#----------------------------------------------------------------------
# manifest 를 읽어 애드인 파일이 맞는지 보고 서버 주소를 꺼냄
# -in : path = 'C:\...\manifest.xml'
# -out: 'https://서버:포트' (틀리면 예외)
#----------------------------------------------------------------------
function Get-ServerUrl([string]$path) {
    if (-not (Test-Path -LiteralPath $path)) { throw 'manifest.xml 이 없습니다. 받은 파일을 모두 같은 폴더에 두고 다시 실행하세요. (압축 파일이면 먼저 푸세요)' }
    $xml = New-Object System.Xml.XmlDocument
    $xml.Load($path)
    $url = [Uri]$xml.OfficeApp.DefaultSettings.SourceLocation.DefaultValue
    if ($url.Scheme -ne 'https' -or $url.AbsolutePath -ne '/addin/word/taskpane.html') { throw 'manifest.xml 이 등급 확인 애드인의 파일이 아닙니다.' }
    return $url.GetLeftPart([UriPartial]::Authority)
}

# 인증서가 믿는 목록에 있는지  -out: 'LocalMachine' | 'CurrentUser' | ''
function Find-TrustedCert([string]$thumbprint) {
    foreach ($location in 'LocalMachine', 'CurrentUser') {
        $store = New-Object System.Security.Cryptography.X509Certificates.X509Store('Root', $location)
        $store.Open('ReadOnly')
        $found = @($store.Certificates | Where-Object { $_.Thumbprint -eq $thumbprint }).Count -gt 0
        $store.Close()
        if ($found) { return $location }
    }
    return ''
}

#----------------------------------------------------------------------
# 시험용 인증서 설치. 윈도우가 확인 창을 띄우고 사용자가 [예] 를 눌러야 들어감
# => 다른 인증서를 만들 수 있는 것(CA)은 거부 : 새어 나가면 모든 사이트를 속일 수 있어서
#----------------------------------------------------------------------
function Install-TestCert {
    $files = @(Get-ChildItem -LiteralPath $SourceDir -Filter '*.cer')
    if ($files.Count -eq 0) { Write-Host '[1/3] 인증서 파일이 없어 건너뜁니다 (사내 인증서를 쓰는 경우).'; return }
    if ($files.Count -gt 1) { throw '인증서(.cer) 파일이 여러 개입니다. 하나만 두고 다시 실행하세요.' }
    $cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($files[0].FullName)
    $basic = $cert.Extensions | Where-Object { $_.Oid.Value -eq '2.5.29.19' }
    if ($null -eq $basic -or $basic.CertificateAuthority) { throw '이 인증서는 다른 인증서를 만들 수 있어 설치하지 않습니다. 관리자에게 문의하세요.' }
    if ($cert.NotAfter -lt (Get-Date)) { throw "인증서 기한이 $($cert.NotAfter.ToString('yyyy-MM-dd')) 에 끝났습니다. 새 파일을 받으세요." }
    if (Find-TrustedCert $cert.Thumbprint) { Write-Host '[1/3] 인증서가 이미 설치돼 있습니다.'; return }

    Write-Host "[1/3] 인증서를 설치합니다: $($cert.Subject) (기한 $($cert.NotAfter.ToString('yyyy-MM-dd')))"
    Write-Host '      보안 경고 창이 뜨면 [예] 를 누르세요.'
    $store = New-Object System.Security.Cryptography.X509Certificates.X509Store('Root', 'CurrentUser')
    $store.Open('ReadWrite')
    try { $store.Add($cert) } catch { throw '인증서를 설치하지 않았습니다. 보안 경고 창에서 [예] 를 눌러야 합니다.' } finally { $store.Close() }
    [IO.File]::WriteAllText($RecordPath, $cert.Thumbprint)
}

# 서버에 닿는지  -out: 닿으면 $true
function Test-Server([string]$serverUrl) {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    try { return (Invoke-RestMethod -Uri "$serverUrl/health" -TimeoutSec 10).status -eq 'ok' }
    catch { Write-Host "      $($_.Exception.Message)"; return $false }
}

function Install-Addin {
    # 1) 파일 확인 · 인증서
    $serverUrl = Get-ServerUrl (Join-Path $SourceDir 'manifest.xml')
    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    Install-TestCert

    # 2) Word 에 등록
    Copy-Item -LiteralPath (Join-Path $SourceDir 'manifest.xml') -Destination $ManifestPath -Force
    if (-not (Test-Path $RegistryPath)) { New-Item -Path $RegistryPath -Force | Out-Null }
    New-ItemProperty -Path $RegistryPath -Name $ValueName -Value $ManifestPath -PropertyType String -Force | Out-Null
    Write-Host '[2/3] Word 에 등록했습니다.'

    # 3) 서버 연결 확인
    if (-not (Test-Server $serverUrl)) {
        Write-Host "[3/3] 서버($serverUrl)에 연결하지 못했습니다. Word 등록은 됐습니다. 네트워크, 서버, 인증서를 확인하세요." -ForegroundColor Yellow
        return 2
    }
    Write-Host "[3/3] 서버($serverUrl)에 연결됩니다."
    Write-Host ''
    Write-Host '설치가 끝났습니다. Word 를 모두 닫고 다시 켜세요.' -ForegroundColor Green
    Write-Host '홈 탭에 [등급 확인] 이 없으면 홈 탭의 [추가 기능] 에서 ''문서 등급 확인'' 을 한 번 고르세요.'
    return 0
}

function Remove-Addin {
    # 1) Word 등록
    if (Test-Path $RegistryPath) { Remove-ItemProperty -Path $RegistryPath -Name $ValueName -ErrorAction SilentlyContinue }
    Write-Host '[1/2] Word 등록을 지웠습니다.'

    # 2) 설치 파일이 넣은 인증서만
    $isCertLeft = $false
    if (Test-Path -LiteralPath $RecordPath) {
        $thumbprint = [IO.File]::ReadAllText($RecordPath).Trim()
        $store = New-Object System.Security.Cryptography.X509Certificates.X509Store('Root', 'CurrentUser')
        $store.Open('ReadWrite')
        $certs = @($store.Certificates | Where-Object { $_.Thumbprint -eq $thumbprint })
        if ($certs.Count -gt 0) {
            Write-Host '      인증서를 지울지 묻는 창이 뜨면 [예] 를 누르세요.'
            try { $store.Remove($certs[0]) } catch { $isCertLeft = $true }
        }
        $store.Close()
        if ((Find-TrustedCert $thumbprint) -eq 'CurrentUser') { $isCertLeft = $true }
    }
    if ($isCertLeft) { Write-Host '인증서가 남았습니다. 다시 실행하고 [예] 를 누르세요.' -ForegroundColor Yellow; return 1 }
    if (Test-Path -LiteralPath $InstallDir) { Remove-Item -LiteralPath $ManifestPath, $RecordPath -Force -ErrorAction SilentlyContinue; Remove-Item -LiteralPath $InstallDir -ErrorAction SilentlyContinue }
    Write-Host '[2/2] 설치 파일이 넣은 인증서와 파일을 지웠습니다.'

    # 손으로 넣은 인증서는 지우지 않고 알리기만 함
    foreach ($file in @(Get-ChildItem -LiteralPath $SourceDir -Filter '*.cer')) {
        $cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($file.FullName)
        $location = Find-TrustedCert $cert.Thumbprint
        $tool = if ($location -eq 'LocalMachine') { 'certlm.msc' } else { 'certmgr.msc' }
        if ($location) { Write-Host "손으로 넣은 인증서가 남아 있습니다. $tool 의 [신뢰할 수 있는 루트 인증 기관] 에서 지우세요: $($cert.Subject)" -ForegroundColor Yellow }
    }
    Write-Host '제거가 끝났습니다. Word 를 모두 닫고 다시 켜세요.' -ForegroundColor Green
    return 0
}

try {
    if ($Action -eq 'install') { exit (Install-Addin) } else { exit (Remove-Addin) }
} catch {
    Write-Host "실패: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
