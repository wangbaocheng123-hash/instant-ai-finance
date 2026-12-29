# Build native multi-resolution Windows icon resources from an optional local PNG.
function New-AmuIcon([string]$Png,[string]$Destination){
    Add-Type -AssemblyName System.Drawing
    $source=[Drawing.Image]::FromFile($Png)
    try {
        if ($source.RawFormat.Guid -ne [Drawing.Imaging.ImageFormat]::Png.Guid){throw '请选择 PNG 格式的图标素材'}
        $sizes=@(16,20,24,32,40,48,64,96,128,256)
        $frames=[Collections.Generic.List[byte[]]]::new()
        foreach($size in $sizes){
            $surface=[Drawing.Bitmap]::new($size,$size)
            $g=[Drawing.Graphics]::FromImage($surface)
            $stream=[IO.MemoryStream]::new()
            try {
                $g.InterpolationMode=[Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
                $g.PixelOffsetMode=[Drawing.Drawing2D.PixelOffsetMode]::HighQuality
                $unit=[Math]::Min($source.Width,$source.Height)
                $side=if($size -le 48){[int]($unit*0.58)}else{$unit}
                $left=[Math]::Max(0,[int](($source.Width-$side)*0.5))
                $top=if($size -le 48){[int]($unit*0.06)}else{[int](($source.Height-$side)*0.5)}
                $g.DrawImage($source,[Drawing.Rectangle]::new(0,0,$size,$size),[Drawing.Rectangle]::new($left,$top,$side,$side),[Drawing.GraphicsUnit]::Pixel)
                $surface.Save($stream,[Drawing.Imaging.ImageFormat]::Png)
                $frames.Add($stream.ToArray())
            }finally{$g.Dispose();$surface.Dispose();$stream.Dispose()}
        }
        $file=[IO.BinaryWriter]::new([IO.File]::Create($Destination))
        try {
            $file.Write([UInt16]0);$file.Write([UInt16]1);$file.Write([UInt16]$sizes.Count)
            $offset=6+16*$sizes.Count
            for ($i=0;$i -lt $sizes.Count;$i++){
                $byte=[byte]($sizes[$i]%256)
                $file.Write($byte);$file.Write($byte);$file.Write([UInt16]0)
                $file.Write([UInt16]1);$file.Write([UInt16]32)
                $file.Write([UInt32]$frames[$i].Length);$file.Write([UInt32]$offset)
                $offset+=$frames[$i].Length
            }
            foreach($frame in $frames){$file.Write($frame)}
        }finally{$file.Dispose()}
    } finally {$source.Dispose()}
}
