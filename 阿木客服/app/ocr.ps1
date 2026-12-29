$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[void][Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
[void][Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
[void][Windows.Storage.Streams.IRandomAccessStreamWithContentType,Windows.Storage.Streams,ContentType=WindowsRuntime]
$asTask=([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {$_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation' + [char]96 + '1'} | Select-Object -First 1)
function Resolve-OcrJob($job,[type]$t){
    $task=$asTask.MakeGenericMethod($t).Invoke($null,@($job))
    $task.GetAwaiter().GetResult()
}
$lang=[Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | Where-Object LanguageTag -like 'zh*' | Select-Object -First 1
if(!$lang){throw 'Missing Chinese OCR'}
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
$file=Resolve-OcrJob ([Windows.Storage.StorageFile]::GetFileFromPathAsync($args[0])) ([Windows.Storage.StorageFile])
$stream=Resolve-OcrJob ($file.OpenReadAsync()) ([Windows.Storage.Streams.IRandomAccessStreamWithContentType])
try{
    $decoder=Resolve-OcrJob ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    if($decoder.PixelWidth*$decoder.PixelHeight -gt 25000000){throw 'Large image'}
    $bmp=Resolve-OcrJob ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $hits=Resolve-OcrJob ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
    $words=foreach($line in $hits.Lines){
        foreach($word in $line.Words){
            $r=$word.BoundingRect
            [pscustomobject]@{Text=$word.Text;X=$r.X;Y=$r.Y+$r.Height/2;H=$r.Height}
        }
    }
    $group=@()
    $cy=0
    foreach($w in ($words | Sort-Object -Property Y,X)){
        if($group.Count -and ($w.Y-$cy -gt [Math]::Max(7,$w.H*0.62))){
            [Console]::WriteLine((($group | Sort-Object -Property X).Text -join ''))
            $group=@()
        }
        $cy=($cy*$group.Count+$w.Y)/($group.Count+1)
        $group+=$w
    }
    if($group.Count){[Console]::WriteLine((($group | Sort-Object -Property X).Text -join ''))}
} finally {$stream.Dispose()}
