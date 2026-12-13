# Offline Windows authoring. Inputs are the CC0 1K scans listed in terrain/NOTICE.md.
# The app and GLB generator use the packed JPEGs and never run this script.
param([Parameter(Mandatory)][string] $Scans, [string] $Output = "$PSScriptRoot/terrain")
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$codec = [Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object MimeType -eq 'image/jpeg'
$sets = @('cliff_side','rock_face','rock_face_03')
[void](New-Item -ItemType Directory -Force -Path $Output)
foreach ($name in $sets) {
    foreach ($map in @('diff', 'arm')) {
        $file = "${name}_${map}_1k.jpg"
        $src = [Drawing.Bitmap]::new((Resolve-Path -LiteralPath (Join-Path $Scans $file)).Path)
        $dst = [Drawing.Bitmap]::new(1024, 1024, [Drawing.Imaging.PixelFormat]::Format24bppRgb)
        $attrs = [Drawing.Imaging.ImageAttributes]::new()
        $g = [Drawing.Graphics]::FromImage($dst)
        $options = [Drawing.Imaging.EncoderParameters]::new(1)
        try {
            if ($src.Width -ne 1024 -or $src.Height -ne 1024) { throw "Invalid input dimensions in $file" }
            if ($map -eq 'diff') {
                # Adapt scanned limestone to each map's vertex pigment. Preserve fine
                # structure and a small fraction of the mineral colour variation.
                $matrix = [Drawing.Imaging.ColorMatrix]::new()
                $gain = if ($name -eq 'rock_face') { 1.57 } elseif ($name -eq 'cliff_side') { 1.48 } else { 1.39 }
                foreach ($channel in 0..2) {
                    foreach ($inputChannel in 0..2) {
                        $weight = @(0.2126, 0.7152, 0.0722)[$inputChannel] * 0.91
                        if ($inputChannel -eq $channel) { $weight += 0.09 }
                        $matrix[$inputChannel,$channel] = [float]($gain * $weight)
                    }
                    $matrix[4,$channel] = [float](0.69 - $gain * @{'cliff_side'=0.35;'rock_face'=0.29;'rock_face_03'=0.423}[$name])
                }
                $attrs.SetColorMatrix($matrix)
            }
            $g.DrawImage($src, [Drawing.Rectangle]::new(0,0,1024,1024), 0,0,1024,1024, [Drawing.GraphicsUnit]::Pixel, $attrs)
            $quality = if ($map -eq 'diff') { 93 } else { 94 }
            $options.Param[0] = [Drawing.Imaging.EncoderParameter]::new([Drawing.Imaging.Encoder]::Quality,[long]$quality)
            $dst.Save((Join-Path $Output $file), $codec, $options)
        } finally {
            $options.Dispose()
            $attrs.Dispose()
            $g.Dispose()
            $dst.Dispose()
            $src.Dispose()
        }
    }
}
