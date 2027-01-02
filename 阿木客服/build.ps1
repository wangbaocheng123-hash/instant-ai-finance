param([Parameter(Mandatory=$true)][string]$Target,[string]$IconPng='', [string]$Packages=(Join-Path $env:TEMP 'AmuDeskPackages'))
$ErrorActionPreference='Stop'
$Target=[IO.Path]::GetFullPath($Target)
if(Test-Path -LiteralPath (Join-Path $Target '阿木客服.exe')){throw '请使用全新目录构建，保留现有客户端。'}

if((Get-Content -LiteralPath "$PSScriptRoot\app\VERSION" -Raw).Trim() -notmatch '^\d+\.\d+\.\d+$'){throw '版本格式错误'}
[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12
function Get-AmuComponent($Name,$URL,$Hash){
    $file=Join-Path $Packages "$Name.zip"
    if(!(Test-Path -LiteralPath $file)){Invoke-WebRequest -UseBasicParsing -Uri $URL -OutFile $file}
    if((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $Hash){throw "组件校验失败 $Name"}
    $dst=Join-Path $Packages ($Name+'-'+[guid]::NewGuid().ToString('N'))
    Expand-Archive -LiteralPath $file -DestinationPath $dst
    return $dst
}
[void][IO.Directory]::CreateDirectory($Packages)
$py=Get-AmuComponent 'py' 'https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip' '52B9775FE08EB7344068FB2EA161482CD78FDCCBBE921603271CD60AAAEC5964'
$wv=Get-AmuComponent 'wv' 'https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.4402.50/microsoft.web.webview2.1.0.4402.50.nupkg' 'CE932A5FC2E49A050839434EEC3D31F8FF0B7CB8E2FFCC79CB541B256F4B1F2B'
$lib=Join-Path $Target '界面组件'
[void][IO.Directory]::CreateDirectory($lib)
[void][IO.Directory]::CreateDirectory("$Target\程序")
[void][IO.Directory]::CreateDirectory("$Target\资料")
Copy-Item -LiteralPath $py -Destination "$Target\运行库" -Recurse
foreach ($dll in ('Core','WinForms')){Copy-Item -LiteralPath "$wv\lib\net462\Microsoft.Web.WebView2.$dll.dll" -Destination $lib}
Copy-Item -LiteralPath "$wv\build\native\x64\WebView2Loader.dll","$wv\LICENSE.txt","$wv\NOTICE.txt" -Destination $lib
foreach ($file in ('index.html','core.py','connect.py','intent.py','formats.py','update.py','ocr.ps1','VERSION','BROWSER_VERSION','browser.py','scan.js','worker.js','launch.js')){
    Copy-Item -LiteralPath "$PSScriptRoot\app\$file" -Destination "$Target\程序"
}
& "$Target\运行库\python.exe" -I -B -X utf8 "$Target\程序\update.py" --package "$PSScriptRoot\publish"
if($LASTEXITCODE){throw '发布工作台组装失败'}
Copy-Item -LiteralPath "$PSScriptRoot\使用说明.txt" -Destination $Target
[IO.File]::WriteAllText("$Target\创建桌面快捷方式.cmd","@echo off`r`nchcp 65001 >nul`r`n`"%~dp0阿木客服.exe`" --shortcut`r`n",[Text.UTF8Encoding]::new($false))
Add-Type -AssemblyName System.Drawing
$bmp=New-Object System.Drawing.Bitmap 64,64
$g=[Drawing.Graphics]::FromImage($bmp)
$g.SmoothingMode=[Drawing.Drawing2D.SmoothingMode]::AntiAlias
$b=[Drawing.SolidBrush]::new([Drawing.ColorTranslator]::FromHtml('#106653'))
$g.FillEllipse($b,0,0,64,64)
$pen=[Drawing.Pen]::new([Drawing.Color]::White,3.4)
$pen.LineJoin='Round'
$pen.StartCap=$pen.EndCap='Round'
$g.DrawLines($pen,[Drawing.Point[]]@('18,43','14,43','14,15','50,15','50,43','33,43','23,51','23,43'))
$g.DrawLine($pen,32,20,32,38)
$g.DrawLine($pen,22,25,42,25)
$g.DrawLines($pen,[Drawing.Point[]]@('22,35','32,25','42,35'))
$ico=Join-Path $Packages 'amu.ico'
$fh=[IO.File]::Create($ico)
try{[Drawing.Icon]::FromHandle($bmp.GetHicon()).Save($fh)}finally{$fh.Close();$g.Dispose();$bmp.Dispose()}
if($IconPng){
    . "$PSScriptRoot\icons.ps1"
    New-AmuIcon $IconPng $ico
    Copy-Item -LiteralPath $IconPng -Destination "$lib\brand.png"
    Copy-Item -LiteralPath $ico -Destination "$lib\brand.ico"
}
& "$env:SystemRoot\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 "/win32icon:$ico" "/out:$Target\阿木客服.exe" /r:System.Windows.Forms.dll /r:System.Web.Extensions.dll /r:System.Drawing.dll /r:Microsoft.CSharp.dll "/r:$lib\Microsoft.Web.WebView2.Core.dll" "/r:$lib\Microsoft.Web.WebView2.WinForms.dll" "$PSScriptRoot\Shell.cs"
if($LASTEXITCODE){throw '编译失败'}
& "$env:SystemRoot\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 "/win32icon:$ico" "/out:$lib\Reader.exe" /r:System.Windows.Forms.dll /r:System.Web.Extensions.dll /r:System.Drawing.dll "/r:$lib\Microsoft.Web.WebView2.Core.dll" "/r:$lib\Microsoft.Web.WebView2.WinForms.dll" "$PSScriptRoot\Reader.cs"
if($LASTEXITCODE){throw '浏览器组件编译失败'}
Write-Output "已构建阿木客服 $Target"
